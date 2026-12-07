"""Score closed event-time windows with state learned from earlier windows."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from math import fsum, sqrt
from statistics import median
from typing import Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from . import features, formats, parser


GLOBAL = "all"
LABELS = {
    "volume": "Log lines", "errors": "Errors", "error_rate": "Error rate",
    "warnings": "Warnings", "p95": "p95 response (s)", "mix": "Event-mix distance",
}
COUNT_METRICS = {"volume", "errors", "warnings"}
FLOORS = {"error_rate": 0.002, "p95": 0.02, "mix": 0.05}
THRESHOLD = 3.5


def timestamp(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class ReplayConfig:
    interval: int = 300
    lateness: int = 30
    warmup: int = 8
    lookback: int = 24
    horizon: int = 1800
    sim_th: float = 0.4
    contamination: float = 0.05


class Profile:
    def __init__(self, state: Optional[dict] = None):
        self.state = state if state is not None else {
            "history": [], "known": [], "accepted": 0, "training": [],
            "risk_streak": 0, "quiet_streak": 0, "silent_streak": 0,
            "warning": None, "incident": None,
        }
        self.known = set(self.state["known"])
        self.model = None

    def snapshot(self) -> dict:
        return {**self.state, "known": sorted(self.known)}

    def expected_events(self) -> Counter:
        distribution = Counter()
        for row in self.state["history"]:
            distribution.update(row["events"])
        return distribution

    def baseline(self, metric: str, observed: Optional[float]) -> dict:
        values = [row[metric] for row in self.state["history"] if row[metric] is not None]
        if not values or observed is None:
            return {"observed": observed, "expected": None, "lower": None, "upper": None, "samples": len(values), "z": None}
        center = median(values)
        spread = 1.4826 * median(abs(value - center) for value in values)
        floor = 1.5 * sqrt(center + 1) if metric in COUNT_METRICS else FLOORS[metric]
        scale = max(spread, floor)
        return {"observed": observed, "expected": round(center, 6),
                "lower": round(max(0, center - THRESHOLD * scale), 6),
                "upper": round(center + THRESHOLD * scale, 6),
                "samples": len(values), "z": round((observed - center) / scale, 3)}

    def outlier(self, vector: list, contamination: float) -> tuple:
        training = self.state["training"]
        if not training:
            return None, False
        if self.model is None:
            model = IsolationForest(n_estimators=64, contamination=contamination, random_state=42)
            self.model = model.fit(training)
        score = float(self.model.decision_function([vector])[0])
        return round(score, 6), score < 0

    def learn(self, sample: dict, vector: list, config: ReplayConfig) -> None:
        sample["vector"] = vector
        state = self.state
        state["history"].append(sample)
        state["history"] = state["history"][-config.lookback:]
        state["accepted"] += 1
        refit = max(12, config.warmup)
        if state["accepted"] % refit == 0:
            state["training"] = [row["vector"] for row in state["history"]]
            self.model = None


def describe_patterns(events: Counter, expected: Counter, frame: pd.DataFrame) -> list[dict]:
    total = sum(events.values())
    usual_total = sum(expected.values())
    ordered = sorted(events, key=lambda event: (-(events[event] / total - expected[event] / max(usual_total, 1)), event))
    templates = frame.drop_duplicates("event_id").set_index("event_id")["template"]
    return [
        {"event": event, "pattern": templates[event], "count": events[event],
         "expected_share": round(expected[event] / usual_total, 5) if usual_total else None,
         "observed_share": round(events[event] / total, 5)}
        for event in ordered[:5]
    ]


class ReplayEngine:
    def __init__(self, config: ReplayConfig, fmt: str, snapshot: Optional[dict] = None, collect_sessions: bool = False):
        self.config = config
        self.format = fmt if snapshot is None else snapshot["format"]
        self.drain = parser.Drain(sim_th=config.sim_th)
        self.pending = {} if snapshot is None else {int(k): v for k, v in snapshot["pending"].items()}
        self.profiles = {} if snapshot is None else {k: Profile(v) for k, v in snapshot["profiles"].items()}
        self.next_window = None if snapshot is None else snapshot["next_window"]
        self.max_timestamp = None if snapshot is None else snapshot["max_timestamp"]
        self.watermark = None if snapshot is None else snapshot["watermark"]
        self.last_data = None if snapshot is None else snapshot["last_data"]
        self.counters = {"lines": 0, "undated": 0, "late": 0} if snapshot is None else snapshot["counters"]
        self.windows = []
        self.collect_sessions = collect_sessions
        self.session_counts = Counter()
        self.session_labels = Counter()
        if snapshot is not None:
            self.drain.restore(snapshot["drain"])

    def snapshot(self) -> dict:
        return {
            "config": asdict(self.config), "format": self.format, "drain": self.drain.snapshot(),
            "pending": self.pending, "profiles": {k: v.snapshot() for k, v in self.profiles.items()},
            "next_window": self.next_window, "max_timestamp": self.max_timestamp,
            "watermark": self.watermark, "last_data": self.last_data, "counters": self.counters,
        }

    def add_line(self, raw: str, source: str, line_no: int, generation: int = 0) -> None:
        self.counters["lines"] += 1
        if not raw.strip():
            return
        if self.format == "auto":
            self.format = formats.detect_format([raw])
        try:
            record = formats.PARSERS[self.format](raw)
        except ValueError:
            record = None
        record = record or formats.parse_generic(raw)
        event_time = record.pop("timestamp")
        if event_time is None or pd.isna(event_time):
            self.counters["undated"] += 1
            return
        if event_time.tzinfo is None:
            event_time = event_time.replace(tzinfo=timezone.utc)
        event_ns = int(pd.Timestamp(event_time).value)
        seconds = event_ns // 1_000_000_000
        interval = self.config.interval
        start = seconds // interval * interval
        if self.watermark is not None and start + interval <= self.watermark:
            self.counters["late"] += 1
            return

        record.update(timestamp=event_ns, source=source, line_no=line_no, generation=generation, raw=raw)
        self.pending.setdefault(start, []).append(record)
        self.next_window = start if self.next_window is None else min(self.next_window, start)
        self.max_timestamp = seconds if self.max_timestamp is None else max(self.max_timestamp, seconds)
        self.advance(self.max_timestamp - self.config.lateness)

    def advance(self, watermark: int) -> None:
        if self.watermark is not None and watermark <= self.watermark:
            return
        self.watermark = watermark
        width = self.config.interval
        while self.next_window is not None and self.next_window + width <= watermark:
            start = self.next_window
            records = self.pending.pop(start, [])
            if records:
                self.last_data = start
            elif self.last_data is None or start > self.last_data + 3 * width:
                next_pending = min(self.pending, default=watermark // width * width)
                self.next_window = min(next_pending, watermark // width * width)
                continue
            self.close_window(start, records)
            self.next_window += width

    def close_window(self, start: int, records: list[dict]) -> None:
        frame = pd.DataFrame(records)
        if frame.empty:
            for scope, profile in self.profiles.items():
                self.score(start, scope, profile, frame)
            return
        frame = frame.sort_values(["timestamp", "generation", "line_no"], kind="stable")
        frame = parser.assign_templates(frame, self.drain)
        frame = features.annotate_events(parser.extract_params(frame))
        if self.collect_sessions:
            grouped = frame.dropna(subset=["session_id"])
            self.session_counts.update(grouped.groupby(["session_id", "event_id"]).size().to_dict())
            if "label" in grouped:
                for session, label in grouped.groupby("session_id")["label"].max().dropna().items():
                    self.session_labels[session] = max(self.session_labels[session], int(label))
        self.profiles.setdefault(GLOBAL, Profile())
        self.score(start, GLOBAL, self.profiles[GLOBAL], frame)
        scopes = "service:" + frame["service"]
        scopes = scopes.fillna("component:" + frame["component"])
        groups = dict(tuple(frame.groupby(scopes, sort=True)))
        for scope in sorted((self.profiles.keys() | groups.keys()) - {GLOBAL}):
            profile = self.profiles.setdefault(scope, Profile())
            self.score(start, scope, profile, groups.get(scope, frame.iloc[:0]))

    def score(self, start: int, scope: str, profile: Profile, frame: pd.DataFrame) -> None:
        state = profile.state
        history = state["history"]
        baseline_windows = len(history)
        warm = baseline_windows >= self.config.warmup
        width = self.config.interval
        end = start + width
        empty = frame.empty
        volume = len(frame)
        errors = int(frame["is_error"].sum()) if not empty else 0
        warnings = int(frame["is_warning"].sum()) if not empty else 0
        fatal = int((frame["severity"] >= 4).sum()) if not empty else 0
        latency = frame["resp_time_s"].dropna() if not empty else ()
        p95 = float(latency.quantile(0.95)) if len(latency) >= 5 else None
        rate = errors / volume if volume else 0.0
        events = Counter(frame["event_id"]) if not empty else Counter()
        expected = profile.expected_events()
        expected_total = sum(expected.values())
        mix = (
            fsum(abs(events[key] / volume - expected[key] / expected_total) for key in events.keys() | expected.keys()) / 2
            if volume and expected_total else None
        )
        novel = events.keys() - profile.known
        concerning = frame.loc[(frame["is_error"] == 1) | (frame["is_warning"] == 1), "event_id"] if volume else ()
        new_risk = sorted(novel.intersection(concerning))
        sample = {"volume": volume, "errors": errors, "warnings": warnings, "error_rate": rate,
                  "p95": p95, "mix": mix, "events": dict(events)}
        metrics = {metric: profile.baseline(metric, sample[metric]) for metric in LABELS}
        vector = [float(np.log1p(volume)), rate, warnings / max(volume, 1), mix or 0.0]
        ml_score, ml = profile.outlier(vector, self.config.contamination) if warm and volume else (None, False)

        def z(metric):
            return metrics[metric]["z"] or 0.0

        empty_before = state["silent_streak"]
        state["silent_streak"] = 0 if volume else empty_before + 1
        silence = warm and state["silent_streak"] >= 2 and metrics["volume"]["expected"] >= 5
        error_spike = warm and errors >= 3 and max(z("errors"), z("error_rate")) > THRESHOLD
        warn_spike = warm and warnings >= 5 and z("warnings") > THRESHOLD
        slow = warm and metrics["p95"]["samples"] >= self.config.warmup and z("p95") > THRESHOLD
        volume_spike = warm and z("volume") > THRESHOLD
        changed_mix = warm and z("mix") > THRESHOLD
        unusual_mix = changed_mix or (ml and max(abs(z("volume")), z("error_rate"), z("mix")) > 2)
        quiet_spike = volume_spike and not (new_risk or changed_mix) and max(
            z("errors"), z("error_rate"), z("warnings"), z("p95")
        ) <= THRESHOLD
        conditions = (
            (fatal > 0, f"{fatal} fatal log lines"),
            (error_spike, "Error count or rate above its expected range"),
            (warn_spike, "Warning count above its expected range"),
            (slow, "p95 response time above its expected range"),
            (warm and new_risk, "New warning or error pattern " + ", ".join(new_risk)),
            (volume_spike, "Log volume above its expected range"),
            (changed_mix, "Message proportions shifted relative to earlier windows"),
            (ml, "Isolation Forest found an unusual metric combination"),
            (silence, "No log lines in at least two consecutive windows"),
        )
        signals = [text for condition, text in conditions if condition]
        kind, severity = "", "normal" if warm else "warming up"
        if fatal or error_spike:
            kind = "new failure mode" if warm and new_risk else "error burst"
            severity = "high" if fatal or max(z("errors"), z("error_rate")) > 2 * THRESHOLD else "medium"
        elif silence:
            kind, severity = "possible log silence", "medium"
        elif slow:
            kind, severity = "latency degradation", "medium"
        elif warm and new_risk:
            kind, severity = "new failure mode", "medium"
        elif warn_spike:
            kind, severity = "warning buildup", "low"
        elif quiet_spike:
            kind, severity = "volume spike", "informational"
        elif unusual_mix:
            kind, severity = "event mix change", "low"
        elif volume_spike:
            kind, severity = "volume spike", "low"

        state["risk_streak"] = state["risk_streak"] + 1 if severity == "medium" or warn_spike else 0
        opens_incident = severity == "high" or state["risk_streak"] >= 2 and severity == "medium"
        active = state["incident"]
        notification = None
        if state["warning"] is not None and end - state["warning"] > self.config.horizon:
            state["warning"] = None
        if opens_incident and active is None:
            notification = "incident opened"
            active = state["incident"] = {"onset": end, "severity": severity, "warning": state["warning"]}
            state["warning"] = None
        elif active and severity == "high" and active["severity"] != "high":
            notification = "incident escalated"
            active["severity"] = "high"
        elif active is None and state["warning"] is None and (
            state["risk_streak"] >= 2 or (warm and new_risk and warn_spike)
        ):
            state["warning"] = end
            notification = "early warning"

        quiet = volume and severity in {"normal", "informational", "warming up"}
        state["quiet_streak"] = state["quiet_streak"] + 1 if quiet else 0
        if active and state["quiet_streak"] >= 2:
            notification = "incident recovered"
            state["incident"] = None
            state["quiet_streak"] = 0
        lifecycle = dict(active) if active else None
        profile.known.update(events)
        if quiet and state["incident"] is None:
            profile.learn(sample, vector, self.config)

        affected = []
        snippets = []
        if (kind or notification) and volume:
            candidates = frame.sort_values(["is_error", "is_warning", "severity"], ascending=False, kind="stable")
            for row in candidates.drop_duplicates("event_id").head(5).itertuples():
                snippets.append({"source": row.source, "line": row.line_no, "generation": row.generation,
                                 "event": row.event_id, "text": row.raw[:500]})
            affected = describe_patterns(events, expected, frame)
        self.windows.append({
            "scope": scope, "start": start, "end": end, "type": kind, "severity": severity,
            "baseline": "ready" if warm else ("global also scored" if scope != GLOBAL else "warming up"),
            "baseline_windows": baseline_windows,
            "metrics": metrics, "latency_samples": len(latency), "signals": signals if kind else [],
            "isolation_score": ml_score, "new_patterns": sorted(novel), "events": sorted(events),
            "patterns": affected, "snippets": snippets,
            "notification": notification, "incident": lifecycle,
        })
