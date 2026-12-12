"""Orchestrator tests (Slice A): real subprocesses, real test execution.

The fixture specs below are defined inline (one per shipped family) and
drive the full failure -> diagnosis -> fix -> green loop through the
planner/builder/checker/fixer child processes.
"""

import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from theatre import agents
from theatre.events import load_events
from theatre.orchestrator import run_spec


def shortener_spec():
    return {
        "id": "url-shortener-core",
        "title": "URL shortener core",
        "goal": "Build a small in-memory URL shortener library.",
        "builders": 2,
        "max_fix_attempts": 3,
        "tasks": [{
            "id": "shorten-resolve",
            "title": "Shorten and resolve URLs",
            "file": "shortener.py",
            "depends_on": [],
            "requirements": ["idempotent shorten", "resolve unknown -> None",
                             "invalid URL -> ValueError"],
            "examples": [],
        }],
        "tests": {
            "file": "test_project.py",
            "source": (
                "import unittest\n"
                "from shortener import URLShortener\n\n"
                "class TestShortener(unittest.TestCase):\n"
                "    def test_basic_round_trip(self):\n"
                "        s = URLShortener()\n"
                "        code = s.shorten('https://example.com/page')\n"
                "        self.assertEqual(s.resolve(code),"
                " 'https://example.com/page')\n"
                "    def test_count_reflects_distinct_urls(self):\n"
                "        s = URLShortener()\n"
                "        s.shorten('https://example.com/one')\n"
                "        s.shorten('https://example.com/one')\n"
                "        self.assertEqual(s.count(), 1)\n"
                "    def test_invalid_urls_raise_value_error(self):\n"
                "        s = URLShortener()\n"
                "        for bad in ['', 'not a url', 'example.com',"
                " 'https://', 'ftp://example.com/x', None, 123]:\n"
                "            with self.assertRaises(ValueError):\n"
                "                s.shorten(bad)\n"
                "        self.assertEqual(s.count(), 0)\n"
                "    def test_resolve_unknown_code_returns_none(self):\n"
                "        s = URLShortener()\n"
                "        self.assertIsNone(s.resolve('does-not-exist'))\n"
                "        self.assertIsNone(s.resolve(None))\n"
                "    def test_same_url_twice_same_code(self):\n"
                "        s = URLShortener()\n"
                "        self.assertEqual(s.shorten('https://example.com/a'),"
                " s.shorten('https://example.com/a'))\n"
            ),
        },
    }


def table_spec():
    return {
        "id": "markdown-table-formatter",
        "title": "Markdown table formatter",
        "builders": 1,
        "max_fix_attempts": 3,
        "tasks": [{
            "id": "format-table", "title": "Format rows", "file": "table.py",
            "depends_on": [], "requirements": [], "examples": [],
        }],
        "tests": {
            "file": "test_project.py",
            "source": (
                "import unittest\n"
                "from table import format_table\n\n"
                "class TestTable(unittest.TestCase):\n"
                "    def test_align_separators_and_cell_alignment(self):\n"
                "        self.assertEqual(\n"
                "            format_table(['L', 'C', 'Right'],"
                " [['a', 'b', 'c']], align=['left', 'centre', 'right']),\n"
                "            '| L | C | Right |\\n| :--- | :---: | ---: |\\n'"
                " '| a | b |     c |')\n"
                "    def test_basic_table(self):\n"
                "        self.assertEqual(\n"
                "            format_table(['Name', 'Age'], [['Alice', '30']]),\n"
                "            '| Name  | Age |\\n| --- | --- |\\n| Alice | 30  |')\n"
                "    def test_extra_cells_truncated(self):\n"
                "        self.assertEqual(format_table(['A', 'B'],"
                " [['1', '2', '3']]), '| A | B |\\n| --- | --- |\\n| 1 | 2 |')\n"
                "    def test_pipe_escaped(self):\n"
                "        self.assertEqual(format_table(['a|b'], [['x|y']]),"
                " '| a\\\\|b |\\n| --- |\\n| x\\\\|y |')\n"
                "    def test_ragged_row_padded(self):\n"
                "        self.assertEqual(format_table(['A', 'B'], [['1']]),"
                " '| A | B |\\n| --- | --- |\\n| 1 |   |')\n"
            ),
        },
    }


