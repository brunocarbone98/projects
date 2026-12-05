// @ts-check
// Unit tests of src/lib/display.js: every text the engine can show, made by the REAL functions —
// report lines, the cooldown, the pacing and its announcements, the stops, the batch table, the
// list's warnings, the text box's and the settings' refusals, every exported message constant,
// the downloader's and the discovery's failures — read in Spanish without one English template word
// outside the data, in English without a command-line flag, the data byte for byte; unknown texts
// unchanged; random input never throws.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  LEFT_OUT_REASONS,
  NO_PLAY_ADDRESS,
  SHORT_HEADER_HINT_PREFIX,
  SKIP_NO_ID,
  SKIP_NO_NUMBER,
  SKIP_OTHER_DRAMA,
  catalogWarnings,
  makeEpisode,
  placedText,
  uncertainText,
} from "../src/lib/catalog.js";
import { EXTENSION_LIFT_TEXT, cooldownMessage, cooldownStopReason, cooldownSummary, makeCooldown } from "../src/lib/cooldown.js";
import { DEFAULT_LABELS, STATUS_LABELS, displayLanguageOf, displayText, formatDuration, pauseLine, statusLabel } from "../src/lib/display.js";
import * as messages from "../src/lib/messages.js";
import { nameFormatProblem } from "../src/lib/naming.js";
import {
  JOB_REST,
  LONG_REST,
  PACE,
  PacingState,
  REST,
  SERIES_REST,
  afterResult,
  describeBatchPacing,
  describePacing,
  pacingOptions,
  pacingProblem,
  pauseMessage,
  seededRng,
} from "../src/lib/pacing.js";
import {
  batchStatus,
  completeSkip,
  drmMemorySkip,
  lockedResult,
  manifestSkip,
  notListedResults,
  notStartedMessage,
  reportLine,
  seriesReport,
  stoppedResult,
} from "../src/lib/report.js";
import { markComplete, newState, record } from "../src/lib/state.js";
import { parseInput, parseSeriesList } from "../src/lib/urls.js";
import {
  CHALLENGE_MESSAGE,
  DiscoveryError,
  EMPTY_LIST_MESSAGE,
  FIRST_PAGE_WARNING,
  LOGIN_REDIRECT_MESSAGE,
  NOTHING_NEW_WARNING,
  NO_CURSOR_WARNING,
  NO_LIST_WARNING,
  discoverSeries,
} from "../src/app/discovery.js";
import { Downloader, SaveError } from "../src/app/downloader.js";
import { RedirectTracker, fetchFollowing } from "../src/app/redirects.js";
import { STORAGE_REFUSED_PREFIX, StopRequested, resolve, storageRefusedReason } from "../src/app/engine.js";
import { FAVORITES_CHALLENGE_MESSAGE, FAVORITES_RATE_LIMIT_MESSAGE } from "../src/app/favorites.js";
import { settingsProblem, DEFAULT_SETTINGS } from "../src/app/storage.js";
import * as siteBase from "../src/lib/sites/base.js";
import * as dramabox from "../src/lib/sites/dramabox.js";
import * as netshort from "../src/lib/sites/netshort.js";
import { SITES, parseSiteUrl } from "../src/lib/sites/index.js";
import { SiteNetError, siteNetwork } from "../src/app/sitediscovery.js";

/** @param {string} relative @returns {URL} */
const file = (relative) => new URL(`../${relative}`, import.meta.url);
/** @param {string} language @returns {Record<string, {message: string}>} */
const locale = (language) => JSON.parse(readFileSync(file(`_locales/${language}/messages.json`), "utf8"));
const ES = locale("es");
const EN = locale("en");

/** The labels the app page passes (`i18n.displayLabels`): the Spanish UI's own words. */
const ES_LABELS = {
  recheck: String(ES["recheckLabel"]?.message),
  includeLocked: String(ES["includeLockedLabel"]?.message),
  fields: {
    delay_min_s: String(ES["settingDelayMin"]?.message),
    delay_max_s: String(ES["settingDelayMax"]?.message),
    rest_every: String(ES["settingRestEvery"]?.message),
    rest_min_s: String(ES["settingRestMin"]?.message),
    rest_max_s: String(ES["settingRestMax"]?.message),
  },
};
const EN_LABELS = { recheck: String(EN["recheckLabel"]?.message), includeLocked: String(EN["includeLockedLabel"]?.message) };

/** @param {string} text */
const es = (text) => displayText(text, { lang: "es", labels: ES_LABELS });
/** @param {string} text */
const en = (text) => displayText(text, { lang: "en", labels: EN_LABELS });

/**
 * The English template words no Spanish text may keep outside its data.
 * @type {readonly string[]}
 */
const ENGLISH_WORDS = [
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
];

// The data of the corpus: none of it holds an English template word.
const SERIES_NAME = "Zafiro Rojo";
const NAME_FORMAT = "{series} - Capitulo {number}";
const FILE_01 = "Zafiro Rojo - Capitulo 01.mp4";
const MEDIA_HOST = "v16-webapp-prime.tiktok.com";
const COVER_HOST = "p16-sign-sg.tiktokcdn.com";
const HINTS = ["vipOnly=True", "coinCost=30"];
const SERIES_ID = "7699393770256782354";
/** Everything a corpus text may carry as data; URLs (TikTok's own paths) count as data too. */
const DATA = [SERIES_NAME, FILE_01, MEDIA_HOST, COVER_HOST, "evil.example.com", ...HINTS, SERIES_ID, "ERR_42"];

/**
 * `text` without its data: the data strings above, URLs and URL templates, `'quoted'` reprs.
 * @param {string} text
 * @returns {string}
 */
function withoutData(text) {
  let out = text;
  for (const data of DATA) out = out.split(data).join(" ");
  return out
    .replace(/https?:\/\/\S+/g, " ")
    .replace(/\S*\/shortdrama\/episode\/\S*/g, " ")
    .replace(/'[^']*'/g, " ");
}

/**
 * Assert that `text` reads in Spanish: different from the English, no English template word
 * outside its data, every data string of the English kept byte for byte.
 * @param {string} text the engine's text
 * @param {string} [label] what made it
 */
function assertSpanish(text, label = text) {
  const spanish = es(text);
  assert.notEqual(spanish, en(text), `${label}: not translated`);
  const bare = withoutData(spanish).toLowerCase();
  for (const word of ENGLISH_WORDS) assert.ok(!bare.includes(word), `${label}: "${word}" left in ${JSON.stringify(spanish)}`);
  for (const data of DATA) {
    if (text.includes(data)) assert.ok(spanish.includes(data), `${label}: the data ${data} changed in ${JSON.stringify(spanish)}`);
  }
  const english = en(text);
  for (const flag of ["--recheck", "--include-locked", "cookies.txt"]) assert.ok(!english.includes(flag), `${label}: ${flag} in English`);
}

/**
 * @param {number} number
 * @param {{access?: "free" | "unlocked" | "locked", hints?: string[], drm?: boolean, urls?: string[], durationS?: number}} [options]
 */
function episode(number, options = {}) {
  const access = options.access ?? "free";
  const urls = options.urls ?? [`https://${MEDIA_HOST}/v/${number}.mp4`];
  return makeEpisode({
    number,
    itemId: `76994000000000000${String(number).padStart(2, "0")}`,
    title: `Capitulo ${number}`,
    seriesId: SERIES_ID,
    seriesName: SERIES_NAME,
    durationS: options.durationS ?? 3,
    access,
    paid: access !== "free",
    drm: options.drm ?? false,
    lockHints: access === "locked" ? options.hints ?? [...HINTS, NO_PLAY_ADDRESS] : [],
    coverUrl: `https://${COVER_HOST}/c/${number}.jpeg`,
    raw: { id: `item${number}`, video: { playAddr: access === "locked" ? "" : urls } },
  });
}

/** @param {import("../src/lib/catalog.js").Episode[]} episodes @param {number | null} [totalHint] */
const series = (episodes, totalHint = null) => ({ seriesId: SERIES_ID, name: SERIES_NAME, episodes, totalHint, warnings: [] });

/**
 * @param {import("../src/lib/catalog.js").Episode} ep
 * @param {import("../src/lib/messages.js").Status} status
 * @param {string} [message]
 */
const row = (ep, status, message = "") => ({ episode: ep, status, message, path: null });

// ------------------------------------------------------------------------ the corpus

/** @returns {string[]} report lines of every shape, made by reportLine */
function reportLines() {
  const four = [episode(1), episode(2), episode(3, { access: "unlocked" }), episode(4, { access: "locked" })];
  /** @type {string[]} */
  const lines = [];
  // complete: downloaded, on disk, a paid episode the account unlocked, locked ones
  lines.push(reportLine(seriesReport(series(four.slice(0, 2)), [row(four[0], "done"), row(four[1], "done")])));
  lines.push(reportLine(seriesReport(series(four.slice(0, 1)), [row(four[0], "done")])));
  lines.push(
    reportLine(
      seriesReport(series(four), [
        row(four[0], "done"),
        manifestSkip(four[1], `/home/me/Downloads/DramaFetch/${FILE_01}`),
        row(four[2], "done"),
        lockedResult(four[3]),
      ]),
    ),
  );
  const twoLocked = [...four, episode(5, { access: "locked" })];
  lines.push(
    reportLine(
      seriesReport(series(twoLocked), [
        manifestSkip(four[0], FILE_01),
        manifestSkip(four[1], FILE_01),
        row(four[2], "skipped-exists"),
        lockedResult(four[3]),
        lockedResult(twoLocked[4]),
      ]),
    ),
  );
  // DRM: a download found encrypted (failed), then remembered (skipped-locked)
  lines.push(reportLine(seriesReport(series(four.slice(0, 2)), [row(four[0], "done"), row(four[1], "failed-unavailable", messages.DRM_MESSAGE)])));
  lines.push(reportLine(seriesReport(series(four.slice(0, 2)), [row(four[0], "done"), drmMemorySkip(four[1])])));
  // partial: failures, not downloaded, gaps (one and several), more listed than announced, a stop
  const gappy = [episode(1), episode(2), episode(5), episode(9)];
  lines.push(
    reportLine(
      seriesReport(series(gappy, 3), [row(gappy[0], "done"), row(gappy[1], "failed-rate-limited", "stopped: x")], {
        stopped: "episode 2 failed-rate-limited",
      }),
    ),
  );
  lines.push(reportLine(seriesReport(series([episode(1), episode(3)]), [row(episode(1), "done")])));
  lines.push(reportLine(seriesReport(series(four), [row(four[0], "failed"), row(four[1], "failed")], { stopped: "3 consecutive failures" })));
  lines.push(reportLine(seriesReport(series(four), [], { stopped: cooldownStopReason(makeCooldown("x", "browser", { now: 1_800_000_000 }).cooldown) })));
  lines.push(reportLine(seriesReport(series(four), [row(four[0], "done"), lockedResult(four[3])])));
  // 3.0.1: free episodes DramaFetch only guessed were locked (one, several), beside a failure
  const notAsked = [1, 2].map((number) =>
    makeEpisode({ number, itemId: `78${number}`, title: `Capitulo ${number}`, seriesId: SERIES_ID, seriesName: SERIES_NAME, access: "locked", lockHints: [NO_PLAY_ADDRESS], guessedLock: true }),
  );
  lines.push(reportLine(seriesReport(series([notAsked[0], four[1]]), [lockedResult(/** @type {import("../src/lib/catalog.js").Episode} */ (notAsked[0])), row(four[1], "done")])));
  lines.push(reportLine(seriesReport(series([...notAsked, four[2]]), [...notAsked.map(lockedResult), row(four[2], "failed", "boom")])));
  lines.push(reportLine(seriesReport(null, [], { seriesId: SERIES_ID, stopped: "login required" })));
  lines.push(reportLine(seriesReport(null, [], { seriesId: SERIES_ID, stopped: "rate limited (HTTP 429)" })));
  lines.push(reportLine(seriesReport(null, [], { seriesId: SERIES_ID, stopped: "the episode list could not be fetched" })));
  lines.push(reportLine(seriesReport(series([]), [])));
  // 3.0.1 (D2): an uncertain list — TikTok counts more than the drama certainly has — with one other
  // item and with several, alone and after an early end
  const counted = { ...series(four.slice(0, 3), 4), itemsReceived: 4 };
  lines.push(reportLine(seriesReport(counted, four.slice(0, 3).map((ep) => row(ep, "done")))));
  const several = { ...series(four.slice(0, 2), 4), itemsReceived: 4, earlyEnd: "in-page pagination fetch returned no episode list; scrolled the page instead" };
  lines.push(reportLine(seriesReport(several, four.slice(0, 2).map((ep) => row(ep, "done")))));
  // the complete skip, with and without locked episodes (RECHECK_HINT), at every age
  for (const [locked, age] of /** @type {const} */ ([[true, 30], [true, 600], [false, 7200], [true, 90_000]])) {
    const state = newState(SERIES_ID, SERIES_NAME);
    const exists = () => true;
    for (const number of [1, 2]) {
      record(state, { episode: { number, itemId: `id-${number}` }, status: "done", path: `/d/${FILE_01}`, message: "saved" }, { exists, now: 1 });
    }
    if (locked) record(state, { episode: { number: 3, itemId: "id-3" }, status: "skipped-locked", message: "looks locked" }, { exists, now: 1 });
    markComplete(state, 1_761_200_000, 2);
    const skipped = completeSkip(state, { seriesId: SERIES_ID, nowS: 1_761_200_000 + Math.min(age, 80_000), exists });
    assert.ok(skipped !== null);
    lines.push(reportLine(skipped.report));
    const single = { ...skipped.report, onDisk: 1 };
    lines.push(reportLine(single));
  }
  return lines;
}

