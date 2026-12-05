// @ts-check
/**
 * The sites DramaFetch reads besides TikTok (5.1.0): DramaBox and NetShort, free episodes only — a
 * port of `sites/__init__.py` (the registry), parity-tested. Pure: no `chrome.*`, no DOM.
 *
 * The owner's decisions of 2026-12-04: free episodes only — what the site plays to an anonymous
 * visitor —, every rule of TikTok's (the pacing floors, the one cooldown, the integrity checks, the
 * names) applies to them, and nothing that unlocks, buys, decrypts, re-signs or guesses anything.
 * Each site is one pure adapter (`./dramabox.js`, `./netshort.js`: a `Site`), the shared rules live
 * in `./base.js` (the gate, the refusal rule, the listing's assembly) — four modules, as the Python
 * package has them: the adapters read `./base.js`, and this registry reads the adapters, so no
 * module of `lib/sites` imports another in a circle. The network is the app's
 * (`app/sitediscovery.js`).
 */

import { PY_SPACE, TIKTOK_NAME, TIKTOK_SITE, caseless, pyHead, pyRepr, pyStrip, siteOf } from "../messages.js";
import { SITE as DRAMABOX } from "./dramabox.js";
import { SITE as NETSHORT } from "./netshort.js";

/**
 * @typedef {import("./base.js").Site} Site
 * @typedef {import("../urls.js").SeriesRef} SeriesRef
 */

/** Every site DramaFetch reads besides TikTok, by key, in the order links are tried (`sites.SITES`). */
export const SITES = Object.freeze({ [DRAMABOX.key]: DRAMABOX, [NETSHORT.key]: NETSHORT });

/** An address of a supported site pasted without its scheme (`sites._SCHEMELESS_RE`), matched against `caseless(text)`. */
const SCHEMELESS_RE = new RegExp(
  `^(?:${Object.values(SITES)
    .flatMap((site) => [...site.linkHosts].sort((a, b) => a.length - b.length))
    .map((host) => host.replaceAll(".", "\\."))
    .join("|")})/`,
);
/** The host of an address (`sites.site_link_problem`'s pattern): read from the text as pasted. */
const HOST_RE = new RegExp(String.raw`^https?://([^/?#${PY_SPACE}:]+)`, "d");

/**
 * The site whose key is `key` (`dramabox`), null for TikTok and anything unknown (`sites.site_named`).
 * @param {string} key
 * @returns {Site | null}
 */
export function siteNamed(key) {
  return Object.hasOwn(SITES, key) ? /** @type {Site} */ (SITES[/** @type {keyof typeof SITES} */ (key)]) : null;
}

/**
 * The site of a series id (`dramabox:42000026799`), null for TikTok's (`sites.site_of_series`).
 * @param {string} seriesId
 * @returns {Site | null}
 */
export function siteOfSeries(seriesId) {
  return siteNamed(siteOf(seriesId));
}

/**
 * Whose list, whose refusal (`sites.source_name`): `TikTok` for a TikTok series id, the site's name
 * otherwise (`DramaBox`) — what the report lines and the warnings name (5.1.0).
 * @param {string} seriesId
 * @returns {string}
 */
export function sourceName(seriesId) {
  return siteOfSeries(seriesId)?.name ?? TIKTOK_NAME;
}

/**
 * `https://` + `text` when it is a supported site's address pasted without its scheme
 * (`www.dramabox.com/drama/…`), else `text` (`sites.with_scheme`).
 * @param {string} text
 * @returns {string}
 */
export function withScheme(text) {
  return SCHEMELESS_RE.test(caseless(text)) ? `https://${text}` : text;
}

/**
 * The drama a supported site's link names (each site's `parseUrl`, in {@link SITES} order), or null
 * (`sites.parse_site_url`); an address pasted without its scheme is read with `https://`. A bare id
 * is never a site's: bare ids stay TikTok's (NetShort's 19-digit ids lie inside TikTok's range).
 * @param {string} text
 * @returns {SeriesRef | null}
 */
export function parseSiteUrl(text) {
  const candidate = withScheme(pyStrip(text));
  for (const site of Object.values(SITES)) {
    const ref = site.parseUrl(candidate);
    if (ref !== null) return ref;
  }
  return null;
}

/**
 * What is wrong with an address on a supported site's host that names no drama DramaFetch can read
 * (the site's home page, a search; `sites.site_link_problem`): `Not a DramaBox drama link: '…'.
 * Expected …`; null for any other text.
 * @param {string} text
 * @returns {string | null}
 */
export function siteLinkProblem(text) {
  const candidate = withScheme(pyStrip(text));
  const match = HOST_RE.exec(caseless(candidate));
  const span = match?.indices?.[1];
  if (span === undefined) return null;
  const host = candidate.slice(span[0], span[1]).toLowerCase();
  for (const site of Object.values(SITES)) {
    if (site.linkHosts.includes(host)) {
      return `Not a ${site.name} drama link: ${pyRepr(pyHead(candidate, 120))}. Expected ${site.linkExample}.`;
    }
  }
  return null;
}

/**
 * Whether a series is a supported site's (not TikTok's; `sites.is_site_series`).
 * @param {{seriesId: string}} ref
 * @returns {boolean}
 */
export function isSiteSeries(ref) {
  return siteOf(ref.seriesId) !== TIKTOK_SITE;
}
