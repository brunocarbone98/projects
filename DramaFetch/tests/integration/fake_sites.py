"""A local stand-in for DramaBox and NetShort (5.1.0): enough to drive DramaFetch's site engine end
to end offline — the Python CLI's scenarios (``test_sites_cli.py``) and the Chrome extension's
harness alike.

ONE local server answers for every origin of both sites. A test maps each real origin to it —
:attr:`FakeSites.origin_map` (``DiscoveryOptions.site_base_urls`` / ``DownloadOptions
.site_base_urls``) or :attr:`FakeSites.cli_args` (the CLI's hidden ``--site-base-url``) — so the
pages it serves carry the sites' REAL addresses (https on ``hwvideoseo.dramaboxdb.com``,
``cfcdn.netshort.com``…: the gate's host rule is exercised as in production) while every request
lands here, and an origin the map does not name is refused before it leaves: no test ever reaches
a real site. The sites' paths do not collide, so the path tells which host a request was meant for.

The pages are the first-hand fixtures (``tests/fixtures/sites/``) rebuilt in the sites' own
formats — DramaBox's ``<script id="__NEXT_DATA__">`` with Next's escaping (``\\u0026``), NetShort's
App Router flight pushes (``self.__next_f.push([1,"…"])``, split across several pushes) with its
JSON-LD text row and ``<script id="json-ld">`` —, every signed value carrying :data:`FAKE_SECRET`,
which must never leave DramaFetch's memory (no message, log, manifest, dump). The dramas:

- DramaBox, the owner's example: ``42000026799`` "The Racer I Should Hate" at ``/es/drama/…``, the
  six entries of the fixture page (1, 2, 9 free; 10, 11, 48 locked), DramaBox counts 48.
- DramaBox, a complete drama: ``42000000017`` "Test Drive Hearts" at ``/drama/…`` (no locale), 1-3
  free, 4-5 locked, DramaBox counts 5.
- NetShort, the owner's example: ``2103011204422307841`` "Full Throttle with My Rival", the six
  entries of the fixture page (1, 2, 9 free; 10, 11, 52 locked), NetShort counts 52.
- NetShort, a complete drama: ``2100000000000000017`` "Fake Throttle", 1-2 free, 3-4 locked,
  NetShort counts 4.

Every listed ``duration`` is what the media lasts (3 s: ``tests/fixtures/tiny.mp4``, padded to
``MEDIA_SIZE`` by ``fake_tiktok.media_bytes``). Routes (GET):

  /[<locale>/]drama/<bookId>[/<slug>]            DramaBox's drama page; without the slug one 301 to
                                                 the slug address (same origin; `redirect_off_site`:
                                                 to another origin instead)
  /[<locale>/]video/<bookId>_<slug>/<chapterId>_Episode-<n>   an episode's own page
  …/<chapterId>_1/<chapterId>.720p.<kind>.mp4?Expires=…&Signature=…&Key-Pair-Id=…
                                                 DramaBox's video (hwvideoseo): 403 AccessDenied
                                                 once ``Expires`` is past, as CloudFront answers
  …/<chapterId>_1/<chapterId>.mp4.jpg            an episode's cover (thwztvideo; the listed
                                                 ``@w=100&h=135`` thumbnail is no file here)
  /data/cppartner/…/<bookId>.jpg                 a drama's cover (thwztchapter)
  /[<locale>/]episode/<slug>-<id>[-ep-<n>]       NetShort's player page / an episode's own page
  /[<locale>/]full-episodes/<slug>-<id>[/page/<n>]   NetShort's list page: served, never to be read
  /fakevid<episodeId>?a=0&auth_key=<expiry>-…     NetShort's video (cfcdn): 403 once the expiry is
                                                 past
  /tos-vod-…/<name>~tplv-vod-noop.image          NetShort's cover (awscover): a WebP
  /free-source/…, /subtitle/…                    a locked episode's preview (DramaBox's
                                                 ``freeSource``), a signed WebVTT (NetShort's
                                                 ``subtitleList``): never to be requested
  /server_api/…                                  DramaBox's signed API (``/server_api/honey`` is
                                                 its bot trap): a 404, never to be requested

Modes (:class:`FakeSitesOptions`, default off) shape the answers: stale addresses, refusals (429,
CloudFront's block page, Cloudflare's interstitial), media that is refused once, rate-limited, cut
short or encrypted (``tests/encrypted_mp4.py``), an episode's own page that says locked, locked
entries that carry an address, previews and subtitles. The request log keeps each request's path,
its query KEYS, the names of its headers, its ``Referer`` and ``User-Agent`` and whether it carried
a cookie — never a header's other value — and classifies it (:class:`SiteRequest`).
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from .fake_tiktok import MEDIA_SIZE, TRUNCATE_RATIO, cover_bytes, drm_media_bytes, media_bytes

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "sites"
DRAMABOX_DRAMA_TEMPLATE = (FIXTURES / "dramabox" / "dramabox_drama_page.html").read_text(
    encoding="utf-8"
)
DRAMABOX_EPISODE_TEMPLATE = (FIXTURES / "dramabox" / "dramabox_episode_page.html").read_text(
    encoding="utf-8"
)
NETSHORT_TEMPLATE = (FIXTURES / "netshort" / "episode_ep1.html").read_text(encoding="utf-8")
NETSHORT_FULL_EPISODES = (FIXTURES / "netshort" / "full_episodes_page1.html").read_text(
    encoding="utf-8"
)

#: In every signed value the fake serves: a test asserts it never leaves DramaFetch's memory.
FAKE_SECRET = "FAKESECRETmustneverleak"
DRAMABOX = "dramabox"
NETSHORT = "netshort"
#: Every real origin DramaFetch may ask of both sites — exactly the extension's host permissions
#: (the fake answers for all of them). A link on dramabox.com or web.netshort.com is read on
#: www.dramabox.com or netshort.com: those two are never asked, and the map would refuse them.
ORIGINS = (
    "https://www.dramabox.com",
    "https://hwvideoseo.dramaboxdb.com",
    "https://thwztvideo.dramaboxdb.com",
    "https://thwztchapter.dramaboxdb.com",
    "https://netshort.com",
    "https://cfcdn.netshort.com",
    "https://awscover.netshort.com",
)
#: What every listed ``duration`` says: the media lasts 3 s.
MEDIA_DURATION_S = 3
#: The expiry of a "near" address: well within DramaFetch's 30-minute margin.
NEAR_EXPIRY_S = 600

#: A real 24x32 lossy WebP, 374 bytes, made once with ffmpeg (``-f lavfi -i testsrc=size=24x32 -c:v
#: libwebp -q:v 40``): NetShort's covers are WebP, which no ``covr`` atom can hold.
WEBP_COVER = bytes.fromhex(
    "524946466e0100005745425056503820620100009008009d012a180020003eed66ab4da9a5a422300801301d896c"
    "00a7435e1409ac128e5e667ec01e801fa01e901ec5bfb25e8f173551c578fc2a69745ad2d1624fdc5c2187a92ba5"
    "23d7f1f08000fef19b45c2175a6d807951a463bcd18b73831eeb3638c4f0884dc5b87c043eecef81db44adc20ec3"
    "529fbc6bcad7da1aef9f4b6c99b54552a5ea18c6d75ffff558a869103093c63f1890fb624bec95b43fd1f0e371b2"
    "bd95dedae403f15c0577a8cfbf737d9df7baa3bf8fd3fbfbbbb7015cfd078d0c87ceacc2ba8abd01c7e648f1202d"
    "e42452abdec32befa2dda071acce5e1e7ad59f5fff2a4baf9ad77e263651c6d01dc5dc1737b7095fd9fc5e7bba77"
    "8ebae0f0d82e548785648ffe556383d17fff905b6331730186da167d77683f74278cdd7903d425fac982f8552f51"
    "fc80072faa45cd081cf28955af95e2374afffff6827897977f3603c4b1dcffb097277e7273ddb9564e6563fa8b7f"
    "6bff20000000"
)
#: CloudFront's answer to an expired or bad signature.
ACCESS_DENIED_XML = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n<Error><Code>AccessDenied</Code>'
    b"<Message>Access denied</Message></Error>"
)
#: CloudFront's block page (``Request blocked``), as DramaBox's CDN words it.
CLOUDFRONT_BLOCK_PAGE = (
    '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.01 Transitional//EN" '
    '"http://www.w3.org/TR/html4/loose.dtd">\n<HTML><HEAD><META HTTP-EQUIV="Content-Type" '
    'CONTENT="text/html; charset=iso-8859-1">\n<TITLE>ERROR: The request could not be '
    "satisfied</TITLE>\n</HEAD><BODY>\n<H1>403 ERROR</H1>\n<H2>The request could not be "
    'satisfied.</H2>\n<HR noshade size="1px">\nRequest blocked.\nWe can\'t connect to the server '
    'for this app or website at this time.\n<BR clear="all">\n<HR noshade size="1px">\n<PRE>\n'
    "Generated by cloudfront (CloudFront)\nRequest ID: fake-request-id\n</PRE>\n</BODY></HTML>"
)
#: Cloudflare's interstitial, as NetShort's front would serve it.
CLOUDFLARE_INTERSTITIAL = (
    '<!DOCTYPE html><html lang="en-US"><head><title>Just a moment...</title><meta '
    'http-equiv="Content-Type" content="text/html; charset=UTF-8"></head><body><div class="main-'
    'wrapper" role="main"><div class="main-content"><h1>netshort.com</h1><p>Verify you are human '
    "by completing the action below.</p></div></div><script>(function(){window._cf_chl_opt={cvId: "
    "'3',cZone: 'netshort.com',cType: 'managed'};}());</script><script src=\"/cdn-cgi/challenge-"
    'platform/h/b/orchestrate/chl_page/v1?ray=fake"></script></body></html>'
)

_NEXT_DATA_RE = re.compile(
    r'(<script id="__NEXT_DATA__" type="application/json">)(?P<json>.*?)(</script>)', re.DOTALL
)
_PUSH_RE = re.compile(r"<script>self\.__next_f\.push\((\[.*?\])\)</script>", re.DOTALL)
_JSON_LD_RE = re.compile(
    r'(<script id="json-ld" type="application/ld\+json">)(?P<json>.*?)(</script>)', re.DOTALL
)
_CONTENT_URL_RE = re.compile(r'"contentUrl":"[^"]*"')

DRAMA_PATH_RE = re.compile(
    r"^/(?:(?P<locale>[A-Za-z]{2,6})/)?drama/(?P<id>[0-9]+)(?:/(?P<slug>[^/]+))?/?$"
)
EPISODE_PATH_RE = re.compile(
    r"^/(?:(?P<locale>[A-Za-z]{2,6})/)?video/(?P<id>[0-9]+)_(?P<slug>[^/]+)"
    r"/(?P<cid>[0-9]+)_Episode-(?P<n>[0-9]+)$"
)
DRAMABOX_VIDEO_RE = re.compile(r"^/(?:[^/]+/)+(?P<cid>[0-9]+)_1/(?P=cid)\.720p\.[a-z0-9.]+\.mp4$")
DRAMABOX_COVER_RE = re.compile(r"^/(?:[^/]+/)+(?P<cid>[0-9]+)_1/(?P=cid)\.mp4\.jpg$")
DRAMABOX_BOOK_COVER_RE = re.compile(r"^/data/cppartner/(?:[^/]+/)+(?P<id>[0-9]+)\.jpg$")
PLAYER_PATH_RE = re.compile(
    r"^/(?:(?P<locale>[a-z]{2})/)?episode/(?P<slug>.+?)-(?P<id>[0-9]{19})(?:-ep-(?P<n>[0-9]+))?$"
)
FULL_EPISODES_RE = re.compile(r"^/(?:[a-z]{2}/)?full-episodes/")
NETSHORT_VIDEO_RE = re.compile(r"^/fakevid(?P<id>[0-9]+)$")
NETSHORT_COVER_RE = re.compile(r"^/tos-vod-[^/]+/(?:.+/)?[^/]+~tplv-vod-noop\.image$")
FREE_SOURCE_PREFIX = "/free-source/"
SUBTITLE_PREFIX = "/subtitle/"
#: DramaBox's signed API (``/server_api/honey`` is its bot trap): never to be requested.
SERVER_API_PREFIX = "/server_api/"


# --------------------------------------------------------------------------- the dramas


@dataclass(frozen=True)
class FakeEpisode:
    number: int
    item_id: str  # DramaBox's chapter id, NetShort's episodeId
    free: bool
    cover: str  # the address the site lists (DramaBox's with its resize suffix)
    video_path: str  # the path of its video on the video host (no query)


@dataclass(frozen=True)
class FakeDrama:
    site: str
    drama_id: str
    name: str
    slug: str
    total: int
    locale: str
    episodes: tuple[FakeEpisode, ...]
    cover: str  # the drama's own cover

    @property
    def series_id(self) -> str:
        return f"{self.site}:{self.drama_id}"

    @property
    def link(self) -> str:
        """The link to paste: DramaBox's drama page, NetShort's ``/full-episodes/`` page."""
        prefix = f"/{self.locale}" if self.locale else ""
        if self.site == DRAMABOX:
            return f"https://www.dramabox.com{prefix}/drama/{self.drama_id}/{self.slug}"
        return f"https://netshort.com{prefix}/full-episodes/{self.slug}-{self.drama_id}"

    def episode(self, number: int) -> FakeEpisode:
        return next(episode for episode in self.episodes if episode.number == number)

    @property
    def free_numbers(self) -> list[int]:
        return [episode.number for episode in self.episodes if episode.free]

    @property
    def locked_numbers(self) -> list[int]:
        return [episode.number for episode in self.episodes if not episode.free]

    def episode_page_path(self, number: int) -> str:
        """The path of an episode's own page."""
        episode = self.episode(number)
        prefix = f"/{self.locale}" if self.locale else ""
        if self.site == DRAMABOX:
            return f"{prefix}/video/{self.drama_id}_{self.slug}/{episode.item_id}_Episode-{number}"
        base = f"{prefix}/episode/{self.slug}-{self.drama_id}"
        return base if number == 1 else f"{base}-ep-{number}"


