// @ts-check
/**
 * The shared part of DramaFetch's site adapters (5.1.0: DramaBox and NetShort, free episodes only):
 * a port of `sites/base.py`, function by function (camelCase), parity-tested
 * (`tests/test_extension_parity.py` runs both over the same inputs). Pure: no `chrome.*`, no DOM,
 * no network, no clock (`now` is given).
 *
 * What an adapter takes and returns — a page's answer ({@link PageAnswer}), an episode's media
 * ({@link EpisodeMedia} with its {@link MediaCandidate} list) —, THE gate every media candidate
 * passes before it is requested ({@link checkMedia}), the refusal rule for a page ({@link refusal}),
 * the listing's assembly ({@link listingSeries}: one episode per number, the count check, the
 * warnings), and the texts and constants both front ends share — and what is kept of a site's data
 * with no signed value in it ({@link redactData}, {@link redactText}, {@link redactPayload}: the
 * redaction of `sites/discovery.py` and `discovery/static.py` that `--dump-raw` applies, which the
 * extension's "did not download" report applies to a site's list entries).
 *
 * The rules (the owner's decisions of 2026-12-04, `DramaFetch/CLAUDE.md`): free episodes only —
 * what the site plays to an anonymous visitor —; a lock anywhere wins, and an unknown flag is a
 * guessed lock (skipped, counted against completeness); no site gets `unlocked` in this release; a
 * locked episode is never requested, **Also ask for locked episodes** or not; a candidate is
 * requested only when it is https on the site's video host, from the episode's own record (or, for
 * DramaBox, its entry of the list) and not about to expire.
 *
 * Python's semantics kept where the decisions depend on them: `urllib.parse.urlsplit`
 * (`catalog.urlSplit`), `str.strip()` (`pyStrip`), `repr` (`pyRepr`), JSON numbers as `int` /
 * `float` (a whole number counts as an int: JavaScript cannot tell `1.0` from `1`), and integers
 * exact up to 2^53 only.
 */

import { LEFT_OUT_LATER, SKIP_NO_ID, SKIP_NO_NUMBER, catalogWarnings, isDict, missingNumbers, urlSplit } from "../catalog.js";
import { MAX_EPISODE_NUMBER, PY_SPACE, caseless, pyNumberText, pyRepr, pyStrip } from "../messages.js";

/**
 * @typedef {import("../catalog.js").Episode} Episode
 * @typedef {import("../catalog.js").Series} Series
 * @typedef {import("../catalog.js").SkippedItem} SkippedItem
 * @typedef {import("../catalog.js").Duplicate} Duplicate
 * @typedef {import("../urls.js").SeriesRef} SeriesRef
 *
 * @typedef {object} PageAnswer A page a site answered (`base.PageAnswer`): its HTTP `status`, the
 *   final `url` (after at most one same-origin redirect; the site's real origin, also when a test
 *   origin map served it) and its `text`. Never a header, never a cookie.
 * @property {number} status
 * @property {string} url
 * @property {string} text
 *
 * @typedef {object} MediaCandidate A media address an adapter read (`base.MediaCandidate`): the
 *   `url` as the site gave it, its expiry (Unix seconds, null when it names none) and the record it
 *   came from — its id and its episode number —, which the gate holds against the episode (a
 *   neighbour's address is never used).
 * @property {string} url
 * @property {number | null} expiresAt
 * @property {string | null} recordId
 * @property {number | null} recordNumber
 *
 * @typedef {object} EpisodeMedia What an adapter read of one episode (`base.EpisodeMedia`): its
 *   `access` (`free` or `locked` — a lock anywhere wins) with the lock `hints`, the `candidates` in
 *   order, the `coverUrl` and `durationS` it gives, where they came from (`source`:
 *   {@link SOURCE_LIST}, {@link SOURCE_RECORD}, {@link SOURCE_NONE}) and, when the record is not the
 *   episode's own or unreadable, the `problem` (then nothing is requested).
 * @property {string} access
 * @property {string[]} hints
 * @property {MediaCandidate[]} candidates
 * @property {string | null} coverUrl
 * @property {number | null} durationS
 * @property {string} source
 * @property {string | null} problem
 *
 * @typedef {object} MediaCheck The gate's answer ({@link checkMedia}, `base.MediaCheck`): the `urls`
 *   it lets through, in order; when none, the `reason` (one of the `GATE_*` texts) of the first
 *   candidate it refused, and whether a fresh read of the episode's own record may cure it
 *   (`refresh`: an address about to expire, or no record read yet).
 * @property {string[]} urls
 * @property {string | null} reason
 * @property {boolean} refresh
 *
 * @typedef {object} Refusal A page answer that is the site refusing ({@link refusal},
 *   `base.Refusal`): a stop, and the 30-minute cooldown; `rateLimited` for an HTTP 429, else a block
 *   (HTTP 403, a block page, a human check). `message` is printable: the site's name, the status,
 *   what to do.
 * @property {boolean} rateLimited
 * @property {string} message
 *
 * @typedef {object} Site One site's adapter (`base.Site`): its constants and its pure functions.
 *   `key` is the site in series ids (`dramabox`), `name` the name in texts (`DramaBox`), `origin`
 *   where its pages are read — every page, whatever host its link names. `linkHosts` are the hosts
 *   whose links it accepts (a link on any of them is read on `origin`: only `origin`'s host is ever
 *   asked); `mediaHosts` the only hosts a video comes from; `coverHosts` the only hosts a cover
 *   comes from — `origin`'s host and these two are the extension's host permissions for the site
 *   ({@link hostPermissions}; another host of its links is never asked, so it gets none).
 *   `refusalStatuses` are the page statuses (besides 429) that are a refusal, `refusalMarkers`
 *   (lower case) the words of a block page or a human check, looked for only in a page without
 *   `dataMarker` — the mark of a page that holds the drama's data, which is never a block page
 *   whatever its words. `publicQueryKeys` are the query keys a dump keeps of a media address (every
 *   other value `REDACTED`), `expiryQueryKeys` those of which it keeps the first `-` field
 *   (NetShort's `auth_key`: its expiry). The functions: `parseUrl(text)` → a series reference or
 *   null; `listingUrl(ref)` → the ONE page the listing reads; `parseListing(ref, answer)` → the
 *   {@link Series} (throws {@link SiteListingError} for a page that is not the drama's);
 *   `recordUrl(episode)` → the episode's own page, or null; `parseEpisode(episode, answer)` → its
 *   {@link EpisodeMedia} from that page — or, with no answer, from what the listing holds;
 *   `pageData(text)` → the data a page carries; `redactUrl(url)` → the address with every signed
 *   query value `REDACTED`; `dumpText(text)` → the page with every address in one piece.
 * @property {string} key
 * @property {string} name
 * @property {string} origin
 * @property {readonly string[]} linkHosts
 * @property {readonly string[]} mediaHosts
 * @property {readonly string[]} coverHosts
 * @property {string} mediaKind
 * @property {readonly number[]} refusalStatuses
 * @property {readonly string[]} refusalMarkers
 * @property {string} dataMarker
 * @property {readonly string[]} publicQueryKeys
 * @property {readonly string[]} expiryQueryKeys
 * @property {string} linkExample
 * @property {(text: string) => SeriesRef | null} parseUrl
 * @property {(ref: SeriesRef) => string} listingUrl
 * @property {(ref: SeriesRef, answer: PageAnswer) => Series} parseListing
 * @property {(episode: Episode) => string | null} recordUrl
 * @property {(episode: Episode, answer: PageAnswer | null) => EpisodeMedia} parseEpisode
 * @property {(text: string) => unknown} pageData
 * @property {(url: string) => string} redactUrl
 * @property {(text: string) => string} dumpText
 */

