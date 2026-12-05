// @ts-check
// 5.1.0, DramaBox and NetShort (free episodes only): the pure adapters of `src/lib/sites/` over the
// first-hand fixtures and the crafted ones (`DramaFetch/tests/fixtures/sites/`, `crafted.json`),
// THE gate every media candidate passes, the refusal rule for a page, the redaction, the small
// readers, and the model helpers that keep a site's drama apart from TikTok's (`dramabox:<id>`,
// `[dramabox-<id>]`) — the same rules `tests/test_sites.py` proves in Python; the parity tests
// (`tests/test_extension_parity.py`) run both over the same inputs. Pure: no network, no clock.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { NO_PLAY_ADDRESS, SKIP_NO_ID, SKIP_NO_NUMBER, catalogWarnings, makeEpisode, skipsLocked } from "../src/lib/catalog.js";
import { cooldownMessage, makeCooldown, parseCooldown } from "../src/lib/cooldown.js";
import { TIKTOK_SITE, folderTag, seriesKey, siteIdOf, siteOf } from "../src/lib/messages.js";
import { seriesFolder } from "../src/lib/naming.js";
import { lockedResult, reportLine, seriesReport, stoppedResult } from "../src/lib/report.js";
import {
  EXPIRY_MARGIN_S,
  GATE_EXPIRED,
  GATE_EXPIRES_SOON,
  GATE_FOREIGN_HOST,
  GATE_LOCKED,
  GATE_NO_EXPIRY,
  GATE_NO_URL,
  GATE_NOT_HTTPS,
  GATE_NOT_OWN_RECORD,
  SOURCE_LIST,
  SOURCE_NONE,
  SOURCE_RECORD,
  SiteListingError,
  checkMedia,
  countOf,
  endpointOf,
  episodeTitle,
  hostPermissions,
  httpsOn,
  idText,
  lockedMessage,
  msSeconds,
  queryValue,
  redactData,
  redactQuery,
  redactSigned,
  redactText,
  refusal,
  urlHost,
  wholeSeconds,
} from "../src/lib/sites/base.js";
import * as dramabox from "../src/lib/sites/dramabox.js";
import * as netshort from "../src/lib/sites/netshort.js";
import { SITES, parseSiteUrl, siteLinkProblem, siteOfSeries, sourceName, withScheme } from "../src/lib/sites/index.js";
import { UnsupportedUrlError, parseInput, parseSeriesList, seriesRefFromUrl } from "../src/lib/urls.js";

/** @typedef {import("../src/lib/catalog.js").Episode} Episode */
/** @typedef {import("../src/lib/catalog.js").Series} Series */
/** @typedef {import("../src/lib/sites/base.js").EpisodeMedia} EpisodeMedia */
/** @typedef {import("../src/lib/urls.js").SeriesRef} SeriesRef */

/** @param {string} name @returns {string} */
const page = (name) => readFileSync(new URL(`../../tests/fixtures/sites/${name}`, import.meta.url), "utf8");
/** @type {{site: string, file: string, proves: string, expect: Record<string, unknown>}[]} */
const CRAFTED = JSON.parse(page("crafted.json"));
const DB_LINK = "https://www.dramabox.com/es/drama/42000026799/The-Racer-I-Should-Hate";
const NS_LINK = "https://netshort.com/full-episodes/full-throttle-with-my-rival-2103011204422307841";
const DB_ID = "42000026799";
const NS_ID = "2103011204422307841";
/** The drama page's addresses expire at 1796508000 (2026-12-05T22:00Z): 30 h after this. */
const DB_NOW = 1796400000;
/** The episode-1 voucher expires at 1797511800, episode 2's at 1797406952. */
const NS_NOW = 1797000000;
/** @type {Record<string, import("../src/lib/sites/base.js").Site>} */
const BY_KEY = { dramabox: dramabox.SITE, netshort: netshort.SITE };

/** @param {string} link @returns {SeriesRef} */
function ref(link) {
  const found = parseSiteUrl(link);
  assert.ok(found !== null, link);
  return found;
}

/**
 * @param {string} site
 * @param {SeriesRef} of
 * @param {string} name
 * @param {number} [status]
 */
const answer = (site, of, name, status = 200) => ({ status, url: /** @type {import("../src/lib/sites/base.js").Site} */ (BY_KEY[site]).listingUrl(of), text: page(name) });

/** @returns {Series} */
function dbSeries(name = "dramabox/dramabox_drama_page.html", link = DB_LINK) {
  const of = ref(link);
  return dramabox.parseListing(of, answer("dramabox", of, name));
}

/** @returns {Series} */
function nsSeries(name = "netshort/episode_ep1.html") {
  const of = ref(NS_LINK);
  return netshort.parseListing(of, answer("netshort", of, name));
}

/**
 * @param {Series} series
 * @param {"free" | "locked" | "guessed"} which
 */
function numbers(series, which) {
  if (which === "free") return series.episodes.filter((e) => e.access === "free").map((e) => e.number);
  if (which === "guessed") return series.episodes.filter((e) => e.guessedLock).map((e) => e.number);
  return series.episodes.filter((e) => e.access === "locked").map((e) => e.number);
}

/** @param {Series} series @param {number} number @returns {Episode} */
function episodeOf(series, number) {
  const found = series.episodes.find((e) => e.number === number);
  assert.ok(found !== undefined, `episode ${number}`);
  return found;
}

// --------------------------------------------------------------------------- series ids, folders

test("a site's drama has a series id of its own, a folder of its own; TikTok's are unchanged", () => {
  assert.equal(seriesKey("dramabox", DB_ID), "dramabox:42000026799");
  assert.equal(seriesKey(TIKTOK_SITE, "7699393770256782354"), "7699393770256782354");
  assert.equal(siteOf(`netshort:${NS_ID}`), "netshort");
  assert.equal(siteOf("7699393770256782354"), TIKTOK_SITE);
  assert.equal(siteIdOf(`netshort:${NS_ID}`), NS_ID);
  assert.equal(siteIdOf("7699393770256782354"), "7699393770256782354");
  // the folder: no colon (Windows), and a NetShort id never meets the same digits on TikTok
  assert.equal(folderTag("dramabox:42000026799"), "dramabox-42000026799");
  assert.equal(folderTag(NS_ID), NS_ID);
  assert.notEqual(folderTag(`netshort:${NS_ID}`), NS_ID);
  assert.equal(seriesFolder("The Racer I Should Hate", "dramabox:42000026799"), "The Racer I Should Hate [dramabox-42000026799]");
  assert.equal(seriesFolder("Full Throttle", `netshort:${NS_ID}`), `Full Throttle [netshort-${NS_ID}]`);
  assert.equal(seriesFolder("Paid Love Story", "7699393770256782388"), "Paid Love Story [7699393770256782388]");
  assert.equal(sourceName("dramabox:1"), "DramaBox");
  assert.equal(sourceName("netshort:1"), "NetShort");
  assert.equal(sourceName("7699393770256782354"), "TikTok");
  assert.equal(siteOfSeries("7699393770256782354"), null);
  assert.equal(siteOfSeries("evil:1"), null);
});

