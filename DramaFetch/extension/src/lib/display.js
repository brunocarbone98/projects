// @ts-check
/**
 * What the DramaFetch tab SHOWS of the engine's texts. The engine writes its statuses, messages,
 * report lines, pause announcements and errors in English, byte for byte the Python tool's (they
 * are stored in the per-series state and the report, and the parity tests compare them); this
 * module only changes how they read on screen, never what is stored:
 *
 * - `lang: "es"` translates every text the extension can show into Spanish — through ordered rules
 *   built from the real constants and format strings of `src/lib/*.js`, `src/lib/sites/*.js` and
 *   `src/app/{engine,downloader,discovery,sitediscovery,redirects,favorites}.js` (imported, never
 *   copied, wherever they are exported) — and translates the texts embedded in a text the same way
 *   (a stop reason, the message after `stopped: `, the reason of a cooldown, …); the texts that name
 *   whose list or page it is (5.1.0: TikTok, DramaBox or NetShort) keep that name;
 * - `lang: "en"` keeps the English;
 * - in BOTH languages, advice that names a command-line flag is replaced by what to do in the
 *   extension: {@link RECHECK_HINT}'s `--recheck looks again` (the short-served message carries the
 *   same tail, {@link RECHECK_HINT_TAIL}) points at the “Look again at series found complete…”
 *   checkbox, {@link DRM_REMEMBERED_MESSAGE}'s `--include-locked tries again` at
 *   the “Also ask for locked episodes…” checkbox (`labels.recheck`, `labels.includeLocked`: the
 *   UI's own words, from `chrome.i18n`). No text the extension shows names a cookies file: it has
 *   none, and its login advice already says to log in to TikTok in a normal Chrome tab.
 *
 * Data inside a text — series names, file names, host names, numbers, times, the payload's lock
 * hints, technical details — passes through unchanged; a text no rule knows passes through
 * unchanged, never half translated; {@link displayText} never throws. Pure: no `chrome.*`, no
 * DOM (the app page picks the language and the labels, `src/app/i18n.js`).
 *
 * The progress card's pause line (DramaFetch 2.0.0, the owner's request of 2026-11-22: the
 * countdown between downloads in minutes and seconds, not only seconds) is not an engine text:
 * {@link pauseLine} picks its UI message from the pause's kind, and {@link formatDuration} writes
 * both the pause's length and the time left. The engine's own pause texts (`pacing.pauseMessage`,
 * parity-tested with the Python tool) do not change: they stay in the job's pauses, for its report.
 */

import {
  LEFT_OUT_HIGHLIGHT,
  LEFT_OUT_LATER,
  LEFT_OUT_LOCKED,
  LEFT_OUT_REASONS,
  LEFT_OUT_SHORTER,
  NO_PLAY_ADDRESS,
  SHORT_HEADER_HINT_PREFIX,
  SKIP_NO_ID,
  SKIP_NO_NUMBER,
  PLACED_TEXT,
  SKIP_OTHER_DRAMA,
  UNCERTAIN_TEXT,
} from "./catalog.js";
import { EXTENSION_LIFT_TEXT } from "./cooldown.js";
import {
  BLOCKED_MESSAGE,
  DONE,
  DRM_MARK,
  DRM_MESSAGE,
  DRM_REMEMBERED_MESSAGE,
  DRY_RUN,
  ENDED_EARLY_TEXT,
  FAILED,
  FAILED_BLOCKED,
  FAILED_LOGIN,
  FAILED_RATE_LIMITED,
  FAILED_UNAVAILABLE,
  INCOMPLETE_PREFIX,
  LIST_RATE_LIMIT_MESSAGE,
  MANIFEST_SKIP_PREFIX,
  MEDIA_RATE_LIMIT_MESSAGE,
  NOT_LISTED_PREFIX,
  NOT_STARTED_PREFIX,
  PAYLOAD_DRM_MESSAGE,
  SHORT_SERVED_PREFIX,
  RECHECK_HINT,
  RECHECK_HINT_TAIL,
  SKIPPED_EXISTS,
  SKIPPED_LOCKED,
  STATUSES,
  STOPPED_PREFIX,
  TIKTOK_NAME,
  UNAVAILABLE_MESSAGE,
} from "./messages.js";
import { NAME_PLACEHOLDERS } from "./naming.js";
import { NOT_ASKED_TEXT, isNotListed } from "./report.js";
import {
  GATE_EXPIRED,
  GATE_EXPIRES_SOON,
  GATE_FOREIGN_HOST,
  GATE_LOCKED,
  GATE_NOT_HTTPS,
  GATE_NOT_OWN_RECORD,
  GATE_NO_EXPIRY,
  GATE_NO_URL,
  NEVER_ASKED_TEXT,
  NO_USABLE_URL_TEXT,
  WATCH_IN_APP_TEXT,
} from "./sites/base.js";
import * as dramabox from "./sites/dramabox.js";
import * as netshort from "./sites/netshort.js";
import { SITES } from "./sites/index.js";
import { JOB_REST, LONG_REST, MAX_PAUSE_S, PACE, PACES, REST, SERIES_REST } from "./pacing.js";
import {
  CHALLENGE_MESSAGE,
  EMPTY_LIST_MESSAGE,
  FIRST_PAGE_WARNING,
  LOGIN_REDIRECT_MESSAGE,
  NOTHING_NEW_WARNING,
  NO_CURSOR_WARNING,
  NO_LIST_WARNING,
} from "../app/discovery.js";
import { STORAGE_REFUSED_PREFIX, StopRequested } from "../app/engine.js";
import { FAVORITES_CHALLENGE_MESSAGE, FAVORITES_RATE_LIMIT_MESSAGE } from "../app/favorites.js";

/**
 * @typedef {"en" | "es"} Lang
 *
 * @typedef {object} DisplayLabels What the UI calls the controls a text points to (`chrome.i18n`).
 * @property {string} [recheck] the “Look again at series found complete…” checkbox (`recheckLabel`)
 * @property {string} [includeLocked] the “Also ask for locked episodes…” checkbox (`includeLockedLabel`)
 * @property {Readonly<Record<string, string>>} [fields] the settings' labels by the Python names a
 *   pacing refusal uses (`delay_min_s`, `rest_every`, …); a name without one is shown as it is
 *
 * @typedef {object} DisplayOptions
 * @property {string} [lang] `es` translates; anything else keeps the English
 * @property {DisplayLabels} [labels]
 */

/** The languages the engine's texts are shown in. */
export const DISPLAY_LANGUAGES = Object.freeze(/** @type {const} */ (["en", "es"]));

/**
 * The labels used when the page passes none: `recheckLabel` and `includeLockedLabel` of
 * `_locales/<lang>/messages.json` (a unit test keeps them equal).
 * @type {Readonly<Record<Lang, Required<Pick<DisplayLabels, "recheck" | "includeLocked">>>>}
 */
export const DEFAULT_LABELS = Object.freeze({
  en: Object.freeze({
    recheck: "Look again at series found complete in the last 24 hours",
    includeLocked: "Also ask for locked episodes (TikTok decides; usually they fail)",
  }),
  es: Object.freeze({
    recheck: "Volver a revisar las series completas de las últimas 24 horas",
    includeLocked: "Pedir también los episodios bloqueados (TikTok decide; normalmente fallan)",
  }),
});

/** The status of a row the run gave up on before reaching it (`stopped: …`): its own label. */
export const STOPPED_LABEL_KEY = "stopped";
/**
 * The status of the row of an episode TikTok's list lacked (`failed-unavailable` with a message that
 * starts with `messages.NOT_LISTED_PREFIX`, 3.0.1 — or a site's `not in DramaBox's list`, 5.1.0:
 * `report.isNotListed`): its own label.
 */
export const NOT_LISTED_LABEL_KEY = "not-listed";
/**
 * The row of a FREE episode DramaFetch did not ask for because its own rules guessed it was locked
 * (`skipped-locked` whose episode `guessedLock`, `report.isGuessedLocked`; 3.0.1): its own label —
 * not downloaded, never “locked”.
 */
export const GUESSED_LOCK_LABEL_KEY = "guessed-lock";

/**
 * A short human label per status code, per language (the code itself stays in a title attribute).
 * @type {Readonly<Record<Lang, Readonly<Record<string, string>>>>}
 */
export const STATUS_LABELS = Object.freeze({
  en: Object.freeze({
    [DONE]: "downloaded",
    [SKIPPED_EXISTS]: "already on disk",
    [SKIPPED_LOCKED]: "locked, skipped",
    [DRY_RUN]: "dry run",
    [FAILED_LOGIN]: "login required",
    [FAILED_UNAVAILABLE]: "unavailable",
    [FAILED_RATE_LIMITED]: "rate limited",
    [FAILED_BLOCKED]: "blocked by TikTok",
    [FAILED]: "failed",
    [STOPPED_LABEL_KEY]: "stopped",
    [NOT_LISTED_LABEL_KEY]: "missing from the list",
    [GUESSED_LOCK_LABEL_KEY]: "not downloaded (free)",
  }),
  es: Object.freeze({
    [DONE]: "descargado",
    [SKIPPED_EXISTS]: "ya en disco",
    [SKIPPED_LOCKED]: "bloqueado, omitido",
    [DRY_RUN]: "simulación",
    [FAILED_LOGIN]: "falta iniciar sesión",
    [FAILED_UNAVAILABLE]: "no disponible",
    [FAILED_RATE_LIMITED]: "limitado por TikTok",
    [FAILED_BLOCKED]: "bloqueado por TikTok",
    [FAILED]: "falló",
    [STOPPED_LABEL_KEY]: "detenido",
    [NOT_LISTED_LABEL_KEY]: "falta en la lista",
    [GUESSED_LOCK_LABEL_KEY]: "no descargado (gratis)",
  }),
});

/** Embedded texts are translated this deep at most (a stop reason inside a stop reason…). */
const MAX_DEPTH = 12;
/** Where a name with parentheses meets its reason, this many splits are tried at most. */
const MAX_SPLITS = 16;

/**
 * `es` for a UI language that is Spanish (`es`, `es-419`, `es_PA`, …), else `en`.
 * @param {unknown} uiLanguage what `chrome.i18n.getUILanguage()` says
 * @returns {Lang}
 */
export function displayLanguageOf(uiLanguage) {
  return typeof uiLanguage === "string" && /^es(?:[-_]|$)/i.test(uiLanguage) ? "es" : "en";
}

