from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PROBE_PATH = Path(__file__).resolve().parent.parent / "helpers" / "video_capability_probe.py"
SPEC = importlib.util.spec_from_file_location("video_capability_probe", PROBE_PATH)
assert SPEC and SPEC.loader
probe = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = probe
SPEC.loader.exec_module(probe)


class CapabilityProbeTests(unittest.TestCase):
    def test_minimum_mode_when_base_contract_is_missing(self) -> None:
        checks = [
            probe.Check("write", "write", "ready", "", ""),
            probe.Check("tool_catalog", "catalog", "missing", "", ""),
        ]
        mode, delivery, _ = probe.classify_candidate(checks)
        self.assertEqual(mode, "最低模式候选")
        self.assertEqual(delivery, "V1 前期包")

    def test_missing_media_chain_routes_to_acquisition_plan(self) -> None:
        checks = [
            probe.Check("write", "write", "ready", "", ""),
            probe.Check("tool_catalog", "catalog", "ready", "", ""),
            probe.Check("ffprobe", "ffprobe", "missing", "", ""),
            probe.Check("ffmpeg_subtitles", "ffmpeg", "missing", "", ""),
        ]
        mode, delivery, manual = probe.classify_candidate(checks)
        self.assertEqual(mode, "能力获取候选")
        self.assertIn("V1", delivery)
        self.assertTrue(any("离线转运" in item for item in manual))

    def test_restricted_mode_can_still_be_v3_candidate(self) -> None:
        checks = [
            probe.Check("write", "write", "ready", "", ""),
            probe.Check("tool_catalog", "catalog", "ready", "", ""),
            probe.Check("ffprobe", "ffprobe", "ready", "", ""),
            probe.Check("ffmpeg_subtitles", "ffmpeg", "ready", "", ""),
            probe.Check("local_asr", "asr", "partial", "", ""),
            probe.Check("network", "network", "missing", "", ""),
            probe.Check("cutcli", "cutcli", "ready", "", ""),
        ]
        mode, delivery, manual = probe.classify_candidate(checks)
        self.assertEqual(mode, "受限模式候选")
        self.assertIn("V3 候选", delivery)
        self.assertTrue(any("V2" in item for item in manual))

    def test_video_orchestrator_is_optional_and_explicit_directory_is_discovered(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "SKILL.md").write_text("skill", encoding="utf-8")
            self.assertEqual(probe.find_video_use(root), root.resolve())

    def test_report_contains_candidate_not_final_claim(self) -> None:
        checks = [
            probe.Check("write", "授权目录读写", "ready", "ok", "ok"),
            probe.Check("tool_catalog", "工具候选清单", "missing", "none", "V1"),
        ]
        report = probe.render_markdown(checks, Path("task"))
        self.assertIn("候选判定", report)
        self.assertIn("不是最终验收", report)

    def test_network_probe_prefers_system_curl(self) -> None:
        with patch.object(probe.shutil, "which", return_value="/usr/bin/curl"), patch.object(
            probe, "run_command", return_value=(0, "200")
        ):
            result = probe.probe_official_sources(True)
        self.assertEqual(result.status, "ready")
        self.assertIn("HTTP 200", result.evidence)


if __name__ == "__main__":
    unittest.main()
