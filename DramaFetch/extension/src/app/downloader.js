// @ts-check
/**
 * One episode at a time, from the extension page: a port of `downloader_browser.BrowserDownloader`
 * and of the skip helpers it shares with the yt-dlp engine (`downloader.locked_result`,
 * `existing_file_result`).
 *
 * The item_list payload TikTok served to the user's own session already carries every episode's
 * signed play URLs; this module fetches them directly, one GET at a time and at most
 * {@link MAX_GETS_PER_EPISODE} candidate URLs per episode (an in-run re-discovery included), with
 * the session's cookies (`credentials: "include"` — the extension never reads them), `Referer:
 * https://www.tiktok.com/` and no `Origin`, which a declarativeNetRequest SESSION rule scoped to
 * the extension's own requests sees to ({@link applyRefererRule}; what `downloader_browser`'s
 * Playwright request and yt-dlp send). A URL whose host the manifest does not cover is never
 * requested, yet counts in the budget like a refused URL (Python's `tried` holds every candidate
 * it reached). A redirect is followed only to a target `onBeforeRedirect` named and the manifest
 * covers (the test origin in test mode), never from https down to http, at most five hops, each
 * requested the same way so the rule applies to it too (`./redirects.js`; the hops are no further
 * candidates: the budget counts the candidate URLs, as Python's `tried` does); a redirect to any
 * other target counts like a refused URL — the next candidate is tried —, while a loop, a sixth
 * hop or a request that throws fails the episode at once (`download failed: …`, no next mirror, no
 * fresh list), where Playwright's request raises in Python. The body is judged in memory, in this
 * order:
 * the transfer (a body shorter or longer than an identity-encoded `Content-Length`, or cut off →
 * `failed`, no next mirror), the content (`lib/mp4.bodyProblem` → next URL), encrypted tracks
 * (`lib/mp4.drmProblem` → `failed-unavailable` with `DRM_MESSAGE`, nothing saved, no other
 * mirror, no fresh list, no cover), the integrity check (`lib/mp4.verifyVideo`, always on → `failed`,
 * nothing saved: the next run retries — unless the body is the whole file by the list's size
 * (`lib/catalog.listedSizes`, within 0.5 %) and its header plays less than the listed duration:
 * then TikTok serves the episode short — a window for an episode the account has not unlocked, or a
 * defective encode on TikTok's side —, `failed-unavailable` with `SHORT_SERVED_PREFIX`, nothing saved,
 * no header rewritten; the next listing's SHORT-HEADER rule decides again). Only then the one
 * cover GET (outside the media budget,
 * never retried), the cover embedded into the MP4 in memory (`lib/mp4.embedCover`) and/or kept as a
 * file, and the save through `chrome.downloads` under `DramaFetch/<series folder>/<stem>.mp4`.
 * Messages carry host names only — never a signed URL, never a cookie.
 *
 * Every decision above is also RECORDED, for the "did not download" report (`lib/diagnosis.js`):
 * one {@link AttemptRecord} per candidate URL (query stripped; host, status, sizes, outcome) and one
 * {@link RefreshRecord} per in-run re-discovery, in the episode's {@link EpisodeTrace}
 * ({@link Downloader.traceOf}). Recording only: the same requests, the same order, the same
 * decisions and messages as without it.
 *
 * 5.1.0: an episode of DramaBox or NetShort (`lib/sites`) goes through the port of
 * `downloader_site.SiteDownloader` instead ({@link Downloader.downloadFromSite}): a locked one —
 * the site's lock or a guessed one — is never asked for, **Also ask for locked episodes** or not;
 * every address passes THE gate (`sites/base.checkMedia`: free, https on the site's video host, the
 * episode's own record, not expiring within 30 minutes); the episode's own page is read when the
 * gate says a fresh record cures it — the read the episode needs (NetShort's episode N ≥ 2) and at
 * most ONE fresh read more (an address about to expire, or one the video host refused with
 * 403/404/410: "not this address", never a cooldown), each after the list-page pause; a refusal of
 * that page (429, 403, a block page, a human check) is a stop with the cooldown. The media and the
 * cover are fetched through the site network the page hands in (`app/sitediscovery.js`:
 * `credentials: "omit"`, no Referer, at most one same-origin redirect) and every body meets the
 * very checks above ({@link Downloader.judgeAnswer}, shared with TikTok's path); the cover comes
 * from the site's image hosts only.
 */

import { accessOf, isLocked, listedSizes, playUrlCandidates, urlExpiry } from "../lib/catalog.js";
import {
  DONE,
  DRM_MARK,
  FAILED,
  FAILED_BLOCKED,
  FAILED_LOGIN,
  FAILED_RATE_LIMITED,
  FAILED_UNAVAILABLE,
  INCOMPLETE_PREFIX,
  MEDIA_RATE_LIMIT_MESSAGE,
  SKIPPED_EXISTS,
  SKIPPED_LOCKED,
  TIKTOK_BASE_URL,
  UNAVAILABLE_MESSAGE,
  shortServedMessage,
} from "../lib/messages.js";
import {
  MAX_COVER_BYTES,
  MIN_IMAGE_BYTES,
  ThumbnailError,
  bodyProblem,
  drmProblem,
  embedCover,
  extensionFor,
  imageKind,
  imageProblem,
  mebibytes,
  mimeTypeFor,
  verifyVideo,
} from "../lib/mp4.js";
import { downloadFilename, episodeStem, fileBaseName } from "../lib/naming.js";
import { EXPIRY_MARGIN_S, MAX_GETS_PER_EPISODE, PAGE_DELAY_S, defaultRng, pagePause, sleepSeconds } from "../lib/pacing.js";
import { lockedResult } from "../lib/report.js";
import {
  GATE_LOCKED,
  GATE_NO_URL,
  SOURCE_NONE,
  checkMedia,
  coverHostText,
  httpsOn,
  lockedInRecordText,
  lockedMessage,
  mediaRateLimitedText,
  noUsableUrlText,
  pageStatusText,
  refusal,
  unavailableText,
  urlHost,
} from "../lib/sites/base.js";
import { siteOfSeries } from "../lib/sites/index.js";
import { ChallengeError, DiscoveryError, LoginRequiredError, RateLimitedError } from "./discovery.js";
import { RedirectRefused, fetchFollowing, hostOf, isRedirect, pageRedirects } from "./redirects.js";

export { MAX_GETS_PER_EPISODE, hostOf, isRedirect };

/** Answers that mean "not this URL": try the next candidate, then a fresh list (`_DENIED_STATUSES`). */
const DENIED_STATUSES = new Set([403, 404, 410]);
/** `Content-Encoding` values under which `Content-Length` is the body's own length. */
const IDENTITY_ENCODINGS = new Set(["", "identity"]);
/** A transfer that delivers nothing for this long is cut off (`REQUEST_TIMEOUT_MS`, 120 s). */
export const IDLE_TIMEOUT_MS = 120_000;
/**
 * The declarativeNetRequest session rule of the extension's own requests: `Referer` set, `Origin`
 * removed ({@link applyRefererRule}).
 */
export const REFERER_RULE_ID = 1;
/**
 * The domains of the manifest's TikTok host permissions, exactly (the rule's `requestDomains`; a
 * unit test compares them with `manifest.json`): every TikTok host the extension may contact is
 * covered by the rule. DramaBox's and NetShort's hosts (5.1.0) get none: no Referer for them.
 */
export const TIKTOK_DOMAINS = Object.freeze([
  "tiktok.com",
  "tiktokcdn.com",
  "tiktokcdn-us.com",
  "tiktokcdn-eu.com",
  "tiktokv.com",
  "tiktokv.us",
  "byteoversea.com",
  "ibytedtos.com",
  "ibyteimg.com",
  "muscdn.com",
]);
const MAX_MESSAGE_LEN = 300;

// The outcomes of an AttemptRecord (`lib/diagnosis.js` reads them; the report shows them as they are).
/** The URL's host is outside the manifest's permissions: counted in the budget, never requested. */
export const ATTEMPT_NOT_REQUESTED = "not requested: host not covered";
/** A redirect the extension may not follow; `redirect refused: <reason>`. */
export const ATTEMPT_REDIRECT_REFUSED_PREFIX = "redirect refused: ";
/** The request threw; `no response: <reason>`. */
export const ATTEMPT_NO_RESPONSE_PREFIX = "no response: ";
/** A status other than 200; `HTTP <status>`. */
export const ATTEMPT_HTTP_PREFIX = "HTTP ";
/** HTTP 429: the run stops. */
export const ATTEMPT_RATE_LIMITED = "HTTP 429 (rate limited)";
/** The body shorter or longer than announced, or cut off; `truncated body (<detail>)`. */
export const ATTEMPT_TRUNCATED_PREFIX = "truncated body (";
/** The body is no MP4; `not a video: <problem>`. */
export const ATTEMPT_NOT_VIDEO_PREFIX = "not a video: ";
/** Encrypted tracks: nothing saved. */
export const ATTEMPT_ENCRYPTED = "encrypted (DRM)";
/** The integrity check refused the body; `verify failed: <reason>`. */
export const ATTEMPT_VERIFY_FAILED_PREFIX = "verify failed: ";
/** The whole file by its listed size, a header that plays less; `plays <a> s of <e> s`. */
export const ATTEMPT_SHORT_HEADER_PREFIX = "plays ";
/** A body within this share of a listed size is that file (`listedSizes`). */
const LISTED_SIZE_TOLERANCE = 0.005;
/**
 * The verification reason of a file whose duration disagrees with the list (`lib/mp4.verifyVideo`:
 * whole seconds), as `media._DURATION_MISMATCH_RE` reads it.
 */
