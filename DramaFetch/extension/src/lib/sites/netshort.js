// @ts-check
/**
 * NetShort (netshort.com), free episodes only: the pure adapter (5.1.0), a port of
 * `sites/netshort.py` function by function, parity-tested. Pure: no `chrome.*`, no DOM, no network.
 *
 * The facts, verified first-hand on 2026-12-04 as an anonymous visitor (see `netshort.py`): the
 * drama's player page `https://netshort.com[/<locale>]/episode/<slug>-<id>` (episode 1; the owner's
 * `/full-episodes/<slug>-<id>` link is an SEO list of 20 a page without any lock flag, never read) is
 * a Next.js App Router page whose data is flight data — `self.__next_f.push([1, "…"])` literals
 * whose strings, joined, are rows `<hex id>:<payload>\n` (a text row `<id>:T<hex UTF-8 length>,<text>`
 * has no newline) —, read with `JSON.parse`, never run. The row holding `shortPlayDetailVo` carries
 * the drama (`shortPlayId` — the link's 19-digit id; each locale is its own edition —,
 * `shortPlayName`, `language` with `languageDetail[language].value2` the episode count,
 * `isDelisted`, and `videoEpisodeInfos`, one `{episodeId, episodeNo, isLock, episodeCover}` per
 * episode, no address); beside it `initialCurrentEpisodeInfo` is the page's own episode's record
 * (`episodeNo`, `isLock`, `duration`, `episodeCover` and `playVoucher`, its one signed MP4 address on
 * `cfcdn.netshort.com`, whose `auth_key`'s first `-` field is its expiry). Another row repeats every
 * lock flag in `episodeChunkList[].data[]`; the JSON-LD names `numberOfEpisodes` and, for the page's
 * episode, `isAccessibleForFree`. Episode N ≥ 2 has its own page `…-ep-<N>`: the same list, and ITS
 * record. The covers are WebP on `awscover.netshort.com`.
 *
 * Never read or requested: a locked episode's page or address, the `/full-episodes/` pages, the
 * site's encrypted XHR, `subtitleList` (signed WebVTT), another drama's record. JavaScript lists an
 * object's integer-like keys first, so the search for the objects holding a key walks them in that
 * order where Python walks document order: the pages hold no such key among the objects searched.
 */

import { isDict, makeEpisode } from "../catalog.js";
import { PY_SPACE, caseless, pyStrip, seriesKey, siteIdOf } from "../messages.js";
import {
  MEDIA_KIND_MP4,
  SOURCE_LIST,
  SOURCE_NONE,
  SOURCE_RECORD,
  SiteListingError,
  TAIL,
  countOf,
  endpointOf,
  episodeTitle,
  httpsOn,
  idText,
  listingSeries,
  plainLink,
  pyGet,
  queryValue,
  redactQuery,
  skippedNoId,
  skippedNoNumber,
  textOf,
  wholeSeconds,
} from "./base.js";

/**
 * @typedef {import("./base.js").Site} Site
 * @typedef {import("./base.js").PageAnswer} PageAnswer
 * @typedef {import("./base.js").EpisodeMedia} EpisodeMedia
 * @typedef {import("./base.js").MediaCandidate} MediaCandidate
 * @typedef {import("../catalog.js").Episode} Episode
 * @typedef {import("../catalog.js").Series} Series
 * @typedef {import("../catalog.js").SkippedItem} SkippedItem
 * @typedef {import("../urls.js").SeriesRef} SeriesRef
 */

export const KEY = "netshort";
export const NAME = "NetShort";
export const ORIGIN = "https://netshort.com";
/**
 * The hosts whose links it accepts, those of its pages (`web.netshort.com` is the same app;
 * every page is read on netshort.com, the only one ever asked).
 */
export const PAGE_HOSTS = Object.freeze(["netshort.com", "web.netshort.com"]);
export const LINK_HOSTS = PAGE_HOSTS;
/** The only host a video comes from, and the only one a cover comes from. */
export const MEDIA_HOSTS = Object.freeze(["cfcdn.netshort.com"]);
export const COVER_HOSTS = Object.freeze(["awscover.netshort.com"]);
/** The query key of a voucher that names its expiry (its first `-` field, Unix seconds). */
export const AUTH_KEY = "auth_key";
/**
 * The lock hints: the site's lock flag, a delisted drama, a JSON-LD that says the page's episode is
 * not free, and flags that say nothing usable (a guessed lock).
 */
