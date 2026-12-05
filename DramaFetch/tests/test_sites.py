"""5.1.0, DramaBox and NetShort (free episodes only): the pure adapters (``dramafetch.sites``) over
the first-hand fixtures and the crafted ones (``tests/fixtures/sites/``, ``crafted.json``), THE
gate every media candidate passes, the refusal rule for a page, the redaction of ``--dump-raw``,
and the model helpers that keep a site's drama apart from TikTok's (``dramabox:<id>``,
``[dramabox-<id>]``). Pure: no network, no clock (``now`` is given)."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from dramafetch.catalog import NO_PLAY_ADDRESS, SKIP_NO_ID, SKIP_NO_NUMBER
from dramafetch.errors import DiscoveryError, UnsupportedUrlError
from dramafetch.models import (
    TIKTOK_SITE,
    Episode,
    SeriesRef,
    folder_tag,
    series_key,
    site_id_of,
    site_of,
    skips_locked,
)
from dramafetch.sites import (
    SITES,
    dramabox,
    netshort,
    parse_site_url,
    site_link_problem,
    site_of_series,
    source_name,
    with_scheme,
)
from dramafetch.sites.base import (
    EXPIRY_MARGIN_S,
    GATE_EXPIRED,
    GATE_EXPIRES_SOON,
    GATE_FOREIGN_HOST,
    GATE_LOCKED,
    GATE_NO_EXPIRY,
    GATE_NO_URL,
    GATE_NOT_HTTPS,
    GATE_NOT_OWN_RECORD,
    SOURCE_LIST,
    SOURCE_NONE,
    SOURCE_RECORD,
    EpisodeMedia,
    MediaCandidate,
    PageAnswer,
    check_media,
    count_of,
    endpoint_of,
    episode_title,
    https_on,
    id_text,
    locked_message,
    ms_seconds,
    query_value,
    redact_query,
    refusal,
    whole_seconds,
)
from dramafetch.sites.discovery import dump_page, redact_data, redact_text
from dramafetch.urls import parse_input

FIXTURES = Path(__file__).parent / "fixtures" / "sites"
CRAFTED = json.loads((FIXTURES / "crafted.json").read_text(encoding="utf-8"))
DB_LINK = "https://www.dramabox.com/es/drama/42000026799/The-Racer-I-Should-Hate"
NS_LINK = "https://netshort.com/full-episodes/full-throttle-with-my-rival-2103011204422307841"
DB_ID = "42000026799"
NS_ID = "2103011204422307841"
#: The drama page's addresses expire at 1796508000 (2026-12-05T22:00Z): 30 h after this.
DB_NOW = 1796400000
#: The episode-1 voucher expires at 1797511800, episode 2's at 1797406952.
NS_NOW = 1797000000
SITES_BY_KEY = {"dramabox": dramabox.SITE, "netshort": netshort.SITE}


def _page(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _ref(link: str) -> SeriesRef:
    ref = parse_site_url(link)
    assert ref is not None
    return ref


def _answer(site_key: str, ref: SeriesRef, name: str, status: int = 200) -> PageAnswer:
    return PageAnswer(status, SITES_BY_KEY[site_key].listing_url(ref), _page(name))


def _db_series(name: str = "dramabox/dramabox_drama_page.html", link: str = DB_LINK) -> Any:
    ref = _ref(link)
    return dramabox.parse_listing(ref, _answer("dramabox", ref, name))


def _ns_series(name: str = "netshort/episode_ep1.html") -> Any:
    ref = _ref(NS_LINK)
    return netshort.parse_listing(ref, _answer("netshort", ref, name))


def _numbers(series: Any, which: str) -> list[int]:
    if which == "free":
        return [e.number for e in series.episodes if e.access == "free"]
    if which == "guessed":
        return [e.number for e in series.episodes if e.guessed_lock]
    return [e.number for e in series.episodes if e.locked]


# --------------------------------------------------------------------------- series ids, folders


def test_a_site_drama_has_a_series_id_of_its_own_and_tiktoks_are_unchanged():
    assert series_key("dramabox", DB_ID) == "dramabox:42000026799"
    assert series_key(TIKTOK_SITE, "7699393770256782354") == "7699393770256782354"
    assert site_of("netshort:2103011204422307841") == "netshort"
    assert site_of("7699393770256782354") == TIKTOK_SITE
    assert site_id_of("netshort:2103011204422307841") == NS_ID
    assert site_id_of("7699393770256782354") == "7699393770256782354"
    # the folder: no colon (Windows), and a NetShort id never meets the same digits on TikTok
    assert folder_tag("dramabox:42000026799") == "dramabox-42000026799"
    assert folder_tag(NS_ID) == NS_ID != folder_tag(f"netshort:{NS_ID}")
    assert source_name("dramabox:1") == "DramaBox"
    assert source_name("netshort:1") == "NetShort"
    assert source_name("7699393770256782354") == "TikTok"
    assert site_of_series("7699393770256782354") is None


def test_no_site_episode_is_ever_asked_for_when_locked_include_locked_or_not():
    def episode(series_id: str, **kwargs: Any) -> Episode:
        return Episode(1, "1", "t", series_id, **kwargs)

    locked = episode("dramabox:1", access="locked", lock_hints=("unlock=false",))
    tiktok = episode("7699393770256782354", access="locked", lock_hints=("isLocked=True",))
    assert skips_locked(locked, include_locked=False) and skips_locked(locked, include_locked=True)
    assert skips_locked(tiktok, include_locked=False)
    assert not skips_locked(tiktok, include_locked=True)  # TikTok's --include-locked only asks
    assert not skips_locked(episode("dramabox:1"), include_locked=False)
    assert locked.site == "dramabox" and tiktok.site == TIKTOK_SITE


def test_the_sites_hosts_are_the_extensions_host_permissions():
    assert dramabox.SITE.host_permissions == (
        "https://www.dramabox.com/*",
        "https://hwvideoseo.dramaboxdb.com/*",
        "https://thwztvideo.dramaboxdb.com/*",
        "https://thwztchapter.dramaboxdb.com/*",
    )
    assert netshort.SITE.host_permissions == (
        "https://netshort.com/*",
        "https://cfcdn.netshort.com/*",
        "https://awscover.netshort.com/*",
    )
    assert list(SITES) == ["dramabox", "netshort"]
    assert {site.media_kind for site in SITES.values()} == {"mp4"}


# --------------------------------------------------------------------------- links


DBX = "dramabox:42000026799"
NSX = "netshort:2103011204422307841"
RACER = "The-Racer-I-Should-Hate"
DB_HOST = "https://www.dramabox.com"
DB_DB = "https://www.dramaboxdb.com"
THROTTLE = "full-throttle-with-my-rival"


@pytest.mark.parametrize(
    ("link", "series_id", "locale", "slug", "hint"),
    [
        (DB_LINK, DBX, "es", RACER, None),
        (f"https://dramabox.com/drama/42000026799/{RACER}/", DBX, "", RACER, None),
        ("www.dramabox.com/es/drama/42000026799", DBX, "es", "", None),
        ("https://www.dramabox.com/zhHans/drama/42000026799?utm=x#top", DBX, "zhHans", "", None),
        (f"{DB_HOST}/es/video/42000026799_{RACER}/701576084_Episode-9", DBX, "es", RACER, 9),
        (f"{DB_DB}/es/movie/42000026799/{RACER}", DBX, "es", "", None),
        (f"{DB_DB}/es/ep/42000026799_the-racer/701576076_Episode-1", DBX, "es", "", 1),
        (NS_LINK, NSX, "", THROTTLE, None),
        (f"{NS_LINK}/page/2", NSX, "", THROTTLE, None),
        (f"https://netshort.com/episode/{THROTTLE}-2103011204422307841-ep-2", NSX, "", THROTTLE, 2),
        (
            "web.netshort.com/es/episode/a-fondo-con-mi-enemigo-2103011204468445186",
            "netshort:2103011204468445186",
            "es",
            "a-fondo-con-mi-enemigo",
            None,
        ),
    ],
)  # fmt: skip
def test_a_sites_links_name_its_drama(link, series_id, locale, slug, hint):
    ref = parse_site_url(link)
    assert ref is not None
    assert (ref.series_id, ref.locale, ref.slug, ref.episode_hint) == (
        series_id,
        locale,
        slug,
        hint,
    )
    assert parse_input(link) == ref  # the CLI, the web and the extension read it the same way


@pytest.mark.parametrize(
    "text",
    [
        "2103011204422307841",  # a bare id stays TikTok's
        "42000026799",
        f"{DB_LINK} {NS_LINK}",  # two links on one line
        f"{DB_LINK},{NS_LINK}",
        f"{DB_LINK}?next=https://netshort.com/episode/x-2103011204422307841",  # hidden in a query
        f"{NS_LINK}#https://www.tiktok.com/shortdrama/episode/7699393770256782354/1",
        "https://www.dramabox.com/es/",  # no drama
        "https://www.dramabox.com/drama/The-Racer-I-Should-Hate",
        "https://netshort.com/full-episodes/full-throttle-with-my-rival-210301120442230784",  # 18
        "https://www.netshort.com/full-episodes/full-throttle-with-my-rival-2103011204422307841",
        "https://www.reelshort.com/movie/the-heirs-secret-6a631d4b7f6e39aad1061157",
        "https://www.goodshort.com/drama/31000636935",
        "https://www.moboreels.com/episode/shaking-up-the-family-1234",
        "https://dramabox.com.evil.example/drama/42000026799",
    ],
)
def test_no_other_text_is_a_site_drama(text):
    assert parse_site_url(text) is None


def test_a_bare_19_digit_id_stays_tiktoks():
    ref = parse_input(NS_ID)
    assert isinstance(ref, SeriesRef) and ref.series_id == NS_ID and ref.site == TIKTOK_SITE


def test_an_address_on_a_sites_host_that_names_no_drama_says_what_is_expected():
    with pytest.raises(UnsupportedUrlError, match=r"^Not a DramaBox drama link: .*Expected"):
        parse_input("https://www.dramabox.com/es/")
    with pytest.raises(UnsupportedUrlError, match=r"^Not a NetShort drama link: .*full-episodes"):
        parse_input("netshort.com/drama/romance")
    assert site_link_problem("https://example.com/drama/1") is None
    assert with_scheme("netshort.com/x") == "https://netshort.com/x"
    assert with_scheme("example.com/x") == "example.com/x"


#: Links whose drama name, put into the page address DramaFetch reads, would make that address
#: another path of the site: a browser reads ``\\`` as ``/`` and resolves the dot segments (``..``,
#: ``%2e%2e``, ``.%2E``), a server may decode ``%2F`` and ``%5C`` first — DramaBox's bot trap
#: ``/server_api/honey``, a locked episode's page, NetShort's ``/full-episodes/`` list.
LEAVING_LINKS = [
    "https://www.dramabox.com/drama/41000102010/..\\..\\server_api\\honey",
    "https://www.dramabox.com/drama/41000102010/..\\..\\video\\41000102010_X\\901576099_Episode-50",
    "https://www.dramabox.com/drama/41000102010/..",
    "https://www.dramabox.com/drama/41000102010/.",
    "https://www.dramabox.com/es/drama/41000102010/%2e%2e",
    "https://www.dramabox.com/drama/41000102010/.%2E",
    "https://www.dramabox.com/drama/41000102010/..%2F..%2Fserver_api%2Fhoney",
    "https://www.dramabox.com/drama/41000102010/..%5c..%5cserver_api%5choney",
    # the name `..` of an episode's link is a segment of its own in the drama page's address
    "https://www.dramabox.com/video/41000102010_../701576084_Episode-9",
    "https://www.dramaboxdb.com/movie/41000102010/..\\x",
    "https://netshort.com/episode/x\\..\\..\\full-episodes\\full-throttle-with-my-rival-"
    "2103011204422307841",
    "https://netshort.com/episode/x%2F..%2F..%2Ffull-episodes%2Fx-2103011204422307841",
    "https://netshort.com/es/episode/%2e%2e%2ffull-episodes%2fx-2103011204422307841-ep-2",
    # a name holding a C0 control (or DEL): a browser trims a C0 control from the end of an
    # address, so `..\x01` is `..` to Chrome — the drama page of `…/41000102010/..\x01` would be
    # the site's `/drama/`, of `…/es/drama/41000102010/..\x1b` its `/es/drama/`
    "https://www.dramabox.com/drama/41000102010/..\x01",
    "https://www.dramabox.com/drama/41000102010/..\x00",
    "https://www.dramabox.com/es/drama/41000102010/..\x1b",
    "https://www.dramabox.com/es/drama/41000102010/..\x08",
    "https://www.dramabox.com/drama/41000102010/.\x00",
    "https://www.dramabox.com/drama/41000102010/..\x7f",
    "https://www.dramabox.com/video/41000102010_..\x01/901576099_Episode-50",
    "https://netshort.com/episode/..\x01-2103011204422307841",
]


@pytest.mark.parametrize("link", LEAVING_LINKS)
def test_a_link_whose_name_would_lead_off_the_dramas_page_is_no_drama_link(link):
    assert parse_site_url(link) is None
    with pytest.raises(UnsupportedUrlError, match=r"^Not a (DramaBox|NetShort) drama link: "):
        parse_input(link)


@pytest.mark.parametrize(
    ("link", "slug"),
    [
        (f"{DB_HOST}/es/drama/42000036865/Prices-Fell-a-Millionfold-5000$-Made-Me-the-Richest-Man",
         "Prices-Fell-a-Millionfold-5000$-Made-Me-the-Richest-Man"),
        ("https://netshort.com/th/episode/เสนชยบรรจบรก-2103011204543942658", "เสนชยบรรจบรก"),
        ("https://netshort.com/ja/episode/%E5%AE%BF%E6%95%B5-2103011204481028098",
         "%E5%AE%BF%E6%95%B5"),
        (f"{DB_HOST}/drama/42000026799/a..b", "a..b"),
        (f"{DB_HOST}/drama/42000026799/.x", ".x"),
        (f"{DB_HOST}/drama/42000026799/x%20y", "x%20y"),
    ],
)  # fmt: skip
def test_the_sites_own_names_any_script_or_sign_stay_drama_links(link, slug):
    """Real names hold letters of any script (NetShort's editions), ``$`` (DramaBox's), escapes of
    letters: none is refused, and the page read is the drama's (the name as one segment)."""
    ref = parse_site_url(link)
    assert ref is not None and ref.slug == slug
    url = SITES[ref.site].listing_url(ref)
    assert url.endswith((f"/{slug}", f"/{slug}-{ref.site_id}"))