/** @returns {string[]} the stops, the stopped rows and the not-started series, made by the engine's functions */
function stopTexts() {
  /** @type {string[]} */
  const texts = [];
  const options = pacingOptions();
  for (const [status, message] of /** @type {const} */ ([
    ["failed-rate-limited", messages.MEDIA_RATE_LIMIT_MESSAGE],
    ["failed-blocked", CHALLENGE_MESSAGE],
    ["failed-login-required", LOGIN_REDIRECT_MESSAGE],
    ["failed-rate-limited", ""],
  ])) {
    const outcome = afterResult(options, new PacingState(), () => 0, { episode: { number: 2 }, status, message });
    assert.ok(outcome.stop !== null);
    texts.push(outcome.stop.reason, outcome.stop.summary);
    const state = newState(SERIES_ID);
    texts.push(stoppedResult(episode(3), status, outcome.stop.reason, { state, exists: () => false }).message);
  }
  const pacing = new PacingState({ consecutiveFailures: 2 });
  for (const message of [
    `${messages.INCOMPLETE_PREFIX}truncated body (78643 of 131072 bytes) from ${MEDIA_HOST}`,
    messages.DRM_MESSAGE,
    "",
  ]) {
    pacing.consecutiveFailures = 2;
    const outcome = afterResult(options, pacing, () => 0, { episode: { number: 4 }, status: "failed", message });
    assert.ok(outcome.stop !== null);
    texts.push(outcome.stop.reason, outcome.stop.summary, `stopped: ${outcome.stop.reason}`);
  }
  const cooldown = makeCooldown(messages.MEDIA_RATE_LIMIT_MESSAGE, "browser", { now: 1_800_000_000 }).cooldown;
  texts.push(`stopped: ${cooldownStopReason(cooldown)}`, cooldownStopReason(cooldown));
  for (const stopped of ["episode 1 failed-rate-limited", "login required", "captcha", "rate limited (HTTP 429)", cooldownStopReason(cooldown)]) {
    const report = { ...seriesReport(null, [], { seriesId: SERIES_ID, stopped }), name: SERIES_NAME };
    texts.push(notStartedMessage({ ref: { seriesId: SERIES_ID }, series: null, report, error: null }));
    texts.push(notStartedMessage({ ref: { seriesId: SERIES_ID }, series: null, report: { ...report, name: null }, error: null }));
  }
  const odd = { ...seriesReport(null, [], { seriesId: SERIES_ID, stopped: "rate limited (HTTP 429)" }), name: "Zafiro (2024)" };
  texts.push(notStartedMessage({ ref: { seriesId: SERIES_ID }, series: null, report: odd, error: null }));
  texts.push(`not started: batch stopped in Serie ${SERIES_ID} (${new StopRequested().message})`); // app.js, a job the user stopped
  texts.push(new StopRequested().message);
  return texts;
}

/** @returns {string[]} the batch table's status column (report.batchStatus) */
function batchStatuses() {
  const report = seriesReport(null, [], { seriesId: SERIES_ID });
  const run = { ref: { seriesId: SERIES_ID }, series: null, report, error: /** @type {string | null} */ (null) };
  return [
    batchStatus({ ...run, report: { ...report, complete: true } }),
    batchStatus(run),
    batchStatus({ ...run, report: { ...report, skippedComplete: true } }),
    batchStatus({ ...run, errorKind: "not-started" }),
    batchStatus({ ...run, error: LOGIN_REDIRECT_MESSAGE }),
    batchStatus({ ...run, error: "no episodes listed" }),
    batchStatus({ ...run, error: cooldownMessage(makeCooldown(CHALLENGE_MESSAGE, "discovery").cooldown) }),
  ];
}

/** @returns {string[]} the pacing in force and every pause announcement */
function pacingTexts() {
  return [
    describePacing(pacingOptions()),
    describePacing(pacingOptions({ pace: "human", delayMinS: 6.5 })),
    describePacing(pacingOptions({ restEvery: 0, maxConsecutiveFailures: 1 })),
    describePacing(pacingOptions({ maxConsecutiveFailures: 0, delayMinS: 9, delayMaxS: 9 })),
    describeBatchPacing(pacingOptions()),
    describeBatchPacing(pacingOptions({ longRestEvery: 0 })),
    pauseMessage(PACE, 7.4),
    pauseMessage(PACE, 0.25),
    pauseMessage(REST, 95.2, { downloads: 10 }),
    pauseMessage(REST, 61, { downloads: 1 }),
    pauseMessage(SERIES_REST, 95),
    pauseMessage(JOB_REST, 0.3),
    pauseMessage(LONG_REST, 1320, { runAttempts: 100 }),
    pauseMessage(LONG_REST, 900, { runAttempts: 1 }),
  ];
}

/** @returns {string[]} the settings' and the text box's refusals */
function refusals() {
  const base = pacingOptions();
  const problems = [
    pacingProblem({ ...base, delayMinS: Number.NaN }),
    pacingProblem({ ...base, restEvery: 2.5 }),
    pacingProblem({ ...base, delayMinS: -1 }),
    pacingProblem({ ...base, delayMinS: 12, delayMaxS: 10 }),
    pacingProblem({ ...base, restMaxS: 90_000 }),
    pacingProblem({ ...base, restEvery: -1 }),
    pacingProblem({ ...base, pace: "zigzag" }),
    pacingProblem({ ...base, delayMinS: 2 }),
    pacingProblem({ ...base, restMinS: 30 }),
    pacingProblem({ ...base, restEvery: 50 }),
    nameFormatProblem("{series} {numero}"),
    nameFormatProblem("{series} - {number"),
    nameFormatProblem("{series}"),
    settingsProblem({ ...DEFAULT_SETTINGS, quality: /** @type {never} */ ("x") }, false),
    settingsProblem({ ...DEFAULT_SETTINGS, thumbnail: /** @type {never} */ ("x") }, false),
    settingsProblem({ ...DEFAULT_SETTINGS, pace: /** @type {never} */ ("x") }, false),
    settingsProblem({ ...DEFAULT_SETTINGS, nameFormat: /** @type {never} */ (7) }, false),
    settingsProblem({ ...DEFAULT_SETTINGS, delayMinS: 1 }, false),
  ];
  /** @type {string[]} */
  const texts = problems.map((problem) => {
    assert.ok(problem !== null);
    return problem;
  });
  for (const junk of ["", "zzz", "https://vm.tiktok.com/ZMabc/"]) {
    try {
      parseInput(junk);
      assert.fail(`${junk} parsed`);
    } catch (error) {
      texts.push(/** @type {Error} */ (error).message);
    }
  }
  const box = parseSeriesList(`${SERIES_ID}\nzzz\nhttps://www.tiktok.com/@someone/video/7699393770256782355\n${SERIES_ID}\nhttps://vt.tiktok.com/x`);
  texts.push(...box.errors.map((error) => error.message), ...box.notes);
  return texts;
}

/** @returns {string[]} the list's warnings (catalog.catalogWarnings and the discovery's) */
function warnings() {
  const listed = [episode(2), episode(3), episode(3), episode(7), episode(8, { access: "locked" })];
  const clip = { ...episode(2), itemId: "7699400000000000692" };
  return [
    ...catalogWarnings(listed, 9),
    ...catalogWarnings([episode(1), episode(2, { access: "locked" }), episode(3, { access: "locked" })], null),
    // 3.0.1: every item left out for another one's number (each reason), every item that is no
    // episode (each reason, one and several), TikTok's count against the items received
    ...catalogWarnings([episode(1), episode(2)], 4, {
      duplicates: LEFT_OUT_REASONS.map((why) => ({ number: 2, kept: episode(2), leftOut: clip, why })),
      skipped: [
        { reason: SKIP_OTHER_DRAMA, itemId: "7600000000000000077" },
        { reason: SKIP_NO_ID, itemId: null },
        { reason: SKIP_NO_NUMBER, itemId: "7699400000000000690" },
        { reason: SKIP_NO_NUMBER, itemId: "7699400000000000691" },
      ],
      itemsReceived: 3,
    }),
    // 3.0.1 (D2): an uncertain list, with one other item and with several
    ...catalogWarnings([episode(1), episode(2)], 3, { itemsReceived: 3 }),
    ...catalogWarnings([episode(1)], 1, { itemsReceived: 3 }),
    NO_CURSOR_WARNING,
    NO_LIST_WARNING,
    NOTHING_NEW_WARNING,
    FIRST_PAGE_WARNING,
  ];
}

