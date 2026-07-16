#!/usr/bin/env python3
"""Create a secret-safe, non-mutating video capability report.

The probe never downloads or installs tools, logs in, uploads media, or spends
credits. Network probing is opt-in and only establishes basic official-source
reachability; it never implies service, upload, install, or payment approval.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "references" / "tool-candidates.json"


@dataclass
class Check:
    key: str
    label: str
    status: str
    evidence: str
    impact: str


def run_command(argv: list[str], timeout: int = 8) -> tuple[int, str]:
    try:
        completed = subprocess.run(argv, check=False, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, type(exc).__name__
    output = (completed.stdout or completed.stderr or "").strip()
    return completed.returncode, output


def first_line(text: str) -> str:
    return text.splitlines()[0].strip() if text.strip() else "no output"


def unique_paths(paths: Iterable[Path]) -> list[Path]:
    seen: set[Path] = set()
    result: list[Path] = []
    for path in paths:
        resolved = path.expanduser().resolve()
        if resolved not in seen:
            seen.add(resolved)
            result.append(resolved)
    return result


def find_video_use(explicit: Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("VIDEO_USE_DIR"):
        candidates.append(Path(os.environ["VIDEO_USE_DIR"]))
    candidates.extend(
        [
            ROOT / "bundled" / "skills" / "video-use",
            Path.home() / ".codex" / "skills" / "video-use",
            Path.home() / ".claude" / "skills" / "video-use",
        ]
    )
    for candidate in unique_paths(candidates):
        if (candidate / "SKILL.md").is_file():
            return candidate
    return None


def check_write(workdir: Path) -> Check:
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.NamedTemporaryFile(dir=workdir, prefix=".video-probe-", delete=True):
            pass
    except OSError as exc:
        return Check("write", "授权目录读写", "missing", type(exc).__name__, "不能执行文件任务")
    return Check("write", "授权目录读写", "ready", "临时文件创建与删除成功", "可写任务产物")


def check_catalog(path: Path = CATALOG) -> Check:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return Check("tool_catalog", "工具候选清单", "missing", type(exc).__name__, "只能使用已安装能力或人工接力")
    candidates = data.get("candidates")
    if data.get("schema_version") != "1.0" or not isinstance(candidates, list) or not candidates:
        return Check("tool_catalog", "工具候选清单", "missing", "结构或版本无效", "不能自动形成获取计划")
    return Check(
        "tool_catalog",
        "工具候选清单",
        "ready",
        f"版本 {data.get('catalog_version')}；{len(candidates)} 个候选；仅元数据",
        "可按环境生成获取 / 离线转运计划",
    )


def check_video_orchestrator(explicit: Path | None) -> tuple[Check, Path | None]:
    path = find_video_use(explicit)
    if not path:
        return Check("video_orchestrator", "专业视频总控扩展", "missing", "未发现组织扩展", "可选其他已验证工具，不直接判 V1"), None
    return Check("video_orchestrator", "专业视频总控扩展", "partial", f"发现 Skill：{path}；仍需其自身诊断", "通过诊断后可优先复用"), path


def check_ffmpeg() -> list[Check]:
    checks: list[Check] = []
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        code, output = run_command([ffprobe, "-version"])
        checks.append(Check("ffprobe", "ffprobe", "ready" if code == 0 else "partial", first_line(output), "可探测媒体"))
    else:
        checks.append(Check("ffprobe", "ffprobe", "missing", "命令不存在", "需等价媒体探测候选或 V1"))

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        checks.append(Check("ffmpeg_subtitles", "FFmpeg 字幕 / 渲染", "missing", "命令不存在", "需等价渲染候选或 V1"))
        return checks
    code, output = run_command([ffmpeg, "-hide_banner", "-filters"])
    has_subtitles = code == 0 and " subtitles " in output
    checks.append(
        Check(
            "ffmpeg_subtitles",
            "FFmpeg 字幕 / 渲染",
            "ready" if has_subtitles else "partial",
            "subtitles/libass 滤镜存在" if has_subtitles else "FFmpeg 存在但未发现 subtitles 滤镜",
            "可烧录字幕" if has_subtitles else "可尝试渲染，但字幕需替代路径",
        )
    )
    return checks


def check_local_asr() -> Check:
    modules = {
        name: importlib.util.find_spec(name) is not None
        for name in ("funasr", "torch", "modelscope")
    }
    if all(modules.values()):
        return Check("local_asr", "本地转写", "partial", f"FunASR 依赖：{modules}；仍需模型与短样例", "短样例通过后可本地转写")
    whisper = shutil.which("whisper-cli")
    if whisper:
        code, output = run_command([whisper, "--help"], timeout=15)
        return Check("local_asr", "本地转写", "partial", f"whisper.cpp：{first_line(output)}；仍需模型与短样例", "短样例通过后可本地转写")
    return Check("local_asr", "本地转写", "missing", f"FunASR 依赖：{modules}；未发现 whisper-cli", "使用获批云转写、获取候选或人工时间码")


def check_command(name: str, label: str, impact: str, version_args: list[str] | None = None) -> Check:
    path = shutil.which(name)
    if not path:
        return Check(name, label, "missing", "命令不存在", impact)
    if version_args is None:
        return Check(name, label, "partial", f"命令存在：{path}；认证 / 功能未检查", impact)
    code, output = run_command([path, *version_args])
    return Check(name, label, "ready" if code == 0 else "partial", first_line(output), impact)


def find_registered_skill(name: str) -> Path | None:
    for base in (Path.home() / ".codex" / "skills", Path.home() / ".claude" / "skills"):
        path = base / name / "SKILL.md"
        if path.is_file():
            return path
    return None


def check_skill(name: str, label: str) -> Check:
    path = find_registered_skill(name)
    if path:
        return Check(name, label, "partial", f"Skill 存在：{path}；运行时未验证", "仅在对应镜头按需使用")
    return Check(name, label, "missing", "未找到注册 Skill", "选择等价候选或降级")


def check_package_managers() -> Check:
    managers = [name for name in ("brew", "apt-get", "dnf", "yum", "pacman", "winget", "choco") if shutil.which(name)]
    if not managers:
        return Check("package_managers", "受信任包管理器", "missing", "未发现常见包管理器", "仍可用官方安装器；是否允许安装另行确认")
    return Check("package_managers", "受信任包管理器", "partial", ", ".join(managers), "只证明命令存在，不证明安装权限")


def probe_official_sources(enabled: bool) -> Check:
    if not enabled:
        return Check("network", "官方源基础连通", "not_checked", "未启用 --probe-network", "不据此判断在线能力")
    url = "https://ffmpeg.org/"
    curl = shutil.which("curl")
    if curl:
        code, output = run_command([curl, "-L", "-I", "--max-time", "5", "-s", "-o", "/dev/null", "-w", "%{http_code}", url])
        try:
            status_code = int(output.strip())
        except ValueError:
            status_code = 0
        if code == 0 and 200 <= status_code < 500:
            return Check("network", "官方源基础连通", "ready", f"ffmpeg.org HTTP {status_code}", "只证明单一官方源只读连通")
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "marketing-agent-probe/0.4"})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            status_code = response.status
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        return Check("network", "官方源基础连通", "missing", type(exc).__name__, "按无网 / 受限路径处理")
    return Check("network", "官方源基础连通", "ready" if status_code < 500 else "missing", f"ffmpeg.org HTTP {status_code}", "获取每个候选前仍要验证对应官方源")


def classify_candidate(checks: list[Check]) -> tuple[str, str, list[str]]:
    by_key = {check.key: check for check in checks}
    missing_contract = [
        key
        for key in ("write", "tool_catalog")
        if by_key.get(key, Check(key, key, "missing", "", "")).status == "missing"
    ]
    manual = ["用真实短样例验证转写 / 渲染", "用真实输出完成视觉和声音检查"]
    if missing_contract:
        return "最低模式候选", "V1 前期包", [f"基础合同缺失：{', '.join(missing_contract)}", *manual]

    missing_media = [
        key
        for key in ("ffprobe", "ffmpeg_subtitles")
        if by_key.get(key, Check(key, key, "missing", "", "")).status == "missing"
    ]
    if missing_media:
        return (
            "能力获取候选",
            "获取并重测前最多 V1",
            [
                f"本地媒体链缺失：{', '.join(missing_media)}",
                "按任务能力运行 tool_candidate_selector.py；有网时形成官方获取计划，无网时形成离线转运计划",
                *manual,
            ],
        )

    has_asr = by_key.get("local_asr") and by_key["local_asr"].status in {"ready", "partial"}
    network_ready = by_key.get("network") and by_key["network"].status == "ready"
    mode = "完整模式候选" if network_ready else "受限模式候选"
    delivery = "V3 候选（需完成真实预览）" if has_asr else "V1；补齐获批转写或人工时间码后再升级"
    if by_key.get("cutcli") and by_key["cutcli"].status == "ready":
        manual.append("在目标编辑器中打开并检查草稿后，才可确认 V2")
    if not network_ready:
        manual.append("在线服务未证明；不得上传、付费或发布")
    return mode, delivery, manual


def render_markdown(checks: list[Check], workdir: Path) -> str:
    mode, delivery, manual = classify_candidate(checks)
    rows = [
        f"| {check.label} | {check.status} | {check.evidence.replace('|', '/')} | {check.impact.replace('|', '/')} |"
        for check in checks
    ]
    return "\n".join(
        [
            "# 本机视频能力报告",
            "",
            f"- 检测时间：{datetime.now().astimezone().isoformat(timespec='seconds')}",
            f"- 系统：{platform.system()} {platform.release()} ({platform.machine()})",
            f"- 授权工作目录：{workdir}",
            "- 安全边界：未下载、未安装、未登录、未上传、未付费；网络仅在显式启用时探测。",
            "",
            "| 能力 | 状态 | 实测证据 | 本任务影响 |",
            "| --- | --- | --- | --- |",
            *rows,
            "",
            "## 候选判定",
            "",
            f"- 运行模式：**{mode}**",
            f"- 最高交付候选：**{delivery}**",
            "- 该判定不是最终验收；真实样例与预览完成后才能升级交付等级。",
            "",
            "## 尚需验证",
            "",
            *(f"- [ ] {item}" for item in manual),
            "",
        ]
    )


def collect_checks(workdir: Path, explicit_video_use: Path | None, network: bool) -> list[Check]:
    checks: list[Check] = [check_write(workdir), check_catalog()]
    orchestrator_check, _ = check_video_orchestrator(explicit_video_use)
    checks.append(orchestrator_check)
    checks.extend(check_ffmpeg())
    checks.append(check_local_asr())
    checks.extend(
        [
            check_command("cutcli", "可编辑草稿适配器", "缺失时交 EDL / SRT / 素材包", ["--version"]),
            check_command("node", "Node.js", "缺失时不使用 Node 动效", ["--version"]),
            check_skill("hyperframes", "HyperFrames Skill"),
            check_skill("media-use", "media-use Skill"),
            check_package_managers(),
            probe_official_sources(network),
            Check("visual_preview", "真实视觉预览", "not_checked", "必须由当前平台实际打开输出验证", "未检查前不能确认 V3"),
        ]
    )
    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workdir", type=Path, required=True, help="Authorized task directory used for a temporary write check")
    parser.add_argument("--output", type=Path, help="Markdown report path; stdout when omitted")
    parser.add_argument("--video-use-dir", type=Path, help="Optional organization video orchestrator directory")
    parser.add_argument("--probe-network", action="store_true", help="Perform a short read-only official-source connectivity check")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON instead of Markdown")
    args = parser.parse_args()

    workdir = args.workdir.expanduser().resolve()
    checks = collect_checks(workdir, args.video_use_dir, args.probe_network)
    mode, delivery, manual = classify_candidate(checks)
    if args.json:
        result = json.dumps(
            {"mode": mode, "delivery": delivery, "manual_checks": manual, "checks": [asdict(check) for check in checks]},
            ensure_ascii=False,
            indent=2,
        )
    else:
        result = render_markdown(checks, workdir)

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
