# Quality control without and with vision

## If you can see images

Most agent runtimes can attach or open a local PNG. Do that first. It beats
every proxy metric and costs no extra API call.

A useful checklist for a character illustration:

- number of distinct views/panels (should be 1 unless requested otherwise)
- face: symmetry, intact eyes, no melted mouth
- hands: count fingers per hand; is a prop actually gripped?
- limbs: extra/missing limbs, impossible joints
- outfit: each piece present, no fused layers
- background: clean, no repeated warping
- text/watermark artifacts

Ask countable questions. "Is the hand OK?" invites a meaningless "yes"; "how
many fingers on the left hand?" does not.

## If you cannot see images

Two independent options. Use both when quality matters.

### A. Vision endpoint (`qc_image.py`)

Any OpenAI-compatible multimodal endpoint works:

```bash
python scripts/qc_image.py "gen/*.png" --base https://api.openai.com/v1 --model gpt-4o-mini
```

- Key resolution: `VISION_API_KEY`, then `OPENAI_API_KEY`, then
  `DEEPSEEK_API_KEY`, or `--key-file` with `NAME=value` lines.
- Images are downscaled to 768 px wide and JPEG-encoded; original resolution is
  wasted on a "is this broken?" question.
- The default rubric asks for structure, hands, limbs, clothing, background, and
  a final `SCORE: 0-10`.
- `--json` returns all results sorted by score.

Pitfalls:

- **`max_tokens` too small**: reasoning models spend the budget thinking and
  return empty `content`. Keep 2000+; the script falls back to the tail of
  `reasoning_content` when content is empty.
- **Score scale**: some models answer `SCORE: 85` on a 100-point scale. The
  script normalizes >10 by dividing by 10; do the same in your own code.
- **Counting is unreliable**: "how many hair clips" on a full image can be
  wrong. Crop the region and ask again.
- **Same image, different scores across rounds**: treat scores as relative
  ranking within one batch, not an absolute quality certification.
- **Do not ship based on score alone**: a 9 on a wrong character is still wrong.
  Ask about the specific setting items (hair color, eyes, outfit pieces, prop).

### B. Pixel checks (`image_tools.py`)

No model needed, deterministic:

```bash
python scripts/image_tools.py colors gen/a.png --colors 6
python scripts/image_tools.py info gen/a.png
python scripts/image_tools.py diff before.png after.png
python scripts/image_tools.py sheet sheet.png gen/*.png --cols 2 --labels
```

- `colors`: dominant palette with percentages. Use it to verify hair/eye/cloth
  colors instead of trusting a description.
- `info`: mean RGB and brightness; quick sanity check for all-black/white output.
- `diff`: mean absolute difference, changed-pixel percentage, bbox. Use it to
  prove an edit touched only the intended region (or to prove it touched more).
- `sheet`: a labeled contact sheet; the cheapest way to compare 4–8 candidates
  in one look.

## Scoring and selection

1. Generate 4–6 candidates with fixed settings except seed.
2. QC each one with the same rubric.
3. Sort by score, but read the structured answers; reject invalid structure
   before ranking aesthetics.
4. Refine the best 1–2 with img2img/inpaint; do not restart the whole batch.
5. Deliver 2–4 options, not one, unless the user asked for a single result.

## Artifact checklist

| Artifact | Detection |
|---|---|
| All-black / all-white image | `image_tools.py info` brightness near 0 or 255 |
| Wrong VAE colors | palette is gray/muddy; try another VAE |
| Blurred output | check resolution and steps; upscale rather than re-diffuse |
| Seam after inpaint | high diff along mask boundary; increase feather, lower denoise |
| Duplicate character | count faces; reduce resolution or add `solo` |
| Text/watermark | scan corners; add `watermark, signature, text` to negative |

## File and path pitfalls

- Expand globs inside Python (`qc_image.py` does), not in a shell that might not
  expand them.
- Non-ASCII directories are fine for the bundled scripts (Pillow and Python
  handle them), but some legacy tools fail; copy to an ASCII path if a tool
  errors with `Invalid argument`.
- Keep outputs out of temp directories that get cleaned; use a stable folder
  before delivery.
