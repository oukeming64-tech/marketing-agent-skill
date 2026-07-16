#!/usr/bin/env python3
"""Build a deterministic, secret-safe marketing-agent Skill ZIP."""

from __future__ import annotations

import argparse
import hashlib
import re
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PACKAGE_ROOT = "marketing-agent"
INCLUDED_TOP_LEVEL = {
    ".github",
    ".gitignore",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SKILL.md",
    "README.md",
    "SECURITY.md",
    "VERSION",
    "LICENSE",
    "rules",
    "skills",
    "references",
    "helpers",
    "bundled",
    "fallback",
    "adapters",
    "scripts",
    "tests",
}
FORBIDDEN_SUFFIXES = {
    ".mp4", ".mov", ".avi", ".mkv", ".wav", ".mp3", ".zip", ".tar", ".gz", ".7z",
    ".dmg", ".pkg", ".exe", ".msi", ".whl", ".bin", ".pt", ".pth", ".onnx", ".safetensors",
}
SENSITIVE_NAME = re.compile(
    r"(?i)(^|[._-])(\.env|credentials?|cookies?|tokens?|private[-_]?key|api[-_]?key)([._-]|$)|\.(pem|p12|pfx|key)$"
)
FIXED_TIMESTAMP = (2026, 7, 16, 0, 0, 0)


def included_files() -> list[Path]:
    files: list[Path] = []
    for top_level in sorted(INCLUDED_TOP_LEVEL):
        path = ROOT / top_level
        if path.is_file():
            files.append(path)
            continue
        if path.is_dir():
            files.extend(
                sorted(
                    item
                    for item in path.rglob("*")
                    if item.is_file()
                    and "__pycache__" not in item.relative_to(ROOT).parts
                    and item.suffix.lower() not in {".pyc", ".pyo"}
                    and item.name != ".DS_Store"
                )
            )
    return files


def validate_file(path: Path) -> None:
    relative = path.relative_to(ROOT)
    if any(part in {".git", "__pycache__", "edit", "dist"} for part in relative.parts):
        raise ValueError(f"generated or repository artifact would be packaged: {relative}")
    if any(SENSITIVE_NAME.search(part) for part in relative.parts):
        raise ValueError(f"sensitive filename would be packaged: {relative}")
    if path.suffix.lower() in FORBIDDEN_SUFFIXES:
        raise ValueError(f"binary, model, media, or nested archive would be packaged: {relative}")
    if path.is_symlink():
        raise ValueError(f"symlink would be packaged: {relative}")


def build(output_dir: Path) -> tuple[Path, str, int]:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    output_dir = output_dir.expanduser().resolve()
    if output_dir == ROOT or ROOT in output_dir.parents:
        raise ValueError("output directory must be outside the repository")
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"marketing-agent-skill-v{version}.zip"
    files = included_files()
    for path in files:
        validate_file(path)

    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            relative = path.relative_to(ROOT).as_posix()
            info = zipfile.ZipInfo(f"{PACKAGE_ROOT}/{relative}", FIXED_TIMESTAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if path.suffix == ".py" else 0o644) << 16
            archive.writestr(info, path.read_bytes())

    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    return output, digest, len(files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    output, digest, file_count = build(args.output_dir)
    print(output)
    print(f"files={file_count}")
    print(f"sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
