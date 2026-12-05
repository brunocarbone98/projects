"""The DramaFetch tab's UI, end to end (`pytest -m integration`; skipped without a browser).

A real headless Chromium loads the extension's TEST copy (`extension_harness.ExtensionHarness`)
against the fake TikTok server:

- the DramaFetch tab is never discardable while a job runs or waits, and is again once nothing
  does (after the queue, after a Stop) — `chrome.tabs` of the app page itself —, and meanwhile a
  paste over a refused paste's wrong line keeps the rest of the box, which Enter later downloads
  (1.7.0); every request of the app page's own — the videos and covers of those jobs — goes out
  one at a time (its Resource Timing: no two of them overlap); a second, read-only DramaFetch tab
  never queues the popup's request, and stays discardable;
- the popup offers **Download this series** on a TikTok drama page only — on any other page (no
  profile, no library kept) **Open DramaFetch** and its hint alone —, and with no DramaFetch tab
  open its **Download this series** on a TikTok series tab opens the DramaFetch tab, which
  downloads that series (DramaFetch 1.7.0: the batch job a paste of it queues — one listing, right
  before its downloads; no button pressed there) — read through `chrome.extension.getViews`, since
  Playwright never sees a tab the extension opens;
- a series handed to the worker (the popup's **Download this series**): the engine's tab takes it
  — the box left as it is — downloads it and answers, and no other tab opens; with no page taking
  it (a read-only tab left alone once the engine's tab is closed; a tab whose page is not running
  — restored but not loaded yet, discarded — is the same), the open tab reloads with the series in
  its address, takes the engine and downloads it (here the complete skip: no request);
- the user's TikTok favorites (the profile's **Favorites** → **Drama**): the worker keeps the
  page's own FIRST `drama_list` request — the page's later pages, loaded as the user asks for more,
  never replace it — (the popup then offers **Open my library**, and before it a hint), the List
  favorites job reads every page from inside that tab — the first page that request replayed byte
  for byte, the later ones the same request with only its `cursor`'s value changed, paced, one at a
  time — into the DramaFetch tab's library (hidden until then: one row per drama, each with its
  **Download**), whose search and **Select all shown** tick the dramas shown, with nothing
  downloaded and nothing asked of TikTok — no cover either: DramaFetch 5.0.0's page shows none —
  (DramaFetch 2.0.0 took the right-click items and their favorites card reader away: no menu, no
  content script);
- the Waiting card (2.0.0, the owner's request of 2026-11-22): two pastes — the second drama
  waits under its name (the library's) and its WHOLE id, which one click selects to copy —, a third
  that nothing names under its id and `name shown once its list is read`, no request made for a
  name; each drama leaves the card as its own list is read (h); with no library, in a reopened
  tab, the second drama's name is the one an earlier run stored in its records (h2);
- the countdown in minutes and seconds (2.0.0): a pause of 65 s between two episodes reads
  `Pausing 1 min 05 s before the next episode — 1 min 05 s left`, counts down every second and,
  below a minute, reads in seconds, under **Downloading now**'s drama, bar and `Last saved: E01`
  (5.0.0); the job keeps the engine's English text, and its Stop gives the drama its **Done**
  entry (i);
- the two columns (5.0.0, the owner's decision of 2026-11-30, the approved sketch A's split): the
  downloads beside the library in a wide window — the library at least twice as wide at 1360 px,
  with its column heads at every width it sits beside them —, below it in a narrow one, never a
  sideways scroll, an unfolded **Done** entry's rows inside their card — a row's message under its
  episode in a narrow card (j);
- the compact page on a laptop (5.0.0, the owner's request of 2026-11-30: “Para que sea más
  compacto”): at 1366 x 657 — a 1366 x 768 laptop's viewport — a 45-drama library with nothing
  ticked shows at least 7 rows fully above the fold, the selection bar quiet above them (its own
  light tint, Clear selection a plain button's: the colours the browser computes), and while a job
  pauses the whole of **Downloading now**'s pause line is above it too (k);
- nothing in the library moves under the pointer (5.0.0): at 1366 x 657, 1100 x 800 and 390 px,
  the page at its top, every row of the page stays where it is, within 1 px, across a first tick,
  its untick, Clear selection, a long title's **Download** and **Download selected dramas** — the
  selection bar always there (quiet with no tick), the status line's empty line kept, a row's
  status in a cell of its own (l);
- the library's head (5.0.0, the approved sketch A): at 1360 and 1100 px, in English and in
  Spanish, **Update from TikTok** ends the heading's line at the card's inner right edge and the
  head takes at most two lines (m);
- the focus handed over after a keyboard press only (5.0.0): two ticks, a mouse click on **Clear
  selection** — Chrome focuses the button, without `:focus-visible` —, and Space ticks nothing: the
  page scrolls, as anywhere; Enter on it still hands its focus to **Select all shown**, and so does
  a click on it once Tab reached it, its ring shown (n);
- the pager under the pointer (5.0.0): at 1366 x 657, 1100 x 800 and 390 x 844, the pager in the
  middle of the viewport, Next, Next, Previous, Previous leave the button pressed where it was,
  within 1 px and never moved sideways — a page too short to scroll that far shows from its top,
  every row in view —, and so do five Next and two Previous over 946 dramas at 320 px in English
  and 360 px in Spanish, the page line keeping one width; Enter on Next to the last page hands the
  focus to Previous, in view (o);
- a row's status never adds a line to it (5.0.0: a cell of its own, in the figures' place): at
  1100 x 800, while a job runs, **Download selected dramas** over two two-line titles queues both —
  their episodes still shown, their length hidden under the status — and every row of the page
  stays where it is, within 1 px; with no click, the two dramas of a batch each Queued, then
  Downloading (the count in the badge, both figures hidden), then done, at 1100 x 800 and at 390
  px: every row where it was at every redraw of the list (p);
- a phone's rows (5.0.0): at 360, 390, 414, 437 and 442 px, in English and in Spanish, a drama of
  10 hours or more among them, idle and while a job holds dramas of the page (one Downloading,
  three Queued), every row's buttons sit beside its figures or every row's on a line of their own,
  never some of each, and every row keeps its height (q);
- the Spanish page's own rules (5.0.0): the selection count as wide with `0 seleccionados · 0
  episodios` as with a two-digit selection of four-digit episodes; at 316 px the header's badge at
  the header's right edge; at 650 px the section links on a line of their own under the name (r);
- the connection line's age (5.0.0): at every 16 px from 320 to 1920 px, in English and in
  Spanish, every age it says (`just now` to `999 d ago`) leaves the list where it was, its ` · `
  right after it — no blank in the sentence, no line starting with the dot, the age never cut in
  two —, and a line beside the heading keeps its text against its dot and the button (s);
- with Chrome's UI in Spanish (`LANGUAGE=es`: how Chrome on Linux picks its UI language), every
  outcome the fake offers reads in Spanish on screen — no English template word outside the data
  (series and file names, hosts, the payload's `key=value` hints) — while the journal of finished
  jobs keeps the engine's English, byte for byte the Python tool's.

No cookie value is set, printed or asserted on here.
"""

from __future__ import annotations

import itertools
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dramafetch.models import DRM_MESSAGE, DRM_REMEMBERED_MESSAGE

from .extension_harness import CHROMIUM, LIBRARY_PAGE_SIZE, ExtensionHarness, library_page_line
from .fake_tiktok import (
    DRAMA_LIST_PATH,
    DRAMA_LIST_QUERY,
    FAVORITES,
    FAVORITES_CURSORS,
    FIFTH_SERIES_ID,
    FOURTH_SERIES_ID,
    LIGHTHOUSE_ID,
    PROFILE_PATH,
    SECOND_SERIES_ID,
    SECOND_SERIES_NAME,
    SERIES_ID,
    SERIES_NAME,
    SNOWFALL_IDS,
    THIRD_SERIES_ID,
    THIRD_SERIES_NAME,
    FakeTikTok,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not CHROMIUM.is_file(), reason=f"no Chromium at {CHROMIUM} (set DRAMAFETCH_CHROMIUM)"
    ),
]

MAIN_LINK = f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1"
SECOND_LINK = f"https://www.tiktok.com/shortdrama/episode/{SECOND_SERIES_ID}/2"
THIRD_LINK = THIRD_SERIES_ID
MAIN_ITEMS = {n: f"769940000000000000{n}" for n in range(1, 6)}
#: The "did not download" report's file name (`Informe guardado: <Series> - did not download
#: 2026-11-06 1930.json`), ` (1)` and up when a minute saw several.
_REPORT_FILE_RE = re.compile(
    r"[^\n:]+ - did not download \d{4}-\d{2}-\d{2} \d{4}(?: \(\d+\))?\.json"
)
#: The English template words no Spanish text may keep outside its data.
ENGLISH_WORDS = (
    "downloaded",
    "locked",
    "episode",
    "complete",
    "pausing",
    "resting",
    "skipped",
    "failed",
    "stopped",
    "not started",
    "cooldown",
    "already",
    "unlocked",
    "looks again",
    "tries again",
    "--",
)
#: What the worker kept of a TikTok tab's favorites list (`chrome.storage.session`), or null.
TEMPLATE_JS = "async (key) => (await chrome.storage.session.get(key))[key] ?? null"
#: The tabs whose address starts with a prefix, as `chrome.tabs` sees them (an extension page asks).
TAB_IDS_JS = (
    "async (prefix) => (await chrome.tabs.query({}))"
    ".filter((tab) => (tab.url || tab.pendingUrl || '').startsWith(prefix)).map((tab) => tab.id)"
)
#: The favorites list's requests a page made, from its own Resource Timing: the page's own and the
#: ones the extension replayed from inside it (`chrome.scripting`, the page's own `fetch`).
DRAMA_LIST_TIMING_JS = """() => performance.getEntriesByType('resource')
  .filter((entry) => new URL(entry.name).pathname.endsWith('/drama_list/'))
  .map((entry) => ({query: new URL(entry.name).search, start: entry.startTime,
                    end: entry.responseEnd}))
  .sort((a, b) => a.start - b.start)"""
#: In the popup page: what it shows once its own start-up has read the active tab and the library
#: kept — it reads the test settings, then the active tab, then the library; the same three calls
#: made here after its own are answered after them, in order — as `{series, download, favorites,
#: favorites_hint, library, open}` (each element's `hidden`) and the text of its general hint (the
#: one `.hint` without an id: the favorites hint is another).
POPUP_SHOWN_JS = """async () => {
  await chrome.storage.local.get("testSettings");
  await chrome.tabs.query({ active: true, currentWindow: true });
  await chrome.storage.local.get("favoritesLibrary");
  const hidden = (id) => document.getElementById(id).hidden;
  return {
    series: hidden("popup-series"),
    download: hidden("popup-download"),
    favorites: hidden("popup-favorites"),
    favorites_hint: hidden("popup-favorites-hint"),
    library: hidden("popup-library"),
    open: hidden("popup-open"),
    hint: document.querySelector(".popup p.hint:not([id])").textContent,
  };
}"""

STATUSES = {
    "done",
    "skipped-exists",
    "skipped-locked",
    "failed-login-required",
    "failed-unavailable",
    "failed-rate-limited",
    "failed-blocked",
    "failed",
}


# ------------------------------------------------------------------------------- helpers


def _own_fetches(ext: ExtensionHarness, base_url: str) -> list[dict[str, Any]]:
    """The app page's own requests to the fake server (its videos and their covers: the discovery
    fetches from inside the TikTok tab, not from here), from its Resource Timing."""
    entries: list[dict[str, Any]] = ext.page.evaluate(
        """(base) => performance.getEntriesByType('resource')
          .filter((entry) => entry.name.startsWith(base))
          .map((entry) => ({name: new URL(entry.name).pathname, start: entry.startTime,
                            end: entry.responseEnd}))
          .sort((a, b) => a.start - b.start)""",
        base_url,
    )
    return entries


def _assert_one_at_a_time(entries: list[dict[str, Any]]) -> None:
    for earlier, later in itertools.pairwise(entries):
        assert later["start"] >= earlier["end"], f"{later['name']} overlapped {earlier['name']}"


def _auto_discardable(ext: ExtensionHarness) -> bool:
    """`autoDiscardable` of the DramaFetch tab, as `chrome.tabs` tells the app page itself."""
    return _discardable(ext.page)


def _discardable(page: Page) -> bool:
    """`autoDiscardable` of the tab of `page`, an extension page, as `chrome.tabs` tells it."""
    value = page.evaluate("async () => (await chrome.tabs.getCurrent()).autoDiscardable")
    assert isinstance(value, bool)
    return value


def _without_data(text: str) -> str:
    """`text` without its data: the series' names, file names, hosts, the payload's hints."""
    out = _REPORT_FILE_RE.sub(" ", text)  # first: the report's file name starts with a series' name
    for name in (SERIES_NAME, SECOND_SERIES_NAME, THIRD_SERIES_NAME):
        out = out.replace(name, " ")
    out = re.sub(r" - Episode \d+(?: \(\d+\))?\.mp4", " ", out)  # the default file names
    out = re.sub(r"\b\w+=\w+\b", " ", out)  # isLocked=True, unlockPrice=30, …
    return out.replace("127.0.0.1", " ")


def _assert_spanish(texts: list[str]) -> None:
    for text in texts:
        bare = _without_data(text).lower()
        left = [word for word in ENGLISH_WORDS if word in bare]
        assert not left, f"English {left} in {text!r}"


def _texts(ext: ExtensionHarness, selector: str) -> list[str]:
    """The visible text of every element `selector` matches."""
    return [text for text in ext.page.locator(selector).all_inner_texts() if text.strip()]


def _contents(ext: ExtensionHarness, selector: str) -> list[str]:
    """The text of every element `selector` matches, drawn or not: a **Done** entry's rows are
    drawn only while it is unfolded (DramaFetch 5.0.0)."""
    return [text for text in ext.page.locator(selector).all_text_contents() if text.strip()]


