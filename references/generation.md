# Generation parameters and prompting

## Defaults per family

`comfy.py` selects these from the model name; override with flags when a model
card says otherwise.

| Family | Steps | CFG | Sampler / scheduler | Resolution |
|---|---|---|---|---|
| SDXL anime finetune | 28 | 4.5 | `euler_ancestral` / `normal` | 832×1216, 896×1344, 1024² |
| SD1.5 finetune | 25 | 7.0 | `dpmpp_2m` / `karras` | 512²–768² |
| SD3 / 3.5 | 28 | 4.5 | `euler` / `normal` | 1024² |
| Anima Turbo | 8–12 | 1.0 | `er_sde` / `simple` | 1024² |
| Anima Base/Aesthetic | 30–50 | 4–5 | `er_sde` / `simple` | 1024² |

Parameter intuition:

- **CFG 1** means "no negative guidance"; weighted negative tags stop working.
  Do not push weights to compensate.
- SDXL at CFG 7+ burns highlights and flattens skin. Start at 4.5.
- Steps beyond ~30 rarely improve a finetune; they mostly cost time.
- Sampler family matters less than CFG/steps for anime; `euler_ancestral` is a
  safe default, `dpmpp_2m` is cleaner for SD1.5.

## Resolution

- SDXL finetunes are trained near 1 MP. Going much above 1 MP directly can
  produce duplicated heads, extra limbs, or repeated patterns. Generate small,
  then upscale.
- Useful SDXL buckets: `1024×1024`, `832×1216`, `1216×832`, `896×1344`.
- SD1.5: 512–768 on the long edge; larger directly tends to break anatomy.
- Sizes should be multiples of 8; the CLI snaps them.
- For a full-body character sheet, portrait orientation (`896×1344`) gives more
  room for legs than a square.

## Prompt structure (anime models)

Most anime finetunes are trained on danbooru-style tags. A reliable order:

```
quality tags, subject count, character/identity, pose, clothing, props,
background, lighting, composition
```

Example:

```
masterpiece, best quality, 1girl, solo, long blue hair, blue eyes,
white blouse, navy skirt, standing, from side, looking away,
simple white background, soft lighting
```

- Weights: `(tag:1.2)` strengthens, `(tag:0.8)` weakens. Above ~1.6 usually
  distorts rather than enforces.
- Alternating tags vs natural language: SDXL finetunes accept mixed input, but
  tags are more controllable; SD3/Flux prefer sentences.
- Negative prompt for anime SDXL:

```
low quality, worst quality, worst detail, bad anatomy, bad hands,
extra digits, missing fingers, watermark, signature, text, jpeg artifacts,
blurry, deformed
```

- **Single view**: put `character sheet`, `multiple views`, `split screen`,
  `reference sheet` in the **negative** prompt. In the positive prompt they
  cause exactly the multi-panel layout you are trying to avoid.
- Multiple characters: remove `solo`; if the model collapses them, use
  `2girls`/`multiple girls` and describe positions explicitly.
- Hands holding props fail more often than empty hands. Expect several seeds,
  and QC the contact point, not just "is something held".

## Seeds and batching

- One seed per job; `--seeds 1,2,3,4` runs four jobs. `--batch 4` puts four
  images in one job (same seed, different noise samples).
- Keep the seed fixed when changing CFG, LoRA strength, or denoise; otherwise
  you cannot attribute the difference.
- Reusing a seed across different samplers/steps changes the image; it does not
  reproduce it.

## LoRA strength

Style LoRAs usually have a usable band, not a single correct value:

| Strength | Typical effect |
|---|---|
| 0.6–0.8 | subtle color/mood shift; identity preserved |
| 1.0 | clearly recognizable style |
| 1.2–1.5 | stronger rendering, line art starts to dissolve |
| 1.8 | heavy painterly look; colors can go muddy |
| ≥2.0 | usually degraded, not "more style" |

Run a fixed-seed sweep (`--seeds 7,8 --lora-strength 1.0` vs `1.5`) and compare
at the same crop. For character LoRAs, anatomy (fins, horns, extra limbs) may
not be included; write those tags explicitly.

## Testing what a LoRA actually carries

Minimal-prompt control experiment:

1. Fix a seed and a bare prompt such as `1girl, full body, standing`.
2. Generate 4 seeds with LoRA strength 0 and 4 with strength 1.0.
3. Compare colors, accessories, and outfit pieces. Attributes in all 4 LoRA
   images and none of the controls are baked into the weights; attributes that
   appear in both come from the base model.

Report findings per attribute ("the LoRA carries the navy dress and brooch; it
does not carry the tail fin"), not a blanket "it includes the character".

## Iteration discipline

- Change one variable per round: prompt, seed, denoise, or LoRA strength.
- Generate 4–6 candidates, rank them, and only then refine the best one.
- Prefer txt2img for large changes (pose, outfit, angle) and img2img/inpaint for
  small local changes. Full-image img2img at any denoise redraws anatomy.
- When a prompt asks for a countable feature, verify by counting on a crop.

## Common prompt failures

| Symptom | Likely cause | Fix |
|---|---|---|
| Multi-panel/character sheet | "character sheet"/"multiple views" in positive | Move to negative |
| Same face every seed | LoRA or prompt too specific | Vary seed, reduce identity tags, lower LoRA |
| Extra fingers | Hands too small or occluded | Larger canvas, hand-focused inpaint |
| Flat/washed colors | CFG too high, SD3 checkpoint, wrong VAE | Lower CFG, check model, use SDXL finetune |
| Tag ignored | CFG 1 (turbo) or conflicting tags | Raise CFG slightly or remove conflicts |
| Two heads at high resolution | Direct generation above training resolution | Generate at ~1 MP, then upscale |
