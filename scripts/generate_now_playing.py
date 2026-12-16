#!/usr/bin/env python3
"""Generate dark and light Recent Rotation SVGs directly from the Apple Music API."""

import argparse
import base64
import html
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request

USER_AGENT = "valpinkman-profile-now-playing/1.0"
DEFAULT_TRACK_COUNT = 5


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


def shrink_image_bytes(raw: bytes, content_type: str, max_px: int = 128) -> tuple[bytes, str]:
    """Resize oversized artwork (e.g. multi-MB iCloud library blobs) to a crisp thumbnail."""
    if len(raw) <= 20_000:
        return raw, content_type
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.fit(img.convert("RGB"), (max_px, max_px), method=Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=82, optimize=True)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        pass

    magick = shutil.which("magick") or shutil.which("convert")
    if magick:
        try:
            proc = subprocess.run(
                [magick, "-", "-resize", f"{max_px}x{max_px}^", "-gravity", "center", "-extent", f"{max_px}x{max_px}", "-quality", "82", "jpeg:-"],
                input=raw,
                capture_output=True,
                check=True,
                timeout=10,
            )
            if proc.stdout:
                return proc.stdout, "image/jpeg"
        except Exception:
            pass
    return raw, content_type


def fetch_image_data_uri(url: str, timeout: int = 15) -> str | None:
    if not url:
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_type = resp.headers.get("Content-Type", "image/jpeg").split(";")[0].strip()
            if not content_type.startswith("image/"):
                return None
            raw, content_type = shrink_image_bytes(resp.read(), content_type)
            data = base64.b64encode(raw).decode("ascii")
            return f"data:{content_type};base64,{data}"
    except Exception:
        return None


def fetch_apple_music_recent_tracks(developer_token: str, user_token: str, limit: int = 10) -> list[dict]:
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


def fetch_itunes_artwork(artist: str, title: str) -> str | None:
    try:
        term = urllib.parse.quote(f"{artist} {title}")
        url = f"https://itunes.apple.com/search?term={term}&media=music&entity=song&limit=1"
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        results = payload.get("results") or []
        if not results:
            return None
        art_url = results[0].get("artworkUrl100", "")
        if art_url:
            return fetch_image_data_uri(art_url.replace("100x100bb", "128x128bb"), timeout=10)
    except Exception:
        return None
    return None


def build_rotation_tracks(items: list[dict], count: int = DEFAULT_TRACK_COUNT) -> list[dict]:
    tracks: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in items:
        attrs = item.get("attributes") or {}
        title = (attrs.get("name") or "Unknown Track").strip()
        artist = (attrs.get("artistName") or "Unknown Artist").strip()
        key = (title.lower(), artist.lower())
        if key in seen:
            continue
        seen.add(key)

        album = (attrs.get("albumName") or "").strip()
        duration_ms = attrs.get("durationInMillis")
        art_template = (attrs.get("artwork") or {}).get("url") or ""
        art_url = art_template.replace("{w}", "128").replace("{h}", "128") if art_template else ""
        art_data_uri = fetch_image_data_uri(art_url) or fetch_itunes_artwork(artist, title)

        tracks.append(
            {
                "title": title,
                "artist": artist,
                "album": album,
                "duration_ms": duration_ms if isinstance(duration_ms, int) else None,
                "art_data_uri": art_data_uri,
            }
        )
        if len(tracks) >= count:
            break
    return tracks


def format_duration(duration_ms: int | None) -> str:
    if not duration_ms or duration_ms <= 0:
        return ""
    total_sec = duration_ms // 1000
    minutes, seconds = divmod(total_sec, 60)
    return f"{minutes}:{seconds:02d}"


