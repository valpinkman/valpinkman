#!/usr/bin/env python3
"""Generate dark and light Now Playing SVGs directly from the Apple Music API."""

import argparse
import base64
import html
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

USER_AGENT = "valpinkman-profile-now-playing/1.0"


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def der_to_raw_ecdsa_sig(der: bytes, size: int = 32) -> bytes:
    """Convert ASN.1 DER-encoded ECDSA signature to raw IEEE P1363 (r || s) for ES256."""
    idx = 0
    if der[idx] != 0x30:
        raise ValueError("Invalid DER signature: expected SEQUENCE")
    idx += 1
    seq_len = der[idx]
    idx += 1
    if seq_len & 0x80:
        idx += seq_len & 0x7F

    parts = []
    for _ in range(2):
        if der[idx] != 0x02:
            raise ValueError("Invalid DER signature: expected INTEGER")
        idx += 1
        int_len = der[idx]
        idx += 1
        val = der[idx : idx + int_len]
        idx += int_len
        val = val.lstrip(b"\x00")
        if len(val) > size:
            raise ValueError("ECDSA integer larger than expected curve size")
        parts.append(val.rjust(size, b"\x00"))
    return parts[0] + parts[1]


def mint_developer_token(team_id: str, key_id: str, private_key_pem: str, ttl_seconds: int = 3600) -> str:
    """Mint a short-lived ES256 Apple Music Developer Token JWT using openssl."""
    now = int(time.time())
    header = {"alg": "ES256", "kid": key_id}
    payload = {"iss": team_id, "iat": now, "exp": now + ttl_seconds}
    signing_input = f"{b64url(json.dumps(header, separators=(',', ':')).encode())}.{b64url(json.dumps(payload, separators=(',', ':')).encode())}"

    pem = private_key_pem.strip() + "\n"
    key_path = None
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".p8", delete=False) as key_file:
            key_file.write(pem)
            key_path = key_file.name
        os.chmod(key_path, 0o600)

        proc = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", key_path],
            input=signing_input.encode("ascii"),
            capture_output=True,
            check=True,
        )
        raw_sig = der_to_raw_ecdsa_sig(proc.stdout, size=32)
        return f"{signing_input}.{b64url(raw_sig)}"
    finally:
        if key_path and os.path.exists(key_path):
            os.remove(key_path)


def fetch_image_data_uri(url: str, timeout: int = 15) -> str | None:
    if not url:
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


def fetch_apple_music_recent_tracks(developer_token: str, user_token: str, limit: int = 1) -> list[dict]:
    url = f"https://api.music.apple.com/v1/me/recent/played/tracks?limit={limit}"
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {developer_token}",
            "Music-User-Token": user_token,
            "User-Agent": USER_AGENT,
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8"))

    items = payload.get("data") or []
    if not items:
        raise RuntimeError("Apple Music returned no recently played tracks")
    return items


def fetch_apple_music_recent_track(developer_token: str, user_token: str) -> dict:
    items = fetch_apple_music_recent_tracks(developer_token, user_token, limit=1)
    attrs = items[0].get("attributes") or {}
    title = attrs.get("name") or "Unknown Track"
    artist = attrs.get("artistName") or "Unknown Artist"
    album = attrs.get("albumName") or ""

    art_template = (attrs.get("artwork") or {}).get("url") or ""
    art_url = art_template.replace("{w}", "300").replace("{h}", "300") if art_template else ""
    art_data_uri = fetch_image_data_uri(art_url)

    return {
        "title": title,
        "artist": artist,
        "album": album,
        "art_data_uri": art_data_uri,
    }


