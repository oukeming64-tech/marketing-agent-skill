#!/usr/bin/env python3
"""Manage portable, approval-gated workflow evolution for marketing-agent."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "2.0"
DOMAINS = (
    "orchestrator",
    "copywriting",
    "brand-voice",
    "image",
    "video",
    "tool-routing",
    "cross-cutting",
)
SOURCE_TYPES = (
    "repeated-correction",
    "internal-task",
    "successful-project",
    "external-skill",
    "tool-update",
)
CHANGE_CLASSES = ("refinement", "trunk-challenge")
EVALUATION_KINDS = ("ab", "holdout", "regression", "independent-review")
MAX_ARTIFACT_BYTES = 1_000_000
ID_PATTERN = re.compile(r"^(?P<prefix>[a-z]+)-(?P<number>[0-9]{4})$")
WORKSPACE_PURPOSE = "portable organizational workflow memory"
MANAGED_DIRECTORIES = (
    "candidates",
    "experiments",
    "evaluations",
    "proposals",
    "versions",
    "rollbacks",
    "evidence",
    "pointer-events",
)


class EvolutionError(ValueError):
    """Raised when an evolution record would violate the workflow contract."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_text(value: str, label: str, *, one_line: bool = False) -> str:
    result = value.strip()
    if not result:
        raise EvolutionError(f"{label} must not be empty")
    if one_line and any(character in result for character in "\r\n"):
        raise EvolutionError(f"{label} must describe one isolated change on one line")
    return result


def validated_identifier(value: str, prefix: str) -> str:
    result = clean_text(value, f"{prefix} ID", one_line=True)
    match = ID_PATTERN.fullmatch(result)
    if match is None or match.group("prefix") != prefix:
        raise EvolutionError(f"invalid {prefix} ID: {result}")
    return result


def workspace_path(value: Path | str) -> Path:
    path = Path(value).expanduser()
    if path.exists() and path.is_symlink():
        raise EvolutionError("evolution workspace must not be a symlink")
    if path.exists() and not path.is_dir():
        raise EvolutionError("evolution workspace must be a directory")
    return path.resolve()


@contextmanager
def mutation_lock(workspace: Path):
    """Serialize current-pointer changes without silently breaking stale locks."""
    lock_path = workspace / ".workflow-evolution.lock"
    token = secrets.token_hex(16)
    payload = json_text({"pid": os.getpid(), "created_at": utc_now(), "token": token})
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as exc:
        raise EvolutionError(
            "evolution workspace is locked by another writer; verify the active process before removing a stale lock"
        ) from exc
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
        yield
    finally:
        try:
            record = read_json(lock_path)
        except EvolutionError:
            record = {}
        if record.get("token") == token:
            lock_path.unlink(missing_ok=True)


def serialized_mutation(function):
    @wraps(function)
    def wrapper(value: Path | str, *args, **kwargs):
        initialize_workspace(value, created_at=kwargs.get("created_at"))
        workspace = workspace_path(value)
        with mutation_lock(workspace):
            return function(value, *args, **kwargs)

    return wrapper


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise EvolutionError(f"missing evolution record: {path}") from exc
    except json.JSONDecodeError as exc:
        raise EvolutionError(f"invalid JSON evolution record: {path}") from exc
    if not isinstance(value, dict):
        raise EvolutionError(f"evolution record must be an object: {path}")
    return value


def json_text(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary_path = Path(temporary)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temporary_path, path)
    finally:
        temporary_path.unlink(missing_ok=True)


def write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    write_text_atomic(path, json_text(value))