def chunker_spec():
    return {
        "id": "mini-text-chunker",
        "title": "Mini text chunker",
        "builders": 1,
        "max_fix_attempts": 3,
        "tasks": [{
            "id": "chunk-text", "title": "Chunk text", "file": "chunker.py",
            "depends_on": [], "requirements": [], "examples": [],
        }],
        "tests": {
            "file": "test_project.py",
            "source": (
                "import unittest\n"
                "from chunker import chunk_text\n\n"
                "class TestChunker(unittest.TestCase):\n"
                "    def test_exact_fit_and_one_word_chunks(self):\n"
                "        self.assertEqual(chunk_text('aa bb cc', 2),"
                " ['aa', 'bb', 'cc'])\n"
                "    def test_never_splits_mid_word(self):\n"
                "        self.assertEqual(chunk_text('alpha beta gamma delta', 11),"
                " ['alpha beta', 'gamma delta'])\n"
                "    def test_overlap_repeats_trailing_words(self):\n"
                "        self.assertEqual(\n"
                "            chunk_text('alpha beta gamma delta epsilon', 16,"
                " overlap=1),\n"
                "            ['alpha beta gamma', 'gamma delta', 'delta epsilon'])\n"
                "    def test_overlap_two_words_trimmed(self):\n"
                "        self.assertEqual(\n"
                "            chunk_text('alpha beta gamma delta epsilon', 16,"
                " overlap=2),\n"
                "            ['alpha beta gamma', 'beta gamma delta',"
                " 'delta epsilon'])\n"
            ),
        },
    }


class OrchestratorTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name) / "run"

    def tearDown(self):
        self.tmp.cleanup()

    def assert_event_log_sane(self, events):
        self.assertEqual([e["seq"] for e in events],
                         list(range(1, len(events) + 1)))
        elapsed = [e["elapsed_ms"] for e in events]
        self.assertEqual(elapsed, sorted(elapsed))
        self.assertEqual(events[0]["type"], "run_started")
        self.assertEqual(events[-1]["type"], "run_finished")

    def assert_incident_arcs(self, events, expected_incidents):
        arcs = {}
        for event in events:
            incident_id = event["data"].get("incident_id")
            if incident_id and event["type"] in (
                "mistake_detected", "diagnosis_created", "fix_started",
                "fix_applied", "fix_verified", "fix_failed",
            ):
                arcs.setdefault(incident_id, []).append(event["type"])
        self.assertEqual(len(arcs), expected_incidents)
        for incident_id, types in arcs.items():
            self.assertEqual(
                types,
                ["mistake_detected", "diagnosis_created", "fix_started",
                 "fix_applied", "fix_verified"],
                incident_id,
            )
        return arcs


class TestFullLoop(OrchestratorTestCase):
    def test_shortener_failure_diagnosis_fix_green(self):
        result = run_spec(shortener_spec(), self.out)
        self.assertEqual(result["outcome"], "green")
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["summary"]["tasks_completed"], 1)
        self.assertEqual(result["summary"]["tasks_total"], 1)
        # Naive misses: unknown resolve, idempotency/count, validation.
        self.assertEqual(result["summary"]["incidents"], 3)
        self.assertEqual(result["summary"]["incidents_fixed"], 3)
        self.assertIsNone(result["show_dir"])

        events = load_events(result["events_path"])
        self.assert_event_log_sane(events)
        self.assert_incident_arcs(events, 3)

        types = [e["type"] for e in events]
        for expected in ("spec_loaded", "plan_created", "task_assigned",
                         "task_started", "code_written", "task_completed",
                         "test_started", "test_failed", "test_passed",
                         "code_patched", "agent_started", "agent_finished"):
            self.assertIn(expected, types)

        # test_failed carries a bounded real excerpt + test name.
        failures = [e for e in events if e["type"] == "test_failed"]
        self.assertEqual(len(failures), 3)
        for failure in failures:
            self.assertLessEqual(len(failure["data"]["excerpt"]), 1200)
            self.assertTrue(failure["data"]["test_name"])

        # diagnosis carries plain-language cause + real evidence line.
        diagnoses = [e for e in events if e["type"] == "diagnosis_created"]
        self.assertEqual(len(diagnoses), 3)
        for diagnosis in diagnoses:
            self.assertTrue(diagnosis["data"]["diagnosis"])
            self.assertTrue(diagnosis["data"]["evidence"])

        # Final file hash matches the last code_patched event.
        final_source = (self.out / "shortener.py").read_text(encoding="utf-8")
        patches = [e for e in events if e["type"] == "code_patched"]
        self.assertEqual(
            patches[-1]["data"]["sha256"],
            hashlib.sha256(final_source.encode("utf-8")).hexdigest(),
        )
        # run_finished carries the contract summary fields.
        finished = events[-1]["data"]
        self.assertEqual(finished["outcome"], "green")
        self.assertEqual(finished["incidents"], 3)
        self.assertEqual(finished["incidents_fixed"], 3)

    def test_table_and_chunker_families_go_green(self):
        for spec, incidents in ((table_spec(), 3), (chunker_spec(), 2)):
            with self.subTest(spec=spec["id"]):
                out = Path(self.tmp.name) / spec["id"]
                result = run_spec(spec, out)
                self.assertEqual(result["outcome"], "green", result)
                self.assertEqual(result["summary"]["incidents"], incidents)
                self.assertEqual(
                    result["summary"]["incidents_fixed"], incidents)
                events = load_events(result["events_path"])
                self.assert_event_log_sane(events)
                self.assert_incident_arcs(events, incidents)


