// @ts-check
/**
 * The library: the user's TikTok Bookmark (**Favorites** → **Drama** on their own profile) as the
 * DramaFetch tab shows it — DramaFetch 1.6.0, the owner's request of 2026-11-19. Pure: no
 * `chrome.*`, no DOM (`src/app/app.js` reads the list with `src/app/favorites.js`, shows it as a
 * compact list — one row per drama, {@link LIBRARY_PAGE_SIZE} a page ({@link pageWindow}), DramaFetch
 * 5.0.0 — and keeps the library in `chrome.storage.local`). An extension-only feature, like the favorites
 * list: the Python tool has none, and nothing here decides anything about a download — the library
 * only puts series ids into the existing engine (a `batch` job, the same as a paste of their ids
 * into the box). DramaFetch never changes the list: since 3.0.0 (the owner's decision of
 * 2026-11-25) nothing removes a drama from the user's Favorites.
 *
 * What it decides:
 * - what DramaFetch's OWN records say of each drama ({@link progressOf}, no request): the episodes
 *   saved and how many it has — the list's count raised to what the records hold: the number its
 *   row shows, **Downloading · saved/total**'s fraction, **Most episodes** and the selection's sum
 *   alike, so a row never disagrees with itself;
 * - a row's state, from the jobs alone ({@link libraryStatus}): `queued` (in a waiting `batch` /
 *   `selection` job), `running` (the series the running job is downloading), else `idle` — since
 *   3.0.0 (the owner's decision of 2026-11-25) a drama shows no lasting status (no **On disk**,
 *   **Partly** or **Not downloaded**, no locked count) and the library has no status filters;
 * - the twins ({@link twinIds}: different series of the same title), the sort orders
 *   ({@link sortedItems}; the one picked last kept across sessions, read back with
 *   {@link librarySortOf}), the search ({@link titleMatches} of `lib/favorites.js`) and the page of
 *   what they leave that the list shows ({@link pageWindow}: 20 dramas a page, the owner's decision
 *   of 2026-11-30);
 * - the smart refresh's question ({@link unchangedSince}): is TikTok's list still the library's —
 *   TikTok's `total` equal to the library's dramas AND the first page's series ids, in order, the
 *   library's first ones? Then one request was enough — while the library's episode counts, the
 *   numbers its rows show, are fresh ({@link countsFresh}: its whole list read less than
 *   `RECHECK_AFTER_S`, 24 h, ago — the engine's own trust in a complete series —: a series that
 *   gained episodes moves neither TikTok's total nor its first page, so only a whole read sees it);
 * - what the library keeps across sessions ({@link libraryRecord} / {@link libraryOf}): the list's
 *   dramas (`seriesId`, `title`, `episodes`, `durationS`), TikTok's count, when it was read and the
 *   profile it was read from — NO cover URL, no address, nothing signed (the favorites list's
 *   address lives in `chrome.storage.session` only, and since 5.0.0 the page shows no cover, so it
 *   keeps no cover address anywhere). A library DramaFetch 2.x kept may still name the
 *   dramas it had removed from the Favorites: those leave the library as it is read back, a count
 *   2.x had not confirmed reads as unknown, and nothing writes either again.
 */

import { isDict } from "./catalog.js";
import { cleanTitle, knownEpisodes } from "./favorites.js";
import { RECHECK_AFTER_S } from "./messages.js";
import { completeSince, doneEntries, lockedNumbers, readState, sortedEntries } from "./state.js";

/** The version of the stored library (`favoritesLibrary`): another one is no library. */
export const LIBRARY_VERSION = 1;
/**
 * How many dramas a page of the library's list shows (DramaFetch 5.0.0, the owner's decision of
 * 2026-11-30: “Que se muestren hasta 20 dramas por página (con botones de previous y next)”).
 */
export const LIBRARY_PAGE_SIZE = 20;
/** The sort orders: the list's own (newest favorite first), title A–Z, most episodes first. */
export const LIBRARY_SORTS = Object.freeze(/** @type {const} */ (["recent", "title", "episodes"]));
/** The sort order of a library nobody sorted yet: the list's own. */
export const DEFAULT_LIBRARY_SORT = "recent";
/** A profile's handle as TikTok's addresses carry it (`/@<handle>`). */
const HANDLE_RE = /^[A-Za-z0-9._-]{1,64}$/;
const ID_RE = /^[0-9]{15,22}$/;
const ENDED = /** @type {const} */ (["cap", "until", "empty", "cursor"]);