test("no site episode is ever asked for when locked, Also ask for locked episodes or not", () => {
  const episode = (/** @type {string} */ seriesId, /** @type {Record<string, unknown>} */ fields = {}) =>
    makeEpisode({ number: 1, itemId: "1", title: "t", seriesId, ...fields });
  const locked = episode("dramabox:1", { access: "locked", lockHints: ["unlock=false"] });
  const tiktok = episode("7699393770256782354", { access: "locked", lockHints: ["isLocked=True"] });
  assert.ok(skipsLocked(locked, false) && skipsLocked(locked, true));
  assert.ok(skipsLocked(tiktok, false));
  assert.ok(!skipsLocked(tiktok, true)); // TikTok's includeLocked only asks
  assert.ok(!skipsLocked(episode("dramabox:1"), false));
  // a stop never makes a site's locked episode anything but its locked row
  const stopped = stoppedResult(locked, "failed-rate-limited", "x", { state: /** @type {never} */ ({ episodes: {} }), exists: () => false, includeLocked: true });
  assert.equal(stopped.status, "skipped-locked");
  assert.equal(stopped.message, "looks locked: unlock=false — watch it in the DramaBox app");
  assert.equal(lockedResult(tiktok).message, "looks locked: isLocked=True");
});

test("the sites' hosts are the extension's host permissions, each once", () => {
  assert.deepEqual(hostPermissions(dramabox.SITE), [
    "https://www.dramabox.com/*",
    "https://hwvideoseo.dramaboxdb.com/*",
    "https://thwztvideo.dramaboxdb.com/*",
    "https://thwztchapter.dramaboxdb.com/*",
  ]);
  assert.deepEqual(hostPermissions(netshort.SITE), [
    "https://netshort.com/*",
    "https://cfcdn.netshort.com/*",
    "https://awscover.netshort.com/*",
  ]);
  assert.deepEqual(Object.keys(SITES), ["dramabox", "netshort"]);
  assert.deepEqual(new Set(Object.values(SITES).map((site) => site.mediaKind)), new Set(["mp4"]));
});

// --------------------------------------------------------------------------- links

const DBX = "dramabox:42000026799";
const NSX = `netshort:${NS_ID}`;
const RACER = "The-Racer-I-Should-Hate";
const THROTTLE = "full-throttle-with-my-rival";

test("a site's links name its drama: the locale and the name in the address kept, the episode as a hint", () => {
  /** @type {[string, string, string, string, number | null][]} */
  const table = [
    [DB_LINK, DBX, "es", RACER, null],
    [`https://dramabox.com/drama/42000026799/${RACER}/`, DBX, "", RACER, null],
    ["www.dramabox.com/es/drama/42000026799", DBX, "es", "", null],
    ["https://www.dramabox.com/zhHans/drama/42000026799?utm=x#top", DBX, "zhHans", "", null],
    [`https://www.dramabox.com/es/video/42000026799_${RACER}/701576084_Episode-9`, DBX, "es", RACER, 9],
    [`https://www.dramaboxdb.com/es/movie/42000026799/${RACER}`, DBX, "es", "", null],
    ["https://www.dramaboxdb.com/es/ep/42000026799_the-racer/701576076_Episode-1", DBX, "es", "", 1],
    ["HTTPS://WWW.DRAMABOX.COM/ES/DRAMA/42000026799/X", DBX, "ES", "X", null],
    [NS_LINK, NSX, "", THROTTLE, null],
    [`${NS_LINK}/page/2`, NSX, "", THROTTLE, null],
    [`https://netshort.com/episode/${THROTTLE}-${NS_ID}-ep-2`, NSX, "", THROTTLE, 2],
    ["web.netshort.com/es/episode/a-fondo-con-mi-enemigo-2103011204468445186", "netshort:2103011204468445186", "es", "a-fondo-con-mi-enemigo", null],
  ];
  for (const [link, seriesId, locale, slug, hint] of table) {
    const found = ref(link);
    assert.deepEqual([found.seriesId, found.locale, found.slug, found.episodeHint], [seriesId, locale, slug, hint], link);
    assert.deepEqual(parseInput(link), found, link); // the box, the hand-over and the CLI read it the same way
  }
});

test("no other text is a site's drama: bare ids stay TikTok's, two links on a line and a hidden address are refused", () => {
  for (const text of [
    NS_ID,
    DB_ID,
    `${DB_LINK} ${NS_LINK}`,
    `${DB_LINK},${NS_LINK}`,
    `${DB_LINK}?next=https://netshort.com/episode/x-${NS_ID}`,
    `${NS_LINK}#https://www.tiktok.com/shortdrama/episode/7699393770256782354/1`,
    "https://www.dramabox.com/es/",
    "https://www.dramabox.com/drama/The-Racer-I-Should-Hate",
    "https://netshort.com/full-episodes/full-throttle-with-my-rival-210301120442230784",
    `https://www.netshort.com/full-episodes/full-throttle-with-my-rival-${NS_ID}`,
    "https://www.reelshort.com/movie/the-heirs-secret-6a631d4b7f6e39aad1061157",
    "https://www.goodshort.com/drama/31000636935",
    "https://www.moboreels.com/episode/shaking-up-the-family-1234",
    "https://dramabox.com.evil.example/drama/42000026799",
  ]) {
    assert.equal(parseSiteUrl(text), null, text);
  }
  const bare = parseInput(NS_ID);
  assert.ok(bare.kind === "series" && bare.seriesId === NS_ID && siteOf(bare.seriesId) === TIKTOK_SITE);
});

test("an address on a site's host that names no drama says what is expected; a paste of both sites queues both", () => {
  assert.throws(() => parseInput("https://www.dramabox.com/es/"), (error) => error instanceof UnsupportedUrlError && /^Not a DramaBox drama link: .*Expected/.test(error.message));
  assert.throws(() => parseInput("netshort.com/drama/romance"), (error) => error instanceof UnsupportedUrlError && /^Not a NetShort drama link: .*full-episodes/.test(error.message));
  assert.equal(siteLinkProblem("https://example.com/drama/1"), null);
  assert.equal(withScheme("netshort.com/x"), "https://netshort.com/x");
  assert.equal(withScheme("example.com/x"), "example.com/x");
  const list = parseSeriesList(`${DB_LINK}\nhttps://www.tiktok.com/shortdrama/episode/7699393770256782354/1\n${NS_LINK}\n${DB_LINK}`);
  assert.deepEqual(
    list.refs.map((found) => found.seriesId),
    [DBX, "7699393770256782354", NSX],
  );
  assert.deepEqual(list.notes, [`duplicate: ${DBX}`]);
  assert.deepEqual(list.errors, []);
});

