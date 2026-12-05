// @ts-check
/**
 * The sites' network and their listing (5.1.0: DramaBox and NetShort, free episodes only), the port
 * of `sites/net.py` and `sites/discovery.py` for the extension.
 *
 * Everything is read with `fetch` from the extension's OWN page — no tab, no content script,
 * nothing done in the sites' pages — the way the Python tool's standard-library transport reads
 * them: one request at a time (the engine paces them), `credentials: "omit"` (no cookie is ever
 * read or sent: the sites play their free episodes to an anonymous visitor), `cache: "no-store"`,
 * no Referer (`referrerPolicy: "no-referrer"`; no declarativeNetRequest rule touches these
 * requests), the browser's own user agent, and at most ONE redirect, to the same origin only
 * (DramaBox's slugless link gets one 301 to its slug address): the request goes out with
 * `redirect: "manual"` and the redirect is followed through `redirects.fetchFollowing` — its target
 * learnt from `chrome.webRequest.onBeforeRedirect`, the observe-only tracker of the extension's own
 * requests —, so a second redirect, or one to another origin, is refused before that other origin
 * is ever asked (where the spec's first sketch said `redirect: "follow"` with a check of
 * `response.url` afterwards, which would have requested the other origin first: this is the
 * Python tool's rule exactly). A host the manifest does not cover is never requested, nor a page
 * address that is not one plain path (`sites/base.plainPageUrl`: a `\`, an escaped `.`, `/` or `\`,
 * a C0 control, a space or DEL, a dot segment — Chrome's `fetch` would read another path of the site
 * than the one built), nor one whose path Chrome's own parse does not keep as written
 * ({@link pathAsWritten}: the same check made by Chrome's `URL`, behind the plain rule).
 *
 * The listing ({@link discoverSite}) reads ONE page — the adapter's `listingUrl`: DramaBox's drama
 * page, NetShort's player page — after the list-page pause (`pacing.pagePause`, 0.8–1.6 s); a
 * refusal (HTTP 429, a 403, a block page, a human check: `sites/base.refusal`) throws
 * {@link SiteRateLimitedError} / {@link SiteBlockedError} — the engine records the 30-minute
 * cooldown, naming the site, and the run stops —; any other status or a page that is not the
 * drama's is a `DiscoveryError`. The adapter's `parseListing` does the rest (pure).
 *
 * Tests point the sites' real origins at the local fake server (`TestSettings.siteBaseUrls`, real
 * origin → base, honoured only in the test copy of the extension); with such a map in force, a
 * request to an origin it does not name is refused before it leaves, and the answers name the
 * real origin again, so the adapters and the gate see the addresses the site itself would give.
 */

import { urlSplit } from "../lib/catalog.js";
import { PAGE_DELAY_S, defaultRng, pagePause, sleepSeconds } from "../lib/pacing.js";
import { SiteListingError, notPlainText, plainPageUrl, refusal, urlHost } from "../lib/sites/base.js";
import { siteOfSeries } from "../lib/sites/index.js";
import { ChallengeError, DiscoveryError, RateLimitedError } from "./discovery.js";
import { oneLine, readBody } from "./downloader.js";
import { RedirectRefused, fetchFollowing, pageRedirects } from "./redirects.js";

/**
 * @typedef {import("../lib/sites/base.js").PageAnswer} PageAnswer
 * @typedef {import("../lib/catalog.js").Series} Series
 * @typedef {import("../lib/urls.js").SeriesRef} SeriesRef
 * @typedef {import("./redirects.js").RedirectTracker} RedirectTracker
 *
 * @typedef {object} SiteNet The sites' network as the listing and the downloader use it (tests
 *   inject fakes; `sites/net.SiteTransport`).
 * @property {(url: string) => Promise<PageAnswer>} readPage GET a page: an HTTP error status is an
 *   answer (its body read, best effort), not an exception; throws {@link SiteNetError}
 * @property {(url: string, accept: string) => Promise<{response: Response, url: string}>} fetchMedia
 *   GET a video or a cover: the answer, its body unread, and its final real address; throws
 *   {@link SiteNetError}
 *
 * @typedef {object} SiteNetOptions
 * @property {typeof fetch} [fetch]
 * @property {Readonly<Record<string, string>> | null} [siteBaseUrls] test mode only: a site's real
 *   origin → the base its requests go to instead
 * @property {RedirectTracker | null} [redirects] where the redirects are learnt (default: the page's
 *   tracker, `pageRedirects()`); null: none is followed
 * @property {number} [idleMs] a page transfer that delivers nothing for this long is cut short
 *
 * @typedef {SiteNetOptions & {net?: SiteNet, rng?: import("../lib/pacing.js").Rng,
 *   sleep?: (seconds: number) => Promise<void>, pageDelayS?: number}} SiteDiscoveryOptions
 */

