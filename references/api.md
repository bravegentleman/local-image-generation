# Raw HTTP API (for agents without a shell)

Everything the CLI does can be done with plain HTTP. This page is the minimal
contract; it is not a replacement for the ComfyUI API docs.

Base URL example: `http://127.0.0.1:8188`. All bodies are JSON unless noted.

## Endpoints

| Method | Path | Body / query | Returns |
|---|---|---|---|
| GET | `/system_stats` | — | `{system:{comfyui_version,...}, devices:[...]}` |
| GET | `/object_info/<Node>` | — | Input schema and allowed values for one node |
| POST | `/prompt` | `{"prompt": {<graph>}}` | `{"prompt_id": "...", "node_errors": {}}` |
| GET | `/history/<prompt_id>` | — | `{ "<id>": {status, outputs} }` when finished |
| GET | `/view` | `filename`, `subfolder`, `type=output` | Image bytes |
| POST | `/upload/image` | multipart: `image`, `type=input`, `overwrite=true` | `{"name": "...", "subfolder": "..."}` |
| POST | `/free` | `{"unload_models": true, "free_memory": true}` | `{}` |
| GET | `/queue` | — | `{"queue_running": [...], "queue_pending": [...]}` |
| POST | `/interrupt` | — | `{}` (cancels the running job) |

## Minimal txt2img graph (all-in-one checkpoint)

```json
{
  "1": {"class_type": "CheckpointLoaderSimple",
        "inputs": {"ckpt_name": "Illustrious-XL-v1.1.safetensors"}},
  "2": {"class_type": "CLIPTextEncode",
        "inputs": {"text": "1girl, full body, white background", "clip": ["1", 1]}},
  "3": {"class_type": "CLIPTextEncode",
        "inputs": {"text": "low quality, bad anatomy, bad hands", "clip": ["1", 1]}},
  "4": {"class_type": "EmptyLatentImage",
        "inputs": {"width": 896, "height": 1344, "batch_size": 1}},
  "5": {"class_type": "KSampler",
        "inputs": {"seed": 1, "steps": 28, "cfg": 4.5,
                   "sampler_name": "euler_ancestral", "scheduler": "normal",
                   "denoise": 1.0,
                   "model": ["1", 0], "positive": ["2", 0],
                   "negative": ["3", 0], "latent_image": ["4", 0]}},
  "6": {"class_type": "VAEDecode",
        "inputs": {"samples": ["5", 0], "vae": ["1", 2]}},
  "7": {"class_type": "SaveImage",
        "inputs": {"filename_prefix": "img", "images": ["6", 0]}}
}
```

## Separated model (UNET + text encoder + VAE)

A complete graph; node ids differ from the checkpoint example because the
encoders now come from `CLIPLoader`, not from the checkpoint:

```json
{
  "1": {"class_type": "UNETLoader",
        "inputs": {"unet_name": "anima-turbo-v1.1.safetensors", "weight_dtype": "default"}},
  "2": {"class_type": "CLIPLoader",
        "inputs": {"clip_name": "qwen_3_06b_base.safetensors", "type": "qwen_image"}},
  "3": {"class_type": "VAELoader",
        "inputs": {"vae_name": "qwen_image_vae.safetensors"}},
  "4": {"class_type": "CLIPTextEncode",
        "inputs": {"text": "1girl, full body, white background", "clip": ["2", 0]}},
  "5": {"class_type": "CLIPTextEncode",
        "inputs": {"text": "low quality, bad anatomy", "clip": ["2", 0]}},
  "6": {"class_type": "EmptyLatentImage",
        "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
  "7": {"class_type": "KSampler",
        "inputs": {"seed": 1, "steps": 10, "cfg": 1.0,
                   "sampler_name": "er_sde", "scheduler": "simple", "denoise": 1.0,
                   "model": ["1", 0], "positive": ["4", 0],
                   "negative": ["5", 0], "latent_image": ["6", 0]}},
  "8": {"class_type": "VAEDecode",
        "inputs": {"samples": ["7", 0], "vae": ["3", 0]}},
  "9": {"class_type": "SaveImage",
        "inputs": {"filename_prefix": "img", "images": ["8", 0]}}
}
```

The `type` value depends on the text encoder; inspect `/object_info/CLIPLoader`
and the model card. For img2img/inpaint/upscale below, substitute the VAE
reference: checkpoint graphs use `["1", 2]`, separated graphs use `["3", 0]`.

## img2img

Add:

```json
{
  "11": {"class_type": "LoadImage", "inputs": {"image": "uploaded_name.png"}},
  "12": {"class_type": "VAEEncode",
         "inputs": {"pixels": ["11", 0], "vae": ["1", 2]}}
}
```

and point `KSampler.latent_image` at `["12", 0]`, with `denoise` < 1.0.

## Inpaint

```json
{
  "11": {"class_type": "LoadImage", "inputs": {"image": "src.png"}},
  "12": {"class_type": "VAEEncode", "inputs": {"pixels": ["11", 0], "vae": ["1", 2]}},
  "13": {"class_type": "LoadImageMask", "inputs": {"image": "mask.png", "channel": "red"}},
  "14": {"class_type": "SetLatentNoiseMask",
         "inputs": {"samples": ["12", 0], "mask": ["13", 0]}}
}
```

`KSampler.latent_image = ["14", 0]`; mask white = repaint. Use `denoise` 0.9–1.0
to replace, 0.4–0.6 to blend.

## Upscale

```json
{
  "21": {"class_type": "LoadImage", "inputs": {"image": "src.png"}},
  "22": {"class_type": "UpscaleModelLoader",
         "inputs": {"model_name": "4x-AnimeSharp.pth"}},
  "23": {"class_type": "ImageUpscaleWithModel",
         "inputs": {"upscale_model": ["22", 0], "image": ["21", 0]}},
  "24": {"class_type": "SaveImage",
         "inputs": {"filename_prefix": "up", "images": ["23", 0]}}
}
```

## Uploading an input

```
POST /upload/image
Content-Type: multipart/form-data

  image=@local.png; type=input; overwrite=true
```

Response: `{"name": "local.png", "subfolder": "", "type": "input"}`. Pass that
name (including subfolder) to `LoadImage`.

## Polling

1. `POST /prompt` → `prompt_id`.
2. `GET /history/<prompt_id>` every 0.5–2 s.
3. When an entry exists, read `status.status_str`. On `error`, inspect
   `status.messages[*][1].exception_message`.
4. `outputs[*].images[*]` gives `filename`, `subfolder`, `type`; fetch each with
   `GET /view?filename=...&subfolder=...&type=output`.

If a request is rejected, the POST response contains `error` and/or
`node_errors`; those messages are more specific than a generic 400.

## Notes for minimal agents

- You can use any HTTP client; no browser automation is needed.
- Upload multipart bodies with the standard library or the agent's HTTP tool.
- Keep a client-generated `client_id` only if you need per-client queue control;
  it is optional for `/prompt`.
- Timeouts: generation can take minutes; poll rather than holding one request.