def _attributes(ext: ExtensionHarness, selector: str, name: str) -> list[str]:
    """The attribute `name` of every element `selector` matches — a tooltip (`title`), shown on
    hover; a label for screen readers (`aria-label`) —: text too."""
    values: list[str] = ext.page.evaluate(
        "([selector, name]) => [...document.querySelectorAll(selector)]"
        ".map((element) => element.getAttribute(name) ?? '').filter((value) => value.trim())",
        [selector, name],
    )
    return values


def _run(ext: ExtensionHarness, links: str, *, watch_pauses: bool = False) -> list[str]:
    """Paste `links` (a real paste: the download starts with no button), wait for the job; the
    pause texts seen meanwhile."""
    page = ext.page
    before = ext.finished_jobs()
    ext.paste(links)
    pauses: list[str] = []
    deadline = time.monotonic() + 90
    while not (ext.finished_jobs() > before and ext.idle()):
        assert time.monotonic() < deadline, "the job did not finish"
        if watch_pauses:
            pause = page.locator("#progress-pause")
            if pause.is_visible():
                text = pause.text_content() or ""
                if text and text not in pauses:
                    pauses.append(text)
        time.sleep(0.05)
    return pauses


def _engine_texts(ext: ExtensionHarness) -> list[str]:
    """Every engine text the page shows now: each drama's **Done** entry (DramaFetch 5.0.0, in
    place of the result rows, the report lines and the batch table) — its summary (the line's
    details), its tooltip (the drama's report line), its ✓ or ⚠ as screen readers name it,
    unfolded its rows of the episodes it did not download and of its locked ones, its list's
    warnings and the episodes it has —, **Show all**, the **Did not download** box (its heading,
    the retry and report buttons and the report's line), the status line, the cooldown banner."""
    texts = _contents(ext, "#report-lines .done-note")
    texts += _attributes(ext, "#report-lines > li", "title")
    texts += _attributes(ext, "#report-lines .done-icon", "aria-label")
    texts += _contents(ext, "#report-lines tr[data-number] .badge")
    texts += _contents(ext, "#report-lines tr[data-number] td.message")
    texts += _contents(ext, "#report-lines tr.series-warning")
    texts += _contents(ext, "#report-lines .done-summary")
    if ext.page.locator("#done-all").is_visible():
        texts += _texts(ext, "#done-all")
    if ext.page.locator("#failed-block").is_visible():
        texts += _texts(ext, "#failed-heading") + _texts(ext, "#retry-button")
        texts += _texts(ext, "#report-button")
        if ext.page.locator("#failed-report").is_visible():
            texts += _texts(ext, "#failed-report")
    texts += _texts(ext, "#input-status")
    if ext.page.locator("#cooldown-banner").is_visible():
        texts += _texts(ext, "#cooldown-banner")
    return texts


def _badges(ext: ExtensionHarness, series_id: str) -> dict[int, tuple[str, str, str]]:
    """The rows of a drama's **Done** entry by episode number (DramaFetch 5.0.0; the result table's
    and the failed block's until then) — the episodes it did not download, its locked ones —:
    `(label, the code in its title, message)`."""
    rows: list[list[str]] = ext.page.evaluate(
        """(seriesId) => [...document.querySelectorAll(
          `#report-lines li[data-series-id="${seriesId}"] tr[data-number]`)].map((r) => [
          r.dataset.number, r.querySelector('.badge').textContent,
          r.querySelector('.badge').title, r.querySelector('td.message').textContent])""",
        series_id,
    )
    return {int(n): (label, code, message) for n, label, code, message in rows}


# ------------------------------------------------------------------------------ scenarios


def test_the_app_tab_is_never_discarded_while_a_job_runs_or_waits(tmp_path: Path) -> None:
    """`autoDiscardable` is false from the moment a job is queued until the queue is empty and
    nothing runs — a second job waiting included — and true again after it, also after a Stop.
    Meanwhile a paste into a box that holds text loses none of it (1.7.0): a refused paste lands,
    the right link pasted over its wrong line — Chrome's own selection — is taken (here a series
    already waiting: nothing queued twice), that line gone, the rest kept and said; Enter later
    downloads what the box kept — Ctrl+Z gives it back, Ctrl+Shift+Z empties it again —, and
    Enter in the emptied box changes nothing. Every request the app page made itself through
    those jobs — their videos and covers — went out one at a time (its Resource Timing)."""
    settings = {"delayMinS": 1, "delayMaxS": 1}  # a pause between episodes to look during
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        page = ext.page
        status = page.locator("#input-status")
        assert _auto_discardable(ext) is True  # idle: Chrome's default
        jobs = ext.finished_jobs()
        ext.paste(MAIN_LINK)
        ext.paste(SECOND_LINK)  # queued behind the first
        ext.wait_for(lambda: page.locator("#queue-card").is_visible(), 10, "nothing queued")
        assert _auto_discardable(ext) is False  # one runs, one waits

        refused = f"{THIRD_LINK}\nhttps://www.tiktok.com/@invented_viewer/video/7699400000000000001"
        ext.paste(refused)  # a single video on line 2: nothing queued, the paste lands
        ext.wait_for(lambda: page.input_value("#links") == refused, 10, "the paste did not land")
        assert (status.text_content() or "").startswith("line 2: ")
        page.evaluate(
            """() => {
              const box = document.getElementById("links");
              box.focus();
              box.setSelectionRange(box.value.indexOf("\\n") + 1, box.value.length);
            }"""
        )
        ext.paste(SECOND_LINK)  # pasted over line 2: taken — that series waits already
        ext.wait_for(lambda: page.input_value("#links") == f"{THIRD_LINK}\n", 10, "box not kept")
        assert status.text_content() == (
            "Already being downloaded, or waiting to be — not queued twice: "
            f"{SECOND_SERIES_ID}. · What the box held before stays there: press Enter to "
            "download it."
        )

        ext.wait_for(lambda: ext.finished_jobs() == jobs + 1, 60, "the first job did not end")
        assert _auto_discardable(ext) is False  # the second runs now
        ext.wait_for(lambda: ext.finished_jobs() == jobs + 2 and ext.idle(), 60, "no end")
        ext.wait_for(lambda: _auto_discardable(ext) is True, 5, "still not discardable")

        assert page.input_value("#links") == f"{THIRD_LINK}\n"  # still there
        page.focus("#links")
        page.keyboard.press("Enter")  # what the box kept: the third series
        ext.wait_for(lambda: page.input_value("#links") == "", 10, "Enter did not take the box")
        queued = f"Series {THIRD_SERIES_ID} queued: it downloads whole, with the usual pauses."
        assert status.text_content() == queued
        page.keyboard.press("Enter")  # an empty box: nothing — no new line, the line unchanged
        assert page.input_value("#links") == "" and status.text_content() == queued
        # Enter emptied the box with an edit of Chrome's own: Ctrl+Z gives the text back, exactly
        # (nothing queued by it), and Ctrl+Shift+Z empties it again
        page.keyboard.press("ControlOrMeta+Z")
        ext.wait_for(
            lambda: page.input_value("#links") == f"{THIRD_LINK}\n", 10, "Ctrl+Z did not undo"
        )
        page.keyboard.press("ControlOrMeta+Shift+Z")
        ext.wait_for(lambda: page.input_value("#links") == "", 10, "Ctrl+Shift+Z did not redo")
        ext.wait_for(lambda: page.locator("#progress-pause").is_visible(), 30, "no pause")
        assert _auto_discardable(ext) is False
        page.click("#stop-button")
        ext.wait_for(lambda: ext.finished_jobs() == jobs + 3 and ext.idle(), 30, "not stopped")
        assert ext.journal()[0]["stopped"] == "stopped by you"  # stored in English
        ext.wait_for(lambda: _auto_discardable(ext) is True, 5, "not discardable after a Stop")
        assert server.media_requests  # the jobs really ran
        # the app page's own requests, the three jobs' videos and covers: never two at once
        own = _own_fetches(ext, server.base_url)
        assert len([entry for entry in own if entry["name"].startswith("/cdn/")]) >= 4 + 3
        assert len([entry for entry in own if entry["name"].startswith("/cover/")]) >= 4 + 3
        _assert_one_at_a_time(own)


def test_a_read_only_dramafetch_tab_queues_nothing_and_stays_discardable(tmp_path: Path) -> None:
    """A second DramaFetch tab is read-only — the first one holds the engine. The popup's
    **Download this series** reaches every DramaFetch tab: the engine's downloads the series, the
    read-only one queues nothing, and neither stays undiscardable once the download is over."""
    with FakeTikTok() as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        second = ext.context.new_page()
        second.goto(ext.app_url)
        ext.wait_for(lambda: second.locator("#duplicate-banner").is_visible(), 10, "no banner")
        assert _discardable(second) is True
        popup = ext.context.new_page()
        popup.goto(f"chrome-extension://{ext.extension_id}/src/app/popup.html")
        jobs = ext.finished_jobs()
        popup.evaluate(
            "(id) => chrome.runtime.sendMessage({type: 'dramafetch:open', load: id})", SERIES_ID
        )
        ext.wait_for(lambda: ext.finished_jobs() > jobs and ext.idle(), 60, "nothing downloaded")
        entry = ext.journal()[0]  # the engine downloaded it
        assert (entry["kind"], entry["label"]) == ("batch", f"Series {SERIES_ID}")
        assert entry["series"][0]["line"] == "complete: 4 of 5 (4 downloaded) — 1 locked (5)"
        assert second.locator("#queue-list li").count() == 0
        assert second.locator("#queue-card").is_hidden()
        assert second.locator("#app-status").get_attribute("data-finished") == "0"
        assert _discardable(second) is True
        ext.wait_for(lambda: _auto_discardable(ext) is True, 5, "the engine's tab stayed pinned")


def test_the_popup_opens_the_dramafetch_tab_with_the_series_downloading_when_none_is_open(
    tmp_path: Path,
) -> None:
    """On a TikTok page that is no drama's (nor a profile, no library kept), the popup shows **Open
    DramaFetch** and its hint alone — no series, no **Download this series**, no **Open my
    library**, no favorites hint. No DramaFetch tab open — a first click: on a TikTok series tab,
    the popup's **Download this series** opens the DramaFetch tab (`app.html?load=<series id>`),
    which takes the engine and downloads that series — the batch job a paste of it queues, no
    button pressed there: ONE listing, in a tab of its own that it closes again, right before the
    downloads."""
    with FakeTikTok() as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        pages = f"chrome-extension://{ext.extension_id}/src/app"
        series_tab = f"{server.base_url}/shortdrama/episode/{SERIES_ID}/3"
        other_tab = f"{server.base_url}/login"  # a TikTok page that is no drama's
        tiktok = ext.context.new_page()
        tiktok.goto(other_tab)
        popup = ext.context.new_page()
        popup.goto(f"{pages}/popup.html")
        ext.page.close()  # the harness's DramaFetch tab (the test settings are stored already)

        def active_tabs() -> list[str]:
            urls: list[str] = popup.evaluate(
                "async () => (await chrome.tabs.query({active: true, currentWindow: true}))"
                ".map((tab) => tab.url || '')"
            )
            return urls

        tiktok.bring_to_front()  # the popup reads the active tab of its window
        ext.wait_for(lambda: active_tabs() == [other_tab], 10, "the TikTok tab is not active")
        popup.reload()
        assert popup.evaluate(POPUP_SHOWN_JS) == {
            "series": True,
            "download": True,
            "favorites": True,
            "favorites_hint": True,
            "library": True,
            "open": False,
            "hint": (
                "Open a TikTok, DramaBox or NetShort drama to download its whole series, or paste "
                "links in the DramaFetch tab."
            ),
        }
        tiktok.goto(series_tab)
        # the user's own tab has listed its episodes: its requests are over before the count
        ext.wait_for(lambda: tiktok.locator("#detail a.ep").count() > 0, 20, "no TikTok page")
        tiktok.bring_to_front()  # the popup reads the active tab of its window: the series tab
        ext.wait_for(lambda: active_tabs() == [series_tab], 10, "the series tab is not active")
        popup.reload()
        download = popup.locator("#popup-download")
        ext.wait_for(download.is_visible, 10, "no Download this series on a series tab")
        assert popup.locator("#popup-series").text_content() == f"Series {SERIES_ID}"
        listed = len(server.series_page_requests)
        lists = len(server.item_list_requests)
        media = len(server.media_requests)
        download.click()

        # Playwright never sees the tabs the extension opens: an extension page reads that one
        watcher = ext.context.new_page()
        watcher.goto(f"{pages}/popup.html")

        def app_tabs() -> list[dict[str, Any]]:
            views: list[dict[str, Any]] = watcher.evaluate(
                """() => chrome.extension.getViews({type: 'tab'})
                  .filter((view) => view.location.pathname.endsWith('/app.html'))
                  .map((view) => {
                    const doc = view.document;
                    const status = doc.querySelector('#app-status');
                    return {
                      search: view.location.search,
                      state: status.dataset.state,
                      finished: Number(status.dataset.finished || 0),
                      engine: doc.querySelector('#duplicate-banner').hidden,
                      links: doc.querySelector('#links').value,
                    };
                  })"""
            )
            return views

        ext.wait_for(
            lambda: [(tab["state"], tab["finished"]) for tab in app_tabs()] == [("idle", 1)],
            90,
            "the DramaFetch tab did not download the series",
        )
        (app,) = app_tabs()
        assert popup.is_closed()  # the popup closed itself once the tab was asked for
        assert app["engine"] is True  # it holds the engine: no "already open" banner
        assert app["links"] == ""  # the box left as it was: the hand-over is no paste of its own
        assert app["search"] == ""  # `?load=` consumed: reloading the tab downloads nothing again
        # that tab's journal of finished jobs (test mode: in its memory), read through getViews
        journals: list[list[dict[str, Any]]] = watcher.evaluate(
            """() => chrome.extension.getViews({type: 'tab'})
              .filter((view) => view.location.pathname.endsWith('/app.html'))
              .map((view) => view.dramafetchJournal ?? [])"""
        )
        (journal,) = journals
        assert [(entry["kind"], entry["label"]) for entry in journal] == [
            ("batch", f"Series {SERIES_ID}")
        ]
        (series,) = journal[0]["series"]
        assert (series["series_id"], series["name"], series["error"]) == (
            SERIES_ID,
            SERIES_NAME,
            None,
        )
        assert series["line"] == "complete: 4 of 5 (4 downloaded) — 1 locked (5)"
        # ONE listing — the series page in a tab of its own, its first list page repeated, the
        # second page —, then the four episodes the session may play
        assert len(server.series_page_requests) == listed + 1
        assert len(server.item_list_requests) == lists + 3
        assert len(server.media_requests) == media + 4
        assert len([path for path in ext.saved_files() if path.suffix == ".mp4"]) == 4
        tabs: list[str] = watcher.evaluate(
            "async () => (await chrome.tabs.query({}))"
            ".map((tab) => tab.url || tab.pendingUrl || '')"
        )
        assert [url for url in tabs if url.endswith("/app.html")] == [f"{pages}/app.html"]
        # the listing's own TikTok tab is closed again: only the user's tab is left
        assert [url for url in tabs if url.startswith(server.base_url)] == [series_tab]


