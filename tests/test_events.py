"""Event log schema tests (Slice A)."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from theatre.events import EVENT_TYPES, STATUSES, EventLog, load_events


class TestEventLog(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "events.jsonl"

    def tearDown(self):
        self.tmp.cleanup()

    def make_log(self):
        return EventLog(self.path, run_id="run-1", show_id="show-1")

    def test_event_schema_and_gapless_seq(self):
        log = self.make_log()
        first = log.emit("coordinator-1", "coordinator", None,
                         "run_started", "info", "started")
        second = log.emit("builder-1", "builder", "task-1",
                          "code_written", "ok", "Wrote x.py (3 lines)",
                          {"path": "x.py", "lines": 3, "sha256": "abc"})
        log.close()

        self.assertEqual(first["seq"], 1)
        self.assertEqual(second["seq"], 2)
        for event in (first, second):
            self.assertEqual(
                set(event),
                {"seq", "ts", "elapsed_ms", "run_id", "show_id", "agent_id",
                 "role", "task_id", "type", "status", "message", "data"},
            )
            self.assertEqual(event["run_id"], "run-1")
            self.assertEqual(event["show_id"], "show-1")
            self.assertIsInstance(event["data"], dict)
            # ISO 8601 with timezone.
            parsed = datetime.fromisoformat(event["ts"])
            self.assertIsNotNone(parsed.tzinfo)
        self.assertIsNone(first["task_id"])
        self.assertEqual(first["data"], {})
        self.assertEqual(second["data"]["path"], "x.py")

        loaded = load_events(self.path)
        self.assertEqual([e["seq"] for e in loaded], [1, 2])
        self.assertEqual(loaded[1]["message"], "Wrote x.py (3 lines)")

    def test_elapsed_ms_is_monotonic(self):
        log = self.make_log()
        events = [
            log.emit("coordinator-1", "coordinator", None,
                     "run_started", "info", "a"),
            log.emit("planner-1", "planner", None,
                     "plan_created", "ok", "b"),
            log.emit("coordinator-1", "coordinator", None,
                     "run_finished", "ok", "c"),
        ]
        log.close()
        elapsed = [e["elapsed_ms"] for e in events]
        self.assertEqual(elapsed, sorted(elapsed))
        self.assertGreaterEqual(elapsed[0], 0)

    def test_events_are_flushed_for_live_polling(self):
        log = self.make_log()
        log.emit("coordinator-1", "coordinator", None,
                 "run_started", "info", "started")
        # Readable from disk before the log is closed.
        lines = self.path.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0])["type"], "run_started")
        log.close()

    def test_unknown_type_status_and_role_rejected(self):
        log = self.make_log()
        with self.assertRaises(ValueError):
            log.emit("builder-1", "builder", None,
                     "exploded", "ok", "nope")
        with self.assertRaises(ValueError):
            log.emit("builder-1", "builder", None,
                     "code_written", "great", "nope")
        with self.assertRaises(ValueError):
            log.emit("boss-1", "boss", None,
                     "code_written", "ok", "nope")
        with self.assertRaises(ValueError):
            log.emit("builder-1", "builder", None,
                     "code_written", "ok", "nope", data=["not", "a", "dict"])
        log.close()
        # Rejected emits must not consume sequence numbers or write lines.
        self.assertEqual(load_events(self.path), [])

    def test_contract_enums(self):
        for expected in ("run_started", "run_finished", "run_gave_up",
                         "mistake_detected", "diagnosis_created",
                         "fix_verified", "show_recorded"):
            self.assertIn(expected, EVENT_TYPES)
        self.assertEqual(
            STATUSES,
            {"info", "working", "ok", "warning", "failed", "fixed", "skipped"},
        )

    def test_load_events_skips_blank_lines(self):
        log = self.make_log()
        log.emit("coordinator-1", "coordinator", None,
                 "run_started", "info", "started")
        log.close()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write("\n")
        self.assertEqual(len(load_events(self.path)), 1)


if __name__ == "__main__":
    unittest.main()
