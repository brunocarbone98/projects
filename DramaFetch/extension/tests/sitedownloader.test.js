// @ts-check
// 5.1.0, DramaBox and NetShort in the extension's app layer, over fakes (no browser, no network, no
// real sleep): the sites' network (`src/app/sitediscovery.js`: `credentials: "omit"`, no Referer,
// one same-origin redirect at most, the test origin map), the listing of a site's drama (one page
// after the list-page pause, the refusals that stop and cool down), the downloader's port of
// `SiteDownloader` (`src/app/downloader.js`: what each episode costs, the gate, the one fresh read,
// the media checks shared with TikTok's path, the covers) and the engine's site rules (a locked
// episode never reaches the downloader, the cooldown naming the site) — the scenarios of
// `tests/test_sites_engine.py`, the same requests in the same order.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { DRM_MESSAGE, MEDIA_RATE_LIMIT_MESSAGE } from "../src/lib/messages.js";
import { PacingState, pacingOptions } from "../src/lib/pacing.js";
import { newState } from "../src/lib/state.js";
import * as dramabox from "../src/lib/sites/dramabox.js";
import * as netshort from "../src/lib/sites/netshort.js";
import { parseSiteUrl } from "../src/lib/sites/index.js";
import { ChallengeError, DiscoveryError, RateLimitedError } from "../src/app/discovery.js";
import { Downloader, MAX_GETS_PER_EPISODE } from "../src/app/downloader.js";
import { downloadSeries, resolve, runSeries } from "../src/app/engine.js";
import {
  SiteBlockedError,
  SiteNetError,
  SiteRateLimitedError,
  discoverSite,
  pathAsWritten,
  routeUrl,
  originMap,
  siteNetwork,
  unrouteUrl,
} from "../src/app/sitediscovery.js";
import { RedirectTracker } from "../src/app/redirects.js";

/** @typedef {import("../src/lib/catalog.js").Episode} Episode */
/** @typedef {import("../src/lib/catalog.js").Series} Series */
/** @typedef {import("../src/lib/sites/base.js").PageAnswer} PageAnswer */
/** @typedef {import("../src/lib/report.js").DownloadResult} DownloadResult */

const SITES = new URL("../../tests/fixtures/sites/", import.meta.url);
/** @param {string} name @returns {string} */
const page = (name) => readFileSync(new URL(name, SITES), "utf8");
const MANIFEST = JSON.parse(readFileSync(new URL("../manifest.json", import.meta.url), "utf8"));
const HOSTS = /** @type {string[]} */ (MANIFEST.host_permissions);
const TINY = readFileSync(new URL("../../tests/fixtures/tiny.mp4", import.meta.url));
const DB_LINK = "https://www.dramabox.com/es/drama/42000026799/The-Racer-I-Should-Hate";
const NS_LINK = "https://netshort.com/full-episodes/full-throttle-with-my-rival-2103011204422307841";
const LIST_EXPIRES = 1796508000; // the drama page's addresses
const DB_NOW = LIST_EXPIRES - 30 * 3600;
const NS_NOW = 1797000000;
const CDN = "hwvideoseo.dramaboxdb.com";
const EXTENSION_ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop";

/**
 * tiny.mp4 padded with a top-level `free` box to 128 KiB (a real video: >= 64 KiB, 3 s, audio).
 * @returns {Uint8Array<ArrayBuffer>}
 */
function video() {
  const size = 128 * 1024;
  const out = new Uint8Array(size);
  out.set(TINY, 0);
  new DataView(out.buffer).setUint32(TINY.length, size - TINY.length);
  out.set([0x66, 0x72, 0x65, 0x65], TINY.length + 4);
  return out;
}

/** The same video with an `encv` sample entry where tiny.mp4 has `avc1`: encrypted. */
function encrypted() {
  const out = video();
  const text = new TextDecoder("latin1").decode(out);
  const at = text.indexOf("avc1", text.indexOf("stsd"));
  assert.ok(at > 0);
  out.set([0x65, 0x6e, 0x63, 0x76], at);
  return out;
}

/** A JPEG by its magic, 606 bytes. */
const JPEG = Uint8Array.from([0xff, 0xd8, 0xff, 0xe0, ...new Array(600).fill(0), 0xff, 0xd9]);
/** A WebP by its magic, 616 bytes (NetShort's covers). */
const WEBP = (() => {
  const out = new Uint8Array(616);
  out.set(new TextEncoder().encode("RIFF"), 0);
  new DataView(out.buffer).setUint32(4, 608, true);
  out.set(new TextEncoder().encode("WEBPVP8 "), 8);
  return out;
})();

/** @param {Uint8Array<ArrayBuffer>} body @param {string} [type] */
const ok = (body, type = "video/mp4") => () => new Response(body, { headers: { "content-type": type, "content-length": String(body.length) } });
/** @param {number} status */
const status = (status) => () => new Response("<Error><Code>AccessDenied</Code></Error>", { status, headers: { "content-type": "application/xml" } });

/** A fixture page whose durations say what the test media lasts (3 s). @param {string} text */
function threeSeconds(text) {
  return text.replace(/"duration":\d+/g, '"duration":3000').replace(/(\\"duration\\":\\")[0-9.]+(\\")/g, "$13.000$2");
}

/** @param {string} link */
function ref(link) {
  const found = parseSiteUrl(link);
  assert.ok(found !== null);
  return found;
}