def test_the_listing_reads_the_one_page_the_rules_name():
    assert dramabox.listing_url(_ref(DB_LINK)) == DB_LINK
    assert (
        dramabox.listing_url(_ref("https://www.dramaboxdb.com/es/movie/42000026799/x"))
        == "https://www.dramabox.com/es/drama/42000026799"  # no dramaboxdb.com request
    )
    assert (
        dramabox.listing_url(_ref("https://dramabox.com/drama/42000026799"))
        == "https://www.dramabox.com/drama/42000026799"  # the apex's 301 is no same-origin one
    )
    # NetShort: the player page, never the /full-episodes/ list the link names
    assert netshort.listing_url(_ref(NS_LINK)) == (
        "https://netshort.com/episode/full-throttle-with-my-rival-2103011204422307841"
    )
    assert (
        netshort.listing_url(
            _ref(
                "https://web.netshort.com/es/episode/a-fondo-con-mi-enemigo-2103011204468445186-ep-3"
            )
        )
        == "https://netshort.com/es/episode/a-fondo-con-mi-enemigo-2103011204468445186"
    )


# --------------------------------------------------------------------------- DramaBox's listing


def test_dramabox_lists_the_owners_drama_from_its_page():
    series = _db_series()
    assert series.series_id == "dramabox:42000026799" and series.site == "dramabox"
    assert series.name == "The Racer I Should Hate"
    assert series.total_hint == 48
    assert _numbers(series, "free") == [1, 2, 9]
    assert _numbers(series, "locked") == [10, 11, 48]
    assert _numbers(series, "guessed") == []
    first, tenth = series.episode(1), series.episode(10)
    assert first.item_id == "701576076" and first.title == "Episode 1"
    assert first.duration_s == 150  # 149680 ms, half up
    assert first.lock_hints == () and tenth.lock_hints == ("unlock=false",)
    assert first.cover_url == (
        "https://thwztvideo.dramaboxdb.com/67/9x9/99x7/997x6/99762000024/701576076_1/"
        "701576076.mp4.jpg"  # the original JPEG: the @w=100&h=135 resize suffix is no access
    )
    assert first.page_url == (
        "https://www.dramabox.com/es/video/42000026799_The-Racer-I-Should-Hate/701576076_Episode-1"
    )
    assert first.series_name == "The Racer I Should Hate"
    # the trimmed fixture: 6 entries of DramaBox's 48
    assert series.items_received == 6
    assert series.missing_numbers == [*range(3, 9), *range(12, 48)]
    assert series.warnings == [
        "episodes 3-8 missing (gap)",
        "episodes 12-47 missing (gap)",
        "DramaBox announces 48 episodes, 6 listed",
        "3 episodes look locked",
    ]
    assert series.listing is not None
    assert series.listing.endpoint == DB_LINK and "?" not in series.listing.endpoint
    assert [page.kind for page in series.listing.pages] == ["embedded"]
    assert series.listing.pages[0].numbers == (1, 2, 9, 10, 11, 48)