export const LOCKED_HINT = "isLock=true";
export const DELISTED_HINT = "isDelisted=true";
export const NOT_FREE_HINT = "isAccessibleForFree=false";
export const UNKNOWN_HINT = "isLock unknown";
/**
 * Page statuses (besides 429) that are a refusal, and the words of Cloudflare's interstitial — never
 * `challenge-platform` alone, the passive script of every ordinary page; looked for only in a page
 * without the drama's data (`shortPlayDetailVo`).
 */
export const REFUSAL_STATUSES = Object.freeze([403, 503]);
export const REFUSAL_MARKERS = Object.freeze([
  "_cf_chl_opt",
  "cf-chl",
  "just a moment...",
  "attention required! | cloudflare",
  "verify you are human",
]);
export const DATA_MARKER = "shortPlayDetailVo";
/**
 * What a dump keeps of a voucher's query: the plain parameters the first-hand fixtures kept
 * (`auth_key` keeps its expiry only; `eid`, `l`, `rc` and anything new are `REDACTED`).
 */
export const PUBLIC_QUERY_KEYS = Object.freeze([
  "a",
  "br",
  "bt",
  "cd",
  "ch",
  "cr",
  "cs",
  "cv",
  "dr",
  "ds",
  "er",
  "lr",
  "mime_type",
  "net",
  "pl",
  "qs",
  "vl",
  "vr",
]);
export const LINK_EXAMPLE = "https://netshort.com/full-episodes/<name>-<id> (or an episode's …/episode/<name>-<id> link)";
export const NO_DATA_MESSAGE = `${NAME}'s page holds no episode list DramaFetch can read`;
export const DELISTED_WARNING = `${NAME} lists this drama as delisted: none of its episodes can be downloaded`;

// The patterns of netshort.py: the link written lower-case and matched against `caseless(text)`
// (Python's re.IGNORECASE; the locale and the slug read back from the text as pasted), the page's
// own patterns case-sensitive. Python's `\s` is `[${PY_SPACE}]`, its `\b` a Unicode word boundary.
const URL_RE = new RegExp(
  String.raw`^https?://(?:web\.)?netshort\.com(?:/(?<locale>[a-z]{2}))?/(?:full-episodes|episode)` +
    String.raw`/(?<slug>[^/?#${PY_SPACE}]+?)-(?<id>[0-9]{19})(?:-ep-(?<n>[0-9]{1,4}))?(?:/page/[0-9]{1,4})?${TAIL}`,
  "du",
);
const PUSH_RE = new RegExp(String.raw`self\.__next_f\.push\((\[[\s\S]*?\])\)[${PY_SPACE}]*</script>`, "gu");
const WORD = String.raw`[\p{L}\p{N}_]`;
/** A whole push element, `<script>` to `</script>` (for {@link joinedPage}). */
const PUSH_ELEMENT_SOURCE = String.raw`<script(?!${WORD})[^>]*>[${PY_SPACE}]*self\.__next_f\.push\((\[[\s\S]*?\])\)[${PY_SPACE}]*</script>`;
const ROW_HEAD_RE = /([0-9a-f]+):/y;
const TEXT_ROW_RE = /T([0-9a-f]+),/y;
const JSONLD_RE = new RegExp(
  String.raw`<script(?!${WORD})[^>]*(?<!${WORD})type=["']application/ld\+json["'][^>]*>(?<json>[\s\S]*?)</script>`,
  "gu",
);
/** How deep the search for an object holding a key goes into a row. */
const MAX_DEPTH = 64;

/**
 * The drama a NetShort link names, or null (`netshort.parse_url`): `https://(web.)netshort.com
 * [/<locale>]/(full-episodes|episode)/<slug>-<19-digit id>[-ep-<n>][/page/<n>]` — each locale is its
 * own edition with its own id, so the prefix is kept; `n` is kept as the hint. A link that is not
 * plain (`base.plainLink`: a `\`, an escaped `.`, `/` or `\`, a C0 control, a space or DEL, a dot
 * segment — its name would make the page read another path of the site) is no drama link.
 * @param {string} text
 * @returns {SeriesRef | null}
 */
