"""The music card's link: redirects to the track it's showing, at /api/play."""
import sys
from http.server import BaseHTTPRequestHandler
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "cards"))
import render  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", render.live_track_url())
        self.send_header("Cache-Control", "no-cache, max-age=0")
        self.send_header("Vercel-CDN-Cache-Control", "max-age=30")
        self.send_header("Content-Length", "0")
        self.end_headers()
