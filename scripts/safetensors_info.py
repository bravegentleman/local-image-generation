#!/usr/bin/env python3
"""Inspect a .safetensors file without loading its weights.

Reads the header only (a JSON blob preceded by a little-endian uint64 length),
so it is fast even for multi-gigabyte files. Use it to answer:

  * which architecture a model/LoRA targets (`__metadata__.modelspec.architecture`)
  * whether a file is a full checkpoint, a diffusion model, or a LoRA
  * how many tensors/parameters it has
  * whether two files are actually identical (fingerprint of the first N bytes)

    python safetensors_info.py model.safetensors
    python safetensors_info.py model.safetensors --json
    python safetensors_info.py a.safetensors b.safetensors --fingerprint 16777216
"""

from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

MAX_HEADER = 200 * 1024 * 1024


def read_header(path: Path) -> tuple[dict, int]:
    with open(path, "rb") as fh:
        prefix = fh.read(8)
        if len(prefix) < 8:
            raise ValueError("file shorter than 8 bytes")
        length = struct.unpack("<Q", prefix)[0]
        if length <= 0 or length > MAX_HEADER:
            raise ValueError(f"implausible header length {length}")
        raw = fh.read(length)
    if len(raw) != length:
        raise ValueError("truncated header")
    return json.loads(raw.decode("utf-8")), 8 + length


def summarize(path: Path, fingerprint_bytes: int = 0) -> dict:
    header, data_start = read_header(path)
    metadata = header.get("__metadata__") or {}
    tensors = {k: v for k, v in header.items() if k != "__metadata__"}
    dtypes: dict[str, int] = {}
    params = 0
    for info in tensors.values():
        dtype = str(info.get("dtype", "?"))
        dtypes[dtype] = dtypes.get(dtype, 0) + 1
        shape = info.get("shape") or []
        count = 1
        for dim in shape:
            count *= int(dim)
        params += count
    result = {
        "path": str(path.resolve()),
        "bytes": path.stat().st_size,
        "header_bytes": data_start,
        "tensors": len(tensors),
        "parameters": params,
        "dtypes": dtypes,
        "metadata": {k: v for k, v in metadata.items() if not k.startswith("ss_") or k in (
            "ss_network_module", "ss_base_model_version", "ss_network_dim", "ss_network_alpha")},
        "architecture": metadata.get("modelspec.architecture"),
        "title": metadata.get("modelspec.title"),
        "modelspec": {k: v for k, v in metadata.items() if k.startswith("modelspec.")},
    }
    if fingerprint_bytes:
        digest = hashlib.sha256()
        with open(path, "rb") as fh:
            remaining = fingerprint_bytes
            while remaining > 0:
                block = fh.read(min(1024 * 1024, remaining))
                if not block:
                    break
                digest.update(block)
                remaining -= len(block)
        result["fingerprint_sha256"] = digest.hexdigest()
        result["fingerprint_bytes"] = fingerprint_bytes
    return result


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream and not stream.isatty() and (stream.encoding or "").lower().replace("-", "") != "utf8":
                stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass
    parser = argparse.ArgumentParser(description="Read .safetensors metadata and tensor stats.")
    parser.add_argument("files", nargs="+")
    parser.add_argument("--fingerprint", type=int, default=0,
                        metavar="BYTES", help="hash the first N bytes (e.g. 16777216)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    results = []
    failed = False
    for name in args.files:
        path = Path(name)
        try:
            results.append(summarize(path, args.fingerprint))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            failed = True
            print(f"error: {name}: {exc}", file=sys.stderr)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        for item in results:
            print(f"{item['path']}")
            print(f"  size: {item['bytes']} bytes ({item['bytes'] / (1024 ** 3):.2f} GiB)")
            print(f"  tensors: {item['tensors']}  parameters: {item['parameters']:,}")
            print(f"  dtypes: {item['dtypes']}")
            print(f"  architecture: {item['architecture']}")
            for key, value in item["metadata"].items():
                if key != "modelspec.architecture" and len(str(value)) < 200:
                    print(f"  {key}: {value}")
            if "fingerprint_sha256" in item:
                print(f"  fingerprint: {item['fingerprint_sha256']} "
                      f"(first {item['fingerprint_bytes']} bytes)")
            print()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