@pytest.mark.parametrize(
    "name", ["dramabox/dramabox_drama_flags.json", "dramabox/dramabox_long_drama_flags.json"]
)
def test_a_whole_dramabox_list_is_counted_against_dramaboxs_own_count(name):
    """The two lists DramaBox served whole (48 and 74 entries, 9 free each), rebuilt into the
    drama page: every number listed, nothing missing, no count warning."""
    flags = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    template = _page("dramabox/dramabox_drama_page.html")
    match = re.search(r'(<script id="__NEXT_DATA__"[^>]*>)(.*?)(</script>)', template, re.S)
    assert match is not None
    data = json.loads(match.group(2))
    props = data["props"]["pageProps"]
    props["bookInfo"]["bookId"] = props["sourceBookId"] = flags["bookId"]
    props["bookInfo"]["chapterCount"] = flags["chapterCount"]
    expires = "Expires=1796508000&Signature=REDACTED&Key-Pair-Id=REDACTED"
    props["chapterList"] = [
        {
            "id": entry["id"],
            "index": entry["index"],
            "indexStr": entry["indexStr"],
            "unlock": entry["unlock"],
            **(
                {"mp4": f"https://hwvideoseo.dramaboxdb.com/x/{entry['id']}.mp4?{expires}"}
                if entry["has_mp4"]
                else {}
            ),
            "duration": entry["duration"],
        }
        for entry in flags["entries"]
    ]
    html = template[: match.start(2)] + json.dumps(data) + template[match.end(2) :]
    ref = _ref(f"https://www.dramabox.com/drama/{flags['bookId']}")
    series = dramabox.parse_listing(ref, PageAnswer(200, dramabox.listing_url(ref), html))
    total = flags["chapterCount"]
    assert len(series.episodes) == total == series.total_hint == series.items_received
    assert _numbers(series, "free") == list(range(1, 10))
    assert series.missing_numbers == []
    assert series.warnings == [f"{total - 9} episodes look locked"]


def test_the_drama_pages_dramabox_served_stale_list_the_same_drama():
    near = _db_series("dramabox/dramabox_drama_page_stale_near_expiry.html")
    assert _numbers(near, "free") == [1, 2, 9]
    expired = _db_series(
        "dramabox/dramabox_drama_page_stale_expired.html",
        "https://www.dramabox.com/es/drama/41000122697/Not-My-Plan-100-My-Husband-Material",
    )
    assert expired.name == "Not My Plan, 100% My Husband Material" and expired.total_hint == 74
    assert _numbers(expired, "free") == [1, 2, 9] and _numbers(expired, "locked") == [10, 11, 74]


def test_dramabox_refuses_a_page_that_is_not_the_drama_it_was_asked_for():
    with pytest.raises(DiscoveryError, match="another drama's"):
        _db_series(
            "dramabox/dramabox_drama_page_stale_expired.html"
        )  # book 41000122697 for the link's 42000026799
    with pytest.raises(DiscoveryError, match="another page than the drama's"):
        _db_series("dramabox/dramaboxdb_movie_page.html")  # never requested; refused if served
    with pytest.raises(DiscoveryError, match="another page than the drama's"):
        _db_series("dramabox/dramabox_episode_page.html")
    with pytest.raises(DiscoveryError, match="no episode list"):
        dramabox.parse_listing(_ref(DB_LINK), PageAnswer(200, DB_LINK, "<html>nothing</html>"))