def truncate(text: str, max_len: int) -> str:
    text = text.strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def render_svg(track: dict, theme: str) -> str:
    is_dark = theme == "dark"

    if is_dark:
        bg0, bg1, bg2 = "#0d1117", "#11161f", "#161210"
        border = "#30363d"
        grid_stroke = "#ffffff"
        grid_opacity = "0.025"
        glow_opacity = "0.14"
        status_color = "#FF8205"
        dot_color = "#FF8205"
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
        status_color = "#FA500F"
        dot_color = "#FA500F"
        title_color = "#1f2328"
        sub_color = "#24292f"
        muted_color = "#656d76"
        art_bg = "#f3f4f6"
        art_ring = "#d0d7de"

    status_label = "RECENTLY PLAYED · APPLE MUSIC"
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

    bars = [
        ("eq eq1", 0, 12, 44, "#FFD800"),
        ("eq eq2", 14, 0, 56, "#FFAF00"),
        ("eq eq3", 28, 6, 50, "#FF8205"),
        ("eq eq4", 42, 16, 40, "#FA500F"),
        ("eq eq5", 56, 22, 34, "#E10500"),
    ]
    eq_rects = "\n      ".join(
        f'<rect class="{cls}" x="{x}" y="{y}" width="8" height="{h}" rx="2" fill="{color}"/>'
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
      .sans {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Helvetica, Arial, sans-serif; }}
      .dot {{ animation: dotPulse 2s ease-in-out infinite; }}
      @keyframes dotPulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: 0.4; }} }}
      .eq {{ transform-box: fill-box; transform-origin: bottom center; }}
      .eq1 {{ animation: eqA 1.1s ease-in-out infinite; }}
      .eq2 {{ animation: eqB 0.9s ease-in-out infinite; }}
      .eq3 {{ animation: eqC 1.25s ease-in-out infinite; }}
      .eq4 {{ animation: eqB 1.0s ease-in-out 0.2s infinite; }}
      .eq5 {{ animation: eqA 1.15s ease-in-out 0.35s infinite; }}
      @keyframes eqA {{ 0%, 100% {{ transform: scaleY(0.35); }} 50% {{ transform: scaleY(1); }} }}
      @keyframes eqB {{ 0%, 100% {{ transform: scaleY(0.85); }} 50% {{ transform: scaleY(0.25); }} }}
      @keyframes eqC {{ 0%, 100% {{ transform: scaleY(0.45); }} 45% {{ transform: scaleY(1); }} 75% {{ transform: scaleY(0.3); }} }}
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
    <text x="136" y="38" class="mono" font-size="11" font-weight="600" letter-spacing="0.8" fill="{status_color}">{status_label}</text>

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
    parser = argparse.ArgumentParser(description="Generate Now Playing SVGs from Apple Music API.")
    parser.add_argument("--out", default="dist", help="Output directory")
    parser.add_argument("--demo", action="store_true", help="Generate sample SVGs without calling Apple Music")
    parser.add_argument("--dump-recent", type=int, default=0, help="Print N recently played tracks from Apple Music")
    args = parser.parse_args()

    if args.demo:
        track = {
            "title": "Baddadan (feat. IRAH, Flowdan, Trigga & Takura)",
            "artist": "Chase & Status, Bou",
            "album": "2 RUFF, Vol. 1",
            "art_data_uri": None,
        }
    else:
        team_id = os.environ.get("APPLE_TEAM_ID", "").strip()
        key_id = os.environ.get("APPLE_KEY_ID", "").strip()
        private_key = os.environ.get("APPLE_PRIVATE_KEY", "").strip()
        user_token = os.environ.get("APPLE_MUSIC_USER_TOKEN", "").strip()

        missing = [
            name
            for name, val in (
                ("APPLE_TEAM_ID", team_id),
                ("APPLE_KEY_ID", key_id),
                ("APPLE_PRIVATE_KEY", private_key),
                ("APPLE_MUSIC_USER_TOKEN", user_token),
            )
            if not val
        ]
        if missing:
            print(f"Missing Apple Music secrets ({', '.join(missing)}); skipping generation.", file=sys.stderr)
            return 0

        dev_token = mint_developer_token(team_id, key_id, private_key)
        if args.dump_recent > 0:
            items = fetch_apple_music_recent_tracks(dev_token, user_token, limit=args.dump_recent)
            print(json.dumps(items, indent=2, ensure_ascii=False))
            return 0
        track = fetch_apple_music_recent_track(dev_token, user_token)

    os.makedirs(args.out, exist_ok=True)
    for theme in ("dark", "light"):
        out_path = os.path.join(args.out, f"now-playing-{theme}.svg")
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(render_svg(track, theme))
        print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
