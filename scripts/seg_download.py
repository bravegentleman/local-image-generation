#!/usr/bin/env python3
"""Segmented, resumable downloader for large model files (stdlib only).

Born from HF-style mirrors that throttle a single connection. Each part is a
separate HTTP Range request that retries from where it stopped; the final file
is assembled in order and verified.

    python seg_download.py URL OUT.safetensors
    python seg_download.py URL OUT.safetensors --parts 8 --sha256 <hex>
    python seg_download.py URL OUT.safetensors --size 6942000000

Exit status is non-zero on any unrecoverable failure. Safe to re-run: existing
parts resume.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

USER_AGENT = "local-image-generation/2.0 (+portable-comfy-client)"
CHUNK = 1024 * 256


class DownloadError(RuntimeError):
    pass


def _opener(insecure: bool):
    handlers = []
    if insecure:
        import ssl
        context = ssl._create_unverified_context()
        handlers.append(urllib.request.HTTPSHandler(context=context))
    return urllib.request.build_opener(*handlers)


def _request(url: str, start: int | None = None, end: int | None = None,
             timeout: float = 60, insecure: bool = False, method: str = "GET"):
    headers = {"User-Agent": USER_AGENT}
    if start is not None:
        headers["Range"] = f"bytes={start}-{'' if end is None else end}"
    req = urllib.request.Request(url, headers=headers, method=method)
    return _opener(insecure).open(req, timeout=timeout)


def probe(url: str, timeout: float = 30, insecure: bool = False) -> tuple[int | None, bool]:
    """Return (total_size, supports_ranges)."""
    total = None
    ranges = False
    try:
        with _request(url, timeout=timeout, insecure=insecure, method="HEAD") as resp:
            total = _size_from_headers(resp.headers)
            ranges = (resp.headers.get("Accept-Ranges", "").lower() == "bytes")
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 405, 501):
            raise DownloadError(f"probe failed: HTTP {exc.code} for {url}") from None
    if total is None:
        try:
            with _request(url, start=0, end=0, timeout=timeout, insecure=insecure) as resp:
                total = _size_from_headers(resp.headers)
                ranges = resp.status == 206 or ranges
        except urllib.error.HTTPError as exc:
            raise DownloadError(f"probe failed: HTTP {exc.code} for {url}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise DownloadError(f"probe failed for {url}: {exc}") from None
    return total, ranges


def _size_from_headers(headers) -> int | None:
    for key in ("x-linked-size", "content-range", "content-length"):
        value = headers.get(key)
        if not value:
            continue
        if key == "content-range":
            if "/" in value:
                tail = value.rsplit("/", 1)[1].strip()
                if tail.isdigit():
                    return int(tail)
            continue
        if value.isdigit():
            return int(value)
    return None


def _download_single(url: str, out: Path, total: int | None,
                     retries: int, timeout: float, insecure: bool) -> None:
    part = Path(str(out) + ".part")
    for attempt in range(1, retries + 1):
        have = part.stat().st_size if part.exists() else 0
        if total is not None and have == total:
            os.replace(part, out)
            return
        try:
            with _request(url, start=have if have else None, timeout=timeout,
                          insecure=insecure) as resp:
                mode = "ab" if have and resp.status == 206 else "wb"
                if mode == "wb":
                    have = 0
                with open(part, mode) as fh:
                    while True:
                        chunk = resp.read(CHUNK)
                        if not chunk:
                            break
                        fh.write(chunk)
                        have += len(chunk)
            if total is None or have >= total:
                os.replace(part, out)
                return
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            print(f"  retry {attempt}/{retries}: {exc}", file=sys.stderr)
        time.sleep(min(2 * attempt, 10))
    raise DownloadError(f"single-connection download failed after {retries} attempts")


class Part:
    def __init__(self, index: int, start: int, end: int, url: str, directory: Path,
                 timeout: float, insecure: bool):
        self.index = index
        self.start = start
        self.end = end
        self.want = end - start + 1
        self.url = url
        self.path = directory / f"p{index:03d}"
        self.timeout = timeout
        self.insecure = insecure

    def run(self, retries: int) -> int:
        attempts = 0
        while True:
            have = self.path.stat().st_size if self.path.exists() else 0
            if have >= self.want:
                return have
            attempts += 1
            if attempts > retries:
                raise DownloadError(f"part {self.index} stuck at {have}/{self.want}")
            try:
                with _request(self.url, self.start + have, self.end,
                              timeout=self.timeout, insecure=self.insecure) as resp:
                    if resp.status != 206:
                        raise DownloadError(
                            "server ignored the Range request; use --parts 0 for a single stream")
                    mode = "ab" if have else "wb"
                    with open(self.path, mode) as fh:
                        while True:
                            chunk = resp.read(CHUNK)
                            if not chunk:
                                break
                            fh.write(chunk)
            except urllib.error.HTTPError as exc:
                if exc.code == 416:
                    return self.want
                print(f"  part {self.index} HTTP {exc.code}; retrying", file=sys.stderr)
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                print(f"  part {self.index} retry {attempts}/{retries}: {exc}", file=sys.stderr)
            time.sleep(min(1 + attempts * 0.5, 8))


def download(url: str, out_path: str, parts: int = 8, sha256: str | None = None,
             size: int | None = None, retries: int = 40, timeout: float = 60,
             insecure: bool = False, quiet: bool = False) -> dict:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    total, ranges = probe(url, timeout=min(timeout, 30), insecure=insecure)
    if size and total and size != total:
        raise DownloadError(f"server reports {total} bytes but --size is {size}")
    total = total or size
    if not total:
        raise DownloadError("cannot determine file size; pass --size")
    if out.exists() and out.stat().st_size == total:
        if not quiet:
            print(f"already complete: {out} ({total} bytes)")
        return {"path": str(out.resolve()), "bytes": total, "reused": True}
    if not quiet:
        print(f"{total} bytes ({total / (1024 ** 3):.2f} GiB), ranges={ranges}, parts={parts}")

    if parts <= 1 or not ranges:
        _download_single(url, out, total, retries, timeout, insecure)
    else:
        directory = out.parent / (out.name + ".parts")
        directory.mkdir(exist_ok=True)
        chunk = (total + parts - 1) // parts
        jobs = []
        for index in range(parts):
            start = index * chunk
            end = min(start + chunk - 1, total - 1)
            jobs.append(Part(index, start, end, url, directory, timeout, insecure))
        with concurrent.futures.ThreadPoolExecutor(max_workers=parts) as pool:
            futures = [pool.submit(job.run, retries) for job in jobs]
            for future in concurrent.futures.as_completed(futures):
                future.result()
        merging = Path(str(out) + ".merging")
        with open(merging, "wb") as dst:
            for job in jobs:
                with open(job.path, "rb") as src:
                    while True:
                        block = src.read(CHUNK * 8)
                        if not block:
                            break
                        dst.write(block)
        os.replace(merging, out)
        for job in jobs:
            try:
                job.path.unlink()
            except OSError:
                pass
        try:
            directory.rmdir()
        except OSError:
            pass

    actual = out.stat().st_size
    if actual != total:
        raise DownloadError(f"size mismatch: got {actual}, expected {total}")
    if sha256:
        digest = hashlib.sha256()
        with open(out, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024 * 8), b""):
                digest.update(block)
        if digest.hexdigest().lower() != sha256.lower():
            raise DownloadError(f"sha256 mismatch: got {digest.hexdigest()}")
    if not quiet:
        print(f"OK {out} ({actual} bytes)")
    return {"path": str(out.resolve()), "bytes": actual, "sha256": sha256 or None}


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream and not stream.isatty() and (stream.encoding or "").lower().replace("-", "") != "utf8":
                stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError, OSError):
            pass
    parser = argparse.ArgumentParser(description="Segmented resumable downloader for model files.")
    parser.add_argument("url")
    parser.add_argument("out")
    parser.add_argument("--parts", type=int, default=8, help="parallel connections (0/1 = single stream)")
    parser.add_argument("--sha256")
    parser.add_argument("--size", type=int, help="expected byte size when the server hides it")
    parser.add_argument("--retries", type=int, default=40)
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--insecure", action="store_true", help="skip TLS verification")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = download(args.url, args.out, args.parts, args.sha256, args.size,
                          args.retries, args.timeout, args.insecure, args.quiet)
        if args.json:
            print(json.dumps(result))
        return 0
    except DownloadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
