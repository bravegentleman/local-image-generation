#!/usr/bin/env python3
"""Local image checks that do not need a vision model (Pillow required).

These complement a vision QC pass: palettes prove colors, diffs prove that an
edit did or did not touch a region, contact sheets make comparisons affordable.

    python image_tools.py info gen/*.png
    python image_tools.py colors gen/a.png --colors 6
    python image_tools.py diff before.png after.png
    python image_tools.py crop in.png out.png --rel 0.25,0.1,0.75,0.55
    python image_tools.py resize in.png out.jpg --width 768
    python image_tools.py sheet sheet.png gen/a.png gen/b.png gen/c.png gen/d.png --cols 2
    python image_tools.py mask in.png mask.png --rel 0.3,0.6,0.7,0.86 --feather 8
    python image_tools.py overlay in.png mask.png preview.png

Masks are grayscale: white = repaint. ComfyUI's LoadImageMask reads the red
channel, so a white-on-black PNG works directly.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _pil():
    try:
        from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont
    except ImportError:
        raise SystemExit("Pillow is required for image_tools: python -m pip install pillow")
    return Image, ImageChops, ImageDraw, ImageFilter, ImageFont


def _fmt_float(value: float) -> str:
    return f"{value:.1f}"


def cmd_info(args) -> int:
    Image, _, _, _, _ = _pil()
    rows = []
    for name in args.files:
        img = Image.open(name)
        rgb = img.convert("RGB")
        small = rgb.resize((64, 64))
        try:
            pixels = list(small.get_flattened_data())
        except AttributeError:
            pixels = list(small.getdata())
        mean = tuple(round(sum(p[i] for p in pixels) / len(pixels)) for i in range(3))
        rows.append({"file": name, "size": list(img.size), "mode": img.mode,
                     "mean_rgb": mean, "brightness": round(sum(mean) / 3, 1)})
    if args.json:
        print(json.dumps(rows, indent=2))
    else:
        for row in rows:
            print(f"{row['file']}: {row['size'][0]}x{row['size'][1]} {row['mode']} "
                  f"mean_rgb={row['mean_rgb']} brightness={row['brightness']}")
    return 0


def cmd_colors(args) -> int:
    Image, _, _, _, _ = _pil()
    img = Image.open(args.image).convert("RGB")
    if args.region:
        box = _box(args.region, img.size)
        img = img.crop(box)
    quantized = img.quantize(colors=max(2, args.colors), method=Image.MEDIANCUT)
    palette = quantized.getpalette() or []
    counts = sorted(quantized.getcolors(maxcolors=1 << 24) or [], reverse=True)
    total = sum(count for count, _ in counts) or 1
    result = []
    for count, index in counts[:args.colors]:
        rgb = tuple(palette[index * 3:index * 3 + 3])
        result.append({"hex": "#%02x%02x%02x" % rgb, "rgb": list(rgb),
                       "percent": round(100 * count / total, 1)})
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for item in result:
            print(f"{item['hex']}  rgb={tuple(item['rgb'])}  {item['percent']}%")
    return 0


def cmd_diff(args) -> int:
    Image, ImageChops, _, _, _ = _pil()
    before = Image.open(args.before).convert("RGB")
    after = Image.open(args.after).convert("RGB")
    if before.size != after.size:
        after = after.resize(before.size)
    diff = ImageChops.difference(before, after).convert("L")
    hist = diff.histogram()
    pixels = before.size[0] * before.size[1]
    mean = sum(i * n for i, n in enumerate(hist)) / pixels
    changed = sum(hist[args.threshold:]) / pixels
    bbox = diff.point(lambda v: 255 if v > args.threshold else 0).getbbox()
    result = {"mean_abs_diff": round(mean, 2), "changed_percent": round(100 * changed, 1),
              "bbox": list(bbox) if bbox else None}
    if args.json:
        print(json.dumps(result))
    else:
        print(f"mean_abs_diff={result['mean_abs_diff']}  changed={result['changed_percent']}%  "
              f"bbox={result['bbox']}")
    return 0


def cmd_crop(args) -> int:
    Image, _, _, _, _ = _pil()
    img = Image.open(args.image)
    if args.rel:
        box = _box(args.rel, img.size, relative=True)
    elif args.box:
        box = _box(args.box, img.size, relative=False)
    else:
        raise SystemExit("pass --box or --rel")
    img.crop(box).save(args.out)
    print(args.out)
    return 0


def cmd_resize(args) -> int:
    Image, _, _, _, _ = _pil()
    img = Image.open(args.image)
    if args.size:
        width, height = (int(x) for x in args.size.lower().split("x"))
    elif args.width:
        width = args.width
        height = round(img.height * width / img.width)
    elif args.height:
        height = args.height
        width = round(img.width * height / img.height)
    else:
        raise SystemExit("pass --width, --height, or --size WxH")
    resized = img.resize((width, height), Image.LANCZOS)
    resized.save(args.out)
    print(args.out)
    return 0


def cmd_sheet(args) -> int:
    Image, _, ImageDraw, _, ImageFont = _pil()
    files = args.files
    cols = max(1, args.cols)
    rows = (len(files) + cols - 1) // cols
    width = args.width
    cell_height = width
    pad = 8
    label_height = 22 if args.labels else 0
    canvas = Image.new("RGB", (cols * width + (cols + 1) * pad,
                               rows * (cell_height + label_height) + (rows + 1) * pad), "white")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.load_default()
    for index, name in enumerate(files):
        img = Image.open(name).convert("RGB")
        img.thumbnail((width, cell_height), Image.LANCZOS)
        col, row = index % cols, index // cols
        x = pad + col * (width + pad) + (width - img.width) // 2
        y = pad + row * (cell_height + label_height + pad) + (cell_height - img.height) // 2
        canvas.paste(img, (x, y))
        if args.labels:
            label = Path(name).stem[:38]
            draw.text((pad + col * (width + pad), y + cell_height + 4), label, fill="black", font=font)
    canvas.save(args.out)
    print(args.out)
    return 0


def cmd_mask(args) -> int:
    Image, _, ImageDraw, ImageFilter, _ = _pil()
    src = Image.open(args.image)
    size = src.size
    if args.rel:
        box = _box(args.rel, size, relative=True)
    elif args.box:
        box = _box(args.box, size, relative=False)
    else:
        raise SystemExit("pass --box or --rel")
    mask = Image.new("L", size, 0)
    ImageDraw.Draw(mask).rectangle(box, fill=255)
    if args.feather:
        mask = mask.filter(ImageFilter.GaussianBlur(args.feather))
    mask.save(args.out)
    print(args.out)
    return 0


def cmd_overlay(args) -> int:
    Image, _, _, _, _ = _pil()
    src = Image.open(args.image).convert("RGB")
    mask = Image.open(args.mask).convert("L")
    if mask.size != src.size:
        mask = mask.resize(src.size)
    red = Image.new("RGB", src.size, (255, 0, 0))
    blended = Image.composite(red, src, mask.point(lambda v: int(v * 0.5)))
    blended.save(args.out)
    print(args.out)
    return 0


def _box(value: str, size: tuple[int, int], relative: bool = False) -> tuple[int, int, int, int]:
    parts = [float(x) for x in value.replace(" ", "").split(",")]
    if len(parts) != 4:
        raise SystemExit("box must be x0,y0,x1,y1")
    if relative or all(0 <= v <= 1 for v in parts):
        x0, y0, x1, y1 = (int(parts[0] * size[0]), int(parts[1] * size[1]),
                          int(parts[2] * size[0]), int(parts[3] * size[1]))
    else:
        x0, y0, x1, y1 = (int(v) for v in parts)
    x0, x1 = sorted((max(0, x0), min(size[0], x1)))
    y0, y1 = sorted((max(0, y0), min(size[1], y1)))
    if x1 <= x0 or y1 <= y0:
        raise SystemExit("empty box")
    return x0, y0, x1, y1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Local image inspection and preprocessing.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("info", help="size, mode, mean color")
    p.add_argument("files", nargs="+")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("colors", help="dominant palette")
    p.add_argument("image")
    p.add_argument("--colors", type=int, default=6)
    p.add_argument("--region", help="x0,y0,x1,y1 in pixels or 0-1 fractions")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_colors)

    p = sub.add_parser("diff", help="compare two images")
    p.add_argument("before")
    p.add_argument("after")
    p.add_argument("--threshold", type=int, default=12)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_diff)

    p = sub.add_parser("crop", help="crop to a box")
    p.add_argument("image")
    p.add_argument("out")
    p.add_argument("--box", help="pixels: x0,y0,x1,y1")
    p.add_argument("--rel", help="fractions: x0,y0,x1,y1")
    p.set_defaults(func=cmd_crop)

    p = sub.add_parser("resize", help="resize with Lanczos")
    p.add_argument("image")
    p.add_argument("out")
    p.add_argument("--width", type=int)
    p.add_argument("--height", type=int)
    p.add_argument("--size", help="WxH")
    p.set_defaults(func=cmd_resize)

    p = sub.add_parser("sheet", help="contact sheet for comparison")
    p.add_argument("out")
    p.add_argument("files", nargs="+")
    p.add_argument("--cols", type=int, default=2)
    p.add_argument("--width", type=int, default=512)
    p.add_argument("--labels", action="store_true")
    p.set_defaults(func=cmd_sheet)

    p = sub.add_parser("mask", help="create an inpaint mask")
    p.add_argument("image")
    p.add_argument("out")
    p.add_argument("--box")
    p.add_argument("--rel")
    p.add_argument("--feather", type=int, default=0)
    p.set_defaults(func=cmd_mask)

    p = sub.add_parser("overlay", help="red overlay preview of a mask")
    p.add_argument("image")
    p.add_argument("mask")
    p.add_argument("out")
    p.set_defaults(func=cmd_overlay)
    return parser


def main(argv: list[str] | None = None) -> int:
    opts = build_parser().parse_args(argv)
    return opts.func(opts)


if __name__ == "__main__":
    sys.exit(main())
