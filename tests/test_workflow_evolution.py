from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
HELPER_PATH = ROOT / "helpers" / "workflow_evolution.py"
SPEC = importlib.util.spec_from_file_location("workflow_evolution", HELPER_PATH)
assert SPEC and SPEC.loader
evolution = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = evolution
SPEC.loader.exec_module(evolution)


class WorkflowEvolutionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.workspace = self.root / "marketing-agent-evolution"
        self.artifact = self.root / "candidate-workflow.md"
        self.artifact.write_text("# Candidate workflow\n\nOne isolated improvement.\n", encoding="utf-8")
        self.candidate_evidence = [
            self.evidence_file("candidate-task-001", "First independent correction.\n"),
            self.evidence_file("candidate-task-004", "Second independent correction.\n"),
        ]

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def evidence_file(self, name: str, content: str | None = None) -> Path:
        path = self.root / f"{name}.md"
        path.write_text(content or f"# Evidence\n\n{name}\n", encoding="utf-8")
        return path

    def create_experiment(
        self,
        *,
        observed_count: int = 2,
        change_class: str = "refinement",
    ) -> tuple[dict, dict]:
        candidate = evolution.record_candidate(
            self.workspace,
            domain="copywriting",
            signal="The reviewer made the same correction twice",
            summary="Move the verified result before generic background",
            source_type="repeated-correction",
            source_ref="review-log-2026-07",
            evidence_refs=self.candidate_evidence,
            observed_count=observed_count,
            created_at="2026-07-16T08:00:00+00:00",
        )
        experiment = evolution.start_experiment(
            self.workspace,
            candidate_id=candidate["id"],
            trunk_principle="Facts and approved boundaries outrank style improvements.",
            change_statement="Lead with one verified result before background in this channel.",
            baseline_version="0.5.0",
            artifact_path=self.artifact,
            change_class=change_class,
            created_at="2026-07-16T08:01:00+00:00",
        )
        return candidate, experiment

    def add_evidence(
        self,
        experiment_id: str,
        *,
        regression_verdict: str = "pass",
        independent_reviewers: tuple[str, ...] = ("reviewer-b",),
        include_holdout: bool = True,
    ) -> None:
        evolution.record_evaluation(
            self.workspace,
            experiment_id=experiment_id,
            kind="ab",
            task_ref="task-006-same-brief",
            evidence_ref=self.evidence_file(f"{experiment_id}-ab"),
            reviewer="reviewer-a",
            baseline_score=72,
            candidate_score=84,
            created_at="2026-07-16T08:10:00+00:00",
        )
        if include_holdout:
            evolution.record_evaluation(
                self.workspace,
                experiment_id=experiment_id,
                kind="holdout",
                task_ref="task-009-unseen-brief",
                evidence_ref=self.evidence_file(f"{experiment_id}-holdout"),
                reviewer="reviewer-a",
                baseline_score=78,
                candidate_score=80,
                created_at="2026-07-16T08:11:00+00:00",
            )
        evolution.record_evaluation(
            self.workspace,
            experiment_id=experiment_id,
            kind="regression",
            task_ref="copywriting-regression-suite",
            evidence_ref=self.evidence_file(f"{experiment_id}-regression"),
            reviewer="validator",
            verdict=regression_verdict,
            created_at="2026-07-16T08:12:00+00:00",
        )
        for index, reviewer in enumerate(independent_reviewers):
            evolution.record_evaluation(
                self.workspace,
                experiment_id=experiment_id,
                kind="independent-review",
                task_ref=f"independent-review-{index + 1}",
                evidence_ref=self.evidence_file(f"{experiment_id}-independent-{index + 1}"),
                reviewer=reviewer,
                independent=True,
                verdict="pass",
                created_at=f"2026-07-16T08:{13 + index:02d}:00+00:00",
            )

    def test_full_lifecycle_persists_a_verified_handoff_overlay(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"])

        proposal = evolution.create_proposal(
            self.workspace,
            experiment_id=experiment["id"],
            created_at="2026-07-16T08:20:00+00:00",
        )
        self.assertEqual(proposal["status"], "ready")

        version = evolution.accept_proposal(
            self.workspace,
            proposal_id=proposal["id"],
            approved_by="content-owner",
            approval_note="Approved after blind A/B review.",
            accepted_at="2026-07-16T08:30:00+00:00",
        )
        self.assertEqual(version["version_id"], "version-0001")
        self.assertEqual(version["supersedes"], "base:0.5.0")

        verification = evolution.verify_workspace(self.workspace)
        self.assertTrue(verification["ok"], verification["errors"])
        self.assertEqual(verification["counts"]["accepted_domains"], 1)

        current = evolution.current_workflow(self.workspace, "copywriting", "0.5.0")
        self.assertEqual(current["status"], "accepted-overlay")
        snapshot = self.workspace / current["artifact"]
        self.assertEqual(snapshot.read_text(encoding="utf-8"), self.artifact.read_text(encoding="utf-8"))
        self.assertIn("version-0001", (self.workspace / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_one_off_signal_cannot_become_organization_memory(self) -> None:
        _, experiment = self.create_experiment(observed_count=1)
        self.add_evidence(experiment["id"])
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        self.assertEqual(proposal["status"], "blocked")
        self.assertTrue(any("two observed signals" in reason for reason in proposal["block_reasons"]))

    def test_missing_holdout_blocks_promotion(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"], include_holdout=False)
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        self.assertEqual(proposal["status"], "blocked")
        self.assertIn("missing passing holdout evidence", proposal["block_reasons"])

    def test_failed_regression_requires_a_new_experiment(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"], regression_verdict="fail")
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        self.assertEqual(proposal["status"], "blocked")
        self.assertTrue(any("failed evaluations" in reason for reason in proposal["block_reasons"]))

    def test_trunk_challenge_needs_two_reviewers_and_explicit_approval(self) -> None:
        _, first_experiment = self.create_experiment(change_class="trunk-challenge")
        self.add_evidence(first_experiment["id"], independent_reviewers=("reviewer-b",))
        blocked = evolution.create_proposal(self.workspace, experiment_id=first_experiment["id"])
        self.assertEqual(blocked["status"], "blocked")
        self.assertTrue(any("two distinct" in reason for reason in blocked["block_reasons"]))

        self.artifact.write_text("# Revised trunk candidate\n", encoding="utf-8")
        _, second_experiment = self.create_experiment(change_class="trunk-challenge")
        self.add_evidence(second_experiment["id"], independent_reviewers=("reviewer-b", "reviewer-c"))
        ready = evolution.create_proposal(self.workspace, experiment_id=second_experiment["id"])
        self.assertEqual(ready["status"], "ready")
        with self.assertRaises(evolution.EvolutionError):
            evolution.accept_proposal(
                self.workspace,
                proposal_id=ready["id"],
                approved_by="content-owner",
                approval_note="Needs explicit trunk approval.",
            )
        accepted = evolution.accept_proposal(
            self.workspace,
            proposal_id=ready["id"],
            approved_by="workflow-owner",
            approval_note="The concrete counterexample justifies changing the trunk.",
            approve_trunk_change=True,
        )
        self.assertEqual(accepted["change_class"], "trunk-challenge")

    def test_tampered_accepted_snapshot_is_not_loaded(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"])
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        version = evolution.accept_proposal(
            self.workspace,
            proposal_id=proposal["id"],
            approved_by="content-owner",
            approval_note="Approved.",
        )
        snapshot = self.workspace / version["artifact"]
        snapshot.write_text("tampered\n", encoding="utf-8")

        verification = evolution.verify_workspace(self.workspace)
        self.assertFalse(verification["ok"])
        self.assertTrue(any("hash mismatch" in error for error in verification["errors"]))
        with self.assertRaises(evolution.EvolutionError):
            evolution.current_workflow(self.workspace, "copywriting", "0.5.0")

    def test_approved_rollback_recovers_from_a_tampered_overlay(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"])
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        version = evolution.accept_proposal(
            self.workspace,
            proposal_id=proposal["id"],
            approved_by="content-owner",
            approval_note="Approved.",
        )
        (self.workspace / version["artifact"]).write_text("tampered\n", encoding="utf-8")

        rollback = evolution.rollback_workflow(
            self.workspace,
            domain="copywriting",
            approved_by="workflow-owner",
            approval_note="Snapshot integrity failed; restore the base Skill.",
            rolled_back_at="2026-07-16T09:00:00+00:00",
        )
        self.assertEqual(rollback["from_version"], "version-0001")
        self.assertEqual(rollback["to_version"], "base:0.5.0")
        self.assertEqual(evolution.current_workflow(self.workspace, "copywriting", "0.5.0")["status"], "base-only")
        verification = evolution.verify_workspace(self.workspace)
        self.assertTrue(verification["ok"], verification["errors"])
        self.assertEqual(verification["counts"]["rollbacks"], 1)
        self.assertIn("rollback-0001", (self.workspace / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_tampered_proposal_cannot_bypass_trunk_approval(self) -> None:
        _, experiment = self.create_experiment(change_class="trunk-challenge")
        self.add_evidence(experiment["id"], independent_reviewers=("reviewer-b", "reviewer-c"))
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        proposal_path = self.workspace / "proposals" / f"{proposal['id']}.json"
        record = json.loads(proposal_path.read_text(encoding="utf-8"))
        record["change_class"] = "refinement"
        record["requires_trunk_approval"] = False
        proposal_path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")

        with self.assertRaisesRegex(evolution.EvolutionError, "verified experiment field"):
            evolution.accept_proposal(
                self.workspace,
                proposal_id=proposal["id"],
                approved_by="content-owner",
                approval_note="This edited proposal must not pass.",
            )

    def test_tampered_version_manifest_is_not_loaded(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"])
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        version = evolution.accept_proposal(
            self.workspace,
            proposal_id=proposal["id"],
            approved_by="content-owner",
            approval_note="Approved.",
        )
        manifest_path = self.workspace / "versions" / version["version_id"] / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["approved_by"] = "tampered-owner"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        verification = evolution.verify_workspace(self.workspace)
        self.assertFalse(verification["ok"])
        self.assertTrue(any("manifest hash mismatch" in error for error in verification["errors"]))
        with self.assertRaises(evolution.EvolutionError):
            evolution.current_workflow(self.workspace, "copywriting", "0.5.0")

    def test_path_traversal_identifiers_are_rejected(self) -> None:
        outside = self.root / "outside.json"
        outside.write_text("{}\n", encoding="utf-8")
        with self.assertRaisesRegex(evolution.EvolutionError, "invalid candidate ID"):
            evolution.start_experiment(
                self.workspace,
                candidate_id="../../../outside",
                trunk_principle="Keep the trunk safe.",
                change_statement="One change.",
                baseline_version="0.5.0",
                artifact_path=self.artifact,
            )
        with self.assertRaisesRegex(evolution.EvolutionError, "invalid experiment ID"):
            evolution.create_proposal(self.workspace, experiment_id="../../../outside")
        with self.assertRaisesRegex(evolution.EvolutionError, "invalid proposal ID"):
            evolution.accept_proposal(
                self.workspace,
                proposal_id="../../../outside",
                approved_by="owner",
                approval_note="Must not escape.",
            )

    def test_observed_count_requires_distinct_evidence_files(self) -> None:
        with self.assertRaisesRegex(evolution.EvolutionError, "distinct evidence files"):
            evolution.record_candidate(
                self.workspace,
                domain="copywriting",
                signal="Claimed twice without two records",
                summary="Do not promote this.",
                source_type="repeated-correction",
                source_ref="review-log",
                evidence_refs=[self.candidate_evidence[0]],
                observed_count=2,
            )

    def test_missing_evaluation_evidence_file_is_rejected(self) -> None:
        _, experiment = self.create_experiment()
        with self.assertRaisesRegex(evolution.EvolutionError, "regular text file"):
            evolution.record_evaluation(
                self.workspace,
                experiment_id=experiment["id"],
                kind="ab",
                task_ref="same-brief",
                evidence_ref=self.root / "does-not-exist.md",
                reviewer="reviewer-a",
                baseline_score=70,
                candidate_score=80,
            )

    def test_ab_and_holdout_must_use_distinct_tasks(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"], include_holdout=False)
        evolution.record_evaluation(
            self.workspace,
            experiment_id=experiment["id"],
            kind="holdout",
            task_ref="task-006-same-brief",
            evidence_ref=self.evidence_file(f"{experiment['id']}-invalid-holdout"),
            reviewer="reviewer-a",
            baseline_score=75,
            candidate_score=76,
        )
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        self.assertEqual(proposal["status"], "blocked")
        self.assertTrue(any("distinct task references" in item for item in proposal["block_reasons"]))

    def test_forged_current_pointer_without_evidence_chain_is_rejected(self) -> None:
        evolution.initialize_workspace(self.workspace)
        version_dir = self.workspace / "versions" / "version-9999"
        version_dir.mkdir()
        artifact = version_dir / "workflow.md"
        artifact.write_text("# Forged overlay\n", encoding="utf-8")
        manifest = {
            "schema_version": evolution.SCHEMA_VERSION,
            "status": "accepted-overlay",
            "version_id": "version-9999",
            "domain": "copywriting",
            "proposal_id": "proposal-9999",
            "experiment_id": "experiment-9999",
            "candidate_id": "candidate-9999",
            "change_statement": "Forged change.",
            "change_class": "refinement",
            "evaluation_ids": [],
            "supersedes": "base:0.5.0",
            "artifact": "versions/version-9999/workflow.md",
            "artifact_sha256": evolution.sha256_bytes(artifact.read_bytes()),
            "approved_by": "forged-owner",
            "approval_note": "No real evidence chain.",
            "accepted_at": "2026-07-16T10:00:00+00:00",
            "base_skill_version": "0.5.0",
        }
        manifest_path = version_dir / "manifest.json"
        manifest_path.write_text(evolution.json_text(manifest), encoding="utf-8")
        current = evolution.read_json(self.workspace / "current.json")
        current["accepted"]["copywriting"] = {
            "version_id": "version-9999",
            "manifest": "versions/version-9999/manifest.json",
            "manifest_sha256": evolution.sha256_bytes(manifest_path.read_bytes()),
            "artifact": "versions/version-9999/workflow.md",
            "artifact_sha256": manifest["artifact_sha256"],
            "accepted_at": manifest["accepted_at"],
        }
        evolution.write_json_atomic(self.workspace / "current.json", current)

        verification = evolution.verify_workspace(self.workspace)
        self.assertFalse(verification["ok"])
        self.assertTrue(any("record hash chain" in item for item in verification["errors"]))
        with self.assertRaises(evolution.EvolutionError):
            evolution.current_workflow(self.workspace, "copywriting", "0.5.0")

    def test_base_skill_upgrade_requires_revalidation(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"])
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        evolution.accept_proposal(
            self.workspace,
            proposal_id=proposal["id"],
            approved_by="workflow-owner",
            approval_note="Accepted on base 0.5.0.",
        )
        with self.assertRaisesRegex(evolution.EvolutionError, "requires a new regression"):
            evolution.current_workflow(self.workspace, "copywriting", "0.6.0")
        verification = evolution.verify_workspace(self.workspace, base_skill_version="0.6.0")
        self.assertFalse(verification["ok"])

    def test_task_overlay_order_is_deterministic(self) -> None:
        evolution.initialize_workspace(self.workspace)
        resolved = evolution.resolve_task_workflows(
            self.workspace,
            primary_domain="video",
            secondary_domains=["copywriting"],
            include_tool_routing=True,
            base_skill_version="0.5.0",
        )
        self.assertEqual(
            resolved["load_order"],
            ["orchestrator", "tool-routing", "cross-cutting", "copywriting", "video"],
        )
        self.assertEqual(resolved["overlays"], [])

    def test_active_writer_lock_blocks_concurrent_acceptance(self) -> None:
        _, experiment = self.create_experiment()
        self.add_evidence(experiment["id"])
        proposal = evolution.create_proposal(self.workspace, experiment_id=experiment["id"])
        lock_path = self.workspace / ".workflow-evolution.lock"
        lock_path.write_text('{"token":"another-writer"}\n', encoding="utf-8")
        try:
            with self.assertRaisesRegex(evolution.EvolutionError, "locked by another writer"):
                evolution.accept_proposal(
                    self.workspace,
                    proposal_id=proposal["id"],
                    approved_by="workflow-owner",
                    approval_note="Must serialize.",
                )
        finally:
            lock_path.unlink(missing_ok=True)
        self.assertEqual(list((self.workspace / "versions").iterdir()), [])

    def test_managed_directory_symlink_cannot_write_outside_workspace(self) -> None:
        evolution.initialize_workspace(self.workspace)
        outside = self.root / "outside-records"
        outside.mkdir()
        candidates = self.workspace / "candidates"
        candidates.rmdir()
        candidates.symlink_to(outside, target_is_directory=True)

        with self.assertRaisesRegex(evolution.EvolutionError, "must not be a symlink"):
            evolution.record_candidate(
                self.workspace,
                domain="copywriting",
                signal="Must stay inside the workspace.",
                summary="Reject managed directory symlinks.",
                source_type="repeated-correction",
                source_ref="security-test",
                evidence_refs=self.candidate_evidence,
                observed_count=2,
            )
        self.assertEqual(list(outside.iterdir()), [])

    def test_managed_current_symlink_is_not_verified(self) -> None:
        evolution.initialize_workspace(self.workspace)
        outside_current = self.root / "outside-current.json"
        outside_current.write_text(
            evolution.json_text(
                {"schema_version": evolution.SCHEMA_VERSION, "updated_at": "forged", "accepted": {}}
            ),
            encoding="utf-8",
        )
        current_path = self.workspace / "current.json"
        current_path.unlink()
        current_path.symlink_to(outside_current)

        verification = evolution.verify_workspace(self.workspace)
        self.assertFalse(verification["ok"])
        self.assertTrue(any("current.json" in item and "symlink" in item for item in verification["errors"]))

    def test_nonempty_directory_cannot_be_repurposed_as_a_workspace(self) -> None:
        unsafe = self.root / "existing-project"
        unsafe.mkdir()
        (unsafe / "SKILL.md").write_text("existing project\n", encoding="utf-8")
        with self.assertRaisesRegex(evolution.EvolutionError, "must be empty"):
            evolution.initialize_workspace(unsafe)

    def test_current_pointer_cannot_silently_revert_or_drop_a_domain(self) -> None:
        _, first_experiment = self.create_experiment()
        self.add_evidence(first_experiment["id"])
        first_proposal = evolution.create_proposal(self.workspace, experiment_id=first_experiment["id"])
        evolution.accept_proposal(
            self.workspace,
            proposal_id=first_proposal["id"],
            approved_by="workflow-owner",
            approval_note="Accept version one.",
        )
        current_path = self.workspace / "current.json"
        current_v1 = evolution.read_json(current_path)

        self.artifact.write_text("# Candidate workflow v2\n\nSecond isolated improvement.\n", encoding="utf-8")
        _, second_experiment = self.create_experiment()
        self.add_evidence(second_experiment["id"])
        second_proposal = evolution.create_proposal(self.workspace, experiment_id=second_experiment["id"])
        second_version = evolution.accept_proposal(
            self.workspace,
            proposal_id=second_proposal["id"],
            approved_by="workflow-owner",
            approval_note="Accept version two.",
        )
        self.assertEqual(second_version["supersedes"], "version-0001")
        current_v2 = evolution.read_json(current_path)

        pointer_revert = evolution.deep_json_copy(current_v2)
        pointer_revert["accepted"]["copywriting"] = current_v1["accepted"]["copywriting"]
        evolution.write_json_atomic(current_path, pointer_revert)
        verification = evolution.verify_workspace(self.workspace, base_skill_version="0.5.0")
        self.assertFalse(verification["ok"])
        self.assertTrue(any("differs from the latest approved" in item for item in verification["errors"]))

        evolution.write_json_atomic(current_path, current_v1)
        verification = evolution.verify_workspace(self.workspace, base_skill_version="0.5.0")
        self.assertFalse(verification["ok"])
        self.assertTrue(any("latest approval event" in item for item in verification["errors"]))

        dropped = evolution.deep_json_copy(current_v2)
        dropped["accepted"].pop("copywriting")
        evolution.write_json_atomic(current_path, dropped)
        verification = evolution.verify_workspace(self.workspace, base_skill_version="0.5.0")
        self.assertFalse(verification["ok"])


if __name__ == "__main__":
    unittest.main()
