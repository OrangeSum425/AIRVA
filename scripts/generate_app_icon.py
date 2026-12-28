"""Generate crisp multi-resolution AIRVA Windows icon (AIRVA.ico + AIRVA.png).

Style: Classic solid dark graphite (#141414) rounded square with clean warm-gold (#F1BC59)
architectural 'A' glyph and mint (#6ACEB0) precision verification dot. Zero blur or neon glow.
"""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw

OUT_DIR = Path(__file__).resolve().parent.parent / "desktop" / "assets"


def render_icon(size: int) -> Image.Image:
    # Draw at 4x supersampling for crisp anti-aliased edges
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(s * 0.05)
    radius = int(s * 0.22)
    border_w = max(2, int(s * 0.025))

    # Solid dark graphite rounded square + subtle solid border
    draw.rounded_rectangle(
        [pad, pad, s - pad, s - pad],
        radius=radius,
        fill=(20, 20, 20, 255),
        outline=(56, 56, 54, 255),
        width=border_w,
    )

    # Geometric architectural 'A' in warm gold (#F1BC59)
    gold = (241, 188, 89, 255)
    mid_x = s // 2
    apex_y = int(s * 0.23)
    bot_y = int(s * 0.76)
    left_x = int(s * 0.25)
    right_x = int(s * 0.75)
    bar_y = int(s * 0.60)
    stroke = max(4, int(s * 0.095))

    # Left & right inclined legs of 'A'
    draw.line([(mid_x, apex_y), (left_x, bot_y)], fill=gold, width=stroke)
    draw.line([(mid_x, apex_y), (right_x, bot_y)], fill=gold, width=stroke)
    # Rounded apex & feet caps
    r_cap = stroke // 2
    draw.ellipse([mid_x - r_cap, apex_y - r_cap, mid_x + r_cap, apex_y + r_cap], fill=gold)
    draw.ellipse([left_x - r_cap, bot_y - r_cap, left_x + r_cap, bot_y + r_cap], fill=gold)
    draw.ellipse([right_x - r_cap, bot_y - r_cap, right_x + r_cap, bot_y + r_cap], fill=gold)

    # Clean horizontal crossbar
    bar_left = int(s * 0.35)
    bar_right = int(s * 0.65)
    bar_h = max(3, int(stroke * 0.72))
    draw.rounded_rectangle(
        [bar_left, bar_y - bar_h // 2, bar_right, bar_y + bar_h // 2],
        radius=bar_h // 2,
        fill=gold,
    )

    # Precision verification dot in mint (#6ACEB0) centered inside the upper aperture
    mint = (106, 206, 176, 255)
    dot_r = max(3, int(s * 0.058))
    dot_cy = int(s * 0.45)
    draw.ellipse([mid_x - dot_r, dot_cy - dot_r, mid_x + dot_r, dot_cy + dot_r], fill=mint)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    base_256 = render_icon(256)
    base_256.save(OUT_DIR / "AIRVA.png", format="PNG")
    frames = [render_icon(sz) for sz in sizes]
    frames[-1].save(
        OUT_DIR / "AIRVA.ico",
        format="ICO",
        sizes=[(sz, sz) for sz in sizes],
        append_images=frames[:-1],
    )
    print(f"Generated {OUT_DIR / 'AIRVA.ico'} and {OUT_DIR / 'AIRVA.png'}")


if __name__ == "__main__":
    main()