/** @returns {string[]} the cooldown's texts for every refusal the engine records */
function cooldownTexts() {
  /** @type {string[]} */
  const texts = [];
  for (const reason of [
    messages.MEDIA_RATE_LIMIT_MESSAGE,
    messages.LIST_RATE_LIMIT_MESSAGE,
    CHALLENGE_MESSAGE,
    FAVORITES_RATE_LIMIT_MESSAGE,
    FAVORITES_CHALLENGE_MESSAGE,
    "",
    "failed-blocked",
  ]) {
    const { cooldown } = makeCooldown(reason, "browser", { now: 1_800_000_000 });
    texts.push(cooldownMessage(cooldown, { now: 1_800_000_000 + 125 }), cooldownSummary(cooldown, { now: 1_800_000_000 }));
  }
  texts.push(EXTENSION_LIFT_TEXT);
  return texts;
}

/** Every exported text of lib/messages.js (the URL, the default name format and a regex class aside). */
function messageConstants() {
  // the mark names a file, never a text shown; 5.1.0's site key parts and TikTok's name in the
  // site texts are identifiers, never a text of their own
  const notTexts = new Set([
    "TIKTOK_BASE_URL",
    "DEFAULT_NAME_FORMAT",
    "PY_SPACE",
    "SHORT_MARK",
    "TIKTOK_SITE",
    "TIKTOK_NAME",
    "SITE_KEY_SEPARATOR",
    "FOLDER_TAG_SEPARATOR",
  ]);
  return Object.entries(messages)
    .filter(([name, value]) => typeof value === "string" && !notTexts.has(name))
    .map(([, value]) => /** @type {string} */ (value));
}

// ------------------------------------------------------- the downloader's and discovery's texts

const TINY = readFileSync(new URL("../../tests/fixtures/tiny.mp4", import.meta.url));

/** tiny.mp4 padded with a top-level `free` box to 128 KiB (>= 64 KiB, 3 s, audio). */
function video() {
  const size = 128 * 1024;
  const out = new Uint8Array(size);
  out.set(TINY, 0);
  new DataView(out.buffer).setUint32(TINY.length, size - TINY.length);
  out.set([0x66, 0x72, 0x65, 0x65], TINY.length + 4);
  return out;
}
/** A JPEG-looking cover of 600 bytes. */
const COVER = (() => {
  const out = new Uint8Array(600);
  out.set([0xff, 0xd8, 0xff, 0xe0]);
  out.set([0xff, 0xd9], 598);
  return out;
})();
/** A WEBP-looking cover (RIFF … WEBP). */
const WEBP = (() => {
  const out = new Uint8Array(600);
  out.set([0x52, 0x49, 0x46, 0x46, 0, 0, 0, 0, 0x57, 0x45, 0x42, 0x50]);
  return out;
})();
const opaqueRedirect = () =>
  /** @type {Response} */ (/** @type {unknown} */ ({ type: "opaqueredirect", status: 0, headers: new Headers(), body: null }));

/**
 * @param {Record<string, () => Response>} routes by URL prefix; anything else throws like a network error
 * @returns {typeof fetch}
 */
function fakeFetch(routes) {
  return /** @type {typeof fetch} */ (
    async (input) => {
      const url = String(input);
      const route = Object.entries(routes).find(([prefix]) => url.startsWith(prefix));
      if (route === undefined) throw new TypeError("net::ERR_42");
      return route[1]();
    }
  );
}

/**
 * A real Downloader over fakes.
 * @param {{routes: Record<string, () => Response>, thumbnail?: string, save?: () => never, rediscover?: () => Promise<import("../src/lib/catalog.js").Series>, completedAt?: () => chrome.downloads.DownloadItem | null}} options
 */
function downloader(options) {
  return new Downloader({
    quality: "compatible",
    thumbnail: options.thumbnail ?? "embed",
    nameFormat: NAME_FORMAT,
    includeLocked: false,
    hostPatterns: ["https://*.tiktok.com/*", "https://*.tiktokcdn.com/*"],
    view: /** @type {never} */ ({ completedAt: options.completedAt ?? (() => null), remember() {} }),
    rediscover: options.rediscover ?? (async () => series([])),
    fetch: fakeFetch(options.routes),
    save:
      options.save ??
      (async (_bytes, _mime, filename) =>
        /** @type {never} */ ({ id: 1, filename: `/home/me/Downloads/${filename}`, state: "complete", exists: true })),
  });
}

const CONTEXT = { seriesName: SERIES_NAME, folder: `${SERIES_NAME} [${SERIES_ID}]` };
const MEDIA = `https://${MEDIA_HOST}/`;
const COVERS = `https://${COVER_HOST}/`;
const mp4 = () => new Response(video(), { headers: { "content-type": "video/mp4" } });

/** @returns {Promise<string[]>} the downloader's results' messages, made by the real Downloader */
async function downloaderTexts() {
  /** @type {string[]} */
  const texts = [];
  /** @param {Downloader} subject @param {import("../src/lib/catalog.js").Episode} ep */
  const run = async (subject, ep) => texts.push((await subject.download(ep, CONTEXT)).message);
  const jpeg = () => new Response(COVER, { headers: { "content-type": "image/jpeg" } });
  await run(downloader({ routes: { [MEDIA]: mp4, [COVERS]: jpeg } }), episode(1));
  await run(downloader({ routes: { [MEDIA]: mp4, [COVERS]: jpeg }, thumbnail: "both" }), episode(1));
  await run(downloader({ routes: { [MEDIA]: mp4, [COVERS]: jpeg }, thumbnail: "file" }), episode(1));
  await run(downloader({ routes: { [MEDIA]: mp4, [COVERS]: () => new Response(WEBP, { headers: { "content-type": "image/webp" } }) } }), episode(1));
  await run(downloader({ routes: { [MEDIA]: mp4, [COVERS]: () => new Response("x", { status: 404 }) } }), episode(1));
  await run(downloader({ routes: { [MEDIA]: mp4, [COVERS]: opaqueRedirect } }), episode(1));
  await run(downloader({ routes: { [MEDIA]: mp4, [COVERS]: () => new Response("<html>".repeat(100), { headers: { "content-type": "text/html" } }) } }), episode(1));
  await run(downloader({ routes: { [MEDIA]: mp4, [COVERS]: () => new Response("tiny", { headers: { "content-type": "text/html" } }) } }), episode(1));
  await run(downloader({ routes: { [MEDIA]: mp4 } }), episode(1)); // the cover: no response
  await run(
    downloader({
      routes: { [MEDIA]: mp4, [COVERS]: jpeg },
      save: () => {
        throw new SaveError("the download disappeared");
      },
    }),
    episode(1),
  );
  const urls = [1, 2, 3, 4, 5].map((n) => `https://v${n}.tiktok.com/v.mp4`);
  await run(downloader({ routes: { "https://v": () => new Response("no", { status: 403 }) } }), episode(2, { urls }));
  await run(downloader({ routes: { "https://v": opaqueRedirect } }), episode(2, { urls }));
  await run(downloader({ routes: { "https://v": () => new Response("x", { status: 500 }) } }), episode(2, { urls }));
  await run(downloader({ routes: { "https://v": () => new Response("{}", { status: 429 }) } }), episode(2, { urls }));
  await run(downloader({ routes: { "https://v": () => new Response("<html>", { headers: { "content-type": "text/html" } }) } }), episode(2, { urls }));
  await run(downloader({ routes: { "https://v": () => new Response(new Uint8Array(70_000)) } }), episode(2, { urls }));
  await run(downloader({ routes: {} }), episode(2, { urls })); // no response at all
  await run(downloader({ routes: {} }), episode(2, { urls: ["https://evil.example.com/v.mp4"] }));
  await run(downloader({ routes: {} }), episode(2, { urls: [] }));
  const cut = () =>
    new Response(
      new ReadableStream({
        start(controller) {
          controller.enqueue(video().subarray(0, 1000));
          controller.error(new TypeError("network"));
        },
      }),
      { headers: { "content-type": "video/mp4", "content-length": String(128 * 1024) } },
    );
  await run(downloader({ routes: { "https://v": cut } }), episode(2, { urls }));
  const short = () => new Response(video().subarray(0, 100_000), { headers: { "content-type": "video/mp4", "content-length": String(128 * 1024) } });
  await run(downloader({ routes: { "https://v": short } }), episode(2, { urls }));
  await run(downloader({ routes: { [MEDIA]: mp4 } }), episode(2, { durationS: 92 }));
  const listedSize = { ...episode(2, { durationS: 92 }), raw: { id: "item2", video: { playAddr: [`https://${MEDIA_HOST}/v/2.mp4`], size: 128 * 1024 } } };
  await run(downloader({ routes: { [MEDIA]: mp4 } }), listedSize);
  const encrypted = video();
  const text = new TextDecoder("latin1").decode(encrypted);
  encrypted.set([0x65, 0x6e, 0x63, 0x76], text.indexOf("avc1", text.indexOf("stsd")));
  await run(downloader({ routes: { [MEDIA]: () => new Response(encrypted.slice(), { headers: { "content-type": "video/mp4" } }) } }), episode(2));
  // a fresh list: locked there (a lapsed entitlement, a DRM flag), or the re-discovery failing
  const lockedFresh = { ...episode(2), raw: { id: "item2", vipOnly: true, coinCost: 30, video: { playAddr: [] } } };
  const drmFresh = { ...episode(2), raw: { id: "item2", isDrm: true, video: { playAddr: [] } } };
  for (const fresh of [lockedFresh, drmFresh]) {
    await run(
      downloader({ routes: { "https://v": () => new Response("no", { status: 403 }) }, rediscover: async () => series([fresh]) }),
      episode(2, { urls: [urls[0] ?? ""] }),
    );
  }
  await run(
    downloader({
      routes: { "https://v": () => new Response("no", { status: 403 }) },
      rediscover: async () => {
        throw new DiscoveryError("the TikTok tab DramaFetch opened was closed before the episode list arrived");
      },
    }),
    episode(2, { urls: [urls[0] ?? ""] }),
  );
  await run(
    downloader({ routes: {}, completedAt: () => /** @type {never} */ ({ id: 9, filename: `/home/me/Downloads/DramaFetch/${FILE_01}`, state: "complete", exists: true }) }),
    episode(1),
  );
  texts.push(lockedResult(episode(5, { access: "locked" })).message);
  texts.push(lockedResult(episode(5, { access: "locked", hints: [] })).message);
  texts.push(lockedResult({ ...episode(5, { access: "locked" }), drm: true }).message);
  texts.push(lockedResult({ ...episode(5, { access: "locked", hints: [] }), drm: true }).message);
  texts.push(manifestSkip(episode(1), `C:\\Users\\me\\Downloads\\DramaFetch\\${FILE_01}`).message, drmMemorySkip(episode(1)).message);
  return texts;
}

/**
 * @returns {Promise<string[]>} why a redirect is not followed (`redirects.fetchFollowing`), as the
 *   message of a video that found none (`no playable stream … (<why>)`) and as a cover's note
 */
async function redirectTexts() {
  const initiator = "chrome-extension://abc";
  /** @param {(url: string) => string} next where each URL redirects to */
  const refusal = async (next) => {
    const tracker = new RedirectTracker({ initiator, waitMs: 0 });
    const fetchFn = /** @type {typeof fetch} */ (
      async (input) => {
        tracker.record({ url: String(input), redirectUrl: next(String(input)), initiator });
        return opaqueRedirect();
      }
    );
    try {
      await fetchFollowing(`https://${MEDIA_HOST}/v/0.mp4`, { fetch: fetchFn, init: { redirect: "manual" }, redirects: tracker, allowed: () => true });
    } catch (error) {
      return /** @type {Error} */ (error).message;
    }
    return assert.fail("followed");
  };
  const reasons = [
    await refusal((url) => url), // a loop
    await refusal((url) => `${url}x`), // one hop after another, more than five
    await refusal(() => `http://${COVER_HOST}/c.jpeg`), // down from https
  ];
  return [...reasons, ...reasons.map((reason) => `${messages.UNAVAILABLE_MESSAGE} (${reason})`)];
}

