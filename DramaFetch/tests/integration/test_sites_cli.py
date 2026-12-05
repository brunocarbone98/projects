"""5.1.0, DramaBox and NetShort end to end: the CLI (``cli.main``, in process) and the web UI
against the local fake sites server (``fake_sites.py``), which answers for every real origin of
both sites while each test maps them to it (the CLI's hidden ``--site-base-url``) — so the pages
carry the sites' REAL addresses and DramaFetch's gate meets them as in production, and nothing
ever reaches a real site.

What is proven: the free episodes are downloaded, named ``<Series name> - Episode NN`` in
``<Series name> [<site>-<id>]``, verified (3 s of ``tests/fixtures/tiny.mp4``) and given their
cover (DramaBox's JPEG embedded, NetShort's WebP kept as a file); a locked episode's page, video
and cover, a preview (``freeSource``), a subtitle and NetShort's ``/full-episodes/`` list are
NEVER requested; a stale address costs exactly one read of the episode's own page; a refusal (429,
a block page, Cloudflare's interstitial) stops the run with the 30-minute cooldown that keeps
every site waiting; a refused video address (403) is "not this address", never a cooldown; the
state keys, folders and manifests; no signed value in any output; no cookie, no Referer, a
Chrome user agent on every request.

``pytest -m integration``; no browser is needed (the site engine is the standard library's) but
for one scenario: the web page shown in a real Chromium, which must never ask a site for anything
(no cover of a site's episode is given to it).
"""

from __future__ import annotations

import http.client
import json
import random
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from dramafetch import cli
from dramafetch.cooldown import active_cooldown, read_cooldown
from dramafetch.manifest import read_manifest
from dramafetch.media import INCOMPLETE_PREFIX, verify_video
from dramafetch.models import DRM_MESSAGE, DiscoveryOptions, DownloadOptions
from dramafetch.thumbnails import extract_cover
from dramafetch.web.server import run_server

from .extension_harness import CHROMIUM
from .fake_sites import FAKE_SECRET, WEBP_COVER, FakeDrama, FakeSites
from .fake_tiktok import cover_bytes

pytestmark = pytest.mark.integration


def _argv(sites: FakeSites, out: Path, *refs: str, command: str = "download") -> list[str]:
    """``download`` (or ``info``) of ``refs`` against the fake, with no pacing (the floors are
    the defaults; tests may lower them, nothing else may)."""
    argv = [command, *refs, *sites.cli_args, "--page-delay", "0", "--out", str(out)]
    if command == "download":
        argv += ["--delay-min", "0", "--delay-max", "0", "--rest-every", "0"]
        argv += ["--rest-min", "0", "--rest-max", "0"]
    return argv


def _folder(drama: FakeDrama) -> str:
    return f"{drama.name} [{drama.site}-{drama.drama_id}]"


def _video(out: Path, drama: FakeDrama, number: int) -> Path:
    return out / _folder(drama) / f"{drama.name} - Episode {number:02d}.mp4"


def _assert_clean(sites: FakeSites, out: Path, *texts: str) -> None:
    """No signed value anywhere — files, manifests, the cooldown, what was printed —, and every
    request without a cookie or a Referer, under a Chrome user agent."""
    secret = FAKE_SECRET.encode()
    for path in out.rglob("*"):
        if path.is_file():
            assert secret not in path.read_bytes(), path
    for text in texts:
        assert FAKE_SECRET not in text
    cooldown = read_cooldown()
    assert cooldown is None or FAKE_SECRET not in cooldown.reason
    for request in sites.requests:
        assert not request.cookie and request.referer is None, request
        assert request.user_agent is not None and "Chrome/" in request.user_agent
        assert "HeadlessChrome" not in request.user_agent


# --------------------------------------------------------------------------- DramaBox


