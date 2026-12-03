#!/usr/bin/env python3
"""Generate dark and light Now Playing SVGs from Last.fm recent tracks."""

import argparse
import base64
import html
import json
import os
import sys
import time
import urllib.parse
import urllib.request

LASTFM_PLACEHOLDER_HASH = "2a96cbd8b46e442fc41c2b86b821562f"
USER_AGENT = "valpinkman-profile-now-playing/1.0"


def fetch_json(url: str, timeout: int = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_image_data_uri(url: str, timeout: int = 15) -> str | None:
    if not url or LASTFM_PLACEHOLDER_HASH in url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_type = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
            if not content_type.startswith("image/"):
                return None
            data = base64.b64encode(resp.read()).decode("ascii")
            return f"data:{content_type};base64,{data}"
    except Exception:
        return None


def fetch_itunes_artwork(artist: str, title: str) -> str | None:
    try:
        term = urllib.parse.quote(f"{artist} {title}")
        url = f"https://itunes.apple.com/search?term={term}&media=music&entity=song&limit=1"
        payload = fetch_json(url, timeout=10)
        results = payload.get("results") or []
        if not results:
            return None
        art_url = results[0].get("artworkUrl100", "")
        if art_url:
            art_url = art_url.replace("100x100bb", "300x300bb")
            return fetch_image_data_uri(art_url, timeout=10)
    except Exception:
        return None
    return None


def fetch_recent_track(username: str, api_key: str) -> dict:
    params = urllib.parse.urlencode(
        {
            "method": "user.getrecenttracks",
            "user": username,
            "api_key": api_key,
            "format": "json",
            "limit": "1",
        }
    )
    data = fetch_json(f"https://ws.audioscrobbler.com/2.0/?{params}")
    tracks = data.get("recenttracks", {}).get("track", [])
    if isinstance(tracks, dict):
        tracks = [tracks]
    if not tracks:
        raise RuntimeError(f"No recent tracks found for Last.fm user '{username}'")

    track = tracks[0]
    title = track.get("name") or "Unknown Track"
    artist = (track.get("artist") or {}).get("#text") or "Unknown Artist"
    album = (track.get("album") or {}).get("#text") or ""
    now_playing = (track.get("@attr") or {}).get("nowplaying") == "true"

    played_ts = None
    if not now_playing:
        uts = (track.get("date") or {}).get("uts")
        if uts and str(uts).isdigit():
            played_ts = int(uts)

    images = track.get("image") or []
    art_url = ""
    for size in ("extralarge", "large", "medium"):
        match = next((img.get("#text") for img in images if img.get("size") == size and img.get("#text")), None)
        if match:
            art_url = match
            break

    art_data_uri = fetch_image_data_uri(art_url) or fetch_itunes_artwork(artist, title)

    return {
        "title": title,
        "artist": artist,
        "album": album,
        "now_playing": now_playing,
        "played_ts": played_ts,
        "art_data_uri": art_data_uri,
        "username": username,
    }


def relative_time(played_ts: int | None) -> str:
    if not played_ts:
        return "RECENTLY PLAYED"
    delta = max(0, int(time.time()) - played_ts)
    if delta < 90:
        return "LAST PLAYED · JUST NOW"
    if delta < 3600:
        return f"LAST PLAYED · {delta // 60}M AGO"
    if delta < 86400:
        return f"LAST PLAYED · {delta // 3600}H AGO"
    return f"LAST PLAYED · {delta // 86400}D AGO"


def truncate(text: str, max_len: int) -> str:
    text = text.strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def render_svg(track: dict, theme: str) -> str:
    is_dark = theme == "dark"
    now_playing = track["now_playing"]

    if is_dark:
        bg0, bg1, bg2 = "#0d1117", "#11161f", "#161210"
        border = "#30363d"
        grid_stroke = "#ffffff"
        grid_opacity = "0.025"
        glow_opacity = "0.14"
        status_color = "#FF8205" if now_playing else "#8b949e"
        dot_color = "#FF8205" if now_playing else "#6e7681"
        title_color = "#f0f6fc"
        sub_color = "#c9d1d9"
        muted_color = "#6e7681"
        art_bg = "#161b22"
        art_ring = "#30363d"
    else:
        bg0, bg1, bg2 = "#ffffff", "#fbfbfc", "#fff7f0"
        border = "#d0d7de"
        grid_stroke = "#000000"
        grid_opacity = "0.03"
        glow_opacity = "0.12"
        status_color = "#FA500F" if now_playing else "#656d76"
        dot_color = "#FA500F" if now_playing else "#8c959f"
        title_color = "#1f2328"
        sub_color = "#24292f"
        muted_color = "#656d76"
        art_bg = "#f3f4f6"
        art_ring = "#d0d7de"

    status_label = "NOW PLAYING · APPLE MUSIC" if now_playing else f"{relative_time(track['played_ts'])} · APPLE MUSIC"
    title = html.escape(truncate(track["title"], 40))
    artist = html.escape(truncate(track["artist"], 30))
    album = html.escape(truncate(track["album"], 28)) if track["album"] else ""

    if album:
        subtitle_svg = f'{artist}<tspan fill="{muted_color}">  ·  </tspan><tspan fill="{muted_color}">{album}</tspan>'
    else:
        subtitle_svg = artist

    if track["art_data_uri"]:
        artwork_svg = (
            f'<image href="{track["art_data_uri"]}" x="20" y="20" width="80" height="80" '
            f'preserveAspectRatio="xMidYMid slice" clip-path="url(#artClip)"/>'
        )
    else:
        artwork_svg = f"""
    <rect x="20" y="20" width="80" height="80" rx="10" fill="{art_bg}"/>
    <circle cx="60" cy="60" r="24" fill="none" stroke="{art_ring}" stroke-width="2"/>
    <circle cx="60" cy="60" r="15" fill="none" stroke="#FF8205" stroke-width="1.5" opacity="0.65"/>
    <circle cx="60" cy="60" r="5" fill="#FF8205"/>"""

    if now_playing:
        eq_css = """
      .dot { animation: dotPulse 1.6s ease-in-out infinite; }
      @keyframes dotPulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.35; } }
      .eq { transform-box: fill-box; transform-origin: bottom center; }
      .eq1 { animation: eqA 1.1s ease-in-out infinite; }
      .eq2 { animation: eqB 0.9s ease-in-out infinite; }
      .eq3 { animation: eqC 1.25s ease-in-out infinite; }
      .eq4 { animation: eqB 1.0s ease-in-out 0.2s infinite; }
      .eq5 { animation: eqA 1.15s ease-in-out 0.35s infinite; }
      @keyframes eqA { 0%, 100% { transform: scaleY(0.35); } 50% { transform: scaleY(1); } }
      @keyframes eqB { 0%, 100% { transform: scaleY(0.85); } 50% { transform: scaleY(0.25); } }
      @keyframes eqC { 0%, 100% { transform: scaleY(0.45); } 45% { transform: scaleY(1); } 75% { transform: scaleY(0.3); } }"""
        bars = [
            ("eq eq1", 0, 12, 44, "#FFD800"),
            ("eq eq2", 14, 0, 56, "#FFAF00"),
            ("eq eq3", 28, 6, 50, "#FF8205"),
            ("eq eq4", 42, 16, 40, "#FA500F"),
            ("eq eq5", 56, 22, 34, "#E10500"),
        ]
    else:
        eq_css = ""
        bars = [
            ("", 0, 34, 22, "#FFD800"),
            ("", 14, 24, 32, "#FFAF00"),
            ("", 28, 30, 26, "#FF8205"),
            ("", 42, 38, 18, "#FA500F"),
            ("", 56, 42, 14, "#E10500"),
        ]

    eq_rects = "\n      ".join(
        f'<rect class="{cls}" x="{x}" y="{y}" width="8" height="{h}" rx="2" fill="{color}" opacity="{1 if now_playing else 0.75}"/>'
        for cls, x, y, h, color in bars
    )

    aria_label = html.escape(f"{track['title']} by {track['artist']}")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 120" width="840" height="120" role="img" aria-label="{aria_label}">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{bg0}"/>
      <stop offset="60%" stop-color="{bg1}"/>
      <stop offset="100%" stop-color="{bg2}"/>
    </linearGradient>
    <linearGradient id="accent" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#FFD800"/>
      <stop offset="35%" stop-color="#FFAF00"/>
      <stop offset="70%" stop-color="#FF8205"/>
      <stop offset="100%" stop-color="#FA500F"/>
    </linearGradient>
    <radialGradient id="glow" cx="90%" cy="50%" r="45%">
      <stop offset="0%" stop-color="#FF8205" stop-opacity="{glow_opacity}"/>
      <stop offset="100%" stop-color="{bg0}" stop-opacity="0"/>
    </radialGradient>
    <pattern id="grid" width="24" height="24" patternUnits="userSpaceOnUse">
      <path d="M 24 0 L 0 0 0 24" fill="none" stroke="{grid_stroke}" stroke-opacity="{grid_opacity}" stroke-width="1"/>
    </pattern>
    <clipPath id="cardClip">
      <rect x="0.5" y="0.5" width="839" height="119" rx="14"/>
    </clipPath>
    <clipPath id="artClip">
      <rect x="20" y="20" width="80" height="80" rx="10"/>
    </clipPath>
    <style>
      .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace; }}
      .sans {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }}{eq_css}
    </style>
  </defs>

  <g clip-path="url(#cardClip)">
    <rect width="840" height="120" fill="url(#bg)"/>
    <rect width="840" height="120" fill="url(#grid)"/>
    <rect width="840" height="120" fill="url(#glow)"/>
    <rect x="0" y="0" width="840" height="2.5" fill="url(#accent)"/>

    {artwork_svg}
    <rect x="20.5" y="20.5" width="79" height="79" rx="10" fill="none" stroke="{art_ring}" stroke-width="1"/>

    <circle class="dot" cx="124" cy="34" r="4" fill="{dot_color}"/>
    <text x="136" y="38" class="mono" font-size="11" font-weight="600" letter-spacing="0.8" fill="{status_color}">{html.escape(status_label)}</text>

    <text x="120" y="68" class="sans" font-size="22" font-weight="700" fill="{title_color}" letter-spacing="-0.3">{title}</text>
    <text x="120" y="92" class="mono" font-size="13" fill="{sub_color}">{subtitle_svg}</text>

    <g transform="translate(744, 32)">
      {eq_rects}
    </g>
  </g>

  <rect x="0.5" y="0.5" width="839" height="119" rx="14" fill="none" stroke="{border}" stroke-width="1"/>
</svg>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Now Playing SVGs from Last.fm.")
    parser.add_argument("--out", default="dist", help="Output directory")
    parser.add_argument("--demo", action="store_true", help="Generate sample SVGs without calling Last.fm")
    args = parser.parse_args()

    if args.demo:
        track = {
            "title": "Baddadan (feat. IRAH, Flowdan, Trigga & Takura)",
            "artist": "Chase & Status, Bou",
            "album": "2 RUFF, Vol. 1",
            "now_playing": True,
            "played_ts": None,
            "art_data_uri": fetch_itunes_artwork("Chase & Status", "Baddadan"),
            "username": "valpinkman",
        }
    else:
        username = os.environ.get("LASTFM_USERNAME", "").strip()
        api_key = os.environ.get("LASTFM_API_KEY", "").strip()
        if not username or not api_key:
            print("LASTFM_USERNAME or LASTFM_API_KEY not set; skipping generation.", file=sys.stderr)
            return 0
        track = fetch_recent_track(username, api_key)

    os.makedirs(args.out, exist_ok=True)
    for theme in ("dark", "light"):
        out_path = os.path.join(args.out, f"now-playing-{theme}.svg")
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(render_svg(track, theme))
        print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
