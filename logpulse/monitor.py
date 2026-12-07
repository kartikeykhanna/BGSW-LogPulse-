"""Local file ingestion and atomic checkpoints for the chronological engine."""
from __future__ import annotations

import csv
import fcntl
import json
import os
import sqlite3
import stat
import time
from collections import Counter, defaultdict, deque
from dataclasses import asdict
from pathlib import Path
from statistics import median

import pandas as pd

from . import detect, formats
from .replay import GLOBAL, ReplayEngine, ReplayConfig, timestamp


SCHEMA = """
CREATE TABLE IF NOT EXISTS checkpoint (
    id INTEGER PRIMARY KEY CHECK (id = 1), data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS windows (
    start INTEGER NOT NULL, scope TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (start, scope)
);
CREATE TABLE IF NOT EXISTS sessions (
    session TEXT NOT NULL, event TEXT NOT NULL, count INTEGER NOT NULL, PRIMARY KEY (session, event)
);
CREATE TABLE IF NOT EXISTS session_labels (
    session TEXT PRIMARY KEY, label INTEGER NOT NULL
);
"""


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        self.db.executescript(SCHEMA)

    def read(self) -> dict:
        result = self.db.execute("SELECT data FROM checkpoint WHERE id = 1").fetchone()
        return json.loads(result[0]) if result else {}

    def commit(self, engine: ReplayEngine, cursor: dict, settings: dict, save_checkpoint: bool = True) -> None:
        with self.db:
            self.db.executemany(
                "INSERT INTO windows VALUES (?, ?, ?)",
                ((w["start"], w["scope"], json.dumps(w, allow_nan=False)) for w in engine.windows),
            )
            self.db.executemany(
                """INSERT INTO sessions VALUES (?, ?, ?)
                   ON CONFLICT(session, event) DO UPDATE SET count = count + excluded.count""",
                ((session, event, count) for (session, event), count in engine.session_counts.items()),
            )
            self.db.executemany(
                """INSERT INTO session_labels VALUES (?, ?)
                   ON CONFLICT(session) DO UPDATE SET label = max(label, excluded.label)""",
                engine.session_labels.items(),
            )
            if save_checkpoint:
                data = {"engine": engine.snapshot(), "cursor": cursor, "settings": settings}
                self.db.execute("INSERT OR REPLACE INTO checkpoint VALUES (1, ?)", (json.dumps(data, allow_nan=False),))
        engine.windows.clear()
        engine.session_counts.clear()
        engine.session_labels.clear()

    def windows(self) -> list[dict]:
        return [json.loads(row[0]) for row in self.db.execute("SELECT data FROM windows ORDER BY start, scope")]

    def score_sessions(self, fmt: str, labels: str | None) -> tuple:
        counts = pd.read_sql_query("SELECT session AS session_id, event, count FROM sessions", self.db)
        if counts["session_id"].nunique() < 20:
            return None, None
        matrix = counts.pivot(index="session_id", columns="event", values="count").fillna(0)
        scores = detect.score_session_counts(matrix).join(matrix.sum(axis=1).astype(int).rename("lines"))
        scores = scores.sort_values("if_score", ascending=False)
        if labels:
            labelled = formats.load_labels(scores.reset_index(), fmt, labels).set_index("session_id")
            scores["label"] = labelled["label"]
        else:
            truth = pd.read_sql_query("SELECT * FROM session_labels", self.db).set_index("session")["label"]
            if not truth.empty:
                scores["label"] = truth.reindex(scores.index)
        if "label" in scores:
            known = scores.dropna(subset=["label"])
            if not known.empty:
                return scores, detect.evaluate(known["is_anomaly"], known["label"])
        return scores, None


def identity(info: os.stat_result) -> list[int]:
    return [info.st_dev, info.st_ino]


