#!/usr/bin/env python3
"""Validate the portable, open-source marketing-agent skill."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent

WORKFLOW_EVOLUTION_MODULES = [
    "helpers/workflow_evolution_lib/__init__.py",
    "helpers/workflow_evolution_lib/acceptance.py",
    "helpers/workflow_evolution_lib/cli.py",
    "helpers/workflow_evolution_lib/core.py",
    "helpers/workflow_evolution_lib/experiments.py",
    "helpers/workflow_evolution_lib/integrity.py",
    "helpers/workflow_evolution_lib/query.py",
]

REQUIRED_FILES = [
    "README.md",
    "SKILL.md",
    "VERSION",
    "LICENSE",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CHANGELOG.md",
    ".gitignore",
    ".github/workflows/validate.yml",
    "rules/operating-boundary.md",
    "rules/company-facts.md",
    "rules/approval-policy.md",
    "skills/copywriting/SKILL.md",
    "skills/brand-voice-builder/SKILL.md",
    "skills/video-promo/SKILL.md",
    "skills/image-creation/SKILL.md",
    "skills/download-install-decision/SKILL.md",
    "skills/workflow-evolution/SKILL.md",
    "references/writing-quality-contract.md",
    "references/brand-voice-contract.md",
    "references/published-source-discovery.md",
    "references/video-tool-routing.md",
    "references/tool-candidates.md",
    "references/tool-candidates.json",
    "references/image-prompt-contract.md",
    "references/workflow-evolution-contract.md",
    "fallback/capability-matrix.md",
    "fallback/degraded-workflows.md",
    "fallback/manual-handoff.md",
    "fallback/image-capability-matrix.md",
    "fallback/image-degraded-workflows.md",
    "fallback/writing-degraded-workflows.md",
    "fallback/evolution-degraded-workflows.md",
    "bundled/manifest.md",
    "bundled/templates/video-brief.md",
    "bundled/templates/storyboard.md",
    "bundled/templates/capability-report.md",
    "bundled/templates/environment-report.md",
    "bundled/templates/tool-acquisition-plan.md",
    "bundled/templates/download-install-decision-card.md",
    "bundled/templates/editor-handoff.md",
    "bundled/templates/image-brief.md",
    "bundled/templates/image-prompt-record.md",
    "bundled/templates/image-review.md",
    "bundled/templates/article-source-index.md",
    "bundled/templates/company-voice-profile.md",
    "bundled/templates/leader-style-overlay.md",
    "bundled/templates/copy-brief.md",
    "bundled/templates/copy-review.md",
    "bundled/templates/evolution-candidate.md",
    "bundled/templates/evolution-experiment.md",
    "bundled/templates/evolution-evaluation.md",
    "bundled/templates/evolution-upgrade-proposal.md",
    "bundled/templates/evolution-version-record.md",
    "helpers/video_capability_probe.py",
    "helpers/tool_candidate_selector.py",
    "helpers/image_metadata_probe.py",
    "helpers/writing_corpus_probe.py",
    "helpers/writing_source_locator.py",
    "helpers/workflow_evolution.py",
    "helpers/workflow_evolution_lib/__init__.py",
    "helpers/workflow_evolution_lib/acceptance.py",
    "helpers/workflow_evolution_lib/cli.py",
    "helpers/workflow_evolution_lib/core.py",
    "helpers/workflow_evolution_lib/experiments.py",
    "helpers/workflow_evolution_lib/integrity.py",
    "helpers/workflow_evolution_lib/query.py",
    "scripts/build_package.py",
    "tests/test_capability_probe.py",
    "tests/test_build_package.py",
    "tests/test_tool_candidate_selector.py",
    "tests/test_image_metadata_probe.py",
    "tests/test_writing_corpus_probe.py",
    "tests/test_writing_source_locator.py",
    "tests/test_workflow_evolution.py",
    "tests/test_workflow_evolution_structure.py",
    "tests/brand-voice-cases.md",
    "tests/copywriting-cases.md",
    "tests/video-cases.md",
    "tests/video-routing-comparison.md",
    "tests/image-cases.md",
    "tests/operating-boundary-cases.md",
    "tests/download-install-decision-cases.md",
    "tests/workflow-evolution-cases.md",
    "tests/workflow-evolution-comparison.md",
    "adapters/qclaw/README.md",
    "adapters/workbuddy/README.md",
]

OBSOLETE_PATHS = [
    "bundled/video-runtime",
    "helpers/validate_video_runtime_bundle.py",
    "tests/test_video_runtime_bundle.py",
]

TOP_LEVEL_REQUIRED_TERMS = [
    "市场部人员负责业务输入和业务判断",
    "项目知识入口路由",
    "Obsidian 与 ima",
    "国内个人版 WorkBuddy",
    "先侦测当前环境",
    "获批在线能力优先",
    "按候选清单择优获取",
    "无网时生成代取清单",
    "skills/download-install-decision/SKILL.md",
    "edit/download-install-decision-card.md",
    "安装判断人",
    "候选清单只是公开、可审计的选择范围",
    "宣传网页：当前不在本 Agent 范围",
    "edit/tool-acquisition-plan.md",
    "融合式工作流进化",
    "候选不得静默改写主干",
]

WORKBUDDY_KNOWLEDGE_ENTRY_REQUIRED_TERMS = [
    "个人版项目知识入口",
    "Obsidian Vault",
    "ima 知识库",
    "当前事实源",
    "政府联系人",
    "marketing-agent-evolution/",
]

BOUNDARY_REQUIRED_TERMS = [
    "先侦测、后承诺",
    "不需要先选择模型、软件、Skill、插件或安装方法",
    "只侦测本次任务需要的能力",
    "从候选清单选择新工具",
    "无外网时怎么做",
    "环境明确不允许安装时怎么做",
    "清单出现工具不等于授权",
    "下载与安装判断卡",
    "没有 IT / 网络部门时",
    "安装判断人",
    "最终发布确认",
    "组织工作流进化边界",
    "current.json",
]

VIDEO_REQUIRED_TERMS = [
    "已有素材",
    "从零制作",
    "候选清单择优获取",
    "离线转运计划",
    "V3 成片级",
    "V2 草稿级",
    "V1 前期包级",
    "宣传方向",
    "候选清单不会自动授予安装、上传、付费或发布权限",
]

COPYWRITING_REQUIRED_TERMS = ["事实底账", "去 AI 味", "W3 审核稿级", "W2 候选稿级", "W1 结构稿级", "不编造"]
BRAND_VOICE_REQUIRED_TERMS = ["发布过不等于领导喜欢", "训练集", "保留集", "公司声音", "领导偏好叠加层", "A/B 验证"]
IMAGE_REQUIRED_TERMS = ["元数据", "最终提交提示词", "参考图角色", "I3 成图级", "I2 候选图级", "I1 提示词包级"]
DOWNLOAD_INSTALL_DECISION_REQUIRED_TERMS = [
    "当前执行员工",
    "安装判断人",
    "可自行决定",
    "谨慎确认",
    "停止",
    "edit/download-install-decision-card.md",
    "登录、付费、上传和发布",
    "已失效",
    "smoke test",
    "政府联系人",
]
DOWNLOAD_INSTALL_DECISION_CASE_REQUIRED_TERMS = [
    "无 IT 的官方应用安装",
    "安装同意与账号动作分离",
    "管理员权限与后台服务",
    "来源或版本变化",
    "安全底线",
    "无网代取",
    "员工拒绝安装",
    "安装完成但能力未跑通",
    "政府业务资料",
]
WORKFLOW_EVOLUTION_REQUIRED_TERMS = [
    "可移植的组织流程记忆",
    "不得静默覆盖正式 Skill",
    "同题 A/B",
    "未见任务",
    "独立评审",
    "current.json",
    "已接受版本",
    "回滚",
    "完整证据哈希链",
    "resolve-task",
    "cross-cutting",
    "基础包升级后",
    "共享写锁",
    "observed-count",
    "pointer-events",
    "批准事件",
    "符号链接",
]

FORBIDDEN_BINARY_SUFFIXES = {
    ".mp4", ".mov", ".avi", ".mkv", ".zip", ".tar", ".gz", ".7z", ".dmg", ".pkg",
    ".exe", ".msi", ".whl", ".bin", ".pt", ".pth", ".onnx", ".safetensors", ".model",
}


def check_frontmatter(path: Path, errors: list[str]) -> None:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        errors.append(f"missing YAML frontmatter: {path.relative_to(ROOT)}")
        return
    end = text.find("\n---\n", 4)
    if end == -1:
        errors.append(f"unterminated YAML frontmatter: {path.relative_to(ROOT)}")
        return
    frontmatter = text[4:end]
    for key in ("name:", "description:"):
        if key not in frontmatter:
            errors.append(f"frontmatter missing {key} {path.relative_to(ROOT)}")


def check_required_terms(path: Path, terms: list[str], label: str, errors: list[str]) -> None:
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8")
    for term in terms:
        if term not in text:
            errors.append(f"{label} missing required contract: {term}")


def check_relative_links(errors: list[str]) -> None:
    link_pattern = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    for doc in ROOT.rglob("*.md"):
        text = doc.read_text(encoding="utf-8")
        for target in link_pattern.findall(text):
            clean = target.strip().strip("<>").split("#", 1)[0]
            if not clean or clean.startswith(("http://", "https://", "mailto:")):
                continue
            resolved = (doc.parent / clean).resolve()
            if not resolved.exists():
                errors.append(f"broken relative link in {doc.relative_to(ROOT)}: {target}")


def check_catalog(errors: list[str]) -> None:
    path = ROOT / "references/tool-candidates.json"
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"invalid tool catalog: {type(exc).__name__}")
        return
    if data.get("schema_version") != "1.0":
        errors.append("tool catalog schema_version must be 1.0")
    if data.get("selection_policy", {}).get("catalog_entry_is_install_approval") is not False:
        errors.append("catalog must explicitly deny install approval")
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        errors.append("tool catalog candidates must be a non-empty list")
        return
    ids: set[str] = set()
    known_capabilities = set(data.get("capabilities", {}))
    for candidate in candidates:
        candidate_id = candidate.get("id")
        if not isinstance(candidate_id, str) or not candidate_id:
            errors.append("catalog candidate missing id")
            continue
        if candidate_id in ids:
            errors.append(f"duplicate catalog candidate id: {candidate_id}")
        ids.add(candidate_id)
        unknown = set(candidate.get("capabilities", [])) - known_capabilities
        if unknown:
            errors.append(f"candidate {candidate_id} uses unknown capabilities: {sorted(unknown)}")
        source_status = candidate.get("official_source_status")
        acquisition = candidate.get("acquisition", {})
        if source_status == "verified":
            for field in ("official_project_url", "official_download_url", "license_url"):
                value = candidate.get(field)
                if not isinstance(value, str) or not value.startswith("https://"):
                    errors.append(f"verified candidate {candidate_id} missing HTTPS {field}")
        if source_status == "organization_source_required" and acquisition.get("plan_eligible") is not False:
            errors.append(f"organization candidate {candidate_id} must not be plan eligible")
        if acquisition.get("plan_eligible") is True and source_status != "verified":
            errors.append(f"plan-eligible candidate {candidate_id} must have verified source status")


def check_open_source_safety(errors: list[str]) -> None:
    for path in ROOT.rglob("*"):
        if path.is_symlink():
            errors.append(f"symlink not allowed in portable package: {path.relative_to(ROOT)}")
        if path.is_file() and path.suffix.lower() in FORBIDDEN_BINARY_SUFFIXES:
            errors.append(f"third-party or binary artifact found: {path.relative_to(ROOT)}")

    text_paths = [
        path
        for pattern in ("*.md", "*.py", "*.json", "*.yml")
        for path in ROOT.rglob(pattern)
        if "tests" not in path.relative_to(ROOT).parts and path.name != "CHANGELOG.md"
    ]
    all_text = "\n".join(path.read_text(encoding="utf-8") for path in text_paths)
    for absolute_prefix in ("/Users/", "/home/", "C:\\Users\\"):
        if absolute_prefix in all_text:
            errors.append(f"non-portable absolute path found: {absolute_prefix}")
    for forbidden in ("bundled/video-runtime", "validate_video_runtime_bundle.py", "随包离线视频运行时"):
        if forbidden in all_text:
            errors.append(f"obsolete bundled-runtime contract found: {forbidden}")


def check_workflow_evolution_structure(errors: list[str]) -> None:
    facade = ROOT / "helpers/workflow_evolution.py"
    if facade.is_file():
        facade_lines = facade.read_text(encoding="utf-8").splitlines()
        if len(facade_lines) > 40:
            errors.append(f"workflow evolution compatibility entry exceeds 40 lines: {len(facade_lines)}")
        if any(line.startswith("def ") for line in facade_lines):
            errors.append("workflow evolution compatibility entry must not own implementation functions")
    for relative in WORKFLOW_EVOLUTION_MODULES:
        path = ROOT / relative
        if not path.is_file():
            continue
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        if line_count > 450:
            errors.append(f"workflow evolution module exceeds 450 lines and must be split: {relative} ({line_count})")


def main() -> int:
    errors: list[str] = []
    for relative in REQUIRED_FILES:
        if not (ROOT / relative).is_file():
            errors.append(f"missing required file: {relative}")
    for relative in OBSOLETE_PATHS:
        if (ROOT / relative).exists():
            errors.append(f"obsolete path must be removed: {relative}")

    for relative in (
        "SKILL.md",
        "skills/copywriting/SKILL.md",
        "skills/brand-voice-builder/SKILL.md",
        "skills/video-promo/SKILL.md",
        "skills/image-creation/SKILL.md",
        "skills/download-install-decision/SKILL.md",
        "skills/workflow-evolution/SKILL.md",
    ):
        path = ROOT / relative
        if path.is_file():
            check_frontmatter(path, errors)

    check_required_terms(ROOT / "SKILL.md", TOP_LEVEL_REQUIRED_TERMS, "top-level skill", errors)
    check_required_terms(ROOT / "rules/operating-boundary.md", BOUNDARY_REQUIRED_TERMS, "operating boundary", errors)
    check_required_terms(ROOT / "skills/copywriting/SKILL.md", COPYWRITING_REQUIRED_TERMS, "copywriting skill", errors)
    check_required_terms(ROOT / "skills/brand-voice-builder/SKILL.md", BRAND_VOICE_REQUIRED_TERMS, "brand voice skill", errors)
    check_required_terms(ROOT / "skills/video-promo/SKILL.md", VIDEO_REQUIRED_TERMS, "video skill", errors)
    check_required_terms(ROOT / "skills/image-creation/SKILL.md", IMAGE_REQUIRED_TERMS, "image skill", errors)
    check_required_terms(
        ROOT / "skills/download-install-decision/SKILL.md",
        DOWNLOAD_INSTALL_DECISION_REQUIRED_TERMS,
        "download and install decision skill",
        errors,
    )
    check_required_terms(
        ROOT / "tests/download-install-decision-cases.md",
        DOWNLOAD_INSTALL_DECISION_CASE_REQUIRED_TERMS,
        "download and install decision cases",
        errors,
    )
    check_required_terms(
        ROOT / "skills/workflow-evolution/SKILL.md",
        WORKFLOW_EVOLUTION_REQUIRED_TERMS,
        "workflow evolution skill",
        errors,
    )
    check_required_terms(
        ROOT / "adapters/workbuddy/README.md",
        WORKBUDDY_KNOWLEDGE_ENTRY_REQUIRED_TERMS,
        "WorkBuddy knowledge entry adapter",
        errors,
    )

    top_level = ROOT / "SKILL.md"
    if top_level.is_file() and "### 网页请求" in top_level.read_text(encoding="utf-8"):
        errors.append("promotional webpage route must remain outside the current skill")
    boundary = ROOT / "rules/operating-boundary.md"
    if boundary.is_file() and "| 宣传网页 |" in boundary.read_text(encoding="utf-8"):
        errors.append("promotional webpage must not be part of the input contract")

    version_path = ROOT / "VERSION"
    if version_path.is_file() and version_path.read_text(encoding="utf-8").strip() != "0.6.1":
        errors.append("VERSION must be 0.6.1")
    license_path = ROOT / "LICENSE"
    if license_path.is_file() and "Apache License" not in license_path.read_text(encoding="utf-8"):
        errors.append("LICENSE must contain Apache License 2.0 text")

    check_catalog(errors)
    check_relative_links(errors)
    check_open_source_safety(errors)
    check_workflow_evolution_structure(errors)

    if errors:
        print("marketing-agent validation FAILED")
        for error in errors:
            print(f"- {error}")
        return 1

    md_count = sum(1 for _ in ROOT.rglob("*.md"))
    print("marketing-agent validation OK")
    print(f"- required files: {len(REQUIRED_FILES)}/{len(REQUIRED_FILES)}")
    print(f"- markdown files checked: {md_count}")
    print("- environment-first and capability-first routing: OK")
    print("- optional Obsidian and ima project knowledge entry routing: OK")
    print("- no-IT download and install decision-card routing: OK")
    print("- official-source catalog and approval separation: OK")
    print("- online, installed, acquisition, offline-transfer, and handoff paths: OK")
    print("- gated workflow evolution, inheritance, integrity, and rollback contracts: OK")
    print("- workflow evolution module boundaries: OK")
    print("- bundled third-party binaries and portable paths: absent")
    print("- relative links and open-source surface: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