/** @param {{text?: string, expires?: number}} [options] @returns {Series} */
function dbSeries(options = {}) {
  let text = threeSeconds(options.text ?? page("dramabox/dramabox_drama_page.html"));
  text = text.replaceAll(`Expires=${LIST_EXPIRES}`, `Expires=${options.expires ?? LIST_EXPIRES}`);
  return dramabox.parseListing(ref(DB_LINK), { status: 200, url: DB_LINK, text });
}

/** @returns {Series} */
function nsSeries() {
  const of = ref(NS_LINK);
  return netshort.parseListing(of, { status: 200, url: netshort.listingUrl(of), text: threeSeconds(page("netshort/episode_ep1.html")) });
}

/** @param {{expires: number, name?: string}} options */
function dbEpisodePage(options) {
  return threeSeconds(page(options.name ?? "dramabox/dramabox_episode_page.html")).replaceAll(`Expires=${LIST_EXPIRES}`, `Expires=${options.expires}`);
}

/** @param {Series} series @param {number} number @returns {Episode} */
function episodeOf(series, number) {
  const found = series.episodes.find((e) => e.number === number);
  assert.ok(found !== undefined);
  return found;
}

/** @param {Episode} episode */
const videoUrl = (episode) => String(/** @type {Record<string, unknown>} */ (episode.raw)["mp4"]);

/**
 * A site network that answers from a script (`ScriptedTransport`): `pages` and `media` map an
 * address to an answer (a list is used up in order, its last one repeated) or an error thrown;
 * `calls` logs `[kind, url]` in order.
 */
function scripted() {
  /** @type {Map<string, (PageAnswer | Error)[]>} */
  const pages = new Map();
  /** @type {Map<string, (() => Response) | Error>} */
  const media = new Map();
  /** @type {[string, string][]} */
  const calls = [];
  /** @type {import("../src/app/sitediscovery.js").SiteNet} */
  const net = {
    async readPage(url) {
      calls.push(["page", url]);
      const script = pages.get(url);
      if (script === undefined) throw new Error(`no page scripted for ${url}`);
      const answer = /** @type {PageAnswer | Error} */ (script.length > 1 ? script.shift() : script[0]);
      if (answer instanceof Error) throw answer;
      return answer;
    },
    async fetchMedia(url) {
      calls.push(["media", url]);
      const answer = media.get(url);
      if (answer === undefined) throw new Error(`no media scripted for ${url}`);
      if (answer instanceof Error) throw answer;
      return { response: answer(), url };
    },
  };
  return { net, pages, media, calls };
}

/**
 * The downloader over a scripted network, a fake save and a fixed clock.
 * @param {{now?: number, thumbnail?: string, includeLocked?: boolean}} [options]
 */
function site(options = {}) {
  const network = scripted();
  /** @type {number[]} */
  const sleeps = [];
  /** @type {{filename: string, bytes: Uint8Array}[]} */
  const saved = [];
  let id = 0;
  const downloader = new Downloader({
    quality: "compatible",
    thumbnail: options.thumbnail ?? "embed",
    nameFormat: "{series} - Episode {number}",
    includeLocked: options.includeLocked ?? false,
    hostPatterns: HOSTS,
    view: /** @type {never} */ ({ completedAt: () => null, remember() {} }),
    rediscover: async () => {
      throw new Error("a site's episode never lists its drama again");
    },
    now: () => options.now ?? DB_NOW,
    siteNet: network.net,
    sleep: async (seconds) => void sleeps.push(seconds),
    rng: { uniform: (low, high) => (low + high) / 2 },
    save: async (bytes, _mime, filename) => {
      saved.push({ filename, bytes });
      id += 1;
      return /** @type {never} */ ({ id, filename: `/home/me/Downloads/${filename}`, state: "complete", exists: true });
    },
  });
  return { downloader, ...network, sleeps, saved };
}

const CONTEXT = { seriesName: "The Racer I Should Hate", folder: "The Racer I Should Hate [dramabox-42000026799]" };
const NS_CONTEXT = { seriesName: "Full Throttle", folder: "Full Throttle [netshort-2103011204422307841]" };

// --------------------------------------------------------------------------- the downloader

test("a fresh free episode costs its video and its cover — the original JPEG, embedded — and nothing else", async () => {
  const first = episodeOf(dbSeries(), 1);
  const run = site();
  run.media.set(videoUrl(first), ok(video()));
  assert.ok(first.coverUrl !== null && !first.coverUrl.includes("@w="));
  run.media.set(first.coverUrl, ok(JPEG, "image/jpeg"));
  const result = await run.downloader.download(first, CONTEXT);
  assert.equal(result.status, "done", result.message);
  assert.equal(result.message, "saved The Racer I Should Hate - Episode 01.mp4 (0.1 MiB) + cover embedded");
  assert.deepEqual(run.calls, [["media", videoUrl(first)], ["media", first.coverUrl]]);
  assert.deepEqual(run.saved.map((file) => file.filename), ["DramaFetch/The Racer I Should Hate [dramabox-42000026799]/The Racer I Should Hate - Episode 01.mp4"]);
  assert.deepEqual(run.sleeps, []); // no page was read, so no page pause
  assert.equal(run.downloader.needsNetwork(first, CONTEXT), true);
  // the report's record of the attempt: the address without its signed query
  const [attempt] = run.downloader.traceOf(first)?.attempts ?? [];
  assert.equal(attempt?.url, videoUrl(first).replace(/\?.*$/, ""));
  assert.equal(attempt?.outcome, "saved");
});