const DURATION_REASON_RE = /^duration (\d+) s, expected (\d+) s$/;
/** The video passed every check and Chrome saved it. */
export const ATTEMPT_SAVED = "saved";
/** The largest video of a site read into memory (`net.MAX_MEDIA_BYTES`: the sites' episodes are 10-30 MB). */
export const MAX_MEDIA_BYTES = 768 * 1024 * 1024;
/** The largest site cover read (`downloader_site._MAX_COVER_READ`); what is kept is {@link MAX_COVER_BYTES}. */
export const MAX_SITE_COVER_READ = 2 * MAX_COVER_BYTES;
/** What a site's video request accepts (`net.MEDIA_ACCEPT`), and its cover request (`net.COVER_ACCEPT`). */
export const MEDIA_ACCEPT = "*/*";
export const COVER_ACCEPT = "image/*,*/*";
/** The video passed every check and the save failed; `not saved: <message>`. */
export const ATTEMPT_NOT_SAVED_PREFIX = "not saved: ";

/**
 * @typedef {import("../lib/diagnosis.js").AttemptRecord} AttemptRecord
 * @typedef {import("../lib/diagnosis.js").RefreshRecord} RefreshRecord
 * @typedef {import("../lib/diagnosis.js").EpisodeTrace} EpisodeTrace
 * @typedef {import("../lib/catalog.js").Episode} Episode
 * @typedef {import("../lib/catalog.js").Series} Series
 * @typedef {import("../lib/report.js").DownloadResult} DownloadResult
 * @typedef {import("../lib/urls.js").SeriesRef} SeriesRef
 *
 * @typedef {object} SavedFile What Chrome reports of a saved file.
 * @property {number} id
 * @property {string} filename the full path Chrome saved it at
 *
 * @typedef {object} EpisodeContext What the engine tells the downloader about the series.
 * @property {string} seriesName what `{series}` expands to (the series' display name)
 * @property {string} folder the series folder `<name> [<id>]`
 *
 * @typedef {object} Attempt Why one candidate URL gave no video (`_Attempt`; host names only).
 * @property {string} reason
 * @property {boolean} unavailable a denied status, a non-video body, a host (or a redirect target)
 *   not allowed: the next candidate, then a fresh list
 * @property {boolean} [incomplete] a truncated transfer
 */

// ------------------------------------------------------------------------ pure helpers

/**
 * Whether a URL is covered by one of the manifest's host permission patterns
 * (`<scheme>://<host>/<path>`; `*` scheme = http or https, `*.` host prefix = that domain and its
 * subdomains; the port is not part of a pattern). A URL outside them is never requested.
 * @param {string} url
 * @param {readonly string[]} patterns
 * @returns {boolean}
 */
export function hostCovered(url, patterns) {
  let parsed;
  try {
    parsed = new URL(url);
  } catch {
    return false;
  }
  const scheme = parsed.protocol.replace(/:$/, "");
  const host = parsed.hostname.toLowerCase();
  for (const pattern of patterns) {
    const match = /^(\*|https?):\/\/([^/]+)\//.exec(pattern);
    if (match === null) continue;
    const patternScheme = /** @type {string} */ (match[1]);
    const patternHost = /** @type {string} */ (match[2]).toLowerCase().replace(/:\d+$/, "");
    if (patternScheme === "*" ? !["http", "https"].includes(scheme) : patternScheme !== scheme) continue;
    if (patternHost === "*") return true;
    if (patternHost.startsWith("*.")) {
      const domain = patternHost.slice(2);
      if (host === domain || host.endsWith(`.${domain}`)) return true;
    } else if (host === patternHost) {
      return true;
    }
  }
  return false;
}

/**
 * Whether a redirect target may be requested: a host the manifest covers that the rule of the
 * extension's own requests ({@link applyRefererRule}) covers as well — for TikTok's origin one of
 * {@link TIKTOK_DOMAINS} or a subdomain, for the test server's (test mode) that origin itself.
 * Without `base`, the manifest's hosts alone decide.
 * @param {string} url
 * @param {readonly string[]} patterns the manifest's host permissions
 * @param {string} [base] TikTok's origin, or the test server's
 * @returns {boolean}
 */
export function redirectTargetAllowed(url, patterns, base) {
  if (!hostCovered(url, patterns)) return false;
  if (base === undefined) return true;
  const origin = base.replace(/\/+$/, "");
  if (origin !== TIKTOK_BASE_URL) return url.startsWith(`${origin}/`);
  const host = hostOf(url).toLowerCase();
  return TIKTOK_DOMAINS.some((domain) => host === domain || host.endsWith(`.${domain}`));
}

/**
 * The numeric `Content-Length` of an identity-encoded body, or null (`_content_length`): absent,
 * not a number, or under another `Content-Encoding` (the header then counts the encoded stream,
 * while the body handed over is the decoded one).
 * @param {{get(name: string): string | null}} headers
 * @returns {number | null}
 */
export function contentLength(headers) {
  const encoding = (headers.get("content-encoding") ?? "").trim().toLowerCase();
  if (!IDENTITY_ENCODINGS.has(encoding)) return null;
  const value = (headers.get("content-length") ?? "").trim();
  return /^[0-9]+$/.test(value) ? Number(value) : null;
}

const SECRET_RE =
  /\b(cookies?|sessionid(?:_ss)?|sid_tt|sid_guard|uid_tt|mstoken|ttwid|tt_chain_token|passport_csrf_token|odin_tt|tt_csrf_token|_signature|x-bogus|verifyfp)\b\s*[:=]\s*[^\s;,&]+/gi;