def test_a_series_handed_over_reaches_the_engines_tab_or_reloads_a_tab_nobody_runs(
    tmp_path: Path,
) -> None:
    """What the popup's **Download this series** sends (`dramafetch:open`): the worker hands the
    series to the engine's tab, which takes it — the box left as it is, what was typed there
    stays — downloads it (the batch job a paste of it queues) and answers; no other tab opens.
    With no page taking it — here a read-only tab left alone once the engine's tab is closed (a tab
    whose page is not running, restored by Chrome after a restart but not loaded yet or discarded,
    takes nothing either) — the open tab reloads with the series in its address
    (`app.html?load=`), takes the engine and downloads it: the series on disk by then, the complete
    skip — no request."""
    with FakeTikTok() as server, ExtensionHarness(tmp_path, server.base_url) as ext:
        sender = ext.context.new_page()  # an extension page sends what the popup sends
        sender.goto(f"chrome-extension://{ext.extension_id}/src/app/popup.html")
        open_js = "(load) => chrome.runtime.sendMessage({type: 'dramafetch:open', load})"
        app_tabs_js = (
            "async (url) => (await chrome.tabs.query({}))"
            ".filter((tab) => (tab.url || tab.pendingUrl || '').startsWith(url)).length"
        )
        typed = "https://www.tiktok.com/shortdrama/episode/7699393770256782300/1"
        ext.page.fill("#links", typed)
        jobs = ext.finished_jobs()
        assert sender.evaluate(open_js, SERIES_ID) == {"ok": True}
        ext.wait_for(lambda: ext.finished_jobs() > jobs and ext.idle(), 90, "nothing downloaded")
        assert ext.page.input_value("#links") == typed  # the box as the user left it
        entry = ext.journal()[0]
        assert (entry["kind"], entry["label"]) == ("batch", f"Series {SERIES_ID}")
        assert entry["series"][0]["line"] == "complete: 4 of 5 (4 downloaded) — 1 locked (5)"
        assert sender.evaluate(app_tabs_js, ext.app_url) == 1
        requests = len(server.requests)

        second = ext.context.new_page()
        second.goto(ext.app_url)
        ext.wait_for(lambda: second.locator("#duplicate-banner").is_visible(), 10, "no banner")
        ext.page.close()  # the engine's tab is gone: the read-only one, left alone, takes nothing
        assert sender.evaluate(open_js, SERIES_ID) == {"ok": True}

        def listed_there() -> bool:
            status = second.locator("#app-status")
            return (
                second.locator("#duplicate-banner").is_hidden()
                and status.get_attribute("data-state") == "idle"
                and status.get_attribute("data-finished") == "1"
            )

        ext.wait_for(listed_there, 60, "the read-only tab did not reload with the series")
        assert second.input_value("#links") == ""
        (again,) = ext.journal(second)  # the reloaded tab's journal: its own job alone
        assert (again["kind"], again["label"]) == ("batch", f"Series {SERIES_ID}")
        assert again["series"][0]["status"] == "skipped (complete)"
        assert sender.evaluate(app_tabs_js, ext.app_url) == 1
        assert len(server.requests) == requests  # on disk already: not one request
        assert len(server.media_requests) == 4


def test_the_favorites_list_is_observed_listed_paced_and_ticked(tmp_path: Path) -> None:
    """The profile's **Favorites** → **Drama**: before the page asked for the list the popup shows
    a hint; once it did, the worker has the list's FIRST page's URL (session storage, never local)
    — the page's own later pages, loaded with **More**, never replace it — and the popup offers
    **Open my library**. Its click lists every favorite in the DramaFetch tab's library — every
    page fetched from inside the profile's tab, the first one the page's own first request
    replayed byte for byte, the later ones that request with only `cursor` changed, one at a time,
    each after the list-page pause — into one page of the compact list (DramaFetch 5.0.0: rows 1
    to 8 of 8, a row per drama with its episodes and its length in two cells) — and the library's
    search and **Select all shown** tick the dramas shown, every row with its own **Download**
    (1.7.0). Nothing is downloaded, no series listed."""
    settings = {"pageDelayS": 0.3}  # the list-page pause long enough to measure: 0.3 to 0.6 s
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        profile = ext.context.new_page()
        profile.goto(f"{server.base_url}{PROFILE_PATH}")
        popup = ext.context.new_page()
        popup.goto(f"chrome-extension://{ext.extension_id}/src/app/popup.html")

        def active_tabs() -> list[str]:
            urls: list[str] = popup.evaluate(
                "async () => (await chrome.tabs.query({active: true, currentWindow: true}))"
                ".map((tab) => tab.url || '')"
            )
            return urls

        profile.bring_to_front()  # the popup reads the active tab of its window: the profile
        ext.wait_for(
            lambda: active_tabs() == [f"{server.base_url}{PROFILE_PATH}"], 10, "no active profile"
        )
        popup.reload()
        hint = popup.locator("#popup-favorites-hint")
        ext.wait_for(hint.is_visible, 10, "no hint on a profile whose favorites were not shown")
        assert popup.locator("#popup-favorites").is_hidden()
        assert popup.locator("#popup-download").is_hidden()

        # the user opens Favorites → Drama: the page's own request, which the worker observes
        profile.click("#tab-favorites")
        profile.click("#favorites-drama")
        ext.wait_for(lambda: profile.locator("#drama-grid button").count() == 3, 10, "no cards")
        tab_ids: list[int] = popup.evaluate(TAB_IDS_JS, f"{server.base_url}{PROFILE_PATH}")
        (tab_id,) = tab_ids
        key = f"favoritesTemplate:{tab_id}"
        ext.wait_for(lambda: popup.evaluate(TEMPLATE_JS, key) is not None, 10, "nothing kept")
        template = popup.evaluate(TEMPLATE_JS, key)
        assert template["url"].startswith(f"{server.base_url}{DRAMA_LIST_PATH}?")
        assert "cursor=0" in template["url"]
        # with whose list it reads: the handle of the profile page that asked for it
        assert template["profile"] == PROFILE_PATH.removeprefix("/")
        assert "drama_list" not in str(ext.storage())  # in the session's memory, never on disk
        # the user scrolls the grid for more: the page's own later pages, which the worker observes
        # too — they never replace the first page it keeps
        for cards in (6, len(FAVORITES)):
            profile.click("#more-dramas")
            ext.wait_for(
                lambda cards=cards: profile.locator("#drama-grid button").count() == cards,
                10,
                "no more cards",
            )
        assert [r.query["cursor"] for r in server.drama_list_requests] == list(FAVORITES_CURSORS)
        deadline = time.monotonic() + 1.5  # the later pages' completions reach the worker meanwhile
        while time.monotonic() < deadline:
            assert popup.evaluate(TEMPLATE_JS, key) == template, "a later page replaced the first"
            time.sleep(0.1)
        page_own = server.drama_list_requests[0].raw_query  # the page's own first request
        assert template["url"].split("?", 1)[1] == page_own
        popup.reload()
        choose = popup.locator("#popup-favorites")
        ext.wait_for(choose.is_visible, 10, "no Open my library")
        assert hint.is_hidden()
        own = len(server.drama_list_requests)
        assert own == len(FAVORITES_CURSORS)  # the page's own three pages
        assert ext.page.locator("#favorites-card").is_hidden()  # the library: hidden until listed
        jobs = ext.finished_jobs()
        choose.click()  # the popup's dramafetch:open with the tab: the engine's tab takes it
        ext.wait_for(lambda: ext.finished_jobs() > jobs and ext.idle(), 60, "nothing listed")

        page = ext.page
        assert page.locator("#favorites-card").is_visible()  # shown by the listing
        rows = page.locator("#favorites-list li[data-series-id]")
        assert rows.count() == len(FAVORITES)
        titles = page.locator("#favorites-list .favorite-title").all_inner_texts()
        assert titles == [title for _, title, _, _ in FAVORITES]  # the list's order
        ids = [rows.nth(n).get_attribute("data-series-id") for n in range(rows.count())]
        assert ids == [series_id for series_id, _, _, _ in FAVORITES]
        lighthouse = page.locator(f"#favorites-list li[data-series-id='{LIGHTHOUSE_ID}']")
        assert lighthouse.locator(".favorite-episodes").inner_text() == "60 episodes"
        assert lighthouse.locator(".favorite-length").inner_text() == "1h 19m"
        # the count (5.0.0, the approved sketch A): the connection line says it — the count line,
        # which would say the same, hidden, its text kept
        assert (
            page.locator("#library-total").inner_text() == f"TikTok counts {len(FAVORITES)} dramas"
        )
        assert page.locator("#favorites-count").is_hidden()
        assert page.locator("#favorites-count").text_content() == "8 favorite dramas listed."
        assert page.locator("#input-status").inner_text().startswith("8 favorite dramas listed")
        entry = ext.journal()[0]
        assert (entry["kind"], entry["favorites"], entry["error"]) == ("favorites", 8, None)
        assert "drama_list" not in str(entry)

        # every page from inside the profile's tab: the page's own first request replayed, then
        # `cursor` alone changed, from 0 to the last page
        ours = server.drama_list_requests[own:]
        assert [r.query["cursor"] for r in ours] == list(FAVORITES_CURSORS)
        for record in server.drama_list_requests:
            assert {k: v for k, v in record.query.items() if k != "cursor"} == DRAMA_LIST_QUERY
        # byte for byte: DramaFetch's first request IS the page's own first request; the later ones
        # its query with only the cursor's value changed — no parameter added, dropped, repeated,
        # reordered or re-encoded (`browser_version` is percent-encoded)
        assert "browser_version=5.0%20%28Windows%29" in page_own
        assert ours[0].raw_query == page_own
        for record in ours:
            cursor = record.query["cursor"]
            assert record.raw_query == page_own.replace("cursor=0", f"cursor={cursor}")
        # one at a time, each after its pause (the profile page's own Resource Timing)
        timing: list[dict[str, Any]] = profile.evaluate(DRAMA_LIST_TIMING_JS)
        replayed = timing[own:]
        assert len(replayed) == len(FAVORITES_CURSORS)
        for earlier, later in itertools.pairwise(replayed):
            assert later["start"] - earlier["end"] >= 280, (earlier, later)  # 0.3 s at least

        # every row has its own Download; the search and Select all shown tick the shown ones
        assert page.locator("#favorites-list [data-action='download']").count() == len(FAVORITES)
        everything = len(FAVORITES)
        assert page.locator("#library-page").inner_text() == library_page_line(
            1, everything, everything
        )
        before = len(server.requests)
        page.fill("#favorites-filter", "SNOWFALL")
        shown = [rows.nth(n).get_attribute("data-series-id") for n in range(rows.count())]
        assert shown == list(SNOWFALL_IDS)  # only the dramas the search matches are drawn
        assert page.locator("#library-page").inner_text() == library_page_line(1, 2, 2)
        assert (
            page.locator("#library-total").inner_text() == f"TikTok counts {len(FAVORITES)} dramas"
        )
        page.check("#favorites-select-all")
        assert page.locator("#favorites-selection").inner_text() == "2 selected · 120 episodes"
        assert page.locator("#library-download").is_enabled()
        assert page.input_value("#links") == ""  # nothing goes into the box
        # the library asks nothing of TikTok (5.0.0: no cover, so not even the fake image CDN): no
        # list, no series, no media — and no drama's cover was ever asked for, before either
        asked = [r.path for r in server.requests[before:]]
        assert asked == [], asked
        favorite_covers = {f"/cover/{series_id}.jpg" for series_id, _, _, _ in FAVORITES}
        assert [r.path for r in server.cover_requests if r.path in favorite_covers] == []
        assert ext.idle()
        assert not server.item_list_requests and not server.media_requests
        assert ext.saved_files() == []
        # the search narrows what is shown, never the library: emptied, every drama is back, the
        # two ticked still ticked
        page.fill("#favorites-filter", "")
        ext.wait_for(lambda: rows.count() == len(FAVORITES), 10, "the search did not clear")
        assert page.locator("#library-page").inner_text() == library_page_line(
            1, everything, everything
        )
        assert page.locator("#favorites-selection").inner_text() == "2 selected · 120 episodes"


