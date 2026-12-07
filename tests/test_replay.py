import json
import tempfile
import unittest
from pathlib import Path

from logpulse.monitor import LogSource, Store, discover_precursors, evaluate_warnings
from logpulse.replay import GLOBAL, ReplayConfig, ReplayEngine
from run_demo import INCIDENT_TIME, demo_lines


def process(engine, lines, offset=0):
    for line_no, line in enumerate(lines, offset + 1):
        engine.add_line(line, "test.log", line_no)


class ReplayTests(unittest.TestCase):
    def test_future_append_and_restart_preserve_closed_windows(self):
        lines = list(demo_lines())
        split = next(i for i, line in enumerate(lines) if "014500" in line)
        prefix = ReplayEngine(ReplayConfig(), "auto")
        process(prefix, lines[:split])
        persisted = json.loads(json.dumps(prefix.snapshot()))
        resumed = ReplayEngine(prefix.config, "auto", persisted)
        process(resumed, lines[split:], offset=split)

        full = ReplayEngine(prefix.config, "auto")
        process(full, lines)
        self.assertGreater(len(prefix.windows), 30)
        self.assertEqual(prefix.windows + resumed.windows, full.windows)
        self.assertEqual(resumed.drain.snapshot(), full.drain.snapshot())

        primary = [w for w in full.windows if w["scope"] == GLOBAL]
        spike, warning, opened, recovered = [w for w in primary if w["notification"] or w["type"]]
        self.assertEqual(spike["severity"], "informational")
        self.assertEqual(warning["notification"], "early warning")
        self.assertEqual(opened["notification"], "incident opened")
        self.assertEqual(recovered["notification"], "incident recovered")
        self.assertEqual(opened["end"] - warning["end"], 600)
        self.assertEqual(opened["metrics"]["errors"]["expected"], 0)
        self.assertEqual(opened["metrics"]["errors"]["observed"], 55)
        self.assertTrue(opened["snippets"][0]["text"].startswith(f"{INCIDENT_TIME:%y%m%d %H%M%S}"))

    def test_late_line_does_not_change_scored_history(self):
        engine = ReplayEngine(ReplayConfig(), "hdfs")
        lines = list(demo_lines())
        process(engine, lines)
        before = len(engine.windows)
        process(engine, lines[:1])
        self.assertEqual(engine.counters["late"], 1)
        self.assertEqual(len(engine.windows), before)

    def test_warning_evaluation_matches_independent_scope_and_timestamp(self):
        engine = ReplayEngine(ReplayConfig(), "hdfs")
        process(engine, demo_lines())
        with tempfile.TemporaryDirectory() as directory:
            labels = Path(directory) / "incidents.csv"
            labels.write_text(
                f"timestamp,scope\n{INCIDENT_TIME.isoformat()},service:DataNode\n"
                "2024-01-01T01:55:00Z,service:AnotherService\n",
                encoding="utf-8",
            )
            result = evaluate_warnings(engine.windows, str(labels), 1800, None)
            self.assertEqual(result["incidents_warned"], 1)
            self.assertEqual(result["missed_incidents"], 1)
            self.assertEqual(result["matched_warnings"], 1)
            self.assertEqual(result["false_warnings"], 0)
            self.assertEqual(result["median_lead_minutes"], 5.317)

    def test_precursor_discovery_respects_evaluation_cutoff(self):
        engine = ReplayEngine(ReplayConfig(), "hdfs")
        process(engine, demo_lines())
        onset = next(w["end"] for w in engine.windows if w["notification"] == "incident opened")
        self.assertTrue(discover_precursors(engine.windows, 1200, None))
        self.assertEqual(discover_precursors(engine.windows, 1200, onset), [])

    def test_monitor_resumes_partial_lines_and_reads_rotated_file(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            path = out / "source.log"
            rotated = out / "source.log.1"
            config = ReplayConfig(interval=60, lateness=0, warmup=2)
            settings = {"test": True}
            records = [
                f"2024-01-01 00:0{i}:00 INFO Message {i}\n".encode() for i in range(5)
            ]
            path.write_bytes(records[0] + records[1][:-1])
            source = LogSource(path)
            engine = ReplayEngine(config, "generic")
            store = Store(out / "monitor.sqlite3")
            try:
                self.assertEqual(source.consume(engine, 100, offline=False), 1)
                store.commit(engine, source.cursor, settings)
                source.close()
                with path.open("ab") as stream:
                    stream.write(b"\n" + records[2])
                path.rename(rotated)
                path.write_bytes(records[3] + records[4])

                saved = store.read()
                source = LogSource(path, saved["cursor"])
                restored = ReplayEngine(config, "generic", saved["engine"])
                self.assertEqual(source.consume(restored, 100, offline=False), 4)
                store.commit(restored, source.cursor, settings)
                self.assertEqual(source.consume(restored, 100, offline=False), 0)
                self.assertEqual(restored.counters["lines"], 5)
                self.assertEqual(source.cursor["generation"], 1)
                self.assertEqual(source.cursor["gaps"], 0)
                self.assertEqual(len(store.windows()), 4)
            finally:
                source.close()
                store.db.close()


if __name__ == "__main__":
    unittest.main()
