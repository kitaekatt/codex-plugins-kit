import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "plugins" / "awesome-kit" / "scripts" / "task.py"
SPEC = importlib.util.spec_from_file_location("codex_task_adapter", MODULE_PATH)
adapter = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(adapter)


class TaskAdapterTests(unittest.TestCase):
    def test_runtime_environment_does_not_fabricate_redirect(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            adapter, "upstream_task", return_value=Path("canonical.py")
        ), mock.patch.object(adapter.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(adapter.run(["validate"]), 0)
        env = run.call_args.kwargs["env"]
        self.assertNotIn("CLAUDE_BOOTSTRAP_DATA_ROOT", env)
        self.assertNotIn("_BOOTSTRAP_GUARD_VENV_REEXEC", env)

    def test_pinned_legacy_layout_keeps_its_runtime_opt_out(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            adapter, "upstream_task", return_value=Path("source/plugins/awesome-kit/skills/task/scripts/task.py")
        ), mock.patch.object(adapter.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(adapter.run(["validate"]), 0)
        self.assertEqual(run.call_args.kwargs["env"]["_BOOTSTRAP_GUARD_VENV_REEXEC"], "1")

    def test_current_task_layout_leaves_interpreter_selection_upstream(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(
            adapter, "upstream_task", return_value=Path("source/plugins/task-kit/skills/task/scripts/task.py")
        ), mock.patch.object(adapter.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertEqual(adapter.run(["answers", "protocols", "--format", "json"]), 0)
        self.assertNotIn("_BOOTSTRAP_GUARD_VENV_REEXEC", run.call_args.kwargs["env"])
        self.assertEqual(run.call_args.args[0][2:], ["answers", "protocols", "--format", "json"])

    def test_runtime_environment_preserves_real_redirect(self) -> None:
        with mock.patch.dict(os.environ, {"CLAUDE_BOOTSTRAP_DATA_ROOT": "real-dev"}, clear=True), mock.patch.object(
            adapter, "upstream_task", return_value=Path("canonical.py")
        ), mock.patch.object(adapter.subprocess, "run") as run:
            run.return_value.returncode = 0
            adapter.run(["validate"])
        self.assertEqual(run.call_args.kwargs["env"]["CLAUDE_BOOTSTRAP_DATA_ROOT"], "real-dev")
        self.assertNotIn("_BOOTSTRAP_GUARD_VENV_REEXEC", run.call_args.kwargs["env"])

    def test_valid_redirect_selects_its_interpreter(self) -> None:
        upstream = ROOT.parent / "plugins-kit" / "plugins" / "bootstrap" / "bootstrap_lib"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            interpreter = root / "data-dev" / "plugins-kit" / "awesome-kit" / ".venv" / "bin" / "python"
            interpreter.parent.mkdir(parents=True)
            interpreter.write_text("", encoding="utf-8")
            script = root / "consumer.py"
            script.write_text(
                "import sys\n"
                f"sys.path.insert(0, {str(upstream)!r})\n"
                "import bootstrap_guard as guard\n"
                "guard._is_windows = lambda: False\n"
                "def selected(path, args):\n"
                f"    assert path == {str(interpreter)!r}\n"
                "    print(path)\n"
                "    raise SystemExit(0)\n"
                "guard.os.execv = selected\n"
                "guard.reexec_under_plugin_venv('awesome-kit')\n"
                "raise SystemExit(9)\n", encoding="utf-8"
            )
            with mock.patch.dict(os.environ, {"CLAUDE_BOOTSTRAP_DATA_ROOT": str(root / "data-dev")}, clear=True), mock.patch.object(
                adapter, "upstream_task", return_value=script
            ):
                self.assertEqual(adapter.run(["work"]), 0)

    def test_real_redirect_preserves_inherited_guard(self) -> None:
        original = {"CLAUDE_BOOTSTRAP_DATA_ROOT": "real-dev", "_BOOTSTRAP_GUARD_VENV_REEXEC": "inherited"}
        with mock.patch.dict(os.environ, original, clear=True), mock.patch.object(
            adapter, "upstream_task", return_value=Path("canonical.py")
        ), mock.patch.object(adapter.subprocess, "run") as run:
            run.return_value.returncode = 0
            adapter.run(["validate"])
        self.assertEqual(run.call_args.kwargs["env"], original)

    def test_real_missing_redirect_refuses_before_production_import(self) -> None:
        upstream = ROOT.parent / "plugins-kit" / "plugins" / "bootstrap" / "bootstrap_lib"
        self.assertTrue((upstream / "bootstrap_guard.py").is_file())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            marker = root / "production-imported"
            package = root / "bootstrap_lib"
            package.mkdir()
            (package / "__init__.py").write_text(
                f"from pathlib import Path\nPath({str(marker)!r}).touch()\n", encoding="utf-8"
            )
            script = root / "consumer.py"
            script.write_text(
                "import sys\n"
                f"sys.path.insert(0, {str(upstream)!r})\n"
                "from bootstrap_guard import reexec_under_plugin_venv\n"
                "reexec_under_plugin_venv('awesome-kit')\n"
                f"sys.path.insert(0, {str(root)!r})\n"
                "import bootstrap_lib\n", encoding="utf-8"
            )
            redirected = root / "real-dev"
            with mock.patch.dict(os.environ, {"CLAUDE_BOOTSTRAP_DATA_ROOT": str(redirected)}), mock.patch.object(
                adapter, "upstream_task", return_value=script
            ), mock.patch.object(adapter.subprocess, "run", wraps=subprocess.run) as run:
                self.assertEqual(adapter.run(["work"]), 2)
            self.assertEqual(run.call_args.kwargs["env"]["CLAUDE_BOOTSTRAP_DATA_ROOT"], str(redirected))
            self.assertFalse(marker.exists())

    def test_resolves_canonical_cli_from_runtime_record(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "plugins/task-kit/skills/task/scripts/task.py"
            script.parent.mkdir(parents=True)
            script.write_text("# canonical\n", encoding="utf-8")
            (script.parent.parent / "SKILL.md").write_text("# Task\n", encoding="utf-8")
            record = root / "runtime.json"
            record.write_text(json.dumps({"pluginsKit": str(root)}), encoding="utf-8")
            with mock.patch.object(adapter, "RUNTIME_RECORD", record):
                self.assertEqual(adapter.upstream_task(), script)

    def test_current_task_layout_precedes_pinned_legacy_layout(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            scripts = [
                root / "plugins/task-kit/skills/task/scripts/task.py",
                root / "plugins/awesome-kit/skills/task/scripts/task.py",
            ]
            for script in scripts:
                script.parent.mkdir(parents=True)
                script.write_text("# canonical\n", encoding="utf-8")
                (script.parent.parent / "SKILL.md").write_text("# Task\n", encoding="utf-8")
            record = root / "runtime.json"
            record.write_text(json.dumps({"pluginsKit": str(root)}), encoding="utf-8")
            with mock.patch.object(adapter, "RUNTIME_RECORD", record):
                self.assertEqual(adapter.upstream_task(), scripts[0])

    def test_pinned_legacy_task_layout_remains_supported(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "plugins/awesome-kit/skills/task/scripts/task.py"
            script.parent.mkdir(parents=True)
            script.write_text("# legacy canonical\n", encoding="utf-8")
            skill = script.parent.parent / "SKILL.md"
            skill.write_text("# Task\n", encoding="utf-8")
            record = root / "runtime.json"
            record.write_text(json.dumps({"pluginsKit": str(root)}), encoding="utf-8")
            self.assertEqual(adapter.source_info(record), {"script": str(script), "skill": str(skill)})

    def test_source_info_reports_canonical_instructions_without_running_cli(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "plugins/task-kit/skills/task/scripts/task.py"
            script.parent.mkdir(parents=True)
            script.write_text("raise SystemExit('must not run')\n", encoding="utf-8")
            skill = script.parent.parent / "SKILL.md"
            skill.write_text("# Task\n", encoding="utf-8")
            record = root / "runtime.json"
            record.write_text(json.dumps({"pluginsKit": str(root)}), encoding="utf-8")
            output = io.StringIO()
            with mock.patch.object(adapter, "RUNTIME_RECORD", record), mock.patch("sys.stdout", output):
                self.assertEqual(adapter.run(["--source-info"]), 0)
            self.assertEqual(json.loads(output.getvalue()), {"script": str(script), "skill": str(skill)})

    def test_missing_canonical_instructions_are_a_runtime_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "plugins/task-kit/skills/task/scripts/task.py"
            script.parent.mkdir(parents=True)
            script.write_text("# canonical\n", encoding="utf-8")
            record = root / "runtime.json"
            record.write_text(json.dumps({"pluginsKit": str(root)}), encoding="utf-8")
            with self.assertRaisesRegex(adapter.AdapterError, "SKILL.md"):
                adapter.source_info(record)

    def test_missing_canonical_cli_names_both_supported_layouts(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            record = root / "runtime.json"
            record.write_text(json.dumps({"pluginsKit": str(root)}), encoding="utf-8")
            with mock.patch.object(adapter, "RUNTIME_RECORD", record):
                with self.assertRaisesRegex(adapter.AdapterError, "task-kit.*awesome-kit"):
                    adapter.upstream_task()

    def test_missing_runtime_has_actionable_error(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "runtime.json"
            with mock.patch.object(adapter, "RUNTIME_RECORD", missing):
                with self.assertRaisesRegex(adapter.AdapterError, "run codex-plugins-kit's setup"):
                    adapter.upstream_task()

    def test_work_output_uses_codex_notation_and_preserves_identity(self):
        original = (
            "== task init -- invoke each of these now, one Skill call each ==\n"
            'Skill(skill: "awesome-kit:orchestrate")\n'
            'Skill(skill: "home-domain")\n'
            "agent_hint: general-purpose\n"
            "== then: dispatch the work per orchestrate -- do not implement inline in the main context ==\n"
        )
        rendered = adapter.codex_work_output(original)
        self.assertIn("$awesome-kit:orchestrate", rendered)
        self.assertIn("$home-domain", rendered)
        self.assertNotIn("Skill(skill:", rendered)
        self.assertIn("Codex background agents", rendered)
        self.assertIn("agent_hint: general-purpose", rendered)

    def test_current_work_directive_keeps_the_upstream_stopping_rule(self) -> None:
        original = (
            "== then: start the work now, dispatched per orchestrate -- do not implement inline "
            "in the main context; end the turn for the user when the task is blocked or its "
            "CLAUDE.md claims the decision ==\n"
        )
        rendered = adapter.codex_work_output(original)
        self.assertIn("Codex background agents", rendered)
        self.assertIn("end the turn for the user when the task is blocked", rendered)

    def test_skill_resolves_the_canonical_contract(self) -> None:
        text = (ROOT / "plugins" / "awesome-kit" / "skills" / "task" / "SKILL.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("--source-info", text)
        self.assertIn("CLAUDE.md", text)
        self.assertIn("runtime.json", text)
        self.assertNotIn("task_system", text)


if __name__ == "__main__":
    unittest.main()
