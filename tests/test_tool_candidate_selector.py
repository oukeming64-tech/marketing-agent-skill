from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


SELECTOR_PATH = Path(__file__).resolve().parent.parent / "helpers" / "tool_candidate_selector.py"
SPEC = importlib.util.spec_from_file_location("tool_candidate_selector", SELECTOR_PATH)
assert SPEC and SPEC.loader
selector = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = selector
SPEC.loader.exec_module(selector)


class ToolCandidateSelectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = selector.load_catalog()

    def choose(
        self,
        needs: list[str],
        *,
        network: str,
        install: str,
        upload: str = "forbidden",
        paid: str = "forbidden",
        approved_services: set[str] | None = None,
        preapproved: set[str] | None = None,
    ):
        with patch.object(selector.shutil, "which", return_value=None), patch.object(
            selector.importlib.util, "find_spec", return_value=None
        ), patch.object(selector, "registered_skill_path", return_value=None):
            return selector.choose_routes(
                self.catalog,
                needs,
                "macos",
                "arm64",
                network,
                install,
                upload,
                paid,
                approved_services or set(),
                preapproved or set(),
            )

    def test_online_installable_environment_plans_official_acquisition(self) -> None:
        routes, _, _ = self.choose(["media_probe"], network="available", install="allowed")
        self.assertEqual(routes[0].action, "download_plan")
        self.assertEqual(routes[0].candidate_id, "ffmpeg")
        self.assertIn("下载安装判断卡", routes[0].approval)

    def test_offline_environment_outputs_transfer_plan_not_download(self) -> None:
        routes, _, _ = self.choose(["media_probe"], network="unavailable", install="ask")
        self.assertEqual(routes[0].action, "offline_transfer_plan")
        self.assertNotIn("download", routes[0].action)

    def test_install_forbidden_routes_to_manual_handoff(self) -> None:
        routes, _, _ = self.choose(["media_probe"], network="unavailable", install="forbidden")
        self.assertEqual(routes[0].action, "manual_handoff")

    def test_approved_online_service_wins_when_all_gates_pass(self) -> None:
        routes, _, _ = self.choose(
            ["transcription"],
            network="available",
            install="forbidden",
            upload="allowed",
            paid="allowed",
            approved_services={"elevenlabs-stt"},
        )
        self.assertEqual(routes[0].action, "use_approved_online")
        self.assertEqual(routes[0].candidate_id, "elevenlabs-stt")

    def test_cloud_service_is_not_usable_without_upload_permission(self) -> None:
        routes, _, _ = self.choose(
            ["cloud_transcription"],
            network="available",
            install="forbidden",
            upload="forbidden",
            paid="allowed",
            approved_services={"elevenlabs-stt"},
        )
        self.assertEqual(routes[0].action, "manual_handoff")

    def test_organization_extension_is_not_auto_acquired(self) -> None:
        routes, _, alternatives = self.choose(["timeline_edit"], network="available", install="allowed")
        self.assertIn(routes[0].candidate_id, {"kdenlive", "shotcut"})
        organization_actions = [
            item
            for item in alternatives["timeline_edit"]
            if item["candidate_id"].startswith("organization-")
        ]
        self.assertEqual(organization_actions, [])

    def test_normalizes_common_platform_names(self) -> None:
        self.assertEqual(selector.normalize_system("Darwin"), "macos")
        self.assertEqual(selector.normalize_arch("aarch64"), "arm64")
        self.assertEqual(selector.normalize_arch("AMD64"), "x86_64")

    def test_remote_target_does_not_reuse_host_tools(self) -> None:
        with patch.object(selector.shutil, "which", return_value="/host/tool"):
            routes, detections, _ = selector.choose_routes(
                self.catalog,
                ["video_render"],
                "windows",
                "x86_64",
                "unavailable",
                "ask",
                "forbidden",
                "forbidden",
                set(),
                set(),
                False,
            )
        self.assertEqual(routes[0].action, "offline_transfer_plan")
        self.assertTrue(all(item.status == "not_checked" for item in detections if item.candidate_id == "ffmpeg"))

    def test_minimizes_distinct_candidates_across_capabilities(self) -> None:
        with patch.object(selector.shutil, "which", return_value=None), patch.object(
            selector.importlib.util, "find_spec", return_value=None
        ), patch.object(selector, "registered_skill_path", return_value=None):
            routes, _, _ = selector.choose_routes(
                self.catalog,
                ["video_render", "timeline_edit"],
                "windows",
                "x86_64",
                "available",
                "allowed",
                "forbidden",
                "forbidden",
                set(),
                set(),
                False,
            )

        self.assertEqual([route.candidate_id for route in routes], ["kdenlive", "kdenlive"])

    def test_minimum_set_does_not_weaken_action_priority(self) -> None:
        def installed_ffmpeg_only(command: str) -> str | None:
            return f"/usr/bin/{command}" if command in {"ffmpeg", "ffprobe"} else None

        with patch.object(selector.shutil, "which", side_effect=installed_ffmpeg_only), patch.object(
            selector.importlib.util, "find_spec", return_value=None
        ), patch.object(selector, "registered_skill_path", return_value=None):
            routes, _, _ = selector.choose_routes(
                self.catalog,
                ["video_render", "timeline_edit"],
                "macos",
                "arm64",
                "available",
                "allowed",
                "forbidden",
                "forbidden",
                set(),
                set(),
            )

        self.assertEqual(routes[0].candidate_id, "ffmpeg")
        self.assertEqual(routes[0].action, "verify_installed")
        self.assertEqual(routes[1].candidate_id, "kdenlive")
        self.assertEqual(routes[1].action, "download_plan")

    def test_rendered_plan_routes_no_it_environment_to_decision_card(self) -> None:
        routes, detections, alternatives = self.choose(
            ["media_probe"],
            network="available",
            install="ask",
        )
        rendered = selector.render_markdown(
            self.catalog,
            routes,
            detections,
            alternatives,
            "macos",
            "arm64",
            "available",
            "ask",
            "forbidden",
            "forbidden",
        )
        self.assertIn("edit/download-install-decision-card.md", rendered)
        self.assertIn("没有 IT / 网络部门时由当前设备的有权使用者自行决定", rendered)
        self.assertIn("安装同意不覆盖登录、付费、上传或发布", rendered)


if __name__ == "__main__":
    unittest.main()