def truncate(text: str, max_len: int) -> str:
    text = text.strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def render_svg(tracks: list[dict], theme: str) -> str:
    is_dark = theme == "dark"

    if is_dark:
        bg0, bg1, bg2 = "#0d1117", "#11161f", "#161210"
        border = "#30363d"
        divider = "#21262d"
        grid_stroke = "#ffffff"
        grid_opacity = "0.025"
        glow_opacity = "0.14"
        accent_color = "#FF8205"
        title_color = "#f0f6fc"
        sub_color = "#c9d1d9"
        muted_color = "#6e7681"
        art_bg = "#161b22"
        art_ring = "#30363d"
    else:
        bg0, bg1, bg2 = "#ffffff", "#fbfbfc", "#fff7f0"
        border = "#d0d7de"
        divider = "#eaeef2"
        grid_stroke = "#000000"
        grid_opacity = "0.03"
        glow_opacity = "0.12"
        accent_color = "#FA500F"
        title_color = "#1f2328"
        sub_color = "#24292f"
        muted_color = "#656d76"
        art_bg = "#f3f4f6"
        art_ring = "#d0d7de"

    header_h = 46
    row_h = 62
    bottom_pad = 10
    total_h = header_h + len(tracks) * row_h + bottom_pad

    clip_defs: list[str] = []
    rows_svg: list[str] = []

    for idx, track in enumerate(tracks):
        row_y = header_h + idx * row_h
        art_x = 52
        art_y = row_y + 9
        art_size = 44
        clip_id = f"artClip{idx}"
        clip_defs.append(f'<clipPath id="{clip_id}"><rect x="{art_x}" y="{art_y}" width="{art_size}" height="{art_size}" rx="7"/></clipPath>')

        if idx > 0:
            rows_svg.append(f'<line x1="20" y1="{row_y}" x2="820" y2="{row_y}" stroke="{divider}" stroke-width="1"/>')

        num_color = accent_color if idx == 0 else muted_color
        rows_svg.append(
            f'<text x="24" y="{row_y + 35}" class="mono" font-size="12" font-weight="600" fill="{num_color}">{idx + 1:02d}</text>'
        )

        if track["art_data_uri"]:
            rows_svg.append(
                f'<image href="{track["art_data_uri"]}" x="{art_x}" y="{art_y}" width="{art_size}" height="{art_size}" '
                f'preserveAspectRatio="xMidYMid slice" clip-path="url(#{clip_id})"/>'
            )
        else:
            cx = art_x + art_size // 2
            cy = art_y + art_size // 2
            rows_svg.append(
                f'<rect x="{art_x}" y="{art_y}" width="{art_size}" height="{art_size}" rx="7" fill="{art_bg}"/>'
                f'<circle cx="{cx}" cy="{cy}" r="13" fill="none" stroke="{art_ring}" stroke-width="1.5"/>'
                f'<circle cx="{cx}" cy="{cy}" r="7.5" fill="none" stroke="{accent_color}" stroke-width="1.2" opacity="0.65"/>'
                f'<circle cx="{cx}" cy="{cy}" r="2.8" fill="{accent_color}"/>'
            )
        rows_svg.append(
            f'<rect x="{art_x + 0.5}" y="{art_y + 0.5}" width="{art_size - 1}" height="{art_size - 1}" rx="7" fill="none" stroke="{art_ring}" stroke-width="1"/>'
        )

        title = html.escape(truncate(track["title"], 52))
        artist = html.escape(truncate(track["artist"], 34))
        album = html.escape(truncate(track["album"], 34)) if track["album"] else ""
        if album:
            subtitle_svg = f'{artist}<tspan fill="{muted_color}">  ·  </tspan><tspan fill="{muted_color}">{album}</tspan>'
        else:
            subtitle_svg = artist

        rows_svg.append(
            f'<text x="112" y="{row_y + 27}" class="sans" font-size="15.5" font-weight="600" fill="{title_color}" letter-spacing="-0.15">{title}</text>'
        )
        rows_svg.append(
            f'<text x="112" y="{row_y + 46}" class="mono" font-size="12" fill="{sub_color}">{subtitle_svg}</text>'
        )

        dur = format_duration(track.get("duration_ms"))
        if dur:
            rows_svg.append(
                f'<text x="816" y="{row_y + 35}" text-anchor="end" class="mono" font-size="12" fill="{muted_color}">{dur}</text>'
            )

    bars = [
        ("eq eq1", 0, 5, 13, "#FFD800"),
        ("eq eq2", 8, 0, 18, "#FFAF00"),
        ("eq eq3", 16, 3, 15, "#FF8205"),
        ("eq eq4", 24, 6, 12, "#FA500F"),
        ("eq eq5", 32, 8, 10, "#E10500"),
    ]
    eq_rects = "\n      ".join(
        f'<rect class="{cls}" x="{x}" y="{y}" width="5" height="{h}" rx="1.5" fill="{color}"/>'
        for cls, x, y, h, color in bars
    )

    summary = ", ".join(f"{t['title']} by {t['artist']}" for t in tracks)
    aria_label = html.escape(f"Recent Rotation on Apple Music: {summary}")
    clips_block = "\n    ".join(clip_defs)
    rows_block = "\n    ".join(rows_svg)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 {total_h}" width="840" height="{total_h}" role="img" aria-label="{aria_label}">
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
    <radialGradient id="glow" cx="92%" cy="15%" r="45%">
      <stop offset="0%" stop-color="#FF8205" stop-opacity="{glow_opacity}"/>
      <stop offset="100%" stop-color="{bg0}" stop-opacity="0"/>
    </radialGradient>
    <pattern id="grid" width="24" height="24" patternUnits="userSpaceOnUse">
      <path d="M 24 0 L 0 0 0 24" fill="none" stroke="{grid_stroke}" stroke-opacity="{grid_opacity}" stroke-width="1"/>
    </pattern>
    <clipPath id="cardClip">
      <rect x="0.5" y="0.5" width="839" height="{total_h - 1}" rx="14"/>
    </clipPath>
    {clips_block}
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
    <rect width="840" height="{total_h}" fill="url(#bg)"/>
    <rect width="840" height="{total_h}" fill="url(#grid)"/>
    <rect width="840" height="{total_h}" fill="url(#glow)"/>
    <rect x="0" y="0" width="840" height="2.5" fill="url(#accent)"/>

    <circle class="dot" cx="28" cy="24" r="4" fill="{accent_color}"/>
    <text x="40" y="28" class="mono" font-size="11.5" font-weight="600" letter-spacing="0.8" fill="{accent_color}">RECENT ROTATION · APPLE MUSIC</text>
    <g transform="translate(778, 14)">
      {eq_rects}
    </g>
    <line x1="0" y1="{header_h}" x2="840" y2="{header_h}" stroke="{border}" stroke-width="1"/>

    {rows_block}
  </g>

  <rect x="0.5" y="0.5" width="839" height="{total_h - 1}" rx="14" fill="none" stroke="{border}" stroke-width="1"/>