def test_h_the_waiting_card_names_each_drama_still_to_run_by_its_name_and_whole_id(
    tmp_path: Path,
) -> None:
    """(h) Two pastes, a third behind them: while the first downloads, the Waiting card lists the
    second drama by the name the library holds (DramaFetch knows it without asking TikTok) and its
    WHOLE id — nineteen digits, never cut, one click selects it all —, then the third, which nothing
    names, by its id and `name shown once its list is read`; the first drama, whose list is read,
    is not there; no request names a drama that waits. **Stop**: the card goes."""
    settings = {"delayMinS": 1, "delayMaxS": 1}  # the first drama takes a few seconds
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        ext.keep_library((SECOND_SERIES_ID, SECOND_SERIES_NAME, 3))
        page = ext.page
        rows = page.locator("#queue-list li")
        assert page.locator("#queue-card").is_hidden()  # nothing waits
        jobs = ext.finished_jobs()
        ext.paste(MAIN_LINK)
        ext.paste(SECOND_LINK)
        ext.paste(THIRD_LINK)
        # compact (5.0.0): the whole id on a line of its own, the separators before it not drawn
        second = f"{SECOND_SERIES_NAME}\n{SECOND_SERIES_ID}"
        third = f"{THIRD_SERIES_ID}\nname shown once its list is read"
        # the first drama's list read (its first episode asked for): it left the card
        ext.wait_for(lambda: bool(server.media_requests), 30, "the first drama did not start")
        ext.wait_for(lambda: rows.all_inner_texts() == [second, third], 10, "not the two waiting")
        assert page.locator("#queue-card").is_visible()
        first_row = rows.nth(0)
        assert first_row.get_attribute("data-kind") == "download"
        assert first_row.get_attribute("data-series-id") == SECOND_SERIES_ID
        assert first_row.locator(".queue-name").inner_text() == SECOND_SERIES_NAME
        whole = first_row.locator(".queue-id")
        assert whole.inner_text() == SECOND_SERIES_ID and len(SECOND_SERIES_ID) == 19
        # never cut: the id is drawn whole, on one line, inside its row
        assert whole.evaluate("(element) => getComputedStyle(element).whiteSpace") == "nowrap"
        assert whole.evaluate(
            """(element) => {
              const box = element.closest("li").getBoundingClientRect();
              const id = element.getBoundingClientRect();
              return element.getClientRects().length === 1 && id.left >= box.left
                && id.right <= box.right && id.width > 0;
            }"""
        )
        # one click selects it all, to copy
        whole.click()
        assert page.evaluate("() => getSelection().toString()") == SECOND_SERIES_ID
        note = rows.nth(1).locator(".queue-note")
        assert note.inner_text() == "name shown once its list is read"
        assert note.evaluate("(element) => getComputedStyle(element).fontStyle") == "italic"
        # no request was made to learn a name: nothing names the dramas that wait
        for record in server.requests:
            for waiting in (SECOND_SERIES_ID, THIRD_SERIES_ID):
                assert waiting not in record.path and waiting not in record.raw_query, record
        page.click("#stop-button")
        ext.wait_for(
            lambda: ext.finished_jobs() > jobs and ext.idle(), 30, "the Stop did not end the jobs"
        )
        ext.wait_for(lambda: page.locator("#queue-card").is_hidden(), 10, "the card stayed")
        by_label = {entry["label"]: entry for entry in ext.journal()}
        assert by_label[f"Series {SERIES_ID}"]["stopped"] == "stopped by you"
        not_started = f"not started: batch stopped in Series {SERIES_ID} (stopped by you)"
        for waiting in (SECOND_SERIES_ID, THIRD_SERIES_ID):
            assert by_label[f"Series {waiting}"]["error"] == not_started


def test_h2_the_waiting_card_names_a_drama_its_stored_records_name_and_its_whole_id(
    tmp_path: Path,
) -> None:
    """(h2) No library: the second drama downloaded once — DramaFetch's records of it keep its
    name —, then the DramaFetch tab reopened: a new page, which has read no list yet. Two pastes, a
    third behind them: while the first downloads, the Waiting card lists the second drama by the
    name its records hold (DramaFetch knows it without asking TikTok, as from the library's title
    in (h)) and its WHOLE id — nineteen digits, never cut, one click selects it all —, then the
    third, which nothing names, by its id and `name shown once its list is read`; the first drama,
    whose list is read, is not there; no request names a drama that waits. **Stop**: the card
    goes. (DramaFetch 4.0.0's (h).)"""
    settings = {"delayMinS": 1, "delayMaxS": 1}  # the first drama takes a few seconds
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        earlier = ext.paste_and_wait(SECOND_LINK)
        assert earlier["series"][0]["name"] == SECOND_SERIES_NAME
        state = ext.series_state(SECOND_SERIES_ID)
        assert state is not None and state["series_name"] == SECOND_SERIES_NAME
        ext.page.close()
        page = ext.reopen_app()  # a new page: no list read in it, nothing learned of any name
        rows = page.locator("#queue-list li")
        assert page.locator("#queue-card").is_hidden()  # nothing waits
        start = len(server.requests)
        jobs = ext.finished_jobs()
        ext.paste(MAIN_LINK)
        ext.paste(SECOND_LINK)
        ext.paste(THIRD_LINK)
        # compact (5.0.0): the whole id on a line of its own, the separators before it not drawn
        second = f"{SECOND_SERIES_NAME}\n{SECOND_SERIES_ID}"
        third = f"{THIRD_SERIES_ID}\nname shown once its list is read"
        # the first drama's list read (its first episode asked for): it left the card
        ext.wait_for(lambda: bool(server.media_requests), 30, "the first drama did not start")
        ext.wait_for(lambda: rows.all_inner_texts() == [second, third], 10, "not the two waiting")
        assert page.locator("#queue-card").is_visible()
        first_row = rows.nth(0)
        assert first_row.get_attribute("data-kind") == "download"
        assert first_row.get_attribute("data-series-id") == SECOND_SERIES_ID
        assert first_row.locator(".queue-name").inner_text() == SECOND_SERIES_NAME
        whole = first_row.locator(".queue-id")
        assert whole.inner_text() == SECOND_SERIES_ID and len(SECOND_SERIES_ID) == 19
        # never cut: the id is drawn whole, on one line, inside its row
        assert whole.evaluate("(element) => getComputedStyle(element).whiteSpace") == "nowrap"
        assert whole.evaluate(
            """(element) => {
              const box = element.closest("li").getBoundingClientRect();
              const id = element.getBoundingClientRect();
              return element.getClientRects().length === 1 && id.left >= box.left
                && id.right <= box.right && id.width > 0;
            }"""
        )
        # one click selects it all, to copy
        whole.click()
        assert page.evaluate("() => getSelection().toString()") == SECOND_SERIES_ID
        note = rows.nth(1).locator(".queue-note")
        assert note.inner_text() == "name shown once its list is read"
        assert note.evaluate("(element) => getComputedStyle(element).fontStyle") == "italic"
        # no request was made to learn a name: nothing names the dramas that wait
        for record in server.requests[start:]:
            for waiting in (SECOND_SERIES_ID, THIRD_SERIES_ID):
                assert waiting not in record.path and waiting not in record.raw_query, record
        page.click("#stop-button")
        ext.wait_for(
            lambda: ext.finished_jobs() > jobs and ext.idle(), 30, "the Stop did not end the jobs"
        )
        ext.wait_for(lambda: page.locator("#queue-card").is_hidden(), 10, "the card stayed")
        by_label = {entry["label"]: entry for entry in ext.journal()}
        assert by_label[f"Series {SERIES_ID}"]["stopped"] == "stopped by you"
        not_started = f"not started: batch stopped in Series {SERIES_ID} (stopped by you)"
        for waiting in (SECOND_SERIES_ID, THIRD_SERIES_ID):
            assert by_label[f"Series {waiting}"]["error"] == not_started


def test_i_a_pause_of_a_minute_or_more_reads_in_minutes_and_seconds(tmp_path: Path) -> None:
    """(i) A pause of 65 s between two episodes (test pacing: longer than the default, never
    shorter): the progress card's pause line reads `Pausing 1 min 05 s before the next episode —
    1 min 05 s left`, counts down every second, and below a minute reads `… — 59 s left`, under
    **Downloading now**'s drama, its bar (`1 / 5`: the run's own episodes) and `Last saved: E01`
    (DramaFetch 5.0.0); **Stop** ends it — **Downloading now** goes with the job, the drama gets
    its **Done** entry, `stopped: stopped by you` —, and the job keeps the engine's own text,
    `pausing 65 s`, for its report."""
    settings = {"delayMinS": 65, "delayMaxS": 65}
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        page = ext.page
        pause = page.locator("#progress-pause")
        jobs = ext.finished_jobs()
        ext.paste(MAIN_LINK)
        ext.wait_for(lambda: pause.is_visible(), 60, "no pause after the first episode")
        line = re.compile(
            r"Pausing 1 min 05 s before the next episode — (\d+ min \d{2} s|\d+ s) left"
        )
        first = line.fullmatch(pause.inner_text())
        assert first is not None, pause.inner_text()
        assert first.group(1) in ("1 min 05 s", "1 min 04 s"), first.group(1)
        # Downloading now (5.0.0): the drama, its bar over the run's own episodes, the last saved
        assert page.locator("#progress-card").is_visible()
        assert page.locator("#progress-current").inner_text() == SERIES_NAME
        assert page.locator("#progress-count").inner_text() == "1 / 5"
        assert page.locator("#progress-last").inner_text() == "Last saved: E01"
        # counted down every second, in minutes and seconds while a minute or more is left
        ext.wait_for(lambda: pause.inner_text().endswith("— 1 min 02 s left"), 10, "no countdown")
        # below a minute: seconds
        ext.wait_for(lambda: pause.inner_text().endswith("— 59 s left"), 15, "never below a minute")
        assert line.fullmatch(pause.inner_text())
        # the pause holds: the first episode asked for, never the second yet
        assert server.media_requests
        assert not [r for r in server.media_requests if r.path.startswith(f"/cdn/{MAIN_ITEMS[2]}/")]
        page.click("#stop-button")
        ext.wait_for(lambda: ext.finished_jobs() > jobs and ext.idle(), 30, "not stopped")
        assert pause.is_hidden()
        assert page.locator("#progress-card").is_hidden()  # nothing runs
        stopped = page.locator(f"#report-lines li[data-series-id='{SERIES_ID}']")
        assert stopped.get_attribute("class") == "incomplete"
        assert stopped.get_attribute("title") == f"{SERIES_NAME}: stopped: stopped by you"
        assert stopped.locator(".done-note").inner_text() == "stopped: stopped by you"
        assert stopped.locator(".done-count").inner_text() == "1 / 5"
        entry = ext.journal()[0]
        assert entry["stopped"] == "stopped by you"
        assert {"kind": "pace", "seconds": 65, "text": "pausing 65 s"} in entry["pauses"]


#: Where the page's columns and the Done card are drawn, and how far its rows reach — what
#: `test_j` measures at each width.
LAYOUT_JS = """() => {
  const box = (selector) => {
    const r = document.querySelector(selector).getBoundingClientRect();
    return {left: r.left, right: r.right, top: r.top, bottom: r.bottom};
  };
  const rows = [...document.querySelectorAll('#done-card tr')]
    .filter((row) => row.getClientRects().length > 0);
  const failed = document.querySelector('#done-card tr.failed');
  const message = failed.cells[2].getBoundingClientRect();
  return {
    scroll: document.documentElement.scrollWidth,
    width: document.documentElement.clientWidth,
    library: box('#library'),
    downloads: box('#downloads'),
    heads: document.querySelector('.drama-head').getClientRects().length > 0,
    card: box('#done-card'),
    rowsRight: Math.max(...rows.map((row) => row.getBoundingClientRect().right)),
    number: failed.cells[0].getBoundingClientRect().bottom,
    badge: failed.cells[1].getBoundingClientRect().right,
    message: [message.left, message.top],
  };
}"""


