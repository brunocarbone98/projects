"""5.1.0, DramaBox and NetShort: the stdlib network layer (``sites.net``, against a local server:
one same-origin redirect at most, no cookie jar, no Referer, a Chrome user agent, a test origin
map that refuses any other origin before it leaves), the site discovery (``sites.discovery``) and
the site engine (``downloader_site``) with a scripted transport — the gate, the one fresh read of
an episode's own page, the browser engine's body checks, the cover, the never-asked locked
episodes —, and how the engine, the CLI, the cooldown and the web take a site's drama. Nothing
here reaches a real site and nothing sleeps for real."""

from __future__ import annotations

import http.client
import json
import random
import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from dramafetch import cli, engine
from dramafetch.cooldown import active_cooldown, cooldown_message, read_cooldown, record_block
from dramafetch.downloader_site import MAX_GETS_PER_EPISODE, SiteDownloader
from dramafetch.errors import (
    DiscoveryError,
    SiteBlockedError,
    SiteRateLimitedError,
)
from dramafetch.manifest import Manifest, manifest_path, series_dir
from dramafetch.media import INCOMPLETE_PREFIX
from dramafetch.models import (
    DRM_MESSAGE,
    DiscoveryOptions,
    DownloadOptions,
    DownloadResult,
    DownloadStatus,
    Episode,
    Series,
    SeriesRef,
)
from dramafetch.sites import dramabox, netshort, parse_site_url
from dramafetch.sites.base import NEVER_ASKED_TEXT, PageAnswer
from dramafetch.sites.discovery import SiteDiscovery
from dramafetch.sites.net import (
    MediaAnswer,
    SiteNetError,
    TransferCutError,
    UrllibTransport,
)
from dramafetch.web.jobs import GuardedDownloader
from dramafetch.web.server import run_server
from encrypted_mp4 import encrypted_mp4

FIXTURES = Path(__file__).parent / "fixtures"
SITE_FIXTURES = FIXTURES / "sites"
DB_LINK = "https://www.dramabox.com/es/drama/42000026799/The-Racer-I-Should-Hate"
LOCKED_PAGE = "dramabox/crafted_episode_page_locked.html"
NS_LINK = "https://netshort.com/full-episodes/full-throttle-with-my-rival-2103011204422307841"
LIST_EXPIRES = 1796508000  # the drama page's addresses
DB_NOW = LIST_EXPIRES - 30 * 3600
NS_NOW = 1797000000
TINY = (FIXTURES / "tiny.mp4").read_bytes()
#: A JPEG by its magic (thumbnails.image_kind decides by the bytes) and large enough to be one.
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 600 + b"\xff\xd9"
WEBP = b"RIFF" + (600).to_bytes(4, "little") + b"WEBPVP8 " + b"\x00" * 592


def _padded(body: bytes, size: int = 128 * 1024) -> bytes:
    """``body`` followed by one top-level ``free`` box up to ``size`` (a valid MP4, 3 s)."""
    pad = size - len(body)
    return body + pad.to_bytes(4, "big") + b"free" + b"\x00" * (pad - 8)


VIDEO = _padded(TINY)
ENCRYPTED = _padded(encrypted_mp4(TINY))


def _page(name: str) -> str:
    return (SITE_FIXTURES / name).read_text(encoding="utf-8")


def _three_seconds(text: str) -> str:
    """A fixture page whose durations say what the test media lasts (3 s)."""
    text = re.sub(r'"duration":\d+', '"duration":3000', text)
    return re.sub(r'(\\"duration\\":\\")[0-9.]+(\\")', r"\g<1>3.000\2", text)


def _db_series(text: str | None = None, *, expires: int = LIST_EXPIRES) -> Series:
    ref = parse_site_url(DB_LINK)
    assert ref is not None
    page = _three_seconds(text if text is not None else _page("dramabox/dramabox_drama_page.html"))
    page = page.replace(f"Expires={LIST_EXPIRES}", f"Expires={expires}")
    return dramabox.parse_listing(ref, PageAnswer(200, DB_LINK, page))


def _ns_series() -> Series:
    ref = parse_site_url(NS_LINK)
    assert ref is not None
    page = _three_seconds(_page("netshort/episode_ep1.html"))
    return netshort.parse_listing(ref, PageAnswer(200, netshort.listing_url(ref), page))


def _db_episode_page(*, expires: int, name: str = "dramabox/dramabox_episode_page.html") -> str:
    return _three_seconds(_page(name)).replace(f"Expires={LIST_EXPIRES}", f"Expires={expires}")


class ScriptedTransport:
    """A :class:`~dramafetch.sites.net.SiteTransport` that answers from a script: ``pages`` and
    ``media`` map an address to an answer (a list is used up in order, its last one repeated), an
    exception is raised; ``calls`` logs ``(kind, url)`` in order."""

    def __init__(self) -> None:
        self.pages: dict[str, Any] = {}
        self.media_answers: dict[str, Any] = {}
        self.calls: list[tuple[str, str]] = []

    @staticmethod
    def _next(script: dict[str, Any], url: str) -> Any:
        answer = script[url]
        if isinstance(answer, list):
            answer = answer.pop(0) if len(answer) > 1 else answer[0]
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def page(self, url: str) -> PageAnswer:
        self.calls.append(("page", url))
        return self._next(self.pages, url)

    def media(self, url: str, *, accept: str, limit: int) -> MediaAnswer:
        self.calls.append(("media", url))
        return self._next(self.media_answers, url)


def _ok(body: bytes, content_type: str = "video/mp4") -> MediaAnswer:
    return MediaAnswer(200, "x", content_type, len(body), body)


def _status(status: int) -> MediaAnswer:
    return MediaAnswer(status, "x", "application/xml", None, b"")


@dataclass
class Engine:
    transport: ScriptedTransport = field(default_factory=ScriptedTransport)
    sleeps: list[float] = field(default_factory=list)
    now: float = DB_NOW

    def downloader(self) -> SiteDownloader:
        return SiteDownloader(
            lambda _map: self.transport,
            sleep=self.sleeps.append,
            rng=random.Random(7),
            clock=lambda: self.now,
        )


def _options(tmp_path: Path, **overrides: Any) -> DownloadOptions:
    settings: dict[str, Any] = {"out_dir": tmp_path, "series_name": "The Racer I Should Hate"}
    settings.update(overrides)
    return DownloadOptions(**settings)


def _video_url(episode: Episode) -> str:
    assert episode.raw is not None
    return str(episode.raw["mp4"])


# --------------------------------------------------------------------------- the network layer


@dataclass
class Seen:
    path: str
    headers: dict[str, str]