export function parseUrl(text) {
  const candidate = pyStrip(text);
  const match = URL_RE.exec(caseless(candidate));
  if (match === null) return null;
  const group = (/** @type {string} */ name) => {
    const span = match.indices?.groups?.[name];
    return span ? candidate.slice(span[0], span[1]) : "";
  };
  if (!plainLink(candidate, group("slug"))) return null;
  const n = group("n");
  return {
    kind: "series",
    seriesId: seriesKey(KEY, group("id")),
    episodeHint: n ? Number(n) : null,
    sourceUrl: candidate,
    locale: group("locale"),
    slug: group("slug"),
  };
}

/**
 * The ONE page a listing reads (`netshort.listing_url`): the player page `https://netshort.com
 * [/<locale>]/episode/<slug>-<id>` (episode 1's), built from the link — never a `/full-episodes/`
 * page.
 * @param {SeriesRef} ref
 * @returns {string}
 */
export function listingUrl(ref) {
  const locale = ref.locale ? `/${ref.locale}` : "";
  return `${ORIGIN}${locale}/episode/${ref.slug ?? ""}-${siteIdOf(ref.seriesId)}`;
}

/**
 * An episode's own page (`netshort.episode_page_url`): episode 1's is the player page, episode N's
 * `…-ep-<N>`.
 * @param {SeriesRef} ref
 * @param {number} number
 * @returns {string}
 */
export function episodePageUrl(ref, number) {
  const base = listingUrl(ref);
  return number === 1 ? base : `${base}-ep-${number}`;
}

// -- the flight data -------------------------------------------------------------------------------

/**
 * The page's flight data (`netshort.flight_stream`): every `self.__next_f.push([1, "…"])` literal
 * read with `JSON.parse` (never run), its strings joined in order.
 * @param {string} text
 * @returns {string}
 */
export function flightStream(text) {
  /** @type {string[]} */
  const parts = [];
  for (const match of text.matchAll(PUSH_RE)) {
    /** @type {unknown} */
    let pushed;
    try {
      pushed = JSON.parse(match[1] ?? "");
    } catch {
      continue;
    }
    // Python's `pushed[0] == 1`: a bool True equals 1 there
    if (Array.isArray(pushed) && pushed.length > 1 && (pushed[0] === 1 || pushed[0] === true) && typeof pushed[1] === "string") {
      parts.push(pushed[1]);
    }
  }
  return parts.join("");
}

/**
 * The first characters of `text` from `start` that fit in `length` UTF-8 bytes — a character the
 * limit cuts is left out (Python's `.encode("utf-8")[:length].decode("utf-8", "ignore")`).
 * @param {string} text
 * @param {number} start
 * @param {number} length
 * @returns {string}
 */
function utf8Head(text, start, length) {
  let bytes = 0;
  let end = start;
  while (end < text.length) {
    const point = /** @type {number} */ (text.codePointAt(end));
    const size = point < 0x80 ? 1 : point < 0x800 ? 2 : point < 0x10000 ? 3 : 4;
    if (bytes + size > length) break;
    bytes += size;
    end += point > 0xffff ? 2 : 1;
  }
  return text.slice(start, end);
}

/**
 * The flight data's rows, in order (`netshort.flight_rows`): `[id, payload]` — a row is `<hex
 * id>:<payload>\n`; a text row `<id>:T<hex length>,<text>`, whose length counts UTF-8 bytes, has no
 * newline (its payload is returned as `T<text>`).
 * @param {string} text
 * @returns {[string, string][]}
 */
