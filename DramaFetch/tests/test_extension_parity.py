"""Parity of the Chrome extension's pure modules (``extension/src/lib``) with the Python functions
they port.

``extension/tests/parity_runner.js`` runs the extension's functions on JSON input; every test here
gives it the same inputs it gives the Python functions and compares the answers one by one: the
shared constants and texts, ``access_of`` on every fixture item and on a seeded fuzz corpus of
generated items that covers every clue class, ``key_words`` / ``is_drm_key`` (the DRM key "must"
and "must not" lists), ``parse_item_list_payload`` on every fixture page, the renditions, play URLs
and ``url_expiry``, the in-run re-discovery's spent rule (``BrowserDownloader._cache_spent`` against
the app's ``Downloader.cacheSpent``), ``parse_input``, the naming functions, ``series_report`` /
``report_line`` over a table of reports (the complete-skip line with ``RECHECK_HINT`` and the paid
line included), ``dedupe_refs``, the cooldown texts, the pacing decisions and the manifest's
semantics.

JavaScript cannot tell ``1`` from ``1.0`` and holds integers exactly up to 2**53 only, and it
enumerates integer-like keys (``"1"``) first: the corpora use integers in that range, fractional
floats and no integer-like keys; everything else is compared exactly. Nothing here sleeps or
touches the network. The tests are skipped, with the reason, only when ``node`` is not installed
— and fail instead, naming it, under ``DRAMAFETCH_REQUIRE_TOOLS=1`` (CI: ``tests/conftest.py``).
"""

from __future__ import annotations

import json
import random
import re
import shutil
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from dramafetch import catalog, cli, cooldown, engine, manifest, models, sites, urls
from dramafetch import downloader_site as site_downloader
from dramafetch.catalog import Rendition
from dramafetch.downloader import BLOCKED_MESSAGE, PAYLOAD_DRM_MESSAGE, locked_result
from dramafetch.downloader_browser import RATE_LIMIT_MESSAGE as MEDIA_RATE_LIMIT_MESSAGE
from dramafetch.downloader_browser import UNAVAILABLE_MESSAGE, BrowserDownloader
from dramafetch.errors import UnsupportedUrlError
from dramafetch.media import INCOMPLETE_PREFIX
from dramafetch.models import (
    DownloadOptions,
    DownloadResult,
    DownloadStatus,
    Episode,
    Series,
    SeriesRef,
)
from dramafetch.sites import base as site_base
from dramafetch.sites import dramabox as site_dramabox
from dramafetch.sites import net as site_net
from dramafetch.sites import netshort as site_netshort

if TYPE_CHECKING:
    from conftest import Tools

EXTENSION = Path(__file__).resolve().parent.parent / "extension"
RUNNER = EXTENSION / "tests" / "parity_runner.js"
FIXTURES = Path(__file__).parent / "fixtures"
NODE = shutil.which("node")


@pytest.fixture(autouse=True)
def _node_installed(tools: Tools) -> None:
    """Every test here runs the JavaScript in Node: without it they skip (fail when CI requires
    its tools, ``DRAMAFETCH_REQUIRE_TOOLS=1``)."""
    tools.need(
        "node",
        NODE is not None,
        "node is not installed: the Chrome extension's parity with the Python functions "
        "cannot be checked without Node.js 22 (https://nodejs.org)",
    )


SERIES_ID = "7699393770256782354"
SECOND_SERIES_ID = "7699393770256782399"
PAID_SERIES_ID = "7699393770256782388"
LIMITED_FREE_SERIES_ID = "7699393770256782366"
#: The fifth series (3.0.1): a highlight numbered like its episode, an EpisodeNumber of 0 whose
#: number is in dramaInfo, a trailer, another drama's item, TikTok's count in numVideos.
HIGHLIGHT_SERIES_ID = "7699393770256782377"
FIXTURE_PAGES = (
    ("item_list_page1.json", SERIES_ID),
    ("item_list_page2.json", SERIES_ID),
    ("item_list_series2.json", SECOND_SERIES_ID),
    ("item_list_series3_logged_in.json", PAID_SERIES_ID),
    ("item_list_series3_logged_out.json", PAID_SERIES_ID),
    ("item_list_series4_limited_free.json", LIMITED_FREE_SERIES_ID),
    ("item_list_series5_page1.json", HIGHLIGHT_SERIES_ID),
    ("item_list_series5_page2.json", HIGHLIGHT_SERIES_ID),
)
#: How many generated items the access fuzz corpus holds (the spec asks for at least 2,000).
FUZZ_ITEMS = 3000
FUZZ_SEED = 20261101


# --------------------------------------------------------------------------- the runner


