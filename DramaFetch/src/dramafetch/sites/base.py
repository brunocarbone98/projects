"""The shared part of DramaFetch's site adapters (5.1.0: DramaBox and NetShort, free episodes only).

What an adapter takes and returns — a page's answer (:class:`PageAnswer`), an episode's media
(:class:`EpisodeMedia` with its :class:`MediaCandidate` list) —, THE gate every media candidate
passes before it is requested (:func:`check_media`), the refusal rule for a page
(:func:`refusal`), the listing's assembly (:func:`listing_series`: one episode per number, the
count check, the warnings), and the texts and constants both front ends share. The Chrome
extension's ``lib/sites/base.js`` mirrors this module function by function (camelCase), and the
parity tests run both over the same inputs. Pure: no I/O, no network, no clock (``now`` is given).

The rules (the owner's decisions of 2026-12-04, ``DramaFetch/CLAUDE.md``): free episodes only —
what the site plays to an anonymous visitor —; a lock anywhere wins, and an unknown flag is a
guessed lock (skipped, counted against completeness); no site gets ``unlocked`` in this release;
a locked episode is never requested, ``--include-locked`` or not; a candidate is requested only
when it is https on the site's video host, from the episode's own record (or, for DramaBox, its
entry of the list) and not about to expire.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from dramafetch.catalog import (
    LEFT_OUT_LATER,
    MAX_EXACT_INT,
    SKIP_NO_ID,
    SKIP_NO_NUMBER,
    Duplicate,
    catalog_warnings,
    missing_numbers,
)
from dramafetch.models import (
    MAX_EPISODE_NUMBER,
    Episode,
    ListingPage,
    ListingRecord,
    Series,
    SeriesRef,
    SkippedItem,
)

#: A signed media address that expires within this many seconds is never requested: the
#: episode's own record is read again first (DramaBox's drama page is cached by the site and was
#: seen serving addresses 2 h from expiry, and others already 68 h past it).
EXPIRY_MARGIN_S = 30 * 60
#: The media kinds an adapter may declare: progressive MP4 in 5.1.0 (DramaBox, NetShort); HLS
#: (ReelShort, GoodShort) needs a lossless TS -> MP4 remux and comes with 5.2.0.
MEDIA_KIND_MP4 = "mp4"
MEDIA_KINDS = (MEDIA_KIND_MP4,)
#: The longest duration an episode may announce (seconds); anything longer is junk, not a duration.
MAX_DURATION_S = 24 * 3600
#: Where an :class:`EpisodeMedia`'s candidates came from: the drama's list (DramaBox's entry),
#: the episode's own record (its own page), or nowhere yet (NetShort before its page is read).
SOURCE_LIST = "list"
SOURCE_RECORD = "record"
SOURCE_NONE = "none"
#: An episode's title (the sites' own titles are Chinese, ``第一集``, or null): ``Episode 3``.
EPISODE_TITLE_PREFIX = "Episode "

# -- the gate's reasons (texts: a refused candidate's message says which) -------------------------

#: The episode, or its record, is locked: nothing is requested.
GATE_LOCKED = "the episode is locked"
#: No candidate at all (the record has none, or has not been read yet).
GATE_NO_URL = "no play address"
#: Only an https address is ever requested.
GATE_NOT_HTTPS = "not an https address"
#: The address is not on the site's video host (``Site.media_hosts``).
GATE_FOREIGN_HOST = "not on the site's video host"
#: The address belongs to another record (a neighbour's, a catalogue entry's): never used.
GATE_NOT_OWN_RECORD = "not from the episode's own record"
#: The address names no expiry DramaFetch can read.
GATE_NO_EXPIRY = "no expiry in the address"
#: The address has expired.
GATE_EXPIRED = "expired"
#: The address expires within :data:`EXPIRY_MARGIN_S`.
GATE_EXPIRES_SOON = "expires within 30 minutes"
#: The reasons a fresh read of the episode's own record may cure, whatever the candidates came
#: from: an address about to expire (DramaBox's episode page is rendered per request, NetShort's
#: vouchers are issued again).
_STALE = frozenset({GATE_EXPIRED, GATE_EXPIRES_SOON})
#: ... and those it may cure only when the candidates did not come from that record already: no
#: address at all (no record read yet), an address without an expiry.
_UNREAD = frozenset({GATE_NO_URL, GATE_NO_EXPIRY})

# -- texts ----------------------------------------------------------------------------------------

#: A site episode's failure when the gate let no candidate through:
#: ``DramaBox gave no usable play address (expired)``.
NO_USABLE_URL_TEXT = "gave no usable play address"
#: The appendix of a locked episode's message when the site itself says so.
WATCH_IN_APP_TEXT = "watch it in the {site} app"
#: What a locked site episode's row adds under ``--include-locked`` / **Also ask for locked
#: episodes**: nothing is ever asked of a site for an episode it does not play to a visitor.
NEVER_ASKED_TEXT = "DramaFetch never asks {site} for a locked episode"

_DECIMAL_RE = re.compile(r"^[0-9]{1,9}(?:\.[0-9]{1,9})?$")
_ID_RE = re.compile(r"^[0-9A-Za-z_-]{1,64}$")
#: A C0 control, a space or DEL (U+0000-U+0020, U+007F): a browser trims a C0 control or a space
#: from both ends of an address and drops a tab or a newline anywhere (the WHATWG URL parser,
#: Chrome's), so a name ending in one is another name to it — ``..`` + U+0001 is ``..``, and the
#: drama page of ``…/41000102010/..`` + U+0001 the site's ``/drama/``. No page address holds one
#: as written: a name the site writes is percent-encoded (``dramabox.slug_text``).
_CONTROL = r"[\x00-\x20\x7f]"
_CONTROL_RE = re.compile(_CONTROL)
#: What makes an address's path another path to a browser or a server than the one written: ``\\``
#: (a browser reads it as ``/``), a percent-escaped ``.``, ``/`` or ``\\`` (``%2E``, ``%2F``,
#: ``%5C``, any case: a browser resolves ``%2e%2e`` as ``..``, a server may decode the others
#: before it routes) and a C0 control, a space or DEL (:data:`_CONTROL`). With the dot segments
#: (``.``, ``..``), :func:`plain_path` refuses them.
_UNPLAIN_RE = re.compile(rf"\\|%(?:2[eEfF]|5[cC])|{_CONTROL}")
#: A query or a fragment holds no whitespace and no other supported site's address: two links on
#: one line are refused, never read as the first one with the second hidden in its query (the
#: rule TikTok's links follow, ``urls._TAIL``, over every site DramaFetch reads).
TAIL = r"/?(?:[?#](?:(?!(?:tiktok|dramabox|dramaboxdb|netshort)\.com/)\S)*)?$"


@dataclass(frozen=True)
class PageAnswer:
    """A page a site answered: its HTTP ``status``, the final ``url`` (after at most one
    same-origin redirect; the site's real origin, also when a test origin map served it) and its
    ``text``. Never a header, never a cookie."""

    status: int
    url: str
    text: str


@dataclass(frozen=True)
class MediaCandidate:
    """A media address an adapter read: the ``url`` as the site gave it, its expiry (Unix seconds,
    None when it names none) and the record it came from — its id and its episode number —, which
    the gate holds against the episode (a neighbour's address is never used)."""

    url: str
    expires_at: int | None
    record_id: str | None
    record_number: int | None


@dataclass(frozen=True)
class EpisodeMedia:
    """What an adapter read of one episode (``parse_episode``): its ``access`` (``free`` or
    ``locked`` — a lock anywhere wins) with the lock ``hints``, the ``candidates`` in order, the
    ``cover_url`` and ``duration_s`` it gives, where they came from (``source``:
    :data:`SOURCE_LIST`, :data:`SOURCE_RECORD`, :data:`SOURCE_NONE`) and, when the record is not
    the episode's own or unreadable, the ``problem`` (then nothing is requested)."""

    access: str
    hints: tuple[str, ...] = ()
    candidates: tuple[MediaCandidate, ...] = ()
    cover_url: str | None = None
    duration_s: int | None = None
    source: str = SOURCE_NONE
    problem: str | None = None


@dataclass(frozen=True)
class MediaCheck:
    """The gate's answer (:func:`check_media`): the ``urls`` it lets through, in order; when none,
    the ``reason`` (one of the ``GATE_*`` texts) of the first candidate it refused, and whether a
    fresh read of the episode's own record may cure it (``refresh``: an address about to expire,
    or no record read yet)."""

    urls: tuple[str, ...]
    reason: str | None
    refresh: bool


@dataclass(frozen=True)
class Refusal:
    """A page answer that is the site refusing (:func:`refusal`): a stop, and the 30-minute
    cooldown; ``rate_limited`` for an HTTP 429, else a block (HTTP 403, a block page, a human
    check). ``message`` is printable: the site's name, the status, what to do."""

    rate_limited: bool
    message: str


@dataclass(frozen=True)
class Site:
    """One site's adapter: its constants and its pure functions (the extension's
    ``lib/sites/<key>.js`` exports the same, camelCase).

    ``key`` is the site in series ids (``dramabox``), ``name`` the name in texts (``DramaBox``),
    ``origin`` where its pages are read — every page, whatever host its link names. ``link_hosts``
    are the hosts whose links it accepts (a link on any of them is read on ``origin``: only
    ``origin``'s host is ever asked); ``media_hosts`` the only hosts a video comes from;
    ``cover_hosts`` the only hosts a cover comes from — ``origin``'s host and these two are the
    Chrome extension's host permissions for the site (:attr:`host_permissions`; another host of its
    links is never asked, so it gets none).
    ``refusal_statuses`` are the page statuses (besides 429) that are a refusal,
    ``refusal_markers`` (lower case) the words of a block page or a human check, looked for only
    in a page without ``data_marker`` — the mark of a page that holds the drama's data, which is
    never a block page whatever its words.
    ``public_query_keys`` are the query keys ``--dump-raw`` keeps of a media address (every other
    value is ``REDACTED``), ``expiry_query_keys`` those of which it keeps the first ``-`` field
    (NetShort's ``auth_key``: its expiry).

    The functions: ``parse_url(text)`` -> a :class:`SeriesRef` or None; ``listing_url(ref)`` -> the
    ONE page the listing reads; ``parse_listing(ref, answer)`` -> the :class:`Series` (raises
    ``DiscoveryError`` for a page that is not the drama's); ``record_url(episode)`` -> the
    episode's own page, or None; ``parse_episode(episode, answer)`` -> its :class:`EpisodeMedia`
    from that page — or, with no answer, from what the listing holds; ``page_data(text)`` -> the
    data a page carries, as JSON (for ``--dump-raw``); ``redact_url(url)`` -> the address with
    every signed query value ``REDACTED``; ``dump_text(text)`` -> the page with every address in
    one piece (NetShort's flight pushes, which may cut one in two, joined into one push), for
    ``--dump-raw`` to redact.
    """

    key: str
    name: str
    origin: str
    link_hosts: tuple[str, ...]
    media_hosts: tuple[str, ...]
    cover_hosts: tuple[str, ...]
    media_kind: str
    refusal_statuses: tuple[int, ...]
    refusal_markers: tuple[str, ...]
    data_marker: str
    public_query_keys: tuple[str, ...]
    expiry_query_keys: tuple[str, ...]
    link_example: str
    parse_url: Callable[[str], SeriesRef | None]
    listing_url: Callable[[SeriesRef], str]
    parse_listing: Callable[[SeriesRef, PageAnswer], Series]
    record_url: Callable[[Episode], str | None]
    parse_episode: Callable[[Episode, PageAnswer | None], EpisodeMedia]
    page_data: Callable[[str], Any]
    redact_url: Callable[[str], str]
    dump_text: Callable[[str], str]

    @property
    def host_permissions(self) -> tuple[str, ...]:
        """``https://<host>/*`` for every host the site is read from: the one its pages are read
        on (``origin``'s — never a host only its links name), its videos', its covers' — exactly
        the Chrome extension's host permissions for it."""
        hosts = [url_host(self.origin), *self.media_hosts, *self.cover_hosts]
        return tuple(f"https://{host}/*" for host in dict.fromkeys(hosts))


# -- small pure readers (the extension's base.js has each one) ----------------------------------


def episode_title(number: int) -> str:
    """``Episode 3``: a site episode's title (the sites' own are Chinese or null)."""
    return f"{EPISODE_TITLE_PREFIX}{number}"


def id_text(value: Any) -> str | None:
    """An id as text: a string of letters, digits, ``_`` or ``-`` (at most 64), or a whole number
    within JavaScript's exact range — an int, or a whole float (``1.0``, which JavaScript cannot
    tell from ``1``: :func:`count_of`); anything else (a bool, a fraction, an empty or odd string)
    is None — ids go into page addresses."""
    if isinstance(value, str):
        return value if _ID_RE.fullmatch(value) else None
    whole = count_of(value)
    return str(whole) if whole is not None else None


def count_of(value: Any) -> int | None:
    """A whole number from 0 to JavaScript's exact range (an int, or a whole float — what
    JavaScript cannot tell apart); a bool, a string or anything else is None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= MAX_EXACT_INT else None
    if isinstance(value, float) and math.isfinite(value) and value == int(value):
        whole = int(value)
        return whole if 0 <= whole <= MAX_EXACT_INT else None
    return None


def text_of(value: Any) -> str | None:
    """A string with something in it, stripped; anything else is None."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def whole_seconds(value: Any) -> int | None:
    """A duration in seconds — a number, or a decimal string such as NetShort's ``"234.382"`` —
    rounded half up to whole seconds (``floor(x + 0.5)``, the same in both front ends); None for
    anything else, a negative value or one past :data:`MAX_DURATION_S` (an integer too large for
    any float included: JSON can hold one, JavaScript reads it as Infinity)."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):  # whole already, and never turned into a float it may not fit
        return value if 0 <= value <= MAX_DURATION_S else None
    if isinstance(value, float) or (isinstance(value, str) and _DECIMAL_RE.fullmatch(value)):
        seconds = float(value)
    else:
        return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    whole = math.floor(seconds + 0.5)
    return whole if whole <= MAX_DURATION_S else None


def ms_seconds(value: Any) -> int | None:
    """Milliseconds (DramaBox's ``duration``, a whole number) as whole seconds, half up."""
    ms = count_of(value)
    if ms is None:
        return None
    seconds = (ms + 500) // 1000
    return seconds if seconds <= MAX_DURATION_S else None


def url_host(url: str) -> str:
    """The host of an address, the only part of a signed address a message may name."""
    try:
        return (urlsplit(url).hostname or "").lower() or "unknown host"
    except ValueError:
        return "unknown host"


def https_on(url: Any, hosts: tuple[str, ...]) -> bool:
    """Whether ``url`` is an https address on one of ``hosts`` (no user, no other port)."""
    if not isinstance(url, str):
        return False
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and (parts.hostname or "").lower() in hosts
        and parts.username is None
        and parts.password is None
        and port in (None, 443)
    )


def query_value(url: str, key: str) -> str | None:
    """The first value of ``key`` in the address's query, as written (no decoding); None when the
    query does not hold it."""
    query = url.split("#", 1)[0].partition("?")[2]
    for pair in query.split("&"):
        name, equals, value = pair.partition("=")
        if equals and name == key:
            return value
    return None


def redact_query(url: str, keep: tuple[str, ...], keep_first_field: tuple[str, ...] = ()) -> str:
    """The address with the value of every query key outside ``keep`` replaced by ``REDACTED``
    (the order and the keys stay; a fragment becomes ``#REDACTED``) — except that a key of
    ``keep_first_field`` keeps the first ``-`` field of its value when it is digits (NetShort's
    ``auth_key`` keeps its expiry: ``1797511800-REDACTED``): what ``--dump-raw`` may write of a
    signed address."""
    base, mark, rest = url.partition("?")
    if not mark:
        base, hash_mark, _ = url.partition("#")
        return f"{base}#REDACTED" if hash_mark else url
    query, hash_mark, _ = rest.partition("#")
    pairs = []
    for pair in query.split("&"):
        name, equals, value = pair.partition("=")
        if equals and value and name not in keep:
            first = value.split("-", 1)[0]
            if name in keep_first_field and first.isascii() and first.isdigit():
                value = f"{first}-REDACTED"
            else:
                value = "REDACTED"
        pairs.append(f"{name}{equals}{value}")
    tail = "#REDACTED" if hash_mark else ""
    return f"{base}?{'&'.join(pairs)}{tail}"


def page_path_url(origin: str, path: str) -> str:
    """``origin`` + ``path`` (a path that starts with ``/``)."""
    return origin.rstrip("/") + path


# -- plain page addresses ------------------------------------------------------------------------


def plain_path(path: str) -> bool:
    """Whether an address's path reads the same to DramaFetch, a browser and a server: no ``\\``,
    no ``%2E``, ``%2F`` or ``%5C`` (any case), no C0 control, space or DEL and no dot segment
    (``.``, ``..``) — a browser reads ``\\`` as ``/``, trims a C0 control or a space from the end
    of an address (``..`` + U+0001 is ``..`` to it) and resolves the dot segments (``%2e%2e`` too),
    a server may decode the escapes before it routes."""
    return _UNPLAIN_RE.search(path) is None and not any(
        segment in (".", "..") for segment in path.split("/")
    )


def plain_slug(slug: str) -> bool:
    """Whether a link's name of the drama (its slug) may go into a page address as a segment of
    its own: one :func:`plain_path` segment (no ``/``). The sites' own names hold letters of any
    script, digits, ``-``, ``$`` and escapes of letters: all plain."""
    return "/" not in slug and plain_path(slug)


def plain_page_url(url: str) -> bool:
    """Whether a page address is the page it names: no ``\\`` and no C0 control, space or DEL
    before its query (``urlsplit`` drops a tab or a newline, as a browser does: the address as
    written is checked too) and a :func:`plain_path`. A page address that is not plain is never
    requested (``sites.net``, the extension's ``app/sitediscovery.js``): it would be another path
    of the site than the one built (DramaBox's bot trap ``/server_api/honey``, a locked episode's
    page, NetShort's ``/full-episodes/`` list, DramaBox's ``/drama/``)."""
    head = url.split("#", 1)[0].split("?", 1)[0]
    try:
        path = urlsplit(head).path
    except ValueError:
        return False
    return "\\" not in head and _CONTROL_RE.search(head) is None and plain_path(path)


def plain_link(link: str, slug: str) -> bool:
    """Whether a link the adapter matched may name a drama: its address and the name it gives the
    drama are plain (:func:`plain_page_url`, :func:`plain_slug`) — else it is no drama link."""
    return plain_page_url(link) and plain_slug(slug)


def not_plain_text(url: str) -> str:
    """Why a page address is never requested: ``the page address on www.dramabox.com is not one
    plain path; nothing was requested``."""
    return f"the page address on {url_host(url)} is not one plain path; nothing was requested"


# -- the gate ------------------------------------------------------------------------------------


def check_media(site: Site, episode: Episode, media: EpisodeMedia, now: float) -> MediaCheck:
    """THE gate every media candidate passes before it is requested (both front ends: the
    extension's ``checkMedia``, parity-tested): a lock anywhere wins — the episode's access from
    the listing and its media's access from the record must both be ``free`` (no site gets
    ``unlocked`` in this release) —; then each candidate must be https on one of the site's
    ``media_hosts`` (no user, no other port), come from the episode's OWN record (its id and its
    number: a neighbour's or a catalogue entry's address is never used) and expire later than
    ``now`` + :data:`EXPIRY_MARGIN_S` (an address without an expiry is never requested either).
    Returns the addresses it lets through, in order; with none, why the first one was refused and
    whether reading the episode's own record (again) may cure it: an address about to expire, or —
    when the candidates did not come from that record — no address or no expiry. (How often it is
    read is the downloader's rule: the read the episode needs, and at most one more.) A ``problem``
    of the media (a record that is not the episode's own) is the reason, and nothing cures it."""
    if media.problem is not None:
        return MediaCheck((), media.problem, False)
    if episode.access != "free" or media.access != "free":
        return MediaCheck((), GATE_LOCKED, False)
    if not media.candidates:
        return MediaCheck((), GATE_NO_URL, media.source != SOURCE_RECORD)
    urls: list[str] = []
    first: str | None = None
    for candidate in media.candidates:
        reason = candidate_problem(site, episode, candidate, now)
        if reason is None:
            if candidate.url not in urls:
                urls.append(candidate.url)
        elif first is None:
            first = reason
    if urls:
        return MediaCheck(tuple(urls), None, False)
    refresh = first in _STALE or (first in _UNREAD and media.source != SOURCE_RECORD)
    return MediaCheck((), first, refresh)


def candidate_problem(
    site: Site, episode: Episode, candidate: MediaCandidate, now: float
) -> str | None:
    """Why the gate refuses one candidate (a ``GATE_*`` text), or None: in this order, not https
    or not on the site's video host, not the episode's own record, no expiry, expired, expiring
    within :data:`EXPIRY_MARGIN_S`."""
    try:
        scheme = urlsplit(candidate.url).scheme
    except ValueError:
        scheme = ""
    if scheme != "https":
        return GATE_NOT_HTTPS
    if not https_on(candidate.url, site.media_hosts):
        return GATE_FOREIGN_HOST
    if candidate.record_id != episode.item_id or candidate.record_number != episode.number:
        return GATE_NOT_OWN_RECORD
    if candidate.expires_at is None:
        return GATE_NO_EXPIRY
    if candidate.expires_at <= now:
        return GATE_EXPIRED
    if candidate.expires_at < now + EXPIRY_MARGIN_S:
        return GATE_EXPIRES_SOON
    return None


def no_usable_url_text(site: Site, reason: str) -> str:
    """``DramaBox gave no usable play address (expired)``."""
    return f"{site.name} {NO_USABLE_URL_TEXT} ({reason})"


def unavailable_text(site: Site) -> str:
    """The start of a site episode's failure when its addresses were refused (403/404/410 even
    after a fresh read of its own page) or served no video: ``DramaBox did not serve the
    episode`` — then ``(HTTP 403 from <host>)``."""
    return f"{site.name} did not serve the episode"


def locked_in_record_text(site: Site, hints: tuple[str, ...]) -> str:
    """A free episode whose own page says it is locked: ``DramaBox marks the episode locked in its
    own page (unlock=false)`` — nothing is requested."""
    listed = "; ".join(hints) or "locked"
    return f"{site.name} marks the episode locked in its own page ({listed})"


def media_rate_limited_text(site: Site) -> str:
    """An HTTP 429 from a site's video or image host: a stop, and the cooldown."""
    return (
        f"rate limited (HTTP 429) by {site.name}'s video server: wait 30-60 minutes before "
        "trying again"
    )


def page_status_text(site: Site, status: int) -> str:
    """An episode's own page answered with a status that is no refusal: ``DramaBox answered HTTP
    404 for the episode's page``."""
    return f"{site.name} answered HTTP {status} for the episode's page"


def cover_host_text(site: Site) -> str:
    """A cover address that is not on the site's image hosts: never requested."""
    return f"; cover: not on {site.name}'s image host"


# -- a page's refusal ----------------------------------------------------------------------------


def rate_limited_text(site: Site) -> str:
    """The message of an HTTP 429 from a site's page."""
    return (
        f"{site.name} is rate-limiting this address (HTTP 429): wait 30-60 minutes before trying "
        "again"
    )


def refused_text(site: Site, status: int) -> str:
    """The message of a page the site refused (HTTP 403, NetShort's 503)."""
    return f"{site.name} refused the page (HTTP {status}): wait 30-60 minutes before trying again"


def block_page_text(site: Site) -> str:
    """The message of a block page or a human check in place of a page."""
    return (
        f"{site.name} answered with a block page or a human check, which DramaFetch never "
        "solves: wait 30-60 minutes before trying again"
    )


def refusal(site: Site, answer: PageAnswer) -> Refusal | None:
    """Whether a page answer is the site refusing: HTTP 429 (rate limited); a status of
    ``site.refusal_statuses`` (403; NetShort's 503 too); or, in a page that does not hold the
    drama's data (``site.data_marker``), one of ``site.refusal_markers`` — CloudFront's ``Request
    blocked``, a captcha, Cloudflare's interstitial (``Just a moment...``, ``_cf_chl_opt``) — but
    never a word of an ordinary page (NetShort's pages all carry Cloudflare's passive
    ``challenge-platform`` script; that is no marker). Each is a stop and the 30-minute cooldown.
    Pure; None for an ordinary answer, whatever its status."""
    if answer.status == 429:
        return Refusal(True, rate_limited_text(site))
    if answer.status in site.refusal_statuses:
        return Refusal(False, refused_text(site, answer.status))
    if site.data_marker not in answer.text:
        lowered = answer.text.lower()
        if any(marker in lowered for marker in site.refusal_markers):
            return Refusal(False, block_page_text(site))
    return None


# -- the listing ---------------------------------------------------------------------------------


def listing_series(
    site: Site,
    ref: SeriesRef,
    *,
    name: str | None,
    total: int | None,
    episodes: list[Episode],
    skipped: list[SkippedItem],
    warnings: list[str],
    endpoint: str,
    items: int,
) -> Series:
    """The :class:`Series` of a site's listing, from its episodes in the order the site listed
    them (an item repeated by id already dropped) and the items it could not read: one episode per
    number — the first listed; each other one is said (``duplicate episode number 3: item X left
    out (listed later), item Y kept``) —, the count check against the site's own count
    (``catalog.count_check`` / ``missing_numbers``: what the list certainly lacks), the listing's
    warnings in the order ``catalog.catalog_warnings`` gives them, named after the site (``DramaBox
    announces 48 episodes, 6 listed``) after the adapter's own ``warnings``, and the one page read
    (``ListingPage`` kind ``embedded``; ``endpoint`` without a query)."""
    kept: dict[int, Episode] = {}
    duplicates: list[Duplicate] = []
    for episode in episodes:
        first = kept.get(episode.number)
        if first is None:
            kept[episode.number] = episode
        else:
            duplicates.append(Duplicate(episode.number, first, episode, LEFT_OUT_LATER))
    merged = [kept[number] for number in sorted(kept)]
    items_received = len(episodes) + len(skipped)
    numbers = [episode.number for episode in merged]
    all_warnings = [
        *warnings,
        *catalog_warnings(
            merged,
            total,
            duplicates=duplicates,
            skipped=skipped,
            items_received=items_received,
            source=site.name,
        ),
    ]
    return Series(
        series_id=ref.series_id,
        name=name,
        episodes=merged,
        total_hint=total if total is not None and total > 0 else None,
        warnings=all_warnings,
        skipped_items=list(skipped),
        items_received=items_received,
        missing_numbers=missing_numbers(
            numbers,
            total if total is not None and total > 0 else None,
            items_received,
            limit=MAX_EPISODE_NUMBER,
        ),
        early_end=None,
        listing=ListingRecord(
            endpoint=endpoint,
            pages=[
                ListingPage(
                    "embedded",
                    None,
                    None,
                    listed=True,
                    items=items,
                    numbers=tuple(episode.number for episode in episodes),
                    has_more=False,
                    cursor=None,
                )
            ],
        ),
    )


def skipped_no_id() -> SkippedItem:
    """An entry the site listed without a usable id."""
    return SkippedItem(SKIP_NO_ID)


def skipped_no_number(item_id: str) -> SkippedItem:
    """An entry the site listed without a usable episode number."""
    return SkippedItem(SKIP_NO_NUMBER, item_id)


def endpoint_of(url: str) -> str:
    """Scheme, host and path of an address — never its query (``ListingRecord.endpoint``)."""
    return url.split("#", 1)[0].split("?", 1)[0]


# -- locked episodes -----------------------------------------------------------------------------


def locked_message(site: Site, episode: Episode, *, include_locked: bool = False) -> str:
    """The row of a locked site episode, made without a request: ``looks locked: unlock=false —
    watch it in the DramaBox app`` when the site itself says so (``looks locked: unlock unknown``
    for a guessed lock); under ``--include-locked`` it adds that DramaFetch never asks the site for
    a locked episode."""
    hints = "; ".join(episode.lock_hints)
    message = f"looks locked: {hints}" if hints else "looks locked"
    if not episode.guessed_lock:
        message += " — " + WATCH_IN_APP_TEXT.format(site=site.name)
    if include_locked:
        message += "; " + NEVER_ASKED_TEXT.format(site=site.name)
    return message
