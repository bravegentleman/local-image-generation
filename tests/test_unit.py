"""Offline unit tests: no ComfyUI, network, or GPU required.

Run from the repository root:

    python -m unittest discover -s tests -p "test_*.py" -v
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import comfy  # noqa: E402
import image_tools  # noqa: E402
import qc_image  # noqa: E402
import safetensors_info  # noqa: E402
import seg_download  # noqa: E402


def fake_inventory(**overrides):
    inv = {
        "checkpoints": ["Illustrious-XL-v1.1.safetensors", "sd3.safetensors"],
        "diffusion_models": [],
        "text_encoders": [],
        "vae": [],
        "loras": [],
        "upscale_models": [],
        "background_removal": [],
        "samplers": ["euler", "euler_ancestral", "er_sde"],
        "schedulers": ["normal", "simple", "karras"],
        "_available": {"LoraLoader": True, "LoraLoaderModelOnly": True,
                       "SetLatentNoiseMask": True, "RemoveBackground": True},
    }
    inv.update(overrides)
    return inv


def sampling_opts(**overrides):
    opts = argparse.Namespace(
        prompt="1girl, white background", negative="low quality", batch=1,
        steps=20, cfg=4.5, sampler="euler_ancestral", scheduler="normal",
        lora=None, lora_strength=1.0, lora_clip_strength=None,
        clip=None, clip_type=None, vae=None, weight_dtype="default",
        family="sdxl", prompt_file=None, negative_file=None,
    )
    for key, value in overrides.items():
        setattr(opts, key, value)
    return opts


class UrlTests(unittest.TestCase):
    def test_adds_scheme_and_strips_slash(self):
        self.assertEqual(comfy.normalize_url("host:8188/"), "http://host:8188")
        self.assertEqual(comfy.normalize_url("http://host:8188/"), "http://host:8188")

    def test_keeps_https_and_prefix(self):
        self.assertEqual(comfy.normalize_url("https://example.com/comfy/"),
                         "https://example.com/comfy")

    def test_rejects_empty(self):
        with self.assertRaises(comfy.ComfyError):
            comfy.normalize_url("   ")


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "config.json"
        patcher = mock.patch.dict(os.environ, {"COMFY_CONFIG": str(self.path)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("COMFY_URL", None)

    def test_roundtrip_and_clear(self):
        self.assertFalse(self.path.exists())
        comfy.save_config({"url": "http://192.168.1.20:8188", "version": "0.34.0"})
        self.assertTrue(self.path.exists())
        self.assertEqual(comfy.load_config()["url"], "http://192.168.1.20:8188")
        comfy.clear_config()
        self.assertEqual(comfy.load_config(), {})

    def test_precedence_flag_env_config(self):
        comfy.save_config({"url": "http://config:8188"})
        self.assertEqual(comfy.resolve_base(None)[0], "http://config:8188")

        os.environ["COMFY_URL"] = "http://env:8188"
        self.assertEqual(comfy.resolve_base(None)[:2], ("http://env:8188", "env"))
        self.assertEqual(comfy.resolve_base("http://flag:8188")[:2],
                         ("http://flag:8188", "flag"))

    def test_missing_config_means_discovery(self):
        self.assertEqual(comfy.resolve_base(None), (None, "discovery"))


class ModelTests(unittest.TestCase):
    def test_family_detection(self):
        self.assertEqual(comfy.guess_family("anima-turbo-v1.1.safetensors", "unet"), "anima")
        self.assertEqual(comfy.guess_family("Illustrious-XL-v1.1.safetensors", "checkpoint"), "sdxl")
        self.assertEqual(comfy.guess_family("sd3.5_medium.safetensors", "checkpoint"), "sd3")
        self.assertEqual(comfy.guess_family("anything-v1-5.safetensors", "checkpoint"), "sd15")

    def test_default_model_prefers_anime_sdxl(self):
        inv = fake_inventory()
        self.assertEqual(comfy.choose_model(inv, None)["name"],
                         "Illustrious-XL-v1.1.safetensors")

    def test_unknown_model_lists_available(self):
        with self.assertRaises(comfy.ComfyError) as ctx:
            comfy.choose_model(fake_inventory(), "nope.safetensors")
        self.assertIn("Illustrious-XL", str(ctx.exception))

    def test_anima_encoder_uses_qwen_image(self):
        inv = fake_inventory(text_encoders=["clip_l.safetensors", "qwen_3_06b_base.safetensors"])
        name, clip_type = comfy._pick_encoder(inv, "anima", None)
        self.assertEqual(name, "qwen_3_06b_base.safetensors")
        self.assertEqual(clip_type, "qwen_image")


class GraphTests(unittest.TestCase):
    def test_checkpoint_txt2img_graph(self):
        opts = sampling_opts()
        graph = comfy.txt2img_graph(
            fake_inventory(), {"kind": "checkpoint", "name": "Illustrious-XL-v1.1.safetensors"},
            opts, seed=42, width=896, height=1344, prefix="img_42")
        self.assertEqual(len(graph), 7)
        self.assertEqual(graph["1"]["class_type"], "CheckpointLoaderSimple")
        self.assertEqual(graph["1"]["inputs"]["ckpt_name"], "Illustrious-XL-v1.1.safetensors")
        self.assertEqual(graph["4"]["inputs"], {"width": 896, "height": 1344, "batch_size": 1})
        self.assertEqual(graph["5"]["inputs"]["seed"], 42)
        self.assertEqual(graph["5"]["inputs"]["steps"], 20)
        self.assertEqual(graph["7"]["class_type"], "SaveImage")

    def test_separated_txt2img_with_model_only_lora(self):
        inv = fake_inventory(
            checkpoints=[],
            diffusion_models=["anima-turbo-v1.1.safetensors"],
            text_encoders=["qwen_3_06b_base.safetensors"],
            vae=["qwen_image_vae.safetensors"],
            loras=["style.safetensors"],
        )
        opts = sampling_opts(family="anima", lora="style.safetensors", steps=10, cfg=1.0,
                             sampler="er_sde", scheduler="simple")
        graph = comfy.txt2img_graph(
            inv, {"kind": "unet", "name": "anima-turbo-v1.1.safetensors"},
            opts, seed=7, width=1024, height=1024, prefix="anima_7")
        classes = [node["class_type"] for node in graph.values()]
        self.assertIn("UNETLoader", classes)
        self.assertIn("CLIPLoader", classes)
        self.assertIn("VAELoader", classes)
        self.assertIn("LoraLoaderModelOnly", classes)
        clip_node = next(node for node in graph.values() if node["class_type"] == "CLIPLoader")
        self.assertEqual(clip_node["inputs"]["type"], "qwen_image")

    def test_inpaint_graph_uses_latent_mask(self):
        opts = sampling_opts(denoise=1.0)
        graph = comfy.inpaint_graph(
            fake_inventory(), {"kind": "checkpoint", "name": "Illustrious-XL-v1.1.safetensors"},
            opts, seed=1, image_name="a.png", mask_name="m.png", prefix="inp")
        classes = [node["class_type"] for node in graph.values()]
        self.assertIn("LoadImageMask", classes)
        self.assertIn("SetLatentNoiseMask", classes)
        mask_node = next(node for node in graph.values()
                         if node["class_type"] == "SetLatentNoiseMask")
        self.assertEqual(graph[mask_node["inputs"]["mask"][0]]["class_type"], "LoadImageMask")


class HelperTests(unittest.TestCase):
    def test_header_size_and_range(self):
        self.assertEqual(seg_download._size_from_headers({"x-linked-size": "123"}), 123)
        self.assertEqual(seg_download._size_from_headers(
            {"content-range": "bytes 0-0/456"}), 456)

    def test_safetensors_header(self):
        header = {
            "__metadata__": {"modelspec.architecture": "test/arch"},
            "w": {"dtype": "F16", "shape": [2, 3], "data_offsets": [0, 12]},
        }
        raw = json.dumps(header).encode()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.safetensors"
            path.write_bytes(struct.pack("<Q", len(raw)) + raw + b"\0" * 12)
            info = safetensors_info.summarize(path)
        self.assertEqual(info["architecture"], "test/arch")
        self.assertEqual(info["tensors"], 1)
        self.assertEqual(info["parameters"], 6)

    def test_expand_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("a.png", "b.jpg", "c.txt"):
                (Path(tmp) / name).write_bytes(b"x")
            found = qc_image.expand([tmp])
        self.assertEqual(sorted(Path(p).name for p in found), ["a.png", "b.jpg"])

    def test_box_relative_and_absolute(self):
        self.assertEqual(image_tools._box("0.1,0.2,0.9,0.8", (100, 200), relative=True),
                         (10, 40, 90, 160))
        self.assertEqual(image_tools._box("10,20,30,40", (100, 200), relative=False),
                         (10, 20, 30, 40))


if __name__ == "__main__":
    unittest.main()
