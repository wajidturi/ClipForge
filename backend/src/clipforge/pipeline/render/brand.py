"""Branding overlays: watermark, progress bar, end card (``Scene.brand``).

Drawn after the scene's layers, in this order: watermark -> end card -> progress
bar. The studio canvas (``frontend/src/features/studio/brand.ts``) uses the same
rules:

- watermark: an ordinary text/image layer (size 40*size px, stroke 3, shadow; a
  logo is 16 %*size of the width wide), placed by its raster box MARGIN px from
  the edges. ``bounce`` moves the box centre along a triangle wave, BOUNCE_V px/s
  across and down, starting in the top-left corner.
- end card: from max(0, d - seconds): the frame dims to ``dim`` (fade in FADE_S),
  the main line pops in at y 0.44 (size 96, pill), the subline 0.15 s later at
  y 0.53 (size 52).
- progress bar: ``height`` px at the top or bottom; width = W * t / d; the track
  is black at TRACK_ALPHA.
"""

from __future__ import annotations

from clipforge.pipeline.render.scene import EndCard, Layer, Watermark

MARGIN = 36  # design px between the watermark box and the frame edge
BOUNCE_V = (120.0, 90.0)  # design px per second (x, y)
TRACK_ALPHA = 0.35
FADE_S = 0.3
WM_TEXT_PX = 40
WM_LOGO_W = 0.16


def watermark_layer(wm: Watermark) -> Layer | None:
    """The watermark as a layer (its x/y are set by ``watermark_box``)."""
    if wm.kind == "image" and wm.asset_id:
        return Layer(
            id="brand_wm",
            kind="image",
            asset_id=wm.asset_id,
            width=min(1.0, WM_LOGO_W * wm.size),
            opacity=wm.opacity,
            anim_in="none",
            anim_out="none",
        )
    if wm.kind == "text" and wm.text.strip():
        return Layer(
            id="brand_wm",
            kind="text",
            text=wm.text,
            font=wm.font,
            size=round(WM_TEXT_PX * wm.size),
            color=wm.color,
            stroke=3,
            shadow=True,
            upper=False,
            max_width=0.8,
            opacity=wm.opacity,
            anim_in="none",
            anim_out="none",
        )
    return None


def _tri(expr: str, span: float) -> str:
    """FFmpeg triangle wave 0 -> span -> 0 (span <= 0: stays at 0)."""
    if span <= 0:
        return "0"
    return f"({span:g}-abs(mod({expr},{2 * span:g})-{span:g}))"


def watermark_xy(position: str, w: int, h: int, cw: int, ch: int) -> tuple[str, str]:
    """Top-left corner of a w x h watermark image on a cw x ch frame, as FFmpeg
    expressions of t (a fixed position is a plain number)."""
    left, right = MARGIN, cw - w - MARGIN
    top, bottom = MARGIN, ch - h - MARGIN
    mid = (cw - w) // 2
    if position == "bounce":
        x = f"{left}+{_tri(f't*{BOUNCE_V[0]:g}', right - left)}"
        y = f"{top}+{_tri(f't*{BOUNCE_V[1]:g}', bottom - top)}"
        return x, y
    fixed = {
        "top_left": (left, top),
        "top_right": (right, top),
        "bottom_left": (left, bottom),
        "bottom_right": (right, bottom),
        "top": (mid, top),
        "bottom": (mid, bottom),
    }[position]
    return str(fixed[0]), str(fixed[1])


def end_card_start(ec: EndCard, duration: float) -> float:
    return round(max(0.0, duration - ec.seconds), 3)


def end_card_layers(ec: EndCard, duration: float) -> list[Layer]:
    """The end card's text lines as ordinary layers (pop in, stay to the end)."""
    t0 = end_card_start(ec, duration)
    out: list[Layer] = []
    if ec.text.strip():
        out.append(
            Layer(
                id="brand_end_text",
                kind="text",
                text=ec.text,
                font=ec.font,
                size=96,
                color=ec.color,
                stroke=0,
                shadow=True,
                upper=False,
                shape="pill",
                shape_color=ec.accent,
                x=0.5,
                y=0.44,
                max_width=0.86,
                start=t0,
                anim_in="pop",
                anim_out="none",
            )
        )
    if ec.subtext.strip():
        out.append(
            Layer(
                id="brand_end_sub",
                kind="text",
                text=ec.subtext,
                font=ec.font,
                size=52,
                color=ec.color,
                stroke=4,
                shadow=True,
                upper=False,
                x=0.5,
                y=0.53,
                max_width=0.86,
                start=round(t0 + 0.15, 3),
                anim_in="fade",
                anim_out="none",
            )
        )
    return out
