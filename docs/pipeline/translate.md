# Caption translation and other scripts (Phase 8f)

Captions can be shown in another language, offline, on your PC. They can also be
written in a script that the caption font doesn't have, such as Urdu, Arabic,
Hebrew, Hindi, Chinese, Japanese, Korean or Thai. The audio is never changed.

## Model

- **M2M100 418M**: one model that translates between any two of 100 languages.
  - It is an int8 CTranslate2 conversion with an MIT licence (`jncraton/m2m100_418M-ct2-int8`), pinned to one revision in `pipeline/translate.py`.
  - The first translation downloads it once (~490 MB) into `data/models/m2m100_418m_int8`, and the job shows the download progress.
  - It runs on the GPU when CTranslate2 sees one (`int8_float16`), otherwise on the CPU (`int8`).
- **Tokenizer:** `sentencepiece`. A sentence is sent as `__src__ … </s>` with the target `__tgt__` as the prefix.
- **Source language:** Whisper's transcript language (`source_code()` maps Whisper's codes, such as `jw` to `jv`). English is used when the language is unknown.
- **Languages offered in the studio:** 27 (`LANGUAGES`): English, Urdu, Hindi, Arabic, Bengali, Punjabi, Persian, Turkish, Spanish, Portuguese, French, German, Italian, Dutch, Polish, Russian, Ukrainian, Chinese, Japanese, Korean, Indonesian, Malay, Vietnamese, Thai, Filipino, Swahili and Hebrew.

## How a translation becomes captions

Captions are timed word by word. A translation is therefore made per phrase, and its
words are spread back over the words that were spoken. This keeps the timing,
highlighting and animations.

1. `phrases()` cuts the Short's words into phrases. A phrase ends at a sentence end (`. ? ! …`), a pause longer than 0.8 s, or after 14 words.
2. Each phrase is translated in one batch (beam 4).
3. `spread()` hands out the translated words in order. The share each spoken word gets follows how long that word was spoken.
   - When the translation has fewer words than were spoken, the leftover spoken words are hidden.
   - Chinese and Japanese have no spaces, so they are cut into pairs of characters. Punctuation stays on the character before it.
4. The result is **caption fixes** (`caption_overrides`, word key → shown text), the same fixes the Caption words tab already edits.

Because of this, nothing new is stored. In the studio, the translation becomes the
tab's draft of fixes. You can check it, fix any word and render it.
**Back to the spoken words** clears the draft.

## Other scripts in captions

These rules are based only on the text. They work for translations and for fixes you
type yourself.

- **Font** (`fonts.script_family`): when the caption font has no glyphs for a word's letters (fontTools cmap), only that word switches to a font that has them, then back to the caption font (`{\fnSegoe UI\b1}…{\fn<caption font>\b0}`).

  | Script | Windows font | Linux font |
  |---|---|---|
  | Arabic script and Hebrew | Segoe UI | Noto Sans Arabic / Hebrew |
  | Indic scripts | Nirmala UI | Noto Sans Devanagari |
  | Thai | Leelawadee UI | Noto Sans Thai |
  | Korean | Malgun Gothic | Noto Sans CJK KR |
  | Japanese (any kana in the word) | Yu Gothic | Noto Sans CJK JP |
  | Chinese | Microsoft YaHei | Noto Sans CJK SC |

  Impact and Arial Black already include Cyrillic, so Russian words keep the styled font.
- **Right to left:**
  - The ASS line keeps the spoken order.
  - A line that is mostly Urdu, Arabic or Hebrew uses the `CapR` style. It is the caption style with `Encoding -1`, which tells libass to pick the line's base direction.
  - With the default left-to-right base, libass shapes each word correctly but keeps the words in reading order from left to right. That was seen in a real render, and `test_urdu_line_starts_on_the_right` measures it on a rendered frame.
  - With `CapR`, the first spoken word is on the right and the highlight follows the speech from right to left.
  - English lines keep `Cap`, so the golden files are unchanged.
- **No spaces:** two neighbouring Chinese, Japanese or Thai words are joined without a space (`captions._join`, `fonts.no_space`).
- **Studio preview:**
  - `scripts.ts` mirrors these rules. A right-to-left line places its words from the right, and CJK words get no gap.
  - The canvas font list ends with the same fallback families, so the browser draws the missing letters in them.

## API

| Method | Path | |
|---|---|---|
| GET | `/shorts/{id}/translate` | languages, `model_ready`, `source` (the captions' language) |
| POST | `/shorts/{id}/translate` | `{target}` → a `short.translate` job. Its `result.overrides` holds the caption fixes. |

## Tests

- **`test_translate.py` (9 tests):**
  - phrase cutting
  - spreading (order, speaking time, hidden words, Chinese)
  - translating by phrase with a fake model
  - Whisper → M2M100 codes
  - script detection
  - caption lines that switch font and drop spaces (on Windows)
  - the job through the API (with a fake model), including refusing the captions' own language
  - the pinned download
  - an Urdu line rendered by libass with its first word on the right (pixels)
- **`frontend scripts.test.ts`:** the same script rules, and reading the job result.
- **`test_real_ml.py::test_real_translation_to_urdu_and_chinese`:** runs the real model and checks that Urdu comes out right to left and Chinese comes out without spaces. It runs only with `CUTIFY_TEST_REAL_ML=1`.