# --------------------------------------------------------------------------- NetShort's listing


def test_netshort_lists_the_owners_drama_from_its_player_page_as_the_reference_reads_it():
    expected = json.loads(_page("netshort/expected.json"))["episode_ep1.html"]
    series = _ns_series()
    assert series.series_id == "netshort:2103011204422307841"
    assert series.name == expected["name"] == "Full Throttle with My Rival"
    assert series.total_hint == expected["declared_total"] == 52
    assert _numbers(series, "free") == expected["free_numbers"]
    assert _numbers(series, "locked") == expected["locked_numbers"]
    for episode, reference in zip(series.episodes, expected["episodes"], strict=True):
        assert episode.number == reference["number"]
        assert episode.item_id == reference["episode_id"]
        assert episode.cover_url == reference["cover"]
        assert episode.page_url == "https://netshort.com" + reference["page_path"]
    first = series.episode(1)
    assert first.duration_s == 234  # "234.382": only episode 1's record comes with this page
    assert first.raw is not None and first.raw["record"]["episodeNo"] == 1
    assert all(series.episode(n).raw["record"] is None for n in (2, 9, 10, 11, 52))
    assert series.episode(10).lock_hints == ("isLock=true",)
    assert series.items_received == 6
    assert series.warnings[-2:] == [
        "NetShort announces 52 episodes, 6 listed",
        "3 episodes look locked",
    ]


def test_netshort_takes_no_other_episodes_record_from_a_page_and_never_reads_its_full_list():
    # episode 2's own page read as the listing: its record is episode 2's, so episode 1 has none
    series = _ns_series("netshort/episode_ep2.html")
    assert _numbers(series, "free") == [1, 2, 9]
    assert all(episode.raw["record"] is None for episode in series.episodes)
    with pytest.raises(DiscoveryError, match="no episode list"):
        _ns_series("netshort/full_episodes_page1.html")  # 20 a page, no lock flag


@pytest.mark.parametrize(
    "item", [item for item in CRAFTED if "locked" in item["expect"]], ids=lambda i: i["file"]
)
def test_the_crafted_lists_decide_every_access_as_the_rules_say(item):
    site = SITES_BY_KEY[item["site"]]
    link = DB_LINK if item["site"] == "dramabox" else NS_LINK
    ref = _ref(link)
    series = site.parse_listing(ref, _answer(item["site"], ref, item["file"]))
    expect = item["expect"]
    assert _numbers(series, "free") == expect["free"]
    assert _numbers(series, "locked") == expect["locked"]
    assert _numbers(series, "guessed") == expect.get("guessed", [])
    if "items_received" in expect:
        assert series.items_received == expect["items_received"]
    if "own_pages" in expect:  # each free episode's own page, as the site writes its address
        own = [site.record_url(e) for e in series.episodes if e.access == "free"]
        assert own == expect["own_pages"]
    for episode in series.episodes:  # a locked episode is never a candidate, whatever it carries
        media = site.parse_episode(episode, None)
        if episode.locked:
            assert media.candidates == ()


def test_dramaboxs_oddities_are_said():
    series = _db_series("dramabox/crafted_oddities.html")
    assert series.warnings[:2] == [
        "DramaBox serves book 42000026799 for this link; its source book is 41000000001",
        "episode 2: DramaBox writes its number as 005",
    ]
    assert (
        "duplicate episode number 9: item 701579999 left out (listed later), item 701576084 kept"
        in series.warnings
    )
    assert "DramaBox listed 1 item DramaFetch could not read (no id)" in series.warnings
    assert "DramaBox listed 1 item DramaFetch could not read (no episode number)" in series.warnings
    assert [item.reason for item in series.skipped_items] == [SKIP_NO_NUMBER, SKIP_NO_ID]
    assert series.episode(9).item_id == "701576084"  # the first listed keeps the number


def test_the_guessed_locks_say_why():
    series = _db_series("dramabox/crafted_foreign_host_missing_flag.html")
    assert series.episode(1).lock_hints == ("play address not on hwvideoseo.dramaboxdb.com",)
    assert series.episode(2).lock_hints == ("play address not on hwvideoseo.dramaboxdb.com",)
    assert series.episode(9).lock_hints == ("unlock unknown",)
    flags = _ns_series("netshort/crafted_flags.html")
    assert flags.episode(1).lock_hints == ("isLock=true",) and not flags.episode(1).guessed_lock
    assert flags.episode(2).lock_hints == ("isLock unknown",) and flags.episode(2).guessed_lock


def test_a_delisted_netshort_drama_has_nothing_free_and_says_so():
    series = _ns_series("netshort/crafted_delisted.html")
    assert _numbers(series, "free") == []
    assert series.episode(1).lock_hints == ("isDelisted=true",)
    assert series.warnings[0] == (
        "NetShort lists this drama as delisted: none of its episodes can be downloaded"
    )


@pytest.mark.parametrize(
    "item", [item for item in CRAFTED if "error" in item["expect"]], ids=lambda i: i["file"]
)
def test_a_page_of_another_drama_is_refused(item):
    site = SITES_BY_KEY[item["site"]]
    ref = _ref(DB_LINK if item["site"] == "dramabox" else NS_LINK)
    assert ref.site_id == item["expect"]["link_id"]
    with pytest.raises(DiscoveryError, match=item["expect"]["error"]):
        site.parse_listing(ref, _answer(item["site"], ref, item["file"]))


def test_the_flight_data_is_read_as_json_rows_across_pushes_and_text_rows():
    rows = netshort.flight_rows(_page("netshort/episode_ep1.html"))
    ids = [row_id for row_id, _ in rows]
    assert "6" in ids and "37" in ids
    text = dict(rows)["55"]
    assert text.startswith('T{"@context"')  # the JSON-LD text row, its length in UTF-8 bytes
    # a row cut across pushes and a text row with characters outside ASCII
    payload = "é" * 3
    stream = f'0:["a"]\n1:T{len(payload.encode()):x},{payload}2:{{"k":1}}\n'
    pushes = "".join(
        f"<script>self.__next_f.push({json.dumps([1, part])})</script>"
        for part in (stream[:5], stream[5:12], stream[12:])
    )
    assert netshort.flight_rows(pushes) == [("0", '["a"]'), ("1", "T" + payload), ("2", '{"k":1}')]
    assert netshort.json_rows(pushes) == [["a"], {"k": 1}]
    # nothing is ever run: an expression is not JSON
    assert netshort.flight_rows("<script>self.__next_f.push([1, alert(1)])</script>") == []


# -------------------------------------------------------------------------- an episode's own record


