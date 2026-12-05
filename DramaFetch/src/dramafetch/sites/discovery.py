"""The listing of a site's drama (5.1.0): the ``Discovery`` ``engine.resolve`` uses for a link of
DramaBox or NetShort.

ONE page is read — the adapter's ``listing_url``: DramaBox's drama page, NetShort's player page —
after the list-page pause (``DiscoveryOptions.page_delay_s`` times a random 1.0-2.0, the pace of
TikTok's list pages), through the stdlib network layer (:mod:`.net`). A refusal (HTTP 429, a 403, a
block page, a human check: ``base.refusal``) raises ``SiteRateLimitedError`` /
``SiteBlockedError`` — ``engine.resolve`` records the 30-minute cooldown, the run stops —; any
other status or a page that is not the drama's is a ``DiscoveryError``. The adapter's
``parse_listing`` does the rest (pure). ``--dump-raw DIR`` writes what was read with every signed
value ``REDACTED``, the way the first-hand fixtures were made (so that a page DramaFetch cannot
read any more can be compared with them and replace them): the page's address without its query;
the page itself (``page.html``) with every address's query values redacted by the site's own rule
— a media address keeps ``Expires`` (DramaBox) or ``auth_key``'s expiry and the plain parameters
(NetShort), any other address nothing — and Cloudflare's per-request tokens blanked; and the data
it carries (``page.json``, the adapter's ``page_data``) redacted the same way, token-like keys
blanked.
"""

from __future__ import annotations

import json
import logging
import random
import re
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from dramafetch.discovery.browser import page_pause_s
from dramafetch.discovery.static import redact_payload
from dramafetch.errors import DiscoveryError, SiteBlockedError, SiteRateLimitedError
from dramafetch.models import DiscoveryOptions, Series, SeriesRef
from dramafetch.sites import site_of_series
from dramafetch.sites.base import PageAnswer, Site, endpoint_of, https_on, redact_query, refusal
from dramafetch.sites.net import SiteNetError, SiteTransport, transport_for

log = logging.getLogger(__name__)

TransportFactory = Callable[[Mapping[str, str] | None], SiteTransport]

#: Every address's query in a page's text: a scheme in any case (``HTTPS:``) or none (``//host``,
#: protocol-relative), its slashes plain or escaped (Next's ``\\/``), and its query also inside JSON
#: and Next's escaped strings (``\\u0026`` is part of it, an escaped quote ends it). The scheme and
#: the address before the query are bounded, so that a page is read in linear time.
_QUERY_IN_TEXT_RE = re.compile(
    r"(?P<base>(?:[A-Za-z][A-Za-z0-9+.-]{0,30}:)?(?://|\\/\\/)(?:[^\s\"'<>?\\]|\\/){0,2048})"
    r"\?(?P<query>(?:[^\s\"'<>\\]|\\(?![\"']))*)"
)
#: What separates two query parameters in a page's text: ``&``, ``&amp;``, ``\\u0026``.
_QUERY_SEPARATOR_RE = re.compile(r"(&amp;|\\u0026|&)")
#: A string value that is an address: a scheme in any case, or none (``//host``).
_ADDRESS_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]{0,30}:)?//")
#: The query keys whose value is signed or names the viewer on either site — CloudFront's
#: ``Signature``, ``Key-Pair-Id`` and ``Policy``; NetShort's ``auth_key`` (its first field, the
#: expiry, is kept), ``eid``, ``l`` and ``rc``; and the usual names of a signature or a token —
#: (:func:`redact_signed`). Matched in any case.
SIGNED_QUERY_KEYS = (
    "Signature",
    "Key-Pair-Id",
    "Policy",
    "auth_key",
    "eid",
    "l",
    "rc",
    "sig",
    "sign",
    "token",
    "X-Amz-Signature",
    "X-Amz-Credential",
    "X-Amz-Security-Token",
)
#: A query separator — ``?``, ``&``, ``#`` or ``;`` — as a page or an address writes it here:
#: plain (``;`` also ends an HTML entity, ``&#38;``, ``&#x26;``), ``&amp;``, JSON's ``\\u0026``
#: (``\\u003f``, ``\\u0023``, ``\\u003b``), JavaScript's ``\\x26`` (…), percent-encoded once
#: (``%26``, ``%3F``, ``%23``, ``%3B``: an address inside another one's query) or twice
#: (``%2526``, …). Matched in any case.
_SEPARATOR = r"(?:[?&#;]|&amp;|\\(?:u00|x)(?:26|3f|23|3b)|%(?:25)?(?:26|3f|23|3b))"
#: ``=`` in these spellings: plain, percent-encoded once or twice (``%3D``, ``%253D``), JSON's
#: ``\\u003d``, JavaScript's ``\\x3d``, the HTML entities ``&#61;`` and ``&#x3d;``.
_EQUALS = r"(?:=|%(?:25)?3d|\\(?:u00|x)3d|&#0*61;|&#x0*3d;)"
#: A signed key's value wherever the key follows a query separator (any spelling of
#: :data:`_SEPARATOR`) or starts the text, and ``=`` (any spelling of :data:`_EQUALS`): the
#: redaction fails closed, whatever the address around it looks like or whether one was found at
#: all. The value ends at ``&``, ``#``, an escaped ``&`` or ``#`` (``%26``, ``%23``), a space, a
#: quote, ``<``, ``>`` or a backslash that is no escaped slash (any other spelling of a separator
#: stays in the value, blanked with it: a key after it is lost, never a value kept). Not after
#: any character at all: in a page's scripts ``l=`` and ``rc=`` are variables (``var l=…``).
_SIGNED_RE = re.compile(
    r"(?P<head>(?:^|" + _SEPARATOR + r")"
    r"(?P<key>"
    + "|".join(re.escape(key.lower()) for key in SIGNED_QUERY_KEYS)
    + r")"
    + _EQUALS
    + r")(?P<value>(?:\\/|(?!%26|%23)[^\s\"'<>&#\\])+)",
    re.IGNORECASE,
)
#: The signed key whose value's first ``-`` field (the expiry) is kept.
_EXPIRY_FIELD_KEY = "auth_key"
#: Cloudflare's request id in the passive script's relative address (``…/main.js?ray=…``), its
#: analytics beacon's path and integrity hash: blanked as the first-hand fixtures were.
_CLOUDFLARE_RE = re.compile(r"([?&]ray=|beacon\.min\.js/|integrity=[\"']sha[0-9]{3}-)[^\s\"'&\\]+")
#: Per-request tokens in a page's text: Cloudflare's ``__CF$cv$params`` object keys (``r``, ``t``,
#: ``u``, ``ut``) and any key named like a token, a session, a secret or a password.
_TOKEN_VALUE_RE = re.compile(
    r"""(?P<key>(?<![\w$])(?:(?:r|t|u|ut)\s*:|["']?(?:token|csrf\w*|session\w*|secret|password)"""
    r"""["']?\s*[:=])\s*)(?P<quote>["'])(?P<value>[^"']*)(?P=quote)""",
    re.IGNORECASE,
)


