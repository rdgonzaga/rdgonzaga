"""Render the live cards for the profile README: stats from the GitHub GraphQL
API (CI, every 6 hours) and the music card from Spotify (served by api/music.py;
api/play.py is its link).
Each is skipped when its keys aren't set. Pass `stats` or `music` to render one.
Run: STATS_TOKEN=$(gh auth token) python cards/render.py
The Spotify keys are the SPOTIFY_* names below; spotify_login.py creates them.

The static images (hero, projects, skills, contact, banner) come from scene.py.
"""
import base64
import json
import os
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from html import escape
from pathlib import Path

USER = "rdgonzaga"
SPOTIFY_KEYS = ("SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "SPOTIFY_REFRESH_TOKEN")
ASSETS = Path(__file__).resolve().parents[1] / "assets"


# ---------- glass cards ----------
# The live cards match the scene images (cards/scene.py): glass over a blurred
# lake, sunset in dark mode and morning in light. Each card's background is its
# own slice of the shared lake sheet, cut and tinted by scene.py.
CARDS = Path(__file__).resolve().parent
GLASS = {
    "sunset": {"ink": "#f1eadc", "muted": "#d8cdb8", "accent": "#e9b660"},
    "morning": {"ink": "#1d1b17", "muted": "#4a443a", "accent": "#b07814"},
}
SANS = "'Familjen Grotesk', system-ui, -apple-system, 'Segoe UI', sans-serif"
STATS_H, MUSIC_H = 236, 160  # must match the rows in scene.py


def inline(path, kind):
    return f"data:{kind};base64,{base64.b64encode(path.read_bytes()).decode()}"


def glass_svg(slug, theme, W, H, label, body):
    """A rounded card inset 6px; camo blocks outside fetches, so the font and
    the lake are inlined."""
    theme = theme if theme in GLASS else "sunset"
    fonts = "".join(
        f"@font-face{{font-family:'Familjen Grotesk';font-weight:{w};"
        f"src:url({inline(CARDS / 'fonts' / f'familjen-latin-{w}.woff2', 'font/woff2')}) format('woff2')}}"
        for w in (500, 700))
    style = (f"<style>{fonts}text{{font-family:{SANS}}}"
             ".eq{transform-box:fill-box;transform-origin:bottom;animation:eq .9s ease-in-out infinite alternate}"
             "@keyframes eq{from{transform:scaleY(.3)}to{transform:scaleY(1)}}"
             "@media (prefers-reduced-motion:reduce){*{animation:none!important}}</style>")
    bg = inline(CARDS / f"bg-{slug}-{theme}.jpg", "image/jpeg")
    w, h = W - 12, H - 12
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
            f'role="img" aria-label="{escape(label)}">{style}'
            f'<clipPath id="card"><rect x="6" y="6" width="{w}" height="{h}" rx="16"/></clipPath>'
            f'<image href="{bg}" x="6" y="6" width="{w}" height="{h}" preserveAspectRatio="none" clip-path="url(#card)"/>'
            f'<rect x="6.5" y="6.5" width="{w - 1}" height="{h - 1}" rx="15.5" fill="none" stroke="#fff" stroke-opacity=".13"/>'
            f'\n{body}\n</svg>\n')


# ---------- stats from the GitHub API ----------

def graphql(token, query, variables=None):
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=json.dumps({"query": query, "variables": variables or {}}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req) as resp:
        out = json.load(resp)
    if "errors" in out:
        raise RuntimeError(out["errors"])
    return out["data"]


