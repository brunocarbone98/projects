"""The site engine (5.1.0): download a free episode of DramaBox or NetShort.

Every site episode is downloaded here, whatever ``--engine`` says (``--engine yt-dlp`` named with
a site's link is a usage error: no yt-dlp extractor reads these sites). Per episode, one request at
a time, the engine pacing the episodes (4-9 s before each, the rests, the stops):

1. A locked episode — the site's own lock, or a guessed one — is skipped with no request, under
   ``--include-locked`` too (``models.skips_locked``): DramaFetch never asks a site for an episode
   it does not play to a visitor. An existing file, a dry run: no request either.
2. The episode's media as the listing holds it (``Site.parse_episode(episode, None)``: DramaBox's
   list entry, NetShort's episode-1 record), through THE gate (``sites.base.check_media``): free,
   https on the site's video host, the episode's own record, not expiring within 30 minutes.
3. When the gate lets nothing through for a reason a fresh record cures — an address about to
   expire (DramaBox's cached drama page), no record read yet (NetShort's episode N >= 2) —, the
   episode's own page is read ONCE, after the list-page pause; a refusal there (HTTP 429, 403, a
   block page, a human check) is a stop and the cooldown (FAILED_RATE_LIMITED / FAILED_BLOCKED);
   a lock there wins (nothing is requested); its record passes the gate again.
4. The media: at most ``MAX_GETS_PER_EPISODE`` GETs (no Referer, no cookie), each answer through
   the very checks of the browser engine (``fetched``): 429 a stop; 403/404/410 "not this
   address" — one fresh read of the episode's page, once, if not done yet, and its address (a
   media 403 is NEVER a cooldown: CloudFront answers an expired or bad signature with one); a
   truncated transfer, a non-video body, encrypted tracks, the verification against the listed
   duration, the quarantine — all unchanged.
5. After a DONE, one cover GET (``MAX_COVER_GETS``) on the site's image host, outside the media
   budget: embedded into the MP4 on a copy, or — a WEBP, NetShort's — kept as ``<stem>.webp``.

Messages carry host names only; no signed address reaches a message, a log or the manifest.
"""

from __future__ import annotations

import logging
import random
import time
from collections.abc import Callable, Mapping
from pathlib import Path

from dramafetch.discovery.browser import page_pause_s
from dramafetch.downloader import existing_episode_file, existing_file_result, sanitize_error
from dramafetch.errors import SiteBlockedError, SiteRateLimitedError
from dramafetch.fetched import (
    MAX_COVER_GETS,
    MAX_GETS_PER_EPISODE,
    Attempt,
    aborted_attempt,
    body_outcome,
    cover_body_note,
    cover_status_note,
    failure_of,
    status_outcome,
    write_atomically,
)
from dramafetch.manifest import episode_stem
from dramafetch.models import DownloadOptions, DownloadResult, DownloadStatus, Episode
from dramafetch.sites import site_of_series
from dramafetch.sites.base import (
    GATE_LOCKED,
    SOURCE_NONE,
    EpisodeMedia,
    MediaCheck,
    Site,
    check_media,
    cover_host_text,
    https_on,
    locked_in_record_text,
    locked_message,
    media_rate_limited_text,
    no_usable_url_text,
    page_status_text,
    refusal,
    unavailable_text,
    url_host,
)
from dramafetch.sites.net import (
    COVER_ACCEPT,
    MAX_MEDIA_BYTES,
    MEDIA_ACCEPT,
    SiteNetError,
    SiteTransport,
    TransferCutError,
    transport_for,
)
from dramafetch.thumbnails import MAX_COVER_BYTES

log = logging.getLogger(__name__)

#: The largest cover body read (``thumbnails.MAX_COVER_BYTES`` is what is kept; a body between the
#: two is read and said "too large", one past this is not read at all).
_MAX_COVER_READ = 2 * MAX_COVER_BYTES

TransportFactory = Callable[[Mapping[str, str] | None], SiteTransport]

# The budgets are the browser engine's (``fetched``): ``MAX_GETS_PER_EPISODE`` media GETs per
# episode — its addresses and those of the one fresh read of its own page together — and
# ``MAX_COVER_GETS`` cover GET after its video is on disk.
__all__ = ["MAX_COVER_GETS", "MAX_GETS_PER_EPISODE", "SiteDownloader"]