/**
 * A signed media address that expires within this many seconds is never requested: the episode's
 * own record is read again first (DramaBox's drama page is cached by the site and was seen serving
 * addresses 2 h from expiry, and others already 68 h past it). TikTok's own margin is
 * `pacing.EXPIRY_MARGIN_S` (60 s): this one is the sites'.
 */
export const EXPIRY_MARGIN_S = 30 * 60;
/**
 * The media kinds an adapter may declare: progressive MP4 in 5.1.0 (DramaBox, NetShort); HLS
 * (ReelShort, GoodShort) needs a lossless TS → MP4 remux and comes with 5.2.0.
 */
export const MEDIA_KIND_MP4 = "mp4";
export const MEDIA_KINDS = Object.freeze([MEDIA_KIND_MP4]);
/** The longest duration an episode may announce (seconds); anything longer is junk, not a duration. */
export const MAX_DURATION_S = 24 * 3600;
/**
 * Where an {@link EpisodeMedia}'s candidates came from: the drama's list (DramaBox's entry), the
 * episode's own record (its own page), or nowhere yet (NetShort before its page is read).
 */
export const SOURCE_LIST = "list";
export const SOURCE_RECORD = "record";
export const SOURCE_NONE = "none";
/** An episode's title (the sites' own titles are Chinese, `第一集`, or null): `Episode 3`. */
export const EPISODE_TITLE_PREFIX = "Episode ";

// -- the gate's reasons (texts: a refused candidate's message says which) ---------------------

/** The episode, or its record, is locked: nothing is requested. */
export const GATE_LOCKED = "the episode is locked";
/** No candidate at all (the record has none, or has not been read yet). */
export const GATE_NO_URL = "no play address";
/** Only an https address is ever requested. */
export const GATE_NOT_HTTPS = "not an https address";
/** The address is not on the site's video host (`Site.mediaHosts`). */
export const GATE_FOREIGN_HOST = "not on the site's video host";
/** The address belongs to another record (a neighbour's, a catalogue entry's): never used. */
export const GATE_NOT_OWN_RECORD = "not from the episode's own record";
/** The address names no expiry DramaFetch can read. */
export const GATE_NO_EXPIRY = "no expiry in the address";
/** The address has expired. */
export const GATE_EXPIRED = "expired";
/** The address expires within {@link EXPIRY_MARGIN_S}. */
export const GATE_EXPIRES_SOON = "expires within 30 minutes";
/**
 * The reasons a fresh read of the episode's own record may cure, whatever the candidates came
 * from: an address about to expire (DramaBox's episode page is rendered per request, NetShort's
 * vouchers are issued again).
 */
const STALE = new Set([GATE_EXPIRED, GATE_EXPIRES_SOON]);
/**
 * … and those it may cure only when the candidates did not come from that record already: no
 * address at all (no record read yet), an address without an expiry.
 */
const UNREAD = new Set([GATE_NO_URL, GATE_NO_EXPIRY]);

// -- texts ------------------------------------------------------------------------------------

/** A site episode's failure when the gate let no candidate through: `DramaBox gave no usable play address (expired)`. */
export const NO_USABLE_URL_TEXT = "gave no usable play address";
/** The appendix of a locked episode's message when the site itself says so (`{site}`: its name). */
export const WATCH_IN_APP_TEXT = "watch it in the {site} app";
/**
 * What a locked site episode's row adds under **Also ask for locked episodes** (`--include-locked`):
 * nothing is ever asked of a site for an episode it does not play to a visitor.
 */
export const NEVER_ASKED_TEXT = "DramaFetch never asks {site} for a locked episode";

/** `^[0-9]{1,9}(?:\.[0-9]{1,9})?$` (fullmatch): a decimal duration such as NetShort's `"234.382"`. */
const DECIMAL_RE = /^[0-9]{1,9}(?:\.[0-9]{1,9})?$/;
/** An id that may go into a page address: letters, digits, `_` or `-`, at most 64 (fullmatch). */
const ID_RE = /^[0-9A-Za-z_-]{1,64}$/;
/**
 * A C0 control, a space or DEL (U+0000-U+0020, U+007F; `base._CONTROL`): Chrome trims a C0 control
 * or a space from both ends of an address and drops a tab or a newline anywhere (the WHATWG URL
 * parser), so a name ending in one is another name to it — `..` + U+0001 is `..`, and the drama page
 * of `…/41000102010/..` + U+0001 the site's `/drama/`. No page address holds one as written: a name
 * the site writes is percent-encoded (`dramabox.slugText`).
 */
const CONTROL_RE = /[\x00-\x20\x7f]/;
/**
 * What makes an address's path another path to a browser or a server than the one written
 * (`base._UNPLAIN_RE`): `\` (Chrome reads it as `/`), a percent-escaped `.`, `/` or `\` (`%2E`,
 * `%2F`, `%5C`, any case: Chrome resolves `%2e%2e` as `..`, a server may decode the others before
 * it routes) and a C0 control, a space or DEL ({@link CONTROL_RE}). With the dot segments (`.`,
 * `..`), {@link plainPath} refuses them.
 */