test("a locked episode is never asked for, Also ask for locked episodes or not", async () => {
  const series = dbSeries({ text: page("dramabox/crafted_locked_with_url.html") });
  const locked = episodeOf(series, 10);
  assert.ok(locked.raw !== null && "mp4" in locked.raw); // an address it must never use
  for (const includeLocked of [false, true]) {
    const run = site({ includeLocked });
    assert.equal(run.downloader.needsNetwork(locked, CONTEXT), false);
    const result = await run.downloader.download(locked, CONTEXT);
    assert.equal(result.status, "skipped-locked");
    assert.ok(result.message.startsWith("looks locked: unlock=false — watch it in the DramaBox app"), result.message);
    assert.equal(result.message.endsWith("never asks DramaBox for a locked episode"), includeLocked);
    assert.deepEqual(run.calls, []);
    assert.deepEqual(run.sleeps, []);
  }
  // nor a guessed one under a Retry that asks TikTok for its guessed locks
  const guessed = episodeOf(dbSeries({ text: page("dramabox/crafted_foreign_host_missing_flag.html") }), 9);
  assert.equal(new Downloader({ ...site().downloader.config, askGuessed: true }).asks(guessed), false);
});

test("an address about to expire costs exactly one read of the episode's own page, after the list-page pause", async () => {
  for (const now of [LIST_EXPIRES - 600, LIST_EXPIRES + 1]) {
    const first = episodeOf(dbSeries(), 1);
    const run = site({ now, thumbnail: "none" });
    const fresh = now + 24 * 3600;
    const pageUrl = String(first.sitePageUrl);
    run.pages.set(pageUrl, [{ status: 200, url: pageUrl, text: dbEpisodePage({ expires: fresh }) }]);
    const freshUrl = videoUrl(first).replace(`Expires=${LIST_EXPIRES}`, `Expires=${fresh}`);
    run.media.set(freshUrl, ok(video()));
    const result = await run.downloader.download(first, CONTEXT);
    assert.equal(result.status, "done", result.message);
    assert.deepEqual(run.calls, [["page", pageUrl], ["media", freshUrl]]);
    assert.equal(run.sleeps.length, 1);
    assert.ok(/** @type {number} */ (run.sleeps[0]) >= 0.8 && /** @type {number} */ (run.sleeps[0]) <= 1.6);
    assert.equal(run.downloader.pageReads, 1);
    assert.deepEqual(run.downloader.traceOf(first)?.refreshes.map((r) => r.outcome), ["adopted"]);
  }
});

test("an episode page that is stale too fails without a second read", async () => {
  const first = episodeOf(dbSeries(), 1);
  const run = site({ now: LIST_EXPIRES + 1 });
  run.pages.set(String(first.sitePageUrl), [{ status: 200, url: "x", text: dbEpisodePage({ expires: LIST_EXPIRES }) }]);
  const result = await run.downloader.download(first, CONTEXT);
  assert.equal(result.status, "failed-unavailable");
  assert.equal(result.message, "DramaBox gave no usable play address (expired) in its own page");
  assert.deepEqual(run.calls, [["page", String(first.sitePageUrl)]]);
});

test("a media 403 is not this address: one fresh read of the episode's page, then its new address", async () => {
  const first = episodeOf(dbSeries(), 1);
  const run = site({ thumbnail: "none" });
  const fresh = LIST_EXPIRES + 3600;
  run.pages.set(String(first.sitePageUrl), [{ status: 200, url: "x", text: dbEpisodePage({ expires: fresh }) }]);
  const freshUrl = videoUrl(first).replace(`Expires=${LIST_EXPIRES}`, `Expires=${fresh}`);
  run.media.set(videoUrl(first), status(403));
  run.media.set(freshUrl, ok(video()));
  const result = await run.downloader.download(first, CONTEXT);
  assert.equal(result.status, "done", result.message);
  assert.deepEqual(run.calls, [["media", videoUrl(first)], ["page", String(first.sitePageUrl)], ["media", freshUrl]]);
});

test("the read a stale address costs is the one fresh read: a refusal of the address it gave fails the episode", async () => {
  const first = episodeOf(dbSeries(), 1);
  const run = site({ now: LIST_EXPIRES + 1 });
  const fresh = LIST_EXPIRES + 24 * 3600;
  run.pages.set(String(first.sitePageUrl), [{ status: 200, url: "x", text: dbEpisodePage({ expires: fresh }) }]);
  const freshUrl = videoUrl(first).replace(`Expires=${LIST_EXPIRES}`, `Expires=${fresh}`);
  run.media.set(freshUrl, status(403));
  const result = await run.downloader.download(first, CONTEXT);
  assert.equal(result.status, "failed-unavailable");
  assert.equal(result.message, `DramaBox did not serve the episode (HTTP 403 from ${CDN})`);
  assert.deepEqual(run.calls, [["page", String(first.sitePageUrl)], ["media", freshUrl]]);
  assert.equal(run.sleeps.length, 1); // one list-page pause: one page read
});

test("a second refusal of the media fails the episode: the same address is never asked twice", async () => {
  const first = episodeOf(dbSeries(), 1);
  const run = site();
  run.pages.set(String(first.sitePageUrl), [{ status: 200, url: "x", text: dbEpisodePage({ expires: LIST_EXPIRES }) }]);
  run.media.set(videoUrl(first), status(403));
  const result = await run.downloader.download(first, CONTEXT);
  assert.equal(result.status, "failed-unavailable");
  assert.equal(result.message, `DramaBox did not serve the episode (HTTP 403 from ${CDN})`);
  assert.deepEqual(run.calls, [["media", videoUrl(first)], ["page", String(first.sitePageUrl)]]);
  assert.ok(run.calls.filter(([kind]) => kind === "media").length <= MAX_GETS_PER_EPISODE);
});

