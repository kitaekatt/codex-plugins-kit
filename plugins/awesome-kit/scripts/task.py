#!/usr/bin/env python3
"""Codex launcher for the canonical plugins-kit task system."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys


RUNTIME_ROOT = Path.home() / ".codex" / ".local-data" / "codex-plugins-kit"
RUNTIME_RECORD = RUNTIME_ROOT / "runtime.json"
UPSTREAM_TASKS = (
    Path("plugins/task-kit/skills/task/scripts/task.py"),
    Path("plugins/awesome-kit/skills/task/scripts/task.py"),
)


class AdapterError(RuntimeError):
    pass


def upstream_task(runtime_record: Path | None = None) -> Path:
    record = runtime_record if runtime_record is not None else RUNTIME_RECORD
    try:
        state = json.loads(record.read_text(encoding="utf-8"))
        source = Path(state["pluginsKit"]).expanduser()
    except (OSError, KeyError, json.JSONDecodeError) as exc:
        raise AdapterError(
            f"shared runtime record is missing or invalid ({record}); "
            "run codex-plugins-kit's setup script"
        ) from exc
    for relative in UPSTREAM_TASKS:
        script = source / relative
        if script.is_file():
            return script
    expected = ", ".join(str(source / relative) for relative in UPSTREAM_TASKS)
    raise AdapterError(
        f"canonical task CLI is missing at the supported paths ({expected}); "
        "update the editable plugins-kit checkout or rerun setup"
    )


def source_info(runtime_record: Path | None = None) -> dict[str, str]:
    script = upstream_task(runtime_record)
    skill = script.parent.parent / "SKILL.md"
    if not skill.is_file():
        raise AdapterError(f"canonical task instructions are missing at {skill}")
    return {"script": str(script), "skill": str(skill)}


def codex_work_output(text: str) -> str:
    """Translate Claude tool-call notation without changing skill identities."""
    rendered: list[str] = []
    prefix = 'Skill(skill: "'
    for line in text.splitlines():
        if line == "== task init -- invoke each of these now, one Skill call each ==":
            rendered.append("== task init -- use each of these Codex skills now ==")
        elif line.startswith(prefix) and line.endswith('")'):
            rendered.append(f"${line[len(prefix):-2]}")
        elif line.startswith("== then: dispatch the work per orchestrate"):
            rendered.append(
                "== then: delegate the work per orchestrate using Codex "
                "background agents; do not implement inline in the main context =="
            )
        elif line.startswith("== then: start the work now, dispatched per orchestrate"):
            rendered.append(line.replace(
                "dispatched per orchestrate",
                "delegated per orchestrate using Codex background agents",
                1,
            ))
        else:
            rendered.append(line)
    return "\n".join(rendered) + ("\n" if text.endswith("\n") else "")


def run(argv: list[str]) -> int:
    if argv == ["--source-info"]:
        print(json.dumps(source_info()))
        return 0
    script = upstream_task()
    env = os.environ.copy()
    # Pinned pre-extraction revisions use this legacy guard opt-out with the
    # shared Codex runtime. Task-kit owns interpreter selection after extraction;
    # its guard uses this variable only for re-exec provenance.
    legacy_parts = UPSTREAM_TASKS[-1].parts
    legacy = script.parts[-len(legacy_parts):] == legacy_parts
    if legacy and not env.get("CLAUDE_BOOTSTRAP_DATA_ROOT"):
        env["_BOOTSTRAP_GUARD_VENV_REEXEC"] = "1"
    command = [sys.executable, str(script), *argv]
    if argv and argv[0] == "work":
        result = subprocess.run(command, env=env, text=True, capture_output=True)
        sys.stdout.write(codex_work_output(result.stdout))
        sys.stderr.write(result.stderr)
        return result.returncode
    return subprocess.run(command, env=env).returncode


def main() -> int:
    try:
        return run(sys.argv[1:])
    except AdapterError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