const UNPLAIN_RE = /\\|%(?:2[eEfF]|5[cC])|[\x00-\x20\x7f]/;
/**
 * A query or a fragment holds no whitespace and no other supported site's address: two links on
 * one line are refused, never read as the first one with the second hidden in its query (the rule
 * TikTok's links follow, `urls._TAIL`, over every site DramaFetch reads). Written for a pattern
 * matched against `caseless(text)`, lower case (Python's `re.IGNORECASE`); Python's `\S` is
 * `[^${PY_SPACE}]` and its `$` also matches before a final newline.
 */
export const TAIL = String.raw`/?(?:[?#](?:(?!(?:tiktok|dramabox|dramaboxdb|netshort)\.com/)[^${PY_SPACE}])*)?(?=\n?$)`;

/**
 * What a site adapter throws for a page that is not the drama's (`DiscoveryError` in the Python
 * tool): the app's site discovery turns it into its own `DiscoveryError`.
 */
export class SiteListingError extends Error {
  /** @param {string} message */
  constructor(message) {
    super(message);
    this.name = "SiteListingError";
  }
}

/**
 * `https://<host>/*` for every host the site is read from — the one its pages are read on
 * (`origin`'s: never a host only its links name), its videos', its covers' —, each once: exactly
 * the extension's host permissions for it (`Site.host_permissions`).
 * @param {Site} site
 * @returns {string[]}
 */
export function hostPermissions(site) {
  const hosts = [...new Set([urlHost(site.origin), ...site.mediaHosts, ...site.coverHosts])];
  return hosts.map((host) => `https://${host}/*`);
}

// -- small pure readers ---------------------------------------------------------------------------

/**
 * `dict.get(key)`: the OWN property only, null when absent (Python's `None`).
 * @param {unknown} dict
 * @param {string} key
 * @returns {unknown}
 */
export function pyGet(dict, key) {
  return isDict(dict) && Object.hasOwn(dict, key) ? dict[key] : null;
}

/**
 * `Episode 3`: a site episode's title (`base.episode_title`).
 * @param {number} number
 * @returns {string}
 */
export function episodeTitle(number) {
  return `${EPISODE_TITLE_PREFIX}${number}`;
}

/**
 * An id as text (`base.id_text`): a string of letters, digits, `_` or `-` (at most 64), or a whole
 * number within JavaScript's exact range; anything else (a bool, a fraction, an empty or odd
 * string) is null — ids go into page addresses.
 * @param {unknown} value
 * @returns {string | null}
 */
export function idText(value) {
  if (typeof value === "number") {
    return Number.isInteger(value) && value >= 0 && value <= Number.MAX_SAFE_INTEGER ? String(value) : null;
  }
  if (typeof value === "string" && ID_RE.test(value)) return value;
  return null;
}

/**
 * A whole number from 0 to JavaScript's exact range (`base.count_of`); a bool, a string or
 * anything else is null.
 * @param {unknown} value
 * @returns {number | null}
 */
export function countOf(value) {
  if (typeof value !== "number" || !Number.isInteger(value)) return null;
  return value >= 0 && value <= Number.MAX_SAFE_INTEGER ? value + 0 : null;
}

/**
 * A string with something in it, stripped (`base.text_of`); anything else is null.
 * @param {unknown} value
 * @returns {string | null}
 */
export function textOf(value) {
  if (typeof value !== "string") return null;
  const stripped = pyStrip(value);
  return stripped ? stripped : null;
}

/**
 * A duration in seconds (`base.whole_seconds`) — a number, or a decimal string such as NetShort's
 * `"234.382"` — rounded half up to whole seconds (`floor(x + 0.5)`, the same in both front ends);
 * null for anything else, a negative value or one past {@link MAX_DURATION_S}.
 * @param {unknown} value
 * @returns {number | null}
 */
export function wholeSeconds(value) {
  let seconds;
  if (typeof value === "number") seconds = value;
  else if (typeof value === "string" && DECIMAL_RE.test(value)) seconds = Number(value);
  else return null;
  if (!Number.isFinite(seconds) || seconds < 0) return null;
  const whole = Math.floor(seconds + 0.5);
  return whole <= MAX_DURATION_S ? whole : null;
}

/**
 * Milliseconds (DramaBox's `duration`, a whole number) as whole seconds, half up
 * (`base.ms_seconds`).
 * @param {unknown} value
 * @returns {number | null}
 */
export function msSeconds(value) {
  const ms = countOf(value);
  if (ms === null) return null;
  const seconds = Math.floor((ms + 500) / 1000);
  return seconds <= MAX_DURATION_S ? seconds : null;
}

/**
 * `SplitResult._hostinfo`: the netloc's host and port parts, as written.
 * @param {string} netloc
 * @returns {{hostname: string, port: string | null}}
 */
function hostInfo(netloc) {
  const hostinfo = netloc.slice(netloc.lastIndexOf("@") + 1);
  const open = hostinfo.indexOf("[");
  let hostname;
  let port;
  if (open >= 0) {
    const bracketed = hostinfo.slice(open + 1);
    const close = bracketed.indexOf("]");
    hostname = close >= 0 ? bracketed.slice(0, close) : bracketed;
    const rest = close >= 0 ? bracketed.slice(close + 1) : "";
    const colon = rest.indexOf(":");
    port = colon >= 0 ? rest.slice(colon + 1) : "";
  } else {
    const colon = hostinfo.indexOf(":");
    hostname = colon >= 0 ? hostinfo.slice(0, colon) : hostinfo;
    port = colon >= 0 ? hostinfo.slice(colon + 1) : "";
  }
  return { hostname, port: port ? port : null };
}

/**
 * `SplitResult.hostname`: lower-cased (a scoped IPv6 zone after `%` as written), null when empty.
 * @param {string} netloc
 * @returns {string | null}
 */
function hostnameOf(netloc) {
  const { hostname } = hostInfo(netloc);
  if (!hostname) return null;
  const percent = hostname.indexOf("%");
  if (percent < 0) return hostname.toLowerCase();
  return hostname.slice(0, percent).toLowerCase() + hostname.slice(percent);
}

/**
 * `SplitResult.port`: the number, null without one, undefined where Python raises ValueError (not
 * ASCII digits, or out of 0-65535).
 * @param {string} netloc
 * @returns {number | null | undefined}
 */
function portOf(netloc) {
  const { port } = hostInfo(netloc);
  if (port === null) return null;
  if (!/^[0-9]+$/.test(port)) return undefined;
  const value = Number(port);
  return value >= 0 && value <= 65535 ? value : undefined;
}