def fetch_stats(token):
    user = graphql(token, """
    query($login: String!) {
      user(login: $login) {
        createdAt
        contributionsCollection {
          totalCommitContributions
          restrictedContributionsCount
          contributionCalendar { totalContributions }
        }
      }
    }""", {"login": USER})["user"]

    # Streaks need every day since the account was created, one year per query
    days = {}
    start = datetime.fromisoformat(user["createdAt"].replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    while start < now:
        end = min(start + timedelta(days=365), now)
        cal = graphql(token, """
        query($login: String!, $from: DateTime!, $to: DateTime!) {
          user(login: $login) {
            contributionsCollection(from: $from, to: $to) {
              contributionCalendar { weeks { contributionDays { date contributionCount } } }
            }
          }
        }""", {"login": USER, "from": start.isoformat(), "to": end.isoformat()})
        for week in cal["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]:
            for d in week["contributionDays"]:
                days[d["date"]] = d["contributionCount"]
        start = end

    ordered = sorted(days.items())
    longest = run = 0
    for _, n in ordered:
        run = run + 1 if n else 0
        longest = max(longest, run)
    current, cursor_day = 0, date.fromisoformat(ordered[-1][0])
    if not days.get(cursor_day.isoformat()):
        cursor_day -= timedelta(days=1)  # today not counted yet doesn't break the streak
    while days.get(cursor_day.isoformat()):
        current += 1
        cursor_day -= timedelta(days=1)

    cc = user["contributionsCollection"]
    return {
        "contributions": cc["contributionCalendar"]["totalContributions"],
        "commits": cc["totalCommitContributions"] + cc["restrictedContributionsCount"],
        "current": current,
        "longest": longest,
        "recent": [n for _, n in ordered[-7 * 52:]],
        "synced": now.strftime("%Y-%m-%d"),
    }


def stats_svg(s, theme="sunset"):
    t = GLASS.get(theme, GLASS["sunset"])
    W, X = 840, 30
    figures = [(s["contributions"], "contributions this year"), (s["commits"], "commits"),
               (s["current"], "day streak"), (s["longest"], "longest streak")]
    body = ""
    for i, (n, label) in enumerate(figures):
        x = X + i * 196
        body += (f'<text x="{x}" y="58" fill="{t["ink"]}" font-size="30" font-weight="700" letter-spacing="-0.8">{n:,}</text>'
                 f'<text x="{x}" y="82" fill="{t["muted"]}" font-size="14" font-weight="500">{label}</text>')

    # the last year as a heatmap, one column per week, in the accent at four strengths
    days = s["recent"][-7 * 52:]
    active = sorted(n for n in days if n)
    cuts = [active[len(active) * q // 4] for q in (1, 2, 3)] if active else [1, 1, 1]
    step = (W - 2 * X) / 52
    for i, n in enumerate(days):
        level = 0 if n == 0 else 1 + sum(n >= c for c in cuts)
        wk, dy = divmod(i, 7)
        fill, op = (t["ink"], 0.08) if level == 0 else (t["accent"], (0.35, 0.55, 0.78, 1)[level - 1])
        body += (f'<rect x="{X + wk * step:.1f}" y="{104 + dy * 14.5:.1f}" width="{step - 3:.1f}" height="11.5" rx="2.5" '
                 f'fill="{fill}" fill-opacity="{op}"/>')
    label = (f"GitHub stats: {s['contributions']} contributions this year, {s['commits']} commits. "
             f"Current streak {s['current']} days, longest {s['longest']} days. Synced {s['synced']}.")
    return glass_svg("stats", theme, W, STATS_H, label, body)


def render_stats(s):
    ASSETS.mkdir(parents=True, exist_ok=True)
    for theme in GLASS:
        (ASSETS / f"stats-{theme}.svg").write_text(stats_svg(s, theme), encoding="utf-8")


# ---------- last played from Spotify ----------

def ago(delta):
    m = int(delta.total_seconds() // 60)
    if m < 1:
        return "just now"
    if m < 60:
        return f"{m}m ago"
    if m < 60 * 24:
        return f"{m // 60}h ago"
    return f"{m // (60 * 24)}d ago"


def char_em(c):
    """Upper bound on a character's width in ems, measured from the card font.
    Scripts it doesn't cover (CJK, emoji) fall back to wider system fonts."""
    if unicodedata.combining(c):
        return 0
    if ord(c) >= 0x1F000 or unicodedata.category(c) == "So":
        return 1.4
    if c in "mwMW%@":
        return .93
    if c in " iljtfrI.,:;!|'()[]-/":
        return .42
    if ord(c) >= 0x250 and unicodedata.category(c)[0] != "P" or unicodedata.east_asian_width(c) in "WF":
        return 1
    return .72 if c.isupper() or c == "&" else .6


def fit(text, size, width):
    """Cut text with an ellipsis so it stays inside width px at this font size."""
    room = width / size
    if sum(map(char_em, text)) <= room:
        return text
    room -= char_em("…")
    n = 0
    while (room := room - char_em(text[n])) >= 0:
        n += 1
    return text[:n].rstrip(" ,-(") + "…"


def cover(images, px):
    """URL of the smallest image at least px wide, else the first; None if there are none."""
    images = images or []
    best = min((i for i in images if (i.get("width") or 0) >= px), key=lambda i: i["width"],
               default=images[0] if images else None)
    return best["url"] if best else None


def parse_music(current, recent, now):
    """The playing track if there is one, else the last finished one."""
    item = (current or {}).get("item") or {}
    playing = bool((current or {}).get("is_playing")) and item.get("type") == "track"  # podcasts don't count
    if playing:
        t, when = item, None
    elif recent["items"]:
        t = recent["items"][0]["track"]
        when = ago(now - datetime.fromisoformat(recent["items"][0]["played_at"].replace("Z", "+00:00")))
    else:
        return None
    return {
        "track": t["name"],
        "artist": ", ".join(a["name"] for a in t["artists"]),
        "album": t["album"]["name"],
        "playing": playing,
        "ago": when,
        "art": cover(t["album"].get("images"), 216),  # 108px on a 2x screen; local files have none
        "url": (t.get("external_urls") or {}).get("spotify"),
    }


def spotify_keys():
    """(client id, client secret, refresh token), or None if any is missing."""
    keys = tuple(os.environ.get(k) for k in SPOTIFY_KEYS)
    return keys if all(keys) else None


def fetch_json(req):
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                body = resp.read()
            return json.loads(body) if body else None  # 204: nothing is playing
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt:
                # the body names the cause; invalid_grant means rerun spotify_login.py
                raise RuntimeError(f"HTTP {e.code}: {e.read()[:300].decode(errors='replace')}") from e


def token_request(client_id, secret, **form):
    basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    return fetch_json(urllib.request.Request(
        "https://accounts.spotify.com/api/token", data=urllib.parse.urlencode(form).encode(),
        headers={"Authorization": f"Basic {basic}"}))


def spotify(token, path):
    return fetch_json(urllib.request.Request(
        f"https://api.spotify.com/v1/me/{path}", headers={"Authorization": f"Bearer {token}"}))


def fetch_art(url):
    """Album art inlined as a data URI; camo won't load external images inside an SVG."""
    if not url:
        return None
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            kind = resp.headers.get_content_type()
            data = resp.read()
    except OSError as e:
        print(f"album art skipped: {e}")
        return None
    return f"data:{kind};base64,{base64.b64encode(data).decode()}"


def optional(fn, *args):
    """The extras shouldn't take the whole card down; they just drop off."""
    try:
        return fn(*args)
    except Exception as e:
        print(f"{fn.__name__} skipped: {e!r}")
        return None


def access_token(keys):
    client_id, secret, refresh = keys
    return token_request(client_id, secret, grant_type="refresh_token", refresh_token=refresh)["access_token"]


def fetch_track(token):
    with ThreadPoolExecutor(2) as pool:
        current = pool.submit(spotify, token, "player/currently-playing")
        recent = pool.submit(spotify, token, "player/recently-played?limit=1")
        return parse_music(current.result(), recent.result(), datetime.now(timezone.utc))


def fetch_top(token):
    items = spotify(token, "top/artists?time_range=short_term&limit=3")["items"]
    with ThreadPoolExecutor(3) as pool:
        photos = pool.map(fetch_art, [cover(a.get("images"), 96) for a in items])
        return [{"name": a["name"], "photo": p} for a, p in zip(items, photos)]


def fetch_music(keys):
    token = access_token(keys)
    with ThreadPoolExecutor(1) as pool:
        top = pool.submit(optional, fetch_top, token)
        m = fetch_track(token)
        if m:
            m.update(art=fetch_art(m["art"]), top=top.result() or [])
    return m


def music_svg(m, theme="sunset"):
    """The card as markup; api/music.py serves this live."""
    t = GLASS.get(theme, GLASS["sunset"])
    W, A, Y = 840, 108, 26  # A: art size, Y: art top
    X, R = 26 + A + 24, 646  # track column, top artists column (its photos end 20px from the edge, like the art)

    room = R - 24 - X  # the song never runs into the artist photos

    if m["art"]:
        body = (f'<clipPath id="art"><rect x="26" y="{Y}" width="{A}" height="{A}" rx="10"/></clipPath>'
                f'<image href="{m["art"]}" x="26" y="{Y}" width="{A}" height="{A}" '
                f'preserveAspectRatio="xMidYMid slice" clip-path="url(#art)"/>')
    else:
        body = (f'<rect x="26" y="{Y}" width="{A}" height="{A}" rx="10" fill="{t["ink"]}" fill-opacity=".08"/>'
                f'<text x="{26 + A / 2}" y="{Y + A / 2 + 13}" text-anchor="middle" fill="{t["muted"]}" font-size="36">♪</text>')

    if m["playing"]:
        for i, d in enumerate((0, .3, .15, .45)):
            body += (f'<rect class="eq" style="animation-delay:{d}s" x="{X + i * 5}" y="42" '
                     f'width="3" height="12" rx="1" fill="{t["accent"]}"/>')
    if m["playing"]:
        body += f'<text x="{X + 28}" y="54" fill="{t["muted"]}" font-size="15" font-weight="500">Now playing</text>'
    else:
        body += f'<text x="{X}" y="54" fill="{t["muted"]}" font-size="15" font-weight="500">Last played {m["ago"]}</text>'
    # fit() works from estimated widths, so the clip is there in case one is off
    body += (f'<clipPath id="song"><rect x="{X}" y="60" width="{room}" height="74"/></clipPath><g clip-path="url(#song)">'
             f'<text x="{X}" y="92" fill="{t["ink"]}" font-size="28" font-weight="700" letter-spacing="-0.5">'
             f'{escape(fit(m["track"], 28, room))}</text>'
             f'<text x="{X}" y="120" fill="{t["muted"]}" font-size="17" font-weight="500">{escape(fit(m["artist"], 17, room))}</text></g>')

    # top artists share the card instead of adding another one
    body += f'<text x="{R}" y="54" fill="{t["muted"]}" font-size="15" font-weight="500">Top artists lately</text>'
    for i, a in enumerate(m["top"]):  # 48px photos, level with the title and artist lines
        x, cx = R + i * 60, R + i * 60 + 24
        if a["photo"]:
            body += (f'<clipPath id="top{i}"><circle cx="{cx}" cy="96" r="24"/></clipPath>'
                     f'<image href="{a["photo"]}" x="{x}" y="72" width="48" height="48" '
                     f'preserveAspectRatio="xMidYMid slice" clip-path="url(#top{i})"/>')
        else:
            body += (f'<circle cx="{cx}" cy="96" r="24" fill="{t["ink"]}" fill-opacity=".12"/>'
                     f'<text x="{cx}" y="102" text-anchor="middle" fill="{t["ink"]}" font-size="18" '
                     f'font-weight="700">{escape(a["name"][:1])}</text>')
    if not m["top"]:
        body += f'<text x="{R}" y="92" fill="{t["muted"]}" font-size="16" font-weight="500">Nothing yet</text>'

    verb = "Now playing" if m["playing"] else "Last played"
    label = f'{verb} on Spotify: {m["track"]} by {m["artist"]}'
    label += f', from {m["album"]}' if m["album"] else ""
    label += "."
    if m["top"]:
        label += " Top artists lately: " + ", ".join(a["name"] for a in m["top"]) + "."
    return glass_svg("music", theme, W, MUSIC_H, label, body)


def music_offline_svg(theme="sunset"):
    """Shown by the live endpoint when Spotify can't be reached."""
    t = GLASS.get(theme, GLASS["sunset"])
    body = (f'<text x="30" y="54" fill="{t["muted"]}" font-size="15" font-weight="500">Last played</text>'
            f'<text x="30" y="92" fill="{t["ink"]}" font-size="26" font-weight="700" letter-spacing="-0.5">'
            f'Spotify is taking a nap, back soon</text>')
    return glass_svg("music", theme, 840, MUSIC_H, "Last played on Spotify: it is unavailable right now.", body)


def live_music(theme="sunset"):
    """(svg, seconds Vercel's CDN may cache it). Failures get a short TTL so
    the real card comes back soon after Spotify does."""
    keys = spotify_keys()
    try:
        m = fetch_music(keys) if keys else None
    except Exception as e:  # any failure should still produce an image, not a 500
        print(f"spotify failed: {e!r}")
        m = None
    return (music_svg(m, theme), 60) if m else (music_offline_svg(theme), 10)


def live_track_url():
    """Where clicking the card goes: the track on Spotify, or Spotify itself."""
    home = "https://open.spotify.com/"
    keys = spotify_keys()
    try:
        m = fetch_track(access_token(keys)) if keys else None
    except Exception as e:  # a click should always land somewhere
        print(f"spotify failed: {e!r}")
        m = None
    url = m and m["url"]
    return url if url and url.startswith(home) else home


def render_music(m, theme="sunset"):
    ASSETS.mkdir(parents=True, exist_ok=True)
    (ASSETS / "music.svg").write_text(music_svg(m, theme), encoding="utf-8")


if __name__ == "__main__":
    targets = sys.argv[1:] or ["stats", "music"]
    if "stats" in targets:
        token = os.environ.get("STATS_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if token:
            render_stats(fetch_stats(token))
        else:
            print("no STATS_TOKEN/GITHUB_TOKEN set, skipped stats")
    if "music" in targets:
        keys = spotify_keys()
        music = fetch_music(keys) if keys else None
        if music:
            render_music(music)
        else:
            print("no SPOTIFY_* keys or nothing played yet, skipped music.svg")