test("the media answers meet the very checks of TikTok's path: 429, a cut transfer, a short body, DRM, a server error", async () => {
  const cut = () =>
    new Response(
      new ReadableStream({
        start(controller) {
          controller.enqueue(video().subarray(0, 1000));
          controller.error(new TypeError("network error"));
        },
      }),
      { headers: { "content-type": "video/mp4", "content-length": String(128 * 1024) } },
    );
  const short = () => new Response(video().subarray(0, 100_000), { headers: { "content-type": "video/mp4", "content-length": String(128 * 1024) } });
  /** @type {[() => Response, string, string][]} */
  const table = [
    [status(429), "failed-rate-limited", "rate limited (HTTP 429) by DramaBox's video server: wait 30-60 minutes before trying again"],
    [cut, "failed", `download looks incomplete or wrong: truncated body (the transfer was cut short) from ${CDN}`],
    [short, "failed", `download looks incomplete or wrong: truncated body (100000 of ${128 * 1024} bytes) from ${CDN}`],
    [ok(encrypted()), "failed-unavailable", DRM_MESSAGE],
    [status(500), "failed", `download failed: HTTP 500 from ${CDN}`],
  ];
  for (const [answer, expected, message] of table) {
    const first = episodeOf(dbSeries(), 1);
    const run = site();
    run.media.set(videoUrl(first), answer);
    const result = await run.downloader.download(first, CONTEXT);
    assert.equal(result.status, expected, result.message);
    assert.equal(result.message, message);
    assert.deepEqual(run.calls, [["media", videoUrl(first)]]); // no other request, no cover
    assert.deepEqual(run.saved, []); // nothing saved
  }
  assert.notEqual(MEDIA_RATE_LIMIT_MESSAGE, table[0]?.[2]); // TikTok's text is TikTok's
});

test("what the episode's own page answers decides before any media request: a refusal is a stop", async () => {
  /** @type {[PageAnswer, string, string][]} */
  const table = [
    [{ status: 429, url: "x", text: "" }, "failed-rate-limited", "DramaBox is rate-limiting this address (HTTP 429)"],
    [{ status: 403, url: "x", text: "" }, "failed-blocked", "DramaBox refused the page (HTTP 403)"],
    [{ status: 200, url: "x", text: page("dramabox/crafted_block_page.html") }, "failed-blocked", "DramaBox answered with a block page"],
    [{ status: 404, url: "x", text: "" }, "failed", "DramaBox answered HTTP 404 for the episode's page"],
    [
      { status: 200, url: "x", text: dbEpisodePage({ expires: LIST_EXPIRES + 9999, name: "dramabox/crafted_episode_page_locked.html" }) },
      "failed-unavailable",
      "DramaBox marks the episode locked in its own page (unlock=false)",
    ],
  ];
  for (const [answer, expected, message] of table) {
    const first = episodeOf(dbSeries(), 1);
    const run = site({ now: LIST_EXPIRES + 1 }); // the list's address is stale: the page must be read
    run.pages.set(String(first.sitePageUrl), [answer]);
    const result = await run.downloader.download(first, CONTEXT);
    assert.equal(result.status, expected, result.message);
    assert.ok(result.message.startsWith(message), result.message);
    assert.deepEqual(run.calls, [["page", String(first.sitePageUrl)]]);
  }
});

test("NetShort reads episode N's own page once and keeps its WebP cover as a file; episode 1 costs its video only", async () => {
  const series = nsSeries();
  const second = episodeOf(series, 2);
  const text = threeSeconds(page("netshort/episode_ep2.html"));
  const run = site({ now: NS_NOW });
  const pageUrl = String(second.sitePageUrl);
  run.pages.set(pageUrl, [{ status: 200, url: pageUrl, text }]);
  const media = netshort.parseEpisode(second, { status: 200, url: pageUrl, text });
  const [voucher] = media.candidates;
  assert.ok(voucher !== undefined && media.coverUrl !== null);
  run.media.set(voucher.url, ok(video()));
  run.media.set(media.coverUrl, ok(WEBP, "image/webp"));
  const result = await run.downloader.download(second, NS_CONTEXT);
  assert.equal(result.status, "done", result.message);
  assert.ok(result.message.endsWith("; cover: webp cannot be embedded; saved as file"), result.message);
  assert.deepEqual(run.saved.map((file) => file.filename), [
    "DramaFetch/Full Throttle [netshort-2103011204422307841]/Full Throttle - Episode 02.mp4",
    "DramaFetch/Full Throttle [netshort-2103011204422307841]/Full Throttle - Episode 02.webp",
  ]);
  assert.deepEqual(run.saved[1]?.bytes, WEBP);
  assert.deepEqual(run.calls, [["page", pageUrl], ["media", voucher.url], ["media", media.coverUrl]]);
  // episode 1's record came with the listing: no page read for it
  const first = episodeOf(series, 1);
  const [listed] = netshort.parseEpisode(first, null).candidates;
  assert.ok(listed !== undefined);
  const again = site({ now: NS_NOW, thumbnail: "none" });
  again.media.set(listed.url, ok(video()));
  const one = await again.downloader.download(first, NS_CONTEXT);
  assert.equal(one.status, "done", one.message);
  assert.deepEqual(again.calls, [["media", listed.url]]);
});

