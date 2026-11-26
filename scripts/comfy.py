#!/usr/bin/env python3
"""Portable ComfyUI control CLI.

Works on Windows, macOS and Linux with Python 3.9+ and the standard library.
The only interface used is ComfyUI's HTTP API, so the same commands work against
a local or a remote instance.

Typical use:

    python comfy.py doctor
    python comfy.py models
    python comfy.py txt2img --model Illustrious-XL-v1.1.safetensors \
        --prompt "1girl, full body, white background" --width 896 --height 1344 \
        --seeds 1,2,3 --out ./gen
    python comfy.py img2img --image in.png --denoise 0.4 --prompt "..." --out ./gen
    python comfy.py inpaint --image in.png --mask mask.png --prompt "..." --out ./gen
    python comfy.py upscale --image in.png --model 4x-AnimeSharp.pth --out ./gen
    python comfy.py free
    python comfy.py restart --yes

Set COMFY_URL (e.g. http://127.0.0.1:8188) to skip discovery, or pass --url.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

VERSION = "2.0.0"
DEFAULT_PORTS = (8188, 8189, 8187, 8000, 8080, 7860)
DEFAULT_NEGATIVE = (
    "low quality, worst quality, worst detail, bad anatomy, bad hands, "
    "extra digits, missing fingers, watermark, signature, text, "
    "jpeg artifacts, blurry, deformed"
)
WINDOWS_DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


class ComfyError(RuntimeError):
    """A user-facing failure: bad URL, HTTP error, rejected workflow, timeout."""


# --------------------------------------------------------------------------- #
# HTTP helpers
# --------------------------------------------------------------------------- #

def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        raise ComfyError("empty ComfyUI URL")
    if "://" not in url:
        url = "http://" + url
    return url.rstrip("/")


def _short(text: bytes, limit: int = 900) -> str:
    s = text.decode("utf-8", "replace")
    return s if len(s) <= limit else s[:limit] + "..."


def request(method: str, url: str, data: bytes | None = None,
            headers: dict | None = None, timeout: float = 60) -> bytes:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        raise ComfyError(f"{method} {url} -> HTTP {exc.code}: {_short(exc.read())}") from None
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise ComfyError(f"{method} {url} unreachable: {reason}") from None
    except (TimeoutError, ConnectionError, socket.timeout) as exc:
        raise ComfyError(f"{method} {url} timed out: {exc}") from None


def get_json(url: str, timeout: float = 60):
    raw = request("GET", url, timeout=timeout)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        raise ComfyError(f"GET {url} returned non-JSON: {_short(raw)}") from None


def post_json(url: str, payload, timeout: float = 60):
    raw = request(
        "POST", url, json.dumps(payload).encode("utf-8"),
        {"Content-Type": "application/json"}, timeout,
    )
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except ValueError:
        raise ComfyError(f"POST {url} returned non-JSON: {_short(raw)}") from None


# --------------------------------------------------------------------------- #
# Discovery
# --------------------------------------------------------------------------- #

def system_stats(base: str, timeout: float = 5) -> dict:
    data = get_json(f"{base}/system_stats", timeout=timeout)
    if not isinstance(data, dict) or "system" not in data:
        raise ComfyError(f"{base} does not look like ComfyUI (no system_stats.system)")
    return data


def _candidate_urls(explicit: str | None) -> list[str]:
    candidates: list[str] = []
    if explicit:
        candidates.append(explicit)
    env = os.environ.get("COMFY_URL")
    if env:
        candidates.append(env)
    for port in DEFAULT_PORTS:
        for host in ("127.0.0.1", "localhost"):
            candidates.append(f"http://{host}:{port}")
    seen, ordered = set(), []
    for url in candidates:
        try:
            url = normalize_url(url)
        except ComfyError:
            continue
        if url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


# --------------------------------------------------------------------------- #
# Saved server address
# --------------------------------------------------------------------------- #

def config_path() -> Path:
    override = os.environ.get("COMFY_CONFIG")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        root = os.environ.get("APPDATA")
        base = Path(root) if root else Path.home() / "AppData" / "Roaming"
        return base / "local-image-generation" / "config.json"
    root = os.environ.get("XDG_CONFIG_HOME")
    base = Path(root) if root else Path.home() / ".config"
    return base / "local-image-generation" / "config.json"


def load_config() -> dict:
    path = config_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        print(f"warning: ignoring unreadable config {path}", file=sys.stderr)
        return {}


def save_config(data: dict) -> Path:
    path = config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except OSError as exc:
        raise ComfyError(f"cannot write config {path}: {exc}") from None
    return path


def clear_config() -> Path:
    path = config_path()
    try:
        if path.exists():
            path.unlink()
    except OSError as exc:
        raise ComfyError(f"cannot remove config {path}: {exc}") from None
    return path


def resolve_base(explicit: str | None) -> tuple[str | None, str]:
    """Return (base_url, source) without touching the network.

    Precedence: --url > COMFY_URL > saved config > localhost port scan.
    """
    if explicit:
        return normalize_url(explicit), "flag"
    env = os.environ.get("COMFY_URL")
    if env:
        return normalize_url(env), "env"
    saved = load_config().get("url")
    if saved:
        return normalize_url(str(saved)), "config"
    return None, "discovery"


def discover(explicit: str | None = None, timeout: float = 1.0, with_source: bool = False):
    """Return (base_url, stats[, source]) for the configured/first instance.

    --url, COMFY_URL and the saved config are authoritative: if that server is
    unreachable the call fails instead of silently using another instance.
    """
    base, source = resolve_base(explicit)
    if base:
        try:
            stats = system_stats(base, timeout=max(timeout, 3))
        except ComfyError as exc:
            if source == "flag":
                hint = "Pass a different --url, or run `comfy.py connect <url>` to change the default."
            elif source == "env":
                hint = "Unset COMFY_URL or run `comfy.py connect <url>` to use another server."
            else:
                hint = "Run `comfy.py connect <url>` to point at another server."
            raise ComfyError(f"{source} server {base} is unreachable: {exc}\n{hint}") from None
        return (base, stats, source) if with_source else (base, stats)

    tried = []
    for url in _candidate_urls(None):
        tried.append(url)
        try:
            stats = system_stats(url, timeout=timeout)
            return (url, stats, "localhost") if with_source else (url, stats)
        except ComfyError:
            continue
    hint = ("\nNo saved address, no COMFY_URL, and no local instance answered. "
            "Ask the user for the ComfyUI address, then run:\n"
            "  python scripts/comfy.py connect http://host:8188\n"
            "Tried: " + ", ".join(tried))
    raise ComfyError("no ComfyUI instance answered." + hint)


def object_info(base: str, node: str, timeout: float = 10) -> dict | None:
    """Targeted /object_info/<node>; returns None when the node is not installed."""
    try:
        data = get_json(f"{base}/object_info/{urllib.parse.quote(node)}", timeout=timeout)
    except ComfyError as exc:
        if "HTTP 404" in str(exc):
            return None
        raise
    return data.get(node) if isinstance(data, dict) else None


def _option_values(info: dict | None, input_name: str) -> list[str]:
    if not info:
        return []
    spec = info.get("input", {}).get("required", {}).get(input_name)
    if not spec:
        return []
    head = spec[0]
    if isinstance(head, list):
        values = head
    elif head == "COMBO" and len(spec) > 1 and isinstance(spec[1], dict):
        values = spec[1].get("options", [])
    else:
        return []
    return [str(v) for v in values if str(v).upper() != "COMBO"]


def inventory(base: str) -> dict:
    """Model lists and capability flags read from the live server."""
    nodes = {
        "CheckpointLoaderSimple": ("checkpoints", "ckpt_name"),
        "UNETLoader": ("diffusion_models", "unet_name"),
        "CLIPLoader": ("text_encoders", "clip_name"),
        "VAELoader": ("vae", "vae_name"),
        "LoraLoader": ("loras", "lora_name"),
        "UpscaleModelLoader": ("upscale_models", "model_name"),
        "LoadBackgroundRemovalModel": ("background_removal", "bg_removal_name"),
    }
    inv: dict = {"_available": {}}
    for node, (key, input_name) in nodes.items():
        info = object_info(base, node)
        inv["_available"][node] = info is not None
        inv[key] = _option_values(info, input_name) if info else []
    ks = object_info(base, "KSampler")
    inv["samplers"] = _option_values(ks, "sampler_name")
    inv["schedulers"] = _option_values(ks, "scheduler")
    inv["_available"]["LoraLoader"] = object_info(base, "LoraLoader") is not None
    inv["_available"]["LoraLoaderModelOnly"] = object_info(base, "LoraLoaderModelOnly") is not None
    inv["_available"]["SetLatentNoiseMask"] = object_info(base, "SetLatentNoiseMask") is not None
    inv["_available"]["RemoveBackground"] = object_info(base, "RemoveBackground") is not None
    inv["_available"]["CLIPLoader"] = object_info(base, "CLIPLoader") is not None
    return inv


# --------------------------------------------------------------------------- #
# Locating the installation (best effort; only needed for restart / model placement)
# --------------------------------------------------------------------------- #

def _run_output(cmd: list[str], timeout: float = 20) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return ""
    raw = out.stdout or b""
    for enc in ("utf-8", "cp1252", "cp936"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def _process_commands() -> list[str]:
    if os.name == "nt":
        ps = (
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
            "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'main\\.py' } "
            "| ForEach-Object { $_.CommandLine }"
        )
        return [l for l in _run_output(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps]
        ).splitlines() if l.strip()]
    if sys.platform == "darwin":
        text = _run_output(["ps", "-ax", "-o", "command="])
        return [l for l in text.splitlines() if "main.py" in l]
    commands = []
    proc = Path("/proc")
    if proc.is_dir():
        for entry in proc.iterdir():
            if not entry.name.isdigit():
                continue
            try:
                raw = (entry / "cmdline").read_bytes()
            except OSError:
                continue
            if b"main.py" in raw:
                commands.append(raw.replace(b"\0", b" ").decode("utf-8", "replace"))
    return commands


def _dirs_from_command(cmd: str) -> list[Path]:
    """Derive candidate ComfyUI roots from a process command line."""
    dirs: list[Path] = []
    try:
        tokens = shlex.split(cmd, posix=(os.name != "nt"))
    except ValueError:
        tokens = cmd.split()
    python_path = None
    main_token = None
    for token in tokens:
        low = token.lower().strip('"')
        if low.endswith("python.exe") or low.endswith("python") or low.endswith("python3"):
            python_path = Path(token.strip('"'))
        if low.endswith("main.py"):
            main_token = token.strip('"')
    if python_path:
        py = python_path
        if py.parent.name.lower() == "python_embeded":
            dirs.append(py.parent.parent)
        elif py.parent.name.lower() in ("scripts", "bin"):
            dirs.append(py.parent.parent.parent if py.parent.parent.name.lower() in (".venv", "venv") else py.parent.parent)
        dirs.append(py.parent)
    if main_token and os.path.isabs(main_token):
        dirs.append(Path(main_token).parent.parent)
    return dirs


def find_comfy_dir(inv: dict | None = None) -> tuple[Path | None, Path | None]:
    """Return (comfy_root, python_executable) or (None, None) when not inferable.

    comfy_root is the directory containing `ComfyUI/main.py` (portable build) or
    `main.py` (git checkout). Models live under `<comfy_root>/ComfyUI/models`
    or `<comfy_root>/models`.
    """
    env_dir = os.environ.get("COMFYUI_DIR")
    candidates: list[Path] = []
    if env_dir:
        candidates.append(Path(env_dir))
    candidates += [Path.cwd(), Path.home() / "ComfyUI", Path("/opt/ComfyUI")]

    commands = _process_commands()
    for cmd in commands:
        if "--port" in cmd and "main.py" not in cmd:
            continue
        candidates += _dirs_from_command(cmd)

    seen = set()
    for root in candidates:
        for cand in (root, root / "ComfyUI"):
            key = str(cand).lower()
            if key in seen:
                continue
            seen.add(key)
            if (cand / "ComfyUI" / "main.py").is_file() and (cand / "ComfyUI" / "comfy").is_dir():
                return cand, _python_for(cand)
            if (cand / "main.py").is_file() and (cand / "comfy").is_dir():
                return cand, _python_for(cand)
    return None, None


def _python_for(root: Path) -> Path | None:
    if os.name == "nt":
        embedded = root / "python_embeded" / "python.exe"
        if embedded.is_file():
            return embedded
    for rel in ("venv/bin/python", ".venv/bin/python", "python_embeded/python", "venv/Scripts/python.exe", ".venv/Scripts/python.exe"):
        p = root / rel
        if p.is_file():
            return p
    return None


# --------------------------------------------------------------------------- #
# Model selection and family defaults
# --------------------------------------------------------------------------- #

FAMILY_DEFAULTS = {
    "anima": dict(width=1024, height=1024, steps=10, cfg=1.0,
                  sampler="er_sde", scheduler="simple", clip_type="qwen_image"),
    "sdxl": dict(width=1024, height=1024, steps=28, cfg=4.5,
                 sampler="euler_ancestral", scheduler="normal", clip_type=None),
    "sd15": dict(width=512, height=512, steps=25, cfg=7.0,
                 sampler="dpmpp_2m", scheduler="karras", clip_type=None),
    "sd3": dict(width=1024, height=1024, steps=28, cfg=4.5,
                sampler="euler", scheduler="normal", clip_type=None),
    "generic": dict(width=1024, height=1024, steps=28, cfg=4.5,
                    sampler="euler_ancestral", scheduler="normal", clip_type=None),
}


def guess_family(model: str, kind: str) -> str:
    name = model.lower()
    if "anima" in name:
        return "anima"
    if any(k in name for k in ("illustrious", "noobai", "animagine", "pony", "sdxl", "xl-v")):
        return "sdxl"
    if "sd3" in name:
        return "sd3"
    if any(k in name for k in ("sd15", "sd1.5", "v1-5", "sd_v1")):
        return "sd15"
    return "sdxl" if kind == "checkpoint" else "generic"


def choose_model(inv: dict, name: str | None) -> dict:
    pools = [("checkpoint", inv.get("checkpoints", [])),
             ("unet", inv.get("diffusion_models", []))]
    if name:
        for kind, pool in pools:
            if name in pool:
                return {"kind": kind, "name": name}
        for kind, pool in pools:
            for item in pool:
                if item.lower() == name.lower() or Path(item).name.lower() == Path(name).name.lower():
                    return {"kind": kind, "name": item}
        available = inv.get("checkpoints", []) + inv.get("diffusion_models", [])
        raise ComfyError("model not found: %r\navailable: %s" % (name, ", ".join(available) or "(none)"))
    if inv.get("checkpoints"):
        preferred = [m for m in inv["checkpoints"] if any(
            k in m.lower() for k in ("illustrious", "noobai", "animagine", "sdxl"))]
        return {"kind": "checkpoint", "name": (preferred or inv["checkpoints"])[0]}
    if inv.get("diffusion_models"):
        preferred = [m for m in inv["diffusion_models"] if "anima" in m.lower()]
        return {"kind": "unet", "name": (preferred or inv["diffusion_models"])[0]}
    raise ComfyError("no checkpoints or diffusion models are installed in ComfyUI")


def _pick_encoder(inv: dict, family: str, explicit: str | None) -> tuple[str, str]:
    encoders = inv.get("text_encoders", [])
    if explicit:
        name = explicit
        if name not in encoders and encoders:
            raise ComfyError(f"text encoder not found: {explicit}\navailable: {', '.join(encoders)}")
    elif encoders:
        if family == "anima":
            name = next((e for e in encoders if "qwen" in e.lower()), encoders[0])
        elif family == "sd3":
            name = next((e for e in encoders if "t5" in e.lower()), encoders[0])
        else:
            name = encoders[0]
    else:
        raise ComfyError("no text encoders installed (models/text_encoders)")

    low = name.lower()
    if "qwen" in low:
        clip_type = "qwen_image"
    elif "t5" in low:
        clip_type = "flux" if family in ("flux",) else "sd3"
    else:
        clip_type = "stable_diffusion"
    if family == "anima":
        clip_type = "qwen_image"
    return name, clip_type


def _pick_vae(inv: dict, family: str, explicit: str | None) -> str:
    vaes = inv.get("vae", [])
    if explicit:
        if vaes and explicit not in vaes:
            raise ComfyError(f"VAE not found: {explicit}\navailable: {', '.join(vaes)}")
        return explicit
    if not vaes:
        raise ComfyError("no VAE installed (models/vae)")
    if family == "anima":
        return next((v for v in vaes if "qwen" in v.lower()), vaes[0])
    return vaes[0]


def family_defaults(family: str) -> dict:
    return dict(FAMILY_DEFAULTS.get(family, FAMILY_DEFAULTS["generic"]))


def validate_choice(value: str, options: list[str], label: str) -> str:
    if options and value not in options:
        fallback = options[0]
        print(f"warning: {label} {value!r} not available; using {fallback!r}", file=sys.stderr)
        return fallback
    return value


# --------------------------------------------------------------------------- #
# Workflow graphs
# --------------------------------------------------------------------------- #

class Graph:
    def __init__(self) -> None:
        self.nodes: dict = {}
        self._next = 0

    def add(self, class_type: str, inputs: dict) -> str:
        self._next += 1
        node_id = str(self._next)
        self.nodes[node_id] = {"class_type": class_type, "inputs": inputs}
        return node_id


def add_model(graph: Graph, inv: dict, model: dict, opts: argparse.Namespace) -> dict:
    """Insert loader nodes; return refs {model, clip, vae}."""
    if model["kind"] == "checkpoint":
        node = graph.add("CheckpointLoaderSimple", {"ckpt_name": model["name"]})
        refs = {"model": [node, 0], "clip": [node, 1], "vae": [node, 2]}
    else:
        family = opts.family
        encoder, clip_type = _pick_encoder(inv, family, opts.clip)
        vae = _pick_vae(inv, family, opts.vae)
        unet = graph.add("UNETLoader", {"unet_name": model["name"],
                                        "weight_dtype": opts.weight_dtype})
        clip = graph.add("CLIPLoader", {"clip_name": encoder, "type": opts.clip_type or clip_type})
        vae_node = graph.add("VAELoader", {"vae_name": vae})
        refs = {"model": [unet, 0], "clip": [clip, 0], "vae": [vae_node, 0]}

    if opts.lora:
        strength = float(opts.lora_strength)
        clip_strength = strength if opts.lora_clip_strength is None else float(opts.lora_clip_strength)
        if model["kind"] == "unet" or not inv["_available"].get("LoraLoader", True):
            if not inv["_available"].get("LoraLoaderModelOnly"):
                raise ComfyError("LoRA requested but this ComfyUI has neither LoraLoader nor LoraLoaderModelOnly")
            node = graph.add("LoraLoaderModelOnly", {
                "model": refs["model"], "lora_name": opts.lora, "strength_model": strength})
            refs["model"] = [node, 0]
        else:
            node = graph.add("LoraLoader", {
                "model": refs["model"], "clip": refs["clip"], "lora_name": opts.lora,
                "strength_model": strength, "strength_clip": clip_strength})
            refs["model"] = [node, 0]
            refs["clip"] = [node, 1]
    return refs


def _sampler(graph: Graph, refs: dict, positive: str, negative: str,
             latent: str, seed: int, steps: int, cfg: float,
             sampler: str, scheduler: str, denoise: float) -> str:
    return graph.add("KSampler", {
        "seed": int(seed), "steps": int(steps), "cfg": float(cfg),
        "sampler_name": sampler, "scheduler": scheduler, "denoise": float(denoise),
        "model": refs["model"], "positive": [positive, 0], "negative": [negative, 0],
        "latent_image": [latent, 0],
    })


def txt2img_graph(inv: dict, model: dict, opts: argparse.Namespace, seed: int,
                  width: int, height: int, prefix: str) -> dict:
    graph = Graph()
    refs = add_model(graph, inv, model, opts)
    pos = graph.add("CLIPTextEncode", {"text": opts.prompt, "clip": refs["clip"]})
    neg = graph.add("CLIPTextEncode", {"text": opts.negative, "clip": refs["clip"]})
    latent = graph.add("EmptyLatentImage", {
        "width": width, "height": height, "batch_size": int(opts.batch)})
    ks = _sampler(graph, refs, pos, neg, latent, seed, opts.steps, opts.cfg,
                  opts.sampler, opts.scheduler, 1.0)
    dec = graph.add("VAEDecode", {"samples": [ks, 0], "vae": refs["vae"]})
    graph.add("SaveImage", {"images": [dec, 0], "filename_prefix": prefix})
    return graph.nodes


def img2img_graph(inv: dict, model: dict, opts: argparse.Namespace, seed: int,
                  image_name: str, prefix: str) -> dict:
    graph = Graph()
    refs = add_model(graph, inv, model, opts)
    load = graph.add("LoadImage", {"image": image_name})
    encode = graph.add("VAEEncode", {"pixels": [load, 0], "vae": refs["vae"]})
    pos = graph.add("CLIPTextEncode", {"text": opts.prompt, "clip": refs["clip"]})
    neg = graph.add("CLIPTextEncode", {"text": opts.negative, "clip": refs["clip"]})
    ks = _sampler(graph, refs, pos, neg, encode, seed, opts.steps, opts.cfg,
                  opts.sampler, opts.scheduler, opts.denoise)
    dec = graph.add("VAEDecode", {"samples": [ks, 0], "vae": refs["vae"]})
    graph.add("SaveImage", {"images": [dec, 0], "filename_prefix": prefix})
    return graph.nodes


def inpaint_graph(inv: dict, model: dict, opts: argparse.Namespace, seed: int,
                  image_name: str, mask_name: str, prefix: str) -> dict:
    graph = Graph()
    refs = add_model(graph, inv, model, opts)
    load = graph.add("LoadImage", {"image": image_name})
    mask = graph.add("LoadImageMask", {"image": mask_name, "channel": "red"})
    encode = graph.add("VAEEncode", {"pixels": [load, 0], "vae": refs["vae"]})
    masked = graph.add("SetLatentNoiseMask", {"samples": [encode, 0], "mask": [mask, 0]})
    pos = graph.add("CLIPTextEncode", {"text": opts.prompt, "clip": refs["clip"]})
    neg = graph.add("CLIPTextEncode", {"text": opts.negative, "clip": refs["clip"]})
    ks = _sampler(graph, refs, pos, neg, masked, seed, opts.steps, opts.cfg,
                  opts.sampler, opts.scheduler, opts.denoise)
    dec = graph.add("VAEDecode", {"samples": [ks, 0], "vae": refs["vae"]})
    graph.add("SaveImage", {"images": [dec, 0], "filename_prefix": prefix})
    return graph.nodes


def upscale_graph(opts: argparse.Namespace, image_name: str, prefix: str) -> dict:
    graph = Graph()
    load = graph.add("LoadImage", {"image": image_name})
    loader = graph.add("UpscaleModelLoader", {"model_name": opts.model})
    up = graph.add("ImageUpscaleWithModel", {"upscale_model": [loader, 0], "image": [load, 0]})
    graph.add("SaveImage", {"images": [up, 0], "filename_prefix": prefix})
    return graph.nodes


# --------------------------------------------------------------------------- #
# Upload / queue / history / download
# --------------------------------------------------------------------------- #

def upload_image(base: str, path: str) -> str:
    src = Path(path)
    if not src.is_file():
        raise ComfyError(f"image not found: {path}")
    boundary = "----comfy" + uuid.uuid4().hex
    body = bytearray()

    def field(name: str, value: str) -> None:
        body.extend(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())

    field("type", "input")
    field("overwrite", "true")
    suffix = src.suffix if src.suffix else ".png"
    ascii_name = f"upload_{uuid.uuid4().hex[:10]}{suffix}"
    body.extend(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{ascii_name}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n".encode()
    )
    body.extend(src.read_bytes())
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode())

    raw = request("POST", f"{base}/upload/image", bytes(body),
                  {"Content-Type": f"multipart/form-data; boundary={boundary}"}, timeout=180)
    try:
        data = json.loads(raw)
    except ValueError:
        raise ComfyError(f"upload returned non-JSON: {_short(raw)}") from None
    name = data.get("name")
    if not name:
        raise ComfyError(f"upload failed: {data}")
    subfolder = (data.get("subfolder") or "").strip("/")
    return f"{subfolder}/{name}" if subfolder else name


def queue_prompt(base: str, graph: dict) -> str:
    try:
        data = post_json(f"{base}/prompt", {"prompt": graph})
    except ComfyError as exc:
        raise ComfyError(f"workflow rejected: {exc}") from None
    if "prompt_id" not in data:
        detail = json.dumps(data.get("error") or data.get("node_errors") or data)[:1200]
        raise ComfyError(f"workflow rejected: {detail}")
    return data["prompt_id"]


def wait_history(base: str, prompt_id: str, timeout: float = 900, poll: float = 1.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        history = get_json(f"{base}/history/{prompt_id}")
        if prompt_id in history:
            entry = history[prompt_id]
            status = entry.get("status", {})
            if status.get("status_str") == "error":
                messages = []
                for msg in status.get("messages", []):
                    if isinstance(msg, list) and msg and msg[0] == "execution_error":
                        info = msg[1] if len(msg) > 1 else {}
                        messages.append(str(info.get("exception_message") or info)[:500])
                detail = "; ".join(messages) or "unknown error"
                if "clip input is invalid" in detail.lower() or "valid clip" in detail.lower():
                    detail += (
                        "\nHint: this checkpoint probably has no CLIP/VAE inside it. "
                        "Use a full checkpoint, or move the file to models/diffusion_models "
                        "and pass --clip/--vae (separated model path)."
                    )
                raise ComfyError("generation failed: " + detail)
            return entry
        time.sleep(poll)
    raise ComfyError(
        f"timed out after {timeout:.0f}s waiting for {prompt_id}. "
        f"Check GET {base}/queue and GET {base}/history/{prompt_id}."
    )


def download_images(base: str, entry: dict, outdir: str) -> list[str]:
    saved: list[str] = []
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    for node_output in entry.get("outputs", {}).values():
        for image in node_output.get("images", []):
            query = urllib.parse.urlencode({
                "filename": image.get("filename", ""),
                "subfolder": image.get("subfolder", ""),
                "type": image.get("type", "output"),
            })
            raw = request("GET", f"{base}/view?{query}", timeout=600)
            dest = out / Path(image["filename"]).name
            if dest.exists():
                dest = out / f"{dest.stem}_{uuid.uuid4().hex[:6]}{dest.suffix}"
            dest.write_bytes(raw)
            saved.append(str(dest.resolve()))
    return saved


def run_workflow(base: str, graph: dict, outdir: str, timeout: float = 900) -> list[str]:
    prompt_id = queue_prompt(base, graph)
    entry = wait_history(base, prompt_id, timeout=timeout)
    files = download_images(base, entry, outdir)
    if not files:
        raise ComfyError("workflow finished but produced no images")
    return files


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

def _gb(num) -> str:
    try:
        return f"{float(num) / (1024 ** 3):.1f} GB"
    except (TypeError, ValueError):
        return "?"


def build_report(base: str, stats: dict, inv: dict, source: str | None = None) -> dict:
    system = stats.get("system", {})
    devices = stats.get("devices", []) or []
    root, python = find_comfy_dir(inv)
    return {
        "url": base,
        "source": source,
        "version": system.get("comfyui_version"),
        "python": system.get("python_version"),
        "os": system.get("os"),
        "ram_total_gb": round(float(system.get("ram_total", 0)) / (1024 ** 3), 1) if system.get("ram_total") else None,
        "ram_free_gb": round(float(system.get("ram_free", 0)) / (1024 ** 3), 1) if system.get("ram_free") else None,
        "devices": [
            {"name": d.get("name"), "type": d.get("type"),
             "vram_total_gb": round(float(d.get("vram_total", 0)) / (1024 ** 3), 1) if d.get("vram_total") else None,
             "vram_free_gb": round(float(d.get("vram_free", 0)) / (1024 ** 3), 1) if d.get("vram_free") else None}
            for d in devices
        ],
        "comfy_dir": str(root) if root else None,
        "python_executable": str(python) if python else None,
        "models": {k: inv.get(k, []) for k in (
            "checkpoints", "diffusion_models", "text_encoders", "vae", "loras",
            "upscale_models", "background_removal")},
        "capabilities": {
            "background_removal": bool(inv["_available"].get("RemoveBackground")),
            "set_latent_noise_mask": bool(inv["_available"].get("SetLatentNoiseMask")),
            "lora_model_only": bool(inv["_available"].get("LoraLoaderModelOnly")),
            "samplers": len(inv.get("samplers", [])),
        },
    }


def print_report(report: dict) -> None:
    source = report.get("source")
    origin = f"  source={source}" if source and source != "localhost" else ""
    print(f"ComfyUI {report['url']}{origin}  version={report['version']}  python={report['python']}")
    for dev in report["devices"]:
        print(f"device: {dev['name']}  vram_total={dev['vram_total_gb']} GB  vram_free={dev['vram_free_gb']} GB")
    if report.get("ram_total_gb"):
        print(f"ram: free {report['ram_free_gb']} GB / total {report['ram_total_gb']} GB")
    print(f"comfy_dir: {report['comfy_dir'] or '(unknown — set COMFYUI_DIR for restart/model placement)'}")
    for key, items in report["models"].items():
        if items:
            shown = ", ".join(items[:8]) + (" ..." if len(items) > 8 else "")
            print(f"{key} ({len(items)}): {shown}")
    caps = report["capabilities"]
    print(f"capabilities: bg_removal={caps['background_removal']} lora_model_only={caps['lora_model_only']} "
          f"inpaint_mask={caps['set_latent_noise_mask']} samplers={caps['samplers']}")
    models = report["models"]
    sample = (models["checkpoints"] or models["diffusion_models"] or ["<model>"])[0]
    print("\nnext:")
    print(f"  python comfy.py txt2img --model {sample} --prompt \"1girl, full body\" "
          f"--width 896 --height 1344 --seeds 1 --out ./gen")


# --------------------------------------------------------------------------- #
# Free / restart
# --------------------------------------------------------------------------- #

def free_memory(base: str) -> dict:
    return post_json(f"{base}/free", {"unload_models": True, "free_memory": True}, timeout=60)


def _listening_pid(port: int) -> int | None:
    if os.name == "nt":
        text = _run_output(["netstat", "-ano", "-p", "tcp"])
        for line in text.splitlines():
            if f":{port}" in line and "LISTENING" in line.upper():
                parts = line.split()
                if parts and parts[-1].isdigit():
                    return int(parts[-1])
        return None
    text = _run_output(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"])
    for line in text.split():
        if line.isdigit():
            return int(line)
    return None


def _kill(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    else:
        os.kill(pid, 15)


def restart(base: str, inv: dict, port: int, yes: bool, dry_run: bool, timeout: float,
            python_override: str | None = None) -> None:
    root, python = find_comfy_dir(inv)
    if python_override:
        python = Path(python_override)
    if not root:
        raise ComfyError("cannot locate the ComfyUI installation; set COMFYUI_DIR to the "
                         "directory that contains ComfyUI/main.py")
    main = root / "ComfyUI" / "main.py"
    rel_main = "ComfyUI/main.py"
    if not main.is_file() and (root / "main.py").is_file():
        main = root / "main.py"
        rel_main = "main.py"
    if not python:
        raise ComfyError("cannot find the Python interpreter for this installation; pass --python")
    cmd = [str(python), "-s", rel_main, "--port", str(port), "--disable-auto-launch"]
    if os.name == "nt" and (root / "python_embeded").is_dir():
        cmd.insert(3, "--windows-standalone-build")
    print("command:", " ".join(shlex.quote(c) for c in cmd), f"(cwd {root})")
    if dry_run:
        return
    if not yes:
        raise ComfyError("restart is destructive; re-run with --yes (or use --dry-run to inspect)")
    pid = _listening_pid(port)
    if pid:
        print(f"stopping pid {pid} on port {port}")
        _kill(pid)
        time.sleep(2)
    log = open(root / "comfy_restart.log", "ab")
    flags = WINDOWS_DETACHED if os.name == "nt" else 0
    subprocess.Popen(cmd, cwd=str(root), stdout=log, stderr=subprocess.STDOUT,
                     creationflags=flags if os.name == "nt" else 0,
                     start_new_session=(os.name != "nt"))
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            system_stats(base, timeout=2)
            print(f"ComfyUI is back on {base}")
            return
        except ComfyError:
            time.sleep(2)
    raise ComfyError(f"ComfyUI did not come back within {timeout:.0f}s; see {root / 'comfy_restart.log'}")


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--url", help="override the saved/configured ComfyUI address for this command")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument("--timeout", type=float, default=900, help="job timeout in seconds")


def _model_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--model", help="checkpoint or diffusion model file name")
    parser.add_argument("--lora", help="LoRA file name")
    parser.add_argument("--lora-strength", type=float, default=1.0)
    parser.add_argument("--lora-clip-strength", type=float, default=None)
    parser.add_argument("--clip", help="text encoder file name (diffusion models only)")
    parser.add_argument("--clip-type", help="CLIPLoader type override")
    parser.add_argument("--vae", help="VAE file name (diffusion models only)")
    parser.add_argument("--weight-dtype", default="default",
                        choices=["default", "fp8_e4m3fn", "fp8_e4m3fn_fast", "fp8_e5m2"])


def _sampling_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--prompt", default=None,
                        help="positive prompt; omit when using --prompt-file")
    parser.add_argument("--prompt-file", help="read the positive prompt from a UTF-8 text file")
    parser.add_argument("--negative", default=DEFAULT_NEGATIVE)
    parser.add_argument("--negative-file", help="read the negative prompt from a UTF-8 text file")
    parser.add_argument("--steps", type=int, default=None)
    parser.add_argument("--cfg", type=float, default=None)
    parser.add_argument("--sampler", default=None)
    parser.add_argument("--scheduler", default=None)
    parser.add_argument("--seed", type=int, default=None, help="single seed")
    parser.add_argument("--seeds", default=None, help="comma-separated seeds, e.g. 1,2,3")
    parser.add_argument("--batch", type=int, default=1, help="images per prompt")
    parser.add_argument("--out", default="outputs", help="output directory")
    parser.add_argument("--prefix", default="img")


def _seeds(opts) -> list[int]:
    if opts.seeds:
        seeds = []
        for part in opts.seeds.split(","):
            part = part.strip()
            if part:
                seeds.append(int(part))
        if not seeds:
            raise ComfyError("--seeds was empty")
        return seeds
    if opts.seed is not None:
        return [opts.seed]
    return [int(time.time()) % 2_000_000_000]


def _apply_defaults(opts, base: str, inv: dict, model: dict) -> dict:
    family = guess_family(model["name"], model["kind"])
    defaults = family_defaults(family)
    opts.family = family
    for key in ("steps", "cfg", "sampler", "scheduler"):
        if getattr(opts, key) is None:
            setattr(opts, key, defaults[key])
    if getattr(opts, "width", None) is None:
        opts.width = defaults["width"]
    if getattr(opts, "height", None) is None:
        opts.height = defaults["height"]
    if not getattr(opts, "clip_type", None):
        opts.clip_type = defaults.get("clip_type")
    if getattr(opts, "prompt_file", None):
        try:
            opts.prompt = Path(opts.prompt_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ComfyError(f"cannot read --prompt-file: {exc}") from None
    elif getattr(opts, "prompt", None) is None:
        raise ComfyError("--prompt or --prompt-file is required")
    else:
        opts.prompt = opts.prompt.strip()
    if getattr(opts, "negative_file", None):
        try:
            opts.negative = Path(opts.negative_file).read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ComfyError(f"cannot read --negative-file: {exc}") from None
    opts.negative = (opts.negative or "").strip()
    if opts.sampler not in inv.get("samplers", []) and inv.get("samplers"):
        opts.sampler = validate_choice(opts.sampler, inv["samplers"], "sampler")
    if opts.scheduler not in inv.get("schedulers", []) and inv.get("schedulers"):
        opts.scheduler = validate_choice(opts.scheduler, inv["schedulers"], "scheduler")
    for attr in ("width", "height"):
        if getattr(opts, attr, None) is not None:
            value = int(getattr(opts, attr))
            value = max(64, min(4096, ((value + 7) // 8) * 8))
            setattr(opts, attr, value)
    return defaults


def cmd_doctor(opts) -> int:
    base, stats, source = discover(opts.url, with_source=True)
    inv = inventory(base)
    report = build_report(base, stats, inv, source=source)
    report["config_path"] = str(config_path())
    if opts.json:
        print(json.dumps(report, indent=2))
    else:
        print_report(report)
    return 0


def cmd_connect(opts) -> int:
    base = normalize_url(opts.url)
    stats = system_stats(base, timeout=max(opts.timeout, 5))
    inv = inventory(base)
    checks = len(inv.get("checkpoints", []))
    unets = len(inv.get("diffusion_models", []))
    data = load_config()
    data.update({
        "url": base,
        "version": stats.get("system", {}).get("comfyui_version"),
        "connected_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    })
    path = save_config(data)
    if opts.json:
        print(json.dumps({"url": base, "config": str(path),
                          "version": data["version"], "checkpoints": checks,
                          "diffusion_models": unets}, indent=2))
    else:
        print(f"connected {base}")
        print(f"version: {data['version']}")
        print(f"saved: {path}")
        if not checks and not unets:
            print("warning: the server has no checkpoints or diffusion models; "
                  "install a model before generating", file=sys.stderr)
    return 0


def cmd_disconnect(opts) -> int:
    path = clear_config()
    if opts.json:
        print(json.dumps({"removed": str(path)}))
    else:
        print(f"removed saved server config: {path}")
    return 0


def cmd_config(opts) -> int:
    data = load_config()
    path = config_path()
    if opts.json:
        print(json.dumps({"path": str(path), "exists": path.is_file(), **data}, indent=2))
    else:
        print(f"config: {path}")
        print(f"server: {data.get('url') or '(not set — discovery uses localhost ports)'}")
        if data.get("version"):
            print(f"version: {data['version']}")
    return 0


def cmd_models(opts) -> int:
    base, _ = discover(opts.url)
    inv = inventory(base)
    if opts.json:
        print(json.dumps({k: inv.get(k, []) for k in (
            "checkpoints", "diffusion_models", "text_encoders", "vae", "loras",
            "upscale_models", "background_removal")}, indent=2))
        return 0
    for key in ("checkpoints", "diffusion_models", "text_encoders", "vae", "loras",
                "upscale_models", "background_removal"):
        items = inv.get(key, [])
        print(f"{key} ({len(items)}):")
        for item in items:
            print(f"  {item}")
    return 0


def _prepare(opts):
    base, _ = discover(opts.url)
    inv = inventory(base)
    model = choose_model(inv, opts.model)
    _apply_defaults(opts, base, inv, model)
    return base, inv, model


def cmd_txt2img(opts) -> int:
    base, inv, model = _prepare(opts)
    files: list[str] = []
    for seed in _seeds(opts):
        graph = txt2img_graph(inv, model, opts, seed, opts.width, opts.height,
                              f"{opts.prefix}_{seed}")
        found = run_workflow(base, graph, opts.out, opts.timeout)
        files += found
        if not opts.json:
            for path in found:
                print(path)
    if opts.json:
        print(json.dumps({"files": files, "model": model["name"], "family": opts.family}))
    return 0


def cmd_img2img(opts) -> int:
    base, inv, model = _prepare(opts)
    image_name = upload_image(base, opts.image)
    files: list[str] = []
    for seed in _seeds(opts):
        graph = img2img_graph(inv, model, opts, seed, image_name,
                              f"{opts.prefix}_{seed}")
        found = run_workflow(base, graph, opts.out, opts.timeout)
        files += found
        if not opts.json:
            for path in found:
                print(path)
    if opts.json:
        print(json.dumps({"files": files}))
    return 0


def cmd_inpaint(opts) -> int:
    if not opts.mask:
        raise ComfyError("--mask is required")
    base, inv, model = _prepare(opts)
    if not inv["_available"].get("SetLatentNoiseMask"):
        raise ComfyError("this ComfyUI lacks SetLatentNoiseMask; update ComfyUI or use img2img")
    image_name = upload_image(base, opts.image)
    mask_name = upload_image(base, opts.mask)
    files: list[str] = []
    for seed in _seeds(opts):
        graph = inpaint_graph(inv, model, opts, seed, image_name, mask_name,
                              f"{opts.prefix}_{seed}")
        found = run_workflow(base, graph, opts.out, opts.timeout)
        files += found
        if not opts.json:
            for path in found:
                print(path)
    if opts.json:
        print(json.dumps({"files": files}))
    return 0


def cmd_upscale(opts) -> int:
    base, _ = discover(opts.url)
    inv = inventory(base)
    upscalers = inv.get("upscale_models", [])
    if not upscalers:
        raise ComfyError("no upscale models installed (models/upscale_models)")
    if not opts.model:
        opts.model = upscalers[0]
    elif opts.model not in upscalers:
        raise ComfyError(f"upscale model not found: {opts.model}\navailable: {', '.join(upscalers)}")
    image_name = upload_image(base, opts.image)
    graph = upscale_graph(opts, image_name, opts.prefix)
    files = run_workflow(base, graph, opts.out, opts.timeout)
    if opts.json:
        print(json.dumps({"files": files}))
    else:
        for path in files:
            print(path)
    return 0


def cmd_free(opts) -> int:
    base, _ = discover(opts.url)
    free_memory(base)
    stats = system_stats(base)
    devices = stats.get("devices", [])
    if opts.json:
        print(json.dumps({"devices": devices}))
    else:
        for dev in devices:
            print(f"{dev.get('name')}: vram_free={_gb(dev.get('vram_free'))}")
    return 0


def cmd_history(opts) -> int:
    base, _ = discover(opts.url)
    entry = get_json(f"{base}/history/{opts.id}")
    print(json.dumps(entry, indent=2)[:20000])
    return 0


def cmd_restart(opts) -> int:
    try:
        base, _ = discover(opts.url)
        inv = inventory(base)
    except ComfyError as exc:
        # A dead server is exactly when restart is useful; fall back to the
        # configured/known URL and let find_comfy_dir + COMFYUI_DIR locate it.
        saved = load_config().get("url")
        if not (opts.url or os.environ.get("COMFY_URL") or saved or os.environ.get("COMFYUI_DIR")):
            raise
        print(f"warning: {exc}; trying to relaunch anyway", file=sys.stderr)
        base = normalize_url(opts.url or os.environ.get("COMFY_URL") or saved
                             or "http://127.0.0.1:8188")
        inv = {"_available": {}}
    port = opts.port or urllib.parse.urlparse(base).port or 8188
    restart(base, inv, port, opts.yes, opts.dry_run, opts.wait, python_override=opts.python)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Portable ComfyUI client (discovery, generation, editing, upscale, maintenance).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Examples:\n  python comfy.py connect http://192.168.1.20:8188\n  python comfy.py doctor\n  python comfy.py txt2img --prompt \"1girl\" --seeds 1,2 --out gen\n")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--url", dest="url_global", default=None,
                        help="ComfyUI base URL (same as the per-command --url)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("connect", help="verify and save the ComfyUI address for later commands")
    p.add_argument("url", help="http://host:8188, https://host/comfy, or host:8188")
    p.add_argument("--timeout", type=float, default=10)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_connect)

    p = sub.add_parser("disconnect", help="forget the saved ComfyUI address")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_disconnect)

    p = sub.add_parser("config", help="show the saved ComfyUI address and config path")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_config)

    p = sub.add_parser("doctor", help="discover the server and print models/capabilities")
    _common(p)
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("models", help="list installed model files")
    _common(p)
    p.set_defaults(func=cmd_models)

    p = sub.add_parser("txt2img", help="text to image")
    _common(p)
    _model_args(p)
    _sampling_args(p)
    p.add_argument("--width", type=int, default=None)
    p.add_argument("--height", type=int, default=None)
    p.set_defaults(func=cmd_txt2img)

    p = sub.add_parser("img2img", help="image to image")
    _common(p)
    _model_args(p)
    _sampling_args(p)
    p.add_argument("--image", required=True)
    p.add_argument("--denoise", type=float, default=0.4)
    p.set_defaults(func=cmd_img2img)

    p = sub.add_parser("inpaint", help="masked inpainting via SetLatentNoiseMask")
    _common(p)
    _model_args(p)
    _sampling_args(p)
    p.add_argument("--image", required=True)
    p.add_argument("--mask", required=True, help="mask PNG; red channel = area to repaint")
    p.add_argument("--denoise", type=float, default=1.0)
    p.set_defaults(func=cmd_inpaint)

    p = sub.add_parser("upscale", help="upscale with an ESRGAN-style model")
    _common(p)
    p.add_argument("--image", required=True)
    p.add_argument("--model", default=None)
    p.add_argument("--out", default="outputs")
    p.add_argument("--prefix", default="up")
    p.set_defaults(func=cmd_upscale)

    p = sub.add_parser("free", help="unload cached models and free VRAM")
    _common(p)
    p.set_defaults(func=cmd_free)

    p = sub.add_parser("history", help="print raw history for a prompt id")
    _common(p)
    p.add_argument("id")
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("restart", help="stop the listener on the port and relaunch ComfyUI")
    _common(p)
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--python", help="override interpreter path")
    p.add_argument("--wait", type=float, default=120, help="seconds to wait for the server")
    p.add_argument("--yes", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_restart)
    return parser


def _force_utf8() -> None:
    """Use UTF-8 for captured output so CJK paths survive agent tool boundaries."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is None:
                continue
            encoding = (getattr(stream, "encoding", "") or "").lower().replace("-", "")
            if encoding not in ("utf8", "utf_8") and not stream.isatty():
                stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    parser = build_parser()
    opts = parser.parse_args(argv)
    global_url = getattr(opts, "url_global", None)
    if global_url and opts.command != "connect" and getattr(opts, "url", None) is None:
        opts.url = global_url
    try:
        return opts.func(opts)
    except ComfyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())