/**
 * The short label of a status code (`done`, `skipped-locked`, …) in `lang`; a row whose message
 * says the run stopped before it (`stopped: …`) is labelled “stopped”, one whose message says
 * TikTok's list lacked the episode (`not in TikTok's list…`, 3.0.1) “missing from the list”, and a
 * `skipped-locked` row of a free episode DramaFetch only guessed was locked (`guessed`, 3.0.1:
 * `report.isGuessedLocked`) “not downloaded (free)”; a refusal by a site (5.1.0: `source`, the
 * site's name as texts write it) names that site — “blocked by DramaBox” —, never TikTok. An
 * unknown status is shown as it is. Never throws.
 * @param {unknown} status
 * @param {{lang?: string, message?: unknown, guessed?: boolean, source?: string}} [options]
 * @returns {string}
 */
export function statusLabel(status, options = {}) {
  try {
    const labels = STATUS_LABELS[options.lang === "es" ? "es" : "en"];
    if (options.guessed === true && status === SKIPPED_LOCKED) return /** @type {string} */ (labels[GUESSED_LOCK_LABEL_KEY]);
    if (typeof options.message === "string" && options.message.startsWith(STOPPED_PREFIX) && status !== DONE) {
      return /** @type {string} */ (labels[STOPPED_LABEL_KEY]);
    }
    // 3.0.1: the row of an episode its list lacked — TikTok's, or (5.1.0) a site's
    if (typeof options.message === "string" && typeof status === "string" && isNotListed({ status, message: options.message })) {
      return /** @type {string} */ (labels[NOT_LISTED_LABEL_KEY]);
    }
    if (typeof status !== "string") return String(status ?? "");
    if (!Object.hasOwn(labels, status)) return status;
    const label = /** @type {string} */ (labels[status]);
    // 5.1.0: a refusal by a site names that site (`blocked by DramaBox`), never TikTok
    const source = options.source;
    return typeof source === "string" && SITE_NAMES.includes(source) ? label.replace(TIKTOK_NAME, source) : label;
  } catch {
    return typeof status === "string" ? status : "";
  }
}

/**
 * A length of time as the DramaFetch tab counts a pause down (DramaFetch 2.0.0, the owner's request
 * of 2026-11-22: minutes and seconds, not only seconds): from 60 s up, minutes and seconds, the
 * seconds on two digits — `1 min 00 s`, `1 min 07 s`, `22 min 40 s`, `83 min 20 s` (no hours: the
 * minutes go on) —; below a minute, seconds — `0 s`, `45 s`. A fraction of a second counts as a
 * whole one (`Math.ceil`, as the countdown has always rounded: it never reads `0 s` while time is
 * left); below 0, or not a finite number, it is `0 s`. The same units in Spanish.
 * @param {number} seconds
 * @returns {string}
 */
export function formatDuration(seconds) {
  const whole = Number.isFinite(seconds) ? Math.max(0, Math.ceil(seconds)) : 0;
  if (whole < 60) return `${whole} s`;
  return `${Math.floor(whole / 60)} min ${String(whole % 60).padStart(2, "0")} s`;
}

/**
 * @typedef {object} PauseLine The progress card's pause line (DramaFetch 2.0.0): a message key of
 *   `_locales/<lang>/messages.json` and its substitutions, in the order of its placeholders.
 * @property {string} key
 * @property {string[]} substitutions
 */

/**
 * The count a rest's engine text carries (`pacing.pauseMessage`: `resting 95 s after 10
 * downloads`, `long break 22 min after 100 episodes`), by the pause's kind.
 * @type {Readonly<Record<string, RegExp>>}
 */
const PAUSE_COUNTS = Object.freeze({
  [REST]: / after (\d+) downloads$/,
  [LONG_REST]: / after (\d+) episodes$/,
});

/**
 * The progress card's pause line for a pause the engine announced — `onPause(kind, seconds,
 * text)` — with `left` seconds of it still to wait (DramaFetch 2.0.0): what the pause is, from its
 * kind, with its length and the time left, both as {@link formatDuration} writes them:
 * - `pace` (between two episodes): `Pausing 7 s before the next episode — 4 s left` (`pausePace`);
 * - `rest` (every N downloads): `Resting 1 min 35 s after 10 downloads — 1 min 07 s left`
 *   (`pauseRest`; `pauseRestOne` after one);
 * - `long-rest` (every 100 episodes): `Long break of 22 min 40 s after 100 episodes — 21 min 03 s
 *   left` (`pauseLongRest`; `pauseLongRestOne` after one);
 * - `series-rest` (between two dramas of a batch): `Resting 1 min 12 s before the next drama — 58
 *   s left` (`pauseSeriesRest`);
 * - `job-rest` (the rest between jobs, before a job's first request — a download, a listing):
 *   `Resting 1 min 12 s before contacting TikTok again — 58 s left`
 *   (`pauseJobRest`).
 * A rest's count is the one the engine's own text carries (`pacing.pauseMessage`, never changed
 * here: the job keeps that text for its report). Null for a kind the line does not know, or a rest
 * whose text carries no count: the page then shows the engine's text with the time left
 * (`pauseInForce`).
 * @param {string} kind `pacing`'s PACE, REST, LONG_REST, SERIES_REST or JOB_REST
 * @param {number} seconds the pause's length
 * @param {string} text the engine's text of it
 * @param {number} left the seconds still to wait
 * @returns {PauseLine | null}
 */
export function pauseLine(kind, seconds, text, left) {
  const length = formatDuration(seconds);
  const remaining = formatDuration(left);
  if (kind === PACE) return { key: "pausePace", substitutions: [length, remaining] };
  if (kind === SERIES_REST) return { key: "pauseSeriesRest", substitutions: [length, remaining] };
  if (kind === JOB_REST) return { key: "pauseJobRest", substitutions: [length, remaining] };
  if (kind !== REST && kind !== LONG_REST) return null;
  const counted = PAUSE_COUNTS[kind]?.exec(text);
  if (counted === null || counted === undefined) return null;
  const count = String(Number(counted[1]));
  if (count === "1") return { key: kind === REST ? "pauseRestOne" : "pauseLongRestOne", substitutions: [length, remaining] };
  return { key: kind === REST ? "pauseRest" : "pauseLongRest", substitutions: [length, count, remaining] };
}

/**
 * The text as the DramaFetch tab shows it (see the module comment). Never throws: anything it
 * cannot read comes back unchanged.
 * @param {unknown} text
 * @param {DisplayOptions} [options]
 * @returns {string}
 */
export function displayText(text, options = {}) {
  if (typeof text !== "string") return text === null || text === undefined ? "" : safeString(text);
  try {
    const lang = options.lang === "es" ? "es" : "en";
    const labels = options.labels ?? {};
    /** @type {Context} */
    const context = {
      recheck: nonEmpty(labels.recheck) ?? DEFAULT_LABELS[lang].recheck,
      includeLocked: nonEmpty(labels.includeLocked) ?? DEFAULT_LABELS[lang].includeLocked,
      fields: labels.fields ?? {},
    };
    return lang === "es" ? spanish(text, context, 0) : english(text, context);
  } catch {
    return text;
  }
}

/**
 * @param {unknown} value
 * @returns {string}
 */
function safeString(value) {
  try {
    return String(value);
  } catch {
    return "";
  }
}

/**
 * @param {unknown} value
 * @returns {string | undefined}
 */
function nonEmpty(value) {
  return typeof value === "string" && value.trim() ? value : undefined;
}

/**
 * @typedef {object} Context
 * @property {string} recheck
 * @property {string} includeLocked
 * @property {Readonly<Record<string, string>>} fields
 */

// ------------------------------------------------------------------ the parts of constants

/** `RECHECK_HINT` up to its question mark: `unlocked more in the TikTok app since?`. */
const RECHECK_QUESTION = RECHECK_HINT.slice(0, RECHECK_HINT.indexOf("?") + 1);
/** `RECHECK_HINT` between the question and its flag advice: ` `. */
const RECHECK_JOINER = RECHECK_HINT.slice(RECHECK_QUESTION.length, RECHECK_HINT.length - RECHECK_HINT_TAIL.length);
/**
 * The short-served message (`messages.shortServedMessage`) as a pattern: its size and two
 * durations captured, an optional ` (kept as <name>)` tail (the Python engines') too; a unit test
 * keeps it matching the real message.
 */
const SHORT_SERVED_RE = new RegExp(
  `^${esc(SHORT_SERVED_PREFIX)}the whole file came \\((\\d+) bytes, as listed\\) but it plays (\\S+) s of (\\S+) s — ` +
    `if the TikTok app plays it whole, watch it there, then ${esc(RECHECK_HINT_TAIL)}; if the app breaks at the ` +
    `same point, the episode is defective on TikTok's side and no retry changes it(?: \\(kept as (.*)\\))?$`,
  "s",
);
/** `DRM_REMEMBERED_MESSAGE` without its flag advice: `protected by DRM (found by …): … decrypt it`. */
const DRM_REMEMBERED_VERDICT = DRM_REMEMBERED_MESSAGE.slice(0, DRM_REMEMBERED_MESSAGE.lastIndexOf("; "));
/** What every DRM message says after its parenthesis: `: DramaFetch does not decrypt it`. */
const DRM_TAIL = DRM_MESSAGE.slice(DRM_MESSAGE.indexOf("): ") + 1);
/**
 * The parenthesis of a DRM message: `encrypted tracks` (`DRM_MESSAGE`), `found by an earlier run`
 * (`DRM_REMEMBERED_MESSAGE`), `flagged in the episode list` (`PAYLOAD_DRM_MESSAGE`).
 * @param {string} message
 * @returns {string}
 */
function drmInner(message) {
  return message.slice(DRM_MARK.length + 2, message.indexOf("): "));
}
const DRM_ENCRYPTED_TRACKS = drmInner(DRM_MESSAGE);
const DRM_FLAGGED = drmInner(PAYLOAD_DRM_MESSAGE);
/** The placeholders a name format may use, as `nameFormatProblem` lists them. */
const ALLOWED_PLACEHOLDERS = NAME_PLACEHOLDERS.map((name) => `{${name}}`).join(", ");

/**
 * @param {string} text
 * @returns {string} `text` as a literal in a regular expression
 */
