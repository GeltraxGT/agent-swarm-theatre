"""Slice C tests: specs on disk + CLI behaviour.

Stdlib unittest, no network (the serve test binds 127.0.0.1 port 0).
The orchestrator (Slice A) is stubbed via ``sys.modules`` so these tests
pass with or without it present.
"""

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from theatre import cli  # noqa: E402

EXPECTED_SPECS = {
    "url-shortener-core": {"builders": 2, "task": "shorten-resolve",
                           "file": "shortener.py"},
    "markdown-table-formatter": {"builders": 1, "task": "format-table",
                                 "file": "table.py"},
    "mini-text-chunker": {"builders": 1, "task": "chunk-text",
                          "file": "chunker.py"},
}


def run_main(argv):
    """Call cli.main capturing stdout/stderr; return (code, out, err)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue(), err.getvalue()


class TestSpecsOnDisk(unittest.TestCase):
    def test_three_specs_parse_with_schema_fields(self):
        for spec_id, expected in EXPECTED_SPECS.items():
            with self.subTest(spec=spec_id):
                path = REPO_ROOT / "specs" / f"{spec_id}.json"
                self.assertTrue(path.is_file(), f"missing {path}")
                spec = json.loads(path.read_text(encoding="utf-8"))
                # Full contract validation must accept every shipped spec.
                cli.validate_spec(spec, source=str(path))
                self.assertEqual(spec["id"], spec_id)
                self.assertEqual(spec["builders"], expected["builders"])
                self.assertEqual(spec["max_fix_attempts"], 3)
                self.assertEqual(len(spec["tasks"]), 1)
                task = spec["tasks"][0]
                self.assertEqual(task["id"], expected["task"])
                self.assertEqual(task["file"], expected["file"])
                self.assertEqual(task["depends_on"], [])
                self.assertTrue(task["requirements"])
                self.assertTrue(task["examples"])
                self.assertEqual(spec["tests"]["file"], "test_project.py")
                source = spec["tests"]["source"]
                self.assertIn("unittest", source)
                compile(source, spec["tests"]["file"], "exec")


class TestSpecResolution(unittest.TestCase):
    def test_resolve_by_id(self):
        for spec_id in EXPECTED_SPECS:
            path = cli.resolve_spec(spec_id)
            self.assertEqual(path, REPO_ROOT / "specs" / f"{spec_id}.json")
            self.assertEqual(cli.load_spec(path)["id"], spec_id)

    def test_resolve_by_path(self):
        path = REPO_ROOT / "specs" / "mini-text-chunker.json"
        self.assertEqual(cli.resolve_spec(str(path)), path)

    def test_unknown_id_and_path_raise_spec_error(self):
        with self.assertRaises(cli.SpecError):
            cli.resolve_spec("no-such-spec")
        with self.assertRaises(cli.SpecError):
            cli.resolve_spec("/nonexistent/dir/spec.json")

    def test_invalid_spec_files_raise_spec_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            malformed = Path(tmp) / "bad.json"
            malformed.write_text("{not json", encoding="utf-8")
            with self.assertRaises(cli.SpecError):
                cli.load_spec(malformed)

            incomplete = Path(tmp) / "incomplete.json"
            incomplete.write_text(json.dumps({"id": "x"}), encoding="utf-8")
            with self.assertRaises(cli.SpecError):
                cli.load_spec(incomplete)

            bad_builders = Path(tmp) / "builders.json"
            spec = json.loads(
                (REPO_ROOT / "specs" / "mini-text-chunker.json")
                .read_text(encoding="utf-8"))
            spec["builders"] = 5
            bad_builders.write_text(json.dumps(spec), encoding="utf-8")
            with self.assertRaises(cli.SpecError):
                cli.load_spec(bad_builders)


class TestUsageAndHelp(unittest.TestCase):
    def test_help_exit_zero(self):
        code, out, _ = run_main(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("run", out)
        self.assertIn("serve", out)

    def test_no_args_exit_one_with_usage(self):
        code, _, err = run_main([])
        self.assertEqual(code, 1)
        self.assertIn("usage", err.lower())

    def test_bad_command_and_bad_option_exit_one(self):
        self.assertEqual(run_main(["dance"])[0], 1)
        self.assertEqual(run_main(["run"])[0], 1)
        self.assertEqual(run_main(["run", "mini-text-chunker",
                                   "--max-fix-attempts", "lots"])[0], 1)
        self.assertEqual(run_main(["serve", "--port", "99999"])[0], 1)

    def test_run_unknown_spec_exit_one(self):
        code, _, err = run_main(["run", "no-such-spec"])
        self.assertEqual(code, 1)
        self.assertIn("no-such-spec", err)

    def test_run_invalid_spec_path_exit_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.json"
            bad.write_text(json.dumps({"id": "x"}), encoding="utf-8")
            code, _, err = run_main(["run", str(bad)])
            self.assertEqual(code, 1)
            self.assertIn("error", err.lower())

    def test_run_negative_max_fix_attempts_exit_one(self):
        code, _, _ = run_main(["run", "mini-text-chunker",
                               "--max-fix-attempts", "-1"])
        self.assertEqual(code, 1)


class StubOrchestratorMixin:
    """Install a fake theatre.orchestrator module; restore afterwards."""

    def install_stub(self, result=None, side_effect=None):
        calls = []

        def fake_run_spec(spec, out_dir, record_dir=None, max_fix_attempts=None):
            calls.append({
                "spec": spec,
                "out_dir": out_dir,
                "record_dir": record_dir,
                "max_fix_attempts": max_fix_attempts,
            })
            if side_effect is not None:
                raise side_effect
            return result

        module = types.ModuleType("theatre.orchestrator")
        module.run_spec = fake_run_spec
        sentinel = object()
        previous = sys.modules.get("theatre.orchestrator", sentinel)
        sys.modules["theatre.orchestrator"] = module

        def restore():
            if previous is sentinel:
                sys.modules.pop("theatre.orchestrator", None)
            else:
                sys.modules["theatre.orchestrator"] = previous

        self.addCleanup(restore)
        return calls


GREEN_RESULT = {
    "outcome": "green",
    "exit_code": 0,
    "run_id": "20261212-mini-text-chunker-abc123",
    "events_path": "runs/20261212-mini-text-chunker-abc123/events.jsonl",
    "show_dir": "shows/mini-text-chunker",
    "summary": {"tasks_completed": 1, "tasks_total": 1,
                "incidents": 1, "incidents_fixed": 1},
}


class TestRunCommand(StubOrchestratorMixin, unittest.TestCase):
    def test_green_outcome_exit_zero_options_passed_through(self):
        calls = self.install_stub(result=dict(GREEN_RESULT))
        code, out, _ = run_main([
            "run", "mini-text-chunker",
            "--out", "runs/custom",
            "--record", "shows",
            "--max-fix-attempts", "5",
        ])
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        call = calls[0]
        self.assertEqual(call["spec"]["id"], "mini-text-chunker")
        self.assertEqual(call["out_dir"], Path("runs/custom"))
        self.assertEqual(call["record_dir"], Path("shows"))
        self.assertEqual(call["max_fix_attempts"], 5)
        self.assertIn("green", out)
        self.assertIn("Tasks: 1/1", out)
        self.assertIn("Incidents: 1/1 fixed", out)
        self.assertIn("events.jsonl", out)
        self.assertIn("shows/mini-text-chunker", out)
        self.assertIn("theatre serve", out)

    def test_defaults_pass_none_for_orchestrator_to_decide(self):
        calls = self.install_stub(result=dict(GREEN_RESULT, show_dir=None))
        code, out, _ = run_main(["run", "url-shortener-core"])
        self.assertEqual(code, 0)
        self.assertIsNone(calls[0]["out_dir"])
        self.assertIsNone(calls[0]["record_dir"])
        self.assertIsNone(calls[0]["max_fix_attempts"])
        self.assertNotIn("Show:", out)

    def test_gave_up_outcome_exit_two(self):
        result = dict(GREEN_RESULT, outcome="gave_up", exit_code=2,
                      summary={"tasks_completed": 0, "tasks_total": 1,
                               "incidents": 2, "incidents_fixed": 1})
        self.install_stub(result=result)
        code, out, _ = run_main(["run", "markdown-table-formatter"])
        self.assertEqual(code, 2)
        self.assertIn("gave_up", out)
        self.assertIn("Incidents: 1/2 fixed", out)

    def test_failed_outcome_exit_two(self):
        self.install_stub(result=dict(GREEN_RESULT, outcome="failed",
                                      exit_code=2))
        code, _, _ = run_main(["run", "mini-text-chunker"])
        self.assertEqual(code, 2)

    def test_orchestrator_exception_exit_one(self):
        self.install_stub(side_effect=OSError("disk full"))
        code, _, err = run_main(["run", "mini-text-chunker"])
        self.assertEqual(code, 1)
        self.assertIn("disk full", err)

    def test_run_by_spec_path(self):
        calls = self.install_stub(result=dict(GREEN_RESULT))
        path = str(REPO_ROOT / "specs" / "url-shortener-core.json")
        code, _, _ = run_main(["run", path])
        self.assertEqual(code, 0)
        self.assertEqual(calls[0]["spec"]["id"], "url-shortener-core")
        self.assertEqual(calls[0]["spec"]["builders"], 2)


class TestServe(unittest.TestCase):
    def test_make_server_serves_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "hello.txt").write_text("theatre", encoding="utf-8")
            server = cli.make_server(0, Path(tmp))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                with urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/hello.txt", timeout=5) as resp:
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.read().decode("utf-8"), "theatre")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


class TestEntryPoints(unittest.TestCase):
    def test_bin_theatre_is_executable_and_shows_help(self):
        script = REPO_ROOT / "bin" / "theatre"
        self.assertTrue(script.is_file())
        self.assertTrue(script.stat().st_mode & 0o111,
                        "bin/theatre must be executable")
        proc = subprocess.run([str(script), "--help"], capture_output=True,
                              text=True, timeout=30, cwd="/tmp")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("run", proc.stdout)

    def test_python_m_theatre_help(self):
        proc = subprocess.run([sys.executable, "-m", "theatre", "--help"],
                              capture_output=True, text=True, timeout=30,
                              cwd=str(REPO_ROOT))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("serve", proc.stdout)

    def test_python_m_theatre_no_args_exit_one(self):
        proc = subprocess.run([sys.executable, "-m", "theatre"],
                              capture_output=True, text=True, timeout=30,
                              cwd=str(REPO_ROOT))
        self.assertEqual(proc.returncode, 1)


if __name__ == "__main__":
    unittest.main()
