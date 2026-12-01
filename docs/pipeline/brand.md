# Branding (Phase 8b)

A Short's scene has a `brand` part (`pipeline/render/scene.py`: `Brand`, `Watermark`,
`ProgressBar`, `EndCard`). It is drawn after the scene's layers, in this order:
watermark -> end card -> progress bar. The renderer (`pipeline/render/brand.py` +
`scene_render.build_graph`) and the canvas (`frontend/src/features/studio/brand.ts`)
use the same constants, so the studio and the Brand page preview match the MP4.

## Parts

| Part | Settings | How it is drawn |
|---|---|---|
| Watermark | none / text / logo, font, colour, position (4 corners, top, bottom, bounce), size, opacity | an ordinary text/image layer (text 40 px × size, stroke 3, shadow; logo 16 % × size of the width), its box 36 px from the edges |
| Bounce | — | box moves on a triangle wave at 120 px/s across and 90 px/s down, starting top-left (harder to crop out) |
| Progress bar | on/off, colour, height 4–32 px, top/bottom, dim track | track: black at 35 %; bar width = W × t / duration (an FFmpeg colour strip sliding in) |
| End card | on/off, main line, second line, length 1–6 s, font, text colour, pill colour, dim | for the last `seconds`: the frame dims (fade 0.3 s), the main line pops in at y 0.44 in a pill, the second line fades in 0.15 s later at y 0.53 |

Text in the watermark and end card may use `{channel}`, `{hook}`, `{title}`.

## Brand kit

The Brand page edits the **kit**, stored as `brand_profiles.kit` (migration 0007, one
default row; `services/brand_kit.py`). A new Short copies the kit into its first
scene (render and studio). After that the Short keeps its own copy: editing the kit
never changes Shorts that already exist, and template switches keep the branding.
In the studio's **Brand** tab: change this Short's branding, **Use brand kit**, or
**Save as brand kit**.

## API

| Method & path | Purpose |
|---|---|
| `GET /brand` | the kit (defaults when none was saved) |
| `PUT /brand` | save the kit (422 for a logo that no longer exists) |

Logos come from the image library (`GET/POST /images`).

## Tests

Backend `tests/test_brand.py` (13): corner and bounce geometry, layers, end-card
timing, old scenes without branding, template switch, graph order and filters, logo
size and a deleted logo, landscape bar, the kit API, and a real render proving new
Shorts start with the kit (progress bar pixels early and late, end-card dimming) and
keep it after the kit changes. Frontend `features/studio/brand.test.ts` (4): the same
geometry and timing numbers as the backend, and the drawing of bar and dim.
