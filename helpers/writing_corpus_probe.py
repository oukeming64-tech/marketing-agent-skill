#!/usr/bin/env python3
"""Create a content-free structural report for an authorized writing corpus.

The probe reads local TXT, Markdown, HTML, and DOCX files. It records observable
statistics only; it never claims that a pattern represents leadership taste.
"""

from __future__ import annotations

import argparse
import html
import math
import re
import statistics
import sys
import zipfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree


SUPPORTED_SUFFIXES = {".txt", ".md", ".markdown", ".html", ".htm", ".docx"}
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?])\s*")
WHITESPACE_RE = re.compile(r"\s+")
MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+", re.MULTILINE)
HTML_HEADING_RE = re.compile(r"<h[1-6](?:\s[^>]*)?>", re.IGNORECASE)

PUNCTUATION_MARKS = ["，", "。", "；", "：", "！", "？", "、", "——"]
CONNECTOR_PHRASES = [
    "首先",
    "其次",
    "再次",
    "最后",
    "同时",
    "此外",
    "值得注意的是",
    "需要强调的是",
    "综上所述",
    "不仅",
    "更是",
]
RISK_SIGNAL_PHRASES = [
    "在这个时代",
    "在数字化浪潮",
    "随着时代",
    "赋能",
    "助力",
    "打造",
    "构建",
    "新篇章",
    "新高度",
    "高质量发展",
    "充分体现",
    "充分彰显",
    "标志着",
]


class VisibleHTMLParser(HTMLParser):
    """Extract visible HTML text while ignoring scripts and styles."""

    def __init__(self) -> None:
        super().__init__()
        self._ignored_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag.lower() in {"script", "style", "noscript"}:
            self._ignored_depth += 1
        elif self._ignored_depth == 0 and tag.lower() in {
            "p",
            "div",
            "section",
            "article",
            "li",
            "br",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
        }:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "noscript"}:
            self._ignored_depth = max(0, self._ignored_depth - 1)
        elif self._ignored_depth == 0 and tag.lower() in {
            "p",
            "div",
            "section",
            "article",
            "li",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
        }:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignored_depth == 0:
            self.parts.append(data)

    def text(self) -> str:
        return html.unescape("".join(self.parts))


@dataclass(frozen=True)
class DocumentStats:
    relative_path: str
    suffix: str
    characters: int
    paragraphs: int
    sentences: int
    average_sentence: float
    median_sentence: float
    p90_sentence: int
    average_paragraph: float
    headings: int
    text: str


def read_docx(path: Path) -> str:
    with zipfile.ZipFile(path) as archive:
        xml_data = archive.read("word/document.xml")
    root = ElementTree.fromstring(xml_data)
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    paragraphs: list[str] = []
    for paragraph in root.iter(f"{namespace}p"):
        text = "".join(node.text or "" for node in paragraph.iter(f"{namespace}t"))
        if text.strip():
            paragraphs.append(text.strip())
    return "\n\n".join(paragraphs)


def read_document(path: Path) -> tuple[str, int]:
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md", ".markdown"}:
        raw = path.read_text(encoding="utf-8-sig")
        headings = len(MARKDOWN_HEADING_RE.findall(raw)) if suffix != ".txt" else 0
        return raw, headings
    if suffix in {".html", ".htm"}:
        raw = path.read_text(encoding="utf-8-sig")
        parser = VisibleHTMLParser()
        parser.feed(raw)
        return parser.text(), len(HTML_HEADING_RE.findall(raw))
    if suffix == ".docx":
        return read_docx(path), 0
    raise ValueError(f"unsupported format: {suffix}")


def non_space_length(value: str) -> int:
    return len(WHITESPACE_RE.sub("", value))


def percentile_90(values: list[int]) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    index = max(0, math.ceil(len(ordered) * 0.9) - 1)
    return ordered[index]


def split_paragraphs(text: str) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = re.split(r"\n\s*\n+", normalized)
    paragraphs: list[str] = []
    for block in blocks:
        compact = " ".join(line.strip() for line in block.splitlines() if line.strip())
        if compact:
            paragraphs.append(compact)
    return paragraphs


def split_sentences(text: str) -> list[str]:
    compact = WHITESPACE_RE.sub(" ", text).strip()
    if not compact:
        return []
    sentences = [part.strip() for part in SENTENCE_SPLIT_RE.split(compact) if part.strip()]
    return sentences


def analyze(path: Path, source: Path) -> DocumentStats:
    text, headings = read_document(path)
    paragraphs = split_paragraphs(text)
    sentences = split_sentences(text)
    sentence_lengths = [non_space_length(value) for value in sentences]
    paragraph_lengths = [non_space_length(value) for value in paragraphs]
    return DocumentStats(
        relative_path=path.relative_to(source).as_posix(),
        suffix=path.suffix.lower().lstrip("."),
        characters=non_space_length(text),
        paragraphs=len(paragraphs),
        sentences=len(sentences),
        average_sentence=statistics.fmean(sentence_lengths) if sentence_lengths else 0.0,
        median_sentence=statistics.median(sentence_lengths) if sentence_lengths else 0.0,
        p90_sentence=percentile_90(sentence_lengths),
        average_paragraph=statistics.fmean(paragraph_lengths) if paragraph_lengths else 0.0,
        headings=headings,
        text=text,
    )


def count_phrases(text: str, phrases: list[str]) -> list[tuple[str, int]]:
    return [(phrase, text.count(phrase)) for phrase in phrases if text.count(phrase)]


