#!/usr/bin/env python3
"""Generate permanent YSBASE brand logo assets (SVG, supersampled PNG, multi-size ICO).

All vector SVG files and raster PNG/ICO files share the exact same geometric
specification on a 512x512 master canvas:
  - Rounded squircle badge (rx=112) in deep obsidian-cobalt gradient
  - Subtle inner top highlight rim
  - Crisp 3-facet isometric hexagonal database cube with a bold Y core split:
      * Top facet (memory-first hot tier): bright electric cyan -> ice blue
      * Left facet (relational storage): crisp pure white -> cool silver
      * Right facet (durable WAL / HA): vivid cobalt-sky blue
      * Horizontal carved storage-slab seams echoing stacked database plates
"""

from __future__ import annotations

import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_rgba(c1, c2, t: float):
    return tuple(int(round(lerp(c1[i], c2[i], t))) for i in range(4))


def poly_gradient_mask(size: int, pts: list[tuple[float, float]]) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.polygon(pts, fill=255)
    return mask


def linear_gradient(size: int, p1, p2, c1, c2) -> Image.Image:
    # Fast scanline/grid gradient via small image resized with bilinear for speed & smoothness
    gs = 128
    img = Image.new("RGBA", (gs, gs))
    px = img.load()
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    denom = dx * dx + dy * dy
    if denom == 0:
        denom = 1.0
    scale = gs / float(size)
    for y in range(gs):
        sy = (y + 0.5) / scale
        for x in range(gs):
            sx = (x + 0.5) / scale
            t = ((sx - p1[0]) * dx + (sy - p1[1]) * dy) / denom
            if t < 0.0:
                t = 0.0
            elif t > 1.0:
                t = 1.0
            px[x, y] = lerp_rgba(c1, c2, t)
    return img.resize((size, size), Image.Resampling.BILINEAR)


def rounded_rect_mask(size: int, pad: float, radius: float) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle([pad, pad, size - pad, size - pad], radius=radius, fill=255)
    return mask