export function flightRows(text) {
  const stream = flightStream(text);
  /** @type {[string, string][]} */
  const rows = [];
  let position = 0;
  while (position < stream.length) {
    ROW_HEAD_RE.lastIndex = position;
    const head = ROW_HEAD_RE.exec(stream);
    if (head === null) {
      const newline = stream.indexOf("\n", position);
      if (newline < 0) break;
      position = newline + 1;
      continue;
    }
    const rowId = /** @type {string} */ (head[1]);
    const start = ROW_HEAD_RE.lastIndex;
    TEXT_ROW_RE.lastIndex = start;
    const textRow = TEXT_ROW_RE.exec(stream);
    if (textRow !== null) {
      const length = Number.parseInt(/** @type {string} */ (textRow[1]), 16);
      const bodyStart = TEXT_ROW_RE.lastIndex;
      const body = utf8Head(stream, bodyStart, length);
      rows.push([rowId, `T${body}`]);
      position = bodyStart + body.length;
      continue;
    }
    const newline = stream.indexOf("\n", start);
    const end = newline < 0 ? stream.length : newline;
    rows.push([rowId, stream.slice(start, end)]);
    position = end + 1;
  }
  return rows;
}

/**
 * Every row of the flight data that is JSON (an object or an array), parsed, in order
 * (`netshort.json_rows`).
 * @param {string} text
 * @returns {unknown[]}
 */
export function jsonRows(text) {
  /** @type {unknown[]} */
  const parsed = [];
  for (const [, payload] of flightRows(text)) {
    if (payload.startsWith("[") || payload.startsWith("{")) {
      try {
        parsed.push(JSON.parse(payload));
      } catch {
        continue;
      }
    }
  }
  return parsed;
}

/**
 * Every object holding `key`, depth first, each object before what it holds, in order
 * (`netshort.objects_with`).
 * @param {unknown} value
 * @param {string} key
 * @param {number} [depth]
 * @param {Record<string, unknown>[]} [found]
 * @returns {Record<string, unknown>[]}
 */
export function objectsWith(value, key, depth = 0, found = []) {
  if (depth > MAX_DEPTH) return found;
  if (isDict(value)) {
    if (Object.hasOwn(value, key)) found.push(value);
    for (const child of Object.values(value)) objectsWith(child, key, depth + 1, found);
  } else if (Array.isArray(value)) {
    for (const child of value) objectsWith(child, key, depth + 1, found);
  }
  return found;
}

/**
 * The JSON-LD nodes the page carries (`netshort.jsonld_nodes`) — its `<script
 * type="application/ld+json">` elements and the text rows of its flight data that are JSON-LD —,
 * each `@graph` flattened.
 * @param {string} text
 * @returns {Record<string, unknown>[]}
 */
export function jsonldNodes(text) {
  const blobs = [...text.matchAll(JSONLD_RE)].map((match) => match.groups?.["json"] ?? "");
  for (const [, payload] of flightRows(text)) if (payload.startsWith("T{")) blobs.push(payload.slice(1));
  /** @type {Record<string, unknown>[]} */
  const nodes = [];
  for (const blob of blobs) {
    /** @type {unknown} */
    let data;
    try {
      data = JSON.parse(blob);
    } catch {
      continue;
    }
    if (!isDict(data) || !Object.hasOwn(data, "@context")) continue;
    const graph = pyGet(data, "@graph");
    for (const node of Array.isArray(graph) ? graph : [data]) if (isDict(node)) nodes.push(node);
  }
  return nodes;
}

/**
 * The page with its flight pushes joined into ONE push, where the first one was (written as Next
 * writes it: `&`, `<`, `>` escaped), so that no address is cut across two pushes
 * (`netshort.joined_page`, what a dump redacts). The page reads the same ({@link flightRows}).
 * @param {string} text
 * @returns {string}
 */
export function joinedPage(text) {
  const stream = flightStream(text);
  const literal = `[1, ${JSON.stringify(stream)}]`.replaceAll("&", "\\u0026").replaceAll("<", "\\u003c").replaceAll(">", "\\u003e");
  const first = new RegExp(PUSH_ELEMENT_SOURCE, "u").exec(text);
  if (first === null) return text;
  const rest = text.slice(first.index).replace(new RegExp(PUSH_ELEMENT_SOURCE, "gu"), "");
  return `${text.slice(0, first.index)}<script>self.__next_f.push(${literal})</script>${rest}`;
}

