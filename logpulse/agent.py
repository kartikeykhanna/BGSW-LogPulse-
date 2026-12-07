"""Milestone 2 - the Log Analysis Agent.

The agent runs a fixed plan of tools (ingest -> parse -> metrics -> detect -> evidence -> insights),
keeps a trace of every step (shown in the report), and writes the findings.
If an LLM is configured it writes the narrative summary from the *evidence pack only*
(never raw logs), otherwise a deterministic rule-based summary is produced.

LLM config (any OpenAI-compatible endpoint: OpenAI, Groq, Gemini, Ollama, ...):
    export LLM_API_KEY=...            # required to enable
    export LLM_BASE_URL=https://api.groq.com/openai/v1     # default: https://api.openai.com/v1
    export LLM_MODEL=llama-3.3-70b-versatile               # default: gpt-4o-mini
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

import numpy as np
import pandas as pd

from . import detect, features, formats, parser


@dataclass
class AgentConfig:
    input_path: str
    fmt: str = "auto"
    labels_path: Optional[str] = None
    window: Optional[str] = None
    max_lines: Optional[int] = None
    baseline_frac: float = 0.3
    contamination: float = 0.05
    sim_th: float = 0.4
    use_llm: bool = True


@dataclass
class AgentState:
    trace: list = field(default_factory=list)
    results: dict = field(default_factory=dict)


class LogAnalysisAgent:
    def __init__(self, cfg: AgentConfig):
        self.cfg, self.state = cfg, AgentState()

    # ------------------------------------------------------------------ helpers
    def _step(self, name: str, fn, *a, **kw):
        t0 = time.time()
        out = fn(*a, **kw)
        self.state.trace.append({"step": name, "seconds": round(time.time() - t0, 2)})
        print(f"[agent] {name:<38} {time.time() - t0:6.2f}s")
        return out

    def _note(self, msg: str):
        self.state.trace[-1]["note"] = msg
        print(f"        -> {msg}")

    # ------------------------------------------------------------------ plan
    def run(self) -> dict:
        c, R = self.cfg, self.state.results

        df, ingest = self._step("1. ingest & explore", formats.load_logs, c.input_path, c.fmt, c.max_lines)
        df = formats.load_labels(df, ingest["format"], c.labels_path)
        self._note(f"format={ingest['format']}, {ingest['lines_read']} lines, parse rate {ingest['parse_rate']:.1%}")

        df, templates = self._step("2. parse & structure (Drain)", parser.parse_templates, df, c.sim_th)
        df = parser.extract_params(df)
        self._note(f"{len(templates)} event templates mined")

        df = self._step("3a. classify events (level/signal)", features.annotate_events, df)
        window = c.window or features.choose_window(df)
        metrics = self._step("3b. baseline metrics per window", features.window_metrics, df, window)
        counts = features.event_count_matrix(df, window)
        svc_err = features.service_window_errors(df, window)
        key_ev = features.key_events(df)
        ov = features.overview(df, templates)
        self._note(f"window={window}, {len(metrics)} windows, {ov['error_lines']} error lines")

        win = self._step("4a. detect anomalous windows", detect.detect_windows, df, metrics, counts,
                         c.baseline_frac, c.contamination)
        n_anom = int(win["is_anomaly"].sum())
        self._note(f"{n_anom} anomalous windows, {int((win['anomaly_type'] == 'benign_volume_spike').sum())} benign spikes filtered")
        evidence = self._step("4b. collect evidence", detect.window_evidence, df, win, window, counts)
        early = self._step("4c. early-warning (precursor) analysis", detect.early_warning_signals, df, win, counts)
        self._note(f"{len(early['incidents'])} incidents, {len(early['precursor_events'])} precursor events")
        sessions = self._step("4d. session-level detection", detect.detect_sessions, df)

        validation = {}
        if "label" in df and df["label"].notna().any() and df["label"].sum() > 0:
            truth = (win.get("true_anomalous_lines", pd.Series(0, index=win.index)) > 0)
            validation["window_level"] = detect.evaluate(win["is_anomaly"], truth)
            # lead time: first flagged window vs first labelled-anomalous window per labelled episode
            validation["labelled_windows"] = int(truth.sum())
            if ingest["format"] in ("bgl", "thunderbird"):  # line-level labels available
                validation["line_level_error_flag"] = detect.evaluate(df["is_error"], df["label"])
            if sessions is not None and "label" in sessions:
                validation["session_level"] = detect.evaluate(sessions["is_anomaly"], sessions["label"])
            self._note(f"validation vs labels: {validation}")

        R.update(dict(df=df, templates=templates, metrics=metrics, counts=counts, svc_err=svc_err,
                      key_events=key_ev, overview=ov, ingest=ingest, window=window, windows=win,
                      evidence=evidence, early=early, sessions=sessions, validation=validation))
        R["insights"] = self._step("5. summarise insights", self.insights)
        R["llm_summary"] = self._step("5b. LLM narrative (optional)", self.llm_summary) if c.use_llm else None
        R["trace"] = self.state.trace
        return R

    # ------------------------------------------------------------------ insights
    def insights(self) -> dict:
        R = self.state.results
        ov, win, ev, early = R["overview"], R["windows"], R["evidence"], R["early"]
        anom = win[win["is_anomaly"] == 1]
        df = R["df"]
        aff_col = "service" if df["service"].notna().any() else "component"
        err = df[df["is_error"] == 1]
        top_aff = err[aff_col].value_counts().head(5).to_dict()
        bullets = [
            f"Ingested {ov['lines']:,} lines spanning {ov['time_span_hours']} h ({ov['time_start']} to {ov['time_end']}); "
            f"{ov['templates']} distinct event templates.",
            f"{ov['error_lines']:,} error lines ({100 * ov['error_lines'] / max(ov['lines'], 1):.2f}%) and "
            f"{ov['warning_lines']:,} warnings"
            + ((f"; most error-prone {aff_col}s: " + ", ".join(f"{k} ({v})" for k, v in list(top_aff.items())[:3])) if top_aff else "") + ".",
            f"{len(anom)} of {int((win['volume'] > 0).sum())} active windows flagged "
            f"({(anom['severity_level'] == 3).sum()} high, {(anom['severity_level'] == 2).sum()} medium, "
            f"{(anom['severity_level'] == 1).sum()} low); {int((win['anomaly_type'] == 'benign_volume_spike').sum())} "
            "volume spikes classified as benign (no error/new-event change).",
        ]
        if anom.shape[0]:
            bt = anom["anomaly_type"].value_counts().to_dict()
            bullets.append("Anomaly types: " + ", ".join(f"{k}={v}" for k, v in bt.items()) + ".")
        if early["precursor_events"]:
            p = early["precursor_events"][0]
            bullets.append(f"Strongest early-warning signal: [{p['event_id']}] '{p['template'][:90]}' appears in "
                           f"{p['seen_before_incidents_pct']}% of pre-incident windows vs {p['seen_in_quiet_windows_pct']}% "
                           f"of quiet ones (lift {p['lift']}x"
                           + (f", median lead {p['median_lead_minutes']} min)." if p["median_lead_minutes"] else ")."))
        warned = [i for i in early["incidents"] if i["first_warning"]]
        if early["incidents"]:
            bullets.append(f"{len(early['incidents'])} incident(s); {len(warned)} had an earlier warning window"
                           + (f" (median lead {np.median([i['warning_lead_minutes'] for i in warned]):.0f} min, first signal: "
                              f"{warned[0]['first_warning_type']})." if warned else "."))
        pm = [m for m in early.get("precursor_metrics", []) if m["ratio"] > 1.2]
        if pm:
            bullets.append("Metrics elevated before incidents: " + ", ".join(f"{m['metric']} x{m['ratio']}" for m in pm[:3]) + ".")
        if R["validation"].get("window_level"):
            v = R["validation"]["window_level"]
            bullets.append(f"Validation against ground-truth labels (window level): precision {v['precision']}, "
                           f"recall {v['recall']}, F1 {v['f1']}.")
        day2 = [
            "Correlate: use the incident list + affected services/nodes to build a co-occurrence / lag graph and rank root-cause candidates.",
            "Predict: turn the precursor events/metrics into features over a sliding window and train a 'failure within next H minutes' classifier (chronological split, report lead time).",
            "Recommend: feed each incident's evidence pack to the LLM advisor for cause hypotheses + preventive actions.",
        ]
        return {"key_findings": bullets, "top_affected": top_aff, "day2_handoff": day2}

    # ------------------------------------------------------------------ LLM
    def evidence_pack(self, max_incidents: int = 6) -> dict:
        R = self.state.results
        return {
            "dataset": R["ingest"], "overview": {k: v for k, v in R["overview"].items() if k != "levels"},
            "window": R["window"], "key_findings": R["insights"]["key_findings"],
            "top_anomalies": [{k: e[k] for k in ["window_start", "type", "severity", "reasons", "affected", "top_events", "log_snippets"]}
                              for e in R["evidence"] if e["type"] != "benign_volume_spike"][:max_incidents],
            "early_warning": R["early"]["precursor_events"][:6],
        }

    def llm_summary(self) -> Optional[str]:
        key = os.getenv("LLM_API_KEY")
        if not key:
            self._note("LLM_API_KEY not set - using rule-based summary")
            return None
        import requests
        base = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        model = os.getenv("LLM_MODEL", "gpt-4o-mini")
        prompt = (
            "You are a site-reliability engineer. Using ONLY the evidence JSON below, write a concise Day-1 log "
            "analysis brief in markdown with sections: 1) What the system is & how logs look, 2) Key patterns found, "
            "3) Top anomalies (cite window time, event ids and a log snippet for each), 4) Early signals that indicate "
            "risk, 5) Hypotheses to test on Day 2 (correlation & prediction). Do not invent facts not in the evidence.\n\n"
            + json.dumps(self.evidence_pack(), default=str)[:60000]
        )
        try:
            r = requests.post(f"{base}/chat/completions", timeout=120,
                              headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                              json={"model": model, "temperature": 0.2,
                                    "messages": [{"role": "user", "content": prompt}]})
            r.raise_for_status()
            txt = r.json()["choices"][0]["message"]["content"]
            self._note(f"LLM summary generated with {model}")
            return txt
        except Exception as e:  # never let the LLM break the pipeline
            self._note(f"LLM call failed ({e}); using rule-based summary")
            return None