def test_dramabox_takes_a_free_episodes_address_from_its_list_entry_then_from_its_own_page():
    series = _db_series()
    first = series.episode(1)
    listed = dramabox.parse_episode(first, None)
    assert listed.source == SOURCE_LIST and listed.access == "free"
    (candidate,) = listed.candidates
    assert candidate.expires_at == 1796508000
    assert (candidate.record_id, candidate.record_number) == ("701576076", 1)
    page = PageAnswer(200, first.page_url, _page("dramabox/dramabox_episode_page.html"))
    own = dramabox.parse_episode(first, page)
    assert own.source == SOURCE_RECORD and own.problem is None
    assert [c.url for c in own.candidates] == [candidate.url]
    # the page is episode 1's: for episode 2 it is no record at all
    other = dramabox.parse_episode(series.episode(2), page)
    assert (
        other.problem == "DramaBox's page for episode 2 is another one's" and not other.candidates
    )
    locked = dramabox.parse_episode(
        first, PageAnswer(200, first.page_url, _page("dramabox/crafted_episode_page_locked.html"))
    )
    assert locked.access == "locked" and locked.hints == ("unlock=false",) and not locked.candidates


def test_netshort_takes_an_episodes_voucher_from_its_own_page_only():
    series = _ns_series()
    first, second = series.episode(1), series.episode(2)
    listed = netshort.parse_episode(first, None)  # the player page carried episode 1's record
    (voucher,) = listed.candidates
    assert voucher.expires_at == 1797511800 and voucher.record_number == 1
    assert netshort.parse_episode(second, None) == EpisodeMedia(
        access="free", cover_url=second.cover_url, source=SOURCE_NONE
    )
    page = PageAnswer(200, second.page_url, _page("netshort/episode_ep2.html"))
    own = netshort.parse_episode(second, page)
    (candidate,) = own.candidates
    assert candidate.expires_at == 1797406952
    assert (candidate.record_id, candidate.record_number) == ("2105841006964252676", 2)
    assert own.duration_s == 154 and own.source == SOURCE_RECORD
    # episode 2's page is no record of episode 9
    assert netshort.parse_episode(series.episode(9), page).problem == (
        "NetShort's page for episode 9 is another one's"
    )


def test_a_neighbours_record_is_never_an_episodes_own():
    series = _ns_series("netshort/crafted_neighbour_record.html")
    first = series.episode(1)
    assert first.raw["record"] is None  # its id is episode 2's: no record for episode 1
    check = check_media(netshort.SITE, first, netshort.parse_episode(first, None), NS_NOW)
    assert (check.urls, check.reason, check.refresh) == ((), GATE_NO_URL, True)


def _ns_page_with(name: str, old: str, new: str) -> str:
    """A NetShort fixture page with ``old`` (as its flight data writes it) made ``new``."""
    page = _page(name)
    assert old in page, old
    return page.replace(old, new)


def test_each_identity_and_flag_check_holds_on_its_own():
    """Every check of a record's identity and of a lock flag decides by itself (each would be
    missed by a change made the same way in both front ends): a lock flag that is no bool is a
    guessed lock; another drama's chunk list is never this one's; a page whose
    ``initialPlayEpisodeIndex`` names the episode but whose record is another episode's, or whose
    record is the episode's own but whose ``initialPlayEpisodeIndex`` names another, gives no
    record."""
    mp4 = "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=s"
    for unlock in (1, "true", "True", [True], {"x": True}):
        assert dramabox.entry_access({"unlock": unlock, "mp4": mp4}) == (
            "locked",
            ("unlock unknown",),
            True,
        )
    assert dramabox.entry_access({"unlock": True, "mp4": mp4})[0] == "free"
    # another drama's chunk list, which locks episode 1, is no flag of this drama's
    other = json.dumps(
        [
            1,
            '99:{"shortPlayId":"2100000000000000099","episodeChunkList":[{"name":"1 - 30",'
            '"data":[{"episodeNo":1,"isLock":true}]}]}\n',
        ]
    )
    page = _page("netshort/episode_ep1.html").replace(
        "</body>", f"<script>self.__next_f.push({other})</script></body>"
    )
    ref = _ref(NS_LINK)
    series = netshort.parse_listing(ref, PageAnswer(200, netshort.listing_url(ref), page))
    assert series.episode(1).access == "free"
    second = _ns_series().episode(2)
    # episode 1's record on a page that says it plays episode 2
    page = _ns_page_with(
        "netshort/episode_ep1.html",
        '\\"initialPlayEpisodeIndex\\":1',
        '\\"initialPlayEpisodeIndex\\":2',
    )
    media = netshort.parse_episode(second, PageAnswer(200, second.page_url, page))
    assert (media.problem, media.candidates) == (
        "NetShort's page for episode 2 is another one's",
        (),
    )
    # episode 2's own record on a page that says it plays episode 3
    page = _ns_page_with(
        "netshort/episode_ep2.html",
        '\\"initialPlayEpisodeIndex\\":2',
        '\\"initialPlayEpisodeIndex\\":3',
    )
    media = netshort.parse_episode(second, PageAnswer(200, second.page_url, page))
    assert (media.problem, media.candidates) == (
        "NetShort's page for episode 2 is another one's",
        (),
    )
    own = netshort.parse_episode(
        second, PageAnswer(200, second.page_url, _page("netshort/episode_ep2.html"))
    )
    assert own.problem is None and len(own.candidates) == 1  # the same page as served: its record


# --------------------------------------------------------------------------- the gate


def _free_episode(series_id: str = "dramabox:42000026799") -> Episode:
    return Episode(3, "701576078", "Episode 3", series_id, access="free")


def _media(url: str, *, expires: int | None = DB_NOW + 3600, **kwargs: Any) -> EpisodeMedia:
    record_id = kwargs.pop("record_id", "701576078")
    record_number = kwargs.pop("record_number", 3)
    candidate = MediaCandidate(url, expires, record_id, record_number)
    return EpisodeMedia(access="free", candidates=(candidate,), **kwargs)


CDN = "hwvideoseo.dramaboxdb.com"
VIDEO = f"https://{CDN}/1/701576078.mp4?Expires=1&Signature=s&Key-Pair-Id=k"
SOON = DB_NOW + EXPIRY_MARGIN_S - 1