/**
 * What a dump writes of a page (`netshort.page_data`): its JSON rows and its JSON-LD nodes.
 * @param {string} text
 * @returns {{rows: unknown[], jsonld: Record<string, unknown>[]}}
 */
export function pageData(text) {
  return { rows: jsonRows(text), jsonld: jsonldNodes(text) };
}

// -- the page's drama ------------------------------------------------------------------------------

/**
 * @typedef {object} NetShortPage What one player page says of the drama `siteId` (`netshort._Page`):
 *   its holder (the object with `shortPlayDetailVo`), the drama, the lock flags of the chunk list per
 *   number, the JSON-LD.
 * @property {boolean} found a holder of any drama was found
 * @property {string | null} otherId the first holder's `shortPlayId`
 * @property {Record<string, unknown> | null} holder the drama's own holder
 * @property {Record<string, unknown>} drama its `shortPlayDetailVo`, `{}` without a holder
 * @property {Map<number, unknown[]>} chunkFlags
 * @property {(number | null)[]} seriesCounts the JSON-LD `TVSeries` nodes' `numberOfEpisodes`
 * @property {Record<string, unknown>[]} episodeNodes the JSON-LD `TVEpisode` nodes
 */

/**
 * Read one player page for the drama `siteId` (`netshort._Page`).
 * @param {string} text
 * @param {string} siteId
 * @returns {NetShortPage}
 */
export function readPage(text, siteId) {
  const rows = jsonRows(text);
  /** @type {Record<string, unknown>[]} */
  const holders = [];
  for (const row of rows) {
    for (const holder of objectsWith(row, "shortPlayDetailVo")) if (isDict(pyGet(holder, "shortPlayDetailVo"))) holders.push(holder);
  }
  const voOf = (/** @type {Record<string, unknown>} */ holder) => /** @type {Record<string, unknown>} */ (pyGet(holder, "shortPlayDetailVo"));
  const own = holders.filter((holder) => idText(pyGet(voOf(holder), "shortPlayId")) === siteId);
  const firstHolder = holders[0];
  const holder = own[0] ?? null;
  /** @type {Map<number, unknown[]>} */
  const chunkFlags = new Map();
  for (const row of rows) {
    for (const chunkHolder of objectsWith(row, "episodeChunkList")) {
      if (idText(pyGet(chunkHolder, "shortPlayId")) !== siteId) continue; // another drama's chunks, or chunks that name no drama
      const chunks = pyGet(chunkHolder, "episodeChunkList");
      for (const chunk of Array.isArray(chunks) ? chunks : []) {
        const data = isDict(chunk) ? pyGet(chunk, "data") : null;
        for (const item of Array.isArray(data) ? data : []) {
          const number = isDict(item) ? countOf(pyGet(item, "episodeNo")) : null;
          if (number === null) continue;
          const flags = chunkFlags.get(number) ?? [];
          flags.push(pyGet(item, "isLock"));
          chunkFlags.set(number, flags);
        }
      }
    }
  }
  const nodes = jsonldNodes(text);
  return {
    found: holders.length > 0,
    otherId: firstHolder !== undefined ? idText(pyGet(voOf(firstHolder), "shortPlayId")) : null,
    holder,
    drama: holder !== null ? voOf(holder) : {},
    chunkFlags,
    seriesCounts: nodes.filter((node) => pyGet(node, "@type") === "TVSeries").map((node) => countOf(pyGet(node, "numberOfEpisodes"))),
    episodeNodes: nodes.filter((node) => pyGet(node, "@type") === "TVEpisode"),
  };
}

/**
 * The page's own episode's record (`_Page.record`, `initialCurrentEpisodeInfo`).
 * @param {NetShortPage} page
 * @returns {Record<string, unknown> | null}
 */
export function pageRecord(page) {
  const record = page.holder !== null ? pyGet(page.holder, "initialCurrentEpisodeInfo") : null;
  return isDict(record) ? record : null;
}

/**
 * The lock flags the page's lists give episode `number` (`_Page.entry_flags`): `videoEpisodeInfos`'
 * and the chunk list's (a null for a list that does not name it).
 * @param {NetShortPage} page
 * @param {number} number
 * @returns {unknown[]}
 */
