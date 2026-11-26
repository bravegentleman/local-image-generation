# Discovery, endpoints and directory mapping

## What `doctor` does

1. Resolves the address in this order: explicit `--url`, then `COMFY_URL`, then
   the saved `connect` config, then a localhost port scan.
2. Probes `http://127.0.0.1:<port>` and `http://localhost:<port>` for ports
   `8188, 8189, 8187, 8000, 8080, 7860` only when nothing was configured.
3. Accepts the first response whose `GET /system_stats` contains
   `system.comfyui_version`.
4. Reads model lists from targeted `GET /object_info/<Node>` calls (never the
   full `/object_info`, which can be several megabytes).
5. Tries to infer `comfy_dir` from running process command lines and common
   layouts; it verifies that `<dir>/ComfyUI/main.py` or `<dir>/main.py` exists.

A configured URL (`--url`, `COMFY_URL`, or saved config) is authoritative: if it
fails, the command fails with that address instead of silently using another
local instance. This matters when several ComfyUI servers exist on a network.

The printed `source=` tells you which rule won:

| `source` | Meaning |
|---|---|
| `flag` | `--url` on this command |
| `env` | `COMFY_URL` |
| `config` | Saved by `comfy.py connect` |
| `localhost` | Automatic port scan (nothing configured) |

## Choose an address

```bash
python scripts/comfy.py connect http://192.168.1.20:8188
python scripts/comfy.py connect 192.168.1.20:8188          # scheme optional
python scripts/comfy.py connect https://example.com/comfy  # proxy prefix
python scripts/comfy.py config                             # show saved URL + path
python scripts/comfy.py disconnect                         # forget it
```

`connect` verifies the server before saving. A failed connect changes nothing.
The config path is `%APPDATA%\local-image-generation\config.json` on Windows and
`~/.config/local-image-generation/config.json` on Linux/macOS; override it with
`COMFY_CONFIG` (handy for tests or one config per project).

## Useful `/system_stats` fields

| Field | Meaning |
|---|---|
| `system.comfyui_version` | Version check; changes node availability |
| `system.python_version` | Python used by the server |
| `system.argv` | How the server was started; useful for locating the install |
| `system.ram_total` / `ram_free` | Host RAM; low RAM causes slow fallback |
| `devices[].name` | GPU or CPU device |
| `devices[].vram_total` / `vram_free` | Video memory; check before generating |

`vram_free` is the number that matters. A 12 GB card reporting 5 GB free will
often OOM on an SDXL job even though a 6 GB card with nothing cached succeeds.

## Multiple instances

A second ComfyUI on port 8189, or a remote server, is common. Save the one you
want, or override per command:

```bash
python scripts/comfy.py connect http://127.0.0.1:8189
# or, for a single command / shell:
python scripts/comfy.py doctor --url http://127.0.0.1:8189
export COMFY_URL=http://192.168.1.20:8188
```

Everything downstream (`models`, `txt2img`, `free`, `history`, ...) accepts the
same `--url`, and uses the saved config when no flag or env var is present.

## Mapping directories to the running instance

The model list comes from the server, so you do not need filesystem access to
*use* a model. You only need `comfy_dir` to:

- place a newly downloaded file in the correct folder,
- restart the process,
- inspect logs.

When `doctor` prints `comfy_dir: (unknown)`:

1. Set `COMFYUI_DIR` to the directory containing `ComfyUI/main.py` if you know
   it.
2. Or derive it from `system.argv` / the process command line manually.
3. If the server is remote, do not guess: install models on the server or use
   its own management tooling.

A portable Windows install looks like:

```
<comfy_dir>/
  python_embeded/python.exe
  ComfyUI/main.py
  ComfyUI/models/checkpoints/...
  run_nvidia_gpu.bat
```

A git checkout looks like:

```
<comfy_dir>/
  main.py
  models/checkpoints/...
```

`doctor` accepts both layouts.

## HTTP API essentials

| Endpoint | Purpose |
|---|---|
| `GET /system_stats` | Version, devices, VRAM, RAM |
| `GET /object_info/<Node>` | Input schema and available options for one node |
| `POST /prompt` | Queue a workflow; returns `prompt_id` |
| `GET /history/<prompt_id>` | Status, error messages, output file names |
| `GET /view?filename=&subfolder=&type=output` | Download an output |
| `POST /upload/image` | Upload an input image or mask (multipart) |
| `POST /free` | Unload cached models and free VRAM |
| `GET /queue` | Running and pending jobs |
| `POST /interrupt` | Cancel the running job |

The CLI wraps all of these; raw JSON examples are in `api.md`.

## Discovery failures

| Symptom | Likely cause | Fix |
|---|---|---|
| `no ComfyUI instance answered` | Not on this machine, different port, firewall | Ask for the address and run `comfy.py connect http://host:8188`; check `netstat -ano` / `lsof -i` |
| `config server ... is unreachable` | Saved server is down or moved | Reconnect to the right address, or `disconnect` to fall back to discovery |
| `HTTP 404` on `/system_stats` | Reverse proxy points at the wrong path | Use the full external base URL; configure the proxy to forward `/` |
| Responds but `version=null` | Not ComfyUI (another app) | Choose the right port |
| `comfy_dir unknown` | Process scan blocked or remote | Set `COMFYUI_DIR`, or ignore (not needed for generation) |
| Models list empty | No model files installed, or wrong instance | Install into `<comfy_dir>/ComfyUI/models/...`; verify with `/object_info/CheckpointLoaderSimple` |

## Ports and binding

- Default ComfyUI port is `8188`.
- `--listen 127.0.0.1` restricts to localhost; `0.0.0.0` exposes the LAN.
- There is no login. Treat an exposed instance as an unauthenticated file and
  GPU service.