def write_json_exclusive(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8", newline="\n") as handle:
            handle.write(json_text(value))
    except FileExistsError as exc:
        raise EvolutionError(f"evolution record already exists: {path}") from exc


def write_bytes_exclusive(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(content)
    except FileExistsError as exc:
        raise EvolutionError(f"evolution snapshot already exists: {path}") from exc


def relative_record_path(workspace: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(workspace).as_posix()
    except ValueError as exc:
        raise EvolutionError(f"record escapes evolution workspace: {path}") from exc


def resolve_record_path(workspace: Path, relative: str) -> Path:
    relative_path = Path(relative)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        raise EvolutionError(f"record escapes evolution workspace: {relative}")
    unresolved = workspace / relative_path
    cursor = workspace
    for part in relative_path.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise EvolutionError(f"record path must not contain symlinks: {relative}")
    candidate = unresolved.resolve()
    if candidate != workspace and workspace not in candidate.parents:
        raise EvolutionError(f"record escapes evolution workspace: {relative}")
    return candidate


def workspace_layout_errors(workspace: Path) -> list[str]:
    errors: list[str] = []
    for name in MANAGED_DIRECTORIES:
        path = workspace / name
        if path.is_symlink():
            errors.append(f"managed workspace directory must not be a symlink: {name}")
        elif not path.is_dir():
            errors.append(f"managed workspace directory is missing: {name}")
    for name in ("workspace.json", "current.json", "CHANGELOG.md"):
        path = workspace / name
        if path.is_symlink():
            errors.append(f"managed workspace file must not be a symlink: {name}")
        elif not path.is_file():
            errors.append(f"managed workspace file is missing: {name}")
    return errors


def initialize_workspace(value: Path | str, *, created_at: str | None = None) -> dict[str, Any]:
    workspace = workspace_path(value)
    workspace.mkdir(parents=True, exist_ok=True)
    timestamp = created_at or utc_now()
    metadata_path = workspace / "workspace.json"
    if metadata_path.is_symlink():
        raise EvolutionError("workspace metadata must not be a symlink")
    if not metadata_path.exists():
        unexpected = [path.name for path in workspace.iterdir()]
        if unexpected:
            raise EvolutionError(
                "new evolution workspace must be empty before initialization; "
                f"found: {', '.join(sorted(unexpected))}"
            )
        write_json_exclusive(
            metadata_path,
            {
                "schema_version": SCHEMA_VERSION,
                "created_at": timestamp,
                "purpose": WORKSPACE_PURPOSE,
            },
        )
    else:
        if not metadata_path.is_file():
            raise EvolutionError("workspace metadata must be a regular file")
        metadata = read_json(metadata_path)
        if metadata.get("schema_version") != SCHEMA_VERSION or metadata.get("purpose") != WORKSPACE_PURPOSE:
            raise EvolutionError("directory is not a compatible workflow evolution workspace")

    for name in MANAGED_DIRECTORIES:
        directory = workspace / name
        if directory.is_symlink():
            raise EvolutionError(f"managed workspace directory must not be a symlink: {name}")
        if directory.exists() and not directory.is_dir():
            raise EvolutionError(f"managed workspace path must be a directory: {name}")
        directory.mkdir(exist_ok=True)

    current_path = workspace / "current.json"
    if current_path.is_symlink():
        raise EvolutionError("current pointer must not be a symlink")
    if not current_path.exists():
        write_json_exclusive(
            current_path,
            {"schema_version": SCHEMA_VERSION, "updated_at": timestamp, "accepted": {}},
        )
    elif not current_path.is_file():
        raise EvolutionError("current pointer must be a regular file")

    changelog_path = workspace / "CHANGELOG.md"
    if changelog_path.is_symlink():
        raise EvolutionError("workflow changelog must not be a symlink")
    if not changelog_path.exists():
        changelog_path.write_text(
            "# Workflow Evolution Changelog\n\n"
            "Only explicitly approved workflow versions appear here.\n",
            encoding="utf-8",
        )
    elif not changelog_path.is_file():
        raise EvolutionError("workflow changelog must be a regular file")

    return {"workspace": str(workspace), "schema_version": SCHEMA_VERSION}


def next_identifier(directory: Path, prefix: str) -> str:
    highest = 0
    if directory.is_symlink() or not directory.is_dir():
        raise EvolutionError(f"identifier directory is missing or unsafe: {directory}")
    if directory.exists():
        for child in directory.iterdir():
            stem = child.stem if child.is_file() else child.name
            match = ID_PATTERN.fullmatch(stem)
            if match and match.group("prefix") == prefix:
                highest = max(highest, int(match.group("number")))
    return f"{prefix}-{highest + 1:04d}"


def candidate_path(workspace: Path, candidate_id: str) -> Path:
    return resolve_record_path(
        workspace,
        f"candidates/{validated_identifier(candidate_id, 'candidate')}.json",
    )


def experiment_manifest_path(workspace: Path, experiment_id: str) -> Path:
    return resolve_record_path(
        workspace,
        f"experiments/{validated_identifier(experiment_id, 'experiment')}/manifest.json",
    )


def proposal_path(workspace: Path, proposal_id: str) -> Path:
    return resolve_record_path(
        workspace,
        f"proposals/{validated_identifier(proposal_id, 'proposal')}.json",
    )


@serialized_mutation
def record_candidate(
    value: Path | str,
    *,
    domain: str,
    signal: str,
    summary: str,
    source_type: str,
    source_ref: str,
    evidence_refs: list[Path | str],
    observed_count: int,
    created_at: str | None = None,
) -> dict[str, Any]:
    initialize_workspace(value, created_at=created_at)
    workspace = workspace_path(value)
    if domain not in DOMAINS:
        raise EvolutionError(f"unsupported domain: {domain}")
    if source_type not in SOURCE_TYPES:
        raise EvolutionError(f"unsupported source type: {source_type}")
    if observed_count < 1:
        raise EvolutionError("observed_count must be at least 1")
    evidence_sources = [read_text_snapshot(item, "candidate evidence") for item in evidence_refs]
    if not evidence_sources:
        raise EvolutionError("at least one candidate evidence file is required")
    unique_evidence = {sha256_bytes(content) for content, _, _ in evidence_sources}
    if observed_count > len(unique_evidence):
        raise EvolutionError("observed_count cannot exceed the number of distinct evidence files")

    candidate_id = next_identifier(workspace / "candidates", "candidate")
    evidence_records = write_evidence_snapshots(workspace, candidate_id, evidence_sources)
    record = {
        "schema_version": SCHEMA_VERSION,
        "id": candidate_id,
        "domain": domain,
        "signal": clean_text(signal, "signal"),
        "summary": clean_text(summary, "summary"),
        "source_type": source_type,
        "source_ref": clean_text(source_ref, "source reference"),
        "evidence_records": evidence_records,
        "observed_count": observed_count,
        "status": "candidate",
        "created_at": created_at or utc_now(),
    }
    write_json_exclusive(candidate_path(workspace, candidate_id), record)
    return record


def read_text_snapshot(path: Path | str, label: str) -> tuple[bytes, str, str]:
    supplied = Path(path).expanduser()
    if supplied.is_symlink():
        raise EvolutionError(f"{label} must not be a symlink")
    artifact = supplied.resolve()
    if not artifact.is_file():
        raise EvolutionError(f"{label} must be a regular text file")
    content = artifact.read_bytes()
    if len(content) > MAX_ARTIFACT_BYTES:
        raise EvolutionError(f"{label} exceeds the 1 MB safety limit")
    try:
        content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EvolutionError(f"{label} must be UTF-8 text") from exc
    suffix = artifact.suffix.lower()
    if suffix not in {".md", ".txt", ".json", ".yaml", ".yml"}:
        suffix = ".txt"
    return content, suffix, artifact.name


def read_text_artifact(path: Path | str) -> tuple[bytes, str]:
    content, suffix, _ = read_text_snapshot(path, "candidate artifact")
    return content, suffix


def write_evidence_snapshots(
    workspace: Path,
    owner_id: str,
    sources: list[tuple[bytes, str, str]],
) -> list[dict[str, str]]:
    owner_prefix = owner_id.rsplit("-", 1)[0]
    validated_identifier(owner_id, owner_prefix)
    directory = workspace / "evidence" / owner_id
    directory.mkdir(parents=True, exist_ok=False)
    records: list[dict[str, str]] = []
    for index, (content, suffix, source_name) in enumerate(sources, start=1):
        snapshot = directory / f"evidence-{index:02d}{suffix}"
        write_bytes_exclusive(snapshot, content)
        records.append(
            {
                "artifact": relative_record_path(workspace, snapshot),
                "sha256": sha256_bytes(content),
                "source_name": source_name,
            }
        )
    return records


def verify_evidence_records(
    workspace: Path,
    records: Any,
    *,
    label: str,
) -> tuple[list[str], set[str]]:
    errors: list[str] = []
    digests: set[str] = set()
    if not isinstance(records, list) or not records:
        return [f"{label} has no evidence snapshots"], digests
    for index, record in enumerate(records, start=1):
        if not isinstance(record, dict):
            errors.append(f"{label} evidence {index} must be an object")
            continue
        try:
            artifact = resolve_record_path(workspace, str(record.get("artifact", "")))
        except EvolutionError as exc:
            errors.append(f"{label} evidence {index}: {exc}")
            continue
        if not artifact.is_file():
            errors.append(f"{label} evidence {index} snapshot is missing")
            continue
        digest = sha256_bytes(artifact.read_bytes())
        if digest != record.get("sha256"):
            errors.append(f"{label} evidence {index} snapshot hash mismatch")
            continue
        digests.add(digest)
    return errors, digests


@serialized_mutation
def start_experiment(
    value: Path | str,
    *,
    candidate_id: str,
    trunk_principle: str,
    change_statement: str,
    baseline_version: str,
    artifact_path: Path | str,
    change_class: str = "refinement",
    created_at: str | None = None,
) -> dict[str, Any]:
    initialize_workspace(value, created_at=created_at)
    workspace = workspace_path(value)
    candidate = read_json(candidate_path(workspace, candidate_id))
    if change_class not in CHANGE_CLASSES:
        raise EvolutionError(f"unsupported change class: {change_class}")
    content, suffix = read_text_artifact(artifact_path)

    experiment_id = next_identifier(workspace / "experiments", "experiment")
    experiment_dir = workspace / "experiments" / experiment_id
    experiment_dir.mkdir(parents=True, exist_ok=False)
    snapshot = experiment_dir / f"candidate-artifact{suffix}"
    write_bytes_exclusive(snapshot, content)
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "id": experiment_id,
        "candidate_id": candidate_id,
        "domain": candidate["domain"],
        "trunk_principle": clean_text(trunk_principle, "trunk principle"),
        "change_statement": clean_text(change_statement, "change statement", one_line=True),
        "change_class": change_class,
        "baseline_version": clean_text(baseline_version, "baseline version", one_line=True),
        "artifact": relative_record_path(workspace, snapshot),
        "artifact_sha256": sha256_bytes(content),
        "status": "testing",
        "created_at": created_at or utc_now(),
    }
    write_json_exclusive(experiment_dir / "manifest.json", manifest)
    return manifest


def numeric_score(value: float | int | None, label: str) -> float:
    if value is None:
        raise EvolutionError(f"{label} is required")
    result = float(value)
    if not 0 <= result <= 100:
        raise EvolutionError(f"{label} must be between 0 and 100")
    return result


def experiment_is_accepted(workspace: Path, experiment_id: str) -> bool:
    validated_identifier(experiment_id, "experiment")
    for path in sorted((workspace / "versions").glob("version-*/manifest.json")):
        if path.is_symlink() or path.parent.is_symlink():
            raise EvolutionError(f"accepted version path must not contain symlinks: {path}")
        try:
            record = read_json(path)
        except EvolutionError:
            continue
        if record.get("status") == "accepted-overlay" and record.get("experiment_id") == experiment_id:
            return True
    return False


@serialized_mutation
def record_evaluation(
    value: Path | str,
    *,
    experiment_id: str,
    kind: str,
    task_ref: str,
    evidence_ref: Path | str,
    reviewer: str,
    independent: bool = False,
    baseline_score: float | int | None = None,
    candidate_score: float | int | None = None,
    verdict: str | None = None,
    notes: str = "",
    created_at: str | None = None,
) -> dict[str, Any]:
    initialize_workspace(value, created_at=created_at)
    workspace = workspace_path(value)
    read_json(experiment_manifest_path(workspace, experiment_id))
    if experiment_is_accepted(workspace, experiment_id):
        raise EvolutionError("accepted experiment evidence is frozen; create a new experiment")
    if kind not in EVALUATION_KINDS:
        raise EvolutionError(f"unsupported evaluation kind: {kind}")

    baseline: float | None = None
    candidate: float | None = None
    if kind in {"ab", "holdout"}:
        baseline = numeric_score(baseline_score, "baseline score")
        candidate = numeric_score(candidate_score, "candidate score")
        derived_verdict = "pass" if (candidate > baseline if kind == "ab" else candidate >= baseline) else "fail"
        if verdict is not None and verdict != derived_verdict:
            raise EvolutionError("verdict conflicts with the supplied scores")
        verdict = derived_verdict
    else:
        if verdict not in {"pass", "fail"}:
            raise EvolutionError(f"{kind} requires verdict pass or fail")
    if kind == "independent-review" and not independent:
        raise EvolutionError("independent review must be recorded by an independent reviewer")

    evidence_source = read_text_snapshot(evidence_ref, "evaluation evidence")
    evaluation_id = next_identifier(workspace / "evaluations", "evaluation")
    evidence_records = write_evidence_snapshots(workspace, evaluation_id, [evidence_source])
    record = {
        "schema_version": SCHEMA_VERSION,
        "id": evaluation_id,
        "experiment_id": experiment_id,
        "kind": kind,
        "task_ref": clean_text(task_ref, "task reference"),
        "evidence_ref": evidence_records[0]["artifact"],
        "evidence_records": evidence_records,
        "reviewer": clean_text(reviewer, "reviewer"),
        "independent": bool(independent),
        "baseline_score": baseline,
        "candidate_score": candidate,
        "verdict": verdict,
        "notes": notes.strip(),
        "created_at": created_at or utc_now(),
    }
    write_json_exclusive(workspace / "evaluations" / f"{evaluation_id}.json", record)
    return record


def experiment_evaluations(workspace: Path, experiment_id: str) -> list[dict[str, Any]]:
    validated_identifier(experiment_id, "experiment")
    records: list[dict[str, Any]] = []
    for path in sorted((workspace / "evaluations").glob("evaluation-*.json")):
        if path.is_symlink():
            raise EvolutionError(f"evaluation record must not be a symlink: {path}")
        record = read_json(path)
        if record.get("id") != path.stem:
            raise EvolutionError(f"evaluation ID does not match its record path: {path}")
        if record.get("experiment_id") == experiment_id:
            records.append(record)
    return records


def verify_artifact(workspace: Path, manifest: dict[str, Any]) -> tuple[bool, str]:
    artifact = resolve_record_path(workspace, str(manifest.get("artifact", "")))
    if not artifact.is_file() or artifact.is_symlink():
        return False, "candidate artifact is missing or not a regular file"
    digest = sha256_bytes(artifact.read_bytes())
    if digest != manifest.get("artifact_sha256"):
        return False, "candidate artifact hash no longer matches the experiment"
    return True, digest


def evaluate_gate(workspace: Path, experiment_id: str) -> dict[str, Any]:
    manifest = read_json(experiment_manifest_path(workspace, experiment_id))
    candidate = read_json(candidate_path(workspace, str(manifest["candidate_id"])))
    evaluations = experiment_evaluations(workspace, experiment_id)
    reasons: list[str] = []

    if manifest.get("id") != experiment_id:
        reasons.append("experiment ID does not match its manifest path")
    if candidate.get("id") != manifest.get("candidate_id"):
        reasons.append("candidate ID does not match the experiment")

    if int(candidate.get("observed_count", 0)) < 2:
        reasons.append("organization workflow changes require at least two observed signals")
    candidate_evidence_errors, candidate_evidence_digests = verify_evidence_records(
        workspace,
        candidate.get("evidence_records"),
        label=str(candidate.get("id", "candidate")),
    )
    reasons.extend(candidate_evidence_errors)
    if int(candidate.get("observed_count", 0)) > len(candidate_evidence_digests):
        reasons.append("observed_count exceeds distinct verified candidate evidence")
    artifact_ok, artifact_detail = verify_artifact(workspace, manifest)
    if not artifact_ok:
        reasons.append(artifact_detail)

    valid_evaluations: list[dict[str, Any]] = []
    for record in evaluations:
        evidence_errors, _ = verify_evidence_records(
            workspace,
            record.get("evidence_records"),
            label=str(record.get("id", "evaluation")),
        )
        reasons.extend(evidence_errors)
        if not evidence_errors:
            valid_evaluations.append(record)

    passing_kinds = {record["kind"] for record in valid_evaluations if record.get("verdict") == "pass"}
    for required in ("ab", "holdout", "regression", "independent-review"):
        if required not in passing_kinds:
            reasons.append(f"missing passing {required} evidence")
    ab_task_refs = {
        str(record.get("task_ref"))
        for record in valid_evaluations
        if record.get("kind") == "ab" and record.get("verdict") == "pass"
    }
    holdout_task_refs = {
        str(record.get("task_ref"))
        for record in valid_evaluations
        if record.get("kind") == "holdout" and record.get("verdict") == "pass"
    }
    if ab_task_refs & holdout_task_refs:
        reasons.append("A/B and holdout evidence must use distinct task references")
    failed = [record["id"] for record in evaluations if record.get("verdict") == "fail"]
    if failed:
        reasons.append(f"failed evaluations must move to a new experiment: {', '.join(failed)}")

    independent_reviewers = {
        str(record.get("reviewer"))
        for record in valid_evaluations
        if record.get("kind") == "independent-review"
        and record.get("verdict") == "pass"
        and record.get("independent") is True
    }
    if manifest.get("change_class") == "trunk-challenge" and len(independent_reviewers) < 2:
        reasons.append("trunk challenges require two distinct passing independent reviewers")

    return {
        "eligible": not reasons,
        "reasons": reasons,
        "experiment_id": experiment_id,
        "candidate_id": candidate["id"],
        "domain": manifest["domain"],
        "evaluation_ids": [record["id"] for record in evaluations],
        "artifact_sha256": manifest.get("artifact_sha256"),
        "requires_trunk_approval": manifest.get("change_class") == "trunk-challenge",
    }


@serialized_mutation
def create_proposal(
    value: Path | str,
    *,
    experiment_id: str,
    created_at: str | None = None,
) -> dict[str, Any]:
    initialize_workspace(value, created_at=created_at)
    workspace = workspace_path(value)
    manifest = read_json(experiment_manifest_path(workspace, experiment_id))
    gate = evaluate_gate(workspace, experiment_id)
    current = verified_current_snapshot(workspace)
    supersedes = current.get("accepted", {}).get(manifest["domain"], {}).get("version_id")
    proposal_id = next_identifier(workspace / "proposals", "proposal")
    record = {
        "schema_version": SCHEMA_VERSION,
        "id": proposal_id,
        "experiment_id": experiment_id,
        "candidate_id": manifest["candidate_id"],
        "domain": manifest["domain"],
        "change_statement": manifest["change_statement"],
        "change_class": manifest["change_class"],
        "artifact_sha256": manifest["artifact_sha256"],
        "evaluation_ids": gate["evaluation_ids"],
        "status": "ready" if gate["eligible"] else "blocked",
        "block_reasons": gate["reasons"],
        "requires_trunk_approval": gate["requires_trunk_approval"],
        "supersedes": supersedes or f"base:{manifest['baseline_version']}",
        "created_at": created_at or utc_now(),
    }
    write_json_exclusive(proposal_path(workspace, proposal_id), record)
    return record


def append_changelog(workspace: Path, manifest: dict[str, Any]) -> None:
    path = workspace / "CHANGELOG.md"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(
            f"\n## {manifest['version_id']} - {manifest['accepted_at']}\n\n"
            f"- Domain: `{manifest['domain']}`\n"
            f"- Change: {manifest['change_statement']}\n"
            f"- Approved by: {manifest['approved_by']}\n"
            f"- Supersedes: `{manifest['supersedes']}`\n"
            f"- Proposal: `{manifest['proposal_id']}`\n"
            f"- Rollback: restore `{manifest['supersedes']}` in `current.json` after verification.\n"
        )


def append_rollback_changelog(workspace: Path, record: dict[str, Any]) -> None:
    path = workspace / "CHANGELOG.md"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(
            f"\n## {record['id']} - {record['rolled_back_at']}\n\n"
            f"- Domain: `{record['domain']}`\n"
            f"- Rolled back from: `{record['from_version']}`\n"
            f"- Restored: `{record['to_version']}`\n"
            f"- Approved by: {record['approved_by']}\n"
            f"- Reason: {record['approval_note']}\n"
        )


def deep_json_copy(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False))


def create_pointer_event(
    workspace: Path,
    *,
    current_before: dict[str, Any],
    accepted_after: dict[str, Any],
    action: str,
    domain: str,
    from_version: str,
    to_version: str,
    approved_by: str,
    approval_note: str,
    occurred_at: str,
) -> tuple[dict[str, Any], Path, str]:
    if action not in {"accept", "rollback"}:
        raise EvolutionError(f"unsupported pointer event action: {action}")
    events_dir = resolve_record_path(workspace, "pointer-events")
    previous_event = current_before.get("last_event")
    previous_event_sha256 = current_before.get("last_event_sha256")
    if bool(previous_event) != bool(previous_event_sha256):
        raise EvolutionError("current pointer event anchor is incomplete")
    if previous_event is None and current_before.get("accepted"):
        raise EvolutionError("accepted pointers without an approval event cannot be extended")
    if previous_event is not None:
        previous_id = validated_identifier(str(previous_event), "event")
        previous_path = resolve_record_path(workspace, f"pointer-events/{previous_id}.json")
        if not previous_path.is_file() or sha256_bytes(previous_path.read_bytes()) != previous_event_sha256:
            raise EvolutionError("current pointer event anchor is invalid")

    event_id = next_identifier(events_dir, "event")
    event_path = resolve_record_path(workspace, f"pointer-events/{event_id}.json")
    record = {
        "schema_version": SCHEMA_VERSION,
        "id": event_id,
        "action": action,
        "domain": domain,
        "from_version": from_version,
        "to_version": to_version,
        "approved_by": clean_text(approved_by, "approved by"),
        "approval_note": clean_text(approval_note, "approval note"),
        "occurred_at": occurred_at,
        "previous_event": previous_event,
        "previous_event_sha256": previous_event_sha256,
        "accepted_after": deep_json_copy(accepted_after),
    }
    write_json_exclusive(event_path, record)
    return record, event_path, sha256_bytes(event_path.read_bytes())


def verify_pointer_event_chain(workspace: Path, current: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    accepted = current.get("accepted")
    if not isinstance(accepted, dict):
        return ["current accepted map must be an object"]
    events_dir = resolve_record_path(workspace, "pointer-events")
    paths = sorted(events_dir.glob("event-*.json"))
    if not paths:
        if accepted:
            errors.append("accepted pointers exist without approval events")
        if current.get("last_event") is not None or current.get("last_event_sha256") is not None:
            errors.append("current points to a missing approval event")
        return errors

    previous_id: str | None = None
    previous_digest: str | None = None
    previous_accepted: dict[str, Any] = {}
    for path in paths:
        if path.is_symlink():
            errors.append(f"pointer event must not be a symlink: {path.name}")
            continue
        try:
            event_id = validated_identifier(path.stem, "event")
            event = read_json(path)
        except EvolutionError as exc:
            errors.append(str(exc))
            continue
        digest = sha256_bytes(path.read_bytes())
        if event.get("schema_version") != SCHEMA_VERSION:
            errors.append(f"pointer event schema version mismatch: {event_id}")
        if event.get("id") != event_id:
            errors.append(f"pointer event ID does not match its path: {path.name}")
        if event.get("previous_event") != previous_id or event.get("previous_event_sha256") != previous_digest:
            errors.append(f"pointer event chain is broken at {event_id}")
        if event.get("action") not in {"accept", "rollback"}:
            errors.append(f"pointer event action is invalid: {event_id}")
        domain = event.get("domain")
        if domain not in DOMAINS:
            errors.append(f"pointer event domain is invalid: {event_id}")
            domain = None
        for field in ("from_version", "to_version", "approved_by", "approval_note", "occurred_at"):
            if not isinstance(event.get(field), str) or not event[field].strip():
                errors.append(f"pointer event {event_id} missing {field}")
        accepted_after = event.get("accepted_after")
        if not isinstance(accepted_after, dict):
            errors.append(f"pointer event {event_id} accepted_after must be an object")
            accepted_after = {}
        if domain is not None:
            before_version = previous_accepted.get(domain, {}).get("version_id")
            if before_version is None and not str(event.get("from_version", "")).startswith("base:"):
                errors.append(f"pointer event {event_id} first domain version must start from base")
            if before_version is not None and event.get("from_version") != before_version:
                errors.append(f"pointer event {event_id} from_version does not match prior state")
            other_before = {key: value for key, value in previous_accepted.items() if key != domain}
            other_after = {key: value for key, value in accepted_after.items() if key != domain}
            if other_before != other_after:
                errors.append(f"pointer event {event_id} changed more than one domain")
            to_version = str(event.get("to_version", ""))
            after_pointer = accepted_after.get(domain)
            if to_version.startswith("base:"):
                if after_pointer is not None:
                    errors.append(f"pointer event {event_id} base rollback kept a domain pointer")
            elif not isinstance(after_pointer, dict) or after_pointer.get("version_id") != to_version:
                errors.append(f"pointer event {event_id} target does not match accepted_after")
        previous_id = event_id
        previous_digest = digest
        previous_accepted = accepted_after

    if current.get("last_event") != previous_id or current.get("last_event_sha256") != previous_digest:
        errors.append("current pointer is not anchored to the latest approval event")
    if accepted != previous_accepted:
        errors.append("current accepted map differs from the latest approved pointer event")
    return errors


def hashed_record_reference(workspace: Path, path: Path) -> dict[str, str]:
    if not path.is_file() or path.is_symlink():
        raise EvolutionError(f"evolution record is missing or unsafe: {path}")
    return {
        "path": relative_record_path(workspace, path),
        "sha256": sha256_bytes(path.read_bytes()),
    }


def read_hashed_record_reference(
    workspace: Path,
    reference: Any,
    *,
    expected_relative: str,
    label: str,
) -> tuple[dict[str, Any] | None, list[str]]:
    errors: list[str] = []
    if not isinstance(reference, dict):
        return None, [f"{label} hash reference is missing"]
    if reference.get("path") != expected_relative:
        errors.append(f"{label} path does not match its canonical record")
        return None, errors
    try:
        path = resolve_record_path(workspace, expected_relative)
    except EvolutionError as exc:
        return None, [f"{label}: {exc}"]
    if not path.is_file():
        return None, [f"{label} record is missing"]
    digest = sha256_bytes(path.read_bytes())
    if digest != reference.get("sha256"):
        return None, [f"{label} record hash mismatch"]
    try:
        record = read_json(path)
    except EvolutionError as exc:
        return None, [f"{label}: {exc}"]
    return record, errors


def verify_accepted_chain(workspace: Path, manifest: dict[str, Any]) -> list[str]:
    """Verify that an accepted overlay still has its complete approved evidence chain."""
    errors: list[str] = []
    if manifest.get("status") != "accepted-overlay":
        errors.append("version manifest status must be accepted-overlay")
    for field in ("approved_by", "approval_note", "accepted_at", "base_skill_version"):
        if not isinstance(manifest.get(field), str) or not manifest[field].strip():
            errors.append(f"version manifest missing {field}")
    try:
        version_id = validated_identifier(str(manifest.get("version_id", "")), "version")
        proposal_id = validated_identifier(str(manifest.get("proposal_id", "")), "proposal")
        experiment_id = validated_identifier(str(manifest.get("experiment_id", "")), "experiment")
        candidate_id = validated_identifier(str(manifest.get("candidate_id", "")), "candidate")
    except EvolutionError as exc:
        return errors + [str(exc)]

    expected_artifact = f"versions/{version_id}/workflow.md"
    if manifest.get("artifact") != expected_artifact:
        errors.append("accepted workflow artifact path is not canonical")

    chain = manifest.get("record_chain")
    if not isinstance(chain, dict):
        return errors + ["accepted version has no record hash chain"]

    proposal, proposal_errors = read_hashed_record_reference(
        workspace,
        chain.get("proposal"),
        expected_relative=f"proposals/{proposal_id}.json",
        label="proposal",
    )
    experiment, experiment_errors = read_hashed_record_reference(
        workspace,
        chain.get("experiment"),
        expected_relative=f"experiments/{experiment_id}/manifest.json",
        label="experiment",
    )
    candidate, candidate_errors = read_hashed_record_reference(
        workspace,
        chain.get("candidate"),
        expected_relative=f"candidates/{candidate_id}.json",
        label="candidate",
    )
    errors.extend(proposal_errors + experiment_errors + candidate_errors)

    expected_evaluation_ids = manifest.get("evaluation_ids")
    if not isinstance(expected_evaluation_ids, list):
        errors.append("version manifest evaluation_ids must be a list")
        expected_evaluation_ids = []
    evaluation_references = chain.get("evaluations")
    if not isinstance(evaluation_references, list) or len(evaluation_references) != len(expected_evaluation_ids):
        errors.append("accepted version evaluation hash chain is incomplete")
        evaluation_references = []
    evaluations: list[dict[str, Any]] = []
    for index, evaluation_id_value in enumerate(expected_evaluation_ids):
        try:
            evaluation_id = validated_identifier(str(evaluation_id_value), "evaluation")
        except EvolutionError as exc:
            errors.append(str(exc))
            continue
        reference = evaluation_references[index] if index < len(evaluation_references) else None
        evaluation, evaluation_errors = read_hashed_record_reference(
            workspace,
            reference,
            expected_relative=f"evaluations/{evaluation_id}.json",
            label=evaluation_id,
        )
        errors.extend(evaluation_errors)
        if evaluation is not None:
            evaluations.append(evaluation)

    if proposal is not None:
        expected = {
            "id": proposal_id,
            "experiment_id": experiment_id,
            "candidate_id": candidate_id,
            "domain": manifest.get("domain"),
            "change_statement": manifest.get("change_statement"),
            "change_class": manifest.get("change_class"),
            "artifact_sha256": manifest.get("artifact_sha256"),
            "evaluation_ids": expected_evaluation_ids,
            "status": "ready",
            "supersedes": manifest.get("supersedes"),
        }
        for field, value in expected.items():
            if proposal.get(field) != value:
                errors.append(f"proposal does not match accepted version field: {field}")
    if experiment is not None:
        expected = {
            "id": experiment_id,
            "candidate_id": candidate_id,
            "domain": manifest.get("domain"),
            "change_statement": manifest.get("change_statement"),
            "change_class": manifest.get("change_class"),
            "artifact_sha256": manifest.get("artifact_sha256"),
            "baseline_version": manifest.get("base_skill_version"),
        }
        for field, value in expected.items():
            if experiment.get(field) != value:
                errors.append(f"experiment does not match accepted version field: {field}")
    if candidate is not None:
        if candidate.get("id") != candidate_id or candidate.get("domain") != manifest.get("domain"):
            errors.append("candidate does not match accepted version")
    for evaluation in evaluations:
        if evaluation.get("experiment_id") != experiment_id:
            errors.append(f"evaluation belongs to another experiment: {evaluation.get('id')}")

    if manifest.get("change_class") == "trunk-challenge" and manifest.get("trunk_change_approved") is not True:
        errors.append("accepted trunk challenge lacks explicit trunk approval")
    if not errors:
        try:
            gate = evaluate_gate(workspace, experiment_id)
        except EvolutionError as exc:
            errors.append(f"accepted evidence gate cannot be recomputed: {exc}")
        else:
            if not gate["eligible"]:
                errors.extend(f"accepted evidence gate failed: {reason}" for reason in gate["reasons"])
            if gate["evaluation_ids"] != expected_evaluation_ids:
                errors.append("accepted evaluation set changed after approval")
    return errors


def _accept_proposal_locked(
    workspace: Path,
    *,
    proposal_id: str,
    approved_by: str,
    approval_note: str,
    approve_trunk_change: bool = False,
    accepted_at: str | None = None,
) -> dict[str, Any]:
    approved_by_value = clean_text(approved_by, "approved by")
    approval_note_value = clean_text(approval_note, "approval note")
    proposal_record_path = proposal_path(workspace, proposal_id)
    proposal = read_json(proposal_record_path)
    if proposal.get("id") != proposal_id:
        raise EvolutionError("proposal ID does not match its record path")
    if proposal.get("status") != "ready":
        reasons = "; ".join(proposal.get("block_reasons", [])) or "proposal is not ready"
        raise EvolutionError(f"blocked proposal cannot be accepted: {reasons}")
    gate = evaluate_gate(workspace, str(proposal["experiment_id"]))
    if not gate["eligible"]:
        raise EvolutionError(f"proposal evidence is no longer valid: {'; '.join(gate['reasons'])}")
    experiment = read_json(experiment_manifest_path(workspace, str(proposal["experiment_id"])))
    expected_fields = {
        "candidate_id": experiment["candidate_id"],
        "domain": experiment["domain"],
        "change_statement": experiment["change_statement"],
        "change_class": experiment["change_class"],
        "artifact_sha256": experiment["artifact_sha256"],
        "evaluation_ids": gate["evaluation_ids"],
        "requires_trunk_approval": gate["requires_trunk_approval"],
    }
    for field, expected in expected_fields.items():
        if proposal.get(field) != expected:
            raise EvolutionError(f"proposal no longer matches verified experiment field: {field}")
    current_path = workspace / "current.json"
    current_before_acceptance = verified_current_snapshot(workspace)
    current_sha256 = sha256_bytes(current_path.read_bytes())
    current_domain = current_before_acceptance.get("accepted", {}).get(experiment["domain"], {})
    expected_supersedes = current_domain.get("version_id") or f"base:{experiment['baseline_version']}"
    if proposal.get("supersedes") != expected_supersedes:
        raise EvolutionError("proposal is stale or its supersedes field was modified; create a new proposal")
    if gate["requires_trunk_approval"] and not approve_trunk_change:
        raise EvolutionError("trunk challenge requires explicit --approve-trunk-change")

    artifact = resolve_record_path(workspace, experiment["artifact"])
    content = artifact.read_bytes()
    experiment_record_path = experiment_manifest_path(workspace, str(proposal["experiment_id"]))
    candidate_record_path = candidate_path(workspace, str(proposal["candidate_id"]))
    evaluation_record_paths = [
        workspace / "evaluations" / f"{validated_identifier(str(item), 'evaluation')}.json"
        for item in proposal["evaluation_ids"]
    ]
    record_chain = {
        "proposal": hashed_record_reference(workspace, proposal_record_path),
        "experiment": hashed_record_reference(workspace, experiment_record_path),
        "candidate": hashed_record_reference(workspace, candidate_record_path),
        "evaluations": [hashed_record_reference(workspace, path) for path in evaluation_record_paths],
    }

    version_id = next_identifier(workspace / "versions", "version")
    version_dir = workspace / "versions" / version_id
    version_dir.mkdir(parents=True, exist_ok=False)
    snapshot = version_dir / "workflow.md"
    write_bytes_exclusive(snapshot, content)
    timestamp = accepted_at or utc_now()
    version_manifest = {
        "schema_version": SCHEMA_VERSION,
        "status": "accepted-overlay",
        "version_id": version_id,
        "domain": proposal["domain"],
        "proposal_id": proposal_id,
        "experiment_id": proposal["experiment_id"],
        "candidate_id": proposal["candidate_id"],
        "change_statement": proposal["change_statement"],
        "change_class": proposal["change_class"],
        "trunk_principle": experiment["trunk_principle"],
        "artifact": relative_record_path(workspace, snapshot),
        "artifact_sha256": sha256_bytes(content),
        "evaluation_ids": proposal["evaluation_ids"],
        "approved_by": approved_by_value,
        "approval_note": approval_note_value,
        "trunk_change_approved": bool(approve_trunk_change),
        "accepted_at": timestamp,
        "supersedes": proposal["supersedes"],
        "base_skill_version": experiment["baseline_version"],
        "record_chain": record_chain,
    }
    version_manifest_path = version_dir / "manifest.json"
    write_json_exclusive(version_manifest_path, version_manifest)
    version_manifest_sha256 = sha256_bytes(version_manifest_path.read_bytes())

    if sha256_bytes(current_path.read_bytes()) != current_sha256:
        raise EvolutionError("current pointer changed during acceptance; create a fresh proposal")
    current = deep_json_copy(current_before_acceptance)
    accepted = current.setdefault("accepted", {})
    accepted[proposal["domain"]] = {
        "version_id": version_id,
        "manifest": relative_record_path(workspace, version_manifest_path),
        "manifest_sha256": version_manifest_sha256,
        "artifact": relative_record_path(workspace, snapshot),
        "artifact_sha256": version_manifest["artifact_sha256"],
        "accepted_at": timestamp,
    }
    current["schema_version"] = SCHEMA_VERSION
    current["updated_at"] = timestamp
    event, event_path, event_sha256 = create_pointer_event(
        workspace,
        current_before=current_before_acceptance,
        accepted_after=accepted,
        action="accept",
        domain=proposal["domain"],
        from_version=proposal["supersedes"],
        to_version=version_id,
        approved_by=approved_by_value,
        approval_note=approval_note_value,
        occurred_at=timestamp,
    )
    current["last_event"] = event["id"]
    current["last_event_sha256"] = event_sha256
    if sha256_bytes(current_path.read_bytes()) != current_sha256:
        event_path.unlink(missing_ok=True)
        raise EvolutionError("current pointer changed while recording acceptance; retry from the new current version")
    write_json_atomic(current_path, current)
    append_changelog(workspace, version_manifest)
    return version_manifest


def accept_proposal(
    value: Path | str,
    *,
    proposal_id: str,
    approved_by: str,
    approval_note: str,
    approve_trunk_change: bool = False,
    accepted_at: str | None = None,
) -> dict[str, Any]:
    initialize_workspace(value, created_at=accepted_at)
    workspace = workspace_path(value)
    with mutation_lock(workspace):
        return _accept_proposal_locked(
            workspace,
            proposal_id=proposal_id,
            approved_by=approved_by,
            approval_note=approval_note,
            approve_trunk_change=approve_trunk_change,
            accepted_at=accepted_at,
        )


def _rollback_workflow_locked(
    workspace: Path,
    *,
    domain: str,
    approved_by: str,
    approval_note: str,
    target_version: str | None = None,
    rolled_back_at: str | None = None,
) -> dict[str, Any]:
    """Restore a domain pointer to a verified older version or its base Skill."""
    if domain not in DOMAINS:
        raise EvolutionError(f"unsupported domain: {domain}")
    approved_by_value = clean_text(approved_by, "approved by")
    approval_note_value = clean_text(approval_note, "approval note")

    current_path = workspace / "current.json"
    current_before_rollback = read_json(current_path)
    pointer_errors = verify_pointer_event_chain(workspace, current_before_rollback)
    if pointer_errors:
        raise EvolutionError(f"current approval event chain is invalid: {'; '.join(pointer_errors)}")
    current_sha256 = sha256_bytes(current_path.read_bytes())
    current = deep_json_copy(current_before_rollback)
    accepted = current.get("accepted")
    if not isinstance(accepted, dict):
        raise EvolutionError("current accepted map must be an object")
    active = accepted.get(domain)
    if not isinstance(active, dict):
        raise EvolutionError(f"domain has no accepted overlay to roll back: {domain}")
    active_version = validated_identifier(str(active.get("version_id", "")), "version")
    active_manifest_path = resolve_record_path(workspace, str(active.get("manifest", "")))
    if not active_manifest_path.is_file():
        raise EvolutionError("active version manifest is missing")
    active_manifest_digest = sha256_bytes(active_manifest_path.read_bytes())
    active_manifest_valid = active_manifest_digest == active.get("manifest_sha256")
    active_manifest = read_json(active_manifest_path)
    if active_manifest.get("version_id") != active_version or active_manifest.get("domain") != domain:
        raise EvolutionError("active pointer does not match its version manifest")

    if not active_manifest_valid and target_version is None:
        raise EvolutionError("active version manifest hash mismatch; provide an explicit verified rollback target")
    restore = target_version or str(active_manifest.get("supersedes", ""))
    restore = clean_text(restore, "rollback target", one_line=True)
    if restore == active_version:
        raise EvolutionError("rollback target is already the active version")

    restored_pointer: dict[str, Any] | None
    if restore.startswith("base:"):
        restored_pointer = None
    else:
        if not ID_PATTERN.fullmatch(restore) or not restore.startswith("version-"):
            raise EvolutionError("rollback target must be base:<version> or version-XXXX")
        version_dir = resolve_record_path(workspace, f"versions/{restore}")
        manifest_path = resolve_record_path(workspace, f"versions/{restore}/manifest.json")
        manifest = read_json(manifest_path)
        if manifest.get("version_id") != restore:
            raise EvolutionError("rollback target manifest version mismatch")
        if manifest.get("domain") != domain:
            raise EvolutionError("rollback target belongs to a different domain")
        chain_errors = verify_accepted_chain(workspace, manifest)
        if chain_errors:
            raise EvolutionError(f"rollback target evidence chain is invalid: {'; '.join(chain_errors)}")
        artifact_path = resolve_record_path(workspace, str(manifest.get("artifact", "")))
        if not artifact_path.is_file() or artifact_path.is_symlink():
            raise EvolutionError("rollback target workflow snapshot is missing")
        digest = sha256_bytes(artifact_path.read_bytes())
        if digest != manifest.get("artifact_sha256"):
            raise EvolutionError("rollback target workflow snapshot hash mismatch")
        restored_pointer = {
            "version_id": restore,
            "manifest": relative_record_path(workspace, manifest_path),
            "manifest_sha256": sha256_bytes(manifest_path.read_bytes()),
            "artifact": relative_record_path(workspace, artifact_path),
            "artifact_sha256": digest,
            "accepted_at": manifest.get("accepted_at"),
        }

    timestamp = rolled_back_at or utc_now()
    rollback_id = next_identifier(workspace / "rollbacks", "rollback")
    record = {
        "schema_version": SCHEMA_VERSION,
        "id": rollback_id,
        "domain": domain,
        "from_version": active_version,
        "to_version": restore,
        "approved_by": approved_by_value,
        "approval_note": approval_note_value,
        "rolled_back_at": timestamp,
    }

    if restored_pointer is None:
        accepted.pop(domain)
    else:
        accepted[domain] = restored_pointer
    current["schema_version"] = SCHEMA_VERSION
    current["updated_at"] = timestamp
    current["last_rollback"] = rollback_id
    if sha256_bytes(current_path.read_bytes()) != current_sha256:
        raise EvolutionError("current pointer changed during rollback; retry from the new current version")
    event, event_path, event_sha256 = create_pointer_event(
        workspace,
        current_before=current_before_rollback,
        accepted_after=accepted,
        action="rollback",
        domain=domain,
        from_version=active_version,
        to_version=restore,
        approved_by=approved_by_value,
        approval_note=approval_note_value,
        occurred_at=timestamp,
    )
    record["pointer_event_id"] = event["id"]
    record["pointer_event_sha256"] = event_sha256
    rollback_record_path = resolve_record_path(workspace, f"rollbacks/{rollback_id}.json")
    write_json_exclusive(rollback_record_path, record)
    current["last_event"] = event["id"]
    current["last_event_sha256"] = event_sha256
    if sha256_bytes(current_path.read_bytes()) != current_sha256:
        event_path.unlink(missing_ok=True)
        rollback_record_path.unlink(missing_ok=True)
        raise EvolutionError("current pointer changed while recording rollback; retry from the new current version")
    write_json_atomic(current_path, current)
    append_rollback_changelog(workspace, record)
    return record


def rollback_workflow(
    value: Path | str,
    *,
    domain: str,
    approved_by: str,
    approval_note: str,
    target_version: str | None = None,
    rolled_back_at: str | None = None,
) -> dict[str, Any]:
    initialize_workspace(value, created_at=rolled_back_at)
    workspace = workspace_path(value)
    with mutation_lock(workspace):
        return _rollback_workflow_locked(
            workspace,
            domain=domain,
            approved_by=approved_by,
            approval_note=approval_note,
            target_version=target_version,
            rolled_back_at=rolled_back_at,
        )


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


def add_common_workspace(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--workspace", type=Path, required=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    init_parser = subparsers.add_parser("init", help="initialize an organizational evolution workspace")
    add_common_workspace(init_parser)
    init_parser.add_argument("--created-at")

    candidate_parser = subparsers.add_parser("record-candidate", help="record a candidate improvement")
    add_common_workspace(candidate_parser)
    candidate_parser.add_argument("--domain", choices=DOMAINS, required=True)
    candidate_parser.add_argument("--signal", required=True)
    candidate_parser.add_argument("--summary", required=True)
    candidate_parser.add_argument("--source-type", choices=SOURCE_TYPES, required=True)
    candidate_parser.add_argument("--source-ref", required=True)
    candidate_parser.add_argument("--evidence", type=Path, action="append", required=True)
    candidate_parser.add_argument("--observed-count", type=int, required=True)
    candidate_parser.add_argument("--created-at")

    experiment_parser = subparsers.add_parser("start-experiment", help="snapshot one isolated candidate change")
    add_common_workspace(experiment_parser)
    experiment_parser.add_argument("--candidate-id", required=True)
    experiment_parser.add_argument("--trunk-principle", required=True)
    experiment_parser.add_argument("--change", required=True)
    experiment_parser.add_argument("--base-skill-version", dest="baseline_version", required=True)
    experiment_parser.add_argument("--artifact", type=Path, required=True)
    experiment_parser.add_argument("--change-class", choices=CHANGE_CLASSES, default="refinement")
    experiment_parser.add_argument("--created-at")

    evaluation_parser = subparsers.add_parser("record-evaluation", help="record A/B, holdout, regression, or review evidence")
    add_common_workspace(evaluation_parser)
    evaluation_parser.add_argument("--experiment-id", required=True)
    evaluation_parser.add_argument("--kind", choices=EVALUATION_KINDS, required=True)
    evaluation_parser.add_argument("--task-ref", required=True)
    evaluation_parser.add_argument("--evidence-ref", type=Path, required=True)
    evaluation_parser.add_argument("--reviewer", required=True)
    evaluation_parser.add_argument("--independent", action="store_true")
    evaluation_parser.add_argument("--baseline-score", type=float)
    evaluation_parser.add_argument("--candidate-score", type=float)
    evaluation_parser.add_argument("--verdict", choices=("pass", "fail"))
    evaluation_parser.add_argument("--notes", default="")
    evaluation_parser.add_argument("--created-at")

    proposal_parser = subparsers.add_parser("propose", help="create a ready or blocked upgrade proposal")
    add_common_workspace(proposal_parser)
    proposal_parser.add_argument("--experiment-id", required=True)
    proposal_parser.add_argument("--created-at")

    accept_parser = subparsers.add_parser("accept", help="accept a verified proposal into portable organizational memory")
    add_common_workspace(accept_parser)
    accept_parser.add_argument("--proposal-id", required=True)
    accept_parser.add_argument("--approved-by", required=True)
    accept_parser.add_argument("--approval-note", required=True)
    accept_parser.add_argument("--approve-trunk-change", action="store_true")
    accept_parser.add_argument("--accepted-at")

    rollback_parser = subparsers.add_parser("rollback", help="restore a verified older workflow version or base Skill")
    add_common_workspace(rollback_parser)
    rollback_parser.add_argument("--domain", choices=DOMAINS, required=True)
    rollback_parser.add_argument("--to", dest="target_version")
    rollback_parser.add_argument("--approved-by", required=True)
    rollback_parser.add_argument("--approval-note", required=True)
    rollback_parser.add_argument("--rolled-back-at")

    verify_parser = subparsers.add_parser("verify", help="verify accepted workflow pointers and hashes")
    add_common_workspace(verify_parser)
    verify_parser.add_argument("--base-skill-version")

    current_parser = subparsers.add_parser("current", help="resolve the accepted workflow for one domain")
    add_common_workspace(current_parser)
    current_parser.add_argument("--domain", choices=DOMAINS, required=True)
    current_parser.add_argument("--base-skill-version", required=True)

    resolve_parser = subparsers.add_parser("resolve-task", help="resolve verified overlays in deterministic task order")
    add_common_workspace(resolve_parser)
    resolve_parser.add_argument(
        "--primary-domain",
        choices=("copywriting", "brand-voice", "image", "video"),
        required=True,
    )
    resolve_parser.add_argument(
        "--secondary-domain",
        choices=("copywriting", "brand-voice", "image", "video"),
        action="append",
        default=[],
    )
    resolve_parser.add_argument("--include-tool-routing", action="store_true")
    resolve_parser.add_argument("--base-skill-version", required=True)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "init":
            result = initialize_workspace(args.workspace, created_at=args.created_at)
        elif args.command == "record-candidate":
            result = record_candidate(
                args.workspace,
                domain=args.domain,
                signal=args.signal,
                summary=args.summary,
                source_type=args.source_type,
                source_ref=args.source_ref,
                evidence_refs=args.evidence,
                observed_count=args.observed_count,
                created_at=args.created_at,
            )
        elif args.command == "start-experiment":
            result = start_experiment(
                args.workspace,
                candidate_id=args.candidate_id,
                trunk_principle=args.trunk_principle,
                change_statement=args.change,
                baseline_version=args.baseline_version,
                artifact_path=args.artifact,
                change_class=args.change_class,
                created_at=args.created_at,
            )
        elif args.command == "record-evaluation":
            result = record_evaluation(
                args.workspace,
                experiment_id=args.experiment_id,
                kind=args.kind,
                task_ref=args.task_ref,
                evidence_ref=args.evidence_ref,
                reviewer=args.reviewer,
                independent=args.independent,
                baseline_score=args.baseline_score,
                candidate_score=args.candidate_score,
                verdict=args.verdict,
                notes=args.notes,
                created_at=args.created_at,
            )
        elif args.command == "propose":
            result = create_proposal(args.workspace, experiment_id=args.experiment_id, created_at=args.created_at)
        elif args.command == "accept":
            result = accept_proposal(
                args.workspace,
                proposal_id=args.proposal_id,
                approved_by=args.approved_by,
                approval_note=args.approval_note,
                approve_trunk_change=args.approve_trunk_change,
                accepted_at=args.accepted_at,
            )
        elif args.command == "rollback":
            result = rollback_workflow(
                args.workspace,
                domain=args.domain,
                target_version=args.target_version,
                approved_by=args.approved_by,
                approval_note=args.approval_note,
                rolled_back_at=args.rolled_back_at,
            )
        elif args.command == "verify":
            result = verify_workspace(args.workspace, base_skill_version=args.base_skill_version)
        elif args.command == "current":
            result = current_workflow(args.workspace, args.domain, args.base_skill_version)
        else:
            result = resolve_task_workflows(
                args.workspace,
                primary_domain=args.primary_domain,
                secondary_domains=args.secondary_domain,
                include_tool_routing=args.include_tool_routing,
                base_skill_version=args.base_skill_version,
            )
    except (EvolutionError, OSError) as exc:
        print(f"workflow evolution error: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    if args.command == "verify" and not result.get("ok"):
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