/**
 * @typedef {import("./favorites.js").FavoriteItem} FavoriteItem
 * @typedef {"queued" | "running" | "idle"} LibraryStatus a row's state, from the jobs alone
 *   ({@link libraryStatus})
 * @typedef {typeof LIBRARY_SORTS[number]} LibrarySort
 *
 * @typedef {object} Progress What DramaFetch's own records say of a drama ({@link progressOf}).
 * @property {number} saved the episodes saved (a `done` entry, or one a run found on disk)
 * @property {number | null} total how many episodes it has: the list's count raised to the highest
 *   episode number the records hold, else what the records know, else null — the number its row
 *   shows and **Downloading · saved/total** counts against
 *
 * @typedef {object} LibraryEntry One drama as the list sees it.
 * @property {FavoriteItem} item
 * @property {Progress} progress
 *
 * @typedef {object} PageWindow One page of the library's list ({@link pageWindow}).
 * @property {number} page the page, from 0
 * @property {number} pages how many pages the list has — 1 at least: an empty list is one empty page
 * @property {number} start the index of the page's first row in the list
 * @property {number} end the index after its last row (`start` for an empty page)
 *
 * @typedef {object} StoredItem A drama as the library keeps it: no cover URL, nothing signed.
 * @property {string} seriesId
 * @property {string | null} title
 * @property {number | null} episodes
 * @property {number | null} durationS
 *
 * @typedef {object} StoredLibrary The library kept across sessions (`favoritesLibrary` in
 *   `chrome.storage.local`, a cache: best effort).
 * @property {typeof LIBRARY_VERSION} v
 * @property {number} listedAt when the list was read, seconds since the epoch
 * @property {number | null} total how many dramas TikTok counts, as last read
 * @property {number | null} countedAt when that count was read (the smart refresh's first page
 *   reads it again), seconds since the epoch
 * @property {number | null} fullReadAt when a listing last read the WHOLE list — every drama's
 *   episode count with it —, seconds since the epoch; null when the list was not read to its end
 *   (the smart refresh's first page never changes it)
 * @property {boolean} complete the list's end was reached
 * @property {boolean} short TikTok stopped sending the list before its end
 * @property {"cap" | "until" | "empty" | "cursor" | null} ended why the listing ended early
 * @property {string | null} profile the `@handle` of the TikTok tab the list was read from
 * @property {StoredItem[]} items the list's dramas, in its order, each once
 */

/**
 * How many episodes DramaFetch's records know a series has, when the list names none: the episodes
 * a run found complete plus the ones it recorded locked, else the highest episode number recorded.
 * @param {import("./state.js").SeriesState} state
 * @returns {number | null}
 */
function recordedTotal(state) {
  if (completeSince(state) !== null && typeof state.complete_episodes === "number") {
    return state.complete_episodes + lockedNumbers(state).length;
  }
  const entries = sortedEntries(state);
  const last = entries[entries.length - 1];
  return last === undefined ? null : last.number;
}

/**
 * What DramaFetch's own records say of a drama — read-only, no request: the episodes saved and how
 * many it has (the list's `episodes` raised to the highest episode number the records hold — under
 * a complete mark, one on disk or locked only: `lib/favorites.knownEpisodes` —, else what the
 * records know: a complete run's count plus the episodes it recorded locked, else the highest
 * episode number recorded). Nothing else: since 3.0.0 a row shows no status from the records and
 * no locked count.
 * @param {unknown} raw the stored state (`series:<id>`)
 * @param {string} seriesId
 * @param {number | null} episodes the list's episode count
 * @returns {Progress}
 */
export function progressOf(raw, seriesId, episodes) {
  const state = readState(raw, seriesId);
  const saved = state === null ? 0 : doneEntries(state, () => true).length;
  const listed = state === null ? (episodes !== null && episodes > 0 ? episodes : null) : knownEpisodes(state, episodes);
  return { saved, total: listed ?? (state === null ? null : recordedTotal(state)) };
}

/**
 * A row's state, from the jobs alone: `running` while the running job downloads its drama, else
 * `queued` while a download job of it waits, else `idle` — the row then shows no status at all
 * (3.0.0: nothing from the records).
 * @param {{queued: boolean, running: boolean}} jobs
 * @returns {LibraryStatus}
 */
export function libraryStatus(jobs) {
  if (jobs.running) return "running";
  if (jobs.queued) return "queued";
  return "idle";
}