@pytest.mark.parametrize(
    ("media", "reason", "refresh"),
    [
        (_media(VIDEO), None, False),
        (_media(VIDEO.replace("https", "http")), GATE_NOT_HTTPS, False),
        (_media(VIDEO.replace(CDN, "evil.example")), GATE_FOREIGN_HOST, False),
        (_media(VIDEO.replace(CDN, f"{CDN}:8443")), GATE_FOREIGN_HOST, False),
        (_media(VIDEO.replace("https://", "https://user@")), GATE_FOREIGN_HOST, False),
        (_media(VIDEO, record_id="701576077"), GATE_NOT_OWN_RECORD, False),  # a neighbour's
        (_media(VIDEO, record_number=2), GATE_NOT_OWN_RECORD, False),
        (_media(VIDEO, expires=None), GATE_NO_EXPIRY, True),
        (_media(VIDEO, expires=None, source=SOURCE_RECORD), GATE_NO_EXPIRY, False),
        (_media(VIDEO, expires=DB_NOW), GATE_EXPIRED, True),
        (_media(VIDEO, expires=SOON), GATE_EXPIRES_SOON, True),
        (_media(VIDEO, expires=SOON, source=SOURCE_RECORD), GATE_EXPIRES_SOON, True),
        (_media(VIDEO, expires=DB_NOW + EXPIRY_MARGIN_S), None, False),
        (EpisodeMedia(access="free", source=SOURCE_LIST), GATE_NO_URL, True),
        (EpisodeMedia(access="free", source=SOURCE_RECORD), GATE_NO_URL, False),
        (replace(_media(VIDEO), access="locked"), GATE_LOCKED, False),  # a lock in the record wins
        (replace(_media(VIDEO), problem="not its own"), "not its own", False),
    ],
)  # fmt: skip
def test_the_gate_lets_through_only_a_fresh_https_address_of_the_episodes_own_record(
    media, reason, refresh
):
    check = check_media(dramabox.SITE, _free_episode(), media, DB_NOW)
    assert check.reason == reason and check.refresh == refresh
    assert check.urls == ((media.candidates[0].url,) if reason is None else ())


def test_a_lock_in_the_list_wins_over_an_address_the_record_gives():
    locked = replace(_free_episode(), access="locked", lock_hints=("unlock=false",))
    assert check_media(dramabox.SITE, locked, _media(VIDEO), DB_NOW).reason == GATE_LOCKED


def test_the_gate_keeps_the_order_and_skips_what_it_refuses():
    first = MediaCandidate(VIDEO.replace("https", "http"), DB_NOW + 3600, "701576078", 3)
    second = MediaCandidate(VIDEO, DB_NOW + 3600, "701576078", 3)
    media = EpisodeMedia(access="free", candidates=(first, second, second))
    assert check_media(dramabox.SITE, _free_episode(), media, DB_NOW).urls == (VIDEO,)
    netshort_video = "https://cfcdn.netshort.com/x?auth_key=1-a-0-b"
    assert check_media(
        netshort.SITE, _free_episode("netshort:1"), _media(netshort_video), DB_NOW
    ).urls == (netshort_video,)
    # a DramaBox address is no NetShort one, and the other way round
    assert check_media(
        netshort.SITE, _free_episode("netshort:1"), _media(VIDEO), DB_NOW
    ).reason == (GATE_FOREIGN_HOST)


@pytest.mark.parametrize(
    "item", [item for item in CRAFTED if "gate" in item["expect"]], ids=lambda i: i["file"]
)
def test_the_crafted_records_meet_the_gate_as_the_index_says(item):
    site = SITES_BY_KEY[item["site"]]
    ref = _ref(DB_LINK if item["site"] == "dramabox" else NS_LINK)
    now = DB_NOW if item["site"] == "dramabox" else NS_NOW
    if "episode_page" in item["file"]:
        series = _db_series()
        episode = series.episode(item["expect"]["episode"])
        media = site.parse_episode(episode, PageAnswer(200, episode.page_url, _page(item["file"])))
    else:
        series = site.parse_listing(ref, _answer(item["site"], ref, item["file"]))
        episode = series.episode(item["expect"]["episode"])
        media = site.parse_episode(episode, None)
    check = check_media(site, episode, media, now)
    assert check.urls == ()
    assert (check.reason, check.refresh) == (item["expect"]["gate"], item["expect"]["refresh"])


# --------------------------------------------------------------------------- refusals


@pytest.mark.parametrize(
    ("site_key", "status", "text", "rate_limited"),
    [
        ("dramabox", 429, "", True),
        ("netshort", 429, "", True),
        ("dramabox", 403, "", False),
        ("netshort", 403, "", False),
        ("netshort", 503, "", False),
        ("dramabox", 200, _page("dramabox/crafted_block_page.html"), False),
        ("dramabox", 405, "<html>AwsWafIntegration captcha</html>", False),
        ("netshort", 200, _page("netshort/crafted_interstitial.html"), False),
        ("netshort", 503, _page("netshort/crafted_interstitial.html"), False),
    ],
)
def test_a_refusal_is_a_stop(site_key, status, text, rate_limited):
    found = refusal(SITES_BY_KEY[site_key], PageAnswer(status, "https://x/", text))
    assert found is not None and found.rate_limited is rate_limited
    name = SITES_BY_KEY[site_key].name
    assert found.message.startswith(name) and "30-60 minutes" in found.message


@pytest.mark.parametrize(
    ("site_key", "name"),
    [
        ("dramabox", "dramabox/dramabox_drama_page.html"),
        ("dramabox", "dramabox/dramabox_episode_page.html"),
        ("netshort", "netshort/episode_ep1.html"),  # carries Cloudflare's passive script
        ("netshort", "netshort/episode_ep2.html"),
        ("netshort", "netshort/full_episodes_page1.html"),  # GRECAPTCHA consent text: no marker
    ],
)
def test_an_ordinary_page_is_no_refusal(site_key, name):
    text = _page(name)
    assert refusal(SITES_BY_KEY[site_key], PageAnswer(200, "https://x/", text)) is None
    if site_key == "netshort":
        assert "challenge-platform" in text


def test_a_marker_in_a_page_that_holds_the_drama_is_no_refusal():
    page = _page("dramabox/dramabox_drama_page.html").replace(
        "At university", "A captcha. Request blocked. At university"
    )
    assert refusal(dramabox.SITE, PageAnswer(200, DB_LINK, page)) is None
    assert refusal(dramabox.SITE, PageAnswer(404, DB_LINK, "not found")) is None  # not a refusal


# ------------------------------------------------------------------------- redaction, small readers