/**
 * Whether the netloc carries a user or a password (`SplitResult.username` / `.password` not None).
 * @param {string} netloc
 * @returns {boolean}
 */
function hasUserInfo(netloc) {
  return netloc.includes("@");
}

/**
 * The host of an address (`base.url_host`), the only part of a signed address a message may name;
 * `unknown host` when there is none.
 * @param {string} url
 * @returns {string}
 */
export function urlHost(url) {
  const parts = urlSplit(url);
  if (parts === null) return "unknown host";
  return (hostnameOf(parts.netloc) ?? "").toLowerCase() || "unknown host";
}

/**
 * Whether `url` is an https address on one of `hosts` (`base.https_on`): no user, no other port.
 * @param {unknown} url
 * @param {readonly string[]} hosts
 * @returns {boolean}
 */
export function httpsOn(url, hosts) {
  if (typeof url !== "string") return false;
  const parts = urlSplit(url);
  if (parts === null) return false;
  const port = portOf(parts.netloc);
  if (port === undefined) return false;
  return (
    parts.scheme === "https" &&
    hosts.includes((hostnameOf(parts.netloc) ?? "").toLowerCase()) &&
    !hasUserInfo(parts.netloc) &&
    (port === null || port === 443)
  );
}

/**
 * The first value of `key` in the address's query, as written (no decoding); null when the query
 * does not hold it (`base.query_value`).
 * @param {string} url
 * @param {string} key
 * @returns {string | null}
 */
export function queryValue(url, key) {
  const beforeHash = url.split("#", 1)[0] ?? "";
  const question = beforeHash.indexOf("?");
  const query = question >= 0 ? beforeHash.slice(question + 1) : "";
  for (const pair of query.split("&")) {
    const equals = pair.indexOf("=");
    if (equals >= 0 && pair.slice(0, equals) === key) return pair.slice(equals + 1);
  }
  return null;
}

/**
 * The address with the value of every query key outside `keep` replaced by `REDACTED`
 * (`base.redact_query`: the order and the keys stay; a fragment becomes `#REDACTED`) — except that
 * a key of `keepFirstField` keeps the first `-` field of its value when it is digits (NetShort's
 * `auth_key` keeps its expiry: `1797511800-REDACTED`).
 * @param {string} url
 * @param {readonly string[]} keep
 * @param {readonly string[]} [keepFirstField]
 * @returns {string}
 */
export function redactQuery(url, keep, keepFirstField = []) {
  const question = url.indexOf("?");
  if (question < 0) {
    const hash = url.indexOf("#");
    return hash >= 0 ? `${url.slice(0, hash)}#REDACTED` : url;
  }
  const base = url.slice(0, question);
  const rest = url.slice(question + 1);
  const hash = rest.indexOf("#");
  const query = hash >= 0 ? rest.slice(0, hash) : rest;
  const pairs = query.split("&").map((pair) => {
    const equals = pair.indexOf("=");
    if (equals < 0) return pair;
    const name = pair.slice(0, equals);
    let value = pair.slice(equals + 1);
    if (value && !keep.includes(name)) {
      const first = value.split("-", 1)[0] ?? "";
      value = keepFirstField.includes(name) && /^[0-9]+$/.test(first) ? `${first}-REDACTED` : "REDACTED";
    }
    return `${name}=${value}`;
  });
  return `${base}?${pairs.join("&")}${hash >= 0 ? "#REDACTED" : ""}`;
}

/**
 * `origin` + `path` (a path that starts with `/`), `base.page_path_url`.
 * @param {string} origin
 * @param {string} path
 * @returns {string}
 */
export function pagePathUrl(origin, path) {
  return origin.replace(/\/+$/, "") + path;
}

// -- plain page addresses -------------------------------------------------------------------------

/**
 * Whether an address's path reads the same to DramaFetch, Chrome and a server (`base.plain_path`):
 * no `\`, no `%2E`, `%2F` or `%5C` (any case), no C0 control, space or DEL and no dot segment (`.`,
 * `..`) — Chrome reads `\` as `/`, trims a C0 control or a space from the end of an address (`..` +
 * U+0001 is `..` to it) and resolves the dot segments (`%2e%2e` too), a server may decode the
 * escapes before it routes.
 * @param {string} path
 * @returns {boolean}
 */
export function plainPath(path) {
  return !UNPLAIN_RE.test(path) && !path.split("/").some((segment) => segment === "." || segment === "..");
}

/**
 * Whether a link's name of the drama (its slug) may go into a page address as a segment of its own
 * (`base.plain_slug`): one {@link plainPath} segment (no `/`). The sites' own names hold letters of
 * any script, digits, `-`, `$` and escapes of letters: all plain.
 * @param {string} slug
 * @returns {boolean}
 */
export function plainSlug(slug) {
  return !slug.includes("/") && plainPath(slug);
}

/**
 * Whether a page address is the page it names (`base.plain_page_url`): no `\` and no C0 control,
 * space or DEL before its query (`urlSplit` drops a tab or a newline, as Chrome does: the address as
 * written is checked too) and a {@link plainPath}. A page address that is not plain is never
 * requested (`app/sitediscovery.js`): it would be another path of the site than the one built
 * (DramaBox's bot trap `/server_api/honey`, a locked episode's page, NetShort's `/full-episodes/`
 * list, DramaBox's `/drama/`).
 * @param {string} url
 * @returns {boolean}
 */
export function plainPageUrl(url) {
  const head = (url.split("#", 1)[0] ?? "").split("?", 1)[0] ?? "";
  const parts = urlSplit(head);
  if (parts === null) return false;
  return !head.includes("\\") && !CONTROL_RE.test(head) && plainPath(parts.path);
}

/**
 * Whether a link the adapter matched may name a drama (`base.plain_link`): its address and the name
 * it gives the drama are plain ({@link plainPageUrl}, {@link plainSlug}) — else it is no drama link.
 * @param {string} link
 * @param {string} slug
 * @returns {boolean}
 */
export function plainLink(link, slug) {
  return plainPageUrl(link) && plainSlug(slug);
}

/**
 * Why a page address is never requested (`base.not_plain_text`): `the page address on
 * www.dramabox.com is not one plain path; nothing was requested`.
 * @param {string} url
 * @returns {string}
 */
export function notPlainText(url) {
  return `the page address on ${urlHost(url)} is not one plain path; nothing was requested`;
}