def format_phrase_table(title: str, counts: list[tuple[str, int]]) -> list[str]:
    lines = [f"## {title}", "", "这些数字只表示出现次数，不等于风格偏好或问题结论。", ""]
    if not counts:
        lines.append("未命中预设观察项。")
        lines.append("")
        return lines
    lines.extend(["| 观察项 | 次数 |", "| --- | ---: |"])
    for phrase, count in counts:
        lines.append(f"| `{phrase}` | {count} |")
    lines.append("")
    return lines


def render_report(source: Path, stats: list[DocumentStats], skipped: list[tuple[str, str]]) -> str:
    combined_text = "\n\n".join(item.text for item in stats)
    total_characters = sum(item.characters for item in stats)
    all_sentence_lengths: list[int] = []
    all_paragraph_lengths: list[int] = []
    for item in stats:
        all_sentence_lengths.extend(non_space_length(value) for value in split_sentences(item.text))
        all_paragraph_lengths.extend(non_space_length(value) for value in split_paragraphs(item.text))

    lines = [
        "# 写作语料客观报告",
        "",
        "> 本报告只记录可观察结构，不判断公司风格或领导偏好。偏好结论必须结合样本索引、修改证据与保留集验证。",
        "",
        "## 扫描范围",
        "",
        f"- 语料目录标识：`{source.name or '.'}`",
        f"- 成功读取：{len(stats)} 个文件",
        f"- 非空白字符：{total_characters}",
        f"- 句子：{len(all_sentence_lengths)}",
        f"- 段落：{len(all_paragraph_lengths)}",
        f"- 全局平均句长：{statistics.fmean(all_sentence_lengths):.1f}" if all_sentence_lengths else "- 全局平均句长：0.0",
        f"- 全局句长中位数：{statistics.median(all_sentence_lengths):.1f}" if all_sentence_lengths else "- 全局句长中位数：0.0",
        f"- 全局句长 P90：{percentile_90(all_sentence_lengths)}",
        "",
        "## 文件统计",
        "",
        "| 文件 | 格式 | 字符 | 段落 | 句子 | 平均句长 | 中位句长 | P90 句长 | 平均段长 | 标题数 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for item in stats:
        lines.append(
            f"| `{item.relative_path}` | {item.suffix} | {item.characters} | "
            f"{item.paragraphs} | {item.sentences} | {item.average_sentence:.1f} | "
            f"{item.median_sentence:.1f} | {item.p90_sentence} | "
            f"{item.average_paragraph:.1f} | {item.headings} |"
        )
    lines.append("")

    lines.extend(
        [
            "## 标点密度",
            "",
            "按每千个非空白字符计；只用于比较节奏，不直接评价好坏。",
            "",
            "| 标点 | 次数 | 每千字 |",
            "| --- | ---: | ---: |",
        ]
    )
    for mark in PUNCTUATION_MARKS:
        count = combined_text.count(mark)
        density = (count / total_characters * 1000) if total_characters else 0.0
        lines.append(f"| `{mark}` | {count} | {density:.1f} |")
    lines.append("")

    lines.extend(format_phrase_table("连接语观察", count_phrases(combined_text, CONNECTOR_PHRASES)))
    lines.extend(format_phrase_table("去 AI 味嫌疑信号", count_phrases(combined_text, RISK_SIGNAL_PHRASES)))

    lines.extend(["## 未读取文件", ""])
    if skipped:
        lines.extend(["| 文件 | 原因 |", "| --- | --- |"])
        for relative_path, reason in skipped:
            safe_reason = reason.replace("|", "/")
            lines.append(f"| `{relative_path}` | {safe_reason} |")
    else:
        lines.append("无。")
    lines.extend(
        [
            "",
            "## 使用边界",
            "",
            "- 词频、句长和标点是现象，不是领导偏好证据。",
            "- 产品名、政策名、固定口号和转载内容应在语义分析时单独排除。",
            "- 正式结论必须回到具体样本 ID，并记录适用范围、反证和 E2 / E3 等级。",
            "- 本报告不包含原文片段，不能替代事实核对或人工阅读全文。",
            "",
        ]
    )
    return "\n".join(lines)


def collect_files(source: Path) -> tuple[list[Path], list[tuple[str, str]]]:
    files: list[Path] = []
    skipped: list[tuple[str, str]] = []
    for path in sorted(item for item in source.rglob("*") if item.is_file()):
        relative = path.relative_to(source).as_posix()
        if path.suffix.lower() in SUPPORTED_SUFFIXES:
            files.append(path)
        else:
            skipped.append((relative, f"不支持的格式 {path.suffix.lower() or '(无扩展名)'}"))
    return files, skipped


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path, help="授权的训练集目录")
    parser.add_argument("--output", required=True, type=Path, help="Markdown 报告路径")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    source = args.source.expanduser().resolve()
    output = args.output.expanduser().resolve()

    if not source.is_dir():
        print(f"source directory not found: {args.source}", file=sys.stderr)
        return 2

    files, skipped = collect_files(source)
    stats: list[DocumentStats] = []
    for path in files:
        relative = path.relative_to(source).as_posix()
        try:
            item = analyze(path, source)
        except (OSError, UnicodeError, ValueError, KeyError, zipfile.BadZipFile, ElementTree.ParseError) as error:
            skipped.append((relative, f"读取失败：{type(error).__name__}"))
            continue
        if item.characters == 0:
            skipped.append((relative, "没有可分析的正文"))
            continue
        stats.append(item)

    if not stats:
        print("no readable TXT, Markdown, HTML, or DOCX files found", file=sys.stderr)
        return 3

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render_report(source, stats, skipped), encoding="utf-8")
    print(f"writing corpus report created: {output}")
    print(f"- readable files: {len(stats)}")
    print(f"- skipped files: {len(skipped)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
