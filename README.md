# local-image-generation (portable, agent-agnostic)

A skill + CLI for running ComfyUI / Stable Diffusion image workflows on **any
machine**, from **any agent** that can execute Python. It replaces hard-coded
paths, vendor-specific tools, and shell-specific commands with runtime
discovery and one Python entry point.

## Why this exists

The original version was written for one machine and one agent host: fixed
`D:\...` paths, a specific model list, `bash` snippets, `browser_exec`,
`MEDIA:`, a vendor plugin, and a vendor `.env` location. That does not survive a
copy to another computer, another OS, or another agent.

This version keeps the hard-won operational knowledge (VRAM behavior, model
families, denoise sweet spots, prompt craft, failure diagnosis) and replaces the
environment-specific parts with:

- **Runtime discovery** — probes the HTTP API, reads model lists from the live
  server, infers the install directory, never trusts folder names.
- **Python-only tooling** — Windows / macOS / Linux, Python 3.9+, standard
  library. No bash, PowerShell, curl, or agent-specific tool required.
- **Explicit capabilities** — if you can run a shell, use `scripts/comfy.py`; if
  you cannot, use raw HTTP (`references/api.md`); if you cannot see images, use
  `scripts/qc_image.py` or `scripts/image_tools.py`.
- **Graceful failure** — actionable errors, `--json` output, no silent fallback
  to a different ComfyUI instance.

## Install

Copy the whole directory into your agent's skills root (the directory that
contains `SKILL.md`):

```text
<skills-root>/local-image-generation/
    SKILL.md
    references/
    scripts/
```

Common roots: `~/.dsh/skills`, `~/.claude/skills`, `~/.hermes/skills`,
`<project>/.agents/skills`. Keep it a direct child; avoid nesting it under an
extra category folder unless your host supports recursive discovery.

Python packages: none required for `comfy.py`, `seg_download.py`,
`safetensors_info.py`. Pillow is optional and only needed for `image_tools.py`
and downscaling in `qc_image.py`:

```bash
python -m pip install pillow
```

## Quick start

Point at the server first. ComfyUI does not have to be on this machine: pass a
LAN address, a custom port, or an HTTPS proxy URL.

```bash
cd local-image-generation

# once per machine (omit if ComfyUI is local on port 8188)
python scripts/comfy.py connect http://192.168.1.20:8188

python scripts/comfy.py doctor
python scripts/comfy.py models
python scripts/comfy.py txt2img --prompt "1girl, full body, white background" --width 896 --height 1344 --seeds 1,2,3 --out ./gen
```

`connect` verifies and saves the address; later commands use it automatically.
Override for one command with `--url`, or per shell with `COMFY_URL`. Inspect
with `python scripts/comfy.py config`, forget with `disconnect`.

Then inspect, iterate, and deliver:

```bash
python scripts/qc_image.py "gen/*.png"         # if you cannot see images
python scripts/comfy.py img2img --image gen/xxx.png --denoise 0.35 --prompt "..."
python scripts/comfy.py inpaint --image ... --mask ... --prompt "..."
python scripts/comfy.py upscale --image ... --model 4x-AnimeSharp.pth
```

## What is inside

| Path | Purpose |
|---|---|
| `SKILL.md` | Operating procedure for the agent; start here |
| `references/` | Setup, discovery, models, generation, editing, QC, troubleshooting, raw API |
| `scripts/comfy.py` | Address selection (`connect`/`config`), discovery, model listing, txt2img/img2img/inpaint/upscale, VRAM free, restart |
| `scripts/seg_download.py` | Segmented resumable downloads with size/SHA-256 verification |
| `scripts/safetensors_info.py` | Read model/LoRA metadata without loading weights |
| `scripts/qc_image.py` | Batch scoring through any OpenAI-compatible vision endpoint |
| `scripts/image_tools.py` | Palettes, diffs, masks, crops, contact sheets (Pillow) |
| `tests/smoke.py` | End-to-end check against a live server |
| `tests/test_unit.py` | Offline unit tests (no ComfyUI, network, or GPU) |
| `.github/workflows/ci.yml` | CI matrix: Python 3.9–3.13, syntax + unit tests |
| `NOTICE` | Trademarks, model licenses, security and warranty notes |

## Server address

The address is a first-class setting, not a hard-coded port:

| Method | Scope | Example |
|---|---|---|
| `comfy.py connect URL` | Persistent (per user) | `connect http://192.168.1.20:8188` |
| `--url URL` | One command | `doctor --url http://host:8188` |
| `COMFY_URL` | One shell/session | `export COMFY_URL=http://host:8188` |
| Localhost scan | Fallback | `doctor` probes 8188/8189/... automatically |

Precedence: `--url` > `COMFY_URL` > saved config > scan. The saved config is
`%APPDATA%\local-image-generation\config.json` on Windows and
`~/.config/local-image-generation/config.json` on Linux/macOS (`COMFY_CONFIG`
overrides). It stores only the URL and version — no credentials.

