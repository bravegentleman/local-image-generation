# Setup and installation

## What you need

| Component | Minimum | Recommended |
|---|---|---|
| ComfyUI | 0.3.x with the HTTP API | current release |
| Python (for this skill's scripts) | 3.9 | 3.11+ |
| GPU | 6 GB VRAM (SD1.5, 512px) | 12 GB+ (SDXL at ~1 MP) |
| Disk | model-dependent | 50 GB+ free for a few checkpoints |
| Optional | Pillow (image tools / QC downscale) | `python -m pip install pillow` |

CPU-only generation works but is extremely slow; treat it as unsupported for
interactive use. Apple Silicon (MPS) and AMD (ROCm on Linux) are supported by
ComfyUI itself; the HTTP interface is identical.

## Install ComfyUI

### Windows (portable build)

1. Download the portable archive from the official ComfyUI release page and
   extract it (e.g. `D:\ComfyUI_windows_portable`).
2. Start it with `run_nvidia_gpu.bat`, or directly:

   ```bat
   python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build --port 8188
   ```

3. Do not move model files into a folder that merely *looks* like an install.
   Use the directory printed by `python scripts/comfy.py doctor` (`comfy_dir`).

### Linux / macOS (manual)

```bash
git clone https://github.com/comfyanonymous/ComfyUI
cd ComfyUI
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python main.py --port 8188
```

Add `--listen 127.0.0.1` explicitly if your build defaults to another bind
address. For Apple Silicon no extra flag is needed.

### Verify

```bash
python scripts/comfy.py doctor
```

`doctor` exits non-zero when nothing answers. Start ComfyUI in the foreground
first, or run it as a service, then retry.

## Choose the server address (local or remote)

If ComfyUI runs on another machine, another port, or under a reverse-proxy path,
point the client at it once:

```bash
python scripts/comfy.py connect http://192.168.1.20:8188
```

`connect` verifies `/system_stats` and saves the address. From then on
`doctor`, `models`, `txt2img` and the other commands use it, on any shell and
from any working directory.

- Temporary override: `python scripts/comfy.py doctor --url http://host:8188`
  (or put `--url` before the subcommand).
- Per-shell override: `export COMFY_URL=http://host:8188` (PowerShell:
  `$env:COMFY_URL = "http://host:8188"`).
- Inspect: `python scripts/comfy.py config` (prints the config path and URL).
- Forget: `python scripts/comfy.py disconnect`.

Precedence is `--url` > `COMFY_URL` > saved config > localhost scan. If a
configured address is unreachable, commands fail with that address instead of
silently using a different instance — important when several ComfyUI servers
exist on the network.

Config file locations:

| OS | Path |
|---|---|
| Windows | `%APPDATA%\local-image-generation\config.json` |
| Linux/macOS | `$XDG_CONFIG_HOME/local-image-generation/config.json` or `~/.config/local-image-generation/config.json` |
| Any | set `COMFY_CONFIG` to override the path |

The config contains only the URL, server version and connection timestamp; no
credentials.

Supported address forms: `host:8188`, `http://host:8188`, `https://host:8188`,
and a reverse-proxy prefix such as `https://example.com/comfy`. A trailing
slash is ignored.

## Install models

At minimum one checkpoint (or one separated model set):

```
ComfyUI/models/checkpoints/          # all-in-one SDXL / SD1.5 checkpoints
ComfyUI/models/diffusion_models/     # UNET-only models
ComfyUI/models/text_encoders/        # CLIP / T5 / Qwen text encoders
ComfyUI/models/vae/                  # VAEs for separated models
ComfyUI/models/loras/                # LoRAs
ComfyUI/models/upscale_models/       # ESRGAN-style upscalers
ComfyUI/models/background_removal/   # BiRefNet etc.
```

Use `scripts/seg_download.py` for large files and `scripts/safetensors_info.py`
to confirm what a file actually is. Details: `models.md`.

## Install this skill

Any host that follows the Agent Skills layout (`<name>/SKILL.md`) can load it.
Copy the whole `local-image-generation/` directory — references and scripts are
resolved relative to `SKILL.md`.

Common skill roots (pick the one your agent uses):

| Host family | Typical root |
|---|---|
| DeepSeek Harness | `~/.dsh/skills/` |
| Claude-style agents | `~/.claude/skills/` |
| Hermes-style agents | `~/.hermes/skills/` or the host's skills folder |
| Project-scoped | `<project>/.agents/skills/` or `<project>/.dsh/skills/` |

Requirements:

- The directory must be a **direct child** of the skills root; recursive
  `**/SKILL.md` discovery is not universal.
- The directory name and `name:` in frontmatter should match (kebab-case).
- Keep `scripts/` and `references/` next to `SKILL.md`.

The scripts are plain Python and do not need installation. Run them from the
skill directory (or pass full paths):

```bash
cd /path/to/local-image-generation
python scripts/comfy.py doctor
```

## Environment variables

| Variable | Purpose |
|---|---|
| `COMFY_URL` | Skip discovery, use this base URL (e.g. `http://192.168.1.20:8188`) |
| `COMFY_CONFIG` | Override the saved-server config path (useful for tests or per-project configs) |
| `COMFYUI_DIR` | The directory containing `ComfyUI/main.py`; enables `restart` and manual model placement |
| `VISION_BASE_URL` | OpenAI-compatible base URL for `qc_image.py` |
| `VISION_MODEL` | Model name for `qc_image.py` |
| `VISION_API_KEY` | API key for `qc_image.py` (also accepts `OPENAI_API_KEY` / `DEEPSEEK_API_KEY`) |

## Remote ComfyUI

- On the server, start with `--listen 0.0.0.0 --port 8188` (or a specific LAN
  interface). The default `127.0.0.1` bind is not reachable from other machines.
- On the client, run `connect http://server:8188` once. Verify from another
  machine with `doctor`; a failure usually means a firewall rule, a VPN, or the
  wrong bind address.
- Open the port only on the trusted LAN. If the client and server are on
  different networks, use a VPN or SSH tunnel rather than port forwarding.
- ComfyUI has **no authentication**. Never expose it directly to the internet;
  use a VPN, SSH tunnel, or an authenticating reverse proxy.
- Image uploads (`img2img`, `inpaint`) go over the same HTTP connection, so the
  client does not need filesystem access to the server.
- Large outputs can take minutes; raise `--timeout` for slow links.
- If a reverse proxy adds a path prefix, connect to the full public base URL
  (e.g. `https://example.com/comfy`); the client appends `/system_stats`,
  `/prompt`, etc. to it.

## Troubleshooting installation

- `doctor` cannot find anything: see `discovery.md`.
- `ModuleNotFoundError: PIL`: `python -m pip install pillow` (only needed for
  `image_tools.py` and for downscaling in `qc_image.py`).
- ComfyUI starts but the browser UI is empty: model folders are missing or
  empty; install a checkpoint and restart.
- Port already in use: another instance is running; discover it with `doctor`
  or choose a different `--port` when launching.