class SiteDownloader:
    """Downloads one free site episode at a time (see the module's docstring). ``transport`` makes
    the network layer from the test origin map (``DownloadOptions.site_base_urls``); ``sleep`` and
    ``rng`` pace a page read (the list-page pause), ``clock`` is what an address's expiry is held
    against (Unix seconds) — tests inject all four."""

    def __init__(
        self,
        transport: TransportFactory | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._factory = transport if transport is not None else transport_for
        self._sleep = sleep
        self._rng = rng if rng is not None else random.Random()
        self._clock = clock
        self._transports: dict[tuple[tuple[str, str], ...], SiteTransport] = {}
        self.page_reads = 0  # episode pages read so far (each one a fresh record)

    # -- the Downloader protocol ------------------------------------------------------------------

    def download(self, episode: Episode, options: DownloadOptions) -> DownloadResult:
        """Download into ``options.out_dir`` (already the SERIES directory). Never raises."""
        site = site_of_series(episode.series_id)
        if site is None:
            return DownloadResult(
                episode=episode,
                status=DownloadStatus.FAILED,
                message="not an episode of a site DramaFetch reads",
            )
        if episode.locked:
            return DownloadResult(
                episode=episode,
                status=DownloadStatus.SKIPPED_LOCKED,
                message=locked_message(site, episode, include_locked=options.include_locked),
            )
        existing = existing_episode_file(options.out_dir, episode, options)
        if existing is not None and not options.overwrite:
            return existing_file_result(episode, existing, options)  # an encrypted one: deleted
        if options.dry_run:
            return DownloadResult(
                episode=episode,
                status=DownloadStatus.DRY_RUN,
                message=self._dry_run_message(site, episode, options),
            )
        try:
            result, media = self._download(site, episode, options)
        except SiteRateLimitedError as exc:
            return self._failure(episode, DownloadStatus.FAILED_RATE_LIMITED, str(exc))
        except SiteBlockedError as exc:
            return self._failure(episode, DownloadStatus.FAILED_BLOCKED, str(exc))
        except Exception as exc:  # a network error, a bug: one sanitised line, never a raise
            return self._failure(
                episode, DownloadStatus.FAILED, sanitize_error(str(exc) or type(exc).__name__)
            )
        if result.status is DownloadStatus.DONE and result.path is not None:
            result.message += self._cover(site, episode, options, result, media)
        return result

    # -- one episode ------------------------------------------------------------------------------

    def _transport(self, options: DownloadOptions) -> SiteTransport:
        key = tuple(sorted(options.site_base_urls.items()))
        transport = self._transports.get(key)
        if transport is None:
            transport = self._factory(dict(key) or None)
            self._transports[key] = transport
        return transport

    def _download(
        self, site: Site, episode: Episode, options: DownloadOptions
    ) -> tuple[DownloadResult, EpisodeMedia]:
        target = options.out_dir / (episode_stem(episode, options) + ".mp4")
        tried: set[str] = set()  # every address requested for this episode: its budget
        media = site.parse_episode(episode, None)
        check = check_media(site, episode, media, self._clock())
        read = False  # the episode's own page was read
        fresh = False  # ... and read once more (the one fresh read an episode may cost)
        if not check.urls and check.refresh and media.source == SOURCE_NONE:
            # the record the episode needs (NetShort's episode N >= 2): its own page, once
            outcome = self._read_record(site, episode, options)
            if isinstance(outcome, DownloadResult):
                return outcome, media
            media, read = outcome, True
            check = check_media(site, episode, media, self._clock())
        if not check.urls and check.refresh:
            # an address about to expire (or none from the list): one fresh read of its own page
            outcome = self._read_record(site, episode, options)
            if isinstance(outcome, DownloadResult):
                return outcome, media
            media, read, fresh = outcome, True, True
            check = check_media(site, episode, media, self._clock())
        if not check.urls:
            return self._refused(site, episode, check, media, read=read), media
        result, last = self._try(site, episode, options, check.urls, target, tried, media)
        if result is not None:
            return result, media
        assert last is not None
        # "Not this address" (403/404/410, a body that is no video): one fresh read of the
        # episode's own page, once, while the budget has room for what it brings.
        if last.unavailable and not fresh and len(tried) < MAX_GETS_PER_EPISODE:
            outcome = self._read_record(site, episode, options)
            if isinstance(outcome, DownloadResult):
                return outcome, media
            media = outcome
            check = check_media(site, episode, media, self._clock())
            if not check.urls:
                return self._refused(site, episode, check, media, read=True), media
            again = [url for url in check.urls if url not in tried]
            if again:
                result, retried = self._try(site, episode, options, again, target, tried, media)
                if result is not None:
                    return result, media
                last = retried or last
        return failure_of(episode, last, unavailable_text(site)), media

    def _try(
        self,
        site: Site,
        episode: Episode,
        options: DownloadOptions,
        urls: tuple[str, ...] | list[str],
        target: Path,
        tried: set[str],
        media: EpisodeMedia,
    ) -> tuple[DownloadResult | None, Attempt | None]:
        """GET the addresses in order within the episode's budget, each answer through the browser
        engine's own checks (``fetched``), until one is DONE or final; else the last attempt."""
        transport = self._transport(options)
        last: Attempt | None = None
        for url in urls:
            if len(tried) >= MAX_GETS_PER_EPISODE:
                log.debug("episode %s: budget of %d requests spent", episode.number, len(tried))
                break
            tried.add(url)
            host = url_host(url)
            try:
                answer = transport.media(url, accept=MEDIA_ACCEPT, limit=MAX_MEDIA_BYTES)
            except TransferCutError:
                last = aborted_attempt(host)
                break  # the network, not this address: no other request
            outcome = status_outcome(
                episode, answer.status, host, rate_limit_message=media_rate_limited_text(site)
            )
            if outcome is None:
                outcome = body_outcome(
                    episode,
                    options,
                    target,
                    answer.body,
                    answer.content_type,
                    answer.announced,
                    host,
                    expected_duration_s=media.duration_s or episode.duration_s,
                    write=write_atomically,
                )
            if isinstance(outcome, DownloadResult):
                return outcome, None
            last = outcome
            if outcome.unavailable:
                continue  # not this address: the next one
            break  # the server failing, a truncated transfer: no other request
        return None, last

    def _read_record(
        self, site: Site, episode: Episode, options: DownloadOptions
    ) -> EpisodeMedia | DownloadResult:
        """Read the episode's own page once — after the list-page pause — and parse its record;
        a refusal raises (a stop and the cooldown), another status or an unreadable page is the
        episode's failure."""
        url = site.record_url(episode)
        if url is None:
            return DownloadResult(
                episode=episode,
                status=DownloadStatus.FAILED_UNAVAILABLE,
                message=f"{site.name}'s page of the episode is unknown; nothing was requested",
            )
        pause = page_pause_s(options.page_delay_s, self._rng)
        if pause > 0:
            self._sleep(pause)
        self.page_reads += 1
        try:
            answer = self._transport(options).page(url)
        except SiteNetError as exc:
            return self._failure(episode, DownloadStatus.FAILED, str(exc))
        refused = refusal(site, answer)
        if refused is not None:
            if refused.rate_limited:
                raise SiteRateLimitedError(refused.message, site.name)
            raise SiteBlockedError(refused.message, site.name)
        if answer.status != 200:
            return self._failure(
                episode, DownloadStatus.FAILED, page_status_text(site, answer.status)
            )
        return site.parse_episode(episode, answer)

    def _refused(
        self,
        site: Site,
        episode: Episode,
        check: MediaCheck,
        media: EpisodeMedia,
        *,
        read: bool,
    ) -> DownloadResult:
        """FAILED_UNAVAILABLE without a media request: the gate let nothing through — the page
        says the episode is locked, the record is not the episode's own, or no usable address."""
        reason = check.reason or "no play address"
        if reason == GATE_LOCKED:
            message = locked_in_record_text(site, media.hints)
        elif media.problem is not None:
            message = media.problem
        else:
            message = no_usable_url_text(site, reason)
            if read:
                message += " in its own page"
        log.debug("episode %s: %s", episode.number, message)
        return DownloadResult(
            episode=episode, status=DownloadStatus.FAILED_UNAVAILABLE, message=message
        )

    def _cover(
        self,
        site: Site,
        episode: Episode,
        options: DownloadOptions,
        result: DownloadResult,
        media: EpisodeMedia,
    ) -> str:
        """One cover GET on the site's image host (``MAX_COVER_GETS``), after the video; what to
        append to the DONE message. Never raises; never changes the status."""
        url = media.cover_url or episode.cover_url
        if not options.thumbnails or not url or result.path is None:
            return ""
        if not https_on(url, site.cover_hosts):
            return cover_host_text(site)
        host = url_host(url)
        try:
            answer = self._transport(options).media(url, accept=COVER_ACCEPT, limit=_MAX_COVER_READ)
            note = cover_status_note(episode.number, answer.status, host)
            if note is not None:
                return note
            return cover_body_note(
                episode.number,
                answer.body,
                answer.content_type,
                host,
                result.path,
                options,
                max_bytes=MAX_COVER_BYTES,
                write=write_atomically,
            )
        except Exception as exc:
            reason = sanitize_error(str(exc) or type(exc).__name__)
            log.debug("episode %s: cover from %s failed: %s", episode.number, host, reason)
            return f"; cover: {reason}"

    def _dry_run_message(self, site: Site, episode: Episode, options: DownloadOptions) -> str:
        cover = " + cover" if options.thumbnails and episode.cover_url else ""
        media = site.parse_episode(episode, None)
        check = check_media(site, episode, media, self._clock())
        if check.urls:
            return f"would download from {url_host(check.urls[0])}{cover}"
        if check.refresh:
            return f"would read the episode's page on {site.name} first{cover}"
        return f"would fail: {no_usable_url_text(site, check.reason or 'no play address')}"

    @staticmethod
    def _failure(episode: Episode, status: DownloadStatus, message: str) -> DownloadResult:
        log.debug("episode %s: %s (%s)", episode.number, status.value, message)
        return DownloadResult(episode=episode, status=status, message=message)
