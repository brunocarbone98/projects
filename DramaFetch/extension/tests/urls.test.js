// @ts-check
// Unit tests of src/lib/urls.js.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  UnsupportedUrlError,
  isShortDramaUrl,
  parseInput,
  parseSeriesList,
  seriesPageUrl,
  seriesRefFromUrl,
  videoPageUrl,
} from "../src/lib/urls.js";

const ID = "7699393770256782354";

test("series links of every shape, a bare id and the episode hint", () => {
  assert.deepEqual(parseInput(`https://www.tiktok.com/shortdrama/episode/${ID}/3`), {
    kind: "series",
    seriesId: ID,
    episodeHint: 3,
    sourceUrl: `https://www.tiktok.com/shortdrama/episode/${ID}/3`,
  });
  assert.equal(parseInput(`www.tiktok.com/shortdrama/episode/${ID}/1`).sourceUrl, `https://www.tiktok.com/shortdrama/episode/${ID}/1`);
  assert.deepEqual(parseInput(`  ${ID} `), { kind: "series", seriesId: ID, episodeHint: null, sourceUrl: ID });
  const zero = parseInput(`https://m.tiktok.com/shortdrama/episode/${ID}/0?x=1`);
  assert.equal(zero.kind === "series" && zero.episodeHint, null);
  assert.equal(parseInput(`<https://www.tiktok.com/shortdrama/detail/${ID}>`).kind, "series");
});

test("a single video is recognised, with its author as pasted", () => {
  assert.deepEqual(parseInput("https://www.tiktok.com/@Muffin.Drama/video/7699400000000000001"), {
    kind: "video",
    itemId: "7699400000000000001",
    author: "Muffin.Drama",
    sourceUrl: "https://www.tiktok.com/@Muffin.Drama/video/7699400000000000001",
  });
});

test("short links, other hosts, other digits and junk are refused with the Python texts", () => {
  assert.throws(() => parseInput("https://vm.tiktok.com/ZMabc/"), /^UnsupportedUrlError: Short links/);
  assert.throws(() => parseInput(""), { name: "UnsupportedUrlError", message: "Paste a TikTok short-drama URL (…/shortdrama/episode/<id>/<n>)." });
  assert.throws(() => parseInput("it's junk"), {
    message:
      "Not a TikTok short-drama or video URL: \"it's junk\". Expected https://www.tiktok.com/shortdrama/episode/<series id>/<episode> or https://www.tiktok.com/@user/video/<id>.",
  });
  assert.throws(() => parseInput("７".repeat(19)), UnsupportedUrlError); // full-width digits
  assert.throws(() => parseInput(`https://example.com/shortdrama/episode/${ID}/1`), UnsupportedUrlError);
});

test("two links on one line are refused, never read as the first with the second hidden in its query", () => {
  const second = "https://www.tiktok.com/shortdrama/episode/7699393770256782322/1";
  for (const line of [
    `https://www.tiktok.com/shortdrama/episode/${ID}/1?is_from_webapp=1&sender_device=pc ${second}`,
    `https://www.tiktok.com/shortdrama/episode/${ID}/1?a=1\t${ID}`,
    `https://www.tiktok.com/shortdrama/${ID}#top watch later`,
    `https://www.tiktok.com/shortdrama/${ID}?a=1\u0085b`, // Python's whitespace, not JavaScript's
  ]) {
    assert.throws(() => parseInput(line), /^UnsupportedUrlError: Not a TikTok short-drama or video URL/, line);
    const listed = parseSeriesList(line);
    assert.deepEqual([listed.refs.length, listed.errors.length], [0, 1], line); // named by its line, the box's way
  }
  // JavaScript's own whitespace that Python's is not (U+FEFF) stays part of the query, as in Python
  assert.equal(parseInput(`https://www.tiktok.com/shortdrama/${ID}?a=1﻿b`).kind, "series");
  // each link on its own line is read
  assert.equal(parseSeriesList(`https://www.tiktok.com/shortdrama/episode/${ID}/1?is_from_webapp=1&sender_device=pc\n${second}`).refs.length, 2);
  // with no whitespace between them — two pastes into Notepad, a CSV row, a zero-width space —, a
  // TikTok address inside the query refuses the line too
  for (const line of [
    `https://www.tiktok.com/shortdrama/episode/${ID}/1?is_from_webapp=1&sender_device=pc${second}`,
    `https://www.tiktok.com/shortdrama/episode/${ID}/1?a=1,https://www.tiktok.com/@user/video/7699400000000000001`,
    `https://www.tiktok.com/shortdrama/${ID}#top\u200bwww.tiktok.com/shortdrama/7699393770256782322`,
    `https://www.tiktok.com/@user/video/7699400000000000001?lang=enHTTPS://WWW.TIKTO\u212a.COM/x`,
  ]) {
    assert.throws(() => parseInput(line), /^UnsupportedUrlError: Not a TikTok short-drama or video URL/, line);
  }
  // 5.1.0: nor any other site's address DramaFetch reads — a DramaBox or NetShort link glued to a
  // TikTok link is refused, never read as TikTok's drama with the site's dropped without a word
  for (const first of [`https://www.tiktok.com/shortdrama/episode/${ID}/1?is_from_webapp=1`, `https://www.tiktok.com/shortdrama/${ID}#top`, "https://www.tiktok.com/@user/video/7699400000000000001?lang=en"]) {
    for (const second of [
      "https://www.dramabox.com/drama/42000026799/x",
      "https://dramabox.com/es/video/42000026799_x/701576084_Episode-9",
      "https://www.dramaboxdb.com/movie/42000026799",
      "https://netshort.com/full-episodes/full-throttle-with-my-rival-2103011204422307841",
      "HTTPS://WEB.NETSHORT.COM/es/episode/x-2103011204468445186",
    ]) {
      assert.throws(() => parseInput(first + second), /^UnsupportedUrlError: Not a TikTok short-drama or video URL/, first + second);
      assert.deepEqual(parseSeriesList(first + second).refs, [], first + second); // the box queues nothing
      assert.throws(() => parseInput(`${second}?next=${first}`), UnsupportedUrlError); // the other way round
    }
  }
  // the host's name alone, or an encoded address, is a query like any other
  assert.equal(parseInput(`https://www.tiktok.com/shortdrama/episode/${ID}/1?ref=tiktok.com`).kind, "series");
  assert.equal(parseInput(`https://www.tiktok.com/shortdrama/episode/${ID}/1?u=https%3A%2F%2Fwww.tiktok.com%2Fx`).kind, "series");
});

