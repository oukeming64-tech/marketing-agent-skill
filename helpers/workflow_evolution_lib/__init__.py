"""Public compatibility surface for the workflow-evolution state manager."""

from .acceptance import accept_proposal, create_proposal, rollback_workflow
from .cli import add_common_workspace, build_parser, main
from .core import (
    CHANGE_CLASSES,
    DOMAINS,
    EVALUATION_KINDS,
    ID_PATTERN,
    MANAGED_DIRECTORIES,
    MAX_ARTIFACT_BYTES,
    SCHEMA_VERSION,
    SOURCE_TYPES,
    WORKSPACE_PURPOSE,
    EvolutionError,
    candidate_path,
    clean_text,
    experiment_manifest_path,
    initialize_workspace,
    json_text,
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
    workspace_layout_errors,
    workspace_path,
    write_bytes_exclusive,
    write_json_atomic,
    write_json_exclusive,
    write_text_atomic,
)
from .experiments import (
    evaluate_gate,
    experiment_evaluations,
    experiment_is_accepted,
    numeric_score,
    read_text_artifact,
    read_text_snapshot,
    record_candidate,
    record_evaluation,
    start_experiment,
    verify_artifact,
    verify_evidence_records,
    write_evidence_snapshots,
)
from .integrity import (
    append_changelog,
    append_rollback_changelog,
    create_pointer_event,
    deep_json_copy,
    hashed_record_reference,
    read_hashed_record_reference,
    verify_accepted_chain,
    verify_pointer_event_chain,
)
from .query import (
    current_workflow,
    resolve_domain_from_snapshot,
    resolve_task_workflows,
    verified_current_snapshot,
    verify_workspace,
)

__all__ = [name for name in globals() if not name.startswith("_")]