def _next_data(html: str) -> dict[str, Any]:
    match = _NEXT_DATA_RE.search(html)
    assert match is not None
    return json.loads(match.group("json"))


def _dramabox_owner() -> FakeDrama:
    props = _next_data(DRAMABOX_DRAMA_TEMPLATE)["props"]["pageProps"]
    book = props["bookInfo"]
    episodes = []
    for entry in props["chapterList"]:
        cover = entry["cover"]
        folder = urlsplit(cover).path.rsplit("/", 1)[0]
        episodes.append(
            FakeEpisode(
                number=entry["index"] + 1,
                item_id=entry["id"],
                free=entry["unlock"] is True,
                cover=cover,
                video_path=f"{folder}/{entry['id']}.720p.wz.h264.mp4",
            )
        )
    return FakeDrama(
        DRAMABOX,
        book["bookId"],
        book["bookName"],
        book["bookNameEn"],
        book["chapterCount"],
        "es",
        tuple(episodes),
        book["cover"],
    )


def _dramabox_complete() -> FakeDrama:
    book_id = "42000000017"
    folder = "/11/1x1/11x1/111x1/11100000017"
    episodes = tuple(
        FakeEpisode(
            number=n,
            item_id=f"80000000{n}",
            free=n <= 3,
            cover=f"https://thwztvideo.dramaboxdb.com{folder}/80000000{n}_1/80000000{n}.mp4.jpg"
            "@w=100&h=135",
            video_path=f"{folder}/80000000{n}_1/80000000{n}.720p.wz.h264.mp4",
        )
        for n in range(1, 6)
    )
    cover = (
        "https://thwztchapter.dramaboxdb.com/data/cppartner/4x2/42x0/420x0/42000000017/"
        "42000000017.jpg@w=360&h=640"
    )
    return FakeDrama(
        DRAMABOX, book_id, "Test Drive Hearts", "Test-Drive-Hearts", 5, "", episodes, cover
    )