const URL_RE = /https?:\/\/[^\s"'<>]+/g;

/**
 * The first non-empty line of an error text with every URL cut back to scheme, host and path and
 * every cookie- or token-like value blanked, at most 300 characters (`downloader.sanitize_error`).
 * @param {string} text
 * @returns {string}
 */
export function sanitizeError(text) {
  const redacted = text
    .replace(URL_RE, (url) => url.replace(/[?#].*$/s, ""))
    .replace(SECRET_RE, (_match, key) => `${key}=<redacted>`);
  const lines = redacted
    .trim()
    .split(/\r\n|\r|\n/)
    .map((line) => line.trim())
    .filter((line) => line);
  let first = lines[0] ?? "unknown error";
  if (first.length > MAX_MESSAGE_LEN) first = `${first.slice(0, MAX_MESSAGE_LEN - 1)}…`;
  return first;
}

/**
 * The short-served file a failed verification reveals, or null: the reason is `duration <a> s,
 * expected <e> s` with `a < e` AND the body is the whole file by the list's size (`size` within
 * {@link LISTED_SIZE_TOLERANCE} of one of `sizes`, {@link listedSizes}). Any other mismatch is
 * what it was (`download looks incomplete or wrong: …`).
 * @param {string} reason what `verifyVideo` answered
 * @param {number} size the body's length
 * @param {readonly number[]} sizes the list's sizes for the episode
 * @returns {{actual: string, expected: string} | null} the durations as the reason prints them
 */
export function servedShort(reason, size, sizes) {
  const match = DURATION_REASON_RE.exec(reason);
  if (match === null) return null;
  const actual = /** @type {string} */ (match[1]);
  const expected = /** @type {string} */ (match[2]);
  if (!(Number(actual) < Number(expected))) return null;
  const whole = (/** @type {number} */ listed) =>
    Number.isFinite(listed) && Math.abs(size - listed) <= LISTED_SIZE_TOLERANCE * listed;
  if (!sizes.some(whole)) return null; // `Infinity <= Infinity` would name every short body short-served
  return { actual, expected };
}

/**
 * An error as one safe line (`_one_line`): its message, else its class name.
 * @param {unknown} error
 * @returns {string}
 */
export function oneLine(error) {
  if (error instanceof Error) return sanitizeError(error.message || error.name);
  return sanitizeError(String(error));
}

/**
 * A fresh {@link AttemptRecord} of a candidate URL, nothing known yet: the URL with its query
 * stripped (TikTok signs the query — `X-Bogus`, `_signature`, `msToken`, …: never in a report),
 * its host and its `expire`.
 * @param {string} url
 * @returns {AttemptRecord}
 */
export function attemptRecord(url) {
  return {
    url: url.replace(/[?#].*$/s, ""),
    host: hostOf(url),
    url_expiry: urlExpiry(url),
    requested: false,
    redirect_hops: null,
    http_status: null,
    content_type: null,
    content_length: null,
    received_bytes: null,
    outcome: "",
  };
}

/** A transfer that stopped before its end: the body is incomplete. */
class TruncatedTransfer extends Error {
  constructor() {
    super("the transfer was cut short");
    this.name = "TruncatedTransfer";
  }
}

/**
 * The whole body of a response, read chunk by chunk; a stream that errors (the connection
 * dropped: Chrome checks the `Content-Length` itself) or stalls for `idleMs` throws
 * {@link TruncatedTransfer}; more than `maxBytes` stops reading and returns what came (the caller
 * then sees the length).
 * @param {Response} response
 * @param {{idleMs?: number, maxBytes?: number}} [limits]
 * @returns {Promise<Uint8Array>}
 */
export async function readBody(response, limits = {}) {
  const idleMs = limits.idleMs ?? IDLE_TIMEOUT_MS;
  const maxBytes = limits.maxBytes ?? Number.POSITIVE_INFINITY;
  if (response.body === null) return new Uint8Array(0);
  const reader = response.body.getReader();
  /** @type {Uint8Array[]} */
  const chunks = [];
  let total = 0;
  try {
    for (;;) {
      /** @type {ReturnType<typeof setTimeout> | undefined} */
      let timer;
      const stalled = new Promise((_resolve, reject) => {
        timer = setTimeout(() => reject(new TruncatedTransfer()), idleMs);
      });
      let step;
      try {
        step = await Promise.race([reader.read(), stalled]);
      } catch {
        throw new TruncatedTransfer();
      } finally {
        clearTimeout(timer);
      }
      const { done, value } = /** @type {ReadableStreamReadResult<Uint8Array>} */ (step);
      if (done) break;
      chunks.push(value);
      total += value.length;
      if (total > maxBytes) break;
    }
  } finally {
    reader.cancel().catch(() => undefined);
  }
  const body = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.length;
  }
  return body;
}

/**
 * @typedef {{ok: true, data: Uint8Array, kind: import("../lib/mp4.js").ImageKind} | {ok: false, note: string}} ImageResult
 *
 * @typedef {object} ImageOptions
 * @property {typeof fetch} fetch
 * @property {readonly string[]} hostPatterns the manifest's host permissions
 * @property {number} [idleMs]
 * @property {import("./redirects.js").RedirectTracker | null} [redirects] where redirects are learnt
 *   (default: the page's tracker, `pageRedirects()`); null: none is followed
 * @property {string} [baseUrl] TikTok's origin, or the test server's: a redirect is followed only
 *   where the rule of the extension's own requests applies ({@link redirectTargetAllowed})
 */

/**
 * One image GET of the extension's own (the downloader's cover of an episode): only to a host the
 * manifest covers, a redirect followed only the safe way (`./redirects.js`:
 * a known, allowed target, at most five hops, each requested like the first), with the session's
 * cookies; at most {@link MAX_COVER_BYTES} read, accepted per `thumbnails.image_kind` (the bytes
 * first) from {@link MIN_IMAGE_BYTES} on. Never throws: a failure is `{ok: false, note: "; cover:
 * <reason>"}`, host names only.
 * @param {string} url
 * @param {ImageOptions} options
 * @returns {Promise<ImageResult>}
 */
export async function fetchImage(url, options) {
  const host = hostOf(url);
  if (!hostCovered(url, options.hostPatterns)) {
    return { ok: false, note: `; cover: ${host} is not a host this extension may contact` };
  }
  try {
    let response;
    try {
      ({ response } = await fetchFollowing(url, {
        fetch: options.fetch,
        init: { credentials: "include", cache: "no-store", redirect: "manual", headers: { Accept: "image/*,*/*" } },
        redirects: options.redirects === undefined ? pageRedirects() : options.redirects,
        allowed: (target) => redirectTargetAllowed(target, options.hostPatterns, options.baseUrl),
      }));
    } catch (error) {
      if (error instanceof RedirectRefused) return { ok: false, note: `; cover: ${error.message}` };
      throw error;
    }
    if (response.status !== 200) {
      await response.body?.cancel().catch(() => undefined);
      return { ok: false, note: `; cover: HTTP ${response.status} from ${host}` };
    }
    const contentType = response.headers.get("content-type") ?? "";
    const data = await readBody(response, { idleMs: options.idleMs, maxBytes: MAX_COVER_BYTES });
    const kind = imageKind(data, contentType);
    if (kind === null || data.length < MIN_IMAGE_BYTES) {
      return { ok: false, note: `; cover: ${imageProblem(data, contentType)} from ${host}` };
    }
    if (data.length > MAX_COVER_BYTES) return { ok: false, note: "; cover: too large, not kept" };
    return { ok: true, data, kind };
  } catch (error) {
    return { ok: false, note: `; cover: ${oneLine(error)}` };
  }
}

/**
 * The session rule of the extension's own requests to TikTok's hosts: `Referer: <base>/` set and
 * `Origin` removed — what the Python browser engine's Playwright request and yt-dlp send (no
 * `Origin`). Chrome may add `Origin: chrome-extension://<id>` to a request of an extension page (it
 * does to a POST; its GETs to a host the extension may contact carry none today): with the rule,
 * TikTok's CDN never sees one, whatever Chrome does. Its initiator is the extension itself, so no
 * request of TikTok's page is ever touched; production covers every one of {@link TIKTOK_DOMAINS},
 * test mode the test origin.
 * @param {string} base TikTok's origin (the fake server's in test mode)
 * @returns {chrome.declarativeNetRequest.Rule}
 */
export function refererRule(base) {
  const origin = base.replace(/\/+$/, "");
  /** @type {chrome.declarativeNetRequest.RuleCondition} */
  const condition = {
    initiatorDomains: [chrome.runtime.id],
    resourceTypes: ["xmlhttprequest", "other"],
  };
  if (origin === TIKTOK_BASE_URL) condition.requestDomains = [...TIKTOK_DOMAINS];
  else condition.urlFilter = `|${origin}/`;
  return {
    id: REFERER_RULE_ID,
    priority: 1,
    action: {
      type: "modifyHeaders",
      requestHeaders: [
        { header: "Referer", operation: "set", value: `${origin}/` },
        { header: "Origin", operation: "remove" },
      ],
    },
    condition,
  };
}

/**
 * Install (or replace) {@link refererRule}. Called before every job; session rules end with the
 * browser.
 * @param {string} base TikTok's origin (the fake server's in test mode)
 * @returns {Promise<void>}
 */
export async function applyRefererRule(base) {
  await chrome.declarativeNetRequest.updateSessionRules({
    removeRuleIds: [REFERER_RULE_ID],
    addRules: [refererRule(base)],
  });
}

// ------------------------------------------------------------------- Chrome's downloads

/**
 * Chrome re-checks whether its downloaded files still exist when an extension searches its
 * downloads — but at most once every 10 s, counted in whole seconds (its
 * `kFileExistenceRateLimitSeconds`); a search sooner than that reads the old answer, so a file
 * deleted a moment ago would still count as on disk.
 */
export const EXISTENCE_CHECK_RATE_LIMIT_S = 10;

/**
 * @typedef {object} ExistenceChecks When one of this page's searches last made Chrome re-check its
 * files, as far as the page can tell (Chrome's own rule applied to the page's searches).
 * @property {number} lastMs milliseconds since the epoch; -Infinity before the first search
 */

/** @type {ExistenceChecks} the page's (every view and every save share it) */
const pageExistenceChecks = { lastMs: Number.NEGATIVE_INFINITY };

/**
 * `chrome.downloads.search`, noting whether this call makes Chrome re-check its files (Chrome's
 * rule: more than {@link EXISTENCE_CHECK_RATE_LIMIT_S} whole seconds since the last check).
 * @param {typeof chrome.downloads} api
 * @param {chrome.downloads.DownloadQuery} query
 * @param {ExistenceChecks} [checks]
 * @param {number} [nowMs]
 * @returns {Promise<chrome.downloads.DownloadItem[]>}
 */
function searchDownloads(api, query, checks = pageExistenceChecks, nowMs = Date.now()) {
  if (Math.floor(nowMs / 1000) - Math.floor(checks.lastMs / 1000) > EXISTENCE_CHECK_RATE_LIMIT_S) {
    checks.lastMs = nowMs;
  }
  return api.search(query);
}

/**
 * What Chrome's download history says, taken once per series (`refresh`) and kept up to date with
 * the files this run saves: which recorded download still exists (the state's {@link exists}
 * answer) and which completed download sits exactly at a target path ({@link completedAt}).
 */
export class DownloadsView {
  /**
   * @param {{api?: typeof chrome.downloads, sleep?: (seconds: number) => Promise<void>, existenceDelayMs?: number, rateLimitS?: number, now?: () => number, checks?: ExistenceChecks}} [options]
   *   `rateLimitS` Chrome's {@link EXISTENCE_CHECK_RATE_LIMIT_S} (0, test mode only: never wait for
   *   it); `now` in milliseconds (`Date.now`); `checks` the page's existence checks by default
   */
  constructor(options = {}) {
    this.api = options.api ?? chrome.downloads;
    this.sleep = options.sleep ?? ((seconds) => sleepSeconds(seconds));
    this.existenceDelayMs = options.existenceDelayMs ?? 300;
    this.rateLimitS = options.rateLimitS ?? EXISTENCE_CHECK_RATE_LIMIT_S;
    this.now = options.now ?? (() => Date.now());
    this.checks = options.checks ?? pageExistenceChecks;
    /** whether this view (one per job) made Chrome check its files already */
    this.checked = false;
    /** @type {Map<number, chrome.downloads.DownloadItem>} */
    this.byId = new Map();
  }

  /**
   * Make Chrome check whether its downloaded files still exist, wait for the answer, then read the
   * completed downloads. The view's first refresh — a job's — first waits, when one of this page's
   * searches made Chrome check less than {@link EXISTENCE_CHECK_RATE_LIMIT_S} s ago, until its rate
   * limit lets a search check again (only waiting, never a request): a file deleted since the last
   * job is then seen as gone.
   * @returns {Promise<void>}
   */
  async refresh() {
    if (!this.checked && this.rateLimitS > 0) {
      const allowedAtMs = (Math.floor(this.checks.lastMs / 1000) + this.rateLimitS + 1) * 1000;
      const waitMs = allowedAtMs - this.now();
      if (waitMs > 0) await this.sleep(waitMs / 1000);
    }
    this.checked = true;
    await searchDownloads(this.api, { limit: 1 }, this.checks, this.now());
    await this.sleep(this.existenceDelayMs / 1000);
    const items = await searchDownloads(this.api, { state: "complete", limit: 0 }, this.checks, this.now());
    this.byId = new Map(items.map((item) => [item.id, item]));
  }

  /**
   * The state's "file still exists" answer: the entry's download is complete, is the very file the
   * entry recorded (Chrome hands its ids out again once its download history is cleared) and that
   * file still exists.
   * @param {{download_id?: number | null, path?: string | null}} entry
   * @returns {boolean}
   */
  exists(entry) {
    if (entry.download_id === null || entry.download_id === undefined) return false;
    const item = this.byId.get(entry.download_id);
    return item !== undefined && item.state === "complete" && item.exists && item.filename === entry.path;
  }

  /**
   * The newest completed download that still exists at exactly `relative` (`DramaFetch/<folder>/
   * <file>`, below any Downloads folder; Windows paths compared with `/`), or null.
   * @param {string} relative
   * @returns {chrome.downloads.DownloadItem | null}
   */
  completedAt(relative) {
    /** @type {chrome.downloads.DownloadItem | null} */
    let found = null;
    for (const item of this.byId.values()) {
      if (item.state !== "complete" || !item.exists) continue;
      const path = item.filename.replace(/\\/g, "/");
      if (path !== relative && !path.endsWith(`/${relative}`)) continue;
      if (found === null || item.id > found.id) found = item;
    }
    return found;
  }

  /**
   * A file this run saved.
   * @param {chrome.downloads.DownloadItem} item
   */
  remember(item) {
    this.byId.set(item.id, item);
  }
}

/** A save Chrome refused or interrupted; the message is Chrome's reason. */
export class SaveError extends Error {
  /** @param {string} message */
  constructor(message) {
    super(message);
    this.name = "SaveError";
  }
}

/**
 * Wait until a download leaves `in_progress`; the final item.
 * @param {number} id
 * @param {typeof chrome.downloads} api
 * @returns {Promise<chrome.downloads.DownloadItem>}
 */
function waitForDownload(id, api) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const settle = async () => {
      try {
        const [item] = await searchDownloads(api, { id });
        if (settled) return;
        if (item === undefined) {
          settled = true;
          api.onChanged.removeListener(listener);
          reject(new SaveError("the download disappeared"));
        } else if (item.state !== "in_progress") {
          settled = true;
          api.onChanged.removeListener(listener);
          resolve(item);
        }
      } catch (error) {
        if (!settled) {
          settled = true;
          api.onChanged.removeListener(listener);
          reject(error);
        }
      }
    };
    /** @param {chrome.downloads.DownloadDelta} delta */
    const listener = (delta) => {
      if (delta.id === id && delta.state !== undefined) void settle();
    };
    api.onChanged.addListener(listener);
    void settle(); // it may be complete already
  });
}

/**
 * Save bytes through `chrome.downloads` at `filename` (relative to the Downloads folder;
 * `uniquify`: never overwrite a file), wait for it to complete, and return what Chrome saved.
 * @param {Uint8Array} bytes
 * @param {string} mime
 * @param {string} filename
 * @param {typeof chrome.downloads} [api]
 * @returns {Promise<chrome.downloads.DownloadItem>}
 */
export async function saveFile(bytes, mime, filename, api = chrome.downloads) {
  const url = URL.createObjectURL(new Blob([/** @type {Uint8Array<ArrayBuffer>} */ (bytes)], { type: mime }));
  try {
    const id = await api.download({ url, filename, conflictAction: "uniquify", saveAs: false });
    const item = await waitForDownload(id, api);
    if (item.state !== "complete") throw new SaveError(item.error || "INTERRUPTED");
    return item;
  } finally {
    URL.revokeObjectURL(url);
  }
}

// ------------------------------------------------------------------------- the engine

/**
 * @typedef {object} DownloaderConfig
 * @property {string} [baseUrl] TikTok's origin (the fake server's in test mode)
 * @property {string} quality `compatible` or `best`
 * @property {string} thumbnail `embed`, `both`, `file` or `none`
 * @property {string} nameFormat
 * @property {boolean} includeLocked
 * @property {boolean} [askGuessed] ask TikTok anyway for the episodes DramaFetch's own rules only
 *   GUESSED were locked (`Episode.guessedLock`: a short header and/or no play address, no price,
 *   entitlement, TikTok lock or DRM clue) — 3.0.1, the `selection` job a **Retry** of such
 *   episodes queues: what `includeLocked` does, for those episodes only; one the list now shows
 *   with a price, a TikTok lock flag or DRM stays skipped as locked, no request
 * @property {readonly string[]} hostPatterns the manifest's host permissions
 * @property {DownloadsView} view
 * @property {(ref: SeriesRef) => Promise<Series>} rediscover the in-run re-discovery
 * @property {() => number} [now] wall-clock seconds (play URL expiry)
 * @property {typeof fetch} [fetch]
 * @property {(bytes: Uint8Array, mime: string, filename: string) => Promise<chrome.downloads.DownloadItem>} [save]
 * @property {(text: string) => void} [onStatus] what the downloader is doing (for the UI)
 * @property {number} [idleMs]
 * @property {import("./redirects.js").RedirectTracker | null} [redirects] where the redirects of its
 *   requests are learnt (default: the page's tracker, `pageRedirects()`); null: none is followed
 * @property {import("./sitediscovery.js").SiteNet} [siteNet] 5.1.0: the network of DramaBox and
 *   NetShort (`sitediscovery.siteNetwork`): a site's episode is fetched through it alone; without
 *   one, a site's episode fails with no request
 * @property {(seconds: number) => Promise<void>} [sleep] the pause before a site episode's own page
 *   is read (the page's cancellable sleep)
 * @property {import("../lib/pacing.js").Rng} [rng]
 * @property {number} [pageDelayS] the list-page pause before a site page read (0.8 s; test mode only
 *   lower)
 */

/**
 * Downloads one episode at a time from the play URLs its item carries (`BrowserDownloader`) — or,
 * for a DramaBox or NetShort episode, from its site (`SiteDownloader`, 5.1.0).
 */
export class Downloader {
  /** @param {DownloaderConfig} config */
  constructor(config) {
    this.config = config;
    this.now = config.now ?? (() => Date.now() / 1000);
    this.fetch = config.fetch ?? ((input, init) => fetch(input, init));
    this.save = config.save ?? ((bytes, mime, filename) => saveFile(bytes, mime, filename));
    this.redirects = config.redirects === undefined ? pageRedirects() : config.redirects;
    this.sleep = config.sleep ?? ((/** @type {number} */ seconds) => sleepSeconds(seconds));
    this.rng = config.rng ?? defaultRng;
    /** a site episode's own pages read so far (each one a fresh record; `SiteDownloader.page_reads`) */
    this.pageReads = 0;
    /** @type {Map<string, Map<string, Record<string, unknown>>>} series id → item id → its newest fresh item */
    this.freshItems = new Map();
    /** @type {Set<string>} series whose re-discovery failed in this run: never asked again */
    this.failedRefreshes = new Set();
    /** in-run re-discoveries made so far */
    this.refreshes = 0;
    /** @type {Map<string, EpisodeTrace>} `<series id>:<number>` → what this run recorded of the episode */
    this.traces = new Map();
  }

  /**
   * What this run recorded of an episode's download (the attempts, the re-discoveries), or null
   * before its download began. One Downloader lives for one job, so a retry in a later job starts
   * clean.
   * @param {Episode} episode
   * @returns {EpisodeTrace | null}
   */
  traceOf(episode) {
    return this.traces.get(traceKey(episode)) ?? null;
  }

  /**
   * A series of the job is finished: release what the run kept for it — the traces of its
   * episodes and its fresh list. Nothing asks for them again (a job downloads a series once, and
   * the report took what it reads before); the count of refreshes and the memory of a failed
   * refresh stay.
   * @param {string} seriesId
   */
  forgetSeries(seriesId) {
    this.freshItems.delete(seriesId);
    const prefix = `${seriesId}:`;
    for (const key of [...this.traces.keys()]) if (key.startsWith(prefix)) this.traces.delete(key);
  }

  /**
   * The episode's trace, started when missing (the recording never changes what is decided).
   * @param {Episode} episode
   * @returns {EpisodeTrace}
   */
  trace(episode) {
    const key = traceKey(episode);
    let trace = this.traces.get(key);
    if (trace === undefined) {
      trace = { attempts: [], refreshes: [] };
      this.traces.set(key, trace);
    }
    return trace;
  }

  /**
   * The episode's file name without extension (the extension's limits: `lib/naming`).
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @returns {string}
   */
  stem(episode, context) {
    return episodeStem(episode, { nameFormat: this.config.nameFormat, seriesName: context.seriesName });
  }

  /**
   * The path the episode's video is saved at, relative to the Downloads folder.
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @returns {string}
   */
  target(episode, context) {
    return downloadFilename(context.folder, this.stem(episode, context), "mp4");
  }

  /**
   * The SKIPPED_EXISTS result of an episode whose video Chrome's history shows completed at
   * exactly its target path and still there (`existing_file_result`), or null. No request.
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @returns {DownloadResult | null}
   */
  existingResult(episode, context) {
    const item = this.config.view.completedAt(this.target(episode, context));
    if (item === null) return null;
    return {
      episode,
      status: SKIPPED_EXISTS,
      path: item.filename,
      message: `already exists: ${fileBaseName(item.filename)}`,
      downloadId: item.id,
    };
  }

  /**
   * Whether this run asks TikTok for the episode: one the session may play, or a locked one with
   * `includeLocked` — or (3.0.1, `askGuessed`) one DramaFetch's own rules only guessed was locked
   * (`Episode.guessedLock`). Every other locked episode is skipped without a request. A locked
   * episode of DramaBox or NetShort is never asked for (5.1.0, `models.skips_locked`): neither
   * `includeLocked` nor `askGuessed` reaches a site.
   * @param {{access: string, guessedLock?: boolean, seriesId?: string}} episode
   * @returns {boolean}
   */
  asks(episode) {
    if (episode.access !== "locked") return true;
    if (episode.seriesId !== undefined && siteOfSeries(episode.seriesId) !== null) return false;
    if (this.config.includeLocked) return true;
    return this.config.askGuessed === true && episode.guessedLock === true;
  }

  /**
   * Whether the episode needs the network (`engine._needs_network`): not locked (unless
   * includeLocked, or — `askGuessed` — a lock DramaFetch only guessed: {@link asks}) and not
   * already saved.
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @returns {boolean}
   */
  needsNetwork(episode, context) {
    if (!this.asks(episode)) return false;
    return this.existingResult(episode, context) === null;
  }

  /**
   * Download one episode. Every failure is a result, except the user's Stop and a listing the page
   * refused for storage before any request (`StorageRefusedError`, by name): both are the run's.
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @returns {Promise<DownloadResult>}
   */
  async download(episode, context) {
    this.traces.set(traceKey(episode), { attempts: [], refreshes: [] }); // a fresh trace per download
    const site = siteOfSeries(episode.seriesId);
    if (!this.asks(episode)) {
      if (site === null) return lockedResult(episode);
      // a site's words, and under includeLocked that DramaFetch never asks the site for it
      return failure(episode, SKIPPED_LOCKED, lockedMessage(site, episode, { includeLocked: this.config.includeLocked }));
    }
    const existing = this.existingResult(episode, context);
    if (existing !== null) return existing;
    try {
      return site !== null ? await this.downloadFromSite(site, episode, context) : await this.downloadEpisode(episode, context);
    } catch (error) {
      // the user's Stop; a fresh list the page refused because a write was refused: no request
      // went out, so this is the run's storage stop, never a failed attempt
      if (error instanceof Error && (error.name === "StopRequested" || error.name === "StorageRefusedError")) throw error;
      let status = /** @type {import("../lib/messages.js").Status} */ (FAILED);
      if (error instanceof LoginRequiredError) status = FAILED_LOGIN;
      else if (error instanceof RateLimitedError) status = FAILED_RATE_LIMITED;
      else if (error instanceof ChallengeError) status = FAILED_BLOCKED;
      return { episode, status, path: null, message: oneLine(error) };
    }
  }

  /**
   * `BrowserDownloader._download`.
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @returns {Promise<DownloadResult>}
   */
  async downloadEpisode(episode, context) {
    /** @type {Set<string>} every URL requested for this episode: its budget */
    const tried = new Set();
    let refreshed = false;
    let candidates = this.usableCandidates(episode.raw);
    if (candidates.length === 0) {
      refreshed = true;
      const refused = await this.refresh(episode, tried);
      if (refused !== null) return refused;
      candidates = this.usableCandidates(episode.raw);
      if (candidates.length === 0) {
        return failure(episode, FAILED_UNAVAILABLE, `${UNAVAILABLE_MESSAGE} (no play url, even in a fresh episode list)`);
      }
    }
    let { result, last } = await this.tryCandidates(episode, context, candidates, tried);
    if (result !== null) return result;
    /** @type {Attempt} */
    let attempt = last ?? { reason: "no play url could be requested", unavailable: true };
    if (!refreshed && attempt.unavailable && tried.size < MAX_GETS_PER_EPISODE) {
      let refused;
      try {
        refused = await this.refresh(episode, tried);
      } catch (error) {
        if (error instanceof LoginRequiredError || error instanceof RateLimitedError || error instanceof ChallengeError) {
          throw error;
        }
        if (error instanceof DiscoveryError) {
          return failure(episode, FAILED, `${attempt.reason}; refreshing the episode list failed: ${oneLine(error)}`);
        }
        throw error;
      }
      if (refused !== null) return refused;
      const fresh = this.usableCandidates(episode.raw).filter((url) => !tried.has(url));
      if (fresh.length > 0) {
        ({ result, last } = await this.tryCandidates(episode, context, fresh, tried));
        if (result !== null) return result;
        attempt = last ?? attempt;
      }
    }
    return failureOf(episode, attempt, UNAVAILABLE_MESSAGE);
  }

  /**
   * `_try_candidates`: GET the candidates in order within the episode's budget, until one yields a
   * video that passes every check (saved: DONE) or the server rate-limits; else why the last one
   * was no good.
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @param {string[]} candidates
   * @param {Set<string>} tried
   * @returns {Promise<{result: DownloadResult | null, last: Attempt | null}>}
   */
  async tryCandidates(episode, context, candidates, tried) {
    /** @type {Attempt | null} */
    let last = null;
    const trace = this.trace(episode);
    for (const url of candidates) {
      if (tried.size >= MAX_GETS_PER_EPISODE) break;
      const host = hostOf(url);
      tried.add(url); // the hops of its redirects are no further candidates
      const record = attemptRecord(url); // what the report will say of this URL: filled as decided
      trace.attempts.push(record);
      if (!hostCovered(url, this.config.hostPatterns)) {
        // never requested, yet counted like Python's `tried` (which requests every candidate):
        // the budget, the fresh-list condition and `cacheSpent` see the same set
        last = { reason: `${host} is not a host this extension may contact`, unavailable: true };
        record.outcome = ATTEMPT_NOT_REQUESTED;
        continue;
      }
      this.config.onStatus?.(`E${String(episode.number).padStart(2, "0")}: ${host}`);
      record.requested = true;
      /** @type {Response} */
      let response;
      try {
        let hops;
        ({ response, hops } = await fetchFollowing(url, {
          fetch: this.fetch,
          init: { credentials: "include", cache: "no-store", redirect: "manual", headers: { Accept: "*/*" } },
          redirects: this.redirects,
          allowed: (target) => this.redirectAllowed(target),
        }));
        record.redirect_hops = hops;
      } catch (error) {
        if (error instanceof RedirectRefused && error.kind === "target") {
          // a redirect to a target the extension may not request counts like a denied URL: the
          // next candidate (this URL is spent)
          last = { reason: error.message, unavailable: true };
          record.outcome = `${ATTEMPT_REDIRECT_REFUSED_PREFIX}${error.message}`;
          continue;
        }
        // a redirect loop, more than MAX_REDIRECTS hops, or a fetch that threw: where Playwright's
        // request raises in `_try_candidates` — FAILED at once, no next mirror, no fresh list
        last = {
          reason: error instanceof RedirectRefused ? error.message : `no response (${oneLine(error)}) from ${host}`,
          unavailable: false,
        };
        record.outcome =
          error instanceof RedirectRefused
            ? `${ATTEMPT_REDIRECT_REFUSED_PREFIX}${error.message}`
            : `${ATTEMPT_NO_RESPONSE_PREFIX}${oneLine(error)}`;
        break;
      }
      const judged = await this.judgeAnswer(episode, context, response, host, record, {
        rateLimitMessage: MEDIA_RATE_LIMIT_MESSAGE,
        durationS: episode.durationS,
        cover: (cover) => this.fetchCover(cover),
        coverUrl: episode.coverUrl,
      });
      if ("result" in judged) return { result: judged.result, last: null };
      last = judged.attempt;
      if (judged.attempt.unavailable) continue; // not this URL: the next one
      break; // the server failing, the network: no next mirror, no fresh list
    }
    return { result: null, last };
  }

  /**
   * What one answer of a candidate URL decides, in this order (`fetched.status_outcome` and
   * `fetched.body_outcome`, shared by TikTok's path and the sites' since 5.1.0): a 429 is
   * FAILED_RATE_LIMITED with `options.rateLimitMessage` (a stop, and the cooldown); any other
   * status an {@link Attempt} — `unavailable` for a denied one (403/404/410: the next candidate),
   * else not (the server failing); then the body: a transfer cut off, or one shorter or longer
   * than an identity-encoded `Content-Length`, is an incomplete attempt (no next mirror); a body
   * that is no video an unavailable one; encrypted tracks FAILED_UNAVAILABLE with `DRM_MESSAGE`,
   * nothing saved; a body `verifyVideo` refuses against `options.durationS` FAILED (or, the whole
   * file by the list's size with a header that plays less, FAILED_UNAVAILABLE short-served),
   * nothing saved; else {@link keep} — the cover through `options.cover`, the save. `maxBytes`
   * (the sites': {@link MAX_MEDIA_BYTES}) refuses a larger body, announced or sent, as the Python
   * transport does. Every decision is written into `record`.
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @param {Response} response
   * @param {string} host the host named in the messages
   * @param {AttemptRecord} record
   * @param {{rateLimitMessage: string, durationS: number | null, cover: (url: string) => Promise<ImageResult>,
   *   coverUrl: string | null, maxBytes?: number}} options
   * @returns {Promise<{result: DownloadResult} | {attempt: Attempt}>}
   */
  async judgeAnswer(episode, context, response, host, record, options) {
    const status = response.status;
    record.http_status = status;
    record.content_type = response.headers.get("content-type");
    record.content_length = contentLength(response.headers);
    if (status === 429) {
      await response.body?.cancel().catch(() => undefined);
      record.outcome = ATTEMPT_RATE_LIMITED;
      return { result: failure(episode, FAILED_RATE_LIMITED, options.rateLimitMessage) };
    }
    if (status !== 200) {
      await response.body?.cancel().catch(() => undefined);
      record.outcome = `${ATTEMPT_HTTP_PREFIX}${status}`;
      return { attempt: { reason: `HTTP ${status} from ${host}`, unavailable: DENIED_STATUSES.has(status) } };
    }
    const contentType = response.headers.get("content-type") ?? "";
    const announced = contentLength(response.headers);
    if (options.maxBytes !== undefined && announced !== null && announced > options.maxBytes) {
      await response.body?.cancel().catch(() => undefined);
      record.outcome = `${host} announced ${announced} bytes, more than DramaFetch reads`;
      throw new Error(record.outcome); // the episode fails with it (`download`), as in Python
    }
    /** @type {Uint8Array} */
    let body;
    try {
      body = await readBody(response, { idleMs: this.config.idleMs, maxBytes: options.maxBytes });
    } catch {
      record.outcome = `${ATTEMPT_TRUNCATED_PREFIX}the transfer was cut short)`;
      // the network, not this URL: no next mirror, no fresh list
      return { attempt: { reason: `truncated body (the transfer was cut short) from ${host}`, unavailable: false, incomplete: true } };
    }
    if (options.maxBytes !== undefined && body.length > options.maxBytes) {
      record.outcome = `${host} sent more than DramaFetch reads`;
      throw new Error(record.outcome);
    }
    record.received_bytes = body.length;
    if (announced !== null && announced !== body.length) {
      record.outcome = `${ATTEMPT_TRUNCATED_PREFIX}${body.length} of ${announced} bytes)`;
      return {
        attempt: { reason: `truncated body (${body.length} of ${announced} bytes) from ${host}`, unavailable: false, incomplete: true },
      };
    }
    const problem = bodyProblem(body, contentType);
    if (problem !== null) {
      record.outcome = `${ATTEMPT_NOT_VIDEO_PREFIX}${problem}`;
      return { attempt: { reason: `${problem} from ${host}`, unavailable: true } };
    }
    const encrypted = drmProblem(body); // always: DramaFetch never keeps encrypted media
    if (encrypted !== null) {
      record.outcome = ATTEMPT_ENCRYPTED;
      return { result: failure(episode, FAILED_UNAVAILABLE, encrypted) };
    }
    const invalid = verifyVideo(body, options.durationS); // always on: a bad file is never saved
    if (invalid !== null) {
      // the whole file by the list's size, a header that plays less: the episode is served short
      // — named, never saved, never rewritten (the next listing decides again)
      const served = servedShort(invalid, body.length, listedSizes(episode.raw));
      if (served !== null) {
        record.outcome = `${ATTEMPT_SHORT_HEADER_PREFIX}${served.actual} s of ${served.expected} s`;
        const message = shortServedMessage(body.length, served.actual, served.expected);
        return { result: failure(episode, FAILED_UNAVAILABLE, message) };
      }
      record.outcome = `${ATTEMPT_VERIFY_FAILED_PREFIX}${invalid}`;
      return { result: failure(episode, FAILED, `${INCOMPLETE_PREFIX}${invalid}`) };
    }
    const kept = await this.keep(episode, context, body, options.cover, options.coverUrl);
    record.outcome = kept.status === DONE ? ATTEMPT_SAVED : `${ATTEMPT_NOT_SAVED_PREFIX}${kept.message}`;
    return { result: kept };
  }

  /**
   * The verified video: the cover (one GET through `coverOf`, unless `none` or no `coverUrl`),
   * embedded and/or kept as a file per the cover mode, then the save; DONE with `saved <name> (<n>
   * MiB)` and the cover note.
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @param {Uint8Array} body
   * @param {(url: string) => Promise<ImageResult>} [coverOf] the one cover GET (TikTok's by default)
   * @param {string | null} [coverUrl] the cover's address (the episode's by default)
   * @returns {Promise<DownloadResult>}
   */
  async keep(episode, context, body, coverOf = (url) => this.fetchCover(url), coverUrl = episode.coverUrl) {
    const stem = this.stem(episode, context);
    let video = body;
    let note = "";
    /** @type {{data: Uint8Array, kind: import("../lib/mp4.js").ImageKind} | null} */
    let coverFile = null;
    const thumbnail = this.config.thumbnail;
    if (thumbnail !== "none" && coverUrl) {
      const cover = await coverOf(coverUrl);
      if (cover.ok) {
        const embed = thumbnail === "embed" || thumbnail === "both";
        if (!embed) {
          coverFile = cover;
          note = " + cover file";
        } else if (cover.kind === "webp") {
          coverFile = cover;
          note = "; cover: webp cannot be embedded; saved as file";
        } else {
          try {
            video = embedCover(body, cover.data, cover.kind, `${stem}.mp4`);
            if (thumbnail === "both") {
              coverFile = cover;
              note = " + cover embedded + file";
            } else {
              note = " + cover embedded";
            }
          } catch (error) {
            if (!(error instanceof ThumbnailError)) throw error;
            video = body;
            coverFile = cover;
            note = `; cover: could not embed (${error.message}); saved as file`;
          }
        }
      } else {
        note = cover.note;
      }
    }
    /** @type {chrome.downloads.DownloadItem} */
    let saved;
    try {
      saved = await this.save(video, "video/mp4", downloadFilename(context.folder, stem, "mp4"));
    } catch (error) {
      return failure(episode, FAILED, `could not save ${stem}.mp4: ${oneLine(error)}`);
    }
    this.config.view.remember(saved);
    if (coverFile !== null) {
      const extension = extensionFor(coverFile.kind).slice(1);
      try {
        const coverSaved = await this.save(
          coverFile.data,
          mimeTypeFor(coverFile.kind),
          downloadFilename(context.folder, stem, extension),
        );
        this.config.view.remember(coverSaved);
      } catch (error) {
        note = `${note.startsWith(" + cover embedded") ? " + cover embedded" : ""}; cover: could not save the file (${oneLine(error)})`;
      }
    }
    return {
      episode,
      status: DONE,
      path: saved.filename,
      message: `saved ${fileBaseName(saved.filename)} (${mebibytes(body.length)} MiB)${note}`,
      downloadId: saved.id,
    };
  }

  /**
   * The one cover GET (`_thumbnail`): outside the media budget, no pause before it, never retried;
   * a failure only ever becomes the note `; cover: <reason>` (a 429 included: the video came
   * through, and the next video request stops the run if TikTok is really limiting).
   * @param {string} url
   * @returns {Promise<ImageResult>}
   */
  fetchCover(url) {
    return fetchImage(url, {
      fetch: this.fetch,
      hostPatterns: this.config.hostPatterns,
      idleMs: this.config.idleMs,
      redirects: this.redirects,
      baseUrl: this.config.baseUrl ?? TIKTOK_BASE_URL,
    });
  }

  /**
   * Whether a redirect of one of its requests may be followed to `url` ({@link redirectTargetAllowed}
   * for its base: TikTok's hosts, or the test origin).
   * @param {string} url
   * @returns {boolean}
   */
  redirectAllowed(url) {
    return redirectTargetAllowed(url, this.config.hostPatterns, this.config.baseUrl ?? TIKTOK_BASE_URL);
  }

  /**
   * The item's play URLs in the order the quality gives them, minus the expired ones
   * (`_usable_candidates`).
   * @param {Record<string, unknown> | null} item
   * @returns {string[]}
   */
  usableCandidates(item) {
    if (item === null) return [];
    return playUrlCandidates(item, this.config.quality).filter((url) => this.usable(url));
  }

  /**
   * False when the URL's `expire` is in the past or within {@link EXPIRY_MARGIN_S} (`_usable`).
   * @param {string} url
   * @returns {boolean}
   */
  usable(url) {
    const expiry = urlExpiry(url);
    return expiry === null || expiry > this.now() + EXPIRY_MARGIN_S;
  }

  /**
   * `_refresh`: replace `episode.raw` with the item of a fresh episode list and return null. The
   * series is listed again only when this run holds no fresh list for it yet, or when that list's
   * entry for the episode is spent ({@link cacheSpent}: it names play URLs, and every one was
   * tried for this episode — `stale` — or has expired); the newest list is cached for the run, so a
   * long series is listed again only as often as its play URLs run out. The extension's own extra:
   * a re-discovery that FAILED is not tried again for that series in the run. A fresh entry that
   * reads as `locked` (a lapsed entitlement, a lock or paywall flag, a short header, DRM) is not adopted
   * unless includeLocked — or, with `askGuessed` (3.0.1), a fresh entry DramaFetch's own rules still
   * only guess is locked ({@link asks}) —: FAILED_UNAVAILABLE, none of its URLs requested.
   * @param {Episode} episode
   * @param {ReadonlySet<string>} stale the URLs requested for this episode so far
   * @returns {Promise<DownloadResult | null>}
   */
  async refresh(episode, stale) {
    /** what the report will say of this re-discovery: filled as decided */
    const record = refreshRecord();
    this.trace(episode).refreshes.push(record);
    let fresh = this.freshItems.get(episode.seriesId);
    if (fresh === undefined || this.cacheSpent(fresh.get(episode.itemId) ?? null, stale)) {
      if (this.failedRefreshes.has(episode.seriesId)) {
        record.outcome = "refused";
        return null; // it failed once in this run: not again
      }
      this.refreshes += 1;
      record.fresh_list = true;
      this.config.onStatus?.(`E${String(episode.number).padStart(2, "0")}: fresh episode list`);
      let series;
      try {
        series = await this.config.rediscover({
          kind: "series",
          seriesId: episode.seriesId,
          episodeHint: null, // like every listing since 3.0.1, the refresh opens episode 1 (spec §5, the lead's D7)
          sourceUrl: episode.seriesId,
        });
      } catch (error) {
        this.failedRefreshes.add(episode.seriesId);
        record.outcome = "failed";
        if (error instanceof Error && error.name === "StorageRefusedError") {
          // refused by the page before any request (a write was refused): nothing was listed
          this.refreshes -= 1;
          record.fresh_list = false;
        }
        throw error;
      }
      fresh = new Map();
      for (const item of series.episodes) if (item.raw !== null) fresh.set(item.itemId, item.raw);
      this.freshItems.set(episode.seriesId, fresh);
    }
    const cached = fresh.get(episode.itemId);
    if (cached === undefined) {
      record.outcome = "not listed";
      return null;
    }
    const { access, drm, hints, guessedLock } = accessOf(cached);
    record.access = access;
    record.hints = [...hints];
    record.listed_url_count = playUrlCandidates(cached, this.config.quality).length;
    if (!this.asks({ access, guessedLock })) {
      const listed = hints.join("; ") || "locked";
      const message = drm
        ? `${DRM_MARK} (in a fresh episode list: ${listed}): DramaFetch does not decrypt it`
        : `${UNAVAILABLE_MESSAGE} (locked in a fresh episode list: ${listed})`;
      record.outcome = "locked";
      return failure(episode, FAILED_UNAVAILABLE, message);
    }
    episode.raw = cached;
    record.outcome = "adopted";
    return null;
  }

  /**
   * `_cache_spent`: whether the fresh list's entry for an episode calls for a newer list — it names
   * play URLs, but every one of them was tried for this episode (`stale`) or has expired. An entry
   * without any play URL (a locked episode) and an episode the fresh list does not carry at all are
   * final — one more listing would add no URL — so they never cost one.
   * @param {Record<string, unknown> | null} item
   * @param {ReadonlySet<string>} stale
   * @returns {boolean}
   */
  cacheSpent(item, stale) {
    if (item === null) return false;
    const candidates = playUrlCandidates(item);
    if (candidates.length === 0) return false;
    return candidates.every((url) => stale.has(url) || !this.usable(url));
  }

  // ------------------------------------------------------------ DramaBox and NetShort (5.1.0)

  /**
   * One free episode of a site (`downloader_site.SiteDownloader._download`; see the module
   * comment): the episode's media as the listing holds it (DramaBox's list entry, NetShort's
   * episode-1 record) through THE gate; when the gate lets nothing through for a reason a fresh
   * record cures — no record read yet (NetShort's episode N ≥ 2), an address about to expire —, the
   * episode's own page is read: the read the episode needs, and at most one fresh read more; then
   * the media, at most {@link MAX_GETS_PER_EPISODE} GETs; after "not this address" (403/404/410, a
   * body that is no video) one fresh read of its own page, once, if not done yet, and its new
   * address. A refusal of the page throws (`RateLimitedError` / `ChallengeError`: {@link download}
   * makes it FAILED_RATE_LIMITED / FAILED_BLOCKED, a stop and the cooldown).
   * @param {import("../lib/sites/base.js").Site} site
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @returns {Promise<DownloadResult>}
   */
  async downloadFromSite(site, episode, context) {
    if (isLocked(episode)) return failure(episode, SKIPPED_LOCKED, lockedMessage(site, episode, { includeLocked: this.config.includeLocked }));
    if (this.config.siteNet === undefined) return failure(episode, FAILED, `${site.name} cannot be reached from here; nothing was requested`);
    /** @type {Set<string>} every address requested for this episode: its budget */
    const tried = new Set();
    let media = site.parseEpisode(episode, null);
    let check = checkMedia(site, episode, media, this.now());
    let read = false; // the episode's own page was read
    let fresh = false; // ... and read once more (the one fresh read an episode may cost)
    if (check.urls.length === 0 && check.refresh && media.source === SOURCE_NONE) {
      // the record the episode needs (NetShort's episode N >= 2): its own page, once
      const outcome = await this.readSiteRecord(site, episode);
      if ("status" in outcome) return outcome;
      media = outcome;
      read = true;
      check = checkMedia(site, episode, media, this.now());
    }
    if (check.urls.length === 0 && check.refresh) {
      // an address about to expire (or none from the list): one fresh read of its own page
      const outcome = await this.readSiteRecord(site, episode);
      if ("status" in outcome) return outcome;
      media = outcome;
      read = true;
      fresh = true;
      check = checkMedia(site, episode, media, this.now());
    }
    if (check.urls.length === 0) return siteRefused(site, episode, check, media, read);
    let { result, last } = await this.trySiteUrls(site, episode, context, check.urls, tried, media);
    if (result !== null) return result;
    /** @type {Attempt} */
    let attempt = last ?? { reason: "no play url could be requested", unavailable: true };
    // "Not this address" (403/404/410, a body that is no video): one fresh read of the episode's
    // own page, once, while the budget has room for what it brings
    if (attempt.unavailable && !fresh && tried.size < MAX_GETS_PER_EPISODE) {
      const outcome = await this.readSiteRecord(site, episode);
      if ("status" in outcome) return outcome;
      media = outcome;
      check = checkMedia(site, episode, media, this.now());
      if (check.urls.length === 0) return siteRefused(site, episode, check, media, true);
      const again = check.urls.filter((url) => !tried.has(url));
      if (again.length > 0) {
        ({ result, last } = await this.trySiteUrls(site, episode, context, again, tried, media));
        if (result !== null) return result;
        attempt = last ?? attempt;
      }
    }
    return failureOf(episode, attempt, unavailableText(site));
  }

  /**
   * GET a site episode's addresses in order within its budget (`SiteDownloader._try`), each answer
   * through {@link judgeAnswer}, until one is DONE or final; else the last attempt. An address on a
   * host the manifest does not cover is never requested (it counts in the budget).
   * @param {import("../lib/sites/base.js").Site} site
   * @param {Episode} episode
   * @param {EpisodeContext} context
   * @param {readonly string[]} urls
   * @param {Set<string>} tried
   * @param {import("../lib/sites/base.js").EpisodeMedia} media
   * @returns {Promise<{result: DownloadResult | null, last: Attempt | null}>}
   */
  async trySiteUrls(site, episode, context, urls, tried, media) {
    const net = /** @type {import("./sitediscovery.js").SiteNet} */ (this.config.siteNet);
    /** @type {Attempt | null} */
    let last = null;
    const trace = this.trace(episode);
    for (const url of urls) {
      if (tried.size >= MAX_GETS_PER_EPISODE) break;
      tried.add(url);
      const host = urlHost(url);
      const record = attemptRecord(url);
      trace.attempts.push(record);
      if (!hostCovered(url, this.config.hostPatterns)) {
        last = { reason: `${host} is not a host this extension may contact`, unavailable: true };
        record.outcome = ATTEMPT_NOT_REQUESTED;
        continue;
      }
      this.config.onStatus?.(`E${String(episode.number).padStart(2, "0")}: ${host}`);
      record.requested = true;
      /** @type {Response} */
      let response;
      try {
        ({ response } = await net.fetchMedia(url, MEDIA_ACCEPT));
      } catch (error) {
        // no answer — no connection, a redirect refused —: the episode fails with that reason
        // (`download`), as the Python transport's error ends it; the report says why
        record.outcome = `${ATTEMPT_NO_RESPONSE_PREFIX}${oneLine(error)}`;
        throw error;
      }
      const judged = await this.judgeAnswer(episode, context, response, host, record, {
        rateLimitMessage: mediaRateLimitedText(site),
        durationS: media.durationS || episode.durationS,
        cover: (cover) => this.fetchSiteCover(site, cover),
        coverUrl: media.coverUrl || episode.coverUrl,
        maxBytes: MAX_MEDIA_BYTES,
      });
      if ("result" in judged) return { result: judged.result, last: null };
      last = judged.attempt;
      if (judged.attempt.unavailable) continue; // not this address: the next one
      break; // the server failing, a truncated transfer: no other request
    }
    return { result: null, last };
  }

  /**
   * Read a site episode's own page once — after the list-page pause — and parse its record
   * (`SiteDownloader._read_record`): a refusal throws (a stop and the cooldown), another status or
   * a page that cannot be read is the episode's failure. Recorded as one of the episode's
   * re-discoveries for the report.
   * @param {import("../lib/sites/base.js").Site} site
   * @param {Episode} episode
   * @returns {Promise<import("../lib/sites/base.js").EpisodeMedia | DownloadResult>}
   */
  async readSiteRecord(site, episode) {
    const url = site.recordUrl(episode);
    if (url === null) {
      return failure(episode, FAILED_UNAVAILABLE, `${site.name}'s page of the episode is unknown; nothing was requested`);
    }
    const net = /** @type {import("./sitediscovery.js").SiteNet} */ (this.config.siteNet);
    const record = refreshRecord();
    this.trace(episode).refreshes.push(record);
    const pause = pagePause(this.rng, this.config.pageDelayS ?? PAGE_DELAY_S);
    if (pause > 0) await this.sleep(pause);
    this.pageReads += 1;
    record.fresh_list = true;
    record.outcome = "failed";
    this.config.onStatus?.(`E${String(episode.number).padStart(2, "0")}: ${urlHost(url)}`);
    let answer;
    try {
      answer = await net.readPage(url);
    } catch (error) {
      return failure(episode, FAILED, oneLine(error));
    }
    const refused = refusal(site, answer);
    if (refused !== null) {
      record.outcome = "refused";
      throw refused.rateLimited ? new RateLimitedError(refused.message) : new ChallengeError(refused.message);
    }
    if (answer.status !== 200) return failure(episode, FAILED, pageStatusText(site, answer.status));
    const media = site.parseEpisode(episode, answer);
    record.access = media.access;
    record.hints = [...media.hints];
    record.listed_url_count = media.candidates.length;
    record.outcome = media.problem !== null ? "not listed" : media.access === "free" ? "adopted" : "locked";
    return media;
  }

  /**
   * The one cover GET of a site episode (`SiteDownloader._cover`): only an https address on the
   * site's image hosts (else `; cover: not on DramaBox's image host`, no request), through the
   * site's network, at most {@link MAX_SITE_COVER_READ} read; accepted per `image_kind` from
   * {@link MIN_IMAGE_BYTES} to {@link MAX_COVER_BYTES}. Never throws.
   * @param {import("../lib/sites/base.js").Site} site
   * @param {string} url
   * @returns {Promise<ImageResult>}
   */
  async fetchSiteCover(site, url) {
    if (!httpsOn(url, site.coverHosts)) return { ok: false, note: coverHostText(site) };
    const host = urlHost(url);
    if (!hostCovered(url, this.config.hostPatterns)) return { ok: false, note: `; cover: ${host} is not a host this extension may contact` };
    const net = /** @type {import("./sitediscovery.js").SiteNet} */ (this.config.siteNet);
    try {
      const { response } = await net.fetchMedia(url, COVER_ACCEPT);
      if (response.status !== 200) {
        await response.body?.cancel().catch(() => undefined);
        return { ok: false, note: `; cover: HTTP ${response.status} from ${host}` };
      }
      const announced = contentLength(response.headers);
      if (announced !== null && announced > MAX_SITE_COVER_READ) {
        await response.body?.cancel().catch(() => undefined);
        return { ok: false, note: `; cover: ${host} announced ${announced} bytes, more than DramaFetch reads` };
      }
      const contentType = response.headers.get("content-type") ?? "";
      const data = await readBody(response, { idleMs: this.config.idleMs, maxBytes: MAX_SITE_COVER_READ });
      if (data.length > MAX_SITE_COVER_READ) return { ok: false, note: `; cover: ${host} sent more than DramaFetch reads` };
      const kind = imageKind(data, contentType);
      if (kind === null || data.length < MIN_IMAGE_BYTES) return { ok: false, note: `; cover: ${imageProblem(data, contentType)} from ${host}` };
      if (data.length > MAX_COVER_BYTES) return { ok: false, note: "; cover: too large, not kept" };
      return { ok: true, data, kind };
    } catch (error) {
      return { ok: false, note: `; cover: ${oneLine(error)}` };
    }
  }
}

/**
 * FAILED_UNAVAILABLE without a media request (`SiteDownloader._refused`): the gate let nothing
 * through — the page says the episode is locked, the record is not the episode's own, or no usable
 * address (`… in its own page` once that page was read).
 * @param {import("../lib/sites/base.js").Site} site
 * @param {Episode} episode
 * @param {import("../lib/sites/base.js").MediaCheck} check
 * @param {import("../lib/sites/base.js").EpisodeMedia} media
 * @param {boolean} read
 * @returns {DownloadResult}
 */
function siteRefused(site, episode, check, media, read) {
  const reason = check.reason ?? GATE_NO_URL;
  let message;
  if (reason === GATE_LOCKED) message = lockedInRecordText(site, media.hints);
  else if (media.problem !== null) message = media.problem;
  else message = `${noUsableUrlText(site, reason)}${read ? " in its own page" : ""}`;
  return failure(episode, FAILED_UNAVAILABLE, message);
}

/**
 * @param {Episode} episode
 * @param {import("../lib/messages.js").Status} status
 * @param {string} message
 * @returns {DownloadResult}
 */
function failure(episode, status, message) {
  return { episode, status, path: null, message };
}

/**
 * The result of an episode whose candidates all failed, after the last {@link Attempt}
 * (`fetched.failure_of`): `<unavailableMessage> (<reason>)` FAILED_UNAVAILABLE for a denied
 * address or a non-video body, `download looks incomplete or wrong: <reason>` FAILED for a
 * truncated transfer, `download failed: <reason>` FAILED otherwise.
 * @param {Episode} episode
 * @param {Attempt} attempt
 * @param {string} unavailableMessage
 * @returns {DownloadResult}
 */
function failureOf(episode, attempt, unavailableMessage) {
  if (attempt.unavailable) return failure(episode, FAILED_UNAVAILABLE, `${unavailableMessage} (${attempt.reason})`);
  if (attempt.incomplete) return failure(episode, FAILED, `${INCOMPLETE_PREFIX}${attempt.reason}`);
  return failure(episode, FAILED, `download failed: ${attempt.reason}`);
}

/**
 * The key of an episode's trace: `<series id>:<number>`.
 * @param {Episode} episode
 * @returns {string}
 */
function traceKey(episode) {
  return `${episode.seriesId}:${episode.number}`;
}

/**
 * A fresh {@link RefreshRecord}, nothing decided yet.
 * @returns {RefreshRecord}
 */
function refreshRecord() {
  return { outcome: "refused", fresh_list: false, access: null, hints: null, listed_url_count: null };
}