/** @returns {Promise<string[]>} the discovery's failures, made by the real discoverSeries / resolve */
async function discoveryTexts() {
  const ref = { kind: /** @type {const} */ ("series"), seriesId: SERIES_ID, episodeHint: null, sourceUrl: SERIES_ID };
  let clock = 0;
  /**
   * @param {{observe?: boolean, answers?: unknown[], tabUrl?: () => Promise<string>}} script
   * @returns {import("../src/app/discovery.js").DiscoveryBrowser}
   */
  const browser = (script) => ({
    openTab: async () => 7,
    navigate: async () => undefined,
    tabUrl: script.tabUrl ?? (async () => `https://www.tiktok.com/shortdrama/episode/${SERIES_ID}/1?lang=x`),
    activate: async () => undefined,
    closeTab: async () => undefined,
    observe: (_tab, _urls, handlers) => {
      if (script.observe) {
        queueMicrotask(() => handlers.completed({ url: `https://www.tiktok.com/api/drama/episode/item_list/?dramaID=${SERIES_ID}&cursor=0&count=10`, status: 200 }));
      }
      return () => undefined;
    },
    fetchInTab: async () => (script.answers ?? []).shift(),
    scrollTab: async () => null,
    pageText: async () => "",
  });
  const options = { sleep: async () => void (clock += 1), clock: () => clock, rng: { uniform: (/** @type {number} */ low) => low }, timeoutS: 3, detailGraceS: 0 };
  /** @type {string[]} */
  const texts = [];
  /** @param {Promise<unknown>} promise */
  const failure = async (promise) => {
    try {
      await promise;
    } catch (error) {
      return /** @type {Error} */ (error).message;
    }
    assert.fail("no failure");
  };
  texts.push(await failure(discoverSeries(ref, { ...options, browser: browser({}) })));
  texts.push(
    await failure(
      discoverSeries(ref, {
        ...options,
        browser: browser({
          tabUrl: async () => {
            throw new Error("gone");
          },
        }),
      }),
    ),
  );
  texts.push(await failure(discoverSeries(ref, { ...options, browser: browser({ observe: true, answers: [{ itemList: [], hasMore: false }] }) })));
  const other = { itemList: [{ id: "i1", dramaInfo: { dramaID: "1", DramaVideoData: { EpisodeNumber: 1 } }, video: { playAddr: "https://v16.tiktok.com/x.mp4" } }], hasMore: false };
  texts.push(await failure(discoverSeries(ref, { ...options, browser: browser({ observe: true, answers: [other] }) })));
  const more = (/** @type {number} */ n) => ({
    itemList: [{ id: `i${n}`, dramaInfo: { dramaID: SERIES_ID, DramaVideoData: { EpisodeNumber: n } }, video: { playAddr: "https://v16.tiktok.com/x.mp4", duration: 3 } }],
    hasMore: true,
    cursor: n,
  });
  const capped = await discoverSeries(ref, { ...options, maxPages: 1, browser: browser({ observe: true, answers: [more(1)] }) });
  texts.push(...capped.warnings);
  const engine = /** @type {import("../src/app/engine.js").Engine} */ (
    /** @type {unknown} */ ({
      discover: async () => {
        throw new Error("ERR_42");
      },
      cooldownStore: { read: () => undefined, write: () => undefined },
      wallClock: () => 0,
    })
  );
  texts.push(await failure(resolve(engine, ref)));
  texts.push(LOGIN_REDIRECT_MESSAGE, CHALLENGE_MESSAGE, EMPTY_LIST_MESSAGE, FAVORITES_RATE_LIMIT_MESSAGE, FAVORITES_CHALLENGE_MESSAGE);
  return texts;
}

// ---------------------------------------------------------------------------- the tests

test("every report line reads in Spanish, numbers kept; the recheck advice names the checkbox", () => {
  const lines = reportLines();
  assert.ok(lines.length >= 20);
  for (const line of lines) assertSpanish(line);
  const skip = lines.find((line) => line.endsWith(messages.RECHECK_HINT));
  assert.ok(skip !== undefined);
  assert.ok(es(skip).endsWith(`marca “${ES_LABELS.recheck}”`), es(skip));
  assert.ok(en(skip).includes(`Tick “${EN_LABELS.recheck}” to look again`), en(skip));
  assert.equal(
    es("complete: 3 of 4 (1 downloaded, 2 already on disk) — 1 paid episode your account unlocked (3), 1 locked (4)"),
    "completa: 3 de 4 (1 descargado, 2 ya en disco) — 1 episodio de pago que tu cuenta desbloqueó (3), 1 bloqueado (4)",
  );
  assert.equal(
    es("incomplete: 26 of 30 — 2 locked (5, 6), 1 failed (12-14, …); episodes 17, 18 missing from TikTok's list; stopped: episode 9 failed-blocked"),
    "incompleta: 26 de 30 — 2 bloqueados (5, 6), 1 fallido (12-14, …); faltan los episodios 17, 18 en la lista de TikTok; " +
      "detenido: episodio 9 (bloqueado por TikTok)",
  );
});

test("the stops, the stopped rows, the not-started series and the batch table read in Spanish", () => {
  for (const text of [...stopTexts(), ...batchStatuses()]) assertSpanish(text);
  assert.equal(
    es(`not started: batch stopped in Zafiro (2024) (rate limited (HTTP 429))`),
    "no iniciada: el lote se detuvo en Zafiro (2024) (demasiadas solicitudes (HTTP 429))",
  );
});

test("a run stopped because its progress could not be stored says so in Spanish; Chrome's own reason stays as it is", () => {
  // what Chrome 153 answers on a full disk (the folder already cut to `...` by Chrome) and at the quota
  for (const chrome of [
    "IO error: .../000003.log: FILE_ERROR_NO_SPACE (ChromeMethodBFE: 3::WritableFileAppend::8)",
    "Resource::kQuotaBytes quota exceeded",
  ]) {
    const reason = storageRefusedReason(new Error(chrome));
    assert.equal(reason, `${STORAGE_REFUSED_PREFIX}${chrome}`);
    assert.equal(es(reason), `no se pudo guardar el progreso: ${chrome}`);
    assert.equal(es(`stopped: ${reason}`), `detenido: no se pudo guardar el progreso: ${chrome}`);
    assert.equal(
      es(`not started: batch stopped in Zafiro (2024) (${reason})`),
      `no iniciada: el lote se detuvo en Zafiro (2024) (no se pudo guardar el progreso: ${chrome})`,
    );
    assert.equal(
      es(batchStatus({ ref: { seriesId: SERIES_ID }, series: null, report: seriesReport(null, [], { seriesId: SERIES_ID, stopped: reason }), error: reason, errorKind: "storage" })),
      `falló: no se pudo guardar el progreso: ${chrome}`,
    );
    for (const text of [reason, `stopped: ${reason}`]) assert.equal(en(text), text); // English as the engine wrote it
  }
  assert.equal(storageRefusedReason(new Error("first line\nsecond line")), `${STORAGE_REFUSED_PREFIX}first line`); // one line
});

test("the pacing in force and every pause announcement read in Spanish", () => {
  for (const text of pacingTexts()) assertSpanish(text);
  assert.equal(es(pauseMessage(REST, 61, { downloads: 1 })), "descanso de 61 s tras 1 descarga");
  assert.equal(
    es(describePacing(pacingOptions())),
    "4–9 s entre episodios, descanso de 60–120 s cada 10; se detiene tras 3 fallos / 403 / 429",
  );
});

test("the settings' and the text box's refusals read in Spanish; a setting is named as the form names it", () => {
  for (const text of refusals()) assertSpanish(text);
  const below = /** @type {string} */ (pacingProblem({ ...pacingOptions(), delayMinS: 2 }));
  assert.equal(es(below), `“${ES_LABELS.fields.delay_min_s}” (2) debe ser al menos 4: las pausas solo pueden alargarse`);
  assert.equal(en(below), below); // English as the engine wrote it
  assert.equal(displayText(below, { lang: "es" }), "delay_min_s (2) debe ser al menos 4: las pausas solo pueden alargarse");
});

