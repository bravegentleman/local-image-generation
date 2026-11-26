#!/usr/bin/env python3
"""End-to-end smoke test against a live ComfyUI server.

    python tests/smoke.py
    python tests/smoke.py --url http://127.0.0.1:8188 --model Illustrious-XL-v1.1.safetensors

Runs doctor, generates one 512x512 image at low step count, checks that the
file exists and is a real image, then removes it (unless --keep). Exits 0 on
success, 2 when no server answers, 1 when the generation is broken.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"


def run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / "comfy.py")] + args,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url")
    parser.add_argument("--model")
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    common = ["--json"] + (["--url", args.url] if args.url else [])
    doctor = run(["doctor"] + common)
    if doctor.returncode != 0:
        print(doctor.stderr.strip() or "doctor failed", file=sys.stderr)
        return 2
    report = json.loads(doctor.stdout)
    models = report["models"]["checkpoints"] + report["models"]["diffusion_models"]
    if not models:
        print("error: no models installed; install a checkpoint first", file=sys.stderr)
        return 2
    model = args.model or models[0]

    out = Path(tempfile.mkdtemp(prefix="comfy-smoke-"))
    cmd = ["txt2img", "--model", model, "--prompt", "1girl, upper body, white background",
           "--width", "512", "--height", "512", "--steps", "8", "--cfg", "5",
           "--seed", "12345", "--prefix", "smoke", "--out", str(out), "--json"] + common
    result = run(cmd)
    if result.returncode != 0:
        print(result.stderr.strip(), file=sys.stderr)
        return 1
    payload = json.loads(result.stdout)
    files = payload.get("files") or []
    if not files:
        print("error: no files returned", file=sys.stderr)
        return 1
    path = Path(files[0])
    size = path.stat().st_size if path.exists() else 0
    if size < 5000:
        print(f"error: suspicious output size {size} for {path}", file=sys.stderr)
        return 1
    print(f"OK {report['url']} version={report['version']} model={model}")
    print(f"OK {path} ({size} bytes)")
    if not args.keep:
        for item in out.iterdir():
            try:
                item.unlink()
            except OSError:
                pass
        try:
            out.rmdir()
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