/**
 * Python's `repr` of a JSON value, for the texts that quote what a page held (`{page!r}`):
 * `'text'`, `None`, `True`, `5`, `1.5`, `[…]`, `{'k': …}`.
 * @param {unknown} value
 * @returns {string}
 */
export function jsonRepr(value) {
  if (value === null || value === undefined) return "None";
  if (value === true) return "True";
  if (value === false) return "False";
  if (typeof value === "number") return pyNumberText(value);
  if (typeof value === "string") return pyRepr(value);
  if (Array.isArray(value)) return `[${value.map(jsonRepr).join(", ")}]`;
  if (isDict(value)) {
    return `{${Object.entries(value)
      .map(([key, inner]) => `${pyRepr(key)}: ${jsonRepr(inner)}`)
      .join(", ")}}`;
  }
  return String(value);
}

// -- the gate -------------------------------------------------------------------------------------

/**
 * THE gate every media candidate passes before it is requested (`base.check_media`): a lock
 * anywhere wins — the episode's access from the listing and its media's access from the record
 * must both be `free` (no site gets `unlocked` in this release) —; then each candidate must be
 * https on one of the site's `mediaHosts` (no user, no other port), come from the episode's OWN
 * record (its id and its number: a neighbour's or a catalogue entry's address is never used) and
 * expire later than `now` + {@link EXPIRY_MARGIN_S} (an address without an expiry is never
 * requested either). Returns the addresses it lets through, in order; with none, why the first one
 * was refused and whether reading the episode's own record (again) may cure it: an address about
 * to expire, or — when the candidates did not come from that record — no address or no expiry. A
 * `problem` of the media (a record that is not the episode's own) is the reason, and nothing cures
 * it.
 * @param {Site} site
 * @param {Episode} episode
 * @param {EpisodeMedia} media
 * @param {number} now seconds since the epoch
 * @returns {MediaCheck}
 */
export function checkMedia(site, episode, media, now) {
  if (media.problem !== null) return { urls: [], reason: media.problem, refresh: false };
  if (episode.access !== "free" || media.access !== "free") return { urls: [], reason: GATE_LOCKED, refresh: false };
  if (media.candidates.length === 0) {
    return { urls: [], reason: GATE_NO_URL, refresh: media.source !== SOURCE_RECORD };
  }
  /** @type {string[]} */
  const urls = [];
  /** @type {string | null} */
  let first = null;
  for (const candidate of media.candidates) {
    const reason = candidateProblem(site, episode, candidate, now);
    if (reason === null) {
      if (!urls.includes(candidate.url)) urls.push(candidate.url);
    } else if (first === null) {
      first = reason;
    }
  }
  if (urls.length > 0) return { urls, reason: null, refresh: false };
  const refresh = first !== null && (STALE.has(first) || (UNREAD.has(first) && media.source !== SOURCE_RECORD));
  return { urls: [], reason: first, refresh };
}

/**
 * Why the gate refuses one candidate (`base.candidate_problem`, a `GATE_*` text), or null: in this
 * order, not https or not on the site's video host, not the episode's own record, no expiry,
 * expired, expiring within {@link EXPIRY_MARGIN_S}.
 * @param {Site} site
 * @param {Episode} episode
 * @param {MediaCandidate} candidate
 * @param {number} now
 * @returns {string | null}
 */
export function candidateProblem(site, episode, candidate, now) {
  const scheme = urlSplit(candidate.url)?.scheme ?? "";
  if (scheme !== "https") return GATE_NOT_HTTPS;
  if (!httpsOn(candidate.url, site.mediaHosts)) return GATE_FOREIGN_HOST;
  if (candidate.recordId !== episode.itemId || candidate.recordNumber !== episode.number) return GATE_NOT_OWN_RECORD;
  if (candidate.expiresAt === null) return GATE_NO_EXPIRY;
  if (candidate.expiresAt <= now) return GATE_EXPIRED;
  if (candidate.expiresAt < now + EXPIRY_MARGIN_S) return GATE_EXPIRES_SOON;
  return null;
}

/**
 * `DramaBox gave no usable play address (expired)` (`base.no_usable_url_text`).
 * @param {Site} site
 * @param {string} reason
 * @returns {string}
 */
export function noUsableUrlText(site, reason) {
  return `${site.name} ${NO_USABLE_URL_TEXT} (${reason})`;
}

/**
 * The start of a site episode's failure when its addresses were refused (403/404/410 even after a
 * fresh read of its own page) or served no video (`base.unavailable_text`): `DramaBox did not
 * serve the episode` — then `(HTTP 403 from <host>)`.
 * @param {Site} site
 * @returns {string}
 */
export function unavailableText(site) {
  return `${site.name} did not serve the episode`;
}

/**
 * A free episode whose own page says it is locked (`base.locked_in_record_text`): `DramaBox marks
 * the episode locked in its own page (unlock=false)` — nothing is requested.
 * @param {Site} site
 * @param {readonly string[]} hints
 * @returns {string}
 */
export function lockedInRecordText(site, hints) {
  const listed = hints.join("; ") || "locked";
  return `${site.name} marks the episode locked in its own page (${listed})`;
}

/**
 * An HTTP 429 from a site's video or image host (`base.media_rate_limited_text`): a stop, and the
 * cooldown.
 * @param {Site} site
 * @returns {string}
 */
export function mediaRateLimitedText(site) {
  return `rate limited (HTTP 429) by ${site.name}'s video server: wait 30-60 minutes before trying again`;
}

/**
 * An episode's own page answered with a status that is no refusal (`base.page_status_text`):
 * `DramaBox answered HTTP 404 for the episode's page`.
 * @param {Site} site
 * @param {number} status
 * @returns {string}
 */
export function pageStatusText(site, status) {
  return `${site.name} answered HTTP ${status} for the episode's page`;
}

/**
 * A cover address that is not on the site's image hosts: never requested (`base.cover_host_text`).
 * @param {Site} site
 * @returns {string}
 */
export function coverHostText(site) {
  return `; cover: not on ${site.name}'s image host`;
}

// -- a page's refusal -----------------------------------------------------------------------------

/**
 * The message of an HTTP 429 from a site's page (`base.rate_limited_text`).
 * @param {Site} site
 * @returns {string}
 */
export function rateLimitedText(site) {
  return `${site.name} is rate-limiting this address (HTTP 429): wait 30-60 minutes before trying again`;
}

/**
 * The message of a page the site refused (`base.refused_text`: HTTP 403, NetShort's 503).
 * @param {Site} site
 * @param {number} status
 * @returns {string}
 */