def run_js(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every call through one ``node parity_runner.js`` process; the raw ``{ok, value | error}``."""
    assert NODE is not None
    completed = subprocess.run(
        [NODE, str(RUNNER)],
        input=json.dumps(calls),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=600,
        check=False,
        cwd=EXTENSION,
    )
    assert completed.returncode == 0, completed.stderr[-3000:]
    results: list[dict[str, Any]] = json.loads(completed.stdout)
    assert len(results) == len(calls)
    return results


def js_values(calls: list[dict[str, Any]]) -> list[Any]:
    """The values of calls that must all succeed."""
    results = run_js(calls)
    failed = [
        (call["fn"], result)
        for call, result in zip(calls, results, strict=True)
        if not result["ok"]
    ]
    assert not failed, f"{len(failed)} calls failed, first: {failed[:3]!r}"
    return [result["value"] for result in results]


def call(fn: str, *args: Any, omit: tuple[str, ...] = ()) -> dict[str, Any]:
    entry: dict[str, Any] = {"fn": fn, "args": list(args)}
    if omit:
        entry["omit"] = list(omit)
    return entry


def assert_same(rows: list[tuple[Any, Any, Any]]) -> None:
    """``(input, python, javascript)`` rows: fail on the first differences, naming the inputs."""
    differ = [row for row in rows if row[1] != row[2]]
    assert not differ, f"{len(differ)} of {len(rows)} differ; first: {differ[:3]!r}"


def outcome(fn: Any, *args: Any) -> tuple[str, Any]:
    """``("ok", value)`` or ``("error", message)`` of a Python call (ValueError-style refusals)."""
    try:
        return "ok", fn(*args)
    except (ValueError, UnsupportedUrlError) as exc:
        return "error", str(exc)


def js_outcome(result: dict[str, Any]) -> tuple[str, Any]:
    return ("ok", result["value"]) if result["ok"] else ("error", result["error"])


# --------------------------------------------------------------------------- Python -> JS shapes


def js_episode(episode: Episode) -> dict[str, Any]:
    return {
        "number": episode.number,
        "itemId": episode.item_id,
        "title": episode.title,
        "seriesId": episode.series_id,
        "seriesName": episode.series_name,
        "author": episode.author,
        "durationS": episode.duration_s,
        "lockHints": list(episode.lock_hints),
        "coverUrl": episode.cover_url,
        "qualityHint": episode.quality_hint,
        "access": episode.access,
        "paid": episode.paid,
        "drm": episode.drm,
        "guessedLock": episode.guessed_lock,
    }


def js_episode_in(episode: Episode) -> dict[str, Any]:
    """An episode as an argument (``raw`` is not compared, so it is not sent)."""
    return {**js_episode(episode), "raw": None}


def js_episode_raw(episode: Episode) -> dict[str, Any]:
    """An episode as an argument WITH its payload: the merge's highlight rule reads ``raw``."""
    return {**js_episode(episode), "raw": episode.raw}


def js_skipped(item: models.SkippedItem) -> dict[str, Any]:
    return {"reason": item.reason, "itemId": item.item_id}


def js_unnumbered(record: catalog.Unnumbered) -> dict[str, Any]:
    """4.0.2: an item without a number and where it sat in its page (``catalog.Unnumbered``)."""
    return {
        "itemId": record.item_id,
        "seriesId": record.series_id,
        "before": record.before,
        "after": record.after,
        "runIndex": record.run_index,
        "runLength": record.run_length,
        "item": record.item,
    }


def js_placed(placed: catalog.Placed) -> dict[str, Any]:
    """4.0.2: an item numbered by its place (``catalog.Placed``)."""
    return {
        "number": placed.number,
        "itemId": placed.item_id,
        "below": placed.below,
        "above": placed.above,
    }


def js_page_in(page: catalog.PagePayload) -> dict[str, Any]:
    """A parsed page as ``catalog.mergePages`` takes it, its episodes with their payloads."""
    return {
        "episodes": [js_episode_raw(episode) for episode in page.episodes],
        "cursor": page.cursor,
        "hasMore": page.has_more,
        "seenItems": page.seen_items,
        "skippedItems": page.skipped_items,
        "skipped": [js_skipped(item) for item in page.skipped],
        "totalHint": page.total_hint,
        # 3.0.1 (D4): the canonical JSON of each id-less skipped item, the merge's dedupe key
        "skippedKeys": list(page.skipped_keys),
        # 4.0.2: the items without a number, where they sat — what the merge numbers by place
        "unnumbered": [js_unnumbered(record) for record in page.unnumbered],
    }


def js_duplicate(duplicate: catalog.Duplicate, *, raw: bool = False) -> dict[str, Any]:
    shape = js_episode_raw if raw else js_episode
    return {
        "number": duplicate.number,
        "kept": shape(duplicate.kept),
        "leftOut": shape(duplicate.left_out),
        "why": duplicate.why,
    }


def js_listing(listing: catalog.Listing) -> dict[str, Any]:
    return {
        "episodes": [js_episode(episode) for episode in listing.episodes],
        "duplicates": [js_duplicate(duplicate) for duplicate in listing.duplicates],
        "skipped": [js_skipped(item) for item in listing.skipped],
        "itemsReceived": listing.items_received,
        "totalHint": listing.total_hint,
        "placed": [js_placed(placed) for placed in listing.placed],
    }


def js_rendition(rendition: Rendition) -> dict[str, Any]:
    return {
        "urlList": list(rendition.url_list),
        "codec": rendition.codec,
        "bitrate": rendition.bitrate,
        "heightHint": rendition.height_hint,
        "label": rendition.label,
    }


def js_series(series: Series) -> dict[str, Any]:
    return {
        "seriesId": series.series_id,
        "name": series.name,
        "episodes": [js_episode_in(episode) for episode in series.episodes],
        "totalHint": series.total_hint,
        "warnings": list(series.warnings),
        # 3.0.1: what the report holds TikTok's count against, and how the listing ended
        "itemsReceived": series.items_received,
        "earlyEnd": series.early_end,
        "missingNumbers": list(series.missing_numbers),
    }


def js_series_ref(ref: SeriesRef) -> dict[str, Any]:
    """A series reference as ``urls.parseInput`` gives it: a site's drama (5.1.0) also carries its
    link's ``locale`` and ``slug``, which TikTok's references have no use for (absent in JS)."""
    shape: dict[str, Any] = {
        "kind": "series",
        "seriesId": ref.series_id,
        "episodeHint": ref.episode_hint,
        "sourceUrl": ref.source_url,
    }
    if ref.site != models.TIKTOK_SITE:
        shape.update(locale=ref.locale, slug=ref.slug)
    return shape


def js_result(result: DownloadResult) -> dict[str, Any]:
    return {
        "episode": js_episode_in(result.episode),
        "status": result.status.value,
        "path": str(result.path) if result.path is not None else None,
        "message": result.message,
    }


def js_report(report: engine.SeriesReport) -> dict[str, Any]:
    return {
        "seriesId": report.series_id,
        "name": report.name,
        "listed": report.listed,
        "done": report.done,
        "onDisk": report.on_disk,
        "locked": report.locked,
        "failed": report.failed,
        "gaps": list(report.gaps),
        "complete": report.complete,
        "skippedComplete": report.skipped_complete,
        "stopped": report.stopped,
        "total": report.total,
        "lockedNumbers": list(report.locked_numbers),
        "failedNumbers": list(report.failed_numbers),
        "totalHint": report.total_hint,
        "checkedAgoS": report.checked_ago_s,
        "unlocked": report.unlocked,
        "unlockedNumbers": list(report.unlocked_numbers),
        "endedEarly": report.ended_early,
        "lastListed": report.last_listed,
        "guessedLocked": report.guessed_locked,
        "guessedLockedNumbers": list(report.guessed_locked_numbers),
        "uncertain": report.uncertain,
        "otherItems": report.other_items,
    }


def js_pacing_options(options: DownloadOptions) -> dict[str, Any]:
    return {
        "delayMinS": options.delay_min_s,
        "delayMaxS": options.delay_max_s,
        "pace": options.pace,
        "restEvery": options.rest_every,
        "restMinS": options.rest_min_s,
        "restMaxS": options.rest_max_s,
        "maxConsecutiveFailures": options.max_consecutive_failures,
        "longRestEvery": options.long_rest_every,
        "longRestMinS": options.long_rest_min_s,
        "longRestMaxS": options.long_rest_max_s,
    }


def js_pacing(pacing: engine.PacingState) -> dict[str, Any]:
    return {
        "runAttempts": pacing.run_attempts,
        "lastNetworkAt": pacing.last_network_at,
        "consecutiveFailures": pacing.consecutive_failures,
    }


def load_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def fixture_items() -> list[dict[str, Any]]:
    """Every item of every fixture page, as served and wrapped in ``itemStruct``."""
    items: list[dict[str, Any]] = []
    for name, _ in FIXTURE_PAGES:
        for found in catalog.find_item_lists(load_fixture(name)):
            items.extend(found)
    return [*items, *({"itemStruct": item} for item in items)]


# --------------------------------------------------------------------------- the fuzz corpus

#: Keys of every clue class (DRM, entitled, not entitled, viewer lock, status, pricing), their
#: spelling variants, the "block is not lock" family, Unicode keys Python's re.IGNORECASE matches
#: to an ASCII letter (dotless i, long s, the Kelvin sign, I with a dot) and plain noise.
FUZZ_KEYS = (
    # DRM and the keys that must not be DRM
    "isDrm",
    "drm",
    "drmType",
    "DRMType",
    "is_encrypted",
    "encrypted",
    "videoEncrypted",
    "encryption",
    "encryptType",
    "drm2Type",
    "isDrmFree",
    "drm_free",
    "no_drm",
    "nonEncrypted",
    "notEncrypted",
    "unencrypted",
    "unEncrypted",
    "encryptedUid",
    "encrypted_id",
    "encryptedIDs",
    "encryptedUIDs",
    "hdrMode",
    "HDRType",
    # entitled / not entitled
    "isUnlocked",
    "is_unlocked",
    "unlocked",
    "IsUnlocked",
    "ISUNLOCKED",
    "isPurchased",
    "purchased",
    "bought",
    "entitled",
    "isEntitled",
    "hasPaid",
    "has_paid",
    "hasPurchased",
    "hasUnlocked",
    "hasBought",
    "hasAccess",
    "paidByUser",
    "paid_by_viewer",
    "paidByMe",
    # viewer lock
    "isLocked",
    "is_locked",
    "locked",
    "Locked",
    "needPay",
    "need_pay",
    "needUnlock",
    "needBuy",
    "needPurchase",
    "paywall",
    # no clue since 2026-11-06 (set on fully served episodes of a free series with conditions)
    "preview",
    "isPreview",
    "IsPreview",
    "PreviewType",
    "trial",
    "isTrial",
    "showPaywall",
    "lockStatus",
    "lock_status",
    "LockStatus",
    "episodeLockStatus",
    "subLockStatus",
    "webLockStatus",
    # statuses (decide only by a string)
    "unlockStatus",
    "unlock_status",
    "payStatus",
    "pay_status",
    "purchaseStatus",
    "purchase_status",
    # pricing — and FREE (truthy), minus the intro teaser flag, which says nothing
    "isFree",
    "free",
    "freeEpisode",
    "isLimitedFree",
    "limitedFree",
    "IsFreeIntro",
    "is_free_intro",
    "unlockPrice",
    "price",
    "coin",
    "coins",
    "cost",
    "charge",
    "chargeType",
    "vip",
    "isVip",
    "vipOnly",
    "isPaid",
    "paid",
    "unlockType",
    "payType",
    "coinPrice",
    # block is not lock
    "blockStatus",
    "isBlocked",
    "BLOCK_STATUS",
    "unblockStatus",
    "blockLockStatus",
    "isBlockLocked",
    "webLock",
    "subLock",
    "DBLock",
    # re.IGNORECASE traps: \u0130 I with dot, \u0131 dotless i, \u017f long s, \u212a Kelvin
    "\u0130sLocked",
    "is\u212aocked",
    "isLoc\u212aed",
    "\u0131s_locked",
    "unloc\u212aStatus",
    "has\u0130aid",
    "co\u017ft",
    "pay\u017ftatus",
    "\u0131sFree",
    # noise
    "id",
    "desc",
    "title",
    "name",
    "count",
    "status",
    "type",
    "",
    "  ",
    "\u00fc",
    "\U0001f600",
    "None",
    "x-y",
    "a_b",
    "01",
    "-1",
    "1.5",
)
#: Scalars: bools, ints within 2**53, fractional floats, falsy and status strings, numbers and
#: bools spelled as text, Python-only whitespace (U+0085, U+001C) and a BOM (JavaScript's trim()
#: would strip it, Python's strip() does not), digits of other scripts, long hints.
FUZZ_SCALARS = (
    None,
    True,
    False,
    0,
    1,
    -1,
    2,
    30,
    2**53 - 1,
    -(2**53) + 1,
    0.5,
    -0.5,
    1.5,
    2.25,
    1e-05,
    123456.789,
    "",
    " ",
    "0",
    "1",
    " 1 ",
    "-1",
    "1.5",
    "+1",
    "2",
    "false",
    "False",
    "FALSE",
    "true",
    "TRUE",
    "yes",
    "Yes",
    "ye\u017f",
    "no",
    "none",
    "null",
    "NULL",
    "unlocked",
    " Unlocked ",
    "unloc\u212aed",
    "paid",
    "purchased",
    "bought",
    "entitled",
    "locked",
    "lock",
    "need_pay",
    "NEED_PAY",
    "needpay",
    "unpaid",
    "unpurchased",
    "pending",
    "on",
    "widevine",
    "fairplay",
    "cenc",
    "x" * 45,
    "\u00e9" * 41,
    "\U0001f600" * 41,
    "\u202e",
    "\x85",
    "\x1ctrue\x1c",
    "\ufeff",
    "\ufeff1",
    "\u00a0",
    "\u3000true\u3000",
    "\uff12",
    "\u0663",
    "\u00b2",
    "\u0130",
    "https://v16-webapp-prime.tiktok.com/v/?expire=1",
)
PLAY_URLS = (
    "https://v16-webapp-prime.tiktok.com/video/tos/useast2a/abc/?a=1988&expire=1761200000",
    "https://v16-webapp-prime.tiktok.com/video/tos/useast2a/abc-1080/?a=1988&expire=1761200001",
    # a video-only HEVC stream: never a candidate (`catalog.is_video_only_url`)
    "https://v16-webapp-prime.tiktok.com/video/tos/useast2a/hevc/media-video-hvc1/?expire=1761200002",
    "https://v16.tiktokcdn.com/media-video-hvc1/#x",
    "http://v19.tiktokcdn.com/x/?expire=5",
    " https://v16.tiktokcdn-us.com/y/ ",
    "HTTPS://V16.TIKTOKCDN.COM/UPPER/",
    "ftp://nope/",
    "null",
    "",
)
COVERS = (
    "https://p16-sign-sg.tiktokcdn.com/obj/a~tplv-tiktokx-origin.jpeg?x-expires=1800000000",
    ["https://p16-sign-sg.tiktokcdn.com/obj/b.jpeg"],
    {"UrlList": ["", "https://p16-sign-sg.tiktokcdn.com/obj/c.jpeg"]},
    {"url_list": "https://p16-sign-sg.tiktokcdn.com/obj/d.jpeg"},
    "  ",
    "javascript:alert(1)",
    None,
)
CODECS = (
    "h264",
    "H264",
    "avc1",
    "h.264",
    "h265",
    "HEVC",
    "hvc1",
    "bytevc1",
    "ByteVC1_x",
    "vp9",
    "",
    " ",
    None,
    5,
)
GEAR_NAMES = (
    "normal_720_0",
    "adapt_lower_1080_1",
    "lowest_540_0",
    "x",
    "normal_12345_0",
    "\uff14\uff18\uff10",
    "\u0667\u0662\u0660p",
    "",
    None,
)
RATIOS = ("720p", "1080P", " 540p ", "720", "\uff14\uff18\uff10p", "auto", "", "720p\n", 720)


def fuzz_scalar(rng: random.Random) -> Any:
    return rng.choice(FUZZ_SCALARS)


def fuzz_container(rng: random.Random, depth: int) -> Any:
    roll = rng.random()
    if depth > 4 or roll < 0.5:
        return fuzz_scalar(rng)
    if roll < 0.8:
        return {
            rng.choice(FUZZ_KEYS): fuzz_container(rng, depth + 1) for _ in range(rng.randint(0, 5))
        }
    return [fuzz_container(rng, depth + 1) for _ in range(rng.randint(0, 3))]


#: ``catalog.MAX_EXACT_INT`` (2**53 - 1, kept by both front ends) and the junk above it: 2**53 and,
#: as digit strings — a Python int JavaScript cannot hold exactly would not survive the JSON round
#: trip of the raw items —, 41 digits and 400 digits (``Infinity`` once ``Number`` parses them);
#: ``tests/test_catalog.py`` covers the int forms (``10**40``, ``int("1" * 400)``).
HUGE_INTS: list[Any] = [2**53 - 1, 2**53, str(10**40), "1" * 400]


def fuzz_rendition(rng: random.Random) -> Any:
    if rng.random() < 0.05:
        return rng.choice(["x", None, 3, []])
    entry: dict[str, Any] = {}
    if rng.random() < 0.85:
        entry["CodecType"] = rng.choice(CODECS)
    if rng.random() < 0.85:
        entry["Bitrate"] = rng.choice(
            [1138000, 1652000, 500000, 1138000, 0, -5, "900000", " 700000 ", "x", None, True, 2.5]
        )
    if rng.random() < 0.7:
        entry["GearName"] = rng.choice(GEAR_NAMES)
    roll = rng.random()
    if roll < 0.7:
        entry["PlayAddr"] = {"UrlList": [rng.choice(PLAY_URLS) for _ in range(rng.randint(0, 3))]}
        if rng.random() < 0.6:
            entry["PlayAddr"]["DataSize"] = rng.choice(
                [
                    9676471,
                    4609304,
                    "9676471",
                    "4609304",
                    131072,
                    0,
                    -1,
                    2.5,
                    True,
                    None,
                    "x",
                    *HUGE_INTS,
                ]
            )
    elif roll < 0.8:
        entry["PlayAddr"] = rng.choice(PLAY_URLS)
    elif roll < 0.85:
        entry["PlayAddr"] = {"urlList": ["null", ""]}
    elif roll < 0.9:
        entry["PlayAddr"] = [[rng.choice(PLAY_URLS)]]
    return entry


def fuzz_video(rng: random.Random, *, clues: bool = True) -> Any:
    if rng.random() < 0.1:
        return rng.choice([None, "x", [], 5])
    video: dict[str, Any] = {}
    roll = rng.random()
    if roll < 0.3:
        video["playAddr"] = rng.choice(PLAY_URLS)
    elif roll < 0.45:
        video["playAddr"] = rng.choice(["", " ", "null", "None", "\u3000"])
    elif roll < 0.55:
        video["playAddr"] = {"UrlList": [rng.choice(PLAY_URLS), rng.choice(PLAY_URLS)]}
    elif roll < 0.6:
        video["playAddr"] = [rng.choice(PLAY_URLS)]
    roll = rng.random()
    if roll < 0.45:
        video["bitrateInfo"] = [fuzz_rendition(rng) for _ in range(rng.randint(1, 4))]
    elif roll < 0.55:
        video["bitrateInfo"] = []
    elif roll < 0.6:
        video["bitrateInfo"] = rng.choice([{}, "x", None])
    if rng.random() < 0.5:
        video["ratio"] = rng.choice(RATIOS)
    if rng.random() < 0.6:
        video["duration"] = rng.choice(
            [
                3,
                92,
                106,
                106,
                135,
                -1,
                0,
                "3",
                " 88 ",
                "106",
                "\u0663",
                "\u00b2",
                2.5,
                None,
                *HUGE_INTS,
            ]
        )
    if rng.random() < 0.5:
        video["size"] = rng.choice(
            [9676471, 131072, "9676471", " 4609304 ", 0, -1, 2.5, True, None, "x", *HUGE_INTS]
        )
    if rng.random() < 0.5:
        video[rng.choice(["originCover", "cover", "dynamicCover"])] = rng.choice(COVERS)
    for _ in range(rng.randint(0, 3) if clues else 0):
        video[rng.choice(FUZZ_KEYS)] = fuzz_scalar(rng)
    return video


def fuzz_music(rng: random.Random) -> Any:
    """The item's ``music`` block (the SHORT-HEADER rule reads ``duration`` and ``original``):
    durations that are ints, floats, strings or None, ``original`` a bool, an int or missing."""
    if rng.random() < 0.1:
        return rng.choice([None, "x", [], 5, {}])
    music: dict[str, Any] = {"id": "7699400000000000501"}
    if rng.random() < 0.9:
        music["duration"] = rng.choice(
            [69, 70, 71, 77, 3, 2, 92, 106, 69.0, 69.5, 2.5, 0, -1, "69", " 69 ", "x", None, True]
        )
    if rng.random() < 0.5:
        music["shoot_duration"] = rng.choice([69, 3, "69", None])
    roll = rng.random()
    if roll < 0.6:
        music["original"] = rng.choice([True, False, True])
    elif roll < 0.85:
        music["original"] = rng.choice([1, 0, "true", "false", None])
    if rng.random() < 0.1:
        music[rng.choice(FUZZ_KEYS)] = fuzz_scalar(rng)  # never scanned: not a clue
    return music


def fuzz_item(rng: random.Random) -> dict[str, Any]:
    """One generated ``itemList`` entry: every field access_of and episode_from_item read, each
    sometimes missing, of the wrong type or a trap."""
    item: dict[str, Any] = {}
    clean = rng.random() < 0.3  # no clue key at all: the structural rules alone decide
    if rng.random() < 0.9:
        item["id"] = rng.choice(
            ["7699400000000000001", 7699400, "  42  ", "", " ", None, True, 1.5]
        )
    for _ in range(0 if clean else rng.randint(0, 4)):
        item[rng.choice(FUZZ_KEYS)] = fuzz_scalar(rng)
    if rng.random() < 0.9:
        drama: dict[str, Any] = {
            "DramaVideoData": {
                "EpisodeNumber": rng.choice(
                    [1, 2, 3, "4", " 5 ", 0, -1, "x", None, "\u0663", 2**53 - 1]
                )
            }
        }
        if rng.random() < 0.3:
            drama["dramaID"] = rng.choice(["s", "other", 5, None, "", " s "])
        if rng.random() < 0.5:
            drama["dramaName"] = rng.choice(["Love Story", "  ", None, "\u00dc name", 7])
        for _ in range(0 if clean else rng.randint(0, 4)):
            drama[rng.choice(FUZZ_KEYS)] = fuzz_container(rng, 1)
        if (
            not clean and rng.random() < 0.12
        ):  # the real shape: free with conditions, sold otherwise
            drama["isLimitedFree"] = rng.choice([True, 1, "true", True])
            drama[rng.choice(["unlockPrice", "coinPrice", "isPaid"])] = rng.choice([30, 10, "30"])
        if not clean and rng.random() < 0.3:
            drama["DramaVideoData"].update(
                {rng.choice(FUZZ_KEYS): fuzz_scalar(rng) for _ in range(rng.randint(1, 3))}
            )
        item["dramaInfo"] = drama if rng.random() < 0.95 else rng.choice(["x", [drama], None])
    if rng.random() < 0.9:
        item["video"] = fuzz_video(rng, clues=not clean)
    if rng.random() < 0.6:
        item["music"] = fuzz_music(rng)
    if rng.random() < 0.3:
        item["desc"] = rng.choice(["Episode desc", "  ", "", None, "\u00e9t\u00e9 | Ep 2"])
    if rng.random() < 0.2:
        item["author"] = rng.choice([{"uniqueId": "drama_us"}, {"uniqueId": "  "}, "x", None])
    if rng.random() < 0.15:
        outer: dict[str, Any] = {"itemStruct": item}
        for _ in range(0 if clean else rng.randint(0, 2)):
            outer[rng.choice(FUZZ_KEYS)] = fuzz_scalar(rng)
        return outer
    return item


def fuzz_corpus() -> list[dict[str, Any]]:
    rng = random.Random(FUZZ_SEED)
    return [fuzz_item(rng) for _ in range(FUZZ_ITEMS)]


def clue_classes(item: dict[str, Any]) -> set[str]:
    """The clue classes access_of finds in an item, walked exactly as access_of walks it."""
    clues: list[tuple[str, str]] = []
    for key, value in catalog._top_level_scalars(item):
        clues.extend(catalog._clues(key, value))
    drama = catalog._field(item, "dramaInfo")
    if isinstance(drama, dict):
        catalog._collect_clues(drama, 0, clues)
    video = catalog._field(item, "video")
    if isinstance(video, dict):
        for key, value in video.items():
            clues.extend(catalog._clues(str(key), value))
    return {kind for kind, _ in clues}


# --------------------------------------------------------------------------- constants and texts


def test_the_shared_texts_and_constants_are_the_python_ones() -> None:
    from dramafetch import downloader_browser
    from dramafetch.discovery import browser as discovery_browser
    from dramafetch.web import jobs

    expected: dict[str, Any] = {
        "messages.TIKTOK_BASE_URL": models.TIKTOK_BASE_URL,
        "messages.DEFAULT_NAME_FORMAT": models.DEFAULT_NAME_FORMAT,
        "messages.THUMBNAIL_MODES": list(models.THUMBNAIL_MODES),
        "messages.QUALITY_MODES": list(models.QUALITY_MODES),
        "messages.RECHECK_AFTER_S": models.RECHECK_AFTER_S,
        "messages.ACCESS_MODES": list(models.ACCESS_MODES),
        "messages.DRM_MARK": models.DRM_MARK,
        "messages.DRM_MESSAGE": models.DRM_MESSAGE,
        "messages.DRM_REMEMBERED_MESSAGE": models.DRM_REMEMBERED_MESSAGE,
        "messages.PAYLOAD_DRM_MESSAGE": PAYLOAD_DRM_MESSAGE,
        "messages.RECHECK_HINT": engine.RECHECK_HINT,
        "messages.BLOCKED_MESSAGE": BLOCKED_MESSAGE,
        "messages.INCOMPLETE_PREFIX": INCOMPLETE_PREFIX,
        "messages.UNAVAILABLE_MESSAGE": UNAVAILABLE_MESSAGE,
        "messages.MEDIA_RATE_LIMIT_MESSAGE": MEDIA_RATE_LIMIT_MESSAGE,
        "messages.LIST_RATE_LIMIT_MESSAGE": discovery_browser.RATE_LIMIT_MESSAGE,
        "messages.MANIFEST_SKIP_PREFIX": engine.MANIFEST_SKIP_PREFIX,
        "messages.NOT_LISTED_PREFIX": models.NOT_LISTED_PREFIX,
        "messages.NOT_LISTED_MESSAGE": models.NOT_LISTED_MESSAGE,
        "messages.NOT_LISTED_EARLY_END_MESSAGE": models.NOT_LISTED_EARLY_END_MESSAGE,
        "messages.NOT_LISTED_AGAIN_MESSAGE": models.NOT_LISTED_AGAIN_MESSAGE,
        "messages.ENDED_EARLY_TEXT": engine.ENDED_EARLY_TEXT,
        "messages.STOPPED_PREFIX": engine.STOPPED_PREFIX,
        "messages.NOT_STARTED_PREFIX": jobs.NOT_STARTED_PREFIX,
        "messages.STATUSES": [status.value for status in DownloadStatus],
        "messages.DONE": DownloadStatus.DONE.value,
        "messages.SKIPPED_EXISTS": DownloadStatus.SKIPPED_EXISTS.value,
        "messages.SKIPPED_LOCKED": DownloadStatus.SKIPPED_LOCKED.value,
        "messages.DRY_RUN": DownloadStatus.DRY_RUN.value,
        "messages.FAILED_LOGIN": DownloadStatus.FAILED_LOGIN.value,
        "messages.FAILED_UNAVAILABLE": DownloadStatus.FAILED_UNAVAILABLE.value,
        "messages.FAILED_RATE_LIMITED": DownloadStatus.FAILED_RATE_LIMITED.value,
        "messages.FAILED_BLOCKED": DownloadStatus.FAILED_BLOCKED.value,
        "messages.FAILED": DownloadStatus.FAILED.value,
        "messages.OK_STATUSES": sorted(status.value for status in DownloadStatus if status.ok),
        "catalog.MAX_DEPTH": catalog.MAX_DEPTH,
        "catalog.NO_PLAY_ADDRESS": catalog.NO_PLAY_ADDRESS,
        "catalog.SHORT_HEADER_HINT_PREFIX": catalog.SHORT_HEADER_HINT_PREFIX,
        "messages.SHORT_SERVED_PREFIX": models.SHORT_SERVED_PREFIX,
        "messages.SHORT_MARK": models.SHORT_MARK,
        "catalog.UNKNOWN_CODEC": catalog.UNKNOWN_CODEC,
        "catalog.UNKNOWN_HEIGHT": catalog.UNKNOWN_HEIGHT,
        "catalog.VIDEO_ONLY_PATH_SUFFIX": catalog.VIDEO_ONLY_PATH_SUFFIX,
        "catalog.SKIP_OTHER_DRAMA": catalog.SKIP_OTHER_DRAMA,
        "catalog.SKIP_NO_ID": catalog.SKIP_NO_ID,
        "catalog.SKIP_NO_NUMBER": catalog.SKIP_NO_NUMBER,
        "catalog.SKIP_REASONS": list(catalog.SKIP_REASONS),
        # 3.0.1 (the lead's D2): an uncertain list's words
        "catalog.UNCERTAIN_TEXT": catalog.UNCERTAIN_TEXT,
        "catalog.LEFT_OUT_HIGHLIGHT": catalog.LEFT_OUT_HIGHLIGHT,
        "catalog.LEFT_OUT_LOCKED": catalog.LEFT_OUT_LOCKED,
        "catalog.LEFT_OUT_SHORTER": catalog.LEFT_OUT_SHORTER,
        "catalog.LEFT_OUT_LATER": catalog.LEFT_OUT_LATER,
        "catalog.LEFT_OUT_REASONS": list(catalog.LEFT_OUT_REASONS),
        "naming.NAME_PLACEHOLDERS": list(manifest.NAME_PLACEHOLDERS),
        "naming.MAX_STEM_LEN": manifest.MAX_STEM_LEN,
        "pacing.PACE": engine.PACE,
        "pacing.REST": engine.REST,
        "pacing.LONG_REST": engine.LONG_REST,
        "pacing.SERIES_REST": engine.SERIES_REST,
        "pacing.JOB_REST": jobs.JOB_REST,
        "pacing.PACES": list(engine.PACES),
        "pacing.MAX_HUMAN_PAUSE_S": engine.MAX_HUMAN_PAUSE_S,
        "pacing.HUMAN_JITTER_S": engine.HUMAN_JITTER_S,
        "pacing.PAGE_DELAY_S": models.DiscoveryOptions().page_delay_s,
        "pacing.PAGE_DELAY_JITTER": list(discovery_browser.PAGE_DELAY_JITTER),
        "pacing.MAX_GETS_PER_EPISODE": downloader_browser.MAX_GETS_PER_EPISODE,
        "pacing.MAX_COVER_GETS": downloader_browser.MAX_COVER_GETS,
        "pacing.EXPIRY_MARGIN_S": downloader_browser.EXPIRY_MARGIN_S,
        "pacing.STOP_STATUSES": sorted(status.value for status in engine._STOP_STATUSES),
        "pacing.BLOCK_STATUSES": sorted(status.value for status in engine.BLOCK_STATUSES),
        "pacing.COUNTED_FAILURES": sorted(status.value for status in engine._COUNTED_FAILURES),
        "pacing.NO_NETWORK_STATUSES": sorted(status.value for status in engine.NO_NETWORK_STATUSES),
        "pacing.PACING_DEFAULTS": js_pacing_options(DownloadOptions()),
        "report.MAX_EPISODE_NUMBER": engine.MAX_EPISODE_NUMBER,
        "report.MAX_NOT_LISTED_ROWS": engine.MAX_NOT_LISTED_ROWS,
        "discovery.GAP_FILL_REQUESTS": discovery_browser.GAP_FILL_REQUESTS,
        "discovery.NO_CURSOR_WARNING": discovery_browser.NO_CURSOR_WARNING,
        "discovery.NO_LIST_WARNING": discovery_browser.NO_LIST_WARNING,
        "discovery.NOTHING_NEW_WARNING": discovery_browser.NOTHING_NEW_WARNING,
        "discovery.SCROLL_ROUNDS_WITHOUT_NEWS": discovery_browser.SCROLL_ROUNDS_WITHOUT_NEWS,
        "discovery.PAGE_COUNT": models.DiscoveryOptions().page_count,
        "discovery.MAX_PAGES": models.DiscoveryOptions().max_pages,
        "cooldown.COOLDOWN_MINUTES": cooldown.COOLDOWN_MINUTES,
        "cooldown.COOLDOWN_SOURCES": list(cooldown.COOLDOWN_SOURCES),
        "state.STATE_VERSION": manifest.MANIFEST_VERSION,
        # 3.0.1: the completeness rule a complete mark is written under, and the line's words
        "state.COMPLETE_RULE": manifest.COMPLETE_RULE,
        "report.NOT_ASKED_TEXT": engine.NOT_ASKED_TEXT,
    }
    names = list(expected)
    values = js_values([call("$const", name) for name in names])
    rows = []
    for name, value in zip(names, values, strict=True):
        javascript = (
            sorted(value) if name.endswith(("STATUSES", "FAILURES")) and "." in name else value
        )
        if name == "messages.STATUSES":
            javascript = value
        rows.append((name, expected[name], javascript))
    assert_same(rows)


# --------------------------------------------------------------------------- catalog: access


def python_access(item: dict[str, Any]) -> tuple[str, bool, bool, list[str], bool]:
    access, paid, drm, hints, guessed_lock = catalog.access_of(item)
    return access, paid, drm, list(hints), guessed_lock


def js_access(value: dict[str, Any]) -> tuple[str, bool, bool, list[str], bool]:
    return value["access"], value["paid"], value["drm"], value["hints"], value["guessedLock"]


def test_access_of_matches_on_every_fixture_item() -> None:
    items = fixture_items()
    assert len(items) == 60  # 30 items in the eight fixture pages, as served and wrapped
    values = js_values([call("catalog.accessOf", item) for item in items])
    assert_same(
        [
            (index, python_access(item), js_access(value))
            for index, (item, value) in enumerate(zip(items, values, strict=True))
        ]
    )
    # the fixtures hold every access outcome
    assert {js_access(value)[0] for value in values} == {"free", "unlocked", "locked"}


def test_access_of_matches_on_a_seeded_fuzz_corpus_that_covers_every_clue_class() -> None:
    corpus = fuzz_corpus()
    assert len(corpus) >= 2000
    values = js_values([call("catalog.accessOf", item) for item in corpus])
    assert_same(
        [
            (index, python_access(item), js_access(value))
            for index, (item, value) in enumerate(zip(corpus, values, strict=True))
        ]
    )
    classes: dict[str, int] = {}
    for item in corpus:
        for kind in clue_classes(item):
            classes[kind] = classes.get(kind, 0) + 1
    for kind in ("drm", "entitled", "not-entitled", "viewer-lock", "ambiguous", "pricing", "free"):
        assert classes.get(kind, 0) >= 25, (kind, classes)
    decisions = [python_access(item) for item in corpus]
    assert {access for access, *_ in decisions} == {"free", "unlocked", "locked"}
    assert sum(1 for _, _, drm, *_ in decisions if drm) >= 25
    assert sum(1 for access, paid, *_ in decisions if access == "unlocked" and paid) >= 25
    assert sum(1 for access, paid, *_ in decisions if access == "locked" and paid) >= 25
    assert sum(1 for _, _, _, hints, _ in decisions if catalog.NO_PLAY_ADDRESS in hints) >= 25
    windows = [
        hint
        for _, _, _, hints, _ in decisions
        for hint in hints
        if hint.startswith(catalog.SHORT_HEADER_HINT_PREFIX)
    ]
    assert len(windows) >= 25 and any("." in hint for hint in windows)  # ints and floats
    assert sum(1 for access, paid, *_ in decisions if access == "free" and paid) >= 20
    assert sum(1 for _, _, _, hints, _ in decisions if "isLimitedFree=True" in hints) >= 10
    # 3.0.1: the guessed lock — locked only by SHORT-HEADER and/or no play address — and the
    # locked episodes it must leave out (DRM, a price, TikTok's own lock flag) are all there
    guessed = [decision for decision in decisions if decision[4]]
    assert len(guessed) >= 25
    assert all(access == "locked" and not paid and not drm for access, paid, drm, _, _ in guessed)
    assert any(catalog.NO_PLAY_ADDRESS in hints for _, _, _, hints, _ in guessed)
    assert any(
        any(hint.startswith(catalog.SHORT_HEADER_HINT_PREFIX) for hint in hints)
        for _, _, _, hints, _ in guessed
    )
    not_guessed = [d for d in decisions if d[0] == "locked" and not d[4]]
    assert sum(1 for _, paid, drm, _, _ in not_guessed if not paid and not drm) >= 25  # flags


#: A play address the access rules accept (``video.playAddr``, a real-looking signed URL).
_PLAYABLE_URL = "https://v16-webapp-prime.tiktok.com/video/tos/x.mp4?expire=4102444800"


def _guess_item(
    *, drama_info: dict[str, Any] | None = None, playable: bool = True, sound: float | None = None
) -> dict[str, Any]:
    """One crafted item for the guessed-lock table: ``playable`` gives it a play address, ``sound``
    an ``original`` sound of that length beside a 106 s video (69 s fires SHORT-HEADER)."""
    video: dict[str, Any] = {"duration": 106}
    if playable:
        video["playAddr"] = _PLAYABLE_URL
    item: dict[str, Any] = {"id": "7699400000000000999", "video": video}
    if sound is not None:
        item["music"] = {"id": "7699400000000099999", "duration": sound, "original": True}
    if drama_info is not None:
        item["dramaInfo"] = drama_info
    return item


#: ``(why, item, guessed)``: the guessed lock (3.0.1) on crafted items — locked only by DramaFetch's
#: own structural guesses (SHORT-HEADER, no play address), never with DRM, a price or an
#: entitlement clue, or one of TikTok's lock flags.
GUESSED_LOCK_TABLE: tuple[tuple[str, dict[str, Any], bool], ...] = (
    ("a short header alone", _guess_item(sound=69), True),
    ("no play address alone", _guess_item(playable=False), True),
    ("no video at all", {"id": "7699400000000000999"}, True),
    ("both structural rules", _guess_item(playable=False, sound=69), True),
    (
        "free with conditions, short",
        _guess_item(drama_info={"isLimitedFree": True}, sound=69),
        True,
    ),
    ("an ambiguous status beside", _guess_item(drama_info={"payStatus": 1}, playable=False), True),
    ("the free intro flag beside", _guess_item(drama_info={"IsFreeIntro": False}, sound=60), True),
    ("a whole episode", _guess_item(sound=106), False),
    ("a price, no address", _guess_item(drama_info={"unlockPrice": 30}, playable=False), False),
    ("a price, short", _guess_item(drama_info={"unlockPrice": 30}, sound=69), False),
    ("sold: isFree false, short", _guess_item(drama_info={"isFree": False}, sound=69), False),
    ("TikTok's isLocked", _guess_item(drama_info={"isLocked": True}), False),
    ("TikTok's needPay, no address", _guess_item(drama_info={"needPay": 1}, playable=False), False),
    ("TikTok's lockStatus string", _guess_item(drama_info={"lockStatus": "locked"}), False),
    (
        "not entitled, no address",
        _guess_item(drama_info={"isUnlocked": False}, playable=False),
        False,
    ),
    ("entitled, no address", _guess_item(drama_info={"isUnlocked": True}, playable=False), False),
    ("DRM flagged", _guess_item(drama_info={"isDrm": True}), False),
    ("DRM flagged and short", _guess_item(drama_info={"drmType": "widevine"}, sound=69), False),
    ("a vip episode, short", _guess_item(drama_info={"isVip": True}, sound=69), False),
)


def test_the_guessed_lock_matches_on_crafted_items_and_the_owners_series() -> None:
    """3.0.1 (the owner's report of 2026-11-27): ``access_of`` / ``accessOf`` flag an episode
    locked only by DramaFetch's own guesses the same way, on the crafted table and on the owner's
    real shape (fixture series 4: E03's own sound lasts 2 s of 3 s, ``isLimitedFree``)."""
    items = [item for _, item, _ in GUESSED_LOCK_TABLE]
    values = js_values([call("catalog.accessOf", item) for item in items])
    rows = []
    for (why, item, guessed), value in zip(GUESSED_LOCK_TABLE, values, strict=True):
        decision = catalog.access_of(item)
        assert decision.guessed_lock is guessed, why
        assert decision.access == "locked" or not guessed, why
        rows.append((why, python_access(item), js_access(value)))
    assert_same(rows)
    page = json.loads((FIXTURES / "item_list_series4_limited_free.json").read_text("utf-8"))
    parsed = catalog.parse_item_list_payload(page, LIMITED_FREE_SERIES_ID)
    assert [episode.guessed_lock for episode in parsed.episodes] == [False, False, True]
    assert [episode.access for episode in parsed.episodes] == ["free", "free", "locked"]
    [js_page] = js_values(
        [call("catalog.parseItemListPayload", page, LIMITED_FREE_SERIES_ID, omit=("raw",))]
    )
    assert [episode["guessedLock"] for episode in js_page["episodes"]] == [False, False, True]
    assert_same(
        [
            (episode.number, js_episode(episode), js)
            for episode, js in zip(parsed.episodes, js_page["episodes"], strict=True)
        ]
    )


def test_listed_sizes_matches_on_every_fixture_item_and_on_the_fuzz_corpus() -> None:
    items = [*fixture_items(), *fuzz_corpus()]
    values = js_values([call("catalog.listedSizes", item) for item in items])
    assert_same(
        [
            (index, list(catalog.listed_sizes(item)), value)
            for index, (item, value) in enumerate(zip(items, values, strict=True))
        ]
    )
    assert sum(1 for item in items if catalog.listed_sizes(item)) >= 100
    assert sum(1 for item in items if len(catalog.listed_sizes(item)) >= 2) >= 25


#: The spec's DRM key lists (the same as tests/test_catalog.py): "must be DRM" ...
DRM_KEYS = (
    "isDrm",
    "drm",
    "drmType",
    "DRMType",
    "is_encrypted",
    "encrypted",
    "videoEncrypted",
    "encryption",
    "encryptType",
)
#: ... and "must NOT be DRM": HDR flags, negations and identifiers.
NOT_DRM_KEYS = (
    "hdrMode",
    "HDRType",
    "isHdr",
    "isDrmFree",
    "drm_free",
    "nonEncrypted",
    "no_drm",
    "notEncrypted",
    "encryptedUid",
    "encrypted_id",
    "unencrypted",
    "encryptedIDs",
    "encryptedUIDs",
    "encryptedUserIDs",
    "unEncrypted",
    "isUnEncrypted",
    "un_encrypted",
)
WORD_KEYS = (
    "HDRBit",
    "VideoEncrypted",
    "no-drm",
    "drm2Type",
    "HDR10Plus",
    "isDRM",
    "DRM",
    "IDsList",
    "IsDrmFree",
    "",
    "__",
    "\u00fc",
    "a1b2C3",
    "XMLHttpRequest",
    "ABCs",
    "ABCsDef",
    "already-DRMed",
    "\U0001f600drm",
    "drm\u00e9",
    "ENCRYPTION_TYPE",
    "encrypt",
    "Encrypt-Me",
)


def test_key_words_and_is_drm_key_match_on_the_drm_key_lists_and_generated_keys() -> None:
    rng = random.Random(FUZZ_SEED)
    pieces = (
        "drm",
        "DRM",
        "Drm",
        "encrypt",
        "Encrypted",
        "ENCRYPTION",
        "is",
        "no",
        "Non",
        "not",
        "un",
        "Un",
        "without",
        "free",
        "Free",
        "id",
        "Id",
        "IDs",
        "UIDs",
        "uid",
        "type",
        "HDR",
        "hdr",
        "Mode",
        "2",
        "10",
        "x",
        "\u00fc",
        "_",
        "-",
        " ",
    )
    generated = ["".join(rng.choice(pieces) for _ in range(rng.randint(1, 5))) for _ in range(800)]
    keys = [*DRM_KEYS, *NOT_DRM_KEYS, *WORD_KEYS, *FUZZ_KEYS, *generated]
    calls = [call("catalog.keyWords", key) for key in keys] + [
        call("catalog.isDrmKey", key) for key in keys
    ]
    values = js_values(calls)
    words, drm = values[: len(keys)], values[len(keys) :]
    assert_same(
        [(key, list(catalog.key_words(key)), value) for key, value in zip(keys, words, strict=True)]
    )
    assert_same(
        [(key, catalog.is_drm_key(key), value) for key, value in zip(keys, drm, strict=True)]
    )
    assert all(drm[keys.index(key)] for key in DRM_KEYS)
    assert not any(drm[keys.index(key)] for key in NOT_DRM_KEYS)


# --------------------------------------------------------------------------- catalog: pages


def python_page(page: catalog.PagePayload) -> dict[str, Any]:
    return {
        "episodes": [js_episode(episode) for episode in page.episodes],
        "cursor": page.cursor,
        "hasMore": page.has_more,
        "seenItems": page.seen_items,
        "skippedItems": page.skipped_items,
        "skipped": [js_skipped(item) for item in page.skipped],
        "totalHint": page.total_hint,
        "unnumbered": [js_unnumbered(record) for record in page.unnumbered],
    }


def test_parse_item_list_payload_matches_on_every_fixture_page() -> None:
    cases = [
        (name, load_fixture(name), series_id)
        for name, own in FIXTURE_PAGES
        for series_id in (own, "7600000000000000000", "s")
    ]
    values = js_values(
        [
            call("catalog.parseItemListPayload", payload, sid, omit=("raw", "skippedKeys"))
            for _, payload, sid in cases
        ]
    )
    assert_same(
        [
            ((name, sid), python_page(catalog.parse_item_list_payload(payload, sid)), value)
            for (name, payload, sid), value in zip(cases, values, strict=True)
        ]
    )
    assert sum(len(value["episodes"]) for value in values) >= 15


def test_merge_episodes_and_catalog_warnings_match() -> None:
    page1 = catalog.parse_item_list_payload(load_fixture("item_list_page1.json"), SERIES_ID)
    page2 = catalog.parse_item_list_payload(load_fixture("item_list_page2.json"), SERIES_ID)
    rng = random.Random(FUZZ_SEED)
    pools = [page1.episodes, page2.episodes]
    corpus = fuzz_corpus()
    fuzz_episodes = [
        e for e in (catalog.episode_from_item(item, "s") for item in corpus) if e is not None
    ]
    for _ in range(60):
        size = rng.randint(0, 12)
        pools.append(
            [replace(rng.choice(fuzz_episodes), number=rng.randint(1, 15)) for _ in range(size)]
        )
    page_sets = [[page1.episodes, page2.episodes], [page2.episodes, page1.episodes]]
    page_sets += [[rng.choice(pools) for _ in range(rng.randint(1, 3))] for _ in range(60)]
    hints = (None, 0, -2, 3, 4, 5, 9)
    # the episodes go WITH their payloads: the merge's highlight rule reads them
    calls = [
        call(
            "catalog.mergeEpisodes",
            [[js_episode_raw(e) for e in page] for page in pages],
            omit=("raw",),
        )
        for pages in page_sets
    ]
    calls += [
        call("catalog.catalogWarnings", [js_episode_raw(e) for e in pool], hint)
        for pool in pools
        for hint in hints
    ]
    values = js_values(calls)
    merged = values[: len(page_sets)]
    warnings = values[len(page_sets) :]
    assert_same(
        [
            (index, [js_episode(e) for e in catalog.merge_episodes(pages)], value)
            for index, (pages, value) in enumerate(zip(page_sets, merged, strict=True))
        ]
    )
    expected = [catalog.catalog_warnings(pool, hint) for pool in pools for hint in hints]
    assert_same(
        [(index, py, js) for index, (py, js) in enumerate(zip(expected, warnings, strict=True))]
    )
    assert any(js for js in warnings)


def fuzz_pages(rng: random.Random, items: list[dict[str, Any]]) -> list[Any]:
    """Pages around generated items: the list at the top level or nested, cursors and hasMore
    flags of every type, junk."""
    pages: list[Any] = []
    cursors = (3, 0, "30", " 7 ", 2.5, True, None, "", "abc", -1)
    flags = (True, False, 1, 0, 2, "true", " TRUE ", "1", "yes", None, 1.5)
    for start in range(0, len(items), 25):
        chunk = items[start : start + 25]
        page: dict[str, Any] = {"itemList": chunk}
        if rng.random() < 0.8:
            page["cursor"] = rng.choice(cursors)
        if rng.random() < 0.8:
            page[rng.choice(("hasMore", "has_more"))] = rng.choice(flags)
        roll = rng.random()
        if roll < 0.3:
            nested: Any = {
                "data": {"item_list": chunk, "cursor": rng.choice(cursors)},
                "hasMore": rng.choice(flags),
            }
        elif roll < 0.4:
            nested = [{"x": {"itemList": chunk[:3]}}, {"itemList": "x", "cursor": 4}]
        elif roll < 0.45:
            nested = rng.choice(["text", 3, None, [], {}])
        else:
            nested = page
        pages.append(nested)
    return pages


def test_parse_item_list_payload_find_item_lists_and_details_match_on_generated_pages() -> None:
    rng = random.Random(FUZZ_SEED + 1)
    pages = fuzz_pages(rng, fuzz_corpus())
    details: list[Any] = []
    names = ("dramaName", "title", "name")
    totals = (
        "numVideos",
        "totalEpisode",
        "totalEpisodes",
        "episodeCount",
        "total",
        "episodeTotal",
    )
    for _ in range(300):
        inner = {
            rng.choice((*names, *totals, "x")): rng.choice(
                ("Love", " ", "", None, 5, "12", " 30 ", 0, -3, 2.5, "\u0663", True, [1])
            )
            for _ in range(rng.randint(0, 4))
        }
        roll = rng.random()
        if roll < 0.4:
            details.append(
                {
                    rng.choice(("dramaInfo", "drama", "detail")): inner,
                    **({"name": "Top"} if rng.random() < 0.3 else {}),
                }
            )
        elif roll < 0.7:
            details.append({"data": [{"detail": inner}, {"drama": {"dramaInfo": inner}}]})
        else:
            details.append(rng.choice((inner, [inner], "x", None, {"total": 4, "title": "T"})))
    calls = [
        call("catalog.parseItemListPayload", page, "s", omit=("raw", "skippedKeys"))
        for page in pages
    ]
    calls += [call("catalog.findItemLists", page) for page in pages]
    calls += [call("catalog.parseDetailPayload", detail) for detail in details]
    values = js_values(calls)
    parsed = values[: len(pages)]
    found = values[len(pages) : 2 * len(pages)]
    detail_values = values[2 * len(pages) :]
    assert_same(
        [
            (index, python_page(catalog.parse_item_list_payload(page, "s")), value)
            for index, (page, value) in enumerate(zip(pages, parsed, strict=True))
        ]
    )
    assert_same(
        [
            (index, catalog.find_item_lists(page), value)
            for index, (page, value) in enumerate(zip(pages, found, strict=True))
        ]
    )
    assert_same(
        [
            (index, list(catalog.parse_detail_payload(detail)), [value["name"], value["total"]])
            for index, (detail, value) in enumerate(zip(details, detail_values, strict=True))
        ]
    )


# ------------------------------------------------------------------------- catalog: the whole list

#: How many generated items the listing corpus holds (3.0.1: numbers, highlights, counts, skips).
LISTING_ITEMS = 1500
LISTING_SEED = FUZZ_SEED + 3
_SERIES_ID_KEYS = ("dramaID", "dramaId", "DramaID", "albumId")
_EPISODE_NUMBER_KEYS = ("EpisodeNumber", "episodeNumber", "episode_number")


def fuzz_listing_item(rng: random.Random, index: int) -> dict[str, Any]:
    """One generated item for the listing rules: an id (or junk, or none); a drama id of the
    series, of another drama or none; ``numVideos`` of every type; an ``EpisodeNumber`` that is
    usable, junk or absent, with the other number keys behind it; TikTok's highlight marks of
    every type, in ``DramaVideoData`` or ``dramaInfo``; a duration; a play address or none, a
    viewer lock now and then (the access the merge prefers) — sometimes in ``itemStruct``."""
    item: dict[str, Any] = {}
    roll = rng.random()
    if roll < 0.85:
        item["id"] = f"76994000000{index:08d}"
    elif roll < 0.9:
        item["id"] = rng.choice([7699400 + index, f" {index} "])
    elif roll < 0.95:
        item["id"] = rng.choice(["", " ", None, True, 1.5])
    if rng.random() < 0.95:
        drama: dict[str, Any] = {}
        roll = rng.random()
        if roll < 0.5:
            drama["dramaID"] = "s"
        elif roll < 0.62:
            drama[rng.choice(_SERIES_ID_KEYS)] = rng.choice(["other", 5, " s ", ""])
        if rng.random() < 0.8:
            drama["numVideos"] = rng.choice(
                [7, 7, 12, "7", " 9 ", 0, -1, 2.5, True, None, "x", [7], "٣"]
            )
        video_data: dict[str, Any] = {}
        roll = rng.random()
        if roll < 0.7:
            video_data["EpisodeNumber"] = rng.choice([1, 2, 3, 4, 5, 6, 2, 3, "3", " 4 "])
        elif roll < 0.9:
            video_data["EpisodeNumber"] = rng.choice(
                [0, None, "", " ", "x", 2.5, -1, True, {}, [2], "²"]
            )
        if rng.random() < 0.15:
            video_data[rng.choice(_EPISODE_NUMBER_KEYS[1:])] = rng.choice([4, "5", 0, None])
        if rng.random() < 0.15:
            drama[rng.choice(_EPISODE_NUMBER_KEYS)] = rng.choice([6, "2", 0, None, "x"])
        marks = drama if rng.random() < 0.15 else video_data
        if rng.random() < 0.6:
            marks["IsHighlight"] = rng.choice(
                [False, False, True, 1, 0, "true", "false", "0", None, {}, [1], 2.5]
            )
        if rng.random() < 0.6:
            marks["LinkedEpisodeID"] = rng.choice(
                ["0", "0", 0, "", None, " 0 ", "7699400000000000602", 7699400, True, 1.5, "00"]
            )
        roll = rng.random()
        drama["DramaVideoData"] = video_data if roll < 0.92 else rng.choice(["x", None, [{}]])
        if rng.random() < 0.1:
            drama["isLocked"] = True
        item["dramaInfo"] = drama if rng.random() < 0.97 else rng.choice(["x", None, [drama]])
    video: dict[str, Any] = {}
    if rng.random() < 0.8:
        video["playAddr"] = rng.choice(PLAY_URLS)
    if rng.random() < 0.9:
        video["duration"] = rng.choice([41, 90, 98, 98, 95, None, -1, "95", 0, 2.5])
    item["video"] = video
    return {"itemStruct": item} if rng.random() < 0.1 else item


def listing_corpus() -> list[dict[str, Any]]:
    rng = random.Random(LISTING_SEED)
    return [fuzz_listing_item(rng, index) for index in range(LISTING_ITEMS)]


def test_skip_reason_is_highlight_item_total_hint_and_the_number_match_on_the_listing_corpus() -> (
    None
):
    items = listing_corpus()
    calls: list[dict[str, Any]] = []
    for item in items:
        calls += [
            call("catalog.skipReason", item, "s"),
            call("catalog.isHighlight", item),
            call("catalog.itemTotalHint", item, "s"),
            call("catalog.episodeFromItem", item, "s", omit=("raw",)),
        ]
    calls += [call("catalog.skipReason", junk, "s") for junk in (None, "x", 5, [])]
    calls += [call("catalog.isHighlight", junk) for junk in (None, "x", 5, [])]
    calls += [call("catalog.itemTotalHint", junk, "s") for junk in (None, "x", 5, [])]
    values = js_values(calls)
    rows = []
    for index, item in enumerate(items):
        episode = catalog.episode_from_item(item, "s")
        python = [
            catalog.skip_reason(item, "s"),
            catalog.is_highlight(item),
            catalog.item_total_hint(item, "s"),
            js_episode(episode) if episode is not None else None,
        ]
        rows.append((index, python, values[4 * index : 4 * index + 4]))
    assert_same(rows)
    junk_values = values[4 * len(items) :]
    assert junk_values == [catalog.SKIP_NO_ID] * 4 + [False] * 4 + [None] * 4
    # the corpus reaches every rule
    reasons = [catalog.skip_reason(item, "s") for item in items]
    assert all(reasons.count(reason) >= 20 for reason in catalog.SKIP_REASONS)
    assert sum(1 for item in items if catalog.is_highlight(item)) >= 150
    assert sum(1 for item in items if catalog.item_total_hint(item, "s") is not None) >= 400
    fell_through = [
        item
        for item in items
        if isinstance(item.get("dramaInfo"), dict)
        and isinstance(item["dramaInfo"].get("DramaVideoData"), dict)
        and "EpisodeNumber" in item["dramaInfo"]["DramaVideoData"]
        and catalog._as_int(item["dramaInfo"]["DramaVideoData"]["EpisodeNumber"]) in (None, 0, -1)
        and catalog.episode_from_item(item, "s") is not None
    ]
    assert len(fell_through) >= 10


def test_merge_pages_and_the_listing_warnings_match() -> None:
    items = listing_corpus()
    rng = random.Random(LISTING_SEED + 1)
    payloads: list[dict[str, Any]] = []
    start = 0
    while start < len(items):
        size = rng.randint(1, 6)
        payloads.append(
            {
                "itemList": items[start : start + size],
                "cursor": start + size,
                "hasMore": start + size < len(items),
            }
        )
        start += size
    pages = [catalog.parse_item_list_payload(payload, "s") for payload in payloads]
    fifth = [
        catalog.parse_item_list_payload(load_fixture(f"item_list_series5_page{n}.json"), sid)
        for n in (1, 2)
        for sid in (HIGHLIGHT_SERIES_ID,)
    ]
    # 4.0.1: the fifth series with its E02 never listed — the highlight alone holds 2, so it is
    # episode 2 (3.0.1 skipped it)
    lone = load_fixture("item_list_series5_page1.json")
    lone["itemList"] = [i for i in lone["itemList"] if i.get("id") != "7699400000000000602"]
    alone = [catalog.parse_item_list_payload(lone, HIGHLIGHT_SERIES_ID), fifth[1]]
    # 3.0.1 (D4): one id-less item served on two pages (its keys reordered the second time)
    idless = {"dramaInfo": {"dramaID": "s", "numVideos": 7, "DramaVideoData": {"EpisodeNumber": 3}}}
    again = {"dramaInfo": {"DramaVideoData": {"EpisodeNumber": 3}, "numVideos": 7, "dramaID": "s"}}
    twice = [
        catalog.parse_item_list_payload({"itemList": [items[0], idless], "hasMore": True}, "s"),
        catalog.parse_item_list_payload({"itemList": [again], "hasMore": False}, "s"),
    ]

    # 4.0.1: the last episodes listed only as items TikTok marks as highlights, numbered like
    # them — each is the episode of its number (5 and 6 listed, 4 a hole)
    def numbered(
        number: int, *, highlight: bool = False, base: int = 100, **video: Any
    ) -> dict[str, Any]:
        video_data: dict[str, Any] = {"EpisodeNumber": number}
        if highlight:
            video_data["IsHighlight"] = True
        return {
            "id": f"7700000000000000{(900 if highlight else base) + number:03d}",
            "dramaInfo": {"dramaID": "s", "DramaVideoData": video_data},
            "video": {"duration": 41 if highlight else 90, **video},
        }

    top_items = [numbered(1), numbered(2), numbered(3), numbered(5, highlight=True)]
    top_items.append(numbered(6, highlight=True))
    top = [catalog.parse_item_list_payload({"itemList": top_items, "hasMore": False}, "s")]
    # 4.0.1: several highlights of one number and no other item — the merge's order from its
    # second rule on picks the episode: free over locked (no play address), the longer, the first
    play = {"playAddr": PLAY_URLS[0]}
    among_items = [
        numbered(1, base=200, **play),
        numbered(4, highlight=True),  # no play address: locked
        {**numbered(4, highlight=True, **play), "id": "7700000000000000404"},
        {**numbered(4, highlight=True, **play), "id": "7700000000000000414"},
        {**numbered(5, highlight=True, duration=90, **play), "id": "7700000000000000505"},
        {**numbered(5, highlight=True, **play), "id": "7700000000000000515"},
    ]
    among = [catalog.parse_item_list_payload({"itemList": among_items, "hasMore": False}, "s")]
    # 4.0.1, the owner's drama of 2026-11-27: 66 items for 66 episodes, TikTok counts 66, the
    # items of episodes 9 and 17 marked as highlights and alone with their numbers
    owners_items = [
        {
            "id": f"7699400000000000{700 + number}",
            "dramaInfo": {
                "dramaID": "s",
                "numVideos": 66,
                "DramaVideoData": {
                    "EpisodeNumber": number,
                    "IsHighlight": number in (9, 17),
                    "LinkedEpisodeID": "0",
                },
            },
            "video": {"duration": 95, **play},
        }
        for number in range(1, 67)
    ]
    owners = [
        catalog.parse_item_list_payload({"itemList": owners_items[:30], "hasMore": True}, "s"),
        catalog.parse_item_list_payload({"itemList": owners_items[30:], "hasMore": False}, "s"),
    ]
    listings = [fifth, fifth[:1], fifth[::-1], [fifth[0], fifth[0]], [], alone, alone[:1], twice]
    listings += [top, among, owners]

    listings += [[rng.choice(pages) for _ in range(rng.randint(1, 4))] for _ in range(220)]
    run = 0
    while run + 4 <= len(pages) and len(listings) < 300:  # consecutive pages: a real listing
        listings.append(pages[run : run + rng.randint(1, 4)])
        run += 4
    calls = [
        call("catalog.parseItemListPayload", p, "s", omit=("raw", "skippedKeys")) for p in payloads
    ]
    calls += [
        call("catalog.mergePages", [js_page_in(page) for page in listing], omit=("raw",))
        for listing in listings
    ]
    expected_warnings: list[list[str]] = []
    for listing in listings:
        merged = catalog.merge_pages(listing)
        received = merged.items_received
        for total in (None, merged.total_hint, received, received + 2, max(received - 1, 1)):
            for items_received in (received, None):
                calls.append(
                    call(
                        "catalog.catalogWarnings",
                        [js_episode_raw(e) for e in merged.episodes],
                        total,
                        {
                            "duplicates": [js_duplicate(d, raw=True) for d in merged.duplicates],
                            "skipped": [js_skipped(item) for item in merged.skipped],
                            "itemsReceived": items_received,
                            "placed": [js_placed(placed) for placed in merged.placed],
                        },
                    )
                )
                expected_warnings.append(
                    catalog.catalog_warnings(
                        merged.episodes,
                        total,
                        duplicates=merged.duplicates,
                        skipped=merged.skipped,
                        items_received=items_received,
                        placed=merged.placed,
                    )
                )
    for listing in listings[:100]:  # a list that still holds its duplicates: the same rules
        flat = [episode for page in listing for episode in page.episodes]
        calls.append(call("catalog.catalogWarnings", [js_episode_raw(e) for e in flat], None))
        expected_warnings.append(catalog.catalog_warnings(flat, None))
    values = js_values(calls)
    parsed = values[: len(payloads)]
    merged_values = values[len(payloads) : len(payloads) + len(listings)]
    warnings = values[len(payloads) + len(listings) :]
    assert_same(
        [
            (index, python_page(page), value)
            for index, (page, value) in enumerate(zip(pages, parsed, strict=True))
        ]
    )
    assert_same(
        [
            (index, js_listing(catalog.merge_pages(listing)), value)
            for index, (listing, value) in enumerate(zip(listings, merged_values, strict=True))
        ]
    )
    assert_same(
        [
            (index, py, js)
            for index, (py, js) in enumerate(zip(expected_warnings, warnings, strict=True))
        ]
    )
    # the corpus reaches every rule of the merge and every warning
    whys = {d["why"] for value in merged_values for d in value["duplicates"]}
    assert whys == set(catalog.LEFT_OUT_REASONS)
    texts = [text for value in warnings for text in value]
    assert any(text.startswith("duplicate episode number ") for text in texts)
    for reason in catalog.SKIP_REASONS:
        assert any(text.endswith(f"could not read ({reason})") for text in texts), reason
    assert any(" items DramaFetch could not read " in text for text in texts)
    assert any(text.startswith("TikTok announces ") for text in texts)
    # 3.0.1: an uncertain list (D2) and an id-less item a listing served twice counted once (D4:
    # a page repeated in a listing)
    assert any(text.startswith(f"{catalog.UNCERTAIN_TEXT}: ") for text in texts)
    assert [item["itemId"] for item in merged_values[7]["skipped"]].count(None) == 1
    # 4.0.1: a highlight alone with its number is that number's episode — never a skipped item
    assert [e["number"] for e in merged_values[5]["episodes"]] == [1, 2, 3, 4, 5]
    assert merged_values[5]["episodes"][1]["itemId"] == "7699400000000000692"
    assert all(item["itemId"] != "7699400000000000692" for item in merged_values[5]["skipped"])
    # the highlights past the highest episode listed are episodes 5 and 6; 4 is a hole, which the
    # top listing's own warnings name, its only gap, whatever the count and the items received
    assert [e["number"] for e in merged_values[8]["episodes"]] == [1, 2, 3, 5, 6]
    for top_warnings in expected_warnings[8 * 10 : 9 * 10]:  # 5 totals x 2 items_received each
        assert top_warnings[0] == "episode 4 missing (gap)", top_warnings
        assert [text for text in top_warnings if text.endswith(" (gap)")] == [top_warnings[0]]
    # among highlights only: free over locked, then the longer, then the first listed
    assert [(e["number"], e["itemId"]) for e in merged_values[9]["episodes"]] == [
        (1, "7700000000000000201"),
        (4, "7700000000000000404"),
        (5, "7700000000000000505"),
    ]
    assert [(d["leftOut"]["itemId"], d["why"]) for d in merged_values[9]["duplicates"]] == [
        ("7700000000000000904", catalog.LEFT_OUT_LOCKED),
        ("7700000000000000414", catalog.LEFT_OUT_LATER),
        ("7700000000000000515", catalog.LEFT_OUT_SHORTER),
    ]
    # the owner's drama: 66 of 66 listed, nothing left out or skipped, TikTok's count met
    owners_value = merged_values[10]
    assert [e["number"] for e in owners_value["episodes"]] == list(range(1, 67))
    assert (owners_value["duplicates"], owners_value["skipped"]) == ([], [])
    assert (owners_value["itemsReceived"], owners_value["totalHint"]) == (66, 66)
    owners_warnings = expected_warnings[10 * 10 : 11 * 10]  # 5 totals x 2 items_received each
    assert owners_warnings[2] == []  # its own count (66) and its items received: nothing to say


def test_the_numbering_by_place_matches() -> None:
    """4.0.2 (the owner's report of 2026-11-27): ``merge_pages`` / ``mergePages`` number an item
    TikTok listed without its number by its place in both front ends alike — only for a number the
    gap filling asked TikTok for again (``asked_again`` / ``askedAgain``), never otherwise —, with
    the same warnings: a drama of 56 shaped like the owner's (its page boundary in the middle of a
    page, at a page's start, at its end), runs, id-less items and another drama's items in a run,
    and every case its place never numbers (a play address missing among them); then the listing
    corpus, merged both ways."""
    play = {"playAddr": PLAY_URLS[0]}

    def loose(ident: int, video_data: Any = None, duration: Any = 95) -> dict[str, Any]:
        video: dict[str, Any] = {**play} if duration is None else {"duration": duration, **play}
        return {
            "id": f"7700000000000000{ident:03d}",
            "dramaInfo": {
                "dramaID": "s",
                "numVideos": 56,
                "DramaVideoData": {"EpisodeNumber": 0, **(video_data or {})},
            },
            "video": video,
        }

    def episode_item(number: int) -> dict[str, Any]:
        return {
            "id": f"7699400000000001{number:03d}",
            "dramaInfo": {
                "dramaID": "s",
                "numVideos": 56,
                "DramaVideoData": {"EpisodeNumber": number},
            },
            "video": {"duration": 95, **play},
        }

    def page_of(page_items: list[Any], more: bool = False) -> catalog.PagePayload:
        return catalog.parse_item_list_payload({"itemList": page_items, "hasMore": more}, "s")

    siren = [episode_item(n) if n != 53 else loose(553) for n in range(1, 57)]
    one, two, three, four, six = (episode_item(n) for n in (1, 2, 3, 4, 6))
    idless = {"dramaInfo": {"dramaID": "s", "DramaVideoData": {"EpisodeNumber": 0}}}
    other = {"id": "7699400000000009999", "dramaInfo": {"dramaID": "o"}, "video": {**play}}
    listings: list[list[catalog.PagePayload]] = [
        [page_of(siren[:30], True), page_of(siren[30:])],
        [page_of(siren[:52], True), page_of(siren[52:])],
        [page_of(siren[:53], True), page_of(siren[53:])],
        [page_of([one, loose(502), loose(503), four])],
        [page_of([one, idless, other, loose(510), four])],
        [page_of([one, loose(520, {"LinkedEpisodeID": "7699400000000008888"}), three])],
        [page_of([one, loose(522, duration=None), three])],
        [page_of([one, loose(523, duration=47.5), three])],
        [page_of([loose(900), one, two])],
        [page_of([loose(907), two, three])],
        [page_of([one, two, loose(901)])],
        [page_of([one, loose(902), two])],
        [page_of([one, loose(903), loose(904), three])],
        [page_of([one, loose(905), three], True), page_of([four, loose(905), six])],
        [page_of([one, loose(908), three], True), page_of([one, loose(909), three])],
        [page_of([one, loose(910, {"LinkedEpisodeID": "7699400000000001001"}), three])],
        [page_of([one, loose(911, duration=47), three])],
        [page_of([one, two], True), page_of([loose(906)], True), page_of([four])],
        [page_of([one, {**loose(912), "video": {"duration": 95}}, three])],
        [page_of([one, {**loose(913), "video": {"duration": 95}}, loose(914), four])],
        [page_of([one, loose(915, duration=0), three])],
        [page_of([one, loose(916, {"LinkedEpisodeID": 7699400000000001001}), three])],
    ]
    rng = random.Random(LISTING_SEED + 7)
    items = listing_corpus()
    start = 0
    corpus_pages: list[catalog.PagePayload] = []
    while start < len(items):
        size = rng.randint(1, 6)
        corpus_pages.append(page_of(items[start : start + size], True))
        start += size
    listings += [[rng.choice(corpus_pages) for _ in range(rng.randint(1, 4))] for _ in range(80)]
    spans: list[list[tuple[int, int | None]]] = [[], [(1, None)], [(53, 56)], [(2, 3), (4, None)]]
    cases = [(listing, span) for listing in listings for span in spans]
    calls = [
        call(
            "catalog.mergePages",
            [js_page_in(page) for page in listing],
            {"askedAgain": [list(pair) for pair in span]},
            omit=("raw",),
        )
        for listing, span in cases
    ]
    merged = [catalog.merge_pages(listing, asked_again=span) for listing, span in cases]
    calls += [
        call(
            "catalog.catalogWarnings",
            [js_episode_raw(e) for e in result.episodes],
            56,
            {
                "duplicates": [js_duplicate(d, raw=True) for d in result.duplicates],
                "skipped": [js_skipped(item) for item in result.skipped],
                "itemsReceived": result.items_received,
                "placed": [js_placed(placed) for placed in result.placed],
            },
        )
        for result in merged
    ]
    values = js_values(calls)
    assert_same(
        [
            (index, js_listing(result), value)
            for index, (result, value) in enumerate(zip(merged, values[: len(cases)], strict=True))
        ]
    )
    assert_same(
        [
            (
                index,
                catalog.catalog_warnings(
                    result.episodes,
                    56,
                    duplicates=result.duplicates,
                    skipped=result.skipped,
                    items_received=result.items_received,
                    placed=result.placed,
                ),
                value,
            )
            for index, (result, value) in enumerate(zip(merged, values[len(cases) :], strict=True))
        ]
    )

    def placed_of(index: int, span: int) -> list[tuple[int, int, int]]:
        result = merged[index * len(spans) + span]
        return [(p.number, p.below, p.above) for p in result.placed]

    # never without a span that holds the number; the drama of 56's 53 with one, at every boundary
    for index in range(len(listings)):
        assert placed_of(index, 0) == [], index
    for index in (0, 1, 2):
        assert placed_of(index, 1) == placed_of(index, 2) == [(53, 52, 54)], index
        assert placed_of(index, 3) == [(53, 52, 54)], index  # (4, None) holds 53
    assert placed_of(3, 1) == [(2, 1, 4), (3, 1, 4)]
    assert placed_of(3, 3) == [(2, 1, 4), (3, 1, 4)]  # (2, 3) holds both
    assert placed_of(4, 1) == [(3, 1, 4)]
    assert [placed_of(index, 1) for index in (5, 6, 7)] == [[(2, 1, 3)]] * 3
    for index in range(8, 20):  # every case its place never numbers
        assert placed_of(index, 1) == [], index
    # a duration of 0 is unknown, a link that is no string is no link: both numbered
    assert [placed_of(index, 1) for index in (20, 21)] == [[(2, 1, 3)]] * 2
    # the corpus reaches the numbering too
    assert any(result.placed for result in merged[22 * len(spans) :])


def test_the_canonical_item_key_makes_the_same_items_the_same_in_both() -> None:
    """3.0.1 (the lead's D4): ``catalog.item_key`` / ``itemKey`` — what the merge dedupes id-less
    items by — make the same items the same in both front ends (the strings may differ): the
    listing corpus, each item again with its keys in reverse order and a whole number written as
    a float, and some crafted ones."""
    items: list[Any] = list(listing_corpus())

    def reordered(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: reordered(value[key]) for key in reversed(list(value))}
        if isinstance(value, list):
            return [reordered(inner) for inner in value]
        if isinstance(value, int) and not isinstance(value, bool) and abs(value) < 2**52:
            return float(value)
        return value

    items += [reordered(item) for item in items[:300]]
    items += [
        {"a": 1, "b": [1, 2]},
        {"b": [1.0, 2], "a": 1.0},
        {"a": "1"},
        {"a": True},
        {"a": None},
        {"a": -0.0},
        {"a": 0},
        {"x": "é\u2028\n"},
        {"x": "é\u2028\n", "y": {}},
        [],
        {},
        "x",
        5,
        None,
    ]
    values = js_values([call("catalog.itemKey", item) for item in items])
    python = [catalog.item_key(item) for item in items]

    def classes(keys: list[str]) -> list[int]:
        first: dict[str, int] = {}
        return [first.setdefault(key, index) for index, key in enumerate(keys)]

    assert classes(python) == classes(values)
    assert len(set(python)) < len(python)  # the reordered copies are the same items


def test_the_count_rule_missing_numbers_and_the_detail_of_one_drama_match() -> None:
    """3.0.1 (the lead's D2): ``count_check`` / ``countCheck`` — the one count rule — and the
    numbers it names missing, on a table of listings, TikTok's counts and items received."""
    table = [
        (total, received)
        for total in (None, 0, -1, 1, 5, 7, 62)
        for received in (None, 0, 4, 5, 7, 9)
    ]
    number_sets: list[list[int]] = [[], [1, 2, 3], [1, 2, 3, 5, 7], [2, 4], [3, 1], [1, 9], [7]]
    checks: list[tuple[list[int], int | None, int | None]] = [
        (numbers, total, received) for numbers in number_sets for total, received in table
    ]
    # the review's cases (3.0.1, D2): (a) 66 + a trailer, E66 never listed; (b) 6 + a trailer
    # counted 7, E04 never listed; (c) no other item, E66 never listed
    sixty_five = list(range(1, 66))
    checks += [(sixty_five, 66, 66), ([1, 2, 3, 5, 6], 7, 6), (sixty_five, 66, 65)]
    calls = [call("catalog.countCheck", *check) for check in checks]
    cases = [
        (numbers, total, received, limit)
        for numbers in number_sets
        for total, received in table
        for limit in (12, 10_000, 0)
    ]
    cases += [(numbers, total, received, 10_000) for numbers, total, received in checks[-3:]]
    calls += [call("catalog.missingNumbers", *case) for case in cases]
    rng = random.Random(LISTING_SEED + 2)
    details: list[Any] = []
    for _ in range(300):
        container: dict[str, Any] = {}
        if rng.random() < 0.7:
            container[rng.choice(_SERIES_ID_KEYS)] = rng.choice(["s", "other", 5, None, "", " s "])
        if rng.random() < 0.7:
            container["dramaName"] = rng.choice(["Mine", "Other", " ", None])
        if rng.random() < 0.8:
            container[rng.choice(("numVideos", "totalEpisode", "total"))] = rng.choice(
                [7, 12, "62", 0, -1, None, "x", True]
            )
        other = {"dramaInfo": {"dramaID": "other", "dramaName": "Other", "numVideos": 40}}
        roll = rng.random()
        if roll < 0.4:
            details.append({"data": {"related": other, "dramaInfo": container}})
        elif roll < 0.7:
            details.append({"dramaInfo": container, "more": [other]})
        else:
            details.append(rng.choice([container, {"drama": container}, [other, container]]))
    calls += [
        call("catalog.parseDetailPayload", detail, series_id)
        for detail in details
        for series_id in (None, "s", "other")
    ]
    values = js_values(calls)
    checked = values[: len(checks)]
    missing = values[len(checks) : len(checks) + len(cases)]
    detail_values = values[len(checks) + len(cases) :]
    assert_same(
        [
            (
                check,
                catalog.count_check(*check),
                (value["certainTop"], value["otherItems"], value["uncertain"]),
            )
            for check, value in zip(checks, checked, strict=True)
        ]
    )
    assert any(value["uncertain"] for value in checked)
    assert any(not value["uncertain"] and value["otherItems"] for value in checked)
    assert [
        [value["certainTop"], value["otherItems"], value["uncertain"]] for value in checked[-3:]
    ] == [[65, 1, True], [6, 1, True], [66, 0, False]]
    assert missing[-3:] == [[], [4], [66]]
    assert_same(
        [
            (
                case,
                catalog.missing_numbers(case[0], case[1], case[2], limit=case[3]),
                value,
            )
            for case, value in zip(cases, missing, strict=True)
        ]
    )
    expected_details = [
        list(catalog.parse_detail_payload(detail, series_id))
        for detail in details
        for series_id in (None, "s", "other")
    ]
    assert_same(
        [
            (index, py, [value["name"], value["total"]])
            for index, (py, value) in enumerate(zip(expected_details, detail_values, strict=True))
        ]
    )
    assert any(value["total"] == 40 for value in detail_values)  # a related drama's, without id
    assert any(value["name"] == "Mine" for value in detail_values)


def test_the_gap_filling_rules_match() -> None:
    """3.0.1: what the gap filling asks for next (``fill_target``), what an answer covered
    (``fill_covered``), when a page says the list is over (``page_ends_list``) and the ids it adds
    (``series_item_ids``) give the extension's answers — on pages cut from the listing corpus and
    a few made by hand, and on a table of listings."""
    items = listing_corpus()
    rng = random.Random(LISTING_SEED + 3)
    payloads: list[dict[str, Any]] = []
    start = 0
    while start < len(items):
        size = rng.randint(0, 6)  # an empty page now and then
        payloads.append(
            {
                "itemList": items[start : start + size],
                "cursor": start + size,
                "hasMore": rng.random() < 0.5,
            }
        )
        start += max(size, 1)
    other = {"id": "7699400000000000777", "dramaInfo": {"dramaID": "o", "episodeNumber": 1}}
    idless = {"dramaInfo": {"dramaID": "s", "DramaVideoData": {"EpisodeNumber": 4}}}
    payloads += [
        {"itemList": [], "hasMore": False, "cursor": 9},  # an empty last page
        {"itemList": [other], "hasMore": False},  # only another drama's item
        {"itemList": [idless], "hasMore": False},  # only an item without an id
        {"itemList": [other, idless], "hasMore": True},
    ]
    pages = [catalog.parse_item_list_payload(payload, "s") for payload in payloads]
    cases: list[tuple[int, list[str], bool, bool]] = []
    for index, page in enumerate(pages):
        own = catalog.series_item_ids(page)
        previous = catalog.series_item_ids(pages[index - 1]) if index else []
        for seen in ([], own, own[: len(own) // 2], previous, ["7699400000000000001"]):
            cases.append((index, seen, True, False))
            cases.append((index, seen, True, True))  # 3.0.1 (D5): more was expected of it
        cases.append((index, own[:1], False, False))  # an answer that holds no list ends nothing
    covers = [
        (index, target, count, with_page)
        for index in range(0, len(pages), 3)
        for target in (1, 4, 40)
        for count in (0, 1, 10, 30)
        for with_page in (True, False)
    ]
    number_sets = [[], [1, 2, 3], [1, 2, 3, 5, 7], [2, 4], [1, 9], [7], [3, 4, 5]]
    counts = [
        (None, None),
        (None, 5),
        (0, 3),
        (7, 3),
        (7, 7),
        (7, 9),
        (12, 5),
        (62, 60),
        (3, 5),
        (5, 6),
    ]
    spans: list[list[tuple[int, int | None]]] = [
        [],
        [(1, None)],
        [(4, 6)],
        [(6, 6), (8, 10)],
        [(2, 2)],
        [(8, None)],
    ]
    targets = [
        (numbers, total, received, early_end, covered, limit)
        for numbers in number_sets
        for total, received in counts
        for early_end in (True, False)
        for covered in spans
        for limit in (10_000, 6, 0)
    ]
    # the review's cases (3.0.1, D2), as the filling meets them
    sixty_five = list(range(1, 66))
    review: list[tuple[list[int], int | None, int | None, bool, list[tuple[int, int | None]], int]]
    review = [
        (sixty_five, 66, 66, False, [], 10_000),  # (a): the page after 65, once
        (sixty_five, 66, 66, False, [(66, None)], 10_000),
        ([1, 2, 3, 5, 6], 7, 6, False, [], 10_000),  # (b): E04 first
        ([1, 2, 3, 5, 6], 7, 6, False, [(4, None)], 10_000),
        ([1, 2, 3, 5, 6], 7, 6, False, [(4, 6)], 10_000),
        (sixty_five, 66, 65, False, [], 10_000),  # (c): E66
    ]
    targets += review
    calls = [call("catalog.seriesItemIds", js_page_in(page)) for page in pages]
    calls += [
        call("catalog.pageEndsList", js_page_in(pages[index]), seen, listed, expected)
        for index, seen, listed, expected in cases
    ]
    calls += [
        call(
            "catalog.fillCovered",
            target,
            count,
            js_page_in(pages[index]) if with_page else None,
        )
        for index, target, count, with_page in covers
    ]
    calls += [
        call(
            "catalog.fillTarget",
            numbers,
            total,
            received,
            {"earlyEnd": early_end, "covered": [list(span) for span in covered], "limit": limit},
        )
        for numbers, total, received, early_end, covered, limit in targets
    ]
    values = js_values(calls)
    ids = values[: len(pages)]
    ends = values[len(pages) : len(pages) + len(cases)]
    covered_values = values[len(pages) + len(cases) : len(pages) + len(cases) + len(covers)]
    target_values = values[len(pages) + len(cases) + len(covers) :]
    assert_same(
        [
            (index, catalog.series_item_ids(page), value)
            for index, (page, value) in enumerate(zip(pages, ids, strict=True))
        ]
    )
    expected_ends = [
        catalog.page_ends_list(pages[index], seen, listed=listed, expected_more=expected)
        for index, seen, listed, expected in cases
    ]
    assert_same([(case, py, js) for case, py, js in zip(cases, expected_ends, ends, strict=True)])
    expected_covers = [
        list(catalog.fill_covered(target, count, pages[index] if with_page else None))
        for index, target, count, with_page in covers
    ]
    assert_same(
        [
            (case, py, js)
            for case, py, js in zip(covers, expected_covers, covered_values, strict=True)
        ]
    )
    expected_targets = [
        catalog.fill_target(
            numbers, total, received, early_end=early_end, covered=covered, limit=limit
        )
        for numbers, total, received, early_end, covered, limit in targets
    ]
    assert_same(
        [
            (case, py, js)
            for case, py, js in zip(targets, expected_targets, target_values, strict=True)
        ]
    )
    # the cases reach every rule: an empty last page, a fresh one, a repeat; each kind of span
    assert any(ends) and not all(ends)
    assert any(
        end and not pages[index].episodes and not pages[index].skipped
        for (index, _, _, _), end in zip(cases, ends, strict=True)
    )
    # 3.0.1 (D5): an empty last page more was expected of ends nothing
    assert not any(
        end and not pages[index].episodes and not pages[index].skipped
        for (index, _, _, expected), end in zip(cases, ends, strict=True)
        if expected
    )
    assert {value[1] is None for value in covered_values} == {True, False}
    assert any(
        value[1] not in (None, value[0] + count - 1)
        for value, (_, _, count, _) in zip(covered_values, covers, strict=True)
        if count > 0
    )
    # every rule of the target, the extension's answer named: a hole, a number up to TikTok's
    # count past the spans covered, the episode after the highest listed once the holes are
    # covered (an early end, no count), the limit, a count the items reach
    answer = {
        (tuple(numbers), total, received, early_end, tuple(covered), limit): value
        for (numbers, total, received, early_end, covered, limit), value in zip(
            targets, target_values, strict=True
        )
    }
    seven = (1, 2, 3, 5, 7)
    assert answer[(seven, None, None, False, (), 10_000)] == 4  # a hole
    assert answer[(seven, 12, 5, False, ((4, 6),), 10_000)] == 8  # up to the count
    assert answer[(seven, None, None, True, ((4, 6),), 10_000)] == 8  # after the highest
    assert answer[(seven, None, None, False, ((4, 6),), 10_000)] is None  # no early end
    assert answer[(seven, None, None, True, ((4, 6),), 6)] is None  # past the limit
    # 3.0.1 (the lead's D2, changed on purpose): 9 items for TikTok's 7 no longer silence the
    # count — 6 of them are other items, the list is uncertain: the page after 3 is asked for once
    assert answer[((1, 2, 3), 7, 9, True, (), 10_000)] == 4
    assert answer[((1, 2, 3), 7, 9, False, ((4, 6),), 10_000)] is None  # once
    assert answer[((1, 2, 3), 3, 5, True, (), 10_000)] is None  # the count placed
    assert answer[((3, 4, 5), 5, 6, False, (), 10_000)] == 1  # a hole first
    assert answer[((), None, None, True, (), 10_000)] == 1  # nothing listed yet
    assert target_values[-len(review) :] == [66, None, 4, None, 7, 66]


# --------------------------------------------------------------------------- catalog: renditions


def test_episodes_covers_renditions_and_play_urls_match_on_fixtures_and_fuzz() -> None:
    items = [*fixture_items(), *fuzz_corpus()]
    per_item = 9
    calls: list[dict[str, Any]] = []
    for item in items:
        calls += [
            call("catalog.episodeFromItem", item, "s", omit=("raw",)),
            call("catalog.episodeFromItem", item, SERIES_ID, omit=("raw",)),
            call("catalog.coverUrlOf", item),
            call("catalog.renditions", item),
            call("catalog.orderedRenditions", item, "compatible"),
            call("catalog.chooseRendition", item, "best"),
            call("catalog.playUrlCandidates", item),
            call("catalog.playUrlCandidates", item, "best"),
            call("catalog.lockHints", item),
        ]
    values = js_values(calls)
    rows: list[tuple[Any, Any, Any]] = []
    for index, item in enumerate(items):
        got = values[index * per_item : (index + 1) * per_item]
        for which, series_id, value in (
            ("episode s", "s", got[0]),
            ("episode id", SERIES_ID, got[1]),
        ):
            episode = catalog.episode_from_item(item, series_id)
            rows.append(((index, which), js_episode(episode) if episode else None, value))
        chosen = catalog.choose_rendition(item, "best")
        expected = [
            catalog.cover_url_of(item),
            [js_rendition(r) for r in catalog.renditions(item)],
            [js_rendition(r) for r in catalog.ordered_renditions(item, "compatible")],
            js_rendition(chosen) if chosen else None,
            catalog.play_url_candidates(item),
            catalog.play_url_candidates(item, "best"),
            list(catalog.lock_hints(item)),
        ]
        rows.append(((index, "rest"), expected, got[2:]))
    assert_same(rows)
    assert sum(1 for value in values[3::per_item] if value) >= 200  # many items list renditions


def test_codec_names_and_the_quality_refusal_match() -> None:
    raws = [
        *CODECS,
        "AVC",
        "x264",
        "H.265",
        "hev1_main",
        "BYTEVC1",
        " bytevc1 ",
        "\u0130",
        "VP9",
        [],
        {},
    ]
    item = {
        "video": {"bitrateInfo": [{"CodecType": "h264", "PlayAddr": {"UrlList": [PLAY_URLS[0]]}}]}
    }
    calls = [call("catalog.codecName", raw) for raw in raws]
    calls += [call("catalog.orderedRenditions", item, quality) for quality in ("fast", "", "Best")]
    calls += [
        call("catalog.playUrlCandidates", {}, "fast"),
        call("catalog.playUrlCandidates", "x", "fast"),
    ]
    results = run_js(calls)
    names = [js_outcome(result) for result in results[: len(raws)]]
    assert_same(
        [(raw, ("ok", catalog.codec_name(raw)), got) for raw, got in zip(raws, names, strict=True)]
    )
    refusals = [js_outcome(result) for result in results[len(raws) : len(raws) + 3]]
    assert_same(
        [
            (quality, outcome(catalog.ordered_renditions, item, quality), got)
            for quality, got in zip(("fast", "", "Best"), refusals, strict=True)
        ]
    )
    assert [js_outcome(result) for result in results[-2:]] == [("ok", []), ("ok", [])]
    assert catalog.play_url_candidates({}, "fast") == []


#: URLs for url_expiry: TikTok's shape, every way urlsplit / parse_qs read a query, the URLs
#: urlsplit refuses (brackets, NFKC tricks), percent-encoding, a BOM, whitespace, junk.
EXPIRY_URLS = (
    "https://v16-webapp-prime.tiktok.com/video/tos/useast2a/abc/?a=1988&expire=1761200000",
    "https://v16.tiktokcdn.com/x/?expire=1761200000&sig=a",
    "https://x/?a=1&expire=  1761  ",
    "https://x/?expire=-5",
    "https://x/?expire=+5",
    "https://x/?expire=%2B5",
    "https://x/?expire=%2D5",
    "https://x/?expire=--5",
    "https://x/?expire=1_000",
    "https://x/?expire=\u0663\u0664",
    "https://x/?expire=%D9%A3%D9%A4",
    "https://x/?expire=\u00b2",
    "https://x/?expire=",
    "https://x/?expire",
    "https://x/?expire=1&expire=2",
    "https://x/?expire=x&expire=2",
    "https://x/?EXPIRE=5",
    "https://x/?%65xpire=7",
    "https://x/?ex%70ire=7&expire=8",
    "https://x/?expire=7#frag",
    "https://x/#?expire=7",
    "https://x/?x=1#expire=3",
    "https://x/?a=1&&expire=4&",
    "https://x/?a+b=1&expire=+4+",
    "https://x/?expire=4%",
    "https://x/?expire=%34",
    "https://x/?a=%ZZ&expire=3",
    "https://x/?expire=1e3",
    "https://x/?expire=0x10",
    "https://x/?expire=123456789012345",
    "https://x/?expire=%EF%BB%BF8",
    "https://x/?%EF%BB%BFexpire=8",
    "https://x/?expire=8%C3",
    "https://x/?expire=\u00e98",
    "https://x/?ex\tpire=8",
    "https://x/?expire=8\n",
    "https://x/?expire=8\r\n9",
    " \x00\x1fhttps://x/?expire=9",
    "\u00a0https://x/?expire=9",
    "https://[::1]/?expire=5",
    "https://[::1/?expire=5",
    "https://::1]/?expire=5",
    "https://[1.2.3.4]/?expire=5",
    "https://[v1.x]/?expire=5",
    "https://[v1.]/?expire=5",
    "https://[vz.x]/?expire=5",
    "https://[fe80::1%25eth0]/?expire=5",
    "https://[fe80::1%]/?expire=5",
    "https://u@[::1]:80/?expire=9",
    "https://x[::1]/?expire=9",
    "https://[::1]x/?expire=9",
    "https://[::ffff:1.2.3.4]/?expire=9",
    "https://[1:2:3:4:5:6:7:8]/?expire=9",
    "https://[1:2:3:4:5:6:7:8:9]/?expire=9",
    "https://[1::2::3]/?expire=9",
    "https://[:1:2:3:4:5:6:7]/?expire=9",
    "https://[12345::1]/?expire=9",
    "https://[" + "0:" * 20 + ":1]/?expire=9",
    "https://ex\u2100ample.com/?expire=4",
    "https://ex\uff0fample/?expire=4",
    "https://\u00e9xample.com/?expire=4",
    "mailto:x?expire=5",
    "1http://x?expire=5",
    "//host?expire=6",
    "https://ho#st/?expire=6",
    "?expire=10",
    "expire=10",
    "",
    "https://x/",
)


def test_url_expiry_matches_on_tiktok_urls_and_every_urlsplit_corner() -> None:
    urls_seen = [*EXPIRY_URLS]
    for item in fixture_items():
        urls_seen.extend(catalog.play_url_candidates(item, "best"))
    inputs: list[Any] = [*urls_seen, None, 5, ["https://x/?expire=1"]]
    values = js_values([call("catalog.urlExpiry", url) for url in inputs])
    assert_same(
        [(url, catalog.url_expiry(url), value) for url, value in zip(inputs, values, strict=True)]
    )
    assert sum(1 for value in values if value is not None) >= 20


def test_the_spent_rule_of_the_in_run_rediscovery_matches() -> None:
    """``Downloader.cacheSpent`` against ``BrowserDownloader._cache_spent`` — whether a fresh list's
    entry calls for a newer list: on every fixture item and part of the fuzz corpus, with nothing,
    one, every or more than every play URL tried, at clock values around the 60 s expiry margin of
    the item's URLs; ``None`` and an entry without a play URL never do."""
    items: list[Any] = [None, {}, {"video": {"playAddr": ""}}, *fixture_items()]
    items += fuzz_corpus()[:200]
    cases: list[tuple[Any, list[str], float]] = []
    for item in items:
        urls = catalog.play_url_candidates(item) if isinstance(item, dict) else []
        expiries = sorted(
            {
                expiry
                for expiry in (catalog.url_expiry(url) for url in urls)
                if expiry is not None and 0 < expiry < 2**52
            }
        )
        clocks = [1_700_000_000.0]
        for expiry in expiries[:2]:
            clocks += [expiry - 61.0, expiry - 60.0, expiry - 59.5, expiry + 1.0]
        for stale in ([], urls[:1], urls, [*urls, "https://elsewhere.example/x.mp4"]):
            cases += [(item, list(stale), now) for now in clocks]
    values = js_values([call("parity.cacheSpent", item, stale, now) for item, stale, now in cases])
    rows: list[tuple[Any, Any, Any]] = []
    for (item, stale, now), value in zip(cases, values, strict=True):
        downloader = BrowserDownloader(clock=lambda now=now: now)
        rows.append(((item, stale, now), downloader._cache_spent(item, set(stale)), value))
    assert_same(rows)
    assert sum(1 for value in values if value is True) >= 20
    assert sum(1 for value in values if value is False) >= 20


# --------------------------------------------------------------------------- urls


#: What users paste: every accepted shape, case and scheme variants, Unicode the regexes must
#: treat as Python does (re.IGNORECASE's dotless i / long s / Kelvin sign, U+2028, U+0085, a BOM,
#: digits of other scripts), short links, single videos, junk and repr quoting.
INPUTS = (
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/12?lang=en",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/0",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/0000",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/12345",
    f"http://m.tiktok.com/shortdrama/episode/{SERIES_ID}/3#x",
    f"HTTPS://WWW.TIKTOK.COM/SHORTDRAMA/EPISODE/{SERIES_ID}/2",
    f"www.tiktok.com/shortdrama/episode/{SERIES_ID}/1",
    f"tiktok.com/shortdrama/{SERIES_ID}",
    f"M.TikTok.com/shortdrama/{SERIES_ID}",
    f"https://www.tiktok.com/shortdrama/detail/{SERIES_ID}",
    f"https://www.tiktok.com/shortdrama/series/{SERIES_ID}?x=1",
    f"https://www.tiktok.com/shortdrama/{SERIES_ID}/",
    f"<https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1>",
    f"  {SERIES_ID}  ",
    SERIES_ID,
    "769939377025678",
    "76993937702567823541234",
    "\uff17\uff16\uff19\uff19\uff13\uff19\uff13\uff17\uff17\uff10\uff12\uff15\uff16\uff17\uff18",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID[:-1]}\u0663/1",
    "https://www.tiktok.com/@muffin.drama/video/7699400000000000001",
    "https://www.tiktok.com/@M\u00fcffin_x-y/video/7699400000000000001?is_from_webapp=1",
    "https://www.tiktok.com/@\u0130stanbul/video/7699400000000000001",
    "https://www.tiktok.com/video/7699400000000000001",
    "https://www.tiktok.com/@user/video/123",
    "https://vm.tiktok.com/ZMabc/",
    "https://vt.tiktok.com/x",
    "https://www.tiktok.com/t/ZT8abc/",
    "vm.tiktok.com/ZMabc/",
    "",
    "   ",
    "<>",
    "< >",
    "junk",
    "x" * 200,
    f"https://example.com/shortdrama/episode/{SERIES_ID}/1",
    f"https://www.t\u0131ktok.com/shortdrama/episode/{SERIES_ID}/1",
    f"http\u017f://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1",
    f"https://www.tikto\u212a.com/shortdrama/episode/{SERIES_ID}/1",
    f"https://www.t\u0130ktok.com/shortdrama/episode/{SERIES_ID}/1",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?a\rb",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?a\u2028b",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1\x85",
    f"\ufeffhttps://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1\nfoo",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1 trailing words",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?is_from_webapp=1&sender_device=pc "
    "https://www.tiktok.com/shortdrama/episode/7699393770256782322/1",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?a=1\t{SERIES_ID}",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1#x\u00a0y",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?a=1\x1cb",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?a=1\ufeffb",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?is_from_webapp=1&sender_device=pc"
    "https://www.tiktok.com/shortdrama/episode/7699393770256782322/1",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?a=1,https://www.tiktok.com/@u/video/7699400000000000001",
    f"https://www.tiktok.com/shortdrama/{SERIES_ID}#top\u200bwww.tiktok.com/shortdrama/7699393770256782322",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?a=1HTTPS://WWW.TIKTO\u212a.COM/x",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?ref=tiktok.com",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?u=https%3A%2F%2Fwww.tiktok.com%2Fx",
    "a'b",
    'a"b',
    "a'\"b",
    "tab\there",
    "\x07bell\x7f",
    "nb\u00a0sp \u200b zw \u2028 ls \U0001f600 \udcff",
)


def python_ref(text: str) -> tuple[str, Any]:
    try:
        ref = urls.parse_input(text)
    except UnsupportedUrlError as exc:
        return "error", str(exc)
    if isinstance(ref, SeriesRef):
        return "ok", js_series_ref(ref)
    return "ok", {
        "kind": "video",
        "itemId": ref.item_id,
        "author": ref.author,
        "sourceUrl": ref.source_url,
    }


def test_parse_input_and_the_page_urls_match() -> None:
    results = run_js([call("urls.parseInput", text) for text in INPUTS])
    assert_same(
        [
            (text, python_ref(text), js_outcome(result))
            for text, result in zip(INPUTS, results, strict=True)
        ]
    )
    accepted = [result for result in results if result["ok"]]
    assert len(accepted) >= 15 and len(accepted) < len(INPUTS) - 15
    pages = [
        (SERIES_ID, 1, models.TIKTOK_BASE_URL),
        (SERIES_ID, 0, "https://www.tiktok.com/"),
        (SERIES_ID, -3, "http://127.0.0.1:8123//"),
        (SERIES_ID, 12, "http://localhost"),
    ]
    videos = [
        ("7699400000000000001", None, models.TIKTOK_BASE_URL),
        ("1", "", "http://x/"),
        ("2", "me", "b"),
    ]
    values = js_values(
        [call("urls.seriesPageUrl", *args) for args in pages]
        + [call("urls.videoPageUrl", *args) for args in videos]
    )
    expected = [urls.series_page_url(*args) for args in pages] + [
        urls.video_page_url(*args) for args in videos
    ]
    assert_same(
        [(index, py, js) for index, (py, js) in enumerate(zip(expected, values, strict=True))]
    )


# --------------------------------------------------------------------------- naming

#: Names for safe_filename: reserved characters and device names (Python's own rule), dots and
#: spaces, controls, Python-only whitespace, long and astral text, case mappings that turn into a
#: device name (a dotless i upper-cases to I).
NAMES = (
    "The Billionaire's Secret Heiress",
    "  spaced   out  ",
    'a/b\\c:d*e?f"g<h>i|j',
    "CON",
    "con.txt",
    "Aux. Stories",
    "COM1",
    "lpt9.mp4",
    "CONIN$",
    "conout$.x",
    "NUL ",
    "nul .txt",
    "COM10",
    "co\u0131n$",
    "...",
    " . ",
    "",
    "dots...",
    "x" * 200,
    "\u00e9" * 100,
    "\U0001f600" * 90,
    "tab\tnew\nline\rret\x0bvt\x0cff",
    "\x00\x01ctrl\x7f",
    "\x1c\x1d\x1e\x1fsep",
    "nel\x85x",
    "nbsp\u00a0x",
    "\u3000ideo\u3000",
    "\ufeffbom",
    "zero\u200bwidth",
    "rtl\u202eover",
    "~tilde~",
    ".hidden",
    "trail. ",
    "\u0130stanbul",
    "stra\u00dfe",
    "\u01c5",
    "COM\u00b9",
    "\ufb00",
    "a" * 79 + " b",
    "a" * 79 + ".b",
)
MAX_LENS = (80, 60, 150, 10, 1, 0, -1, 3)
FORMATS = (
    models.DEFAULT_NAME_FORMAT,
    "{number}",
    "{series} {n}",
    "{title}",
    "{id}",
    "{series}",
    "{number:02d}",
    "{nope}",
    "{series",
    "series}",
    "{{number}}",
    "{}",
    "{number}}",
    "{ number }",
    "",
    "Ep {n} - {title} [{id}]",
    "{series} - {title} - Episode {number}",
    "x{number}y{number}",
    "Folder/{number}",
    "{series}.{number}",
    "CON{n}",
    "{n}.",
    "{series}\u00e9{number}",
)


def test_safe_filename_and_validate_name_format_match() -> None:
    cases = [(name, max_len) for name in NAMES for max_len in MAX_LENS]
    calls = [call("naming.safeFilename", name, max_len) for name, max_len in cases]
    calls += [call("naming.validateNameFormat", name_format) for name_format in FORMATS]
    calls += [call("naming.nameFormatProblem", name_format) for name_format in FORMATS]
    results = run_js(calls)
    safe = results[: len(cases)]
    validated = results[len(cases) : len(cases) + len(FORMATS)]
    problems = results[len(cases) + len(FORMATS) :]
    assert_same(
        [
            (case, ("ok", manifest.safe_filename(*case)), js_outcome(result))
            for case, result in zip(cases, safe, strict=True)
        ]
    )
    rows = []
    for name_format, result, problem in zip(FORMATS, validated, problems, strict=True):
        expected = outcome(manifest.validate_name_format, name_format)
        rows.append((name_format, expected, js_outcome(result)))
        rows.append(
            (name_format, expected[1] if expected[0] == "error" else None, problem["value"])
        )
    assert_same(rows)


def test_episode_stem_matches_with_the_python_length_and_no_shortening() -> None:
    episodes = [
        Episode(
            1,
            "7699400000000000001",
            "The Billionaire's Secret Heiress | Episode 1",
            SERIES_ID,
            series_name="The Billionaire's Secret Heiress",
        ),
        Episode(7, "7", "  spaced  title  ", "s", series_name=None),
        Episode(100, "100", "x" * 90, "", series_name=None),
        Episode(1234, "id/with:chars", "t?i*t<l>e", "s", series_name="CON"),
        Episode(2, "2", "\u00e9t\u00e9 \U0001f600" * 20, "s", series_name="\u00c9t\u00e9 " * 30),
        Episode(3, "3", "dots...", "s", series_name="..."),
    ]
    series_names = (None, "", "Given Name", "y" * 120, "Aux. Stories")
    formats = [
        f
        for f in FORMATS
        if manifest.validate_name_format.__name__
        and outcome(manifest.validate_name_format, f)[0] == "ok"
    ]
    cases = [
        (episode, name_format, series_name)
        for episode in episodes
        for name_format in formats
        for series_name in series_names
    ]
    calls = [
        call(
            "naming.episodeStem",
            {
                "number": e.number,
                "itemId": e.item_id,
                "title": e.title,
                "seriesId": e.series_id,
                "seriesName": e.series_name,
            },
            {
                "nameFormat": f,
                "seriesName": n,
                "maxLen": 150,
                "shortenSeries": False,
                "chromeSafe": False,
            },
        )
        for e, f, n in cases
    ]
    values = js_values(calls)
    assert_same(
        [
            (
                (e.number, f, n),
                manifest.episode_stem(e, DownloadOptions(name_format=f, series_name=n)),
                value,
            )
            for (e, f, n), value in zip(cases, values, strict=True)
        ]
    )
    assert len(cases) >= 300


# --------------------------------------------------------------------------- reports


def report_episode(
    number: int,
    access: str = "free",
    *,
    drm: bool = False,
    hints: tuple[str, ...] = (),
    guessed: bool = False,
) -> Episode:
    paid = access == "unlocked" or "paid" in hints
    return Episode(
        number,
        f"id-{number}",
        f"t{number}",
        "S1",
        series_name="Name",
        access=access,
        paid=paid,
        drm=drm,
        lock_hints=hints,
        guessed_lock=guessed,
    )


def generated_runs(
    rng: random.Random, count: int
) -> list[tuple[Series | None, list[DownloadResult], dict[str, Any]]]:
    """Synthetic series and results for series_report: every status, the three accesses, a DRM
    payload flag, a free episode DramaFetch only guessed was locked (3.0.1) — skipped as locked or
    as a DRM verdict the records remember —, gaps, announced totals, repeated rows,
    never-resolved series."""
    statuses = list(DownloadStatus)
    runs: list[tuple[Series | None, list[DownloadResult], dict[str, Any]]] = []
    for _ in range(count):
        whole = rng.random() < 0.4  # a run that obtained every downloadable episode of 1..n
        if whole:
            numbers = list(range(1, rng.randint(1, 10) + 1))
        else:
            numbers = sorted(rng.sample(range(1, 16), rng.randint(0, 10)))
        episodes = []
        for number in numbers:
            access = rng.choice(["free", "free", "unlocked", "locked", "guessed"])
            if access == "guessed":  # 3.0.1: locked by a short header and/or no play address
                hints: tuple[str, ...] = rng.choice(
                    [("plays 69 s of 106 s",), (catalog.NO_PLAY_ADDRESS,)]
                )
                episodes.append(report_episode(number, "locked", hints=hints, guessed=True))
                continue
            drm = access == "locked" and rng.random() < 0.3
            if drm:
                hints = ("drmType=widevine",)
            else:
                hints = ("isLocked=True",) if access == "locked" else ()
            episodes.append(report_episode(number, access, drm=drm, hints=hints))
        total_hint = rng.choice(
            [None, None, 0, -1, len(episodes), len(episodes) + 2, max(len(episodes) - 1, 1), 15]
        )
        if whole:
            total_hint = rng.choice([None, len(episodes)])
        series = Series("S1", rng.choice(["Name", None]), episodes, total_hint=total_hint)
        results = []
        for episode in episodes:
            if whole:
                done = (DownloadStatus.DONE, DownloadStatus.SKIPPED_EXISTS)
                status = DownloadStatus.SKIPPED_LOCKED if episode.locked else rng.choice(done)
                results.append(DownloadResult(episode, status, message=f"m{episode.number}"))
                continue
            if rng.random() < 0.85:
                status = rng.choice(statuses)
                # 3.0.1: a skip of a DRM verdict the records remember is no guess
                message = (
                    models.DRM_REMEMBERED_MESSAGE
                    if status is DownloadStatus.SKIPPED_LOCKED and rng.random() < 0.2
                    else f"m{episode.number}"
                )
                results.append(DownloadResult(episode, status, message=message))
            if rng.random() < 0.1:
                results.append(DownloadResult(episode, rng.choice(statuses), message="again"))
        options: dict[str, Any] = {
            "stopped": rng.choice(
                [None, None, "episode 2 failed-rate-limited", "3 consecutive failures"]
            )
        }
        if rng.random() < 0.25:
            options.update(
                skipped_complete=rng.random() < 0.5,
                series_id=rng.choice(["", "S2", None]),
                name=rng.choice([None, "", "Other"]),
                checked_ago_s=rng.choice([None, 30.0, 61.5, 7200.0]),
            )
            runs.append((None, results, options))
        else:
            runs.append((series, results, options))
    return runs


def js_report_options(options: dict[str, Any]) -> dict[str, Any]:
    names = {
        "skipped_complete": "skippedComplete",
        "stopped": "stopped",
        "series_id": "seriesId",
        "name": "name",
        "checked_ago_s": "checkedAgoS",
    }
    return {names[key]: value for key, value in options.items()}


def test_series_report_report_line_and_report_to_dict_match_on_a_table_of_runs() -> None:
    rng = random.Random(FUZZ_SEED)
    runs = generated_runs(rng, 400)
    calls = [
        call(
            "parity.seriesReportToDict",
            js_series(series) if series else None,
            [js_result(r) for r in results],
            js_report_options(options),
        )
        for series, results, options in runs
    ]
    values = js_values(calls)
    rows = []
    for index, ((series, results, options), value) in enumerate(zip(runs, values, strict=True)):
        report = engine.series_report(series, results, **options)
        rows.append((index, engine.report_to_dict(report), value))
    assert_same(rows)
    lines = [value["line"] for value in values]
    assert any(line.startswith("complete: ") for line in lines)
    assert any("paid episode" in line and line.startswith("complete: ") for line in lines)
    assert any(
        line.startswith("incomplete: ") and "missing from TikTok's list" in line for line in lines
    )
    # 3.0.1: the free episodes DramaFetch only guessed were locked, named apart, never complete
    assert any("1 free episode not asked for (" in line for line in lines)
    assert any("free episodes not asked for (" in line for line in lines)
    assert not any("not asked for" in line for line in lines if line.startswith("complete"))
    assert any(value["guessed_locked"] for value in values)


def test_report_line_matches_on_the_documented_lines_and_the_complete_skip() -> None:
    base = engine.SeriesReport(
        "S1",
        "Name",
        4,
        3,
        0,
        1,
        0,
        (),
        True,
        False,
        None,
        total=4,
        locked_numbers=(4,),
        unlocked=1,
        unlocked_numbers=(3,),
    )
    reports = [
        base,  # complete: 3 of 4 (3 downloaded), 1 paid episode unlocked (3), 1 locked (4)
        replace(base, unlocked=2, unlocked_numbers=(2, 3)),
        replace(base, unlocked=0, unlocked_numbers=(), locked=0, locked_numbers=()),
        replace(
            base,
            complete=False,
            failed=1,
            failed_numbers=(2,),
            done=2,
            stopped="cooldown until 14:32",
        ),
        replace(
            base,
            complete=False,
            listed=0,
            done=0,
            locked=0,
            locked_numbers=(),
            unlocked=0,
            unlocked_numbers=(),
        ),
        replace(base, complete=False, gaps=(5,), total=5, total_hint=5),
        replace(base, complete=False, gaps=tuple(range(5, 40, 2)), total=40),
        replace(base, complete=False, listed=6, total_hint=4, total=6, done=1),
        engine.SeriesReport(
            "S1", None, 0, 0, 30, 0, 0, (), True, True, None, total=30, checked_ago_s=7200.0
        ),
        engine.SeriesReport(
            "S1", None, 0, 0, 1, 0, 0, (), True, True, None, total=1, checked_ago_s=59.9
        ),
        # the complete skip of a series whose manifest recorded locked episodes: RECHECK_HINT
        engine.SeriesReport(
            "S1",
            "Name",
            0,
            0,
            4,
            1,
            0,
            (),
            True,
            True,
            None,
            total=4,
            locked_numbers=(4,),
            checked_ago_s=7200.0,
        ),
        engine.SeriesReport(
            "S1",
            "Name",
            0,
            0,
            3,
            2,
            0,
            (),
            True,
            True,
            None,
            total=3,
            locked_numbers=(4, 5),
            checked_ago_s=None,
        ),
        engine.SeriesReport(
            "S1",
            "Name",
            0,
            0,
            3,
            2,
            0,
            (),
            True,
            True,
            None,
            total=3,
            locked_numbers=(4, 5),
            checked_ago_s=3599.9999,
        ),
        replace(base, locked=12, locked_numbers=tuple(range(1, 40, 3)), complete=False),
        # 3.0.1: a list that ended early — its holes, then what never came; or where it ended
        replace(
            base,
            complete=False,
            gaps=(2, 61, 62),
            total=62,
            total_hint=62,
            ended_early=True,
            last_listed=60,
        ),
        replace(base, complete=False, gaps=(5,), total=5, ended_early=True, last_listed=4),
        replace(base, complete=False, ended_early=True, last_listed=4),
        replace(base, complete=False, listed=0, done=0, ended_early=True, last_listed=0),
        # 3.0.1 (the lead's D2): an uncertain list, one other item and several, after an early end
        replace(base, complete=False, total_hint=5, uncertain=True, other_items=1),
        replace(
            base,
            complete=False,
            total_hint=7,
            uncertain=True,
            other_items=3,
            ended_early=True,
            last_listed=4,
        ),
    ]
    values = js_values([call("report.reportLine", js_report(report)) for report in reports])
    assert_same(
        [
            (index, engine.report_line(report), value)
            for index, (report, value) in enumerate(zip(reports, values, strict=True))
        ]
    )
    assert (
        values[0]
        == "complete: 3 of 4 (3 downloaded) \u2014 1 paid episode your account unlocked (3), "
        "1 locked (4)"
    )
    assert values[10].endswith(f" \u2014 {engine.RECHECK_HINT}")
    assert values[-6].endswith(
        "episode 2 missing from TikTok's list; TikTok's list ended early: episodes 61, 62 not "
        "received"
    )
    assert values[-4].endswith("TikTok's list ended early after episode 4")
    assert values[-2].endswith(
        "TikTok's list may be incomplete: TikTok counts 5 episodes, 4 listed and 1 other item (a "
        "trailer or a highlight)"
    )
    assert values[-1].endswith(
        "TikTok's list ended early after episode 4; TikTok's list may be incomplete: TikTok "
        "counts 7 episodes, 4 listed and 3 other items (trailers or highlights)"
    )


def listing_runs(
    rng: random.Random, count: int
) -> list[tuple[Series, list[DownloadResult], dict[str, Any]]]:
    """3.0.1: series as a listing leaves them — holes, TikTok's count against the items received
    (a trailer counted, or fewer items), an early end or none — and runs whose rows add the rows of
    numbers the list does not hold (``engine.not_listed_results``: a whole series' missing numbers,
    or a selection's wanted ones), with every status on the listed episodes."""
    statuses = list(DownloadStatus)
    runs: list[tuple[Series, list[DownloadResult], dict[str, Any]]] = []
    for _ in range(count):
        if rng.random() < 0.3:
            # a list that came whole, every episode obtained: TikTok's count may include a trailer
            # (one more item than episodes) and an early end may have been harmless
            size = rng.randint(1, 8)
            whole = Series("S1", "Name", [report_episode(n, "free") for n in range(1, size + 1)])
            whole.total_hint = rng.choice([None, size, size + 1])
            whole.items_received = whole.total_hint if whole.total_hint is not None else size
            whole.early_end = rng.choice(
                [None, "in-page pagination fetch returned no episode list"]
            )
            done = [
                DownloadResult(episode, DownloadStatus.DONE, message="saved")
                for episode in whole.episodes
            ]
            runs.append((whole, done, {"stopped": None}))
            continue
        numbers = sorted(rng.sample(range(1, 13), rng.randint(0, 9)))
        episodes = [
            report_episode(number, rng.choice(["free", "free", "unlocked"])) for number in numbers
        ]
        total_hint = rng.choice(
            [None, None, 0, len(numbers), len(numbers) + 1, len(numbers) + 3, 12]
        )
        items_received = rng.choice(
            [None, len(numbers), len(numbers) + 1, max(len(numbers) - 1, 0), total_hint]
        )
        series = Series("S1", rng.choice(["Name", None]), episodes, total_hint=total_hint)
        series.items_received = items_received
        series.early_end = rng.choice(
            [None, None, "in-page pagination fetch returned no episode list"]
        )
        results = [
            DownloadResult(episode, rng.choice(statuses), message=f"m{episode.number}")
            for episode in episodes
            if rng.random() < 0.9
        ]
        wanted = rng.sample(range(1, 16), rng.randint(0, 4))
        results.extend(engine.not_listed_results(series, wanted, again=rng.random() < 0.5))
        options: dict[str, Any] = {"stopped": rng.choice([None, None, "3 consecutive failures"])}
        runs.append((series, results, options))
    return runs


def test_the_3_0_1_report_matches_on_listings_with_missing_numbers_and_early_ends() -> None:
    """The gaps up to the highest number listed or wanted and TikTok's count held against the
    items received, a missing number's row counted missing — never failed —, the early end, the
    total and the line, in both front ends."""
    rng = random.Random(FUZZ_SEED + 301)
    runs = listing_runs(rng, 400)
    calls = [
        call(
            "parity.seriesReportToDict",
            js_series(series),
            [js_result(r) for r in results],
            js_report_options(options),
        )
        for series, results, options in runs
    ]
    values = js_values(calls)
    rows = [
        (index, engine.report_to_dict(engine.series_report(series, results, **options)), value)
        for index, ((series, results, options), value) in enumerate(zip(runs, values, strict=True))
    ]
    assert_same(rows)
    lines = [value["line"] for value in values]
    assert any("TikTok's list ended early: episode" in line for line in lines)
    assert any("TikTok's list ended early after episode" in line for line in lines)
    assert any(line.startswith("complete: ") for line in lines)
    assert any(value["ended_early"] for value in values)
    # 3.0.1 (the lead's D2): an uncertain list, never complete
    assert any(f"{catalog.UNCERTAIN_TEXT}: TikTok counts " in line for line in lines)
    assert not any(value["complete"] for value in values if value["uncertain"])


def test_not_listed_results_match() -> None:
    """``engine.not_listed_results`` / ``report.notListedResults``: the rows of the numbers a list
    does not hold — each once, ascending, bounded, capped —, their messages and episodes."""
    listed = Series("S1", "Name", [report_episode(n, "free") for n in (1, 3, 4)])
    early = Series("S1", None, [report_episode(n, "free") for n in (1, 3, 4)])
    early.early_end = "pagination stopped at max_pages (60); the list may be incomplete"
    empty = Series("S1", "Name", [])
    # 5.1.0: a DramaBox or NetShort drama's rows name that site's list, never TikTok's
    box = Series("dramabox:42000026799", "Racer", [report_episode(n, "free") for n in (1, 3, 4)])
    short = Series(
        "netshort:2103011204422307841", None, [report_episode(n, "free") for n in (1, 3, 4)]
    )
    short.early_end = "the list ended before its count"
    cases: list[tuple[Series, list[int], bool]] = [
        (listed, [2, 5, 6], False),
        (early, [6, 2, 3, 2, 0, -1, engine.MAX_EPISODE_NUMBER + 1, 5], False),
        (early, [2, 9, 9], True),
        (listed, [], False),
        (empty, [1, 2], False),
        (empty, [3], True),
        (listed, list(range(2, 800)), False),
        (early, [engine.MAX_EPISODE_NUMBER], False),
        (box, [2, 5], False),
        (box, [2, 5], True),
        (short, [2, 6], False),
        (short, [6], True),
    ]
    values = js_values(
        [
            call("report.notListedResults", js_series(series), numbers, {"again": again})
            for series, numbers, again in cases
        ]
    )
    rows = []
    for index, ((series, numbers, again), value) in enumerate(zip(cases, values, strict=True)):
        python = [js_result(r) for r in engine.not_listed_results(series, numbers, again=again)]
        rows.append((index, python, value))
    assert_same(rows)
    assert len(values[6]) == engine.MAX_NOT_LISTED_ROWS
    assert [row["message"] for row in values[1]] == [
        models.NOT_LISTED_MESSAGE,
        models.NOT_LISTED_EARLY_END_MESSAGE,
        models.NOT_LISTED_EARLY_END_MESSAGE,
    ]
    assert [[row["message"] for row in value] for value in values[8:]] == [
        ["not in DramaBox's list", "not in DramaBox's list"],
        ["not in DramaBox's list this time", "not in DramaBox's list this time"],
        ["not in NetShort's list", "not in NetShort's list: it ended early"],
        ["not in NetShort's list this time"],
    ]
    # every source's row reads as a row of a number its list lacks, in both front ends
    rows_of = [row for value in values for row in value]
    flags = js_values([call("report.isNotListed", row) for row in rows_of])
    assert flags == [True] * len(rows_of)
    assert all(
        engine.is_not_listed(r)
        for series, numbers, again in cases
        for r in engine.not_listed_results(series, numbers, again=again)
    )


def test_batch_status_not_started_and_dedupe_match() -> None:
    report = engine.series_report(None, [], series_id="S1")
    runs = [
        engine.SeriesRun(
            SeriesRef("S1"), None, [], report, "boom", True, 4, error_kind="discovery"
        ),
        engine.SeriesRun(
            SeriesRef("S1"), None, [], report, "not started: x", False, 5, error_kind="not-started"
        ),
        engine.SeriesRun(
            SeriesRef("S1"), None, [], replace(report, skipped_complete=True), None, False, 0
        ),
        engine.SeriesRun(SeriesRef("S1"), None, [], replace(report, complete=True), None, False, 0),
        engine.SeriesRun(SeriesRef("S1"), None, [], report, None, False, 0),
        engine.SeriesRun(
            SeriesRef("S1"),
            Series("S1", "Listed", []),
            [],
            replace(report, name=None, stopped="429"),
            None,
            True,
            5,
        ),
        engine.SeriesRun(SeriesRef("S9"), None, [], replace(report, name=None), "", True, 5),
        engine.SeriesRun(
            SeriesRef("S9"), None, [], replace(report, name="R", stopped=None), None, True, 5
        ),
    ]
    shapes = [
        {
            "ref": {"seriesId": run.ref.series_id},
            "series": js_series(run.series) if run.series else None,
            "report": js_report(run.report),
            "error": run.error,
            "errorKind": run.error_kind,
        }
        for run in runs
    ]
    rng = random.Random(FUZZ_SEED)
    ref_lists = [
        [SeriesRef(rng.choice(["1", "2", "3", "4"])) for _ in range(rng.randint(0, 8))]
        for _ in range(100)
    ]
    calls = [call("report.batchStatus", shape) for shape in shapes]
    calls += [call("report.notStartedMessage", shape) for shape in shapes]
    calls += [
        call("report.dedupeRefs", [{"kind": "series", "seriesId": r.series_id} for r in refs])
        for refs in ref_lists
    ]
    values = js_values(calls)
    count = len(shapes)
    assert_same(
        [
            (index, cli.batch_status(run), value)
            for index, (run, value) in enumerate(zip(runs, values[:count], strict=True))
        ]
    )
    assert_same(
        [
            (index, engine.not_started_message(run), value)
            for index, (run, value) in enumerate(zip(runs, values[count : 2 * count], strict=True))
        ]
    )
    rows = []
    for refs, value in zip(ref_lists, values[2 * count :], strict=True):
        kept, notes = engine.dedupe_refs(refs)
        rows.append(
            (
                [r.series_id for r in refs],
                ([r.series_id for r in kept], notes),
                ([r["seriesId"] for r in value["kept"]], value["notes"]),
            )
        )
    assert_same(rows)


def test_the_text_box_follows_the_from_file_rules(tmp_path: Path) -> None:
    import argparse

    texts = [
        f"# my list\n\n{SERIES_ID}\n"
        f"https://www.tiktok.com/shortdrama/episode/{SECOND_SERIES_ID}/3  # second\n",
        f"\ufeff{SERIES_ID}\r\n{SERIES_ID}\r{PAID_SERIES_ID}\n   \n\t# tab comment\n",
        f"  {SERIES_ID}\t#x\n{SERIES_ID}#not a comment\n",
        f"{SERIES_ID}\u3000# ideographic space before the hash\n\x85{PAID_SERIES_ID}\x85\n",
        "",
        "\n\n# only comments\n",
    ]
    parser = argparse.ArgumentParser()
    values = js_values([call("urls.parseSeriesList", text) for text in texts])
    rows = []
    for index, (text, value) in enumerate(zip(texts, values, strict=True)):
        path = tmp_path / f"list{index}.txt"
        path.write_text(text, encoding="utf-8", newline="")
        lines = cli._read_series_file(path, parser)
        expected_refs: list[SeriesRef] = []
        problems = 0
        for _, line in lines:
            try:
                ref = urls.parse_input(line)
            except UnsupportedUrlError:
                problems += 1
                continue
            assert isinstance(ref, SeriesRef)
            expected_refs.append(ref)
        kept, notes = engine.dedupe_refs(expected_refs)
        rows.append(
            (
                index,
                ([r.series_id for r in kept], notes, len(lines), problems),
                (
                    [r["seriesId"] for r in value["refs"]],
                    value["notes"],
                    value["lines"],
                    len(value["errors"]),
                ),
            )
        )
    assert_same(rows)


# --------------------------------------------------------------------------- cooldown


@pytest.fixture
def half_hour_time_zone() -> Any:
    """Local time five and a half hours ahead of UTC, for this process and the node it starts:
    the HH:MM of the cooldown texts must be the same local clock in both."""
    import os

    previous = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Kolkata"
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            del os.environ["TZ"]
        else:
            os.environ["TZ"] = previous
        time.tzset()


def js_cooldown(value: cooldown.Cooldown) -> dict[str, Any]:
    return {
        "until": value.until,
        "reason": value.reason,
        "source": value.source,
        "recordedAt": value.recorded_at,
        # 5.1.0: the site that refused, None for TikTok's refusal
        "site": value.site,
    }


@pytest.mark.usefixtures("half_hour_time_zone")
def test_the_cooldown_texts_and_records_match() -> None:
    start = 1761200000.0
    cooldowns = [
        cooldown.Cooldown(
            start + 1800, f"episode 2 failed-blocked: {BLOCKED_MESSAGE}", "browser", start
        ),
        cooldown.Cooldown(start + 1800.5, "rate limited", "discovery", None),
        cooldown.Cooldown(start + 59, "r", "web", start - 1741),
        cooldown.Cooldown(start + 7.25, "", "", start + 3),
    ]
    nows = (
        start,
        start + 0.5,
        start + 59,
        start + 60,
        start + 61,
        start + 1799.2,
        start + 1800,
        start + 1801,
        start + 9999,
    )
    lift = f"delete {cooldown.cooldown_path()} to lift it, at your own risk"
    cases = [(item, now) for item in cooldowns for now in nows]
    calls: list[dict[str, Any]] = []
    for item, now in cases:
        calls += [
            call("cooldown.cooldownMessage", js_cooldown(item), {"now": now, "lift": lift}),
            call("cooldown.cooldownSummary", js_cooldown(item), {"now": now}),
            call("cooldown.secondsLeft", js_cooldown(item), now),
            call("cooldown.minutesLeft", js_cooldown(item), now),
            call("cooldown.isActive", js_cooldown(item), now),
            call("cooldown.cooldownStopReason", js_cooldown(item)),
        ]
    epochs = [start + step * 977.3 for step in range(-30, 60)] + [0.0, 59.999, 86399.5]
    calls += [call("cooldown.clockTime", epoch) for epoch in epochs]
    values = js_values(calls)
    rows = []
    for index, (item, now) in enumerate(cases):
        got = values[index * 6 : index * 6 + 6]
        expected = [
            cooldown.cooldown_message(item, now=now),
            cooldown.cooldown_summary(item, now=now),
            item.seconds_left(now),
            item.minutes_left(now),
            item.active(now),
            f"cooldown until {cooldown.clock_time(item.until)}",
        ]
        rows.append(((index, now), expected, got))
    rows += [
        (epoch, cooldown.clock_time(epoch), got)
        for epoch, got in zip(epochs, values[len(cases) * 6 :], strict=True)
    ]
    assert_same(rows)
    assert values[0].endswith(lift) and "(30 min left)" in values[0]


@pytest.mark.usefixtures("half_hour_time_zone")
def test_recording_and_reading_a_cooldown_match() -> None:
    start = 1761200000.25
    reasons = (
        "blocked",
        "  multi\n\nline\treason  ",
        "",
        "   ",
        "x" * 300,
        "\u00e9" * 250,
        "\U0001f600" * 250,
        "nel\x85sep\x1cx",
        "bom\ufeffkept",
    )
    made = js_values(
        [
            call("cooldown.makeCooldown", reason, "browser", {"now": start, "minutes": 30})
            for reason in reasons
        ]
    )
    rows = []
    for reason, value in zip(reasons, made, strict=True):
        recorded = cooldown.record_block(reason, "browser", now=start)
        stored = json.loads(cooldown.cooldown_path().read_text(encoding="utf-8"))
        rows.append((reason, (js_cooldown(recorded), stored), (value["cooldown"], value["record"])))
    assert_same(rows)
    raws: list[Any] = [
        {"until": start + 1800, "reason": "a", "source": "web", "recorded_at": start},
        {"until": "x"},
        {"until": True},
        {},
        [],
        "text",
        None,
        {"until": 5, "reason": 7, "source": None, "recorded_at": False},
        {"until": 1e300, "reason": "  a\n b ", "source": "web", "recorded_at": 3},
        {"until": 12.5, "reason": "", "recorded_at": "5"},
    ]
    parsed = js_values([call("cooldown.parseCooldown", raw) for raw in raws])
    rows = []
    for raw, value in zip(raws, parsed, strict=True):
        cooldown.cooldown_path().write_text(json.dumps(raw), encoding="utf-8")
        read = cooldown.read_cooldown()
        rows.append((raw, js_cooldown(read) if read is not None else None, value))
    assert_same(rows)


# --------------------------------------------------------------------------- pacing


class ScriptedRandom(random.Random):
    """A random source whose ``random()`` returns the given draws in turn (``uniform(a, b)`` is
    ``a + (b - a) * random()``, the same arithmetic as the extension's Rng)."""

    def __init__(self, draws: list[float]) -> None:
        super().__init__(0)
        self.draws = list(draws)

    def random(self) -> float:
        return self.draws.pop(0)


PACING_OPTIONS = (
    DownloadOptions(),
    DownloadOptions(pace="human"),
    DownloadOptions(rest_every=3, long_rest_every=5),
    DownloadOptions(rest_every=0, long_rest_every=0, max_consecutive_failures=0),
    DownloadOptions(
        delay_min_s=6.5, delay_max_s=6.5, rest_min_s=90.0, rest_max_s=90.0, pace="human"
    ),
)
PACING_STATES = (
    (0, None, 0),
    (3, 100.0, 1),
    (5, 100.0, 2),
    (100, 100.0, 0),
    (200, 50.0, 2),
    (99, 0.0, 0),
)
CLOCKS = (105.0, 999.9, 1000.0, 5100.0)
DRAWS = (0.0, 0.25, 0.5, 0.999)


def test_the_pause_before_every_attempt_and_between_series_match() -> None:
    previous_episodes = (
        None,
        Episode(1, "1", "t", "s"),
        Episode(1, "1", "t", "s", duration_s=3),
        Episode(1, "1", "t", "s", duration_s=120),
        Episode(1, "1", "t", "s", duration_s=400),
    )
    rng = random.Random(FUZZ_SEED)
    cases = []
    for options in PACING_OPTIONS:
        for state in PACING_STATES:
            for now in CLOCKS:
                for _ in range(6):
                    cases.append(
                        (
                            options,
                            state,
                            now,
                            rng.choice((0, 1, 3, 9, 10, 20)),
                            rng.choice(previous_episodes),
                            rng.choice(DRAWS),
                        )
                    )
    calls: list[dict[str, Any]] = []
    for options, (attempts, last, streak), now, made, previous, draw in cases:
        pacing = {
            "$pacing": {
                "runAttempts": attempts,
                "lastNetworkAt": last,
                "consecutiveFailures": streak,
            }
        }
        prev = {"durationS": previous.duration_s} if previous is not None else None
        calls += [
            call(
                "parity.pauseBeforeAttempt",
                js_pacing_options(options),
                {"$rng": [draw]},
                pacing,
                {"$clock": [now]},
                made,
                prev,
            ),
            call(
                "parity.pauseBetweenSeries",
                js_pacing_options(options),
                {"$rng": [draw]},
                pacing,
                {"$clock": [now]},
            ),
            call("parity.longRestDue", js_pacing_options(options), pacing, {"$clock": [now]}),
        ]
    values = js_values(calls)
    rows = []
    for index, (options, (attempts, last, streak), now, made, previous, draw) in enumerate(cases):
        got = values[index * 3 : index * 3 + 3]
        before = engine.PacingState(attempts, last, streak)
        kind, seconds = engine._pause_before_attempt(
            options, ScriptedRandom([draw]), before, lambda now=now: now, made, previous
        )
        rows.append(
            (
                (index, "before"),
                ({"kind": kind, "seconds": seconds}, js_pacing(before)),
                (got[0]["pause"], got[0]["pacing"]),
            )
        )
        between = engine.PacingState(attempts, last, streak)
        pauses: list[tuple[str, float]] = []
        engine._pause_between_series(
            options,
            ScriptedRandom([draw]),
            between,
            lambda now=now: now,
            lambda k, s, pauses=pauses: pauses.append((k, s)),
            lambda _s: None,
        )
        js_between = dict(got[1]["pacing"])
        if got[1]["pause"]["kind"] == engine.LONG_REST:
            js_between["runAttempts"] = 0  # the caller's duty once the break is slept
        js_pause = got[1]["pause"]
        rows.append(
            (
                (index, "series"),
                (pauses, js_pacing(between)),
                (
                    [(js_pause["kind"], js_pause["seconds"])] if js_pause["seconds"] > 0 else [],
                    js_between,
                ),
            )
        )
        due = engine.PacingState(attempts, last, streak)
        rows.append(
            (
                (index, "due"),
                (engine.long_rest_due(options, due, lambda now=now: now), js_pacing(due)),
                (got[2]["due"], got[2]["pacing"]),
            )
        )
    assert_same(rows)
    kinds = {row[1][0]["kind"] for row in rows if row[0][1] == "before"}
    assert kinds == {engine.PACE, engine.REST, engine.LONG_REST}


class ScriptedDownloader:
    """A downloader that answers each episode with the next scripted ``(status, message)``."""

    def __init__(self, queue: list[tuple[DownloadStatus, str]]) -> None:
        self.queue = queue

    def download(self, episode: Episode, options: DownloadOptions) -> DownloadResult:
        status, message = self.queue.pop(0)
        return DownloadResult(episode, status, message=message)


def test_the_stop_rules_of_download_series_match(tmp_path: Path) -> None:
    """Scripted downloads through engine.download_series and the same results through the
    extension's afterResult: the same stop, the same summary, the same `stopped: \u2026` reason."""
    ds = DownloadStatus
    scripts = [
        [
            (ds.DONE, "ok"),
            (ds.FAILED, "f1"),
            (ds.FAILED_UNAVAILABLE, "f2"),
            (ds.FAILED, "f3"),
            (ds.DONE, "x"),
        ],
        [(ds.FAILED, ""), (ds.DONE, "ok"), (ds.FAILED, "a"), (ds.FAILED, "b"), (ds.FAILED, "c")],
        [(ds.DONE, "ok"), (ds.FAILED_RATE_LIMITED, "rate limited (HTTP 429)"), (ds.DONE, "x")],
        [(ds.FAILED_BLOCKED, BLOCKED_MESSAGE), (ds.DONE, "x")],
        [(ds.FAILED_LOGIN, ""), (ds.DONE, "x")],
        [(ds.FAILED, "a"), (ds.FAILED, "b"), (ds.DONE, "ok"), (ds.FAILED, "c"), (ds.DONE, "y")],
    ]
    for index, script in enumerate(scripts):
        cooldown.clear_cooldown()
        episodes = [Episode(n, f"i{n}", f"t{n}", "S1") for n in range(1, len(script) + 1)]
        series = Series("S1", "Name", episodes)
        queue = list(script)
        stops: list[str] = []
        pacing = engine.PacingState()
        results = engine.download_series(
            series,
            episodes,
            DownloadOptions(out_dir=tmp_path / str(index)),
            downloader=ScriptedDownloader(queue),
            sleep=lambda _s: None,
            rng=random.Random(1),
            pacing=pacing,
            clock=lambda: 50.0,
            on_stop=stops.append,
        )
        made = len(script) - len(queue)
        fresh = {"$pacing": {"runAttempts": 0, "lastNetworkAt": None, "consecutiveFailures": 0}}
        scripted = [
            {"episode": {"number": n}, "status": status.value, "message": message}
            for n, (status, message) in enumerate(script, start=1)
        ]
        replay = js_values(
            [
                call(
                    "parity.afterResults",
                    js_pacing_options(DownloadOptions()),
                    fresh,
                    {"$clock": [50.0]},
                    scripted,
                )
            ]
        )[0]
        # the extension stops at the same result, with the run's attempts counted alike
        assert replay["made"] == made, index
        assert replay["pacing"]["runAttempts"] == made, index
        js_stop = replay["stop"]
        stopped_rows = [r.message for r in results if r.message.startswith(engine.STOPPED_PREFIX)]
        if js_stop is None:
            assert stops == [] and stopped_rows == [], index
            assert pacing.consecutive_failures == replay["pacing"]["consecutiveFailures"], index
            continue
        assert stops == [js_stop["summary"]], index
        assert all(
            message == f"{engine.STOPPED_PREFIX}{js_stop['reason']}" for message in stopped_rows
        ), index
        assert js_stop["block"] == (results[made - 1].status in engine.BLOCK_STATUSES)


def test_the_pacing_checks_descriptions_and_announcements_match(
    capsys: pytest.CaptureFixture[str],
) -> None:
    invalid = [
        {"delay_min_s": -1.0},
        {"delay_max_s": 2.0},
        {"rest_min_s": -0.5},
        {"long_rest_max_s": 10.0},
        {"rest_every": -1},
        {"long_rest_every": -2},
        {"pace": "slow"},
        {"pace": "Human"},
        {"pace": ""},
        {"delay_min_s": 1234567.0, "delay_max_s": 1.5},
        {"delay_min_s": 0.00001, "delay_max_s": 0.0},
        {},
        {"pace": "human", "delay_min_s": 0.5, "delay_max_s": 0.5, "rest_every": 0},
    ]
    described = [
        *PACING_OPTIONS,
        DownloadOptions(max_consecutive_failures=1),
        DownloadOptions(rest_min_s=75.5, rest_max_s=75.5),
    ]
    announcements = [
        (engine.PACE, 7.4, 0, 0),
        (engine.PACE, 6.5, 0, 0),
        (engine.PACE, 0.25, 0, 0),
        (engine.PACE, 0.0, 0, 0),
        (engine.REST, 95.5, 10, 10),
        (engine.REST, 60.0, 3, 3),
        (engine.SERIES_REST, 120.0, 0, 7),
        (engine.LONG_REST, 1350.0, 4, 100),
        (engine.LONG_REST, 990.0, 0, 200),
        (engine.LONG_REST, 2.5 * 60, 1, 0),
    ]
    calls = [
        call(
            "pacing.pacingProblem",
            js_pacing_options(replace(DownloadOptions(), **change)),
            {"testMode": True},
        )
        for change in invalid
    ]
    calls += [call("pacing.describePacing", js_pacing_options(options)) for options in described]
    calls += [
        call("pacing.describeBatchPacing", js_pacing_options(options)) for options in described
    ]
    calls += [
        call("pacing.pauseMessage", kind, seconds, {"downloads": d, "runAttempts": a})
        for kind, seconds, d, a in announcements
    ]
    values = js_values(calls)
    rows = []
    for change, value in zip(invalid, values[: len(invalid)], strict=True):
        expected = outcome(engine.validate_pacing, replace(DownloadOptions(), **change))
        rows.append((change, expected[1] if expected[0] == "error" else None, value))
    offset = len(invalid)
    for options, value in zip(described, values[offset : offset + len(described)], strict=True):
        rows.append((options.pace, cli.describe_pacing(options), value))
    offset += len(described)
    for options, value in zip(described, values[offset : offset + len(described)], strict=True):
        rows.append((options.pace, cli.describe_batch_pacing(options), value))
    offset += len(described)
    for (kind, seconds, downloads, attempts), value in zip(
        announcements, values[offset:], strict=True
    ):
        printer = cli._RunPrinter(engine.PacingState(run_attempts=attempts))
        printer._downloads = downloads
        printer.pause(kind, seconds)
        printed = capsys.readouterr().err
        rows.append(((kind, seconds), printed.removeprefix("  \u2026 ").rstrip("\n"), value))
    assert_same(rows)


# --------------------------------------------------------------------------- the per-series state

STATE_NAMES = ("a.mp4", "b.mp4", "c.mp4", "d.mp4")
STATE_MESSAGES = (
    models.DRM_MESSAGE,
    f"{models.DRM_MESSAGE} (more)",
    models.DRM_REMEMBERED_MESSAGE,
    PAYLOAD_DRM_MESSAGE,
    f"{models.DRM_MARK} (isDrm=True): DramaFetch does not decrypt it",
    "looks locked: isLocked=True",
    "",
    "boom",
)


def state_plans() -> list[dict[str, Any]]:
    """Seeded sequences of record / mark complete / clear complete over five episodes."""
    plans = []
    for seed in range(160):
        rng = random.Random(seed)
        existing = rng.sample(STATE_NAMES, rng.randint(0, len(STATE_NAMES)))
        ops: list[dict[str, Any]] = []
        for step in range(rng.randint(1, 14)):
            roll = rng.random()
            if roll < 0.8:
                number = rng.randint(1, 5)
                ops.append(
                    {
                        "op": "record",
                        "number": number,
                        "status": rng.choice(list(DownloadStatus)).value,
                        "path": rng.choice((None, *STATE_NAMES)),
                        "message": rng.choice(STATE_MESSAGES),
                        "now": 1761200000 + step,
                    }
                )
            elif roll < 0.93:
                ops.append(
                    {
                        "op": "markComplete",
                        "when": rng.choice((1761200000.0, 1761200000.75, 1761203600.9999996)),
                        "episodes": rng.randint(0, 5),
                    }
                )
            else:
                ops.append({"op": "clearComplete"})
        plans.append({"existing": existing, "ops": ops})
    return plans


def js_state_op(op: dict[str, Any]) -> dict[str, Any]:
    if op["op"] != "record":
        return op
    result = {
        "episode": {"number": op["number"], "itemId": f"id{op['number']}"},
        "status": op["status"],
        "path": op["path"],
        "message": op["message"],
    }
    return {"op": "record", "result": result, "now": op["now"]}


def python_state(directory: Path, plan: dict[str, Any]) -> manifest.Manifest:
    directory.mkdir(parents=True)
    for name in plan["existing"]:
        (directory / name).write_bytes(b"video")
    kept = manifest.Manifest(directory, "S1", "Name")
    for op in plan["ops"]:
        if op["op"] == "record":
            episode = Episode(op["number"], f"id{op['number']}", "t", "S1")
            path = directory / op["path"] if op["path"] else None
            kept.record(
                DownloadResult(
                    episode, DownloadStatus(op["status"]), path=path, message=op["message"]
                )
            )
        elif op["op"] == "markComplete":
            kept.mark_complete(op["when"], op["episodes"])
        else:
            kept.clear_complete()
    return kept


def entries_of(episodes: dict[str, Any]) -> dict[int, tuple[Any, ...]]:
    return {
        int(key): (e["number"], e["item_id"], e["status"], e["path"], e["message"])
        for key, e in episodes.items()
    }


def test_the_state_follows_the_manifest_rules(tmp_path: Path) -> None:
    plans = state_plans()
    numbers = [1, 2, 3, 4, 5, 6]
    values = js_values(
        [
            call(
                "parity.stateRun",
                {
                    "seriesId": "S1",
                    "seriesName": "Name",
                    "ops": [js_state_op(op) for op in plan["ops"]],
                    "existing": plan["existing"],
                    "numbers": numbers,
                },
            )
            for plan in plans
        ]
    )
    saved = []
    rows = []
    for index, (plan, value) in enumerate(zip(plans, values, strict=True)):
        directory = tmp_path / f"series{index}"
        kept = python_state(directory, plan)
        on_disk = (
            json.loads(manifest.manifest_path(directory).read_text(encoding="utf-8"))
            if kept.entries or kept.complete_at
            else None
        )
        saved.append(on_disk)
        expected = {
            "entries": {
                n: (e.number, e.item_id, e.status, e.path, e.message)
                for n, e in kept.entries.items()
            },
            "complete": (kept.complete_at, kept.complete_episodes, kept.complete_rule),
            "doneEntries": [[n, path.name] for n, path in kept.done_entries()],
            "missingFiles": kept.missing_files(),
            "lockedNumbers": kept.locked_numbers(),
            "drmProtected": [kept.drm_protected(n) for n in numbers],
            "isDone": [kept.is_done(n) for n in numbers],
            "completeSince": kept.complete_since(),
            "completeTrusted": kept.complete_trusted(),
        }
        state = value["state"]
        got = {
            "entries": entries_of(state["episodes"]),
            "complete": (state["complete_at"], state["complete_episodes"], state["complete_rule"]),
            "doneEntries": value["doneEntries"],
            "missingFiles": value["missingFiles"],
            "lockedNumbers": value["lockedNumbers"],
            "drmProtected": value["drmProtected"],
            "isDone": value["isDone"],
            "completeSince": value["completeSince"],
            "completeTrusted": value["completeTrusted"],
        }
        rows.append((index, expected, got))
        # what the extension stores reads back as itself
        rows.append(
            (
                (index, "reread"),
                entries_of(state["episodes"]),
                entries_of(value["reread"]["episodes"]),
            )
        )
    assert_same(rows)
    assert sum(1 for value in values if any(value["drmProtected"])) >= 20
    assert sum(1 for value in values if value["state"]["complete_at"]) >= 20
    # the Python tool's dramafetch.json is a state the extension reads as the Python tool does
    readable = [(index, raw) for index, raw in enumerate(saved) if raw is not None]
    reread = js_values([call("state.readState", raw, "S1") for _, raw in readable])
    rows = []
    for (index, _raw), value in zip(readable, reread, strict=True):
        read = manifest.read_manifest(tmp_path / f"series{index}", "S1")
        assert read is not None
        expected = (
            {
                n: (e.number, e.item_id, e.status, e.path, e.message)
                for n, e in read.entries.items()
            },
            read.complete_at,
            read.complete_episodes,
            read.complete_rule,
            read.series_name,
        )
        rows.append(
            (
                index,
                expected,
                (
                    entries_of(value["episodes"]),
                    value["complete_at"],
                    value["complete_episodes"],
                    value["complete_rule"],
                    value["series_name"],
                ),
            )
        )
    assert_same(rows)
    # 3.0.1: every mark written now carries the rule in force, in both front ends
    assert all(
        value["state"]["complete_rule"] == manifest.COMPLETE_RULE
        for value in values
        if value["state"]["complete_at"]
    )


def test_report_rows_and_the_complete_skip_match(tmp_path: Path) -> None:
    """report_rows over a manifest, and the complete skip (24 h, every file still there, the
    locked entries reported with RECHECK_HINT) over the same manifest, both through the state."""
    rng = random.Random(FUZZ_SEED)
    out_dir = tmp_path / "out"
    cases = []
    for index in range(60):
        series_id = f"77{index:017d}"
        directory = out_dir / f"Name {index} [{series_id}]"
        directory.mkdir(parents=True)
        kept = manifest.Manifest(directory, series_id, f"Name {index}")
        episodes = [
            report_episode(n, rng.choice(["free", "unlocked", "locked"])) for n in range(1, 7)
        ]
        episodes = [replace(e, series_id=series_id) for e in episodes]
        statuses = (
            DownloadStatus.DONE,
            DownloadStatus.SKIPPED_EXISTS,
            DownloadStatus.SKIPPED_LOCKED,
            DownloadStatus.FAILED_UNAVAILABLE,
            DownloadStatus.FAILED,
        )
        for episode in episodes:
            if rng.random() < 0.8:
                status = rng.choice(statuses)
                path = directory / f"E{episode.number:02d}.mp4"
                if (
                    status in (DownloadStatus.DONE, DownloadStatus.SKIPPED_EXISTS)
                    and rng.random() < 0.9
                ):
                    path.write_bytes(b"v")
                message = (
                    rng.choice(STATE_MESSAGES) if status is not DownloadStatus.DONE else "saved"
                )
                kept.record(
                    DownloadResult(
                        episode, status, path=path if status.ok else None, message=message
                    )
                )
        on_disk = [n for n, _ in kept.done_entries()]
        if rng.random() < 0.8:
            kept.mark_complete(1761200000.0, rng.choice([len(on_disk), len(on_disk) + 1, 0]))
            if rng.random() < 0.3:  # 3.0.1: a mark of 3.0.0 or earlier — no rule, never a skip
                path = manifest.manifest_path(directory)
                data = json.loads(path.read_text(encoding="utf-8"))
                data.pop("complete_rule")
                path.write_text(json.dumps(data), encoding="utf-8")
        series = Series(series_id, f"Name {index}", episodes)
        covered = rng.sample(episodes, rng.randint(0, 3))
        results = [
            locked_result(e) if e.locked else DownloadResult(e, DownloadStatus.DONE, message="d")
            for e in covered
        ]
        cases.append(
            (
                series_id,
                directory,
                series,
                results,
                rng.choice([-5.0, 0.0, 3600.0, 86399.0, 86400.0]),
            )
        )
    calls: list[dict[str, Any]] = []
    for series_id, directory, series, results, age in cases:
        raw = json.loads(manifest.manifest_path(directory).read_text(encoding="utf-8"))
        present = sorted(str(Path(p.name)) for p in directory.iterdir() if p.suffix == ".mp4")
        calls.append(
            call(
                "parity.reportRows",
                js_series(series),
                [js_result(r) for r in results],
                raw,
                series_id,
                {"$exists": present},
            )
        )
        calls.append(
            call(
                "parity.completeSkip",
                raw,
                {"seriesId": series_id, "nowS": 1761200000.0 + age},
                {"$exists": present},
            )
        )
    values = js_values(calls)
    rows = []
    for index, (series_id, directory, series, results, age) in enumerate(cases):
        read = manifest.read_manifest(directory, series_id)
        expected_rows = [
            (r.episode.number, r.status.value, r.message, r.path.name if r.path else None)
            for r in engine.report_rows(series, results, read)
        ]
        got_rows = [
            (
                r["episode"]["number"],
                r["status"],
                r["message"],
                Path(r["path"]).name if r["path"] else None,
            )
            for r in values[index * 2]
        ]
        rows.append(((index, "rows"), expected_rows, got_rows))
        options = DownloadOptions(out_dir=out_dir)
        skipped = engine._skip_if_complete(
            SeriesRef(series_id), options, lambda age=age: 1761200000.0 + age
        )
        got = values[index * 2 + 1]
        if skipped is None:
            rows.append(((index, "skip"), None, got))
            continue
        run, start = skipped
        expected = {
            "results": [
                [r.episode.number, r.episode.item_id, r.episode.title, r.status.value, r.message]
                for r in run.results
            ],
            "report": engine.report_to_dict(run.report),
            "name": start.name,
        }
        rows.append(((index, "skip"), expected, got))
    assert_same(rows)
    assert sum(1 for value in values[1::2] if value is not None) >= 5
    assert any(
        value is not None and engine.RECHECK_HINT in value["report"]["line"]
        for value in values[1::2]
    )


def test_a_complete_mark_without_the_rule_in_force_never_skips(tmp_path: Path) -> None:
    """3.0.1 (§10): a complete mark records the completeness rule it was written under
    (``complete_rule``); one without it — written by 3.0.0 or earlier — or under another rule is
    read (no error, nothing moved aside) but never skips, in either front end; an odd value is
    forgotten like the rest of the completeness memory."""
    out_dir = tmp_path / "out"
    variants: list[tuple[str, Any]] = [
        ("the rule in force", manifest.COMPLETE_RULE),
        ("no rule (3.0.0)", "absent"),
        ("an older rule", 1),
        ("a later rule", manifest.COMPLETE_RULE + 1),
        ("true", True),
        ("a string", str(manifest.COMPLETE_RULE)),
        ("zero", 0),
        ("null", None),
    ]
    calls: list[dict[str, Any]] = []
    cases = []
    for index, (why, rule) in enumerate(variants):
        series_id = f"78{index:017d}"
        directory = out_dir / f"Name {index} [{series_id}]"
        directory.mkdir(parents=True)
        video = directory / "E01.mp4"
        video.write_bytes(b"v")
        kept = manifest.Manifest(directory, series_id, f"Name {index}")
        episode = Episode(1, "id-1", "t1", series_id, series_name=f"Name {index}")
        kept.record(DownloadResult(episode, DownloadStatus.DONE, path=video, message="saved"))
        kept.mark_complete(1761200000.0, 1)
        path = manifest.manifest_path(directory)
        data = json.loads(path.read_text(encoding="utf-8"))
        if rule == "absent":
            data.pop("complete_rule")
        else:
            data["complete_rule"] = rule
        path.write_text(json.dumps(data), encoding="utf-8")
        cases.append((why, series_id, directory, rule))
        calls.append(
            call(
                "parity.completeSkip",
                data,
                {"seriesId": series_id, "nowS": 1761200000.0 + 3600},
                {"$exists": ["E01.mp4"]},
            )
        )
        calls.append(call("state.readState", data, series_id))
    values = js_values(calls)
    rows = []
    for index, (why, series_id, directory, rule) in enumerate(cases):
        read = manifest.read_manifest(directory, series_id)
        assert read is not None, why  # readable, whatever the rule says
        skipped = engine._skip_if_complete(
            SeriesRef(series_id), DownloadOptions(out_dir=out_dir), lambda: 1761200000.0 + 3600
        )
        trusted = rule == manifest.COMPLETE_RULE and not isinstance(rule, bool)
        assert (skipped is not None) is trusted, why
        assert read.complete_trusted() is trusted, why
        assert read.complete_at is not None and read.complete_episodes == 1, why
        js_skip, js_state = values[index * 2], values[index * 2 + 1]
        rows.append(((why, "skips"), skipped is not None, js_skip is not None))
        rows.append(((why, "rule"), read.complete_rule, js_state["complete_rule"]))
        rows.append(((why, "mark"), read.complete_at, js_state["complete_at"]))
    assert_same(rows)


# --------------------------------------------------------------------------- Python's text rules


def test_the_python_text_helpers_match() -> None:
    texts = [value for value in FUZZ_SCALARS if isinstance(value, str)] + list(NAMES) + list(INPUTS)
    texts += [
        "\x1c\x1d x \x1e\x1f",
        "\x85\u2028\u2029\u3000a\u3000",
        "'",
        '"',
        "'\"",
        "\\",
        "\ud800",
        "\U0010ffff",
    ]
    floats = [
        0.0,
        -0.0,
        4.0,
        9.0,
        0.5,
        1234567.0,
        999999.5,
        1e-05,
        0.0001,
        123456.0,
        1e16,
        2.5e-07,
        100.0,
        60.25,
        -2.5,
        1 / 3,
        15.0,
        30.0,
        0.00012345678,
    ]
    fixed = [
        (x, digits)
        for x in (
            6.5,
            7.5,
            0.25,
            0.75,
            2.675,
            1.5,
            0.5,
            95.4,
            22.5,
            -2.5,
            0.05,
            1e-07,
            1350.0,
            59.9999,
        )
        for digits in (0, 1, 2)
    ]
    fractions = [0.5, 1e-05, 2.5e-07, 0.0001, 123.456, 1 / 3, 1e-300, 4.5e15 + 0.5, -0.25]
    decimals = [
        "12",
        "-12",
        "--1",
        "+1",
        "-",
        "",
        "\u0663\u0664",
        "\u00b2",
        "1\u00b2",
        "\uff11\uff12",
        "1_0",
        "\U0001d7ce\U0001d7cf",
        "7" * 4301,
        "0",
        "-0",
    ]
    calls = [call("messages.pyStrip", text) for text in texts]
    calls += [call("messages.pyRepr", text) for text in texts]
    calls += [call("messages.pyFormatG", x) for x in floats]
    calls += [call("messages.pyFormatFixed", x, digits) for x, digits in fixed]
    calls += [call("messages.pyNumberText", x) for x in fractions]
    calls += [call("messages.pyDecimalInt", text) for text in decimals]
    values = js_values(calls)
    expected = [text.strip() for text in texts] + [repr(text) for text in texts]
    expected += [f"{x:g}" for x in floats] + [f"{x:.{digits}f}" for x, digits in fixed]
    expected += [repr(x) for x in fractions]

    def python_int(text: str) -> int | None:
        if not text.lstrip("-").isdigit():
            return None
        try:
            return int(text)
        except ValueError:
            return None

    expected += [python_int(text) for text in decimals]
    inputs = [*texts, *texts, *floats, *fixed, *fractions, *decimals]
    assert_same([(inp, py, js) for inp, py, js in zip(inputs, expected, values, strict=True)])


# --------------------------------------------------------------------------- 5.1.0: the sites
#
# DramaBox and NetShort, free episodes only: the extension's `src/lib/sites/` against
# `dramafetch.sites` over the same inputs — the links (the owner's and their variants), every
# fixture page and generated pages of both sites, the episodes' own records, THE gate over the
# crafted records and a generated corpus of candidates, the refusal rule, the flight data, the
# small readers, the names, folders, texts and constants. A call that takes a site goes through
# the runner's `parity.site*` adapters (a site is functions, so it is named by its key).

SITE_FIXTURES = FIXTURES / "sites"
SITE_CRAFTED: list[dict[str, Any]] = json.loads(
    (SITE_FIXTURES / "crafted.json").read_text(encoding="utf-8")
)
SITE_MODULES: dict[str, Any] = {"dramabox": site_dramabox, "netshort": site_netshort}
DB_SITE_LINK = "https://www.dramabox.com/es/drama/42000026799/The-Racer-I-Should-Hate"
NS_SITE_LINK = "https://netshort.com/full-episodes/full-throttle-with-my-rival-2103011204422307841"
NS_SITE_ID = "2103011204422307841"
#: The drama page's addresses expire at this; the episode-1 voucher at 1797511800.
DB_LIST_EXPIRES = 1796508000
SITE_NOWS = (
    DB_LIST_EXPIRES - 30 * 3600,
    DB_LIST_EXPIRES - site_base.EXPIRY_MARGIN_S,
    DB_LIST_EXPIRES - site_base.EXPIRY_MARGIN_S - 1,
    DB_LIST_EXPIRES - 600,
    DB_LIST_EXPIRES,
    DB_LIST_EXPIRES + 1,
    1797000000,
    1797511800 - 60,
)


def site_page(name: str) -> str:
    return (SITE_FIXTURES / name).read_text(encoding="utf-8")


def js_site_episode(episode: Episode) -> dict[str, Any]:
    """A site's episode as `lib/sites` builds it: with its own page and its raw entry."""
    return {**js_episode(episode), "sitePageUrl": episode.site_page_url, "raw": episode.raw}


def js_site_series(series: Series) -> dict[str, Any]:
    listing = series.listing
    return {
        "seriesId": series.series_id,
        "name": series.name,
        "episodes": [js_site_episode(episode) for episode in series.episodes],
        "totalHint": series.total_hint,
        "warnings": list(series.warnings),
        "skippedItems": [js_skipped(item) for item in series.skipped_items],
        "itemsReceived": series.items_received,
        "missingNumbers": list(series.missing_numbers),
        "earlyEnd": series.early_end,
        "listing": None
        if listing is None
        else {
            "endpoint": listing.endpoint,
            "pages": [
                {
                    "kind": page.kind,
                    "cursorAsked": page.cursor_asked,
                    "countAsked": page.count_asked,
                    "listed": page.listed,
                    "items": page.items,
                    "numbers": list(page.numbers),
                    "hasMore": page.has_more,
                    "cursor": page.cursor,
                }
                for page in listing.pages
            ],
        },
    }


def js_answer(answer: site_base.PageAnswer) -> dict[str, Any]:
    return {"status": answer.status, "url": answer.url, "text": answer.text}


def js_media(media: site_base.EpisodeMedia) -> dict[str, Any]:
    return {
        "access": media.access,
        "hints": list(media.hints),
        "candidates": [
            {
                "url": candidate.url,
                "expiresAt": candidate.expires_at,
                "recordId": candidate.record_id,
                "recordNumber": candidate.record_number,
            }
            for candidate in media.candidates
        ],
        "coverUrl": media.cover_url,
        "durationS": media.duration_s,
        "source": media.source,
        "problem": media.problem,
    }


def js_check(check: site_base.MediaCheck) -> dict[str, Any]:
    return {"urls": list(check.urls), "reason": check.reason, "refresh": check.refresh}


def js_refusal(found: site_base.Refusal | None) -> dict[str, Any] | None:
    return None if found is None else {"rateLimited": found.rate_limited, "message": found.message}


def site_listing(key: str, ref: SeriesRef, text: str) -> tuple[str, Any]:
    """``("ok", series)`` or ``("error", message)`` of a site's ``parse_listing``."""
    module = SITE_MODULES[key]
    answer = site_base.PageAnswer(200, module.listing_url(ref), text)
    try:
        return "ok", module.parse_listing(ref, answer)
    except Exception as exc:  # DiscoveryError: compared by its message
        return "error", str(exc)


def site_ref(link: str) -> SeriesRef:
    ref = sites.parse_site_url(link)
    assert ref is not None, link
    return ref


SITE_INPUTS = (
    DB_SITE_LINK,
    "https://dramabox.com/drama/42000026799/The-Racer-I-Should-Hate/",
    "www.dramabox.com/es/drama/42000026799",
    "dramabox.com/drama/42000026799",
    "https://www.dramabox.com/zhHans/drama/42000026799?utm=x#top",
    "https://www.dramabox.com/es/video/42000026799_The-Racer-I-Should-Hate/701576084_Episode-9",
    "https://www.dramabox.com/video/42000026799_The-Racer/701576084_Episode-0",
    "https://www.dramabox.com/video/42000026799_The-Racer/701576084_episode-7",
    "https://www.dramaboxdb.com/es/movie/42000026799/The-Racer-I-Should-Hate",
    "https://www.dramaboxdb.com/movie/42000026799",
    "https://www.dramaboxdb.com/es/ep/42000026799_the-racer/701576076_Episode-1",
    "dramaboxdb.com/ep/42000026799_x/1_Episode-1234",
    "dramaboxdb.com/ep/42000026799_x/1_Episode-12345",
    "HTTPS://WWW.DRAMABOX.COM/ES/DRAMA/42000026799/X",
    "http://www.dramabox.com/drama/42000026799/x",
    "https://www.dramabox.com/drama/12345/x",
    "https://www.dramabox.com/drama/123456789012345678901/x",
    "https://www.dramabox.com/e/drama/42000026799",
    "https://www.dramabox.com/esp/drama/42000026799",
    "https://www.dramabox.com/es/drama/42000026799/a/b",
    "https://www.dramabox.com/es/",
    "https://www.dramabox.com/",
    "https://www.dramabox.com/drama/The-Racer-I-Should-Hate",
    "https://www.dramabox.com/es/drama/42000026799/x?next=https://netshort.com/episode/x-1",
    "https://www.dramabox.com/es/drama/42000026799/x?next=https://www.tiktok.com/x",
    "https://www.dramabox.com/es/drama/42000026799/x?ref=dramabox.com",
    "https://www.dramabox.com/es/drama/42000026799/x?ref=dramaboxdb.com/movie/1",
    "https://www.dramabox.com/es/drama/42000026799/x#DRAMABOX.COM/drama/1",
    f"{DB_SITE_LINK} {NS_SITE_LINK}",
    f"{DB_SITE_LINK},{NS_SITE_LINK}",
    f"{DB_SITE_LINK}{NS_SITE_LINK}",
    f"  <{DB_SITE_LINK}>  ",
    f"{DB_SITE_LINK}\n",
    f"{DB_SITE_LINK}\nfoo",
    f"{DB_SITE_LINK}\u2028",
    "https://www.dramabox.com.evil.example/drama/42000026799",
    "https://evil.example/www.dramabox.com/drama/42000026799",
    "https://www.dramabox.com:443/drama/42000026799",
    "https://user@www.dramabox.com/drama/42000026799",
    "https://www.dramabox.com/es/drama/\uff14\uff12000026799",
    "https://www.dramabox.com/es/drama/42000026799/\u00e9t\u00e9",
    "https://www.dramabox.com/\u0131t/drama/42000026799",
    "https://www.dramabox.com/i\u0130/drama/42000026799",
    "https://www.dramabox.com/\u212ao/drama/42000026799",
    "http\u017f://www.dramabox.com/drama/42000026799",
    "https://www.dramabox.co\u212a/drama/42000026799",
    "https://WWW.DRAMABOXDB.COM/MOVIE/42000026799",
    NS_SITE_LINK,
    f"{NS_SITE_LINK}/page/2",
    f"{NS_SITE_LINK}/page/12345",
    f"https://netshort.com/episode/full-throttle-with-my-rival-{NS_SITE_ID}-ep-2",
    f"https://netshort.com/episode/full-throttle-with-my-rival-{NS_SITE_ID}-ep-0",
    "https://netshort.com/es/episode/a-fondo-con-mi-enemigo-2103011204468445186",
    "web.netshort.com/es/episode/a-fondo-con-mi-enemigo-2103011204468445186-ep-3",
    f"https://web.netshort.com/full-episodes/x-{NS_SITE_ID}",
    f"https://www.netshort.com/full-episodes/full-throttle-with-my-rival-{NS_SITE_ID}",
    "https://netshort.com/full-episodes/full-throttle-with-my-rival-210301120442230784",
    "https://netshort.com/full-episodes/full-throttle-with-my-rival-21030112044223078412",
    f"https://netshort.com/full-episodes/-{NS_SITE_ID}",
    f"https://netshort.com/full-episodes/a-b-c-{NS_SITE_ID}-ep-5/page/3",
    f"https://netshort.com/full-episodes/a-{NS_SITE_ID}-{NS_SITE_ID}",
    f"https://netshort.com/esp/episode/x-{NS_SITE_ID}",
    f"https://netshort.com/ES/episode/x-{NS_SITE_ID}",
    f"HTTPS://NETSHORT.COM/EPISODE/X-{NS_SITE_ID}-EP-4",
    "netshort.com/drama/romance",
    "https://netshort.com/",
    f"https://net\u017fhort.com/episode/x-{NS_SITE_ID}",
    f"net\u017fhort.com/episode/x-{NS_SITE_ID}",
    f"https://netshort.com/episode/x-{NS_SITE_ID}#https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1",
    f"https://netshort.com/episode/x-{NS_SITE_ID}?a=1\u2028b",
    f"https://netshort.com/episode/x-{NS_SITE_ID}?a=1\x85b",
    f"https://netshort.com/episode/x-{NS_SITE_ID} trailing",
    f"https://netshort.com/episode/\u00e9-{NS_SITE_ID}",
    NS_SITE_ID,
    "42000026799",
    "https://www.reelshort.com/movie/the-heirs-secret-6a631d4b7f6e39aad1061157",
    "https://www.goodshort.com/drama/31000636935",
    "https://www.moboreels.com/episode/shaking-up-the-family-1234",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1",
    "x" * 300,
    # names that would make the page read another path of the site (`\`, escapes, dot segments)
    "https://www.dramabox.com/drama/41000102010/..\\..\\server_api\\honey",
    "https://www.dramabox.com/drama/41000102010/..\\..\\video\\41000102010_X\\901576099_Episode-50",
    "https://www.dramabox.com/drama/41000102010/..",
    "https://www.dramabox.com/drama/41000102010/.",
    "https://www.dramabox.com/es/drama/41000102010/%2e%2e",
    "https://www.dramabox.com/drama/41000102010/.%2E",
    "https://www.dramabox.com/drama/41000102010/%2E%2e/",
    "https://www.dramabox.com/drama/41000102010/..%2F..%2Fserver_api%2Fhoney",
    "https://www.dramabox.com/drama/41000102010/..%5c..%5cserver_api%5choney",
    "https://www.dramabox.com/video/41000102010_../701576084_Episode-9",
    "https://www.dramabox.com/video/41000102010_.%2e/701576084_Episode-9",
    "https://www.dramaboxdb.com/movie/41000102010/..\\x",
    "https://www.dramaboxdb.com/ep/41000102010_%2e%2e/1_Episode-1",
    f"https://netshort.com/episode/x\\..\\..\\full-episodes\\full-throttle-{NS_SITE_ID}",
    f"https://netshort.com/episode/x%2F..%2F..%2Ffull-episodes%2Fx-{NS_SITE_ID}",
    f"https://netshort.com/es/episode/%2e%2e%2ffull-episodes%2fx-{NS_SITE_ID}-ep-2",
    f"https://netshort.com/episode/..-{NS_SITE_ID}",
    # a name ending in a C0 control (or DEL): Chrome trims a C0 control from the end of an
    # address, so `..\x01` would be `..` to it — the drama page of `…/41000102010/..\x01` `/drama/`
    "https://www.dramabox.com/drama/41000102010/..\x01",
    "https://www.dramabox.com/drama/41000102010/..\x00",
    "https://www.dramabox.com/es/drama/41000102010/..\x1b",
    "https://www.dramabox.com/es/drama/41000102010/..\x08",
    "https://www.dramabox.com/drama/41000102010/.\x00",
    "https://www.dramabox.com/drama/41000102010/..\x7f",
    "https://www.dramabox.com/drama/41000102010/x\x01y",
    "https://www.dramabox.com/video/41000102010_..\x01/901576099_Episode-50",
    "https://www.dramabox.com/video/41000102010_.\x1b/901576099_Episode-50",
    "https://www.dramaboxdb.com/movie/41000102010/..\x01",
    f"https://netshort.com/episode/..\x01-{NS_SITE_ID}",
    f"https://netshort.com/es/episode/x\x7f-{NS_SITE_ID}-ep-2",
    # the sites' own names: any script, `$`, escapes of letters, dots inside a name
    "https://www.dramabox.com/es/drama/42000036865/Prices-Fell-a-Millionfold-5000$-Made-Me-the-"
    "Richest-Man",
    "https://netshort.com/th/episode/เสนชย-2103011204543942658",
    "https://netshort.com/ja/episode/%E5%AE%BF%E6%95%B5-2103011204481028098",
    "https://www.dramabox.com/drama/42000026799/a..b",
    "https://www.dramabox.com/drama/42000026799/.x",
    "https://www.dramabox.com/drama/42000026799/x%20y",
    "https://www.dramabox.com/drama/42000026799/x?next=..\\..\\server_api",
    # a site's link glued to TikTok's, both ways: refused, never read as the first one alone
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?is_from_webapp=1{DB_SITE_LINK}",
    f"https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1?x=1{NS_SITE_LINK}",
    f"https://www.tiktok.com/shortdrama/{SERIES_ID}#top{NS_SITE_LINK}",
    "https://www.tiktok.com/@u/video/7699400000000000001?x=1https://www.dramaboxdb.com/movie/1",
    f"https://www.tiktok.com/shortdrama/{SERIES_ID}?x=1HTTPS://WEB.NETSHORT.COM/x-{NS_SITE_ID}",
    f"{DB_SITE_LINK}?a=1https://www.tiktok.com/shortdrama/episode/{SERIES_ID}/1",
    f"{NS_SITE_LINK}?x=https://www.tiktok.com/shortdrama/{SERIES_ID}",
)


def test_the_sites_links_are_read_the_same_way() -> None:
    """``parse_input`` (the CLI, the web, the extension's box) over the owner's links and their
    variants — every case and Unicode corner the patterns meet —, then the registry's own
    functions and each site's ``listing_url`` for every drama a link names."""
    calls = [call("urls.parseInput", text) for text in SITE_INPUTS]
    calls += [call("sites/index.parseSiteUrl", text) for text in SITE_INPUTS]
    calls += [call("sites/index.siteLinkProblem", text) for text in SITE_INPUTS]
    calls += [call("sites/index.withScheme", text.strip()) for text in SITE_INPUTS]
    results = run_js(calls)
    count = len(SITE_INPUTS)
    rows: list[tuple[Any, Any, Any]] = []
    for index, text in enumerate(SITE_INPUTS):
        rows.append((("parseInput", text), python_ref(text), js_outcome(results[index])))
        ref = sites.parse_site_url(text)
        rows.append(
            (
                ("parseSiteUrl", text),
                ("ok", None if ref is None else js_series_ref(ref)),
                js_outcome(results[count + index]),
            )
        )
        rows.append(
            (
                ("siteLinkProblem", text),
                ("ok", sites.site_link_problem(text)),
                js_outcome(results[2 * count + index]),
            )
        )
        rows.append(
            (
                ("withScheme", text),
                ("ok", sites.with_scheme(text.strip())),
                js_outcome(results[3 * count + index]),
            )
        )
    assert_same(rows)
    accepted = [ref for ref in map(sites.parse_site_url, SITE_INPUTS) if ref is not None]
    assert len(accepted) >= 25
    assert any(sites.site_link_problem(text) for text in SITE_INPUTS)
    # a name holding a C0 control or DEL is no drama link (Chrome would trim `..\x01` to `..`)
    controls = [text for text in SITE_INPUTS if re.search(r"[\x00-\x08\x0e-\x1b\x7f]", text)]
    assert len(controls) >= 12 and not any(map(sites.parse_site_url, controls))
    listing = [call(f"sites/{ref.site}.listingUrl", js_series_ref(ref)) for ref in accepted] + [
        call("sites/netshort.episodePageUrl", js_series_ref(ref), number)
        for ref in accepted
        if ref.site == "netshort"
        for number in (1, 2, 52)
    ]
    expected = [SITE_MODULES[ref.site].listing_url(ref) for ref in accepted] + [
        site_netshort.episode_page_url(ref, number)
        for ref in accepted
        if ref.site == "netshort"
        for number in (1, 2, 52)
    ]
    assert_same(
        [
            (index, py, js)
            for index, (py, js) in enumerate(zip(expected, js_values(listing), strict=True))
        ]
    )
    # every page address a link makes is plain: the one the site is asked for is the one built
    assert all(site_base.plain_page_url(url) for url in expected)


#: Paths, names and addresses for the plain-address rule: every spelling of a dot segment, the
#: escapes of `.`, `/` and `\` in both cases, a `\` anywhere before the query, and what is plain.
PLAIN_CORPUS = (
    "",
    "/",
    "/drama/1/x",
    "/drama/1/..",
    "/drama/1/../x",
    "/drama/1/.",
    "/./drama",
    "/drama/1/...",
    "/drama/1/a..b",
    "/drama/1/.x",
    "/drama/1/%2e%2e",
    "/drama/1/%2E%2E",
    "/drama/1/.%2e",
    "/drama/1/%2e.",
    "/drama/1/%2e",
    "/drama/1/%2ex",
    "/drama/1/x%2Fy",
    "/drama/1/x%2fy",
    "/drama/1/x%5Cy",
    "/drama/1/x%5cy",
    "/drama/1/x%25y",
    "/drama/1/x%252Ey",
    "/drama/1/x\\y",
    "/drama/1/5000$-Made",
    "/th/episode/เสน-1",
    "..",
    ".",
    "x/y",
    "x%2",
    "%",
    "https://www.dramabox.com/drama/1/x",
    "https://www.dramabox.com/drama/1/..",
    "https://www.dramabox.com\\server_api\\honey",
    "https://www.dramabox.com/drama/1/x?y=..\\..",
    "https://www.dramabox.com/drama/1/x#..",
    "https://www.dramabox.com/drama/1/%2e%2e?x",
    "https://[::1/drama/1",
    "https://netshort.com/es/episode/%E5%AE%BF-2103011204481028098-ep-2",
    "https://netshort.com/episode/x\t\\-1",
    # a C0 control, a space or DEL anywhere before the query: Chrome trims them from the end of an
    # address (`..\x01` is `..` to it) and drops a tab or a newline anywhere
    "/drama/1/..\x01",
    "/drama/1/..\x1b",
    "/drama/1/.\x00",
    "/drama/1/..\x1f",
    "/drama/1/.. ",
    "/drama/1/..\x7f",
    "/drama/1/x\x01y",
    "/drama/1/x y",
    "..\x01",
    ".\x00",
    "\x01",
    " ",
    "https://www.dramabox.com/drama/1/..\x01",
    "https://www.dramabox.com/es/drama/1/..\x1b",
    "https://www.dramabox.com/drama/1/.\x00",
    "https://www.dramabox.com/drama/1/x\ty",
    "https://www.dramabox.com/drama/1/x\ny",
    "https://www.dramabox.com/drama/1/x\x7f",
    "https://www.dramabox.com/drama/1/x?y=\x01",
    "https://www.dramabox.com/drama/1/x#\x01",
)


def test_the_plain_address_rule_matches() -> None:
    """``plain_path`` / ``plain_slug`` / ``plain_page_url`` / ``plain_link`` and the text of a
    refused page address: the same answer in both front ends on every spelling."""
    calls = [call("sites/base.plainPath", text) for text in PLAIN_CORPUS]
    calls += [call("sites/base.plainSlug", text) for text in PLAIN_CORPUS]
    calls += [call("sites/base.plainPageUrl", text) for text in PLAIN_CORPUS]
    calls += [
        call("sites/base.plainLink", text, slug) for text in PLAIN_CORPUS for slug in ("x", "..")
    ]
    calls += [call("sites/base.notPlainText", text) for text in PLAIN_CORPUS]
    expected: list[Any] = [site_base.plain_path(text) for text in PLAIN_CORPUS]
    expected += [site_base.plain_slug(text) for text in PLAIN_CORPUS]
    expected += [site_base.plain_page_url(text) for text in PLAIN_CORPUS]
    expected += [site_base.plain_link(text, slug) for text in PLAIN_CORPUS for slug in ("x", "..")]
    expected += [site_base.not_plain_text(text) for text in PLAIN_CORPUS]
    assert_same(
        [
            (index, py, js)
            for index, (py, js) in enumerate(zip(expected, js_values(calls), strict=True))
        ]
    )
    assert expected.count(True) > 20 and expected.count(False) > 20
    # a C0 control, a space or DEL before the query is no plain path (Chrome trims or drops it)
    heads = [
        text for text in PLAIN_CORPUS if re.search(r"[\x00-\x20\x7f]", re.split("[?#]", text)[0])
    ]
    assert len(heads) >= 18
    assert not any(site_base.plain_path(text) or site_base.plain_page_url(text) for text in heads)


def site_fixture_pages() -> list[tuple[str, str, str]]:
    """``(site, link, page)``: every fixture page of both sites with the owner's link, the stale
    page of another book with its own link, and both whole lists DramaBox served rebuilt into its
    drama page."""
    pages: list[tuple[str, str, str]] = []
    for path in sorted((SITE_FIXTURES / "dramabox").glob("*.html")):
        pages.append(("dramabox", DB_SITE_LINK, path.read_text(encoding="utf-8")))
    for path in sorted((SITE_FIXTURES / "netshort").glob("*.html")):
        pages.append(("netshort", NS_SITE_LINK, path.read_text(encoding="utf-8")))
    pages.append(
        (
            "dramabox",
            "https://www.dramabox.com/es/drama/41000122697/Not-My-Plan-100-My-Husband-Material",
            site_page("dramabox/dramabox_drama_page_stale_expired.html"),
        )
    )
    for name in ("dramabox_drama_flags.json", "dramabox_long_drama_flags.json"):
        flags = json.loads(site_page(f"dramabox/{name}"))
        entries = [
            {
                "id": entry["id"],
                "index": entry["index"],
                "indexStr": entry["indexStr"],
                "unlock": entry["unlock"],
                **(
                    {
                        "mp4": f"https://hwvideoseo.dramaboxdb.com/x/{entry['id']}.mp4"
                        f"?Expires={DB_LIST_EXPIRES}&Signature=REDACTED&Key-Pair-Id=REDACTED"
                    }
                    if entry["has_mp4"]
                    else {}
                ),
                "duration": entry["duration"],
            }
            for entry in flags["entries"]
        ]
        pages.append(
            (
                "dramabox",
                f"https://www.dramabox.com/drama/{flags['bookId']}",
                dramabox_page_with(
                    entries, book_id=flags["bookId"], chapter_count=flags["chapterCount"]
                ),
            )
        )
    return pages


_NEXT_DATA_TEMPLATE_RE = re.compile(r'(<script id="__NEXT_DATA__"[^>]*>)(.*?)(</script>)', re.S)


def dramabox_page_with(
    entries: list[Any],
    *,
    book_id: Any = "42000026799",
    chapter_count: Any = 48,
    book_changes: dict[str, Any] | None = None,
    props_changes: dict[str, Any] | None = None,
    page: Any = "/drama/[bookId]/[bookNameEn]",
) -> str:
    """The owner's drama page with its ``chapterList`` (and, when asked, its book and page) put in
    place, written as JSON."""
    template = site_page("dramabox/dramabox_drama_page.html")
    match = _NEXT_DATA_TEMPLATE_RE.search(template)
    assert match is not None
    data = json.loads(match.group(2))
    data["page"] = page
    props = data["props"]["pageProps"]
    props["bookInfo"]["bookId"] = book_id
    props["sourceBookId"] = book_id
    props["bookInfo"]["chapterCount"] = chapter_count
    props["bookInfo"].update(book_changes or {})
    props.update(props_changes or {})
    props["chapterList"] = entries
    return template[: match.start(2)] + json.dumps(data) + template[match.end(2) :]


def dramabox_entry_corpus(rng: random.Random, count: int) -> list[list[Any]]:
    """Generated ``chapterList``s: every flag and address variant the access rule reads, ids and
    indexes of every type, duplicates, covers with and without their resize suffix."""
    host = "https://hwvideoseo.dramaboxdb.com"
    unlocks = [True, True, True, False, None, "true", 1, 0, "missing"]
    mp4s = [
        f"{host}/a/{{id}}.mp4?Expires={DB_LIST_EXPIRES}&Signature=S&Key-Pair-Id=K",
        f"{host}/a/{{id}}.mp4?Expires={DB_LIST_EXPIRES + 9 * 3600}&Signature=S",
        f" {host}/a/{{id}}.mp4?Expires=1&Signature=S ",
        f"{host}/a/{{id}}.mp4?Signature=S",
        f"{host}/a/{{id}}.mp4?Expires=soon",
        f"{host}:443/a/{{id}}.mp4?Expires={DB_LIST_EXPIRES}",
        f"{host}:8443/a/{{id}}.mp4?Expires={DB_LIST_EXPIRES}",
        f"https://u@hwvideoseo.dramaboxdb.com/a/{{id}}.mp4?Expires={DB_LIST_EXPIRES}",
        f"http://hwvideoseo.dramaboxdb.com/a/{{id}}.mp4?Expires={DB_LIST_EXPIRES}",
        f"https://thwztvideo.dramaboxdb.com/a/{{id}}.mp4?Expires={DB_LIST_EXPIRES}",
        f"HTTPS://HWVIDEOSEO.DRAMABOXDB.COM/a/{{id}}.mp4?Expires={DB_LIST_EXPIRES}",
        "",
        "   ",
        None,
        7,
        "missing",
    ]
    covers = [
        "https://thwztvideo.dramaboxdb.com/c/{id}.mp4.jpg@w=100&h=135",
        "https://thwztvideo.dramaboxdb.com/c/{id}.mp4.jpg",
        "https://thwztvideo.dramaboxdb.com/c/{id}.mp4.jpg@w=100&h=135@w=1&h=2",
        "https://p16.tiktokcdn.com/c/{id}.jpg",
        " https://thwztchapter.dramaboxdb.com/c/{id}.jpg@w=1&h=1 ",
        None,
        "missing",
    ]
    lists: list[list[Any]] = []
    for _ in range(count):
        entries: list[Any] = []
        for position in range(rng.randint(0, 9)):
            chapter = 701576000 + rng.randint(0, 40)
            entry: dict[str, Any] = {}
            choice = rng.random()
            if choice < 0.06:
                entries.append(rng.choice([None, 3, "x", []]))
                continue
            entry["id"] = rng.choice(
                [str(chapter), str(chapter), chapter, f"c-{chapter}", "a b", "", True, 1.5, None]
            )
            entry["index"] = rng.choice(
                [position, position, rng.randint(0, 12), float(position), -1, "3", None, True]
            )
            if rng.random() < 0.7:
                entry["indexStr"] = rng.choice(
                    [f"{position + 1:03d}", "001", "abc", "", "0012", 5, "\uff11"]
                )
            unlock = rng.choice(unlocks)
            if unlock != "missing":
                entry["unlock"] = unlock
            mp4 = rng.choice(mp4s)
            if mp4 != "missing":
                entry["mp4"] = mp4.replace("{id}", str(chapter)) if isinstance(mp4, str) else mp4
            cover = rng.choice(covers)
            if cover != "missing":
                entry["cover"] = (
                    cover.replace("{id}", str(chapter)) if isinstance(cover, str) else cover
                )
            entry["duration"] = rng.choice([149680, 3000, 0, 499, -5, "1000", 2.5, None, 10**13])
            entries.append(entry)
        lists.append(entries)
    return lists


def test_parse_listing_matches_on_every_fixture_page_of_both_sites() -> None:
    pages = site_fixture_pages()
    calls = []
    expected = []
    for key, link, text in pages:
        ref = site_ref(link)
        answer = site_base.PageAnswer(200, SITE_MODULES[key].listing_url(ref), text)
        calls.append(call(f"sites/{key}.parseListing", js_series_ref(ref), js_answer(answer)))
        kind, value = site_listing(key, ref, text)
        expected.append((kind, js_site_series(value) if kind == "ok" else value))
    results = run_js(calls)
    assert_same(
        [
            ((key, link, index), py, js_outcome(result))
            for index, ((key, link, _), py, result) in enumerate(
                zip(pages, expected, results, strict=True)
            )
        ]
    )
    assert sum(1 for kind, _ in expected if kind == "ok") >= 15
    assert sum(1 for kind, _ in expected if kind == "error") >= 6


def test_parse_listing_parse_episode_and_the_gate_match_on_generated_dramabox_pages() -> None:
    """Generated drama pages (every flag, address, id and index variant) through
    ``parse_listing``; then every episode's media from its list entry, and the gate over it at
    several moments around the addresses' expiry."""
    rng = random.Random(FUZZ_SEED + 51)
    ref = site_ref(DB_SITE_LINK)
    lists = dramabox_entry_corpus(rng, 160)
    variants = [
        {},
        {"book_changes": {"bookNameEn": "The Racer I Should Hate"}},
        {"book_changes": {"bookNameEn": None, "bookName": "  "}},
        {"book_changes": {"cover": "https://thwztchapter.dramaboxdb.com/b/1.jpg@w=360&h=640"}},
        {"chapter_count": 0},
        {"chapter_count": "48"},
        {"props_changes": {"sourceBookId": 41000000001}},
        {"book_id": 42000026799},
        {"book_id": "42000026798"},
        {"page": "/video/[bookId]/[chapterId]"},
        {"page": None},
    ]
    texts = [dramabox_page_with(entries, **rng.choice(variants)) for entries in lists]
    listings = [site_listing("dramabox", ref, text) for text in texts]
    calls = [
        call(
            "sites/dramabox.parseListing",
            js_series_ref(ref),
            {"status": 200, "url": DB_SITE_LINK, "text": text},
        )
        for text in texts
    ]
    episodes = [episode for kind, series in listings if kind == "ok" for episode in series.episodes]
    medias = [site_dramabox.parse_episode(episode, None) for episode in episodes]
    calls += [
        call("sites/dramabox.parseEpisode", js_site_episode(episode), None) for episode in episodes
    ]
    checks = [
        (episode, media, now)
        for episode, media in zip(episodes, medias, strict=True)
        for now in SITE_NOWS[:5]
    ]
    calls += [
        call("parity.siteCheckMedia", "dramabox", js_site_episode(e), js_media(m), now)
        for e, m, now in checks
    ]
    results = run_js(calls)
    rows: list[tuple[Any, Any, Any]] = []
    for index, (kind, value) in enumerate(listings):
        py = (kind, js_site_series(value) if kind == "ok" else value)
        rows.append((("listing", index), py, js_outcome(results[index])))
    offset = len(listings)
    for index, media in enumerate(medias):
        rows.append(
            (("media", index), ("ok", js_media(media)), js_outcome(results[offset + index]))
        )
    offset += len(medias)
    for index, (episode, media, now) in enumerate(checks):
        expected = js_check(site_base.check_media(site_dramabox.SITE, episode, media, now))
        rows.append((("check", index), ("ok", expected), js_outcome(results[offset + index])))
    assert_same(rows)
    assert sum(1 for kind, _ in listings if kind == "ok") >= 100
    assert any(media.access == "free" for media in medias)
    assert any(episode.guessed_lock for episode in episodes)
    reasons = {result["value"]["reason"] for result in results[offset:]}
    assert {
        None,
        site_base.GATE_LOCKED,
        site_base.GATE_EXPIRED,
        site_base.GATE_EXPIRES_SOON,
        site_base.GATE_NO_EXPIRY,
    } <= reasons


def netshort_flight_page(
    holder: dict[str, Any],
    chunk_holder: dict[str, Any] | None,
    jsonld: dict[str, Any] | None,
    *,
    split: int = 400,
) -> str:
    """A NetShort-like page: the holder, the chunk list and the JSON-LD as flight rows (the
    JSON-LD a text row counted in UTF-8 bytes), cut into pushes every ``split`` characters."""
    rows = [f"1:{json.dumps(holder)}\n"]
    if chunk_holder is not None:
        rows.append(f"2:{json.dumps(chunk_holder)}\n")
    if jsonld is not None:
        text = json.dumps(jsonld, ensure_ascii=False)
        rows.append(f"3:T{len(text.encode('utf-8')):x},{text}")
    stream = "".join(rows)
    parts = [stream[start : start + split] for start in range(0, len(stream), split)]
    pushes = "".join(
        f"<script>self.__next_f.push({json.dumps([1, part])})</script>" for part in parts
    )
    return f"<!DOCTYPE html><html><body>{pushes}</body></html>"


def netshort_page_corpus(rng: random.Random, count: int) -> list[tuple[str, int]]:
    """Generated player pages of the owner's NetShort drama — the lock flags of both lists, the
    record's, the JSON-LD's, a delisted drama, the counts, the page's own episode —, each with the
    number of the episode whose page it is."""
    mixed = [False, False, False, True, None, "false", 0, "missing"]
    voucher = (
        "https://cfcdn.netshort.com/fakevid{id}?a=0&auth_key={expiry}-S-0-H&mime_type=video_mp4"
    )
    pages: list[tuple[str, int]] = []
    for _ in range(count):
        # a third of the pages say free everywhere (every list, the record, the JSON-LD) but for
        # the odd flag: the free path and its gate are met as often as the locks
        flags = [False] if rng.random() < 0.35 else mixed
        numbers = sorted(rng.sample(range(1, 9), rng.randint(1, 6)))
        infos: list[Any] = []
        for number in numbers:
            info: dict[str, Any] = {
                "episodeId": rng.choice([f"21058410069348925{number:02d}"] * 6 + [None, 7]),
                "episodeNo": rng.choice([number] * 6 + [float(number), 0, "2", None]),
                "episodeCover": rng.choice(
                    [
                        f"https://awscover.netshort.com/tos/c{number}~tplv-vod-noop.image",
                        "https://evil.example/c.webp",
                        None,
                    ]
                ),
            }
            lock = rng.choice(flags)
            if lock != "missing":
                info["isLock"] = lock
            infos.append(info)
        own = rng.choice(numbers)
        record_number = rng.choice([own] * 5 + [numbers[0]])
        record: dict[str, Any] = {
            "episodeId": f"21058410069348925{record_number:02d}",
            "episodeNo": record_number,
            "duration": rng.choice(["234.382", "3.000", 154, "x", None]),
            "episodeCover": rng.choice(
                [f"https://awscover.netshort.com/tos/r{own}~tplv-vod-noop.image", None]
            ),
            "playVoucher": rng.choice(
                [
                    voucher.format(id=own, expiry=1797511800),
                    voucher.format(id=own, expiry=DB_LIST_EXPIRES - 1),
                    voucher.replace("cfcdn", "evil").format(id=own, expiry=1797511800),
                    "  ",
                    None,
                ]
            ),
        }
        lock = rng.choice(flags)
        if lock != "missing":
            record["isLock"] = lock
        language = rng.choice(["en_US", "en_US", None, "es_ES"])
        drama: dict[str, Any] = {
            "shortPlayId": rng.choice([NS_SITE_ID, NS_SITE_ID, NS_SITE_ID, "2103011204468445186"]),
            "shortPlayName": rng.choice(["Full Throttle with My Rival", " ", None]),
            "language": language,
            "languageDetail": rng.choice(
                [{"en_US": {"value2": 52}}, {"en_US": {"value2": "52"}}, {}, None]
            ),
            "isDelisted": rng.choice([False] * 5 + [True, None]),
            "videoEpisodeInfos": infos,
            "shortPlayCover": "https://awscover.netshort.com/tos/drama~tplv-vod-noop.image",
        }
        holder: dict[str, Any] = {"shortPlayDetailVo": drama, "initialCurrentEpisodeInfo": record}
        index = rng.choice([own] * 4 + [None, "missing", own + 1])
        if index != "missing":
            holder["initialPlayEpisodeIndex"] = index
        chunk_holder = None
        if rng.random() < 0.85:
            chunk_holder = {
                "shortPlayId": rng.choice([NS_SITE_ID, NS_SITE_ID, None]),
                "episodeChunkList": [
                    {
                        "data": [
                            {"episodeNo": number, "isLock": rng.choice([*flags[:5], False])}
                            for number in numbers
                            if rng.random() < 0.9
                        ]
                    }
                ],
            }
        jsonld = None
        if rng.random() < 0.8:
            jsonld = {
                "@context": "https://schema.org",
                "@graph": [
                    {"@type": "TVSeries", "numberOfEpisodes": rng.choice([52, 0, None])},
                    {
                        "@type": "TVEpisode",
                        "episodeNumber": own,
                        "isAccessibleForFree": rng.choice([True] * 4 + [False, None]),
                        "name": "Épisode \u00e9t\u00e9 \U0001f600",
                    },
                ],
            }
        pages.append(
            (
                netshort_flight_page(
                    holder, chunk_holder, jsonld, split=rng.choice([37, 400, 9999])
                ),
                own,
            )
        )
    return pages


def test_parse_listing_parse_episode_and_the_gate_match_on_generated_netshort_pages() -> None:
    """Generated player pages through ``parse_listing``; each listed episode's media from the
    listing (episode 1's record only) and from the page (its own record, the lock of every
    list); the gate over both."""
    rng = random.Random(FUZZ_SEED + 52)
    ref = site_ref(NS_SITE_LINK)
    pages = netshort_page_corpus(rng, 150)
    listings = [site_listing("netshort", ref, text) for text, _ in pages]
    calls = [
        call(
            "sites/netshort.parseListing",
            js_series_ref(ref),
            {"status": 200, "url": site_netshort.listing_url(ref), "text": text},
        )
        for text, _ in pages
    ]
    cases: list[tuple[Episode, site_base.PageAnswer | None]] = []
    for (text, _), (kind, series) in zip(pages, listings, strict=True):
        if kind != "ok":
            continue
        for episode in series.episodes:
            cases.append((episode, None))
            cases.append((episode, site_base.PageAnswer(200, "https://netshort.com/x", text)))
    medias = [site_netshort.parse_episode(episode, answer) for episode, answer in cases]
    calls += [
        call(
            "sites/netshort.parseEpisode",
            js_site_episode(episode),
            None if answer is None else js_answer(answer),
        )
        for episode, answer in cases
    ]
    calls += [
        call("parity.siteCheckMedia", "netshort", js_site_episode(episode), js_media(media), now)
        for (episode, _), media in zip(cases, medias, strict=True)
        for now in (1797000000, 1797511800 - 600)
    ]
    results = run_js(calls)
    rows: list[tuple[Any, Any, Any]] = []
    for index, (kind, value) in enumerate(listings):
        py = (kind, js_site_series(value) if kind == "ok" else value)
        rows.append((("listing", index), py, js_outcome(results[index])))
    offset = len(listings)
    for index, media in enumerate(medias):
        rows.append(
            (("media", index), ("ok", js_media(media)), js_outcome(results[offset + index]))
        )
    offset += len(medias)
    index = 0
    for (episode, _), media in zip(cases, medias, strict=True):
        for now in (1797000000, 1797511800 - 600):
            expected = js_check(site_base.check_media(site_netshort.SITE, episode, media, now))
            rows.append((("check", index), ("ok", expected), js_outcome(results[offset + index])))
            index += 1
    assert_same(rows)
    assert sum(1 for kind, _ in listings if kind == "ok") >= 80
    assert any(kind == "error" for kind, _ in listings)
    assert any(media.access == "free" and media.candidates for media in medias)
    assert any(media.problem for media in medias)
    assert any(
        episode.guessed_lock
        for kind, series in listings
        if kind == "ok"
        for episode in series.episodes
    )


def test_the_episodes_own_records_and_the_gate_match_on_the_fixtures_and_the_crafted_records() -> (
    None
):
    """Every episode of the owner's two dramas against every page of its site (its own page, a
    neighbour's, a locked one, a stale one), and the crafted records of ``crafted.json``: the
    media each page gives and the gate's answer at every moment of ``SITE_NOWS``."""
    db_series = site_listing(
        "dramabox", site_ref(DB_SITE_LINK), site_page("dramabox/dramabox_drama_page.html")
    )[1]
    ns_series = site_listing(
        "netshort", site_ref(NS_SITE_LINK), site_page("netshort/episode_ep1.html")
    )[1]
    db_pages = [
        None,
        *(
            site_base.PageAnswer(200, "x", site_page(f"dramabox/{name}"))
            for name in (
                "dramabox_episode_page.html",
                "crafted_episode_page_expired.html",
                "crafted_episode_page_locked.html",
                "dramabox_drama_page.html",
                "dramaboxdb_movie_page.html",
            )
        ),
        site_base.PageAnswer(200, "x", "<html>nothing</html>"),
    ]
    ns_pages = [
        None,
        *(
            site_base.PageAnswer(200, "x", site_page(f"netshort/{name}"))
            for name in (
                "episode_ep1.html",
                "episode_ep2.html",
                "crafted_record_locked.html",
                "crafted_expired_voucher.html",
                "crafted_foreign_voucher.html",
                "crafted_neighbour_record.html",
                "crafted_jsonld_not_free.html",
                "crafted_delisted.html",
                "full_episodes_page1.html",
            )
        ),
    ]
    cases: list[tuple[str, Episode, site_base.PageAnswer | None]] = [
        ("dramabox", episode, answer) for episode in db_series.episodes for answer in db_pages
    ] + [("netshort", episode, answer) for episode in ns_series.episodes for answer in ns_pages]
    for item in SITE_CRAFTED:
        if "locked" not in item["expect"] and "gate" not in item["expect"]:
            continue
        key = item["site"]
        if "episode_page" in item["file"]:
            continue  # among the DramaBox pages above
        kind, series = site_listing(
            key,
            site_ref(DB_SITE_LINK if key == "dramabox" else NS_SITE_LINK),
            site_page(item["file"]),
        )
        assert kind == "ok", item["file"]
        cases += [(key, episode, None) for episode in series.episodes]
    medias = [SITE_MODULES[key].parse_episode(episode, answer) for key, episode, answer in cases]
    calls = [
        call(
            f"sites/{key}.parseEpisode",
            js_site_episode(episode),
            None if answer is None else js_answer(answer),
        )
        for key, episode, answer in cases
    ]
    calls += [
        call("parity.siteCheckMedia", key, js_site_episode(episode), js_media(media), now)
        for (key, episode, _), media in zip(cases, medias, strict=True)
        for now in SITE_NOWS
    ]
    results = run_js(calls)
    rows: list[tuple[Any, Any, Any]] = []
    for index, media in enumerate(medias):
        rows.append((("media", index), ("ok", js_media(media)), js_outcome(results[index])))
    offset = len(medias)
    index = 0
    for (key, episode, _), media in zip(cases, medias, strict=True):
        for now in SITE_NOWS:
            site = SITE_MODULES[key].SITE
            expected = js_check(site_base.check_media(site, episode, media, now))
            rows.append(
                (("check", key, index), ("ok", expected), js_outcome(results[offset + index]))
            )
            index += 1
    assert_same(rows)
    assert len(cases) >= 150


def test_the_gate_matches_on_a_generated_corpus_of_candidates() -> None:
    """THE gate over generated records: every scheme, host, port, user, record id, number,
    expiry, source, access and problem the rule orders, several candidates per record."""
    rng = random.Random(FUZZ_SEED + 53)
    urls = [
        "https://hwvideoseo.dramaboxdb.com/1/701576078.mp4?Expires=1&Signature=s",
        "http://hwvideoseo.dramaboxdb.com/1/701576078.mp4",
        "HTTPS://HWVIDEOSEO.DRAMABOXDB.COM/1/x.mp4",
        "https://hwvideoseo.dramaboxdb.com:443/x.mp4",
        "https://hwvideoseo.dramaboxdb.com:8443/x.mp4",
        "https://hwvideoseo.dramaboxdb.com:x/x.mp4",
        "https://user:pw@hwvideoseo.dramaboxdb.com/x.mp4",
        "https://@hwvideoseo.dramaboxdb.com/x.mp4",
        "https://hwvideoseo.dramaboxdb.com.evil.example/x.mp4",
        "https://cfcdn.netshort.com/fakevid1?auth_key=1-a-0-b",
        "https://[::1]/x.mp4",
        "https://[::1/x.mp4",
        "  https://hwvideoseo.dramaboxdb.com/x.mp4",
        "ftp://hwvideoseo.dramaboxdb.com/x.mp4",
        "hwvideoseo.dramaboxdb.com/x.mp4",
        "",
    ]
    episode_free = Episode(3, "701576078", "Episode 3", "dramabox:42000026799", access="free")
    episode_locked = Episode(
        3,
        "701576078",
        "Episode 3",
        "dramabox:42000026799",
        access="locked",
        lock_hints=("unlock=false",),
    )
    now = float(DB_LIST_EXPIRES - 7200)
    cases: list[tuple[str, Episode, site_base.EpisodeMedia]] = []
    for _ in range(1200):
        candidates = tuple(
            site_base.MediaCandidate(
                url=rng.choice(urls),
                expires_at=rng.choice(
                    [
                        None,
                        int(now) - 1,
                        int(now),
                        int(now) + 1,
                        int(now) + site_base.EXPIRY_MARGIN_S - 1,
                        int(now) + site_base.EXPIRY_MARGIN_S,
                        int(now) + 86400,
                    ]
                ),
                record_id=rng.choice(["701576078", "701576078", "701576077", None]),
                record_number=rng.choice([3, 3, 2, None]),
            )
            for _ in range(rng.randint(0, 3))
        )
        media = site_base.EpisodeMedia(
            access=rng.choice(["free", "free", "free", "locked"]),
            candidates=candidates,
            source=rng.choice(
                [site_base.SOURCE_LIST, site_base.SOURCE_RECORD, site_base.SOURCE_NONE]
            ),
            problem=rng.choice([None] * 9 + ["DramaBox's page for episode 3 is another one's"]),
        )
        key = rng.choice(["dramabox", "dramabox", "netshort"])
        cases.append((key, rng.choice([episode_free, episode_free, episode_locked]), media))
    calls = [
        call("parity.siteCheckMedia", key, js_site_episode(episode), js_media(media), now)
        for key, episode, media in cases
    ]
    values = js_values(calls)
    rows = [
        (
            index,
            js_check(site_base.check_media(SITE_MODULES[key].SITE, episode, media, now)),
            value,
        )
        for index, ((key, episode, media), value) in enumerate(zip(cases, values, strict=True))
    ]
    assert_same(rows)
    reasons = {value["reason"] for value in values}
    assert {
        None,
        site_base.GATE_LOCKED,
        site_base.GATE_NO_URL,
        site_base.GATE_NOT_HTTPS,
        site_base.GATE_FOREIGN_HOST,
        site_base.GATE_NOT_OWN_RECORD,
        site_base.GATE_NO_EXPIRY,
        site_base.GATE_EXPIRED,
        site_base.GATE_EXPIRES_SOON,
    } <= reasons
    assert any(value["refresh"] for value in values)


def test_the_refusal_rule_matches_on_every_page_and_status() -> None:
    texts = [path.read_text(encoding="utf-8") for path in sorted(SITE_FIXTURES.glob("*/*.html"))]
    texts += [
        "",
        "<html>AwsWafIntegration captcha</html>",
        "<title>Just a moment...</title>",
        "<html>Attention Required! | Cloudflare</html>",
        "<p>verify you are human</p>",
        "<p>ACCESS DENIED</p>",
        "<script src='/cdn-cgi/challenge-platform/scripts/jsd/main.js'></script>",
        "__NEXT_DATA__ request blocked",
        "shortPlayDetailVo _cf_chl_opt",
        "<p>K\u0130ptcha \u212aaptcha</p>",
    ]
    cases = [
        (key, status, text)
        for key in ("dramabox", "netshort")
        for status in (200, 301, 403, 404, 429, 500, 503)
        for text in texts
    ]
    calls = [
        call("parity.siteRefusal", key, {"status": status, "url": "https://x/", "text": text})
        for key, status, text in cases
    ]
    values = js_values(calls)
    rows = [
        (
            (key, status, index),
            js_refusal(
                site_base.refusal(
                    SITE_MODULES[key].SITE, site_base.PageAnswer(status, "https://x/", text)
                )
            ),
            value,
        )
        for index, ((key, status, text), value) in enumerate(zip(cases, values, strict=True))
    ]
    assert_same(rows)
    assert any(value is None for value in values)
    assert any(value and value["rateLimited"] for value in values)
    assert any(value and not value["rateLimited"] for value in values)


def test_the_flight_data_matches_on_every_netshort_page_and_on_cut_streams() -> None:
    texts = [
        path.read_text(encoding="utf-8") for path in sorted((SITE_FIXTURES / "netshort").glob("*"))
    ]
    texts += [text for text, _ in netshort_page_corpus(random.Random(FUZZ_SEED + 54), 30)]
    payload = "é\U0001f600x"
    for length in range(0, 9):
        stream = f'0:["a"]\n1:T{length:x},{payload}2:{{"k":1}}\n3:{{bad json\n4:[1]'
        texts.append(
            "".join(
                f"<script>self.__next_f.push({json.dumps([1, part])})</script>"
                for part in (stream[:5], stream[5:12], stream[12:])
            )
        )
    texts += [
        "<script>self.__next_f.push([1, alert(1)])</script>",
        '<script>self.__next_f.push([true,"0:[1]\\n"])</script>',
        '<script>self.__next_f.push([2,"0:[1]\\n"])</script>',
        '<script>self.__next_f.push([1,"0:[1]\\n"]) \u2028</script>',
        '<script >self.__next_f.push([1,"zz:[1]\\n0:[2]"])</script>',
        '<script type="application/ld+json">{"@context":1,"@type":"TVSeries"}</script>',
        '<scripté type="application/ld+json">{"@context":1}</script>',
    ]
    functions = ("flightStream", "flightRows", "jsonRows", "jsonldNodes", "joinedPage", "pageData")
    calls = [call(f"sites/netshort.{name}", text) for text in texts for name in functions]
    values = js_values(calls)
    rows = []
    for index, text in enumerate(texts):
        expected = [
            site_netshort.flight_stream(text),
            [list(row) for row in site_netshort.flight_rows(text)],
            site_netshort.json_rows(text),
            site_netshort.jsonld_nodes(text),
            site_netshort.joined_page(text),
            site_netshort.page_data(text),
        ]
        got = values[index * len(functions) : (index + 1) * len(functions)]
        rows.append((index, expected, got))
    assert_same(rows)
    dramabox_texts = [
        path.read_text(encoding="utf-8")
        for path in sorted((SITE_FIXTURES / "dramabox").glob("*.html"))
    ] + [
        '<script id="__NEXT_DATA__">[1]</script>',
        "<script id='__NEXT_DATA__' >{\"a\":1}</script>",
    ]
    assert_same(
        [
            (index, site_dramabox.page_data(text), value)
            for index, (text, value) in enumerate(
                zip(
                    dramabox_texts,
                    js_values([call("sites/dramabox.pageData", text) for text in dramabox_texts]),
                    strict=True,
                )
            )
        ]
    )


#: Page texts for the redaction: Cloudflare's per-request values, token-like keys in every case
#: and Unicode corner Python's ``re.IGNORECASE`` meets, addresses written raw, JSON-escaped and
#: HTML-escaped, Python's whitespace ending a query, an escaped quote ending one.
REDACT_TEXTS = (
    "window.__CF$cv$params={r:'8f1a2b3c',t:'MTczMzM=',u:'x',ut:'y',x:'kept'};",
    '<script src="/cdn-cgi/challenge-platform/scripts/jsd/main.js?ray=8f1a2b3c&x=1"></script>',
    '<script src="https://static.cloudflareinsights.com/beacon.min.js/vcd15cbe7772f" '
    'integrity="sha512-ZpsOmlRQV6y907TI0dKBHq9Md29nnaEIPlkf84rnaERnq6zvWvPUqr2ft8M1aS28oN72PdrCzSjY'
    '" data-cf-beacon=\'{"token": "abc123"}\'></script>',
    '{"token":"abc","Session_Id":"s","CSRF":"c","secretKey":"k","password":"p","pass":"kept"}',
    "csrf_token = 'x'; SESSIONID: \"y\"; xtoken: 'kept'; $token: 'kept'; a.token: 'z'",
    '"\u017fession":"long s","to\u212aen":"kelvin","\u0130token\u0131":"dotted","sess\u0131on":"i"',
    "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=S3CR3T&Key-Pair-Id=K3Y",
    "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000\\u0026Signature=S3CR3T"
    '\\u0026Key-Pair-Id=K3Y\\"next',
    "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&amp;Signature=S3CR3T&amp;x",
    "https:\\/\\/cfcdn.netshort.com?a=0&auth_key=1797511800-S3CR3T-0-H4SH&br=947&eid=E1D",
    "https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-S3CR3T-0-H4SH&br=947&eid=E1D&mime_type=v",
    "https://cfcdn.netshort.com/o?auth_key=\uff11\uff17-S3CR3T&auth_key=-x&auth_key=17",
    "https://awscover.netshort.com/c.webp?x=1 https://h/p?a=1\u2028b=2 https://h/p?a=1\x85b=2",
    "https://h/p?a=1&b=&c&=d&&e=2#frag http://h/q?z=9<b>x</b> HTTPS://H/P?A=1 https://?a=1",
    "https://H/p?a=1\"b=2 https://h/p?a=1'b https://h/p?a=1\\'b=2 https://h/p?a=1\\x=2",
    "",
    # a signed address as a page writes it (escaped slashes, any case): the redaction fails closed
    '{"u":"https:\\/\\/hwvideoseo.dramaboxdb.com\\/67\\/x.mp4?Expires=1797511800'
    '\\u0026Signature=S3CR3T\\u0026Key-Pair-Id=K3Y"}',
    '<a href="HTTPS://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1796508000&Signature=S3CR3T">',
    '<video src="//hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1796508000&amp;Signature=S3CR3T">',
    '<img src="/_next/image?url=https%3A%2F%2Fhwvideoseo.dramaboxdb.com%2Fx.mp4%3FExpires%3D1%26'
    'Signature%3DS3CR3T%26key-pair-id%3dK3Y%23f&w=64">',
    "Expires=1&signature=S3CR3T&KEY-PAIR-ID=K3Y&Policy=S3CR3T&sig=S3CR3T&X-Amz-Signature=S3CR3T",
    "?a=0&auth_key=1797511800-S3CR3T-0-H4SH&eid=E1D&l=S3CR3T&rc=S3CR3T&br=947&lr=1&src=kept",
    "Signature=S3CR3T #\u017fig=S3CR3T &auth_\u212aey=1797511800-S3CR3T &TO\u212aEN=S3CR3T &l=",
    '&Signature=S3CR3T\\/S3CR3T\\u0026x=1 &eid=E1D\\"next &rc=%2BS3CR3T%2F',
    "xhttps://hwvideoseo.dramaboxdb.com/1.mp4?Expires=1&Signature=S3CR3T "
    + "a" * 40
    + "https://hwvideoseo.dramaboxdb.com/1.mp4?Expires=2&q=S3CR3T",
    "//cfcdn.netshort.com/o?a=0&auth_key=1797511800-S3CR3T&new=S3CR3T // TODO: why? x=1",
    # a separator in each spelling the redaction lists — `;`, an HTML entity, JSON's and
    # JavaScript's escapes, percent-encoded once or twice — and `=` the same ways: no signed value
    # after it is kept
    '<a href="https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800;Signature=S3CR3T;'
    'Key-Pair-Id=K3Y">',
    '"https://hwvideoseo.dramaboxdb.com/67/x.mp4\\u003fSignature=S3CR3T\\u0026Key-Pair-Id=K3Y'
    '\\u0026Expires=1797511800"',
    "see https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800&#38;Signature=S3CR3T"
    "&#x26;Key-Pair-Id=K3Y",
    "x.mp4\\x3fSignature=S3CR3T\\x26Key-Pair-Id=K3Y x%3BSignature%3DS3CR3T "
    "x%2526Key-Pair-Id%253DK3Y",
    "x?Signature\\u003dS3CR3T&Key-Pair-Id&#61;K3Y&Policy&#x3D;S3CR3T&sig\\x3dS3CR3T",
    ";l=S3CR3T;rc=S3CR3T &#59;eid=E1D",
)


def _nested_dicts(depth: int, inner: Any) -> Any:
    """``inner`` inside ``depth`` objects, each one key deep: ``{"k0": {"k1": … inner}}``."""
    for level in reversed(range(depth)):
        inner = {f"k{level}": inner}
    return inner


def _nested_lists(depth: int, inner: Any) -> Any:
    """``inner`` inside ``depth`` lists: ``[[… inner]]``."""
    for _ in range(depth):
        inner = [inner]
    return inner


#: JSON values for the redaction: token-like keys (``^sid\b`` included) in every case and Unicode
#: corner, nesting past both depth limits, addresses of every kind, JSON-LD text rows.
REDACT_VALUES: tuple[Any, ...] = (
    {
        "Token": "a",
        "csrfToken": "b",
        "x_session_id": "c",
        "SID": "d",
        "sid": "e",
        "sid_x": "f",
        "sid-x": "g",
        "side": "kept",
        "sid\u00e9": "kept",
        "\u017fid": "h",
        "s\u0131d": "i",
        "S\u0130D": "j",
        "to\u212aen": "k",
        "password": 1,
        "secretKey": [1],
        "Cookie": {"a": 1},
        "kept": {"cookies": {"a": 1}, "list": [{"sessionid": "x"}, "y"]},
    },
    {
        "mp4": "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=S3CR3T"
        "&Key-Pair-Id=K3Y",
        "freeSource": "https://hwvideoseo.dramaboxdb.com/p.mp4?Expires=1&Signature=S3CR3T#t",
        "m3u8Url": "https://www.dramaboxdb.com/x.m3u8?sign=S3CR3T&t=1",
        "cover": "https://thwztvideo.dramaboxdb.com/1/2.mp4.jpg@w=100&h=135",
        "playVoucher": "https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-S3CR3T-0-H&eid=E",
        "subtitleList": [{"url": "https://cfcdn.netshort.com/s.vtt?auth_key=1797511800-S3CR3T"}],
        "plain": ["https://h/p", "HTTPS://h/p?a=1", " https://h/p?a=1", "http://h/p?", "x?y"],
        "jsonld": 'T{"@context":"x","token":"S3CR3T","url":"https://cfcdn.netshort.com/o?'
        'auth_key=17-S3CR3T"}',
        "numbers": [0, 1.5, -2, True, False, None],
    },
    _nested_dicts(14, {"token": "S3CR3T"}),
    _nested_lists(72, "https://h/p?sig=S3CR3T"),
    "https://cfcdn.netshort.com/o?auth_key=1797511800-S3CR3T",
    "T{}",
    None,
    7,
    # a signed address in the spellings below (the scheme in any case or none, padded, another
    # scheme or host) or with no address at all: the redaction fails closed
    [
        "HTTPS://hwvideoseo.dramaboxdb.com/1.mp4?Expires=1796508000&Signature=S3CR3T",
        " https://hwvideoseo.dramaboxdb.com/1.mp4?Expires=1796508000&Key-Pair-Id=K3Y ",
        "\u2028https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-S3CR3T&eid=E1D\x85",
        "//hwvideoseo.dramaboxdb.com/1.mp4?Expires=1796508000&Signature=S3CR3T",
        "Https://h/p?a=S3CR3T",
        "x://h/p?a=S3CR3T",
        "Expires=1&Signature=S3CR3T&Key-Pair-Id=K3Y",
        "see https://hwvideoseo.dramaboxdb.com/1.mp4?Expires=1&Signature=S3CR3T&Key-Pair-Id=K3Y",
        "auth_key=1797511800-S3CR3T-0-H4SH",
        "no separator before it: \u017fignature=kept",
        "a?b=c",
        # a public value kept whole by the media rule, a signed key written inside it
        "https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800;Signature=S3CR3T",
        "https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800%26Signature%3DS3CR3T",
        "see https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800&#38;Signature=S3CR3T",
        "https://cfcdn.netshort.com/o?a=0&br=947;eid=E1D",
        "https://h/p?a=1;Signature=S3CR3T",
        # an address off the video host, a signed key inside its query with no plain `=`
        "https://h/p?x%26Signature%3DS3CR3T",
        "https://h/p?Expires%3D1%26Signature%3DS3CR3T",
    ],
)


def test_what_a_dump_and_a_report_keep_of_a_sites_data_is_redacted_the_same_way() -> None:
    """``redact_text``, ``redact_payload`` and ``redact_data`` (``sites/discovery.py``,
    ``discovery/static.py``) — what ``--dump-raw`` writes and the extension's "did not download"
    report keeps of a site's list entries (``sites/base.redactText``, ``redactPayload``,
    ``redactData``) — over every fixture page as a dump writes it (NetShort's pushes joined), the
    data every page carries, every listed episode's entry, and the crafted texts and values; then
    no secret of the crafted ones is left in either."""
    from dramafetch.discovery.static import redact_payload
    from dramafetch.sites.discovery import redact_data, redact_text

    calls: list[dict[str, Any]] = []
    expected: list[Any] = []
    labels: list[Any] = []

    def add(label: Any, js: dict[str, Any], py: Any) -> None:
        labels.append(label)
        calls.append(js)
        expected.append(py)

    for index, (key, link, text) in enumerate(site_fixture_pages()):
        site = SITE_MODULES[key].SITE
        dumped = site.dump_text(text)
        add(
            (index, "text"),
            call("parity.siteText", "redactText", key, dumped),
            redact_text(site, dumped),
        )
        data = site.page_data(text)
        add(
            (index, "data"),
            call("parity.siteText", "redactData", key, data),
            redact_data(site, data),
        )
        kind, series = site_listing(key, site_ref(link), text)
        for episode in series.episodes if kind == "ok" else []:
            add(
                (index, episode.number),
                call("parity.siteText", "redactData", key, episode.raw),
                redact_data(site, episode.raw),
            )
    for key in SITE_MODULES:
        site = SITE_MODULES[key].SITE
        for index, text in enumerate(REDACT_TEXTS):
            add(
                (key, "text", index),
                call("parity.siteText", "redactText", key, text),
                redact_text(site, text),
            )
        for index, value in enumerate(REDACT_VALUES):
            add(
                (key, "data", index),
                call("parity.siteText", "redactData", key, value),
                redact_data(site, value),
            )
    redacted = len(calls)  # the crafted texts and values end here: no secret is left in them
    for index, value in enumerate(REDACT_VALUES):
        add(("payload", index), call("sites/base.redactPayload", value), redact_payload(value))
    values = js_values(calls)
    assert_same(list(zip(labels, expected, values, strict=True)))
    assert len(calls) > 200
    crafted = values[redacted - 2 * (len(REDACT_TEXTS) + len(REDACT_VALUES)) : redacted]
    shown = json.dumps(crafted, ensure_ascii=False)
    for secret in ("S3CR3T", "K3Y", "8f1a2b3c", "MTczMzM", "abc123", "E1D", "H4SH"):
        assert secret not in shown, secret
    for kept in ("Expires=1796508000", "auth_key=1797511800-REDACTED", "br=947", "<too deep>"):
        assert kept in shown, kept


SITE_URLS = (
    *EXPIRY_URLS,
    "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=S3CR3T&Key-Pair-Id=K3Y",
    "https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-S3CR3T-0-H4SH&br=947&eid=E1D&new=N#f",
    "https://cfcdn.netshort.com/o?auth_key=-S3CR3T&auth_key=17-x&x",
    "https://cfcdn.netshort.com/o?auth_key=\uff11\uff17-x",
    "https://h/p?x=1&y=&z",
    "https://h/p#x",
    "https://h/p#x?y=1",
    "https://h/p?Expires=1&Expires=2",
    "https://h/p?Expires=1234567890123",
    "https://User@WWW.DramaBox.com:8443/x?y",
    "https://WWW.DRAMABOX.COM./x",
    "https://[fe80::1%25Zone]:80/x",
    "not an address",
    "https://",
    "",
)


#: DramaBox names (``bookNameEn``) as an episode page's address writes them: the site's own (``$``),
#: every sign RFC 3986 lets a path segment keep or not, escapes, slashes, letters of any script,
#: astral characters (two UTF-16 units, one Python character), a lone surrogate, the length bound.
SLUG_NAMES = (
    "Prices-Fell-a-Millionfold-5000$-Made-Me-the-Richest-Man",
    "The-Racer-I-Should-Hate",
    "a b",
    "!$&'()*+,;=:@-._~",
    "%2e%2e",
    "100%",
    "x/y",
    "x\\y",
    "x?y#z",
    '"<>`{}|^[]',
    "caf\u00e9",
    "\u5bbf\u6575\u30ec\u30fc\u30b5\u30fc",
    "\U0001f600" * 3,
    "\ud800",
    "a\udc00b",
    "\u017f\u212a",
    "..",
    ".",
    "",
    "x" * 200,
    "x" * 201,
    "\U0001f600" * 200,
    "\U0001f600" * 201,
)


def test_the_small_readers_match() -> None:
    scalars = [value for value in FUZZ_SCALARS if not isinstance(value, float) or value == value]
    scalars += [
        "701576076",
        "a b",
        "x" * 64,
        "x" * 65,
        "c-1_2",
        "234.382",
        "1e3",
        "0x10",
        "1.5.5",
        "123456789.123456789",
        "1234567890",
        149680,
        499,
        500,
        10**13,
        86400,
        86400.4,
        86400.5,
        -0.0,
        2**53 - 1,
        2**53,
        3.0,
        3.5,
        # JavaScript cannot tell 1.0 from 1: a whole float is the whole number in both
        1.0,
        1e15,
        2.0**53,
        1e300,
        # an integer past every float: JavaScript reads it as Infinity, Python never makes it one
        10**400,
        -(10**400),
    ]
    hosts = list(site_dramabox.MEDIA_HOSTS)
    readers = ("idText", "countOf", "textOf", "wholeSeconds", "msSeconds")
    calls = [call(f"sites/base.{name}", value) for value in scalars for name in readers]
    calls += [call("sites/base.urlHost", url) for url in SITE_URLS]
    calls += [call("sites/base.httpsOn", url, hosts) for url in SITE_URLS]
    calls += [
        call("sites/base.queryValue", url, key)
        for url in SITE_URLS
        for key in ("Expires", "auth_key", "x")
    ]
    calls += [
        call("sites/base.redactQuery", url, ["Expires", "a"], ["auth_key"]) for url in SITE_URLS
    ]
    calls += [call("sites/base.endpointOf", url) for url in SITE_URLS]
    calls += [call("sites/dramabox.expiresOf", url) for url in SITE_URLS]
    calls += [call("sites/netshort.expiresOf", url) for url in SITE_URLS]
    calls += [call("sites/dramabox.redactUrl", url) for url in SITE_URLS]
    calls += [call("sites/netshort.redactUrl", url) for url in SITE_URLS]
    calls += [call("sites/dramabox.slugText", value) for value in scalars]
    calls += [call("sites/dramabox.slugText", value) for value in SLUG_NAMES]
    values = js_values(calls)
    expected: list[Any] = []
    for value in scalars:
        expected += [
            site_base.id_text(value),
            site_base.count_of(value),
            site_base.text_of(value),
            site_base.whole_seconds(value),
            site_base.ms_seconds(value),
        ]
    expected += [site_base.url_host(url) for url in SITE_URLS]
    expected += [site_base.https_on(url, tuple(hosts)) for url in SITE_URLS]
    expected += [
        site_base.query_value(url, key) for url in SITE_URLS for key in ("Expires", "auth_key", "x")
    ]
    expected += [site_base.redact_query(url, ("Expires", "a"), ("auth_key",)) for url in SITE_URLS]
    expected += [site_base.endpoint_of(url) for url in SITE_URLS]
    expected += [site_dramabox.expires_of(url) for url in SITE_URLS]
    expected += [site_netshort.expires_of(url) for url in SITE_URLS]
    expected += [site_dramabox.redact_url(url) for url in SITE_URLS]
    expected += [site_netshort.redact_url(url) for url in SITE_URLS]
    expected += [site_dramabox.slug_text(value) for value in scalars]
    expected += [site_dramabox.slug_text(value) for value in SLUG_NAMES]
    assert_same(
        [(index, py, js) for index, (py, js) in enumerate(zip(expected, values, strict=True))]
    )
    # the access rules over their inputs: DramaBox's entry, NetShort's flags
    entries = [
        entry for lst in dramabox_entry_corpus(random.Random(FUZZ_SEED + 55), 60) for entry in lst
    ]
    entries = [entry for entry in entries if isinstance(entry, dict)]
    books = [None, {}, {"cover": "https://thwztchapter.dramaboxdb.com/b/1.jpg@w=360&h=640"}]
    flags = [
        [],
        [False],
        [False, False],
        [True],
        [None],
        [False, None],
        ["false"],
        [0],
        [False, True],
    ]
    accessible = [[], [True], [False], [None], [True, False]]
    delisted = [None, True, False, 1, "true"]
    calls = [call("sites/dramabox.entryAccess", entry) for entry in entries]
    calls += [call("sites/dramabox.coverOf", entry, book) for entry in entries for book in books]
    calls += [
        call("sites/netshort.accessFrom", f, a, d)
        for f in flags
        for a in accessible
        for d in delisted
    ]
    values = js_values(calls)
    expected = [list(_as_lists(site_dramabox.entry_access(entry))) for entry in entries]
    expected += [site_dramabox.cover_of(entry, book) for entry in entries for book in books]
    expected += [
        list(_as_lists(site_netshort.access_from(f, a, d)))
        for f in flags
        for a in accessible
        for d in delisted
    ]
    assert_same(
        [(index, py, js) for index, (py, js) in enumerate(zip(expected, values, strict=True))]
    )


def _as_lists(decision: tuple[str, tuple[str, ...], bool]) -> tuple[str, list[str], bool]:
    access, hints, guessed = decision
    return access, list(hints), guessed


def test_the_sites_names_folders_texts_and_constants_are_the_python_ones() -> None:
    ids = [
        "7699393770256782354",
        "dramabox:42000026799",
        f"netshort:{NS_SITE_ID}",
        ":1",
        "a:b:c",
        "evil:1",
        "",
        "dramabox:",
    ]
    calls = []
    for series_id in ids:
        calls += [
            call("messages.siteOf", series_id),
            call("messages.siteIdOf", series_id),
            call("messages.folderTag", series_id),
            call("sites/index.sourceName", series_id),
        ]
    calls += [call("messages.seriesKey", site, "42") for site in ("tiktok", "dramabox", "netshort")]
    values = js_values(calls)
    expected: list[Any] = []
    for series_id in ids:
        expected += [
            models.site_of(series_id),
            models.site_id_of(series_id),
            models.folder_tag(series_id),
            sites.source_name(series_id),
        ]
    expected += [models.series_key(site, "42") for site in ("tiktok", "dramabox", "netshort")]
    assert_same(
        [(index, py, js) for index, (py, js) in enumerate(zip(expected, values, strict=True))]
    )

    # the texts that name a site, the locked rows, the host permissions, each site's fields
    episodes = [
        Episode(
            10,
            "1",
            "Episode 10",
            "dramabox:1",
            lock_hints=hints,
            access="locked",
            guessed_lock=guessed,
        )
        for hints, guessed in (
            (("unlock=false",), False),
            (("unlock unknown",), True),
            (("isLock=true", "isDelisted=true"), False),
            ((), False),
        )
    ]
    keys = ("dramabox", "netshort")
    texts: list[tuple[str, tuple[Any, ...]]] = [
        ("noUsableUrlText", (site_base.GATE_EXPIRED,)),
        ("unavailableText", ()),
        ("lockedInRecordText", (["unlock=false", "x"],)),
        ("lockedInRecordText", ([],)),
        ("mediaRateLimitedText", ()),
        ("pageStatusText", (404,)),
        ("coverHostText", ()),
        ("rateLimitedText", ()),
        ("refusedText", (503,)),
        ("blockPageText", ()),
        ("hostPermissions", ()),
    ]
    python_texts = {
        "noUsableUrlText": site_base.no_usable_url_text,
        "unavailableText": site_base.unavailable_text,
        "lockedInRecordText": lambda site, hints: site_base.locked_in_record_text(
            site, tuple(hints)
        ),
        "mediaRateLimitedText": site_base.media_rate_limited_text,
        "pageStatusText": site_base.page_status_text,
        "coverHostText": site_base.cover_host_text,
        "rateLimitedText": site_base.rate_limited_text,
        "refusedText": site_base.refused_text,
        "blockPageText": site_base.block_page_text,
        "hostPermissions": lambda site: list(site.host_permissions),
    }
    calls = [
        call("parity.siteLockedMessage", key, js_site_episode(episode), {"includeLocked": include})
        for key in keys
        for episode in episodes
        for include in (False, True)
    ]
    calls += [call("parity.siteText", name, key, *args) for key in keys for name, args in texts]
    calls += [call("parity.siteFields", key) for key in keys]
    values = js_values(calls)
    expected = [
        site_base.locked_message(SITE_MODULES[key].SITE, episode, include_locked=include)
        for key in keys
        for episode in episodes
        for include in (False, True)
    ]
    expected += [
        python_texts[name](SITE_MODULES[key].SITE, *args) for key in keys for name, args in texts
    ]
    for key in keys:
        site = SITE_MODULES[key].SITE
        expected.append(
            {
                "key": site.key,
                "name": site.name,
                "origin": site.origin,
                "linkHosts": list(site.link_hosts),
                "mediaHosts": list(site.media_hosts),
                "coverHosts": list(site.cover_hosts),
                "mediaKind": site.media_kind,
                "refusalStatuses": list(site.refusal_statuses),
                "refusalMarkers": list(site.refusal_markers),
                "dataMarker": site.data_marker,
                "publicQueryKeys": list(site.public_query_keys),
                "expiryQueryKeys": list(site.expiry_query_keys),
                "linkExample": site.link_example,
            }
        )
    assert_same(
        [(index, py, js) for index, (py, js) in enumerate(zip(expected, values, strict=True))]
    )

    constants: dict[str, Any] = {
        "messages.TIKTOK_SITE": models.TIKTOK_SITE,
        "messages.TIKTOK_NAME": models.TIKTOK_NAME,
        "messages.SITE_KEY_SEPARATOR": models.SITE_KEY_SEPARATOR,
        "messages.FOLDER_TAG_SEPARATOR": models.FOLDER_TAG_SEPARATOR,
        "messages.MAX_EPISODE_NUMBER": models.MAX_EPISODE_NUMBER,
        "sites/base.EXPIRY_MARGIN_S": site_base.EXPIRY_MARGIN_S,
        "sites/base.MEDIA_KIND_MP4": site_base.MEDIA_KIND_MP4,
        "sites/base.MEDIA_KINDS": list(site_base.MEDIA_KINDS),
        "sites/base.MAX_DURATION_S": site_base.MAX_DURATION_S,
        "sites/base.SOURCE_LIST": site_base.SOURCE_LIST,
        "sites/base.SOURCE_RECORD": site_base.SOURCE_RECORD,
        "sites/base.SOURCE_NONE": site_base.SOURCE_NONE,
        "sites/base.EPISODE_TITLE_PREFIX": site_base.EPISODE_TITLE_PREFIX,
        "sites/base.GATE_LOCKED": site_base.GATE_LOCKED,
        "sites/base.GATE_NO_URL": site_base.GATE_NO_URL,
        "sites/base.GATE_NOT_HTTPS": site_base.GATE_NOT_HTTPS,
        "sites/base.GATE_FOREIGN_HOST": site_base.GATE_FOREIGN_HOST,
        "sites/base.GATE_NOT_OWN_RECORD": site_base.GATE_NOT_OWN_RECORD,
        "sites/base.GATE_NO_EXPIRY": site_base.GATE_NO_EXPIRY,
        "sites/base.GATE_EXPIRED": site_base.GATE_EXPIRED,
        "sites/base.GATE_EXPIRES_SOON": site_base.GATE_EXPIRES_SOON,
        "sites/base.NO_USABLE_URL_TEXT": site_base.NO_USABLE_URL_TEXT,
        "sites/base.WATCH_IN_APP_TEXT": site_base.WATCH_IN_APP_TEXT,
        "sites/base.NEVER_ASKED_TEXT": site_base.NEVER_ASKED_TEXT,
        "sites/index.SITES": None,  # by its keys, below
        "sitediscovery.PAGE_TIMEOUT_S": site_net.PAGE_TIMEOUT_S,
        "sitediscovery.MAX_PAGE_BYTES": site_net.MAX_PAGE_BYTES,
        "sitediscovery.MAX_SITE_REDIRECTS": site_net.MAX_REDIRECTS,
        "sitediscovery.PAGE_ACCEPT": site_net.PAGE_ACCEPT,
        "downloader.MAX_MEDIA_BYTES": site_net.MAX_MEDIA_BYTES,
        "downloader.MEDIA_ACCEPT": site_net.MEDIA_ACCEPT,
        "downloader.COVER_ACCEPT": site_net.COVER_ACCEPT,
        "downloader.MAX_SITE_COVER_READ": site_downloader._MAX_COVER_READ,
        "downloader.MAX_GETS_PER_EPISODE": site_downloader.MAX_GETS_PER_EPISODE,
    }
    for key, module in SITE_MODULES.items():
        for name in (
            "KEY",
            "NAME",
            "ORIGIN",
            "PAGE_HOSTS",
            "LINK_HOSTS",
            "MEDIA_HOSTS",
            "COVER_HOSTS",
            "LOCKED_HINT",
            "UNKNOWN_HINT",
            "REFUSAL_STATUSES",
            "REFUSAL_MARKERS",
            "DATA_MARKER",
            "PUBLIC_QUERY_KEYS",
            "LINK_EXAMPLE",
            "NO_DATA_MESSAGE",
        ):
            value = getattr(module, name)
            constants[f"sites/{key}.{name}"] = list(value) if isinstance(value, tuple) else value
    for name in ("DRAMA_PAGE", "EPISODE_PAGE", "EXPIRES_KEY", "FOREIGN_HINT", "NO_URL_HINT"):
        constants[f"sites/dramabox.{name}"] = getattr(site_dramabox, name)
    for name in ("AUTH_KEY", "DELISTED_HINT", "NOT_FREE_HINT", "DELISTED_WARNING"):
        constants[f"sites/netshort.{name}"] = getattr(site_netshort, name)
    names = list(constants)
    values = js_values([call("$const", name) for name in names])
    rows = []
    for name, value in zip(names, values, strict=True):
        if name == "sites/index.SITES":
            rows.append((name, list(sites.SITES), list(value)))
        else:
            rows.append((name, constants[name], value))
    assert_same(rows)


def test_a_sites_report_line_and_warnings_name_the_site() -> None:
    """``series_report`` / ``report_line`` of a site's drama — the generated runs of TikTok's
    test, renamed a site's — and the listing's warnings with the site as their source."""
    rng = random.Random(FUZZ_SEED + 56)
    runs = generated_runs(rng, 200)
    renamed: list[tuple[Series | None, list[DownloadResult], dict[str, Any]]] = []
    for index, (series, results, options) in enumerate(runs):
        series_id = ("dramabox:42", f"netshort:{NS_SITE_ID}")[index % 2]
        options = dict(options)
        if "series_id" in options:
            options["series_id"] = series_id
        if series is not None:
            episodes = [replace(episode, series_id=series_id) for episode in series.episodes]
            series = replace(series, series_id=series_id, episodes=episodes)
            by_number = {episode.number: episode for episode in episodes}
            results = [
                replace(result, episode=by_number[result.episode.number]) for result in results
            ]
        else:
            results = [
                replace(result, episode=replace(result.episode, series_id=series_id))
                for result in results
            ]
        renamed.append((series, results, options))
    calls = [
        call(
            "parity.seriesReportToDict",
            js_series(series) if series else None,
            [js_result(result) for result in results],
            js_report_options(options),
        )
        for series, results, options in renamed
    ]
    values = js_values(calls)
    rows = []
    for index, ((series, results, options), value) in enumerate(zip(renamed, values, strict=True)):
        report = engine.series_report(series, results, **options)
        rows.append((index, engine.report_to_dict(report), value))
    assert_same(rows)
    lines = [value["line"] for value in values]
    assert any("missing from DramaBox's list" in line for line in lines)
    assert any("missing from NetShort's list" in line for line in lines)
    assert not any("TikTok" in line for line in lines)
    sources = ("DramaBox", "NetShort", "TikTok")
    warning_calls = []
    warning_expected = []
    for source in sources:
        for total in (None, 0, 3, 5):
            for skipped in ([], [models.SkippedItem(catalog.SKIP_NO_ID)]):
                episodes = [report_episode(1), report_episode(3, "locked", hints=("unlock=false",))]
                warning_calls.append(
                    call(
                        "catalog.catalogWarnings",
                        [js_episode_in(episode) for episode in episodes],
                        total,
                        {
                            "skipped": [js_skipped(item) for item in skipped],
                            "itemsReceived": len(episodes) + len(skipped),
                            "source": source,
                        },
                    )
                )
                warning_expected.append(
                    catalog.catalog_warnings(
                        episodes,
                        total,
                        skipped=skipped,
                        items_received=len(episodes) + len(skipped),
                        source=source,
                    )
                )
    assert_same(
        [
            (index, py, js)
            for index, (py, js) in enumerate(
                zip(warning_expected, js_values(warning_calls), strict=True)
            )
        ]
    )


@pytest.mark.usefixtures("half_hour_time_zone")
def test_a_sites_cooldown_texts_and_records_match() -> None:
    start = 1761200000.0
    reasons = ("DramaBox refused the page (HTTP 403): wait 30-60 minutes before trying again", "x")
    calls = []
    expected = []
    for reason in reasons:
        for site in ("DramaBox", "NetShort", "Drama<b>Box!", "!!", None):
            calls.append(
                call(
                    "cooldown.makeCooldown",
                    reason,
                    "dramabox",
                    {"now": start, "minutes": 30, "site": site},
                )
            )
            recorded = cooldown.record_block(reason, "dramabox", now=start, site=site)
            stored = json.loads(cooldown.cooldown_path().read_text(encoding="utf-8"))
            expected.append({"cooldown": js_cooldown(recorded), "record": stored})
    values = js_values(calls)
    assert_same(
        [(index, py, js) for index, (py, js) in enumerate(zip(expected, values, strict=True))]
    )
    lift = f"delete {cooldown.cooldown_path()} to lift it, at your own risk"
    items = [
        cooldown.Cooldown(start + 1800, reasons[0], "discovery", start, "DramaBox"),
        cooldown.Cooldown(start + 1800, "r", "netshort", None, "NetShort"),
    ]
    messages = js_values(
        [
            call("cooldown.cooldownMessage", js_cooldown(item), {"now": start + 61, "lift": lift})
            for item in items
        ]
    )
    assert messages == [cooldown.cooldown_message(item, now=start + 61) for item in items]
    assert all("before contacting any site again" in message for message in messages)
    raws: list[Any] = [
        {
            "until": start,
            "reason": "a",
            "source": "dramabox",
            "recorded_at": start,
            "site": "DramaBox",
        },
        {"until": start, "reason": "a", "source": "x", "site": 5},
        {"until": start, "reason": "a", "source": "x", "site": "a" * 60},
        {"until": start, "reason": "a", "source": "x", "site": ""},
    ]
    parsed = js_values([call("cooldown.parseCooldown", raw) for raw in raws])
    rows = []
    for raw, value in zip(raws, parsed, strict=True):
        cooldown.cooldown_path().write_text(json.dumps(raw), encoding="utf-8")
        read = cooldown.read_cooldown()
        rows.append((raw, js_cooldown(read) if read is not None else None, value))
    assert_same(rows)