def _netshort_owner() -> FakeDrama:
    holder = _holder(_rows_of(NETSHORT_TEMPLATE), "shortPlayDetailVo")
    vo = holder["shortPlayDetailVo"]
    episodes = tuple(
        FakeEpisode(
            number=info["episodeNo"],
            item_id=info["episodeId"],
            free=info["isLock"] is False,
            cover=info["episodeCover"],
            video_path=f"/fakevid{info['episodeId']}",
        )
        for info in vo["videoEpisodeInfos"]
    )
    total = vo["languageDetail"][vo["language"]]["value2"]
    return FakeDrama(
        NETSHORT,
        vo["shortPlayId"],
        vo["shortPlayName"],
        "full-throttle-with-my-rival",
        total,
        "",
        episodes,
        vo["shortPlayCover"],
    )


def _netshort_complete() -> FakeDrama:
    drama_id = "2100000000000000017"
    episodes = tuple(
        FakeEpisode(
            number=n,
            item_id=f"210000000000000100{n}",
            free=n <= 2,
            cover="https://awscover.netshort.com/tos-vod-mya-v-da59d5a2040f5f77/"
            f"fakecover210000000000000100{n}~tplv-vod-noop.image",
            video_path=f"/fakevid210000000000000100{n}",
        )
        for n in range(1, 5)
    )
    cover = (
        "https://awscover.netshort.com/tos-vod-mya-v-da59d5a2040f5f77/fakeposter2100000000000000017"
        "~tplv-vod-noop.image"
    )
    return FakeDrama(NETSHORT, drama_id, "Fake Throttle", "fake-throttle", 4, "", episodes, cover)


