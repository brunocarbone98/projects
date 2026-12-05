// @ts-check
/**
 * The toolbar popup. On a TikTok short-drama tab — or (5.1.0) a DramaBox or NetShort drama or
 * episode page: the free episodes of that drama —: **Download this series** (the DramaFetch tab
 * downloads that whole series — DramaFetch 1.7.0: the `batch` job a paste of it queues, listed right
 * before its downloads; a site's drama handed over by its link, which names its locale and the
 * address of its pages) and **Open DramaFetch**; on a TikTok profile page (`/@…`) whose
 * **Favorites** → **Drama** list the background worker saw that tab load: **Open my library · N
 * dramas** (N: TikTok's count the library kept) — that tab handed over as 1.5.0's **Choose from
 * your favorites** did, and the DramaFetch tab updates the library from it (the smart refresh) and
 * shows it —; on such a page before the list was shown, a hint to open it first. Anywhere else —
 * that page without the list included — when a library exists, **Open my library · N dramas**
 * opens the DramaFetch tab on the library with no job and no request. The background worker opens
 * or re-focuses the one DramaFetch tab; the popup reads the active tab's URL only (the `tabs`
 * permission), whether the worker saw that tab's favorites list (`chrome.storage.session`), the
 * library's count (`chrome.storage.local`), and nothing of its page.
 */

import { isProfilePageUrl } from "../lib/favorites.js";
import { TIKTOK_BASE_URL } from "../lib/messages.js";
import { isSiteSeries } from "../lib/sites/index.js";
import { seriesRefFromUrl } from "../lib/urls.js";
import { localize, t } from "./i18n.js";
import { loadTestSettings, readFavoritesTemplate, readLibrary } from "./storage.js";

/**
 * Ask the background worker to open (or focus) the DramaFetch tab, then close the popup.
 * @param {{load: string | null} | {favorites: number} | {library: true}} request a series link to
 *   download there, the TikTok tab whose favorites to list, or the library to show
 */
async function open(request) {
  try {
    await chrome.runtime.sendMessage({ type: "dramafetch:open", ...request });
  } finally {
    window.close();
  }
}

async function main() {
  localize();
  /** @type {HTMLElement} */ (document.getElementById("popup-version")).textContent = chrome.runtime.getManifest().version;
  const test = await loadTestSettings();
  const base = test.baseUrl ?? TIKTOK_BASE_URL;
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const ref = tab?.url ? seriesRefFromUrl(tab.url, base, test.siteBaseUrls ?? {}) : null;
  const download = /** @type {HTMLButtonElement} */ (document.getElementById("popup-download"));
  const openButton = /** @type {HTMLButtonElement} */ (document.getElementById("popup-open"));
  const series = /** @type {HTMLElement} */ (document.getElementById("popup-series"));
  if (ref !== null) {
    series.hidden = false;
    series.textContent = t("popupSeries", ref.seriesId);
    download.hidden = false;
    // a TikTok drama by its id; a site's by its link (its id alone names no page of the site)
    download.addEventListener("click", () => void open({ load: isSiteSeries(ref) ? ref.sourceUrl : ref.seriesId }));
  }
  const stored = await readLibrary();
  const label = stored !== null && stored.total !== null ? t("popupLibrary", [stored.total]) : t("popupLibraryOpen");
  let handedOver = false;
  if (ref === null && tab?.id !== undefined && tab.url && isProfilePageUrl(tab.url, base)) {
    const tabId = tab.id;
    if ((await readFavoritesTemplate(tabId)) !== null) {
      // that tab handed over (as 1.5.0's Choose from your favorites): the library updated from it
      const favorites = /** @type {HTMLButtonElement} */ (document.getElementById("popup-favorites"));
      favorites.textContent = label;
      favorites.hidden = false;
      favorites.addEventListener("click", () => void open({ favorites: tabId }));
      handedOver = true;
    } else {
      /** @type {HTMLElement} */ (document.getElementById("popup-favorites-hint")).hidden = false;
    }
  }
  if (!handedOver && stored !== null) {
    // elsewhere: the library shown as it is kept — no job, no request
    const libraryButton = /** @type {HTMLButtonElement} */ (document.getElementById("popup-library"));
    libraryButton.textContent = label;
    libraryButton.hidden = false;
    libraryButton.addEventListener("click", () => void open({ library: true }));
  }
  openButton.addEventListener("click", () => void open({ load: null }));
}

void main();