/** A page transfer that delivers nothing for this long is cut short (`net.PAGE_TIMEOUT_S`). */
export const PAGE_TIMEOUT_S = 30;
/** The largest page read (`net.MAX_PAGE_BYTES`: the sites' pages are 100-400 KB). */
export const MAX_PAGE_BYTES = 8 * 1024 * 1024;
/** Redirects followed per request (`net.MAX_REDIRECTS`): one, to the same origin. */
export const MAX_SITE_REDIRECTS = 1;
/** What a page request accepts (`net.PAGE_ACCEPT`). */
export const PAGE_ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8";

/**
 * A request that could not be made or completed (`net.SiteNetError`): no connection, a redirect
 * refused (a second one, or one to another origin), a body over the limit, an origin a test map
 * does not name. The message names the host only.
 */
export class SiteNetError extends Error {
  /** @param {string} message */
  constructor(message) {
    super(message);
    this.name = "SiteNetError";
  }
}

/**
 * A site refused a page — HTTP 403, a block page, a human check —: a stop and the cooldown, like
 * TikTok's captcha (`errors.SiteBlockedError`). `site` is the site's name (`DramaBox`).
 */
export class SiteBlockedError extends ChallengeError {
  /**
   * @param {string} message
   * @param {string} site
   */
  constructor(message, site) {
    super(message);
    this.name = "SiteBlockedError";
    this.site = site;
  }
}

/** A site answered HTTP 429 for a page: a stop and the cooldown (`errors.SiteRateLimitedError`). */
export class SiteRateLimitedError extends RateLimitedError {
  /**
   * @param {string} message
   * @param {string} site
   */
  constructor(message, site) {
    super(message);
    this.name = "SiteRateLimitedError";
    this.site = site;
  }
}

/**
 * `scheme://host[:port]` of an address, lower case (`net._origin`); `""` for one `urlsplit`
 * refuses.
 * @param {string} url
 * @returns {string}
 */
export function originOf(url) {
  const parts = urlSplit(url);
  return parts === null ? "" : `${parts.scheme}://${parts.netloc}`.toLowerCase();
}