/**
 * The library's dramas, each once, at its first place in the list (a drama the list holds twice
 * is one row).
 * @template {{seriesId: string}} T
 * @param {readonly T[]} items
 * @returns {T[]}
 */
export function distinctItems(items) {
  /** @type {Set<string>} */
  const seen = new Set();
  return items.filter((item) => {
    if (seen.has(item.seriesId)) return false;
    seen.add(item.seriesId);
    return true;
  });
}

/**
 * The series of the library whose title (on one line, NFC: `cleanTitle`) another DIFFERENT series
 * of it bears too — the badge “Same title as another favorite”. A drama without a title has none.
 * @param {readonly FavoriteItem[]} items
 * @returns {Set<string>}
 */
export function twinIds(items) {
  /** @type {Map<string, Set<string>>} title → the series bearing it */
  const byTitle = new Map();
  for (const item of items) {
    const title = item.title === null ? "" : cleanTitle(item.title);
    if (title === "") continue;
    const bearing = byTitle.get(title) ?? new Set();
    bearing.add(item.seriesId);
    byTitle.set(title, bearing);
  }
  /** @type {Set<string>} */
  const twins = new Set();
  for (const bearing of byTitle.values()) if (bearing.size > 1) for (const seriesId of bearing) twins.add(seriesId);
  return twins;
}

/**
 * Titles compared as people read them: letter case and accents aside (`Á` sorts with `A`), numbers
 * by value (`Episode 2` before `Episode 10`).
 */
const TITLE_ORDER = new Intl.Collator(undefined, { sensitivity: "base", numeric: true });

/**
 * A sort order as the library keeps it across sessions (`librarySort` in `chrome.storage.local`)
 * or as its menu holds it: one of {@link LIBRARY_SORTS}, else — nothing kept yet, or anything else
 * — the list's own ({@link DEFAULT_LIBRARY_SORT}).
 * @param {unknown} value
 * @returns {LibrarySort}
 */
export function librarySortOf(value) {
  return typeof value === "string" && /** @type {readonly string[]} */ (LIBRARY_SORTS).includes(value) ? /** @type {LibrarySort} */ (value) : DEFAULT_LIBRARY_SORT;
}

/**
 * The library in a sort order, a new array: `recent` the list's own order (newest favorite first),
 * `title` A–Z ({@link TITLE_ORDER}: letter case and accents aside, numbers by value; a drama
 * without a title last), `episodes` most first — the number each row shows, `progress.total` (a
 * drama whose count is unknown last); ties keep the list's order.
 * @template {{item: FavoriteItem, progress: Progress}} T
 * @param {readonly T[]} entries in the list's order
 * @param {LibrarySort} sort
 * @returns {T[]}
 */
export function sortedItems(entries, sort) {
  const indexed = entries.map((entry, index) => ({ entry, index }));
  if (sort === "title") {
    indexed.sort((a, b) => {
      const left = a.entry.item.title === null ? null : cleanTitle(a.entry.item.title);
      const right = b.entry.item.title === null ? null : cleanTitle(b.entry.item.title);
      if (left === null || right === null) return left === right ? a.index - b.index : left === null ? 1 : -1;
      return TITLE_ORDER.compare(left, right) || a.index - b.index;
    });
  } else if (sort === "episodes") {
    indexed.sort((a, b) => {
      const left = a.entry.progress.total;
      const right = b.entry.progress.total;
      if (left === null || right === null) return left === right ? a.index - b.index : left === null ? 1 : -1;
      return right - left || a.index - b.index;
    });
  }
  return indexed.map(({ entry }) => entry);
}

/**
 * One page of a list of `count` rows, `size` rows a page (DramaFetch 5.0.0: the library's
 * {@link LIBRARY_PAGE_SIZE}): page `page` (from 0) held to the list's pages — a page past the end
 * (a search that narrowed the list, an update that shortened it) is the last one, one before the
 * first, or no number at all, the first — and the rows it shows, `start` to `end`. An empty list is
 * one empty page.
 * @param {number} count
 * @param {number} page
 * @param {number} [size]
 * @returns {PageWindow}
 */