</svg>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Recent Rotation SVGs from Apple Music API.")
    parser.add_argument("--out", default="dist", help="Output directory")
    parser.add_argument("--count", type=int, default=DEFAULT_TRACK_COUNT, help="Number of tracks to render")
    parser.add_argument("--demo", action="store_true", help="Generate sample SVGs without calling Apple Music")
    parser.add_argument("--dump-recent", type=int, default=0, help="Print N recently played tracks from Apple Music")
    args = parser.parse_args()

    if args.demo:
        tracks = [
            {"title": "Chasing Rainbows", "artist": "Pretty Lights", "album": "A Trip Thru Time Fantastic", "duration_ms": 326187, "art_data_uri": None},
            {"title": "Language", "artist": "Porter Robinson", "album": "PorterRobinson Various", "duration_ms": 368587, "art_data_uri": None},
            {"title": "Bodybag", "artist": "Modestep", "album": "Give Up The Ghost", "duration_ms": 215482, "art_data_uri": None},
            {"title": "What Was I Made For?", "artist": "Enter Shikari", "album": "What Was I Made For? - Single", "duration_ms": 203000, "art_data_uri": None},
        ][: args.count]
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
        items = fetch_apple_music_recent_tracks(dev_token, user_token, limit=10)
        tracks = build_rotation_tracks(items, count=args.count)

    os.makedirs(args.out, exist_ok=True)
    for theme in ("dark", "light"):
        out_path = os.path.join(args.out, f"now-playing-{theme}.svg")
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(render_svg(tracks, theme))
        print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
