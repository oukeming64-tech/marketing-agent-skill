#!/usr/bin/env python3
"""Select tool candidates for the current environment without installing them.

The selector reads the public catalog, detects only declared commands/modules/
environment variables, and produces an auditable acquisition or offline-transfer
plan. It never downloads, installs, logs in, uploads data, or spends credits.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any, Iterable


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CATALOG = ROOT / "references" / "tool-candidates.json"


@dataclass
class Detection:
    candidate_id: str
    status: str
    evidence: list[str]


@dataclass
class Route:
    capability: str
    action: str
    candidate_id: str | None
    reason: str
    approval: str


def normalize_system(value: str) -> str:
    lowered = value.strip().lower()
    aliases = {
        "darwin": "macos",
        "mac": "macos",
        "macos": "macos",
        "windows": "windows",
        "win32": "windows",
        "linux": "linux",
    }
    return aliases.get(lowered, lowered)


def normalize_arch(value: str) -> str:
    lowered = value.strip().lower()
    aliases = {
        "aarch64": "arm64",
        "arm64": "arm64",
        "amd64": "x86_64",
        "x86_64": "x86_64",
        "x64": "x86_64",
    }
    return aliases.get(lowered, lowered)


def load_catalog(path: Path = DEFAULT_CATALOG) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "1.0" or not isinstance(data.get("candidates"), list):
        raise ValueError("unsupported or invalid tool catalog")
    return data


def registered_skill_path(name: str) -> Path | None:
    roots: list[Path] = []
    if os.environ.get("CODEX_SKILLS_DIR"):
        roots.append(Path(os.environ["CODEX_SKILLS_DIR"]))
    if os.environ.get("CLAUDE_SKILLS_DIR"):
        roots.append(Path(os.environ["CLAUDE_SKILLS_DIR"]))
    roots.extend([Path.home() / ".codex" / "skills", Path.home() / ".claude" / "skills"])
    for root in roots:
        candidate = root.expanduser() / name / "SKILL.md"
        if candidate.is_file():
            return candidate.resolve()
    return None


def detect_candidate(candidate: dict[str, Any], approved_services: set[str]) -> Detection:
    candidate_id = candidate["id"]
    evidence: list[str] = []

    if candidate.get("kind") == "cloud_service":
        if candidate_id in approved_services:
            return Detection(candidate_id, "configured", ["服务被调用方标记为已批准；仍需运行时认证 / 额度检查"])
        return Detection(candidate_id, "not_configured", ["未列入 --approved-service"])

    commands = candidate.get("detect_commands", [])
    found_commands = [f"{name}={shutil.which(name)}" for name in commands if shutil.which(name)]
    if commands:
        evidence.append("命令：" + ("；".join(found_commands) if found_commands else "未发现"))

    modules = candidate.get("detect_python_modules", [])
    found_modules = [name for name in modules if importlib.util.find_spec(name) is not None]
    if modules:
        evidence.append("Python 模块：" + (", ".join(found_modules) if found_modules else "未发现"))

    env_names = candidate.get("detect_environment_variables", [])
    found_env = [name for name in env_names if os.environ.get(name)]
    if env_names:
        evidence.append("环境变量：" + (", ".join(found_env) if found_env else "未发现"))

    skills = candidate.get("detect_registered_skills", [])
    found_skills = [f"{name}={registered_skill_path(name)}" for name in skills if registered_skill_path(name)]
    if skills:
        evidence.append("注册 Skill：" + ("；".join(found_skills) if found_skills else "未发现"))

    groups: list[tuple[bool, int, int]] = []
    if commands:
        command_policy = candidate.get("detect_command_policy", "any")
        command_ready = len(found_commands) == len(commands) if command_policy == "all" else bool(found_commands)
        groups.append((command_ready, len(found_commands), len(commands)))
    if modules:
        groups.append((len(found_modules) == len(modules), len(found_modules), len(modules)))
    if env_names:
        groups.append((bool(found_env), len(found_env), len(env_names)))
    if skills:
        groups.append((bool(found_skills), len(found_skills), len(skills)))

    if not groups:
        return Detection(candidate_id, "not_detectable", ["清单未声明自动发现方式"])
    if any(ready for ready, _, _ in groups):
        return Detection(candidate_id, "detected", evidence)
    if any(found > 0 for _, found, _ in groups):
        return Detection(candidate_id, "partial", evidence)
    return Detection(candidate_id, "missing", evidence)


def environment_matches(candidate: dict[str, Any], system: str, arch: str) -> bool:
    kind = candidate.get("kind")
    if kind == "cloud_service":
        return True
    if kind == "organization_extension":
        return True
    return system in candidate.get("platforms", []) and arch in candidate.get("architectures", [])


def action_for_candidate(
    candidate: dict[str, Any],
    detection: Detection,
    network: str,
    install: str,
    upload: str,
    paid: str,
    preapproved: set[str],
) -> tuple[str, str, str] | None:
    candidate_id = candidate["id"]
    kind = candidate.get("kind")

    if kind == "cloud_service":
        if detection.status == "configured" and network == "available" and upload == "allowed":
            approval = "需在调用时验证认证、额度与当前素材许可"
            if paid != "allowed":
                return "service_review", "服务已配置，但付费 / 额度仍未明确", "需确认费用"
            return "use_approved_online", "获批在线服务条件满足", approval
        if network == "available" and upload != "forbidden":
            return "service_review", "在线候选可达，但仍缺白名单 / 账号 / 上传或费用确认", "需服务审批"
        return None

    if detection.status == "detected":
        return "verify_installed", "已发现本地候选；短样例通过后复用", "无需新增安装，仍需任务验证"

    acquisition = candidate.get("acquisition", {})
    if not acquisition.get("plan_eligible"):
        if detection.status == "partial":
            return (
                "organization_review",
                "发现部分组织扩展，但公开来源元数据不足",
                "由安装判断人确认既有内部来源；无法核验则不获取",
            )
        return None

    if install == "forbidden":
        return None
    approval = "命中预批准" if candidate_id in preapproved else "执行前需生成下载安装判断卡并确认"
    if network == "available":
        return "download_plan", "系统兼容且官方源已登记；解析版本后可进入获取计划", approval
    if network == "unavailable":
        return "offline_transfer_plan", "当前设备无网；由联网设备从官方源代取并校验", approval
    return "acquisition_review", "网络状态未知；先验证官方源连通与安装政策", approval


ACTION_PRIORITY = {
    "use_approved_online": 0,
    "verify_installed": 1,
    "download_plan": 2,
    "offline_transfer_plan": 3,
    "service_review": 4,
    "acquisition_review": 5,
    "organization_review": 6,
}


CandidateOption = tuple[int, int, dict[str, Any], tuple[str, str, str]]


def select_minimum_candidate_ids(
    options_by_capability: dict[str, list[CandidateOption]],
    candidate_order: list[str],
) -> tuple[str, ...]:
    """Select the smallest candidate set without weakening route priority.

    Each capability first keeps only its best available action priority. Among
    those equally preferred options, the selector solves a deterministic set
    cover: fewest distinct candidates first, then catalog order.
    """

    eligible_by_capability: dict[str, set[str]] = {}
    for capability, options in options_by_capability.items():
        if not options:
            continue
        best_priority = min(option[0] for option in options)
        eligible_by_capability[capability] = {
            option[2]["id"] for option in options if option[0] == best_priority
        }

    if not eligible_by_capability:
        return ()

    relevant_ids = [
        candidate_id
        for candidate_id in candidate_order
        if any(candidate_id in eligible for eligible in eligible_by_capability.values())
    ]
    for size in range(1, len(relevant_ids) + 1):
        for selected in combinations(relevant_ids, size):
            selected_set = set(selected)
            if all(selected_set & eligible for eligible in eligible_by_capability.values()):
                return selected

    raise RuntimeError("unable to cover capabilities with eligible candidates")


def choose_routes(
    catalog: dict[str, Any],
    needs: Iterable[str],
    system: str,
    arch: str,
    network: str,
    install: str,
    upload: str,
    paid: str,
    approved_services: set[str],
    preapproved: set[str],
    detect_installed: bool = True,
) -> tuple[list[Route], list[Detection], dict[str, list[dict[str, str]]]]:
    candidates = catalog["candidates"]
    detections = []
    for candidate in candidates:
        if candidate.get("kind") == "cloud_service" or detect_installed:
            detections.append(detect_candidate(candidate, approved_services))
        else:
            detections.append(
                Detection(candidate["id"], "not_checked", ["目标系统 / 架构与当前主机不同；未使用主机工具作为目标环境证据"])
            )
    by_id = {item.candidate_id: item for item in detections}
    alternatives: dict[str, list[dict[str, str]]] = {}
    requested_capabilities = list(dict.fromkeys(needs))
    options_by_capability: dict[str, list[CandidateOption]] = {}

    for capability in requested_capabilities:
        options: list[CandidateOption] = []
        for index, candidate in enumerate(candidates):
            if capability not in candidate.get("capabilities", []):
                continue
            if not environment_matches(candidate, system, arch):
                continue
            action = action_for_candidate(
                candidate,
                by_id[candidate["id"]],
                network,
                install,
                upload,
                paid,
                preapproved,
            )
            if action:
                options.append((ACTION_PRIORITY[action[0]], index, candidate, action))

        options.sort(key=lambda item: (item[0], item[1]))
        alternatives[capability] = [
            {"candidate_id": item[2]["id"], "action": item[3][0], "reason": item[3][1]}
            for item in options
        ]
        options_by_capability[capability] = options

    selected_ids = set(
        select_minimum_candidate_ids(
            options_by_capability,
            [candidate["id"] for candidate in candidates],
        )
    )
    routes: list[Route] = []
    for capability in requested_capabilities:
        options = options_by_capability[capability]
        if not options:
            routes.append(Route(capability, "manual_handoff", None, "没有当前可执行或可获取的兼容候选", "无需安装；按降级路径接力"))
            continue
        best_priority = options[0][0]
        selected_options = [
            option
            for option in options
            if option[0] == best_priority and option[2]["id"] in selected_ids
        ]
        _, _, candidate, action = selected_options[0]
        routes.append(Route(capability, action[0], candidate["id"], action[1], action[2]))

    return routes, detections, alternatives


def render_markdown(
    catalog: dict[str, Any],
    routes: list[Route],
    detections: list[Detection],
    alternatives: dict[str, list[dict[str, str]]],
    system: str,
    arch: str,
    network: str,
    install: str,
    upload: str,
    paid: str,
) -> str:
    selected_candidates = list(
        dict.fromkeys(route.candidate_id for route in routes if route.candidate_id)
    )
    route_rows = [
        f"| {route.capability} | {route.action} | {route.candidate_id or '-'} | {route.reason} | {route.approval} |"
        for route in routes
    ]
    detected_rows = []
    for item in detections:
        if item.status in {"detected", "partial", "configured"}:
            detected_rows.append(f"| {item.candidate_id} | {item.status} | {'；'.join(item.evidence).replace('|', '/')} |")
    alternative_lines = []
    for capability, items in alternatives.items():
        rendered = "；".join(f"{item['candidate_id']} ({item['action']})" for item in items) or "无"
        alternative_lines.append(f"- `{capability}`：{rendered}")

    return "\n".join(
        [
            "# 工具获取 / 离线转运计划",
            "",
            f"- 生成时间：{datetime.now().astimezone().isoformat(timespec='seconds')}",
            f"- 候选清单版本：{catalog.get('catalog_version')}",
            f"- 系统 / 架构：{system} / {arch}",
            f"- 网络：{network}",
            f"- 安装政策：{install}",
            f"- 外部上传：{upload}",
            f"- 付费 / 额度：{paid}",
            "- 安全边界：本工具只生成计划；未下载、未安装、未登录、未上传、未付费。",
            "- 下载与安装判断卡：待获取候选执行前写入 `edit/download-install-decision-card.md`。",
            f"- 最小候选组合：{', '.join(selected_candidates) if selected_candidates else '无（人工接力）'}",
            "",
            "## 首选路由",
            "",
            "| 能力 | 动作 | 候选 ID | 理由 | 审批状态 |",
            "| --- | --- | --- | --- | --- |",
            *route_rows,
            "",
            "## 已发现候选",
            "",
            "| 候选 ID | 状态 | 证据 |",
            "| --- | --- | --- |",
            *(detected_rows or ["| - | 无已发现候选 | - |"]),
            "",
            "## 可选路径",
            "",
            *alternative_lines,
            "",
            "## 执行前必须补齐",
            "",
            "- [ ] 对每个待获取工具解析并记录确切兼容版本。",
            "- [ ] 重新打开官方项目、下载与许可入口，确认清单未过期。",
            "- [ ] 确认安装范围、管理员权限、所需域名和回滚方式。",
            "- [ ] 官方提供签名 / 哈希时完成验证；未提供时记录这一事实。",
            "- [ ] 读取下载与安装判断 Skill，生成判断卡；没有 IT / 网络部门时由当前设备的有权使用者自行决定。",
            "- [ ] 只执行判断卡中明确同意的动作；安装同意不覆盖登录、付费、上传或发布。",
            "- [ ] 云服务确认白名单、认证、额度、数据上传和保留边界。",
            "- [ ] 当前设备无网时，由获准联网设备代取并校验；目标设备再次核对哈希。",
            "- [ ] 安装 / 开通后重新探测并运行最小真实样例。",
            "",
            "> 候选清单和获取计划都不是授权。判断卡未获得精确决定、安装未完成短测前，不得据此提高交付等级。",
            "",
        ]
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalog", type=Path, default=DEFAULT_CATALOG)
    parser.add_argument("--need", action="append", required=True, help="Required capability; repeat for multiple needs")
    parser.add_argument("--network", choices=("available", "unavailable", "unknown"), default="unknown")
    parser.add_argument("--install", choices=("allowed", "forbidden", "ask"), default="ask")
    parser.add_argument("--upload", choices=("allowed", "forbidden", "ask"), default="ask")
    parser.add_argument("--paid", choices=("allowed", "forbidden", "ask"), default="ask")
    parser.add_argument("--approved-service", action="append", default=[])
    parser.add_argument("--preapproved-candidate", action="append", default=[])
    parser.add_argument("--system", default=platform.system())
    parser.add_argument("--arch", default=platform.machine())
    parser.add_argument("--output", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    catalog = load_catalog(args.catalog.expanduser().resolve())
    known_capabilities = set(catalog.get("capabilities", {}))
    unknown = sorted(set(args.need) - known_capabilities)
    if unknown:
        parser.error(f"unknown capability: {', '.join(unknown)}")

    system = normalize_system(args.system)
    arch = normalize_arch(args.arch)
    host_system = normalize_system(platform.system())
    host_arch = normalize_arch(platform.machine())
    detect_installed = system == host_system and arch == host_arch
    routes, detections, alternatives = choose_routes(
        catalog,
        args.need,
        system,
        arch,
        args.network,
        args.install,
        args.upload,
        args.paid,
        set(args.approved_service),
        set(args.preapproved_candidate),
        detect_installed,
    )

    if args.json:
        selected_candidates = list(
            dict.fromkeys(route.candidate_id for route in routes if route.candidate_id)
        )
        result = json.dumps(
            {
                "catalog_version": catalog.get("catalog_version"),
                "environment": {
                    "system": system,
                    "arch": arch,
                    "network": args.network,
                    "install": args.install,
                    "upload": args.upload,
                    "paid": args.paid,
                    "host_detection": detect_installed,
                },
                "routes": [asdict(route) for route in routes],
                "selected_candidates": selected_candidates,
                "detections": [asdict(item) for item in detections],
                "alternatives": alternatives,
            },
            ensure_ascii=False,
            indent=2,
        )
    else:
        result = render_markdown(
            catalog,
            routes,
            detections,
            alternatives,
            system,
            arch,
            args.network,
            args.install,
            args.upload,
            args.paid,
        )

    if args.output:
        output = args.output.expanduser().resolve()
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(result + ("\n" if not result.endswith("\n") else ""), encoding="utf-8")
        print(output)
    else:
        print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