test("a stale voucher on the episode's own page costs one more read, each after the list-page pause", async () => {
  const second = episodeOf(nsSeries(), 2);
  const stale = threeSeconds(page("netshort/episode_ep2.html"));
  const fresh = stale.replaceAll("auth_key=1797406952", "auth_key=1797906952");
  const run = site({ now: 1797406952 - 60, thumbnail: "none" }); // the page's voucher expires within a minute
  const pageUrl = String(second.sitePageUrl);
  run.pages.set(pageUrl, [
    { status: 200, url: pageUrl, text: stale },
    { status: 200, url: pageUrl, text: fresh },
  ]);
  const [voucher] = netshort.parseEpisode(second, { status: 200, url: "x", text: fresh }).candidates;
  assert.ok(voucher !== undefined);
  run.media.set(voucher.url, ok(video()));
  const result = await run.downloader.download(second, NS_CONTEXT);
  assert.equal(result.status, "done", result.message);
  assert.deepEqual(run.calls, [["page", pageUrl], ["page", pageUrl], ["media", voucher.url]]);
  assert.equal(run.sleeps.length, 2);
});

test("a cover off the site's image hosts is never requested; a 429 for a cover only notes it", async () => {
  const first = episodeOf(dbSeries(), 1);
  first.coverUrl = "https://p16-sign-sg.tiktokcdn.com/cover.jpeg";
  first.raw = { ...first.raw, cover: first.coverUrl };
  const run = site();
  run.media.set(videoUrl(first), ok(video()));
  const result = await run.downloader.download(first, CONTEXT);
  assert.equal(result.status, "done");
  assert.ok(result.message.endsWith("; cover: not on DramaBox's image host"), result.message);
  assert.deepEqual(run.calls, [["media", videoUrl(first)]]);
  const second = episodeOf(dbSeries(), 2);
  const limited = site();
  limited.media.set(videoUrl(second), ok(video()));
  limited.media.set(String(second.coverUrl), status(429));
  const noted = await limited.downloader.download(second, CONTEXT);
  assert.equal(noted.status, "done");
  assert.ok(noted.message.endsWith("; cover: HTTP 429 from thwztvideo.dramaboxdb.com"), noted.message);
});

test("no message carries a signed value: a network failure names the host only", async () => {
  const first = episodeOf(dbSeries(), 1);
  const run = site();
  run.media.set(videoUrl(first), new SiteNetError(`could not reach ${CDN}: timed out`));
  const result = await run.downloader.download(first, CONTEXT);
  assert.equal(result.status, "failed");
  assert.equal(result.message, `could not reach ${CDN}: timed out`);
  assert.doesNotMatch(result.message, /Signature|Expires/);
  // the report's trace says why the one request gave nothing, its address without a query
  const trace = run.downloader.traceOf(first);
  assert.ok(trace !== null);
  const [attempt] = trace.attempts;
  assert.equal(attempt?.outcome, `no response: could not reach ${CDN}: timed out`);
  assert.equal(attempt?.url, videoUrl(first).replace(/\?.*$/, ""));
  assert.equal(attempt?.requested, true);
  // without a site network, nothing is requested
  const none = new Downloader({ ...site().downloader.config, siteNet: undefined });
  const refused = await none.download(first, CONTEXT);
  assert.equal(refused.status, "failed");
  assert.match(refused.message, /^DramaBox cannot be reached from here; nothing was requested$/);
});

// --------------------------------------------------------------------------- the engine

/**
 * An engine over the real downloader (or a recording one), an in-memory cooldown and state, and
 * a fake sleep.
 * @param {{downloader: import("../src/app/downloader.js").Downloader, includeLocked?: boolean,
 *   discover?: (ref: import("../src/lib/urls.js").SeriesRef) => Promise<Series>}} options
 */
function engineOf(options) {
  /** @type {Record<string, unknown> | undefined} */
  let cooldown;
  /** @type {{kind: string, seconds: number}[]} */
  const pauses = [];
  let now = DB_NOW;
  /** @type {import("../src/app/engine.js").Engine} */
  const engine = {
    pacing: pacingOptions({ delayMinS: 0, delayMaxS: 0, restEvery: 0 }),
    testMode: true,
    includeLocked: options.includeLocked ?? false,
    recheck: false,
    pacingState: new PacingState(),
    rng: { uniform: (low) => low },
    sleep: async (seconds) => {
      now += seconds;
    },
    clock: () => now,
    wallClock: () => now,
    cooldownStore: {
      read: () => cooldown,
      write: (record) => {
        cooldown = record;
      },
    },
    discover: options.discover ?? (async () => dbSeries()),
    downloader: options.downloader,
    view: /** @type {never} */ ({ exists: () => true, refresh: async () => undefined, completedAt: () => null, remember() {} }),
    readState: async () => undefined,
    writeState: async () => undefined,
    onPause: (kind, seconds) => void pauses.push({ kind, seconds }),
  };
  return { engine, pauses, cooldown: () => cooldown };
}

