from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PROBE = ROOT / "helpers" / "writing_corpus_probe.py"


def write_minimal_docx(path: Path, paragraphs: list[str]) -> None:
    body = "".join(
        f"<w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p>" for paragraph in paragraphs
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{body}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


class WritingCorpusProbeTest(unittest.TestCase):
    def test_report_reads_text_markdown_html_and_docx(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            corpus = root / "内部语料"
            corpus.mkdir()
            (corpus / "a.txt").write_text(
                "项目已经完成首轮测试。数据来自审核记录。\n\n下一步进入客户验证。",
                encoding="utf-8",
            )
            (corpus / "b.md").write_text(
                "# 发布说明\n\n首先说明本次变化。其次列出适用范围。",
                encoding="utf-8",
            )
            (corpus / "c.html").write_text(
                "<html><body><h1>活动回顾</h1><p>现场完成了三项演示。</p>"
                "<script>不应出现</script></body></html>",
                encoding="utf-8",
            )
            write_minimal_docx(corpus / "d.docx", ["领导修改后先写结果。", "结尾说明下一步。"])
            (corpus / "ignored.pdf").write_bytes(b"not a real pdf")
            output = root / "report.md"

            completed = subprocess.run(
                [sys.executable, str(PROBE), "--source", str(corpus), "--output", str(output)],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            report = output.read_text(encoding="utf-8")
            self.assertIn("成功读取：4 个文件", report)
            self.assertIn("`a.txt`", report)
            self.assertIn("`b.md`", report)
            self.assertIn("`c.html`", report)
            self.assertIn("`d.docx`", report)
            self.assertIn("`ignored.pdf`", report)
            self.assertIn("只记录可观察结构", report)
            self.assertNotIn(str(root), report)
            self.assertNotIn("不应出现", report)

    def test_empty_supported_corpus_fails_without_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            corpus = root / "corpus"
            corpus.mkdir()
            (corpus / "image.png").write_bytes(b"png")
            output = root / "report.md"

            completed = subprocess.run(
                [sys.executable, str(PROBE), "--source", str(corpus), "--output", str(output)],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(completed.returncode, 3)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