Remote servers work for generation, img2img/inpaint (images are uploaded over
HTTP), and outputs (downloaded over HTTP). Start the server with `--listen
0.0.0.0` and open the port only on a trusted network; ComfyUI has no
authentication.

## Agent capability matrix

| Agent can… | Use |
|---|---|
| Run shell commands | `python scripts/comfy.py …` (works in bash, zsh, PowerShell, cmd) |
| Make HTTP requests only | Endpoints and graph JSON in `references/api.md` |
| View local images | `read`/attach the output file; no QC API needed |
| Not view images | `qc_image.py` (vision endpoint) and/or `image_tools.py` (pixel checks) |
| Run Python but no shell | Import `scripts/comfy.py` is not required; call its functions or replicate with `api.md` |

No instruction in `SKILL.md` names a specific agent's tool, so the same text
works for coding agents, desktop assistants, and custom runtimes.

## Tested environment

- ComfyUI 0.34.0 (Windows portable), RTX 4070 Ti 12 GB
- SDXL checkpoint (Illustrious-XL), separated Anima Turbo + LoRA, img2img,
  inpaint (`SetLatentNoiseMask`), 4x upscale, mask/palette/diff tools,
  segmented download against a local Range server
- Python 3.12 and 3.13
- Fresh-context agent test: an agent that saw only `SKILL.md` discovered the
  server and produced a verified 512×512 image on the first attempt

Other versions: the CLI reads `/object_info` and adapts to available node
options; if a node or sampler is missing it reports it rather than guessing.

## Known limitations

- ComfyUI versions before the HTTP API v1 layout may differ; `doctor` will show
  a version, but node schemas are the real compatibility surface.
- Some SD3.5/Flux releases are diffusion-only files even when named
  "checkpoint"; the CLI supports all-in-one checkpoints and single-text-encoder
  separated models, not multi-encoder graphs (`DualCLIPLoader` /
  `TripleCLIPLoader`). Such models need a hand-built graph per `references/api.md`.
- One image per job is the default; very large batches are better split across
  seeds to keep memory bounded.
- `restart` is best-effort: it needs the install directory and interpreter.
  Wrapper scripts/services may need their own stop procedure.
- Background removal nodes are detected but not wrapped in a CLI subcommand yet;
  the API graph is documented in `api.md`-style JSON if needed.
- Vision QC quality depends entirely on the endpoint; treat scores as relative.

## Development

Offline tests (no ComfyUI required; this is what CI runs):

```bash
python -m unittest discover -s tests -p "test_*.py" -v
```

End-to-end smoke test (requires a running ComfyUI and a model):

```bash
python tests/smoke.py
```

The smoke test is intentionally manual: GitHub-hosted runners have no GPU or
ComfyUI server.

## Privacy and safety

- `img2img` and `inpaint` upload local images to the configured ComfyUI server.
- `qc_image.py` sends images to the vision endpoint you choose.
- `seg_download.py --insecure` disables TLS verification; use it only for a
  mirror you trust.
- ComfyUI has no authentication. Do not expose it to the internet without a
  VPN, SSH tunnel, or authenticating proxy.
- `restart --yes` kills the process listening on the target port. Inspect with
  `--dry-run` and ask the user before running it on a shared machine.

## Disclaimer

This is a community project. It is not affiliated with, endorsed by, or
sponsored by ComfyUI, Stability AI, or any model author. It contains no model
weights and grants no rights to any model. Model licenses and acceptable-use
policies apply to anything you download or generate. See `NOTICE`.

## License

MIT © 2026 bravegentleman. Model weights keep their own licenses. See `LICENSE`
and `NOTICE`.

## 中文速览

这是一个与具体 agent、具体机器解耦的 ComfyUI 出图 skill：

1. 把整个目录放进你的 agent 技能目录（如 `~/.dsh/skills/`），保持
   `SKILL.md` 在目录根。
2. 如果 ComfyUI 在别的机子或别的端口，先 `python scripts/comfy.py connect
   http://192.168.1.20:8188` 存下地址；之后所有命令自动使用它，也可以用
   `--url` 或 `COMFY_URL` 临时覆盖。`config` 查看，`disconnect` 清除。
3. 跑 `python scripts/comfy.py doctor`：读取显存与模型列表，并显示地址来源
   （flag/env/config/localhost），不依赖任何写死的盘符。
4. 生成/编辑统一用 `scripts/comfy.py`；看不了图就用 `qc_image.py` 或
   `image_tools.py` 做质检；没有 shell 的 agent 可按 `references/api.md`
   直接发 HTTP。
5. 只依赖 Python 3.9+ 标准库（Pillow 可选），Windows/macOS/Linux 通用。
6. 离线测试：`python -m unittest discover -s tests -p "test_*.py" -v`；
   有 ComfyUI 时再跑 `python tests/smoke.py`。
