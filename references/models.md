# Models: families, files, downloads

## Load paths decide behavior

| File kind | Goes in | Loader nodes |
|---|---|---|
| All-in-one checkpoint (SD1.5, SDXL finetunes) | `models/checkpoints/` | `CheckpointLoaderSimple` (CLIP + VAE inside) |
| Diffusion/UNET only | `models/diffusion_models/` | `UNETLoader` + `CLIPLoader` + `VAELoader` |
| Text encoder (CLIP-L/G, T5, Qwen) | `models/text_encoders/` | `CLIPLoader` |
| VAE | `models/vae/` | `VAELoader` |
| LoRA | `models/loras/` | `LoraLoader` or `LoraLoaderModelOnly` |
| Upscaler | `models/upscale_models/` | `UpscaleModelLoader` |
| Background removal | `models/background_removal/` | `LoadBackgroundRemovalModel` |

A separated model placed in `checkpoints/` will not load. The reverse is also
true. `doctor` lists what the server actually sees; if a file is absent there,
the folder is wrong or the server has not rescanned it.

Not every file that is named or placed as a checkpoint is all-in-one. Some
SD3.5/Flux releases ship diffusion weights only; `CheckpointLoaderSimple` then
fails with `clip input is invalid: None`. Check the header (`safetensors_info.py`)
and, if needed, move the file to `models/diffusion_models` and supply a text
encoder and VAE. Multi-encoder graphs (`DualCLIPLoader`/`TripleCLIPLoader`) are
outside this CLI's built-in workflows; build them per `api.md`.

## Model families

| Family | Typical size | Native resolution | Notes |
|---|---|---|---|
| SD 1.5 finetune | 2–4 GB | 512–768 | Huge LoRA ecosystem, cheap, weak hands at high resolution |
| SDXL finetune (Illustrious, NoobAI, Animagine, Pony) | 6–7 GB | ~1 MP (1024²) | Best default for anime; danbooru tags work well |
| SD3 / SD3.5 | 5–10 GB | ~1 MP | Trained on long natural-language captions; weak tag adherence, flat style for anime |
| Flux-class | 12–24 GB | ~1 MP | Strong text rendering; heavy, usually needs fp8/offload |
| Anima (2B, separated) | ~4 GB UNET + 1.1 GB encoder + 242 MB VAE | 1024² | Very fast at 8–12 steps / CFG 1; anime-focused |
| Turbo / LCM / Lightning variants | same as base | same | 4–12 steps, CFG 1–2; do not use SDXL parameter defaults |

Parameter defaults per family are applied automatically by `comfy.py`; the table
in `generation.md` explains how to override them.

## Identifying a file without loading it

```bash
python scripts/safetensors_info.py model.safetensors
```

Reads only the header and reports:

- `architecture` — e.g. `stable-diffusion-xl-v1-base/lora`,
  `anima-preview/lora`, or a full-model architecture.
- `ss_network_module` — `networks.lora` (SDXL/SD1.5) vs
  `networks.lora_anima` (model-only LoRA).
- tensor count, parameter count, dtypes.

Use it to answer "is this really SDXL?", "does this LoRA include a text
encoder?", and "are these two files the same?" A checkpoint typically has
thousands of tensors and billions of parameters; a LoRA has a few hundred and
tens of millions.

Two files with identical sizes are suspicious. Compare the SHA-256 of the first
16 MB:

```bash
python scripts/safetensors_info.py a.safetensors b.safetensors --fingerprint 16777216
```

Different fingerprints do not prove different models, but equal fingerprints on
the same prefix strongly suggest a rename.

## Downloading

Large weights usually come from Hugging Face or a mirror. A single connection is
often throttled to well under 1 MB/s; several Range connections are usually
much faster.

```bash
python scripts/seg_download.py "<url>" model.safetensors --parts 8
```

Behavior:

- Probes size with `HEAD`, then `Range: bytes=0-0`.
- Splits into N parts, resumes each part, retries each part independently.
- Merges in order, verifies byte size, optional `--sha256`.
- Re-running resumes existing `.parts`.

Mirror notes:

- **hf-mirror / Hugging Face CDN**: signed redirect URLs can expire during long
  jobs. The downloader re-requests the original URL on every retry, which
  refreshes the signature; do not replace it with a one-shot `curl --retry`.
- **ModelScope**: often throttles *concurrency* rather than single streams.
  If 8 parts are slower than 1, use `--parts 1`.
- Use `--insecure` only for a mirror with a broken certificate chain; understand
  the risk.

Always verify after download:

1. Byte count matches the server (or the published size).
2. `safetensors_info.py` parses the header and shows the expected architecture.
3. SHA-256 matches when the source publishes one (Hugging Face exposes it in
   the file tree API as the LFS object id).

Then place the file and re-run `python scripts/comfy.py models`.

## What to download for a first install

1. One anime checkpoint: SDXL finetune (Illustrious/NoobAI/Animagine class) for
   quality, or SD1.5 for speed and LoRA choice.
2. One upscaler: `4x-AnimeSharp` or `RealESRGAN_x4plus_anime_6B` (20–70 MB).
3. Optional: BiRefNet background removal (~450 MB), one style LoRA.

Do not download multi-gigabyte files without the user's approval.

## VRAM budget (fp16, approximate)

| Workload | Peak VRAM |
|---|---|
| SD1.5 512×512 | 2–4 GB |
| SDXL 1024×1024, 28 steps | 6–8 GB |
| SDXL 832×1216 | 7–9 GB |
| Anima 2B 1024² | ~5.5 GB |
| SD3 medium 1024² | 6–9 GB |
| Flux dev fp16 | 12–20 GB (fp8/offload reduces) |
| 4x upscale of a 1024² image | 8–12 GB |

These are peaks, not steady-state. Other GPU apps (local LLMs, games, video
players) can occupy memory and cause OOM even when the model would otherwise
fit.

## LoRAs

- Check `architecture` and `ss_network_module` first.
- SDXL-style LoRAs include text-encoder tensors and need `LoraLoader` (model +
  CLIP). Model-only LoRAs (e.g. `networks.lora_anima`) need
  `LoraLoaderModelOnly`; connecting a CLIP input is invalid.
- The CLI picks the right loader based on whether the base model is separated.
  Use `--lora-strength` and optionally `--lora-clip-strength`.
- Strength guidance is in `generation.md`.

## Renamed or mislabelled files

A file named `sd3.safetensors` is not proof of SD3. Check the header metadata,
then check the loaded model's behavior at known settings. If anime output looks
washed out and tags are ignored, suspect an official SD3 checkpoint or a
mislabelled file rather than a bad prompt.
