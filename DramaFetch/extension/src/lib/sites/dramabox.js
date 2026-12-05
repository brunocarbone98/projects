// @ts-check
/**
 * DramaBox (www.dramabox.com), free episodes only: the pure adapter (5.1.0), a port of
 * `sites/dramabox.py` function by function, parity-tested. Pure: no `chrome.*`, no DOM, no network.
 *
 * The facts, verified first-hand on 2026-12-04 as an anonymous visitor (see `dramabox.py`): the
 * drama page `https://www.dramabox.com[/<locale>]/drama/<bookId>/<bookNameEn>` is a Next.js page the
 * site caches whose `<script id="__NEXT_DATA__" type="application/json">` holds the WHOLE list —
 * `page` `/drama/[bookId]/[bookNameEn]`, `props.pageProps.bookInfo` (`bookId`, `bookName`,
 * `bookNameEn`, `chapterCount`, `cover`), `sourceBookId`, and `chapterList`, one entry per episode:
 * `id`, `index` (0-based), `unlock` (true: free, with an `mp4` on `hwvideoseo.dramaboxdb.com`
 * signed until its `Expires`; false: locked, no `mp4`), `duration` (milliseconds) and `cover` (a
 * thumbnail by its `@w=100&h=135` resize suffix; without it the original JPEG). Being cached, the
 * drama page can carry addresses close to or past their expiry: an address's `Expires` alone
 * decides, and the episode page `…/video/<bookId>_<bookNameEn>/<chapterId>_Episode-<n>` — rendered
 * per request — is the fresh source of a free episode's address. A slugless drama link is answered
 * with one same-origin 301. dramaboxdb.com's `/movie/` and `/ep/` pages are read as the
 * www.dramabox.com drama page of their book id (no dramaboxdb.com request). The media needs no
 * Referer and no cookie; CloudFront answers an expired or bad signature with 403 — "not this
 * address", never a cooldown.
 *
 * Never read or requested: `/server_api/*`, `freeSource` (a preview of a locked episode),
 * `m3u8Url`, a locked episode's page or address, a re-signed or guessed address. The page's data is
 * read with `JSON.parse`, never evaluated.
 */