def test_dump_raw_keeps_no_signed_value():
    dramabox_url = (
        "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=S3CR3T"
        "&Key-Pair-Id=K3Y"
    )
    assert dramabox.redact_url(dramabox_url) == (
        "https://hwvideoseo.dramaboxdb.com/1/2.mp4?Expires=1796508000&Signature=REDACTED"
        "&Key-Pair-Id=REDACTED"
    )
    voucher = (
        "https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-S3CR3T-0-H4SH&br=947&eid=E1D"
        "&mime_type=video_mp4&new=N3W#frag"
    )
    assert netshort.redact_url(voucher) == (
        "https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-REDACTED&br=947&eid=REDACTED"
        "&mime_type=video_mp4&new=REDACTED#REDACTED"
    )
    assert redact_query("https://h/p?x=1&y=&z", ()) == "https://h/p?x=REDACTED&y=&z"
    # a page's text: every signed value inside Next's escaped strings (\u0026), &amp;, plain &
    # and Cloudflare's per-request tokens, as the first-hand fixtures were redacted
    for site, name in (
        (dramabox.SITE, "dramabox/dramabox_episode_page.html"),
        (netshort.SITE, "netshort/episode_ep1.html"),
    ):
        secret = _page(name).replace("REDACTED", "S3CR3T")
        cleaned = redact_text(site, secret)
        assert "S3CR3T" not in cleaned
        assert "var u='/cdn-cgi/" in cleaned or site is dramabox.SITE  # a plain path stays
    assert "auth_key=1797511800-REDACTED" in redact_text(
        netshort.SITE, _page("netshort/episode_ep1.html")
    )
    page = _page("dramabox/dramabox_drama_page.html")
    assert "Expires=1796508000" in redact_text(dramabox.SITE, page)  # the expiry is kept
    # an address's own rule, beyond the signed keys: a media address keeps its site's public keys
    # only (a new key is REDACTED), any other address nothing
    assert redact_text(netshort.SITE, "https://cfcdn.netshort.com/o?a=0&new=N3W&br=947") == (
        "https://cfcdn.netshort.com/o?a=0&new=REDACTED&br=947"
    )
    assert redact_text(dramabox.SITE, "x https://h/p?q=1&amp;w=2 y") == (
        "x https://h/p?q=REDACTED&amp;w=REDACTED y"
    )
    data = {
        "mp4": dramabox_url,
        "freeSource": "https://hwvideoseo.dramaboxdb.com/free/2.mp4?Expires=1&Signature=S3CR3T",
        "token": "S3CR3T",
        "list": [{"m3u8Url": "https://hwzthls.dramaboxdb.com/x.m3u8?Expires=1&Signature=S3CR3T"}],
    }
    cleaned_data = json.dumps(redact_data(dramabox.SITE, data))
    assert "S3CR3T" not in cleaned_data and "Expires=1796508000" in cleaned_data


#: A separator in each spelling the redaction lists (``discovery._SEPARATOR``) — `;` (which also
#: ends an HTML entity: `&#38;`, `&#x26;`), JSON's
#: `\u003f`, JavaScript's `\x26`, percent-encoded once or twice (`%3B`, `%2526`) — and `=` the same
#: ways (`\u003d`, `&#61;`, `%253D`): the value of a signed key after it is blanked all the same.
SEPARATOR_SPELLINGS = [
    '<a href="https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800;Signature=S3CR3T;'
    'Key-Pair-Id=K3Y">',
    '"https://hwvideoseo.dramaboxdb.com/67/x.mp4\\u003fSignature=S3CR3T\\u0026Key-Pair-Id=K3Y'
    '\\u0026Expires=1797511800"',
    "see https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800&#38;Signature=S3CR3T"
    "&#x26;Key-Pair-Id=K3Y",
    "x.mp4\\x3fSignature=S3CR3T\\x26Key-Pair-Id=K3Y x%3BSignature%3DS3CR3T "
    "x%2526Key-Pair-Id%253DK3Y",
    "x?Signature\\u003dS3CR3T&Key-Pair-Id&#61;K3Y&Policy&#x3D;S3CR3T&sig\\x3dS3CR3T",
]


@pytest.mark.parametrize("text", SEPARATOR_SPELLINGS)
def test_a_signed_value_is_blanked_after_a_separator_in_each_listed_spelling(text):
    """No spelling of a query separator or of `=` the redaction lists (``_SEPARATOR``,
    ``_EQUALS``) lets a signed value through: in a page's text
    (``page.html``) and in a string of its data (``page.json``, the extension's report)."""
    for site in (dramabox.SITE, netshort.SITE):
        for cleaned in (redact_text(site, text), json.dumps(redact_data(site, {"v": text}))):
            assert "S3CR3T" not in cleaned and "K3Y" not in cleaned, cleaned


@pytest.mark.parametrize(
    "value",
    [
        "https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800;Signature=S3CR3T",
        "https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800%26Signature%3DS3CR3T",
        "see https://hwvideoseo.dramaboxdb.com/67/x.mp4?Expires=1797511800&#38;Signature=S3CR3T",
        "https://cfcdn.netshort.com/o?a=0&br=947;eid=S3CR3T",
    ],
)
def test_a_media_address_keeps_its_public_values_and_never_a_signed_one_inside_them(value):
    """The media rule keeps a public value whole (DramaBox's ``Expires``, NetShort's ``br``): a
    signed key written inside it — after `;`, `%26` or `&#38;` — is blanked all the same."""
    site = netshort.SITE if "netshort" in value else dramabox.SITE
    kept = redact_data(site, {"mp4": value})["mp4"]
    assert "S3CR3T" not in kept, kept
    assert "Expires=1797511800" in kept or "br=947" in kept, kept


@pytest.mark.parametrize(
    "value",
    ["https://h/p?x%26Signature%3DS3CR3T", "https://h/p?Expires%3D1%26Signature%3DS3CR3T"],
)
def test_an_address_off_the_video_host_never_keeps_a_signed_value_written_inside_its_query(value):
    """An address that is no site's media has every query value blanked; a signed key written
    inside its query with no plain `=` of its own — an address written in another one's query —
    is blanked all the same, by the redaction that follows the address rule."""
    for site in (dramabox.SITE, netshort.SITE):
        kept = redact_data(site, {"v": value})["v"]
        assert "S3CR3T" not in kept, kept
        assert kept.startswith("https://h/p?"), kept


SIGNED_TAIL = "/67/x.mp4?Expires=1797511800&Signature=S3CR3T&Key-Pair-Id=K3Y"


@pytest.mark.parametrize(
    "text",
    [
        # Next's JSON with its slashes escaped
        '{"u":"https:\\/\\/hwvideoseo.dramaboxdb.com\\/67\\/x.mp4?Expires=1797511800'
        '\\u0026Signature=S3CR3T\\u0026Key-Pair-Id=K3Y"}',
        f'<a href="HTTPS://hwvideoseo.dramaboxdb.com{SIGNED_TAIL}">',
        f'<video src="//hwvideoseo.dramaboxdb.com{SIGNED_TAIL}">',
        f'<video src="Https://hwvideoseo.dramaboxdb.com{SIGNED_TAIL.replace("&", "&amp;")}">',
        # an address inside another one's query, percent-encoded (an image proxy's `url=`)
        '<img src="/_next/image?url=https%3A%2F%2Fhwvideoseo.dramaboxdb.com%2F67%2Fx.mp4%3F'
        'Expires%3D1797511800%26Signature%3DS3CR3T%26Key-Pair-Id%3DK3Y&w=64">',
        # a query with no address before it, its keys in any case
        "Expires=1797511800&signature=S3CR3T&KEY-PAIR-ID=K3Y&Policy=S3CR3T",
        "?a=0&auth_key=1797511800-S3CR3T-0-H4SH&eid=S3CR3T&l=S3CR3T&rc=S3CR3T&br=947",
        "Signature=S3CR3T",
    ],
)
def test_the_dump_redacts_a_signed_value_whatever_the_addresss_spelling(text):
    """The redaction fails closed: a signed value is blanked wherever its key follows a query
    separator (``?``, ``&``, ``&amp;``, ``\\u0026``, ``%3F``, ``%26``), whatever the scheme's case,
    the slashes' escaping or the address around it — and an address in any such spelling keeps
    what its site's rule keeps."""
    for site in (dramabox.SITE, netshort.SITE):
        cleaned = redact_text(site, text)
        assert "S3CR3T" not in cleaned and "K3Y" not in cleaned and "H4SH" not in cleaned, cleaned
    if "x.mp4?Expires" in text:  # an address DramaBox's rule reads: its expiry is kept
        assert "Expires=1797511800" in redact_text(dramabox.SITE, text)
    if "auth_key" in text:
        assert "auth_key=1797511800-REDACTED" in redact_text(netshort.SITE, text)
        assert "br=947" in redact_text(netshort.SITE, text)