export function entryFlags(page, number) {
  const infos = pyGet(page.drama, "videoEpisodeInfos");
  const found = (Array.isArray(infos) ? infos : [])
    .filter((info) => isDict(info) && countOf(pyGet(info, "episodeNo")) === number)
    .map((info) => pyGet(info, "isLock"));
  const chunks = page.chunkFlags.get(number) ?? [];
  return [...(found.length > 0 ? found : [null]), ...(chunks.length > 0 ? chunks : [null])];
}

/**
 * `isAccessibleForFree` of the JSON-LD episode nodes that name episode `number`
 * (`_Page.accessible`).
 * @param {NetShortPage} page
 * @param {number} number
 * @returns {unknown[]}
 */
export function accessible(page, number) {
  return page.episodeNodes
    .filter((node) => countOf(pyGet(node, "episodeNumber")) === number)
    .map((node) => pyGet(node, "isAccessibleForFree"));
}

/**
 * `[access, hints, guessed]`, a lock anywhere winning (`netshort.access_from`): a delisted drama,
 * any lock flag that is true, any JSON-LD `isAccessibleForFree` that is false — the site's own locks
 * —; else `free` only when every lock flag is false (`false` in `videoEpisodeInfos` AND in the chunk
 * list, and in the record when there is one); any other flag (missing, not a bool) is a GUESSED lock
 * (`isLock unknown`).
 * @param {readonly unknown[]} lockFlags
 * @param {readonly unknown[]} accessibleFlags
 * @param {unknown} delisted
 * @returns {[string, string[], boolean]}
 */
export function accessFrom(lockFlags, accessibleFlags, delisted) {
  /** @type {string[]} */
  const hints = [];
  if (delisted === true) hints.push(DELISTED_HINT);
  if (lockFlags.some((flag) => flag === true)) hints.push(LOCKED_HINT);
  if (accessibleFlags.some((value) => value === false)) hints.push(NOT_FREE_HINT);
  if (hints.length > 0) return ["locked", hints, false];
  if (lockFlags.length > 0 && lockFlags.every((flag) => flag === false)) return ["free", [], false];
  return ["locked", [UNKNOWN_HINT], true];
}

/**
 * Whether `record` is episode `number`'s own (its `episodeNo` and its `episodeId`).
 * @param {Record<string, unknown> | null} record
 * @param {string} itemId
 * @param {number} number
 * @returns {boolean}
 */
function ownRecord(record, itemId, number) {
  return record !== null && countOf(pyGet(record, "episodeNo")) === number && idText(pyGet(record, "episodeId")) === itemId;
}

/**
 * A voucher's expiry (`netshort.expires_of`): the first `-` field of its `auth_key` (Unix seconds),
 * null without a numeric one.
 * @param {string} url
 * @returns {number | null}
 */
export function expiresOf(url) {
  const value = queryValue(url, AUTH_KEY);
  const first = value !== null ? (value.split("-", 1)[0] ?? "") : "";
  if (!/^[0-9]{1,12}$/.test(first)) return null;
  return Number(first);
}

/**
 * The drama from its player page (`netshort.parse_listing`): refused — {@link SiteListingError} —
 * unless a flight row holds `shortPlayDetailVo` with the link's `shortPlayId`. Name
 * `shortPlayName`; count `languageDetail[language].value2`, else the JSON-LD's `numberOfEpisodes`;
 * one episode per `videoEpisodeInfos` entry (number `episodeNo`, id `episodeId`, cover
 * `episodeCover`), free only when {@link accessFrom} says so over its flags — the page's own
 * episode (1) also over its record's `isLock` and the JSON-LD's `isAccessibleForFree` —; a
 * delisted drama has nothing free (said). Episode 1's record, which this page carries
 * (`initialPlayEpisodeIndex` 1, `episodeNo` 1 and episode 1's `episodeId`), is kept with episode 1;
 * no other record.
 * @param {SeriesRef} ref
 * @param {PageAnswer} answer
 * @returns {Series}
 */