def render_icon_master(target_size: int = 512, ss: int = 4) -> Image.Image:
    """Render master 512x512 logo mark at 4x supersampling (2048px -> 512px LANCZOS)."""
    S = target_size * ss
    f = float(S) / 512.0

    def pt(x: float, y: float) -> tuple[float, float]:
        return (x * f, y * f)

    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # 1. Background squircle badge with rich deep-navy -> royal-cobalt gradient
    pad = 16.0 * f
    radius = 112.0 * f
    bg_mask = rounded_rect_mask(S, pad, radius)
    bg_grad = linear_gradient(
        S,
        pt(0, 0),
        pt(512, 512),
        (15, 29, 64, 255),     # #0F1D40 deep navy
        (29, 78, 216, 255),    # #1D4ED8 royal cobalt
    )
    canvas.paste(bg_grad, (0, 0), bg_mask)

    # 2. Subtle top-left radial glow inside badge
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([pt(10, -90), pt(430, 310)], fill=(56, 189, 248, 52))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=48 * f))
    glow_clipped = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    glow_clipped.paste(glow, (0, 0), bg_mask)
    canvas = Image.alpha_composite(canvas, glow_clipped)

    # 3. Crisp subtle inner rim border
    rim = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.rounded_rectangle(
        [pad + 2 * f, pad + 2 * f, S - pad - 2 * f, S - pad - 2 * f],
        radius=radius - 2 * f,
        outline=(147, 197, 253, 88),
        width=max(1, int(round(3.5 * f))),
    )
    canvas = Image.alpha_composite(canvas, rim)

    # 4. Isometric hexagonal database cube with bold Y negative-space split
    #    Centered at (256, 260), hex outer radius ~158
    #    Carved gap g creates a crisp unmistakable Y down the middle + slab bevels
    top_pts = [pt(256, 102), pt(386, 177), pt(256, 250), pt(126, 177)]
    left_upper = [pt(116, 195), pt(244, 269), pt(244, 336), pt(116, 262)]
    left_lower = [pt(116, 286), pt(244, 360), pt(244, 412), pt(116, 338)]
    right_upper = [pt(396, 195), pt(268, 269), pt(268, 336), pt(396, 262)]
    right_lower = [pt(396, 286), pt(268, 360), pt(268, 412), pt(396, 338)]

    # Soft drop shadow under the emblem for depth
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    for p in (top_pts, left_upper, left_lower, right_upper, right_lower):
        shifted = [(x, y + 10 * f) for (x, y) in p]
        sd.polygon(shifted, fill=(6, 12, 28, 125))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=12 * f))
    shadow_clipped = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    shadow_clipped.paste(shadow, (0, 0), bg_mask)
    canvas = Image.alpha_composite(canvas, shadow_clipped)

    def paint_facet(pts, p1, p2, c1, c2):
        m = poly_gradient_mask(S, pts)
        g = linear_gradient(S, pt(*p1), pt(*p2), c1, c2)
        layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        layer.paste(g, (0, 0), m)
        return layer

    # Top facet (hot memory tier: bright electric cyan -> ice white)
    canvas = Image.alpha_composite(
        canvas,
        paint_facet(top_pts, (126, 102), (386, 250), (186, 230, 253, 255), (56, 189, 248, 255)),
    )
    # Center geometric Y lightning notch on top diamond (ties directly into the vertical Y stem!)
    y_stem_pts = [pt(256, 140), pt(320, 177), pt(256, 214), pt(192, 177)]
    canvas = Image.alpha_composite(
        canvas,
        paint_facet(y_stem_pts, (256, 140), (256, 214), (255, 255, 255, 240), (224, 242, 254, 220)),
    )
    # Left slabs (pure crisp white -> cool silver)
    canvas = Image.alpha_composite(
        canvas,
        paint_facet(left_upper, (116, 195), (244, 336), (255, 255, 255, 255), (226, 232, 240, 255)),
    )
    canvas = Image.alpha_composite(
        canvas,
        paint_facet(left_lower, (116, 286), (244, 412), (241, 245, 249, 255), (203, 213, 225, 255)),
    )
    # Right slabs (electric azure -> bright cobalt)
    canvas = Image.alpha_composite(
        canvas,
        paint_facet(right_upper, (396, 195), (268, 336), (125, 211, 252, 255), (56, 189, 248, 255)),
    )
    canvas = Image.alpha_composite(
        canvas,
        paint_facet(right_lower, (396, 286), (268, 412), (96, 165, 250, 255), (59, 130, 246, 255)),
    )

    return canvas.resize((target_size, target_size), Image.Resampling.LANCZOS)


def svg_icon() -> str:
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="YSBASE logo">
  <defs>
    <linearGradient id="ys-bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0F1D40"/>
      <stop offset="100%" stop-color="#1D4ED8"/>
    </linearGradient>
    <radialGradient id="ys-glow" cx="35%" cy="18%" r="55%">
      <stop offset="0%" stop-color="#38BDF8" stop-opacity="0.30"/>
      <stop offset="100%" stop-color="#38BDF8" stop-opacity="0"/>
    </radialGradient>
    <linearGradient id="ys-top" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#BAE6FD"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
    <linearGradient id="ys-core" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#FFFFFF"/>
      <stop offset="100%" stop-color="#E0F2FE"/>
    </linearGradient>
    <linearGradient id="ys-l1" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#FFFFFF"/>
      <stop offset="100%" stop-color="#E2E8F0"/>
    </linearGradient>
    <linearGradient id="ys-l2" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#F1F5F9"/>
      <stop offset="100%" stop-color="#CBD5E1"/>
    </linearGradient>
    <linearGradient id="ys-r1" x1="100%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#7DD3FC"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
    <linearGradient id="ys-r2" x1="100%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#60A5FA"/>
      <stop offset="100%" stop-color="#3B82F6"/>
    </linearGradient>
  </defs>
  <rect x="16" y="16" width="480" height="480" rx="112" fill="url(#ys-bg)"/>
  <rect x="16" y="16" width="480" height="480" rx="112" fill="url(#ys-glow)"/>
  <rect x="18" y="18" width="476" height="476" rx="110" fill="none" stroke="#93C5FD" stroke-opacity="0.35" stroke-width="3.5"/>
  <g transform="translate(0,10)" opacity="0.35" fill="#060C1C">
    <polygon points="256,102 386,177 256,250 126,177"/>
    <polygon points="116,195 244,269 244,336 116,262"/>
    <polygon points="116,286 244,360 244,412 116,338"/>
    <polygon points="396,195 268,269 268,336 396,262"/>
    <polygon points="396,286 268,360 268,412 396,338"/>
  </g>
  <polygon points="256,102 386,177 256,250 126,177" fill="url(#ys-top)"/>
  <polygon points="256,140 320,177 256,214 192,177" fill="url(#ys-core)"/>
  <polygon points="116,195 244,269 244,336 116,262" fill="url(#ys-l1)"/>
  <polygon points="116,286 244,360 244,412 116,338" fill="url(#ys-l2)"/>
  <polygon points="396,195 268,269 268,336 396,262" fill="url(#ys-r1)"/>
  <polygon points="396,286 268,360 268,412 396,338" fill="url(#ys-r2)"/>
