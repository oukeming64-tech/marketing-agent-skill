"""Read-only workspace verification and deterministic overlay resolution."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .core import (
    DOMAINS,
    SCHEMA_VERSION,
    WORKSPACE_PURPOSE,
    EvolutionError,
    clean_text,
    read_json,
    resolve_record_path,
    sha256_bytes,
    validated_identifier,
    workspace_layout_errors,
    workspace_path,
)
from .integrity import verify_accepted_chain, verify_pointer_event_chain


def verify_workspace(value: Path | str, *, base_skill_version: str | None = None) -> dict[str, Any]:
    workspace = workspace_path(value)
    errors = workspace_layout_errors(workspace)
    if errors:
        return {
            "ok": False,
            "errors": errors,
            "workspace": str(workspace),
            "base_skill_version": base_skill_version,
        }
    try:
        metadata = read_json(workspace / "workspace.json")
        current = read_json(workspace / "current.json")
    except EvolutionError as exc:
        return {"ok": False, "errors": [str(exc)], "workspace": str(workspace)}
    if metadata.get("schema_version") != SCHEMA_VERSION:
        errors.append("workspace schema version mismatch")
    if metadata.get("purpose") != WORKSPACE_PURPOSE:
        errors.append("workspace purpose mismatch")
    if current.get("schema_version") != SCHEMA_VERSION:
        errors.append("current pointer schema version mismatch")

    accepted = current.get("accepted", {})
    if not isinstance(accepted, dict):
        errors.append("current accepted map must be an object")
        accepted = {}
    errors.extend(verify_pointer_event_chain(workspace, current))
    for domain, pointer in accepted.items():
        try:
            if domain not in DOMAINS:
                errors.append(f"current pointer uses unsupported domain: {domain}")
                continue
            if not isinstance(pointer, dict):
                errors.append(f"{domain}: accepted pointer must be an object")
                continue
            version_id = validated_identifier(str(pointer.get("version_id", "")), "version")
            expected_manifest = f"versions/{version_id}/manifest.json"
            expected_artifact = f"versions/{version_id}/workflow.md"
            if pointer.get("manifest") != expected_manifest:
                errors.append(f"{domain}: accepted manifest path is not canonical")
                continue
            if pointer.get("artifact") != expected_artifact:
                errors.append(f"{domain}: accepted artifact path is not canonical")
                continue
            manifest_path = resolve_record_path(workspace, expected_manifest)
            artifact_path = resolve_record_path(workspace, expected_artifact)
            if not manifest_path.is_file():
                errors.append(f"{domain}: accepted version manifest is missing")
                continue
            manifest_digest = sha256_bytes(manifest_path.read_bytes())
            if manifest_digest != pointer.get("manifest_sha256"):
                errors.append(f"{domain}: accepted version manifest hash mismatch")
                continue
            manifest = read_json(manifest_path)
            if manifest.get("version_id") != pointer.get("version_id"):
                errors.append(f"{domain}: version pointer does not match manifest")
            if manifest.get("domain") != domain:
                errors.append(f"{domain}: manifest domain mismatch")
            if base_skill_version is not None and manifest.get("base_skill_version") != base_skill_version:
                errors.append(
                    f"{domain}: overlay was validated on base {manifest.get('base_skill_version')}; "
                    f"base {base_skill_version} requires a new regression and acceptance"
                )
            errors.extend(f"{domain}: {item}" for item in verify_accepted_chain(workspace, manifest))
            if not artifact_path.is_file() or artifact_path.is_symlink():
                errors.append(f"{domain}: accepted workflow snapshot is missing")
                continue
            digest = sha256_bytes(artifact_path.read_bytes())
            if digest != pointer.get("artifact_sha256") or digest != manifest.get("artifact_sha256"):
                errors.append(f"{domain}: accepted workflow snapshot hash mismatch")
        except EvolutionError as exc:
            errors.append(f"{domain}: {exc}")

    last_rollback = current.get("last_rollback")
    if last_rollback is not None:
        try:
            rollback_id = validated_identifier(str(last_rollback), "rollback")
            rollback_path = resolve_record_path(workspace, f"rollbacks/{rollback_id}.json")
            rollback = read_json(rollback_path)
            if rollback.get("id") != rollback_id:
                errors.append("last rollback pointer does not match its record")
        except EvolutionError as exc:
            errors.append(f"last rollback: {exc}")

    counts = {
        "candidates": len(list((workspace / "candidates").glob("candidate-*.json"))),
        "experiments": len([path for path in (workspace / "experiments").glob("experiment-*") if path.is_dir()]),
        "evaluations": len(list((workspace / "evaluations").glob("evaluation-*.json"))),
        "proposals": len(list((workspace / "proposals").glob("proposal-*.json"))),
        "versions": len([path for path in (workspace / "versions").glob("version-*") if path.is_dir()]),
        "rollbacks": len(list((workspace / "rollbacks").glob("rollback-*.json"))),
        "pointer_events": len(list((workspace / "pointer-events").glob("event-*.json"))),
        "accepted_domains": len(accepted),
    }
    return {
        "ok": not errors,
        "errors": errors,
        "workspace": str(workspace),
        "base_skill_version": base_skill_version,
        "counts": counts,
    }


def verified_current_snapshot(workspace: Path) -> dict[str, Any]:
    layout_errors = workspace_layout_errors(workspace)
    if layout_errors:
        raise EvolutionError(f"evolution workspace layout is invalid: {'; '.join(layout_errors)}")
    current_path = workspace / "current.json"
    before = current_path.read_bytes()
    verification = verify_workspace(workspace)
    after = current_path.read_bytes()
    if sha256_bytes(before) != sha256_bytes(after):
        raise EvolutionError("current pointer changed during verification; retry resolution")
    if not verification["ok"]:
        raise EvolutionError(f"evolution workspace verification failed: {'; '.join(verification['errors'])}")
    try:
        current = json.loads(before.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvolutionError("current pointer is not valid UTF-8 JSON") from exc
    if not isinstance(current, dict):
        raise EvolutionError("current pointer must be an object")
    return current


def resolve_domain_from_snapshot(
    workspace: Path,
    current: dict[str, Any],
    domain: str,
    base_version: str,
) -> dict[str, Any]:
    if domain not in DOMAINS:
        raise EvolutionError(f"unsupported domain: {domain}")
    pointer = current.get("accepted", {}).get(domain)
    if pointer is None:
        return {
            "domain": domain,
            "status": "base-only",
            "base_skill_version": base_version,
            "workspace": str(workspace),
        }
    manifest = read_json(resolve_record_path(workspace, str(pointer["manifest"])))
    if manifest.get("base_skill_version") != base_version:
        raise EvolutionError(
            f"{domain} overlay was validated on base {manifest.get('base_skill_version')}; "
            f"base {base_version} requires a new regression and acceptance"
        )
    return {
        "domain": domain,
        "status": "accepted-overlay",
        "base_skill_version": base_version,
        **pointer,
        "workspace": str(workspace),
    }


def current_workflow(value: Path | str, domain: str, base_skill_version: str) -> dict[str, Any]:
    workspace = workspace_path(value)
    base_version = clean_text(base_skill_version, "base Skill version", one_line=True)
    current = verified_current_snapshot(workspace)
    return resolve_domain_from_snapshot(workspace, current, domain, base_version)


def resolve_task_workflows(
    value: Path | str,
    *,
    primary_domain: str,
    base_skill_version: str,
    secondary_domains: list[str] | None = None,
    include_tool_routing: bool = False,
) -> dict[str, Any]:
    production_domains = {"copywriting", "brand-voice", "image", "video"}
    if primary_domain not in production_domains:
        raise EvolutionError("primary domain must be copywriting, brand-voice, image, or video")
    secondary = secondary_domains or []
    if any(item not in production_domains for item in secondary):
        raise EvolutionError("secondary domains must be production domains")

    workspace = workspace_path(value)
    base_version = clean_text(base_skill_version, "base Skill version", one_line=True)
    current = verified_current_snapshot(workspace)

    ordered = ["orchestrator"]
    if include_tool_routing:
        ordered.append("tool-routing")
    ordered.append("cross-cutting")
    ordered.extend(secondary)
    ordered.append(primary_domain)
    unique_order = list(dict.fromkeys(ordered))
    resolved = [resolve_domain_from_snapshot(workspace, current, domain, base_version) for domain in unique_order]
    return {
        "base_skill_version": base_version,
        "load_order": unique_order,
        "overlays": [item for item in resolved if item["status"] == "accepted-overlay"],
        "base_only_domains": [item["domain"] for item in resolved if item["status"] == "base-only"],
    }
