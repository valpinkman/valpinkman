#!/usr/bin/env python3
"""Local helper to authorize Apple Music via MusicKit JS and push secrets to GitHub."""

import argparse
import http.server
import json
import os
import subprocess
import sys
import threading
import webbrowser

from generate_now_playing import mint_developer_token

HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Authorize Apple Music</title>
  <script src="https://js-cdn.music.apple.com/musickit/v3/musickit.js" async></script>
  <style>
    body {
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      background: #0d1117;
      color: #f0f6fc;
      display: flex;
      align-items: center;
      justify-content: center;
      min-height: 100vh;
      margin: 0;
    }
    .card {
      background: #161b22;
      border: 1px solid #30363d;
      border-radius: 14px;
      padding: 32px;
      max-width: 440px;
      text-align: center;
    }
    button {
      background: #FA500F;
      color: #fff;
      border: 0;
      border-radius: 8px;
      padding: 12px 24px;
      font-size: 15px;
      font-weight: 600;
      cursor: pointer;
      margin-top: 16px;
    }
    button:disabled { opacity: 0.5; cursor: wait; }
    #status { margin-top: 16px; font-family: ui-monospace, monospace; font-size: 13px; color: #8b949e; }
  </style>
</head>
<body>
  <div class="card">
    <h2>Apple Music Authorization</h2>
    <p>Sign in once to generate your <code>Music-User-Token</code> for your GitHub profile card.</p>
    <button id="authBtn" disabled>Loading MusicKit...</button>
    <div id="status"></div>
  </div>
  <script>
    const DEV_TOKEN = __DEV_TOKEN__;
    const btn = document.getElementById("authBtn");
    const status = document.getElementById("status");

    document.addEventListener("musickitloaded", async () => {
      try {
        await MusicKit.configure({
          developerToken: DEV_TOKEN,
          app: { name: "valpinkman GitHub Profile", build: "1.0.0" }
        });
        btn.disabled = false;
        btn.textContent = "Sign in with Apple Music";
      } catch (err) {
        status.textContent = "Config error: " + err.message;
      }
    });

    btn.addEventListener("click", async () => {
      btn.disabled = true;
      status.textContent = "Waiting for Apple sign-in...";
      try {
        const music = MusicKit.getInstance();
        const userToken = await music.authorize();
        await fetch("/token", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ userToken })
        });
        status.textContent = "Token captured! You can close this tab.";
      } catch (err) {
        btn.disabled = false;
        status.textContent = "Auth failed: " + err.message;
      }
    });
  </script>
</body>
</html>
"""


def set_gh_secret(repo: str, name: str, value: str) -> None:
    subprocess.run(
        ["gh", "secret", "set", name, "-R", repo],
        input=value.encode("utf-8"),
        check=True,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Capture Apple Music User Token locally via MusicKit JS.")
    parser.add_argument("--team-id", required=True, help="10-character Apple Developer Team ID")
    parser.add_argument("--key-id", required=True, help="10-character MusicKit Key ID")
    parser.add_argument("--key-path", required=True, help="Path to downloaded AuthKey_XXXX.p8 file")
    parser.add_argument("--port", type=int, default=8765, help="Local callback port (default: 8765)")
    parser.add_argument("--set-secrets", action="store_true", help="Upload all 4 secrets to GitHub via gh CLI")
    parser.add_argument("--repo", default="valpinkman/valpinkman", help="Target GitHub repo for --set-secrets")
    args = parser.parse_args()

    with open(os.path.expanduser(args.key_path), "r", encoding="utf-8") as handle:
        private_key = handle.read().strip()

    dev_token = mint_developer_token(args.team_id, args.key_id, private_key, ttl_seconds=3600)
    page_bytes = HTML_TEMPLATE.replace("__DEV_TOKEN__", json.dumps(dev_token)).encode("utf-8")

    captured = {"token": None}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_GET(self):
            if self.path != "/":
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(page_bytes)))
            self.end_headers()
            self.wfile.write(page_bytes)

        def do_POST(self):
            if self.path != "/token":
                self.send_response(404)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            captured["token"] = body.get("userToken")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
            done.set()

    server = http.server.HTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}/"
    print(f"Opening {url} in your browser...")
    webbrowser.open(url)

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    done.wait()
    server.shutdown()

    user_token = captured["token"]
    if not user_token:
        print("No token received.", file=sys.stderr)
        return 1

    if args.set_secrets:
        set_gh_secret(args.repo, "APPLE_TEAM_ID", args.team_id)
        set_gh_secret(args.repo, "APPLE_KEY_ID", args.key_id)
        set_gh_secret(args.repo, "APPLE_PRIVATE_KEY", private_key)
        set_gh_secret(args.repo, "APPLE_MUSIC_USER_TOKEN", user_token)
        print(f"All 4 Apple Music secrets uploaded to {args.repo}.")
    else:
        print("\nAPPLE_MUSIC_USER_TOKEN captured:")
        print(user_token)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
