"""What the direct-download engines make of an answer they fetched — never the request itself.

Born in ``downloader_browser`` (the ``--engine browser`` downloader) and factored out in 5.1.0 so
that the site engine (``downloader_site``: DramaBox, NetShort) applies the very same checks to
every MP4, with no change for TikTok: a 429 is a stop; a denied status (403/404/410) or a body that
is no video means "not this address"; a body shorter or longer than an identity-encoded
``Content-Length``, or a transfer the server cut short, fails the episode at once — the network,
not the address — whatever ``DownloadOptions.verify`` says; a body with encrypted tracks
(``media.drm_problem_in``, in memory) is never written; a written video is verified
(``media.verify_video``) before its cover, and one that fails is quarantined — ``(short)`` when it
is the whole file by size with a header that plays less (``downloader.served_short``), else
``(incomplete)``. The cover: an answer turned into the note a DONE message ends with, the image
embedded into the MP4 (on a copy) and/or kept next to it. Each function takes the writer it
writes with and the cover size limit, so that each engine passes its own (the browser engine's
module-level ones, which its tests replace).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from dramafetch.downloader import served_short
from dramafetch.errors import ThumbnailError
from dramafetch.media import INCOMPLETE_PREFIX, drm_problem_in, quarantine_note, verify_video
from dramafetch.models import SHORT_MARK, DownloadOptions, DownloadResult, DownloadStatus, Episode
from dramafetch.thumbnails import (
    MAX_COVER_BYTES,
    MIN_IMAGE_BYTES,
    embed_cover,
    extension_for,
    format_size,
    image_kind,
    image_problem,
)

log = logging.getLogger(__name__)

#: Media requests one episode may cost, over its listed URLs and a fresh list (the browser engine)
#: or a fresh read of its own page (the site engine) together: a locked or region-restricted
#: episode must not turn into a burst of requests against every mirror.
MAX_GETS_PER_EPISODE = 4
#: Cover (thumbnail) requests per episode, on top of the media budget: the one URL the episode's
#: list or record names, after the video is on disk; never a retry, never a second candidate.
MAX_COVER_GETS = 1
#: A real episode is megabytes; anything under this is an error page, not a video.
MIN_VIDEO_BYTES = 64 * 1024
MIB = 1024 * 1024
#: Answers that mean "not this URL" (expired signature, gone, not for this account): try the next
#: candidate, then a fresh list or record; everything else non-200 is an outright failure.
DENIED_STATUSES = frozenset({403, 404, 410})
VIDEO_CONTENT_TYPES = ("video/", "application/octet-stream")
MP4_MAGIC = b"ftyp"
#: How Playwright's request API words a transfer the server ended before the announced body was
#: complete (Node checks the ``Content-Length`` itself and gives up: ``aborted``), plus the
#: wordings other stacks use for the same thing. A timeout or a refused connection is not one.
ABORTED_RE = re.compile(
    r"\baborted\b|socket hang up|econnreset|content[- ]length mismatch|premature", re.IGNORECASE
)
#: ``Content-Encoding`` values under which ``Content-Length`` is the length of the body itself.
#: Under any other (``gzip``, ``br``, ``deflate``) it is the encoded stream's, while a client that
#: decodes hands over the DECODED body, so the two are not compared.
IDENTITY_ENCODINGS = frozenset({"", "identity"})

Writer = Callable[[Path, bytes], None]


@dataclass(frozen=True)
class Attempt:
    """Why one candidate URL did not yield a video (token-free, fit for a message)."""

    reason: str
    unavailable: bool  # denied status or a non-video body → FAILED_UNAVAILABLE, else FAILED
    incomplete: bool = False  # a truncated transfer → FAILED "download looks incomplete or wrong"


def content_length(headers: Mapping[str, str]) -> int | None:
    """The numeric ``Content-Length`` a response announced for the body as handed over: None when
    absent, not a number, or when a ``Content-Encoding`` other than identity transformed the body
    (see :data:`IDENTITY_ENCODINGS`: the header then counts the encoded stream). ``headers`` has
    lower-case names."""
    if headers.get("content-encoding", "").strip().lower() not in IDENTITY_ENCODINGS:
        return None
    value = headers.get("content-length", "").strip()
    return int(value) if value.isdigit() else None


def transfer_aborted(exc: BaseException) -> bool:
    """Whether a request failed because the server ended the transfer before the announced body
    was complete (see :data:`ABORTED_RE`): the one request error that means "truncated", which
    fails the episode at once instead of propagating as a generic failure."""
    lines = [line for line in str(exc).splitlines() if line.strip()]
    return ABORTED_RE.search(lines[0]) is not None if lines else False


def aborted_attempt(host: str) -> Attempt:
    """The attempt of a transfer the server cut short: the network, not the URL — no next mirror,
    no fresh list."""
    return Attempt(f"truncated body (the transfer was cut short) from {host}", False, True)


def body_problem(body: bytes, content_type: str) -> str | None:
    """Why a 200 answer is not a video: too small, or neither a video content type nor MP4 bytes."""
    kind = content_type.split(";")[0].strip().lower() or "an untyped body"
    if len(body) < MIN_VIDEO_BYTES:
        return f"{format_size(len(body))} of {kind} instead of a video"
    if not kind.startswith(VIDEO_CONTENT_TYPES) and MP4_MAGIC not in body[:32]:
        return f"{kind} instead of a video"
    return None


def status_outcome(
    episode: Episode,
    status: int,
    host: str,
    *,
    rate_limit_message: str,
    logger: logging.Logger = log,
) -> DownloadResult | Attempt | None:
    """What a media answer's status alone decides: None for a 200 (its body decides); a 429 is
    FAILED_RATE_LIMITED with ``rate_limit_message`` (a stop, and the cooldown); any other status
    is an :class:`Attempt` — ``unavailable`` for a denied one (403/404/410: the next candidate),
    else not (the server failing: no next mirror)."""
    if status == 429:
        logger.debug("episode %s: HTTP 429 from %s", episode.number, host)
        return DownloadResult(
            episode=episode, status=DownloadStatus.FAILED_RATE_LIMITED, message=rate_limit_message
        )
    if status != 200:
        logger.debug("episode %s: HTTP %s from %s", episode.number, status, host)
        return Attempt(f"HTTP {status} from {host}", status in DENIED_STATUSES)
    return None


def body_outcome(
    episode: Episode,
    options: DownloadOptions,
    target: Path,
    body: bytes,
    content_type: str,
    announced: int | None,
    host: str,
    *,
    expected_duration_s: int | None,
    write: Writer,
    logger: logging.Logger = log,
) -> DownloadResult | Attempt:
    """What a 200 media answer's body decides, in this order: a body shorter or longer than the
    ``announced`` identity ``Content-Length`` is a truncated transfer (an :class:`Attempt` that is
    ``incomplete``: no next mirror, nothing written, whatever ``options.verify`` says); a body that
    is no video an ``unavailable`` attempt (the next candidate); a body with encrypted tracks is
    FAILED_UNAVAILABLE with ``models.DRM_MESSAGE``, nothing written; otherwise it is written to
    ``target`` (``write``: a ``.part`` renamed over it) and, when ``options.verify``, verified
    against ``expected_duration_s`` — a failure quarantines it (``(short)`` with the short-served
    message when it is the whole file by size with a header that plays less, FAILED_UNAVAILABLE;
    else ``(incomplete)``, FAILED) —; else DONE (``saved <name> (<size> MiB)``)."""
    if announced is not None and announced != len(body):
        logger.debug(
            "episode %s: %d of %d announced bytes from %s",
            episode.number,
            len(body),
            announced,
            host,
        )
        return Attempt(
            f"truncated body ({len(body)} of {announced} bytes) from {host}", False, True
        )
    problem = body_problem(body, content_type)
    if problem is not None:
        logger.debug("episode %s: %s from %s", episode.number, problem, host)
        return Attempt(f"{problem} from {host}", True)
    encrypted = drm_problem_in(body)  # always, whatever options.verify says
    if encrypted is not None:
        # Every mirror and every fresh list serve the same encrypted file: no next URL, no
        # refresh, nothing written, no cover. DramaFetch never keeps encrypted media.
        logger.debug("episode %s: encrypted media from %s, not written", episode.number, host)
        return DownloadResult(
            episode=episode, status=DownloadStatus.FAILED_UNAVAILABLE, message=encrypted
        )
    write(target, body)
    if options.verify:
        failure = verify_video(target, expected_duration_s)
        if failure is not None:
            served = served_short(failure, len(body), episode.raw)
            if served is not None:
                note = quarantine_note(target, mark=SHORT_MARK)
                logger.debug("episode %s: %s (%s)", episode.number, served, note)
                return DownloadResult(
                    episode=episode,
                    status=DownloadStatus.FAILED_UNAVAILABLE,
                    message=f"{served} ({note})",
                )
            note = quarantine_note(target)
            logger.debug("episode %s: %s (%s)", episode.number, failure, note)
            return DownloadResult(
                episode=episode,
                status=DownloadStatus.FAILED,
                message=f"{INCOMPLETE_PREFIX}{failure} ({note})",
            )
    return DownloadResult(
        episode=episode,
        status=DownloadStatus.DONE,
        path=target,
        message=f"saved {target.name} ({len(body) / MIB:.1f} MiB)",
    )


def failure_of(episode: Episode, last: Attempt, unavailable_message: str) -> DownloadResult:
    """The result of an episode whose candidates all failed, after the last :class:`Attempt`:
    ``<unavailable_message> (<reason>)`` FAILED_UNAVAILABLE for a denied address or a non-video
    body, ``download looks incomplete or wrong: <reason>`` FAILED for a truncated transfer,
    ``download failed: <reason>`` FAILED otherwise."""
    if last.unavailable:
        return DownloadResult(
            episode=episode,
            status=DownloadStatus.FAILED_UNAVAILABLE,
            message=f"{unavailable_message} ({last.reason})",
        )
    if last.incomplete:
        return DownloadResult(
            episode=episode,
            status=DownloadStatus.FAILED,
            message=f"{INCOMPLETE_PREFIX}{last.reason}",
        )
    return DownloadResult(
        episode=episode, status=DownloadStatus.FAILED, message=f"download failed: {last.reason}"
    )


# -- the cover -----------------------------------------------------------------------------------


def cover_status_note(
    number: int, status: int, host: str, *, logger: logging.Logger = log
) -> str | None:
    """What a cover answer's status alone says: None for a 200; ``"; cover: HTTP 429 from
    <host>"`` (logged at WARNING: the video came through, the next video request will stop the run
    if the server is really limiting) or ``"; cover: HTTP <status> from <host>"``."""
    if status == 429:
        logger.warning(
            "episode %s: HTTP 429 for the cover from %s; the video came through, so the run "
            "goes on",
            number,
            host,
        )
        return f"; cover: HTTP 429 from {host}"
    if status != 200:
        logger.debug("episode %s: cover HTTP %s from %s", number, status, host)
        return f"; cover: HTTP {status} from {host}"
    return None


def cover_body_note(
    number: int,
    body: bytes,
    content_type: str,
    host: str,
    video: Path,
    options: DownloadOptions,
    *,
    max_bytes: int = MAX_COVER_BYTES,
    write: Writer,
    logger: logging.Logger = log,
) -> str:
    """What a 200 cover answer becomes: an image (``thumbnails.image_kind``, the bytes first, at
    least ``MIN_IMAGE_BYTES``) of at most ``max_bytes`` is kept (:func:`keep_cover`); otherwise
    ``"; cover: <problem> from <host>"`` or ``"; cover: too large, not kept"``."""
    kind = image_kind(body, content_type)
    if kind is None or len(body) < MIN_IMAGE_BYTES:
        problem = image_problem(body, content_type)
        logger.debug("episode %s: cover %s from %s", number, problem, host)
        return f"; cover: {problem} from {host}"
    if len(body) > max_bytes:
        size = format_size(len(body))
        logger.debug("episode %s: cover of %s from %s not kept", number, size, host)
        return "; cover: too large, not kept"
    return keep_cover(video, body, kind, options, write=write, logger=logger)


def keep_cover(
    video: Path,
    body: bytes,
    kind: str,
    options: DownloadOptions,
    *,
    write: Writer,
    logger: logging.Logger = log,
) -> str:
    """Embed the cover ``body`` (an image of ``kind``, see
    :func:`~dramafetch.thumbnails.image_kind`) into ``video`` and/or save it next to it as
    ``<stem>.<jpg|png|webp>``, per ``options.thumbnail``; the suffix for the DONE message.

    ``file`` saves the sidecar: ``" + cover file"``. ``embed`` and ``both`` call
    :func:`~dramafetch.thumbnails.embed_cover` (the video is copied, never edited in place):
    ``" + cover embedded"``, with ``both`` ``" + cover embedded + file"``. A WEBP cannot live in a
    ``covr`` atom and an embed that fails (:class:`~dramafetch.errors.ThumbnailError`: not an MP4,
    mutagen missing or failing) is no reason to lose the cover: it is saved as the sidecar instead,
    whatever the mode, and the message says ``"; cover: webp cannot be embedded; saved as file"``
    or ``"; cover: could not embed (<reason>); saved as file"``.
    """
    sidecar = video.with_suffix(extension_for(kind))
    if not options.embed_cover:
        write(sidecar, body)
        return " + cover file"
    if kind == "webp":
        write(sidecar, body)
        return "; cover: webp cannot be embedded; saved as file"
    try:
        embed_cover(video, body)
    except ThumbnailError as exc:
        logger.debug("cover of %s not embedded: %s", video.name, exc)
        write(sidecar, body)
        return f"; cover: could not embed ({exc}); saved as file"
    if options.keep_cover_file:
        write(sidecar, body)
        return " + cover embedded + file"
    return " + cover embedded"


def write_atomically(target: Path, body: bytes) -> None:
    """Write ``<target>.part`` and rename it over ``target``; nothing partial is left behind."""
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.with_name(target.name + ".part")
    try:
        part.write_bytes(body)
        part.replace(target)
    except BaseException:
        part.unlink(missing_ok=True)
        raise