import { NO_PLAY_ADDRESS, isDict, makeEpisode } from "../catalog.js";
import { PY_SPACE, caseless, pyLen, pyStrip, seriesKey, siteIdOf } from "../messages.js";
import {
  MEDIA_KIND_MP4,
  SOURCE_LIST,
  SOURCE_RECORD,
  SiteListingError,
  TAIL,
  countOf,
  endpointOf,
  episodeTitle,
  httpsOn,
  idText,
  jsonRepr,
  listingSeries,
  msSeconds,
  plainLink,
  pyGet,
  queryValue,
  redactQuery,
  skippedNoId,
  skippedNoNumber,
  textOf,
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

export const KEY = "dramabox";
export const NAME = "DramaBox";
export const ORIGIN = "https://www.dramabox.com";
/** The hosts of DramaBox's pages (a link on the apex is read on www, the only one ever asked). */
export const PAGE_HOSTS = Object.freeze(["www.dramabox.com", "dramabox.com"]);
/**
 * The hosts whose links it accepts: DramaBox's, and dramaboxdb.com's twin pages (read as the
 * www.dramabox.com drama page of their book id).
 */
export const LINK_HOSTS = Object.freeze([...PAGE_HOSTS, "www.dramaboxdb.com", "dramaboxdb.com"]);
/** The only host a video comes from. */
export const MEDIA_HOSTS = Object.freeze(["hwvideoseo.dramaboxdb.com"]);
/** The only hosts a cover comes from: the episode's (`thwztvideo`) and the drama's (`thwztchapter`). */
export const COVER_HOSTS = Object.freeze(["thwztvideo.dramaboxdb.com", "thwztchapter.dramaboxdb.com"]);
/** `__NEXT_DATA__.page` of the drama page and of an episode's own page. */
export const DRAMA_PAGE = "/drama/[bookId]/[bookNameEn]";
export const EPISODE_PAGE = "/video/[bookId]/[chapterId]";
/** The query key of a media address that names its expiry (CloudFront's canned policy). */
export const EXPIRES_KEY = "Expires";
/**
 * The lock hints: the site's own flag, an entry whose flag says nothing usable (a guessed lock), a
 * free entry without an address on the video host (a guessed lock too).
 */
export const LOCKED_HINT = "unlock=false";
export const UNKNOWN_HINT = "unlock unknown";
export const FOREIGN_HINT = `play address not on ${MEDIA_HOSTS[0]}`;
export const NO_URL_HINT = NO_PLAY_ADDRESS;
/**
 * Page statuses (besides 429) that are a refusal, and the words of CloudFront's block page or a
 * human check — looked for only in a page without the drama's data (`__NEXT_DATA__`).
 */
export const REFUSAL_STATUSES = Object.freeze([403]);
export const REFUSAL_MARKERS = Object.freeze([
  "request blocked",
  "could not be satisfied",
  "captcha",
  "awswaf",
  "verify you are human",
  "access denied",
]);
export const DATA_MARKER = "__NEXT_DATA__";
/** What a dump keeps of a media address's query (its expiry; `Signature` and `Key-Pair-Id` are `REDACTED`). */
export const PUBLIC_QUERY_KEYS = Object.freeze([EXPIRES_KEY]);
export const LINK_EXAMPLE =
  "https://www.dramabox.com/drama/<book id>/<name> (or an episode's …/video/<book id>_<name>/… link)";
/** What the page says when it is no drama page DramaFetch can read. */
export const NO_DATA_MESSAGE = `${NAME}'s page holds no episode list DramaFetch can read`;

// The patterns of dramabox.py, written lower-case and matched against `caseless(text)` (Python's
// re.IGNORECASE); the locale and the slug are read back from the text as pasted (the indices of
// `caseless` are the text's). Python's `[^/?#\s]` is `[^/?#${PY_SPACE}]`.
const LOCALE = String.raw`(?:/(?<locale>[a-z]{2}(?:[a-z][a-z]{3})?))?`;
const BOOK = String.raw`(?<id>[0-9]{6,20})`;
const SLUG = String.raw`(?<slug>[^/?#${PY_SPACE}]+)`;
const DRAMA_RE = new RegExp(String.raw`^https?://(?:www\.)?dramabox\.com${LOCALE}/drama/${BOOK}(?:/${SLUG})?${TAIL}`, "du");
const VIDEO_RE = new RegExp(
  String.raw`^https?://(?:www\.)?dramabox\.com${LOCALE}/video/${BOOK}_${SLUG}/(?<chapter>[0-9]{1,20})_episode-(?<n>[0-9]{1,4})${TAIL}`,
  "du",
);
const DB_MOVIE_RE = new RegExp(
  String.raw`^https?://(?:www\.)?dramaboxdb\.com${LOCALE}/movie/${BOOK}(?:/[^/?#${PY_SPACE}]+)?${TAIL}`,
  "du",
);
const DB_EP_RE = new RegExp(
  String.raw`^https?://(?:www\.)?dramaboxdb\.com${LOCALE}/ep/${BOOK}_[^/?#${PY_SPACE}]+/[0-9]{1,20}_episode-(?<n>[0-9]{1,4})${TAIL}`,
  "du",
);
/** Python's `\b` (Unicode words): a word character is a letter, a number or `_`. */
const WORD = String.raw`[\p{L}\p{N}_]`;
const NEXT_DATA_RE = new RegExp(
  String.raw`<script(?!${WORD})[^>]*(?<!${WORD})id=["']__NEXT_DATA__["'][^>]*>(?<json>[\s\S]*?)</script>`,
  "u",
);
/**
 * The resize directive at the end of a cover address (`…jpg@w=100&h=135`): not access, an image
 * size; without it the address is the original image.
 */
const RESIZE_SUFFIX_RE = /@w=[0-9]{1,5}&h=[0-9]{1,5}(?=\n?$)/;
/**
 * What an episode page's address keeps of `bookNameEn` as written (`dramabox.SLUG_SAFE`): the
 * characters a path segment may hold (RFC 3986 `pchar`: letters, digits, `-._~`, `!$&'()*+,;=`,
 * `:`, `@` — the site's own names hold `$`: `…-5000$-Made-Me-the-Richest-Man`, linked raw); any
 * other is percent-encoded as UTF-8, `%` included, so that a name never leaves its segment.
 */
export const SLUG_SAFE = "-._~!$&'()*+,;=:@";
/** The longest `bookNameEn` put into an address, in characters (`dramabox.MAX_SLUG_LENGTH`). */
export const MAX_SLUG_LENGTH = 200;
/** A character kept as written: an ASCII letter or digit, or one of {@link SLUG_SAFE}. */
const SLUG_KEPT_RE = /^[A-Za-z0-9\-._~!$&'()*+,;=:@]$/;
/** A lone surrogate, which UTF-8 cannot write (Python's `quote` raises on it). */
const LONE_SURROGATE_RE = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/;
const UTF8 = new TextEncoder();

/**
 * The text of a named group of `match`, read from `text` (the text as pasted) by its indices.
 * @param {RegExpExecArray} match
 * @param {string} text
 * @param {string} name
 * @returns {string}
 */
function groupOf(match, text, name) {
  const span = match.indices?.groups?.[name];
  return span ? text.slice(span[0], span[1]) : "";
}

/**
 * The drama a DramaBox link names, or null (`dramabox.parse_url`): `https://(www.)dramabox.com
 * [/<locale>]/drama/<bookId>[/<slug>]`, an episode's `…/video/<bookId>_<slug>/<chapterId>_Episode-<n>`
 * (its drama; `n` kept as the hint), and dramaboxdb.com's `/movie/<bookId>[/…]` and `/ep/<bookId>_
 * <slug>/<chapterId>_Episode-<n>` — read as the www.dramabox.com drama page of the book id, without
 * their slug (the site's one 301 adds it). The locale prefix is kept. A link that is not plain
 * (`base.plainLink`: a `\`, an escaped `.`, `/` or `\`, a C0 control, a space or DEL, a dot segment —
 * its name would make the page read another path of the site) is no drama link.
 * @param {string} text
 * @returns {SeriesRef | null}
 */
export function parseUrl(text) {
  const candidate = pyStrip(text);
  const ref = matchOf(candidate);
  return ref !== null && plainLink(candidate, ref.slug ?? "") ? ref : null;
}

/**
 * The drama a DramaBox link's address names, plain or not (`dramabox._match`).
 * @param {string} candidate
 * @returns {SeriesRef | null}
 */
function matchOf(candidate) {
  const folded = caseless(candidate);
  let match = DRAMA_RE.exec(folded);
  if (match !== null) return refOf(match, candidate, groupOf(match, candidate, "slug"), null);
  match = VIDEO_RE.exec(folded);
  if (match !== null) return refOf(match, candidate, groupOf(match, candidate, "slug"), Number(groupOf(match, candidate, "n")));
  match = DB_MOVIE_RE.exec(folded);
  if (match !== null) return refOf(match, candidate, "", null);
  match = DB_EP_RE.exec(folded);
  if (match !== null) return refOf(match, candidate, "", Number(groupOf(match, candidate, "n")));
  return null;
}

/**
 * @param {RegExpExecArray} match
 * @param {string} source
 * @param {string} slug
 * @param {number | null} hint
 * @returns {SeriesRef}
 */
function refOf(match, source, slug, hint) {
  return {
    kind: "series",
    seriesId: seriesKey(KEY, groupOf(match, source, "id")),
    episodeHint: hint || null,
    sourceUrl: source,
    locale: groupOf(match, source, "locale"),
    slug,
  };
}

/**
 * The ONE page a listing reads (`dramabox.listing_url`): `https://www.dramabox.com[/<locale>]/drama/
 * <bookId>[/<slug>]`.
 * @param {SeriesRef} ref
 * @returns {string}
 */
export function listingUrl(ref) {
  const locale = ref.locale ? `/${ref.locale}` : "";
  const slug = ref.slug ? `/${ref.slug}` : "";
  return `${ORIGIN}${locale}/drama/${siteIdOf(ref.seriesId)}${slug}`;
}

/**
 * An episode's own page (`dramabox.episode_page_url`): `https://www.dramabox.com[/<locale>]/video/
 * <bookId>_<bookNameEn>/<chapterId>_Episode-<n>` — the site's own link form, rendered per request.
 * @param {string} locale
 * @param {string} bookId
 * @param {string} slug
 * @param {string} chapterId
 * @param {number} number
 * @returns {string}
 */
export function episodePageUrl(locale, bookId, slug, chapterId, number) {
  const prefix = locale ? `/${locale}` : "";
  return `${ORIGIN}${prefix}/video/${bookId}_${slug}/${chapterId}_Episode-${number}`;
}

/**
 * The page's `__NEXT_DATA__` object (`dramabox.next_data`: `JSON.parse`, never evaluated), or null.
 * @param {string} text
 * @returns {Record<string, unknown> | null}
 */
export function nextData(text) {
  const match = NEXT_DATA_RE.exec(text);
  if (match === null) return null;
  /** @type {unknown} */
  let data;
  try {
    data = JSON.parse(match.groups?.["json"] ?? "");
  } catch {
    return null;
  }
  return isDict(data) ? data : null;
}

/**
 * `bookNameEn` as the slug of an episode page's address, written as the site writes it
 * (`dramabox.slug_text`): the characters of {@link SLUG_SAFE} (and letters and digits) as they
 * are, any other percent-encoded as UTF-8 (`%` included: the name never leaves its segment). Null
 * for anything but a non-empty string of at most {@link MAX_SLUG_LENGTH} characters (code points,
 * Python's `len`) that UTF-8 can write (a lone surrogate cannot) and that holds no `/` or `\`
 * (no site writes one into a segment, and its escape is no plain path: `base.plainPath`).
 * @param {unknown} value
 * @returns {string | null}
 */
export function slugText(value) {
  if (typeof value !== "string" || value === "" || pyLen(value) > MAX_SLUG_LENGTH || LONE_SURROGATE_RE.test(value)) return null;
  if (value.includes("/") || value.includes("\\")) return null;
  let out = "";
  for (const ch of value) {
    if (SLUG_KEPT_RE.test(ch)) out += ch;
    else for (const byte of UTF8.encode(ch)) out += `%${byte.toString(16).toUpperCase().padStart(2, "0")}`;
  }
  return out;
}

/**
 * What a dump writes of a page: its `__NEXT_DATA__` (null without one; `dramabox.page_data`).
 * @param {string} text
 * @returns {unknown}
 */
export function pageData(text) {
  return nextData(text);
}

/**
 * `props.pageProps` of a page's data, `{}` when it has none.
 * @param {Record<string, unknown>} data
 * @returns {Record<string, unknown>}
 */
function pageProps(data) {
  const pageProps = pyGet(pyGet(data, "props"), "pageProps");
  return isDict(pageProps) ? pageProps : {};
}

/**
 * `[access, hints, guessed]` of a `chapterList` entry (`dramabox.entry_access`): `free` only when
 * `unlock` is true AND its `mp4` is an https address on the video host; `unlock` false is the site's
 * lock (`unlock=false`); any other `unlock` (missing, not a bool) or a free entry without such an
 * address is a GUESSED lock — skipped, counted against completeness.
 * @param {Record<string, unknown>} entry
 * @returns {[string, string[], boolean]}
 */
export function entryAccess(entry) {
  const unlock = pyGet(entry, "unlock");
  if (unlock === false) return ["locked", [LOCKED_HINT], false];
  if (unlock !== true) return ["locked", [UNKNOWN_HINT], true];
  const mp4 = pyGet(entry, "mp4");
  if (typeof mp4 !== "string" || !pyStrip(mp4)) return ["locked", [NO_URL_HINT], true];
  if (!httpsOn(mp4, MEDIA_HOSTS)) return ["locked", [FOREIGN_HINT], true];
  return ["free", [], false];
}

/**
 * The cover DramaFetch fetches (`dramabox.cover_of`): the entry's `cover` without its resize suffix
 * (the original JPEG on `thwztvideo`), else `bookInfo.cover` the same way (`thwztchapter`); null
 * when neither is an https address on a cover host.
 * @param {Record<string, unknown>} entry
 * @param {Record<string, unknown> | null} book
 * @returns {string | null}
 */
export function coverOf(entry, book) {
  for (const value of [pyGet(entry, "cover"), pyGet(book ?? {}, "cover")]) {
    if (typeof value === "string") {
      const original = pyStrip(value).replace(RESIZE_SUFFIX_RE, "");
      if (httpsOn(original, COVER_HOSTS)) return original;
    }
  }
  return null;
}

/**
 * The `Expires` of a media address (Unix seconds), null without a numeric one
 * (`dramabox.expires_of`).
 * @param {string} url
 * @returns {number | null}
 */
export function expiresOf(url) {
  const value = queryValue(url, EXPIRES_KEY);
  if (value === null || !/^[0-9]{1,12}$/.test(value)) return null;
  return Number(value);
}

/**
 * The drama from its page (`dramabox.parse_listing`, `__NEXT_DATA__`): refused —
 * {@link SiteListingError} — unless `page` is the drama page and `bookInfo.bookId` the link's book
 * id. Name `bookInfo.bookName`, count `bookInfo.chapterCount`, one episode per `chapterList` entry
 * (number `index` + 1; an `indexStr` that disagrees is said), its access ({@link entryAccess}),
 * duration (`duration` ms), cover ({@link coverOf}) and own page ({@link episodePageUrl}, named
 * after `bookNameEn` as the site writes it — {@link slugText} —, else after the link's own name); a
 * `sourceBookId` other than the book id is said.
 * @param {SeriesRef} ref
 * @param {PageAnswer} answer
 * @returns {Series}
 */
export function parseListing(ref, answer) {
  const data = nextData(answer.text);
  if (data === null) throw new SiteListingError(NO_DATA_MESSAGE);
  const page = pyGet(data, "page");
  if (page !== DRAMA_PAGE) throw new SiteListingError(`${NAME} answered with another page than the drama's (${jsonRepr(page)})`);
  const props = pageProps(data);
  const bookValue = pyGet(props, "bookInfo");
  const book = isDict(bookValue) ? bookValue : {};
  const bookId = idText(pyGet(book, "bookId"));
  const siteId = siteIdOf(ref.seriesId);
  if (bookId !== siteId) {
    throw new SiteListingError(`the page ${NAME} served is another drama's (book ${bookId ?? "None"}; the link names book ${siteId})`);
  }
  const name = textOf(pyGet(book, "bookName"));
  // the episode pages' name: the site's own (bookNameEn), else the link's (plain: parseUrl)
  const slug = slugText(pyGet(book, "bookNameEn")) || (ref.slug ?? "");
  /** @type {string[]} */
  const warnings = [];
  const sourceBook = idText(pyGet(props, "sourceBookId"));
  if (sourceBook !== null && sourceBook !== bookId) {
    warnings.push(`${NAME} serves book ${bookId} for this link; its source book is ${sourceBook}`);
  }
  const chapters = pyGet(props, "chapterList");
  const entries = Array.isArray(chapters) ? chapters : [];
  /** @type {Episode[]} */
  const episodes = [];
  /** @type {SkippedItem[]} */
  const skipped = [];
  /** @type {Set<string>} */
  const seen = new Set();
  for (const entry of entries) {
    if (!isDict(entry)) continue;
    const chapterId = idText(pyGet(entry, "id"));
    if (chapterId === null) {
      skipped.push(skippedNoId());
      continue;
    }
    if (seen.has(chapterId)) continue; // the same entry listed twice: one item
    seen.add(chapterId);
    const index = countOf(pyGet(entry, "index"));
    if (index === null) {
      skipped.push(skippedNoNumber(chapterId));
      continue;
    }
    const number = index + 1;
    const written = pyGet(entry, "indexStr");
    if (typeof written === "string" && /^[0-9]+$/.test(written) && BigInt(written) !== BigInt(number)) {
      warnings.push(`episode ${number}: ${NAME} writes its number as ${written}`);
    }
    const [access, hints, guessed] = entryAccess(entry);
    episodes.push(
      makeEpisode({
        number,
        itemId: chapterId,
        title: episodeTitle(number),
        seriesId: ref.seriesId,
        seriesName: name,
        durationS: msSeconds(pyGet(entry, "duration")),
        lockHints: hints,
        coverUrl: coverOf(entry, book),
        access,
        guessedLock: guessed,
        sitePageUrl: slug ? episodePageUrl(ref.locale ?? "", /** @type {string} */ (bookId), slug, chapterId, number) : null,
        raw: { ...entry },
      }),
    );
  }
  const total = countOf(pyGet(book, "chapterCount"));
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
 * The episode's own page (rendered per request: its address is fresh), null when the listing could
 * not build it (no usable `bookNameEn` and no name in the link; `dramabox.record_url`).
 * @param {Episode} episode
 * @returns {string | null}
 */
export function recordUrl(episode) {
  return episode.sitePageUrl ?? null;
}

/**
 * The media of one `chapterList` entry: its access, and — only when free — its `mp4` as the one
 * candidate, with the entry's own id and number (`index` + 1) as its record.
 * @param {Record<string, unknown>} entry
 * @param {Episode} episode
 * @param {string} source
 * @returns {EpisodeMedia}
 */
function mediaOf(entry, episode, source) {
  const [access, hints] = entryAccess(entry);
  const index = countOf(pyGet(entry, "index"));
  /** @type {MediaCandidate[]} */
  const candidates = [];
  const mp4 = pyGet(entry, "mp4");
  if (access === "free" && typeof mp4 === "string") {
    const url = pyStrip(mp4);
    candidates.push({
      url,
      expiresAt: expiresOf(url),
      recordId: idText(pyGet(entry, "id")),
      recordNumber: index !== null ? index + 1 : null,
    });
  }
  return {
    access,
    hints,
    candidates,
    coverUrl: coverOf(entry, null) || episode.coverUrl,
    durationS: msSeconds(pyGet(entry, "duration")) || episode.durationS,
    source,
    problem: null,
  };
}

/**
 * The episode's media (`dramabox.parse_episode`). Without `answer`: its entry of the drama's list
 * (`episode.raw`). With `answer` — its own page —: the page must be an episode page whose
 * `chapterId` is the episode's id, of the same book, listing the episode's entry (its id, its
 * number; `current` its index); that entry decides its access again (a lock there wins) and gives
 * the fresh `mp4`. Anything else is a `problem`: nothing is requested.
 * @param {Episode} episode
 * @param {PageAnswer | null} answer
 * @returns {EpisodeMedia}
 */
export function parseEpisode(episode, answer) {
  if (answer === null) return mediaOf(episode.raw ?? {}, episode, SOURCE_LIST);
  const data = nextData(answer.text);
  if (data === null) return problemOf(episode, `${NAME}'s page of episode ${episode.number} holds no data`);
  const props = pageProps(data);
  const book = pyGet(props, "bookInfo");
  const bookId = isDict(book) ? idText(pyGet(book, "bookId")) : null;
  if (
    pyGet(data, "page") !== EPISODE_PAGE ||
    idText(pyGet(props, "chapterId")) !== episode.itemId ||
    bookId !== siteIdOf(episode.seriesId)
  ) {
    return problemOf(episode, `${NAME}'s page for episode ${episode.number} is another one's`);
  }
  const chapters = pyGet(props, "chapterList");
  const entries = Array.isArray(chapters) ? chapters : [];
  const entry = entries.find((item) => isDict(item) && idText(pyGet(item, "id")) === episode.itemId);
  const index = entry !== undefined ? countOf(pyGet(entry, "index")) : null;
  const current = pyGet(props, "current");
  if (entry === undefined || index === null || index + 1 !== episode.number || (current !== null && countOf(current) !== index)) {
    return problemOf(episode, `${NAME}'s page for episode ${episode.number} does not list it as such`);
  }
  return mediaOf(/** @type {Record<string, unknown>} */ (entry), episode, SOURCE_RECORD);
}

/**
 * @param {Episode} episode
 * @param {string} problem
 * @returns {EpisodeMedia}
 */
function problemOf(episode, problem) {
  return {
    access: episode.access,
    hints: [...episode.lockHints],
    candidates: [],
    coverUrl: episode.coverUrl,
    durationS: episode.durationS,
    source: SOURCE_RECORD,
    problem,
  };
}

/**
 * A media address with `Signature` and `Key-Pair-Id` (every query value but `Expires`) `REDACTED`
 * (`dramabox.redact_url`).
 * @param {string} url
 * @returns {string}
 */
export function redactUrl(url) {
  return redactQuery(url, PUBLIC_QUERY_KEYS);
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
  expiryQueryKeys: Object.freeze([]),
  linkExample: LINK_EXAMPLE,
  parseUrl,
  listingUrl,
  parseListing,
  recordUrl,
  parseEpisode,
  pageData,
  redactUrl,
  dumpText: (/** @type {string} */ text) => text,
});