export function refusedText(site, status) {
  return `${site.name} refused the page (HTTP ${status}): wait 30-60 minutes before trying again`;
}

/**
 * The message of a block page or a human check in place of a page (`base.block_page_text`).
 * @param {Site} site
 * @returns {string}
 */
export function blockPageText(site) {
  return (
    `${site.name} answered with a block page or a human check, which DramaFetch never solves: ` +
    "wait 30-60 minutes before trying again"
  );
}

/**
 * Whether a page answer is the site refusing (`base.refusal`): HTTP 429 (rate limited); a status
 * of `site.refusalStatuses` (403; NetShort's 503 too); or, in a page that does not hold the drama's
 * data (`site.dataMarker`), one of `site.refusalMarkers` — CloudFront's `Request blocked`, a
 * captcha, Cloudflare's interstitial (`Just a moment...`, `_cf_chl_opt`) — but never a word of an
 * ordinary page (NetShort's pages all carry Cloudflare's passive `challenge-platform` script; that
 * is no marker). Each is a stop and the 30-minute cooldown. Pure; null for an ordinary answer,
 * whatever its status.
 * @param {Site} site
 * @param {PageAnswer} answer
 * @returns {Refusal | null}
 */
export function refusal(site, answer) {
  if (answer.status === 429) return { rateLimited: true, message: rateLimitedText(site) };
  if (site.refusalStatuses.includes(answer.status)) return { rateLimited: false, message: refusedText(site, answer.status) };
  if (!answer.text.includes(site.dataMarker)) {
    const lowered = answer.text.toLowerCase();
    if (site.refusalMarkers.some((marker) => lowered.includes(marker))) {
      return { rateLimited: false, message: blockPageText(site) };
    }
  }
  return null;
}

// -- the listing ----------------------------------------------------------------------------------

/**
 * The {@link Series} of a site's listing (`base.listing_series`), from its episodes in the order
 * the site listed them (an item repeated by id already dropped) and the items it could not read:
 * one episode per number — the first listed; each other one is said (`duplicate episode number 3:
 * item X left out (listed later), item Y kept`) —, the count check against the site's own count
 * (`catalog.countCheck` / `missingNumbers`: what the list certainly lacks), the listing's warnings in
 * the order `catalog.catalogWarnings` gives them, named after the site (`DramaBox announces 48
 * episodes, 6 listed`) after the adapter's own `warnings`, and the one page read (a `ListingPage` of
 * kind `embedded`; `endpoint` without a query).
 * @param {Site} site
 * @param {SeriesRef} ref
 * @param {{name: string | null, total: number | null, episodes: Episode[], skipped: SkippedItem[],
 *   warnings: string[], endpoint: string, items: number}} listed
 * @returns {Series}
 */
export function listingSeries(site, ref, listed) {
  /** @type {Map<number, Episode>} */
  const kept = new Map();
  /** @type {Duplicate[]} */
  const duplicates = [];
  for (const episode of listed.episodes) {
    const first = kept.get(episode.number);
    if (first === undefined) kept.set(episode.number, episode);
    else duplicates.push({ number: episode.number, kept: first, leftOut: episode, why: LEFT_OUT_LATER });
  }
  const merged = [...kept.keys()].sort((a, b) => a - b).map((number) => /** @type {Episode} */ (kept.get(number)));
  const itemsReceived = listed.episodes.length + listed.skipped.length;
  const numbers = merged.map((episode) => episode.number);
  const total = listed.total !== null && listed.total > 0 ? listed.total : null;
  const warnings = [
    ...listed.warnings,
    ...catalogWarnings(merged, listed.total, {
      duplicates,
      skipped: listed.skipped,
      itemsReceived,
      source: site.name,
    }),
  ];
  return {
    seriesId: ref.seriesId,
    name: listed.name,
    episodes: merged,
    totalHint: total,
    warnings,
    skippedItems: [...listed.skipped],
    itemsReceived,
    missingNumbers: missingNumbers(numbers, total, itemsReceived, MAX_EPISODE_NUMBER),
    earlyEnd: null,
    listing: {
      endpoint: listed.endpoint,
      pages: [
        {
          kind: "embedded",
          cursorAsked: null,
          countAsked: null,
          listed: true,
          items: listed.items,
          numbers: listed.episodes.map((episode) => episode.number),
          hasMore: false,
          cursor: null,
        },
      ],
    },
  };
}

/**
 * An entry the site listed without a usable id (`base.skipped_no_id`).
 * @returns {SkippedItem}
 */
export function skippedNoId() {
  return { reason: SKIP_NO_ID, itemId: null };
}

/**
 * An entry the site listed without a usable episode number (`base.skipped_no_number`).
 * @param {string} itemId
 * @returns {SkippedItem}
 */
export function skippedNoNumber(itemId) {
  return { reason: SKIP_NO_NUMBER, itemId };
}

/**
 * Scheme, host and path of an address — never its query (`base.endpoint_of`,
 * `ListingRecord.endpoint`).
 * @param {string} url
 * @returns {string}
 */
export function endpointOf(url) {
  return (url.split("#", 1)[0] ?? "").split("?", 1)[0] ?? "";
}

// -- locked episodes ------------------------------------------------------------------------------

/**
 * The row of a locked site episode, made without a request (`base.locked_message`): `looks locked:
 * unlock=false — watch it in the DramaBox app` when the site itself says so (`looks locked: unlock
 * unknown` for a guessed lock); with `includeLocked` it adds that DramaFetch never asks the site for
 * a locked episode.
 * @param {Site} site
 * @param {{lockHints: readonly string[], guessedLock: boolean}} episode
 * @param {{includeLocked?: boolean}} [options]
 * @returns {string}
 */
export function lockedMessage(site, episode, options = {}) {
  const hints = episode.lockHints.join("; ");
  let message = hints ? `looks locked: ${hints}` : "looks locked";
  if (!episode.guessedLock) message += ` — ${WATCH_IN_APP_TEXT.replace("{site}", site.name)}`;
  if (options.includeLocked) message += `; ${NEVER_ASKED_TEXT.replace("{site}", site.name)}`;
  return message;
}

// -- what is kept of a site's data: no signed value (`sites/discovery.py`'s redaction) -----------

/** Python's `\w` (a Unicode letter, number or `_`). */
const WORD_CHAR = String.raw`[\p{L}\p{N}_]`;
/**
 * A key whose value is never kept (`discovery.static._SENSITIVE_KEY_RE`, `(?i)token|csrf|cookie|
 * session|secret|password|^sid\b`), matched against `caseless(key)`.
 */