test("a refusal of an episode's own page stops the run and starts the cooldown, which names the site", async () => {
  const series = dbSeries();
  const run = site({ now: LIST_EXPIRES + 1 });
  const first = episodeOf(series, 1);
  run.pages.set(String(first.sitePageUrl), [{ status: 429, url: "x", text: "" }]);
  const { engine, cooldown } = engineOf({ downloader: run.downloader });
  const { results, stopped } = await downloadSeries(engine, series, series.episodes, newState(series.seriesId));
  const statuses = Object.fromEntries(results.map((result) => [result.episode.number, result.status]));
  assert.equal(statuses[1], "failed-rate-limited");
  assert.equal(statuses[2], "failed-rate-limited"); // stopped, no request
  assert.equal(statuses[9], "failed-rate-limited");
  assert.equal(statuses[10], "skipped-locked");
  assert.equal(stopped, "episode 1 failed-rate-limited");
  assert.deepEqual(run.calls, [["page", String(first.sitePageUrl)]]);
  const recorded = /** @type {Record<string, unknown>} */ (cooldown());
  assert.deepEqual([recorded["source"], recorded["site"]], ["dramabox", "DramaBox"]);
});

test("Also ask for locked episodes neither pauses for nor hands the downloader a site's locked episode", async () => {
  const series = dbSeries();
  /** @type {number[]} */
  const asked = [];
  const recording = /** @type {import("../src/app/downloader.js").Downloader} */ (
    /** @type {unknown} */ ({
      existingResult: () => null,
      needsNetwork: () => true,
      /** @param {Episode} episode @returns {Promise<DownloadResult>} */
      async download(episode) {
        asked.push(episode.number);
        return { episode, status: "done", path: `/d/${episode.number}.mp4`, message: "saved", downloadId: episode.number };
      },
    })
  );
  const { engine, pauses } = engineOf({ downloader: recording, includeLocked: true });
  engine.pacing = pacingOptions({ delayMinS: 1, delayMaxS: 1, restEvery: 0 });
  const { results } = await downloadSeries(engine, series, series.episodes, newState(series.seriesId));
  assert.deepEqual(asked, [1, 2, 9]);
  const locked = results.filter((result) => result.status === "skipped-locked");
  assert.deepEqual(locked.map((result) => result.episode.number), [10, 11, 48]);
  assert.ok(locked.every((result) => result.message.endsWith("; DramaFetch never asks DramaBox for a locked episode")));
  assert.equal(pauses.filter((pause) => pause.kind === "pace").length, 2); // before episodes 2 and 9 only
});

test("a listing a site refuses records the cooldown naming it; a network failure records none", async () => {
  const run = site();
  const blocked = engineOf({
    downloader: run.downloader,
    discover: async () => {
      throw new SiteBlockedError("DramaBox refused the page (HTTP 403): wait 30-60 minutes before trying again", "DramaBox");
    },
  });
  await assert.rejects(resolve(blocked.engine, ref(DB_LINK)), ChallengeError);
  const recorded = /** @type {Record<string, unknown>} */ (blocked.cooldown());
  assert.deepEqual([recorded["source"], recorded["site"]], ["discovery", "DramaBox"]);
  const failed = engineOf({
    downloader: run.downloader,
    discover: async () => {
      throw new DiscoveryError("could not read DramaBox's drama page: could not reach www.dramabox.com: timed out");
    },
  });
  await assert.rejects(resolve(failed.engine, ref(DB_LINK)), DiscoveryError);
  assert.equal(failed.cooldown(), undefined);
  // a TikTok cooldown keeps a site waiting too: refused before any request
  const waiting = engineOf({ downloader: run.downloader, discover: async () => assert.fail("no listing during a cooldown") });
  await waiting.engine.cooldownStore.write({ until: DB_NOW + 1800, reason: "rate limited", source: "browser", recorded_at: DB_NOW });
  const refused = await runSeries(waiting.engine, ref(DB_LINK));
  assert.equal(refused.errorKind, "cooldown");
  assert.match(String(refused.error), /^TikTok refused a request at .* before contacting TikTok again/);
  assert.deepEqual(run.calls, []);
});

// --------------------------------------------------------------------------- the network

/**
 * A fake `fetch` over exact URLs that logs every request and its init, and reports each redirect
 * to `tracker` as Chrome would (`onBeforeRedirect`).
 * @param {Record<string, (() => Response) | {to: string}>} routes
 * @param {RedirectTracker | null} tracker
 */
function network(routes, tracker) {
  /** @type {string[]} */
  const log = [];
  /** @type {(RequestInit | undefined)[]} */
  const inits = [];
  const fetchFn = /** @type {typeof fetch} */ (
    async (input, init) => {
      const url = String(input);
      log.push(url);
      inits.push(init);
      const route = routes[url];
      if (route === undefined) throw new TypeError("Failed to fetch");
      if (typeof route === "function") return route();
      tracker?.record({ url, redirectUrl: route.to, initiator: EXTENSION_ORIGIN });
      return /** @type {Response} */ (/** @type {unknown} */ ({ type: "opaqueredirect", status: 0, headers: new Headers(), body: null }));
    }
  );
  return { fetchFn, log, inits };
}

const tracker = () => new RedirectTracker({ initiator: EXTENSION_ORIGIN, waitMs: 20 });
const html = (/** @type {string} */ text, statusCode = 200) => () => new Response(text, { status: statusCode, headers: { "content-type": "text/html; charset=utf-8" } });

test("a page is read without a cookie or a Referer, uncached; one same-origin redirect is followed and the real address named", async () => {
  const redirects = tracker();
  const slugless = "https://www.dramabox.com/drama/42000026799";
  const { fetchFn, log, inits } = network({ [slugless]: { to: `${slugless}/The-Racer` }, [`${slugless}/The-Racer`]: html("<p>drama</p>") }, redirects);
  const net = siteNetwork({ fetch: fetchFn, redirects });
  const answer = await net.readPage(slugless);
  assert.deepEqual(answer, { status: 200, url: `${slugless}/The-Racer`, text: "<p>drama</p>" });
  assert.deepEqual(log, [slugless, `${slugless}/The-Racer`]);
  for (const init of inits) {
    assert.equal(init?.credentials, "omit");
    assert.equal(init?.cache, "no-store");
    assert.equal(init?.redirect, "manual");
    assert.equal(init?.referrerPolicy, "no-referrer");
    assert.equal(init?.method, "GET");
  }
});