class LogSource:
    def __init__(self, path: Path, cursor: dict | None = None):
        self.path = path
        self.cursor = cursor or {"identity": None, "offset": 0, "line": 0, "generation": 0, "tail": "", "gaps": 0}
        self.cursor["path"] = str(path)
        self.stream = None

    def open(self) -> bool:
        """Continue a renamed file if still present, then switch to the new file."""
        if self.stream is not None:
            return True
        expected = self.cursor["identity"]
        current = self._stat_identity(self.path)
        origin = self.path
        if expected and expected != current:
            rotated = next((p for p in self.path.parent.iterdir() if self._stat_identity(p) == expected), None)
            if rotated is None:
                if current is None:
                    return False
                self.cursor["gaps"] += 1
            else:
                origin = rotated
        if self._stat_identity(origin) is None:
            return False
        try:
            self.stream = origin.open("rb")
        except FileNotFoundError:
            return False
        opened = identity(os.fstat(self.stream.fileno()))
        if opened != expected:
            self.reset(opened, new_generation=expected is not None)
        elif self.was_truncated():
            self.cursor["gaps"] += 1
            self.reset(opened, new_generation=True)
        self.stream.seek(self.cursor["offset"])
        return True

    @staticmethod
    def _stat_identity(path: Path) -> list[int] | None:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        return identity(info) if stat.S_ISREG(info.st_mode) else None

    def was_truncated(self) -> bool:
        offset = self.cursor["offset"]
        if os.fstat(self.stream.fileno()).st_size < offset:
            return True
        tail = bytes.fromhex(self.cursor["tail"])
        self.stream.seek(offset - len(tail))
        changed = self.stream.read(len(tail)) != tail
        self.stream.seek(offset)
        return changed

    def reset(self, file_id: list[int], new_generation: bool) -> None:
        self.cursor.update(identity=file_id, offset=0, line=0, tail="",
                           generation=self.cursor["generation"] + int(new_generation))
        self.stream.seek(0)

    def consume(self, engine: ReplayEngine, limit: int, offline: bool) -> int:
        read = 0
        while read < limit and self.open():
            if not offline and self.was_truncated():
                self.cursor["gaps"] += 1
                self.reset(self.cursor["identity"], new_generation=True)
            tail = bytes.fromhex(self.cursor["tail"])
            incomplete = False
            while read < limit:
                data = self.stream.readline()
                if not data:
                    break
                if not offline and not data.endswith(b"\n"):
                    self.stream.seek(self.cursor["offset"])
                    incomplete = True
                    break
                read += 1
                self.cursor["line"] += 1
                self.cursor["offset"] += len(data)
                tail = (tail + data)[-64:]
                engine.add_line(data.rstrip(b"\r\n").decode("utf-8", errors="replace"),
                                str(self.stream.name), self.cursor["line"], self.cursor["generation"])
            self.cursor["tail"] = tail.hex()
            current = self._stat_identity(self.path)
            if offline or read == limit or current is None or current == self.cursor["identity"]:
                break
            # The old file was drained through its last complete line.
            self.cursor["gaps"] += int(incomplete)
            self.close()
            self.cursor["generation"] += 1
            self.cursor.update(identity=None, offset=0, line=0, tail="")
        return read

    def close(self) -> None:
        if self.stream is not None:
            self.stream.close()
            self.stream = None


def parse_time(text: str) -> int:
    instant = pd.Timestamp(text)
    if pd.isna(instant):
        raise ValueError("Incident times must be valid timestamps.")
    return int(instant.timestamp()) if instant.tzinfo else int(instant.tz_localize("UTC").timestamp())