def test_the_owners_dramabox_link_downloads_its_free_episodes_named_verified_with_covers(
    tmp_path, capsys
):
    out = tmp_path / "out"
    with FakeSites() as sites:
        drama = sites.dramabox_owner
        assert cli.main(_argv(sites, out, drama.link)) == 0
        captured = capsys.readouterr()
        assert [r.kind for r in sites.pages] == ["drama-page"]  # ONE page lists the drama
        assert [(r.number, r.status) for r in sites.videos] == [(1, 200), (2, 200), (9, 200)]
        covers = sites.covers
        assert [r.number for r in covers] == [1, 2, 9]
        assert all(r.path.endswith(".mp4.jpg") for r in covers)  # the original, no @w=…&h=…
        assert sites.forbidden == []  # nothing about episodes 10, 11, 48
        _assert_clean(sites, out, captured.out, captured.err)
    for number in drama.free_numbers:
        video = _video(out, drama, number)
        assert verify_video(video, 3) is None
        assert extract_cover(video) == (cover_bytes(drama.episode(number).item_id), "image/jpeg")
    manifest = read_manifest(out / _folder(drama), "dramabox:42000026799")
    assert manifest is not None
    assert {n: e.status for n, e in manifest.entries.items()} == {
        1: "done",
        2: "done",
        9: "done",
        10: "skipped-locked",
        11: "skipped-locked",
        48: "skipped-locked",
    }
    assert (
        manifest.entries[10].message == "looks locked: unlock=false — watch it in the DramaBox app"
    )
    assert captured.out.rstrip().endswith(
        "incomplete: 3 of 48 — 3 locked (10, 11, 48); episodes 3-8, 12-47 missing from "
        "DramaBox's list"
    )  # the trimmed fixture lists 6 of DramaBox's 48
    assert "warning: DramaBox announces 48 episodes, 6 listed" in captured.err