const UTF8 = new TextEncoder();
/** An address's path as written: what follows `scheme://authority`, up to its query or fragment. */
const WRITTEN_PATH_RE = /^[A-Za-z][A-Za-z0-9+.-]*:\/\/[^/?#]*([^?#]*)/;

/**
 * The bytes a path names: each `%XX` escape its byte, any other character its UTF-8 (a lone
 * surrogate U+FFFD's, as Chrome writes it) — so that `é`, `%C3%A9` and `%c3%a9` are the same path,
 * and so are `|` and Chrome's `%7C`.
 * @param {string} path
 * @returns {number[]}
 */
function pathBytes(path) {
  /** @type {number[]} */
  const bytes = [];
  for (const piece of path.split(/(%[0-9A-Fa-f]{2})/)) {
    if (/^%[0-9A-Fa-f]{2}$/.test(piece)) bytes.push(Number.parseInt(piece.slice(1), 16));
    else bytes.push(...UTF8.encode(piece));
  }
  return bytes;
}

/**
 * Whether Chrome asks the path of `url` as written: its own parse (`new URL`, what `fetch` asks)
 * names the same bytes as the path written between the authority and the query — Chrome trims a C0
 * control or a space from both ends of an address, drops a tab or a newline anywhere, reads `\` as
 * `/` and resolves dot segments, any of which makes it another page of the site than the one built
 * (`…/41000102010/..` + U+0001 is `/drama/` to it); its escapes (`"` → `%22`, `é` → `%C3%A9`)
 * change no byte. The check behind `sites/base.plainPageUrl`, which already refuses every such
 * address: no port, the Python tool's urllib sends the path as written.
 * @param {string} url
 * @returns {boolean}
 */
export function pathAsWritten(url) {
  const written = WRITTEN_PATH_RE.exec(url)?.[1];
  if (written === undefined) return false;
  let pathname;
  try {
    pathname = new URL(url).pathname;
  } catch {
    return false;
  }
  const asked = pathBytes(pathname);
  const expected = pathBytes(written || "/");
  return asked.length === expected.length && asked.every((byte, index) => byte === expected[index]);
}

/**
 * The test origin map as the network uses it: origins lower case, bases without a trailing slash;
 * empty without one.
 * @param {Readonly<Record<string, string>> | null | undefined} siteBaseUrls
 * @returns {Map<string, string>}
 */
export function originMap(siteBaseUrls) {
  /** @type {Map<string, string>} */
  const map = new Map();
  for (const [origin, base] of Object.entries(siteBaseUrls ?? {})) map.set(originOf(origin), base.replace(/\/+$/, ""));
  return map;
}

/**
 * Where a request for `url` goes (`net._route`): `url` itself, or — under a test map — the base its
 * origin maps to plus its path and query (an origin the map does not name is refused:
 * {@link SiteNetError}, nothing requested).
 * @param {string} url
 * @param {Map<string, string>} map
 * @returns {string}
 */
export function routeUrl(url, map) {
  if (map.size === 0) return url;
  const base = map.get(originOf(url));
  if (base === undefined) throw new SiteNetError(`${urlHost(url)} is not in the test origin map; nothing was requested`);
  const parts = urlSplit(url);
  const rest = parts === null ? "" : parts.path + (parts.query ? `?${parts.query}` : "");
  return base + rest;
}

/**
 * The real address of an answer (`net._unroute`): under a test map, the base back to `url`'s
 * origin.
 * @param {string} final the address answered (routed)
 * @param {string} url the real address asked for
 * @param {Map<string, string>} map
 * @returns {string}
 */
export function unrouteUrl(final, url, map) {
  if (map.size === 0) return final;
  const base = map.get(originOf(url));
  if (base !== undefined && final.startsWith(base)) return originOf(url) + final.slice(base.length);
  return final;
}

/**
 * A page's bytes as text: its charset (`Content-Type`), else UTF-8; bytes that do not decode are
 * replaced, a byte-order mark kept (Python's `bytes.decode(charset, errors="replace")`).
 * @param {Uint8Array} bytes
 * @param {string} contentType
 * @returns {string}
 */
function decodeText(bytes, contentType) {
  const charset = /;\s*charset\s*=\s*"?([^";\s]+)"?/i.exec(contentType)?.[1] ?? "utf-8";
  try {
    return new TextDecoder(charset.toLowerCase(), { ignoreBOM: true }).decode(bytes);
  } catch {
    return new TextDecoder("utf-8", { ignoreBOM: true }).decode(bytes);
  }
}

/**
 * The sites' network ({@link SiteNet}) over `fetch` from the extension's own page: see the module
 * comment. A redirect is followed once, to the same origin, through the page's redirect tracker.
 * @param {SiteNetOptions} [options]
 * @returns {SiteNet}
 */