const SENSITIVE_KEY_RE = new RegExp(String.raw`token|csrf|cookie|session|secret|password|^sid(?!${WORD_CHAR})`, "u");
/** How deep {@link redactPayload} goes (`discovery.static._MAX_DEPTH`). */
const PAYLOAD_MAX_DEPTH = 12;
/** How deep {@link redactData} goes. */
const DATA_MAX_DEPTH = 64;
/**
 * Every address's query in a page's text (`discovery._QUERY_IN_TEXT_RE`): a scheme in any case
 * (`HTTPS:`) or none (`//host`, protocol-relative), its slashes plain or escaped (Next's `\/`), and
 * its query also inside JSON and Next's escaped strings (`\u0026` is part of it, an escaped quote ends
 * it). The scheme and the address before the query are bounded, so that a page is read in linear
 * time.
 */
const QUERY_IN_TEXT_RE = new RegExp(
  String.raw`(?<base>(?:[A-Za-z][A-Za-z0-9+.-]{0,30}:)?(?://|\\/\\/)(?:[^${PY_SPACE}"'<>?\\]|\\/){0,2048})\?(?<query>(?:[^${PY_SPACE}"'<>\\]|\\(?!["']))*)`,
  "gu",
);
/** What separates two query parameters in a page's text (`discovery._QUERY_SEPARATOR_RE`): `&`, `&amp;`, `\u0026`. */
const QUERY_SEPARATOR_RE = /(&amp;|\\u0026|&)/;
/** A string value that is an address (`discovery._ADDRESS_RE`): a scheme in any case, or none (`//host`). */
const ADDRESS_RE = /^(?:[A-Za-z][A-Za-z0-9+.-]{0,30}:)?\/\//;
/**
 * The query keys whose value is signed or names the viewer on either site
 * (`discovery.SIGNED_QUERY_KEYS`) — CloudFront's `Signature`, `Key-Pair-Id` and `Policy`;
 * NetShort's `auth_key` (its first field, the expiry, is kept), `eid`, `l` and `rc`; and the usual
 * names of a signature or a token — ({@link redactSigned}). Matched in any case.
 */
export const SIGNED_QUERY_KEYS = Object.freeze([
  "Signature",
  "Key-Pair-Id",
  "Policy",
  "auth_key",
  "eid",
  "l",
  "rc",
  "sig",
  "sign",
  "token",
  "X-Amz-Signature",
  "X-Amz-Credential",
  "X-Amz-Security-Token",
]);
/**
 * A query separator — `?`, `&`, `#` or `;` — as a page or an address writes it here
 * (`discovery._SEPARATOR`): plain (`;` also ends an HTML entity, `&#38;`, `&#x26;`), `&amp;`, JSON's
 * `\u0026` (`\u003f`, `\u0023`, `\u003b`), JavaScript's `\x26` (…), percent-encoded once (`%26`,
 * `%3F`, `%23`, `%3B`: an address inside another one's query) or twice (`%2526`, …). Written
 * lower-case, matched against `caseless(text)`.
 */
const SEPARATOR = String.raw`(?:[?&#;]|&amp;|\\(?:u00|x)(?:26|3f|23|3b)|%(?:25)?(?:26|3f|23|3b))`;
/**
 * `=` in these spellings (`discovery._EQUALS`): plain, percent-encoded once or twice (`%3D`, `%253D`),
 * JSON's `\u003d`, JavaScript's `\x3d`, the HTML entities `&#61;` and `&#x3d;`.
 */
const EQUALS = String.raw`(?:=|%(?:25)?3d|\\(?:u00|x)3d|&#0*61;|&#x0*3d;)`;
/**
 * A signed key's value wherever the key follows a query separator (any spelling of {@link SEPARATOR})
 * or starts the text, and `=` (any spelling of {@link EQUALS}) — `discovery._SIGNED_RE`: the
 * redaction fails closed, whatever the address around it looks like or whether one was found at
 * all. The value ends at `&`, `#`, an escaped `&` or `#` (`%26`, `%23`), a space, a quote, `<`, `>`
 * or a backslash that is no escaped slash (any other spelling of a separator stays in the value,
 * blanked with it: a key after it is lost, never a value kept). Not after any character at all: in
 * a page's scripts `l=` and `rc=` are variables (`var l=…`). Written lower-case and matched against
 * `caseless(text)` (Python's `re.IGNORECASE`).
 */
const SIGNED_RE = new RegExp(
  String.raw`(?<head>(?:^|${SEPARATOR})(?<key>${SIGNED_QUERY_KEYS.map((key) => key.toLowerCase()).join("|")})${EQUALS})(?<value>(?:\\/|(?!%26|%23)[^${PY_SPACE}"'<>&#\\])+)`,
  "gu",
);
/** The signed key whose value's first `-` field (the expiry) is kept (`discovery._EXPIRY_FIELD_KEY`). */
const EXPIRY_FIELD_KEY = "auth_key";
/**
 * Cloudflare's request id in the passive script's relative address (`…/main.js?ray=…`), its
 * analytics beacon's path and integrity hash (`discovery._CLOUDFLARE_RE`): blanked.
 */
const CLOUDFLARE_RE = new RegExp(String.raw`([?&]ray=|beacon\.min\.js/|integrity=["']sha[0-9]{3}-)[^${PY_SPACE}"'&\\]+`, "gu");
/**
 * Per-request tokens in a page's text (`discovery._TOKEN_VALUE_RE`): Cloudflare's `__CF$cv$params`
 * object keys (`r`, `t`, `u`, `ut`) and any key named like a token, a session, a secret or a
 * password — written lower-case and matched against `caseless(text)` (Python's `re.IGNORECASE`).
 */
const TOKEN_VALUE_RE = new RegExp(
  String.raw`(?<key>(?<![\p{L}\p{N}_$])(?:(?:r|t|u|ut)[${PY_SPACE}]*:|["']?(?:token|csrf${WORD_CHAR}*|session${WORD_CHAR}*|secret|password)["']?[${PY_SPACE}]*[:=])[${PY_SPACE}]*)(?<quote>["'])(?<value>[^"']*)\k<quote>`,
  "gu",
);

/**
 * A copy of a JSON value with the values of token-like keys replaced by `<redacted>`
 * (`discovery.static.redact_payload`), `<too deep>` past {@link PAYLOAD_MAX_DEPTH} levels.
 * @param {unknown} payload
 * @param {number} [depth]
 * @returns {unknown}
 */