# --------------------------------------------------------------------------- NetShort's flight data


def _rows_of(html: str) -> list[tuple[str, str]]:
    """The flight rows of a page (``id``, ``payload``): its pushes joined and split, a text row's
    payload as ``T<text>`` (written here on its own, not DramaFetch's parser)."""
    stream = ""
    for match in _PUSH_RE.finditer(html):
        pushed = json.loads(match.group(1))
        if pushed[0] == 1:
            stream += pushed[1]
    rows: list[tuple[str, str]] = []
    position = 0
    while position < len(stream):
        head = re.compile(r"([0-9a-f]+):").match(stream, position)
        assert head is not None, stream[position : position + 40]
        row_id, start = head.group(1), head.end()
        text = re.compile(r"T([0-9a-f]+),").match(stream, start)
        if text is not None:
            length = int(text.group(1), 16)
            body = stream[text.end() :].encode()[:length].decode()
            rows.append((row_id, "T" + body))
            position = text.end() + len(body)
            continue
        end = stream.find("\n", start)
        end = len(stream) if end < 0 else end
        rows.append((row_id, stream[start:end]))
        position = end + 1
    return rows


def _holder(rows: list[tuple[str, str]], key: str) -> dict[str, Any]:
    for _, payload in rows:
        if f'"{key}"' in payload and payload[:1] in "[{":
            found = _find(json.loads(payload), key)
            if found is not None:
                return found
    raise AssertionError(f"no {key} in the template")


def _find(value: Any, key: str) -> dict[str, Any] | None:
    if isinstance(value, dict):
        if key in value:
            return value
        values = list(value.values())
    elif isinstance(value, list):
        values = value
    else:
        return None
    for child in values:
        found = _find(child, key)
        if found is not None:
            return found
    return None