export function parseListing(ref, answer) {
  const siteId = siteIdOf(ref.seriesId);
  const page = readPage(answer.text, siteId);
  if (page.holder === null) {
    if (page.found) {
      throw new SiteListingError(
        `the page ${NAME} served is another drama's (short play ${page.otherId ?? "None"}; the link names ${siteId})`,
      );
    }
    throw new SiteListingError(NO_DATA_MESSAGE);
  }
  const drama = page.drama;
  const name = textOf(pyGet(drama, "shortPlayName"));
  const language = textOf(pyGet(drama, "language"));
  const details = pyGet(drama, "languageDetail");
  const detail = isDict(details) && language ? pyGet(details, language) : null;
  /** @type {number | null} */
  let total = isDict(detail) ? countOf(pyGet(detail, "value2")) : null;
  if (!total) total = page.seriesCounts.find((count) => count) ?? null;
  const delisted = pyGet(drama, "isDelisted");
  const warnings = delisted === true ? [DELISTED_WARNING] : [];
  // the player page is episode 1's: its record is kept for episode 1 only (any other episode's
  // address comes from that episode's own page)
  const index = pyGet(page.holder, "initialPlayEpisodeIndex");
  const record = index === null || countOf(index) === 1 ? pageRecord(page) : null;
  const infos = pyGet(drama, "videoEpisodeInfos");
  const entries = Array.isArray(infos) ? infos : [];
  /** @type {Episode[]} */
  const episodes = [];
  /** @type {SkippedItem[]} */
  const skipped = [];
  /** @type {Set<string>} */
  const seen = new Set();
  for (const entry of entries) {
    if (!isDict(entry)) continue;
    const episodeId = idText(pyGet(entry, "episodeId"));
    if (episodeId === null) {
      skipped.push(skippedNoId());
      continue;
    }
    if (seen.has(episodeId)) continue;
    seen.add(episodeId);
    const number = countOf(pyGet(entry, "episodeNo"));
    if (!number) {
      skipped.push(skippedNoNumber(episodeId));
      continue;
    }
    const flags = entryFlags(page, number);
    /** @type {unknown[]} */
    let accessibleFlags = [];
    const own = number === 1 && ownRecord(record, episodeId, number) ? record : null;
    if (own !== null) {
      flags.push(pyGet(own, "isLock"));
      accessibleFlags = accessible(page, number);
    }
    const [access, hints, guessed] = accessFrom(flags, accessibleFlags, delisted);
    const cover = textOf(pyGet(entry, "episodeCover")) || textOf(pyGet(drama, "shortPlayCover"));
    episodes.push(
      makeEpisode({
        number,
        itemId: episodeId,
        title: episodeTitle(number),
        seriesId: ref.seriesId,
        seriesName: name,
        durationS: own !== null ? wholeSeconds(pyGet(own, "duration")) : null,
        lockHints: hints,
        coverUrl: httpsOn(cover, COVER_HOSTS) ? cover : null,
        access,
        guessedLock: guessed,
        sitePageUrl: episodePageUrl(ref, number),
        raw: { entry: { ...entry }, record: own !== null ? { ...own } : null },
      }),
    );
  }
  return listingSeries(SITE, ref, {
    name,
    total,
    episodes,
    skipped,
    warnings,
    endpoint: endpointOf(answer.url),
    items: entries.length,
  });
}

/**
 * The episode's own page (episode 1's is the player page the listing read; `netshort.record_url`).
 * @param {Episode} episode
 * @returns {string | null}
 */
export function recordUrl(episode) {
  return episode.sitePageUrl ?? null;
}

/**
 * The media of an episode's own record: its `playVoucher` as the one candidate — only when `access`
 * is free —, its cover and its duration; `subtitleList` is never read.
 * @param {Record<string, unknown>} record
 * @param {Episode} episode
 * @param {string} access
 * @param {readonly string[]} hints
 * @param {string} source
 * @returns {EpisodeMedia}
 */
