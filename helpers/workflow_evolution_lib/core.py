"""Workspace primitives, identifiers, locking, and safe persistence."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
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