class SiteDiscovery:
    """Resolve a site's drama from its one page (see the module's docstring). ``transport`` makes
    the network layer from the test origin map (``DiscoveryOptions.site_base_urls``); ``sleep``
    and ``rng`` pace the read — tests inject fakes, nothing here waits for real in a test."""

    def __init__(
        self,
        transport: TransportFactory | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self._transport = transport if transport is not None else transport_for
        self._sleep = sleep
        self._rng = rng if rng is not None else random.Random()

    def discover(self, ref: SeriesRef, options: DiscoveryOptions) -> Series:
        site = site_of_series(ref.series_id)
        if site is None:
            raise DiscoveryError(f"{ref.series_id} is no drama of a site DramaFetch reads")
        url = site.listing_url(ref)
        pause = page_pause_s(options.page_delay_s, self._rng)
        if pause > 0:
            log.debug("pausing %.2f s before %s's drama page", pause, site.name)
            self._sleep(pause)
        transport = self._transport(options.site_base_urls or None)
        try:
            answer = transport.page(url)
        except SiteNetError as exc:
            raise DiscoveryError(f"could not read {site.name}'s drama page: {exc}") from None
        if options.dump_dir is not None:
            dump_page(site, options.dump_dir, answer)
        refused = refusal(site, answer)
        if refused is not None:
            if refused.rate_limited:
                raise SiteRateLimitedError(refused.message, site.name)
            raise SiteBlockedError(refused.message, site.name)
        if answer.status != 200:
            raise DiscoveryError(f"{site.name} answered HTTP {answer.status} for the drama page")
        return site.parse_listing(ref, answer)


def _address_of(base: str) -> str:
    """The address a page's text writes, as the site means it: its escaped slashes plain, a
    protocol-relative one with the page's own scheme (https)."""
    address = base.replace("\\/", "/")
    return f"https:{address}" if address.startswith("//") else address


def redact_signed(text: str) -> str:
    """``text`` with the value of every signed key (:data:`SIGNED_QUERY_KEYS`, any case) blanked
    wherever the key follows a query separator (:data:`_SEPARATOR`: ``?``,
    ``&``, ``#``, ``;``, ``&amp;``, ``&#38;``, ``\\u0026``, ``\\x26``, ``%26``, ``%2526``, …, or
    the start of the text) and ``=`` (:data:`_EQUALS`: ``%3D``, ``\\u003d``, ``&#61;``, …):
    ``REDACTED``, ``auth_key``'s expiry kept (``1797511800-REDACTED``). What fails closed when no
    address was recognised, and after the media rule (a public value kept whole may hold a signed
    key)."""

    def blank(match: re.Match[str]) -> str:
        value = match.group("value")
        first = value.split("-", 1)[0]
        if match.group("key").lower() == _EXPIRY_FIELD_KEY and first.isascii() and first.isdigit():
            return f"{match.group('head')}{first}-REDACTED"
        return f"{match.group('head')}REDACTED"

    return _SIGNED_RE.sub(blank, text)


def redact_text(site: Site, text: str) -> str:
    """A page's text with every address's query values redacted by the site's rule (a media
    address keeps the site's public keys and expiry fields, any other nothing) — an address in any
    spelling (the scheme in any case or none, its slashes escaped) —, then every signed value left
    anywhere blanked (:func:`redact_signed`: the redaction fails closed) and every per-request
    token blanked; separators (``&``, ``&amp;``, ``\\u0026``) and keys stay."""

    def query(match: re.Match[str]) -> str:
        base = match.group("base")
        media = https_on(_address_of(base), site.media_hosts)
        keep = site.public_query_keys if media else ()
        first_field = site.expiry_query_keys if media else ()
        parts = _QUERY_SEPARATOR_RE.split(match.group("query"))
        for index in range(0, len(parts), 2):
            name, equals, value = parts[index].partition("=")
            if equals and value and name not in keep:
                first = value.split("-", 1)[0]
                expiry = name in first_field and first.isascii() and first.isdigit()
                parts[index] = f"{name}={first}-REDACTED" if expiry else f"{name}=REDACTED"
        return f"{base}?{''.join(parts)}"

    redacted = _CLOUDFLARE_RE.sub(r"\1REDACTED", _QUERY_IN_TEXT_RE.sub(query, text))
    redacted = redact_signed(redacted)
    return _TOKEN_VALUE_RE.sub(
        lambda match: f"{match.group('key')}{match.group('quote')}REDACTED{match.group('quote')}",
        redacted,
    )


def redact_data(site: Site, data: Any, depth: int = 0) -> Any:
    """A copy of the JSON a page carries for ``--dump-raw``: token-like keys blanked
    (``discovery.static.redact_payload``), every media address redacted by the site's own rule
    (``Site.redact_url``) and every other address's query values ``REDACTED`` — an address in any
    spelling (around spaces, its scheme in any case or none) —, a JSON-LD text row redacted as
    page text, and every signed value left in any string blanked, an address's included
    (:func:`redact_signed`: the redaction fails closed)."""
    if depth > 64:
        return "<too deep>"
    if isinstance(data, dict):
        return {
            key: redact_data(site, value, depth + 1) for key, value in redact_payload(data).items()
        }
    if isinstance(data, list):
        return [redact_data(site, value, depth + 1) for value in data]
    if not isinstance(data, str):
        return data
    candidate = data.strip()
    if "?" in candidate and _ADDRESS_RE.match(candidate):
        if https_on(_address_of(candidate), site.media_hosts):
            # the site's rule keeps a public value whole (``Expires``, ``br``): a signed key
            # written inside it (``Expires=1;Signature=…``, ``…%26Signature%3D…``) is blanked too
            return redact_signed(site.redact_url(candidate))
        return redact_signed(redact_query(candidate, ()))
    if data.startswith("T{"):
        return redact_text(site, data)
    return redact_signed(data)


def dump_page(site: Site, dump_dir: Path, answer: PageAnswer) -> None:
    """``--dump-raw``: ``page_url.txt`` (scheme, host and path), ``page.html`` (every address's
    query ``REDACTED``) and ``page.json`` (the page's data, redacted: :func:`redact_data`). A
    directory that cannot be written is logged, never a failure of the listing."""
    try:
        dump_dir.mkdir(parents=True, exist_ok=True)
        (dump_dir / "page_url.txt").write_text(
            f"{endpoint_of(answer.url)}\nHTTP {answer.status}\n", encoding="utf-8"
        )
        page = redact_text(site, site.dump_text(answer.text))
        (dump_dir / "page.html").write_text(page, encoding="utf-8")
        data = redact_data(site, site.page_data(answer.text))
        (dump_dir / "page.json").write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        log.warning("could not write the raw dump to %s: %s", dump_dir, exc.strerror or exc)
