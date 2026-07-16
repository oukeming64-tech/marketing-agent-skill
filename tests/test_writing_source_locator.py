from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
LOCATOR = ROOT / "helpers" / "writing_source_locator.py"


class WritingSourceLocatorTest(unittest.TestCase):
    def test_locates_and_prioritizes_published_and_review_sources(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary) / "市场部工作区"
            (workspace / "宣传" / "公众号").mkdir(parents=True)
            (workspace / "审批" / "领导修改").mkdir(parents=True)
            (workspace / "普通资料").mkdir(parents=True)
            (workspace / "node_modules" / "文章").mkdir(parents=True)

            (workspace / "宣传" / "公众号" / "产品发布终稿.docx").write_bytes(b"docx")
            (workspace / "审批" / "领导修改" / "活动送审稿.md").write_text(
                "待核验正文", encoding="utf-8"
            )
            (workspace / "普通资料" / "说明.txt").write_text("普通文本", encoding="utf-8")
            (workspace / "node_modules" / "文章" / "fake.md").write_text(
                "不应扫描", encoding="utf-8"
            )
            output = workspace / "edit" / "writing-style" / "source-discovery.md"

            completed = subprocess.run(
                [
                    sys.executable,
                    str(LOCATOR),
                    "--root",
                    str(workspace),
                    "--output",
                    str(output),
                ],
                check=False,
                capture_output=True,
                text=True,
            )

            self.assertEqual(completed.returncode, 0, completed.stderr)
            report = output.read_text(encoding="utf-8")
            self.assertIn("产品发布终稿.docx", report)
            self.assertIn("活动送审稿.md", report)
            self.assertIn("说明.txt", report)
            self.assertIn("领导 / 审核证据候选", report)
            self.assertIn("正式采用稿候选", report)
            self.assertNotIn("fake.md", report)
            self.assertNotIn(str(workspace), report)

    def test_missing_root_fails(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "report.md"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(LOCATOR),
                    "--root",
                    str(root / "missing"),
                    "--output",
                    str(output),
                ],
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.returncode, 2)
            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
