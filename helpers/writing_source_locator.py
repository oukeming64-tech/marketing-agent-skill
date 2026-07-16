#!/usr/bin/env python3
"""Locate likely writing and approval sources inside an authorized workspace.

The locator performs a metadata-only scan. It does not read document contents,
follow external links, or infer that a candidate proves leadership preference.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


SUPPORTED_SUFFIXES = {
    ".txt",
    ".md",
    ".markdown",
    ".html",
    ".htm",
    ".docx",
    ".pdf",
    ".rtf",
}

SKIP_DIRECTORIES = {
    ".git",
    ".svn",
    ".hg",
    "node_modules",
    "dist",
    "build",
    "__pycache__",
    ".venv",
    "venv",
}

SIGNALS = {
    "领导": 6,
    "批注": 6,
    "审批": 6,
    "审定": 6,
    "送审": 5,
    "修改": 4,
    "定稿": 5,
    "终稿": 5,
    "发布": 4,
    "已发": 4,
    "公众号": 4,
    "官网": 4,
    "新闻": 3,
    "文章": 3,
    "宣传": 3,
    "案例": 2,
    "洞察": 2,
    "报道": 2,
    "稿件": 2,
    "初稿": 2,
    "草稿": 2,
}


@dataclass(frozen=True)
class Candidate:
    relative_path: str
    suffix: str
    size_bytes: int
    modified_at: str
    score: int
    signals: tuple[str, ...]
    likely_role: str


def classify_role(signals: tuple[str, ...]) -> str:
    signal_set = set(signals)
    if signal_set & {"领导", "批注", "审批", "审定", "送审", "修改"}:
        return "领导 / 审核证据候选"
    if signal_set & {"定稿", "终稿", "发布", "已发", "公众号", "官网", "新闻"}:
        return "正式采用稿候选"
    if signal_set & {"初稿", "草稿"}:
        return "前序版本候选"
    return "普通文章候选"


def score_path(relative_path: str) -> tuple[int, tuple[str, ...]]:
    lowered = relative_path.lower()
    matched = tuple(signal for signal in SIGNALS if signal.lower() in lowered)
    score = sum(SIGNALS[signal] for signal in matched)
    return score, matched


def iter_candidate_paths(root: Path, output: Path) -> tuple[list[Path], list[tuple[str, str]]]:
    candidates: list[Path] = []
    skipped: list[tuple[str, str]] = []
    output_resolved = output.resolve()

    for current, directories, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        directories[:] = sorted(
            directory
            for directory in directories
            if directory not in SKIP_DIRECTORIES and not directory.startswith(".")
        )
        for filename in sorted(files):
            if filename.startswith("."):
                continue
            path = current_path / filename
            if path.resolve() == output_resolved:
                continue
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                skipped.append((relative, "符号链接未跟随"))
                continue
            if path.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            candidates.append(path)
    return candidates, skipped


def build_candidates(root: Path, paths: list[Path]) -> tuple[list[Candidate], list[tuple[str, str]]]:
    candidates: list[Candidate] = []
    skipped: list[tuple[str, str]] = []
    for path in paths:
        relative = path.relative_to(root).as_posix()
        try:
            stat = path.stat()
        except OSError as error:
            skipped.append((relative, f"无法读取文件信息：{type(error).__name__}"))
            continue
        score, signals = score_path(relative)
        modified_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(
            timespec="seconds"
        )
        candidates.append(
            Candidate(
                relative_path=relative,
                suffix=path.suffix.lower().lstrip("."),
                size_bytes=stat.st_size,
                modified_at=modified_at,
                score=score,
                signals=signals,
                likely_role=classify_role(signals),
            )
        )
    candidates.sort(key=lambda item: (-item.score, item.relative_path))
    return candidates, skipped


def render_report(
    root: Path,
    candidates: list[Candidate],
    skipped: list[tuple[str, str]],
) -> str:
    lines = [
        "# 写作来源自动发现报告",
        "",
        "> 本报告来自授权工作区的只读元数据扫描。候选文件仍需核验正文、版本关系、发布主体与领导证据。",
        "",
        "## 扫描摘要",
        "",
        f"- 授权根目录标识：`{root.name or '.'}`",
        f"- 候选文件：{len(candidates)}",
        f"- 带发布 / 审核信号：{sum(1 for item in candidates if item.score > 0)}",
        "- 扫描不读取正文、不跟随符号链接、不访问授权根目录之外的位置。",
        "",
        "## 候选文件",
        "",
        "| 优先级 | 相对路径 | 格式 | 大小 | 修改时间 UTC | 命中信号 | 初步角色 |",
        "| ---: | --- | --- | ---: | --- | --- | --- |",
    ]
    for candidate in candidates:
        signals = "、".join(candidate.signals) if candidate.signals else "无"
        lines.append(
            f"| {candidate.score} | `{candidate.relative_path}` | {candidate.suffix} | "
            f"{candidate.size_bytes} | {candidate.modified_at} | {signals} | "
            f"{candidate.likely_role} |"
        )

    if not candidates:
        lines.append("| 0 | 无候选文件 | - | 0 | - | - | - |")

    lines.extend(["", "## 跳过项", ""])
    if skipped:
        lines.extend(["| 相对路径 | 原因 |", "| --- | --- |"])
        for relative, reason in skipped:
            lines.append(f"| `{relative}` | {reason.replace('|', '/')} |")
    else:
        lines.append("无。")

    lines.extend(
        [
            "",
            "## 下一步由 Agent 执行",
            "",
            "1. 先核验高优先级候选的正文、作者、日期和版本关系。",
            "2. 关联草稿、送审稿、领导修改稿与公开终稿。",
            "3. 再检查官网、sitemap、公众号等已确认官方渠道，补充公开文章。",
            "4. 验证官方性、去重并写入 `source-index.md`。",
            "5. 在通读训练文本前隔离保留集。",
            "",
            "本报告不能单独证明公司风格或领导偏好，也不是要求员工继续寻找目录的接力单。",
            "",
        ]
    )
    return "\n".join(lines)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="当前授权工作区根目录")
    parser.add_argument("--output", required=True, type=Path, help="Markdown 发现报告路径")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.root.expanduser().resolve()
    output = args.output.expanduser().resolve()

    if not root.is_dir():
        print(f"authorized root not found: {args.root}", file=sys.stderr)
        return 2

    paths, traversal_skips = iter_candidate_paths(root, output)
    candidates, metadata_skips = build_candidates(root, paths)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        render_report(root, candidates, traversal_skips + metadata_skips),
        encoding="utf-8",
    )
    print(f"writing source discovery report created: {output}")
    print(f"- candidates: {len(candidates)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
