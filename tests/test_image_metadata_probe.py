#!/usr/bin/env python3
"""Tests for the portable image metadata inspector."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "helpers"))

import image_metadata_probe as probe  # noqa: E402


def png_chunk(kind: bytes, payload: bytes) -> bytes:
    checksum = zlib.crc32(kind)
    checksum = zlib.crc32(payload, checksum) & 0xFFFFFFFF
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", checksum)


def make_png(text_key: str | None = None, text_value: str | None = None) -> bytes:
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    chunks = [png_chunk(b"IHDR", ihdr)]
    if text_key is not None and text_value is not None:
        payload = text_key.encode("latin-1") + b"\x00" + text_value.encode("latin-1")
        chunks.append(png_chunk(b"tEXt", payload))
    chunks.append(png_chunk(b"IEND", b""))
    return probe.PNG_SIGNATURE + b"".join(chunks)


def make_png_with_metadata_chunk(kind: bytes, payload: bytes) -> bytes:
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    return probe.PNG_SIGNATURE + b"".join(
        [png_chunk(b"IHDR", ihdr), png_chunk(kind, payload), png_chunk(b"IEND", b"")]
    )


class ImageMetadataProbeTests(unittest.TestCase):
    def test_recovers_stable_diffusion_parameters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "sample.png"
            image.write_bytes(
                make_png(
                    "parameters",
                    "editorial product photo\nNegative prompt: watermark\nSteps: 24, Seed: 7",
                )
            )

            result = probe.inspect_image(image)

            self.assertEqual(result.image_format, "png")
            self.assertTrue(result.prompt_metadata_found)
            self.assertEqual(result.metadata[0].key, "parameters")
            self.assertIn("Seed: 7", result.metadata[0].value)
            self.assertIn("元数据恢复", probe.render_markdown(result))

    def test_reports_no_prompt_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "plain.png"
            image.write_bytes(make_png())

            result = probe.inspect_image(image)

            self.assertFalse(result.prompt_metadata_found)
            self.assertIn("不能声称找回了原提示词", probe.render_markdown(result))

    def test_recovers_compressed_ztxt_prompt(self) -> None:
        payload = b"prompt\x00\x00" + zlib.compress(b"clean editorial illustration")
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "compressed.png"
            image.write_bytes(make_png_with_metadata_chunk(b"zTXt", payload))

            result = probe.inspect_image(image)

            self.assertTrue(result.prompt_metadata_found)
            self.assertEqual(result.metadata[0].source, "PNG zTXt")
            self.assertIn("editorial illustration", result.metadata[0].value)

    def test_recovers_comfyui_itxt_workflow(self) -> None:
        workflow = b'{"3":{"class_type":"KSampler","inputs":{"seed":42}}}'
        payload = b"workflow\x00\x01\x00\x00\x00" + zlib.compress(workflow)
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "workflow.png"
            image.write_bytes(make_png_with_metadata_chunk(b"iTXt", payload))

            result = probe.inspect_image(image)

            self.assertTrue(result.prompt_metadata_found)
            self.assertEqual(result.metadata[0].source, "PNG iTXt")
            self.assertIn('"class_type"', result.metadata[0].value)

    def test_rejects_oversized_compressed_metadata(self) -> None:
        oversized = b"x" * (probe.MAX_DECOMPRESSED_BYTES + 1)
        payload = b"prompt\x00\x00" + zlib.compress(oversized)
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "oversized.png"
            image.write_bytes(make_png_with_metadata_chunk(b"zTXt", payload))

            result = probe.inspect_image(image)

            self.assertFalse(result.prompt_metadata_found)
            self.assertTrue(
                any("safety limit" in warning for warning in result.warnings)
            )

    def test_redacts_credentials_from_metadata(self) -> None:
        value = "api_key=REDACT_THIS token: REMOVE_THIS"
        redacted = probe.redact_sensitive(value)

        self.assertNotIn("REDACT_THIS", redacted)
        self.assertNotIn("REMOVE_THIS", redacted)
        self.assertEqual(redacted.count("[REDACTED]"), 2)


if __name__ == "__main__":
    unittest.main()