@pytest.mark.parametrize(
    "value",
    [
        f"HTTPS://hwvideoseo.dramaboxdb.com{SIGNED_TAIL}",
        f" https://hwvideoseo.dramaboxdb.com{SIGNED_TAIL}",
        f"//hwvideoseo.dramaboxdb.com{SIGNED_TAIL}",
        "Expires=1797511800&Signature=S3CR3T&Key-Pair-Id=K3Y",
        f"see https://hwvideoseo.dramaboxdb.com{SIGNED_TAIL}",
    ],
)
def test_a_report_keeps_no_signed_value_whatever_the_addresss_spelling(value):
    """``--dump-raw``'s ``page.json`` and the extension's "did not download" report: an entry whose
    address the gate takes (an upper-case scheme, a leading space) keeps its expiry and no signed
    value — nor does any other spelling of one."""
    entry = {"id": "701576076", "index": 0, "unlock": True, "mp4": value}
    kept = json.dumps(redact_data(dramabox.SITE, {"chapterList": [entry]}))
    assert "S3CR3T" not in kept and "K3Y" not in kept, kept
    if dramabox.entry_access(entry)[0] == "free":  # the gate would request it
        assert "Expires=1797511800" in kept


def test_dump_raw_redacts_a_voucher_cut_between_two_pushes(tmp_path):
    # Next cuts its flight stream anywhere: a voucher's query can start in one push and go on in
    # the next, where no address precedes it. The dump joins the pushes into one first.
    voucher = "https://cfcdn.netshort.com/o?a=0&auth_key=1797511800-S3CR3T-0-H4SH&eid=E1D"
    stream = f'0:{{"playVoucher":"{voucher}"}}\n'
    cut = stream.index("auth_k") + len("auth_k")
    page = "<html><body>" + "".join(
        f"<script>self.__next_f.push({json.dumps([1, part])})</script>"
        for part in (stream[:cut], stream[cut:])
    )
    page += "</body></html>"
    assert "S3CR3T" in redact_text(netshort.SITE, page)  # pushes redacted one by one leak it
    joined = netshort.joined_page(page)
    assert netshort.flight_stream(joined) == stream and joined.count("<script") == 1
    dump_page(netshort.SITE, tmp_path, PageAnswer(200, NS_LINK, page))
    dumped = {path.name: path.read_text(encoding="utf-8") for path in tmp_path.iterdir()}
    assert sorted(dumped) == ["page.html", "page.json", "page_url.txt"]
    assert not any("S3CR3T" in text or "H4SH" in text for text in dumped.values())
    assert "auth_key=1797511800-REDACTED" in dumped["page.html"]
    # a first-hand page keeps its data once joined: the dump reads like the page it was
    for name in ("netshort/episode_ep1.html", "netshort/full_episodes_page1.html"):
        text = _page(name)
        assert netshort.page_data(netshort.joined_page(text)) == netshort.page_data(text)
    assert dramabox.SITE.dump_text("<p>x</p>") == "<p>x</p>"  # DramaBox's page is one JSON


def test_the_small_readers_agree_with_what_javascript_reads():
    assert episode_title(7) == "Episode 7"
    assert [id_text(v) for v in ("701576076", 701576076, "a b", True, 1.5, "", "x" * 65)] == [
        "701576076",
        "701576076",
        None,
        None,
        None,
        None,
        None,
    ]
    assert [count_of(v) for v in (0, 3, 3.0, 3.5, -1, True, "3", 2**53)] == [
        0,
        3,
        3,
        None,
        None,
        None,
        None,
        None,
    ]
    assert [whole_seconds(v) for v in ("234.382", "153.534", 2.5, "1e3", "0x10", -1, None)] == [
        234,
        154,
        3,  # half up, as JavaScript's Math.floor(x + 0.5)
        None,
        None,
        None,
        None,
    ]
    assert [ms_seconds(v) for v in (149680, 191446, 500, 499, "1000")] == [150, 191, 1, 0, None]
    # what JSON can hold that JavaScript reads otherwise: an integer past every float (JavaScript's
    # Infinity) is no duration and no id; a whole number written 1.0 is the id 1, as in JavaScript
    huge = 10**400
    assert [whole_seconds(v) for v in (huge, -huge, 86400, 86401, 2**53)] == [
        None,
        None,
        86400,
        None,
        None,
    ]
    assert [id_text(v) for v in (1.0, -0.0, 3.0, 1e15, 2.0**53, 1e400, huge)] == [
        "1",
        "0",
        "3",
        "1000000000000000",
        None,
        None,
        None,
    ]
    assert [count_of(v) for v in (huge, 1e400)] == [None, None]
    assert query_value("https://h/p?a=1&Expires=2&Expires=3", "Expires") == "2"
    assert query_value("https://h/p?Expires", "Expires") is None
    assert endpoint_of("https://h/p?q=1#f") == "https://h/p"
    assert https_on("https://cfcdn.netshort.com/x", netshort.MEDIA_HOSTS)
    assert not https_on("https://cfcdn.netshort.com.evil/x", netshort.MEDIA_HOSTS)
    assert not https_on(None, netshort.MEDIA_HOSTS)
    assert NO_PLAY_ADDRESS == dramabox.NO_URL_HINT


def test_a_locked_episode_says_what_to_do_and_that_nothing_is_asked():
    locked = Episode(
        10, "1", "Episode 10", "dramabox:1", lock_hints=("unlock=false",), access="locked"
    )
    assert locked_message(dramabox.SITE, locked) == (
        "looks locked: unlock=false — watch it in the DramaBox app"
    )
    assert locked_message(dramabox.SITE, locked, include_locked=True) == (
        "looks locked: unlock=false — watch it in the DramaBox app; DramaFetch never asks "
        "DramaBox for a locked episode"
    )
    guessed = replace(locked, lock_hints=("isLock unknown",), guessed_lock=True)
    assert locked_message(netshort.SITE, guessed) == "looks locked: isLock unknown"