def evaluate_warnings(windows: list[dict], labels: str, horizon: int, evaluation_start: str | None) -> dict:
    """Match same-scope warnings to independent incidents once, in chronological order."""
    with open(labels, newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if not {"timestamp", "scope"}.issubset(reader.fieldnames or []):
            raise ValueError("Incident CSV must have timestamp and scope columns.")
        truth = sorted({(parse_time(row["timestamp"]), row["scope"].strip()) for row in reader})
    if any(not scope for _, scope in truth):
        raise ValueError("Incident CSV scope cannot be empty. Use all, service:<name>, or component:<name>.")
    if not windows:
        return {"status": "No closed windows to evaluate."}
    start = parse_time(evaluation_start) if evaluation_start else windows[0]["start"]
    stop = windows[-1]["end"]
    if stop - start <= horizon:
        return {"status": "Evaluation needs more than one full warning horizon."}
    scopes = {scope for _, scope in truth} or {GLOBAL}
    warnings = [
        (w["end"], w["scope"]) for w in windows
        if w["notification"] == "early warning" and w["scope"] in scopes and start <= w["end"] <= stop
    ]
    pending = defaultdict(deque)
    for warning in warnings:
        pending[warning[1]].append(warning)
    outcomes = [(time, scope) for time, scope in truth if start < time <= stop]
    used = set()
    matched = {}
    for incident in outcomes:
        instant, scope = incident
        candidates = pending[scope]
        while candidates and instant - candidates[0][0] > horizon:
            candidates.popleft()
        if candidates and candidates[0][0] < instant:
            warning = candidates.popleft()
            used.add(warning)
            matched[incident] = round((instant - warning[0]) / 60, 3)
    eligible = {incident for incident in outcomes if start + horizon <= incident[0]}
    recalled = eligible.intersection(matched)
    unmatched = set(warnings) - used
    false = sum(stop - end >= horizon for end, _ in unmatched)
    days = (stop - start - horizon) / 86400
    return {
        "status": "Evaluated against timestamped incident labels",
        "evaluation_start": timestamp(start), "observed_through": timestamp(stop),
        "horizon_minutes": horizon / 60, "scopes": sorted(scopes),
        "warnings": len(warnings), "matched_warnings": len(used), "false_warnings": false,
        "warnings_with_incomplete_followup": len(unmatched) - false,
        "warning_precision": round(len(used) / (len(used) + false), 3) if len(used) + false else None,
        "false_warnings_per_day": round(false / days, 3), "eligible_incidents": len(eligible),
        "incidents_warned": len(recalled), "missed_incidents": len(eligible) - len(recalled),
        "incident_recall": round(len(recalled) / len(eligible), 3) if eligible else None,
        "median_lead_minutes": median(matched[i] for i in recalled) if recalled else None,
    }


def discover_precursors(windows: list[dict], horizon: int, cutoff: int | None) -> list[dict]:
    """Compare earlier windows with quiet windows without changing the replay's decisions."""
    by_scope = defaultdict(list)
    for window in windows:
        if cutoff is None or window["end"] < cutoff:
            by_scope[window["scope"]].append(window)

    candidates = []
    for scope, rows in by_scope.items():
        before = set()
        quiet = set()
        for index, row in enumerate(rows):
            if row["notification"] == "incident opened":
                cursor = index - 1
                while cursor >= 0 and row["end"] - rows[cursor]["end"] <= horizon:
                    before.add(cursor)
                    cursor -= 1
            elif row["severity"] == "normal" and row["incident"] is None:
                quiet.add(index)
        before = {i for i in before if rows[i]["incident"] is None and rows[i].get("events")}
        quiet = {i for i in quiet - before if rows[i].get("events")}
        if min(len(before), len(quiet)) < 3:
            continue
        prior_events = Counter(event for i in before for event in rows[i]["events"])
        quiet_events = Counter(event for i in quiet for event in rows[i]["events"])
        for event, occurrences in prior_events.items():
            prior_rate = occurrences / len(before)
            quiet_rate = quiet_events[event] / len(quiet)
            lift = (prior_rate + 0.01) / (quiet_rate + 0.01)
            if prior_rate >= 0.2 and lift >= 1.5:
                candidates.append({"scope": scope, "event": event, "before": round(prior_rate, 3),
                                   "quiet": round(quiet_rate, 3), "lift": round(lift, 2)})
    return sorted(candidates, key=lambda row: (-row["lift"], -row["before"], row["scope"], row["event"]))[:30]


def run_chronological(args, out: Path, config: ReplayConfig) -> None:
    from .replay_report import write_report

    out.mkdir(parents=True, exist_ok=True)
    offline = args.mode == "replay"
    store_path = out / ("replay.sqlite3" if offline else "monitor.sqlite3")
    source_path = Path(args.input).resolve()
    settings = {"source": str(source_path), "format": args.format, "engine": asdict(config)}
    with (out / ".logpulse.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError(f"Another LogPulse run is using {out}. Choose another --out directory.") from error
        store = Store(Path(":memory:") if offline else store_path)
        state = store.read()
        if state and state["settings"] != settings:
            store.db.close()
            raise ValueError("Monitor settings differ from its checkpoint. Choose a new --out directory.")
        engine = ReplayEngine(config, args.format, state.get("engine"), collect_sessions=offline)
        source = LogSource(source_path, state.get("cursor"))
        left = args.max_lines
        refresh = True
        try:
            if not offline:
                print(f"Monitoring {source_path}. Reports update when windows close.", flush=True)
            while True:
                changed = False
                while left is None or left > 0:
                    batch = min(left, 10000) if left is not None else 10000
                    count = source.consume(engine, batch, offline)
                    changed |= bool(engine.windows)
                    if count:
                        store.commit(engine, source.cursor, settings, save_checkpoint=not offline)
                    if left is not None:
                        left -= count
                    if count < batch:
                        break
                if not offline and not args.once:
                    engine.advance(int(time.time()) - config.lateness)
                changed |= bool(engine.windows)
                store.commit(engine, source.cursor, settings)
                if offline or changed or args.once or refresh:
                    windows = store.windows()
                    session_scores, session_validation = store.score_sessions(engine.format, args.labels) if offline else (None, None)
                    warning_validation = evaluate_warnings(
                        windows, args.incidents, config.horizon, args.evaluation_start,
                    ) if args.incidents else None
                    cutoff = parse_time(args.evaluation_start) if args.evaluation_start else None
                    precursors = discover_precursors(windows, config.horizon, cutoff)
                    if offline:
                        # The report directory keeps the completed Drain and baseline state for inspection.
                        target = sqlite3.connect(store_path)
                        try:
                            store.db.backup(target)
                        finally:
                            target.close()
                    report = write_report(out, engine, windows, source.cursor, args.mode,
                                          session_scores, session_validation, warning_validation, precursors, cutoff,
                                          explain_model=args.explain_model)
                    print(f"Report: {report}", flush=True)
                    refresh = False
                if offline or args.once:
                    break
                time.sleep(args.poll_seconds)
        finally:
            source.close()
            store.db.close()