function recordMedia(record, episode, access, hints, source) {
  /** @type {MediaCandidate[]} */
  const candidates = [];
  const voucher = pyGet(record, "playVoucher");
  if (access === "free" && typeof voucher === "string" && pyStrip(voucher)) {
    const url = pyStrip(voucher);
    candidates.push({
      url,
      expiresAt: expiresOf(url),
      recordId: idText(pyGet(record, "episodeId")),
      recordNumber: countOf(pyGet(record, "episodeNo")),
    });
  }
  const cover = textOf(pyGet(record, "episodeCover"));
  return {
    access,
    hints: [...hints],
    candidates,
    coverUrl: httpsOn(cover, COVER_HOSTS) ? cover : episode.coverUrl,
    durationS: wholeSeconds(pyGet(record, "duration")) || episode.durationS,
    source,
    problem: null,
  };
}

/**
 * The episode's media (`netshort.parse_episode`). Without `answer`: episode 1's record, which the
 * listing's page carried (`episode.raw`), else nothing yet (its own page must be read). With
 * `answer` — its own page —: the drama must be the episode's (`shortPlayId`), the record
 * (`initialCurrentEpisodeInfo`) the episode's own (`episodeNo`, `episodeId`,
 * `initialPlayEpisodeIndex`), and every flag of that page — the record's `isLock`, the lists' for its
 * number, the JSON-LD's `isAccessibleForFree`, `isDelisted` — must say free ({@link accessFrom});
 * anything else is a lock or a `problem`: nothing is requested.
 * @param {Episode} episode
 * @param {PageAnswer | null} answer
 * @returns {EpisodeMedia}
 */
export function parseEpisode(episode, answer) {
  if (answer === null) {
    const stored = pyGet(episode.raw ?? {}, "record");
    if (isDict(stored) && ownRecord(stored, episode.itemId, episode.number)) {
      return recordMedia(stored, episode, episode.access, episode.lockHints, SOURCE_LIST);
    }
    return {
      access: episode.access,
      hints: [...episode.lockHints],
      candidates: [],
      coverUrl: episode.coverUrl,
      durationS: episode.durationS,
      source: SOURCE_NONE,
      problem: null,
    };
  }
  const page = readPage(answer.text, siteIdOf(episode.seriesId));
  const record = pageRecord(page);
  const index = page.holder !== null ? pyGet(page.holder, "initialPlayEpisodeIndex") : null;
  if (
    page.holder === null ||
    record === null ||
    !ownRecord(record, episode.itemId, episode.number) ||
    (index !== null && countOf(index) !== episode.number)
  ) {
    return {
      access: episode.access,
      hints: [...episode.lockHints],
      candidates: [],
      coverUrl: episode.coverUrl,
      durationS: episode.durationS,
      source: SOURCE_RECORD,
      problem: `${NAME}'s page for episode ${episode.number} is another one's`,
    };
  }
  const flags = [...entryFlags(page, episode.number), pyGet(record, "isLock")];
  const [access, hints] = accessFrom(flags, accessible(page, episode.number), pyGet(page.drama, "isDelisted"));
  return recordMedia(record, episode, access, hints, SOURCE_RECORD);
}

/**
 * A voucher with every query value but the plain ones `REDACTED`, its `auth_key` cut to its expiry
 * (`1797511800-REDACTED`; `netshort.redact_url`).
 * @param {string} url
 * @returns {string}
 */
export function redactUrl(url) {
  return redactQuery(url, PUBLIC_QUERY_KEYS, [AUTH_KEY]);
}

/** @type {Readonly<Site>} */
export const SITE = Object.freeze({
  key: KEY,
  name: NAME,
  origin: ORIGIN,
  linkHosts: LINK_HOSTS,
  mediaHosts: MEDIA_HOSTS,
  coverHosts: COVER_HOSTS,
  mediaKind: MEDIA_KIND_MP4,
  refusalStatuses: REFUSAL_STATUSES,
  refusalMarkers: REFUSAL_MARKERS,
  dataMarker: DATA_MARKER,
  publicQueryKeys: PUBLIC_QUERY_KEYS,
  expiryQueryKeys: Object.freeze([AUTH_KEY]),
  linkExample: LINK_EXAMPLE,
  parseUrl,
  listingUrl,
  parseListing,
  recordUrl,
  parseEpisode,
  pageData,
  redactUrl,
  dumpText: joinedPage,
});
