# Caption styles (Phase 8a)

Captions are an ASS file burned in by libass (`pipeline/render/captions.py`). A style is
one `Style` entry in `STYLES`, data only; the studio canvas
(`frontend/src/features/studio/compositor.ts`, `drawCaptions`) draws every field the
same way, so the preview matches the export.

## Fields

| Field | ASS | Canvas |
|---|---|---|
| `font`, `size`, `upper` | Style line | `ctx.font` |
| `color`, `highlight`, `keyword` | `\c` per word (back to `color` after) | `fillStyle` per word |
| `outline`, `outline_color` | Outline, OutlineColour | `strokeText`, width ×2 |
| `box` | BorderStyle 3 (OutlineColour fills the box) | `fillRect` behind each line |
| `shadow`, `shadow_color` | Shadow, BackColour at alpha `&H60` | an offset copy at 62 % |
| `glow` | `\blur` (softens outline and shadow, not the letters) | `filter: blur()` on stroke and shadow |
| `spacing` | Spacing | `letterSpacing` |
| `grow` | `\fscx/\fscy` on the spoken word (highlight mode) | that word scaled |
| `words`, `mode` | groups; highlight · single · karaoke (`\kf`) · plain | same grouping (`groupWords`) |
| `animation` | `entrance()`: pop · bounce · fade · slide | `entrance()`: same curves |
| `y` | MarginV from `margin_for` | centre of the line |

Slide uses `\move` to the same bottom-centre point the margin gives, so the group ends
where a still caption sits. Scenes saved before 8a have no shadow/glow/spacing/grow:
`scene.Captions` fills them from the preset when it loads.

## Styles (31)

| Group | Styles |
|---|---|
| Core | gaming, classic, word, box, karaoke, minimal |
| Bold highlight | punch (spoken word grows), hype, grow, gold, fire, ice, toxic, sunset, pastel |
| Glow | neon, esports (slides up), horror |
| Boxes | news, label, bubble, subtitle |
| Fun | comic, drop |
| Calm | cinematic, whisper, spaced |
| One word | word_neon, word_red |
| Karaoke | karaoke_neon, karaoke_fire |

## Previews

`GET /api/v1/render/captions/{style}.png`: one frame of "this is insane" on a dark
strip, burned by libass at full caption scale while the second word is spoken; the
middle 760×250 is kept and sent at 456×150 (`pipeline/render/caption_preview.py`,
cached per process). The studio's style picker shows these pictures.

## Tests

`backend/tests/test_caption_styles.py`: a golden ASS file per style
(`tests/golden/captions/`, with font ids instead of system families so Windows and
Linux match), a preview picture per style, every animation, the new fields in the
ASS file, old scenes, and studio presets rendering the same as the style itself.
After changing a style on purpose: `UPDATE_GOLDEN=1 uv run pytest tests/test_caption_styles.py`.

Found while building this: after a coloured word, the next words went back to white
instead of the style's colour (invisible on `label`'s yellow box); fixed.