class TestGiveUpPaths(OrchestratorTestCase):
    def test_zero_fix_budget_gives_up_honestly(self):
        result = run_spec(shortener_spec(), self.out, max_fix_attempts=0)
        self.assertEqual(result["outcome"], "gave_up")
        self.assertEqual(result["exit_code"], 2)
        self.assertEqual(result["summary"]["incidents"], 1)
        self.assertEqual(result["summary"]["incidents_fixed"], 0)
        events = load_events(result["events_path"])
        self.assert_event_log_sane(events)
        types = [e["type"] for e in events]
        self.assertIn("run_gave_up", types)
        self.assertIn("mistake_detected", types)
        self.assertNotIn("fix_applied", types)
        self.assertEqual(events[-1]["data"]["outcome"], "gave_up")

    def test_unfixable_failure_no_diagnosis_no_patch(self):
        spec = shortener_spec()
        spec["tests"]["source"] = (
            "import unittest\n"
            "from shortener import URLShortener\n\n"
            "class TestMagic(unittest.TestCase):\n"
            "    def test_code_is_magic(self):\n"
            "        s = URLShortener()\n"
            "        self.assertEqual("
            "s.shorten('https://example.com/page'), 'magic')\n"
        )
        result = run_spec(spec, self.out)
        self.assertEqual(result["outcome"], "gave_up")
        self.assertEqual(result["exit_code"], 2)
        events = load_events(result["events_path"])
        self.assert_event_log_sane(events)
        types = [e["type"] for e in events]
        self.assertIn("fix_failed", types)
        self.assertNotIn("code_patched", types)
        diagnoses = [e for e in events if e["type"] == "diagnosis_created"]
        self.assertFalse(diagnoses[0]["data"]["matched"])
        # The generated file is untouched naive code (no blind patch).
        written = [e for e in events if e["type"] == "code_written"][0]
        final = (self.out / "shortener.py").read_text(encoding="utf-8")
        self.assertEqual(
            written["data"]["sha256"],
            hashlib.sha256(final.encode("utf-8")).hexdigest(),
        )

    def test_unknown_spec_family_fails_without_hanging(self):
        spec = shortener_spec()
        spec["id"] = "mystery-project"
        spec["tasks"][0]["id"] = "mystery-task"
        spec["tasks"][0]["file"] = "mystery.py"
        result = run_spec(spec, self.out)
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["exit_code"], 1)
        events = load_events(result["events_path"])
        self.assert_event_log_sane(events)
        types = [e["type"] for e in events]
        self.assertIn("agent_failed", types)
        self.assertIn("task_blocked", types)
        self.assertIn("run_failed", types)


