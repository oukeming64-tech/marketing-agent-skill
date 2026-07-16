#!/usr/bin/env python3
"""Inspect image metadata for recoverable generation prompts without editing the image."""

from __future__ import annotations

import argparse
import json
import re
import struct
import sys
import zlib
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_FILE_BYTES = 512 * 1024 * 1024
MAX_VALUE_CHARS = 100_000
MAX_DECOMPRESSED_BYTES = 4 * 1024 * 1024
PROMPT_KEY_HINTS = (
    "prompt",
    "parameters",
    "workflow",
    "negative",
    "seed",
    "model",
    "sampler",
    "scheduler",
    "steps",
    "cfg",
    "generation",
)
SENSITIVE_ASSIGNMENT = re.compile(
    r"(?i)\b(api[ _-]?key|access[ _-]?token|refresh[ _-]?token|token|authorization|"
    r'cookie|secret)\b(\s*[:=]\s*)([^\s,;}"]+)'
)
SECRET_TOKEN = re.compile(r"\b(sk-[A-Za-z0-9_-]{12,})\b")


@dataclass(frozen=True)
class MetadataItem:
    key: str
    value: str
    source: str
    prompt_like: bool


@dataclass
class Inspection:
    filename: str
    image_format: str
    file_bytes: int
    prompt_metadata_found: bool
    metadata: list[MetadataItem]
    warnings: list[str]


def redact_sensitive(text: str) -> str:
    text = SENSITIVE_ASSIGNMENT.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", text
    )
    return SECRET_TOKEN.sub("[REDACTED]", text)


def decode_text(data: bytes, encoding: str) -> str:
    return data.decode(encoding, errors="replace")


def decompress_metadata(data: bytes) -> bytes:
    """Decompress a metadata field without allowing a small PNG to exhaust memory."""
    decompressor = zlib.decompressobj()
    value = decompressor.decompress(data, MAX_DECOMPRESSED_BYTES + 1)
    if (
        len(value) > MAX_DECOMPRESSED_BYTES
        or decompressor.unconsumed_tail
        or not decompressor.eof
    ):
        raise ValueError(
            f"compressed metadata exceeds the {MAX_DECOMPRESSED_BYTES} byte safety limit"
        )
    return value


def truncate(value: str) -> str:
    if len(value) <= MAX_VALUE_CHARS:
        return value
    removed = len(value) - MAX_VALUE_CHARS
    return f"{value[:MAX_VALUE_CHARS]}\n[TRUNCATED {removed} CHARACTERS]"


def is_prompt_like(key: str, value: str) -> bool:
    normalized = key.casefold()
    if any(hint in normalized for hint in PROMPT_KEY_HINTS):
        return True
    sample = value[:20_000].casefold()
    return any(
        marker in sample
        for marker in (
            "negative prompt:",
            '"class_type"',
            '"sampler_name"',
            '"seed"',
            '"positive"',
        )
    )


def make_item(key: str, value: str, source: str) -> MetadataItem:
    safe_key = truncate(redact_sensitive(key.strip() or "unnamed"))
    safe_value = truncate(redact_sensitive(value))
    return MetadataItem(
        key=safe_key,
        value=safe_value,
        source=source,
        prompt_like=is_prompt_like(safe_key, safe_value),
    )


def parse_png_text(data: bytes, warnings: list[str]) -> list[MetadataItem]:
    items: list[MetadataItem] = []
    offset = len(PNG_SIGNATURE)

    while offset + 12 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        chunk_type = data[offset + 4 : offset + 8]
        payload_start = offset + 8
        payload_end = payload_start + length
        chunk_end = payload_end + 4
        if payload_end > len(data) or chunk_end > len(data):
            warnings.append("PNG chunk is truncated; metadata scan stopped early")
            break

        payload = data[payload_start:payload_end]
        try:
            if chunk_type == b"tEXt":
                key, value = payload.split(b"\x00", 1)
                items.append(
                    make_item(
                        decode_text(key, "latin-1"),
                        decode_text(value, "latin-1"),
                        "PNG tEXt",
                    )
                )
            elif chunk_type == b"zTXt":
                key, compressed = payload.split(b"\x00", 1)
                if not compressed:
                    raise ValueError("missing compression method")
                if compressed[0] != 0:
                    raise ValueError("unsupported zTXt compression method")
                value = decompress_metadata(compressed[1:])
                items.append(
                    make_item(
                        decode_text(key, "latin-1"),
                        decode_text(value, "latin-1"),
                        "PNG zTXt",
                    )
                )
            elif chunk_type == b"iTXt":
                key, rest = payload.split(b"\x00", 1)
                if len(rest) < 2:
                    raise ValueError("invalid iTXt header")
                compressed_flag, compression_method = rest[0], rest[1]
                rest = rest[2:]
                _language, rest = rest.split(b"\x00", 1)
                _translated_key, value = rest.split(b"\x00", 1)
                if compressed_flag == 1:
                    if compression_method != 0:
                        raise ValueError("unsupported iTXt compression method")
                    value = decompress_metadata(value)
                elif compressed_flag != 0:
                    raise ValueError("invalid iTXt compression flag")
                items.append(
                    make_item(
                        decode_text(key, "latin-1"),
                        decode_text(value, "utf-8"),
                        "PNG iTXt",
                    )
                )
        except (ValueError, zlib.error) as exc:
            warnings.append(
                f"Could not decode {decode_text(chunk_type, 'latin-1')} metadata: {exc}"
            )

        offset = chunk_end
        if chunk_type == b"IEND":
            break

    return items