function esc(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

// ------------------------------------------------------------------------------- English

/**
 * The English texts with the flag advice replaced by the extension's own controls: the whole
 * {@link RECHECK_HINT} first, then its bare tail (the short-served message carries it).
 * @param {string} text
 * @param {Context} context
 * @returns {string}
 */
function english(text, context) {
  if (!text.includes(DRM_REMEMBERED_MESSAGE) && !text.includes(RECHECK_HINT_TAIL)) return text;
  return text
    .split(DRM_REMEMBERED_MESSAGE)
    .join(`${DRM_REMEMBERED_VERDICT}; tick “${context.includeLocked}” to try again`)
    .split(RECHECK_HINT)
    .join(`${RECHECK_QUESTION}${RECHECK_JOINER}Tick “${context.recheck}” to look again`)
    .split(RECHECK_HINT_TAIL)
    .join(`tick “${context.recheck}” to look again`);
}

/**
 * The Spanish of `--recheck looks again` ({@link RECHECK_HINT_TAIL}): the checkbox to tick, in
 * lower case (a sentence's middle); {@link RECHECK_HINT} capitalises it after its question.
 * @param {Context} context
 * @returns {string}
 */
function recheckAdviceEs(context) {
  return `para revisarla de nuevo, marca “${context.recheck}”`;
}

// ------------------------------------------------------------------------------- Spanish

/**
 * @param {string} count digits
 * @param {string} one
 * @param {string} many
 * @returns {string}
 */
function plural(count, one, many) {
  return count === "1" ? one : many;
}

/**
 * `TikTok announces N episodes, M listed` (the list's warning, an incomplete line's group), each
 * count with its own number: `TikTok anuncia 1 episodio, 2 listados` (5.1.0: or the site whose
 * list it is, `DramaBox anuncia …`).
 * @param {string} total digits
 * @param {string} listed digits
 * @param {string} [source] whose list it is
 * @returns {string}
 */
function announcedEs(total, listed, source = TIKTOK_NAME) {
  return `${source} anuncia ${total} ${plural(total, "episodio", "episodios")}, ${listed} ${plural(listed, "listado", "listados")}`;
}

/**
 * `(N min left)` in Spanish: `falta 1 min`, `faltan 5 min`.
 * @param {string} minutes digits
 * @returns {string}
 */
function minutesLeftEs(minutes) {
  return `${plural(minutes, "falta", "faltan")} ${minutes} min`;
}

/**
 * One lock hint: the two structural hints of the extension's own — {@link NO_PLAY_ADDRESS} and the
 * short header (`plays 69 s of 106 s` → `reproduce 69 s de 106 s`, the numbers passed through) —
 * translated; a payload's `key=value` hint is data, kept as it is.
 * @param {string} hint
 * @returns {string}
 */
function hintEs(hint) {
  if (hint === NO_PLAY_ADDRESS) return "sin dirección de reproducción";
  const window = SHORT_HEADER_RE.exec(hint);
  if (window !== null) return `reproduce ${window[1]} s de ${window[2]} s`;
  // 5.1.0: a site's own words — a lock flag the page left out, a play address on another host
  const missing = SITE_UNKNOWN_HINTS.get(hint);
  if (missing !== undefined) return `${missing} desconocido`;
  if (hint === dramabox.FOREIGN_HINT) return `dirección de reproducción fuera de ${dramabox.MEDIA_HOSTS[0]}`;
  return hint;
}
/**
 * The sites' hints of a lock flag their page left out (`unlock unknown`, `isLock unknown`: a guessed
 * lock, 5.1.0), each with the flag's name — data — it names.
 * @type {ReadonlyMap<string, string>}
 */
const SITE_UNKNOWN_HINTS = new Map(
  [dramabox.UNKNOWN_HINT, netshort.UNKNOWN_HINT].map((hint) => [hint, hint.replace(/ unknown$/, "")]),
);
/** The short-header hint (`catalog.SHORT_HEADER_HINT_PREFIX`): `plays <a> s of <e> s`. */
const SHORT_HEADER_RE = new RegExp(`^${esc(SHORT_HEADER_HINT_PREFIX)}(\\S+) s of (\\S+) s$`);

/**
 * Lock hints (`isLocked=True; no play address`), each through {@link hintEs}.
 * @param {string} hints
 * @returns {string}
 */
function hintsEs(hints) {
  return hints.split("; ").map(hintEs).join("; ");
}

/** Why TikTok's list held an item that is no episode (`catalog.SKIP_*`), in Spanish. */
const SKIP_REASONS_ES = new Map([
  [SKIP_OTHER_DRAMA, "id de otro drama"],
  [SKIP_NO_ID, "sin id"],
  [SKIP_NO_NUMBER, "sin número de episodio"],
]);

/**
 * How the Spanish of an uncertain list starts (3.0.1, `catalog.UNCERTAIN_TEXT`; 5.1.0:
 * `catalog.uncertainLead`, whose list it is).
 * @param {string} source
 * @returns {string}
 */
function uncertainEs(source) {
  return `puede que la lista de ${source} esté incompleta`;
}

// -- DramaBox and NetShort (5.1.0) ----------------------------------------------------------------

/** The names of the sites DramaFetch reads besides TikTok (`DramaBox`, `NetShort`), as texts write them. */
const SITE_NAMES = Object.values(SITES).map((site) => site.name);
/** A site's name, captured. */
const SITE = `(${SITE_NAMES.map(esc).join("|")})`;
/** Whose list a text names — TikTok's or a site's —, captured. */
const SOURCE = `(${[TIKTOK_NAME, ...SITE_NAMES].map(esc).join("|")})`;
/** `catalog.uncertainLead`'s words ({@link UNCERTAIN_TEXT} for TikTok's list), whose list it is captured. */
const UNCERTAIN_LEAD = esc(UNCERTAIN_TEXT).replace(esc(TIKTOK_NAME), SOURCE);
/** `catalog.announcesText` (the list's warning, an incomplete line's group): whose list, the counts. */
const ANNOUNCES_RE = new RegExp(`^${SOURCE} announces (\\d+) episodes, (\\d+) listed$`);

/** Why THE gate let no address of a site's episode through (`sites/base.js`'s `GATE_*`), in Spanish. */
const GATE_ES = new Map([
  [GATE_LOCKED, "el episodio está bloqueado"],
  [GATE_NO_URL, "sin dirección de reproducción"],
  [GATE_NOT_HTTPS, "no es una dirección https"],
  [GATE_FOREIGN_HOST, "no está en el servidor de video del sitio"],
  [GATE_NOT_OWN_RECORD, "no viene del registro del propio episodio"],
  [GATE_NO_EXPIRY, "la dirección no dice cuándo caduca"],
  [GATE_EXPIRED, "caducada"],
  [GATE_EXPIRES_SOON, "caduca en menos de 30 minutos"],
]);

/** The link a site's link problem expects (`Site.linkExample`), in Spanish. */
const LINK_EXAMPLES_ES = new Map([
  [
    dramabox.LINK_EXAMPLE,
    "https://www.dramabox.com/drama/<id del libro>/<nombre> (o el enlace de un episodio, …/video/<id del libro>_<nombre>/…)",
  ],
  [netshort.LINK_EXAMPLE, "https://netshort.com/full-episodes/<nombre>-<id> (o el enlace de un episodio, …/episode/<nombre>-<id>)"],
]);

/** `{site}` of `WATCH_IN_APP_TEXT` and `NEVER_ASKED_TEXT`, escaped. */
const SITE_PLACEHOLDER = esc("{site}");
/**
 * A locked site episode's row (`base.lockedMessage`): `looks locked: unlock=false — watch it in the
 * DramaBox app`, `…; DramaFetch never asks DramaBox for a locked episode` with “Also ask for locked
 * episodes…”; its hints, the site of its advice and the site of its tail captured.
 */
const SITE_LOCKED_RE = new RegExp(
  `^looks locked(?:: (.*?))?(?: — ${esc(WATCH_IN_APP_TEXT).replace(SITE_PLACEHOLDER, SITE)})?` +
    `(?:; ${esc(NEVER_ASKED_TEXT).replace(SITE_PLACEHOLDER, SITE)})?$`,
  "s",
);

/**
 * A locked site episode's row in Spanish — `parece bloqueado: unlock=false — míralo en la app de
 * DramaBox` —, or null for a row without the site's words (TikTok's, read by the rule after).
 * @param {RegExpExecArray} match {@link SITE_LOCKED_RE}'s
 * @returns {string | null}
 */
function siteLockedEs(match) {
  const [, hints, app, never] = match;
  if (app === undefined && never === undefined) return null;
  let out = hints === undefined ? "parece bloqueado" : `parece bloqueado: ${hintsEs(hints)}`;
  if (app !== undefined) out += ` — míralo en la app de ${app}`;
  if (never !== undefined) out += `; DramaFetch nunca le pide a ${never} un episodio bloqueado`;
  return out;
}

/**
 * The start of a site's refusal (`base.rateLimitedText`, `refusedText`, `blockPageText`,
 * `mediaRateLimitedText`): the site's name captured (the first group, or the second).
 */
const SITE_REFUSAL_RE = new RegExp(
  `^(?:${SITE} (?:is rate-limiting this address|refused the page|answered with a block page)|rate limited \\(HTTP 429\\) by ${SITE}'s video server)`,
);

/** The advice of a site's refusal (`base.rateLimitedText`, …): its English, its Spanish. */
const WAIT_TEXT = "wait 30-60 minutes before trying again";
const WAIT_ES = "espera de 30 a 60 minutos antes de volver a intentarlo";

/**
 * `1 other item (a trailer or a highlight)` / `2 other items (trailers or highlights)`
 * (`catalog.otherItemsText`) in Spanish.
 * @param {string} count digits
 * @returns {string}
 */
function otherItemsEs(count) {
  return count === "1"
    ? "1 elemento más (un tráiler o un fragmento destacado)"
    : `${count} elementos más (tráileres o fragmentos destacados)`;
}

/** `catalog.otherItemsText`'s words, its count captured. */
const OTHER_ITEMS = String.raw`(\d+) other (?:item \(a trailer or a highlight\)|items \(trailers or highlights\))`;
/** Why the merge left an item out for another one with its number (`catalog.LEFT_OUT_*`), in Spanish. */
const LEFT_OUT_ES = new Map([
  [LEFT_OUT_HIGHLIGHT, "un fragmento destacado"],
  [LEFT_OUT_LOCKED, "bloqueado"],
  [LEFT_OUT_SHORTER, "más corto"],
  [LEFT_OUT_LATER, "listado después"],
]);

/**
 * A settings name of a pacing refusal (`delay_min_s`) as the settings call it, quoted.
 * @param {string} name
 * @param {Context} context
 * @returns {string}
 */
function fieldEs(name, context) {
  const label = Object.hasOwn(context.fields, name) ? context.fields[name] : undefined;
  return typeof label === "string" && label ? `“${label}”` : name;
}

/** `just now`, `5 min ago`, `2 h ago` (`report.ago`). @param {string} ago @returns {string | null} */
function agoEs(ago) {
  if (ago === "just now") return "hace un momento";
  const match = /^(\d+) (min|h) ago$/.exec(ago);
  return match ? `hace ${match[1]} ${match[2]}` : null;
}

/**
 * The exact texts, English → Spanish.
 * @type {ReadonlyMap<string, string | ((context: Context) => string)>}
 */
const EXACT = new Map(
  /** @type {[string, string | ((context: Context) => string)][]} */ ([
    [DRM_MESSAGE, "protegido con DRM (pistas cifradas): DramaFetch no lo descifra"],
    [
      DRM_REMEMBERED_MESSAGE,
      (context) =>
        "protegido con DRM (lo detectó una ejecución anterior): DramaFetch no lo descifra; para " +
        `intentarlo de nuevo, marca “${context.includeLocked}”`,
    ],
    [PAYLOAD_DRM_MESSAGE, "protegido con DRM (así lo marca la lista de episodios): DramaFetch no lo descifra"],
    [
      RECHECK_HINT,
      (context) => {
        const advice = recheckAdviceEs(context);
        return `¿desbloqueaste más en la app de TikTok desde entonces? ${advice.charAt(0).toUpperCase()}${advice.slice(1)}`;
      },
    ],
    [
      BLOCKED_MESSAGE,
      "bloqueado (HTTP 403): TikTok rechazó la solicitud; espera de 30 a 60 minutos antes de volver a intentarlo",
    ],
    [UNAVAILABLE_MESSAGE, "no hay ningún video reproducible: bloqueado, restringido en tu región o sin sesión iniciada"],
    [
      MEDIA_RATE_LIMIT_MESSAGE,
      "el servidor de video está limitando las solicitudes (HTTP 429): espera de 30 a 60 minutos antes de volver a intentarlo",
    ],
    [
      LIST_RATE_LIMIT_MESSAGE,
      "TikTok está limitando las solicitudes de esta dirección (HTTP 429 en la lista de episodios): espera de 30 a " +
        "60 minutos antes de volver a intentarlo",
    ],
    [
      FAVORITES_RATE_LIMIT_MESSAGE,
      "TikTok está limitando las solicitudes de esta dirección (HTTP 429 en tu lista de favoritos): espera de 30 a " +
        "60 minutos antes de volver a intentarlo",
    ],
    [
      LOGIN_REDIRECT_MESSAGE,
      "TikTok redirigió a su página de inicio de sesión: inicia sesión en TikTok en una pestaña normal de este " +
        "Chrome y vuelve a intentarlo",
    ],
    [
      CHALLENGE_MESSAGE,
      "TikTok pide una verificación (captcha) en lugar de la serie: cuando termine la espera obligatoria, abre la " +
        "serie en una pestaña normal de este Chrome, resuélvela ahí y vuelve a intentarlo",
    ],
    [
      FAVORITES_CHALLENGE_MESSAGE,
      "TikTok pide una verificación (captcha) en lugar de tu lista de favoritos: cuando termine la espera " +
        "obligatoria, resuélvela en tu pestaña de TikTok que muestra la lista y vuelve a intentarlo",
    ],
    [
      EMPTY_LIST_MESSAGE,
      "TikTok devolvió una lista de episodios vacía; hace falta una sesión iniciada: inicia sesión en TikTok en " +
        "una pestaña normal de este Chrome",
    ],
    [NO_CURSOR_WARNING, "TikTok indicó que hay más episodios, pero sin un cursor utilizable; en su lugar se desplazó la página"],
    [NO_LIST_WARNING, "la consulta de la página siguiente no devolvió ninguna lista de episodios; en su lugar se desplazó la página"],
    [
      NOTHING_NEW_WARNING,
      "la consulta de la página siguiente no trajo episodios nuevos aunque TikTok indicó que había más; en su " +
        "lugar se desplazó la página",
    ],
    [
      FIRST_PAGE_WARNING,
      "no se pudo volver a pedir la primera página de la lista de episodios desde la página; en su lugar se " +
        "desplazó la página",
    ],
    [EXTENSION_LIFT_TEXT, "la extensión no tiene forma de levantarla antes de tiempo"],
    [DRM_MARK, "protegido con DRM"],
    [SHORT_SERVED_PREFIX, "TikTok sirve este episodio recortado: "],
    [RECHECK_HINT_TAIL, recheckAdviceEs],
    [NOT_STARTED_PREFIX, "no iniciada: "],
    [new StopRequested().message, "detenido por ti"],
    [NO_PLAY_ADDRESS, "sin dirección de reproducción"],
    [ENDED_EARLY_TEXT, "la lista de TikTok terminó antes de tiempo"],
    // engine.js: the error of a series listed empty, the short reasons of a failed listing
    ["no episodes listed", "no se listó ningún episodio"],
    ["login required", "hace falta iniciar sesión"],
    ["rate limited (HTTP 429)", "demasiadas solicitudes (HTTP 429)"],
    ["the episode list could not be fetched", "no se pudo obtener la lista de episodios"],
    // app.js: why a job stopped when nothing says more
    ["stopped", "detenido"],
    // report.batchStatus
    ["complete", "completa"],
    ["incomplete", "incompleta"],
    ["skipped (complete)", "omitida (completa)"],
    ["not started", "no iniciada"],
    // catalog.catalogWarnings
    ["1 episode looks locked", "1 episodio parece bloqueado"],
    // discovery.js
    ["Chrome did not open a tab for the series", "Chrome no abrió una pestaña para la serie"],
    [
      "the TikTok tab DramaFetch opened was closed before the episode list arrived",
      "la pestaña de TikTok que abrió DramaFetch se cerró antes de que llegara la lista de episodios",
    ],
    // urls.parseInput
    ["Paste a TikTok short-drama URL (…/shortdrama/episode/<id>/<n>).", "Pega un enlace de microdrama de TikTok (…/shortdrama/episode/<id>/<n>)."],
    [
      "Short links (vm.tiktok.com, vt.tiktok.com, tiktok.com/t/…) are not resolved: open the link in your browser " +
        "and paste the full address, which contains /shortdrama/episode/.",
      "Los enlaces cortos (vm.tiktok.com, vt.tiktok.com, tiktok.com/t/…) no se resuelven: abre el enlace en tu " +
        "navegador y pega la dirección completa, que contiene /shortdrama/episode/.",
    ],
    // storage.settingsProblem
    ["unknown quality", "calidad desconocida"],
    ["unknown cover mode", "modo de portada desconocido"],
    ["unknown pace", "ritmo desconocido"],
    ["the name format must be text", "el formato de nombre debe ser texto"],
    // cooldown.js: a refusal recorded without a reason
    ["request refused", "solicitud rechazada"],
    // lib/mp4.verifyVideo and embedCover
    ["no playable duration", "sin duración reproducible"],
    ["no audio track", "sin pista de audio"],
    ["webp cannot be embedded", "una imagen WEBP no se puede incrustar"],
    ["not a JPEG or PNG image", "no es una imagen JPEG ni PNG"],
    // downloader.js
    ["no play url could be requested", "no se pudo pedir ninguna URL de reproducción"],
    ["no play url, even in a fresh episode list", "no hay ninguna URL de reproducción, ni siquiera en una lista de episodios nueva"],
    ["the transfer was cut short", "la transferencia se cortó"],
    ["the download disappeared", "la descarga desapareció"],
    ["too large, not kept", "demasiado grande, no se guardó"],
    ["webp cannot be embedded; saved as file", "una imagen WEBP no se puede incrustar; se guardó como archivo"],
    ["an untyped body", "un cuerpo sin tipo"],
    // app/sitediscovery.js (5.1.0)
    ["the page is larger than DramaFetch reads", "la página es más grande de lo que DramaFetch lee"],
    // every status code: its label
    ...STATUSES.map((status) => /** @type {[string, string]} */ ([status, /** @type {string} */ (STATUS_LABELS.es[status])])),
  ]),
);

/**
 * @typedef {(match: RegExpExecArray, inner: (text: string) => string, context: Context) => string | null} Builder
 */

/** The statuses, longest first (so `failed` never matches the start of `failed-blocked`). */
const STATUS_ALTERNATIVES = [...STATUSES].sort((a, b) => b.length - a.length).map(esc).join("|");
/** A count of a report line. */
const N = String.raw`(\d+)`;
/** The episode numbers of a report line (`report.numbersText`): `5, 6`, `1-3, 9`, `…`. */
const NUMS = String.raw`([^()]*)`;
/** A host name (no spaces). */
const HOST = String.raw`(\S+)`;

/**
 * The details of a report line (`3 downloaded`… are not details): unlocked, locked, failed and
 * not-downloaded counts, in that order, each at most once, joined by `, `; null for anything else.
 * @param {string} text
 * @returns {string | null}
 */
function detailsEs(text) {
  /** @type {[RegExp, (match: RegExpExecArray) => string][]} */
  const pieces = [
    [
      new RegExp(String.raw`^${N} paid (?:episode|episodes) your account unlocked \(${NUMS}\)`),
      (m) => `${m[1]} ${plural(String(m[1]), "episodio de pago", "episodios de pago")} que tu cuenta desbloqueó (${m[2]})`,
    ],
    [new RegExp(String.raw`^${N} locked \(${NUMS}\)`), (m) => `${m[1]} ${plural(String(m[1]), "bloqueado", "bloqueados")} (${m[2]})`],
    [new RegExp(String.raw`^${N} failed \(${NUMS}\)`), (m) => `${m[1]} ${plural(String(m[1]), "fallido", "fallidos")} (${m[2]})`],
    [new RegExp(String.raw`^${N} not downloaded`), (m) => `${m[1]} sin descargar`],
  ];
  /** @type {string[]} */
  const out = [];
  let rest = text;
  let next = 0;
  while (rest !== "") {
    let found = false;
    for (let index = next; index < pieces.length; index += 1) {
      const [pattern, build] = /** @type {[RegExp, (match: RegExpExecArray) => string]} */ (pieces[index]);
      const match = pattern.exec(rest);
      if (match === null) continue;
      out.push(build(match));
      rest = rest.slice(match[0].length);
      next = index + 1;
      found = true;
      break;
    }
    if (!found) return null;
    if (rest === "") break;
    if (!rest.startsWith(", ")) return null;
    rest = rest.slice(2);
    if (rest === "") return null;
  }
  return out.length > 0 ? out.join(", ") : null;
}

/**
 * One `; ` group of an incomplete line that is not its details: the gaps, the announced total,
 * the empty list; null for anything else.
 * @param {string} group
 * @returns {string | null}
 */
function lineGroupEs(group) {
  const notAsked = notAskedEs(group);
  if (notAsked !== null) return notAsked;
  // 5.1.0: whose list it is — TikTok's, or a site's — is kept
  let match = new RegExp(`^(episode|episodes) ([^;]+) missing from ${SOURCE}'s list$`).exec(group);
  if (match !== null) {
    return match[1] === "episode"
      ? `falta el episodio ${match[2]} en la lista de ${match[3]}`
      : `faltan los episodios ${match[2]} en la lista de ${match[3]}`;
  }
  match = ANNOUNCES_RE.exec(group);
  if (match !== null) return announcedEs(String(match[2]), String(match[3]), String(match[1]));
  // 3.0.1: an uncertain list (`report.reportLine`'s group)
  match = new RegExp(`^${UNCERTAIN_LEAD}: ${SOURCE} counts (\\d+) episodes?, (\\d+) listed and ${OTHER_ITEMS}$`).exec(group);
  if (match !== null) {
    const [, lead, source, total, listed, other] = match;
    if (lead !== source) return null;
    return (
      `${uncertainEs(String(source))}: ${source} cuenta ${total} ${plural(String(total), "episodio", "episodios")}, ` +
      `${listed} ${plural(String(listed), "listado", "listados")} y ${otherItemsEs(String(other))}`
    );
  }
  if (group === "no episodes listed") return "no se listó ningún episodio";
  return endedEarlyEs(group);
}

/** `report.reportLine`'s group of the free episodes DramaFetch did not ask for (3.0.1, `report.NOT_ASKED_TEXT`). */
const NOT_ASKED_RE = new RegExp(
  String.raw`^(\d+) free (episode|episodes) ${esc(NOT_ASKED_TEXT)} \(([^()]*)\): ${SOURCE}'s list made (it|them) look locked$`,
);

/**
 * The group of an incomplete line naming the free episodes DramaFetch did not ask for because its
 * own rules guessed they were locked (3.0.1) — `1 free episode not asked for (17): TikTok's list made
 * it look locked` → `1 episodio gratis sin pedir (17): la lista de TikTok lo hacía parecer
 * bloqueado` —, or null for anything else.
 * @param {string} group
 * @returns {string | null}
 */
function notAskedEs(group) {
  const match = NOT_ASKED_RE.exec(group);
  if (match === null) return null;
  const [, count, noun, numbers, source] = match;
  return noun === "episode"
    ? `${count} episodio gratis sin pedir (${numbers}): la lista de ${source} lo hacía parecer bloqueado`
    : `${count} episodios gratis sin pedir (${numbers}): la lista de ${source} los hacía parecer bloqueados`;
}

/**
 * `report.reportLine`'s early-end group (3.0.1, {@link ENDED_EARLY_TEXT}; 5.1.0: whose list it is,
 * captured first): its numbers captured.
 */
const ENDED_EARLY_RE = new RegExp(
  `^${esc(ENDED_EARLY_TEXT).replace(esc(TIKTOK_NAME), SOURCE)}(?:: (episode|episodes) ([^;]+) not received| after episode (\\d+))?$`,
);

/**
 * The early-end group of an incomplete line in Spanish — `TikTok's list ended early: episodes 61,
 * 62 not received`, `… ended early after episode 60`, `… ended early` —, or null for anything else.
 * @param {string} group
 * @returns {string | null}
 */
function endedEarlyEs(group) {
  const match = ENDED_EARLY_RE.exec(group);
  if (match === null) return null;
  const ended = `la lista de ${match[1]} terminó antes de tiempo`;
  if (match[2] === "episode") return `${ended}: no llegó el episodio ${match[3]}`;
  if (match[2] === "episodes") return `${ended}: no llegaron los episodios ${match[3]}`;
  if (match[4] !== undefined) return `${ended}, después del episodio ${match[4]}`;
  return ended;
}

/**
 * `report.reportLine` in Spanish, or null when the line is not one it writes.
 * @param {string} line
 * @param {(text: string) => string} inner
 * @returns {string | null}
 */
function reportLineEs(line, inner) {
  let match = new RegExp(
    String.raw`^complete, nothing to do: ${N} (episode|episodes) already on disk` +
      String.raw`(?:, ${N} locked \(${NUMS}\))?(?: \(checked (just now|\d+ min ago|\d+ h ago)\))?(?: — (.*))?$`,
    "s",
  ).exec(line);
  if (match !== null) {
    const [, count, noun, locked, numbers, ago, hint] = match;
    let out = `completa, nada que hacer: ${count} ${noun === "episode" ? "episodio" : "episodios"} ya en disco`;
    if (locked !== undefined) out += `, ${locked} ${plural(locked, "bloqueado", "bloqueados")} (${numbers})`;
    if (ago !== undefined) {
      const when = agoEs(ago);
      if (when === null) return null;
      out += ` (revisada ${when})`;
    }
    if (hint !== undefined) {
      if (hint !== RECHECK_HINT) return null;
      out += ` — ${inner(hint)}`;
    }
    return out;
  }
  match = new RegExp(
    String.raw`^complete: ${N} of ${N}(?: \((?:${N} downloaded(?:, ${N} already on disk)?|${N} already on disk)\))?(?: — (.*))?$`,
    "s",
  ).exec(line);
  if (match !== null) {
    const [, have, total, done, onDiskAfterDone, onDiskOnly, notes] = match;
    let out = `completa: ${have} de ${total}`;
    /** @type {string[]} */
    const obtained = [];
    if (done !== undefined) obtained.push(`${done} ${plural(done, "descargado", "descargados")}`);
    const onDisk = onDiskAfterDone ?? onDiskOnly;
    if (onDisk !== undefined) obtained.push(`${onDisk} ya en disco`);
    if (obtained.length > 0) out += ` (${obtained.join(", ")})`;
    if (notes !== undefined) {
      const details = detailsEs(notes);
      if (details === null) return null;
      out += ` — ${details}`;
    }
    return out;
  }
  match = new RegExp(String.raw`^incomplete: ${N} of ${N}(?: — (.*))?$`, "s").exec(line);
  if (match !== null) {
    const [, have, total, rest] = match;
    let out = `incompleta: ${have} de ${total}`;
    if (rest === undefined) return out;
    let body = rest;
    /** @type {string | null} */
    let stopped = null;
    const stopAt = body.startsWith(STOPPED_PREFIX) ? 0 : body.indexOf(`; ${STOPPED_PREFIX}`);
    if (stopAt >= 0) {
      stopped = body.slice(stopAt === 0 ? STOPPED_PREFIX.length : stopAt + 2 + STOPPED_PREFIX.length);
      body = body.slice(0, stopAt);
    }
    /** @type {string[]} */
    const groups = [];
    const parts = body === "" ? [] : body.split("; ");
    for (const [index, part] of parts.entries()) {
      const translated = (index === 0 ? detailsEs(part) : null) ?? lineGroupEs(part);
      if (translated === null) return null;
      groups.push(translated);
    }
    if (stopped !== null) groups.push(`detenido: ${inner(stopped)}`);
    if (groups.length === 0) return null;
    return `${out} — ${groups.join("; ")}`;
  }
  return null;
}

/**
 * The note a DONE message ends with (`downloader.keep`): ` + cover embedded`, ` + cover embedded
 * + file`, ` + cover file`, `; cover: <reason>` (also after ` + cover embedded`), or nothing.
 * @param {string} note
 * @param {(text: string) => string} inner
 * @returns {string | null}
 */
function coverNoteEs(note, inner) {
  if (note === "") return "";
  const embedded = " + cover embedded";
  if (note === `${embedded} + file`) return " + portada incrustada + archivo";
  if (note === " + cover file") return " + portada como archivo aparte";
  if (note === embedded) return " + portada incrustada";
  let rest = note;
  let out = "";
  if (rest.startsWith(`${embedded}; cover: `)) {
    out = " + portada incrustada";
    rest = rest.slice(embedded.length);
  }
  if (!rest.startsWith("; cover: ")) return null;
  return `${out}; portada: ${coverReasonEs(rest.slice("; cover: ".length), inner)}`;
}

/**
 * Why there is no cover (after `; cover: `): the downloader's and `fetchImage`'s reasons.
 * @param {string} reason
 * @param {(text: string) => string} inner
 * @returns {string}
 */
function coverReasonEs(reason, inner) {
  let match = /^could not embed \((.*)\); saved as file$/s.exec(reason);
  if (match !== null) return `no se pudo incrustar (${inner(String(match[1]))}); se guardó como archivo`;
  match = /^could not save the file \((.*)\)$/s.exec(reason);
  if (match !== null) return `no se pudo guardar el archivo (${inner(String(match[1]))})`;
  return inner(reason);
}

/**
 * `saved <file> (<size> MiB)<note>` (`downloader.keep`), the file name being data: the first
 * ` (<size> MiB)` after which a known note follows.
 * @param {string} text
 * @param {(text: string) => string} inner
 * @returns {string | null}
 */
function savedEs(text, inner) {
  if (!text.startsWith("saved ")) return null;
  const sizeRe = / \((\d+(?:\.\d+)?) MiB\)/g;
  for (let match = sizeRe.exec(text); match !== null; match = sizeRe.exec(text)) {
    const file = text.slice("saved ".length, match.index);
    if (file === "") continue;
    const note = coverNoteEs(text.slice(match.index + match[0].length), inner);
    if (note !== null) return `guardado ${file} (${match[1]} MiB)${note}`;
  }
  return null;
}

/**
 * `not started: batch stopped in <name or id> (<reason>)`: the split whose reason a rule knows
 * (a series name may hold parentheses too), else the first.
 * @param {string} text
 * @param {(text: string) => string} inner
 * @returns {string | null}
 */
function notStartedEs(text, inner) {
  const prefix = `${NOT_STARTED_PREFIX}batch stopped in `;
  if (!text.startsWith(prefix) || !text.endsWith(")")) return null;
  const body = text.slice(prefix.length, -1);
  /** @type {[string, string] | null} */
  let first = null;
  let tries = 0;
  for (let at = body.indexOf(" ("); at >= 0 && tries < MAX_SPLITS; at = body.indexOf(" (", at + 1), tries += 1) {
    const where = body.slice(0, at);
    const reason = body.slice(at + 2);
    if (where === "") continue;
    first = first ?? [where, reason];
    const translated = inner(reason);
    if (translated !== reason) return `no iniciada: el lote se detuvo en ${where} (${translated})`;
  }
  if (first === null) return null;
  return `no iniciada: el lote se detuvo en ${first[0]} (${inner(first[1])})`;
}

/**
 * `<size> of <type>` / `<type>` of a body that is no video or no image (`lib/mp4`).
 * @param {string} what
 * @param {(text: string) => string} inner
 * @returns {string}
 */
function bodyKindEs(what, inner) {
  const match = /^(\d+(?:\.\d+)? (?:MiB|KiB)|\d+ bytes) of (.*)$/s.exec(what);
  if (match !== null) return `${match[1]} de ${inner(String(match[2]))}`;
  return inner(what);
}

/**
 * The pattern rules, in order; the first whose builder answers wins.
 * @type {readonly [RegExp, Builder][]}
 */
const RULES = [
  // prefixes the engine puts in front of another text
  [new RegExp(`^${esc(STOPPED_PREFIX)}(.*)$`, "s"), (m, inner) => `detenido: ${inner(String(m[1]))}`],
  [new RegExp(`^${esc(NOT_STARTED_PREFIX)}batch stopped in `, "s"), (m, inner) => notStartedEs(String(m.input), inner)],
  [/^line (\d+): (.*)$/s, (m, inner) => `línea ${m[1]}: ${inner(String(m[2]))}`],
  [/^duplicate: (.*)$/s, (m) => `repetida: ${m[1]}`],
  [/^failed: (.*)$/s, (m, inner) => `falló: ${inner(String(m[1]))}`],
  [/^could not list the series: (.*)$/s, (m, inner) => `no se pudo listar la serie: ${inner(String(m[1]))}`],
  // engine.storageRefusedReason: chrome.storage.local refused a write (Chrome's own reason stays as it is)
  [new RegExp(`^${esc(STORAGE_REFUSED_PREFIX)}(.*)$`, "s"), (m) => `no se pudo guardar el progreso: ${m[1]}`],
  [/^download failed: (.*)$/s, (m, inner) => `la descarga falló: ${inner(String(m[1]))}`],
  [
    new RegExp(`^${esc(INCOMPLETE_PREFIX)}(.*)$`, "s"),
    (m, inner) => `la descarga parece incompleta o incorrecta: ${inner(String(m[1]))}`,
  ],
  [
    new RegExp(`^${esc(UNAVAILABLE_MESSAGE)} \\((.*)\\)$`, "s"),
    (m, inner) => `${inner(UNAVAILABLE_MESSAGE)} (${inner(String(m[1]))})`,
  ],
  [
    /^(.*); refreshing the episode list failed: (.*)$/s,
    (m, inner) => `${inner(String(m[1]))}; falló la actualización de la lista de episodios: ${inner(String(m[2]))}`,
  ],
  // the cooldown (cooldown.js; 5.1.0: a site's refusal names the site and keeps every site waiting)
  [
    new RegExp(
      `^${SOURCE} refused a request at (\\d{2}:\\d{2}) \\((.*)\\); DramaFetch waits until (\\d{2}:\\d{2}) ` +
        "\\((\\d+) min left\\) before contacting (TikTok|any site) again — (.*)$",
      "s",
    ),
    (m, inner) => {
      const [, who, at, reason, until, left, whom, lift] = m;
      if ((who === TIKTOK_NAME) !== (whom === TIKTOK_NAME)) return null;
      return (
        `${who} rechazó una solicitud a las ${at} (${inner(String(reason))}); DramaFetch espera hasta las ${until} ` +
        `(${minutesLeftEs(String(left))}) antes de volver a contactar ${whom === TIKTOK_NAME ? "a TikTok" : "a ningún sitio"} — ` +
        inner(String(lift))
      );
    },
  ],
  [/^cooldown until (\d{2}:\d{2})$/, (m) => `espera obligatoria hasta las ${m[1]}`],
  [
    /^until (\d{2}:\d{2}) \((\d+) min left\): (.*)$/s,
    (m, inner) => `hasta las ${m[1]} (${minutesLeftEs(String(m[2]))}): ${inner(String(m[3]))}`,
  ],
  // the report line (report.reportLine) and the stops (pacing.afterResult)
  [/^(?:complete, nothing to do|complete|incomplete): /, (m, inner) => reportLineEs(String(m.input), inner)],
  // a report line's details on their own (`2 locked (61, 62)`: a drama's alert names its locked
  // episodes in the words of its report line, app/alerts.js)
  [/^\d+ (?:paid|locked|failed|not downloaded)\b/, (m) => detailsEs(String(m.input))],
  // the free episodes DramaFetch did not ask for (3.0.1), a group of a report line on its own
  [NOT_ASKED_RE, (m) => notAskedEs(String(m.input))],
  [
    new RegExp(`^episode (-?\\d+) (${STATUS_ALTERNATIVES})(?:: (.*))?$`, "s"),
    (m, inner) => {
      // 5.1.0: the status of a site's refusal names that site (`bloqueado por DramaBox`), its
      // message says which
      const site = m[3] === undefined ? null : SITE_REFUSAL_RE.exec(m[3]);
      const label = site === null ? inner(String(m[2])) : statusLabel(m[2], { lang: "es", source: site[1] ?? site[2] });
      return `episodio ${m[1]} (${label})${m[3] === undefined ? "" : `: ${inner(m[3])}`}`;
    },
  ],
  [
    /^(\d+) consecutive failures(?: \(last: (.*)\))?$/s,
    (m, inner) => `${m[1]} fallos seguidos${m[2] === undefined ? "" : ` (el último: ${inner(m[2])})`}`,
  ],
  // DRM (messages.js, report.lockedResult, downloader.refresh)
  [
    new RegExp(`^${esc(DRM_MARK)} \\((.*)\\)${esc(DRM_TAIL)}$`, "s"),
    (m) => {
      const inside = String(m[1]);
      let text;
      if (inside === DRM_ENCRYPTED_TRACKS) text = "pistas cifradas";
      else if (inside === DRM_FLAGGED) text = "así lo marca la lista de episodios";
      else if (inside.startsWith("in a fresh episode list: ")) {
        text = `en una lista de episodios nueva: ${hintsEs(inside.slice("in a fresh episode list: ".length))}`;
      } else text = hintsEs(inside);
      return `protegido con DRM (${text}): DramaFetch no lo descifra`;
    },
  ],
  // DramaBox and NetShort (5.1.0, `lib/sites/*.js`, `app/sitediscovery.js`, the downloader's site
  // episodes): a locked episode's row first — TikTok's reads by the rule after it
  [SITE_LOCKED_RE, (m) => siteLockedEs(m)],
  [
    new RegExp(`^${SITE} ${esc(NO_USABLE_URL_TEXT)} \\((.*)\\)( in its own page)?$`, "s"),
    (m) => {
      const why = GATE_ES.get(String(m[2]));
      if (why === undefined) return null;
      return `${m[1]} no dio ninguna dirección de reproducción utilizable (${why})${m[3] === undefined ? "" : " en su propia página"}`;
    },
  ],
  [
    new RegExp(`^${SITE} did not serve the episode(?: \\((.*)\\))?$`, "s"),
    (m, inner) => `${m[1]} no sirvió el episodio${m[2] === undefined ? "" : ` (${inner(m[2])})`}`,
  ],
  [
    new RegExp(`^${SITE} marks the episode locked in its own page \\((.*)\\)$`, "s"),
    (m) => `${m[1]} marca el episodio como bloqueado en su propia página (${m[2] === "locked" ? "bloqueado" : hintsEs(String(m[2]))})`,
  ],
  [
    new RegExp(`^rate limited \\(HTTP 429\\) by ${SITE}'s video server: ${WAIT_TEXT}$`),
    (m) => `el servidor de video de ${m[1]} está limitando las solicitudes (HTTP 429): ${WAIT_ES}`,
  ],
  [
    new RegExp(`^${SITE} is rate-limiting this address \\(HTTP 429\\): ${WAIT_TEXT}$`),
    (m) => `${m[1]} está limitando las solicitudes de esta dirección (HTTP 429): ${WAIT_ES}`,
  ],
  [new RegExp(`^${SITE} refused the page \\(HTTP (\\d+)\\): ${WAIT_TEXT}$`), (m) => `${m[1]} rechazó la página (HTTP ${m[2]}): ${WAIT_ES}`],
  [
    new RegExp(`^${SITE} answered with a block page or a human check, which DramaFetch never solves: ${WAIT_TEXT}$`),
    (m) => `${m[1]} respondió con una página de bloqueo o una verificación humana, que DramaFetch nunca resuelve: ${WAIT_ES}`,
  ],
  [new RegExp(`^${SITE} answered HTTP (\\d+) for the episode's page$`), (m) => `${m[1]} respondió HTTP ${m[2]} a la página del episodio`],
  [new RegExp(`^${SITE} answered HTTP (\\d+) for the drama page$`), (m) => `${m[1]} respondió HTTP ${m[2]} a la página del drama`],
  [new RegExp(`^not on ${SITE}'s image host$`), (m) => `no está en el servidor de imágenes de ${m[1]}`],
  [
    new RegExp(`^${SITE}'s page holds no episode list DramaFetch can read$`),
    (m) => `la página de ${m[1]} no tiene ninguna lista de episodios que DramaFetch pueda leer`,
  ],
  [
    new RegExp(`^${SITE} answered with another page than the drama's \\((.*)\\)$`, "s"),
    (m) => `${m[1]} respondió con una página distinta de la del drama (${m[2]})`,
  ],
  [
    new RegExp(`^the page ${SITE} served is another drama's \\((book|short play) (\\S+); the link names (?:book )?(\\S+)\\)$`),
    (m) =>
      `la página que sirvió ${m[1]} es de otro drama (${m[2] === "book" ? "libro" : m[2]} ${m[3]}; el enlace indica ` +
      `${m[2] === "book" ? "el libro " : ""}${m[4]})`,
  ],
  [
    new RegExp(`^${SITE} lists this drama as delisted: none of its episodes can be downloaded$`),
    (m) => `${m[1]} indica que este drama fue retirado: no se puede descargar ninguno de sus episodios`,
  ],
  // DramaBox's own oddities (`dramabox.parseListing`'s warnings)
  [
    new RegExp(`^${SITE} serves book (\\S+) for this link; its source book is (\\S+)$`),
    (m) => `${m[1]} sirve el libro ${m[2]} para este enlace; su libro de origen es el ${m[3]}`,
  ],
  [new RegExp(`^episode (\\d+): ${SITE} writes its number as (\\S+)$`), (m) => `episodio ${m[1]}: ${m[2]} escribe su número como ${m[3]}`],
  [new RegExp(`^${SITE}'s page of episode (\\d+) holds no data$`), (m) => `la página de ${m[1]} del episodio ${m[2]} no tiene datos`],
  [
    new RegExp(`^${SITE}'s page for episode (\\d+) is another one's$`),
    (m) => `la página de ${m[1]} para el episodio ${m[2]} es la de otro episodio`,
  ],
  [
    new RegExp(`^${SITE}'s page for episode (\\d+) does not list it as such$`),
    (m) => `la página de ${m[1]} para el episodio ${m[2]} no lo presenta como tal`,
  ],
  [
    new RegExp(`^${SITE} cannot be reached from here; nothing was requested$`),
    (m) => `no se puede contactar con ${m[1]} desde aquí; no se pidió nada`,
  ],
  [
    new RegExp(`^${SITE}'s page of the episode is unknown; nothing was requested$`),
    (m) => `se desconoce la página del episodio en ${m[1]}; no se pidió nada`,
  ],
  [
    new RegExp(`^could not read ${SITE}'s drama page: (.*)$`, "s"),
    (m, inner) => `no se pudo leer la página del drama en ${m[1]}: ${inner(String(m[2]))}`,
  ],
  [
    new RegExp(`^Not a ${SITE} drama link: (.*)\\. Expected (${[...LINK_EXAMPLES_ES.keys()].map(esc).join("|")})\\.$`, "s"),
    (m) => `No es un enlace de drama de ${m[1]}: ${m[2]}. Se esperaba ${LINK_EXAMPLES_ES.get(String(m[3]))}.`,
  ],
  [/^(\S+) is no drama of a site DramaFetch reads$/, (m) => `${m[1]} no es un drama de ningún sitio que DramaFetch lea`],
  // the sites' network (app/sitediscovery.js) and the size limits of a site's video or cover
  [new RegExp(`^could not reach ${HOST}: (.*)$`, "s"), (m, inner) => `no se pudo contactar con ${m[1]}: ${inner(String(m[2]))}`],
  [new RegExp(`^could not read the page from ${HOST}: (.*)$`, "s"), (m, inner) => `no se pudo leer la página de ${m[1]}: ${inner(String(m[2]))}`],
  [new RegExp(`^the page from ${HOST} was cut short: (.*)$`, "s"), (m, inner) => `la página de ${m[1]} llegó cortada: ${inner(String(m[2]))}`],
  [new RegExp(`^${HOST} redirected more than once; not followed$`), (m) => `${m[1]} redirigió más de una vez; no se siguió`],
  [
    new RegExp(`^${HOST} redirected to another site \\((\\S+)\\); not followed$`),
    (m) => `${m[1]} redirigió a otro sitio (${m[2]}); no se siguió`,
  ],
  [
    new RegExp(`^${HOST} is no address DramaFetch can read; nothing was requested$`),
    (m) => `${m[1]} no es una dirección que DramaFetch pueda leer; no se pidió nada`,
  ],
  [
    new RegExp(`^the page address on ${HOST} is not one plain path; nothing was requested$`),
    (m) => `la dirección de la página en ${m[1]} no es una ruta simple; no se pidió nada`,
  ],
  [
    new RegExp(`^${HOST} is not in the test origin map; nothing was requested$`),
    (m) => `${m[1]} no está en el mapa de orígenes de prueba; no se pidió nada`,
  ],
  [
    new RegExp(`^${HOST} announced (\\d+) bytes, more than DramaFetch reads$`),
    (m) => `${m[1]} anunció ${m[2]} bytes, más de lo que DramaFetch lee`,
  ],
  [new RegExp(`^${HOST} sent more than DramaFetch reads$`), (m) => `${m[1]} envió más de lo que DramaFetch lee`],
  [/^looks locked(?:: (.*))?$/s, (m) => (m[1] === undefined ? "parece bloqueado" : `parece bloqueado: ${hintsEs(m[1])}`)],
  // the list's own hint of a short header (catalog.accessOf), shown on its own in a hint cell
  [SHORT_HEADER_RE, (m) => hintEs(String(m.input))],
  // the short-served file (downloader.js, messages.shortServedMessage), the Python tail included
  [
    SHORT_SERVED_RE,
    (m, _inner, context) =>
      `TikTok sirve este episodio recortado: llegó el archivo entero (${m[1]} bytes, como anuncia la lista) pero reproduce ${m[2]} s ` +
      `de ${m[3]} s — si la app de TikTok lo reproduce entero, míralo allí y luego ${recheckAdviceEs(context)}; si la app ` +
      "también se corta en el mismo punto, el episodio está dañado en TikTok y ningún reintento lo cambia" +
      (m[4] === undefined ? "" : ` (conservado como ${m[4]})`),
  ],
  [/^locked in a fresh episode list: (.*)$/s, (m) => `bloqueado en una lista de episodios nueva: ${hintsEs(String(m[1]))}`],
  // the downloader's results
  [/^already exists: (.*)$/s, (m) => `ya existe: ${m[1]}`],
  [new RegExp(`^${esc(MANIFEST_SKIP_PREFIX)}(.*)$`, "s"), (m) => `ya descargado (según el registro): ${m[1]}`],
  [/^saved /, (m, inner) => savedEs(String(m.input), inner)],
  [/^could not save (.+?\.mp4): (.*)$/s, (m, inner) => `no se pudo guardar ${m[1]}: ${inner(String(m[2]))}`],
  [/^E(\d+): fresh episode list$/, (m) => `E${m[1]}: lista de episodios nueva`],
  // why a URL gave no video, or no cover (downloader.js, redirects.js, lib/mp4)
  [new RegExp(`^${HOST} is not a host this extension may contact$`), (m) => `${m[1]} no es un servidor que esta extensión pueda contactar`],
  [new RegExp(`^no response \\((.*)\\) from ${HOST}$`, "s"), (m, inner) => `sin respuesta (${inner(String(m[1]))}) de ${m[2]}`],
  [new RegExp(`^a redirect from ${HOST}, not followed$`), (m) => `una redirección de ${m[1]}, que no se siguió`],
  [
    new RegExp(`^a redirect from ${HOST} down to (\\S+) on ${HOST}, not followed$`),
    (m) => `una redirección de ${m[1]} que pasaba a ${m[2]} en ${m[3]}, que no se siguió`,
  ],
  [new RegExp(`^a redirect loop at ${HOST}, not followed$`), (m) => `un bucle de redirecciones en ${m[1]}, que no se siguió`],
  [new RegExp(`^more than (\\d+) redirects from ${HOST}, not followed$`), (m) => `más de ${m[1]} redirecciones desde ${m[2]}, que no se siguieron`],
  [new RegExp(`^HTTP (\\d+) from ${HOST}$`), (m) => `HTTP ${m[1]} de ${m[2]}`],
  [
    new RegExp(`^truncated body \\((.*)\\) from ${HOST}$`, "s"),
    (m, inner) => {
      const inside = String(m[1]);
      const counts = /^(\d+) of (\d+) bytes$/.exec(inside);
      return `cuerpo truncado (${counts ? `${counts[1]} de ${counts[2]} bytes` : inner(inside)}) de ${m[2]}`;
    },
  ],
  [new RegExp(`^(.*) instead of a video from ${HOST}$`, "s"), (m, inner) => `${bodyKindEs(String(m[1]), inner)} en lugar de un video, de ${m[2]}`],
  [new RegExp(`^(.*) instead of an image from ${HOST}$`, "s"), (m, inner) => `${bodyKindEs(String(m[1]), inner)} en lugar de una imagen, de ${m[2]}`],
  [/^(.*) instead of a video$/s, (m, inner) => `${bodyKindEs(String(m[1]), inner)} en lugar de un video`],
  [/^(.*) instead of an image$/s, (m, inner) => `${bodyKindEs(String(m[1]), inner)} en lugar de una imagen`],
  [/^not a valid MP4 \((.*)\)$/s, (m) => `no es un MP4 válido (${m[1]})`],
  [
    /^truncated MP4 \((\S+) atom cut short: (\d+) of (\d+) bytes\)$/,
    (m) => `MP4 truncado (el átomo ${m[1]} está cortado: ${m[2]} de ${m[3]} bytes)`,
  ],
  [
    /^truncated MP4 \((\S+) atom cut short: (\d+) bytes left for its header\)$/,
    (m) => `MP4 truncado (el átomo ${m[1]} está cortado: quedan ${m[2]} bytes para su cabecera)`,
  ],
  [/^duration (\S+) s, expected (\S+) s$/, (m) => `dura ${m[1]} s; se esperaban ${m[2]} s`],
  [/^([\d,]+) bytes is above the (\S+) MiB cover limit$/, (m) => `${m[1]} bytes superan el límite de ${m[2]} MiB de una portada`],
  [/^could not write the cover into (the video|.*?\.mp4) \((.*)\)$/s, (m) => `no se pudo escribir la portada en ${m[1]} (${m[2]})`],
  // the pauses (pacing.pauseMessage) and the pacing in force (describePacing / describeBatchPacing)
  [/^pausing (\S+) s$/, (m) => `pausa de ${m[1]} s`],
  [/^resting (\S+) s after (\d+) downloads$/, (m) => `descanso de ${m[1]} s tras ${m[2]} ${plural(String(m[2]), "descarga", "descargas")}`],
  [/^resting (\S+) s before the next series$/, (m) => `descanso de ${m[1]} s antes de la siguiente serie`],
  [/^long break (\S+) min after (\d+) episodes$/, (m) => `descanso prolongado de ${m[1]} min tras ${m[2]} ${plural(String(m[2]), "episodio", "episodios")}`],
  [
    /^(?:human pace \(about one episode's length, at least (\S+) s\) between episodes|(\S+) s between episodes), (?:(\S+) s rest every (\d+)|no long rests); (?:stop after (\d+) (failure|failures) \/ 403 \/ 429|stop on 403 \/ 429)$/,
    (m) => {
      const between =
        m[1] !== undefined
          ? `ritmo humano (más o menos lo que dura un episodio, al menos ${m[1]} s) entre episodios`
          : `${m[2]} s entre episodios`;
      const rest = m[3] !== undefined ? `descanso de ${m[3]} s cada ${m[4]}` : "sin descansos largos";
      const stop =
        m[5] !== undefined
          ? `se detiene tras ${m[5]} ${m[6] === "failure" ? "fallo" : "fallos"} / 403 / 429`
          : "se detiene ante un 403 / 429";
      return `${between}, ${rest}; ${stop}`;
    },
  ],
  [
    /^(\S+) s rest between series(?:, a (\S+) min break every (\d+) episodes)?$/,
    (m) =>
      `descanso de ${m[1]} s entre series` +
      (m[2] === undefined ? "" : `, un descanso prolongado de ${m[2]} min cada ${m[3]} episodios`),
  ],
  // the settings' refusals (pacing.pacingProblem, naming.nameFormatProblem)
  [/^([a-z_]+) must be a number$/, (m, _inner, context) => `${fieldEs(String(m[1]), context)} debe ser un número`],
  [/^([a-z_]+) must be a whole number$/, (m, _inner, context) => `${fieldEs(String(m[1]), context)} debe ser un número entero`],
  [
    /^([a-z_]+)\/([a-z_]+) must not be negative \(got (\S+) and (\S+)\)$/,
    (m, _inner, context) =>
      `${fieldEs(String(m[1]), context)} y ${fieldEs(String(m[2]), context)} no pueden ser negativos (valen ${m[3]} y ${m[4]})`,
  ],
  [
    /^([a-z_]+) \((\S+)\) must be >= ([a-z_]+) \((\S+)\)$/,
    (m, _inner, context) =>
      `${fieldEs(String(m[1]), context)} (${m[2]}) debe ser mayor o igual que ${fieldEs(String(m[3]), context)} (${m[4]})`,
  ],
  [
    new RegExp(String.raw`^([a-z_]+) \((\S+)\) must be at most ${MAX_PAUSE_S} s \(one day\)$`),
    (m, _inner, context) => `${fieldEs(String(m[1]), context)} (${m[2]}) debe ser como máximo ${MAX_PAUSE_S} s (un día)`,
  ],
  [
    /^rest_every\/long_rest_every must not be negative \(0 disables\)$/,
    (_m, _inner, context) =>
      `${fieldEs("rest_every", context)} y ${fieldEs("long_rest_every", context)} no pueden ser negativos (0 los desactiva)`,
  ],
  [
    new RegExp(`^unknown pace (.*): expected one of ${esc(PACES.join(", "))}$`, "s"),
    (m) => `ritmo desconocido ${m[1]}: se esperaba uno de ${PACES.join(", ")}`,
  ],
  [
    /^([a-z_]+) \((\S+)\) must be at least (\S+): pauses may only be made longer$/,
    (m, _inner, context) => `${fieldEs(String(m[1]), context)} (${m[2]}) debe ser al menos ${m[3]}: las pausas solo pueden alargarse`,
  ],
  [
    /^([a-z_]+) \((\S+)\) must be between 1 and (\d+): never less often than the defaults$/,
    (m, _inner, context) =>
      `${fieldEs(String(m[1]), context)} (${m[2]}) debe estar entre 1 y ${m[3]}: nunca con menos frecuencia que la predeterminada`,
  ],
  [
    new RegExp(`^unknown placeholder \\{([^{}]*)\\} in name format (.*): use ${esc(ALLOWED_PLACEHOLDERS)}$`, "s"),
    (m) => `marcador desconocido {${m[1]}} en el formato de nombre ${m[2]}: usa ${ALLOWED_PLACEHOLDERS}`,
  ],
  [
    new RegExp(`^unmatched brace in name format (.*): placeholders are ${esc(ALLOWED_PLACEHOLDERS)}$`, "s"),
    (m) => `llave sin pareja en el formato de nombre ${m[1]}: los marcadores son ${ALLOWED_PLACEHOLDERS}`,
  ],
  [
    /^name format (.*) does not tell episodes apart: use at least one of \{number\}, \{n\}, \{title\} or \{id\}$/s,
    (m) => `el formato de nombre ${m[1]} no distingue los episodios: usa al menos uno de {number}, {n}, {title} o {id}`,
  ],
  // the text box (urls.parseInput, urls.parseSeriesList)
  [
    /^(.*) is a single video, not a series: paste the link of a series \(…\/shortdrama\/episode\/<series id>\/<episode>\)$/s,
    (m) => `${m[1]} es un solo video, no una serie: pega el enlace de una serie (…/shortdrama/episode/<id de la serie>/<episodio>)`,
  ],
  [
    /^Not a TikTok short-drama or video URL: (.*)\. Expected https:\/\/www\.tiktok\.com\/shortdrama\/episode\/<series id>\/<episode> or https:\/\/www\.tiktok\.com\/@user\/video\/<id>\.$/s,
    (m) =>
      `No es un enlace de microdrama ni de video de TikTok: ${m[1]}. Se esperaba ` +
      "https://www.tiktok.com/shortdrama/episode/<id de la serie>/<episodio> o https://www.tiktok.com/@user/video/<id>.",
  ],
  // the episode list (catalog.catalogWarnings, discovery.js)
  [/^episode (-?\d+) missing \(gap\)$/, (m) => `falta el episodio ${m[1]} (hay un hueco)`],
  [/^episodes (-?\d+)-(-?\d+) missing \(gap\)$/, (m) => `faltan los episodios ${m[1]}-${m[2]} (hay un hueco)`],
  [
    new RegExp(`^duplicate episode number (\\d+): item (.+) left out \\((${LEFT_OUT_REASONS.map(esc).join("|")})\\), item (.+) kept$`, "s"),
    (m) =>
      `número de episodio repetido (${m[1]}): se dejó fuera el elemento ${m[2]} ` +
      `(${LEFT_OUT_ES.get(String(m[3]))}) y se conservó el elemento ${m[4]}`,
  ],
  [
    new RegExp(`^${SOURCE} listed (\\d+) items? DramaFetch could not read \\((.*)\\)$`, "s"),
    (m) => {
      const reason = SKIP_REASONS_ES.get(String(m[3]));
      if (reason === undefined) return null; // a reason no rule knows: the whole text as it is
      return `${m[1]} listó ${m[2]} ${plural(String(m[2]), "elemento", "elementos")} que DramaFetch no pudo leer (${reason})`;
    },
  ],
  // 4.0.2: an item TikTok listed without its number, numbered by its place (`catalog.placedText`)
  [
    new RegExp(`^episode (\\d+) ${esc(PLACED_TEXT)} \\(between episodes (\\d+) and (\\d+)\\)$`),
    (m) => `el episodio ${m[1]} llegó sin su número: se ubicó por su posición en la lista de TikTok (entre los episodios ${m[2]} y ${m[3]})`,
  ],
  [ANNOUNCES_RE, (m) => announcedEs(String(m[2]), String(m[3]), String(m[1]))],
  // report.notListedResults (3.0.1): the row of an episode its list lacked — TikTok's, or (5.1.0) a
  // site's (`not in DramaBox's list`, `messages.notListedMessage`)
  [
    new RegExp(`^${esc(NOT_LISTED_PREFIX).replace(esc(TIKTOK_NAME), SOURCE)}(: it ended early| this time)?$`),
    (m) => {
      const listed = `no está en la lista de ${m[1]}`;
      if (m[2] === " this time") return `esta vez ${listed}`;
      return m[2] === undefined ? listed : `${listed}: terminó antes de tiempo`;
    },
  ],
  // 3.0.1: an uncertain list (`catalog.uncertainText`; 5.1.0: whose list it is)
  [
    new RegExp(
      `^${UNCERTAIN_LEAD}: ${SOURCE} counts (\\d+) episodes?; (\\d+) episodes? and ${OTHER_ITEMS} were listed, so ` +
        "DramaFetch cannot tell whether an episode is missing — paste the drama again later to check again$",
    ),
    (m) => {
      const [, lead, source, total, listed, other] = m;
      if (lead !== source) return null;
      return (
        `${uncertainEs(String(source))}: ${source} cuenta ${total} ${plural(String(total), "episodio", "episodios")}; se listaron ` +
        `${listed} ${plural(String(listed), "episodio", "episodios")} y ${otherItemsEs(String(other))}, así que DramaFetch no ` +
        "puede saber si falta un episodio — vuelve a pegar el drama más tarde para comprobarlo de nuevo"
      );
    },
  ],
  [/^(\d+) episodes look locked$/, (m) => `${m[1]} episodios parecen bloqueados`],
  [
    /^no episode list within (\S+) s \(page: (.*)\): if this Chrome is not logged in to TikTok, log in in a normal tab and try again$/s,
    (m) =>
      `no llegó ninguna lista de episodios en ${m[1]} s (página: ${m[2]}): si este Chrome no tiene una sesión ` +
      "iniciada en TikTok, inicia sesión en una pestaña normal y vuelve a intentarlo",
  ],
  [
    /^TikTok listed (\d+) items but none belongs to series (\S+) \(is this a short-drama series URL\?\)$/,
    (m) =>
      `TikTok listó ${m[1]} ${plural(String(m[1]), "elemento", "elementos")}, pero ninguno pertenece a la serie ${m[2]} ` +
      "(¿es este el enlace de una serie de microdramas?)",
  ],
  [
    /^pagination stopped at max_pages \((\d+)\); the list may be incomplete$/,
    (m) =>
      `la paginación se detuvo al llegar al máximo de ${m[1]} ${plural(String(m[1]), "página", "páginas")}; puede que ` +
      "la lista esté incompleta",
  ],
];

/**
 * The Spanish of `text`: an exact text, else the first rule that knows it, else `text` itself.
 * @param {string} text
 * @param {Context} context
 * @param {number} depth
 * @returns {string}
 */
function spanish(text, context, depth) {
  if (depth > MAX_DEPTH || text === "") return text;
  const exact = EXACT.get(text);
  if (exact !== undefined) return typeof exact === "function" ? exact(context) : exact;
  const inner = (/** @type {string} */ part) => spanish(part, context, depth + 1);
  for (const [pattern, build] of RULES) {
    const match = pattern.exec(text);
    if (match === null) continue;
    const translated = build(match, inner, context);
    if (translated !== null) return translated;
  }
  return text;
}