</svg>
"""


def svg_wordmark(dark_bg: bool) -> str:
    fg = "#F1F5F9" if dark_bg else "#0F172A"
    accent = "#38BDF8" if dark_bg else "#2563EB"
    sub = "#94A3B8" if dark_bg else "#64748B"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 160" width="640" height="160" role="img" aria-label="YSBASE - Memory-First Hybrid SQL Engine">
  <defs>
    <linearGradient id="ysw-bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0F1D40"/>
      <stop offset="100%" stop-color="#1D4ED8"/>
    </linearGradient>
    <linearGradient id="ysw-top" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#BAE6FD"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
    <linearGradient id="ysw-r1" x1="100%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#7DD3FC"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
    <linearGradient id="ysw-r2" x1="100%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#60A5FA"/>
      <stop offset="100%" stop-color="#3B82F6"/>
    </linearGradient>
  </defs>
  <g transform="translate(14,14) scale(0.258)">
    <rect x="16" y="16" width="480" height="480" rx="112" fill="url(#ysw-bg)"/>
    <rect x="18" y="18" width="476" height="476" rx="110" fill="none" stroke="#93C5FD" stroke-opacity="0.35" stroke-width="3.5"/>
    <polygon points="256,102 386,177 256,250 126,177" fill="url(#ysw-top)"/>
    <polygon points="256,140 320,177 256,214 192,177" fill="#FFFFFF" opacity="0.92"/>
    <polygon points="116,195 244,269 244,336 116,262" fill="#FFFFFF"/>
    <polygon points="116,286 244,360 244,412 116,338" fill="#E2E8F0"/>
    <polygon points="396,195 268,269 268,336 396,262" fill="url(#ysw-r1)"/>
    <polygon points="396,286 268,360 268,412 396,338" fill="url(#ysw-r2)"/>
  </g>
  <text x="174" y="88" font-family="system-ui, -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif" font-size="68" font-weight="800" letter-spacing="4" fill="{fg}">YS<tspan fill="{accent}">BASE</tspan></text>
  <text x="177" y="122" font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace" font-size="16" font-weight="600" letter-spacing="3.5" fill="{sub}">MEMORY-FIRST HYBRID SQL ENGINE</text>
</svg>
"""


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)

    # 1. Write master SVG icon + adaptive README wordmarks
    (ASSETS / "ysbase-icon.svg").write_text(svg_icon(), encoding="utf-8")
    (ASSETS / "ysbase-logo.svg").write_text(svg_wordmark(dark_bg=False), encoding="utf-8")
    (ASSETS / "ysbase-logo-dark.svg").write_text(svg_wordmark(dark_bg=True), encoding="utf-8")

    # 2. Render supersampled 512x512 PNG + companion sizes
    master = render_icon_master(target_size=512, ss=4)
    master.save(ASSETS / "ysbase-icon.png", format="PNG", optimize=True)
    for sz in (256, 64, 32):
        master.resize((sz, sz), Image.Resampling.LANCZOS).save(
            ASSETS / f"ysbase-{sz}.png", format="PNG", optimize=True
        )

    # 3. Multi-resolution Windows ICO (16..256 px)
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.save(ASSETS / "ysbase.ico", format="ICO", sizes=ico_sizes)

    print("Generated YSBASE brand assets:")
    for p in sorted(ASSETS.iterdir()):
        print(f"  {p.relative_to(ROOT)} ({p.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