def _js_string_literal(value: Any) -> str:
    """``value`` as Next writes it into a push: JSON with ``&``, ``<`` and ``>`` escaped."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def _pushes(rows: list[tuple[str, str]], chunk: int = 1500) -> str:
    """The rows as Next writes them: a stream cut into pushes of ``chunk`` characters (a row may
    run over two pushes, as Next's do)."""
    stream = ""
    for row_id, payload in rows:
        if payload.startswith("T"):
            text = payload[1:]
            stream += f"{row_id}:T{len(text.encode()):x},{text}"
        else:
            stream += f"{row_id}:{payload}\n"
    pieces = [stream[index : index + chunk] for index in range(0, len(stream), chunk)]
    return "".join(
        f"<script>self.__next_f.push({_js_string_literal([1, piece])})</script>" for piece in pieces
    )


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


# --------------------------------------------------------------------------- the options


@dataclass(frozen=True)
class FakeSitesOptions:
    media_ttl_s: int = 24 * 3600  # how far ahead a fresh address expires
    # DramaBox's drama pages: "fresh", "near" (10 min left: within DramaFetch's 30-minute margin)
    # or "expired" (an hour ago) — the site caches the page, an episode's own page is always fresh
    dramabox_list_expiry: str = "fresh"
    # NetShort's pages: the FIRST answer of each page carries an expired voucher, later ones fresh
    netshort_stale_first: bool = False
    # sites ("dramabox" / "netshort") whose pages answer HTTP 429
    rate_limit_pages: frozenset[str] = frozenset()
    # sites whose pages answer their block page (DramaBox: CloudFront's; NetShort: Cloudflare's
    # interstitial) with `block_status`
    block_pages: frozenset[str] = frozenset()
    block_status: int = 403
    # episodes (drama id, number): the first video request 403s (AccessDenied), later ones serve
    media_403_once: frozenset[tuple[str, int]] = frozenset()
    # episodes whose every video request 403s
    media_403_always: frozenset[tuple[str, int]] = frozenset()
    rate_limit_media: frozenset[tuple[str, int]] = frozenset()  # HTTP 429 for the video
    drm_media: frozenset[tuple[str, int]] = frozenset()  # an encrypted MP4
    truncate_media: frozenset[tuple[str, int]] = frozenset()  # cut at 60 % of Content-Length
    rate_limit_covers: bool = False  # HTTP 429 for every cover
    # episodes whose OWN page says locked while the drama's list says free
    record_locked: frozenset[tuple[str, int]] = frozenset()
    # locked entries and records carry an address (served if asked: never to be requested)
    locked_with_url: bool = False
    free_source: bool = False  # DramaBox's episode pages carry a `freeSource` preview address
    subtitles: bool = False  # NetShort's records carry a signed subtitle address
    delisted: bool = False  # NetShort's dramas are delisted
    redirect_off_site: bool = False  # a slugless DramaBox link 301s to another origin


@dataclass(frozen=True)
class SiteRequest:
    """One request the fake got: what it was meant for (``kind``: ``drama-page``,
    ``episode-page``, ``player-page``, ``full-episodes``, ``video``, ``cover``, ``free-source``,
    ``subtitle``, ``server-api``, ``other``), the drama and the episode it concerns and whether
    that episode is locked; its path, query KEYS (never a value), header names, ``Referer``,
    ``User-Agent`` and whether it carried a cookie."""

    kind: str
    path: str
    query_keys: tuple[str, ...]
    drama_id: str | None = None
    number: int | None = None
    locked: bool = False
    header_names: tuple[str, ...] = ()
    referer: str | None = None
    user_agent: str | None = None
    cookie: bool = False
    status: int = 0


class FakeSitesServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, options: FakeSitesOptions) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.options = options
        self.dramas = (
            _dramabox_owner(),
            _dramabox_complete(),
            _netshort_owner(),
            _netshort_complete(),
        )
        self.requests: list[SiteRequest] = []
        self.lock = threading.Lock()
        # a cover's path (as requested: its resize suffix gone) -> its drama and episode number
        self.cover_paths: dict[str, tuple[FakeDrama, int | None]] = {}
        for drama in self.dramas:
            self.cover_paths[_cover_path(drama.cover)] = (drama, None)
            for episode in drama.episodes:
                self.cover_paths[_cover_path(episode.cover)] = (drama, episode.number)
        self.served_pages: dict[str, int] = {}  # page path -> answers so far
        self.media_served: dict[tuple[str, int], int] = {}  # episode -> video answers so far
        self.renders = 0  # pages rendered per request so far (each signs its addresses afresh)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"

    def drama(self, site: str, drama_id: str) -> FakeDrama | None:
        return next((d for d in self.dramas if d.site == site and d.drama_id == drama_id), None)

    def episode_of_item(self, item_id: str) -> tuple[FakeDrama, FakeEpisode] | None:
        for drama in self.dramas:
            for episode in drama.episodes:
                if episode.item_id == item_id:
                    return drama, episode
        return None

    def count_page(self, path: str) -> int:
        """How many answers this page path got before this one."""
        with self.lock:
            served = self.served_pages.get(path, 0)
            self.served_pages[path] = served + 1
            return served

    def count_media(self, key: tuple[str, int]) -> int:
        with self.lock:
            served = self.media_served.get(key, 0)
            self.media_served[key] = served + 1
            return served

    def next_render(self) -> int:
        """The number of a page rendered per request — an episode's own page, NetShort's player
        page —, which signs its addresses afresh (as the sites do: a fresh read never hands back
        the address that was just refused)."""
        with self.lock:
            self.renders += 1
            return self.renders

    def record(self, request: SiteRequest) -> None:
        with self.lock:
            self.requests.append(request)

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A client that gave up (a cut transfer) is no error worth a traceback."""

    # -- addresses ----------------------------------------------------------------------------

    def expiry(self, kind: str) -> int:
        now = int(time.time())
        if kind == "expired":
            return now - 3600
        if kind == "near":
            return now + NEAR_EXPIRY_S
        return now + self.options.media_ttl_s

    def dramabox_mp4(self, episode: FakeEpisode, expiry: int, *, signed: str = "list") -> str:
        """A signed address; ``signed`` tells the (cached) drama page's signature, ``list``, from
        the one each render of the episode's own page gives, ``page<render>``."""
        return (
            f"https://hwvideoseo.dramaboxdb.com{episode.video_path}?Expires={expiry}"
            f"&Signature={FAKE_SECRET}sig{episode.item_id}{signed}&Key-Pair-Id={FAKE_SECRET}kp"
        )

    def netshort_voucher(self, episode: FakeEpisode, expiry: int, render: int) -> str:
        """A voucher as the render number ``render`` of a page signs it."""
        return (
            f"https://cfcdn.netshort.com{episode.video_path}?a=0&auth_key={expiry}-{FAKE_SECRET}"
            f"r{render}-0-{FAKE_SECRET}hash&br=947&bt=947&cd=0%7C0%7C0&ch=0&cr=0&cs=0&cv=1&dr=3&ds=3"
            f"&eid={FAKE_SECRET}&er=0&l={FAKE_SECRET}&lr=&mime_type=video_mp4&net=0&pl=0&qs=0"
            f"&rc={FAKE_SECRET}&vl=&vr="
        )

    # -- DramaBox's pages ---------------------------------------------------------------------

    def dramabox_entry(
        self,
        drama: FakeDrama,
        episode: FakeEpisode,
        expiry: int,
        *,
        own_page: bool = False,
        signed: str = "list",
    ) -> dict[str, Any]:
        locked_here = own_page and (drama.drama_id, episode.number) in self.options.record_locked
        free = episode.free and not locked_here
        entry: dict[str, Any] = {
            "id": episode.item_id,
            "name": f"第{episode.number}集",
            "index": episode.number - 1,
            "indexStr": f"{episode.number:03d}",
            "unlock": free,
        }
        if free or (self.options.locked_with_url and not episode.free) or locked_here:
            entry["mp4"] = self.dramabox_mp4(episode, expiry, signed=signed)
            entry["m3u8Flag"] = False
        entry.update(
            {
                "cover": episode.cover,
                "utime": "2026-09-04",
                "chapterPrice": 0,
                "duration": MEDIA_DURATION_S * 1000,
                "new": False,
            }
        )
        return entry

    def dramabox_data(
        self,
        template: str,
        drama: FakeDrama,
        expiry: int,
        *,
        own_page: bool = False,
        signed: str = "list",
    ) -> dict[str, Any]:
        data = _next_data(template)
        props = data["props"]["pageProps"]
        book = props["bookInfo"]
        book.update(
            {
                "bookId": drama.drama_id,
                "bookName": drama.name,
                "bookNameEn": drama.slug,
                "bookNameLower": drama.slug.lower(),
                "chapterCount": drama.total,
                "cover": drama.cover,
            }
        )
        props["chapterList"] = [
            self.dramabox_entry(drama, episode, expiry, own_page=own_page, signed=signed)
            for episode in drama.episodes
        ]
        props["sourceBookId"] = drama.drama_id
        props["locale"] = drama.locale or "en"
        data["locale"] = drama.locale or "en"
        return data

    def dramabox_drama_page(self, drama: FakeDrama) -> str:
        expiry = self.expiry(self.options.dramabox_list_expiry)
        data = self.dramabox_data(DRAMABOX_DRAMA_TEMPLATE, drama, expiry)
        data["query"] = {"bookId": drama.drama_id, "bookNameEn": drama.slug}
        return _with_next_data(DRAMABOX_DRAMA_TEMPLATE, data)

    def dramabox_episode_page(self, drama: FakeDrama, episode: FakeEpisode) -> str:
        expiry = self.expiry("fresh")
        signed = f"page{self.next_render()}"
        data = self.dramabox_data(
            DRAMABOX_EPISODE_TEMPLATE, drama, expiry, own_page=True, signed=signed
        )
        props = data["props"]["pageProps"]
        props["chapterId"] = episode.item_id
        props["current"] = episode.number - 1
        props["freeSource"] = (
            f"https://hwvideoseo.dramaboxdb.com{FREE_SOURCE_PREFIX}{episode.item_id}.mp4"
            f"?Expires={expiry}&Signature={FAKE_SECRET}"
            if self.options.free_source
            else ""
        )
        data["query"] = {
            "bookId": f"{drama.drama_id}_{drama.slug}",
            "chapterId": f"{episode.item_id}_Episode-{episode.number}",
        }
        html = _with_next_data(DRAMABOX_EPISODE_TEMPLATE, data)
        content = self.dramabox_mp4(episode, expiry, signed=signed) if episode.free else ""
        return _CONTENT_URL_RE.sub(lambda _: f'"contentUrl":{json.dumps(content)}', html, count=1)

    # -- NetShort's pages ---------------------------------------------------------------------

    def netshort_record(
        self, drama: FakeDrama, episode: FakeEpisode, expiry: int, render: int
    ) -> dict[str, Any]:
        locked_here = (drama.drama_id, episode.number) in self.options.record_locked
        free = episode.free and not locked_here
        voucher = None
        if free or locked_here or (self.options.locked_with_url and not episode.free):
            voucher = self.netshort_voucher(episode, expiry, render)
        subtitles = None
        if self.options.subtitles:
            subtitles = [
                {
                    "subtitleLanguage": "en_US",
                    "url": f"https://cfcdn.netshort.com{SUBTITLE_PREFIX}{episode.item_id}.vtt"
                    f"?auth_key={expiry}-{FAKE_SECRET}-0-x",
                }
            ]
        return {
            "episodeId": episode.item_id,
            "episodeNo": episode.number,
            "episodeCover": episode.cover,
            "episodeWebCover": None,
            "episodeTitle": None,
            "episodeIntroduce": None,
            "playVoucher": voucher,
            "isLock": not free,
            "episodeGoldCoinPrice": 50,
            "updateTime": 1791165600275,
            "uploadTime": 1790906595344,
            "publishTime": 1791165600295,
            "createTime": 1790231917850,
            "duration": f"{MEDIA_DURATION_S}.000",
            "subtitleList": subtitles,
        }

    def netshort_page(self, drama: FakeDrama, episode: FakeEpisode, *, stale: bool) -> str:
        expiry = self.expiry("expired" if stale else "fresh")
        prefix = f"/{drama.locale}" if drama.locale else ""
        player = f"{prefix}/episode/{drama.slug}-{drama.drama_id}"
        full_episodes = f"{prefix}/full-episodes/{drama.slug}-{drama.drama_id}"
        infos = [
            {
                "episodeId": item.item_id,
                "episodeNo": item.number,
                "isLock": not item.free,
                "episodeCover": item.cover,
            }
            for item in drama.episodes
        ]
        chunk = [{**info, "url": drama.episode_page_path(info["episodeNo"])} for info in infos]
        record = self.netshort_record(drama, episode, expiry, self.next_render())
        free_here = record["isLock"] is False
        jsonld = {
            "@context": "https://schema.org",
            "@graph": [
                {
                    "@type": "TVSeries",
                    "@id": f"https://netshort.com/full-episodes/{drama.slug}-{drama.drama_id}",
                    "name": drama.name,
                    "numberOfEpisodes": drama.total,
                },
                {
                    "@type": "TVEpisode",
                    "@id": f"https://netshort.com{drama.episode_page_path(episode.number)}#episode",
                    "episodeNumber": episode.number,
                    "isAccessibleForFree": free_here,
                },
                {
                    "@type": "VideoObject",
                    "name": f"{drama.name} - EP {episode.number}",
                    "duration": f"PT{MEDIA_DURATION_S}S",
                    "embedUrl": f"https://netshort.com{drama.episode_page_path(episode.number)}",
                },
            ],
        }
        rows = []
        for row_id, payload in _rows_of(NETSHORT_TEMPLATE):
            if '"shortPlayDetailVo"' in payload and payload[:1] in "[{":
                data = json.loads(payload)
                holder = _find(data, "shortPlayDetailVo")
                assert holder is not None
                vo = holder["shortPlayDetailVo"]
                vo.update(
                    {
                        "shortPlayId": drama.drama_id,
                        "shortPlayName": drama.name,
                        "shortPlayUrl": player,
                        "fullEpisodeNameUrl": full_episodes,
                        "shortPlayCover": drama.cover,
                        "videoEpisodeInfos": infos,
                        "language": "en_US",
                        "languageDetail": {"en_US": {"value1": player, "value2": drama.total}},
                        "isDelisted": self.options.delisted,
                    }
                )
                holder["initialPlayEpisodeIndex"] = episode.number
                holder["initialCurrentEpisodeInfo"] = record
                holder["initialLinkUrl"] = (
                    f"https://netshort.com{drama.episode_page_path(episode.number)}"
                )
                payload = _dumps(data)
            elif '"episodeChunkList"' in payload and payload[:1] in "[{":
                data = json.loads(payload)
                holder = _find(data, "episodeChunkList")
                assert holder is not None
                holder["episodeChunkList"] = [{"name": f"1 - {drama.total}", "data": chunk}]
                holder["shortPlayId"] = drama.drama_id
                holder["shortPlayName"] = drama.name
                holder["initialPlayEpisodeIndex"] = episode.number
                payload = _dumps(data)
            elif payload.startswith("T") and '"@context"' in payload:
                payload = "T" + _dumps(jsonld)
            rows.append((row_id, payload))
        html = _PUSH_RE.sub("", NETSHORT_TEMPLATE)
        html = html.replace("</body>", _pushes(rows) + "</body>", 1)
        return _JSON_LD_RE.sub(
            lambda match: match.group(1) + _dumps(jsonld) + match.group(3), html, count=1
        )