def test_a_complete_drama_is_marked_complete_and_costs_nothing_the_next_time(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites() as sites:
        drama = sites.dramabox_complete
        assert cli.main(_argv(sites, out, drama.link)) == 0
        first = capsys.readouterr().out
        assert first.rstrip().endswith("complete: 3 of 5 (3 downloaded) — 2 locked (4, 5)")
        before = len(sites.requests)
        assert cli.main(_argv(sites, out, drama.link)) == 0
        second = capsys.readouterr().out
        assert len(sites.requests) == before  # not one request
    assert "complete, nothing to do: 3 episodes already on disk, 2 locked (4, 5)" in second
    assert "--recheck" not in second  # a site's locked episode is not had by unlocking it


@pytest.mark.parametrize("expiry", ["near", "expired"])
def test_a_stale_drama_page_costs_one_read_of_each_free_episodes_own_page(tmp_path, expiry):
    out = tmp_path / "out"
    with FakeSites(dramabox_list_expiry=expiry) as sites:
        drama = sites.dramabox_complete
        assert cli.main(_argv(sites, out, drama.link)) == 0
        reads = [r.number for r in sites.of_kind("episode-page")]
        assert reads == [1, 2, 3]  # each free episode's own page, once; never a locked one's
        assert [r.number for r in sites.videos] == [1, 2, 3]
        assert all(r.status == 200 for r in sites.videos)  # the stale address never requested
        assert sites.forbidden == []
    assert all(_video(out, drama, n).is_file() for n in (1, 2, 3))


def test_a_slugless_link_follows_the_sites_one_redirect(tmp_path):
    out = tmp_path / "out"
    with FakeSites() as sites:
        drama = sites.dramabox_complete
        link = f"https://www.dramabox.com/drama/{drama.drama_id}"
        assert cli.main(_argv(sites, out, link)) == 0
        assert [(r.kind, r.status) for r in sites.pages] == [
            ("drama-page", 301),
            ("drama-page", 200),
        ]


def test_a_redirect_to_another_origin_is_not_followed(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(redirect_off_site=True) as sites:
        link = f"https://www.dramabox.com/drama/{sites.dramabox_complete.drama_id}"
        assert cli.main(_argv(sites, out, link)) == 4
        assert "redirected to another site" in capsys.readouterr().err
        assert [(r.kind, r.status) for r in sites.requests] == [("drama-page", 301)]
    assert active_cooldown() is None


def test_a_refused_video_address_costs_one_fresh_read_and_never_a_cooldown(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(media_403_once=frozenset({("42000000017", 1)})) as sites:
        drama = sites.dramabox_complete
        assert cli.main(_argv(sites, out, drama.link)) == 0
        first = [r for r in sites.requests if r.number == 1 and r.kind != "cover"]
        assert [(r.kind, r.status) for r in first] == [
            ("video", 403),
            ("episode-page", 200),
            ("video", 200),
        ]
    assert active_cooldown() is None
    assert _video(out, drama, 1).is_file()


def test_a_video_address_refused_again_fails_the_episode_and_the_run_goes_on(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(media_403_always=frozenset({("42000000017", 2)})) as sites:
        drama = sites.dramabox_complete
        assert cli.main(_argv(sites, out, drama.link)) == 2
        captured = capsys.readouterr()
        second = [(r.kind, r.status) for r in sites.requests if r.number == 2]
        # the fresh read's address is a new one (each render signs afresh): asked once, refused
        assert second == [("video", 403), ("episode-page", 200), ("video", 403)]
        assert [r.number for r in sites.videos if r.status == 200] == [1, 3]
    assert "DramaBox did not serve the episode (HTTP 403 from hwvideoseo.dramaboxdb.com)" in (
        captured.out
    )
    assert active_cooldown() is None  # a media 403 is never a refusal of the site


def test_a_stale_addresss_one_read_is_also_its_fresh_read_a_refusal_then_fails_it(tmp_path, capsys):
    # every address of the drama page about to expire: one read of each free episode's own page;
    # episode 1's new address refused too, it fails with no second read (its one fresh read is
    # spent), and the run goes on
    out = tmp_path / "out"
    with FakeSites(
        dramabox_list_expiry="near", media_403_always=frozenset({("42000000017", 1)})
    ) as sites:
        drama = sites.dramabox_complete
        assert cli.main(_argv(sites, out, drama.link)) == 2
        first = [(r.kind, r.status) for r in sites.requests if r.number == 1]
        assert first == [("episode-page", 200), ("video", 403)]
        assert [(r.number, r.status) for r in sites.videos] == [(1, 403), (2, 200), (3, 200)]
        assert [r.number for r in sites.of_kind("episode-page")] == [1, 2, 3]
        _assert_clean(sites, out, *capsys.readouterr())
    assert active_cooldown() is None


def test_a_rate_limited_page_stops_with_the_cooldown_and_no_site_is_asked_again(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(rate_limit_pages=frozenset({"dramabox"})) as sites:
        assert cli.main(_argv(sites, out, sites.dramabox_complete.link)) == 5
        err = capsys.readouterr().err
        assert "DramaBox is rate-limiting this address (HTTP 429)" in err
        cooldown = active_cooldown()
        assert cooldown is not None and cooldown.site == "DramaBox"
        before = len(sites.requests)
        # the next run — of either site — is refused before a single request
        assert cli.main(_argv(sites, out, sites.netshort_complete.link)) == 5
        err = capsys.readouterr().err
        assert "error: DramaBox refused a request at" in err
        assert "before contacting any site again" in err
        assert len(sites.requests) == before == 1


@pytest.mark.parametrize(
    ("site", "status"), [("dramabox", 403), ("netshort", 403), ("netshort", 503), ("netshort", 200)]
)
def test_a_block_page_or_cloudflares_interstitial_is_a_stop_with_the_cooldown(
    tmp_path, capsys, site, status
):
    out = tmp_path / "out"
    with FakeSites(block_pages=frozenset({site}), block_status=status) as sites:
        drama = sites.dramabox_complete if site == "dramabox" else sites.netshort_complete
        assert cli.main(_argv(sites, out, drama.link)) == 4
        err = capsys.readouterr().err
        name = "DramaBox" if site == "dramabox" else "NetShort"
        assert f"{name} " in err and "DramaFetch never solves it" in err
        assert "--headful" not in err
        assert len(sites.requests) == 1
    cooldown = active_cooldown()
    assert cooldown is not None and cooldown.site == name


def test_a_cut_transfer_fails_the_episode_and_nothing_is_kept(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(truncate_media=frozenset({("42000000017", 1)})) as sites:
        drama = sites.dramabox_complete
        assert cli.main(_argv(sites, out, drama.link)) == 2
        captured = capsys.readouterr()
        assert [r.number for r in sites.videos] == [1, 2, 3]  # no second try of episode 1
    assert f"{INCOMPLETE_PREFIX}truncated body (" in captured.out
    assert not _video(out, drama, 1).exists()
    assert sorted(p.name for p in (out / _folder(drama)).glob("*.part")) == []


def test_an_encrypted_episode_is_refused_kept_nowhere_and_remembered(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(drm_media=frozenset({("42000000017", 2)})) as sites:
        drama = sites.dramabox_complete
        assert cli.main(_argv(sites, out, drama.link)) == 2
        assert DRM_MESSAGE in capsys.readouterr().out
        assert not _video(out, drama, 2).exists()
        videos = len(sites.videos)
        assert cli.main(_argv(sites, out, drama.link)) == 0  # the verdict is remembered
        assert len(sites.videos) == videos  # episode 2 is not asked for again
        assert "protected by DRM (found by an earlier run)" in capsys.readouterr().out


def test_include_locked_never_asks_a_site_for_a_locked_episode(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(locked_with_url=True) as sites:
        drama = sites.dramabox_complete
        argv = [*_argv(sites, out, drama.link), "--include-locked"]
        assert cli.main(argv) == 0
        assert sites.forbidden == []
        assert [r.number for r in sites.videos] == [1, 2, 3]
    assert "never asks DramaBox for a locked episode" in capsys.readouterr().out


def test_previews_subtitles_and_locked_addresses_are_never_requested(tmp_path):
    out = tmp_path / "out"
    traps = {
        "locked_with_url": True,
        "free_source": True,
        "subtitles": True,
        "dramabox_list_expiry": "expired",  # the episode pages (with their freeSource) are read
    }
    with FakeSites(**traps) as sites:
        for drama in (sites.dramabox_complete, sites.netshort_complete):
            assert cli.main(_argv(sites, out, drama.link)) == 0
        assert sites.forbidden == []
        assert sites.of_kind("episode-page") and sites.of_kind("player-page")


def test_engine_yt_dlp_with_a_sites_link_is_a_usage_error_before_any_request(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites() as sites:
        argv = [*_argv(sites, out, sites.netshort_complete.link), "--engine", "yt-dlp"]
        assert cli.main(argv) == 2
        assert sites.requests == []
    assert "NetShort has no yt-dlp extractor" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("link", "site"),
    [
        ("https://www.dramabox.com/drama/42000000017/..\\..\\server_api\\honey", "DramaBox"),
        ("https://www.dramabox.com/drama/42000000017/..%2F..%2Fserver_api%2Fhoney", "DramaBox"),
        ("https://www.dramabox.com/video/42000000017_../101_Episode-4", "DramaBox"),
        (
            "https://netshort.com/episode/x\\..\\..\\full-episodes\\fake-throttle-"
            "2100000000000000017",
            "NetShort",
        ),
    ],
)
def test_a_link_whose_name_would_lead_off_the_dramas_page_is_refused_before_any_request(
    tmp_path, capsys, link, site
):
    """A name in a link that would make the page read another path of the site — DramaBox's bot
    trap ``/server_api/honey``, a locked episode's page, NetShort's ``/full-episodes/`` list — is
    no drama link: a usage error, and not one request, even beside a good link."""
    out = tmp_path / "out"
    with FakeSites() as sites:
        assert cli.main(_argv(sites, out, sites.dramabox_complete.link, link)) == 2
        assert sites.requests == []
        assert sites.forbidden == []
    assert f"Not a {site} drama link" in capsys.readouterr().err


# --------------------------------------------------------------------------- NetShort


def test_the_owners_netshort_link_reads_the_player_page_and_each_free_episodes_own_page(
    tmp_path, capsys
):
    out = tmp_path / "out"
    with FakeSites() as sites:
        drama = sites.netshort_owner
        assert cli.main(_argv(sites, out, drama.link)) == 0
        captured = capsys.readouterr()
        pages = [(r.kind, r.number) for r in sites.pages]
        # the player page (episode 1's record with it), then episodes 2 and 9: one page each
        assert pages == [("player-page", 1), ("player-page", 2), ("player-page", 9)]
        assert sites.of_kind("full-episodes") == []  # the link's own list is never read
        assert [r.number for r in sites.videos] == [1, 2, 9]
        assert [r.number for r in sites.covers] == [1, 2, 9]
        assert sites.forbidden == []
        _assert_clean(sites, out, captured.out, captured.err)
    folder = out / _folder(drama)
    for number in drama.free_numbers:
        assert verify_video(_video(out, drama, number), 3) is None
        webp = folder / f"{drama.name} - Episode {number:02d}.webp"
        assert webp.read_bytes() == WEBP_COVER  # a WebP cannot be embedded: kept as a file
    assert captured.out.count("cover: webp cannot be embedded; saved as file") == 3
    manifest = read_manifest(folder, "netshort:2103011204422307841")
    assert manifest is not None and manifest.entries[52].status == "skipped-locked"


def test_a_stale_voucher_costs_one_more_read_of_the_episodes_own_page(tmp_path):
    out = tmp_path / "out"
    with FakeSites(netshort_stale_first=True) as sites:
        drama = sites.netshort_complete
        assert cli.main(_argv(sites, out, drama.link)) == 0
        assert [r.number for r in sites.pages] == [1, 1, 2, 2]
        assert [(r.number, r.status) for r in sites.videos] == [(1, 200), (2, 200)]


def test_a_refused_voucher_costs_one_fresh_read_on_top_of_the_read_the_episode_needs(
    tmp_path, capsys
):
    # episode 2's record is on its own page (the read it needs); its voucher refused (403), ONE
    # fresh read of that page brings a new one — never a cooldown
    out = tmp_path / "out"
    with FakeSites(media_403_once=frozenset({("2100000000000000017", 2)})) as sites:
        drama = sites.netshort_complete
        assert cli.main(_argv(sites, out, drama.link)) == 0
        second = [(r.kind, r.status) for r in sites.requests if r.number == 2 and r.kind != "cover"]
        assert second == [
            ("player-page", 200),
            ("video", 403),
            ("player-page", 200),
            ("video", 200),
        ]
        _assert_clean(sites, out, *capsys.readouterr())
    assert active_cooldown() is None
    assert verify_video(_video(out, drama, 2), 3) is None


def test_an_episodes_own_page_that_says_locked_wins_over_the_list(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(record_locked=frozenset({("2100000000000000017", 2)})) as sites:
        drama = sites.netshort_complete
        assert cli.main(_argv(sites, out, drama.link)) == 2
        assert [r.number for r in sites.videos] == [1]  # no video request for episode 2
    assert (
        "NetShort marks the episode locked in its own page (isLock=true; "
        "isAccessibleForFree=false)" in capsys.readouterr().out
    )


def test_a_delisted_drama_downloads_nothing_and_says_so(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites(delisted=True) as sites:
        assert cli.main(_argv(sites, out, sites.netshort_complete.link)) == 0
        assert sites.videos == [] and len(sites.pages) == 1
    err = capsys.readouterr().err
    assert "NetShort lists this drama as delisted: none of its episodes can be downloaded" in err


# --------------------------------------------------------------------------- info, dumps, batches


def test_info_shows_the_site_after_one_request(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites() as sites:
        assert cli.main(_argv(sites, out, sites.netshort_owner.link, command="info")) == 0
        captured = capsys.readouterr().out
        assert len(sites.requests) == 1
        assert (
            cli.main([*_argv(sites, out, sites.dramabox_owner.link, command="info"), "--json"]) == 0
        )
        data = json.loads(capsys.readouterr().out)
    assert captured.splitlines()[0] == (
        "Series: Full Throttle with My Rival [netshort:2103011204422307841] (NetShort) — 6 "
        "episodes listed (NetShort announces 52)"
    )
    assert (data["site"], data["series_id"]) == ("dramabox", "dramabox:42000026799")
    assert FAKE_SECRET not in json.dumps(data) and FAKE_SECRET not in captured


@pytest.mark.parametrize(
    ("drama", "kept"),
    [("dramabox_owner", "Expires="), ("netshort_owner", "auth_key=")],
)
def test_dump_raw_writes_what_was_read_without_a_signed_value(tmp_path, drama, kept):
    out, dump = tmp_path / "out", tmp_path / "raw"
    with FakeSites() as sites:
        argv = [
            *_argv(sites, out, getattr(sites, drama).link, command="info"),
            "--dump-raw",
            str(dump),
        ]
        assert cli.main(argv) == 0
    names = sorted(p.name for p in dump.iterdir())
    assert names == ["page.html", "page.json", "page_url.txt"]
    for path in dump.iterdir():
        assert FAKE_SECRET not in path.read_text(encoding="utf-8")
    # the address keeps what the first-hand fixtures keep: its expiry, never its signature
    assert kept in (dump / "page.json").read_text(encoding="utf-8")


def test_a_batch_of_both_sites_runs_one_series_after_the_other(tmp_path, capsys):
    out = tmp_path / "out"
    with FakeSites() as sites:
        first, second = sites.dramabox_complete, sites.netshort_complete
        assert cli.main(_argv(sites, out, first.link, second.link)) == 0
        captured = capsys.readouterr().out
        drama_ids = [r.drama_id for r in sites.requests]
        switch = drama_ids.index(second.drama_id)
        assert set(drama_ids[:switch]) == {first.drama_id}  # the first series whole, then the next
        assert set(drama_ids[switch:]) == {second.drama_id}
    assert "Batch: 2 series — 2 complete" in captured
    assert (out / _folder(first)).is_dir() and (out / _folder(second)).is_dir()


TIKTOK_LINK = "https://www.tiktok.com/shortdrama/episode/7699393770256782354/1"


def _malformed_cookies(tmp_path: Path) -> Path:
    """A cookies.txt yt-dlp would refuse — it would print its lines, values included."""
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n.tiktok.com\tTRUE\t/\n", encoding="utf-8")
    return cookies


def test_a_malformed_cookies_file_is_tiktoks_alone_a_sites_drama_downloads_in_any_batch(
    tmp_path, capsys
):
    """``--cookies`` is TikTok's: a file yt-dlp would refuse fails TikTok's drama before any
    request — and stops the batch's TikTok dramas, as before — but never a site's, which reads no
    cookie: alone, before or after TikTok's in a batch, a DramaBox drama downloads whole."""
    cookies = _malformed_cookies(tmp_path)
    texts: list[str] = []
    with FakeSites() as sites:
        drama = sites.dramabox_complete
        out = tmp_path / "alone"
        assert cli.main([*_argv(sites, out, drama.link), "--cookies", str(cookies)]) == 0
        assert _video(out, drama, 3).is_file()
        for name, order in (
            ("after", (TIKTOK_LINK, drama.link)),
            ("before", (drama.link, TIKTOK_LINK)),
        ):
            out = tmp_path / name
            assert cli.main([*_argv(sites, out, *order), "--cookies", str(cookies)]) == 2
            captured = capsys.readouterr()
            texts += [captured.out, captured.err]
            assert "cookies file cookies.txt has malformed lines" in captured.err
            assert "not started" not in captured.out, captured.out
            assert _video(out, drama, 3).is_file(), name
        assert sites.forbidden == []
        _assert_clean(sites, tmp_path, *texts)


# --------------------------------------------------------------------------- the web UI


@contextmanager
def _web(sites: FakeSites, out: Path, cookies: Path | None = None) -> Iterator[Any]:
    """``dramafetch serve`` on a free local port, every site origin mapped to the fake, no
    pacing (``--cookies cookies`` when given); shut down after the block."""
    server = run_server(
        "127.0.0.1",
        0,
        out,
        DiscoveryOptions(page_delay_s=0, site_base_urls=sites.origin_map, cookies_file=cookies),
        DownloadOptions(
            out_dir=Path("ignored"),
            delay_min_s=0,
            delay_max_s=0,
            rest_every=0,
            page_delay_s=0,
            site_base_urls=sites.origin_map,
            cookies_file=cookies,
        ),
        serve_forever=False,
    )
    server.jobs.sleep = lambda _seconds: None  # type: ignore[attr-defined]
    server.jobs.rng = random.Random(1)  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_the_web_ui_resolves_and_downloads_a_sites_drama(tmp_path):
    with FakeSites() as sites, _web(sites, tmp_path / "out") as server:
        drama = sites.dramabox_complete
        status, resolved = _post(server, "/api/resolve", {"url": drama.link})
        assert status == 200, resolved
        assert (resolved["site"], resolved["series_id"]) == ("dramabox", drama.series_id)
        assert [e["locked"] for e in resolved["episodes"]] == [False, False, False, True, True]
        # no cover address of a site reaches the page: its browser would load them all
        assert [e["cover_url"] for e in resolved["episodes"]] == [None] * 5
        status, job = _post(server, "/api/download", {"url": drama.link})
        assert status == 202, job
        snapshot = _wait_for(server, job["job_id"])
        assert snapshot["state"] == "done", snapshot
        assert [row["status"] for row in snapshot["results"]] == [
            "done",
            "done",
            "done",
            "skipped-locked",
            "skipped-locked",
        ]
        assert [r.kind for r in sites.pages] == ["drama-page"]  # resolve and download: one
        assert sites.forbidden == []
    assert _video(tmp_path / "out", drama, 3).is_file()


def test_the_web_downloads_a_sites_drama_whatever_tiktoks_cookies_file_says(tmp_path):
    """``dramafetch serve --cookies`` with a file yt-dlp would refuse: a DramaBox drama downloads
    whole, alone or queued behind a TikTok drama that the file fails before any request — whose
    stop cancels the batch's TikTok dramas, never a site's."""
    cookies = _malformed_cookies(tmp_path)
    with FakeSites() as sites, _web(sites, tmp_path / "out", cookies) as server:
        drama = sites.dramabox_complete
        status, job = _post(server, "/api/download", {"url": drama.link})
        assert status == 202, job
        snapshot = _wait_for(server, job["job_id"])
        assert snapshot["state"] == "done", snapshot
        assert [row["status"] for row in snapshot["results"]][:3] == ["done"] * 3
        status, batch = _post(
            server, "/api/batch", {"urls": [TIKTOK_LINK, sites.netshort_complete.link]}
        )
        assert status == 202, batch
        tiktok, netshort = (_wait_for(server, entry["job_id"]) for entry in batch["jobs"])
        assert tiktok["state"] == "error" and "malformed lines" in tiktok["error"], tiktok
        assert netshort["state"] == "done", netshort
        assert [row["status"] for row in netshort["results"]][:2] == ["done", "done"]
        assert sites.forbidden == []
        assert not any(request.cookie for request in sites.requests)


@pytest.mark.skipif(
    not CHROMIUM.is_file(), reason=f"no Chromium at {CHROMIUM} (set DRAMAFETCH_CHROMIUM)"
)
@pytest.mark.parametrize("which", ["dramabox_owner", "netshort_owner"])
def test_the_web_page_never_has_the_browser_ask_a_site_for_anything(tmp_path, which):
    """The web page in a real Chromium, which holds a cookie of each site's image hosts (a visit
    to the site): resolving a drama with locked episodes shows every row and has the browser ask
    the sites for nothing — no cover of a locked episode (nor of a free one: each is fetched once,
    after its video, into its file), so no cookie of theirs is sent. Every request off the local
    server is recorded and aborted: nothing reaches a real site."""
    from playwright.sync_api import Route, sync_playwright

    asked: list[str] = []
    with FakeSites() as sites, _web(sites, tmp_path / "out") as server:
        drama: FakeDrama = getattr(sites, which)
        own = f"http://127.0.0.1:{server.server_address[1]}/"

        def route(found: Route) -> None:
            if found.request.url.startswith(own):
                found.continue_()
            else:
                asked.append(found.request.url)
                found.abort()

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=str(CHROMIUM), headless=True)
            try:
                context = browser.new_context(viewport={"width": 1280, "height": 4000})
                context.add_cookies(
                    [
                        {
                            "name": "visit",
                            "value": "1",
                            "domain": host,
                            "path": "/",
                            "secure": True,
                            "sameSite": "None",
                        }
                        for host in (
                            "thwztvideo.dramaboxdb.com",
                            "thwztchapter.dramaboxdb.com",
                            "awscover.netshort.com",
                        )
                    ]
                )
                page = context.new_page()
                page.route("**/*", route)
                page.goto(own)
                page.fill("#url", drama.link)
                page.click("#resolve-btn")
                page.wait_for_selector("#episodes tbody tr")
                rows = page.locator("#episodes tbody tr")
                assert rows.count() == len(drama.episodes)
                assert page.locator("#episodes img").count() == 0
                page.wait_for_timeout(1000)  # what a lazy image would have asked by now
            finally:
                browser.close()
        assert [r.kind for r in sites.pages] == [
            "drama-page" if drama.site == "dramabox" else "player-page"
        ]
        assert sites.forbidden == []
    assert asked == []


def _post(server: Any, path: str, body: dict[str, Any]) -> tuple[int, Any]:
    connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
    try:
        connection.request(
            "POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"}
        )
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _wait_for(server: Any, job_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        connection = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=30)
        try:
            connection.request("GET", f"/api/jobs/{job_id}")
            snapshot: dict[str, Any] = json.loads(connection.getresponse().read())
        finally:
            connection.close()
        if snapshot.get("state") in ("done", "error", "cancelled"):
            return snapshot
        time.sleep(0.05)
    raise AssertionError("the job did not finish")
