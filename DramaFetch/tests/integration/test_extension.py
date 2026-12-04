"""The DramaFetch Chrome extension end to end (`pytest -m integration`; skipped without a browser).

A real headless Chromium loads the extension's TEST copy (`extension_harness.ExtensionHarness`:
`dramafetch_test` and `http://127.0.0.1/*` added to the copy's manifest only) and drives the fake
TikTok server through the extension's own app page — discovery through the page's own request in
a background tab, downloads with the Referer rule, verification, DRM, covers, naming, the
per-series state, pacing, cooldown and stops, batches, the free series with conditions and its
short header. A download starts as the owner starts it since DramaFetch 1.7.0: a real paste of
the links into the box (`ExtensionHarness.paste`, Ctrl+V; no button). Since 5.0.0 (the owner's
decision of 2026-11-30: no **See episodes**) every download keeps what is on disk — a paste, Enter,
the popup's **Download this series**, a library row's **Download** and **Download selected
dramas** download a drama whole, skipping what is on disk —, and the episodes a job did not
download are retried with the **Did not download** box's **Retry**: `test_d3`, `test_k2`,
`test_l2`, `test_m2`, `test_r2` and `test_u2` take those paths (**Also ask for locked episodes**,
**Retry**, a paste's own listing), as DramaFetch 4.0.0 wrote them, and `test_w`: what is pasted
while DramaFetch works joins the queue — **Waiting** — and downloads in its turn. Every scenario
counts the requests the fake server saw. No cookie value is ever printed or asserted on, beyond
checking that it is stored nowhere.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from mutagen.mp4 import MP4, MP4Cover

from dramafetch.catalog import SHORT_HEADER_HINT_PREFIX
from dramafetch.media import INCOMPLETE_PREFIX
from dramafetch.models import (
    DRM_MESSAGE,
    DRM_REMEMBERED_MESSAGE,
    RECHECK_HINT_TAIL,
    SHORT_SERVED_PREFIX,
)

from .extension_harness import CHROMIUM, ExtensionHarness, done_lines, done_rows
from .fake_tiktok import (
    FOURTH_ITEMS,
    FOURTH_SERIES_ID,
    FOURTH_SERIES_NAME,
    MEDIA_SIZE,
    SECOND_ITEMS,
    SECOND_SERIES_ID,
    SECOND_SERIES_NAME,
    SERIES_ID,
    SERIES_NAME,
    SHORT_HEADER_LISTED_DURATION_S,
    THIRD_ITEMS,
    THIRD_SERIES_ID,
    THIRD_SERIES_NAME,
    TINY_MP4,
    FakeTikTok,
    cover_bytes,
    media_bytes,
)

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page

    from conftest import Tools

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not CHROMIUM.is_file(), reason=f"no Chromium at {CHROMIUM} (set DRAMAFETCH_CHROMIUM)"
    ),
]

SESSION_VALUE = "fake-session-value-that-must-never-leak"
MAIN_LINK = f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1"
SECOND_LINK = f"https://www.tiktok.com/shortdrama/episode/{SECOND_SERIES_ID}/2"
THIRD_LINK = THIRD_SERIES_ID  # a bare series id is a series too
MAIN_FOLDER = Path("DramaFetch") / f"{SERIES_NAME} [{SERIES_ID}]"
MAIN_ITEMS = {n: f"769940000000000000{n}" for n in range(1, 6)}
REPORTS_FOLDER = Path("DramaFetch") / "reports"


def _report_name_re(series_name: str) -> re.Pattern[str]:
    """`<series name> - did not download YYYY-MM-DD HHMM.json` — and ` (1)` before `.json` when a
    second report lands in the same minute (`conflictAction: "uniquify"`)."""
    return re.compile(
        rf"^{re.escape(series_name)} - did not download \d{{4}}-\d{{2}}-\d{{2}} \d{{4}}"
        r"(?: \(\d+\))?\.json$"
    )


_REPORT_NAME_RE = _report_name_re(SERIES_NAME)
THIRD = dict(enumerate(THIRD_ITEMS, start=1))
FOURTH = dict(enumerate(FOURTH_ITEMS, start=1))
FOURTH_FOLDER = Path("DramaFetch") / f"{FOURTH_SERIES_NAME} [{FOURTH_SERIES_ID}]"
#: The extension's `lib/diagnosis.js` cause of a short-served file (the spec's exact texts; the
#: Python side has no such report), around `<a> s of <e> s`.
SHORT_SERVED_CAUSE_PREFIX = (
    "TikTok serves this episode short: the file is the whole episode by size but its header stops "
    "at "
)
SHORT_SERVED_CAUSE_SUFFIX = (
    ". Either a window for an episode this account has not unlocked, or a defective encode on "
    "TikTok's side — the list cannot tell: if the TikTok app plays it whole, watch it there and "
    "look again; if the app breaks at the same point too, no retry will change it"
)
MEDIA_RATE_LIMIT = (
    "rate limited (HTTP 429) by the video server: wait 30-60 minutes before trying again"
)
LOGIN_REDIRECT = (
    "TikTok redirected to its login page: log in to TikTok in a normal tab of this Chrome, then "
    "try again"
)


# ------------------------------------------------------------------------------- helpers


def _rows(series: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {row["number"]: row for row in series["rows"]}


def _statuses(series: dict[str, Any]) -> list[str]:
    rows = _rows(series)
    return [rows[number]["status"] for number in sorted(rows)]


def _media_of(server: FakeTikTok, item_id: str) -> list[Any]:
    return [r for r in server.media_requests if r.path.startswith(f"/cdn/{item_id}/")]


def _downloader_covers(server: FakeTikTok, item_id: str | None = None) -> list[Any]:
    """Cover requests the extension made with its Referer rule: the downloader's, one per episode
    it saved (since DramaFetch 5.0.0 the page shows no thumbnail or cover, so every such request is
    the downloader's)."""
    return [
        r
        for r in server.cover_requests
        if r.with_referer and (item_id is None or r.path == f"/cover/{item_id}.jpg")
    ]


def _episode_file(ext: ExtensionHarness, number: int) -> Path:
    return ext.downloads / MAIN_FOLDER / f"{SERIES_NAME} - Episode {number:02d}.mp4"


def _report_files(ext: ExtensionHarness) -> list[Path]:
    """The "did not download" reports saved so far (`DramaFetch/reports/*.json`), relative to the
    download directory, sorted: a run with a failed episode saves one by default."""
    return [
        path
        for path in ext.saved_files()
        if path.parent == REPORTS_FOLDER and path.suffix == ".json"  # no `.crdownload` in flight
    ]


def _videos(ext: ExtensionHarness) -> list[Path]:
    """Every saved file but the reports: the episodes (and any cover sidecar)."""
    return [path for path in ext.saved_files() if path.parent != REPORTS_FOLDER]


def _ffmpeg() -> str | None:
    """The first ffmpeg that decodes the fixture (H.264 + AAC) without a word."""
    candidates = [shutil.which("ffmpeg")]
    candidates += [
        str(path) for path in sorted(Path("/opt/pw-browsers").glob("ffmpeg-*/ffmpeg-linux"))
    ]
    for candidate in candidates:
        if not candidate:
            continue
        proc = subprocess.run(
            [candidate, "-v", "error", "-i", "-", "-map", "0", "-f", "framemd5", "-"],
            input=TINY_MP4,
            capture_output=True,
            timeout=60,
            check=False,
        )
        if proc.returncode == 0 and not proc.stderr:
            return candidate
    return None


def _framemd5(ffmpeg: str, path: Path) -> list[str]:
    proc = subprocess.run(
        [ffmpeg, "-v", "error", "-i", str(path), "-map", "0", "-f", "framemd5", "-"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0 and proc.stderr == "", proc.stderr
    return [line for line in proc.stdout.splitlines() if line and not line.startswith("#software")]


def _streams(lines: list[str], keep: set[int]) -> list[str]:
    """The framemd5 lines (stream headers and frames) of the streams in `keep` only."""
    kept = []
    for line in lines:
        if line.startswith("#"):
            name, _, index = line.split(":", 1)[0].rpartition(" ")
            if name and index.isdigit() and int(index) not in keep:
                continue
        elif int(line.split(",", 1)[0]) not in keep:
            continue
        kept.append(line)
    return kept


# ------------------------------------------------------------------------------ scenarios


def test_a_main_series_saved_verified_with_embedded_covers(tmp_path: Path, tools: Tools) -> None:
    """A real paste of the series link into the box — no button pressed (DramaFetch 1.7.0) —
    downloads the whole series: ONE batch job; E01-E04 saved as
    `DramaFetch/<Name> [<id>]/<Name> - Episode 0N.mp4`, each with the fake CDN's cover embedded as
    `covr`, 3 s long with audio, decoding frame for frame like the CDN's original bytes; E05
    (locked) skipped without a single request; the exact report line; the extension's Referer only
    on its own media and cover requests, never on the page's."""
    with FakeTikTok() as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        entry = ext.paste_and_wait(MAIN_LINK)
        assert (entry["kind"], entry["label"]) == ("batch", f"Series {SERIES_ID}")
        assert ext.page.input_value("#links") == ""  # the paste taken: the box emptied
        assert entry["error"] is None and entry["stopped"] is None
        (series,) = entry["series"]
        assert series["status"] == "complete"
        assert series["line"] == "complete: 4 of 5 (4 downloaded) — 1 locked (5)"
        assert _statuses(series) == ["done"] * 4 + ["skipped-locked"]
        rows = _rows(series)
        assert rows[5]["message"].startswith("looks locked: ")
        expected = [MAIN_FOLDER / f"{SERIES_NAME} - Episode {n:02d}.mp4" for n in range(1, 5)]
        assert ext.saved_files() == expected
        ffmpeg = _ffmpeg()
        for number in range(1, 5):
            item = MAIN_ITEMS[number]
            path = _episode_file(ext, number)
            message = rows[number]["message"]
            assert message.startswith(f"saved {path.name} (") and message.endswith(
                " + cover embedded"
            )
            mp4 = MP4(path)
            assert mp4.tags is not None
            (cover,) = mp4.tags["covr"]
            assert bytes(cover) == cover_bytes(item)
            assert cover.imageformat == MP4Cover.FORMAT_JPEG
            assert abs(mp4.info.length - 3) < 0.5
            assert str(mp4.info.codec).startswith("mp4a")
            if ffmpeg is not None:
                original = tmp_path / f"original-{number}.mp4"
                original.write_bytes(media_bytes(item, "0"))
                reference = _framemd5(ffmpeg, original)
                embedded = _framemd5(ffmpeg, path)
                assert _streams(embedded, {0, 1}) == _streams(reference, {0, 1})
                extra = [line for line in embedded if line.startswith("#dimensions 2:")]
                assert extra == ["#dimensions 2: 16x16"]  # the cover: one more stream
                assert len([line for line in embedded if line.startswith("2,")]) == 1
        state = ext.series_state(SERIES_ID)
        assert state is not None and state["complete_at"] and state["complete_episodes"] == 4
        assert all(isinstance(state["episodes"][str(n)]["download_id"], int) for n in range(1, 5))
    # requests: one page load, the page's list request, the extension's two pages and the detail
    assert len(server.series_page_requests) == 1
    assert [r.query["cursor"] for r in server.item_list_requests] == ["0", "0", "3"]
    # the first page is the page's own request replayed byte for byte (its count=10, so TikTok's
    # signature parameters still match their query); only the later pages ask for 30
    assert [r.query["count"] for r in server.item_list_requests[1:]] == ["10", "30"]
    assert not any(r.with_referer for r in server.item_list_requests)  # the page's own requests
    assert len(server.media_requests) == 4 and all(r.with_referer for r in server.media_requests)
    assert len(_downloader_covers(server)) == 4
    assert not _media_of(server, MAIN_ITEMS[5]) and not _downloader_covers(server, MAIN_ITEMS[5])
    no_ffmpeg = "saved and verified; no ffmpeg that decodes H.264 + AAC for the framemd5 check"
    tools.need("ffmpeg", ffmpeg is not None, no_ffmpeg)  # CI installs one: a failure there


def test_b_again_skips_then_the_complete_skip(tmp_path: Path) -> None:
    """A second look (a paste with **Look again**: recheck) lists the drama again and finds every
    episode on disk: skipped, zero media requests, no cover asked for; a third run within 24 h is
    the complete skip — zero requests at all, no tab opened, and the line points at recheck for
    the locked episode."""
    with FakeTikTok() as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        first = ext.paste_and_wait(MAIN_LINK)
        assert first["error"] is None and first["stopped"] is None  # a failed listing is no skip
        assert _statuses(first["series"][0]) == ["done"] * 4 + ["skipped-locked"]
        media = len(server.media_requests)
        covers = len(_downloader_covers(server))

        ext.watch_tabs()  # chrome.tabs.onCreated: Playwright never sees the extension's own tabs
        again = ext.paste_and_wait(MAIN_LINK, recheck=True)
        assert len(ext.opened_tabs()) == 1  # the recheck lists the series in a tab of its own
        (series,) = again["series"]
        assert _statuses(series) == ["skipped-exists"] * 4 + ["skipped-locked"]
        assert all(
            _rows(series)[n]["message"].startswith("already downloaded (manifest): ")
            for n in range(1, 5)
        )
        assert series["line"] == "complete: 4 of 5 (4 already on disk) — 1 locked (5)"
        assert len(server.media_requests) == media and len(_downloader_covers(server)) == covers

        requests = len(server.requests)
        tabs = len(ext.opened_tabs())
        records = ext.series_state(SERIES_ID)
        third = ext.paste_and_wait(MAIN_LINK)
        (skipped,) = third["series"]
        assert skipped["status"] == "skipped (complete)"
        assert skipped["line"] == (
            "complete, nothing to do: 4 episodes already on disk, 1 locked (5) (checked just now)"
            " — unlocked more in the TikTok app since? --recheck looks again"
        )
        assert len(server.requests) == requests
        assert len(ext.opened_tabs()) == tabs  # the complete skip opens no tab
        assert len(ext.saved_files()) == 4
        assert ext.series_state(SERIES_ID) == records  # and writes nothing: records as they were


def test_c_paid_series_with_and_without_the_session(tmp_path: Path) -> None:
    """Without the session cookie the paid episode 3 is locked and never requested; with it (the
    account that bought it), episode 3 downloads like a free one and the report names it; episode
    4 stays locked either way, zero requests for it; the cookie is stored nowhere."""
    with FakeTikTok() as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        logged_out = ext.paste_and_wait(THIRD_LINK)
        (series,) = logged_out["series"]
        assert series["name"] == THIRD_SERIES_NAME
        assert _statuses(series) == ["done", "done", "skipped-locked", "skipped-locked"]
        assert series["line"] == "complete: 2 of 4 (2 downloaded) — 2 locked (3, 4)"
        assert not _media_of(server, THIRD[3]) and not _media_of(server, THIRD[4])
        assert not any(r.logged_in for r in server.requests)

        ext.add_session_cookie(SESSION_VALUE)
        logged_in = ext.paste_and_wait(THIRD_LINK, recheck=True)
        (series,) = logged_in["series"]
        assert _statuses(series) == ["skipped-exists", "skipped-exists", "done", "skipped-locked"]
        assert series["line"] == (
            "complete: 3 of 4 (1 downloaded, 2 already on disk) — 1 paid episode your account "
            "unlocked (3), 1 locked (4)"
        )
        assert len(_media_of(server, THIRD[3])) == 1 and not _media_of(server, THIRD[4])
        assert server.item_list_requests[-1].logged_in  # the page's own request carried the session
        folder = Path("DramaFetch") / f"{THIRD_SERIES_NAME} [{THIRD_SERIES_ID}]"
        assert ext.saved_files() == [
            folder / f"{THIRD_SERIES_NAME} - Episode {n:02d}.mp4" for n in (1, 2, 3)
        ]
        assert SESSION_VALUE not in json.dumps(ext.storage())


def test_d3_also_ask_for_locked_episodes_asks_for_a_remembered_drm_episode_again(
    tmp_path: Path,
) -> None:
    """An encrypted episode: failed-unavailable with DRM_MESSAGE, nothing saved, no other mirror,
    no fresh list, no cover; the state remembers it, so the next run skips it without a request.
    Only **Also ask for locked episodes** (the box's checkbox, for that paste) asks for it again:
    requested once more, still encrypted, nothing saved, the verdict still remembered — while the
    episodes on disk stay skipped and the checkbox clears."""
    drm = frozenset({(SERIES_ID, 2)})
    with FakeTikTok(drm_media=drm) as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        first = ext.paste_and_wait(MAIN_LINK)
        (series,) = first["series"]
        assert _statuses(series) == ["done", "failed-unavailable", "done", "done", "skipped-locked"]
        assert _rows(series)[2]["message"] == DRM_MESSAGE
        assert not _episode_file(ext, 2).exists()
        assert len(_media_of(server, MAIN_ITEMS[2])) == 1
        assert not _downloader_covers(server, MAIN_ITEMS[2])
        assert len(server.series_page_requests) == 1  # no fresh list for it
        state = ext.series_state(SERIES_ID)
        assert state is not None and state["episodes"]["2"]["message"] == DRM_MESSAGE

        media = len(server.media_requests)
        second = ext.paste_and_wait(MAIN_LINK)
        (series,) = second["series"]
        assert _statuses(series) == [
            "skipped-exists",
            "skipped-locked",
            "skipped-exists",
            "skipped-exists",
            "skipped-locked",
        ]
        assert _rows(series)[2]["message"] == DRM_REMEMBERED_MESSAGE
        assert len(server.media_requests) == media
        assert series["line"] == "complete: 3 of 5 (3 already on disk) — 2 locked (2, 5)"

        # Also ask for locked episodes, for one paste: the remembered verdict is asked again — E2
        # requested once more, encrypted still, nothing saved — while what is on disk is skipped.
        # The checkbox is folded under Options for the next paste (5.0.0): unfolded to tick it
        assert ext.page.locator("#paste-options").evaluate("(options) => options.open") is False
        assert ext.page.locator("#include-locked").is_hidden()
        third = ext.paste_and_wait(MAIN_LINK, include_locked=True)
        (series,) = third["series"]
        rows = _rows(series)
        assert [rows[n]["status"] for n in (1, 2, 3, 4)] == [
            "skipped-exists",
            "failed-unavailable",
            "skipped-exists",
            "skipped-exists",
        ]
        assert rows[2]["message"] == DRM_MESSAGE
        assert [len(_media_of(server, MAIN_ITEMS[n])) for n in range(1, 5)] == [1, 2, 1, 1]
        assert not _episode_file(ext, 2).exists() and not _downloader_covers(server, MAIN_ITEMS[2])
        assert not _media_of(server, MAIN_ITEMS[5])  # the locked one has no play address at all
        assert _videos(ext) == [
            MAIN_FOLDER / f"{SERIES_NAME} - Episode {n:02d}.mp4" for n in (1, 3, 4)
        ]
        assert ext.page.locator("#include-locked").is_checked() is False  # for that paste only
        state = ext.series_state(SERIES_ID)
        assert state is not None and state["episodes"]["2"]["message"] == DRM_MESSAGE


def test_e_rate_limit_stops_records_the_cooldown_and_refuses_the_next_action(
    tmp_path: Path,
) -> None:
    """HTTP 429 from the CDN: the stop, the 30-minute cooldown stored, the rest of the series
    `stopped`, the batch's next series `not started` with no request, and the next actions — a
    paste into the box (nothing queued: the text stays there, the status line names the
    cooldown; a second link pasted after it lands on a line of its own, never glued onto the
    first), the popup's "Download this series" (its job refused at the gate) — refused by the
    cooldown with zero requests."""
    with (
        FakeTikTok(cdn_rate_limit=True) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        entry = ext.paste_and_wait(f"{MAIN_LINK}\n{SECOND_LINK}")
        main, second = entry["series"]
        rows = _rows(main)
        assert rows[1]["status"] == "failed-rate-limited" and rows[1]["message"] == MEDIA_RATE_LIMIT
        for number in (2, 3, 4):
            assert rows[number]["status"] == "failed-rate-limited"
            assert rows[number]["message"] == (
                f"stopped: episode 1 failed-rate-limited: {MEDIA_RATE_LIMIT}"
            )
        assert rows[5]["status"] == "skipped-locked"
        assert len(server.media_requests) == 1 and not _downloader_covers(server)
        assert second["status"] == "not started"
        assert second["error"] == (
            f"not started: batch stopped in {SERIES_NAME} (episode 1 failed-rate-limited)"
        )
        assert not server.series_requests(SECOND_SERIES_ID)
        cooldown = ext.cooldown()
        assert cooldown is not None and cooldown["source"] == "browser"
        assert cooldown["reason"] == MEDIA_RATE_LIMIT
        assert abs(cooldown["until"] - (time.time() + 1800)) < 300
        assert entry["stopped"] == "episode 1 failed-rate-limited"

        page = ext.page
        ext.wait_for(lambda: page.locator("#cooldown-banner").is_visible(), 10)
        requests = len(server.requests)
        jobs = ext.finished_jobs()
        ext.paste(MAIN_LINK)  # refused: no job, the paste lands in the box
        ext.wait_for(
            lambda: page.input_value("#links") == MAIN_LINK, 10, "the paste is not in the box"
        )
        ext.paste(SECOND_LINK)  # refused too: on a line of its own, never glued onto the first
        ext.wait_for(
            lambda: page.input_value("#links") == f"{MAIN_LINK}\n{SECOND_LINK}",
            10,
            "the second paste is not on a line of its own",
        )
        # what the owner types right after it is an edit of its own: one Ctrl+Z takes back the
        # typing, never the link the page put there with it; the page's own edit is one of
        # Chrome's too: the next Ctrl+Z takes it back, Ctrl+Shift+Z brings it again. One key:
        # the cooldown's countdown, rewritten every second, would split longer typing in two.
        page.keyboard.type("x")
        ext.wait_for(lambda: page.input_value("#links") == f"{MAIN_LINK}\n{SECOND_LINK}x", 10)
        page.keyboard.press("ControlOrMeta+Z")
        ext.wait_for(
            lambda: page.input_value("#links") == f"{MAIN_LINK}\n{SECOND_LINK}",
            10,
            "Ctrl+Z did not take back the typing alone",
        )
        page.keyboard.press("ControlOrMeta+Z")
        ext.wait_for(lambda: page.input_value("#links") == MAIN_LINK, 10, "Ctrl+Z did not undo")
        page.keyboard.press("ControlOrMeta+Shift+Z")
        ext.wait_for(
            lambda: page.input_value("#links") == f"{MAIN_LINK}\n{SECOND_LINK}",
            10,
            "Ctrl+Shift+Z did not redo",
        )
        # the box shows 4 rows: a link the page lands below them is scrolled into view, as
        # Chrome's own paste is — never a paste that seems to do nothing
        for n in range(3, 7):
            link = f"https://www.tiktok.com/shortdrama/episode/76993937702567823{n:02d}/1"
            ext.paste(link)
            ext.wait_for(lambda link=link: page.input_value("#links").endswith(f"\n{link}"), 10)
        assert page.evaluate(
            "() => { const box = document.getElementById('links');"
            " return box.scrollHeight > box.clientHeight"
            " && box.scrollTop + box.clientHeight >= box.scrollHeight - 1; }"
        ), "the last link pasted is out of the box's view"
        status = page.locator("#input-status")
        assert (status.text_content() or "").startswith("TikTok refused a request at ")
        assert "error" in (status.get_attribute("class") or "")
        assert ext.finished_jobs() == jobs and ext.idle()
        popup = ext.context.new_page()
        popup.goto(f"chrome-extension://{ext.extension_id}/src/app/popup.html")
        popup.evaluate(
            "(id) => chrome.runtime.sendMessage({type: 'dramafetch:open', load: id})", SERIES_ID
        )
        ext.wait_for(lambda: ext.finished_jobs() > jobs and ext.idle(), 30)
        refused = ext.journal()[0]
        assert (refused["kind"], refused["label"]) == ("batch", f"Series {SERIES_ID}")
        assert str(refused["error"]).startswith("TikTok refused a request at ")
        assert len(server.requests) == requests
        assert [url for url in ext.tab_urls() if url.endswith("/app.html")] == [ext.app_url]


def test_f_batch_of_three_series_rests_between_them_and_never_interleaves(tmp_path: Path) -> None:
    """Three series, strictly one after the other, each listed right before its own downloads,
    with one announced series rest between two series that contact TikTok."""
    with FakeTikTok() as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        entry = ext.paste_and_wait(
            "\n".join([MAIN_LINK, f"# a comment\n{SECOND_LINK}", THIRD_LINK])
        )
        lines = [series["line"] for series in entry["series"]]
        assert lines == [
            "complete: 4 of 5 (4 downloaded) — 1 locked (5)",
            "complete: 3 of 3 (3 downloaded)",
            "complete: 2 of 4 (2 downloaded) — 2 locked (3, 4)",
        ]
        assert [series["name"] for series in entry["series"]] == [
            SERIES_NAME,
            SECOND_SERIES_NAME,
            THIRD_SERIES_NAME,
        ]
        rests = [pause for pause in entry["pauses"] if pause["kind"] == "series-rest"]
        assert len(rests) == 2 and len(entry["pauses"]) == 2
        assert all(pause["text"].endswith(" s before the next series") for pause in rests)
        spans = []
        for series_id in (SERIES_ID, SECOND_SERIES_ID, THIRD_SERIES_ID):
            records = server.series_requests(series_id)
            indexes = [server.requests.index(record) for record in records]
            spans.append((min(indexes), max(indexes)))
        assert spans[0][1] < spans[1][0] and spans[1][1] < spans[2][0]  # never interleaved
        assert len(_media_of(server, SECOND_ITEMS[0])) == 1
        assert len(ext.saved_files()) == 4 + 3 + 2


def test_g_truncated_transfer_fails_without_a_second_mirror(tmp_path: Path) -> None:
    """A body cut short by the network: `failed` "download looks incomplete or wrong: truncated
    body …", nothing saved, no next mirror, no cover; three in a row stop the run."""
    with (
        FakeTikTok(truncate_media=True) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        entry = ext.paste_and_wait(MAIN_LINK)
        (series,) = entry["series"]
        rows = _rows(series)
        for number in (1, 2, 3):
            assert rows[number]["status"] == "failed"
            message = rows[number]["message"]
            assert message.startswith(f"{INCOMPLETE_PREFIX}truncated body (")
            assert message.endswith(" from 127.0.0.1")
        assert rows[4]["status"] == "failed"
        assert rows[4]["message"].startswith("stopped: 3 consecutive failures (last: ")
        assert rows[5]["status"] == "skipped-locked"
        assert [len(_media_of(server, MAIN_ITEMS[n])) for n in (1, 2, 3, 4)] == [1, 1, 1, 0]
        assert not _downloader_covers(server)
        assert _videos(ext) == []  # only the report of the failures (test_q)
        assert entry["stopped"] == "3 consecutive failures"


def test_h_expired_play_urls_cost_one_rediscovery_then_save(tmp_path: Path) -> None:
    """Every play URL of the first listing has expired: one in-run re-discovery of the series
    (cached for the rest of the run), then every episode saved; no expired URL is requested."""
    with (
        FakeTikTok(expired_media_first_visit=True) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        entry = ext.paste_and_wait(MAIN_LINK)
        (series,) = entry["series"]
        assert _statuses(series) == ["done"] * 4 + ["skipped-locked"]
        assert entry["refreshes"] == 1
        assert len(server.series_page_requests) == 2
        assert len(server.media_requests) == 4
        assert len(ext.saved_files()) == 4


def test_i_captcha_stops_and_starts_the_cooldown(tmp_path: Path) -> None:
    """A verification page instead of the series: the batch stops (`captcha`), the cooldown
    starts (source `discovery`), the next series is not started, and the tab is closed."""
    with FakeTikTok(challenge=True) as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        entry = ext.paste_and_wait(f"{MAIN_LINK}\n{SECOND_LINK}")
        main, second = entry["series"]
        assert main["error_kind"] == "captcha"
        assert str(main["error"]).startswith("TikTok is asking for a verification (captcha)")
        assert second["error"] == f"not started: batch stopped in {SERIES_ID} (captcha)"
        cooldown = ext.cooldown()
        assert cooldown is not None and cooldown["source"] == "discovery"
        assert not server.item_list_requests and not server.media_requests
        assert len(server.series_page_requests) == 1
        assert not any(url.startswith(server.base_url) for url in ext.tab_urls())


def test_i_captcha_after_the_first_page_stops_and_starts_the_cooldown(tmp_path: Path) -> None:
    """TikTok's wall raised AFTER the first list page (every later page answered with the captcha
    page): the extension's own fetch of the second page is refused while the page shows no wall
    yet, so it scrolls; the page's own scroll request is refused too and the page shows the wall;
    the quiet scroll round sees it — `captcha`, the cooldown, the next series not started, and
    not one download from the partial list. The list requests: the page's first one, the
    extension's replay of it, its second-page fetch and the page's scroll request — plus, when
    the observer saw that scroll request complete before the round looked for the page's own
    URLs, one re-fetch of that URL (refused the same way; the fallback re-fetches each of the
    page's URLs once, as always): four or five, never a download."""
    with (
        FakeTikTok(challenge_after_first_page=True) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        entry = ext.paste_and_wait(f"{MAIN_LINK}\n{SECOND_LINK}")
        main, second = entry["series"]
        assert main["error_kind"] == "captcha"
        assert str(main["error"]).startswith("TikTok is asking for a verification (captcha)")
        assert second["error"] == f"not started: batch stopped in {SERIES_ID} (captcha)"
        cooldown = ext.cooldown()
        assert cooldown is not None and cooldown["source"] == "discovery"
        requests = [(r.query["cursor"], r.from_scroll) for r in server.item_list_requests]
        assert requests[:4] == [("0", False), ("0", False), ("3", False), ("3", True)]
        assert requests[4:] in ([], [("3", False)])  # the page's own URL re-fetched once, at most
        assert not server.media_requests and len(server.series_page_requests) == 1
        assert not any(url.startswith(server.base_url) for url in ext.tab_urls())


def test_i_login_redirect_stops_without_a_cooldown(tmp_path: Path) -> None:
    """TikTok's login wall: the batch stops (`login required`), no cooldown (not a refusal)."""
    with (
        FakeTikTok(require_login=True) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        entry = ext.paste_and_wait(f"{MAIN_LINK}\n{SECOND_LINK}")
        main, second = entry["series"]
        assert main["error_kind"] == "login" and main["error"] == LOGIN_REDIRECT
        assert second["error"] == f"not started: batch stopped in {SERIES_ID} (login required)"
        assert ext.cooldown() is None
        assert not server.media_requests and not server.series_requests(SECOND_SERIES_ID)
        assert not any(url.startswith(server.base_url) for url in ext.tab_urls())


def _job_rests(entry: dict[str, Any]) -> list[str]:
    """The rests between jobs a finished job announced (`resting N s before the next series`)."""
    return [pause["text"] for pause in entry["pauses"] if pause["kind"] == "job-rest"]


def test_j_a_redirect_is_never_followed(tmp_path: Path) -> None:
    """A 302 from the fake CDN to a host the test copy does not cover (`localhost`) is never
    followed, for a video or for its cover. A video so redirected is refused like a 403 — the next
    URL, `failed-unavailable`, nothing saved, so no cover asked for either. A cover so redirected,
    the videos served as usual, is refused at once: each episode `done`, its message noting the
    cover's redirect that was not followed, nothing embedded, every cover asked for once. Not one
    request reaches that host."""
    with (
        FakeTikTok(redirect_media=True, redirect_covers=True) as server,
        ExtensionHarness(tmp_path / "videos", server.base_url) as ext,
    ):
        entry = ext.paste_and_wait(MAIN_LINK)
        (series,) = entry["series"]
        rows = _rows(series)
        assert _statuses(series) == ["failed-unavailable"] * 3 + ["failed", "skipped-locked"]
        assert rows[1]["message"].endswith("(a redirect from 127.0.0.1, not followed)")
        assert rows[4]["message"].startswith("stopped: 3 consecutive failures (last: ")
        assert _videos(ext) == []  # only the report of the failures (test_q)
        assert server.cover_requests == []  # no video, so no cover GET
    assert server.media_requests and not server.elsewhere_requests

    # the covers alone redirected off the covered hosts: the videos saved, each cover refused
    with (
        FakeTikTok(redirect_covers=True) as server,
        ExtensionHarness(tmp_path / "covers", server.base_url) as ext,
    ):
        entry = ext.paste_and_wait(MAIN_LINK)
        (series,) = entry["series"]
        rows = _rows(series)
        assert _statuses(series) == ["done"] * 4 + ["skipped-locked"]
        for number in range(1, 5):
            assert rows[number]["message"].endswith(
                "; cover: a redirect from 127.0.0.1, not followed"
            )
            tags = MP4(_episode_file(ext, number)).tags
            assert tags is None or "covr" not in tags  # nothing embedded
        assert _videos(ext) == [
            MAIN_FOLDER / f"{SERIES_NAME} - Episode {n:02d}.mp4" for n in range(1, 5)
        ]
    assert [r.path for r in server.cover_requests] == [
        f"/cover/{MAIN_ITEMS[n]}.jpg" for n in range(1, 5)
    ]  # each asked for once, its redirect never followed
    assert len(server.media_requests) == 4 and not server.elsewhere_requests


def test_k2_a_retry_lists_the_series_again_for_the_session_logged_in_now(tmp_path: Path) -> None:
    """The **Did not download** box's **Retry** — a `selection` job, the one kind a user starts by
    hand besides a batch since DramaFetch 5.0.0 took **See episodes** away — never takes the list an
    earlier job read: someone else, or nobody, may be logged in by now. A paste with the session
    (the account that bought episode 3) leaves E03 failed, its transfer cut short (the automatic
    retry turned off first, so that the retry is the user's); logged out, **Retry** rests between
    jobs, lists the series again — without the session — and that list decides: E03 is locked now,
    skipped without a request; nothing of the earlier session's list is used."""
    settings = {"restMinS": 0.5, "restMaxS": 6}
    with (
        FakeTikTok(truncate_once=frozenset({(THIRD_SERIES_ID, 3)})) as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        ext.turn_off_auto_retry()  # the retry is the user's, pressed after logging out
        ext.add_session_cookie(SESSION_VALUE)
        first = ext.paste_and_wait(THIRD_LINK)
        (series,) = first["series"]
        assert _statuses(series) == ["done", "done", "failed", "skipped-locked"]
        assert _rows(series)[3]["message"].startswith(f"{INCOMPLETE_PREFIX}truncated body (")
        assert server.item_list_requests[-1].logged_in  # listed with the session: E03 unlocked
        assert len(_media_of(server, THIRD[3])) == 1
        retry = ext.page.locator("#retry-button")
        assert retry.is_enabled()
        assert retry.text_content() == "Retry the episodes that did not download (1)"

        ext.context.clear_cookies()  # logged out of the fake TikTok
        pages = len(server.series_page_requests)
        entry = ext._run("#retry-button", 90)
        assert (entry["kind"], entry["label"]) == ("selection", f"Retry 1 of {THIRD_SERIES_NAME}")
        assert entry["stopped"] is None
        (series,) = entry["series"]
        assert _statuses(series) == ["skipped-locked"]
        assert _rows(series)[3]["message"].startswith("looks locked: ")
        assert len(_media_of(server, THIRD[3])) == 1  # never asked for again
        assert len(server.series_page_requests) == pages + 1  # listed again, without the session
        assert not server.item_list_requests[-1].logged_in
        assert len(_job_rests(entry)) == 1  # the rest came first: the list follows right after it
        assert ext.page.locator("#failed-block").is_hidden()  # nothing left that failed


def test_l2_the_rest_between_jobs_holds_after_a_run_a_stop_and_a_closed_tab(
    tmp_path: Path,
) -> None:
    """The rest between two jobs that contact TikTok counts from the last contact, whatever ended
    the job — a run that ran its course, a run the user stopped, a run whose tab was closed (the
    contact is stored as it happens) — so the next job rests before its first request; the first
    job of all, with no contact before it, rests not."""
    settings = {"delayMinS": 1, "delayMaxS": 1, "restMinS": 0.5, "restMaxS": 6}
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):

        def contact() -> float:
            stored = ext.storage("pacing")["pacing"]["lastContactAt"]
            assert isinstance(stored, (int, float))
            return float(stored)

        started = time.time()
        assert _job_rests(ext.paste_and_wait(SECOND_LINK)) == []  # nothing contacted TikTok yet
        assert contact() >= started
        # Look again, so that the drama on disk is listed: a job that contacts TikTok
        assert len(_job_rests(ext.paste_and_wait(SECOND_LINK, recheck=True))) == 1

        page = ext.page
        jobs = ext.finished_jobs()
        ext.paste(MAIN_LINK)
        ext.wait_for(lambda: bool(_media_of(server, MAIN_ITEMS[1])), 30, "no first episode")
        seen = time.time()
        ext.wait_for(lambda: page.locator("#progress-pause").is_visible(), 30, "no pause")
        page.click("#stop-button")
        ext.wait_for(lambda: ext.finished_jobs() > jobs and ext.idle(), 30, "not stopped")
        assert ext.journal()[0]["stopped"] is not None
        assert contact() >= seen  # the stopped run's end
        assert len(_job_rests(ext.paste_and_wait(THIRD_LINK))) == 1

        ext.paste(MAIN_LINK)
        ext.wait_for(lambda: bool(_media_of(server, MAIN_ITEMS[2])), 30, "no second episode")
        seen = time.time()
        ext.wait_for(lambda: page.locator("#progress-pause").is_visible(), 30, "no pause")
        page.close()  # mid-run: the job's own clean-up never runs
        ext.reopen_app()
        assert contact() >= seen - 1  # stored when the episode was fetched
        assert len(_job_rests(ext.paste_and_wait(MAIN_LINK))) == 1


def test_m2_the_tiktok_tab_a_paste_opened_is_closed_when_the_app_tab_goes_away_mid_listing(
    tmp_path: Path,
) -> None:
    """The DramaFetch tab closed — or reloaded — while a pasted drama is being listed, before any
    of its downloads: its own clean-up never runs, yet the muted TikTok tab it opened is closed (by
    the background worker; by the reloaded page)."""
    with (
        FakeTikTok(slow_pagination_s=20) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        series_page = f"{server.base_url}/shortdrama/episode/"
        watcher = ext.context.new_page()
        watcher.goto(f"chrome-extension://{ext.extension_id}/src/app/popup.html")

        def tiktok_tabs() -> list[str]:
            urls: list[str] = watcher.evaluate(
                "async () => (await chrome.tabs.query({}))"
                ".map((tab) => tab.url || tab.pendingUrl || '')"
            )
            return [url for url in urls if url.startswith(series_page)]

        for how in ("close", "reload"):
            lists = len(server.item_list_requests)
            ext.paste(MAIN_LINK)
            # the page's own list request, the repeated first page, then the slow second page
            ext.wait_for(lambda: len(server.item_list_requests) >= lists + 3, 30, "not listing")  # noqa: B023
            assert len(tiktok_tabs()) == 1
            assert not server.media_requests  # still listing: nothing downloaded
            if how == "close":
                ext.page.close()
                ext.wait_for(lambda: not tiktok_tabs(), 10, "the TikTok tab stayed open")
                ext.reopen_app()
            else:
                ext.page.reload()
                ext.wait_for(lambda: not tiktok_tabs(), 10, "the TikTok tab stayed open")


def test_n_a_file_deleted_right_after_a_run_is_downloaded_again(tmp_path: Path) -> None:
    """Chrome re-checks whether its downloads still exist at most once every 10 s: the run right
    after an episode's file was deleted waits that out (no request meanwhile), finds the file gone
    and downloads that episode again — never the complete skip over a missing file."""
    chrome_rate_limit = {"existenceRateLimitS": 10}
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=chrome_rate_limit) as ext,
    ):
        assert ext.paste_and_wait(MAIN_LINK)["series"][0]["status"] == "complete"
        _episode_file(ext, 2).unlink()
        media = len(server.media_requests)
        (series,) = ext.paste_and_wait(MAIN_LINK)["series"]
        assert _statuses(series) == [
            "skipped-exists",
            "done",
            "skipped-exists",
            "skipped-exists",
            "skipped-locked",
        ]
        assert series["line"] == "complete: 4 of 5 (1 downloaded, 3 already on disk) — 1 locked (5)"
        assert [r.path for r in server.media_requests[media:]] == [f"/cdn/{MAIN_ITEMS[2]}/0.mp4"]
        assert _episode_file(ext, 2).is_file()


def test_o_a_download_id_chrome_hands_out_again_is_not_the_episode(tmp_path: Path) -> None:
    """Once Chrome's download history is cleared and Chrome restarts, it hands its download ids out
    again — here to four unrelated downloads: the episodes recorded under those ids are not on disk
    (the recorded file decides, not the id), so the next run downloads them again."""
    profile = tmp_path / "profile"
    with FakeTikTok() as server:
        with ExtensionHarness(tmp_path, server.base_url, profile=profile) as ext:
            ext.paste_and_wait(MAIN_LINK)
            state = ext.series_state(SERIES_ID)
            assert state is not None
            ids = sorted(state["episodes"][str(n)]["download_id"] for n in range(1, 5))
            ext.page.evaluate("() => chrome.downloads.erase({})")
            shutil.rmtree(ext.downloads / "DramaFetch")
        with ExtensionHarness(tmp_path, server.base_url, profile=profile) as ext:
            reused: list[int] = ext.page.evaluate(
                """async () => {
                  const ids = [];
                  for (let i = 0; i < 4; i += 1) {
                    const url = URL.createObjectURL(new Blob(['unrelated ' + i]));
                    const filename = 'unrelated-' + i + '.txt';
                    ids.push(await chrome.downloads.download({url, filename}));
                  }
                  return ids;
                }"""
            )
            assert sorted(reused) == ids  # the very ids the episodes were saved under
            media = len(server.media_requests)
            (series,) = ext.paste_and_wait(MAIN_LINK)["series"]
            assert _statuses(series) == ["done"] * 4 + ["skipped-locked"]
            assert len(server.media_requests) == media + 4
            assert [path.name for path in ext.saved_files() if path.suffix == ".mp4"] == [
                f"{SERIES_NAME} - Episode {n:02d}.mp4" for n in range(1, 5)
            ]


def _failed_row(page: Page, series_id: str) -> Locator:
    """The rows of a drama's episodes that did not download, in its **Done** entry (DramaFetch
    5.0.0; the failed table's rows until then)."""
    return page.locator(f"#report-lines li[data-series-id='{series_id}'] tr.failed")


def _downloaded_line(page: Page, series_id: str) -> str | None:
    """A drama's **Done** entry's line of the episodes it has (`E01, E03 downloaded`), or None
    when it has none."""
    line = page.locator(f"#report-lines li[data-series-id='{series_id}'] .done-summary")
    return line.text_content() if line.count() == 1 else None


def test_p_the_episodes_that_did_not_download_are_shown_apart_and_retried(tmp_path: Path) -> None:
    """A run whose downloads fail — transfers cut short (`download looks incomplete or wrong`), an
    encrypted episode, then the stop after three failures in a row — shows the episodes that did
    not download apart from the ones that completed, with their count and a retry button. The
    retry is one selection job over exactly those episodes (never the
    locked one): a fresh resolve, the state's DRM memory respected (episode 2 skipped without a
    request), the others requested once more and failing again; nothing saved; the block then
    shows what failed again — since DramaFetch 5.0.0 in the drama's **Done** entry, its locked
    episode and the one remembered as DRM-protected muted beside them. With the settings' defaults:
    a run that three failures in a row stopped is never retried on its own (1.8.0), so this retry
    is the user's."""
    drm = frozenset({(SERIES_ID, 2)})
    with (
        FakeTikTok(truncate_media=True, drm_media=drm) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        first = ext.paste_and_wait(MAIN_LINK)
        assert [entry["label"] for entry in ext.journal()] == [first["label"]]  # nothing queued
        (series,) = first["series"]
        assert _statuses(series) == [
            "failed",
            "failed-unavailable",
            "failed",
            "failed",
            "skipped-locked",
        ]
        rows = _rows(series)
        assert rows[1]["message"].startswith(f"{INCOMPLETE_PREFIX}truncated body (")
        assert rows[2]["message"] == DRM_MESSAGE
        assert rows[4]["message"].startswith("stopped: 3 consecutive failures (last: ")
        assert _videos(ext) == []  # the report of the failures is saved by default: test_q
        assert [len(_media_of(server, MAIN_ITEMS[n])) for n in range(1, 6)] == [1, 1, 1, 0, 0]

        page = ext.page
        assert page.locator("#failed-block").is_visible()
        assert page.locator("#failed-auto").is_hidden()  # nothing will be retried on its own
        assert done_rows(page, SERIES_ID) == [
            ("1", "failed"),
            ("2", "failed-unavailable"),
            ("3", "failed"),
            ("4", "failed"),
        ]
        assert done_rows(page, SERIES_ID, "locked") == [("5", "skipped-locked")]
        assert _downloaded_line(page, SERIES_ID) is None  # nothing downloaded
        entry_of = page.locator(f"#report-lines li[data-series-id='{SERIES_ID}']")
        assert entry_of.locator(".done-name").text_content() == SERIES_NAME
        failed_rows = _failed_row(page, SERIES_ID)
        cells = failed_rows.first.locator("td")
        assert cells.nth(0).text_content() == "E01"
        assert cells.nth(1).locator(".badge").get_attribute("data-status") == "failed"
        assert failed_rows.nth(1).locator(".badge").text_content() == "unavailable"
        assert failed_rows.nth(3).locator(".badge").text_content() == "stopped"
        assert page.locator("#failed-heading").text_content() == "Did not download (4)"
        retry = page.locator("#retry-button")
        assert retry.is_visible() and retry.is_enabled()
        assert retry.text_content() == "Retry the episodes that did not download (4)"

        pages = len(server.series_page_requests)
        entry = ext._run("#retry-button", 90)
        assert entry["kind"] == "selection" and entry["label"] == f"Retry 4 of {SERIES_NAME}"
        (retried,) = entry["series"]
        assert [(row["number"], row["status"]) for row in retried["rows"]] == [
            (1, "failed"),
            (2, "skipped-locked"),
            (3, "failed"),
            (4, "failed"),
        ]
        assert _rows(retried)[2]["message"] == DRM_REMEMBERED_MESSAGE
        assert _rows(retried)[4]["message"].startswith(f"{INCOMPLETE_PREFIX}truncated body (")
        assert entry["stopped"] == "3 consecutive failures"
        assert len(server.series_page_requests) == pages + 1  # listed again, right before
        assert [len(_media_of(server, MAIN_ITEMS[n])) for n in range(1, 6)] == [2, 1, 2, 1, 0]
        assert _videos(ext) == []
        assert page.locator("#failed-block").is_visible()
        assert done_rows(page, SERIES_ID) == [
            ("1", "failed"),
            ("3", "failed"),
            ("4", "failed"),
        ]
        # the retry's skip — the DRM verdict remembered — beside the locked one (5.0.0: the drama's
        # entry keeps every row this tab's runs of it gave, the newest per episode)
        assert done_rows(page, SERIES_ID, "locked") == [
            ("2", "skipped-locked"),
            ("5", "skipped-locked"),
        ]
        assert page.locator("#failed-heading").text_content() == "Did not download (3)"
        assert retry.is_enabled()
        assert retry.text_content() == "Retry the episodes that did not download (3)"


def test_q_a_report_of_the_episodes_that_did_not_download_is_saved(tmp_path: Path) -> None:
    """The same failing run as test_p (a paste: a batch, so the locked episode has a row
    too), with a session cookie set: at its end exactly one report is saved as
    `DramaFetch/reports/<Series> - did not download <date time>.json` — a JSON document with the
    job, the series, every episode that did not download (the failed ones and the locked one)
    with its probable cause and the attempts the downloader made (hosts, HTTP statuses, sizes;
    never a query string), the raw list item TikTok served, no reference row (nothing downloaded)
    — and never the cookie's value nor its name; the page says so, and the **Save the report**
    button is enabled. With the setting turned off the retry (a selection job) saves no report;
    the button then saves the retry's one."""
    drm = frozenset({(SERIES_ID, 2)})
    with (
        FakeTikTok(truncate_media=True, drm_media=drm) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        ext.add_session_cookie(SESSION_VALUE)  # so that the privacy check means something
        entry = ext.paste_and_wait(MAIN_LINK)
        (series,) = entry["series"]
        assert _statuses(series) == [
            "failed",
            "failed-unavailable",
            "failed",
            "failed",
            "skipped-locked",
        ]
        assert server.item_list_requests[-1].logged_in  # the session reached the fake TikTok
        page = ext.page
        line = page.locator("#failed-report")
        ext.wait_for(lambda: len(_report_files(ext)) == 1, 20, "the report was not saved")
        (report_path,) = _report_files(ext)
        assert _REPORT_NAME_RE.match(report_path.name), report_path.name
        assert "(" not in report_path.name  # the first report: no uniquify suffix
        assert _videos(ext) == []
        text = (ext.downloads / report_path).read_text(encoding="utf-8")
        assert SESSION_VALUE not in text and "sessionid" not in text
        report = json.loads(text)
        assert report["dramafetch_report"] == 1
        assert report["test_mode"] is True
        assert report["job"]["kind"] == "batch" and report["job"]["label"]
        assert report["job"]["stopped"] == "3 consecutive failures"
        (reported,) = report["series"]
        assert reported["series_id"] == SERIES_ID and reported["name"] == SERIES_NAME
        assert reported["listed"] == 5
        assert reported["access_counts"] == {"free": 4, "unlocked": 0, "locked": 1}
        assert reported["reference"] is None  # nothing downloaded to compare with
        rows = {row["number"]: row for row in reported["not_downloaded"]}
        assert [row["number"] for row in reported["not_downloaded"]] == [1, 2, 3, 4, 5]
        assert [rows[n]["status"] for n in range(1, 6)] == _statuses(series)
        assert len(report["summary"]) == 5
        assert report["summary"][0].startswith(f"E01 failed — {INCOMPLETE_PREFIX}truncated body (")
        assert " — probable cause: the transfer was cut short (" in report["summary"][0]

        # E01: one truncated transfer — Chromium's network stack checks the Content-Length itself
        # and drops the transfer (`ERR_CONTENT_LENGTH_MISMATCH`) before the body reaches the page,
        # so no byte count: the announced size, the host, never the signed query
        (attempt,) = rows[1]["attempts"]
        assert rows[1]["attempted"] is True
        assert attempt["requested"] is True and attempt["http_status"] == 200
        assert attempt["content_length"] == 128 * 1024 and attempt["received_bytes"] is None
        assert attempt["outcome"] == "truncated body (the transfer was cut short)"
        assert attempt["content_type"] == "video/mp4" and attempt["redirect_hops"] == 0
        assert "?" not in attempt["url"] and attempt["host"] == "127.0.0.1"
        assert attempt["url"].startswith(f"{server.base_url}/cdn/{MAIN_ITEMS[1]}/")
        assert rows[1]["message"].startswith(f"{INCOMPLETE_PREFIX}truncated body (")
        assert rows[1]["probable_cause"].startswith("the transfer was cut short (")
        assert rows[1]["raw"]["id"] == MAIN_ITEMS[1]
        # E02: the encrypted body, refused at once
        (attempt,) = rows[2]["attempts"]
        assert attempt["outcome"] == "encrypted (DRM)" and attempt["http_status"] == 200
        assert rows[2]["message"] == DRM_MESSAGE
        assert rows[2]["probable_cause"].startswith("encrypted media (DRM)")
        # E04: the stop came first — nothing asked
        assert rows[4]["status"] == "failed"
        assert rows[4]["message"].startswith("stopped: ")
        assert rows[4]["attempts"] == [] and rows[4]["attempted"] is False
        assert rows[4]["probable_cause"].startswith("not attempted")
        # E05: locked in the list, never attempted, its list item as served
        assert rows[5]["status"] == "skipped-locked" and rows[5]["attempted"] is False
        assert rows[5]["attempts"] == [] and rows[5]["access"] == "locked"
        assert rows[5]["lock_hints"] and rows[5]["raw"]["id"] == MAIN_ITEMS[5]
        assert rows[5]["probable_cause"].startswith("listed as locked for this session: ")
        # the page: the file's name (said once its download has completed), the button
        ext.wait_for(
            lambda: (
                line.is_visible() and line.text_content() == f"Report saved: {report_path.name}"
            ),
            10,
            "the page did not say the report was saved",
        )
        report_button = page.locator("#report-button")
        assert report_button.is_visible() and report_button.is_enabled()
        assert report_button.text_content() == "Save the report"

        # the setting off: the retry saves no report, the button saves the retry's
        page.click("#settings-card > summary")
        assert page.locator("#setting-report").is_checked()  # on by default
        page.uncheck("#setting-report")
        page.click("#settings-save")
        ext.wait_for(
            lambda: page.locator("#settings-status").text_content() == "Settings saved.",
            10,
            "the settings were not saved",
        )
        assert ext.storage("settings")["settings"]["report"] is False
        retry = ext._run("#retry-button", 90)
        assert retry["kind"] == "selection" and retry["stopped"] == "3 consecutive failures"
        assert len(_report_files(ext)) == 1  # no new report
        assert line.is_hidden()  # this job's line: nothing was saved
        assert report_button.is_enabled()
        report_button.click()
        ext.wait_for(lambda: len(_report_files(ext)) == 2, 20, "the report was not saved")
        second = [path for path in _report_files(ext) if path != report_path]
        (second_path,) = second
        assert _REPORT_NAME_RE.match(second_path.name), second_path.name
        # the file is on disk a moment before the page has heard that its download completed
        ext.wait_for(
            lambda: (
                line.is_visible() and line.text_content() == f"Report saved: {second_path.name}"
            ),
            10,
            "the page did not say the second report was saved",
        )
        retried = json.loads((ext.downloads / second_path).read_text(encoding="utf-8"))
        assert [row["number"] for row in retried["series"][0]["not_downloaded"]] == [1, 2, 3, 4]
        assert retried["series"][0]["not_downloaded"][1]["status"] == "skipped-locked"
        assert retried["job"]["kind"] == "selection"
        assert retried["job"]["label"] == f"Retry 4 of {SERIES_NAME}"
        assert SESSION_VALUE not in json.dumps(retried) and "sessionid" not in json.dumps(retried)
        assert ext.saved_files() == sorted([report_path, second_path])  # still no video


def test_r2_a_free_series_with_conditions_locks_its_short_header_and_names_a_short_served_file(
    tmp_path: Path,
) -> None:
    """The fourth series (the owner's real payload shape of 2026-11-06, `isLimitedFree`), the CDN
    serving episode 3 as TikTok served the owner's 7 — the whole file by size, a header that plays
    2 s of the 10 s the list announces. A paste saves episodes 1-2 and skips 3 as locked from the
    list alone, with the list's own hint (`plays 2 s of 10 s`: `music.duration` against
    `video.duration`; `IsFreeIntro: false` / `IsPreview` / `PreviewType` lock nothing) and no
    request for it — but since 3.0.1 (§9) episode 3 is a free one DramaFetch only GUESSED was
    locked: `not downloaded (free)` under **Did not download** with the hint, the line
    `incomplete`, a report saved, no complete mark. The same paste with **Also ask for locked
    episodes** — the drama listed again, never found complete — asks for episode 3 once, episodes
    1-2 on disk and skipped: `failed-unavailable` with the short-served message, nothing saved for
    it, no cover; the page shows it apart with the checkbox advice in place of `--recheck`; the
    report's probable cause names the short-served file and its `episodes_digest` carries every
    listed episode's `music.duration` (3, 3, 2) next to the video's, whether DramaFetch only
    guessed it was locked, and the sound's id and title."""
    short = frozenset({(FOURTH_SERIES_ID, 3)})
    hint = f"{SHORT_HEADER_HINT_PREFIX}2 s of {SHORT_HEADER_LISTED_DURATION_S} s"
    served = (
        f"{SHORT_SERVED_PREFIX}the whole file came ({MEDIA_SIZE} bytes, as listed) but it plays "
        f"2 s of {SHORT_HEADER_LISTED_DURATION_S} s — if the TikTok app plays it whole, watch it "
        f"there, then {RECHECK_HINT_TAIL}; if the app breaks at the same point, the episode is "
        "defective on TikTok's side and no retry changes it"
    )
    with (
        FakeTikTok(short_header_media=short) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        page = ext.page
        first = ext.paste_and_wait(FOURTH_SERIES_ID)
        (series,) = first["series"]
        assert _statuses(series) == ["done", "done", "skipped-locked"]
        assert _rows(series)[3]["message"] == f"looks locked: {hint}"  # the list's own hint
        assert _rows(series)[3].get("guessed") is True  # 3.0.1: only DramaFetch's guess
        # 3.0.1 (§9): episode 3 is a free one DramaFetch only guessed was locked — not downloaded,
        # never "complete" (the line used to read `complete: 2 of 3 (2 downloaded) — 1 locked (3)`)
        assert series["line"] == (
            "incomplete: 2 of 3 — 1 free episode not asked for (3): "
            "TikTok's list made it look locked"
        )
        assert [len(_media_of(server, FOURTH[n])) for n in (1, 2, 3)] == [1, 1, 0]
        assert _downloader_covers(server, FOURTH[3]) == []
        assert _videos(ext) == [
            FOURTH_FOLDER / f"{FOURTH_SERIES_NAME} - Episode {n:02d}.mp4" for n in (1, 2)
        ]
        state = ext.series_state(FOURTH_SERIES_ID)
        assert state is not None and state["complete_at"] is None  # no complete mark
        # the page (3.0.1): episode 3 under Did not download — `not downloaded (free)` with the
        # list's hint, the display's English as is —, never among the locked ones (5.0.0: in the
        # drama's Done entry, its two episodes downloaded)
        assert page.locator("#failed-block").is_visible()
        assert done_rows(page, FOURTH_SERIES_ID) == [("3", "skipped-locked")]
        guessed_row = _failed_row(page, FOURTH_SERIES_ID).first
        assert guessed_row.get_attribute("data-guessed") == "1"
        assert guessed_row.locator(".badge").text_content() == "not downloaded (free)"
        assert (guessed_row.locator("td.message").text_content() or "").endswith(hint)
        assert done_rows(page, FOURTH_SERIES_ID, "locked") == []
        assert _downloaded_line(page, FOURTH_SERIES_ID) == "E01–E02 downloaded"  # noqa: RUF001
        # its report (3.0.1): episode 3 not asked for, nothing attempted
        ext.wait_for(lambda: len(_report_files(ext)) == 1, 20, "the report was not saved")
        (guessed_path,) = _report_files(ext)
        guessed_report = json.loads((ext.downloads / guessed_path).read_text(encoding="utf-8"))
        (guessed_reported,) = guessed_report["series"]
        (not_asked,) = guessed_reported["not_downloaded"]
        assert (not_asked["number"], not_asked["status"]) == (3, "skipped-locked")
        assert not_asked["guessed_lock"] is True and not_asked["attempted"] is False

        selected = ext.paste_and_wait(FOURTH_SERIES_ID, include_locked=True, timeout_s=90)
        assert selected["kind"] == "batch"
        (series,) = selected["series"]
        assert _statuses(series) == ["skipped-exists", "skipped-exists", "failed-unavailable"]
        row = _rows(series)[3]
        assert row["message"] == served  # byte for byte the Python engines' message
        assert series["line"] == "incomplete: 2 of 3 — 1 failed (3)"
        assert [len(_media_of(server, FOURTH[n])) for n in (1, 2, 3)] == [1, 1, 1]  # once
        assert _downloader_covers(server, FOURTH[3]) == []  # no cover GET for a failed body
        assert _videos(ext) == [
            FOURTH_FOLDER / f"{FOURTH_SERIES_NAME} - Episode {n:02d}.mp4" for n in (1, 2)
        ]  # nothing saved for episode 3: no video, no `(short)` file, no `.part`
        state = ext.series_state(FOURTH_SERIES_ID)
        assert state is not None  # the row as for any failure, no file, no DRM-like verdict
        assert state["episodes"]["3"]["status"] == "failed-unavailable"
        assert state["episodes"]["3"]["message"] == served
        assert state["episodes"]["3"].get("download_id") is None

        # the page: shown apart, the English display with the checkbox advice — the row this job
        # took replaces the first paste's (3.0.1: the block keeps every job's rows)
        assert page.locator("#failed-block").is_visible()
        assert done_rows(page, FOURTH_SERIES_ID) == [("3", "failed-unavailable")]
        shown = _failed_row(page, FOURTH_SERIES_ID).first.locator("td.message").text_content()
        assert shown is not None and shown.startswith(
            f"{SHORT_SERVED_PREFIX}the whole file came ({MEDIA_SIZE} bytes, as listed) but it "
            f"plays 2 s of {SHORT_HEADER_LISTED_DURATION_S} s — if the TikTok app plays it whole, "
            "watch it there, then tick “"
        )
        assert shown.endswith(
            "” to look again; if the app breaks at the same point, the episode is defective on "
            "TikTok's side and no retry changes it"
        )
        assert "--recheck" not in shown
        assert _failed_row(page, FOURTH_SERIES_ID).first.locator(".badge").text_content() == (
            "unavailable"
        )

        # the report: the short-served file as the probable cause, the digest of every listed
        # episode
        ext.wait_for(lambda: len(_report_files(ext)) == 2, 20, "the report was not saved")
        (report_path,) = [path for path in _report_files(ext) if path != guessed_path]
        assert _report_name_re(FOURTH_SERIES_NAME).match(report_path.name), report_path.name
        report = json.loads((ext.downloads / report_path).read_text(encoding="utf-8"))
        assert report["dramafetch_report"] == 1
        assert report["job"]["kind"] == "batch" and report["job"]["stopped"] is None
        (reported,) = report["series"]
        assert reported["series_id"] == FOURTH_SERIES_ID and reported["name"] == FOURTH_SERIES_NAME
        assert reported["listed"] == 3
        assert reported["access_counts"] == {"free": 2, "unlocked": 0, "locked": 1}
        # what was on disk is no failure: the reference to compare with, never a row of its own
        reference = reported["reference"]
        assert (reference["number"], reference["status"]) == (1, "skipped-exists")
        assert reference["raw"]["id"] == FOURTH[1]
        (not_downloaded,) = reported["not_downloaded"]
        assert not_downloaded["number"] == 3 and not_downloaded["status"] == "failed-unavailable"
        assert not_downloaded["message"] == served
        assert not_downloaded["access"] == "locked" and not_downloaded["lock_hints"] == [hint]
        cause = (
            f"{SHORT_SERVED_CAUSE_PREFIX}2 s of {SHORT_HEADER_LISTED_DURATION_S} s"
            f"{SHORT_SERVED_CAUSE_SUFFIX}"
        )
        assert not_downloaded["probable_cause"] == cause
        (attempt,) = not_downloaded["attempts"]
        assert attempt["requested"] is True and attempt["http_status"] == 200
        assert attempt["content_length"] == MEDIA_SIZE and attempt["received_bytes"] == MEDIA_SIZE
        assert attempt["outcome"] == hint
        assert "?" not in attempt["url"] and attempt["host"] == "127.0.0.1"
        assert not_downloaded["raw"]["id"] == FOURTH[3]
        assert not_downloaded["raw"]["dramaInfo"]["isLimitedFree"] is True
        digest = reported["episodes_digest"]
        assert [entry["number"] for entry in digest] == [1, 2, 3]
        assert [entry["access"] for entry in digest] == ["free", "free", "locked"]
        assert [entry["lock_hints"] for entry in digest] == [[], [], [hint]]
        assert [entry["duration_s"] for entry in digest] == [3, 3, SHORT_HEADER_LISTED_DURATION_S]
        assert [entry["music_duration_s"] for entry in digest] == [3, 3, 2]
        assert [entry["music_original"] for entry in digest] == [True, True, True]
        # 3.0.1: whether DramaFetch only guessed it was locked, and the sound's id and title
        assert [entry["guessed_lock"] for entry in digest] == [False, False, True]
        assert [entry["music_id"] for entry in digest] == [
            "7699400000000000501",
            "7699400000000000502",
            "7699400000000000503",
        ]
        assert {entry["music_title"] for entry in digest} == {
            f"original sound - {FOURTH_SERIES_NAME}"
        }
        assert [entry["size"] for entry in digest] == [MEDIA_SIZE] * 3
        assert all(isinstance(entry["bitrate"], int) and entry["bitrate"] > 0 for entry in digest)
        assert [entry["is_preview"] for entry in digest] == [True, True, False]
        assert [entry["preview_type"] for entry in digest] == [4, 4, 1]
        assert list(digest[0]) == [
            "number",
            "access",
            "lock_hints",
            "guessed_lock",
            "duration_s",
            "music_id",
            "music_title",
            "music_duration_s",
            "music_original",
            "size",
            "bitrate",
            "is_preview",
            "preview_type",
        ]
        assert "UrlList" not in json.dumps(digest) and "http" not in json.dumps(digest)
        assert report["summary"] == [f"E03 failed-unavailable — {served} — probable cause: {cause}"]


def test_s_a_long_batch_keeps_one_done_entry_per_drama_its_report_whole_and_its_journal_complete(
    tmp_path: Path,
) -> None:
    """A batch of three series, one encrypted episode in the first. As each series is done it gets
    its **Done** entry (DramaFetch 5.0.0: one per drama, its line in its tooltip — the result
    table, its trimming and the batch table are gone): the failure in the first one's, its locked
    episodes muted beside it, until the job's end puts it in **Did not download**. What the run
    kept of a finished series is released then, and the report built at the end is whole all the
    same: the failed episode with its attempt and its list item, the locked ones, a reference row
    and the digest of every listed episode of all three series. Its journal entry has every row.
    The next job's drama replaces its own entry, the newest now: still one entry per drama."""
    drm = frozenset({(SERIES_ID, 2)})
    with (
        FakeTikTok(drm_media=drm) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        page = ext.page
        entry = ext.paste_and_wait("\n".join([MAIN_LINK, SECOND_LINK, THIRD_LINK]))
        main, second, third = entry["series"]
        assert _statuses(main) == ["done", "failed-unavailable", "done", "done", "skipped-locked"]
        assert _statuses(second) == ["done"] * 3
        assert _statuses(third) == ["done", "done", "skipped-locked", "skipped-locked"]
        assert [len(series["rows"]) for series in entry["series"]] == [
            5,
            3,
            4,
        ]  # the journal entry: whole
        assert "rows_omitted" not in main and "pauses_omitted" not in entry
        assert len(_videos(ext)) == 3 + 3 + 2

        # Done: one entry per drama, each with its line; the failure apart, the locked ones muted
        assert done_lines(page) == [
            ("incomplete", f"{SERIES_NAME}: {main['line']}"),
            ("complete", f"{SECOND_SERIES_NAME}: {second['line']}"),
            ("complete", f"{THIRD_SERIES_NAME}: {third['line']}"),
        ]
        assert done_rows(page) == [("2", "failed-unavailable")]
        assert done_rows(page, SERIES_ID, "locked") == [("5", "skipped-locked")]
        assert done_rows(page, THIRD_SERIES_ID, "locked") == [
            ("3", "skipped-locked"),
            ("4", "skipped-locked"),
        ]
        assert _downloaded_line(page, SERIES_ID) == "E01, E03–E04 downloaded"  # noqa: RUF001
        assert page.locator("#failed-heading").text_content() == "Did not download (1)"
        assert page.locator("#report-lines > li:visible").count() == 3  # the last four shown
        assert page.locator("#done-all").is_hidden()

        # the report, built after every series was released
        ext.wait_for(lambda: len(_report_files(ext)) == 1, 20, "the report was not saved")
        (report_path,) = _report_files(ext)
        report = json.loads((ext.downloads / report_path).read_text(encoding="utf-8"))
        first, middle, last = report["series"]
        assert [row["number"] for row in first["not_downloaded"]] == [2, 5]
        encrypted, locked = first["not_downloaded"]
        assert encrypted["status"] == "failed-unavailable" and encrypted["message"] == DRM_MESSAGE
        assert encrypted["attempted"] is True and len(encrypted["attempts"]) == 1
        assert encrypted["raw"]["id"] == MAIN_ITEMS[2]  # its list item, as served
        assert locked["status"] == "skipped-locked" and locked["raw"]["id"] == MAIN_ITEMS[5]
        assert (
            first["reference"]["number"] == 1 and first["reference"]["raw"]["id"] == MAIN_ITEMS[1]
        )
        assert [item["number"] for item in first["episodes_digest"]] == [1, 2, 3, 4, 5]
        # the digest was made from the list items before they were released: the bitrate comes
        # from a list item only (the fixtures carry one on some episodes of each series)
        for reported in report["series"]:
            assert any(isinstance(item["bitrate"], int) for item in reported["episodes_digest"])
        assert middle["not_downloaded"] == [] and middle["reference"]["number"] == 1
        assert len(middle["episodes_digest"]) == 3
        assert [row["number"] for row in last["not_downloaded"]] == [3, 4]
        assert all(
            row["raw"] is not None for row in last["not_downloaded"]
        )  # two locked: both kept
        assert len(last["episodes_digest"]) == 4
        assert len(report["summary"]) == 4

        # the next job: its drama's entry replaced, the newest now — still one entry per drama
        again = ext.paste_and_wait(SECOND_LINK, recheck=True)
        (again_series,) = again["series"]
        assert _statuses(again_series) == ["skipped-exists"] * 3
        assert done_lines(page) == [
            ("incomplete", f"{SERIES_NAME}: {main['line']}"),
            ("complete", f"{THIRD_SERIES_NAME}: {third['line']}"),
            ("complete", f"{SECOND_SERIES_NAME}: {again_series['line']}"),
        ]
        assert _downloaded_line(page, SECOND_SERIES_ID) == "E01–E03 downloaded"  # noqa: RUF001


def test_u2_a_cover_kept_as_a_file_too_lands_beside_its_video(tmp_path: Path) -> None:
    """The **Cover** setting `Embedded, and a separate image` (`both`): the second drama pasted —
    each of its three episodes saved with its cover embedded AND beside it as an image of the same
    name (`.jpg` / `.jpeg`), the fake CDN's cover byte for byte in both places, the rows saying
    ` + cover embedded + file`; nothing else saved, one cover request per episode for both."""
    folder = Path("DramaFetch") / f"{SECOND_SERIES_NAME} [{SECOND_SERIES_ID}]"
    videos = [folder / f"{SECOND_SERIES_NAME} - Episode {n:02d}.mp4" for n in (1, 2, 3)]
    with FakeTikTok() as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        page = ext.page
        page.click("#settings-card > summary")
        page.select_option("#setting-thumbnail", "both")
        page.click("#settings-save")
        ext.wait_for(
            lambda: (
                (ext.storage("settings").get("settings") or {}).get("thumbnail") == "both"
                and page.locator("#settings-status").text_content() == "Settings saved."
            ),
            10,
            "the Cover setting was not saved",
        )
        page.click("#settings-card > summary")
        first = ext.paste_and_wait(SECOND_LINK)
        (series,) = first["series"]
        assert _statuses(series) == ["done"] * 3
        assert all(row["message"].endswith(" + cover embedded + file") for row in series["rows"])
        files = ext.saved_files()
        images = sorted(set(files) - set(videos))
        assert sorted(set(files) & set(videos)) == videos
        assert [(path.parent, path.stem) for path in images] == [
            (folder, video.stem) for video in videos
        ]
        assert all(path.suffix in (".jpg", ".jpeg") for path in images)
        for item, video, image in zip(SECOND_ITEMS, videos, images, strict=True):
            assert (ext.downloads / image).read_bytes() == cover_bytes(item)
            tags = MP4(ext.downloads / video).tags
            assert tags is not None
            assert bytes(tags["covr"][0]) == cover_bytes(item)
    assert len(_downloader_covers(server)) == 3  # one cover request per episode, both kept


def test_w_dramas_pasted_while_one_downloads_wait_their_turn_and_all_download(
    tmp_path: Path,
) -> None:
    """Mass downloads (the owner's words of 2026-11-27: let a pasted link or ID download at once,
    and let downloads pile up in the queue): a drama pasted while another downloads is queued
    behind it — the box emptied, the status line saying so — and the **Waiting** card shows it by
    its whole id while it waits (nothing names it yet, and no request is made for a name); the
    same drama pasted again while it waits, and the one downloading pasted again, are named and
    never queued twice. Each downloads in its turn: the second starts only once the first is done,
    after the rest between jobs, and both download whole, every file on disk under its name; then
    nothing waits."""
    settings = {"delayMinS": 1.5, "delayMaxS": 1.5, "restMinS": 0.5, "restMaxS": 3}
    second_folder = Path("DramaFetch") / f"{SECOND_SERIES_NAME} [{SECOND_SERIES_ID}]"
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        page = ext.page
        status = page.locator("#input-status")
        waiting = page.locator("#queue-list li")
        jobs = ext.finished_jobs()
        ext.paste(MAIN_LINK)
        ext.wait_for(lambda: bool(_media_of(server, MAIN_ITEMS[1])), 30, "the first did not start")
        assert page.locator("#queue-card").is_hidden()  # the drama pasted downloads: none waits
        ext.paste(SECOND_LINK)  # while the first downloads
        ext.wait_for(lambda: waiting.count() == 1, 10, "the second drama is not waiting")
        assert page.input_value("#links") == ""  # the paste taken
        assert status.text_content() == (
            f"Series {SECOND_SERIES_ID} queued: it downloads whole, with the usual pauses."
        )
        assert page.locator("#queue-card").is_visible()
        row = waiting.first
        assert (row.get_attribute("data-kind"), row.get_attribute("data-series-id")) == (
            "download",
            SECOND_SERIES_ID,
        )
        # compact (5.0.0): the whole id, then the note on a line of its own
        assert row.inner_text() == f"{SECOND_SERIES_ID}\nname shown once its list is read"
        # pasted again — the drama waiting, then the one downloading —: named, never queued twice
        for link, series_id in ((SECOND_LINK, SECOND_SERIES_ID), (MAIN_LINK, SERIES_ID)):
            refused = f"Already being downloaded, or waiting to be — not queued twice: {series_id}."
            ext.paste(link)
            ext.wait_for(
                lambda refused=refused: status.text_content() == refused,
                10,
                "the paste was not refused as being downloaded already",
            )
            assert waiting.count() == 1 and page.input_value("#links") == ""
        assert not ext.idle() and not server.series_requests(SECOND_SERIES_ID)  # still waiting

        ext.wait_for(
            lambda: ext.finished_jobs() == jobs + 2 and ext.idle(),
            120,
            "the two downloads did not end",
        )
        assert page.locator("#queue-card").is_hidden()  # nothing waits any more
        journal = ext.journal()
        assert [(entry["kind"], entry["label"]) for entry in journal] == [
            ("batch", f"Series {SECOND_SERIES_ID}"),
            ("batch", f"Series {SERIES_ID}"),
        ]
        second, first = journal
        assert all(entry["error"] is None and entry["stopped"] is None for entry in journal)
        assert first["series"][0]["line"] == "complete: 4 of 5 (4 downloaded) — 1 locked (5)"
        assert second["series"][0]["line"] == "complete: 3 of 3 (3 downloaded)"
        assert second["started_at"] >= first["finished_at"]  # in its turn, after the first
        assert len(_job_rests(second)) == 1  # the rest between jobs before its listing
        assert ext.saved_files() == sorted(
            [MAIN_FOLDER / f"{SERIES_NAME} - Episode {n:02d}.mp4" for n in range(1, 5)]
            + [second_folder / f"{SECOND_SERIES_NAME} - Episode {n:02d}.mp4" for n in (1, 2, 3)]
        )
    # one after the other: every request of the first drama before any of the second
    first_span = [server.requests.index(r) for r in server.series_requests(SERIES_ID)]
    second_span = [server.requests.index(r) for r in server.series_requests(SECOND_SERIES_ID)]
    assert max(first_span) < min(second_span)
    assert len(server.media_requests) == 4 + 3  # each episode once
