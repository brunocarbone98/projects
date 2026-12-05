"""NetShort (netshort.com), free episodes only: the pure adapter (5.1.0).

The facts, verified first-hand on 2026-12-04 as an anonymous visitor (no wall met):

- The drama's player page ``https://netshort.com[/<locale>]/episode/<slug>-<id>`` (episode 1; the
  owner's ``/full-episodes/<slug>-<id>`` link is an SEO list of 20 a page without any lock flag,
  never read) is a Next.js App Router page: its data is flight data — ``self.__next_f.push([1,
  "…"])`` literals whose strings, joined, are rows ``<hex id>:<payload>\\n`` (a text row
  ``<id>:T<hex UTF-8 length>,<text>`` has no newline) —, read with ``json.loads``, never run.
- The row holding ``shortPlayDetailVo`` carries the drama: ``shortPlayId`` (the link's 19-digit id;
  each locale is its own edition with its own id), ``shortPlayName``, ``language`` (``en_US``) with
  ``languageDetail[language].value2`` the episode count, ``isDelisted``, and ``videoEpisodeInfos``,
  one entry per episode: ``{episodeId, episodeNo, isLock, episodeCover}`` — no address. Beside it,
  ``initialCurrentEpisodeInfo`` is the page's own episode's record: ``episodeNo``, ``isLock``,
  ``duration`` (seconds, a string), ``episodeCover`` and ``playVoucher``, its one signed MP4
  address on ``cfcdn.netshort.com`` (``mime_type=video_mp4``; the first ``-`` field of its
  ``auth_key`` is its expiry, 8-13 days ahead). Another row repeats every lock flag in
  ``episodeChunkList[].data[]`` (with the page's own ``url``); the JSON-LD names the series'
  ``numberOfEpisodes`` and, for the page's episode, ``isAccessibleForFree``.
- Episode N >= 2 has its own page ``…/episode/<slug>-<id>-ep-<N>``: the same list, and ITS record.
  The site's own player plays a voucher only when the episode is not locked and the drama not
  delisted.
- The media (``Range`` 0-65535 without a Referer: 206 ``video/mp4``, CORS ``*``) is faststart MP4
  with no ``encv``/``enca``/``pssh``; the covers are WebP on ``awscover.netshort.com``. The pages
  all carry Cloudflare's passive ``challenge-platform`` script (no refusal); its interstitial
  (``Just a moment...``, ``_cf_chl_opt``) is one.

Never read or requested: a locked episode's page or address, the ``/full-episodes/`` pages, the
site's encrypted XHR (``/web/v4/short_play/episode_info``, ``/prod-web-api/``), ``subtitleList``
(signed WebVTT), another drama's record (``hotRecommendList``).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

from dramafetch.errors import DiscoveryError
from dramafetch.models import Episode, Series, SeriesRef, series_key, site_id_of
from dramafetch.sites.base import (
    MEDIA_KIND_MP4,
    SOURCE_LIST,
    SOURCE_NONE,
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
    plain_link,
    query_value,
    redact_query,
    skipped_no_id,
    skipped_no_number,
    text_of,
    whole_seconds,
)

KEY = "netshort"
NAME = "NetShort"
ORIGIN = "https://netshort.com"
#: The hosts whose links it accepts, those of its pages (``web.netshort.com`` is the same app;
#: every page is read on netshort.com, the only one ever asked).
PAGE_HOSTS = ("netshort.com", "web.netshort.com")
LINK_HOSTS = PAGE_HOSTS
#: The only host a video comes from, and the only one a cover comes from.
MEDIA_HOSTS = ("cfcdn.netshort.com",)
COVER_HOSTS = ("awscover.netshort.com",)
#: The query key of a voucher that names its expiry (its first ``-`` field, Unix seconds).
AUTH_KEY = "auth_key"
#: The lock hints: the site's lock flag, a delisted drama, a JSON-LD that says the page's episode
#: is not free, and flags that say nothing usable (a guessed lock).
LOCKED_HINT = "isLock=true"
DELISTED_HINT = "isDelisted=true"
NOT_FREE_HINT = "isAccessibleForFree=false"
UNKNOWN_HINT = "isLock unknown"
#: Page statuses (besides 429) that are a refusal, and the words of Cloudflare's interstitial —
#: never ``challenge-platform`` alone, the passive script of every ordinary page; looked for only
#: in a page without the drama's data (``shortPlayDetailVo``).
REFUSAL_STATUSES = (403, 503)
REFUSAL_MARKERS = (
    "_cf_chl_opt",
    "cf-chl",
    "just a moment...",
    "attention required! | cloudflare",
    "verify you are human",
)
DATA_MARKER = "shortPlayDetailVo"
#: What ``--dump-raw`` keeps of a voucher's query: the plain parameters the first-hand fixtures
#: kept (``auth_key`` keeps its expiry only; ``eid``, ``l``, ``rc`` and anything new are
#: ``REDACTED``).
PUBLIC_QUERY_KEYS = (
    "a",
    "br",
    "bt",
    "cd",
    "ch",
    "cr",
    "cs",
    "cv",
    "dr",
    "ds",
    "er",
    "lr",
    "mime_type",
    "net",
    "pl",
    "qs",
    "vl",
    "vr",
)
LINK_EXAMPLE = (
    "https://netshort.com/full-episodes/<name>-<id> (or an episode's …/episode/<name>-<id> link)"
)
NO_DATA_MESSAGE = f"{NAME}'s page holds no episode list DramaFetch can read"
DELISTED_WARNING = f"{NAME} lists this drama as delisted: none of its episodes can be downloaded"

URL_RE = re.compile(
    r"^https?://(?:web\.)?netshort\.com(?:/(?P<locale>[a-z]{2}))?/(?:full-episodes|episode)"
    r"/(?P<slug>[^/?#\s]+?)-(?P<id>[0-9]{19})(?:-ep-(?P<n>[0-9]{1,4}))?(?:/page/[0-9]{1,4})?"
    + TAIL,
    re.IGNORECASE,
)
PUSH_RE = re.compile(r"self\.__next_f\.push\((\[.*?\])\)\s*</script>", re.DOTALL)
#: A whole push element, ``<script>`` to ``</script>`` (for :func:`joined_page`).
_PUSH_ELEMENT_RE = re.compile(
    r"<script\b[^>]*>\s*self\.__next_f\.push\((\[.*?\])\)\s*</script>", re.DOTALL
)
_ROW_HEAD_RE = re.compile(r"([0-9a-f]+):")
_TEXT_ROW_RE = re.compile(r"T([0-9a-f]+),")
JSONLD_RE = re.compile(
    r"<script\b[^>]*\btype=[\"']application/ld\+json[\"'][^>]*>(?P<json>.*?)</script>", re.DOTALL
)
#: How deep the search for an object holding a key goes into a row.
_MAX_DEPTH = 64


def parse_url(text: str) -> SeriesRef | None:
    """The drama a NetShort link names, or None: ``https://(web.)netshort.com[/<locale>]/
    (full-episodes|episode)/<slug>-<19-digit id>[-ep-<n>][/page/<n>]`` — each locale is its own
    edition with its own id, so the prefix is kept; ``n`` is kept as the hint. A link that is not
    plain (``base.plain_link``: a ``\\``, an escaped ``.``, ``/`` or ``\\``, a C0 control, a
    space or DEL, a dot segment — its name would make the page read another path of the site) is
    no drama link."""
    match = URL_RE.match(text.strip())
    if match is None or not plain_link(text.strip(), match.group("slug")):
        return None
    return SeriesRef(
        series_id=series_key(KEY, match.group("id")),
        episode_hint=int(match.group("n")) if match.group("n") else None,
        source_url=text.strip(),
        locale=match.group("locale") or "",
        slug=match.group("slug"),
    )


def listing_url(ref: SeriesRef) -> str:
    """The ONE page a listing reads: the player page ``https://netshort.com[/<locale>]/episode/
    <slug>-<id>`` (episode 1's), built from the link — never a ``/full-episodes/`` page."""
    locale = f"/{ref.locale}" if ref.locale else ""
    return f"{ORIGIN}{locale}/episode/{ref.slug}-{ref.site_id}"


def episode_page_url(ref: SeriesRef, number: int) -> str:
    """An episode's own page: episode 1's is the player page, episode N's ``…-ep-<N>``."""
    base = listing_url(ref)
    return base if number == 1 else f"{base}-ep-{number}"


# -- the flight data -------------------------------------------------------------------------------


def flight_stream(text: str) -> str:
    """The page's flight data: every ``self.__next_f.push([1, "…"])`` literal read with
    ``json.loads`` (never run), its strings joined in order."""
    parts: list[str] = []
    for match in PUSH_RE.finditer(text):
        try:
            pushed = json.loads(match.group(1))
        except ValueError:
            continue
        if (
            isinstance(pushed, list)
            and len(pushed) > 1
            and pushed[0] == 1
            and isinstance(pushed[1], str)
        ):
            parts.append(pushed[1])
    return "".join(parts)


def flight_rows(text: str) -> list[tuple[str, str]]:
    """The flight data's rows, in order: ``(id, payload)`` — a row is ``<hex id>:<payload>\\n``; a
    text row ``<id>:T<hex length>,<text>``, whose length counts UTF-8 bytes, has no newline (its
    payload is returned as ``T<text>``)."""
    stream = flight_stream(text)
    rows: list[tuple[str, str]] = []
    position = 0
    while position < len(stream):
        head = _ROW_HEAD_RE.match(stream, position)
        if head is None:
            newline = stream.find("\n", position)
            if newline < 0:
                break
            position = newline + 1
            continue
        row_id, start = head.group(1), head.end()
        text_row = _TEXT_ROW_RE.match(stream, start)
        if text_row is not None:
            length = int(text_row.group(1), 16)
            body = stream[text_row.end() :].encode("utf-8")[:length].decode("utf-8", "ignore")
            rows.append((row_id, "T" + body))
            position = text_row.end() + len(body)
            continue
        newline = stream.find("\n", start)
        end = len(stream) if newline < 0 else newline
        rows.append((row_id, stream[start:end]))
        position = end + 1
    return rows


def json_rows(text: str) -> list[Any]:
    """Every row of the flight data that is JSON (an object or an array), parsed, in order."""
    parsed: list[Any] = []
    for _, payload in flight_rows(text):
        if payload[:1] in ("[", "{"):
            try:
                parsed.append(json.loads(payload))
            except ValueError:
                continue
    return parsed


def objects_with(value: Any, key: str, depth: int = 0) -> Iterator[dict[str, Any]]:
    """Every object holding ``key``, depth first, each object before what it holds, in order."""
    if depth > _MAX_DEPTH:
        return
    if isinstance(value, dict):
        if key in value:
            yield value
        for child in value.values():
            yield from objects_with(child, key, depth + 1)
    elif isinstance(value, list):
        for child in value:
            yield from objects_with(child, key, depth + 1)


def jsonld_nodes(text: str) -> list[dict[str, Any]]:
    """The JSON-LD nodes the page carries — its ``<script type="application/ld+json">`` elements
    and the text rows of its flight data that are JSON-LD —, each ``@graph`` flattened."""
    blobs: list[str] = [match.group("json") for match in JSONLD_RE.finditer(text)]
    blobs.extend(payload[1:] for _, payload in flight_rows(text) if payload.startswith("T{"))
    nodes: list[dict[str, Any]] = []
    for blob in blobs:
        try:
            data = json.loads(blob)
        except ValueError:
            continue
        if not isinstance(data, dict) or "@context" not in data:
            continue
        graph = data.get("@graph")
        for node in graph if isinstance(graph, list) else [data]:
            if isinstance(node, dict):
                nodes.append(node)
    return nodes


def joined_page(text: str) -> str:
    """The page with its flight pushes joined into ONE push, where the first one was (written as
    Next writes it: ``&``, ``<``, ``>`` escaped), so that no address is cut across two pushes —
    what ``--dump-raw`` redacts. The page reads the same (:func:`flight_rows`)."""
    stream = flight_stream(text)
    literal = json.dumps([1, stream], ensure_ascii=False)
    literal = literal.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    first = _PUSH_ELEMENT_RE.search(text)
    if first is None:
        return text
    rest = _PUSH_ELEMENT_RE.sub("", text[first.start() :])
    return f"{text[: first.start()]}<script>self.__next_f.push({literal})</script>{rest}"


def page_data(text: str) -> Any:
    """What ``--dump-raw`` writes of a page: its JSON rows and its JSON-LD nodes."""
    return {"rows": json_rows(text), "jsonld": jsonld_nodes(text)}


# -- the page's drama ------------------------------------------------------------------------------


class _Page:
    """What one player page says of the drama ``site_id``: its holder (the object with
    ``shortPlayDetailVo``), the drama, the lock flags of the chunk list per number, the JSON-LD."""

    def __init__(self, text: str, site_id: str) -> None:
        rows = json_rows(text)
        holders = [
            holder
            for row in rows
            for holder in objects_with(row, "shortPlayDetailVo")
            if isinstance(holder.get("shortPlayDetailVo"), dict)
        ]
        self.found = bool(holders)
        own = [
            holder
            for holder in holders
            if id_text(holder["shortPlayDetailVo"].get("shortPlayId")) == site_id
        ]
        self.other_id = (
            id_text(holders[0]["shortPlayDetailVo"].get("shortPlayId")) if holders else None
        )
        self.holder: dict[str, Any] | None = own[0] if own else None
        vo = self.holder["shortPlayDetailVo"] if self.holder is not None else {}
        self.drama: dict[str, Any] = vo
        self.chunk_flags: dict[int, list[Any]] = {}
        for row in rows:
            for chunk_holder in objects_with(row, "episodeChunkList"):
                if id_text(chunk_holder.get("shortPlayId")) != site_id:
                    continue  # another drama's chunks, or chunks that name no drama: not used
                chunks = chunk_holder.get("episodeChunkList")
                for chunk in chunks if isinstance(chunks, list) else []:
                    data = chunk.get("data") if isinstance(chunk, dict) else None
                    for item in data if isinstance(data, list) else []:
                        number = count_of(item.get("episodeNo")) if isinstance(item, dict) else None
                        if number is not None:
                            self.chunk_flags.setdefault(number, []).append(item.get("isLock"))
        nodes = jsonld_nodes(text)
        self.series_counts = [
            count_of(node.get("numberOfEpisodes"))
            for node in nodes
            if node.get("@type") == "TVSeries"
        ]
        self.episode_nodes = [node for node in nodes if node.get("@type") == "TVEpisode"]

    @property
    def record(self) -> dict[str, Any] | None:
        """The page's own episode's record (``initialCurrentEpisodeInfo``)."""
        record = self.holder.get("initialCurrentEpisodeInfo") if self.holder else None
        return record if isinstance(record, dict) else None

    def entry_flags(self, number: int) -> list[Any]:
        """The lock flags the page's lists give episode ``number``: ``videoEpisodeInfos``' and the
        chunk list's (a ``None`` for a list that does not name it)."""
        infos = self.drama.get("videoEpisodeInfos")
        found = [
            info.get("isLock")
            for info in (infos if isinstance(infos, list) else [])
            if isinstance(info, dict) and count_of(info.get("episodeNo")) == number
        ]
        return [*(found or [None]), *(self.chunk_flags.get(number) or [None])]

    def accessible(self, number: int) -> list[Any]:
        """``isAccessibleForFree`` of the JSON-LD episode nodes that name episode ``number``."""
        return [
            node.get("isAccessibleForFree")
            for node in self.episode_nodes
            if count_of(node.get("episodeNumber")) == number
        ]


def access_from(
    lock_flags: list[Any], accessible: list[Any], delisted: Any
) -> tuple[str, tuple[str, ...], bool]:
    """``(access, hints, guessed)``, a lock anywhere winning: a delisted drama, any lock flag that
    is true, any JSON-LD ``isAccessibleForFree`` that is false — the site's own locks —; else
    ``free`` only when every lock flag is false (``false`` in ``videoEpisodeInfos`` AND in the
    chunk list, and in the record when there is one); any other flag (missing, not a bool) is a
    GUESSED lock (``isLock unknown``)."""
    hints: list[str] = []
    if delisted is True:
        hints.append(DELISTED_HINT)
    if any(flag is True for flag in lock_flags):
        hints.append(LOCKED_HINT)
    if any(value is False for value in accessible):
        hints.append(NOT_FREE_HINT)
    if hints:
        return "locked", tuple(hints), False
    if lock_flags and all(flag is False for flag in lock_flags):
        return "free", (), False
    return "locked", (UNKNOWN_HINT,), True


def _own_record(record: dict[str, Any] | None, item_id: str, number: int) -> bool:
    """Whether ``record`` is episode ``number``'s own (its ``episodeNo`` and its ``episodeId``)."""
    return (
        record is not None
        and count_of(record.get("episodeNo")) == number
        and id_text(record.get("episodeId")) == item_id
    )


def expires_of(url: str) -> int | None:
    """A voucher's expiry: the first ``-`` field of its ``auth_key`` (Unix seconds), None
    without a numeric one."""
    value = query_value(url, AUTH_KEY)
    first = value.split("-", 1)[0] if value is not None else ""
    if not first or not first.isascii() or not first.isdigit() or len(first) > 12:
        return None
    return int(first)


def parse_listing(ref: SeriesRef, answer: PageAnswer) -> Series:
    """The drama from its player page: refused — ``DiscoveryError`` — unless a flight row holds
    ``shortPlayDetailVo`` with the link's ``shortPlayId``. Name ``shortPlayName``; count
    ``languageDetail[language].value2``, else the JSON-LD's ``numberOfEpisodes``; one episode per
    ``videoEpisodeInfos`` entry (number ``episodeNo``, id ``episodeId``, cover ``episodeCover``),
    free only when :func:`access_from` says so over its flags — the page's own episode (1) also
    over its record's ``isLock`` and the JSON-LD's ``isAccessibleForFree`` —; a delisted drama has
    nothing free (said). Episode 1's record, which this page carries (``initialPlayEpisodeIndex``
    1, ``episodeNo`` 1 and episode 1's ``episodeId``), is kept with episode 1; no other record."""
    page = _Page(answer.text, ref.site_id)
    if page.holder is None:
        if page.found:
            raise DiscoveryError(
                f"the page {NAME} served is another drama's (short play {page.other_id}; the link "
                f"names {ref.site_id})"
            )
        raise DiscoveryError(NO_DATA_MESSAGE)
    drama = page.drama
    name = text_of(drama.get("shortPlayName"))
    language = text_of(drama.get("language"))
    details = drama.get("languageDetail")
    detail = details.get(language) if isinstance(details, dict) and language else None
    total = count_of(detail.get("value2")) if isinstance(detail, dict) else None
    if not total:
        total = next((count for count in page.series_counts if count), None)
    delisted = drama.get("isDelisted")
    warnings = [DELISTED_WARNING] if delisted is True else []
    # the player page is episode 1's: its record is kept for episode 1 only (any other episode's
    # address comes from that episode's own page)
    index = page.holder.get("initialPlayEpisodeIndex")
    record = page.record if index is None or count_of(index) == 1 else None
    infos = drama.get("videoEpisodeInfos")
    entries = infos if isinstance(infos, list) else []
    episodes: list[Episode] = []
    skipped = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        episode_id = id_text(entry.get("episodeId"))
        if episode_id is None:
            skipped.append(skipped_no_id())
            continue
        if episode_id in seen:
            continue
        seen.add(episode_id)
        number = count_of(entry.get("episodeNo"))
        if not number:
            skipped.append(skipped_no_number(episode_id))
            continue
        flags = page.entry_flags(number)
        accessible: list[Any] = []
        own = record if number == 1 and _own_record(record, episode_id, number) else None
        if own is not None:
            flags.append(own.get("isLock"))
            accessible = page.accessible(number)
        access, hints, guessed = access_from(flags, accessible, delisted)
        cover = text_of(entry.get("episodeCover")) or text_of(drama.get("shortPlayCover"))
        episodes.append(
            Episode(
                number=number,
                item_id=episode_id,
                title=episode_title(number),
                series_id=ref.series_id,
                series_name=name,
                duration_s=whole_seconds(own.get("duration")) if own is not None else None,
                lock_hints=hints,
                cover_url=cover if https_on(cover, COVER_HOSTS) else None,
                access=access,
                guessed_lock=guessed,
                site_page_url=episode_page_url(ref, number),
                raw={"entry": dict(entry), "record": dict(own) if own is not None else None},
            )
        )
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
    """The episode's own page (episode 1's is the player page the listing read)."""
    return episode.site_page_url


def _record_media(
    record: dict[str, Any], episode: Episode, access: str, hints: tuple[str, ...], source: str
) -> EpisodeMedia:
    """The media of an episode's own record: its ``playVoucher`` as the one candidate — only when
    ``access`` is free —, its cover and its duration; ``subtitleList`` is never read."""
    candidates: tuple[MediaCandidate, ...] = ()
    voucher = record.get("playVoucher")
    if access == "free" and isinstance(voucher, str) and voucher.strip():
        candidates = (
            MediaCandidate(
                url=voucher.strip(),
                expires_at=expires_of(voucher.strip()),
                record_id=id_text(record.get("episodeId")),
                record_number=count_of(record.get("episodeNo")),
            ),
        )
    cover = text_of(record.get("episodeCover"))
    return EpisodeMedia(
        access=access,
        hints=hints,
        candidates=candidates,
        cover_url=cover if https_on(cover, COVER_HOSTS) else episode.cover_url,
        duration_s=whole_seconds(record.get("duration")) or episode.duration_s,
        source=source,
    )


def parse_episode(episode: Episode, answer: PageAnswer | None) -> EpisodeMedia:
    """The episode's media. Without ``answer``: episode 1's record, which the listing's page
    carried (``episode.raw``), else nothing yet (its own page must be read). With ``answer`` — its
    own page —: the drama must be the episode's (``shortPlayId``), the record
    (``initialCurrentEpisodeInfo``) the episode's own (``episodeNo``, ``episodeId``,
    ``initialPlayEpisodeIndex``), and every flag of that page — the record's ``isLock``, the
    lists' for its number, the JSON-LD's ``isAccessibleForFree``, ``isDelisted`` — must say free
    (:func:`access_from`); anything else is a lock or a ``problem``: nothing is requested."""
    if answer is None:
        stored = (episode.raw or {}).get("record")
        if isinstance(stored, dict) and _own_record(stored, episode.item_id, episode.number):
            return _record_media(stored, episode, episode.access, episode.lock_hints, SOURCE_LIST)
        return EpisodeMedia(
            access=episode.access,
            hints=episode.lock_hints,
            cover_url=episode.cover_url,
            duration_s=episode.duration_s,
            source=SOURCE_NONE,
        )
    page = _Page(answer.text, site_id_of(episode.series_id))
    record = page.record
    index = page.holder.get("initialPlayEpisodeIndex") if page.holder is not None else None
    if (
        page.holder is None
        or record is None
        or not _own_record(record, episode.item_id, episode.number)
        or (index is not None and count_of(index) != episode.number)
    ):
        return EpisodeMedia(
            access=episode.access,
            hints=episode.lock_hints,
            cover_url=episode.cover_url,
            duration_s=episode.duration_s,
            source=SOURCE_RECORD,
            problem=f"{NAME}'s page for episode {episode.number} is another one's",
        )
    flags = [*page.entry_flags(episode.number), record.get("isLock")]
    access, hints, _ = access_from(
        flags, page.accessible(episode.number), page.drama.get("isDelisted")
    )
    return _record_media(record, episode, access, hints, SOURCE_RECORD)


def redact_url(url: str) -> str:
    """A voucher with every query value but the plain ones ``REDACTED``, its ``auth_key`` cut to
    its expiry (``1797511800-REDACTED``)."""
    return redact_query(url, PUBLIC_QUERY_KEYS, (AUTH_KEY,))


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
    expiry_query_keys=(AUTH_KEY,),
    link_example=LINK_EXAMPLE,
    parse_url=parse_url,
    listing_url=listing_url,
    parse_listing=parse_listing,
    record_url=record_url,
    parse_episode=parse_episode,
    page_data=page_data,
    redact_url=redact_url,
    dump_text=joined_page,
)
