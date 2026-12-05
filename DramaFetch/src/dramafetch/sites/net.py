"""The network layer of the sites (5.1.0): the standard library only (``urllib.request``), so no
new runtime dependency; thin and injectable (:class:`SiteTransport`).

How it reads: one request at a time (the engine paces them), a Chrome user agent — the one
DramaFetch already presents (``discovery.static.chrome_user_agent``) —, timeouts, the environment's
proxies (urllib's own ``ProxyHandler``), NO cookie jar (urllib keeps none; nothing is read from or
sent to a site's cookies), no Referer, and at most ONE redirect, to the same origin only
(DramaBox's slugless link gets one 301 to its slug address): a second redirect, or one to another
origin, is refused, not followed. A page address that is not one plain path (``base
.plain_page_url``: a ``\\``, an escaped ``.``, ``/`` or ``\\``, a C0 control, a space or DEL, a dot
segment — another path of the site to a browser or a server) is refused before it leaves. Bodies
are read whole into memory within a size limit; ``Content-Length`` is checked by the caller
(``fetched``), and a transfer the server cut short is
:class:`TransferCutError`.

Tests point the sites' real origins at the local fake server (``site_base_urls``: real origin ->
base); with such a map in force, a request to an origin it does not name is refused before it
leaves, so a test never reaches a real site. The answers name the real origin again, so the
adapters and the gate see the addresses the site itself would give.
"""

from __future__ import annotations

import http.client
import logging
import urllib.error
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from email.message import Message
from typing import IO, Protocol
from urllib.parse import quote, urlsplit

from dramafetch.discovery.static import chrome_user_agent
from dramafetch.downloader import sanitize_error
from dramafetch.errors import DramaFetchError
from dramafetch.fetched import content_length
from dramafetch.sites.base import PageAnswer, not_plain_text, plain_page_url, url_host

log = logging.getLogger(__name__)

PAGE_TIMEOUT_S = 30.0
MEDIA_TIMEOUT_S = 120.0
#: The largest page read (the sites' pages are 100-400 KB).
MAX_PAGE_BYTES = 8 * 1024 * 1024
#: The largest video read into memory (the sites' episodes are 10-30 MB).
MAX_MEDIA_BYTES = 768 * 1024 * 1024
#: Redirects followed per request: one, to the same origin.
MAX_REDIRECTS = 1
PAGE_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
PAGE_ACCEPT_LANGUAGE = "en-US,en;q=0.9"
MEDIA_ACCEPT = "*/*"
COVER_ACCEPT = "image/*,*/*"
#: What stays unescaped when an address is sent: everything an address may hold, so that only a
#: character outside ASCII (a NetShort cover's name) is percent-encoded, as a browser does.
_URL_SAFE = "%/:=&?~#+!$,;'@()*[]-._"


class SiteNetError(DramaFetchError):
    """A request that could not be made or completed: no connection, a timeout, a redirect
    refused (a second one, or one to another origin), a body over the limit, an origin a test map
    does not name. The message names the host only."""


class TransferCutError(DramaFetchError):
    """The server ended a transfer before the body it announced (``Content-Length``) was in: the
    network, not the address — the episode fails at once, no other request."""


@dataclass(frozen=True)
class MediaAnswer:
    """A media or cover answer: its HTTP ``status``, the final ``url`` (real origin), its
    ``content_type``, the identity ``Content-Length`` it ``announced`` (None when absent or under
    another ``Content-Encoding``) and its ``body`` (read only for a 200)."""

    status: int
    url: str
    content_type: str
    announced: int | None
    body: bytes


class SiteTransport(Protocol):
    """What the sites' discovery and downloader need of the network (tests inject fakes)."""

    def page(self, url: str) -> PageAnswer:
        """GET a page; an HTTP error status is an answer (its body read), not an exception."""
        ...

    def media(self, url: str, *, accept: str, limit: int) -> MediaAnswer:
        """GET a video or a cover of at most ``limit`` bytes."""
        ...