test("a link whose name would lead off the drama's page is no drama link; the sites' own names, any script or sign, stay links", () => {
  // put into the page address DramaFetch reads, each name would make it another path of the site:
  // Chrome reads `\` as `/` and resolves dot segments (`..`, `%2e%2e`), a server may decode `%2F`
  // and `%5C` first — DramaBox's bot trap `/server_api/honey`, a locked episode's page, NetShort's
  // `/full-episodes/` list
  for (const link of [
    "https://www.dramabox.com/drama/41000102010/..\\..\\server_api\\honey",
    "https://www.dramabox.com/drama/41000102010/..\\..\\video\\41000102010_X\\901576099_Episode-50",
    "https://www.dramabox.com/drama/41000102010/..",
    "https://www.dramabox.com/drama/41000102010/.",
    "https://www.dramabox.com/es/drama/41000102010/%2e%2e",
    "https://www.dramabox.com/drama/41000102010/.%2E",
    "https://www.dramabox.com/drama/41000102010/..%2F..%2Fserver_api%2Fhoney",
    "https://www.dramabox.com/drama/41000102010/..%5c..%5cserver_api%5choney",
    "https://www.dramabox.com/video/41000102010_../701576084_Episode-9",
    "https://www.dramaboxdb.com/movie/41000102010/..\\x",
    `https://netshort.com/episode/x\\..\\..\\full-episodes\\full-throttle-with-my-rival-${NS_ID}`,
    `https://netshort.com/episode/x%2F..%2F..%2Ffull-episodes%2Fx-${NS_ID}`,
    `https://netshort.com/es/episode/%2e%2e%2ffull-episodes%2fx-${NS_ID}-ep-2`,
    // a name holding a C0 control (or DEL): Chrome trims a C0 control from the end of an address,
    // so `..` + U+0001 is `..` to it — the drama page of `…/41000102010/..\x01` would be `/drama/`
    "https://www.dramabox.com/drama/41000102010/..\x01",
    "https://www.dramabox.com/drama/41000102010/..\x00",
    "https://www.dramabox.com/es/drama/41000102010/..\x1b",
    "https://www.dramabox.com/es/drama/41000102010/..\x08",
    "https://www.dramabox.com/drama/41000102010/.\x00",
    "https://www.dramabox.com/drama/41000102010/..\x7f",
    "https://www.dramabox.com/video/41000102010_..\x01/901576099_Episode-50",
    `https://netshort.com/episode/..\x01-${NS_ID}`,
  ]) {
    assert.equal(parseSiteUrl(link), null, link);
    assert.throws(() => parseInput(link), (error) => error instanceof UnsupportedUrlError && /^Not a (DramaBox|NetShort) drama link: /.test(error.message), link);
    const box = parseSeriesList(link);
    assert.deepEqual([box.refs.length, box.errors.length], [0, 1], link); // the box queues nothing
  }
  for (const [link, slug] of [
    ["https://www.dramabox.com/es/drama/42000036865/Prices-Fell-a-Millionfold-5000$-Made-Me-the-Richest-Man", "Prices-Fell-a-Millionfold-5000$-Made-Me-the-Richest-Man"],
    ["https://netshort.com/th/episode/เสนชยบรรจบรก-2103011204543942658", "เสนชยบรรจบรก"],
    ["https://netshort.com/ja/episode/%E5%AE%BF%E6%95%B5-2103011204481028098", "%E5%AE%BF%E6%95%B5"],
    ["https://www.dramabox.com/drama/42000026799/a..b", "a..b"],
    ["https://www.dramabox.com/drama/42000026799/.x", ".x"],
    ["https://www.dramabox.com/drama/42000026799/x%20y", "x%20y"],
  ]) {
    const found = ref(/** @type {string} */ (link));
    assert.equal(found.slug, slug, link);
  }
});

test("a tab on a site's drama or episode page is that drama — the test copy's server mapped back to the site", () => {
  const found = seriesRefFromUrl(`https://www.dramabox.com/es/video/42000026799_${RACER}/701576084_Episode-9?x=1`);
  assert.equal(found?.seriesId, DBX);
  assert.equal(found?.sourceUrl, `https://www.dramabox.com/es/video/42000026799_${RACER}/701576084_Episode-9`);
  assert.equal(seriesRefFromUrl("https://www.dramabox.com/es/"), null);
  const bases = { "https://www.dramabox.com": "http://127.0.0.1:9", "https://netshort.com": "http://127.0.0.1:9" };
  assert.equal(seriesRefFromUrl(`http://127.0.0.1:9/episode/${THROTTLE}-${NS_ID}-ep-2`, "http://127.0.0.1:8", bases)?.seriesId, NSX);
  assert.equal(seriesRefFromUrl(`http://127.0.0.1:9/es/drama/42000026799/${RACER}`, "http://127.0.0.1:8", bases)?.sourceUrl, DB_LINK);
  assert.equal(seriesRefFromUrl(`http://127.0.0.1:9/es/drama/42000026799/${RACER}`, "http://127.0.0.1:8"), null); // no map: no site
});

test("the listing reads the one page the rules name: never a dramaboxdb.com page, never NetShort's list", () => {
  assert.equal(dramabox.listingUrl(ref(DB_LINK)), DB_LINK);
  assert.equal(dramabox.listingUrl(ref("https://www.dramaboxdb.com/es/movie/42000026799/x")), "https://www.dramabox.com/es/drama/42000026799");
  assert.equal(dramabox.listingUrl(ref("https://dramabox.com/drama/42000026799")), "https://www.dramabox.com/drama/42000026799");
  assert.equal(netshort.listingUrl(ref(NS_LINK)), `https://netshort.com/episode/${THROTTLE}-${NS_ID}`);
  assert.equal(
    netshort.listingUrl(ref("https://web.netshort.com/es/episode/a-fondo-con-mi-enemigo-2103011204468445186-ep-3")),
    "https://netshort.com/es/episode/a-fondo-con-mi-enemigo-2103011204468445186",
  );
  assert.equal(netshort.episodePageUrl(ref(NS_LINK), 1), `https://netshort.com/episode/${THROTTLE}-${NS_ID}`);
  assert.equal(netshort.episodePageUrl(ref(NS_LINK), 7), `https://netshort.com/episode/${THROTTLE}-${NS_ID}-ep-7`);
});

// --------------------------------------------------------------------------- DramaBox's listing

test("DramaBox lists the owner's drama from its page: three free, three locked, the original covers", () => {
  const series = dbSeries();
  assert.equal(series.seriesId, DBX);
  assert.equal(series.name, "The Racer I Should Hate");
  assert.equal(series.totalHint, 48);
  assert.deepEqual(numbers(series, "free"), [1, 2, 9]);
  assert.deepEqual(numbers(series, "locked"), [10, 11, 48]);
  assert.deepEqual(numbers(series, "guessed"), []);
  const first = episodeOf(series, 1);
  assert.equal(first.itemId, "701576076");
  assert.equal(first.title, "Episode 1");
  assert.equal(first.durationS, 150); // 149680 ms, half up
  assert.deepEqual(first.lockHints, []);
  assert.deepEqual(episodeOf(series, 10).lockHints, ["unlock=false"]);
  // the original JPEG: the @w=100&h=135 resize suffix is no access
  assert.equal(first.coverUrl, "https://thwztvideo.dramaboxdb.com/67/9x9/99x7/997x6/99762000024/701576076_1/701576076.mp4.jpg");
  assert.equal(first.sitePageUrl, "https://www.dramabox.com/es/video/42000026799_The-Racer-I-Should-Hate/701576076_Episode-1");
  assert.equal(first.seriesName, "The Racer I Should Hate");
  assert.equal(series.itemsReceived, 6); // the trimmed fixture: 6 entries of DramaBox's 48
  assert.deepEqual(series.missingNumbers, [3, 4, 5, 6, 7, 8, ...Array.from({ length: 36 }, (_, i) => i + 12)]);
  assert.deepEqual(series.warnings, [
    "episodes 3-8 missing (gap)",
    "episodes 12-47 missing (gap)",
    "DramaBox announces 48 episodes, 6 listed",
    "3 episodes look locked",
  ]);
  assert.equal(series.listing?.endpoint, DB_LINK);
  assert.deepEqual(series.listing?.pages.map((p) => [p.kind, p.numbers, p.items, p.hasMore]), [["embedded", [1, 2, 9, 10, 11, 48], 6, false]]);
});

