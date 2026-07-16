"""Immutable record references, pointer events, and evidence-chain verification."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .core import (
    DOMAINS,
    SCHEMA_VERSION,
    EvolutionError,
    clean_text,
    next_identifier,
    read_json,
    relative_record_path,
    resolve_record_path,
    sha256_bytes,
    validated_identifier,
    write_json_exclusive,
)
from .experiments import evaluate_gate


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