def _cover_path(address: str) -> str:
    """The path a cover is requested at: the listed address without DramaBox's resize suffix,
    non-ASCII percent-encoded as a client sends it."""
    original = re.sub(r"@w=[0-9]+&h=[0-9]+$", "", address)
    return quote(urlsplit(original).path, safe="/%~-._")


def _with_next_data(template: str, data: dict[str, Any]) -> str:
    """The template with its ``__NEXT_DATA__`` replaced by ``data`` as Next writes it (``&``,
    ``<``, ``>`` as ``\\u0026``…)."""
    serialized = _js_string_literal(data)
    return _NEXT_DATA_RE.sub(
        lambda match: match.group(1) + serialized + match.group(3), template, count=1
    )


# --------------------------------------------------------------------------- the handler


class _Handler(BaseHTTPRequestHandler):
    server: FakeSitesServer

    def do_GET(self) -> None:
        server = self.server
        options = server.options
        parts = urlsplit(self.path)
        path, query = parts.path, parse_qs(parts.query, keep_blank_values=True)
        record: dict[str, Any] = {
            "path": path,
            "query_keys": tuple(sorted(query)),
            "header_names": tuple(sorted({name.lower() for name in self.headers})),
            "referer": self.headers.get("Referer"),
            "user_agent": self.headers.get("User-Agent"),
            "cookie": self.headers.get("Cookie") is not None,
        }

        def note(
            kind: str, status: int, drama: FakeDrama | None = None, number: int | None = None
        ) -> None:
            locked = False
            if drama is not None and number is not None:
                found = next((e for e in drama.episodes if e.number == number), None)
                locked = found is not None and not found.free
            server.record(
                SiteRequest(
                    kind=kind,
                    drama_id=drama.drama_id if drama is not None else None,
                    number=number,
                    locked=locked,
                    status=status,
                    **record,
                )
            )

        # -- DramaBox's drama page
        if (match := DRAMA_PATH_RE.match(path)) is not None:
            drama = server.drama(DRAMABOX, match.group("id"))
            if drama is None:
                note("drama-page", 404)
                return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            if self._refused(DRAMABOX, lambda status: note("drama-page", status, drama)):
                return None
            if not match.group("slug"):
                locale = f"/{match.group('locale')}" if match.group("locale") else ""
                location = f"{locale}/drama/{drama.drama_id}/{drama.slug}"
                if options.redirect_off_site:
                    location = f"http://localhost:{server.server_address[1]}{location}"
                note("drama-page", 301, drama)
                return self._redirect(location)
            note("drama-page", 200, drama)
            return self._html(server.dramabox_drama_page(drama), {"x-nextjs-cache": "HIT"})

        # -- DramaBox's episode page
        if (match := EPISODE_PATH_RE.match(path)) is not None:
            drama = server.drama(DRAMABOX, match.group("id"))
            number = int(match.group("n"))
            if drama is None or not any(e.number == number for e in drama.episodes):
                note("episode-page", 404, drama, number)
                return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            if self._refused(DRAMABOX, lambda status: note("episode-page", status, drama, number)):
                return None
            note("episode-page", 200, drama, number)
            return self._html(server.dramabox_episode_page(drama, drama.episode(number)), {})

        # -- NetShort's player page / an episode's own page
        if (match := PLAYER_PATH_RE.match(path)) is not None:
            drama = server.drama(NETSHORT, match.group("id"))
            number = int(match.group("n") or 1)
            if drama is None or not any(e.number == number for e in drama.episodes):
                note("player-page", 404, drama, number)
                return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            if self._refused(NETSHORT, lambda status: note("player-page", status, drama, number)):
                return None
            stale = options.netshort_stale_first and server.count_page(path) == 0
            note("player-page", 200, drama, number)
            return self._html(server.netshort_page(drama, drama.episode(number), stale=stale), {})

        if FULL_EPISODES_RE.match(path):
            note("full-episodes", 200)
            return self._html(NETSHORT_FULL_EPISODES, {})

        if path.startswith(FREE_SOURCE_PREFIX):
            note("free-source", 200)
            return self._send(HTTPStatus.OK, media_bytes("free-source", "0"), "video/mp4")
        if path.startswith(SUBTITLE_PREFIX):
            note("subtitle", 200)
            return self._send(HTTPStatus.OK, b"WEBVTT\n\n", "text/vtt")
        if path.startswith(SERVER_API_PREFIX):
            note("server-api", 404)
            return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

        # -- videos
        video = DRAMABOX_VIDEO_RE.match(path) or NETSHORT_VIDEO_RE.match(path)
        if video is not None:
            item_id = video.group("cid") if "cid" in video.groupdict() else video.group("id")
            found = server.episode_of_item(item_id)
            if found is None:
                note("video", 404)
                return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")
            drama, episode = found
            key = (drama.drama_id, episode.number)
            if drama.site == DRAMABOX:
                expiry_text = (query.get("Expires") or [""])[0]
            else:
                expiry_text = (query.get("auth_key") or [""])[0].split("-", 1)[0]
            expired = not expiry_text.isdigit() or int(expiry_text) <= time.time()
            served = server.count_media(key)
            if key in options.rate_limit_media:
                note("video", 429, drama, episode.number)
                return self._send(HTTPStatus.TOO_MANY_REQUESTS, b"rate limited", "text/plain")
            if (
                expired
                or key in options.media_403_always
                or (key in options.media_403_once and served == 0)
            ):
                note("video", 403, drama, episode.number)
                return self._send(HTTPStatus.FORBIDDEN, ACCESS_DENIED_XML, "application/xml")
            body = (
                drm_media_bytes(episode.item_id, "0")
                if key in options.drm_media
                else media_bytes(episode.item_id, "0")
            )
            note("video", 200, drama, episode.number)
            if key in options.truncate_media:
                return self._send_truncated(body, "video/mp4")
            return self._send(HTTPStatus.OK, body, "video/mp4")

        # -- covers
        drama_of, number_of = server.cover_paths.get(path, (None, None))
        cover = DRAMABOX_COVER_RE.match(path)
        if cover is not None:
            body = cover_bytes(cover.group("cid"))
            return self._cover(note, "image/jpeg", body, drama_of, number_of)
        book = DRAMABOX_BOOK_COVER_RE.match(path)
        if book is not None:
            body = cover_bytes(book.group("id"))
            return self._cover(note, "image/jpeg", body, drama_of, number_of)
        if NETSHORT_COVER_RE.match(path):
            return self._cover(note, "image/webp", WEBP_COVER, drama_of, number_of)

        note("other", 404)
        return self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

    # -- answers ----------------------------------------------------------------------------------

    def _refused(self, site: str, note: Any) -> bool:
        """Answer a page request of ``site`` with its refusal mode, if one is on."""
        options = self.server.options
        if site in options.rate_limit_pages:
            note(429)
            self._send(HTTPStatus.TOO_MANY_REQUESTS, b"Too Many Requests", "text/plain")
            return True
        if site in options.block_pages:
            note(options.block_status)
            page = CLOUDFRONT_BLOCK_PAGE if site == DRAMABOX else CLOUDFLARE_INTERSTITIAL
            self._send(HTTPStatus(options.block_status), page.encode(), "text/html; charset=utf-8")
            return True
        return False

    def _cover(
        self, note: Any, content_type: str, body: bytes, drama: FakeDrama | None, number: int | None
    ) -> None:
        if self.server.options.rate_limit_covers:
            note("cover", 429, drama, number)
            return self._send(HTTPStatus.TOO_MANY_REQUESTS, b"rate limited", "text/plain")
        note("cover", 200, drama, number)
        return self._send(HTTPStatus.OK, body, content_type)

    def _html(self, html: str, headers: dict[str, str]) -> None:
        body = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, no-cache, no-store, max-age=0")
        for name, value in headers.items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(HTTPStatus.MOVED_PERMANENTLY)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_truncated(self, body: bytes, content_type: str) -> None:
        """Announce the whole body, send ``TRUNCATE_RATIO`` of it and drop the connection."""
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[: int(len(body) * TRUNCATE_RATIO)])
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, format: str, *args: Any) -> None:
        """Silence the access log (it would echo request lines, signed queries included)."""