test("page URLs and the tab check, test base included", () => {
  assert.equal(seriesPageUrl(ID), `https://www.tiktok.com/shortdrama/episode/${ID}/1`);
  assert.equal(seriesPageUrl(ID, 0, "http://127.0.0.1:8123//"), `http://127.0.0.1:8123/shortdrama/episode/${ID}/1`);
  assert.equal(videoPageUrl("5"), "https://www.tiktok.com/@_/video/5");
  assert.equal(isShortDramaUrl(`https://www.tiktok.com/shortdrama/episode/${ID}/2`), true);
  assert.equal(isShortDramaUrl("https://www.tiktok.com/@a/video/7699400000000000001"), false);
  assert.equal(isShortDramaUrl(ID), false); // a bare id is no tab
  assert.equal(isShortDramaUrl("https://www.tiktok.com/foryou"), false);
  assert.equal(seriesRefFromUrl(`http://127.0.0.1:8123/shortdrama/episode/${ID}/4`, "http://127.0.0.1:8123")?.seriesId, ID);
  assert.equal(seriesRefFromUrl(`http://127.0.0.1:8123/shortdrama/episode/${ID}/4`), null);
  // a tab's or a link's address is one page: its query and fragment are not read — not even one
  // holding another TikTok address (a referer), which a pasted line could not hold
  const referred = seriesRefFromUrl(`https://www.tiktok.com/shortdrama/episode/${ID}/2?referer_url=https://www.tiktok.com/foryou#top`);
  assert.deepEqual([referred?.seriesId, referred?.episodeHint], [ID, 2]);
  assert.equal(isShortDramaUrl(`https://www.tiktok.com/shortdrama/${ID}?enter_from=https://www.tiktok.com/@a/collection`), true);
  assert.equal(isShortDramaUrl("https://www.tiktok.com/foryou?next=https://www.tiktok.com/shortdrama/7699393770256782399"), false);
});

test("the text box follows --from-file: comments, blank lines, BOM, duplicates, refused lines", () => {
  const list = parseSeriesList(
    `\ufeff# my list\n\n${ID}\r\nhttps://www.tiktok.com/shortdrama/episode/7699393770256782399/3  # second\n${ID}\n`,
  );
  assert.deepEqual(
    list.refs.map((ref) => ref.seriesId),
    [ID, "7699393770256782399"],
  );
  assert.deepEqual(list.notes, [`duplicate: ${ID}`]);
  assert.deepEqual(list.errors, []);
  assert.equal(list.lines, 3);
  const refused = parseSeriesList(`${ID}\n\nhttps://www.tiktok.com/@a/video/7699400000000000001\nnope\n`);
  assert.deepEqual(
    refused.errors.map((error) => [error.line, error.kind]),
    [
      [3, "video"],
      [4, "unsupported"],
    ],
  );
  assert.match(/** @type {{message: string}} */ (refused.errors[0]).message, /^line 3: 'https:\/\/www\.tiktok\.com\/@a\/video\/7699400000000000001' is a single video, not a series/);
  assert.match(/** @type {{message: string}} */ (refused.errors[1]).message, /^line 4: Not a TikTok short-drama or video URL: 'nope'/);
  assert.deepEqual(parseSeriesList("\n# nothing\n"), { refs: [], notes: [], errors: [], lines: 0 });
});

test("no ceiling on the series of one batch: five thousand links are five thousand series, at once", () => {
  const ids = Array.from({ length: 5000 }, (_, index) => String(7599400000000000000n + BigInt(index)));
  const lines = ids.map((id, index) => (index % 2 === 0 ? id : `https://www.tiktok.com/shortdrama/episode/${id}/1`));
  const started = performance.now();
  const parsed = parseSeriesList([...lines, ...lines.slice(0, 100)].join("\n")); // and a hundred of them pasted twice
  assert.ok(performance.now() - started < 2000);
  assert.deepEqual(parsed.errors, []);
  assert.deepEqual(parsed.refs.map((ref) => ref.seriesId), ids);
});
