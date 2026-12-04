#!/usr/bin/env python3
"""Generate dark and light PlayStation Recently Played SVGs via PSNAWP."""

import argparse
import base64
import html
import io
import os
import sys
import urllib.request
from datetime import timedelta

USER_AGENT = "valpinkman-profile-psn-games/1.0"
DEFAULT_GAME_COUNT = 5


def shrink_image_bytes(raw: bytes, content_type: str, max_px: int = 128) -> tuple[bytes, str]:
    """Resize cover artwork to a crisp square thumbnail to keep SVG size compact."""
    try:
        from PIL import Image, ImageOps

        with Image.open(io.BytesIO(raw)) as img:
            img = ImageOps.fit(img.convert("RGB"), (max_px, max_px), method=Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=82, optimize=True)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        return raw, content_type


def fetch_image_data_uri(url: str | None, timeout: int = 15) -> str | None:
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


def format_playtime(duration: timedelta | None) -> str:
    if not duration:
        return ""
    total_minutes = int(duration.total_seconds() // 60)
    if total_minutes <= 0:
        return "< 1m"
    hours, minutes = divmod(total_minutes, 60)
    if hours >= 100:
        return f"{hours}h"
    if hours > 0:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m"


def format_platform(category) -> str:
    val = getattr(category, "value", str(category or "")).lower()
    if "ps5" in val:
        return "PS5"
    if "ps4" in val:
        return "PS4"
    return "PSN"


MEDIA_APP_NAMES = {
    "youtube",
    "prime video",
    "netflix",
    "disney+",
    "spotify",
    "apple tv",
    "twitch",
    "crunchyroll",
    "plex",
    "media gallery",
    "share factory studio",
    "playstation store",
}


def fetch_psn_recent_games(npsso: str, count: int = DEFAULT_GAME_COUNT) -> tuple[list[dict], dict]:
    from psnawp_api import PSNAWP
    from psnawp_api.models.title_stats import PlatformCategory

    psnawp = PSNAWP(npsso)
    client = psnawp.me()

    trophy_meta = {"level": None, "platinum": 0}
    try:
        summary = client.trophy_summary()
        trophy_meta["level"] = getattr(summary, "trophy_level", None)
        earned = getattr(summary, "earned_trophies", None)
        if earned is not None:
            trophy_meta["platinum"] = getattr(earned, "platinum", 0) or 0
    except Exception:
        pass

    raw_titles = []
    for title in client.title_stats(limit=25):
        if title.category not in (PlatformCategory.PS5, PlatformCategory.PS4):
            continue
        if (title.name or "").strip().lower() in MEDIA_APP_NAMES:
            continue
        raw_titles.append(title)
        if len(raw_titles) >= count:
            break
    if not raw_titles:
        raise RuntimeError("PSN returned no recently played games")

    title_ids = [t.title_id for t in raw_titles if t.title_id]
    trophy_by_id: dict[str, dict] = {}
    if title_ids:
        try:
            for tt in client.trophy_titles_for_title(title_ids=title_ids):
                tid = getattr(tt, "np_title_id", None)
                if not tid:
                    continue
                earned = getattr(tt, "earned_trophies", None)
                plat = (getattr(earned, "platinum", 0) or 0) if earned else 0
                progress = getattr(tt, "progress", None)
                existing = trophy_by_id.get(tid)
                if existing is None or (progress or 0) > (existing.get("progress") or 0):
                    trophy_by_id[tid] = {"progress": progress, "platinum": plat > 0}
        except Exception:
            pass

    games: list[dict] = []
    for title in raw_titles:
        tid = title.title_id or ""
        t_info = trophy_by_id.get(tid, {})
        games.append(
            {
                "name": (title.name or "Unknown Game").strip(),
                "platform": format_platform(title.category),
                "playtime": format_playtime(title.play_duration),
                "play_count": title.play_count,
                "progress": t_info.get("progress"),
                "platinum": bool(t_info.get("platinum")),
                "art_data_uri": fetch_image_data_uri(title.image_url),
            }
        )
    return games, trophy_meta


def truncate(text: str, max_len: int) -> str:
    text = text.strip()
    if len(text) <= max_len:
        return text
    return text[: max_len - 1].rstrip() + "…"


def render_svg(games: list[dict], trophy_meta: dict, theme: str) -> str:
    is_dark = theme == "dark"

    if is_dark:
        bg0, bg1, bg2 = "#0d1117", "#101622", "#0e1526"
        border = "#30363d"
        divider = "#21262d"
        grid_stroke = "#ffffff"
        grid_opacity = "0.025"
        glow_opacity = "0.18"
        accent_color = "#4ea1ff"
        plat_color = "#a5d8ff"
        title_color = "#f0f6fc"
        sub_color = "#c9d1d9"
        muted_color = "#6e7681"
        track_bg = "#21262d"
        art_bg = "#161b22"
        art_ring = "#30363d"
    else:
        bg0, bg1, bg2 = "#ffffff", "#fbfcfe", "#f2f7ff"
        border = "#d0d7de"
        divider = "#eaeef2"
        grid_stroke = "#000000"
        grid_opacity = "0.03"
        glow_opacity = "0.14"
        accent_color = "#0070D1"
        plat_color = "#005bb5"
        title_color = "#1f2328"
        sub_color = "#24292f"
        muted_color = "#656d76"
        track_bg = "#d8dee4"
        art_bg = "#f3f4f6"
        art_ring = "#d0d7de"

    header_h = 46
    row_h = 62
    bottom_pad = 10
    total_h = header_h + len(games) * row_h + bottom_pad

    clip_defs: list[str] = []
    rows_svg: list[str] = []

    for idx, game in enumerate(games):
        row_y = header_h + idx * row_h
        art_x = 52
        art_y = row_y + 9
        art_size = 44
        clip_id = f"gameArtClip{idx}"
        clip_defs.append(
            f'<clipPath id="{clip_id}"><rect x="{art_x}" y="{art_y}" width="{art_size}" height="{art_size}" rx="7"/></clipPath>'
        )

        if idx > 0:
            rows_svg.append(f'<line x1="20" y1="{row_y}" x2="820" y2="{row_y}" stroke="{divider}" stroke-width="1"/>')

        num_color = accent_color if idx == 0 else muted_color
        rows_svg.append(
            f'<text x="24" y="{row_y + 35}" class="mono" font-size="12" font-weight="600" fill="{num_color}">{idx + 1:02d}</text>'
        )

        if game["art_data_uri"]:
            rows_svg.append(
                f'<image href="{game["art_data_uri"]}" x="{art_x}" y="{art_y}" width="{art_size}" height="{art_size}" '
                f'preserveAspectRatio="xMidYMid slice" clip-path="url(#{clip_id})"/>'
            )
        else:
            cx = art_x + art_size // 2
            cy = art_y + art_size // 2
            rows_svg.append(
                f'<rect x="{art_x}" y="{art_y}" width="{art_size}" height="{art_size}" rx="7" fill="{art_bg}"/>'
                f'<rect x="{cx - 10}" y="{cy - 6}" width="20" height="12" rx="4" fill="none" stroke="{accent_color}" stroke-width="1.6"/>'
                f'<circle cx="{cx - 4}" cy="{cy}" r="1.6" fill="{accent_color}"/>'
                f'<circle cx="{cx + 4}" cy="{cy}" r="1.6" fill="{accent_color}"/>'
            )
        rows_svg.append(
            f'<rect x="{art_x + 0.5}" y="{art_y + 0.5}" width="{art_size - 1}" height="{art_size - 1}" rx="7" fill="none" stroke="{art_ring}" stroke-width="1"/>'
        )

        name = html.escape(truncate(game["name"], 46))
        meta_parts = [game["platform"]]
        if game["playtime"]:
            meta_parts.append(f"{game['playtime']} played")
        if game.get("play_count"):
            sessions = "session" if game["play_count"] == 1 else "sessions"
            meta_parts.append(f"{game['play_count']} {sessions}")
        meta_text = f'<tspan fill="{accent_color}" font-weight="600">{html.escape(meta_parts[0])}</tspan>'
        for part in meta_parts[1:]:
            meta_text += f'<tspan fill="{muted_color}">  ·  </tspan><tspan fill="{sub_color}">{html.escape(part)}</tspan>'

        rows_svg.append(
            f'<text x="112" y="{row_y + 27}" class="sans" font-size="15.5" font-weight="600" fill="{title_color}" letter-spacing="-0.15">{name}</text>'
        )
        rows_svg.append(
            f'<text x="112" y="{row_y + 46}" class="mono" font-size="12">{meta_text}</text>'
        )

        progress = game.get("progress")
        if progress is not None:
            bar_w = 88
            bar_x = 816 - bar_w
            fill_w = max(2, int(round(bar_w * max(0, min(100, progress)) / 100)))
            label = f"✦ PLAT · {progress}%" if game.get("platinum") else f"{progress}%"
            label_color = plat_color if game.get("platinum") else muted_color
            rows_svg.append(
                f'<text x="816" y="{row_y + 28}" text-anchor="end" class="mono" font-size="11.5" font-weight="600" fill="{label_color}">{label}</text>'
            )
            rows_svg.append(
                f'<rect x="{bar_x}" y="{row_y + 37}" width="{bar_w}" height="5" rx="2.5" fill="{track_bg}"/>'
            )
            rows_svg.append(
                f'<rect x="{bar_x}" y="{row_y + 37}" width="{fill_w}" height="5" rx="2.5" fill="url(#psnBar)"/>'
            )

    right_bits = []
    if trophy_meta.get("level"):
        right_bits.append(f"LVL {trophy_meta['level']}")
    if trophy_meta.get("platinum"):
        right_bits.append(f"✦ {trophy_meta['platinum']} PLAT")
    header_right = html.escape("  ·  ".join(right_bits)) if right_bits else "PSN"

    summary = ", ".join(f"{g['name']} ({g['playtime']})" if g["playtime"] else g["name"] for g in games)
    aria_label = html.escape(f"Recently Played on PlayStation: {summary}")
    clips_block = "\n    ".join(clip_defs)
    rows_block = "\n    ".join(rows_svg)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 840 {total_h}" width="840" height="{total_h}" role="img" aria-label="{aria_label}">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{bg0}"/>
      <stop offset="60%" stop-color="{bg1}"/>
      <stop offset="100%" stop-color="{bg2}"/>
    </linearGradient>
    <linearGradient id="psnAccent" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#003791"/>
      <stop offset="45%" stop-color="#0070D1"/>
      <stop offset="80%" stop-color="#2E9BFF"/>
      <stop offset="100%" stop-color="#7CC4FF"/>
    </linearGradient>
    <linearGradient id="psnBar" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#0070D1"/>
      <stop offset="100%" stop-color="#4ea1ff"/>
    </linearGradient>
    <radialGradient id="glow" cx="92%" cy="15%" r="45%">
      <stop offset="0%" stop-color="#0070D1" stop-opacity="{glow_opacity}"/>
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
      .dot {{ animation: dotPulse 2.2s ease-in-out infinite; }}
      @keyframes dotPulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: 0.4; }} }}
    </style>
  </defs>

  <g clip-path="url(#cardClip)">
    <rect width="840" height="{total_h}" fill="url(#bg)"/>
    <rect width="840" height="{total_h}" fill="url(#grid)"/>
    <rect width="840" height="{total_h}" fill="url(#glow)"/>
    <rect x="0" y="0" width="840" height="2.5" fill="url(#psnAccent)"/>

    <circle class="dot" cx="28" cy="24" r="4" fill="{accent_color}"/>
    <text x="40" y="28" class="mono" font-size="11.5" font-weight="600" letter-spacing="0.8" fill="{accent_color}">RECENTLY PLAYED · PLAYSTATION</text>
    <text x="816" y="28" text-anchor="end" class="mono" font-size="11.5" font-weight="600" letter-spacing="0.6" fill="{muted_color}">{header_right}</text>
    <line x1="0" y1="{header_h}" x2="840" y2="{header_h}" stroke="{border}" stroke-width="1"/>

    {rows_block}
  </g>

  <rect x="0.5" y="0.5" width="839" height="{total_h - 1}" rx="14" fill="none" stroke="{border}" stroke-width="1"/>