export function pageWindow(count, page, size = LIBRARY_PAGE_SIZE) {
  const rows = Number.isSafeInteger(count) && count > 0 ? count : 0;
  const per = Number.isSafeInteger(size) && size > 0 ? size : LIBRARY_PAGE_SIZE;
  const pages = Math.max(1, Math.ceil(rows / per));
  const asked = Number.isNaN(page) ? 0 : Math.trunc(page);
  const index = Math.min(Math.max(0, asked), pages - 1);
  const start = index * per;
  return { page: index, pages, start, end: Math.min(rows, start + per) };
}

/**
 * The episodes a selection adds up to: the sum of the selected dramas' episode counts as their
 * rows show them (`progress.total`: the list's count raised to what the records hold; a drama
 * whose count is unknown adds none), each drama once.
 * @param {readonly {item: FavoriteItem, progress: Progress}[]} entries
 * @param {ReadonlySet<string>} selected series ids
 * @returns {number}
 */
export function selectionEpisodes(entries, selected) {
  /** @type {Set<string>} */
  const counted = new Set();
  let sum = 0;
  for (const { item, progress } of entries) {
    if (!selected.has(item.seriesId) || counted.has(item.seriesId)) continue;
    counted.add(item.seriesId);
    sum += progress.total ?? 0;
  }
  return sum;
}

/**
 * The smart refresh's question, asked of the first page of TikTok's list: is the library still
 * TikTok's list? Yes when TikTok's `total` equals the library's dramas AND the first page's series
 * ids are, in order, the library's first ones — a favorite added sits at the top (newest first) and
 * changes that page, one the user took out changes the total. Anything else — no total, a page
 * longer than the library, an id out of place — reads the list on.
 * @param {readonly string[]} kept the library's series ids, in its order
 * @param {readonly string[]} firstPage the series ids of TikTok's first page, in order
 * @param {number | null} total TikTok's count on that page
 * @returns {boolean}
 */
export function unchangedSince(kept, firstPage, total) {
  if (total === null || total !== kept.length || firstPage.length > kept.length) return false;
  if (firstPage.length === 0) return total === 0;
  return firstPage.every((seriesId, index) => kept[index] === seriesId);
}

/**
 * Whether what was read at `readAt` — the library's whole list (its episode counts), or a run
 * that found a series complete — is still trusted at `nowS`: less than `RECHECK_AFTER_S` (24 h)
 * ago, the engine's own window for a complete series (a time in the future is not trusted). A
 * series gains episodes without moving TikTok's count or the list's first page.
 * @param {number | null} readAt seconds since the epoch, or null (never)
 * @param {number} nowS
 * @returns {boolean}
 */
export function countsFresh(readAt, nowS) {
  if (readAt === null) return false;
  const age = nowS - readAt;
  return age >= 0 && age < RECHECK_AFTER_S;
}

/**
 * The `@handle` of a TikTok profile page's address (`https://www.tiktok.com/@<handle>…`, or the
 * fake TikTok's `/@<handle>` in test mode), or null when the address names none DramaFetch can
 * read (letters, digits, `.`, `_` and `-`, as TikTok's handles are).
 * @param {string} url
 * @returns {string | null}
 */
