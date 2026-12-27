"""Generate crisp multi-resolution MIRA Windows icon (MIRA.ico + MIRA.png).

Style: Classic solid dark graphite (#141414) rounded square with clean warm-gold (#F1BC59)
architectural 'M' glyph and mint (#6ACEB0) precision verification dot. Zero blur or neon glow.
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

    # Geometric architectural 'M' in warm gold (#F1BC59)
    gold = (241, 188, 89, 255)
    left_x = int(s * 0.24)
    right_x = int(s * 0.76)
    top_y = int(s * 0.27)
    bot_y = int(s * 0.74)
    mid_x = s // 2
    mid_y = int(s * 0.56)
    stroke = max(4, int(s * 0.095))

    # Left vertical pillar
    draw.rounded_rectangle(
        [left_x - stroke // 2, top_y, left_x + stroke // 2, bot_y],
        radius=stroke // 3,
        fill=gold,
    )
    # Right vertical pillar
    draw.rounded_rectangle(
        [right_x - stroke // 2, top_y, right_x + stroke // 2, bot_y],
        radius=stroke // 3,
        fill=gold,
    )
    # Center V diagonals
    draw.line([(left_x, top_y + stroke // 3), (mid_x, mid_y)], fill=gold, width=stroke)
    draw.line([(right_x, top_y + stroke // 3), (mid_x, mid_y)], fill=gold, width=stroke)
    # Smooth apex circle
    r_apex = stroke // 2
    draw.ellipse([mid_x - r_apex, mid_y - r_apex, mid_x + r_apex, mid_y + r_apex], fill=gold)

    # Precision verification dot in mint (#6ACEB0) at top-center
    mint = (106, 206, 176, 255)
    dot_r = max(3, int(s * 0.06))
    dot_cy = int(s * 0.30)
    draw.ellipse([mid_x - dot_r, dot_cy - dot_r, mid_x + dot_r, dot_cy + dot_r], fill=mint)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    sizes = [16, 24, 32, 48, 64, 128, 256]
    base_256 = render_icon(256)
    base_256.save(OUT_DIR / "MIRA.png", format="PNG")
    # Save multi-resolution ICO with explicitly rendered crisp frames
    frames = [render_icon(sz) for sz in sizes]
    frames[-1].save(
        OUT_DIR / "MIRA.ico",
        format="ICO",
        sizes=[(sz, sz) for sz in sizes],
        append_images=frames[:-1],
    )
    print(f"Generated {OUT_DIR / 'MIRA.ico'} and {OUT_DIR / 'MIRA.png'}")


if __name__ == "__main__":
    main()
