"""DramaFetch — download the short-drama episodes you can watch, a whole series at a time:
TikTok's, and (5.1.0) the free episodes of DramaBox and NetShort.

The package is split by responsibility: `urls` parses what the user pastes, `discovery` turns a
series into its episode list (TikTok's web app does this through `/api/drama/episode/item_list/`),
`catalog` holds the pure parsing and validation logic for those payloads, `downloader` hands each
episode to yt-dlp, `manifest` makes runs resumable, `cli` and `web` are the two front ends;
`sites` reads a DramaBox or NetShort drama (one page, the standard library only) and
`downloader_site` downloads its free episodes.
"""

__version__ = "5.1.0"
