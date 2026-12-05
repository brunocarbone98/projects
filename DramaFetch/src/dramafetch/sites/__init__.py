"""The sites DramaFetch reads besides TikTok (5.1.0): DramaBox and NetShort, free episodes only.

The owner's decisions of 2026-12-04: free episodes only — what the site plays to an anonymous
visitor —, every rule of TikTok's (the pacing floors, the one cooldown, the integrity checks, the
names) applies to them, and nothing that unlocks, buys, decrypts, re-signs or guesses anything.
Each site is one pure adapter (:mod:`.dramabox`, :mod:`.netshort`: a :class:`~.base.Site`), the
shared rules live in :mod:`.base` (the gate, the refusal rule, the listing's assembly), the
network in :mod:`.net` (the standard library only) and :mod:`.discovery`; this module is the
registry. The Chrome extension's ``lib/sites/{index,dramabox,netshort}.js`` port it, parity-tested.
"""

from __future__ import annotations

import re

from dramafetch.models import TIKTOK_NAME, TIKTOK_SITE, SeriesRef, site_of
from dramafetch.sites import dramabox, netshort
from dramafetch.sites.base import Site

#: Every site DramaFetch reads besides TikTok, by key, in the order links are tried.
SITES: dict[str, Site] = {site.key: site for site in (dramabox.SITE, netshort.SITE)}

_SCHEMELESS_RE = re.compile(
    r"^(?:"
    + "|".join(
        re.escape(host) for site in SITES.values() for host in sorted(site.link_hosts, key=len)
    )
    + r")/",
    re.IGNORECASE,
)


def site_named(key: str) -> Site | None:
    """The site whose key is ``key`` (``dramabox``), None for TikTok and anything unknown."""
    return SITES.get(key)


def site_of_series(series_id: str) -> Site | None:
    """The site of a series id (``dramabox:42000026799``), None for TikTok's."""
    return SITES.get(site_of(series_id))


def source_name(series_id: str) -> str:
    """Whose list, whose refusal: ``TikTok`` for a TikTok series id, the site's name otherwise
    (``DramaBox``) — what the report lines and the warnings name (5.1.0)."""
    site = site_of_series(series_id)
    return site.name if site is not None else TIKTOK_NAME


def with_scheme(text: str) -> str:
    """``https://`` + ``text`` when it is a supported site's address pasted without its scheme
    (``www.dramabox.com/drama/…``), else ``text``."""
    return f"https://{text}" if _SCHEMELESS_RE.match(text) else text


def parse_site_url(text: str) -> SeriesRef | None:
    """The drama a supported site's link names (each site's ``parse_url``, in :data:`SITES`
    order), or None; an address pasted without its scheme is read with ``https://``. A bare id is
    never a site's: bare ids stay TikTok's (NetShort's 19-digit ids lie inside TikTok's range)."""
    candidate = with_scheme(text.strip())
    for site in SITES.values():
        ref = site.parse_url(candidate)
        if ref is not None:
            return ref
    return None


def site_link_problem(text: str) -> str | None:
    """What is wrong with an address on a supported site's host that names no drama DramaFetch
    can read (the site's home page, a search): ``Not a DramaBox drama link: '…'. Expected …``;
    None for any other text."""
    candidate = with_scheme(text.strip())
    match = re.match(r"^https?://([^/?#\s:]+)", candidate, re.IGNORECASE)
    if match is None:
        return None
    host = match.group(1).lower()
    for site in SITES.values():
        if host in site.link_hosts:
            shown = candidate[:120]
            return f"Not a {site.name} drama link: {shown!r}. Expected {site.link_example}."
    return None


def is_site_series(ref: SeriesRef) -> bool:
    """Whether a series is a supported site's (not TikTok's)."""
    return ref.site != TIKTOK_SITE


__all__ = [
    "SITES",
    "is_site_series",
    "parse_site_url",
    "site_link_problem",
    "site_named",
    "site_of_series",
    "source_name",
    "with_scheme",
]