def _origin(url: str) -> str:
    """``scheme://host[:port]`` of an address, lower case."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


class _SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    """At most :data:`MAX_REDIRECTS` redirect per request, to the same origin only."""

    max_redirections = MAX_REDIRECTS

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: Message,
        newurl: str,
    ) -> urllib.request.Request | None:
        if _origin(newurl) != _origin(req.full_url):
            raise SiteNetError(
                f"{url_host(req.full_url)} redirected to another site ({url_host(newurl)}); "
                "not followed"
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)  # type: ignore[arg-type]  # typeshed types `headers` as HTTPMessage


class UrllibTransport:
    """:class:`SiteTransport` over ``urllib.request``: see the module's docstring.

    ``origin_map`` (tests only): real origin -> the base its requests go to instead; with one,
    an origin it does not name is refused before any request."""

    def __init__(
        self,
        origin_map: Mapping[str, str] | None = None,
        *,
        user_agent: str | None = None,
        page_timeout_s: float = PAGE_TIMEOUT_S,
        media_timeout_s: float = MEDIA_TIMEOUT_S,
    ) -> None:
        self._map = {
            _origin(origin): base.rstrip("/") for origin, base in (origin_map or {}).items()
        }
        self._user_agent = user_agent or chrome_user_agent()
        self._page_timeout_s = page_timeout_s
        self._media_timeout_s = media_timeout_s
        self._opener = urllib.request.build_opener(_SameOriginRedirect())

    # -- addresses --------------------------------------------------------------------------------

    def _route(self, url: str) -> str:
        """Where a request for ``url`` goes: ``url`` itself, or — under a test map — the base its
        origin maps to plus its path and query (an origin the map does not name is refused)."""
        if not self._map:
            return quote(url, safe=_URL_SAFE)
        base = self._map.get(_origin(url))
        if base is None:
            raise SiteNetError(
                f"{url_host(url)} is not in the test origin map; nothing was requested"
            )
        parts = urlsplit(url)
        rest = parts.path + (f"?{parts.query}" if parts.query else "")
        return quote(base + rest, safe=_URL_SAFE)

    def _unroute(self, final: str, url: str) -> str:
        """The real address of an answer: under a test map, the base back to ``url``'s origin."""
        if not self._map:
            return final
        base = self._map.get(_origin(url))
        if base is not None and final.startswith(base):
            return _origin(url) + final[len(base) :]
        return final

    def _request(self, url: str, accept: str) -> urllib.request.Request:
        headers = {"User-Agent": self._user_agent, "Accept": accept}
        if accept == PAGE_ACCEPT:
            headers["Accept-Language"] = PAGE_ACCEPT_LANGUAGE
        return urllib.request.Request(self._route(url), headers=headers, method="GET")

    # -- the two kinds of request -----------------------------------------------------------------

    def page(self, url: str) -> PageAnswer:
        if not plain_page_url(url):
            # another path of the site than the one built (a "\\", an escape, a control
            # character, a dot segment)
            raise SiteNetError(not_plain_text(url))
        request = self._request(url, PAGE_ACCEPT)
        host = url_host(url)
        try:
            response = self._opener.open(request, timeout=self._page_timeout_s)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise SiteNetError(f"{host} redirected more than once; not followed") from None
            text = _read_text(exc, exc.headers, MAX_PAGE_BYTES)
            final = exc.geturl() or request.full_url
            return PageAnswer(exc.code, self._unroute(final, url), text)
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
            raise SiteNetError(f"could not read the page from {host}: {_reason(exc)}") from None
        with response:
            try:
                text = _read_text(response, response.headers, MAX_PAGE_BYTES, strict=True)
            except (OSError, http.client.HTTPException) as exc:
                raise SiteNetError(f"the page from {host} was cut short: {_reason(exc)}") from None
            return PageAnswer(response.status, self._unroute(response.geturl(), url), text)

    def media(self, url: str, *, accept: str, limit: int) -> MediaAnswer:
        request = self._request(url, accept)
        host = url_host(url)
        try:
            response = self._opener.open(request, timeout=self._media_timeout_s)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise SiteNetError(f"{host} redirected more than once; not followed") from None
            final = exc.geturl() or request.full_url
            exc.close()
            return MediaAnswer(exc.code, self._unroute(final, url), "", None, b"")
        except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
            raise SiteNetError(f"could not reach {host}: {_reason(exc)}") from None
        with response:
            headers = {name.lower(): value for name, value in response.headers.items()}
            content_type = headers.get("content-type", "")
            announced = content_length(headers)
            final = self._unroute(response.geturl(), url)
            if response.status != 200:
                return MediaAnswer(response.status, final, content_type, announced, b"")
            if announced is not None and announced > limit:
                raise SiteNetError(
                    f"{host} announced {announced} bytes, more than DramaFetch reads"
                )
            try:
                body = response.read(limit + 1)
            except (http.client.IncompleteRead, ConnectionResetError) as exc:
                log.debug("transfer from %s cut short: %s", host, _reason(exc))
                raise TransferCutError(f"the transfer from {host} was cut short") from None
            except (OSError, http.client.HTTPException) as exc:
                raise SiteNetError(f"could not read from {host}: {_reason(exc)}") from None
            if len(body) > limit:
                raise SiteNetError(f"{host} sent more than DramaFetch reads")
            return MediaAnswer(response.status, final, content_type, announced, body)


def _read_text(stream: IO[bytes], headers: Message, limit: int, *, strict: bool = False) -> str:
    """The body of a page as text (its charset, else UTF-8; undecodable bytes replaced), at most
    ``limit`` bytes; reading an error's body is best effort (``strict`` False: "" on failure)."""
    try:
        data = stream.read(limit + 1)
    except (OSError, http.client.HTTPException):
        if strict:
            raise
        return ""
    if len(data) > limit:
        if strict:
            raise SiteNetError("the page is larger than DramaFetch reads")
        data = data[:limit]
    charset = headers.get_content_charset() or "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _reason(exc: BaseException) -> str:
    """A short reason for a network error, every address in it cut to its host and path and
    anything token-like blanked (``downloader.sanitize_error``)."""
    reason = getattr(exc, "reason", None)
    text = str(reason if reason is not None else exc) or type(exc).__name__
    return sanitize_error(text)


def transport_for(origin_map: Mapping[str, str] | None) -> SiteTransport:
    """The default transport: :class:`UrllibTransport` with the test origin map, if any."""
    return UrllibTransport(origin_map)