test("a second redirect, and one to another origin, are refused before the other address is asked", async () => {
  const twice = tracker();
  const a = "https://www.dramabox.com/drama/1";
  const chain = network({ [a]: { to: `${a}/x` }, [`${a}/x`]: { to: `${a}/y` }, [`${a}/y`]: html("never") }, twice);
  await assert.rejects(siteNetwork({ fetch: chain.fetchFn, redirects: twice }).readPage(a), {
    name: "SiteNetError",
    message: "www.dramabox.com redirected more than once; not followed",
  });
  assert.deepEqual(chain.log, [a, `${a}/x`]);
  const off = tracker();
  const away = network({ [a]: { to: "https://dramabox.com/drama/1" }, "https://dramabox.com/drama/1": html("never") }, off);
  await assert.rejects(siteNetwork({ fetch: away.fetchFn, redirects: off }).readPage(a), {
    name: "SiteNetError",
    message: "www.dramabox.com redirected to another site (dramabox.com); not followed",
  });
  assert.deepEqual(away.log, [a]); // the other origin never asked
  const down = tracker();
  const http = network({ [a]: { to: "http://www.dramabox.com/drama/1" } }, down);
  await assert.rejects(siteNetwork({ fetch: http.fetchFn, redirects: down }).fetchMedia(a, "*/*"), SiteNetError);
  assert.deepEqual(http.log, [a]);
});

test("under a test map, an origin it does not name is never requested and the answer names the real origin", async () => {
  const map = originMap({ "https://www.dramabox.com": "http://127.0.0.1:9/", "https://hwvideoseo.dramaboxdb.com": "http://127.0.0.1:9" });
  assert.equal(routeUrl("https://www.dramabox.com/es/drama/1?x=1#f", map), "http://127.0.0.1:9/es/drama/1?x=1");
  assert.equal(unrouteUrl("http://127.0.0.1:9/es/drama/1/s", "https://www.dramabox.com/es/drama/1", map), "https://www.dramabox.com/es/drama/1/s");
  assert.throws(() => routeUrl("https://netshort.com/episode/x", map), { message: "netshort.com is not in the test origin map; nothing was requested" });
  const { fetchFn, log } = network({ "http://127.0.0.1:9/es/drama/1": html("ok") }, null);
  const net = siteNetwork({ fetch: fetchFn, redirects: null, siteBaseUrls: { "https://www.dramabox.com": "http://127.0.0.1:9" } });
  assert.deepEqual(await net.readPage("https://www.dramabox.com/es/drama/1"), { status: 200, url: "https://www.dramabox.com/es/drama/1", text: "ok" });
  await assert.rejects(net.readPage("https://netshort.com/episode/x"), SiteNetError);
  assert.deepEqual(log, ["http://127.0.0.1:9/es/drama/1"]);
  assert.deepEqual(routeUrl("https://x/y", originMap(null)), "https://x/y"); // no map: the address itself
});

test("a page address that is not one plain path is never requested, whatever made it", async () => {
  // Chrome reads `\` as `/` and resolves dot segments, a server may decode `%2F` and `%5C`: such an
  // address would be another page of the site than the one built (`/server_api/honey`, …)
  const { fetchFn, log } = network({ "https://www.dramabox.com/page": html("ok") }, null);
  const net = siteNetwork({ fetch: fetchFn, redirects: null });
  for (const path of [
    "/drama/41000102010/..\\..\\server_api\\honey",
    "/drama/41000102010/..",
    "/drama/41000102010/./x",
    "/drama/41000102010/%2e%2e",
    "/drama/41000102010/.%2E/x",
    "/drama/41000102010/..%2F..%2Fserver_api%2Fhoney",
    "/video/1_x%5c..%5c..%5cserver_api/2_Episode-1",
    // a C0 control, a space or DEL: Chrome trims them from the end of an address and drops a tab
    // anywhere — `/drama/41000102010/..\x01` is `/drama/` to it, `/es/…/..\x1b` `/es/drama/`
    "/drama/41000102010/..\x01",
    "/es/drama/41000102010/..\x1b",
    "/drama/41000102010/.\x00",
    "/drama/41000102010/..\x1f",
    "/drama/41000102010/.. ",
    "/drama/41000102010/..\x7f",
    "/drama/41000102010/x\ty",
    "/video/41000102010_..\x01/901576099_Episode-50",
  ]) {
    await assert.rejects(net.readPage(`https://www.dramabox.com${path}`), { name: "SiteNetError", message: /is not one plain path; nothing was requested$/ }, path);
  }
  assert.deepEqual(log, []);
  assert.equal((await net.readPage("https://www.dramabox.com/page")).status, 200);
  assert.deepEqual(log, ["https://www.dramabox.com/page"]);
});

