"""Exception hierarchy. Every error a user can hit maps to one class and one exit code (see cli)."""


class DramaFetchError(Exception):
    """Base class; the message is always safe to print (never contains cookies or tokens)."""


class UnsupportedUrlError(DramaFetchError):
    """The pasted text is not a TikTok short-drama, series or video URL we know how to handle."""


class DiscoveryError(DramaFetchError):
    """The series could not be resolved into an episode list."""


class LoginRequiredError(DiscoveryError):
    """TikTok answered with its login page or with empty lists: a logged-in session is needed."""


class ChallengeError(DiscoveryError):
    """TikTok showed a captcha / 'verify you are human' page instead of the series."""


class RateLimitedError(DiscoveryError):
    """TikTok answered HTTP 429 while the series was being resolved: wait 30-60 minutes, do not
    retry with another strategy (every retry counts against the same address)."""


class SiteBlockedError(ChallengeError):
    """5.1.0: a site DramaFetch reads besides TikTok (``dramafetch.sites``) refused a page — HTTP
    403, a block page, a human check —: a stop and the cooldown, like TikTok's captcha. ``site``
    is the site's name (``DramaBox``), for the texts that say what to do."""

    def __init__(self, message: str, site: str) -> None:
        super().__init__(message)
        self.site = site


class SiteRateLimitedError(RateLimitedError):
    """5.1.0: a site DramaFetch reads besides TikTok answered HTTP 429 for a page: a stop and the
    cooldown. ``site`` is the site's name."""

    def __init__(self, message: str, site: str) -> None:
        super().__init__(message)
        self.site = site


class EpisodeDownloadError(DramaFetchError):
    """One episode could not be downloaded; carries a DownloadStatus-compatible `kind`."""

    def __init__(self, message: str, kind: str = "failed") -> None:
        super().__init__(message)
        self.kind = kind


class MediaError(DramaFetchError):
    """A saved video could not be read as an MP4 (``media.probe_video``). ``media.verify_video``
    turns it into a printable reason and the engines quarantine the file as ``(incomplete)``."""


class ThumbnailError(DramaFetchError):
    """The episode cover could not be embedded into its video: not an MP4 container, not a JPEG or
    PNG, too big, mutagen missing or failing. Never escapes an engine — the episode stays DONE and
    its message says what happened to the cover (the file is kept instead)."""
