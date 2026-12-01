"""A small picture of each format for the studio's format picker: the format's cards
at a telling moment of a made-up 3-part Short, on a plain gradient frame."""

from __future__ import annotations

import io
from functools import lru_cache

from PIL import Image, ImageDraw

from clipforge.pipeline.render import formats, raster
from clipforge.pipeline.render.scene import Layer

W, H = 1080, 1920
SIZE = (216, 384)
PART_S = 6.0

# made-up parts per format (source seconds) and the moment the picture shows
SAMPLE: dict[str, tuple[list[formats.Part], float]] = {
    "moment": ([formats.Part(0, 12)], 2.0),
    "callback": ([formats.Part(100, 106), formats.Part(2500, 2506)], PART_S + 0.5),
    "compilation": ([formats.Part(i * 50, i * 50 + PART_S) for i in range(3)], 0.6),
    "escalation": ([formats.Part(i * 50, i * 50 + PART_S) for i in range(3)], 2 * PART_S + 0.6),
    "thenvsnow": ([formats.Part(100, 106), formats.Part(7300, 7306)], PART_S + 0.5),
    "reveal": ([formats.Part(0, 12)], 0.6),
    "chat": ([formats.Part(0, 12)], 3.5),
    "waitforit": ([formats.Part(0, 12)], 3.0),
}
CHAT = [(1.0, "viewer1: NO WAY"), (2.0, "gg_bro: he actually did it"), (3.0, "kappa99: CLIP IT")]


def sample_cards(fmt: str) -> tuple[list[Layer], float]:
    parts, t = SAMPLE[fmt]
    payoff = parts[-1].start + 8.0 if formats.FORMATS[fmt].payoff else None
    played = formats.playlist(fmt, parts, payoff)
    bounds, off = [], 0.0
    for p in played:
        bounds.append((off, off + p.duration))
        off += p.duration
    payoff_out = None
    if payoff is not None:
        payoff_out = bounds[-1][0] + (payoff - played[-1].start)
    layers = formats.cards(fmt, played, bounds, payoff_out=payoff_out, chat=CHAT)
    return layers, t


def _frame() -> Image.Image:
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(0, H, 8):
        k = y / H
        d.rectangle([0, y, W, y + 8], fill=(int(30 + 20 * k), int(27 + 10 * k), int(75 - 30 * k)))
    return img


@lru_cache(maxsize=16)
def preview_png(fmt: str) -> bytes:
    layers, t = sample_cards(fmt)
    img = _frame().convert("RGBA")
    for ly in layers:
        if not (ly.start <= t < (ly.end if ly.end is not None else 1e9)):
            continue
        if ly.kind == "bar":
            bw, bh = round(ly.max_width * W), ly.size
            x0, y0 = round(ly.x * W - bw / 2), round(ly.y * H - bh / 2)
            k = min(1.0, max(0.0, (t - ly.start) / max(0.05, (ly.end or t) - ly.start)))
            d = ImageDraw.Draw(img)
            d.rectangle([x0, y0, x0 + bw, y0 + bh], fill=raster.rgba(ly.shape_color))
            d.rectangle([x0, y0, x0 + round(bw * k), y0 + bh], fill=raster.rgba(ly.color))
            continue
        pic = raster.render_text_layer(ly, ly.text, W)
        img.paste(pic, (round(ly.x * W - pic.width / 2), round(ly.y * H - pic.height / 2)), pic)
    out = io.BytesIO()
    img.convert("RGB").resize(SIZE, Image.Resampling.LANCZOS).save(out, "PNG", optimize=True)
    return out.getvalue()
