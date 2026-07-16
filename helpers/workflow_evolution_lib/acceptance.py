"""Proposal creation, explicit acceptance, and approved rollback."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .core import (
    DOMAINS,
    ID_PATTERN,
    SCHEMA_VERSION,
    EvolutionError,
    candidate_path,
    clean_text,
    experiment_manifest_path,
    initialize_workspace,
    mutation_lock,
    next_identifier,
    proposal_path,
    read_json,
    relative_record_path,
    resolve_record_path,
    serialized_mutation,
    sha256_bytes,
    utc_now,
    validated_identifier,
    workspace_path,
    write_bytes_exclusive,
    write_json_atomic,
    write_json_exclusive,
)
from .experiments import evaluate_gate
from .integrity import (
    append_changelog,
    append_rollback_changelog,
    create_pointer_event,
    deep_json_copy,
    hashed_record_reference,
    verify_accepted_chain,
    verify_pointer_event_chain,
)
from .query import verified_current_snapshot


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
