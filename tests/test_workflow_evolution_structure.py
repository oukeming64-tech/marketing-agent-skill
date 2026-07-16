from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
FACADE = ROOT / "helpers" / "workflow_evolution.py"
MODULE_DIR = ROOT / "helpers" / "workflow_evolution_lib"
EXPECTED_MODULES = {
    "__init__.py",
    "acceptance.py",
    "cli.py",
    "core.py",
    "experiments.py",
    "integrity.py",
    "query.py",
}
RESPONSIBILITY_OWNERS = {
    "core.py": {"initialize_workspace", "resolve_record_path"},
    "experiments.py": {"record_candidate", "evaluate_gate"},
    "integrity.py": {"verify_pointer_event_chain", "verify_accepted_chain"},
    "acceptance.py": {"create_proposal", "accept_proposal", "rollback_workflow"},
    "query.py": {"verify_workspace", "resolve_task_workflows"},
    "cli.py": {"add_common_workspace", "build_parser", "main"},
}


def top_level_functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return {node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}


class WorkflowEvolutionStructureTests(unittest.TestCase):
    def test_facade_stays_thin_and_implementation_modules_stay_bounded(self) -> None:
        self.assertLessEqual(len(FACADE.read_text(encoding="utf-8").splitlines()), 40)
        self.assertEqual(top_level_functions(FACADE), set())
        self.assertEqual({path.name for path in MODULE_DIR.glob("*.py")}, EXPECTED_MODULES)
        for name in EXPECTED_MODULES:
            path = MODULE_DIR / name
            self.assertLessEqual(
                len(path.read_text(encoding="utf-8").splitlines()),
                450,
                f"{name} must be split again before it becomes a new monolith",
            )

    def test_key_responsibilities_have_one_owner(self) -> None:
        functions_by_module = {
            path.name: top_level_functions(path)
            for path in MODULE_DIR.glob("*.py")
        }
        for owner, names in RESPONSIBILITY_OWNERS.items():
            for name in names:
                self.assertIn(name, functions_by_module[owner])
                occurrences = sum(name in functions for functions in functions_by_module.values())
                self.assertEqual(occurrences, 1, f"{name} must have exactly one module owner")

    def test_existing_cli_entrypoint_remains_compatible(self) -> None:
        result = subprocess.run(
            [sys.executable, str(FACADE), "--help"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for command in ("record-candidate", "start-experiment", "accept", "rollback", "resolve-task"):
            self.assertIn(command, result.stdout)

    def test_cli_dispatch_initializes_and_verifies_a_workspace(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = Path(temporary) / "marketing-agent-evolution"
            initialized = subprocess.run(
                [sys.executable, str(FACADE), "init", "--workspace", str(workspace)],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(initialized.returncode, 0, initialized.stdout + initialized.stderr)
            self.assertEqual(json.loads(initialized.stdout)["schema_version"], "2.0")

            verified = subprocess.run(
                [
                    sys.executable,
                    str(FACADE),
                    "verify",
                    "--workspace",
                    str(workspace),
                    "--base-skill-version",
                    "0.5.1",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(verified.returncode, 0, verified.stdout + verified.stderr)
            self.assertTrue(json.loads(verified.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