def test_j_the_downloads_sit_beside_the_library_and_below_it_in_a_narrow_window(
    tmp_path: Path,
) -> None:
    """(j) DramaFetch 5.0.0 (the owner's decision of 2026-11-30: “que a un lado se pongan las
    descargas”, and the approved sketch A's split): with a library and a finished drama whose
    **Done** entry is unfolded — its list's warnings, its encrypted episode, its locked one —, the
    downloads' column sits right of the library in a wide window (1360 and 1100 px: about 380 px
    beside a library that takes the rest, at 1360 px at least twice as wide, its column heads shown
    — never its narrow two-line layout beside them) and below it in a narrower one (980, 600 and
    360 px), never a sideways scroll, every row inside its card; in a narrow Done card (the 380 px
    column beside the library, a phone at 360 px) a row's message goes under its episode and badge,
    in a wide one (the column under the library at 980 and 600 px) beside them."""
    with (
        FakeTikTok(drm_media=frozenset({(SERIES_ID, 2)})) as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        ext.keep_library(
            *((f"77123456789012345{n:02d}", f"Drama {n} of a long title", 40 + n) for n in range(8))
        )
        page = ext.page
        ext.paste_and_wait(MAIN_LINK)
        entry = page.locator(f"#report-lines li[data-series-id='{SERIES_ID}']")
        entry.locator("summary").click()
        assert entry.locator("tr.series-warning").first.is_visible()  # unfolded
        for width, side_by_side, narrow_card in (
            (1360, True, True),
            (1100, True, True),
            (980, False, False),
            (600, False, False),
            (360, False, True),
        ):
            page.set_viewport_size({"width": width, "height": 900})
            layout: dict[str, Any] = page.evaluate(LAYOUT_JS)
            assert layout["scroll"] <= layout["width"], (width, layout)  # no sideways scroll
            library, downloads = layout["library"], layout["downloads"]
            if side_by_side:
                assert downloads["left"] >= library["right"], (width, layout)
                assert downloads["top"] == library["top"], (width, layout)
                assert layout["heads"], (width, layout)  # its columns: never its narrow layout
                if width == 1360:  # sketch A's split: the library takes the free width
                    library_width = library["right"] - library["left"]
                    downloads_width = downloads["right"] - downloads["left"]
                    assert library_width >= 2 * downloads_width, (width, layout)
            else:
                assert downloads["top"] >= library["bottom"], (width, layout)
                assert downloads["left"] == library["left"], (width, layout)
            assert layout["rowsRight"] <= layout["card"]["right"], (width, layout)
            message_left, message_top = layout["message"]
            if narrow_card:
                assert message_top >= layout["number"] - 1, (width, layout)  # under its episode
            else:
                assert message_left >= layout["badge"], (width, layout)  # beside its badge


#: The colour a token gives a background, as the browser computes it: a probe styled with
#: `var(<token>)` (the `--row-ticked` probe of `test_extension_library.py`).
TOKEN_JS = """(token) => {
  const probe = document.createElement('div');
  probe.style.backgroundColor = `var(${token})`;
  document.body.append(probe);
  const color = getComputedStyle(probe).backgroundColor;
  probe.remove();
  return color;
}"""
#: An element's background as the browser computes it, by the element's id.
BACKGROUND_JS = "(id) => getComputedStyle(document.getElementById(id)).backgroundColor"
#: Where the library's rows and Downloading now's pause line are drawn in the viewport — what
#: `test_k` measures on a laptop's screen.
FOLD_JS = """() => {
  const rows = [...document.querySelectorAll('#favorites-list > li')];
  const pause = document.querySelector('#progress-pause');
  return {
    scrollY: window.scrollY,
    innerHeight: window.innerHeight,
    scroll: document.documentElement.scrollWidth - document.documentElement.clientWidth,
    rows: rows.length,
    firstRow: rows.length > 0 ? rows[0].getBoundingClientRect().top : null,
    fully: rows.filter((row) => row.getBoundingClientRect().bottom <= window.innerHeight).length,
    pauseBottom: pause.getClientRects().length > 0 ? pause.getBoundingClientRect().bottom : null,
  };
}"""


def test_k_a_laptop_screen_shows_the_library_and_downloading_now_above_the_fold(
    tmp_path: Path,
) -> None:
    """(k) DramaFetch 5.0.0's compact page (the owner's request of 2026-11-30: “Quiero cambiar la
    UI. Para que sea más compacto”, and the approved sketch A — about 9 rows of the library on a
    1366 x 768 laptop, Downloading now beside them): at 1366 x 657, that laptop's viewport, with a
    45-drama library and nothing ticked — the selection bar there all the same, quiet (its own
    light tint, `--bar-idle-bg`, not the dark bar a tick gives it, and **Clear selection** a plain
    button's `--btn`: the colours the browser computes), and the status line's empty line above
    the rows — at least 7 rows are fully above the fold, the page at its top and never a sideways
    scroll; while a job pauses between two episodes the whole of **Downloading now**'s pause line
    is above the fold too, and the library's rows still are."""
    settings = {"delayMinS": 65, "delayMaxS": 65}  # a pause long enough to be measured
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        page = ext.page
        page.set_viewport_size({"width": 1366, "height": 657})
        ext.keep_library(
            *((f"7712345678901235{n:03d}", f"Drama {n} of a long title", 40 + n) for n in range(45))
        )
        bar = page.locator("#selection-bar")
        assert bar.is_visible() and bar.get_attribute("class") == "selection-bar empty"  # quiet
        # drawn quiet: its own tint, not the dark bar's; Clear selection a plain button's
        quiet = page.evaluate(TOKEN_JS, "--bar-idle-bg")
        assert quiet != page.evaluate(TOKEN_JS, "--bar-bg")
        assert page.evaluate(BACKGROUND_JS, "selection-bar") == quiet
        assert page.evaluate(BACKGROUND_JS, "library-clear") == page.evaluate(TOKEN_JS, "--btn")
        idle: dict[str, Any] = page.evaluate(FOLD_JS)
        assert (idle["scrollY"], idle["scroll"], idle["rows"]) == (0, 0, 20), idle
        assert idle["fully"] >= 7, idle
        jobs = ext.finished_jobs()
        ext.paste(MAIN_LINK)
        pause = page.locator("#progress-pause")
        ext.wait_for(lambda: pause.is_visible(), 60, "no pause after the first episode")
        paused: dict[str, Any] = page.evaluate(FOLD_JS)
        assert (paused["scrollY"], paused["scroll"]) == (0, 0), paused
        assert paused["pauseBottom"] is not None, paused
        assert paused["pauseBottom"] <= paused["innerHeight"], paused
        assert paused["fully"] >= 7, paused
        page.click("#stop-button")
        ext.wait_for(lambda: ext.finished_jobs() > jobs and ext.idle(), 30, "not stopped")


#: The tops of the library's first `n` rows, the page's scroll, the selection bar's look and the
#: status line's text — what `test_l` compares before and after each press.
ROWS_JS = """(n) => ({
  scrollY: window.scrollY,
  tops: [...document.querySelectorAll('#favorites-list > li')].slice(0, n)
    .map((row) => row.getBoundingClientRect().top),
  bar: document.querySelector('#selection-bar').className,
  barShown: document.querySelector('#selection-bar').getClientRects().length > 0,
  status: document.querySelector('#favorites-status').textContent,
  statusTitle: document.querySelector('#favorites-status').title,
  statusHeight: document.querySelector('#favorites-status').getBoundingClientRect().height,
  statusCut: document.querySelector('#favorites-status').scrollWidth
    > document.querySelector('#favorites-status').clientWidth,
})"""
#: Whether a library row is fully in the viewport: a click on it scrolls nothing.
IN_VIEW_JS = """(seriesId) => {
  const box = document.querySelector(`#favorites-list li[data-series-id='${seriesId}']`)
    .getBoundingClientRect();
  return box.top >= 0 && box.bottom <= window.innerHeight;
}"""


#: A title as long as TikTok's longest: its "… queued" is longer than the library's status line at
#: every width, a phone's and 1366 px's.
LONG_TITLE = (
    "Drama 6: When the Contract Marriage Ends, the Cold CEO Finally Realizes"
    " He Has Loved Her All Along Since the Day They Met"
)


def test_l_nothing_in_the_library_moves_under_the_pointer(tmp_path: Path) -> None:
    """(l) DramaFetch 5.0.0: a status line above the rows that took no room until its first
    message and a selection bar shown only while something was ticked moved every row of the
    library 29 to 148 px under the pointer, and a row's status in the title's wrapping flow gave a
    long title's row a line more and moved every row below it; the next click queued or ticked
    another drama. At 1366 x 657, 1100 x 800 and a phone's 390 px, the page at its top, a 45-drama
    library and nothing ticked (the selection bar there all the same, quiet, the status line
    empty), every row of the page stays where it is, within 1 px, across a first tick, its untick,
    Clear selection, a long title's **Download** (its row then held, its status in a cell of its
    own; the status line's first message — longer than the line at every width: one line all the
    same, cut with "…", whole in its tooltip) and, the tab fresh again, **Download selected
    dramas** (its first message too); the rows pressed in view (no scroll)."""
    settings = {"delayMinS": 600, "delayMaxS": 600}  # a job pauses after its first episode
    dramas = [(f"7712345678901236{n:03d}", f"Drama {n} of a long title", 40 + n) for n in range(45)]
    # the rows pressed — ticked, downloaded — are the fake's own series, the fifth to the seventh
    dramas[4:7] = [
        (SECOND_SERIES_ID, "Drama 4 of a long title", 3),
        (THIRD_SERIES_ID, "Drama 5 of a long title", 4),
        (FOURTH_SERIES_ID, LONG_TITLE, 3),
    ]
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        page = ext.page

        def tick(series_id: str) -> None:
            page.click(f"#favorites-list li[data-series-id='{series_id}'] .pick input")

        def stop() -> None:
            page.click("#stop-button")
            ext.wait_for(ext.idle, 30, "not stopped")

        for width, height in ((1366, 657), (1100, 800), (390, 1500)):
            page.set_viewport_size({"width": width, "height": height})
            ext.keep_library(*dramas)
            first: dict[str, Any] = page.evaluate(ROWS_JS, LIBRARY_PAGE_SIZE)
            assert first["scrollY"] == 0, (width, first)
            assert first["barShown"] and first["bar"] == "selection-bar empty", (width, first)
            assert first["status"] == first["statusTitle"] == "", (width, first)
            assert not first["statusCut"], (width, first)
            for series_id in (SECOND_SERIES_ID, THIRD_SERIES_ID, FOURTH_SERIES_ID):
                assert page.evaluate(IN_VIEW_JS, series_id), (width, series_id)

            def still(
                what: str, width: int = width, first: dict[str, Any] = first
            ) -> dict[str, Any]:
                page.wait_for_timeout(150)  # whatever the press drew, drawn
                now: dict[str, Any] = page.evaluate(ROWS_JS, LIBRARY_PAGE_SIZE)
                assert now["scrollY"] == 0, (width, what, now)
                moved = [abs(a - b) for a, b in zip(first["tops"], now["tops"], strict=True)]
                assert max(moved) <= 1, (width, what, first["tops"], now["tops"])
                return now

            tick(SECOND_SERIES_ID)
            assert still("a first tick")["bar"] == "selection-bar", width
            tick(SECOND_SERIES_ID)
            assert still("its untick")["bar"] == "selection-bar empty", width
            tick(SECOND_SERIES_ID)
            tick(THIRD_SERIES_ID)
            page.click("#library-clear")
            assert still("Clear selection")["bar"] == "selection-bar empty", width
            page.click(ext.row_button(FOURTH_SERIES_ID, "download"))
            queued = still("a row's Download")
            said = f"“{LONG_TITLE}” queued: it downloads whole, with the usual pauses."
            assert queued["status"] == queued["statusTitle"] == said, (width, queued)
            # longer than the line: one line all the same, cut — the whole of it in the tooltip
            assert queued["statusCut"], (width, queued)
            assert abs(queued["statusHeight"] - first["statusHeight"]) <= 1, (width, queued)
            stop()
            ext.keep_library(*dramas)  # the tab fresh again: the status line empty
            assert page.evaluate(ROWS_JS, LIBRARY_PAGE_SIZE) == first, width
            tick(SECOND_SERIES_ID)
            tick(THIRD_SERIES_ID)
            page.click("#library-download")
            both = still("Download selected dramas")
            assert abs(both["statusHeight"] - first["statusHeight"]) <= 1, (width, both)
            assert both["bar"] == "selection-bar empty", (width, both)
            assert (
                both["status"]
                == "2 series queued: they download one after the other, with the usual pauses."
            ), (width, both)
            stop()


#: The library's head as drawn: the card's inner right edge, Update from TikTok's right edge and
#: middle, the heading's middle, the head's height and whether the downloads sit beside the library.
HEAD_JS = """() => {
  const card = document.querySelector('#favorites-card');
  const style = getComputedStyle(card);
  const box = card.getBoundingClientRect();
  const button = document.querySelector('#library-refresh').getBoundingClientRect();
  const heading = document.querySelector('#favorites-heading').getBoundingClientRect();
  return {
    innerRight: box.right - parseFloat(style.borderRightWidth) - parseFloat(style.paddingRight),
    buttonRight: button.right,
    buttonMiddle: (button.top + button.bottom) / 2,
    headingMiddle: (heading.top + heading.bottom) / 2,
    head: document.querySelector('.library-head').getBoundingClientRect().height,
    side: document.querySelector('#downloads').getBoundingClientRect().left
      >= document.querySelector('#library').getBoundingClientRect().right,
    scroll: document.documentElement.scrollWidth - document.documentElement.clientWidth,
  };
}"""


def test_m_update_from_tiktok_ends_the_heading_s_line_in_english_and_spanish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(m) DramaFetch 5.0.0 (the approved sketch A: Update from TikTok at the end of the heading's
    row): a head that sent the button alone to the left of a line of its own — in Spanish at every
    width beside the downloads, in English below 1304 px — took three lines at 1100 px. At 1360
    and 1100 px, the downloads beside the library, in English and in Spanish (`LANGUAGE=es`),
    **Update from TikTok** ends the heading's line — its right edge at the card's inner right edge,
    within 1 px, its middle level with the heading's — and the head takes at most two lines (60
    px: the heading and the button, the connection line beside them or under them)."""
    dramas = [(f"7712345678901237{n:03d}", f"Drama {n} of a long title", 40 + n) for n in range(45)]
    for language in ("en", "es"):
        if language == "es":
            monkeypatch.setenv("LANGUAGE", "es")  # Chrome on Linux takes its UI language from it
        else:
            monkeypatch.delenv("LANGUAGE", raising=False)
        with (
            FakeTikTok() as server,
            ExtensionHarness(tmp_path / language, server.base_url) as ext,
        ):
            page = ext.page
            assert page.evaluate("() => document.documentElement.lang") == language
            ext.keep_library(*dramas)
            for width in (1360, 1100):
                page.set_viewport_size({"width": width, "height": 900})
                head: dict[str, Any] = page.evaluate(HEAD_JS)
                assert head["side"] and head["scroll"] == 0, (language, width, head)
                assert abs(head["buttonRight"] - head["innerRight"]) <= 1, (language, width, head)
                assert abs(head["buttonMiddle"] - head["headingMiddle"]) <= 1, (
                    language,
                    width,
                    head,
                )
                assert head["head"] <= 60, (language, width, head)


#: What `test_n` reads after each press: the focused element and whether it shows its ring
#: (`:focus-visible`), the selection bar's count, the ticks and the page's scroll.
SELECTION_JS = """() => ({
  active: document.activeElement.id || document.activeElement.tagName,
  ring: document.activeElement.matches(':focus-visible'),
  selection: document.querySelector('#favorites-selection').textContent,
  ticked: document.querySelectorAll('#favorites-list input[type=checkbox]:checked').length,
  scrollY: window.scrollY,
})"""


def test_n_only_a_keyboard_press_hands_the_focus_over(tmp_path: Path) -> None:
    """(n) DramaFetch 5.0.0: **Clear selection**, disabled by its own press, hands its focus to
    **Select all shown** after a keyboard press only. Chrome focuses a clicked button too — without
    `:focus-visible`, no ring —, and a focus handed over then was invisible on **Select all shown**,
    where Space ticked the whole page. At 1366 x 657 with a 45-drama library: two ticks, a real
    mouse click on **Clear selection**, then Space ticks nothing — the page scrolls instead, as
    anywhere —; two ticks again, and a real Enter on **Clear selection** still moves the focus to
    **Select all shown**, its ring shown; and so does a real mouse click on it once Tab reached it:
    Chrome keeps the ring of a focus the keyboard gave as the button is clicked."""
    dramas = [(f"7712345678901239{n:03d}", f"Drama {n} of a long title", 40 + n) for n in range(45)]
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        page = ext.page
        page.set_viewport_size({"width": 1366, "height": 657})
        ext.keep_library(*dramas)
        ticks = page.locator("#favorites-list li .pick input")
        ticks.nth(0).click()
        ticks.nth(1).click()
        two: dict[str, Any] = page.evaluate(SELECTION_JS)
        assert (two["selection"], two["ticked"]) == ("2 selected · 81 episodes", 2), two
        page.click("#library-clear")  # the mouse
        page.wait_for_timeout(150)  # a frame: Chrome drops the disabled button's focus to the page
        clicked: dict[str, Any] = page.evaluate(SELECTION_JS)
        assert clicked["active"] == "BODY", clicked  # never Select all shown
        assert (clicked["selection"], clicked["ticked"]) == ("0 selected · 0 episodes", 0), clicked
        page.keyboard.press("Space")
        page.wait_for_timeout(300)  # the scroll, done
        spaced: dict[str, Any] = page.evaluate(SELECTION_JS)
        assert (spaced["selection"], spaced["ticked"]) == ("0 selected · 0 episodes", 0), spaced
        assert spaced["scrollY"] > clicked["scrollY"], (clicked, spaced)
        # the keyboard: Enter on Clear selection still hands its focus to Select all shown
        page.evaluate("() => window.scrollTo(0, 0)")
        ticks.nth(0).click()
        ticks.nth(1).click()
        page.focus("#library-clear")
        page.keyboard.press("Enter")
        entered: dict[str, Any] = page.evaluate(SELECTION_JS)
        assert (entered["selection"], entered["ticked"]) == ("0 selected · 0 episodes", 0), entered
        assert (entered["active"], entered["ring"]) == ("favorites-select-all", True), entered
        # a click on Clear selection reached with Tab (Shift+Tab from the first tick), its ring
        # shown: handed over as Enter's press is
        ticks.nth(0).click()
        ticks.nth(1).click()
        ticks.nth(0).focus()
        for _ in range(4):
            page.keyboard.press("Shift+Tab")
            if page.evaluate("() => document.activeElement.id") == "library-clear":
                break
        tabbed: dict[str, Any] = page.evaluate(SELECTION_JS)
        assert (tabbed["active"], tabbed["ring"]) == ("library-clear", True), tabbed
        box = page.locator("#library-clear").bounding_box()
        assert box is not None
        page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.wait_for_timeout(150)
        ringed: dict[str, Any] = page.evaluate(SELECTION_JS)
        assert (ringed["selection"], ringed["ticked"]) == ("0 selected · 0 episodes", 0), ringed
        assert (ringed["active"], ringed["ring"]) == ("favorites-select-all", True), ringed


#: Scrolls the page so that the element's top is in the middle of the viewport.
MIDDLE_JS = """(id) => {
  const box = document.getElementById(id).getBoundingClientRect();
  window.scrollBy(0, box.top - window.innerHeight / 2);
}"""
#: A pager button's centre in the viewport, the page's scroll, the pager's line and whether every
#: row of the page shown is in the viewport.
PAGER_JS = """(id) => {
  const box = document.getElementById(id).getBoundingClientRect();
  const rows = [...document.querySelectorAll('#favorites-list > li')]
    .map((row) => row.getBoundingClientRect());
  return {
    x: (box.left + box.right) / 2,
    y: (box.top + box.bottom) / 2,
    scrollY: window.scrollY,
    page: document.querySelector('#library-page').textContent,
    rowsInView: rows.every((row) => row.top >= 0 && row.bottom <= window.innerHeight),
  };
}"""
#: The focused element: its id, its top and bottom in the viewport, and the viewport's height.
FOCUSED_JS = """() => {
  const box = document.activeElement.getBoundingClientRect();
  return {id: document.activeElement.id, top: box.top, bottom: box.bottom, innerHeight};
}"""
#: What lies at a point of the viewport: the element's id, else its tag.
AT_JS = """([x, y]) => {
  const found = document.elementFromPoint(x, y);
  return found ? found.id || found.tagName : null;
}"""


def _press_pager(page: Page, control: str, line: str, where: tuple[object, ...]) -> None:
    """A real mouse click at the centre of the pager's `control` (`library-prev` / `library-next`):
    the page turned to `line`, the button never moved sideways, and — unless the page is too short
    to scroll that far (its scroll at 0, every row of the page shown in view) — its centre within
    1 px of where it was, the button still under the pointer."""
    before: dict[str, Any] = page.evaluate(PAGER_JS, control)
    page.mouse.click(before["x"], before["y"])
    page.wait_for_timeout(150)  # whatever the click drew, drawn
    after: dict[str, Any] = page.evaluate(PAGER_JS, control)
    assert after["page"] == line, (*where, control, after)
    assert abs(after["x"] - before["x"]) <= 1, (*where, before, after)  # never sideways
    if abs(after["y"] - before["y"]) > 1:  # only where the page cannot scroll that far
        assert after["scrollY"] == 0 and after["rowsInView"], (*where, before, after)
    else:
        under = page.evaluate(AT_JS, [before["x"], before["y"]])
        assert under == control, (*where, before, after, under)


def test_o_previous_and_next_stay_under_the_pointer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(o) DramaFetch 5.0.0: the library's pages differ in height — the last one holds fewer rows, a
    long title takes two lines —, and a page turn moved **Previous** / **Next** from under the
    pointer (up to 1139 px from a full page to the short last one), and the focus the pager hands
    over at its end out of view; and the page line between them grew with its numbers (`1-20 of
    946`, `101-120 of 946`), which moved **Next** 9 px sideways — on a phone, to the start of a
    line of its own on one page and not on the next. With 946 dramas, at 320 px in English and
    360 px in Spanish (`LANGUAGE=es`), five Next and two Previous — real mouse clicks —, and at
    1366 x 657, 1100 x 800 and 390 x 844 with a 45-drama library (page 1 a little taller than page
    2, page 3 of 5 rows) Next, Next, Previous, Previous, the pager in the middle of the viewport:
    each leaves the button pressed where it was — never moved sideways, its centre within 1 px,
    the button still under the pointer —, except where the page is too short to scroll that far
    (its scroll at 0): then every row of the page shown is in view; Enter on Next to the last page
    hands the focus to Previous, inside the viewport."""
    dramas = [(f"7712345678901238{n:03d}", f"Drama {n} of a long title", 40 + n) for n in range(45)]
    dramas[3] = (dramas[3][0], LONG_TITLE, 43)
    many = [(f"77123456789{n:08d}", f"Drama {n}", 40 + n % 50) for n in range(946)]
    pages = [
        library_page_line(21, 40, 45),
        library_page_line(41, 45, 45),
        library_page_line(21, 40, 45),
        library_page_line(1, 20, 45),
    ]
    # the long library's pages after each press: Next five times — through every growth of the
    # line's numbers (1-20, 21-40, 81-100, 101-120) —, then Previous twice
    long_presses = [*["library-next"] * 5, *["library-prev"] * 2]
    long_pages = [(21, 40), (41, 60), (61, 80), (81, 100), (101, 120), (81, 100), (61, 80)]
    for language, narrow in (("en", 320), ("es", 360)):
        if language == "es":
            monkeypatch.setenv("LANGUAGE", "es")  # Chrome on Linux takes its UI language from it
        else:
            monkeypatch.delenv("LANGUAGE", raising=False)
        with (
            FakeTikTok() as server,
            ExtensionHarness(tmp_path / language, server.base_url) as ext,
        ):
            page = ext.page
            assert page.evaluate("() => document.documentElement.lang") == language
            page.set_viewport_size({"width": narrow, "height": 844})
            ext.keep_library(*many)
            page.evaluate(MIDDLE_JS, "library-next")
            of = "of" if language == "en" else "de"
            for control, (first, last) in zip(long_presses, long_pages, strict=True):
                line = f"{first}–{last} {of} 946"  # noqa: RUF001 - the en dash is the page's own
                _press_pager(page, control, line, (language, narrow))
            if language == "es":
                continue
            for width, height in ((1366, 657), (1100, 800), (390, 844)):
                page.set_viewport_size({"width": width, "height": height})
                ext.keep_library(*dramas)
                page.evaluate(MIDDLE_JS, "library-next")
                for control, line in zip(
                    ("library-next", "library-next", "library-prev", "library-prev"),
                    pages,
                    strict=True,
                ):
                    _press_pager(page, control, line, (language, width))
                # the keyboard: Enter on Next to the last page hands the focus to Previous, in view
                page.click("#library-next")
                page.evaluate(MIDDLE_JS, "library-next")
                page.focus("#library-next")
                page.keyboard.press("Enter")
                page.wait_for_timeout(150)
                focus: dict[str, Any] = page.evaluate(FOCUSED_JS)
                assert focus["id"] == "library-prev", (width, focus)
                assert focus["top"] >= 0 and focus["bottom"] <= focus["innerHeight"], (width, focus)


