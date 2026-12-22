import io
import os
import tempfile
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import render
import spotify_login

NOW = datetime(2026, 10, 13, 12, 0, tzinfo=timezone.utc)


def track(name="Better Together", artists=("Jack Johnson",), album="In Between Dreams", sizes=(640, 300, 64)):
    return {"type": "track", "name": name, "artists": [{"name": a} for a in artists],
            "external_urls": {"spotify": "https://open.spotify.com/track/1"}, "album": {"name": album, "images": [{"url": f"https://i.scdn.co/{w}", "width": w} for w in sizes]}}


def recent(t=None):
    return {"items": [{"track": t or track(), "played_at": "2026-10-13T01:00:00.123Z"}]}


class Helpers(unittest.TestCase):
    def test_ago(self):
        self.assertEqual(render.ago(timedelta(seconds=30)), "just now")
        self.assertEqual(render.ago(timedelta(minutes=12)), "12m ago")
        self.assertEqual(render.ago(timedelta(hours=3, minutes=59)), "3h ago")
        self.assertEqual(render.ago(timedelta(days=2, hours=5)), "2d ago")

    def test_fit(self):
        self.assertEqual(render.fit("short", 10, 100), "short")
        self.assertEqual(render.fit("a very long title", 10, 42), "a very…")
        self.assertEqual(render.fit("", 10, 50), "")

    def test_fit_stays_inside_for_wide_text(self):
        for c in ("W", "m", "i", "あ", "한", "Ж", "🎵"):
            out = render.fit(c * 200, 28, 464)
            self.assertTrue(out.endswith("…"))
            self.assertLessEqual(sum(map(render.char_em, out)) * 28, 464)
        self.assertGreater(len(render.fit("Everything in Its Right Place" * 2, 28, 464)), 24)


class Parse(unittest.TestCase):
    def test_last_played(self):
        m = render.parse_music(None, recent(), NOW)  # 204 from currently-playing
        self.assertEqual((m["track"], m["artist"], m["album"]), ("Better Together", "Jack Johnson", "In Between Dreams"))
        self.assertFalse(m["playing"])
        self.assertEqual(m["ago"], "10h ago")

    def test_now_playing_wins(self):
        m = render.parse_music({"is_playing": True, "item": track(name="Live One")}, recent(), NOW)
        self.assertEqual(m["track"], "Live One")
        self.assertTrue(m["playing"])
        self.assertIsNone(m["ago"])

    def test_now_playing_works_with_no_history(self):
        self.assertTrue(render.parse_music({"is_playing": True, "item": track()}, {"items": []}, NOW)["playing"])

    def test_paused_podcast_and_ad_fall_back_to_last_played(self):
        for current in ({"is_playing": False, "item": track(name="Paused")},
                        {"is_playing": True, "item": {"type": "episode", "name": "Pod"}},
                        {"is_playing": True, "item": None}):
            m = render.parse_music(current, recent(), NOW)
            self.assertEqual(m["track"], "Better Together")
            self.assertFalse(m["playing"])

    def test_several_artists(self):
        self.assertEqual(render.parse_music(None, recent(track(artists=("A", "B"))), NOW)["artist"], "A, B")

    def test_art_size(self):
        def art(sizes):
            return render.parse_music(None, recent(track(sizes=sizes)), NOW)["art"]
        self.assertTrue(art((640, 300, 64)).endswith("/300"))
        self.assertTrue(art((64,)).endswith("/64"))
        self.assertTrue(art((None,)).endswith("/None"))  # no width given
        self.assertIsNone(art(()))

    def test_nothing_played(self):
        self.assertIsNone(render.parse_music(None, {"items": []}, NOW))