class _SiteHandler(BaseHTTPRequestHandler):
    server: _SiteServer

    def do_GET(self) -> None:
        self.server.seen.append(Seen(self.path, {k.lower(): v for k, v in self.headers.items()}))
        port = self.server.server_address[1]
        routes: dict[str, Callable[[], None]] = {
            "/page": lambda: self._answer(200, b"<html>page</html>", "text/html; charset=utf-8"),
            "/again": lambda: self._answer(200, b"again", "text/html"),
            "/once": lambda: self._redirect("/page"),
            "/twice": lambda: self._redirect("/once"),
            "/off-site": lambda: self._redirect(f"http://localhost:{port}/page"),
            "/video": lambda: self._answer(200, VIDEO, "video/mp4"),
            "/forbidden": lambda: self._answer(403, b"<Error>AccessDenied</Error>", "text/xml"),
            "/not-found": lambda: self._answer(404, b"gone", "text/plain"),
            "/cut": self._cut,
            "/big": lambda: self._answer(200, b"x" * 4096, "video/mp4"),
            "/%E6%AF%94.image": lambda: self._answer(200, WEBP, "image/webp"),
        }
        routes.get(self.path.split("?")[0], lambda: self._answer(404, b"", "text/plain"))()

    def _answer(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", "__cf_bm=planted; Path=/")
        self.end_headers()
        self.wfile.write(body)

    def _redirect(self, location: str) -> None:
        self.send_response(301)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _cut(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "video/mp4")
        self.send_header("Content-Length", str(len(VIDEO)))
        self.end_headers()
        self.wfile.write(VIDEO[: len(VIDEO) // 2])
        self.wfile.flush()
        self.close_connection = True

    def log_message(self, format: str, *args: Any) -> None:
        """Quiet."""


class _SiteServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _SiteHandler)
        self.seen: list[Seen] = []

    def handle_error(self, request: Any, client_address: Any) -> None:
        """A cut transfer is no error worth a traceback."""


@pytest.fixture
def site_server() -> Iterator[_SiteServer]:
    server = _SiteServer()
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


def _base(server: _SiteServer) -> str:
    return f"http://127.0.0.1:{server.server_address[1]}"


def test_a_page_follows_one_same_origin_redirect_and_names_the_real_origin(site_server):
    transport = UrllibTransport({"https://www.dramabox.com": _base(site_server)})
    answer = transport.page("https://www.dramabox.com/once")
    assert (answer.status, answer.url, answer.text) == (
        200,
        "https://www.dramabox.com/page",
        "<html>page</html>",
    )
    again = transport.page("https://www.dramabox.com/again")
    assert again.status == 200
    first, _, third = site_server.seen
    # no cookie jar: the cookie the site set is never sent back; no Referer; a Chrome user agent
    assert "cookie" not in third.headers and "referer" not in first.headers
    assert re.search(r"Chrome/\d+\.0\.0\.0 Safari/537\.36$", first.headers["user-agent"])
    assert "HeadlessChrome" not in first.headers["user-agent"]
    assert first.headers["accept"].startswith("text/html")


def test_a_second_redirect_and_one_to_another_origin_are_refused(site_server):
    transport = UrllibTransport({"https://netshort.com": _base(site_server)})
    with pytest.raises(SiteNetError, match="redirected more than once"):
        transport.page("https://netshort.com/twice")
    with pytest.raises(SiteNetError, match="redirected to another site"):
        transport.page("https://netshort.com/off-site")
    assert [seen.path for seen in site_server.seen] == ["/twice", "/once", "/off-site"]


def test_under_a_test_map_an_origin_it_does_not_name_is_never_requested(site_server):
    transport = UrllibTransport({"https://www.dramabox.com": _base(site_server)})
    with pytest.raises(SiteNetError, match="not in the test origin map; nothing was requested"):
        transport.page("https://netshort.com/page")
    with pytest.raises(SiteNetError, match="not in the test origin map"):
        transport.media("https://hwvideoseo.dramaboxdb.com/video", accept="*/*", limit=10**6)
    assert site_server.seen == []


@pytest.mark.parametrize(
    "path",
    [
        "/drama/41000102010/..\\..\\server_api\\honey",
        "/drama/41000102010/..",
        "/drama/41000102010/./x",
        "/drama/41000102010/%2e%2e",
        "/drama/41000102010/.%2E/x",
        "/drama/41000102010/..%2F..%2Fserver_api%2Fhoney",
        "/video/1_x%5c..%5c..%5cserver_api/2_Episode-1",
        # a C0 control, a space or DEL: a browser trims them from the end of an address and
        # drops a tab anywhere — `..\x01` is `..` to Chrome, `/drama/41000102010/..\x01` the
        # site's `/drama/`
        "/drama/41000102010/..\x01",
        "/es/drama/41000102010/..\x1b",
        "/drama/41000102010/.\x00",
        "/drama/41000102010/..\x1f",
        "/drama/41000102010/.. ",
        "/drama/41000102010/..\x7f",
        "/drama/41000102010/x\ty",
        "/video/41000102010_..\x01/901576099_Episode-50",
    ],
)
def test_a_page_address_that_is_not_one_plain_path_is_never_requested(site_server, path):
    """A browser reads ``\\`` as ``/``, resolves dot segments and trims a C0 control or a space
    from the end of an address, a server may decode ``%2F`` and ``%5C``: a page address that holds
    one would be another page of the site than the one built — refused before it leaves, whatever
    made it."""
    transport = UrllibTransport({"https://www.dramabox.com": _base(site_server)})
    with pytest.raises(SiteNetError, match="is not one plain path; nothing was requested"):
        transport.page(f"https://www.dramabox.com{path}")
    assert site_server.seen == []
    assert transport.page("https://www.dramabox.com/page").status == 200
    assert [seen.path for seen in site_server.seen] == ["/page"]


def test_media_answers_carry_their_status_and_a_cut_transfer_is_said(site_server):
    origin = "https://hwvideoseo.dramaboxdb.com"
    transport = UrllibTransport({origin: _base(site_server)})
    video = transport.media(f"{origin}/video?Expires=1&Signature=s", accept="*/*", limit=10**6)
    assert (video.status, video.content_type, video.announced, video.body) == (
        200,
        "video/mp4",
        len(VIDEO),
        VIDEO,
    )
    assert transport.media(f"{origin}/forbidden", accept="*/*", limit=10**6).status == 403
    # a transfer the server ends early: the body as it came, shorter than it announced — the
    # site engine's Content-Length check (the browser engine's) then fails the episode at once
    cut = transport.media(f"{origin}/cut", accept="*/*", limit=10**6)
    assert cut.announced == len(VIDEO) and len(cut.body) == len(VIDEO) // 2
    with pytest.raises(SiteNetError, match="more than DramaFetch reads"):
        transport.media(f"{origin}/big", accept="*/*", limit=100)
    # an error page is an answer, not an exception
    assert UrllibTransport({origin: _base(site_server)}).page(f"{origin}/not-found").status == 404
    # an address outside ASCII is sent percent-encoded, as a browser sends it
    cover = transport.media(f"{origin}/比.image", accept="image/*", limit=10**6)
    assert cover.body == WEBP and site_server.seen[-1].path == "/%E6%AF%94.image"


# --------------------------------------------------------------------------- the site discovery


def test_the_discovery_reads_one_page_after_the_list_page_pause():
    transport = ScriptedTransport()
    url = "https://www.dramabox.com/es/drama/42000026799/The-Racer-I-Should-Hate"
    transport.pages[url] = PageAnswer(200, url, _page("dramabox/dramabox_drama_page.html"))
    sleeps: list[float] = []
    discovery = SiteDiscovery(lambda _map: transport, sleep=sleeps.append, rng=random.Random(3))
    ref = parse_site_url(DB_LINK)
    assert ref is not None
    series = engine.resolve(ref, DiscoveryOptions(), discovery)
    assert series.name == "The Racer I Should Hate" and len(series.episodes) == 6
    assert transport.calls == [("page", url)]
    (pause,) = sleeps
    assert 0.8 <= pause <= 1.6  # DiscoveryOptions.page_delay_s times 1.0-2.0


@pytest.mark.parametrize(
    ("status", "text", "error", "cooldown"),
    [
        (429, "", SiteRateLimitedError, True),
        (403, "", SiteBlockedError, True),
        (200, _page("dramabox/crafted_block_page.html"), SiteBlockedError, True),
        (404, "not found", DiscoveryError, False),
        (500, "oops", DiscoveryError, False),
    ],
)
def test_a_refused_drama_page_is_a_stop_and_the_cooldown(status, text, error, cooldown):
    transport = ScriptedTransport()
    transport.pages[DB_LINK] = PageAnswer(status, DB_LINK, text)
    discovery = SiteDiscovery(lambda _map: transport, sleep=lambda _s: None)
    ref = parse_site_url(DB_LINK)
    assert ref is not None
    with pytest.raises(error) as raised:
        engine.resolve(ref, DiscoveryOptions(page_delay_s=0), discovery)
    recorded = active_cooldown()
    assert (recorded is not None) is cooldown
    if cooldown:
        assert recorded is not None and recorded.site == "DramaBox"
        assert recorded.source == "discovery"
        assert getattr(raised.value, "site", None) == "DramaBox"
        message = cooldown_message(recorded)
        assert message.startswith("DramaBox refused a request at")
        assert "before contacting any site again" in message
    assert transport.calls == [("page", DB_LINK)]  # one request, never a second knock


def test_a_network_failure_is_a_discovery_error_without_a_cooldown():
    transport = ScriptedTransport()
    transport.pages[DB_LINK] = SiteNetError("could not read the page from www.dramabox.com")
    ref = parse_site_url(DB_LINK)
    assert ref is not None
    with pytest.raises(DiscoveryError, match="could not read DramaBox's drama page"):
        SiteDiscovery(lambda _map: transport, sleep=lambda _s: None).discover(
            ref, DiscoveryOptions(page_delay_s=0)
        )
    assert active_cooldown() is None


def test_dump_raw_writes_what_was_read_with_no_signed_value(tmp_path):
    transport = ScriptedTransport()
    url = netshort.listing_url(parse_site_url(NS_LINK))  # type: ignore[arg-type]
    page = _page("netshort/episode_ep1.html").replace("REDACTED", "S3CR3T")
    transport.pages[url] = PageAnswer(200, url, page)
    ref = parse_site_url(NS_LINK)
    assert ref is not None
    dump = tmp_path / "raw"
    SiteDiscovery(lambda _map: transport, sleep=lambda _s: None).discover(
        ref, DiscoveryOptions(page_delay_s=0, dump_dir=dump)
    )
    assert sorted(p.name for p in dump.iterdir()) == ["page.html", "page.json", "page_url.txt"]
    for path in dump.iterdir():
        assert "S3CR3T" not in path.read_text(encoding="utf-8")
    data = json.loads((dump / "page.json").read_text(encoding="utf-8"))
    assert data["rows"] and data["jsonld"]
    assert "auth_key=1797511800-REDACTED" in (dump / "page.json").read_text(encoding="utf-8")
    assert (dump / "page_url.txt").read_text(encoding="utf-8").startswith(url)


# --------------------------------------------------------------------------- the site engine


def test_a_fresh_free_episode_costs_its_video_and_its_cover_and_nothing_else(tmp_path):
    series = _db_series()
    first = series.episode(1)
    run = Engine()
    run.transport.media_answers[_video_url(first)] = _ok(VIDEO)
    assert first.cover_url is not None
    run.transport.media_answers[first.cover_url] = _ok(JPEG, "image/jpeg")
    result = run.downloader().download(first, _options(tmp_path))
    assert result.status is DownloadStatus.DONE, result.message
    assert result.path == tmp_path / "The Racer I Should Hate - Episode 01.mp4"
    assert result.message == (
        "saved The Racer I Should Hate - Episode 01.mp4 (0.1 MiB) + cover embedded"
    )
    assert run.transport.calls == [("media", _video_url(first)), ("media", first.cover_url)]
    assert "@w=" not in first.cover_url  # the original JPEG, not the 100x135 thumbnail
    assert run.sleeps == []  # no page was read, so no page pause


@pytest.mark.parametrize("include_locked", [False, True])
def test_a_locked_episode_is_never_asked_for(tmp_path, include_locked):
    series = _db_series(_page("dramabox/crafted_locked_with_url.html"))
    locked = series.episode(10)
    assert locked.raw is not None and "mp4" in locked.raw  # an address it must never use
    run = Engine()
    result = run.downloader().download(locked, _options(tmp_path, include_locked=include_locked))
    assert result.status is DownloadStatus.SKIPPED_LOCKED
    assert result.message.startswith("looks locked: unlock=false — watch it in the DramaBox app")
    assert result.message.endswith("never asks DramaBox for a locked episode") is include_locked
    assert run.transport.calls == [] and run.sleeps == []


@pytest.mark.parametrize("now", [LIST_EXPIRES - 600, LIST_EXPIRES + 1])
def test_an_address_about_to_expire_costs_exactly_one_read_of_the_episodes_own_page(tmp_path, now):
    series = _db_series()
    first = series.episode(1)
    run = Engine(now=now)
    fresh = now + 24 * 3600
    page_url = first.page_url
    run.transport.pages[page_url] = PageAnswer(200, page_url, _db_episode_page(expires=fresh))
    fresh_url = _video_url(first).replace(f"Expires={LIST_EXPIRES}", f"Expires={fresh}")
    run.transport.media_answers[fresh_url] = _ok(VIDEO)
    result = run.downloader().download(first, _options(tmp_path, thumbnail="none"))
    assert result.status is DownloadStatus.DONE, result.message
    assert run.transport.calls == [("page", page_url), ("media", fresh_url)]
    assert len(run.sleeps) == 1 and 0.8 <= run.sleeps[0] <= 1.6  # the list-page pause


def test_an_episode_page_that_is_stale_too_fails_without_a_second_read(tmp_path):
    first = _db_series().episode(1)
    run = Engine(now=LIST_EXPIRES + 1)
    run.transport.pages[first.page_url] = PageAnswer(
        200, first.page_url, _db_episode_page(expires=LIST_EXPIRES)
    )
    result = run.downloader().download(first, _options(tmp_path))
    assert result.status is DownloadStatus.FAILED_UNAVAILABLE
    assert result.message == "DramaBox gave no usable play address (expired) in its own page"
    assert run.transport.calls == [("page", first.page_url)]


def test_a_media_403_is_not_this_address_one_fresh_read_then_the_new_one(tmp_path):
    first = _db_series().episode(1)
    run = Engine()
    fresh = LIST_EXPIRES + 3600
    run.transport.pages[first.page_url] = PageAnswer(
        200, first.page_url, _db_episode_page(expires=fresh)
    )
    fresh_url = _video_url(first).replace(f"Expires={LIST_EXPIRES}", f"Expires={fresh}")
    run.transport.media_answers[_video_url(first)] = _status(403)
    run.transport.media_answers[fresh_url] = _ok(VIDEO)
    result = run.downloader().download(first, _options(tmp_path, thumbnail="none"))
    assert result.status is DownloadStatus.DONE, result.message
    assert run.transport.calls == [
        ("media", _video_url(first)),
        ("page", first.page_url),
        ("media", fresh_url),
    ]
    assert active_cooldown() is None  # a media 403 is never a refusal


def test_the_read_a_stale_address_costs_is_the_one_fresh_read_its_refusal_fails_it(tmp_path):
    # the list's address about to expire costs one read of the episode's own page: THE fresh read
    # the episode may cost, so a refusal of the address it gave fails the episode — no second read
    first = _db_series().episode(1)
    run = Engine(now=LIST_EXPIRES + 1)
    fresh = LIST_EXPIRES + 24 * 3600
    run.transport.pages[first.page_url] = PageAnswer(
        200, first.page_url, _db_episode_page(expires=fresh)
    )
    fresh_url = _video_url(first).replace(f"Expires={LIST_EXPIRES}", f"Expires={fresh}")
    run.transport.media_answers[fresh_url] = _status(403)
    result = run.downloader().download(first, _options(tmp_path))
    assert result.status is DownloadStatus.FAILED_UNAVAILABLE
    assert result.message == (
        "DramaBox did not serve the episode (HTTP 403 from hwvideoseo.dramaboxdb.com)"
    )
    assert run.transport.calls == [("page", first.page_url), ("media", fresh_url)]
    assert len(run.sleeps) == 1  # one list-page pause: one page read
    assert active_cooldown() is None


def test_a_second_refusal_of_the_media_fails_the_episode_with_no_cooldown(tmp_path):
    first = _db_series().episode(1)
    run = Engine()
    run.transport.pages[first.page_url] = PageAnswer(
        200, first.page_url, _db_episode_page(expires=LIST_EXPIRES)
    )
    run.transport.media_answers[_video_url(first)] = _status(403)
    result = run.downloader().download(first, _options(tmp_path))
    assert result.status is DownloadStatus.FAILED_UNAVAILABLE
    assert result.message == (
        "DramaBox did not serve the episode (HTTP 403 from hwvideoseo.dramaboxdb.com)"
    )
    # the page gave the same address: no second request of it, no other page read
    assert run.transport.calls == [("media", _video_url(first)), ("page", first.page_url)]
    assert len([call for call in run.transport.calls if call[0] == "media"]) <= (
        MAX_GETS_PER_EPISODE
    )


@pytest.mark.parametrize(
    ("answer", "status", "message"),
    [
        (_status(429), DownloadStatus.FAILED_RATE_LIMITED, "rate limited (HTTP 429) by DramaBox"),
        (TransferCutError("cut"), DownloadStatus.FAILED, f"{INCOMPLETE_PREFIX}truncated body"),
        (
            MediaAnswer(200, "x", "video/mp4", len(VIDEO), VIDEO[:100_000]),
            DownloadStatus.FAILED,
            f"{INCOMPLETE_PREFIX}truncated body (100000 of {len(VIDEO)} bytes) from hwvideoseo",
        ),
        (_ok(ENCRYPTED), DownloadStatus.FAILED_UNAVAILABLE, DRM_MESSAGE),
        (_status(500), DownloadStatus.FAILED, "download failed: HTTP 500"),
    ],
)
def test_the_media_answers_meet_the_browser_engines_own_checks(tmp_path, answer, status, message):
    first = _db_series().episode(1)
    run = Engine()
    run.transport.media_answers[_video_url(first)] = answer
    result = run.downloader().download(first, _options(tmp_path))
    assert result.status is status and result.message.startswith(message)
    assert run.transport.calls == [("media", _video_url(first))]  # no other request, no cover
    assert list(tmp_path.iterdir()) == []  # nothing written, nothing kept


@pytest.mark.parametrize(
    ("page", "status", "message"),
    [
        (PageAnswer(429, "x", ""), DownloadStatus.FAILED_RATE_LIMITED, "DramaBox is rate-limiting"),
        (PageAnswer(403, "x", ""), DownloadStatus.FAILED_BLOCKED, "DramaBox refused the page"),
        (
            PageAnswer(200, "x", _page("dramabox/crafted_block_page.html")),
            DownloadStatus.FAILED_BLOCKED,
            "DramaBox answered with a block page",
        ),
        (PageAnswer(404, "x", ""), DownloadStatus.FAILED, "DramaBox answered HTTP 404"),
        (
            PageAnswer(200, "x", _db_episode_page(expires=LIST_EXPIRES + 9999, name=LOCKED_PAGE)),
            DownloadStatus.FAILED_UNAVAILABLE,
            "DramaBox marks the episode locked in its own page (unlock=false)",
        ),
    ],
)  # fmt: skip
def test_what_the_episodes_own_page_answers_decides_before_any_media_request(
    tmp_path, page, status, message
):
    first = _db_series().episode(1)
    run = Engine(now=LIST_EXPIRES + 1)  # the list's address is stale: the page must be read
    run.transport.pages[first.page_url] = page
    result = run.downloader().download(first, _options(tmp_path))
    assert result.status is status and result.message.startswith(message), result.message
    assert run.transport.calls == [("page", first.page_url)]


def test_a_refusal_of_the_episode_page_stops_the_run_and_starts_the_cooldown(tmp_path):
    series = _db_series(expires=LIST_EXPIRES)
    run = Engine(now=LIST_EXPIRES + 1)
    first = series.episode(1)
    run.transport.pages[first.page_url] = PageAnswer(429, first.page_url, "")
    results = engine.download_series(
        series,
        series.episodes,
        DownloadOptions(out_dir=tmp_path, delay_min_s=0, delay_max_s=0, rest_every=0),
        downloader=run.downloader(),
        sleep=lambda _s: None,
        rng=random.Random(1),
    )
    statuses = {result.episode.number: result.status for result in results}
    assert statuses[1] is DownloadStatus.FAILED_RATE_LIMITED
    assert statuses[2] is statuses[9] is DownloadStatus.FAILED_RATE_LIMITED  # stopped, no request
    assert statuses[10] is DownloadStatus.SKIPPED_LOCKED
    assert run.transport.calls == [("page", first.page_url)]
    recorded = read_cooldown()
    assert recorded is not None and (recorded.source, recorded.site) == ("dramabox", "DramaBox")


def test_netshort_reads_episode_ns_own_page_once_and_keeps_its_webp_cover(tmp_path):
    series = _ns_series()
    second = series.episode(2)
    page = _three_seconds(_page("netshort/episode_ep2.html"))
    run = Engine(now=NS_NOW)
    run.transport.pages[second.page_url] = PageAnswer(200, second.page_url, page)
    media = netshort.parse_episode(second, PageAnswer(200, second.page_url, page))
    (voucher,) = media.candidates
    run.transport.media_answers[voucher.url] = _ok(VIDEO)
    assert media.cover_url is not None
    run.transport.media_answers[media.cover_url] = _ok(WEBP, "image/webp")
    result = run.downloader().download(second, _options(tmp_path, series_name="Full Throttle"))
    assert result.status is DownloadStatus.DONE, result.message
    assert result.message.endswith("; cover: webp cannot be embedded; saved as file")
    assert (tmp_path / "Full Throttle - Episode 02.webp").read_bytes() == WEBP
    assert run.transport.calls == [
        ("page", second.page_url),
        ("media", voucher.url),
        ("media", media.cover_url),
    ]
    # episode 1's record came with the listing: no page read for it
    first = series.episode(1)
    (listed,) = netshort.parse_episode(first, None).candidates
    run.transport.calls.clear()
    run.transport.media_answers[listed.url] = _ok(VIDEO)
    result = run.downloader().download(first, _options(tmp_path, thumbnail="none"))
    assert result.status is DownloadStatus.DONE and run.transport.calls == [("media", listed.url)]


def test_a_stale_voucher_on_the_episodes_own_page_costs_one_more_read(tmp_path):
    series = _ns_series()
    second = series.episode(2)
    stale = _three_seconds(_page("netshort/episode_ep2.html"))
    fresh = stale.replace("auth_key=1797406952", "auth_key=1797906952")
    run = Engine(now=1797406952 - 60)  # the page's voucher expires within a minute
    run.transport.pages[second.page_url] = [
        PageAnswer(200, second.page_url, stale),
        PageAnswer(200, second.page_url, fresh),
    ]
    (voucher,) = netshort.parse_episode(second, PageAnswer(200, "x", fresh)).candidates
    run.transport.media_answers[voucher.url] = _ok(VIDEO)
    result = run.downloader().download(second, _options(tmp_path, thumbnail="none"))
    assert result.status is DownloadStatus.DONE, result.message
    assert run.transport.calls == [
        ("page", second.page_url),
        ("page", second.page_url),
        ("media", voucher.url),
    ]
    assert len(run.sleeps) == 2  # each page read after the list-page pause


def test_a_cover_off_the_sites_image_hosts_is_never_requested(tmp_path):
    first = _db_series().episode(1)
    first.cover_url = "https://p16-sign-sg.tiktokcdn.com/cover.jpeg"
    first.raw = {**(first.raw or {}), "cover": first.cover_url}
    run = Engine()
    run.transport.media_answers[_video_url(first)] = _ok(VIDEO)
    result = run.downloader().download(first, _options(tmp_path))
    assert result.status is DownloadStatus.DONE
    assert result.message.endswith("; cover: not on DramaBox's image host")
    assert run.transport.calls == [("media", _video_url(first))]


def test_a_dry_run_says_what_it_would_request_and_requests_nothing(tmp_path):
    first = _db_series().episode(1)
    run = Engine()
    result = run.downloader().download(first, _options(tmp_path, dry_run=True))
    assert (result.status, result.message) == (
        DownloadStatus.DRY_RUN,
        "would download from hwvideoseo.dramaboxdb.com + cover",
    )
    second = _ns_series().episode(2)
    result = run.downloader().download(second, _options(tmp_path, dry_run=True))
    assert result.message == "would read the episode's page on NetShort first + cover"
    assert run.transport.calls == []


def test_no_message_carries_a_signed_value(tmp_path):
    first = _db_series().episode(1)
    run = Engine()
    run.transport.media_answers[_video_url(first)] = SiteNetError(
        "could not reach hwvideoseo.dramaboxdb.com: timed out"
    )
    result = run.downloader().download(first, _options(tmp_path))
    assert result.status is DownloadStatus.FAILED
    assert "Signature" not in result.message and "Expires" not in result.message
    assert result.message == "could not reach hwvideoseo.dramaboxdb.com: timed out"


# --------------------------------------------------------------------------- the engine


def test_a_sites_drama_gets_the_site_engine_whatever_the_engine_flag_says():
    for name in ("yt-dlp", "browser"):
        assert isinstance(
            engine.make_downloader(DownloadOptions(engine=name), "dramabox"), SiteDownloader
        )
    with pytest.raises(ValueError, match="unknown download engine"):
        engine.make_downloader(DownloadOptions(engine="wget"), "netshort")
    ref = parse_site_url(NS_LINK)
    assert ref is not None
    assert isinstance(
        engine.discovery_for(ref, DiscoveryOptions(strategy="browser")), SiteDiscovery
    )


def test_the_report_names_whose_list_it_is():
    series = _db_series()
    results = [
        DownloadResult(e, DownloadStatus.DONE if not e.locked else DownloadStatus.SKIPPED_LOCKED)
        for e in series.episodes
    ]
    line = engine.report_line(engine.series_report(series, results))
    assert line == (
        "incomplete: 3 of 48 — 3 locked (10, 11, 48); episodes 3-8, 12-47 missing from "
        "DramaBox's list"
    )
    skipped = engine.series_report(
        None,
        [DownloadResult(series.episode(1), DownloadStatus.SKIPPED_EXISTS)],
        skipped_complete=True,
        series_id=series.series_id,
        checked_ago_s=7200,
    )
    skipped = replace(skipped, locked=1, locked_numbers=(10,))
    # a site's locked episode is not downloaded once unlocked either: no --recheck hint
    assert engine.report_line(skipped) == (
        "complete, nothing to do: 1 episode already on disk, 1 locked (10) (checked 2 h ago)"
    )
    guessed = replace(
        engine.series_report(series, results), guessed_locked=1, guessed_locked_numbers=(5,)
    )
    assert "1 free episode not asked for (5): DramaBox's list made it look locked" in (
        engine.report_line(guessed)
    )


def test_a_sites_missing_episodes_rows_name_the_sites_list_never_tiktoks(tmp_path, capsys):
    """The row of a number a DramaBox or NetShort list lacks names that site's list — `not in
    DramaBox's list`, `… this time`, `…: it ended early` — and still reads as such a row
    (`engine.is_not_listed`: made without a request, a gap of the list, never a failure); the CLI's
    note names it too. TikTok's rows read as before."""
    series = _db_series()
    again = engine.not_listed_results(series, engine.unlisted_requested(series, "3-4"), again=True)
    assert [(r.episode.number, r.status, r.message) for r in again] == [
        (3, DownloadStatus.FAILED_UNAVAILABLE, "not in DramaBox's list this time"),
        (4, DownloadStatus.FAILED_UNAVAILABLE, "not in DramaBox's list this time"),
    ]
    whole = engine.not_listed_results(series, series.missing_numbers or [])
    assert len(whole) == 42 and {r.message for r in whole} == {"not in DramaBox's list"}
    ns = _ns_series()
    ns.early_end = "the list ended before its count"
    last = max(ns.numbers)
    ended = engine.not_listed_results(ns, [last + 1])
    assert [r.message for r in ended] == ["not in NetShort's list: it ended early"]
    for row in [*again, *whole, *ended]:
        assert engine.is_not_listed(row) and "TikTok" not in row.message
    report = engine.series_report(series, again)
    assert report.failed == 0 and report.gaps[:2] == (3, 4)  # missing from the list, not failed
    assert "episodes 3-8, 12-47 missing from DramaBox's list" in engine.report_line(report)
    tiktok = Series("7000000000000000001", "Name", [series.episodes[0]])
    assert [r.message for r in engine.not_listed_results(tiktok, [2], again=True)] == [
        "not in TikTok's list this time"
    ]
    printer = cli._SeriesPrinter(
        DownloadOptions(out_dir=tmp_path), "3-4", total=1, pacing=engine.PacingState()
    )
    ref = parse_site_url(DB_LINK)
    assert ref is not None
    printer.start(engine.SeriesStart(ref, series, series.name or "", tmp_path, []))
    assert "requested episodes DramaBox's list does not hold: 3-4" in capsys.readouterr().err


def test_a_sites_folder_and_state_never_meet_tiktoks(tmp_path):
    netshort_id = "netshort:2103011204422307841"
    tiktok = Series("2103011204422307841", "Same Digits", [])
    site = Series(netshort_id, "Same Digits", [])
    assert series_dir(tmp_path, tiktok).name == "Same Digits [2103011204422307841]"
    assert series_dir(tmp_path, site).name == "Same Digits [netshort-2103011204422307841]"
    for series in (tiktok, site):
        directory = series_dir(tmp_path, series)
        directory.mkdir()
        Manifest(manifest_path(directory), series.series_id, series.name).save()
    assert engine.find_series_dir(tmp_path, netshort_id) == series_dir(tmp_path, site)
    assert engine.find_series_dir(tmp_path, "2103011204422307841") == series_dir(tmp_path, tiktok)
    kept, notes = engine.dedupe_refs(
        [SeriesRef("2103011204422307841"), SeriesRef(netshort_id), SeriesRef(netshort_id)]
    )
    assert [ref.series_id for ref in kept] == ["2103011204422307841", netshort_id]
    assert notes == [f"duplicate: {netshort_id}"]


class _Recorder:
    def __init__(self) -> None:
        self.episodes: list[int] = []

    def download(self, episode: Episode, options: DownloadOptions) -> DownloadResult:
        self.episodes.append(episode.number)
        return DownloadResult(episode, DownloadStatus.DONE, message="done")


def test_include_locked_neither_pauses_nor_asks_for_a_sites_locked_episode(tmp_path):
    series = _db_series()
    recorder = _Recorder()
    pauses: list[float] = []
    results = engine.download_series(
        series,
        series.episodes,
        DownloadOptions(out_dir=tmp_path, include_locked=True, rest_every=0),
        downloader=recorder,
        sleep=pauses.append,
        rng=random.Random(2),
    )
    assert recorder.episodes == [1, 2, 9]
    locked = [r for r in results if r.status is DownloadStatus.SKIPPED_LOCKED]
    assert [r.episode.number for r in locked] == [10, 11, 48]
    assert locked[0].message == (
        "looks locked: unlock=false — watch it in the DramaBox app; DramaFetch never asks "
        "DramaBox for a locked episode"
    )
    assert len(pauses) == 2  # between the three free episodes only


# --------------------------------------------------------------------------- the cooldown


def test_a_sites_refusal_names_the_site_and_tiktoks_reads_as_before(tmp_path):
    record_block("DramaBox is rate-limiting this address (HTTP 429)", "discovery", site="DramaBox")
    stored = json.loads((tmp_path / "cooldown.json").read_text(encoding="utf-8"))
    assert stored["site"] == "DramaBox"
    recorded = active_cooldown()
    assert recorded is not None and recorded.site == "DramaBox"
    assert cooldown_message(recorded).startswith("DramaBox refused a request at ")
    assert "before contacting any site again" in cooldown_message(recorded)
    record_block("HTTP 429", "browser")
    tiktok = active_cooldown()
    assert tiktok is not None and tiktok.site is None
    assert cooldown_message(tiktok).startswith("TikTok refused a request at ")
    assert "before contacting TikTok again" in cooldown_message(tiktok)
    assert "site" not in json.loads((tmp_path / "cooldown.json").read_text(encoding="utf-8"))
    record_block("x", "discovery", site="Drama<Box>\n")
    assert read_cooldown().site == "DramaBox"  # type: ignore[union-attr]


def test_a_tiktok_cooldown_keeps_a_site_waiting_too(tmp_path, capsys):
    record_block("HTTP 429", "browser")
    assert cli.main(["download", DB_LINK, "--out", str(tmp_path)]) == 5
    assert "TikTok refused a request" in capsys.readouterr().err


# --------------------------------------------------------------------------- the CLI


@pytest.fixture
def no_batch(monkeypatch: pytest.MonkeyPatch) -> list[list[SeriesRef]]:
    batches: list[list[SeriesRef]] = []

    def run_batch(refs: list[SeriesRef], *args: Any, **kwargs: Any) -> list[Any]:
        batches.append(refs)
        return []

    monkeypatch.setattr(engine, "run_batch", run_batch)
    return batches


def test_engine_yt_dlp_named_with_a_sites_link_is_a_usage_error_before_any_request(
    tmp_path, capsys, no_batch
):
    code = cli.main(["download", DB_LINK, "--engine", "yt-dlp", "--out", str(tmp_path)])
    assert code == 2
    assert "DramaBox has no yt-dlp extractor; DramaFetch downloads it itself" in (
        capsys.readouterr().err
    )
    assert no_batch == []
    # without the flag, or with --engine browser, the site engine is used
    assert cli.main(["download", DB_LINK, NS_LINK, "--out", str(tmp_path)]) == 0
    assert cli.main(["download", NS_LINK, "--engine", "browser", "--out", str(tmp_path)]) == 0
    assert [[ref.series_id for ref in refs] for refs in no_batch] == [
        ["dramabox:42000026799", "netshort:2103011204422307841"],
        ["netshort:2103011204422307841"],
    ]


def test_a_site_only_batch_does_not_warn_about_yt_dlp(tmp_path, capsys, monkeypatch, no_batch):
    monkeypatch.setattr(cli, "impersonate_target", lambda: None)
    assert cli.main(["download", DB_LINK, "--out", str(tmp_path)]) == 0
    assert "impersonate" not in capsys.readouterr().err
    assert cli.main(["download", DB_LINK, "7699393770256782354", "--out", str(tmp_path)]) == 0
    assert "cannot impersonate" in capsys.readouterr().err


def test_site_base_url_takes_origin_equals_base(tmp_path, capsys, no_batch):
    argv = ["download", DB_LINK, "--out", str(tmp_path)]
    assert cli.main([*argv, "--site-base-url", "nonsense"]) == 2
    assert "--site-base-url 'nonsense': expected ORIGIN=BASE" in capsys.readouterr().err
    parser = cli.build_parser()
    args = parser.parse_args(
        [
            *argv,
            "--site-base-url",
            "https://www.dramabox.com=http://127.0.0.1:9/",
            "--page-delay",
            "0",
        ]
    )
    cli._validate(args, parser)
    assert cli._discovery_options(args).site_base_urls == {
        "https://www.dramabox.com": "http://127.0.0.1:9"
    }
    options = cli._download_options(args)
    assert options.site_base_urls == {"https://www.dramabox.com": "http://127.0.0.1:9"}
    assert options.page_delay_s == 0.0


def test_info_shows_the_site(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(engine, "resolve", lambda ref, options, discovery=None: _db_series())
    assert cli.main(["info", DB_LINK, "--out", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0] == (
        "Series: The Racer I Should Hate [dramabox:42000026799] (DramaBox) — 6 episodes listed "
        "(DramaBox announces 48)"
    )
    assert "locked: unlock=false" in out
    assert cli.main(["info", DB_LINK, "--json", "--out", str(tmp_path)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert (data["site"], data["site_name"]) == ("dramabox", "DramaBox")
    assert data["episodes"][0]["site"] == "dramabox"
    assert data["output_dir"].endswith("The Racer I Should Hate [dramabox-42000026799]")
    text = json.dumps(data)  # no address of a video, no signed value in the output
    assert "hwvideoseo" not in text and "Expires=" not in text and "Signature" not in text


def test_a_sites_block_page_gets_its_own_help(tmp_path, capsys, monkeypatch):
    def refuse(ref: SeriesRef, options: DiscoveryOptions, discovery: Any = None) -> Series:
        raise SiteBlockedError("NetShort answered with a block page", "NetShort")

    monkeypatch.setattr(engine, "resolve", refuse)
    assert cli.main(["info", NS_LINK, "--out", str(tmp_path)]) == 4
    err = capsys.readouterr().err
    assert "NetShort answered with a block page" in err
    assert "DramaFetch never solves it" in err and "--headful" not in err


# --------------------------------------------------------------------------- the web


def test_the_web_job_never_rests_before_a_sites_locked_episode():
    calls: list[str] = []
    recorder = _Recorder()
    guarded = GuardedDownloader(lambda: calls.append("rest"), recorder)
    locked = _db_series().episode(10)
    guarded.download(locked, DownloadOptions(include_locked=True))
    assert calls == []  # include_locked never asks a site: no rest, no gate
    guarded.download(_db_series().episode(1), DownloadOptions())
    assert calls == ["rest"]


class _RefusingDiscovery:
    def __init__(self, error: Exception) -> None:
        self.error = error

    def discover(self, ref: SeriesRef, options: DiscoveryOptions) -> Series:
        raise self.error


@pytest.mark.parametrize(
    ("error", "status", "hint"),
    [
        (SiteBlockedError("DramaBox answered with a block page", "DramaBox"), 503, "never solves"),
        (SiteRateLimitedError("DramaBox is rate-limiting", "DramaBox"), 429, "30-60 minutes"),
    ],
)
def test_the_web_answers_a_sites_refusal_with_its_own_hint(tmp_path, error, status, hint):
    server = run_server(
        "127.0.0.1",
        0,
        tmp_path / "out",
        DiscoveryOptions(browser_channel="chromium"),
        DownloadOptions(out_dir=Path("ignored")),
        discovery=_RefusingDiscovery(error),
        serve_forever=False,
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    try:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
        connection.request(
            "POST",
            "/api/resolve",
            body=json.dumps({"url": DB_LINK}),
            headers={"Content-Type": "application/json"},
        )
        response = connection.getresponse()
        data = json.loads(response.read())
        connection.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert response.status == status
    assert data["hint"].startswith("DramaBox") and hint in data["hint"]
    assert "--headful" not in data["hint"]


def test_the_web_page_names_the_site_whose_count_it_shows_and_opens_no_browser_for_it():
    # the page's own wording (the server's series JSON carries site / site_name: test_sites_cli)
    page = (Path(run_server.__code__.co_filename).parent / "static" / "index.html").read_text(
        encoding="utf-8"
    )
    assert "(series.site_name || 'TikTok') + ' announces '" in page
    assert "' (TikTok announces '" not in page
    assert "/dramabox|netshort/i.test(url)" in page
    assert "'Resolving… a browser is opening TikTok; this usually takes 10\u201340 s.'" in page
    # the page introduces itself with the sites it takes, and its hint says a site's link opens
    # no browser — never TikTok alone
    tagline = re.search(r'<p class="tagline">(.*?)</p>', page, re.S)
    assert tagline is not None
    assert "DramaBox" in tagline.group(1) and "NetShort" in tagline.group(1), tagline.group(1)
    assert "free episodes" in tagline.group(1)
    hint = re.search(r'<form id="resolve-form".*?<p class="hint">(.*?)</p>', page, re.S)
    assert hint is not None
    assert "A DramaBox or NetShort link opens no browser" in hint.group(1), hint.group(1)


def test_the_web_page_never_offers_a_sites_locked_episode():
    """DramaFetch never asks a site for a locked episode (``models.skips_locked``), ticked or not:
    the page shows a DramaBox or NetShort drama's locked rows without a box to tick — so never
    TikTok's "will be tried, usually fails" count — and the site's own note in place of TikTok's
    (5.1.0); a TikTok drama's rows, count and note stay as they were."""
    page = (Path(run_server.__code__.co_filename).parent / "static" / "index.html").read_text(
        encoding="utf-8"
    )
    # whose drama it is: the server's site / site_name (test_sites_cli), TikTok's as before
    site_line = (
        "var site = series.site && series.site !== 'tiktok'"
        " ? (series.site_name || series.site) : null;"
    )
    assert site_line in page
    # a site's locked row: disabled, titled with the engine's own words
    never_asked = NEVER_ASKED_TEXT.replace("{site}", "' + site + '")
    assert f"var neverAsked = site === null ? '' : '{never_asked}';" in page
    disabled_line = (
        "if (episode.locked && site !== null)"
        " { checkbox.disabled = true; checkbox.title = neverAsked; }"
    )
    assert disabled_line in page
    # the notes: TikTok's hidden for a site, the site's filled and shown
    assert '<span class="muted" id="locked-note">Locked episodes' in page
    assert '<span class="muted hidden" id="site-locked-note"></span>' in page
    assert "$('locked-note').classList.toggle('hidden', site !== null);" in page
    assert "siteNote.classList.toggle('hidden', site === null);" in page
    assert "'Locked episodes are skipped: ' + neverAsked +" in page
    assert "', and nothing is ever unlocked. Watch them in the ' + site + ' app.'" in page
    # TikTok's own note and count are unchanged
    tiktok_note = (
        "ticked, TikTok is asked with your session and decides (it usually serves nothing)"
    )
    assert tiktok_note in page
    assert "' locked: will be tried, usually fails)'" in page


def test_the_web_page_gets_no_address_of_a_sites_cover(tmp_path):
    """The page loads every cover it is given into an ``<img>``: the user's browser would ask a
    site's image host for every listed episode's cover — a locked episode's included, all at once,
    outside the pacing, with the browser's own cookies for that host. A site's episodes therefore
    reach the page without a ``cover_url`` (each free one's cover is fetched once, after its
    video, into its file); TikTok's keep theirs (``tests/test_web.py``)."""
    from dramafetch.web.server import series_to_dict

    for series in (_db_series(), _ns_series()):
        assert any(episode.cover_url for episode in series.episodes if episode.locked)
        episodes = series_to_dict(series, tmp_path)["episodes"]
        assert [episode["cover_url"] for episode in episodes] == [None] * len(episodes)
        assert "dramaboxdb.com" not in json.dumps(episodes)
        assert "awscover" not in json.dumps(episodes)


class _Asked:
    """A downloader that records which episodes it was asked for, and asks nothing of anyone."""

    def __init__(self) -> None:
        self.asked: list[int] = []

    def download(self, episode: Episode, options: DownloadOptions) -> DownloadResult:
        self.asked.append(episode.number)
        return DownloadResult(episode=episode, status=DownloadStatus.DRY_RUN, message="asked")


def test_a_malformed_tiktok_cookies_file_never_touches_a_sites_drama(tmp_path):
    """``--cookies`` is TikTok's alone: a file yt-dlp would refuse (it would print its lines,
    values included) fails TikTok's episodes up front, but a DramaBox or NetShort drama's free
    episodes — whose engine reads no cookie — go to their downloader as without it."""
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n.tiktok.com\tTRUE\t/\n", encoding="utf-8")
    for series in (_db_series(), _ns_series()):
        asked = _Asked()
        options = _options(
            tmp_path / series.site, cookies_file=cookies, delay_min_s=0, delay_max_s=0, rest_every=0
        )
        results = engine.download_series(
            series, series.episodes, options, downloader=asked, sleep=lambda _s: None
        )
        free = [episode.number for episode in series.episodes if episode.access == "free"]
        assert asked.asked == free
        assert not any("cookies file" in result.message for result in results)


DOLLAR_NAME = "Prices-Fell-a-Millionfold-5000$-Made-Me-the-Richest-Man"


@pytest.mark.parametrize("now", [LIST_EXPIRES - 600, LIST_EXPIRES + 1])
def test_a_drama_name_with_a_dollar_keeps_each_episodes_own_page(tmp_path, now):
    """DramaBox's own names hold ``$`` (book 42000036865's, linked raw by the site): each free
    episode's own page is written as the site writes it, so a stale address on the cached drama
    page costs exactly one read of that page, then the fresh address — never a failure without a
    request ("DramaBox's page of the episode is unknown")."""
    series = _db_series(_page("dramabox/crafted_dollar_slug.html"))
    first = series.episode(1)
    page_url = f"https://www.dramabox.com/es/video/42000026799_{DOLLAR_NAME}/701576076_Episode-1"
    assert first.page_url == page_url
    run = Engine(now=now)
    fresh = now + 24 * 3600
    run.transport.pages[page_url] = PageAnswer(200, page_url, _db_episode_page(expires=fresh))
    fresh_url = _video_url(first).replace(f"Expires={LIST_EXPIRES}", f"Expires={fresh}")
    run.transport.media_answers[fresh_url] = _ok(VIDEO)
    result = run.downloader().download(first, _options(tmp_path, thumbnail="none"))
    assert result.status is DownloadStatus.DONE, result.message
    assert run.transport.calls == [("page", page_url), ("media", fresh_url)]


def test_a_name_with_a_dollar_is_sent_as_the_site_writes_it(site_server):
    transport = UrllibTransport({"https://www.dramabox.com": _base(site_server)})
    transport.page(f"https://www.dramabox.com/video/1_{DOLLAR_NAME}/2_Episode-1")
    assert [seen.path for seen in site_server.seen] == [f"/video/1_{DOLLAR_NAME}/2_Episode-1"]
