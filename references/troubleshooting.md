# Troubleshooting

Start with `python scripts/comfy.py doctor` and `python scripts/comfy.py history <id>`.
Most failures are visible in one of those two outputs.

## Quick table

| Symptom | Likely cause | Fix |
|---|---|---|
| `no ComfyUI instance answered` | Not on this machine / wrong port / firewall | Ask for the address, `comfy.py connect http://host:8188`; see `discovery.md` |
| `config server ... is unreachable` | Saved server moved or is off | `connect` the correct address, or `disconnect` and rediscover |
| `model not found` with an empty list | Wrong folder or wrong instance | Place file under the running instance's `models/...`; re-run `models` |
| `workflow rejected` mentioning a node | Node missing or input invalid | Check `/object_info/<Node>`; update ComfyUI or use another node |
| `CUDA out of memory` | VRAM occupied or job too large | `free`; close other GPU apps; lower resolution; `restart` |
| `vram_free` is 0 but the card is empty | Allocator stuck after an OOM | Restart the ComfyUI process; `free` will not help |
| Queue never progresses | Stuck job, crashed worker | `GET /queue`; `POST /interrupt`; restart |
| Image is black/white | Broken VAE, wrong clip type, zero steps | Check VAE/clip settings, steps > 0 |
| Separated model renders noise | Wrong CLIP type or missing text encoder | Try `qwen_image` / `stable_diffusion` / model card value |
| `clip input is invalid: None` | "Checkpoint" file has no CLIP/VAE (some SD3.5/Flux files) | Use an all-in-one checkpoint, or move it to `diffusion_models` and supply `--clip`/`--vae` |
| Download stalls at 0.1–0.5 MB/s | Single-connection throttle | `seg_download.py --parts 8` |
| Download drops with 403 | Signed URL expired | Let the script retry (it re-requests); do not use one-shot curl |
| `sha256 mismatch` | Corrupted/partial file | Delete and re-download; verify size first |
| Non-ASCII path `Invalid argument` | Legacy tooling / shell glob | Use the Python scripts; or copy to an ASCII path |
| `restart` cannot find installation | `comfy_dir` unknown | Set `COMFYUI_DIR` to the folder containing `ComfyUI/main.py` |

## VRAM and the CUDA allocator

Two different problems share the OOM symptom:

1. **Real pressure**: another process holds VRAM, or the job genuinely needs
   more than the card has. Fix by freeing memory or reducing the job.
2. **Poisoned allocator**: after one failed allocation, `cudaMallocAsync` can
   keep reporting `vram_free: 0.00` even on an idle card. Every retry fails.
   Only a process restart reliably fixes this.

Sequence:

```bash
python scripts/comfy.py doctor                  # note vram_free
python scripts/comfy.py free                    # unload cached models
python scripts/comfy.py doctor                  # re-check
python scripts/comfy.py restart --dry-run       # inspect
python scripts/comfy.py restart --yes           # ask the user first
```

Other GPU apps may auto-reload after being killed (local LLM servers are a common
culprit). Check twice, a few seconds apart, before declaring VRAM free.

## Model loading problems

| Symptom | Check |
|---|---|
| Checkpoint absent from list | File must be in the **running** instance's `models/checkpoints`; some setups cache the scan — refresh or restart |
| Separated model shows noise | Model in `diffusion_models`, encoder in `text_encoders`, VAE in `vae`; clip type matches architecture |
| LoRA has no effect | Architecture mismatch, wrong loader (`LoraLoader` vs `LoraLoaderModelOnly`), strength 0, or LoRA applied to a different model |
| LoRA crashes the graph | Model-only LoRA connected to a CLIP input (or vice versa) |
| Massive file, wrong behavior | Renamed checkpoint; inspect header with `safetensors_info.py` |

For separated models whose CLIP type is not obvious, try `qwen_image` for Qwen
text encoders and `stable_diffusion` for CLIP-L/G; the model card is the final
authority. A type missing from the dropdown does not necessarily mean the model
cannot load.

## Reading a failed job

```bash
python scripts/comfy.py history <prompt_id>
```

Look at `status.status_str` and the `execution_error` message; it usually names
the node and the reason (OOM, missing file, invalid value). If the job never
appears in history, check `/queue`: it may still be pending behind another job.

## Download failures

- **Slow single stream**: use more parts (but see mirror notes in `models.md`).
- **403 / expired signatures**: re-request the original URL each retry; do not
  cache a signed redirect.
- **Connection resets**: the downloader resumes; re-run it if a part gave up.
- **Wrong size**: some servers report `Content-Length` for a compressed or
  HTML error page. Verify the first bytes; a safetensors file starts with an
  8-byte little-endian header length, not `<html`.
- **Disk full**: check free space before multi-gigabyte downloads.

## API and network

- A reverse proxy must forward `/prompt`, `/history`, `/view`, `/upload/image`,
  and `/system_stats`; a partial proxy produces confusing 404s.
- Large images over a slow link can exceed the default timeout; pass
  `--timeout`.
- Uploads are limited by ComfyUI's own request size; very large inputs may need
  downscaling first (`image_tools.py resize`).
- If `POST /prompt` returns `node_errors`, the message includes the node id and
  input name; compare with `/object_info/<Node>`.

## Restart failures

- `restart` needs the install directory and the interpreter. `doctor` reports
  both when it can infer them; otherwise set `COMFYUI_DIR` and pass `--python`.
- On portable Windows builds the interpreter is `python_embeded/python.exe`; on
  git checkouts it is typically `venv/bin/python`.
- Logs go to `<comfy_dir>/comfy_restart.log`.
- If the port is held by a wrapper process (batch file, systemd), killing the
  Python process may be enough; otherwise stop the wrapper the same way it was
  started.

## Security

ComfyUI has no authentication. Do not expose it to the internet. If remote
access is required, use a VPN, SSH tunnel, or an authenticating reverse proxy,
and treat uploaded images as potentially sensitive.
