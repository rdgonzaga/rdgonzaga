"""Authorize the music card to read your Spotify, and save its keys to Vercel.

Spotify logins expire 180 days after you approve them, so rerun this when the
card says it's taking a nap and the Vercel logs say invalid_grant:
    python cards/spotify_login.py && vercel redeploy cards.raigon.dev

The app (developer.spotify.com/dashboard) needs the redirect URI below. Nothing
is printed or written to disk; the keys go straight to `vercel env add`.
"""
import getpass
import secrets
import shutil
import subprocess
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import render

REDIRECT = "http://127.0.0.1:8888/callback"
SCOPES = "user-read-currently-playing user-read-recently-played user-top-read"


def parse_callback(path, state):
    """The auth code from the redirect, or None if this request isn't it."""
    url = urllib.parse.urlparse(path)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
    if url.path != "/callback" or q.get("state") != state:
        return None
    if "code" not in q:
        sys.exit(f"Spotify said no: {q.get('error', 'no code returned')}")
    return q["code"]


def wait_for_code(server, state):
    found = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            code = parse_callback(self.path, state)
            self.send_response(200 if code else 404)
            self.end_headers()
            if code:
                found.append(code)
                self.wfile.write(b"Done, you can close this tab.")

        def log_message(self, *args):  # the default log line would print the code
            pass

    server.RequestHandlerClass = Handler
    while not found:  # browsers also ask for /favicon.ico
        server.handle_request()
    return found[0]


def main():
    vercel = shutil.which("vercel") or sys.exit("vercel CLI not found")
    client_id = input("Spotify client ID: ").strip()
    secret = getpass.getpass("Spotify client secret (hidden): ").strip()

    state = secrets.token_urlsafe(16)
    with HTTPServer(("127.0.0.1", 8888), BaseHTTPRequestHandler) as server:
        url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
            "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT,
            "scope": SCOPES, "state": state})
        print(f"Approve access in your browser. If it didn't open:\n{url}")
        webbrowser.open(url)
        code = wait_for_code(server, state)

    refresh = render.token_request(client_id, secret, grant_type="authorization_code",
                                   code=code, redirect_uri=REDIRECT)["refresh_token"]
    keys = (client_id, secret, refresh)
    music = render.fetch_music(keys)  # prove the keys work before saving them
    print(f"Works: {music['track']} by {music['artist']}" if music else "Works, but nothing played yet")

    root = Path(__file__).resolve().parents[1]
    for name, value in zip(render.SPOTIFY_KEYS, keys):
        subprocess.run([vercel, "env", "add", name, "production", "--sensitive", "--force"],
                       input=value, text=True, check=True, cwd=root)
    print("Saved to Vercel. Takes effect on the next deploy: vercel redeploy cards.raigon.dev")


if __name__ == "__main__":
    main()