class Render(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = render.ASSETS
        render.ASSETS = Path(self.tmp.name)

    def tearDown(self):
        render.ASSETS = self.old
        self.tmp.cleanup()

    def svg(self, **kw):
        m = {"track": "Better Together", "artist": "Jack Johnson", "album": "In Between Dreams",
             "playing": False, "ago": "11h ago", "art": None,
             "top": [{"name": n, "photo": None} for n in ("She & Him", "Clairo", "Men I Trust")]}
        m.update(kw)
        render.render_music(m)
        return (render.ASSETS / "music.svg").read_text(encoding="utf-8")

    def test_last_played(self):
        s = self.svg()
        self.assertIn("Last played 11h ago", s)
        self.assertIn("from In Between Dreams", s)
        self.assertIn("♪", s)  # no art -> placeholder
        self.assertNotIn('class="eq"', s)

    def test_now_playing(self):
        s = self.svg(playing=True, ago=None)
        self.assertIn(">Now playing<", s)
        self.assertIn('class="eq"', s)
        self.assertIn('aria-label="Now playing on Spotify', s)

    def test_art_embedded(self):
        s = self.svg(art="data:image/jpeg;base64,AAAA")
        self.assertIn('href="data:image/jpeg;base64,AAAA"', s)
        self.assertNotIn("♪", s)

    def test_escaping_and_empty_album(self):
        s = self.svg(track="Rock & <Roll>", album="")
        self.assertIn("Rock &amp; &lt;Roll&gt;", s)
        self.assertNotIn("# </", s)
        self.assertNotIn(">#  <", s)

    def test_long_title_clipped(self):
        s = self.svg(track="x" * 200)
        # visible line is cut; the aria-label keeps the full title on purpose
        self.assertRegex(s, ">x{24,30}…</text>")

    def test_top_artists_column(self):
        s = self.svg()
        self.assertIn(">Top artists lately<", s)
        self.assertNotIn(">She &amp; Him<", s)  # photos only; names are for screen readers
        self.assertIn("Top artists lately: She &amp; Him, Clairo, Men I Trust", s)  # aria-label

    def test_top_artist_photos(self):
        s = self.svg(top=[{"name": "Clairo", "photo": "data:image/jpeg;base64,BBBB"}, {"name": "Laufey", "photo": None}])
        self.assertIn('href="data:image/jpeg;base64,BBBB"', s)
        self.assertIn('clip-path="url(#top0)"', s)
        self.assertNotIn("#top1", s)
        self.assertIn(">L</text>", s)  # no photo: an initial instead

    def test_top_artists_empty(self):
        s = self.svg(top=[])
        self.assertIn("Nothing yet", s)
        self.assertNotIn("Top artists lately:", s)


KEYS = {k: "x" for k in render.SPOTIFY_KEYS}


class Live(unittest.TestCase):
    M = {"track": "Better Together", "artist": "Jack Johnson", "album": "In Between Dreams",
         "playing": False, "ago": "11h ago", "art": None, "top": []}

    def test_music_svg_returns_markup_without_writing(self):
        with tempfile.TemporaryDirectory() as d:
            old, render.ASSETS = render.ASSETS, Path(d)
            try:
                out = render.music_svg(self.M)
            finally:
                render.ASSETS = old
            self.assertTrue(out.startswith("<svg"))
            self.assertIn("Better Together", out)
            self.assertEqual(list(Path(d).iterdir()), [])

    def live(self, fetch):
        with mock.patch.dict(os.environ, KEYS), mock.patch.object(render, "fetch_music", fetch):
            return render.live_music()

    def test_live_ok_caches_a_minute(self):
        body, ttl = self.live(lambda key: dict(self.M))
        self.assertIn("Better Together", body)
        self.assertEqual(ttl, 60)

    def test_live_failure_serves_offline_card_briefly(self):
        def boom(key):
            raise OSError("spotify down")
        body, ttl = self.live(boom)
        self.assertIn("taking a nap", body)
        self.assertEqual(ttl, 10)

    def test_live_with_a_missing_key_or_no_plays(self):
        with mock.patch.dict(os.environ, {**KEYS, "SPOTIFY_REFRESH_TOKEN": ""}), \
                mock.patch.object(render, "fetch_music", side_effect=AssertionError("shouldn't fetch")):
            self.assertIn("taking a nap", render.live_music()[0])
        self.assertIn("taking a nap", self.live(lambda key: None)[0])

    def test_offline_card(self):
        out = render.music_offline_svg()
        self.assertTrue(out.startswith("<svg"))
        self.assertIn("Spotify is taking a nap", out)
        self.assertIn('width="840" height="160"', out)


class Themes(unittest.TestCase):
    M = Live.M

    def bg(self, slug, theme):
        return render.inline(render.CARDS / f"bg-{slug}-{theme}.jpg", "image/jpeg")

    def test_music_themes_use_their_own_lake_and_ink(self):
        dark, light = render.music_svg(self.M, "sunset"), render.music_svg(self.M, "morning")
        self.assertIn(self.bg("music", "sunset"), dark)
        self.assertIn(self.bg("music", "morning"), light)
        self.assertIn(render.GLASS["sunset"]["ink"], dark)
        self.assertIn(render.GLASS["morning"]["ink"], light)

    def test_unknown_theme_falls_back_to_sunset(self):
        self.assertEqual(render.music_svg(self.M, "nope"), render.music_svg(self.M, "sunset"))
        self.assertIn(self.bg("music", "sunset"), render.music_offline_svg("<script>"))

    def test_font_is_inlined(self):
        self.assertIn("font/woff2;base64,", render.music_svg(self.M))

    def test_stats_card(self):
        s = {"contributions": 2404, "commits": 2105, "current": 16, "longest": 55,
             "recent": [0, 1, 2, 3, 4, 5, 9] * 52, "synced": "2026-11-16"}
        for theme in render.GLASS:
            out = render.stats_svg(s, theme)
            self.assertIn(f'height="{render.STATS_H}"', out)
            self.assertIn(">2,404<", out)
            self.assertIn("Current streak 16 days, longest 55 days", out)
            self.assertIn(self.bg("stats", theme), out)
            self.assertEqual(out.count('height="11.5"'), 7 * 52)


class Http(unittest.TestCase):
    def call(self, *replies):
        """Run fetch_json against canned replies: an int is an HTTP error, bytes a body."""
        def reply(r):
            return urllib.error.HTTPError("u", r, "err", {}, io.BytesIO(b'{"error":"invalid_grant"}')) \
                if isinstance(r, int) else io.BytesIO(r)
        with mock.patch.object(render.urllib.request, "urlopen", side_effect=[reply(r) for r in replies]) as m:
            return render.fetch_json("u"), m.call_count

    def test_retries_once_on_server_error(self):
        self.assertEqual(self.call(500, b'{"ok": 1}'), ({"ok": 1}, 2))

    def test_gives_up_after_second_server_error(self):
        with self.assertRaisesRegex(RuntimeError, "HTTP 503"):
            self.call(500, 503)

    def test_client_error_is_not_retried_and_names_the_cause(self):
        with self.assertRaisesRegex(RuntimeError, "HTTP 400.*invalid_grant"):
            self.call(400)

    def test_empty_body_is_none(self):
        self.assertEqual(self.call(b""), (None, 1))


class Fetch(unittest.TestCase):
    def fetch(self, top):
        def api(token, path):
            self.assertEqual(token, "tok")
            if path.startswith("top/"):
                if isinstance(top, Exception):
                    raise top
                return {"items": [{"name": n, "images": []} for n in top]}
            return recent() if "recently" in path else None
        with mock.patch.object(render, "token_request", return_value={"access_token": "tok"}), \
                mock.patch.object(render, "spotify", api), \
                mock.patch.object(render, "fetch_art", return_value="data:art"):
            return render.fetch_music(("id", "secret", "refresh"))

    def test_combines_everything(self):
        m = self.fetch(["Clairo", "Men I Trust"])
        self.assertEqual((m["track"], m["art"], m["top"]), ("Better Together", "data:art", [
            {"name": "Clairo", "photo": "data:art"}, {"name": "Men I Trust", "photo": "data:art"}]))

    def test_top_artists_failing_keeps_the_card(self):
        with mock.patch("builtins.print"):
            m = self.fetch(RuntimeError("HTTP 500"))
        self.assertEqual((m["track"], m["top"]), ("Better Together", []))


class TrackUrl(unittest.TestCase):
    def url(self, **kw):
        with mock.patch.dict(os.environ, KEYS), mock.patch.object(render, "access_token", return_value="tok"), \
                mock.patch.object(render, "fetch_track", **kw), mock.patch("builtins.print"):
            return render.live_track_url()

    def test_goes_to_the_track(self):
        self.assertEqual(self.url(return_value=render.parse_music(None, recent(), NOW)), "https://open.spotify.com/track/1")

    def test_falls_back_to_spotify(self):
        home = "https://open.spotify.com/"
        self.assertEqual(self.url(return_value=None), home)
        self.assertEqual(self.url(return_value={"url": None}), home)  # local file
        self.assertEqual(self.url(return_value={"url": "https://evil.example/"}), home)
        self.assertEqual(self.url(side_effect=RuntimeError("HTTP 500")), home)


class Login(unittest.TestCase):
    def test_callback(self):
        self.assertEqual(spotify_login.parse_callback("/callback?code=abc&state=s", "s"), "abc")
        self.assertIsNone(spotify_login.parse_callback("/callback?code=abc&state=forged", "s"))
        self.assertIsNone(spotify_login.parse_callback("/favicon.ico", "s"))

    def test_denied(self):
        with self.assertRaises(SystemExit):
            spotify_login.parse_callback("/callback?error=access_denied&state=s", "s")


class Art(unittest.TestCase):
    def test_unreachable_art_is_none(self):
        self.assertIsNone(render.fetch_art("http://127.0.0.1:9/cover.jpg"))  # port 9: refused

    def test_no_url(self):
        self.assertIsNone(render.fetch_art(None))


if __name__ == "__main__":
    unittest.main()
