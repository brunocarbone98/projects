"""DramaBox (www.dramabox.com), free episodes only: the pure adapter (5.1.0).

The facts, verified first-hand on 2026-12-04 as an anonymous visitor (15 requests, no wall met):

- The drama page ``https://www.dramabox.com[/<locale>]/drama/<bookId>/<bookNameEn>`` is a Next.js
  page the site caches (``s-maxage=900, stale-while-revalidate``) whose ``<script
  id="__NEXT_DATA__" type="application/json">`` holds the WHOLE list: ``page``
  ``/drama/[bookId]/[bookNameEn]``; ``props.pageProps.bookInfo`` (``bookId`` — a string —,
  ``bookName``, ``bookNameEn`` — the slug —, ``chapterCount``, ``cover``); ``sourceBookId``; and
  ``chapterList``, one entry per episode: ``id``, ``index`` (0-based; ``indexStr`` is ``"001"``…),
  ``unlock`` (true: free, with an ``mp4`` on ``hwvideoseo.dramaboxdb.com`` — a CloudFront address
  signed until its ``Expires``, 23-24 h from its generation —; false: locked, no ``mp4`` at all),
  ``duration`` (milliseconds: the MP4's ``mvhd`` exactly) and ``cover`` (a 100x135 thumbnail on
  ``thwztvideo.dramaboxdb.com`` by its ``@w=100&h=135`` resize suffix; without it, the 1080x1920
  original JPEG). ``chapterPrice`` is 0 on free and locked entries alike, ``name`` is Chinese
  (``第一集``), ``recommends`` are other dramas: none is read. The ``/es/`` page served the English
  book (``locale`` ``es``, ``languages`` ``["en"]``): the link's locale prefix is kept as given.
- Being cached, the drama page can carry addresses close to their expiry (2.26 h) or long past it
  (67.8 h): an address's ``Expires`` alone decides. The episode page
  ``…/video/<bookId>_<bookNameEn>/<chapterId>_Episode-<n>`` (``page`` ``/video/[bookId]/
  [chapterId]``, ``pageProps.chapterId``, the same full ``chapterList``) is rendered per request:
  the fresh source of a free episode's address. A slugless drama link is answered with one
  same-origin 301 to the slug address; ``https://dramabox.com/…`` with a 301 to ``www``.
- ``www.dramaboxdb.com``'s ``/movie/<bookId>/…`` and ``/ep/<bookId>_<slug>/…`` pages are the same
  books: such a link is read as the www.dramabox.com drama page of its book id (no dramaboxdb.com
  request).
- The media needs no Referer and no cookie (the bytes are the same with the site's Referer); the
  MP4 is faststart (``ftyp``, ``moov``), plain ``avc1`` / ``mp4a``: no ``encv``/``enca``/``pssh``.
  CloudFront answers an expired or bad signature with 403 AccessDenied — "not this address",
  never a cooldown.

Never read or requested: ``/server_api/*`` (a signed API; ``/server_api/honey`` is a bot trap),
``freeSource`` (a preview of a locked episode), ``m3u8Url`` (dramaboxdb.com's HLS), a locked
episode's page or address, a re-signed or guessed address.
"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote

from dramafetch.catalog import NO_PLAY_ADDRESS
from dramafetch.errors import DiscoveryError
from dramafetch.models import Episode, Series, SeriesRef, series_key, site_id_of
from dramafetch.sites.base import (
    MEDIA_KIND_MP4,
    SOURCE_LIST,
    SOURCE_RECORD,
    TAIL,
    EpisodeMedia,
    MediaCandidate,
    PageAnswer,
    Site,
    count_of,
    endpoint_of,
    episode_title,
    https_on,
    id_text,
    listing_series,
    ms_seconds,
    plain_link,
    query_value,
    redact_query,
    skipped_no_id,
    skipped_no_number,
    text_of,
)

KEY = "dramabox"
NAME = "DramaBox"
ORIGIN = "https://www.dramabox.com"
#: The hosts of DramaBox's pages (a link on the apex is read on www, the only one ever asked).
PAGE_HOSTS = ("www.dramabox.com", "dramabox.com")
#: The hosts whose links it accepts: DramaBox's, and dramaboxdb.com's twin pages (read as the
#: www.dramabox.com drama page of their book id).
LINK_HOSTS = (*PAGE_HOSTS, "www.dramaboxdb.com", "dramaboxdb.com")
#: The only host a video comes from.
MEDIA_HOSTS = ("hwvideoseo.dramaboxdb.com",)
#: The only hosts a cover comes from: the episode's (``thwztvideo``) and the drama's
#: (``thwztchapter``).
COVER_HOSTS = ("thwztvideo.dramaboxdb.com", "thwztchapter.dramaboxdb.com")
#: ``__NEXT_DATA__.page`` of the drama page and of an episode's own page.
DRAMA_PAGE = "/drama/[bookId]/[bookNameEn]"
EPISODE_PAGE = "/video/[bookId]/[chapterId]"
#: The query key of a media address that names its expiry (CloudFront's canned policy).
EXPIRES_KEY = "Expires"
#: The lock hints: the site's own flag, an entry whose flag says nothing usable (a guessed lock),
#: a free entry without an address on the video host (a guessed lock too).
LOCKED_HINT = "unlock=false"
UNKNOWN_HINT = "unlock unknown"
FOREIGN_HINT = f"play address not on {MEDIA_HOSTS[0]}"
NO_URL_HINT = NO_PLAY_ADDRESS
#: Page statuses (besides 429) that are a refusal, and the words of CloudFront's block page or a
#: human check — looked for only in a page without the drama's data (``__NEXT_DATA__``); none of
#: them is in any ordinary page seen (drama, episode, dramaboxdb pages).
REFUSAL_STATUSES = (403,)
REFUSAL_MARKERS = (
    "request blocked",
    "could not be satisfied",
    "captcha",
    "awswaf",
    "verify you are human",
    "access denied",
)
DATA_MARKER = "__NEXT_DATA__"
#: What ``--dump-raw`` keeps of a media address's query (its expiry; ``Signature`` and
#: ``Key-Pair-Id`` are ``REDACTED``).
PUBLIC_QUERY_KEYS = (EXPIRES_KEY,)
LINK_EXAMPLE = (
    "https://www.dramabox.com/drama/<book id>/<name> (or an episode's …/video/<book id>_<name>/… "
    "link)"
)
#: What the page says when it is no drama page DramaFetch can read.
NO_DATA_MESSAGE = f"{NAME}'s page holds no episode list DramaFetch can read"

_LOCALE = r"(?:/(?P<locale>[a-z]{2}(?:[A-Z][a-z]{3})?))?"
_BOOK = r"(?P<id>[0-9]{6,20})"
_SLUG = r"(?P<slug>[^/?#\s]+)"
DRAMA_RE = re.compile(
    rf"^https?://(?:www\.)?dramabox\.com{_LOCALE}/drama/{_BOOK}(?:/{_SLUG})?{TAIL}",
    re.IGNORECASE,
)
VIDEO_RE = re.compile(
    rf"^https?://(?:www\.)?dramabox\.com{_LOCALE}/video/{_BOOK}_{_SLUG}"
    rf"/(?P<chapter>[0-9]{{1,20}})_Episode-(?P<n>[0-9]{{1,4}}){TAIL}",
    re.IGNORECASE,
)
DB_MOVIE_RE = re.compile(
    rf"^https?://(?:www\.)?dramaboxdb\.com{_LOCALE}/movie/{_BOOK}(?:/[^/?#\s]+)?{TAIL}",
    re.IGNORECASE,
)
DB_EP_RE = re.compile(
    rf"^https?://(?:www\.)?dramaboxdb\.com{_LOCALE}/ep/{_BOOK}_[^/?#\s]+"
    rf"/[0-9]{{1,20}}_Episode-(?P<n>[0-9]{{1,4}}){TAIL}",
    re.IGNORECASE,
)
NEXT_DATA_RE = re.compile(
    r"<script\b[^>]*\bid=[\"']__NEXT_DATA__[\"'][^>]*>(?P<json>.*?)</script>", re.DOTALL
)
#: The resize directive at the end of a cover address (``…jpg@w=100&h=135``): not access, an
#: image size; without it the address is the original image.
RESIZE_SUFFIX_RE = re.compile(r"@w=[0-9]{1,5}&h=[0-9]{1,5}$")
#: What an episode page's address keeps of ``bookNameEn`` as written: the characters a path segment
#: may hold (RFC 3986 ``pchar``: letters, digits, ``-._~``, ``!$&'()*+,;=``, ``:``, ``@`` — the
#: site's own names hold ``$``: ``…-5000$-Made-Me-the-Richest-Man``, linked raw); any other is
#: percent-encoded as UTF-8, ``%`` included, so that a name never leaves its segment.
SLUG_SAFE = "-._~!$&'()*+,;=:@"
#: The longest ``bookNameEn`` put into an address (characters).
MAX_SLUG_LENGTH = 200


def parse_url(text: str) -> SeriesRef | None:
    """The drama a DramaBox link names, or None: ``https://(www.)dramabox.com[/<locale>]/drama/
    <bookId>[/<slug>]``, an episode's ``…/video/<bookId>_<slug>/<chapterId>_Episode-<n>`` (its
    drama; ``n`` kept as the hint), and dramaboxdb.com's ``/movie/<bookId>[/…]`` and ``/ep/
    <bookId>_<slug>/<chapterId>_Episode-<n>`` — read as the www.dramabox.com drama page of the
    book id, without their slug (the site's one 301 adds it). The locale prefix is kept. A link
    that is not plain (``base.plain_link``: a ``\\``, an escaped ``.``, ``/`` or ``\\``, a C0
    control, a space or DEL, a dot segment — its name would make the page read another path of
    the site) is no drama link."""
    candidate = text.strip()
    ref = _match(candidate)
    return ref if ref is not None and plain_link(candidate, ref.slug) else None


def _match(candidate: str) -> SeriesRef | None:
    if (match := DRAMA_RE.match(candidate)) is not None:
        return _ref(match, candidate, slug=match.group("slug") or "", hint=None)
    if (match := VIDEO_RE.match(candidate)) is not None:
        return _ref(match, candidate, slug=match.group("slug"), hint=int(match.group("n")))
    if (match := DB_MOVIE_RE.match(candidate)) is not None:
        return _ref(match, candidate, slug="", hint=None)
    if (match := DB_EP_RE.match(candidate)) is not None:
        return _ref(match, candidate, slug="", hint=int(match.group("n")))
    return None


def _ref(match: re.Match[str], source: str, *, slug: str, hint: int | None) -> SeriesRef:
    return SeriesRef(
        series_id=series_key(KEY, match.group("id")),
        episode_hint=hint or None,
        source_url=source,
        locale=match.group("locale") or "",
        slug=slug,
    )


def listing_url(ref: SeriesRef) -> str:
    """The ONE page a listing reads: ``https://www.dramabox.com[/<locale>]/drama/<bookId>
    [/<slug>]``."""
    locale = f"/{ref.locale}" if ref.locale else ""
    slug = f"/{ref.slug}" if ref.slug else ""
    return f"{ORIGIN}{locale}/drama/{ref.site_id}{slug}"


def episode_page_url(locale: str, book_id: str, slug: str, chapter_id: str, number: int) -> str:
    """An episode's own page: ``https://www.dramabox.com[/<locale>]/video/<bookId>_<bookNameEn>/
    <chapterId>_Episode-<n>`` — the site's own link form, rendered per request."""
    prefix = f"/{locale}" if locale else ""
    return f"{ORIGIN}{prefix}/video/{book_id}_{slug}/{chapter_id}_Episode-{number}"


def next_data(text: str) -> dict[str, Any] | None:
    """The page's ``__NEXT_DATA__`` object (``json.loads``, never evaluated), or None."""
    match = NEXT_DATA_RE.search(text)
    if match is None:
        return None
    try:
        data = json.loads(match.group("json"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def slug_text(value: Any) -> str | None:
    """``bookNameEn`` as the slug of an episode page's address, written as the site writes it:
    the characters of :data:`SLUG_SAFE` (and letters and digits) as they are, any other
    percent-encoded as UTF-8 (``%`` included: the name never leaves its segment). None for
    anything but a non-empty string of at most :data:`MAX_SLUG_LENGTH` characters that UTF-8 can
    write (a lone surrogate cannot) and that holds no ``/`` or ``\\`` (no site writes one into a
    segment, and its escape is no plain path: ``base.plain_path``)."""
    if not isinstance(value, str) or not value or len(value) > MAX_SLUG_LENGTH:
        return None
    if "/" in value or "\\" in value:
        return None
    try:
        return quote(value, safe=SLUG_SAFE, encoding="utf-8", errors="strict")
    except UnicodeEncodeError:
        return None


def page_data(text: str) -> Any:
    """What ``--dump-raw`` writes of a page: its ``__NEXT_DATA__`` (None without one)."""
    return next_data(text)


def _page_props(data: dict[str, Any]) -> dict[str, Any]:
    props = data.get("props")
    page_props = props.get("pageProps") if isinstance(props, dict) else None
    return page_props if isinstance(page_props, dict) else {}


def entry_access(entry: dict[str, Any]) -> tuple[str, tuple[str, ...], bool]:
    """``(access, hints, guessed)`` of a ``chapterList`` entry: ``free`` only when ``unlock`` is
    true AND its ``mp4`` is an https address on the video host; ``unlock`` false is the site's lock
    (``unlock=false``); any other ``unlock`` (missing, not a bool) or a free entry without such an
    address is a GUESSED lock — skipped, counted against completeness."""
    unlock = entry.get("unlock")
    if unlock is False:
        return "locked", (LOCKED_HINT,), False
    if unlock is not True:
        return "locked", (UNKNOWN_HINT,), True
    mp4 = entry.get("mp4")
    if not isinstance(mp4, str) or not mp4.strip():
        return "locked", (NO_URL_HINT,), True
    if not https_on(mp4, MEDIA_HOSTS):
        return "locked", (FOREIGN_HINT,), True
    return "free", (), False


def cover_of(entry: dict[str, Any], book: dict[str, Any] | None) -> str | None:
    """The cover DramaFetch fetches: the entry's ``cover`` without its resize suffix (the original
    JPEG on ``thwztvideo``), else ``bookInfo.cover`` the same way (``thwztchapter``); None when
    neither is an https address on a cover host."""
    for value in (entry.get("cover"), (book or {}).get("cover")):
        if isinstance(value, str):
            original = RESIZE_SUFFIX_RE.sub("", value.strip())
            if https_on(original, COVER_HOSTS):
                return original
    return None


def expires_of(url: str) -> int | None:
    """The ``Expires`` of a media address (Unix seconds), None without a numeric one."""
    value = query_value(url, EXPIRES_KEY)
    if value is None or not value.isascii() or not value.isdigit() or len(value) > 12:
        return None
    return int(value)


def parse_listing(ref: SeriesRef, answer: PageAnswer) -> Series:
    """The drama from its page (``__NEXT_DATA__``): refused — ``DiscoveryError`` — unless ``page``
    is the drama page and ``bookInfo.bookId`` the link's book id. Name ``bookInfo.bookName``,
    count ``bookInfo.chapterCount``, one episode per ``chapterList`` entry (number ``index`` + 1;
    ``indexStr`` that disagrees is said), its access (:func:`entry_access`), duration
    (``duration`` ms), cover (:func:`cover_of`) and own page (:func:`episode_page_url`, named
    after ``bookNameEn`` as the site writes it — :func:`slug_text` —, else after the link's own
    name); a ``sourceBookId`` other than the book id is said."""
    data = next_data(answer.text)
    if data is None:
        raise DiscoveryError(NO_DATA_MESSAGE)
    page = data.get("page")
    if page != DRAMA_PAGE:
        raise DiscoveryError(f"{NAME} answered with another page than the drama's ({page!r})")
    props = _page_props(data)
    book = props.get("bookInfo")
    book = book if isinstance(book, dict) else {}
    book_id = id_text(book.get("bookId"))
    if book_id != ref.site_id:
        raise DiscoveryError(
            f"the page {NAME} served is another drama's (book {book_id}; the link names book "
            f"{ref.site_id})"
        )
    name = text_of(book.get("bookName"))
    # the episode pages' name: the site's own (bookNameEn), else the link's (plain: parse_url)
    slug = slug_text(book.get("bookNameEn")) or ref.slug
    warnings: list[str] = []
    source_book = id_text(props.get("sourceBookId"))
    if source_book is not None and source_book != book_id:
        warnings.append(
            f"{NAME} serves book {book_id} for this link; its source book is {source_book}"
        )
    chapters = props.get("chapterList")
    entries = chapters if isinstance(chapters, list) else []
    episodes: list[Episode] = []
    skipped = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        chapter_id = id_text(entry.get("id"))
        if chapter_id is None:
            skipped.append(skipped_no_id())
            continue
        if chapter_id in seen:
            continue  # the same entry listed twice: one item
        seen.add(chapter_id)
        index = count_of(entry.get("index"))
        if index is None:
            skipped.append(skipped_no_number(chapter_id))
            continue
        number = index + 1
        written = entry.get("indexStr")
        if (
            isinstance(written, str)
            and written.isascii()
            and written.isdigit()
            and int(written) != number
        ):
            warnings.append(f"episode {number}: {NAME} writes its number as {written}")
        access, hints, guessed = entry_access(entry)
        episodes.append(
            Episode(
                number=number,
                item_id=chapter_id,
                title=episode_title(number),
                series_id=ref.series_id,
                series_name=name,
                duration_s=ms_seconds(entry.get("duration")),
                lock_hints=hints,
                cover_url=cover_of(entry, book),
                access=access,
                guessed_lock=guessed,
                site_page_url=(
                    episode_page_url(ref.locale, book_id, slug, chapter_id, number)
                    if slug
                    else None
                ),
                raw=dict(entry),
            )
        )
    total = count_of(book.get("chapterCount"))
    return listing_series(
        SITE,
        ref,
        name=name,
        total=total,
        episodes=episodes,
        skipped=skipped,
        warnings=warnings,
        endpoint=endpoint_of(answer.url),
        items=len(entries),
    )


def record_url(episode: Episode) -> str | None:
    """The episode's own page (rendered per request: its address is fresh), None when the listing
    could not build it (no usable ``bookNameEn`` and no name in the link)."""
    return episode.site_page_url


def _media_of(entry: dict[str, Any], episode: Episode, source: str) -> EpisodeMedia:
    """The media of one ``chapterList`` entry: its access, and — only when free — its ``mp4`` as
    the one candidate, with the entry's own id and number (``index`` + 1) as its record."""
    access, hints, _ = entry_access(entry)
    index = count_of(entry.get("index"))
    candidates: tuple[MediaCandidate, ...] = ()
    mp4 = entry.get("mp4")
    if access == "free" and isinstance(mp4, str):
        candidates = (
            MediaCandidate(
                url=mp4.strip(),
                expires_at=expires_of(mp4.strip()),
                record_id=id_text(entry.get("id")),
                record_number=index + 1 if index is not None else None,
            ),
        )
    return EpisodeMedia(
        access=access,
        hints=hints,
        candidates=candidates,
        cover_url=cover_of(entry, None) or episode.cover_url,
        duration_s=ms_seconds(entry.get("duration")) or episode.duration_s,
        source=source,
    )


def parse_episode(episode: Episode, answer: PageAnswer | None) -> EpisodeMedia:
    """The episode's media. Without ``answer``: its entry of the drama's list (``episode.raw``).
    With ``answer`` — its own page —: the page must be an episode page whose ``chapterId`` is the
    episode's id, of the same book, listing the episode's entry (its id, its number; ``current``
    its index); that entry decides its access again (a lock there wins) and gives the fresh
    ``mp4``. Anything else is a ``problem``: nothing is requested."""
    if answer is None:
        return _media_of(episode.raw or {}, episode, SOURCE_LIST)
    data = next_data(answer.text)
    if data is None:
        return _problem(episode, f"{NAME}'s page of episode {episode.number} holds no data")
    props = _page_props(data)
    book = props.get("bookInfo")
    book_id = id_text(book.get("bookId")) if isinstance(book, dict) else None
    if (
        data.get("page") != EPISODE_PAGE
        or id_text(props.get("chapterId")) != episode.item_id
        or book_id != site_id_of(episode.series_id)
    ):
        return _problem(episode, f"{NAME}'s page for episode {episode.number} is another one's")
    chapters = props.get("chapterList")
    entries = chapters if isinstance(chapters, list) else []
    entry = next(
        (
            item
            for item in entries
            if isinstance(item, dict) and id_text(item.get("id")) == episode.item_id
        ),
        None,
    )
    index = count_of(entry.get("index")) if entry is not None else None
    current = props.get("current")
    if (
        entry is None
        or index is None
        or index + 1 != episode.number
        or (current is not None and count_of(current) != index)
    ):
        return _problem(
            episode, f"{NAME}'s page for episode {episode.number} does not list it as such"
        )
    return _media_of(entry, episode, SOURCE_RECORD)


def _problem(episode: Episode, problem: str) -> EpisodeMedia:
    return EpisodeMedia(
        access=episode.access,
        hints=episode.lock_hints,
        cover_url=episode.cover_url,
        duration_s=episode.duration_s,
        source=SOURCE_RECORD,
        problem=problem,
    )


def redact_url(url: str) -> str:
    """A media address with ``Signature`` and ``Key-Pair-Id`` (every query value but
    ``Expires``) ``REDACTED``."""
    return redact_query(url, PUBLIC_QUERY_KEYS)


SITE = Site(
    key=KEY,
    name=NAME,
    origin=ORIGIN,
    link_hosts=LINK_HOSTS,
    media_hosts=MEDIA_HOSTS,
    cover_hosts=COVER_HOSTS,
    media_kind=MEDIA_KIND_MP4,
    refusal_statuses=REFUSAL_STATUSES,
    refusal_markers=REFUSAL_MARKERS,
    data_marker=DATA_MARKER,
    public_query_keys=PUBLIC_QUERY_KEYS,
    expiry_query_keys=(),
    link_example=LINK_EXAMPLE,
    parse_url=parse_url,
    listing_url=listing_url,
    parse_listing=parse_listing,
    record_url=record_url,
    parse_episode=parse_episode,
    page_data=page_data,
    redact_url=redact_url,
    dump_text=str,
)
