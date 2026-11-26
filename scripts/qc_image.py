#!/usr/bin/env python3
"""Score generated images with any OpenAI-compatible vision endpoint.

The agent does not need to be able to see images itself: send each file to a
multimodal model with a structured rubric, get a 0-10 score back, sort, and look
at the best ones. This is a relative-ranking tool, not an oracle.

    python qc_image.py "gen/*.png"
    python qc_image.py gen/a.png gen/b.png --base https://api.deepseek.com/v1 --model deepseek-flash
    python qc_image.py gen/ --json --rubric "Count fingers only; no style comments"

Key resolution: --key-env (default VISION_API_KEY, then OPENAI_API_KEY,
DEEPSEEK_API_KEY) -> --key-file lines like NAME=value. No network code beyond
urllib; Pillow is optional (used to downscale before upload).
"""

from __future__ import annotations

import argparse
import base64
import glob
import io
import json
import os
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

DEFAULT_BASE = os.environ.get("VISION_BASE_URL", "https://api.openai.com/v1")
DEFAULT_MODEL = os.environ.get("VISION_MODEL", "gpt-4o-mini")
DEFAULT_RUBRIC = (
    "You are a strict art director reviewing a generated illustration. Answer briefly, line by line:\n"
    "A. Number of distinct views/panels (one complete view is expected; multi-view or split screen fails).\n"
    "B. Face: are features intact and symmetric? Any melted eyes/mouth?\n"
    "C. Hands: count fingers per visible hand; fused/extra/missing fingers; is a held prop actually gripped?\n"
    "D. Limbs and proportions: breaks, extra limbs, impossible joints.\n"
    "E. Clothing/prop structure: missing pieces, impossible construction.\n"
    "F. Background: clean, no repeated warping or stray objects.\n"
    "Last line exactly: SCORE: <0-10>  (10 flawless, 7 usable, 5 visible flaws, <=3 broken)"
)


def expand(paths: list[str]) -> list[str]:
    out: list[str] = []
    for arg in paths:
        if os.path.isdir(arg):
            for ext in ("*.png", "*.jpg", "*.jpeg", "*.webp"):
                out.extend(sorted(glob.glob(os.path.join(arg, ext))))
            continue
        matches = glob.glob(arg)
        if matches:
            out.extend(m for m in matches if os.path.isfile(m))
        elif os.path.isfile(arg):
            out.append(arg)
        else:
            print(f"warning: no files for {arg!r}", file=sys.stderr)
    seen, ordered = set(), []
    for path in out:
        key = os.path.abspath(path)
        if key not in seen:
            seen.add(key)
            ordered.append(path)
    return ordered


def load_key(args) -> str:
    names = [args.key_env, "OPENAI_API_KEY", "DEEPSEEK_API_KEY", "VISION_API_KEY"]
    for name in dict.fromkeys(n for n in names if n):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    if args.key_file:
        for line in Path(args.key_file).read_text(encoding="utf-8", errors="ignore").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                if name.strip() in names and value.strip():
                    return value.strip().strip('"').strip("'")
    raise SystemExit(
        "no API key: export VISION_API_KEY (or OPENAI_API_KEY / DEEPSEEK_API_KEY), "
        "or pass --key-file with NAME=value lines"
    )


def encode(path: str, width: int) -> tuple[str, str]:
    try:
        from PIL import Image
    except ImportError:
        raw = Path(path).read_bytes()
        if len(raw) > 6 * 1024 * 1024:
            raise SystemExit("Pillow is required to downscale large images: pip install pillow")
        mime = "image/png" if path.lower().endswith(".png") else "image/jpeg"
        return base64.b64encode(raw).decode(), mime
    image = Image.open(path).convert("RGB")
    if image.width > width:
        height = round(image.height * width / image.width)
        image = image.resize((width, height), Image.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=86)
    return base64.b64encode(buffer.getvalue()).decode(), "image/jpeg"


def ask(path: str, args, key: str) -> dict:
    try:
        b64, mime = encode(path, args.width)
        body = {
            "model": args.model,
            "max_tokens": args.max_tokens,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": args.rubric},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            }],
        }
        req = urllib.request.Request(
            args.base.rstrip("/") + "/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        )
        with urllib.request.urlopen(req, timeout=args.timeout) as resp:
            payload = json.loads(resp.read())
        message = payload["choices"][0]["message"]
        text = (message.get("content") or "").strip()
        if not text:
            text = "[empty content; reasoning tail] " + (message.get("reasoning_content") or "")[-500:]
        scores = re.findall(r"SCORE\s*[:：]\s*([0-9]+(?:\.[0-9]+)?)", text, re.IGNORECASE)
        score = float(scores[-1]) if scores else -1.0
        if score > 10:  # some models answer on a 100-point scale
            score = score / 10.0
        return {"image": path, "score": score, "text": text, "error": None}
    except (urllib.error.URLError, urllib.error.HTTPError, KeyError, ValueError, OSError) as exc:
        return {"image": path, "score": -1.0, "text": "", "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream and not stream.isatty() and (stream.encoding or "").lower().replace("-", "") != "utf8":
                stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass
    parser = argparse.ArgumentParser(description="Batch image QC with a vision endpoint.")
    parser.add_argument("images", nargs="+", help="files, directories, or glob patterns")
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--key-env", default="VISION_API_KEY")
    parser.add_argument("--key-file", help="read NAME=value lines from this file")
    parser.add_argument("--rubric", default=DEFAULT_RUBRIC)
    parser.add_argument("--width", type=int, default=768)
    parser.add_argument("--max-tokens", type=int, default=2200)
    parser.add_argument("--timeout", type=float, default=300)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--show", type=int, default=700, help="characters to print per result")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    files = expand(args.images)
    if not files:
        print("error: no matching images", file=sys.stderr)
        return 2
    key = load_key(args)
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        results = list(pool.map(lambda path: ask(path, args, key), files))
    results.sort(key=lambda item: item["score"], reverse=True)

    if args.json:
        print(json.dumps({"results": results, "best": results[0]["image"] if results else None}, indent=1))
        return 0
    for item in results:
        print("=" * 20, Path(item["image"]).name, "SCORE", item["score"])
        if item["error"]:
            print("ERROR:", item["error"])
        else:
            print(item["text"][:args.show].strip())
        print()
    if results and results[0]["score"] >= 0:
        print(f"BEST: {results[0]['image']}  SCORE {results[0]['score']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
