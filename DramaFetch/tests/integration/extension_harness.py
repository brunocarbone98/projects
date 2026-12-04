"""Drive the DramaFetch Chrome extension in a real Chromium against the fake TikTok server.

`ExtensionHarness` copies the extension's runtime files (`manifest.json`, `_locales`, `icons`,
`src`) to a temporary directory and adds, to that COPY's manifest only, the two things the shipped
manifest must never have: `"dramafetch_test": true` (test overrides are honoured only then) and
the host permission `http://127.0.0.1/*` (the fake server). It writes `Default/Preferences` with
the download directory (and any `preferences` a scenario passes: third-party cookies blocked, say)
before launch, launches Chromium (`DRAMAFETCH_CHROMIUM` or
`/opt/pw-browsers/chromium`) headless with `--disable-extensions-except` / `--load-extension`,
resets Playwright's download interception with a CDP `Browser.setDownloadBehavior {"behavior":
"default"}` (so `chrome.downloads` saves under the real relative names), opens the extension's
app page under the id Chrome derives from the copy's path (`unpacked_extension_id`), waits until
that page sees the extension's service worker activated and saves the test settings (the fake
TikTok's base URL, pauses near 0) through the page's test-mode panel. `page.wait_for_function`
with a string predicate is blocked by the extension page's CSP, so the harness polls from Python.

A series starts downloading the way the owner starts it (DramaFetch 1.7.0, the owner's decision of
2026-11-20): a REAL paste into the box (`paste`: the text on the browser's clipboard, then Ctrl+V —
Chromium fires the box's own trusted `paste` event with the clipboard's `text/plain`; no button),
or a library row's **Download** (`download_row`, over a library `keep_library` put in place as a
listing of the favorites would have kept it). Since DramaFetch 5.0.0 (the owner's decision of
2026-11-30) there is no **See episodes**: no episode list to pick from, and every download keeps
what is on disk. The episodes a job did not download are retried with the **Did not download**
box's **Retry** (`#retry-button`, `_run`) or an alert's.

Element ids it relies on: `#links`, `#paste-options` (DramaFetch 5.0.0: the `<details>` **Options
for the next paste** that holds `#include-locked` and `#recheck` — `paste_and_wait` unfolds it
before it ticks one, `open_paste_options`), `#input-status`,
`#app-status` (`data-state` idle|running, `data-finished` = finished jobs), `#test-settings`,
`#test-settings-save`, `#test-settings-status`, `#cooldown-banner`, **Downloading now**
(`#progress-card`, hidden while nothing runs: `#progress-current`, `#progress-count`,
`#progress-last` with the `data-number` of the episode saved last, `#progress-pause`,
`#stop-button`), `#report-lines` (DramaFetch 5.0.0's **Done** list: one
`li[data-series-id][data-status]` per drama, its class `complete` or `incomplete` and its `title`
the drama's report line, the line's details in its `.done-note`; unfolded, its rows — the list's
`tr.series-warning`, then `tr[data-number][data-status]` with a `.badge` and a `td.message`: the
episodes that did not download, class `failed`, then the locked ones, class `locked` — and its
`.done-summary`), `#failed-block` (the compact **Did not download** box), `#failed-heading`,
`#failed-auto`, `#retry-button`, `#report-button`,
`#failed-report`, `#queue-card` and `#queue-list` (the **Waiting** card: one
`li[data-kind][data-series-id]` per drama still to run), `#settings-card`, `#setting-report`,
`#setting-auto-retry` (`turn_off_auto_retry` / `turn_on_auto_retry`), `#settings-save`,
`#settings-status`, the library
(`#favorites-card`, `#favorites-count`, `#favorites-filter`, `#favorites-select-all`,
`#favorites-status`, `#favorites-list` with one `li[data-series-id]` per drama of the page it shows
(DramaFetch 5.0.0: a compact list, 20 dramas a page — no cover, no card) — its `data-status`
(`queued` while a download job of it waits, `running` while one downloads it, else `idle`:
DramaFetch 3.0.0 shows no lasting status), the `.favorite-status` badge and the
`progress.drama-progress` bar it shows only then, in a `.drama-status` cell of their own (5.0.0:
in the figures' place), its `.favorite-title`, `.favorite-episodes`,
`.favorite-length`, its tick and its `[data-action]` buttons: `download`, `open` —, the pager
(`#library-prev`, `#library-page` — the rows of the page and how many match,
`library_page_line` —, `#library-next`), `#library-total`, `#library-download`,
`#library-refresh`) and the popup's
`#popup-favorites` / `#popup-favorites-hint` / `#popup-library`. The finished jobs it reads from the
app page's test-mode journal (`globalThis.dramafetchJournal`, most recent first: DramaFetch 2.0.0
stores no history, and the journal lives in that page's memory only — a reloaded or reopened page
starts an empty one); storage keys it reads: `cooldown`, `series:<id>` (DramaFetch's records of a
series: `episode_records`), `pacing`, `favoritesLibrary`, and in `chrome.storage.session`
`favoritesTemplate:<tab id>`. A cookie value is never printed, logged or asserted on.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import time
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from playwright.sync_api import BrowserContext, Page, Playwright

EXTENSION_DIR = Path(__file__).resolve().parents[2] / "extension"
RUNTIME_PARTS = ("manifest.json", "_locales", "icons", "src")
CHROMIUM = Path(os.environ.get("DRAMAFETCH_CHROMIUM") or "/opt/pw-browsers/chromium")
TEST_HOST_PERMISSION = "http://127.0.0.1/*"
APP_PATH = "src/app/app.html"
#: Test pacing: no pause between episodes, a short (announced) rest between series and jobs. The
#: long break keeps its defaults: it is due only every 100 attempts, and a shorter
#: `longRestMinS` would make every gap an "idle break" that resets the failure streak.
#: `existenceRateLimitS: 0`: a job's first look at Chrome's downloads does not wait out Chrome's
#: 10 s between two file-existence checks — no scenario deletes a file but the one that sets it
#: back to 10.
TEST_PACING: dict[str, float] = {
    "delayMinS": 0,
    "delayMaxS": 0,
    "restMinS": 0.2,
    "restMaxS": 0.3,
    "pageDelayS": 0,
    "discoveryTimeoutS": 15,
    "activateAfterS": 2,
    "detailGraceS": 0.5,
    "existenceDelayMs": 150,
    "existenceRateLimitS": 0,
}
POLL_S = 0.1
JOB_TIMEOUT_S = 90.0
#: How many dramas a page of the library's list shows (DramaFetch 5.0.0: the extension's
#: `lib/library.LIBRARY_PAGE_SIZE`).
LIBRARY_PAGE_SIZE = 20


def library_page_line(first: int, last: int, count: int) -> str:
    """The library's pager line as the English page writes it (`libraryPage`, DramaFetch 5.0.0):
    the first and last rows of the page shown, and how many dramas the search matches."""
    return f"{first}–{last} of {count}"  # noqa: RUF001 - the en dash is the page's own


def done_rows(
    page: Page, series_id: str | None = None, kind: str = "failed"
) -> list[tuple[str, str]]:
    """The episode rows of the **Done** list (DramaFetch 5.0.0: each drama's entry holds them,
    unfolded) as `(number, status)`, in order — of one drama, or (None) of every drama in the
    list's order: `kind` `failed`, the episodes that did not download, what the **Did not
    download** box's **Retry** takes (the failed table's rows until 5.0.0); `locked`, the locked
    ones, muted. Read whether the entry is unfolded or not (attributes, never what is drawn)."""
    scope = "#report-lines li"
    if series_id is not None:
        scope += f"[data-series-id='{series_id}']"
    rows = page.locator(f"{scope} tr.{kind}[data-number]")
    return [
        (str(row.get_attribute("data-number")), str(row.get_attribute("data-status")))
        for row in rows.all()
    ]


def done_lines(page: Page) -> list[tuple[str, str]]:
    """The **Done** list's entries, oldest first, as `(class, tooltip)`: `complete` or
    `incomplete`, and the drama's report line, `<name>: <line>` — what the report lines under the
    progress card read until DramaFetch 5.0.0, one per drama now (a later run replaces its
    drama's)."""
    return [
        (str(item.get_attribute("class")), str(item.get_attribute("title")))
        for item in page.locator("#report-lines > li").all()
    ]


#: How long the extension's service worker may take to be registered and activated.
WORKER_TIMEOUT_S = 30.0
#: What the app page sees of the extension's service worker — the active worker's script URL and
#: state, or null: `navigator.serviceWorker` keeps it whether the worker runs or is idle-stopped.
ACTIVE_WORKER_JS = """async () => {
  const active = (await navigator.serviceWorker.getRegistration())?.active;
  return active ? [active.scriptURL, active.state] : null;
}"""
#: An extension id is hex written with the letters a-p.
_ID_ALPHABET = str.maketrans("0123456789abcdef", "abcdefghijklmnop")


def make_test_copy(target: Path, *, drop_permissions: tuple[str, ...] = ()) -> Path:
    """Copy the extension's runtime files to `target` and mark the COPY as the test build.
    `drop_permissions` leaves those permissions out of the COPY's manifest: without
    `unlimitedStorage` Chrome holds `chrome.storage.local` to its 10 MB quota again — the one
    refused write a sandbox can make Chrome itself produce."""
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for part in RUNTIME_PARTS:
        source = EXTENSION_DIR / part
        if source.is_dir():
            shutil.copytree(source, target / part)
        else:
            shutil.copy2(source, target / part)
    manifest_path = target / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["dramafetch_test"] = True
    manifest["host_permissions"] = [*manifest["host_permissions"], TEST_HOST_PERMISSION]
    missing = [name for name in drop_permissions if name not in manifest["permissions"]]
    assert not missing, f"the manifest has no permission {missing} to leave out"
    manifest["permissions"] = [
        name for name in manifest["permissions"] if name not in drop_permissions
    ]
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return target


def unpacked_extension_id(directory: Path) -> str:
    """The id Chrome gives the unpacked extension loaded from `directory`: the first 16 bytes of a
    SHA-256, in hex written with the letters a-p. A manifest `key` wins (`ComputeExtensionID`
    hashes the decoded public key); otherwise `--load-extension` makes the path absolute
    (`base::MakeAbsoluteFilePath`: `realpath()` on POSIX, `_wfullpath()` on Windows) and
    `crx_file::id_util::GenerateIdForPath` hashes the path's native bytes (UTF-16-LE on Windows,
    the drive letter upper-cased).

    Known before the launch, so the harness never waits for Playwright's "serviceworker" event: the
    sync API can dispatch that event between a read of `context.service_workers` and the moment
    `wait_for_event` starts listening, and the wait then times out while the worker runs.
    """
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if isinstance(manifest.get("key"), str):
        data = base64.b64decode(manifest["key"])
    elif os.name == "nt":
        path = os.path.abspath(directory)  # noqa: PTH100 - GetFullPathNameW, as _wfullpath()
        data = (path[:1].upper() + path[1:] if path[1:2] == ":" else path).encode("utf-16-le")
    else:
        data = os.fsencode(directory.resolve())
    return hashlib.sha256(data).hexdigest()[:32].translate(_ID_ALPHABET)


class ExtensionHarness:
    """`with ExtensionHarness(tmp_path, server.base_url) as ext: ext.paste_and_wait(...)`."""

    def __init__(
        self,
        tmp_path: Path,
        base_url: str,
        *,
        test_settings: dict[str, Any] | None = None,
        profile: Path | None = None,
        preferences: dict[str, Any] | None = None,
        drop_permissions: tuple[str, ...] = (),
    ) -> None:
        """`preferences`: more top-level keys of the profile's `Default/Preferences`, written with
        the download directory before the first launch (e.g. `{"profile": {"cookie_controls_mode":
        1, "block_third_party_cookies": True}}`: third-party cookies blocked). `drop_permissions`:
        permissions left out of the test copy's manifest (`make_test_copy`). A second harness over
        the same `tmp_path` is the same extension (the id comes from the copy's path) with the
        same profile: what the first stored is there."""
        self.tmp_path = tmp_path
        self.base_url = base_url
        self.extension_dir = make_test_copy(
            tmp_path / "extension", drop_permissions=drop_permissions
        )
        self.profile = profile or tmp_path / "profile"
        self.downloads = tmp_path / "downloads"
        self.preferences: dict[str, Any] = dict(preferences or {})
        self.settings: dict[str, Any] = {
            "baseUrl": base_url,
            **TEST_PACING,
            **(test_settings or {}),
        }
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self.extension_id = ""

    # -- lifecycle -----------------------------------------------------------------------------

    def __enter__(self) -> ExtensionHarness:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import sync_playwright

        self.downloads.mkdir(parents=True, exist_ok=True)
        default = self.profile / "Default"
        default.mkdir(parents=True, exist_ok=True)
        preferences = default / "Preferences"
        if not preferences.exists():
            preferences.write_text(
                json.dumps(
                    {
                        **self.preferences,
                        "download": {
                            "default_directory": str(self.downloads),
                            "prompt_for_download": False,
                            "directory_upgrade": True,
                        },
                    }
                ),
                encoding="utf-8",
            )
        self._playwright = sync_playwright().start()
        try:
            self._context = self._playwright.chromium.launch_persistent_context(
                str(self.profile),
                executable_path=str(CHROMIUM),
                headless=True,
                accept_downloads=False,
                args=[
                    f"--disable-extensions-except={self.extension_dir}",
                    f"--load-extension={self.extension_dir}",
                ],
            )
            # from the path, never from a "serviceworker" event (see `unpacked_extension_id`)
            self.extension_id = unpacked_extension_id(self.extension_dir)
            page = self._context.new_page()
            cdp = self._context.new_cdp_session(page)
            cdp.send("Browser.setDownloadBehavior", {"behavior": "default"})
            try:
                page.goto(self.app_url)
            except PlaywrightError as error:
                if "ERR_BLOCKED_BY_CLIENT" not in error.message:
                    raise  # a timeout or a crash, not a question of the id
                # what Playwright saw tells a wrong id (another one listed) from no extension at all
                seen = [worker.url for worker in self._context.service_workers]
                reason = error.message.partition("\n")[0]  # the call log stays in the chain
                raise AssertionError(
                    f"the extension's app page did not open ({reason}): Chrome did not "
                    f"load the extension from {self.extension_dir}, or gave it another id than "
                    f"{self.extension_id}; service workers Playwright saw: {seen or 'none'}"
                ) from error
            self._page = page
            self._wait_for_active_worker()
            self.wait_for(
                lambda: self.page.locator("#app-status").get_attribute("data-state") == "idle"
            )
            self.save_test_settings(self.settings)
        except BaseException:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._context is not None:
            self._context.close()
            self._context = None
        if self._playwright is not None:
            self._playwright.stop()
            self._playwright = None

    # -- access --------------------------------------------------------------------------------

    @property
    def app_url(self) -> str:
        return f"chrome-extension://{self.extension_id}/{APP_PATH}"

    @property
    def page(self) -> Page:
        assert self._page is not None, "the harness is not running"
        return self._page

    @property
    def context(self) -> BrowserContext:
        assert self._context is not None, "the harness is not running"
        return self._context

    def wait_for(self, predicate: Any, timeout_s: float = JOB_TIMEOUT_S, message: str = "") -> None:
        """Poll `predicate()` from Python (the page's CSP blocks string predicates)."""
        deadline = time.monotonic() + timeout_s
        while not predicate():
            if time.monotonic() > deadline:
                raise AssertionError(message or "timed out waiting for the extension")
            time.sleep(POLL_S)

    def _wait_for_active_worker(self) -> None:
        """Wait until the app page sees the extension's service worker registered and activated —
        a state, kept while the worker sleeps, so it cannot be missed the way an event can. A
        worker whose script throws never gets there (Playwright still lists it), and the scenario
        fails here, saying what the page sees."""
        manifest = json.loads((self.extension_dir / "manifest.json").read_text(encoding="utf-8"))
        worker = manifest["background"]["service_worker"]
        script = f"chrome-extension://{self.extension_id}/{worker}"
        deadline = time.monotonic() + WORKER_TIMEOUT_S
        while (active := self.page.evaluate(ACTIVE_WORKER_JS)) != [script, "activated"]:
            if time.monotonic() > deadline:
                raise AssertionError(
                    f"the extension's service worker is not active after {WORKER_TIMEOUT_S:g} s: "
                    f"expected {script} activated, the app page sees {active!r}"
                )
            time.sleep(POLL_S)

    def storage(self, keys: str | list[str] | None = None) -> dict[str, Any]:
        """`chrome.storage.local.get(keys)` of the extension (never a cookie: it stores none)."""
        result: dict[str, Any] = self.page.evaluate(
            "(keys) => chrome.storage.local.get(keys)", keys
        )
        return result

    def journal(self, page: Page | None = None) -> list[dict[str, Any]]:
        """The finished jobs of the app page (`page`, else the harness's own), the most recent
        first: its test-mode journal (`globalThis.dramafetchJournal` — DramaFetch 2.0.0 took the
        stored history away), each entry in the shape the history's had (`kind`, `label`,
        `started_at`, `finished_at`, `error`, `stopped`, `refreshes`, `pauses`, `series` with each
        series' rows, a listing's `favorites`), the jobs a stop took out of the queue included (`not
        started: …`). In that page's memory only: a reloaded or
        reopened page starts with an empty one."""
        found = (page or self.page).evaluate("() => globalThis.dramafetchJournal ?? []")
        assert isinstance(found, list)
        return found

    def series_state(self, series_id: str) -> dict[str, Any] | None:
        key = f"series:{series_id}"
        state = self.storage(key).get(key)
        return state if isinstance(state, dict) else None

    def episode_records(self, series_id: str) -> dict[int, dict[str, Any]]:
        """DramaFetch's records of a series' episodes (`series:<id>` → `episodes`) by episode
        number — `status`, `path`, `message`, `updated_at`, `download_id` —; empty without any."""
        state = self.series_state(series_id)
        episodes = state.get("episodes") if state is not None else None
        if not isinstance(episodes, dict):
            return {}
        return {int(number): entry for number, entry in episodes.items() if isinstance(entry, dict)}

    def wait_for_records(
        self, series_id: str, statuses: dict[int, str], timeout_s: float = 10
    ) -> dict[int, dict[str, Any]]:
        """Wait until DramaFetch's records of `series_id` hold exactly `statuses` (episode number →
        status) — what a job wrote of the drama, the one signal of it that outlives the job since
        DramaFetch 3.0.0 (a library row shows nothing once no job holds its drama) —; the
        records."""

        def recorded() -> dict[int, str]:
            return {
                n: str(entry.get("status")) for n, entry in self.episode_records(series_id).items()
            }

        try:
            self.wait_for(lambda: recorded() == statuses, timeout_s)
        except AssertionError:
            raise AssertionError(
                f"the records of {series_id} are not {statuses}: they are {recorded()}"
            ) from None
        return self.episode_records(series_id)

    def cooldown(self) -> dict[str, Any] | None:
        record = self.storage("cooldown").get("cooldown")
        return record if isinstance(record, dict) else None

    def finished_jobs(self) -> int:
        return int(self.page.locator("#app-status").get_attribute("data-finished") or "0")

    def idle(self) -> bool:
        return self.page.locator("#app-status").get_attribute("data-state") == "idle"

    def tab_urls(self) -> list[str]:
        """Every open tab's URL as `chrome.tabs.query` sees it: Playwright's `context.pages` never
        lists the tabs the extension opens itself (`chrome.tabs.create`: the discovery's tab)."""
        urls: list[str] = self.page.evaluate(
            "async () => (await chrome.tabs.query({}))"
            ".map((tab) => tab.url || tab.pendingUrl || '')"
        )
        return urls

    def watch_tabs(self) -> None:
        """Start recording every tab opened from now on (`chrome.tabs.onCreated`, in the app page);
        `opened_tabs()` reads them. Playwright's own `page` events miss the extension's tabs."""
        self.page.evaluate(
            "() => { if (globalThis.__openedTabs) return; globalThis.__openedTabs = [];"
            " chrome.tabs.onCreated.addListener((tab) =>"
            " globalThis.__openedTabs.push(tab.pendingUrl || tab.url || '')); }"
        )

    def opened_tabs(self) -> list[str]:
        """The tabs opened since `watch_tabs()`, by their first URL (`about:blank` for the
        discovery's tab, which navigates to the series afterwards)."""
        opened: list[str] = self.page.evaluate("() => globalThis.__openedTabs ?? []")
        return opened

    # -- actions -------------------------------------------------------------------------------

    def save_test_settings(self, settings: dict[str, Any]) -> None:
        page = self.page
        page.fill("#test-settings", json.dumps(settings))
        page.click("#test-settings-save")
        self.wait_for(
            lambda: (page.locator("#test-settings-status").text_content() or "").startswith(
                "saved"
            ),
            10,
            "the test settings were not saved",
        )

    def _switch(self, checkbox: str, key: str, *, on: bool) -> None:
        """**Settings** → tick (`on`) or untick the checkbox `checkbox`, the other way until now →
        **Save settings**, waited for until the stored settings hold `key` so and the page says
        so; the card is folded again."""
        page = self.page
        page.click("#settings-card > summary")
        assert page.locator(checkbox).is_checked() is not on  # the other way until now
        page.set_checked(checkbox, on)
        page.click("#settings-save")

        def saved() -> bool:
            stored = self.storage("settings").get("settings")
            return (
                isinstance(stored, dict)
                and stored.get(key) is on
                and page.locator("#settings-status").text_content() == "Settings saved."
            )

        self.wait_for(saved, 10, f"the settings were not saved with {key} {'on' if on else 'off'}")
        page.click("#settings-card > summary")

    def turn_off_auto_retry(self) -> None:
        """**Settings** → untick **Retry on its own what did not download** (on by default since
        DramaFetch 1.8.0) → **Save settings**, waited for until the page says so and the stored
        settings hold it; the card is folded again. A scenario that proves the manual **Retry**
        after a plain failure does this first: with the setting on, DramaFetch would queue that
        retry itself."""
        self._switch("#setting-auto-retry", "autoRetry", on=False)

    def turn_on_auto_retry(self) -> None:
        """**Settings** → tick **Retry on its own what did not download** again (after
        `turn_off_auto_retry`) → **Save settings**, waited for the same way: from then on a
        download job — the tab's own **Retry** too — queues its one automatic retry again."""
        self._switch("#setting-auto-retry", "autoRetry", on=True)

    def reopen_app(self) -> Page:
        """Open the app page in a new tab (the test closed the old one) and make it `page`, once
        it is idle; the test settings are in storage already."""
        page = self.context.new_page()
        page.goto(self.app_url)
        self._page = page
        self.wait_for(
            lambda: page.locator("#app-status").get_attribute("data-state") == "idle",
            20,
            "the reopened app page did not start",
        )
        return page

    def add_session_cookie(
        self, value: str, *, same_site: Literal["Lax", "Strict"] | None = None
    ) -> None:
        """A `sessionid` cookie for the fake TikTok (the value is never printed or asserted on);
        `same_site` sets its SameSite attribute (Chrome's default, Lax, without one)."""
        # Playwright types it with its private SetCookieParam
        cookie: Any = {"name": "sessionid", "value": value, "url": self.base_url}
        if same_site is not None:
            cookie["sameSite"] = same_site
        self.context.add_cookies([cookie])

    def session_rules(self) -> list[dict[str, Any]]:
        """The extension's declarativeNetRequest session rules, as Chrome holds them."""
        rules: list[dict[str, Any]] = self.page.evaluate(
            "() => chrome.declarativeNetRequest.getSessionRules()"
        )
        return rules

    def _after(self, start: Callable[[], None], what: str, timeout_s: float) -> dict[str, Any]:
        """`start()` — a click, a paste —, then wait until the job it queued has ended and nothing
        runs; that job's journal entry."""
        before = self.finished_jobs()
        start()
        self.wait_for(
            lambda: self.finished_jobs() > before and self.idle(),
            timeout_s,
            f"the job of {what} did not finish",
        )
        journal = self.journal()
        assert journal, "the finished job left no journal entry"
        return journal[0]

    def _run(self, click: str, timeout_s: float) -> dict[str, Any]:
        return self._after(lambda: self.page.click(click), click, timeout_s)

    def paste(self, text: str) -> None:
        """A real paste of `text` into the box, as the owner pastes: the text on the browser's
        clipboard (written from the app page, `navigator.clipboard.writeText`), the box focused,
        Ctrl+V (Cmd+V on macOS) — Chromium fires the box's own `paste` event, trusted, with the
        clipboard's `text/plain`. What the page makes of it is the page's: a download queued at
        once (the box emptied), or — a line it refuses, a cooldown, a refused write — the text
        left in the box with the reason on the status line. Does not wait for anything."""
        page = self.page
        page.evaluate("(text) => navigator.clipboard.writeText(text)", text)
        page.focus("#links")
        page.keyboard.press("ControlOrMeta+V")

    def paste_and_wait(
        self,
        links: str,
        *,
        include_locked: bool = False,
        recheck: bool = False,
        timeout_s: float = JOB_TIMEOUT_S,
    ) -> dict[str, Any]:
        """The box's checkboxes ticked first when asked (they count for that paste, then clear;
        since DramaFetch 5.0.0 folded under **Options for the next paste**, unfolded first), then
        `links` pasted (`paste`): the download of every series they name — ONE batch job, what
        **Download all** made until 1.7.0, no button pressed —, waited for; its journal entry."""
        page = self.page
        if include_locked or recheck:
            self.open_paste_options()
        if include_locked:
            page.check("#include-locked")
        if recheck:
            page.check("#recheck")
        return self._after(lambda: self.paste(links), "a paste", timeout_s)

    def open_paste_options(self) -> None:
        """Unfold **Options for the next paste** (`#paste-options`, DramaFetch 5.0.0), as a user
        does to tick one of its two checkboxes; nothing when it is unfolded already."""
        page = self.page
        if not page.eval_on_selector("#paste-options", "(options) => options.open"):
            page.click("#paste-options > summary")
        self.wait_for(
            lambda: page.locator("#include-locked").is_visible(),
            5,
            "the options for the next paste did not unfold",
        )

    def keep_library(
        self, *dramas: tuple[str, str, int | None], lengths: dict[str, int] | None = None
    ) -> None:
        """Put `dramas` — `(series id, title, episode count)`, the count None for a drama TikTok's
        list gives none for — in the library as a listing of the
        user's TikTok favorites would have kept it (`favoritesLibrary` in `chrome.storage.local`,
        in the shape DramaFetch 3.0.0 writes: ids, titles, counts and lengths only — no cover, no
        address, nothing signed; a drama's length in seconds from `lengths`, by series id, else
        unknown), then reload the app page, which shows it at its start with no request: each
        drama's row with its **Download** (`download_row`) — the first page's, 20 at most."""
        now = time.time()
        library = {
            "v": 1,
            "listedAt": now,
            "total": len(dramas),
            "countedAt": None,
            "fullReadAt": None,
            "complete": True,
            "short": False,
            "ended": None,
            "profile": None,
            "items": [
                {
                    "seriesId": series_id,
                    "title": title,
                    "episodes": episodes,
                    "durationS": (lengths or {}).get(series_id),
                }
                for series_id, title, episodes in dramas
            ],
        }
        page = self.page
        page.evaluate("(library) => chrome.storage.local.set({favoritesLibrary: library})", library)
        page.reload()
        rows = page.locator("#favorites-list li[data-series-id]")
        self.wait_for(
            lambda: self.idle() and rows.count() == min(len(dramas), LIBRARY_PAGE_SIZE),
            20,
            "the reloaded tab did not show the library",
        )

    def row_button(self, series_id: str, action: str) -> str:
        """The selector of a library row's button: `download`, `open` (**Open on TikTok**, an
        icon)."""
        return f"#favorites-list li[data-series-id='{series_id}'] [data-action='{action}']"

    def download_row(self, series_id: str, timeout_s: float = JOB_TIMEOUT_S) -> dict[str, Any]:
        """**Download** on the drama's library row (on the page the list shows): the whole drama,
        the job **Download selected dramas** queues for it alone; its journal entry."""
        return self._run(self.row_button(series_id, "download"), timeout_s)

    def saved_files(self) -> list[Path]:
        """Every file under the download directory, relative to it, sorted."""
        return sorted(
            path.relative_to(self.downloads) for path in self.downloads.rglob("*") if path.is_file()
        )