def stringify_metadata(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (int, float, bool)):
        return str(value)
    if isinstance(value, (dict, list, tuple)):
        try:
            return json.dumps(value, ensure_ascii=False, indent=2)
        except (TypeError, ValueError):
            return str(value)
    return None


def parse_with_pillow(path: Path, warnings: list[str]) -> tuple[str, list[MetadataItem]]:
    try:
        from PIL import ExifTags, Image
    except ImportError:
        warnings.append("Pillow is unavailable; non-PNG EXIF/XMP was not inspected")
        return "unknown", []

    items: list[MetadataItem] = []
    try:
        with Image.open(path) as image:
            image_format = (image.format or "unknown").lower()
            for key, raw_value in image.info.items():
                value = stringify_metadata(raw_value)
                if value is not None:
                    items.append(make_item(str(key), value, "Pillow image info"))

            exif = image.getexif()
            for tag_id, raw_value in exif.items():
                key = ExifTags.TAGS.get(tag_id, str(tag_id))
                value = stringify_metadata(raw_value)
                if value is not None:
                    items.append(make_item(str(key), value, "EXIF"))
    except Exception as exc:  # Pillow supports many optional codecs with varied errors.
        warnings.append(f"Pillow could not inspect the image: {type(exc).__name__}: {exc}")
        return "unknown", []

    return image_format, items


def deduplicate(items: list[MetadataItem]) -> list[MetadataItem]:
    seen: set[tuple[str, str, str]] = set()
    result: list[MetadataItem] = []
    for item in items:
        identity = (item.key, item.value, item.source)
        if identity not in seen:
            seen.add(identity)
            result.append(item)
    return result


def inspect_image(path: Path) -> Inspection:
    if not path.is_file():
        raise FileNotFoundError(f"image not found: {path}")
    file_bytes = path.stat().st_size
    if file_bytes > MAX_FILE_BYTES:
        raise ValueError(
            f"image is larger than the {MAX_FILE_BYTES // (1024 * 1024)} MiB safety limit"
        )

    data = path.read_bytes()
    warnings: list[str] = []
    items: list[MetadataItem] = []

    if data.startswith(PNG_SIGNATURE):
        image_format = "png"
        items.extend(parse_png_text(data, warnings))
    else:
        image_format, pillow_items = parse_with_pillow(path, warnings)
        items.extend(pillow_items)

    items = deduplicate(items)
    return Inspection(
        filename=path.name,
        image_format=image_format,
        file_bytes=file_bytes,
        prompt_metadata_found=any(item.prompt_like for item in items),
        metadata=items,
        warnings=warnings,
    )


def indented_block(value: str) -> str:
    lines = value.splitlines() or [""]
    return "\n".join(f"    {line}" for line in lines)


def render_markdown(inspection: Inspection) -> str:
    lines = [
        "# 图像元数据检查",
        "",
        f"- 文件：`{inspection.filename}`",
        f"- 格式：{inspection.image_format}",
        f"- 文件大小：{inspection.file_bytes} bytes",
        "- 可恢复的生成相关元数据："
        + ("发现" if inspection.prompt_metadata_found else "未发现"),
        "",
    ]

    prompt_items = [item for item in inspection.metadata if item.prompt_like]
    other_items = [item for item in inspection.metadata if not item.prompt_like]

    if prompt_items:
        lines.extend(["## 生成相关元数据", ""])
        for item in prompt_items:
            lines.extend(
                [
                    f"### {item.key}",
                    "",
                    f"来源：{item.source}",
                    "",
                    indented_block(item.value),
                    "",
                ]
            )

    if other_items:
        lines.extend(["## 其他文本元数据", ""])
        for item in other_items:
            lines.extend(
                [
                    f"### {item.key}",
                    "",
                    f"来源：{item.source}",
                    "",
                    indented_block(item.value),
                    "",
                ]
            )

    if inspection.warnings:
        lines.extend(["## 检查限制", ""])
        lines.extend(f"- {warning}" for warning in inspection.warnings)
        lines.append("")

    lines.extend(["## 结论", ""])
    if inspection.prompt_metadata_found:
        lines.append(
            "发现可能恢复原提示词、工作流或生成参数的字段。后续报告必须把这些字段标为“元数据恢复”，与视觉推断分开。"
        )
    elif inspection.metadata:
        lines.append(
            "发现文本元数据，但没有明确的生成提示词字段。后续提示词只能标为基于画面的重建。"
        )
    else:
        lines.append(
            "未发现可恢复的文本生成元数据。后续可以视觉反推，但不能声称找回了原提示词。"
        )
    lines.append("")
    return "\n".join(lines)


def render_json(inspection: Inspection) -> str:
    payload = asdict(inspection)
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read image metadata for prompts and workflows without editing the source"
    )
    parser.add_argument("--image", required=True, type=Path, help="Source image")
    parser.add_argument("--output", type=Path, help="Optional report file")
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Report format",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        inspection = inspect_image(args.image.expanduser().resolve())
    except (FileNotFoundError, OSError, ValueError) as exc:
        print(f"image metadata inspection failed: {exc}", file=sys.stderr)
        return 2

    report = (
        render_json(inspection) if args.format == "json" else render_markdown(inspection)
    )
    if args.output:
        output = args.output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report, encoding="utf-8")
        print(output)
    else:
        print(report, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