test("DramaBox's stale pages list the same drama; a page of another book or kind is refused", () => {
  assert.deepEqual(numbers(dbSeries("dramabox/dramabox_drama_page_stale_near_expiry.html"), "free"), [1, 2, 9]);
  const expired = dbSeries("dramabox/dramabox_drama_page_stale_expired.html", "https://www.dramabox.com/es/drama/41000122697/Not-My-Plan-100-My-Husband-Material");
  assert.equal(expired.name, "Not My Plan, 100% My Husband Material");
  assert.equal(expired.totalHint, 74);
  assert.deepEqual(numbers(expired, "locked"), [10, 11, 74]);
  assert.throws(() => dbSeries("dramabox/dramabox_drama_page_stale_expired.html"), (error) => error instanceof SiteListingError && /another drama's/.test(error.message));
  assert.throws(() => dbSeries("dramabox/dramaboxdb_movie_page.html"), /another page than the drama's/);
  assert.throws(() => dbSeries("dramabox/dramabox_episode_page.html"), /another page than the drama's \('\/video\/\[bookId\]\/\[chapterId\]'\)/);
  assert.throws(() => dramabox.parseListing(ref(DB_LINK), { status: 200, url: DB_LINK, text: "<html>nothing</html>" }), /no episode list/);
});

test("DramaBox's oddities are said; a guessed lock says why; a whole list counts against DramaBox's count", () => {
  const odd = dbSeries("dramabox/crafted_oddities.html");
  assert.deepEqual(odd.warnings.slice(0, 2), [
    "DramaBox serves book 42000026799 for this link; its source book is 41000000001",
    "episode 2: DramaBox writes its number as 005",
  ]);
  assert.ok(odd.warnings.includes("duplicate episode number 9: item 701579999 left out (listed later), item 701576084 kept"));
  assert.ok(odd.warnings.includes("DramaBox listed 1 item DramaFetch could not read (no id)"));
  assert.ok(odd.warnings.includes("DramaBox listed 1 item DramaFetch could not read (no episode number)"));
  assert.deepEqual(odd.skippedItems?.map((item) => item.reason), [SKIP_NO_NUMBER, SKIP_NO_ID]);
  assert.equal(episodeOf(odd, 9).itemId, "701576084"); // the first listed keeps the number
  const guessed = dbSeries("dramabox/crafted_foreign_host_missing_flag.html");
  assert.deepEqual(episodeOf(guessed, 1).lockHints, ["play address not on hwvideoseo.dramaboxdb.com"]);
  assert.deepEqual(episodeOf(guessed, 9).lockHints, ["unlock unknown"]);
  assert.equal(dramabox.NO_URL_HINT, NO_PLAY_ADDRESS);
  // the two lists DramaBox served whole, rebuilt into the drama page: nothing missing, no count warning
  for (const name of ["dramabox/dramabox_drama_flags.json", "dramabox/dramabox_long_drama_flags.json"]) {
    const flags = JSON.parse(page(name));
    const template = page("dramabox/dramabox_drama_page.html");
    const match = /(<script id="__NEXT_DATA__"[^>]*>)([\s\S]*?)(<\/script>)/.exec(template);
    assert.ok(match !== null);
    const data = JSON.parse(/** @type {string} */ (match[2]));
    const props = data.props.pageProps;
    props.bookInfo.bookId = props.sourceBookId = flags.bookId;
    props.bookInfo.chapterCount = flags.chapterCount;
    props.chapterList = flags.entries.map((/** @type {Record<string, unknown>} */ entry) => ({
      id: entry["id"],
      index: entry["index"],
      indexStr: entry["indexStr"],
      unlock: entry["unlock"],
      ...(entry["has_mp4"] ? { mp4: `https://hwvideoseo.dramaboxdb.com/x/${entry["id"]}.mp4?Expires=1796508000&Signature=REDACTED&Key-Pair-Id=REDACTED` } : {}),
      duration: entry["duration"],
    }));
    const html = template.slice(0, match.index + /** @type {string} */ (match[1]).length) + JSON.stringify(data) + template.slice(match.index + match[0].length - "</script>".length);
    const of = ref(`https://www.dramabox.com/drama/${flags.bookId}`);
    const series = dramabox.parseListing(of, { status: 200, url: dramabox.listingUrl(of), text: html });
    assert.equal(series.episodes.length, flags.chapterCount, name);
    assert.equal(series.totalHint, flags.chapterCount);
    assert.deepEqual(numbers(series, "free"), [1, 2, 3, 4, 5, 6, 7, 8, 9]);
    assert.deepEqual(series.missingNumbers, []);
    assert.deepEqual(series.warnings, [`${flags.chapterCount - 9} episodes look locked`]);
  }
});

// --------------------------------------------------------------------------- NetShort's listing

test("NetShort lists the owner's drama from its player page as the reference reads it; only episode 1's record", () => {
  const expected = JSON.parse(page("netshort/expected.json"))["episode_ep1.html"];
  const series = nsSeries();
  assert.equal(series.seriesId, NSX);
  assert.equal(series.name, "Full Throttle with My Rival");
  assert.equal(series.totalHint, 52);
  assert.deepEqual(numbers(series, "free"), expected.free_numbers);
  assert.deepEqual(numbers(series, "locked"), expected.locked_numbers);
  series.episodes.forEach((episode, index) => {
    const reference = expected.episodes[index];
    assert.equal(episode.number, reference.number);
    assert.equal(episode.itemId, reference.episode_id);
    assert.equal(episode.coverUrl, reference.cover);
    assert.equal(episode.sitePageUrl, `https://netshort.com${reference.page_path}`);
  });
  const first = episodeOf(series, 1);
  assert.equal(first.durationS, 234); // "234.382": only episode 1's record comes with this page
  assert.equal(/** @type {Record<string, Record<string, unknown>>} */ (first.raw)["record"]?.["episodeNo"], 1);
  for (const number of [2, 9, 10, 11, 52]) assert.equal(episodeOf(series, number).raw?.["record"], null);
  assert.deepEqual(episodeOf(series, 10).lockHints, ["isLock=true"]);
  assert.equal(series.itemsReceived, 6);
  assert.deepEqual(series.warnings.slice(-2), ["NetShort announces 52 episodes, 6 listed", "3 episodes look locked"]);
  // episode 2's own page read as the listing: its record is episode 2's, so episode 1 has none
  const second = nsSeries("netshort/episode_ep2.html");
  assert.deepEqual(numbers(second, "free"), [1, 2, 9]);
  assert.ok(second.episodes.every((episode) => episode.raw?.["record"] === null));
  // the /full-episodes/ list: 20 a page, no lock flag — no episode list DramaFetch reads
  assert.throws(() => nsSeries("netshort/full_episodes_page1.html"), /no episode list/);
});

test("the crafted lists decide every access as the rules say; a locked episode is never a candidate", () => {
  for (const item of CRAFTED.filter((entry) => "locked" in entry.expect)) {
    const site = /** @type {import("../src/lib/sites/base.js").Site} */ (BY_KEY[item.site]);
    const of = ref(item.site === "dramabox" ? DB_LINK : NS_LINK);
    const series = site.parseListing(of, answer(item.site, of, item.file));
    assert.deepEqual(numbers(series, "free"), item.expect["free"], item.file);
    assert.deepEqual(numbers(series, "locked"), item.expect["locked"], item.file);
    assert.deepEqual(numbers(series, "guessed"), item.expect["guessed"] ?? [], item.file);
    if ("items_received" in item.expect) assert.equal(series.itemsReceived, item.expect["items_received"]);
    if ("own_pages" in item.expect) {
      // each free episode's own page, as the site writes its address
      const own = series.episodes.filter((e) => e.access === "free").map((e) => site.recordUrl(e));
      assert.deepEqual(own, item.expect["own_pages"], item.file);
    }
    for (const episode of series.episodes) {
      if (episode.access === "locked") assert.deepEqual(site.parseEpisode(episode, null).candidates, [], `${item.file} ${episode.number}`);
    }
  }
});

test("a page of another drama is refused; a delisted NetShort drama has nothing free and says so", () => {
  for (const item of CRAFTED.filter((entry) => "error" in entry.expect)) {
    const site = /** @type {import("../src/lib/sites/base.js").Site} */ (BY_KEY[item.site]);
    const of = ref(item.site === "dramabox" ? DB_LINK : NS_LINK);
    assert.equal(siteIdOf(of.seriesId), item.expect["link_id"]);
    assert.throws(() => site.parseListing(of, answer(item.site, of, item.file)), new RegExp(String(item.expect["error"])));
  }
  const delisted = nsSeries("netshort/crafted_delisted.html");
  assert.deepEqual(numbers(delisted, "free"), []);
  assert.deepEqual(episodeOf(delisted, 1).lockHints, ["isDelisted=true"]);
  assert.equal(delisted.warnings[0], "NetShort lists this drama as delisted: none of its episodes can be downloaded");
  const flags = nsSeries("netshort/crafted_flags.html");
  assert.deepEqual(episodeOf(flags, 1).lockHints, ["isLock=true"]);
  assert.equal(episodeOf(flags, 1).guessedLock, false);
  assert.deepEqual(episodeOf(flags, 2).lockHints, ["isLock unknown"]);
  assert.equal(episodeOf(flags, 2).guessedLock, true);
});

test("the flight data is read as JSON rows across pushes and UTF-8-counted text rows, never run", () => {
  const rows = netshort.flightRows(page("netshort/episode_ep1.html"));
  const ids = rows.map(([id]) => id);
  assert.ok(ids.includes("6") && ids.includes("37"));
  assert.ok(/** @type {string} */ (new Map(rows).get("55")).startsWith('T{"@context"')); // the JSON-LD text row
  const payload = "é".repeat(3);
  const stream = `0:["a"]\n1:T${new TextEncoder().encode(payload).length.toString(16)},${payload}2:{"k":1}\n`;
  const pushes = [stream.slice(0, 5), stream.slice(5, 12), stream.slice(12)]
    .map((part) => `<script>self.__next_f.push(${JSON.stringify([1, part])})</script>`)
    .join("");
  assert.deepEqual(netshort.flightRows(pushes), [["0", '["a"]'], ["1", `T${payload}`], ["2", '{"k":1}']]);
  assert.deepEqual(netshort.jsonRows(pushes), [["a"], { k: 1 }]);
  // a length that cuts a character: the character is left out, as Python's "ignore" does
  assert.deepEqual(netshort.flightRows(`<script>self.__next_f.push(${JSON.stringify([1, "1:T3,ééx"])})</script>`), [["1", "Té"]]);
  // nothing is ever run: an expression is not JSON
  assert.deepEqual(netshort.flightRows("<script>self.__next_f.push([1, alert(1)])</script>"), []);
  // the joined page reads the same
  const joined = netshort.joinedPage(page("netshort/episode_ep1.html"));
  assert.deepEqual(netshort.pageData(joined), netshort.pageData(page("netshort/episode_ep1.html")));
  assert.equal((joined.match(/<script>self\.__next_f\.push/g) ?? []).length, 1);
});

// -------------------------------------------------------------------------- an episode's own record

test("DramaBox takes a free episode's address from its list entry, then from its own page — never a neighbour's", () => {
  const series = dbSeries();
  const first = episodeOf(series, 1);
  const listed = dramabox.parseEpisode(first, null);
  assert.equal(listed.source, SOURCE_LIST);
  assert.equal(listed.access, "free");
  assert.equal(listed.candidates.length, 1);
  const [candidate] = listed.candidates;
  assert.equal(candidate?.expiresAt, 1796508000);
  assert.deepEqual([candidate?.recordId, candidate?.recordNumber], ["701576076", 1]);
  const own = dramabox.parseEpisode(first, { status: 200, url: String(first.sitePageUrl), text: page("dramabox/dramabox_episode_page.html") });
  assert.equal(own.source, SOURCE_RECORD);
  assert.equal(own.problem, null);
  assert.deepEqual(own.candidates.map((c) => c.url), [candidate?.url]);
  const other = dramabox.parseEpisode(episodeOf(series, 2), { status: 200, url: "x", text: page("dramabox/dramabox_episode_page.html") });
  assert.equal(other.problem, "DramaBox's page for episode 2 is another one's");
  assert.deepEqual(other.candidates, []);
  const locked = dramabox.parseEpisode(first, { status: 200, url: "x", text: page("dramabox/crafted_episode_page_locked.html") });
  assert.equal(locked.access, "locked");
  assert.deepEqual(locked.hints, ["unlock=false"]);
  assert.deepEqual(locked.candidates, []);
});

test("each identity and flag check holds on its own: a non-bool flag, another drama's chunk list, another episode's record or index", () => {
  // each would be missed by a change made the same way in both front ends (`tests/test_sites.py`)
  const mp4 = "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=s";
  for (const unlock of [1, "true", "True", [true], { x: true }]) {
    assert.deepEqual(dramabox.entryAccess({ unlock, mp4 }), ["locked", ["unlock unknown"], true], JSON.stringify(unlock));
  }
  assert.equal(dramabox.entryAccess({ unlock: true, mp4 })[0], "free");
  // another drama's chunk list, which locks episode 1, is no flag of this drama's
  const other = JSON.stringify([1, '99:{"shortPlayId":"2100000000000000099","episodeChunkList":[{"name":"1 - 30","data":[{"episodeNo":1,"isLock":true}]}]}\n']);
  const withOther = page("netshort/episode_ep1.html").replace("</body>", `<script>self.__next_f.push(${other})</script></body>`);
  const of = ref(NS_LINK);
  assert.equal(episodeOf(netshort.parseListing(of, { status: 200, url: netshort.listingUrl(of), text: withOther }), 1).access, "free");
  const second = episodeOf(nsSeries(), 2);
  /** @param {string} name @param {string} from @param {string} to */
  const edited = (name, from, to) => {
    const text = page(name);
    assert.ok(text.includes(from), from);
    return text.replaceAll(from, to);
  };
  // episode 1's record on a page that says it plays episode 2; episode 2's own record on a page that says it plays episode 3
  for (const text of [
    edited("netshort/episode_ep1.html", '\\"initialPlayEpisodeIndex\\":1', '\\"initialPlayEpisodeIndex\\":2'),
    edited("netshort/episode_ep2.html", '\\"initialPlayEpisodeIndex\\":2', '\\"initialPlayEpisodeIndex\\":3'),
  ]) {
    const media = netshort.parseEpisode(second, { status: 200, url: String(second.sitePageUrl), text });
    assert.deepEqual([media.problem, media.candidates], ["NetShort's page for episode 2 is another one's", []]);
  }
  const own = netshort.parseEpisode(second, { status: 200, url: String(second.sitePageUrl), text: page("netshort/episode_ep2.html") });
  assert.deepEqual([own.problem, own.candidates.length], [null, 1]); // the same page as served: its record
});

test("NetShort takes an episode's voucher from its own page only", () => {
  const series = nsSeries();
  const first = episodeOf(series, 1);
  const second = episodeOf(series, 2);
  const [voucher] = netshort.parseEpisode(first, null).candidates; // the player page carried episode 1's record
  assert.equal(voucher?.expiresAt, 1797511800);
  assert.equal(voucher?.recordNumber, 1);
  assert.deepEqual(netshort.parseEpisode(second, null), {
    access: "free",
    hints: [],
    candidates: [],
    coverUrl: second.coverUrl,
    durationS: null,
    source: SOURCE_NONE,
    problem: null,
  });
  const ep2 = { status: 200, url: String(second.sitePageUrl), text: page("netshort/episode_ep2.html") };
  const own = netshort.parseEpisode(second, ep2);
  assert.equal(own.candidates.length, 1);
  assert.equal(own.candidates[0]?.expiresAt, 1797406952);
  assert.deepEqual([own.candidates[0]?.recordId, own.candidates[0]?.recordNumber], ["2105841006964252676", 2]);
  assert.equal(own.durationS, 154);
  assert.equal(own.source, SOURCE_RECORD);
  assert.equal(netshort.parseEpisode(episodeOf(series, 9), ep2).problem, "NetShort's page for episode 9 is another one's");
  // a neighbour's record is never an episode's own
  const neighbour = nsSeries("netshort/crafted_neighbour_record.html");
  const one = episodeOf(neighbour, 1);
  assert.equal(one.raw?.["record"], null);
  assert.deepEqual(checkMedia(netshort.SITE, one, netshort.parseEpisode(one, null), NS_NOW), { urls: [], reason: GATE_NO_URL, refresh: true });
});

// --------------------------------------------------------------------------- the gate

const CDN = "hwvideoseo.dramaboxdb.com";
const VIDEO = `https://${CDN}/1/701576078.mp4?Expires=1&Signature=s&Key-Pair-Id=k`;
const SOON = DB_NOW + EXPIRY_MARGIN_S - 1;

/** @param {string} seriesId @returns {Episode} */
const freeEpisode = (seriesId = "dramabox:42000026799") => makeEpisode({ number: 3, itemId: "701576078", title: "Episode 3", seriesId, access: "free" });

/**
 * @param {string} url
 * @param {{expires?: number | null, recordId?: string, recordNumber?: number, source?: string, access?: string, problem?: string | null}} [options]
 * @returns {EpisodeMedia}
 */
function media(url, options = {}) {
  const expires = options.expires === undefined ? DB_NOW + 3600 : options.expires;
  return {
    access: options.access ?? "free",
    hints: [],
    candidates: [{ url, expiresAt: expires, recordId: options.recordId ?? "701576078", recordNumber: options.recordNumber ?? 3 }],
    coverUrl: null,
    durationS: null,
    source: options.source ?? SOURCE_NONE,
    problem: options.problem ?? null,
  };
}

test("the gate lets through only a fresh https address of the episode's own record", () => {
  /** @type {[EpisodeMedia, string | null, boolean][]} */
  const table = [
    [media(VIDEO), null, false],
    [media(VIDEO.replace("https", "http")), GATE_NOT_HTTPS, false],
    [media(VIDEO.replace(CDN, "evil.example")), GATE_FOREIGN_HOST, false],
    [media(VIDEO.replace(CDN, `${CDN}:8443`)), GATE_FOREIGN_HOST, false],
    [media(VIDEO.replace("https://", "https://user@")), GATE_FOREIGN_HOST, false],
    [media(VIDEO, { recordId: "701576077" }), GATE_NOT_OWN_RECORD, false], // a neighbour's
    [media(VIDEO, { recordNumber: 2 }), GATE_NOT_OWN_RECORD, false],
    [media(VIDEO, { expires: null }), GATE_NO_EXPIRY, true],
    [media(VIDEO, { expires: null, source: SOURCE_RECORD }), GATE_NO_EXPIRY, false],
    [media(VIDEO, { expires: DB_NOW }), GATE_EXPIRED, true],
    [media(VIDEO, { expires: SOON }), GATE_EXPIRES_SOON, true],
    [media(VIDEO, { expires: SOON, source: SOURCE_RECORD }), GATE_EXPIRES_SOON, true],
    [media(VIDEO, { expires: DB_NOW + EXPIRY_MARGIN_S }), null, false],
    [{ ...media(VIDEO), candidates: [], source: SOURCE_LIST }, GATE_NO_URL, true],
    [{ ...media(VIDEO), candidates: [], source: SOURCE_RECORD }, GATE_NO_URL, false],
    [media(VIDEO, { access: "locked" }), GATE_LOCKED, false], // a lock in the record wins
    [media(VIDEO, { problem: "not its own" }), "not its own", false],
  ];
  for (const [item, reason, refresh] of table) {
    const check = checkMedia(dramabox.SITE, freeEpisode(), item, DB_NOW);
    assert.equal(check.reason, reason, JSON.stringify(item.candidates));
    assert.equal(check.refresh, refresh, JSON.stringify(item.candidates));
    assert.deepEqual(check.urls, reason === null ? [item.candidates[0]?.url] : []);
  }
  // a lock in the list wins over an address the record gives
  const locked = makeEpisode({ number: 3, itemId: "701576078", title: "Episode 3", seriesId: DBX, access: "locked", lockHints: ["unlock=false"] });
  assert.equal(checkMedia(dramabox.SITE, locked, media(VIDEO), DB_NOW).reason, GATE_LOCKED);
});

test("the gate keeps the order, skips what it refuses, and a site's address is no other site's", () => {
  const item = media(VIDEO);
  item.candidates = [
    { url: VIDEO.replace("https", "http"), expiresAt: DB_NOW + 3600, recordId: "701576078", recordNumber: 3 },
    { url: VIDEO, expiresAt: DB_NOW + 3600, recordId: "701576078", recordNumber: 3 },
    { url: VIDEO, expiresAt: DB_NOW + 3600, recordId: "701576078", recordNumber: 3 },
  ];
  assert.deepEqual(checkMedia(dramabox.SITE, freeEpisode(), item, DB_NOW).urls, [VIDEO]);
  const voucher = "https://cfcdn.netshort.com/x?auth_key=1-a-0-b";
  assert.deepEqual(checkMedia(netshort.SITE, freeEpisode("netshort:1"), media(voucher), DB_NOW).urls, [voucher]);
  assert.equal(checkMedia(netshort.SITE, freeEpisode("netshort:1"), media(VIDEO), DB_NOW).reason, GATE_FOREIGN_HOST);
});

test("the crafted records meet the gate as the index says", () => {
  for (const item of CRAFTED.filter((entry) => "gate" in entry.expect)) {
    const site = /** @type {import("../src/lib/sites/base.js").Site} */ (BY_KEY[item.site]);
    const of = ref(item.site === "dramabox" ? DB_LINK : NS_LINK);
    const now = item.site === "dramabox" ? DB_NOW : NS_NOW;
    let episode;
    let found;
    if (item.file.includes("episode_page")) {
      episode = episodeOf(dbSeries(), Number(item.expect["episode"]));
      found = site.parseEpisode(episode, { status: 200, url: String(episode.sitePageUrl), text: page(item.file) });
    } else {
      const series = site.parseListing(of, answer(item.site, of, item.file));
      episode = episodeOf(series, Number(item.expect["episode"]));
      found = site.parseEpisode(episode, null);
    }
    const check = checkMedia(site, episode, found, now);
    assert.deepEqual([check.urls, check.reason, check.refresh], [[], item.expect["gate"], item.expect["refresh"]], item.file);
  }
});

// --------------------------------------------------------------------------- refusals

test("a refusal is a stop: 429, 403, NetShort's 503, CloudFront's block page, a captcha, Cloudflare's interstitial", () => {
  /** @type {[string, number, string, boolean][]} */
  const table = [
    ["dramabox", 429, "", true],
    ["netshort", 429, "", true],
    ["dramabox", 403, "", false],
    ["netshort", 403, "", false],
    ["netshort", 503, "", false],
    ["dramabox", 200, page("dramabox/crafted_block_page.html"), false],
    ["dramabox", 405, "<html>AwsWafIntegration captcha</html>", false],
    ["netshort", 200, page("netshort/crafted_interstitial.html"), false],
    ["netshort", 503, page("netshort/crafted_interstitial.html"), false],
  ];
  for (const [key, status, text, rateLimited] of table) {
    const site = /** @type {import("../src/lib/sites/base.js").Site} */ (BY_KEY[key]);
    const found = refusal(site, { status, url: "https://x/", text });
    assert.ok(found !== null, `${key} ${status}`);
    assert.equal(found.rateLimited, rateLimited);
    assert.ok(found.message.startsWith(site.name) && found.message.includes("30-60 minutes"), found.message);
  }
  assert.equal(refusal(dramabox.SITE, { status: 429, url: "x", text: "" })?.message, "DramaBox is rate-limiting this address (HTTP 429): wait 30-60 minutes before trying again");
  assert.equal(refusal(netshort.SITE, { status: 503, url: "x", text: "" })?.message, "NetShort refused the page (HTTP 503): wait 30-60 minutes before trying again");
});

test("an ordinary page is no refusal — Cloudflare's passive script included —, nor a marker inside a page that holds the drama", () => {
  for (const [key, name] of [
    ["dramabox", "dramabox/dramabox_drama_page.html"],
    ["dramabox", "dramabox/dramabox_episode_page.html"],
    ["netshort", "netshort/episode_ep1.html"],
    ["netshort", "netshort/episode_ep2.html"],
    ["netshort", "netshort/full_episodes_page1.html"],
  ]) {
    const text = page(/** @type {string} */ (name));
    const site = /** @type {import("../src/lib/sites/base.js").Site} */ (BY_KEY[/** @type {string} */ (key)]);
    assert.equal(refusal(site, { status: 200, url: "https://x/", text }), null, name);
    if (key === "netshort") assert.ok(text.includes("challenge-platform"));
  }
  const marked = page("dramabox/dramabox_drama_page.html").replace("At university", "A captcha. Request blocked. At university");
  assert.equal(refusal(dramabox.SITE, { status: 200, url: DB_LINK, text: marked }), null);
  assert.equal(refusal(dramabox.SITE, { status: 404, url: DB_LINK, text: "not found" }), null);
});

// ------------------------------------------------------------------------- redaction, small readers

test("a signed address is redacted to what a dump may keep", () => {
  assert.equal(
    dramabox.redactUrl("https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=S3CR3T&Key-Pair-Id=K3Y"),
    "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=REDACTED&Key-Pair-Id=REDACTED",
  );
  assert.equal(
    netshort.redactUrl("https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-S3CR3T-0-H4SH&br=947&eid=E1D&mime_type=video_mp4&new=N3W#frag"),
    "https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-REDACTED&br=947&eid=REDACTED&mime_type=video_mp4&new=REDACTED#REDACTED",
  );
  assert.equal(redactQuery("https://h/p?x=1&y=&z", []), "https://h/p?x=REDACTED&y=&z");
  assert.equal(redactQuery("https://h/p#x", []), "https://h/p#REDACTED");
  // an address's own rule in a page, beyond the signed keys: a media address keeps its site's
  // public keys only (a new key is REDACTED), any other address nothing
  assert.equal(redactText(netshort.SITE, "https://cfcdn.netshort.com/o?a=0&new=N3W&br=947"), "https://cfcdn.netshort.com/o?a=0&new=REDACTED&br=947");
  assert.equal(redactText(dramabox.SITE, "x https://h/p?q=1&amp;w=2 y"), "x https://h/p?q=REDACTED&amp;w=REDACTED y");
});

test("the redaction fails closed: a signed value is blanked whatever the address's spelling, in a page and in a report", () => {
  const tail = "/67/x.mp4?Expires=1797511800&Signature=S3CR3T&Key-Pair-Id=K3Y";
  for (const text of [
    '{"u":"https:\\/\\/hwvideoseo.dramaboxdb.com\\/67\\/x.mp4?Expires=1797511800\\u0026Signature=S3CR3T\\u0026Key-Pair-Id=K3Y"}',
    `<a href="HTTPS://hwvideoseo.dramaboxdb.com${tail}">`,
    `<video src="//hwvideoseo.dramaboxdb.com${tail}">`,
    `<video src="Https://hwvideoseo.dramaboxdb.com${tail.replaceAll("&", "&amp;")}">`,
    '<img src="/_next/image?url=https%3A%2F%2Fhwvideoseo.dramaboxdb.com%2F67%2Fx.mp4%3FExpires%3D1797511800%26Signature%3DS3CR3T%26Key-Pair-Id%3DK3Y&w=64">',
    "Expires=1797511800&signature=S3CR3T&KEY-PAIR-ID=K3Y&Policy=S3CR3T",
    "?a=0&auth_key=1797511800-S3CR3T-0-H4SH&eid=S3CR3T&l=S3CR3T&rc=S3CR3T&br=947",
    "Signature=S3CR3T",
  ]) {
    for (const site of [dramabox.SITE, netshort.SITE]) {
      const cleaned = redactText(site, text);
      assert.ok(!/S3CR3T|K3Y|H4SH/.test(cleaned), cleaned);
    }
    if (text.includes("x.mp4?Expires")) assert.ok(redactText(dramabox.SITE, text).includes("Expires=1797511800"), text);
    if (text.includes("auth_key")) assert.ok(redactText(netshort.SITE, text).includes("auth_key=1797511800-REDACTED&eid=REDACTED&l=REDACTED&rc=REDACTED&br=947"));
  }
  // a report's entry: the spellings the gate takes (an upper-case scheme, a leading space) keep
  // their expiry and no signed value — nor does any other spelling
  for (const mp4 of [`HTTPS://hwvideoseo.dramaboxdb.com${tail}`, ` https://hwvideoseo.dramaboxdb.com${tail}`, `//hwvideoseo.dramaboxdb.com${tail}`, "Expires=1797511800&Signature=S3CR3T&Key-Pair-Id=K3Y", `see https://hwvideoseo.dramaboxdb.com${tail}`]) {
    const entry = { id: "701576076", index: 0, unlock: true, mp4 };
    const kept = JSON.stringify(redactData(dramabox.SITE, { chapterList: [entry] }));
    assert.ok(!/S3CR3T|K3Y/.test(kept), kept);
    if (dramabox.entryAccess(entry)[0] === "free") assert.ok(kept.includes("Expires=1797511800"), kept);
  }
  assert.equal(redactSigned("a=1&AUTH_KEY=17-x%26Sig%3Dy"), "a=1&AUTH_KEY=17-REDACTED%26Sig%3DREDACTED");
});

test("no spelling of a separator or of `=` that `SEPARATOR` and `EQUALS` list lets a signed value through — `;`, an HTML entity, JSON's and JavaScript's escapes, percent-encoded once or twice —, nor does a public value the media rule keeps whole", () => {
  for (const text of [
    '<a href="https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800;Signature=S3CR3T;Key-Pair-Id=K3Y">',
    '"https://hwvideoseo.dramaboxdb.com/67/x.mp4\\u003fSignature=S3CR3T\\u0026Key-Pair-Id=K3Y\\u0026Expires=1797511800"',
    "see https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800&#38;Signature=S3CR3T&#x26;Key-Pair-Id=K3Y",
    "x.mp4\\x3fSignature=S3CR3T\\x26Key-Pair-Id=K3Y x%3BSignature%3DS3CR3T x%2526Key-Pair-Id%253DK3Y",
    "x?Signature\\u003dS3CR3T&Key-Pair-Id&#61;K3Y&Policy&#x3D;S3CR3T&sig\\x3dS3CR3T",
  ]) {
    for (const site of [dramabox.SITE, netshort.SITE]) {
      for (const cleaned of [redactText(site, text), JSON.stringify(redactData(site, { v: text }))]) assert.ok(!/S3CR3T|K3Y/.test(cleaned), cleaned);
    }
  }
  for (const value of [
    "https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800;Signature=S3CR3T",
    "https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800%26Signature%3DS3CR3T",
    "see https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800&#38;Signature=S3CR3T",
    "https://cfcdn.netshort.com/o?a=0&br=947;eid=S3CR3T",
  ]) {
    const site = value.includes("netshort") ? netshort.SITE : dramabox.SITE;
    const kept = String(/** @type {Record<string, unknown>} */ (redactData(site, { mp4: value }))["mp4"]);
    assert.ok(!kept.includes("S3CR3T"), kept);
    assert.ok(kept.includes("Expires=1797511800") || kept.includes("br=947"), kept);
  }
  // an address off the video host: every query value blanked, a signed key written inside one with
  // no plain `=` of its own too (the redaction after the address rule)
  for (const value of ["https://h/p?x%26Signature%3DS3CR3T", "https://h/p?Expires%3D1%26Signature%3DS3CR3T"]) {
    for (const site of [dramabox.SITE, netshort.SITE]) {
      const kept = String(/** @type {Record<string, unknown>} */ (redactData(site, { v: value }))["v"]);
      assert.ok(!kept.includes("S3CR3T"), kept);
      assert.ok(kept.startsWith("https://h/p?"), kept);
    }
  }
});

test("the small readers read what Python reads", () => {
  assert.equal(episodeTitle(7), "Episode 7");
  assert.deepEqual(["701576076", 701576076, "a b", true, 1.5, "", "x".repeat(65)].map(idText), ["701576076", "701576076", null, null, null, null, null]);
  assert.deepEqual([0, 3, 3.0, 3.5, -1, true, "3", 2 ** 53].map(countOf), [0, 3, 3, null, null, null, null, null]);
  assert.deepEqual(["234.382", "153.534", 2.5, "1e3", "0x10", -1, null].map(wholeSeconds), [234, 154, 3, null, null, null, null]);
  assert.deepEqual([149680, 191446, 500, 499, "1000"].map(msSeconds), [150, 191, 1, 0, null]);
  // what JSON can hold that Python reads otherwise: an integer past every float (Infinity here) is
  // no duration and no id; a whole number written 1.0 is the id 1, as in Python
  const huge = JSON.parse(`1${"0".repeat(400)}`);
  assert.deepEqual([huge, -huge, 86400, 86401, 2 ** 53].map(wholeSeconds), [null, null, 86400, null, null]);
  assert.deepEqual([JSON.parse("1.0"), -0, 3.0, 1e15, 2 ** 53, huge].map(idText), ["1", "0", "3", "1000000000000000", null, null]);
  assert.deepEqual([huge].map(countOf), [null]);
  assert.equal(queryValue("https://h/p?a=1&Expires=2&Expires=3", "Expires"), "2");
  assert.equal(queryValue("https://h/p?Expires", "Expires"), null);
  assert.equal(endpointOf("https://h/p?q=1#f"), "https://h/p");
  assert.ok(httpsOn("https://cfcdn.netshort.com/x", netshort.MEDIA_HOSTS));
  assert.ok(httpsOn("HTTPS://CFCDN.NETSHORT.COM:443/x", netshort.MEDIA_HOSTS));
  assert.ok(!httpsOn("https://cfcdn.netshort.com.evil/x", netshort.MEDIA_HOSTS));
  assert.ok(!httpsOn("https://cfcdn.netshort.com:x/x", netshort.MEDIA_HOSTS)); // a port Python cannot read
  assert.ok(!httpsOn(null, netshort.MEDIA_HOSTS));
  assert.equal(urlHost("https://User@WWW.DramaBox.com:8443/x?y"), "www.dramabox.com");
  assert.equal(urlHost("not an address"), "unknown host");
  assert.equal(dramabox.expiresOf("https://h/x?Expires=1796508000"), 1796508000);
  assert.equal(dramabox.expiresOf("https://h/x?Expires=soon"), null);
  assert.equal(netshort.expiresOf("https://h/x?auth_key=1797511800-a-0-b"), 1797511800);
  assert.equal(netshort.expiresOf("https://h/x?auth_key=-a"), null);
});

test("a locked episode says what to do and, under Also ask for locked episodes, that nothing is asked", () => {
  const locked = makeEpisode({ number: 10, itemId: "1", title: "Episode 10", seriesId: "dramabox:1", lockHints: ["unlock=false"], access: "locked" });
  assert.equal(lockedMessage(dramabox.SITE, locked), "looks locked: unlock=false — watch it in the DramaBox app");
  assert.equal(
    lockedMessage(dramabox.SITE, locked, { includeLocked: true }),
    "looks locked: unlock=false — watch it in the DramaBox app; DramaFetch never asks DramaBox for a locked episode",
  );
  const guessed = makeEpisode({ number: 10, itemId: "1", title: "Episode 10", seriesId: "netshort:1", lockHints: ["isLock unknown"], access: "locked", guessedLock: true });
  assert.equal(lockedMessage(netshort.SITE, guessed), "looks locked: isLock unknown");
  assert.equal(lockedResult(locked).message, "looks locked: unlock=false — watch it in the DramaBox app");
});

// ------------------------------------------------------------------- whose list, whose refusal

test("the report line and the warnings name whose list it is; a site's locked episodes get no recheck advice", () => {
  const series = dbSeries();
  const done = series.episodes
    .filter((episode) => episode.access === "free")
    .map((episode) => ({ episode, status: /** @type {const} */ ("done"), path: `/d/${episode.number}.mp4`, message: "saved" }));
  const locked = series.episodes.filter((episode) => episode.access === "locked").map((episode) => lockedResult(episode));
  const report = seriesReport(series, [...done, ...locked]);
  assert.equal(reportLine(report), "incomplete: 3 of 48 — 3 locked (10, 11, 48); episodes 3-8, 12-47 missing from DramaBox's list");
  const skipped = { ...report, skippedComplete: true, onDisk: 3, checkedAgoS: 60 };
  assert.equal(reportLine(skipped), "complete, nothing to do: 3 episodes already on disk, 3 locked (10, 11, 48) (checked 1 min ago)");
  assert.match(reportLine({ ...skipped, seriesId: "7699393770256782354" }), / — unlocked more in the TikTok app since\? --recheck looks again$/);
  const guessed = { ...report, guessedLocked: 1, guessedLockedNumbers: [9], gaps: [] };
  assert.match(reportLine(guessed), /1 free episode not asked for \(9\): DramaBox's list made it look locked/);
  const uncertain = { ...report, gaps: [], uncertain: true, otherItems: 1, totalHint: 7, listed: 6 };
  assert.match(reportLine(uncertain), /DramaBox's list may be incomplete: DramaBox counts 7 episodes, 6 listed and 1 other item/);
  const early = { ...report, endedEarly: true, lastListed: 48, gaps: [49] };
  assert.match(reportLine(early), /DramaBox's list ended early: episode 49 not received/);
  assert.deepEqual(catalogWarnings([], 3, { source: "NetShort", skipped: [{ reason: SKIP_NO_ID, itemId: null }] }), [
    "NetShort listed 1 item DramaFetch could not read (no id)",
    "NetShort announces 3 episodes, 0 listed",
  ]);
});

test("a site's refusal is one cooldown that names the site and keeps every site waiting; TikTok's reads as before", () => {
  const now = 1_800_000_000;
  const { cooldown, record } = makeCooldown("DramaBox refused the page (HTTP 403)", "discovery", { now, site: "DramaBox" });
  assert.equal(cooldown.site, "DramaBox");
  assert.equal(record["site"], "DramaBox");
  assert.match(cooldownMessage(cooldown, { now }), /^DramaBox refused a request at \d{2}:\d{2} \(DramaBox refused the page \(HTTP 403\)\); DramaFetch waits until \d{2}:\d{2} \(30 min left\) before contacting any site again — /);
  assert.deepEqual(parseCooldown(record), cooldown);
  const tiktok = makeCooldown("rate limited", "browser", { now });
  assert.equal(Object.hasOwn(tiktok.record, "site"), false); // TikTok's record as before
  assert.match(cooldownMessage(tiktok.cooldown, { now }), /^TikTok refused a request .* before contacting TikTok again — /);
  // a stored site name is kept to letters and digits
  assert.equal(parseCooldown({ until: now, reason: "r", source: "dramabox", site: "Drama<b>Box!" })?.site, "DramabBox");
  assert.equal(parseCooldown({ until: now, reason: "r", source: "dramabox", site: "!!" })?.site, null);
});
