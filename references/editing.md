# Editing: img2img, inpaint, upscale

## Choose the cheapest tool that can do the job

| Goal | Use | Why |
|---|---|---|
| Change color / lighting / skin tone slightly | img2img, low denoise | Preserves composition |
| Replace or add one object | inpaint | Everything outside the mask is untouched |
| Fix hands, eyes, small artifacts | inpaint | Full-image redraw makes anatomy worse |
| More resolution / sharper lines | upscale model | No anatomy redraw |
| Change pose, outfit, camera angle | txt2img | img2img is locked to the source composition |
| New background | inpaint the background region, or txt2img | Large-area redraw |

## img2img: denoise ladder

`--denoise` controls how much of the source survives. Values are model- and
resolution-dependent; verify on your own source rather than trusting absolute
numbers.

| Denoise | Typical effect |
|---|---|
| 0.10–0.20 | color/tone polish only; anatomy unchanged |
| 0.30–0.35 | gentle recolor; face mostly stable |
| 0.38–0.45 | visible change; eyes/face start to be redrawn |
| 0.50–0.65 | new composition with the old layout as a hint |
| 0.75–1.0 | effectively txt2img with a latent hint |

Rules:

- **Full-image img2img redraws anatomy**, including hands, even at 0.15–0.25.
  For retouching, use inpaint instead.
- Source resolution matters: a character only 500–780 px tall will be repaired
  badly by SDXL. Upscale the source first or regenerate with txt2img.
- Re-state the subject/clothing tags in the prompt; otherwise the model invents
  them.

## Inpainting

The CLI builds this graph:

```
LoadImage -> VAEEncode -> SetLatentNoiseMask -> KSampler -> VAEDecode -> SaveImage
LoadImageMask(red channel) -------------------^
```

Mask rules:

- White = repaint, black = keep.
- Create a mask with `image_tools.py mask`:

  ```bash
  python scripts/image_tools.py mask in.png mask.png --rel 0.28,0.64,0.70,0.86 --feather 8
  python scripts/image_tools.py overlay in.png mask.png preview.png
  ```

- Always inspect `preview.png` before spending GPU time. A mask that misses the
  glove edge or one hand wastes the whole batch.
- Feather 4–12 px hides seams. Too much feather bleeds the new content.
- Denoise 0.9–1.0 replaces content; 0.4–0.6 blends with the source.

Prompt for inpainting should describe **only the masked region**, plus the
context needed to match style. Negative prompts should target the failure you
are fixing.

### Fixing hands

1. Frame both hands and the held object in one ROI; proportions come from the
   whole gesture, not a single finger.
2. Overlay the mask and ask "does the box contain both hands and the prop?"
   before generating.
3. Denoise 1.0, 4–6 seeds, prompt `five fingers on each hand, clearly separated
   fingers, gripping the handle`; negative `extra fingers, fused fingers,
   missing fingers, deformed hands`.
4. QC on a **crop of the hands**, not the full image. Vision models contradict
   themselves on small hands in a large image.

### Skin tone / color grading

- A full-face (or body-region) inpaint with a mask that covers the whole face
  and neck works better than a color-threshold mask: cel-shaded skin has cool
  shadows and warm highlights, and any threshold cuts a visible boundary.
- Protect what must not change: hair, eye whites/iris, eyelashes, lips, line
  art. Then feather 5–10 px.
- Denoise ~0.40–0.52 for skin; higher starts flattening the nose and mouth.
- Prompt both sides: positive `pale skin, porcelain skin, uniform skin tone`;
  negative `dark skin, tan skin, blotchy skin, uneven skin`.
- Verify with pixels, not vibes: measure the mean luminance of skin-like pixels
  before and after. A useful threshold on RGB is roughly `R>80 and R-B>10` for
  warm skin; record the count too, because brighter skin may fall out of the
  predicate.

### Line art / flat-color inputs

If you feed a line drawing, the model chooses colors and often chooses wrong.
A reliable recipe:

1. Put the drawing on a square white canvas, centered, with ~10% margin; do not
   stretch it.
2. Flood-fill key regions with the intended color (hat, shirt, hair) so the
   init image carries the color.
3. img2img at denoise 0.62–0.68. Below ~0.55 the color drifts back; above ~0.80
   shapes morph.
4. Confirm color by sampling pixels (dominant palette), not by asking a vision
   model — it will call beige "light green".

## Upscaling

```bash
python scripts/comfy.py upscale --image final.png --model 4x-AnimeSharp.pth --out ./gen
```

- ESRGAN-style upscalers add detail without changing structure. This is the
  safest way to get a larger file.
- If the result is too large, downscale with Lanczos to the target size:
  `image_tools.py resize in.png out.png --width 1536`.
- Do not upscale a broken image: artifacts grow too.

## Composition, angle and multi-view limits

- Changing the camera angle with img2img from a front view usually fails: the
  front composition dominates the latent. Use txt2img.
- For a profile view, push `(profile view:1.8), (side view of face:1.6),
  (one eye visible:1.4)` and remove `looking at viewer`; then verify by asking
  "how many eyes are visible?" rather than "what angle is this?".
- A single view is a negative prompt away: `character sheet, multiple views,
  reference sheet` belong in the negative.
- Symmetric paired structures (two hair clips, two earrings) are more reliable
  when written as two parallel weighted clauses than fixed with low-denoise
  img2img on one side.

## "Only change one thing"

For final touch-ups on an approved image:

1. Identify the exact candidate file; do not regenerate the whole image.
2. For small blemishes, mirror-clone from the other side of the face and feather
   the patch; then run a low-denoise (0.20–0.25) pass to blend.
3. For a length/edge change, inpaint a mask that avoids protected features.
4. Verify numerically:
   - `image_tools.py diff before.png after.png` — mean absolute difference and
     bbox of change.
   - `image_tools.py colors crop.png` — hue of hair/eyes/clothes unchanged.
   - Count accessories (clips, loops) on crops.
5. Report what was preserved, not only what changed.