#: Two titles that fill two lines of the drama's column at 1100 px (220 px wide there).
TWO_LINE_TITLES = (
    "The Double Life of My Billionaire Husband",
    "Never Divorce a Secret Billionaire Heiress",
)
#: The held rows of the page shown, as drawn: `[series id, data-status, the status badge's text
#: (looked for in the row's status cell), the episodes shown, the length shown]` — a figure under
#: the status is hidden (`visibility` in the wide layout, gone from the narrow one's second line).
HELD_JS = """() => [...document.querySelectorAll('#favorites-list > li:not([data-status="idle"])')]
  .map((row) => {
    const shown = (cell) => getComputedStyle(cell).visibility !== 'hidden'
      && cell.getClientRects().length > 0;
    return [row.dataset.seriesId, row.dataset.status,
            row.querySelector('.drama-status .favorite-status')?.textContent ?? null,
            shown(row.querySelector('.favorite-episodes')),
            shown(row.querySelector('.favorite-length'))];
  })"""
#: From now on, after every redraw of the library's list — a `MutationObserver`, whose callback
#: runs right after each change, before the page goes on (no read timed against a job) —, the
#: page's scroll, the tops of the rows of the page shown and its held rows (`HELD_JS`'s), in
#: `globalThis.__rowTops`, emptied by each call; the first entry is the list as it is.
ROW_TOPS_JS = (
    """() => {
  const held = """
    + HELD_JS
    + """;
  const list = document.getElementById('favorites-list');
  globalThis.__rowTops = [];
  globalThis.__noteRows = () => globalThis.__rowTops.push({
    scrollY: window.scrollY,
    tops: [...list.children].map((row) => row.getBoundingClientRect().top),
    held: held(),
  });
  globalThis.__noteRows();
  if (globalThis.__rowsObserved) return;
  globalThis.__rowsObserved = true;
  new MutationObserver(() => globalThis.__noteRows()).observe(list, {
    subtree: true, childList: true, attributes: true, characterData: true,
  });
}"""
)
#: A held row's badge while its drama downloads: the count saved out of how many it has.
DOWNLOADING_RE = re.compile(r"Downloading · \d+/\d+")