test("a page is asked only when Chrome would ask its path as written: the same bytes, whatever Chrome escapes", () => {
  // the check behind the plain rule: Chrome's own parse (`new URL`) of the address must name the
  // path built — a trimmed control, a dropped tab, a resolved dot segment, a `\` read as `/` all
  // change it; Chrome's escapes (`"` → `%22`, `|` → `%7C`, `é` → `%C3%A9`, a lone surrogate →
  // `%EF%BF%BD`) and an escape in either case do not
  const origin = "https://www.dramabox.com";
  for (const path of [
    "/drama/41000102010/Some-Drama",
    "/es/drama/42000036865/Prices-Fell-a-Millionfold-5000$-Made-Me-the-Richest-Man",
    "/drama/1/x\"y|z^w`v{u}",
    "/drama/1/x'y",
    "/drama/1/é",
    "/drama/1/%C3%A9",
    "/drama/1/%c3%a9",
    "/drama/1/x%2",
    "/drama/1/%",
    `/drama/1/x${String.fromCharCode(0xd800)}y`,
    "/drama/1/a..b",
    "/drama/1/x?y=..",
    "/drama/1/x#..",
    "",
  ]) {
    assert.equal(pathAsWritten(`${origin}${path}`), true, path);
  }
  assert.equal(pathAsWritten("https://netshort.com/th/episode/เสนชยบรรจบรก-2103011204543942658"), true);
  for (const path of [
    "/drama/41000102010/..\x01",
    "/es/drama/41000102010/..\x1b",
    "/drama/41000102010/.\x00",
    "/drama/41000102010/.. ",
    "/drama/41000102010/x\ty",
    "/drama/41000102010/x\ny",
    "/drama/41000102010/..",
    "/drama/41000102010/.",
    "/drama/41000102010/%2e%2E",
    "/drama/41000102010/..\\..\\server_api\\honey",
    "/drama/41000102010/..?x",
  ]) {
    assert.equal(pathAsWritten(`${origin}${path}`), false, path);
  }
  assert.equal(pathAsWritten("https://[::1/drama/1"), false); // no address Chrome reads
});

test("a page's error status is an answer; a cut page, a page too large and a network failure are errors that name the host", async () => {
  const a = "https://netshort.com/episode/x-1";
  const { fetchFn } = network(
    {
      [a]: html("<title>Just a moment...</title>", 503),
      [`${a}/cut`]: () =>
        new Response(
          new ReadableStream({
            start(controller) {
              controller.enqueue(new TextEncoder().encode("<html>"));
              controller.error(new TypeError("network error"));
            },
          }),
        ),
    },
    null,
  );
  const net = siteNetwork({ fetch: fetchFn, redirects: null });
  assert.deepEqual(await net.readPage(a), { status: 503, url: a, text: "<title>Just a moment...</title>" });
  await assert.rejects(net.readPage(`${a}/cut`), { name: "SiteNetError", message: /^the page from netshort\.com was cut short: / });
  await assert.rejects(net.readPage(`${a}/gone`), { name: "SiteNetError", message: /^could not read the page from netshort\.com: / });
  await assert.rejects(net.fetchMedia(`${a}/gone`, "*/*"), { name: "SiteNetError", message: /^could not reach netshort\.com: / });
});

test("the listing reads ONE page after the list-page pause; a refusal is a site's stop, anything else a discovery error", async () => {
  const of = ref(DB_LINK);
  /** @type {number[]} */
  const sleeps = [];
  const options = { rng: { uniform: (/** @type {number} */ low) => low }, sleep: async (/** @type {number} */ s) => void sleeps.push(s), pageDelayS: 0.8 };
  /** @param {PageAnswer | Error} answer */
  const once = (answer) => {
    /** @type {string[]} */
    const read = [];
    return {
      read,
      net: /** @type {import("../src/app/sitediscovery.js").SiteNet} */ ({
        async readPage(url) {
          read.push(url);
          if (answer instanceof Error) throw answer;
          return answer;
        },
        async fetchMedia() {
          throw new Error("no media while listing");
        },
      }),
    };
  };
  const good = once({ status: 200, url: DB_LINK, text: page("dramabox/dramabox_drama_page.html") });
  const series = await discoverSite(of, { ...options, net: good.net });
  assert.equal(series.seriesId, "dramabox:42000026799");
  assert.deepEqual(good.read, [DB_LINK]);
  assert.deepEqual(sleeps, [0.8]);
  const limited = once({ status: 429, url: DB_LINK, text: "" });
  await assert.rejects(discoverSite(of, { ...options, net: limited.net }), (error) => error instanceof SiteRateLimitedError && error instanceof RateLimitedError && error.site === "DramaBox");
  const interstitial = once({ status: 200, url: "x", text: page("netshort/crafted_interstitial.html") });
  await assert.rejects(discoverSite(ref(NS_LINK), { ...options, net: interstitial.net }), (error) => error instanceof SiteBlockedError && error.site === "NetShort");
  const unreachable = once(new SiteNetError("could not read the page from www.dramabox.com: timed out"));
  await assert.rejects(discoverSite(of, { ...options, net: unreachable.net }), {
    name: "DiscoveryError",
    message: "could not read DramaBox's drama page: could not read the page from www.dramabox.com: timed out",
  });
  const missing = once({ status: 404, url: DB_LINK, text: "" });
  await assert.rejects(discoverSite(of, { ...options, net: missing.net }), { message: "DramaBox answered HTTP 404 for the drama page" });
  const other = once({ status: 200, url: DB_LINK, text: page("dramabox/crafted_id_mismatch.html") });
  await assert.rejects(discoverSite(of, { ...options, net: other.net }), (error) => error instanceof DiscoveryError && /another drama's/.test(error.message));
  await assert.rejects(discoverSite({ kind: "series", seriesId: "7699393770256782354", episodeHint: null, sourceUrl: "" }, options), DiscoveryError);
});