export function siteNetwork(options = {}) {
  const fetchFn = options.fetch ?? ((input, init) => fetch(input, init));
  const map = originMap(options.siteBaseUrls);
  const redirects = options.redirects === undefined ? pageRedirects() : options.redirects;
  const idleMs = options.idleMs ?? PAGE_TIMEOUT_S * 1000;

  /**
   * GET `url` (routed), following at most one same-origin redirect; the answer and its real
   * address. A fetch that throws throws as it is.
   * @param {string} url
   * @param {string} accept
   * @returns {Promise<{response: Response, url: string}>}
   */
  const request = async (url, accept) => {
    const host = urlHost(url);
    let routed;
    try {
      routed = new URL(routeUrl(url, map)).href; // the form Chrome reports a redirect of
    } catch (error) {
      if (error instanceof SiteNetError) throw error;
      throw new SiteNetError(`${host} is no address DramaFetch can read; nothing was requested`);
    }
    const origin = originOf(routed);
    /** @type {string | null} a redirect target of another origin, refused */
    let elsewhere = null;
    /** @type {RequestInit} */
    const init = {
      method: "GET",
      credentials: "omit",
      cache: "no-store",
      redirect: "manual",
      referrerPolicy: "no-referrer",
      headers: { Accept: accept },
    };
    try {
      const followed = await fetchFollowing(routed, {
        fetch: fetchFn,
        init,
        redirects,
        maxRedirects: MAX_SITE_REDIRECTS,
        allowed: (target) => {
          if (originOf(target) === origin) return true;
          elsewhere = target;
          return false;
        },
      });
      return { response: followed.response, url: unrouteUrl(followed.url, url, map) };
    } catch (error) {
      if (!(error instanceof RedirectRefused)) throw error;
      if (error.kind !== "target") throw new SiteNetError(`${host} redirected more than once; not followed`);
      if (elsewhere !== null) throw new SiteNetError(`${host} redirected to another site (${urlHost(elsewhere)}); not followed`);
      throw new SiteNetError(error.message);
    }
  };

  return {
    async readPage(url) {
      // another path of the site than the one built (a `\`, an escape, a control character, a dot
      // segment — or anything else Chrome's own parse would not keep as written): never asked
      if (!plainPageUrl(url) || !pathAsWritten(url)) throw new SiteNetError(notPlainText(url));
      const host = urlHost(url);
      let answer;
      try {
        answer = await request(url, PAGE_ACCEPT);
      } catch (error) {
        if (error instanceof SiteNetError) throw error;
        throw new SiteNetError(`could not read the page from ${host}: ${oneLine(error)}`);
      }
      const { response } = answer;
      const contentType = response.headers.get("content-type") ?? "";
      /** @type {Uint8Array} */
      let bytes;
      if (response.status >= 400) {
        // an error's page: read as far as it goes (best effort), as Python reads an HTTPError's
        try {
          bytes = (await readBody(response, { idleMs, maxBytes: MAX_PAGE_BYTES })).subarray(0, MAX_PAGE_BYTES);
        } catch {
          bytes = new Uint8Array(0);
        }
      } else {
        try {
          bytes = await readBody(response, { idleMs, maxBytes: MAX_PAGE_BYTES });
        } catch (error) {
          throw new SiteNetError(`the page from ${host} was cut short: ${oneLine(error)}`);
        }
        if (bytes.length > MAX_PAGE_BYTES) throw new SiteNetError("the page is larger than DramaFetch reads");
      }
      return { status: response.status, url: answer.url, text: decodeText(bytes, contentType) };
    },
    async fetchMedia(url, accept) {
      try {
        return await request(url, accept);
      } catch (error) {
        if (error instanceof SiteNetError) throw error;
        throw new SiteNetError(`could not reach ${urlHost(url)}: ${oneLine(error)}`);
      }
    },
  };
}

/**
 * Resolve a site's drama from its one page (`sites/discovery.SiteDiscovery.discover`; see the
 * module comment): the list-page pause, ONE page read, the refusal rule, the status, the adapter's
 * `parseListing`.
 * @param {SeriesRef} ref
 * @param {SiteDiscoveryOptions} [options]
 * @returns {Promise<Series>}
 */
export async function discoverSite(ref, options = {}) {
  const site = siteOfSeries(ref.seriesId);
  if (site === null) throw new DiscoveryError(`${ref.seriesId} is no drama of a site DramaFetch reads`);
  const url = site.listingUrl(ref);
  const pause = pagePause(options.rng ?? defaultRng, options.pageDelayS ?? PAGE_DELAY_S);
  if (pause > 0) await (options.sleep ?? ((seconds) => sleepSeconds(seconds)))(pause);
  const net = options.net ?? siteNetwork(options);
  let answer;
  try {
    answer = await net.readPage(url);
  } catch (error) {
    if (error instanceof SiteNetError) throw new DiscoveryError(`could not read ${site.name}'s drama page: ${error.message}`);
    throw error;
  }
  const refused = refusal(site, answer);
  if (refused !== null) {
    if (refused.rateLimited) throw new SiteRateLimitedError(refused.message, site.name);
    throw new SiteBlockedError(refused.message, site.name);
  }
  if (answer.status !== 200) throw new DiscoveryError(`${site.name} answered HTTP ${answer.status} for the drama page`);
  try {
    return site.parseListing(ref, answer);
  } catch (error) {
    if (error instanceof SiteListingError) throw new DiscoveryError(error.message);
    throw error;
  }
}
