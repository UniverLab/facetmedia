#!/usr/bin/env bash
set -euo pipefail

export AEL_NO_DAEMON=1

python3 - <<'PY'
import ast
import copy
import json
import subprocess
import sys
from pathlib import Path

AEL_CMD = ["npx", "-y", "@0xff-ai/ael@0.2.0"]
LOCK_PATH = Path(".ael/ael.lock")


def run_ael_check(*, accept_spec: bool) -> int:
    cmd = [*AEL_CMD, "check", "--strict", "--no-daemon"]
    if accept_spec:
        cmd.append("--yes")
    return subprocess.run(cmd, check=False).returncode


def git_run(*args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *args], capture_output=True, check=False)


def read_lock(path: Path) -> tuple[bytes, dict[str, object]] | None:
    try:
        raw = path.read_bytes()
        data = json.loads(raw)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return raw, data


def collect_verifier_paths(lock_data: dict[str, object]) -> list[str]:
    entities = lock_data.get("entities")
    if not isinstance(entities, dict):
        return []
    paths: set[str] = set()
    for entity in entities.values():
        if not isinstance(entity, dict):
            continue
        vf = entity.get("verifier_files")
        if not isinstance(vf, dict):
            continue
        for key in vf:
            if isinstance(key, str):
                paths.add(key)
    return sorted(paths)


def ast_equal(old_bytes: bytes, new_bytes: bytes) -> bool:
    try:
        old_tree = ast.parse(old_bytes)
        new_tree = ast.parse(new_bytes)
    except (SyntaxError, ValueError):
        return False
    return ast.dump(old_tree) == ast.dump(new_tree)


def all_format_only(lock_rev: str, changed: list[str]) -> bool:
    for rel in changed:
        if not rel.endswith(".py"):
            return False
        path = Path(rel)
        if not path.is_file():
            return False
        shown = git_run("show", f"{lock_rev}:{rel}")
        if shown.returncode != 0:
            return False
        try:
            new_bytes = path.read_bytes()
        except OSError:
            return False
        if not ast_equal(shown.stdout, new_bytes):
            return False
    return True


def only_verifier_hashes_changed(
    old_lock: dict[str, object],
    new_lock: dict[str, object],
    changed: list[str],
) -> bool:
    old_entities = old_lock.get("entities")
    new_entities = new_lock.get("entities")
    if not isinstance(old_entities, dict) or not isinstance(new_entities, dict):
        return False
    if set(old_entities.keys()) != set(new_entities.keys()):
        return False

    expected = copy.deepcopy(old_lock)
    exp_entities = expected["entities"]
    if not isinstance(exp_entities, dict):
        return False
    changed_set = set(changed)

    for entity_id, exp_entity in exp_entities.items():
        if not isinstance(exp_entity, dict):
            continue
        exp_vf = exp_entity.get("verifier_files")
        if not isinstance(exp_vf, dict):
            continue
        new_entity = new_entities[entity_id]
        if not isinstance(new_entity, dict):
            return False
        new_vf = new_entity.get("verifier_files")
        if not isinstance(new_vf, dict):
            return False
        for rel in changed_set:
            if rel not in exp_vf:
                continue
            old_entry = exp_vf[rel]
            new_entry = new_vf.get(rel)
            if (
                not isinstance(old_entry, dict)
                or not isinstance(new_entry, dict)
                or set(old_entry.keys()) != {"content_hash"}
                or set(new_entry.keys()) != {"content_hash"}
            ):
                return False
            old_entry["content_hash"] = new_entry["content_hash"]

    return expected == new_lock


def restore_and_check(old_lock_bytes: bytes) -> int:
    LOCK_PATH.write_bytes(old_lock_bytes)
    return run_ael_check(accept_spec=False)


def main() -> int:
    loaded = read_lock(LOCK_PATH)
    if loaded is None:
        return run_ael_check(accept_spec=False)
    old_lock_bytes, old_lock = loaded

    status = git_run("status", "--porcelain", "--", ".ael/")
    if status.returncode != 0 or status.stdout.strip():
        return run_ael_check(accept_spec=False)

    verifier_paths = collect_verifier_paths(old_lock)
    if not verifier_paths:
        return run_ael_check(accept_spec=False)

    rev_proc = git_run("log", "-1", "--format=%H", "--", str(LOCK_PATH))
    lock_rev = rev_proc.stdout.decode("utf-8", errors="replace").strip()
    if rev_proc.returncode != 0 or not lock_rev:
        return run_ael_check(accept_spec=False)

    diff_proc = git_run("diff", "-z", "--name-only", lock_rev, "--", *verifier_paths)
    if diff_proc.returncode != 0:
        return run_ael_check(accept_spec=False)
    changed = sorted(
        {
            part.decode("utf-8", errors="surrogateescape")
            for part in diff_proc.stdout.split(b"\0")
            if part
        }
    )
    if not changed:
        return run_ael_check(accept_spec=False)

    if not all_format_only(lock_rev, changed):
        return run_ael_check(accept_spec=False)

    lock_proc = subprocess.run([*AEL_CMD, "lock", "--no-daemon"], capture_output=True, check=False)
    if lock_proc.returncode != 0:
        return restore_and_check(old_lock_bytes)

    new_loaded = read_lock(LOCK_PATH)
    if new_loaded is None:
        return restore_and_check(old_lock_bytes)
    _, new_lock = new_loaded

    if not only_verifier_hashes_changed(old_lock, new_lock, changed):
        return restore_and_check(old_lock_bytes)

    print("ael-check: format-only: " + " ".join(changed), flush=True)
    rc = run_ael_check(accept_spec=True)
    if rc != 0:
        LOCK_PATH.write_bytes(old_lock_bytes)
    return rc


sys.exit(main())
PY