class TestShowRecording(OrchestratorTestCase):
    def test_record_writes_contract_files(self):
        shows = Path(self.tmp.name) / "shows"
        result = run_spec(shortener_spec(), self.out, record_dir=shows)
        self.assertEqual(result["outcome"], "green")
        show_dir = Path(result["show_dir"])
        self.assertEqual(show_dir, shows / "url-shortener-core")

        # Recorded log is the exact run log, ending in run_finished.
        self.assertEqual(
            (show_dir / "events.jsonl").read_bytes(),
            Path(result["events_path"]).read_bytes(),
        )
        events = load_events(show_dir / "events.jsonl")
        self.assertEqual(events[-1]["type"], "run_finished")
        types = [e["type"] for e in events]
        self.assertIn("artefact_written", types)
        self.assertIn("show_recorded", types)

        metadata = json.loads(
            (show_dir / "show.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["version"], 1)
        self.assertEqual(metadata["show_id"], "url-shortener-core")
        self.assertEqual(metadata["spec_id"], "url-shortener-core")
        self.assertEqual(metadata["outcome"], "green")
        self.assertIn("recorded_at", metadata)
        self.assertGreaterEqual(metadata["duration_ms"], 0)
        self.assertEqual(metadata["events"], "events.jsonl")
        self.assertEqual(metadata["project"], "project/")
        self.assertEqual(metadata["summary"]["incidents"], 3)
        self.assertEqual(metadata["summary"]["incidents_fixed"], 3)
        roles = {a["role"] for a in metadata["agents"]}
        self.assertEqual(
            roles, {"coordinator", "planner", "builder", "checker", "fixer"})

        # Project snapshot includes generated code + acceptance tests,
        # but not the event log itself.
        self.assertTrue((show_dir / "project" / "shortener.py").exists())
        self.assertTrue((show_dir / "project" / "test_project.py").exists())
        self.assertFalse((show_dir / "project" / "events.jsonl").exists())

        index = json.loads((shows / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(index["version"], 1)
        self.assertEqual(len(index["shows"]), 1)
        entry = index["shows"][0]
        self.assertEqual(entry["show_id"], "url-shortener-core")
        self.assertEqual(entry["events"],
                         "url-shortener-core/events.jsonl")
        self.assertEqual(entry["project"], "url-shortener-core/project/")


class TestPlanner(unittest.TestCase):
    def test_independent_tasks_go_to_different_builders(self):
        spec = {
            "id": "url-shortener-core", "builders": 2,
            "tasks": [
                {"id": "a", "file": "a.py", "depends_on": []},
                {"id": "b", "file": "b.py", "depends_on": []},
                {"id": "c", "file": "c.py", "depends_on": ["a", "b"]},
            ],
        }
        plan = agents.plan_spec(spec)
        self.assertEqual([t["id"] for t in plan["tasks"]], ["a", "b", "c"])
        assignments = {t["id"]: t["assigned_to"] for t in plan["tasks"]}
        self.assertNotEqual(assignments["a"], assignments["b"])
        self.assertEqual(plan["builders"], 2)

    def test_planner_rejects_cycles_and_unknown_deps(self):
        with self.assertRaises(ValueError):
            agents.plan_spec({"id": "x", "tasks": [
                {"id": "a", "file": "a.py", "depends_on": ["b"]},
                {"id": "b", "file": "b.py", "depends_on": ["a"]},
            ]})
        with self.assertRaises(ValueError):
            agents.plan_spec({"id": "x", "tasks": [
                {"id": "a", "file": "a.py", "depends_on": ["ghost"]},
            ]})

    def test_none_out_dir_defaults_to_runs_run_id(self):
        # CLI passes out_dir=None when --out is omitted (contract default
        # runs/<run-id>/); regression test for the integration bug.
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as tmp:
            os.chdir(tmp)
            try:
                result = run_spec(shortener_spec(), None)
            finally:
                os.chdir(cwd)
            self.assertEqual(result["outcome"], "green")
            events_path = Path(tmp) / result["events_path"]
            self.assertTrue(events_path.is_file())
            self.assertEqual(events_path.parent.parent.name, "runs")
            self.assertEqual(events_path.parent.name, result["run_id"])

    def test_diagnosis_never_matches_unrelated_output(self):
        source = agents.naive_source("url-shortener-core")
        self.assertIsNone(agents.diagnose(
            "url-shortener-core", "test_code_is_magic",
            "AssertionError: 'a1b2c3d4' != 'magic'", source))


if __name__ == "__main__":
    unittest.main()
