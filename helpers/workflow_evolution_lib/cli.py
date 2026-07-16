"""Manage portable, approval-gated workflow evolution for marketing-agent."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .acceptance import accept_proposal, create_proposal, rollback_workflow
from .core import CHANGE_CLASSES, DOMAINS, EVALUATION_KINDS, SOURCE_TYPES, EvolutionError, initialize_workspace
from .experiments import record_candidate, record_evaluation, start_experiment
from .query import current_workflow, resolve_task_workflows, verify_workspace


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