</svg>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate PlayStation Recently Played SVGs via PSNAWP.")
    parser.add_argument("--out", default="dist", help="Output directory")
    parser.add_argument("--count", type=int, default=DEFAULT_GAME_COUNT, help="Number of games to render")
    parser.add_argument("--demo", action="store_true", help="Generate sample SVGs without calling PSN")
    args = parser.parse_args()

    if args.demo:
        games = [
            {"name": "Hollow Knight: Silksong", "platform": "PS5", "playtime": "42h 15m", "play_count": 28, "progress": 84, "platinum": False, "art_data_uri": None},
            {"name": "Hollow Knight: Voidheart Edition", "platform": "PS4", "playtime": "91h 40m", "play_count": 64, "progress": 100, "platinum": True, "art_data_uri": None},
            {"name": "Elden Ring", "platform": "PS5", "playtime": "148h", "play_count": 82, "progress": 100, "platinum": True, "art_data_uri": None},
            {"name": "Returnal", "platform": "PS5", "playtime": "36h 10m", "play_count": 21, "progress": 62, "platinum": False, "art_data_uri": None},
            {"name": "Astro Bot", "platform": "PS5", "playtime": "18h 05m", "play_count": 14, "progress": 92, "platinum": False, "art_data_uri": None},
        ][: args.count]
        trophy_meta = {"level": 284, "platinum": 12}
    else:
        npsso = os.environ.get("PSN_NPSSO", "").strip()
        if not npsso:
            print("PSN_NPSSO not set; skipping generation.", file=sys.stderr)
            return 0
        games, trophy_meta = fetch_psn_recent_games(npsso, count=args.count)

    os.makedirs(args.out, exist_ok=True)
    for theme in ("dark", "light"):
        out_path = os.path.join(args.out, f"psn-games-{theme}.svg")
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(render_svg(games, trophy_meta, theme))
        print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
