from __future__ import annotations

import importlib.util
import posixpath
import re
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
BUILD_PATH = ROOT / "scripts" / "build_package.py"
SPEC = importlib.util.spec_from_file_location("build_package", BUILD_PATH)
assert SPEC and SPEC.loader
builder = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = builder
SPEC.loader.exec_module(builder)


class BuildPackageTests(unittest.TestCase):
    def build(self, parent: Path, name: str) -> Path:
        output, _, _ = builder.build(parent / name)
        return output

    def test_release_package_is_self_verifying(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = self.build(root, "dist")
            extract_root = root / "extracted"
            with zipfile.ZipFile(package) as archive:
                names = set(archive.namelist())
                for relative in (
                    ".github/workflows/validate.yml",
                    ".gitignore",
                    "CHANGELOG.md",
                    "CONTRIBUTING.md",
                    "SECURITY.md",
                    "scripts/build_package.py",
                    "tests/validate_skill.py",
                    "tests/test_build_package.py",
                    "helpers/workflow_evolution.py",
                    "helpers/workflow_evolution_lib/__init__.py",
                    "helpers/workflow_evolution_lib/acceptance.py",
                    "helpers/workflow_evolution_lib/cli.py",
                    "helpers/workflow_evolution_lib/core.py",
                    "helpers/workflow_evolution_lib/experiments.py",
                    "helpers/workflow_evolution_lib/integrity.py",
                    "helpers/workflow_evolution_lib/query.py",
                    "skills/workflow-evolution/SKILL.md",
                    "skills/download-install-decision/SKILL.md",
                    "references/workflow-evolution-contract.md",
                    "fallback/evolution-degraded-workflows.md",
                    "bundled/templates/evolution-candidate.md",
                    "bundled/templates/evolution-experiment.md",
                    "bundled/templates/evolution-evaluation.md",
                    "bundled/templates/evolution-upgrade-proposal.md",
                    "bundled/templates/evolution-version-record.md",
                    "bundled/templates/download-install-decision-card.md",
                    "tests/download-install-decision-cases.md",
                    "tests/test_workflow_evolution.py",
                    "tests/test_workflow_evolution_structure.py",
                    "tests/workflow-evolution-cases.md",
                    "tests/workflow-evolution-comparison.md",
                ):
                    self.assertIn(f"marketing-agent/{relative}", names)
                archive.extractall(extract_root)

            result = subprocess.run(
                [sys.executable, "tests/validate_skill.py"],
                cwd=extract_root / "marketing-agent",
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_readme_relative_links_resolve_inside_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            package = self.build(Path(temporary), "dist")
            with zipfile.ZipFile(package) as archive:
                names = set(archive.namelist())
                readme = archive.read("marketing-agent/README.md").decode("utf-8")

            for target in re.findall(r"\[[^]]+\]\(([^)]+)\)", readme):
                if target.startswith(("https://", "http://", "#")):
                    continue
                path_only = target.split("#", 1)[0]
                resolved = posixpath.normpath(posixpath.join("marketing-agent", path_only))
                self.assertIn(resolved, names, target)

    def test_release_build_is_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = self.build(root, "first")
            second = self.build(root, "second")
            self.assertEqual(first.read_bytes(), second.read_bytes())


if __name__ == "__main__":
    unittest.main()