export function profileHandleOf(url) {
  if (typeof url !== "string") return null;
  const match = /^https?:\/\/[^/?#\s]+\/@([^/?#\s]+)/i.exec(url);
  if (match === null) return null;
  let handle = String(match[1]);
  try {
    handle = decodeURIComponent(handle);
  } catch {
    return null;
  }
  return HANDLE_RE.test(handle) ? `@${handle}` : null;
}

/**
 * `value` when it is a profile's `@handle` as {@link profileHandleOf} gives one, else null: what a
 * stored handle is read back as.
 * @param {unknown} value
 * @returns {string | null}
 */
export function storedHandle(value) {
  return typeof value === "string" && value.startsWith("@") && HANDLE_RE.test(value.slice(1)) ? value : null;
}

/**
 * How long ago `then` was, in the largest whole unit: `now` under a minute, else minutes under an
 * hour, hours under a day, days.
 * @param {number} now seconds since the epoch
 * @param {number} then seconds since the epoch
 * @returns {{unit: "now" | "minutes" | "hours" | "days", count: number}}
 */
export function ageOf(now, then) {
  const seconds = Math.max(0, now - then);
  if (seconds < 60) return { unit: "now", count: 0 };
  if (seconds < 3600) return { unit: "minutes", count: Math.floor(seconds / 60) };
  if (seconds < 86_400) return { unit: "hours", count: Math.floor(seconds / 3600) };
  return { unit: "days", count: Math.floor(seconds / 86_400) };
}

/**
 * @param {unknown} value
 * @returns {number | null} a finite number, else null
 */
function finite(value) {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * @param {unknown} value
 * @returns {number | null} a whole count from 0, else null
 */
function count(value) {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

/**
 * A drama as the library keeps it — its id, title, episodes and length, nothing else (no cover
 * URL) —, or null without a valid series id.
 * @param {unknown} raw
 * @returns {StoredItem | null}
 */
function storedItemOf(raw) {
  if (!isDict(raw)) return null;
  const seriesId = raw["seriesId"];
  if (typeof seriesId !== "string" || !ID_RE.test(seriesId)) return null;
  const title = raw["title"];
  const durationS = finite(raw["durationS"]);
  return {
    seriesId,
    title: typeof title === "string" && cleanTitle(title) ? cleanTitle(title) : null,
    episodes: count(raw["episodes"]),
    durationS: durationS !== null && durationS >= 0 ? durationS : null,
  };
}

/**
 * What the library keeps of a listing (`favoritesLibrary`): the dramas each once, in the list's
 * order, stripped to their id, title, episodes and length — no cover URL, nothing signed —, and
 * the rest as given.
 * @param {{listedAt: number, total: number | null, countedAt?: number | null, fullReadAt?: number | null, complete: boolean, short: boolean, ended: StoredLibrary["ended"], profile: string | null, items: readonly FavoriteItem[] | readonly StoredItem[]}} library
 * @returns {StoredLibrary}
 */
export function libraryRecord(library) {
  /** @type {StoredItem[]} */
  const items = [];
  for (const item of distinctItems(library.items)) {
    const stored = storedItemOf(item);
    if (stored !== null) items.push(stored);
  }
  return {
    v: LIBRARY_VERSION,
    listedAt: library.listedAt,
    total: library.total,
    countedAt: library.countedAt ?? null,
    fullReadAt: library.fullReadAt ?? null,
    complete: library.complete,
    short: library.short,
    ended: library.ended,
    profile: library.profile,
    items,
  };
}

/**
 * The library as `chrome.storage.local` holds it, checked (a cache: anything malformed is no
 * library, a drama without a valid series id is left out), or null. A library DramaFetch 2.x kept
 * may name, in `removed`, the dramas it had removed from the user's Favorites since the list was
 * read (each `{seriesId, at}`, as 2.x wrote them): those are no favorites any more — the next
 * listing would not hold them either —, so they leave the library here. A count 2.x marked
 * `unconfirmed` was its own estimate — the last count read minus its removals, never read from
 * TikTok —, so it is read as unknown (`total` null) until the next read of the list. Neither is
 * read any further, and {@link libraryRecord} never writes them again (DramaFetch 3.0.0, the
 * owner's decision of 2026-11-25: DramaFetch removes nothing from the Favorites).
 * @param {unknown} raw
 * @returns {StoredLibrary | null}
 */
export function libraryOf(raw) {
  if (!isDict(raw) || raw["v"] !== LIBRARY_VERSION || !Array.isArray(raw["items"])) return null;
  const listedAt = finite(raw["listedAt"]);
  if (listedAt === null) return null;
  /** @type {Set<string>} the dramas DramaFetch 2.x had removed from the Favorites */
  const removed = new Set();
  for (const entry of Array.isArray(raw["removed"]) ? /** @type {unknown[]} */ (raw["removed"]) : []) {
    if (isDict(entry) && typeof entry["seriesId"] === "string" && finite(entry["at"]) !== null) removed.add(entry["seriesId"]);
  }
  /** @type {StoredItem[]} */
  const items = [];
  for (const entry of /** @type {unknown[]} */ (raw["items"])) {
    const item = storedItemOf(entry);
    if (item !== null && !removed.has(item.seriesId)) items.push(item);
  }
  const profile = raw["profile"];
  const ended = raw["ended"];
  return {
    v: LIBRARY_VERSION,
    listedAt,
    total: raw["unconfirmed"] === true ? null : count(raw["total"]),
    countedAt: finite(raw["countedAt"]),
    fullReadAt: finite(raw["fullReadAt"]),
    complete: raw["complete"] === true,
    short: raw["short"] === true,
    ended: typeof ended === "string" && /** @type {readonly string[]} */ (ENDED).includes(ended) ? /** @type {StoredLibrary["ended"]} */ (ended) : null,
    profile: storedHandle(profile),
    items: distinctItems(items),
  };
}