export function redactPayload(payload, depth = 0) {
  if (depth > PAYLOAD_MAX_DEPTH) return "<too deep>";
  if (isDict(payload)) {
    return Object.fromEntries(
      Object.entries(payload).map(([key, value]) => [
        key,
        SENSITIVE_KEY_RE.test(caseless(key)) ? "<redacted>" : redactPayload(value, depth + 1),
      ]),
    );
  }
  if (Array.isArray(payload)) return payload.map((value) => redactPayload(value, depth + 1));
  return payload;
}

/**
 * The address a page's text writes, as the site means it (`discovery._address_of`): its escaped
 * slashes plain, a protocol-relative one with the page's own scheme (https).
 * @param {string} base
 * @returns {string}
 */
function addressOf(base) {
  const address = base.replaceAll("\\/", "/");
  return address.startsWith("//") ? `https:${address}` : address;
}

/**
 * `text` with the value of every signed key ({@link SIGNED_QUERY_KEYS}, any case) blanked wherever
 * the key follows a query separator ({@link SEPARATOR}: `?`, `&`, `#`, `;`,
 * `&amp;`, `&#38;`, `\u0026`, `\x26`, `%26`, `%2526`, …, or the start of the text) and `=`
 * ({@link EQUALS}: `%3D`, `\u003d`, `&#61;`, …): `REDACTED`, `auth_key`'s expiry kept
 * (`1797511800-REDACTED`) — `sites.discovery.redact_signed`, what fails closed when no address was
 * recognised, and after the media rule (a public value kept whole may hold a signed key).
 * @param {string} text
 * @returns {string}
 */
export function redactSigned(text) {
  // found in the caseless text (its indices are the text's), the head and the expiry kept as written
  let out = "";
  let last = 0;
  for (const match of caseless(text).matchAll(SIGNED_RE)) {
    const head = text.slice(match.index, match.index + (match.groups?.["head"] ?? "").length);
    const value = text.slice(match.index + head.length, match.index + match[0].length);
    const first = value.split("-", 1)[0] ?? "";
    const expiry = match.groups?.["key"] === EXPIRY_FIELD_KEY && /^[0-9]+$/.test(first);
    out += text.slice(last, match.index) + head + (expiry ? `${first}-REDACTED` : "REDACTED");
    last = match.index + match[0].length;
  }
  return out + text.slice(last);
}

/**
 * A page's text with every address's query values redacted by the site's rule — a media address
 * keeps the site's public keys and the first `-` field of its expiry keys, any other address
 * nothing; an address in any spelling (the scheme in any case or none, its slashes escaped) —, then
 * every signed value left anywhere blanked ({@link redactSigned}: the redaction fails closed) and
 * every per-request token blanked; separators (`&`, `&amp;`, `\u0026`) and keys stay
 * (`sites.discovery.redact_text`).
 * @param {Site} site
 * @param {string} text
 * @returns {string}
 */
export function redactText(site, text) {
  const queries = text.replace(QUERY_IN_TEXT_RE, (_match, /** @type {string} */ base, /** @type {string} */ query) => {
    const media = httpsOn(addressOf(base), site.mediaHosts);
    const keep = media ? site.publicQueryKeys : [];
    const firstField = media ? site.expiryQueryKeys : [];
    const parts = query.split(QUERY_SEPARATOR_RE);
    for (let index = 0; index < parts.length; index += 2) {
      const part = /** @type {string} */ (parts[index]);
      const equals = part.indexOf("=");
      if (equals < 0) continue;
      const name = part.slice(0, equals);
      const value = part.slice(equals + 1);
      if (value && !keep.includes(name)) {
        const first = value.split("-", 1)[0] ?? "";
        const expiry = firstField.includes(name) && /^[0-9]+$/.test(first);
        parts[index] = expiry ? `${name}=${first}-REDACTED` : `${name}=REDACTED`;
      }
    }
    return `${base}?${parts.join("")}`;
  });
  const blanked = redactSigned(queries.replace(CLOUDFLARE_RE, "$1REDACTED"));
  // the tokens: found in the caseless text (its indices are the text's), kept keys and quotes
  let out = "";
  let last = 0;
  for (const match of caseless(blanked).matchAll(TOKEN_VALUE_RE)) {
    const key = match.groups?.["key"] ?? "";
    const quote = match.groups?.["quote"] ?? "";
    out += blanked.slice(last, match.index + key.length) + `${quote}REDACTED${quote}`;
    last = match.index + match[0].length;
  }
  return out + blanked.slice(last);
}

/**
 * A copy of the JSON a site's page carries with no signed value in it (`sites.discovery.
 * redact_data`, what `--dump-raw` writes and the extension's "did not download" report keeps of a
 * site's list entries): token-like keys blanked ({@link redactPayload}), every media address
 * redacted by the site's own rule (`Site.redactUrl`: DramaBox's `Expires`, NetShort's plain keys
 * and `auth_key`'s expiry kept), every other address's query values `REDACTED` — an address in any
 * spelling (around spaces, its scheme in any case or none) —, a JSON-LD text row (`T{…`) redacted
 * as page text ({@link redactText}), and every signed value left in any string blanked, an
 * address's included ({@link redactSigned}: the redaction fails closed).
 * @param {Site} site
 * @param {unknown} data
 * @param {number} [depth]
 * @returns {unknown}
 */
export function redactData(site, data, depth = 0) {
  if (depth > DATA_MAX_DEPTH) return "<too deep>";
  if (isDict(data)) {
    const payload = /** @type {Record<string, unknown>} */ (redactPayload(data));
    return Object.fromEntries(Object.entries(payload).map(([key, value]) => [key, redactData(site, value, depth + 1)]));
  }
  if (Array.isArray(data)) return data.map((value) => redactData(site, value, depth + 1));
  if (typeof data !== "string") return data;
  const candidate = pyStrip(data);
  if (candidate.includes("?") && ADDRESS_RE.test(candidate)) {
    // the site's rule keeps a public value whole (`Expires`, `br`): a signed key written inside it
    // (`Expires=1;Signature=…`, `…%26Signature%3D…`) is blanked too
    return redactSigned(httpsOn(addressOf(candidate), site.mediaHosts) ? site.redactUrl(candidate) : redactQuery(candidate, []));
  }
  if (data.startsWith("T{")) return redactText(site, data);
  return redactSigned(data);
}