def test_p_a_row_s_status_never_adds_a_line_to_it(tmp_path: Path) -> None:
    """(p) DramaFetch 5.0.0: a held row's status — **Queued**, **Downloading · saved/total** and its
    thin bar — is a cell of its own, drawn in the figures' place. In the title's wrapping flow, as
    until then, a title that filled its line pushed the badge onto a line of its own: the row grew
    10 to 29 px and every row below it moved under the pointer — at 1100 px **Download selected
    dramas** over two two-line titles moved the rows below by a whole row, and the next click
    queued another drama. At 1100 x 800, while a job runs (its row Downloading): two two-line
    titles ticked and **Download selected dramas** — both rows Queued, their episodes shown and
    their length not — and every row of the page where it was, within 1 px. Then, with no click,
    the two dramas of a batch, the second a long title — each Queued, then Downloading with its
    count in the badge and both figures hidden, then done —, at 1100 x 800 and at 390 px: every
    row of the page where it was at every redraw of the list, within 1 px, the page unscrolled."""
    settings = {"delayMinS": 600, "delayMaxS": 600}  # the first job pauses after its first episode
    dramas = [(f"7712345678901240{n:03d}", f"Drama {n} of a long title", 40 + n) for n in range(45)]
    dramas[0] = (SERIES_ID, "Drama 0 of a long title", 5)
    dramas[2:4] = [
        (THIRD_SERIES_ID, TWO_LINE_TITLES[0], 4),
        (FIFTH_SERIES_ID, TWO_LINE_TITLES[1], 7),
    ]
    dramas[6:8] = [
        (SECOND_SERIES_ID, "Drama 6 of a long title", 3),
        (FOURTH_SERIES_ID, LONG_TITLE, 3),
    ]
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        page = ext.page

        def tick(series_id: str) -> None:
            page.click(f"#favorites-list li[data-series-id='{series_id}'] .pick input")

        def stop_all() -> None:
            """Stop, and Stop again whatever job starts next, until nothing runs or waits."""

            def stopped() -> bool:
                stop = page.locator("#stop-button")
                if stop.is_visible() and stop.is_enabled():
                    stop.click()
                return ext.idle()

            ext.wait_for(stopped, 60, "not stopped")

        page.set_viewport_size({"width": 1100, "height": 800})
        ext.keep_library(*dramas)
        page.click(ext.row_button(SERIES_ID, "download"))
        ext.wait_for(lambda: page.locator("#progress-pause").is_visible(), 60, "no pause")
        title_heights: list[float] = page.evaluate(
            "(ids) => ids.map((id) => document.querySelector("
            "`#favorites-list li[data-series-id='${id}'] .favorite-title`)"
            ".getBoundingClientRect().height)",
            [THIRD_SERIES_ID, FIFTH_SERIES_ID],
        )
        assert min(title_heights) > 30, title_heights  # two lines each
        first: dict[str, Any] = page.evaluate(ROWS_JS, LIBRARY_PAGE_SIZE)
        assert first["scrollY"] == 0, first
        tick(THIRD_SERIES_ID)
        tick(FIFTH_SERIES_ID)
        page.click("#library-download")
        page.wait_for_timeout(150)  # whatever the press drew, drawn
        queued: dict[str, Any] = page.evaluate(ROWS_JS, LIBRARY_PAGE_SIZE)
        assert queued["scrollY"] == 0, queued
        moved = [abs(a - b) for a, b in zip(first["tops"], queued["tops"], strict=True)]
        assert max(moved) <= 1, (first["tops"], queued["tops"])
        held: list[list[Any]] = page.evaluate(HELD_JS)
        assert [row[:2] for row in held] == [
            [SERIES_ID, "running"],
            [THIRD_SERIES_ID, "queued"],
            [FIFTH_SERIES_ID, "queued"],
        ], held
        assert DOWNLOADING_RE.fullmatch(held[0][2]) and held[0][3:] == [False, False], held
        assert [row[2:] for row in held[1:]] == [["Queued", True, False]] * 2, held
        stop_all()
        # no click: the batch's dramas start and end on their own
        ext.save_test_settings({**ext.settings, "delayMinS": 0, "delayMaxS": 0})
        for width, height in ((1100, 800), (390, 844)):
            page.set_viewport_size({"width": width, "height": height})
            tick(SECOND_SERIES_ID)
            tick(FOURTH_SERIES_ID)
            page.evaluate("() => window.scrollTo(0, 0)")  # a tick below the fold scrolled to it
            page.wait_for_timeout(150)
            page.evaluate(ROW_TOPS_JS)
            jobs = ext.finished_jobs()
            page.click("#library-download")
            ext.wait_for(
                lambda jobs=jobs: ext.finished_jobs() > jobs and ext.idle(), 90, "not done"
            )
            log: list[dict[str, Any]] = page.evaluate("() => globalThis.__rowTops")
            still = log[0]["tops"]
            for entry in log:
                assert entry["scrollY"] == 0, (width, entry)
                moved = [abs(a - b) for a, b in zip(still, entry["tops"], strict=True)]
                assert max(moved) <= 1, (width, still, entry)
                for series_id, status, badge, episodes, length in entry["held"]:
                    if status == "queued":
                        assert (badge, episodes, length) == ("Queued", True, False), (width, entry)
                    else:
                        assert DOWNLOADING_RE.fullmatch(badge), (width, series_id, entry)
                        assert (episodes, length) == (False, False), (width, series_id, entry)
            states = [{row[0]: row[1] for row in entry["held"]} for entry in log]
            fourth = [now.get(FOURTH_SERIES_ID, "idle") for now in states]
            assert "running" in fourth and fourth[-1] == "idle", (width, fourth)
            assert "queued" in fourth[: fourth.index("running")], (width, fourth)


#: A page of dramas whose figures differ in width as a real library's do — two- and three-digit
#: episode counts, lengths with and without hours, two-digit hours too (the widest second line, in
#: Spanish: `104 episodios`, `10 h 25 min`), one TikTok gives neither for — as `(episodes, length
#: in seconds)`.
PHONE_FIGURES: list[tuple[int | None, int | None]] = [
    (3, 4743),
    (104, 37500),
    (60, 4743),
    (48, 3480),
    (30, 2460),
    (92, 7380),
    (None, None),
    (72, 5460),
    (64, 4920),
    (45, 3420),
    (90, 7080),
    (104, 6240),
    (58, 4140),
    (40, 2940),
    (36, 2640),
    (100, 6000),
    (24, 1500),
    (80, 6600),
    (12, 840),
    (66, 5100),
]
#: Every row of the page shown, as drawn: `[data-status, whether its buttons sit below its
#: figures, its height]` — the second line's first figure: its episodes, or its status cell where a
#: status hides them.
BUTTONS_JS = """() => [...document.querySelectorAll('#favorites-list > li')].map((row) => {
  const episodes = row.querySelector('.favorite-episodes');
  const shown = getComputedStyle(episodes).visibility !== 'hidden'
    && episodes.getClientRects().length > 0;
  const figures = (shown ? episodes : row.querySelector('.drama-status')).getBoundingClientRect();
  const buttons = row.querySelector('.drama-actions').getBoundingClientRect();
  const height = row.getBoundingClientRect().height;
  return [row.dataset.status, buttons.top >= figures.bottom - 1, height];
})"""
#: The phone and narrow-window widths `test_q` reads: 437 and 442 px hold a library card of 371 and
#: 376 px, where a Spanish two-digit-hours second line no longer fits beside the buttons.
PHONE_WIDTHS = (360, 390, 414, 437, 442)


