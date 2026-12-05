"""5.1.0, DramaBox and NetShort in the Chrome extension, end to end (`pytest -m integration`;
skipped without a browser).

A real headless Chromium loads the extension's TEST copy (`extension_harness`) and drives the local
fake sites server (`fake_sites.py`), which answers for every real origin of both sites while the
copy's test settings point those origins at it (`siteBaseUrls`, honoured only in the test copy) —
so the pages carry the sites' REAL addresses (https on `hwvideoseo.dramaboxdb.com`,
`cfcdn.netshort.com`…) and the extension's gate meets them as in production, and nothing ever
reaches a real site. The fake TikTok runs beside it for the TikTok side of a mixed paste. A drama
starts as the owner starts one: a real paste of its link into the box, or the popup's **Download
this series** on a site's page.

What is proven: the free episodes are fetched from the extension's own page — no tab, no cookie,
no Referer, no Origin —, saved as `<Series name> - Episode NN.mp4` in `DramaFetch/<Series name>
[<site>-<id>]/`, verified (3 s of `tests/fixtures/tiny.mp4`) and given their cover (DramaBox's
original JPEG embedded, NetShort's WebP kept as a file beside the video); the progress is recorded
under `series:<site>:<id>`; a locked episode's page, video and cover, a preview (`freeSource`), a
subtitle and NetShort's `/full-episodes/` list are NEVER requested, **Also ask for locked
episodes** or not; an expired or near-expiry address on DramaBox's cached drama page costs exactly
one read of the episode's own page; a refused video address (403) costs one fresh read and never a
cooldown — refused again, the episode fails and the run goes on —; a refusal of a page (429, a
block page, Cloudflare's interstitial) or a 429 from a site's video host stops the run with the
ONE 30-minute cooldown, named after the site, which keeps every site and TikTok waiting; the media
checks of TikTok's path hold (a transfer cut short, an encrypted MP4: nothing saved, no second
try); NetShort's stale voucher costs one more read of its own page, and an own page that says
locked wins over the list; a delisted drama downloads nothing and says why; one paste of TikTok's
and both sites' dramas downloads each whole, one after the other; a slugless link follows the
site's one same-origin redirect and never a redirect to another origin; and no signed value
reaches the records, the page's journal, a file name or a "did not download" report.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest

from dramafetch.media import INCOMPLETE_PREFIX, verify_video
from dramafetch.models import DRM_MESSAGE
from dramafetch.thumbnails import extract_cover

from .extension_alerts import RECORD_ALERTS_JS, recorded_alerts
from .extension_harness import CHROMIUM, ExtensionHarness
from .fake_sites import FAKE_SECRET, WEBP_COVER, FakeDrama, FakeSites, SiteRequest
from .fake_tiktok import SERIES_ID, SERIES_NAME, FakeTikTok, cover_bytes

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not CHROMIUM.is_file(), reason=f"no Chromium at {CHROMIUM} (set DRAMAFETCH_CHROMIUM)"
    ),
]

TIKTOK_LINK = f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1"


# ------------------------------------------------------------------------------- helpers


def _harness(tmp_path: Path, tiktok: FakeTikTok, sites: FakeSites) -> ExtensionHarness:
    """The extension's test copy with the fake TikTok as TikTok and every origin of both sites
    pointed at the fake sites server."""
    return ExtensionHarness(
        tmp_path, tiktok.base_url, test_settings={"siteBaseUrls": sites.origin_map}
    )


def _rows(series: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {row["number"]: row for row in series["rows"]}


def _statuses(series: dict[str, Any]) -> dict[int, str]:
    return {number: row["status"] for number, row in sorted(_rows(series).items())}


def _folder(drama: FakeDrama) -> Path:
    return Path("DramaFetch") / f"{drama.name} [{drama.site}-{drama.drama_id}]"


def _video(drama: FakeDrama, number: int) -> Path:
    return _folder(drama) / f"{drama.name} - Episode {number:02d}.mp4"


def _numbers(requests: list[SiteRequest]) -> list[int | None]:
    return [request.number for request in requests]


def _assert_clean(ext: ExtensionHarness, sites: FakeSites) -> None:
    """No signed value anywhere the extension keeps or shows things — its storage, the page's
    journal, the file names —, and every request of the extension to the sites without a cookie, a
    Referer or an Origin (the sites' free episodes are an anonymous visitor's)."""
    assert FAKE_SECRET not in json.dumps(ext.storage(None))
    assert FAKE_SECRET not in json.dumps(ext.journal())
    assert not any(FAKE_SECRET in str(path) for path in ext.saved_files())
    # the "did not download" reports keep the list entries — every signed value redacted
    for path in ext.saved_files():
        if path.parts[:2] == ("DramaFetch", "reports"):
            assert FAKE_SECRET not in (ext.downloads / path).read_text(encoding="utf-8"), path
    for request in sites.requests:
        assert not request.cookie and request.referer is None, request
        assert "origin" not in request.header_names, request


def _paste_link(ext: ExtensionHarness, link: str, **options: Any) -> dict[str, Any]:
    entry = ext.paste_and_wait(link, **options)
    assert entry["kind"] == "batch"
    return entry


# ------------------------------------------------------------------------------ scenarios


def test_a_a_dramabox_drama_is_saved_verified_with_its_jpeg_cover_embedded(
    tmp_path: Path,
) -> None:
    """A real paste of a DramaBox drama's link: its ONE drama page read, its three free episodes
    saved under `<name> [dramabox-<id>]`, verified, each with the original JPEG of its cover — not
    the 100x135 thumbnail the list names — embedded; its two locked episodes skipped in DramaBox's
    words without a single request (their entries carry an address, and every episode page a
    preview: neither is ever asked for); the drama recorded complete under its site's key, and a
    second paste is the complete skip: not one request."""
    with (
        FakeSites(locked_with_url=True, free_source=True) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        drama = sites.dramabox_complete
        entry = _paste_link(ext, drama.link)
        assert entry["label"] == f"Series {drama.series_id}"
        assert entry["error"] is None and entry["stopped"] is None
        (series,) = entry["series"]
        assert series["series_id"] == "dramabox:42000000017"
        assert series["line"] == "complete: 3 of 5 (3 downloaded) — 2 locked (4, 5)"
        assert _statuses(series) == {
            1: "done",
            2: "done",
            3: "done",
            4: "skipped-locked",
            5: "skipped-locked",
        }
        rows = _rows(series)
        for number in (1, 2, 3):
            assert rows[number]["message"] == (
                f"saved {drama.name} - Episode {number:02d}.mp4 (0.1 MiB) + cover embedded"
            )
        for number in (4, 5):
            assert rows[number]["message"] == (
                "looks locked: unlock=false — watch it in the DramaBox app"
            )
        assert ext.saved_files() == [_video(drama, n) for n in (1, 2, 3)]
        for number in (1, 2, 3):
            path = ext.downloads / _video(drama, number)
            assert verify_video(path, 3) is None
            item = drama.episode(number).item_id
            assert extract_cover(path) == (cover_bytes(item), "image/jpeg")
        # the requests: ONE page, the free videos and their original covers, nothing else
        assert [(r.kind, r.status) for r in sites.pages] == [("drama-page", 200)]
        assert [(r.number, r.status) for r in sites.videos] == [(1, 200), (2, 200), (3, 200)]
        assert _numbers(sites.covers) == [1, 2, 3]
        assert all(r.path.endswith(".mp4.jpg") for r in sites.covers)
        assert sites.forbidden == []
        state = ext.series_state("dramabox:42000000017")
        assert state is not None and state["complete_at"] and state["complete_episodes"] == 3
        records = ext.episode_records("dramabox:42000000017")
        assert {number: entry["status"] for number, entry in records.items()} == {
            1: "done",
            2: "done",
            3: "done",
            4: "skipped-locked",
            5: "skipped-locked",
        }
        _assert_clean(ext, sites)

        before = len(sites.requests)
        again = _paste_link(ext, drama.link)
        assert again["series"][0]["status"] == "skipped (complete)"
        line = again["series"][0]["line"]
        assert line.startswith("complete, nothing to do: 3 episodes already on disk, 2 locked")
        assert "--recheck" not in line and "unlocked more" not in line  # no advice for a site
        assert len(sites.requests) == before  # not one request


def test_b_a_netshort_drama_reads_each_free_episodes_own_page_and_keeps_its_webp_cover(
    tmp_path: Path,
) -> None:
    """A NetShort `/full-episodes/` link: the player page is the one listing read (never the list
    the link names); episode 1's record comes with it, episode 2's own page is read once; both
    saved and verified, each WebP cover kept as `<stem>.webp` next to the video (no `covr` atom can
    hold one); a locked episode's page, video, cover and subtitles never asked for."""
    with (
        FakeSites(locked_with_url=True, subtitles=True) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        drama = sites.netshort_complete
        entry = _paste_link(ext, drama.link)
        (series,) = entry["series"]
        assert series["series_id"] == "netshort:2100000000000000017"
        assert series["line"] == "complete: 2 of 4 (2 downloaded) — 2 locked (3, 4)"
        rows = _rows(series)
        for number in (1, 2):
            assert rows[number]["status"] == "done"
            assert rows[number]["message"] == (
                f"saved {drama.name} - Episode {number:02d}.mp4 (0.1 MiB); cover: webp cannot be "
                "embedded; saved as file"
            )
        assert rows[3]["message"] == "looks locked: isLock=true — watch it in the NetShort app"
        assert ext.saved_files() == [
            _video(drama, 1),
            _video(drama, 1).with_suffix(".webp"),
            _video(drama, 2),
            _video(drama, 2).with_suffix(".webp"),
        ]
        for number in (1, 2):
            path = ext.downloads / _video(drama, number)
            assert verify_video(path, 3) is None
            assert path.with_suffix(".webp").read_bytes() == WEBP_COVER
        assert [(r.kind, r.number) for r in sites.pages] == [
            ("player-page", 1),
            ("player-page", 2),
        ]
        assert _numbers(sites.videos) == [1, 2]
        assert _numbers(sites.covers) == [1, 2]
        assert sites.forbidden == []
        _assert_clean(ext, sites)


@pytest.mark.parametrize("expiry", ["near", "expired"])
def test_c_a_stale_drama_page_costs_one_read_of_each_free_episodes_own_page(
    tmp_path: Path, expiry: str
) -> None:
    """DramaBox's drama page is cached: its addresses may expire within the 30-minute margin, or
    be long expired. Each free episode then costs exactly ONE read of its own page — rendered per
    request, a fresh address —, and the stale address is never requested; a locked episode's page
    never."""
    with (
        FakeSites(dramabox_list_expiry=expiry) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        drama = sites.dramabox_complete
        entry = _paste_link(ext, drama.link)
        assert entry["series"][0]["status"] == "complete"
        assert _numbers(sites.of_kind("episode-page")) == [1, 2, 3]
        assert [(r.number, r.status) for r in sites.videos] == [(1, 200), (2, 200), (3, 200)]
        assert sites.forbidden == []
        assert all((ext.downloads / _video(drama, n)).is_file() for n in (1, 2, 3))
        _assert_clean(ext, sites)


@pytest.mark.parametrize(
    ("site", "options", "kind", "reason"),
    [
        ("dramabox", {"rate_limit_pages": frozenset({"dramabox"})}, "rate-limited", "HTTP 429"),
        ("dramabox", {"block_pages": frozenset({"dramabox"})}, "captcha", "HTTP 403"),
        (
            "netshort",
            {"block_pages": frozenset({"netshort"}), "block_status": 200},
            "captcha",
            "block page or a human check",
        ),
        (
            "netshort",
            {"block_pages": frozenset({"netshort"}), "block_status": 503},
            "captcha",
            "HTTP 503",
        ),
    ],
)
def test_d_a_refused_page_stops_with_the_cooldown_and_no_site_is_asked_again(
    tmp_path: Path, site: str, options: dict[str, Any], kind: str, reason: str
) -> None:
    """A 429, CloudFront's block page or Cloudflare's interstitial in place of the drama page: the
    run stops, the ONE 30-minute cooldown is stored naming the site, and the next paste — the
    other site's drama and TikTok's — queues nothing and asks nothing of anyone."""
    name = "DramaBox" if site == "dramabox" else "NetShort"
    with (
        FakeSites(**options) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        drama = sites.dramabox_complete if site == "dramabox" else sites.netshort_complete
        other = sites.netshort_complete if site == "dramabox" else sites.dramabox_complete
        entry = _paste_link(ext, drama.link)
        (series,) = entry["series"]
        assert series["error_kind"] == kind and series["stop"] is True
        assert series["error"].startswith(name) and reason in series["error"]
        assert len(sites.requests) == 1 and not sites.videos
        cooldown = ext.cooldown()
        assert cooldown is not None
        assert (cooldown["source"], cooldown["site"]) == ("discovery", name)
        assert abs(cooldown["until"] - (time.time() + 1800)) < 300
        banner = ext.page.locator("#cooldown-banner")
        ext.wait_for(banner.is_visible, 10, "no cooldown banner")
        assert "before contacting any site again" in (banner.text_content() or "")
        # the banner names the site that refused, and its countdown keeps every site waiting
        assert ext.page.locator("#cooldown-title").text_content() == f"{name} refused a request."
        assert "nothing contacts any site until then" in (
            ext.page.locator("#cooldown-left").text_content() or ""
        )
        jobs = ext.finished_jobs()
        before = (len(sites.requests), len(tiktok.requests))
        ext.paste(f"{other.link}\n{TIKTOK_LINK}")
        ext.wait_for(
            lambda: (ext.page.locator("#input-status").text_content() or "").startswith(
                f"{name} refused a request at "
            ),
            10,
            "the paste was not refused by the cooldown",
        )
        assert ext.finished_jobs() == jobs and ext.idle()
        assert (len(sites.requests), len(tiktok.requests)) == before
        _assert_clean(ext, sites)


def test_e_a_refused_video_address_costs_one_fresh_read_and_never_a_cooldown(
    tmp_path: Path,
) -> None:
    """CloudFront answers an expired or bad signature with 403: "not this address". The episode's
    own page is read once for a fresh one, which serves; no cooldown, the run goes on."""
    with (
        FakeSites(media_403_once=frozenset({("42000000017", 1)})) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        drama = sites.dramabox_complete
        entry = _paste_link(ext, drama.link)
        assert entry["series"][0]["status"] == "complete"
        first = [r for r in sites.requests if r.number == 1 and r.kind != "cover"]
        assert [(r.kind, r.status) for r in first] == [
            ("video", 403),
            ("episode-page", 200),
            ("video", 200),
        ]
        assert ext.cooldown() is None
        _assert_clean(ext, sites)


def test_f_one_paste_of_tiktok_and_both_sites_downloads_each_whole_one_after_the_other(
    tmp_path: Path,
) -> None:
    """ONE paste of a TikTok drama, a DramaBox drama and a NetShort drama: ONE batch job, each
    drama listed right before its own downloads and downloaded whole, one after the other with
    the rest between series — TikTok's through its tab and its Referer rule, the sites' from the
    extension's page without one —, each in its own folder."""
    with (
        FakeSites() as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        dramabox, netshort = sites.dramabox_complete, sites.netshort_complete
        entry = _paste_link(ext, f"{TIKTOK_LINK}\n{dramabox.link}\n{netshort.link}")
        assert entry["label"] == "3 series"
        assert [series["series_id"] for series in entry["series"]] == [
            SERIES_ID,
            "dramabox:42000000017",
            "netshort:2100000000000000017",
        ]
        assert [series["status"] for series in entry["series"]] == ["complete"] * 3
        assert [pause["kind"] for pause in entry["pauses"]].count("series-rest") == 2
        files = ext.saved_files()
        tiktok_folder = Path("DramaFetch") / f"{SERIES_NAME} [{SERIES_ID}]"
        assert [path for path in files if path.parent == tiktok_folder] == [
            tiktok_folder / f"{SERIES_NAME} - Episode {n:02d}.mp4" for n in range(1, 5)
        ]
        assert [path for path in files if path.parent == _folder(dramabox)] == [
            _video(dramabox, n) for n in (1, 2, 3)
        ]
        netshort_videos = [
            path for path in files if path.parent == _folder(netshort) and path.suffix == ".mp4"
        ]
        assert netshort_videos == [_video(netshort, n) for n in (1, 2)]
        # TikTok's media with its Referer rule; the sites' with nothing of the kind
        assert tiktok.media_requests
        assert all(r.with_referer for r in tiktok.media_requests)
        assert sites.forbidden == []
        _assert_clean(ext, sites)


def test_g_the_owners_dramas_never_cost_a_request_for_a_locked_episode(tmp_path: Path) -> None:
    """The owner's two dramas (the first-hand pages, trimmed to six entries each), with every
    locked entry carrying an address, every DramaBox episode page a preview and every NetShort
    record its subtitles, **Also ask for locked episodes** ticked: the free episodes 1, 2 and 9 of
    each saved; ZERO requests about a locked episode, a preview, a subtitle or NetShort's list; the
    locked rows say that DramaFetch never asks a site for one; the lines, the rows of the numbers
    the trimmed lists lack and each drama's alert name whose list it is — never TikTok's."""
    with (
        FakeSites(locked_with_url=True, free_source=True, subtitles=True) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        ext.turn_off_auto_retry()  # the numbers the trimmed lists lack would be listed again
        ext.page.evaluate(RECORD_ALERTS_JS)
        dramabox, netshort = sites.dramabox_owner, sites.netshort_owner
        entry = _paste_link(ext, f"{dramabox.link}\n{netshort.link}", include_locked=True)
        first, second = entry["series"]
        for series, drama, site in ((first, dramabox, "DramaBox"), (second, netshort, "NetShort")):
            statuses = _statuses(series)
            assert [n for n, s in statuses.items() if s == "done"] == [1, 2, 9]
            locked = [n for n, s in statuses.items() if s == "skipped-locked"]
            assert locked == drama.locked_numbers
            for number in drama.locked_numbers:
                assert _rows(series)[number]["message"].endswith(
                    f"; DramaFetch never asks {site} for a locked episode"
                )
            assert f"missing from {site}'s list" in series["line"]
            # the numbers the trimmed list lacks: a row each, in the site's words
            unlisted = [row for row in series["rows"] if row["status"] == "failed-unavailable"]
            assert unlisted, series["rows"]
            assert {row["message"] for row in unlisted} == {f"not in {site}'s list"}
            assert all((ext.downloads / _video(drama, n)).is_file() for n in (1, 2, 9))
        # each drama's alert names its site's list too
        alerts = recorded_alerts(ext, 2)
        messages = [alert["options"]["message"] for alert in alerts]
        assert len(messages) == 2 and "TikTok" not in json.dumps(messages), messages
        assert messages[0].endswith("are not in DramaBox's list."), messages
        assert messages[1].endswith("are not in NetShort's list."), messages
        assert sites.forbidden == []
        assert not sites.of_kind("full-episodes", "free-source", "subtitle")
        # the lists are short of the sites' counts: the "did not download" report is written, and
        # it keeps the list entries — a locked one's address and the episodes' vouchers included —
        # with every signed value redacted (`_assert_clean` reads it)
        (report,) = [
            path for path in ext.saved_files() if path.parts[:2] == ("DramaFetch", "reports")
        ]
        kept = (ext.downloads / report).read_text(encoding="utf-8")
        assert "Signature=REDACTED&Key-Pair-Id=REDACTED" in kept
        assert "auth_key=" in kept and "-REDACTED" in kept
        _assert_clean(ext, sites)


def test_h_a_slugless_link_follows_one_same_origin_redirect_and_never_another_origin(
    tmp_path: Path,
) -> None:
    """A link whose name would make the page read another path of the site — Chrome reads `\\` as
    `/` and resolves `..`: DramaBox's bot trap `/server_api/honey`, NetShort's `/full-episodes/`
    list — is refused in the box: no job, not one request. A DramaBox link without the drama's
    name: the site's one 301 to the named address — the same origin — is followed. A redirect to
    another origin is never followed: the drama is not listed, that origin is never asked, and no
    cooldown starts."""
    with FakeSites() as sites, FakeTikTok() as tiktok, _harness(tmp_path, tiktok, sites) as ext:
        drama = sites.dramabox_complete
        page = ext.page
        jobs = ext.finished_jobs()
        traps = (
            f"https://www.dramabox.com/drama/{drama.drama_id}/..\\..\\server_api\\honey\n"
            f"https://netshort.com/episode/x\\..\\..\\full-episodes\\fake-throttle-"
            f"{sites.netshort_complete.drama_id}"
        )
        ext.paste(traps)
        status = page.locator("#input-status")
        ext.wait_for(
            lambda: "Not a NetShort drama link" in (status.text_content() or ""),
            10,
            "the box did not refuse the links",
        )
        assert "Not a DramaBox drama link" in (status.text_content() or "")
        assert "error" in (status.get_attribute("class") or "")
        assert page.input_value("#links") == traps  # left in the box, nothing queued
        assert ext.finished_jobs() == jobs and ext.idle()
        assert sites.requests == []
        page.fill("#links", "")
        entry = _paste_link(ext, f"https://www.dramabox.com/drama/{drama.drama_id}")
        assert entry["series"][0]["status"] == "complete"
        assert [(r.kind, r.status) for r in sites.pages] == [
            ("drama-page", 301),
            ("drama-page", 200),
        ]
    with (
        FakeSites(redirect_off_site=True) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path / "off", tiktok, sites) as ext,
    ):
        drama = sites.dramabox_complete
        entry = _paste_link(ext, f"https://www.dramabox.com/drama/{drama.drama_id}")
        (series,) = entry["series"]
        assert series["error_kind"] == "discovery"
        assert "redirected to another site" in series["error"]
        assert [(r.kind, r.status) for r in sites.requests] == [("drama-page", 301)]
        assert ext.cooldown() is None


def test_i_the_popups_download_this_series_on_a_sites_episode_page(tmp_path: Path) -> None:
    """On a DramaBox episode page, the popup shows the drama and **Download this series**; a click
    hands it over by its link, and the DramaFetch tab downloads the whole drama — the free
    episodes, from the drama's own page."""
    with FakeSites() as sites, FakeTikTok() as tiktok, _harness(tmp_path, tiktok, sites) as ext:
        drama = sites.dramabox_complete
        page_url = f"{sites.base_url}{drama.episode_page_path(2)}"
        tab = ext.context.new_page()
        tab.goto(page_url)  # the user's own tab: its request is the browser's, not DramaFetch's
        popup = ext.context.new_page()
        popup.goto(f"chrome-extension://{ext.extension_id}/src/app/popup.html")

        def active_tabs() -> list[str]:
            urls: list[str] = popup.evaluate(
                "async () => (await chrome.tabs.query({active: true, currentWindow: true}))"
                ".map((tab) => tab.url || '')"
            )
            return urls

        tab.bring_to_front()  # the popup reads the active tab of its window
        ext.wait_for(lambda: active_tabs() == [page_url], 10, "the site's tab is not active")
        popup.reload()
        download = popup.locator("#popup-download")
        ext.wait_for(download.is_visible, 10, "no Download this series on a site's page")
        assert popup.locator("#popup-series").text_content() == f"Series {drama.series_id}"
        viewed = len(sites.requests)
        jobs = ext.finished_jobs()
        download.click()
        ext.wait_for(lambda: ext.finished_jobs() > jobs and ext.idle(), 60, "nothing downloaded")
        entry = ext.journal()[0]
        assert (entry["kind"], entry["label"]) == ("batch", f"Series {drama.series_id}")
        assert entry["series"][0]["line"] == "complete: 3 of 5 (3 downloaded) — 2 locked (4, 5)"
        mine = sites.requests[viewed:]
        assert [(r.kind, r.status) for r in mine if r.kind.endswith("page")] == [
            ("drama-page", 200)
        ]
        assert _numbers([r for r in mine if r.kind == "video"]) == [1, 2, 3]


def test_j_a_sites_episode_meets_every_media_check_and_the_run_goes_on(tmp_path: Path) -> None:
    """The media checks of TikTok's path hold for a site's episode, with the Python tool's
    requests: a transfer cut short fails the episode with no second try and nothing saved; an
    encrypted MP4 is never saved; a voucher refused (403) even after the one fresh read of its own
    page fails the episode — never a cooldown —; and the run goes on to the next episode and the
    next drama."""
    with (
        FakeSites(
            truncate_media=frozenset({("42000000017", 1)}),
            drm_media=frozenset({("42000000017", 2)}),
            media_403_always=frozenset({("2100000000000000017", 2)}),
        ) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        ext.turn_off_auto_retry()  # a cut transfer's row would be retried on its own
        dramabox, netshort = sites.dramabox_complete, sites.netshort_complete
        entry = _paste_link(ext, f"{dramabox.link}\n{netshort.link}")
        first, second = entry["series"]
        assert _statuses(first) == {
            1: "failed",
            2: "failed-unavailable",
            3: "done",
            4: "skipped-locked",
            5: "skipped-locked",
        }
        rows = _rows(first)
        assert rows[1]["message"].startswith(f"{INCOMPLETE_PREFIX}truncated body (")
        assert rows[1]["message"].endswith(" from hwvideoseo.dramaboxdb.com")
        assert rows[2]["message"] == DRM_MESSAGE
        assert _statuses(second) == {
            1: "done",
            2: "failed-unavailable",
            3: "skipped-locked",
            4: "skipped-locked",
        }
        assert _rows(second)[2]["message"] == (
            "NetShort did not serve the episode (HTTP 403 from cfcdn.netshort.com)"
        )
        # each episode's requests: no second try of a cut transfer or an encrypted file; the
        # refused voucher's one fresh read of its own page, then the new voucher, refused too
        assert [(r.number, r.status) for r in sites.videos if r.drama_id == dramabox.drama_id] == [
            (1, 200),
            (2, 200),
            (3, 200),
        ]
        assert [
            (r.kind, r.status)
            for r in sites.requests
            if r.drama_id == netshort.drama_id and r.number == 2 and r.kind != "cover"
        ] == [("player-page", 200), ("video", 403), ("player-page", 200), ("video", 403)]
        videos = [path for path in ext.saved_files() if path.suffix == ".mp4"]
        assert videos == sorted([_video(dramabox, 3), _video(netshort, 1)])
        assert ext.cooldown() is None
        assert sites.forbidden == []
        _assert_clean(ext, sites)


def test_k_a_429_from_a_sites_video_host_stops_the_run_with_the_cooldown_naming_the_site(
    tmp_path: Path,
) -> None:
    """HTTP 429 for an episode's video: a stop and the ONE 30-minute cooldown, named after the
    site (source `dramabox`): the rest of the drama is not asked for (its locked episodes keep
    their rows), and the banner names DramaBox."""
    with (
        FakeSites(rate_limit_media=frozenset({("42000000017", 2)})) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        drama = sites.dramabox_complete
        entry = _paste_link(ext, drama.link)
        (series,) = entry["series"]
        assert _statuses(series) == {
            1: "done",
            2: "failed-rate-limited",
            3: "failed-rate-limited",
            4: "skipped-locked",
            5: "skipped-locked",
        }
        rows = _rows(series)
        limited = (
            "rate limited (HTTP 429) by DramaBox's video server: wait 30-60 minutes before "
            "trying again"
        )
        assert rows[2]["message"] == limited
        assert rows[3]["message"] == f"stopped: episode 2 failed-rate-limited: {limited}"
        assert [(r.number, r.status) for r in sites.videos] == [(1, 200), (2, 429)]
        cooldown = ext.cooldown()
        assert cooldown is not None
        assert (cooldown["source"], cooldown["site"]) == ("dramabox", "DramaBox")
        ext.wait_for(ext.page.locator("#cooldown-banner").is_visible, 10, "no cooldown banner")
        assert ext.page.locator("#cooldown-title").text_content() == "DramaBox refused a request."
        _assert_clean(ext, sites)


def test_l_netshort_a_stale_voucher_costs_one_more_read_an_own_page_that_says_locked_wins(
    tmp_path: Path,
) -> None:
    """NetShort's pages answer first with an expired voucher: episode 1 costs ONE more read of
    its own (the player) page and its fresh voucher; episode 2's own page — the read it needs —
    says locked while the list says free: the lock wins, nothing more is asked for it."""
    with (
        FakeSites(
            netshort_stale_first=True, record_locked=frozenset({("2100000000000000017", 2)})
        ) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        drama = sites.netshort_complete
        entry = _paste_link(ext, drama.link)
        (series,) = entry["series"]
        assert _statuses(series)[1] == "done" and _statuses(series)[2] == "failed-unavailable"
        assert _rows(series)[2]["message"] == (
            "NetShort marks the episode locked in its own page (isLock=true; "
            "isAccessibleForFree=false)"
        )
        assert [(r.kind, r.number) for r in sites.pages] == [
            ("player-page", 1),
            ("player-page", 1),
            ("player-page", 2),
        ]
        assert [(r.number, r.status) for r in sites.videos] == [(1, 200)]
        assert sites.forbidden == []
        _assert_clean(ext, sites)


def test_m_a_delisted_netshort_drama_downloads_nothing_and_says_so(tmp_path: Path) -> None:
    """A drama NetShort lists as delisted: its one page read, nothing downloadable — every
    episode skipped as locked, never asked for — and its warning says why."""
    with (
        FakeSites(delisted=True) as sites,
        FakeTikTok() as tiktok,
        _harness(tmp_path, tiktok, sites) as ext,
    ):
        entry = _paste_link(ext, sites.netshort_complete.link)
        (series,) = entry["series"]
        assert (
            "NetShort lists this drama as delisted: none of its episodes can be downloaded"
            in series["warnings"]
        )
        assert set(_statuses(series).values()) == {"skipped-locked"}
        assert all("isDelisted=true" in row["message"] for row in series["rows"])
        assert sites.videos == [] and len(sites.pages) == 1
        assert ext.saved_files() == []
        _assert_clean(ext, sites)
