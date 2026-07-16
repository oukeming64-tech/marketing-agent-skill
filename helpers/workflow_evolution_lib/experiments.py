"""Candidate, evidence, experiment, evaluation, and gate operations."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .core import (
    CHANGE_CLASSES,
    DOMAINS,
    EVALUATION_KINDS,
    MAX_ARTIFACT_BYTES,
    SCHEMA_VERSION,
    SOURCE_TYPES,
    EvolutionError,
    candidate_path,
    clean_text,
    experiment_manifest_path,
    initialize_workspace,
    next_identifier,
    read_json,
    relative_record_path,
    resolve_record_path,
    serialized_mutation,
    sha256_bytes,
    utc_now,
    validated_identifier,
    workspace_path,
    write_bytes_exclusive,
    write_json_exclusive,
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