def test_q_a_phone_s_rows_put_their_buttons_all_beside_their_figures_or_all_below(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(q) DramaFetch 5.0.0: in the narrow layout a row's second line holds its episodes, its
    length and its buttons, and on a phone some rows' figures left the buttons room beside them and
    others' did not: **Download** and **Open on TikTok** zig-zagged down the list, beside the
    figures in one row, on a line of their own in the next. A library card of 376 px or less puts
    them on a line of their own in every row. At 360, 390, 414, 437 and 442 px, in English and in
    Spanish (`LANGUAGE=es`), with figures of every width — a drama of 10 hours or more among them,
    whose Spanish second line went below at 437 px while every other row's sat beside, and whose
    row lost that line once Queued hid its length —, idle and while a job holds dramas of the page
    — one Downloading, three Queued, their status in the figures' place —, every row's buttons sit
    below its figures, or every row's beside them, the held rows' where the idle rows' sat, and
    every row keeps its height, within 1 px."""
    dramas: list[tuple[str, str, int | None]] = [
        (f"7712345678901241{n:03d}", f"Drama {n} of a long title", 40 + n) for n in range(45)
    ]
    for n, (episodes, _) in enumerate(PHONE_FIGURES):
        dramas[n] = (dramas[n][0], dramas[n][1], episodes)
    dramas[0] = (SECOND_SERIES_ID, "Drama 0 of a long title", 3)
    lengths = {
        dramas[n][0]: length for n, (_, length) in enumerate(PHONE_FIGURES) if length is not None
    }
    settings = {"delayMinS": 600, "delayMaxS": 600}  # the job pauses after its first episode
    for language in ("en", "es"):
        if language == "es":
            monkeypatch.setenv("LANGUAGE", "es")  # Chrome on Linux takes its UI language from it
        else:
            monkeypatch.delenv("LANGUAGE", raising=False)
        with (
            FakeTikTok() as server,
            ExtensionHarness(tmp_path / language, server.base_url, test_settings=settings) as ext,
        ):
            page = ext.page
            assert page.evaluate("() => document.documentElement.lang") == language
            ext.keep_library(*dramas, lengths=lengths)
            idle: dict[int, list[list[Any]]] = {}
            for width in PHONE_WIDTHS:
                page.set_viewport_size({"width": width, "height": 844})
                rows: list[list[Any]] = page.evaluate(BUTTONS_JS)
                assert len({below for _, below, _ in rows}) == 1, (language, "idle", width, rows)
                idle[width] = rows
            # a job holds dramas of the page: the first one downloading, three queued behind it
            page.set_viewport_size({"width": 1366, "height": 900})
            page.click(ext.row_button(SECOND_SERIES_ID, "download"))
            ext.wait_for(
                lambda page=page: page.locator("#progress-pause").is_visible(), 60, "no pause"
            )
            for series_id, _, _ in dramas[1:4]:
                page.click(f"#favorites-list li[data-series-id='{series_id}'] .pick input")
            page.click("#library-download")
            ext.wait_for(
                lambda page=page: (
                    page.locator("#favorites-list li[data-status='queued']").count() == 3
                ),
                10,
                "not queued",
            )
            for width in PHONE_WIDTHS:
                page.set_viewport_size({"width": width, "height": 844})
                rows = page.evaluate(BUTTONS_JS)
                assert [status for status, _, _ in rows[:5]] == [
                    "running",
                    "queued",
                    "queued",
                    "queued",
                    "idle",
                ], (language, width, rows)
                assert {below for _, below, _ in rows} == {idle[width][0][1]}, (
                    language,
                    width,
                    rows,
                )
                grown = [
                    (n, was[2], now[2])
                    for n, (was, now) in enumerate(zip(idle[width], rows, strict=True))
                    if abs(now[2] - was[2]) > 1
                ]
                assert grown == [], (language, width, grown)  # every row keeps its height


#: What `test_r` reads of the Spanish page: the selection count's width and text, the right edge
#: of the header's badge — of its margin box: every badge keeps 4 px of margin on its right — and
#: the header's inner right edge, the name's bottom and the section links' top.
SPANISH_JS = """() => {
  const header = document.querySelector('header.top');
  const style = getComputedStyle(header);
  const box = header.getBoundingClientRect();
  return {
    count: document.getElementById('favorites-selection').getBoundingClientRect().width,
    countText: document.getElementById('favorites-selection').textContent,
    badgeRight: document.getElementById('app-status').getBoundingClientRect().right
      + parseFloat(getComputedStyle(document.getElementById('app-status')).marginRight),
    innerRight: box.right - parseFloat(style.borderRightWidth) - parseFloat(style.paddingRight),
    nameBottom: header.querySelector('h1').getBoundingClientRect().bottom,
    linksTop: header.querySelector('nav.sections').getBoundingClientRect().top,
  };
}"""


def test_r_the_spanish_page_keeps_its_count_s_width_its_badge_right_and_its_links_below(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(r) DramaFetch 5.0.0's rules for Spanish's longer words, as Chromium draws them, the page in
    Spanish (`LANGUAGE=es`): the selection count keeps the width of a two-digit selection of
    four-digit episodes, so `0 seleccionados · 0 episodios` and **Select all shown** on a page of
    20 dramas of 50 to 69 episodes (`20 seleccionados · 1190 episodios`) take the same width — the
    bar wraps the same with either —, in the page's font, DejaVu Sans, Liberation Sans and a font
    drawn wider (letter-spacing); on a 316 px phone, idle, the header's badge, with no room
    beside the name, sits at the end of its own line, at the header's inner right edge, never at
    its left; at 650 px the section links take a line of their own under the name."""
    monkeypatch.setenv("LANGUAGE", "es")  # Chrome on Linux takes its UI language from it
    dramas = [(f"7712345678901242{n:03d}", f"Drama {n} of a long title", 50 + n) for n in range(45)]
    with (
        FakeTikTok() as server,
        ExtensionHarness(tmp_path, server.base_url) as ext,
    ):
        page = ext.page
        assert page.evaluate("() => document.documentElement.lang") == "es"
        page.set_viewport_size({"width": 1366, "height": 900})
        ext.keep_library(*dramas)
        none: dict[str, Any] = page.evaluate(SPANISH_JS)
        assert none["countText"] == "0 seleccionados · 0 episodios", none
        page.click("#favorites-select-all")
        page.wait_for_timeout(150)  # whatever the press drew, drawn
        twenty: dict[str, Any] = page.evaluate(SPANISH_JS)
        assert twenty["countText"] == "20 seleccionados · 1190 episodios", twenty
        assert abs(twenty["count"] - none["count"]) <= 0.5, (none, twenty)
        # whatever the font: CI's runner draws wider text than this sandbox, and a width held in
        # `em` held in one and not in the other (33 px more for `20 seleccionados · 1190 episodios`)
        for style in (
            "font-family: 'DejaVu Sans'",
            "font-family: 'Liberation Sans'",
            "letter-spacing: 0.08em",
        ):
            page.evaluate("(css) => { document.body.style.cssText = css; }", style)
            ticked: dict[str, Any] = page.evaluate(SPANISH_JS)
            page.click("#library-clear")
            cleared: dict[str, Any] = page.evaluate(SPANISH_JS)
            assert abs(ticked["count"] - cleared["count"]) <= 0.5, (style, cleared, ticked)
            page.click("#favorites-select-all")
            page.wait_for_timeout(150)
        page.evaluate("() => { document.body.style.cssText = ''; }")
        page.click("#library-clear")
        page.set_viewport_size({"width": 316, "height": 800})
        narrow: dict[str, Any] = page.evaluate(SPANISH_JS)
        assert abs(narrow["badgeRight"] - narrow["innerRight"]) <= 2, narrow
        page.set_viewport_size({"width": 650, "height": 800})
        links: dict[str, Any] = page.evaluate(SPANISH_JS)
        assert links["linksTop"] >= links["nameBottom"], links


#: Every age the connection line says, in time order — just now, 1 to 59 min, 1 to 23 h, 1 to 30
#: d, then 99, 100, 365 and 999 d —, each written into `#library-age` as `renderConnection`
#: writes it (chrome.i18n's own message), and after each, `[age, top, blank, whole, beside]`: the
#: first row's top; the blank between the age's text and the dot of the ` · ` after it, beyond the
#: space before that dot (Ranges over the text; null when that dot starts the next line); whether
#: the age's text kept one line; while the line is one line beside the heading, `[from its dot,
#: to Update from TikTok, its middle below the heading's]` (else null).
AGES_JS = """() => {
  const say = (key, n) => chrome.i18n.getMessage(key, [String(n)]);
  const ages = [chrome.i18n.getMessage('libraryAgeNow')];
  for (let n = 1; n < 60; n += 1) ages.push(say('libraryAgeMinutes', n));
  for (let n = 1; n < 24; n += 1) ages.push(say('libraryAgeHours', n));
  for (let n = 1; n <= 30; n += 1) ages.push(say('libraryAgeDays', n));
  for (const n of [99, 100, 365, 999]) ages.push(say('libraryAgeDays', n));
  const age = document.getElementById('library-age');
  const line = document.getElementById('library-connection');
  // the ` · ` after the age: the first text after it, outside anything hidden, holding the dot
  const walker = document.createTreeWalker(line, NodeFilter.SHOW_TEXT);
  let separator = null;
  for (let node = walker.nextNode(), after = false; node && !separator; node = walker.nextNode()) {
    if (age.contains(node)) after = true;
    else if (after && node.data.includes('·') && !node.parentElement.closest('[aria-hidden]'))
      separator = node;
  }
  const at = separator.data.indexOf('·');
  const range = (node, from, to) => {
    const r = document.createRange();
    r.setStart(node, from);
    r.setEnd(node, to);
    return r;
  };
  const text = document.querySelector('.connection-text');
  const dot = document.getElementById('library-dot');
  const heading = document.getElementById('favorites-heading');
  const button = document.getElementById('library-refresh');
  const row = document.querySelector('#favorites-list > li');
  const was = age.textContent;
  const out = ages.map((label) => {
    age.textContent = label;
    const own = document.createRange();
    own.selectNodeContents(age);
    const parts = [...own.getClientRects()];
    const last = parts[parts.length - 1];
    const sep = range(separator, at, at + 1).getBoundingClientRect();
    const space = range(separator, 0, at).getBoundingClientRect();
    const all = document.createRange();
    all.selectNodeContents(text);
    const box = all.getBoundingClientRect();
    const lines = new Set([...all.getClientRects()].map((r) => Math.round(r.top))).size;
    const h = heading.getBoundingClientRect();
    const beside = line.getBoundingClientRect().top < h.bottom && lines === 1
      ? [box.left - dot.getBoundingClientRect().right,
         button.getBoundingClientRect().left - box.right,
         (box.top + box.bottom) / 2 - (h.top + h.bottom) / 2]
      : null;
    // the words of the line's last line (a space parts two; a no-break space joins them)
    const tops = [];
    const words = document.createTreeWalker(text, NodeFilter.SHOW_TEXT);
    for (let node = words.nextNode(); node; node = words.nextNode()) {
      for (const word of node.data.matchAll(/[^ ]+/g)) {
        const rects = range(node, word.index, word.index + word[0].length).getClientRects();
        if (rects.length) tops.push(Math.round(rects[rects.length - 1].top));
      }
    }
    const lastTop = Math.max(...tops);
    const alone = lines > 1 && tops.filter((top) => top === lastTop).length === 1;
    return [label, row.getBoundingClientRect().top,
            Math.abs(sep.top - last.top) < 2 ? sep.left - last.right - space.width : null,
            new Set(parts.map((r) => Math.round(r.top))).size === 1, beside, alone];
  });
  age.textContent = was;
  return out;
}"""


def test_s_the_connection_line_s_age_never_moves_the_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(s) DramaFetch 5.0.0: the connection line's age (`3 min ago`), written again whenever the
    library is drawn — a **Download**, **Clear selection**, a drama starting or ending — and every
    30 s, changes width as the minutes go by (`3 min ago` to `4 min ago`, `just now` to `1 min
    ago`, `59 min ago` to `1 h ago`), and at some widths the line then took one more line or one
    less: the head grew or shrank and every row of the list moved under the pointer; a room as wide
    as the widest age, kept in the age's place, then left a blank of up to 60 px in the middle of
    the sentence (`hace 2 min` and 44 px before `· TikTok cuenta 45 dramas`). At every 16 px from
    320 to 1920 px, in English and in Spanish (`LANGUAGE=es`), every age the line says in time
    order leaves the first row where it was, within 0.5 px; its ` · ` follows it at one space, on
    its line (no blank, no line starting with the dot), and no line's end cuts it in two; where the
    line is one line beside the heading, its text starts 8 px after its dot, ends 14 px before
    **Update from TikTok** and has its middle on the heading's, within 0.6 px (1 px for the
    middle); and where the line wraps, its last line never holds one word alone (`dramas` under
    `… TikTok counts 45`, at 53 of 406 widths in English before `text-wrap: pretty`)."""
    dramas = [(f"7712345678901243{n:03d}", f"Drama {n} of a long title", 40 + n) for n in range(45)]
    for language in ("en", "es"):
        if language == "es":
            monkeypatch.setenv("LANGUAGE", "es")  # Chrome on Linux takes its UI language from it
        else:
            monkeypatch.delenv("LANGUAGE", raising=False)
        with (
            FakeTikTok() as server,
            ExtensionHarness(tmp_path / language, server.base_url) as ext,
        ):
            page = ext.page
            assert page.evaluate("() => document.documentElement.lang") == language
            ext.keep_library(*dramas)
            for width in range(320, 1921, 16):
                page.set_viewport_size({"width": width, "height": 800})
                page.evaluate("() => window.scrollTo(0, 0)")
                ages: list[list[Any]] = page.evaluate(AGES_JS)
                moved = [
                    (earlier[0], later[0], round(later[1] - earlier[1], 2))
                    for earlier, later in itertools.pairwise(ages)
                    if abs(later[1] - earlier[1]) > 0.5
                ]
                assert moved == [], (language, width, moved)
                # the ` · ` right after the age, at one space, on its line: no blank in the sentence
                blanks = [
                    (age, blank)
                    for age, _, blank, _, _, _ in ages
                    if blank is None or abs(blank) > 0.5
                ]
                assert blanks == [], (language, width, blanks)
                assert [age for age, _, _, whole, *_ in ages if not whole] == [], (language, width)
                off = [
                    (age, [round(x, 2) for x in beside])
                    for age, _, _, _, beside, _ in ages
                    if beside is not None
                    and (
                        abs(beside[0] - 8) > 0.6 or abs(beside[1] - 14) > 0.6 or abs(beside[2]) > 1
                    )
                ]
                assert off == [], (language, width, off)
                # no word alone on the line's last line
                assert [age for age, *_, alone in ages if alone] == [], (language, width)


def test_the_spanish_ui_shows_every_outcome_in_spanish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Chrome in Spanish: done, an episode found encrypted, a locked one with its lock hints in its
    row, the series rest, the list's warnings in the drama's **Done** entry, episodes already on
    disk, the remembered DRM verdict, the complete skip with its hint, a 429 with its stop,
    cooldown and not-started series, the episodes a job did not download shown apart with their
    retry button, the report of them saved (its line and button), the report setting and the
    pacing line of the settings — all on screen in Spanish, the status codes in the badges'
    titles; the texts the journal of finished jobs keeps stay English."""
    monkeypatch.setenv("LANGUAGE", "es")  # Chrome on Linux takes its UI language from it
    drm = frozenset({(SERIES_ID, 2)})
    settings = {"restMinS": 1.5, "restMaxS": 2}  # the series rest long enough to be read
    with (
        FakeTikTok(drm_media=drm) as server,
        ExtensionHarness(tmp_path, server.base_url, test_settings=settings) as ext,
    ):
        page = ext.page
        assert page.evaluate("() => document.documentElement.lang") == "es"
        assert page.locator("#app-status").text_content() == "en espera"
        seen: list[str] = []

        # a batch: E01, E03, E04 downloaded, E02 encrypted, E05 locked; the rest; the second series
        pauses = _run(ext, f"{MAIN_LINK}\n{SECOND_LINK}", watch_pauses=True)
        # the series rest, in Spanish, its length and the time left counted down (2.0.0)
        rest = re.compile(r"Descanso de \d+ s antes del siguiente drama — tiempo restante: \d+ s")
        assert any(rest.fullmatch(text) for text in pauses), pauses
        seen += pauses
        badges = _badges(ext, SERIES_ID)
        assert {code for _, code, _ in badges.values()} <= STATUSES
        texts = _engine_texts(ext)
        # the episodes each drama has (5.0.0: a line of its Done entry, no row of its own)
        assert "E01, E03–E04 descargados" in texts, texts  # noqa: RUF001
        assert "E01–E03 descargados" in texts, texts  # noqa: RUF001
        assert any("protegido con DRM (pistas cifradas)" in text for text in texts)
        assert any(text.startswith(f"{SERIES_NAME}: incompleta: ") for text in texts)
        assert any(text.startswith(f"{SECOND_SERIES_NAME}: completa: 3 de 3") for text in texts)
        seen += texts
        # the list's warnings in the drama's Done entry (what See episodes' list showed until 5.0.0)
        warnings = _contents(ext, f"#report-lines tr.series-warning[data-series-id='{SERIES_ID}']")
        assert "1 episodio parece bloqueado" in warnings, warnings
        # the encrypted episode is the one the job did not download: apart, under its heading,
        # with the retry button
        assert page.locator("#failed-heading").inner_text() == "No se descargaron (1)"
        assert page.locator("#retry-button").inner_text() == (
            "Reintentar los episodios que no se descargaron (1)"
        )
        assert badges[2][1] == "failed-unavailable"
        assert "protegido con DRM (pistas cifradas)" in badges[2][2]
        # the locked episode: skipped, its lock hints in Spanish (the payload's own words aside)
        assert badges[5][:2] == ("bloqueado, omitido", "skipped-locked")
        assert badges[5][2].startswith("parece bloqueado: ")
        assert "sin dirección de reproducción" in badges[5][2]
        assert page.locator("#report-lines tr.failed").count() == 1
        failed_row = f"tr.failed[data-series-id='{SERIES_ID}'][data-number='2']"
        assert page.locator(f"#report-lines {failed_row}").count() == 1
        # the report of it, saved at the job's end (the setting is on by default), in Spanish
        report_line = page.locator("#failed-report")
        ext.wait_for(report_line.is_visible, 10, "no report line")
        assert report_line.inner_text().startswith("Informe guardado: ")
        assert report_line.inner_text().endswith(".json")
        assert page.locator("#report-button").inner_text() == "Guardar el informe"
        assert page.locator("label[for=setting-report]").text_content() == (
            "Guardar un informe de los episodios que no se descargaron"
        )
        entry = ext.journal()[0]  # the journal keeps the engine's English
        main, _second = entry["series"]
        rows = {row["number"]: row for row in main["rows"]}
        assert rows[2]["message"] == DRM_MESSAGE
        assert main["line"].startswith("incomplete: ")

        # again: on disk, the DRM verdict remembered (its advice names the checkbox), locked;
        # the second series skipped as complete
        _run(ext, f"{MAIN_LINK}\n{SECOND_LINK}")
        texts = _engine_texts(ext)
        # the checkbox the advice names, folded under Options for the next paste (5.0.0)
        include_locked = page.locator("label:has(#include-locked) span").text_content()
        assert include_locked
        assert any(f"marca “{include_locked}”" in text for text in texts), texts
        assert any(
            text.startswith(f"{SERIES_NAME}: completa: 3 de 5 (3 ya en disco)") for text in texts
        )
        assert any(
            text.startswith(f"{SECOND_SERIES_NAME}: completa, nada que hacer: ") for text in texts
        )
        seen += texts
        main, _second = ext.journal()[0]["series"]
        assert {row["number"]: row for row in main["rows"]}[2]["message"] == DRM_REMEMBERED_MESSAGE

        # a third time: the complete skip with its hint, pointing at the recheck checkbox
        _run(ext, MAIN_LINK)
        recheck = page.locator("label:has(#recheck) span").text_content()
        assert recheck
        lines = _attributes(ext, "#report-lines > li", "title")
        assert any(
            line.startswith(f"{SERIES_NAME}: completa, nada que hacer: ")
            and line.endswith(f"marca “{recheck}”")
            for line in lines
        ), lines
        assert ext.journal()[0]["series"][0]["line"].endswith("--recheck looks again")
        seen += _engine_texts(ext)

        # the settings' pacing line, in Spanish too
        seen += _texts(ext, "#pacing-line")

        # a 429 from the video server: the stop, the rest stopped, the next series not started,
        # the cooldown banner
        with FakeTikTok(cdn_rate_limit=True) as limited:
            ext.save_test_settings({**ext.settings, "baseUrl": limited.base_url})
            _run(ext, f"{THIRD_LINK}\n{MAIN_LINK}")
            ext.wait_for(lambda: page.locator("#cooldown-banner").is_visible(), 10, "no banner")
            badges = _badges(ext, THIRD_SERIES_ID)
            assert badges[1][:2] == ("limitado por TikTok", "failed-rate-limited")
            assert badges[2][:2] == ("detenido", "failed-rate-limited")
            assert badges[2][2].startswith("detenido: episodio 1 (limitado por TikTok): ")
            assert page.locator("#failed-heading").inner_text() == "No se descargaron (2)"
            texts = _engine_texts(ext)
            assert any("no iniciada" in text for text in texts)
            banner = page.locator("#cooldown-text").inner_text()
            assert banner.startswith("TikTok rechazó una solicitud a las ")
            # its countdown in minutes and seconds (2.0.0), ticking every second
            left = page.locator("#cooldown-left").inner_text()
            assert re.fullmatch(
                r"Tiempo restante: \d+ min \d{2} s — nada contacta a TikTok hasta entonces\.", left
            )
            seen.append(left)
            assert "la extensión no tiene forma de levantarla antes de tiempo" in banner
            seen += texts
            assert ext.cooldown() is not None
            assert len(limited.media_requests) == 1

        _assert_spanish(seen)