# --------------------------------------------------------------------------- the context manager


class FakeSites:
    """``with FakeSites(dramabox_list_expiry="expired") as sites: ... sites.origin_map ...``."""

    def __init__(self, **options: Any) -> None:
        self.options = FakeSitesOptions(**options)
        self._server: FakeSitesServer | None = None
        self._thread: threading.Thread | None = None

    def __enter__(self) -> FakeSites:
        self._server = FakeSitesServer(self.options)
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        assert self._server is not None and self._thread is not None
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)

    @property
    def server(self) -> FakeSitesServer:
        assert self._server is not None
        return self._server

    @property
    def base_url(self) -> str:
        return self.server.base_url

    @property
    def origin_map(self) -> dict[str, str]:
        """Every real origin of both sites -> this server."""
        return dict.fromkeys(ORIGINS, self.base_url)

    @property
    def cli_args(self) -> list[str]:
        """The CLI's hidden ``--site-base-url ORIGIN=BASE`` for every origin."""
        args: list[str] = []
        for origin in ORIGINS:
            args += ["--site-base-url", f"{origin}={self.base_url}"]
        return args

    @property
    def requests(self) -> list[SiteRequest]:
        with self.server.lock:
            return list(self.server.requests)

    def of_kind(self, *kinds: str) -> list[SiteRequest]:
        return [request for request in self.requests if request.kind in kinds]

    @property
    def pages(self) -> list[SiteRequest]:
        return self.of_kind("drama-page", "episode-page", "player-page", "full-episodes")

    @property
    def videos(self) -> list[SiteRequest]:
        return self.of_kind("video")

    @property
    def covers(self) -> list[SiteRequest]:
        return self.of_kind("cover")

    @property
    def forbidden(self) -> list[SiteRequest]:
        """Requests DramaFetch must never make: anything about a locked episode (its page, its
        video, its cover), a preview, a subtitle, a ``/full-episodes/`` page, DramaBox's
        ``/server_api/``."""
        return [
            request
            for request in self.requests
            if request.locked
            or request.kind in ("free-source", "subtitle", "full-episodes", "server-api")
        ]

    def drama(self, site: str, drama_id: str) -> FakeDrama:
        found = self.server.drama(site, drama_id)
        assert found is not None
        return found

    @property
    def dramabox_owner(self) -> FakeDrama:
        return self.server.dramas[0]

    @property
    def dramabox_complete(self) -> FakeDrama:
        return self.server.dramas[1]

    @property
    def netshort_owner(self) -> FakeDrama:
        return self.server.dramas[2]

    @property
    def netshort_complete(self) -> FakeDrama:
        return self.server.dramas[3]


#: The media the fake serves for an episode is ``MEDIA_SIZE`` bytes (``fake_tiktok.media_bytes``).
__all__ = [
    "DRAMABOX",
    "FAKE_SECRET",
    "MEDIA_SIZE",
    "NETSHORT",
    "ORIGINS",
    "WEBP_COVER",
    "FakeDrama",
    "FakeEpisode",
    "FakeSites",
    "FakeSitesOptions",
    "SiteRequest",
]