test("the list's warnings and the cooldown read in Spanish", () => {
  for (const text of [...warnings(), ...cooldownTexts()]) assertSpanish(text);
  const { cooldown } = makeCooldown(messages.MEDIA_RATE_LIMIT_MESSAGE, "browser", { now: 1_800_000_000 });
  const spanish = es(cooldownMessage(cooldown, { now: 1_800_000_000 }));
  assert.match(spanish, /^TikTok rechazó una solicitud a las \d{2}:\d{2} \(el servidor de video está limitando las solicitudes \(HTTP 429\): /);
  assert.match(spanish, /\(faltan 30 min\) antes de volver a contactar a TikTok — la extensión no tiene forma de levantarla antes de tiempo$/);
});

test("the list's 3.0.1 warnings read in Spanish: the item left out and why, the items DramaFetch could not read", () => {
  const left = "7699400000009999017";
  const kept = "769940000000001017";
  for (const [why, spanish] of [
    ["a highlight", "un fragmento destacado"],
    ["locked", "bloqueado"],
    ["shorter", "más corto"],
    ["listed later", "listado después"],
  ]) {
    assert.equal(
      es(`duplicate episode number 17: item ${left} left out (${why}), item ${kept} kept`),
      `número de episodio repetido (17): se dejó fuera el elemento ${left} (${spanish}) y se conservó el elemento ${kept}`,
    );
  }
  assert.equal(es("TikTok listed 1 item DramaFetch could not read (no episode number)"), "TikTok listó 1 elemento que DramaFetch no pudo leer (sin número de episodio)");
  assert.equal(es("TikTok listed 2 items DramaFetch could not read (another drama's id)"), "TikTok listó 2 elementos que DramaFetch no pudo leer (id de otro drama)");
  assert.equal(es("TikTok listed 3 items DramaFetch could not read (no id)"), "TikTok listó 3 elementos que DramaFetch no pudo leer (sin id)");
  // 4.0.2: an item TikTok listed without its number, numbered by its place in a hole between two
  // episodes
  assert.equal(
    es(placedText({ number: 53, itemId: "7700000000000000553", below: 52, above: 54 })),
    "el episodio 53 llegó sin su número: se ubicó por su posición en la lista de TikTok (entre los episodios 52 y 54)",
  );
  // 3.0.1 (D2): an uncertain list, its warning and its line group, one other item and several
  assert.equal(
    es(uncertainText(66, 65, 1)),
    "puede que la lista de TikTok esté incompleta: TikTok cuenta 66 episodios; se listaron 65 episodios y 1 elemento más " +
      "(un tráiler o un fragmento destacado), así que DramaFetch no puede saber si falta un episodio — vuelve a pegar el drama " +
      "más tarde para comprobarlo de nuevo",
  );
  assert.equal(
    es(uncertainText(1, 1, 2)),
    "puede que la lista de TikTok esté incompleta: TikTok cuenta 1 episodio; se listaron 1 episodio y 2 elementos más " +
      "(tráileres o fragmentos destacados), así que DramaFetch no puede saber si falta un episodio — vuelve a pegar el drama " +
      "más tarde para comprobarlo de nuevo",
  );
  assert.equal(
    es("incomplete: 65 of 65 — TikTok's list may be incomplete: TikTok counts 66 episodes, 65 listed and 1 other item (a trailer or a highlight)"),
    "incompleta: 65 de 65 — puede que la lista de TikTok esté incompleta: TikTok cuenta 66 episodios, 65 listados y 1 elemento más (un tráiler o un fragmento destacado)",
  );
  // a reason or a why no rule knows: the whole text as it is, never half translated
  for (const odd of [
    "TikTok listed 1 item DramaFetch could not read (an odd reason)",
    `duplicate episode number 17: item ${left} left out (an odd reason), item ${kept} kept`,
    // 4.0.1: 3.0.1's reason of a highlight alone with its number is no reason any more — such an
    // item is that number's episode
    "TikTok listed 1 item DramaFetch could not read (a highlight, a clip of an episode)",
  ]) {
    assert.equal(es(odd), odd);
    assert.equal(en(odd), odd);
  }
});

test("a count of one reads in the singular: one episode announced or listed, one minute left", () => {
  const ep = (/** @type {number} */ number) => episode(number);
  assert.deepEqual(catalogWarnings([ep(1)], 30).map(es), ["TikTok anuncia 30 episodios, 1 listado"]);
  assert.deepEqual(catalogWarnings([ep(1), ep(2)], 1).map(es), ["TikTok anuncia 1 episodio, 2 listados"]);
  assert.deepEqual(catalogWarnings([ep(1), ep(2)], 30).map(es), ["TikTok anuncia 30 episodios, 2 listados"]);
  assert.equal(
    es("incomplete: 2 of 2 — TikTok announces 1 episodes, 2 listed"),
    "incompleta: 2 de 2 — TikTok anuncia 1 episodio, 2 listados",
  );
  const now = 1_800_000_000;
  const { cooldown } = makeCooldown(CHALLENGE_MESSAGE, "discovery", { now });
  const last = es(cooldownMessage(cooldown, { now: now + 29 * 60 + 50 }));
  assert.match(last, / \(falta 1 min\) antes de volver a contactar a TikTok — /);
  assert.match(es(cooldownMessage(cooldown, { now: now + 28 * 60 })), / \(faltan 2 min\) /);
  assert.match(es(cooldownSummary(cooldown, { now: now + 29 * 60 + 50 })), /^hasta las \d{2}:\d{2} \(falta 1 min\): /);
  assert.match(es(`not started: batch stopped in Zafiro (${cooldownMessage(cooldown, { now: now + 1790 })})`), /\(falta 1 min\)/);
});

test("every exported message constant reads in Spanish; the remembered DRM verdict names the checkbox", () => {
  const constants = messageConstants();
  assert.ok(constants.length >= 20);
  for (const text of constants) assertSpanish(text);
  assert.ok(es(messages.DRM_REMEMBERED_MESSAGE).endsWith(`marca “${ES_LABELS.includeLocked}”`));
  assert.equal(
    en(messages.DRM_REMEMBERED_MESSAGE),
    `protected by DRM (found by an earlier run): DramaFetch does not decrypt it; tick “${EN_LABELS.includeLocked}” to try again`,
  );
  assert.equal(es(messages.DRM_MESSAGE), "protegido con DRM (pistas cifradas): DramaFetch no lo descifra");
});

test("the downloader's results read in Spanish: file and host names, sizes and lock hints kept", async () => {
  const texts = [...(await downloaderTexts()), ...(await redirectTexts())];
  assert.ok(texts.length >= 36);
  for (const text of texts) assertSpanish(text);
  const saved = texts[0] ?? "";
  assert.equal(saved, `saved ${FILE_01} (0.1 MiB) + cover embedded`);
  assert.equal(es(saved), `guardado ${FILE_01} (0.1 MiB) + portada incrustada`);
  assert.equal(es(lockedResult(episode(5, { access: "locked" })).message), `parece bloqueado: ${HINTS.join("; ")}; sin dirección de reproducción`);
});

test("the short header's hint and the short-served message read in Spanish; the flag advice names the checkbox", async () => {
  const hint = `${SHORT_HEADER_HINT_PREFIX}69 s of 106 s`;
  assert.equal(es(hint), "reproduce 69 s de 106 s");
  assert.equal(es("plays 69.5 s of 106 s"), "reproduce 69.5 s de 106 s");
  assert.equal(en(hint), hint);
  assertSpanish(hint);
  const locked = lockedResult(episode(5, { access: "locked", hints: ["isLimitedFree=True", hint] })).message;
  assert.equal(locked, "looks locked: isLimitedFree=True; plays 69 s of 106 s");
  assert.equal(es(locked), "parece bloqueado: isLimitedFree=True; reproduce 69 s de 106 s");
  assert.equal(es(`${messages.UNAVAILABLE_MESSAGE} (locked in a fresh episode list: ${hint})`), `${es(messages.UNAVAILABLE_MESSAGE)} (bloqueado en una lista de episodios nueva: reproduce 69 s de 106 s)`);
  // the short-served message, as the downloader writes it: the numbers kept, the tail the checkbox
  const served = messages.shortServedMessage(9676471, "70", "106");
  const advice = `para revisarla de nuevo, marca “${ES_LABELS.recheck}”`;
  assert.equal(
    es(served),
    "TikTok sirve este episodio recortado: llegó el archivo entero (9676471 bytes, como anuncia la lista) pero reproduce 70 s de 106 s — " +
      `si la app de TikTok lo reproduce entero, míralo allí y luego ${advice}; si la app también se corta en el mismo punto, ` +
      "el episodio está dañado en TikTok y ningún reintento lo cambia",
  );
  assert.equal(
    en(served),
    "TikTok serves this episode short: the whole file came (9676471 bytes, as listed) but it plays 70 s of 106 s — if the TikTok app " +
      `plays it whole, watch it there, then tick “${EN_LABELS.recheck}” to look again; if the app breaks at the same point, the ` +
      "episode is defective on TikTok's side and no retry changes it",
  );
  assertSpanish(served);
  // the complete skip's advice is unchanged: the same words, capitalised after its question
  assert.equal(es(messages.RECHECK_HINT), `¿desbloqueaste más en la app de TikTok desde entonces? Para revisarla de nuevo, marca “${ES_LABELS.recheck}”`);
  assert.equal(es(messages.RECHECK_HINT_TAIL), advice);
  assert.equal(en(messages.RECHECK_HINT_TAIL), `tick “${EN_LABELS.recheck}” to look again`);
  // the Python engines' tail, should their message ever be shown: translated like the INCOMPLETE rule's reason
  assert.equal(es(`${served} (kept as Zafiro Rojo - Capitulo 05 (short).mp4)`), `${es(served)} (conservado como Zafiro Rojo - Capitulo 05 (short).mp4)`);
  // inside a stop reason
  assert.equal(es(`3 consecutive failures (last: ${served})`), `3 fallos seguidos (el último: ${es(served)})`);
  assert.equal(es(`episode 5 failed-unavailable: ${served}`), `episodio 5 (no disponible): ${es(served)}`);
  // the downloader really writes it: the whole file by the list's size, a 3 s header where 92 s are listed
  const texts = await downloaderTexts();
  const written = texts.find((text) => text.startsWith(messages.SHORT_SERVED_PREFIX));
  assert.equal(written, messages.shortServedMessage(128 * 1024, "3", "92"));
  assert.equal(
    es(/** @type {string} */ (written)),
    `TikTok sirve este episodio recortado: llegó el archivo entero (${128 * 1024} bytes, como anuncia la lista) pero reproduce 3 s de 92 s — ` +
      `si la app de TikTok lo reproduce entero, míralo allí y luego ${advice}; si la app también se corta en el mismo punto, ` +
      "el episodio está dañado en TikTok y ningún reintento lo cambia",
  );
});

test("the discovery's failures read in Spanish; the login advice stays the extension's own", async () => {
  const texts = await discoveryTexts();
  for (const text of texts) assertSpanish(text);
  for (const text of [LOGIN_REDIRECT_MESSAGE, EMPTY_LIST_MESSAGE, CHALLENGE_MESSAGE]) {
    assert.match(es(text), /pestaña normal de este Chrome/);
    assert.doesNotMatch(en(text), /cookies|--/);
  }
});

test("English stays English, but never names a command-line flag", () => {
  const corpus = [...reportLines(), ...stopTexts(), ...pacingTexts(), ...refusals(), ...warnings(), ...cooldownTexts(), ...messageConstants()];
  for (const text of corpus) {
    const english = en(text);
    for (const flag of ["--recheck", "--include-locked", "cookies.txt"]) assert.ok(!english.includes(flag), english);
    if (!text.includes(messages.RECHECK_HINT_TAIL) && !text.includes(messages.DRM_REMEMBERED_MESSAGE)) assert.equal(english, text);
    assert.equal(displayText(text), english.split(EN_LABELS.recheck).join(DEFAULT_LABELS.en.recheck)); // the default language
  }
});

test("status codes get a short label per language, a stopped row its own", () => {
  for (const status of messages.STATUSES) {
    const english = statusLabel(status, { lang: "en" });
    const spanish = statusLabel(status, { lang: "es" });
    assert.ok(english && spanish && english !== spanish, status);
    assert.ok(!ENGLISH_WORDS.some((word) => spanish.toLowerCase().includes(word)), spanish);
    assert.equal(es(status), spanish); // a bare status inside a text reads the same
  }
  assert.equal(statusLabel("failed-rate-limited", { lang: "es", message: "stopped: episode 1 failed-rate-limited" }), "detenido");
  assert.equal(statusLabel("failed", { lang: "en", message: "stopped: 3 consecutive failures" }), "stopped");
  assert.equal(statusLabel("done", { lang: "es", message: "stopped: odd" }), "descargado");
  assert.equal(statusLabel("whatever", { lang: "es" }), "whatever");
  assert.deepEqual(Object.keys(STATUS_LABELS.es).sort(), Object.keys(STATUS_LABELS.en).sort());
});

test("data and unknown texts pass through unchanged, in both languages", () => {
  for (const unknown of [
    "",
    "something new the engine may say one day",
    "completa: 4 de 5",
    "complete: four of five",
    "incomplete: 1 of 2 — something unexpected",
    "stopped",
    "saved",
    "saved nothing (big MiB)",
    "episode 1 is fine",
    "TikTok refused a request at noon",
    "not started: batch stopped in",
    "😀 ñandú — «comillas»",
  ]) {
    if (unknown === "stopped") continue; // a known text (a job's fallback stop reason)
    assert.equal(en(unknown), unknown);
    assert.equal(es(unknown), unknown, unknown);
  }
  // a known template keeps an unknown part as it is, translating only what it knows
  assert.equal(es("stopped: something new"), "detenido: something new");
  assert.equal(es(`saved ${FILE_01} (1.0 MiB); cover: odd`), `guardado ${FILE_01} (1.0 MiB); portada: odd`);
  assert.equal(es("looks locked: isLocked=True"), "parece bloqueado: isLocked=True");
});

test("the UI language: Spanish for es and its regions, English otherwise; the default labels are the locales'", () => {
  for (const language of ["es", "es-419", "es-PA", "es_MX", "ES"]) assert.equal(displayLanguageOf(language), "es", language);
  for (const language of ["en", "en-US", "", "est", "pt-BR", null, 7]) assert.equal(displayLanguageOf(language), "en", String(language));
  assert.equal(DEFAULT_LABELS.en.recheck, EN["recheckLabel"]?.message);
  assert.equal(DEFAULT_LABELS.en.includeLocked, EN["includeLockedLabel"]?.message);
  assert.equal(DEFAULT_LABELS.es.recheck, ES["recheckLabel"]?.message);
  assert.equal(DEFAULT_LABELS.es.includeLocked, ES["includeLockedLabel"]?.message);
});

test("random input never throws and always gives a string", () => {
  const rng = seededRng(20261101);
  const corpus = [...reportLines(), ...stopTexts(), ...pacingTexts(), ...refusals(), ...warnings(), ...cooldownTexts(), ...messageConstants()];
  const pieces = [
    ...corpus,
    "complete: ",
    "incomplete: ",
    " of ",
    " — ",
    "; ",
    ", ",
    "(",
    ")",
    "stopped: ",
    "not started: batch stopped in ",
    "saved ",
    " MiB)",
    " (",
    "episode ",
    "failed-blocked",
    "\ud800",
    "\u0000",
    "\n",
    "ñ",
    "…",
    "{",
    "}",
    "'",
    "$&",
    "\\",
  ];
  const pick = () => /** @type {string} */ (pieces[Math.floor(rng.uniform(0, pieces.length))]);
  for (let round = 0; round < 3000; round += 1) {
    let text = "";
    const parts = Math.floor(rng.uniform(1, 8));
    for (let index = 0; index < parts; index += 1) {
      text += rng.uniform(0, 1) < 0.2 ? String.fromCharCode(Math.floor(rng.uniform(0, 0x3000))) : pick();
    }
    for (const lang of ["es", "en", "fr", undefined]) {
      const shown = displayText(text, { lang, labels: rng.uniform(0, 1) < 0.5 ? ES_LABELS : {} });
      assert.equal(typeof shown, "string");
    }
    assert.equal(typeof statusLabel(text, { lang: "es", message: text }), "string");
  }
  for (const odd of [null, undefined, 7, {}, [], Symbol("x"), () => 1]) {
    assert.equal(typeof displayText(/** @type {never} */ (odd), { lang: "es" }), "string");
    assert.equal(typeof statusLabel(odd, { lang: "es" }), "string");
  }
  assert.equal(typeof displayText("stopped: ".repeat(500), { lang: "es" }), "string");
  assert.equal(typeof displayText(`not started: batch stopped in ${"a (".repeat(400)}x)`, { lang: "es" }), "string");
});

test("the page's display language: Chrome's UI language first, else the language of the messages chrome.i18n serves", async () => {
  const { displayLabels, displayLanguage } = await import("../src/app/i18n.js");
  /** @param {string} ui @param {Record<string, {message: string}>} catalog */
  const fake = (ui, catalog) => {
    Object.assign(globalThis, {
      chrome: { i18n: { getUILanguage: () => ui, getMessage: (/** @type {string} */ key) => catalog[key]?.message ?? "" } },
    });
  };
  try {
    fake("es-419", EN); // a Spanish Chrome: Spanish (the messages would be Spanish too)
    assert.equal(displayLanguage(), "es");
    fake("en-US", ES); // Linux `--lang=es`: Spanish messages, an English UI language
    assert.equal(displayLanguage(), "es");
    fake("en-US", EN);
    assert.equal(displayLanguage(), "en");
    fake("fr", EN); // a language DramaFetch has no messages for: English, the default
    assert.equal(displayLanguage(), "en");
    for (const language of ["es", "es-419", "es_PA", "en-US", "est", ""]) {
      fake(language, EN);
      assert.equal(displayLanguage(), displayLanguageOf(language), language); // one rule
    }
    fake("es", ES);
    const labels = displayLabels();
    assert.equal(labels.recheck, ES["recheckLabel"]?.message);
    assert.equal(labels.includeLocked, ES["includeLockedLabel"]?.message);
    assert.equal(labels.fields?.["delay_min_s"], ES["settingDelayMin"]?.message);
    assert.equal(EN["uiLanguage"]?.message, "en");
    assert.equal(ES["uiLanguage"]?.message, "es");
  } finally {
    Reflect.deleteProperty(globalThis, "chrome");
  }
});

test("a report line's details on their own — the words a drama's alert names its locked episodes with — read in Spanish as in the line; anything else stays as it is", () => {
  assert.equal(es("2 locked (61, 62)"), "2 bloqueados (61, 62)");
  assert.equal(es("1 locked (5)"), "1 bloqueado (5)");
  assert.equal(es("1 paid episode your account unlocked (3), 2 locked (4-6)"), "1 episodio de pago que tu cuenta desbloqueó (3), 2 bloqueados (4-6)");
  assertSpanish("2 locked (61, 62)");
  // the same words inside the report line, as the tab shows it
  assert.ok(es("complete: 60 of 62 (60 downloaded) — 2 locked (61, 62)").endsWith(" — 2 bloqueados (61, 62)"));
  assert.equal(en("2 locked (61, 62)"), "2 locked (61, 62)");
  for (const text of ["2 locked things", "3 lockers (1)", "2 locked (61, 62) and more"]) assert.equal(es(text), text);
});

test("the countdown's time (2.0.0): below a minute in seconds, from 60 s up in minutes and two-digit seconds — no hours —, a fraction of a second a whole one (Math.ceil, as the countdown always rounded), never below 0 s", () => {
  /** @type {[number, string][]} */
  const exact = [
    [0, "0 s"],
    [1, "1 s"],
    [59, "59 s"],
    [60, "1 min 00 s"],
    [61, "1 min 01 s"],
    [119, "1 min 59 s"],
    [3599, "59 min 59 s"],
    [3600, "60 min 00 s"],
    [5000, "83 min 20 s"],
  ];
  for (const [seconds, text] of exact) assert.equal(formatDuration(seconds), text, String(seconds));
  // a fraction left counts as a whole second: the line never reads 0 s while time is left
  for (const [seconds, text] of /** @type {[number, string][]} */ ([[0.01, "1 s"], [44.2, "45 s"], [59.001, "1 min 00 s"], [60.5, "1 min 01 s"], [1359.3, "22 min 40 s"]])) {
    assert.equal(formatDuration(seconds), text, String(seconds));
  }
  for (const seconds of [-0.4, -3, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) assert.equal(formatDuration(seconds), "0 s", String(seconds));
});

test("the pause line (2.0.0): its message from the pause's kind — one per kind, a singular for a rest after one —, its length and the time left as formatDuration writes them, a rest's count the engine's own text carries; nothing for a kind it does not know or a rest whose text carries no count; the engine's texts unchanged", () => {
  /** @param {string} kind @param {number} seconds @param {number} left @param {Record<string, number>} [counts] */
  const line = (kind, seconds, left, counts = {}) => pauseLine(kind, seconds, pauseMessage(kind, seconds, counts), left);
  assert.deepEqual(line(PACE, 7, 4), { key: "pausePace", substitutions: ["7 s", "4 s"] });
  assert.deepEqual(line(REST, 95, 67, { downloads: 10 }), { key: "pauseRest", substitutions: ["1 min 35 s", "10", "1 min 07 s"] });
  assert.deepEqual(line(REST, 61, 59, { downloads: 1 }), { key: "pauseRestOne", substitutions: ["1 min 01 s", "59 s"] });
  assert.deepEqual(line(LONG_REST, 1360, 1263, { runAttempts: 100 }), { key: "pauseLongRest", substitutions: ["22 min 40 s", "100", "21 min 03 s"] });
  assert.deepEqual(line(LONG_REST, 900, 900, { runAttempts: 1 }), { key: "pauseLongRestOne", substitutions: ["15 min 00 s", "15 min 00 s"] });
  assert.deepEqual(line(SERIES_REST, 72, 58), { key: "pauseSeriesRest", substitutions: ["1 min 12 s", "58 s"] });
  assert.deepEqual(line(JOB_REST, 72, 58), { key: "pauseJobRest", substitutions: ["1 min 12 s", "58 s"] });
  // a fraction rounded up, in the length and in the time left
  assert.deepEqual(line(PACE, 6.2, 0.3), { key: "pausePace", substitutions: ["7 s", "1 s"] });
  // nothing for what the line does not know: the page shows the engine's text with the time left
  assert.equal(pauseLine("nap", 45, "pausing 45 s", 45), null);
  assert.equal(pauseLine(REST, 95, "resting a while", 60), null);
  assert.equal(pauseLine(LONG_REST, 900, "long break", 60), null);
  // the engine's own texts — what the job keeps for its report, the Python tool's — are as they were
  assert.equal(pauseMessage(REST, 95, { downloads: 10 }), "resting 95 s after 10 downloads");
  assert.equal(pauseMessage(PACE, 7), "pausing 7 s");
  assert.equal(pauseMessage(SERIES_REST, 72), "resting 72 s before the next series");
  // every message the line picks exists in both languages, with the placeholders it fills
  for (const language of ["en", "es"]) {
    /** @type {Record<string, {message: string, placeholders?: Record<string, {content: string}>}>} */
    const catalog = JSON.parse(readFileSync(new URL(`../_locales/${language}/messages.json`, import.meta.url), "utf8"));
    for (const key of ["pausePace", "pauseRest", "pauseRestOne", "pauseLongRest", "pauseLongRestOne", "pauseSeriesRest", "pauseJobRest"]) {
      const entry = catalog[key];
      assert.ok(entry !== undefined, `${language}: ${key}`);
      const filled = key === "pauseRest" || key === "pauseLongRest" ? 3 : 2;
      assert.equal(Object.keys(entry.placeholders ?? {}).length, filled, `${language}: ${key}`);
    }
  }
});

test("3.0.1: the episodes missing from TikTok's list read in Spanish — the early end's groups of a report line, the rows of a missing number, their badge —, the numbers kept", () => {
  const listed = [episode(1), episode(3), episode(4)];
  /** @param {Partial<import("../src/lib/catalog.js").Series>} extra */
  const short = (extra) => ({ ...series(listed, 6), itemsReceived: 3, ...extra });
  const ended = short({ earlyEnd: NO_LIST_WARNING });
  /** @type {[string, string][]} */
  const expected = [
    [
      reportLine(seriesReport(ended, [row(listed[0], "done"), row(listed[1], "done"), row(listed[2], "done"), ...notListedResults(ended, [2, 5, 6])])),
      "incompleta: 3 de 6 — falta el episodio 2 en la lista de TikTok; la lista de TikTok terminó antes de tiempo: no llegaron los episodios 5, 6",
    ],
    [
      reportLine(seriesReport(short({ earlyEnd: NO_LIST_WARNING, totalHint: 5 }), [row(listed[0], "done"), row(listed[1], "done"), row(listed[2], "done")])),
      "incompleta: 3 de 5 — falta el episodio 2 en la lista de TikTok; la lista de TikTok terminó antes de tiempo: no llegó el episodio 5",
    ],
    [
      reportLine(seriesReport({ ...series([episode(1), episode(2)]), earlyEnd: NO_LIST_WARNING }, [row(episode(1), "done"), row(episode(2), "done")])),
      "incompleta: 2 de 2 — la lista de TikTok terminó antes de tiempo, después del episodio 2",
    ],
    [
      reportLine(seriesReport(short({}), [row(listed[0], "done"), row(listed[1], "failed", "boom"), row(listed[2], "done")])),
      "incompleta: 2 de 6 — 1 fallido (3); faltan los episodios 2, 5, 6 en la lista de TikTok",
    ],
  ];
  for (const [line, spanish] of expected) {
    assert.equal(es(line), spanish, line);
    assertSpanish(line);
  }
  // the rows of a missing number, the early end alone, and their badge
  for (const [text, spanish] of /** @type {const} */ ([
    [messages.NOT_LISTED_MESSAGE, "no está en la lista de TikTok"],
    [messages.NOT_LISTED_EARLY_END_MESSAGE, "no está en la lista de TikTok: terminó antes de tiempo"],
    [messages.NOT_LISTED_AGAIN_MESSAGE, "esta vez no está en la lista de TikTok"],
    [messages.ENDED_EARLY_TEXT, "la lista de TikTok terminó antes de tiempo"],
  ])) {
    assert.equal(es(text), spanish);
    assert.equal(en(text), text);
  }
  for (const message of [messages.NOT_LISTED_MESSAGE, messages.NOT_LISTED_EARLY_END_MESSAGE, messages.NOT_LISTED_AGAIN_MESSAGE]) {
    assert.equal(statusLabel("failed-unavailable", { lang: "en", message }), "missing from the list");
    assert.equal(statusLabel("failed-unavailable", { lang: "es", message }), "falta en la lista");
  }
  // only that status: a failed row with such words keeps its own label, and a stopped one is “stopped”
  assert.equal(statusLabel("failed", { lang: "en", message: messages.NOT_LISTED_MESSAGE }), "failed");
  assert.equal(statusLabel("failed-unavailable", { lang: "en", message: `stopped: ${messages.NOT_LISTED_MESSAGE}` }), "stopped");
  assert.equal(statusLabel("failed-unavailable", { lang: "en", message: messages.UNAVAILABLE_MESSAGE }), "unavailable");
  // 5.1.0: a DramaBox or NetShort drama's rows name that site's list — in Spanish too, with the badge
  for (const [text, spanish] of /** @type {const} */ ([
    ["not in DramaBox's list", "no está en la lista de DramaBox"],
    ["not in DramaBox's list: it ended early", "no está en la lista de DramaBox: terminó antes de tiempo"],
    ["not in NetShort's list this time", "esta vez no está en la lista de NetShort"],
    [`stopped: not in NetShort's list`, "detenido: no está en la lista de NetShort"],
  ])) {
    assert.equal(es(text), spanish);
    assert.equal(en(text), text);
    assertSpanish(text);
  }
  for (const message of ["not in DramaBox's list", "not in NetShort's list: it ended early", "not in DramaBox's list this time"]) {
    assert.equal(statusLabel("failed-unavailable", { lang: "en", message }), "missing from the list", message);
    assert.equal(statusLabel("failed-unavailable", { lang: "es", message }), "falta en la lista", message);
  }
  assert.equal(statusLabel("failed-unavailable", { lang: "en", message: "not in Example's list" }), "unavailable"); // no site of DramaFetch's
});

test("3.0.1 (§9): the free episodes DramaFetch did not ask for read in Spanish — the report line's group, one or several, beside the other groups —, their badge “not downloaded (free)”, the numbers kept", () => {
  /** @param {number} number @param {string} hint */
  const guessed = (number, hint) =>
    makeEpisode({ number, itemId: `77${number}`, title: `Capitulo ${number}`, seriesId: SERIES_ID, seriesName: SERIES_NAME, access: "locked", lockHints: [hint], guessedLock: true });
  const one = [episode(1), episode(2), guessed(3, "plays 2 s of 3 s")];
  const several = [episode(1), guessed(2, NO_PLAY_ADDRESS), guessed(3, "plays 69 s of 106 s"), episode(4, { access: "locked" })];
  /** @type {[string, string][]} */
  const expected = [
    [
      reportLine(seriesReport(series(one), [row(one[0], "done"), row(one[1], "done"), lockedResult(one[2])])),
      "incompleta: 2 de 3 — 1 episodio gratis sin pedir (3): la lista de TikTok lo hacía parecer bloqueado",
    ],
    [
      reportLine(seriesReport(series(several), [row(several[0], "done"), lockedResult(several[1]), lockedResult(several[2]), lockedResult(several[3])])),
      "incompleta: 1 de 4 — 1 bloqueado (4); 2 episodios gratis sin pedir (2, 3): la lista de TikTok los hacía parecer bloqueados",
    ],
    [
      reportLine(seriesReport(series(several, 6), [row(several[0], "failed", "boom"), lockedResult(several[1]), lockedResult(several[2]), lockedResult(several[3])])),
      "incompleta: 0 de 6 — 1 bloqueado (4), 1 fallido (1); 2 episodios gratis sin pedir (2, 3): la lista de TikTok los hacía parecer bloqueados; " +
        "faltan los episodios 5, 6 en la lista de TikTok",
    ],
  ];
  for (const [line, spanish] of expected) {
    assert.equal(es(line), spanish, line);
    assertSpanish(line);
    assert.equal(en(line), line);
  }
  // the group on its own, and the row's badge: never “locked” for such a row
  assert.equal(es("1 free episode not asked for (3): TikTok's list made it look locked"), "1 episodio gratis sin pedir (3): la lista de TikTok lo hacía parecer bloqueado");
  assert.equal(statusLabel("skipped-locked", { lang: "en", guessed: true }), "not downloaded (free)");
  assert.equal(statusLabel("skipped-locked", { lang: "es", guessed: true }), "no descargado (gratis)");
  assert.equal(statusLabel("skipped-locked", { lang: "es" }), "bloqueado, omitido"); // a paid lock keeps its label
  assert.equal(statusLabel("done", { lang: "en", guessed: true }), "downloaded"); // only for that status
  // the row's own message (`looks locked: …`) reads as before
  assert.equal(es(lockedResult(one[2]).message), "parece bloqueado: reproduce 2 s de 3 s");
});

// ------------------------------------------------------------------- DramaBox and NetShort (5.1.0)

/** What a site's texts carry as data: the sites' names, hosts, ids, their pages' own flags and words. */
const SITE_DATA = [
  "DramaBox",
  "NetShort",
  "www.dramabox.com",
  "hwvideoseo.dramaboxdb.com",
  "cfcdn.netshort.com",
  "netshort.com",
  "42000026799",
  "2103011204422307841",
  "unlock=false",
  "isLock=true",
  "isAccessibleForFree=false",
  "isDelisted=true",
  "isLock",
  "unlock",
  "short play",
  "Failed to fetch",
];
/** English words of the sites' templates no Spanish text may keep outside its data. */
const SITE_ENGLISH_WORDS = [
  ...ENGLISH_WORDS,
  "watch it",
  "never asks",
  "refused",
  "answered",
  "rate limited",
  "rate-limiting",
  "wait 30",
  "page",
  "served",
  "could not",
  "redirected",
  "nothing was requested",
  "not followed",
  "usable",
  "expired",
  "expires",
  "image host",
  "video server",
  "holds no",
  "another",
  "delisted",
  "unknown",
  "address",
  "any site",
  "'s list",
];

/**
 * Assert that a site's `text` reads in Spanish — no English template word outside its data, its data
 * byte for byte — and stays as it is in English.
 * @param {string} text
 */
function assertSiteSpanish(text) {
  const spanish = es(text);
  assert.notEqual(spanish, text, `${text}: not translated`);
  assert.equal(en(text), text, `${text}: the English changed`);
  // URLs, reprs and the paths of a link example (`…/episode/<nombre>-<id>`) are data too
  let bare = withoutData(spanish).replace(/\S*\/(?:episode|video)\/\S*/g, " ");
  for (const data of SITE_DATA) bare = bare.split(data).join(" ");
  bare = bare.toLowerCase();
  for (const word of SITE_ENGLISH_WORDS) assert.ok(!bare.includes(word), `${text}: "${word}" left in ${JSON.stringify(spanish)}`);
  for (const data of SITE_DATA) if (text.includes(data)) assert.ok(spanish.includes(data), `${text}: the data ${data} changed in ${JSON.stringify(spanish)}`);
}

/** @param {string} name @returns {string} a fixture page of `tests/fixtures/sites` */
const sitePage = (name) => readFileSync(new URL(`../../tests/fixtures/sites/${name}`, import.meta.url), "utf8");

/**
 * The message of what `act` throws.
 * @param {() => unknown} act
 * @returns {string}
 */
function thrown(act) {
  try {
    act();
  } catch (error) {
    return error instanceof Error ? error.message : String(error);
  }
  assert.fail("nothing was thrown");
}

/**
 * Every text DramaBox's and NetShort's drama can put on screen, made by the real functions:
 * the gate's refusals, the downloader's site texts, a page's refusals, the locked rows (each kind of
 * hint, with and without “Also ask for locked episodes…”), the listing's errors and warnings, a
 * report line naming the site's list, the cooldown a site's refusal starts, the link problems.
 * @returns {Promise<string[]>}
 */
async function siteTexts() {
  const now = 1_800_000_000;
  /** @type {string[]} */
  const texts = [];
  for (const site of Object.values(SITES)) {
    const host = /** @type {string} */ (site.mediaHosts[0]);
    for (const gate of [
      siteBase.GATE_LOCKED,
      siteBase.GATE_NO_URL,
      siteBase.GATE_NOT_HTTPS,
      siteBase.GATE_FOREIGN_HOST,
      siteBase.GATE_NOT_OWN_RECORD,
      siteBase.GATE_NO_EXPIRY,
      siteBase.GATE_EXPIRED,
      siteBase.GATE_EXPIRES_SOON,
    ]) {
      // `downloader.siteRefused`: `… in its own page` once that page was read
      texts.push(siteBase.noUsableUrlText(site, gate), `${siteBase.noUsableUrlText(site, gate)} in its own page`);
    }
    texts.push(
      `${siteBase.unavailableText(site)} (HTTP 403 from ${host})`,
      siteBase.lockedInRecordText(site, ["unlock=false"]),
      siteBase.lockedInRecordText(site, []),
      siteBase.mediaRateLimitedText(site),
      siteBase.pageStatusText(site, 404),
      siteBase.rateLimitedText(site),
      siteBase.refusedText(site, 403),
      siteBase.blockPageText(site),
      `saved ${FILE_01} (1.2 MiB)${siteBase.coverHostText(site)}`,
      `episode 3 ${messages.FAILED_BLOCKED}: ${siteBase.refusedText(site, 403)}`,
      `episode 3 ${messages.FAILED_RATE_LIMITED}: ${siteBase.mediaRateLimitedText(site)}`,
      // the downloader's own (`downloader.downloadFromSite`, `readSiteRecord`) and the discovery's
      `${site.name} cannot be reached from here; nothing was requested`,
      `${site.name}'s page of the episode is unknown; nothing was requested`,
      `${site.name} answered HTTP 500 for the drama page`,
      `could not read ${site.name}'s drama page: could not reach ${host}: Failed to fetch`,
    );
    for (const lock of [
      { lockHints: ["unlock=false"], guessedLock: false },
      { lockHints: ["isLock=true", "isAccessibleForFree=false"], guessedLock: false },
      { lockHints: [dramabox.UNKNOWN_HINT], guessedLock: true },
      { lockHints: [netshort.UNKNOWN_HINT], guessedLock: true },
      { lockHints: [dramabox.FOREIGN_HINT], guessedLock: false },
      { lockHints: [NO_PLAY_ADDRESS], guessedLock: false },
      { lockHints: [], guessedLock: false },
    ]) {
      texts.push(siteBase.lockedMessage(site, lock), siteBase.lockedMessage(site, lock, { includeLocked: true }));
    }
    texts.push(
      ...catalogWarnings([], 48, { source: site.name, skipped: [{ reason: SKIP_NO_ID, itemId: null }, { reason: SKIP_NO_NUMBER, itemId: "17" }], itemsReceived: 2 }),
      uncertainText(48, 47, 1, site.name),
    );
    const { cooldown } = makeCooldown(siteBase.refusedText(site, 403), "discovery", { now, site: site.name });
    texts.push(cooldownMessage(cooldown, { now: now + 125 }));
    // a report line of a site's drama: its own list named, a guessed lock, a hole, the count
    const seriesId = `${site.key}:42000026799`;
    /** @param {number} number @param {"free" | "locked"} [access] @param {boolean} [guessedLock] */
    const ep = (number, access = "free", guessedLock = false) =>
      makeEpisode({
        number,
        itemId: `4200${number}`,
        title: `Capitulo ${number}`,
        seriesId,
        seriesName: SERIES_NAME,
        durationS: 60,
        access,
        guessedLock,
        lockHints: access === "locked" ? [guessedLock ? dramabox.UNKNOWN_HINT : "unlock=false"] : [],
        coverUrl: null,
        raw: {},
      });
    const listed = [ep(1), ep(3), ep(4, "locked", true), ep(5, "locked")];
    const results = [row(ep(1), "done"), row(ep(3), "failed", "x"), siteRow(site, ep(4, "locked", true)), siteRow(site, ep(5, "locked"))];
    texts.push(reportLine(seriesReport({ seriesId, name: SERIES_NAME, episodes: listed, totalHint: 6, warnings: [] }, results)));
  }
  // the listing's errors and warnings (the real adapters over the fixtures and crafted pages)
  const dbRef = /** @type {import("../src/lib/urls.js").SeriesRef} */ (parseSiteUrl("https://www.dramabox.com/drama/42000026799/x"));
  const nsRef = /** @type {import("../src/lib/urls.js").SeriesRef} */ (parseSiteUrl("https://netshort.com/full-episodes/x-2103011204422307841"));
  const answer = (/** @type {string} */ text) => ({ status: 200, url: "https://www.dramabox.com/", text });
  texts.push(
    thrown(() => dramabox.parseListing(dbRef, answer("<html></html>"))),
    thrown(() => netshort.parseListing(nsRef, answer("<html></html>"))),
    thrown(() => dramabox.parseListing(dbRef, answer(sitePage("dramabox/dramabox_drama_page_stale_expired.html")))),
    thrown(() => dramabox.parseListing(dbRef, answer(sitePage("dramabox/dramaboxdb_movie_page.html")))),
    netshort.parseListing(nsRef, answer(sitePage("netshort/crafted_delisted.html"))).warnings[0] ?? "",
    // DramaBox's own oddities: another book served, a number written otherwise, a duplicate
    ...dramabox.parseListing(dbRef, answer(sitePage("dramabox/crafted_oddities.html"))).warnings,
  );
  const nsSeries = netshort.parseListing(nsRef, answer(sitePage("netshort/episode_ep1.html")));
  const other = /** @type {import("../src/lib/urls.js").SeriesRef} */ (parseSiteUrl("https://netshort.com/full-episodes/x-2103011204422307842"));
  texts.push(thrown(() => netshort.parseListing(other, answer(sitePage("netshort/episode_ep1.html")))));
  const second = /** @type {import("../src/lib/catalog.js").Episode} */ (nsSeries.episodes.find((episode) => episode.number === 2));
  texts.push(/** @type {string} */ (netshort.parseEpisode(second, answer("<html></html>")).problem));
  // the link problems (urls.parseInput)
  for (const link of ["https://www.dramabox.com/", "https://netshort.com/search?q=amor"]) texts.push(thrown(() => parseInput(link)));
  // the sites' network (app/sitediscovery.js)
  const failing = siteNetwork({
    fetch: async () => {
      throw new TypeError("Failed to fetch");
    },
    redirects: null,
  });
  for (const read of [
    () => failing.readPage("https://www.dramabox.com/drama/1"),
    () => failing.fetchMedia(`https://hwvideoseo.dramaboxdb.com/v.mp4`, "*/*"),
    () => failing.readPage("https://www.dramabox.com/drama/1/..\\..\\server_api\\honey"), // never asked
  ]) {
    await assert.rejects(read(), (error) => {
      assert.ok(error instanceof SiteNetError);
      texts.push(error.message);
      return true;
    });
  }
  texts.push(
    "the page is larger than DramaFetch reads",
    "www.dramabox.com redirected more than once; not followed",
    "www.dramabox.com redirected to another site (dramabox.com); not followed",
    "www.dramabox.com is not in the test origin map; nothing was requested",
    `download failed: hwvideoseo.dramaboxdb.com announced 999999999 bytes, more than DramaFetch reads`,
    `saved ${FILE_01} (1 MiB); cover: cfcdn.netshort.com sent more than DramaFetch reads`,
  );
  return texts;
}

/**
 * The row of a site's locked episode, made without a request (`report.lockedResult`).
 * @param {import("../src/lib/sites/base.js").Site} site
 * @param {import("../src/lib/catalog.js").Episode} ep
 */
const siteRow = (site, ep) => row(ep, "skipped-locked", siteBase.lockedMessage(site, ep));

test("5.1.0: every text of a DramaBox or NetShort drama reads in Spanish — the site's name, hosts, ids, page flags and links kept —, made by the real functions; English unchanged", async () => {
  const texts = await siteTexts();
  assert.ok(texts.length > 100, String(texts.length));
  for (const text of texts) assertSiteSpanish(text);
});

test("5.1.0: the sites' texts in Spanish, word for word: a locked row never half translated, the gate's reasons, the cooldown that keeps every site waiting, the site's list in a report line", () => {
  const box = dramabox.SITE;
  const net = netshort.SITE;
  assert.equal(es(siteBase.lockedMessage(box, { lockHints: ["unlock=false"], guessedLock: false })), "parece bloqueado: unlock=false — míralo en la app de DramaBox");
  assert.equal(
    es(siteBase.lockedMessage(net, { lockHints: [netshort.UNKNOWN_HINT], guessedLock: true }, { includeLocked: true })),
    "parece bloqueado: isLock desconocido; DramaFetch nunca le pide a NetShort un episodio bloqueado",
  );
  assert.equal(
    es(`${siteBase.noUsableUrlText(box, siteBase.GATE_EXPIRES_SOON)} in its own page`),
    "DramaBox no dio ninguna dirección de reproducción utilizable (caduca en menos de 30 minutos) en su propia página",
  );
  assert.equal(es(siteBase.refusedText(net, 503)), "NetShort rechazó la página (HTTP 503): espera de 30 a 60 minutos antes de volver a intentarlo");
  assert.equal(
    es(`episode 3 ${messages.FAILED_BLOCKED}: ${siteBase.blockPageText(box)}`),
    "episodio 3 (bloqueado por DramaBox): DramaBox respondió con una página de bloqueo o una verificación humana, que DramaFetch nunca " +
      "resuelve: espera de 30 a 60 minutos antes de volver a intentarlo",
  );
  const { cooldown } = makeCooldown(siteBase.rateLimitedText(box), "discovery", { now: 1_800_000_000, site: box.name });
  assert.match(
    es(cooldownMessage(cooldown, { now: 1_800_000_000 })),
    /^DramaBox rechazó una solicitud a las \d{2}:\d{2} \(DramaBox está limitando las solicitudes de esta dirección \(HTTP 429\): espera de 30 a 60 minutos antes de volver a intentarlo\); DramaFetch espera hasta las \d{2}:\d{2} \(faltan 30 min\) antes de volver a contactar a ningún sitio — la extensión no tiene forma de levantarla antes de tiempo$/,
  );
  assert.equal(
    es("incomplete: 1 of 6 — 1 failed (3); episodes 2, 6 missing from NetShort's list; NetShort announces 6 episodes, 4 listed"),
    "incompleta: 1 de 6 — 1 fallido (3); faltan los episodios 2, 6 en la lista de NetShort; NetShort anuncia 6 episodios, 4 listados",
  );
  assert.equal(es(netshort.DELISTED_WARNING), "NetShort indica que este drama fue retirado: no se puede descargar ninguno de sus episodios");
  // TikTok's read as before
  assert.equal(es("episode 2 failed-blocked"), "episodio 2 (bloqueado por TikTok)");
  assert.equal(es("TikTok announces 30 episodes, 1 listed"), "TikTok anuncia 30 episodios, 1 listado");
  // what no rule knows passes through whole, never half translated: an unknown gate reason, an
  // unknown site, a cooldown whose two names disagree, an unknown link example
  for (const odd of [
    "DramaBox gave no usable play address (an odd reason)",
    "ReelShort gave no usable play address (expired)",
    "looks locked: x — watch it in the ReelShort app",
    "DramaBox refused a request at 08:00 (x); DramaFetch waits until 08:30 (30 min left) before contacting TikTok again — y",
    "TikTok refused a request at 08:00 (x); DramaFetch waits until 08:30 (30 min left) before contacting any site again — y",
    "Not a DramaBox drama link: 'x'. Expected something else.",
  ]) {
    assert.equal(es(odd), odd.startsWith("looks locked") ? "parece bloqueado: x — watch it in the ReelShort app" : odd);
    assert.equal(en(odd), odd);
  }
});

test("5.1.0: a refusal by a site names that site in its status label — blocked by DramaBox, limitado por NetShort —; TikTok's and any other name read as before", () => {
  assert.equal(statusLabel("failed-blocked", { lang: "en", source: "DramaBox" }), "blocked by DramaBox");
  assert.equal(statusLabel("failed-blocked", { lang: "es", source: "NetShort" }), "bloqueado por NetShort");
  assert.equal(statusLabel("failed-rate-limited", { lang: "es", source: "DramaBox" }), "limitado por DramaBox");
  assert.equal(statusLabel("failed-rate-limited", { lang: "en", source: "DramaBox" }), "rate limited");
  assert.equal(statusLabel("done", { lang: "es", source: "DramaBox" }), "descargado");
  for (const source of ["TikTok", "Evil", undefined]) {
    assert.equal(statusLabel("failed-blocked", { lang: "en", source }), "blocked by TikTok");
    assert.equal(statusLabel("failed-blocked", { lang: "es", source }), "bloqueado por TikTok");
  }
  // a stopped row reads “stopped” whoever refused
  assert.equal(statusLabel("failed-blocked", { lang: "en", message: "stopped: cooldown until 08:30", source: "DramaBox" }), "stopped");
});
