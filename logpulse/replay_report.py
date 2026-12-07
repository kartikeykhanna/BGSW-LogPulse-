"""Render chronological findings using the offline report's layout."""
from __future__ import annotations

import csv
import html
import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import pandas as pd

from .explain import explain_findings, explanation_html, explanation_status_html
from .replay import GLOBAL, LABELS, ReplayEngine, timestamp
from .report import CSS, _t, chart_timeline


def scope_name(scope: str) -> str:
    if scope == GLOBAL:
        return "All logs"
    kind, name = scope.split(":", 1)
    return f"{name} ({kind})"


def format_metric(key: str, value: float | None) -> str:
    if value is None:
        return "—"
    if key == "error_rate":
        return f"{value:.2%}"
    return f"{value:,.3f}".rstrip("0").rstrip(".") if key not in {"volume", "errors", "warnings"} else f"{value:,.1f}".removesuffix(".0")


def evidence_card(row: dict, first: bool, model_explanation: dict | None = None) -> str:
    palette = {"high": "high", "medium": "medium", "low": "low"}
    badge = palette.get(row["severity"], "info")
    evidence = [
        {"Metric": LABELS[key], "Observed": format_metric(key, m["observed"]),
         "Expected": format_metric(key, m["expected"]),
         "Expected range": f"{format_metric(key, m['lower'])} to {format_metric(key, m['upper'])}" if m["expected"] is not None else "—",
         "Baseline windows": m["samples"]}
        for key, m in row["metrics"].items() if m["observed"] is not None
    ]
    patterns = [{"Event": p["event"], "Message pattern": p["pattern"], "Count": p["count"],
                 "Observed share": f"{p['observed_share']:.1%}",
                 "Expected share": "—" if p["expected_share"] is None else f"{p['expected_share']:.1%}"}
                for p in row["patterns"]]
    signals = "".join(f"<li>{html.escape(s)}</li>" for s in row["signals"])
    logs = "".join(
        f"<p class='muted'>{html.escape(s['source'])} · file generation {s['generation']} · line {s['line']} "
        f"· {html.escape(s['event'])}</p><pre>{html.escape(s['text'])}</pre>"
        for s in row["snippets"]
    ) or '<p class="muted">No source lines were available in this window.</p>'
    title = row["notification"] or row["type"]
    classification = f"<p>Classification · {html.escape(row['type'].capitalize())}</p>" if row["notification"] and row["type"] else ""
    explanations = {
        "early warning": "The window showed warning buildup or repeated deterioration in this scope.",
        "incident opened": "A high-severity signal or repeated medium-severity deterioration opened an incident.",
        "incident escalated": "A new high-severity signal raised the severity of an open incident.",
        "incident recovered": "Two consecutive windows had activity with normal or informational classifications.",
    }
    explanation = explanations.get(row["notification"], "")
    if row["severity"] == "informational":
        explanation = "Log volume rose while the message mix and monitored error, warning, and latency signals stayed within their thresholds."
    baseline = f"{row['baseline_windows']} earlier baseline windows"
    if row["metrics"]["p95"]["observed"] is not None:
        baseline += f" · {row['latency_samples']} response measurements in this window"
    return f"""<article class="card">
    <span class="pill {badge}">{html.escape(row['severity'].capitalize())}</span>
    <h3>{html.escape(title.capitalize())}</h3>
    <p class="muted">{html.escape(scope_name(row['scope']))} · {timestamp(row['start'])} to {timestamp(row['end'])}</p>
    {classification}
    {f'<p>{explanation}</p>' if explanation else ''}
    {f'<ul>{signals}</ul>' if signals else ''}
    {explanation_html(model_explanation)}
    <p>{baseline}</p>
    <details{' open' if first else ''}><summary>View measurements and source evidence</summary>
    {_t(pd.DataFrame(evidence))}
    <h4>Message patterns in the window</h4>{_t(pd.DataFrame(patterns))}
    <h4>Source log lines</h4>{logs}
    </details></article>"""


def incident_table(windows: list[dict]) -> list[dict]:
    incidents = {}
    for row in windows:
        incident = row["incident"]
        if incident is None:
            continue
        key = (row["scope"], incident["onset"])
        warning = incident["warning"]
        entry = incidents.setdefault(key, {
            "Scope": scope_name(row["scope"]), "Opened": timestamp(incident["onset"]),
            "Earlier warning": timestamp(warning) if warning is not None else "—",
            "Observed lead": f"{(incident['onset'] - warning) / 60:g} min" if warning is not None else "—",
            "Severity": incident["severity"].capitalize(), "Recovery": "Open",
        })
        entry["Severity"] = incident["severity"].capitalize()
        if row["notification"] == "incident recovered":
            entry["Recovery"] = timestamp(row["end"])
    return list(incidents.values())


def write_text(path: Path, content: str) -> None:
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


def export_windows(path: Path, windows: list[dict]) -> None:
    temp = path.with_suffix(".csv.tmp")
    base = ["scope", "start", "end", "type", "severity", "baseline", "baseline_windows", "notification"]
    bounds = ["observed", "expected", "lower", "upper", "samples", "z"]
    with temp.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, base + [f"{key}_{bound}" for key in LABELS for bound in bounds])
        writer.writeheader()
        for window in windows:
            writer.writerow({
                **{key: timestamp(window[key]) if key in {"start", "end"} else window[key] for key in base},
                **{f"{key}_{bound}": window["metrics"][key][bound] for key in LABELS for bound in bounds},
            })
    temp.replace(path)


def write_report(out: Path, engine: ReplayEngine, windows: list[dict], cursor: dict, mode: str,
                 session_scores: pd.DataFrame | None, session_validation: dict | None,
                 warning_validation: dict | None, precursors: list[dict], cutoff: int | None,
                 explain_model: str | None = None) -> Path:
    stem = "replay" if mode == "replay" else "monitor"
    report = out / f"{stem}.html"
    alerts = [row for row in windows if row["type"] or row["notification"]]
    incidents = incident_table(windows)
    notifications = Counter(row["notification"] for row in alerts)
    templates = {f"E{cluster.cid + 1}": cluster.template for cluster in engine.drain.clusters}
    precursor_table = pd.DataFrame([
        {"Scope": scope_name(row["scope"]), "Event": row["event"], "Pattern": templates[row["event"]],
         "Before incident": f"{row['before']:.1%}", "Quiet windows": f"{row['quiet']:.1%}", "Lift": row["lift"]}
        for row in precursors
    ])
    discovery_period = f"Discovery uses windows closed before {timestamp(cutoff)}." if cutoff is not None else (
        "Discovery uses the available history."
    )
    profiles = []
    for scope, profile in sorted(engine.profiles.items()):
        history = profile.state["history"]
        volume = profile.baseline("volume", 0)
        expected = profile.expected_events()
        most_common = ", ".join(f"{event} · {templates[event]}" for event, _ in expected.most_common(2))
        profiles.append({"Scope": scope_name(scope), "Baseline windows": len(history),
                         "Usual lines per window": volume["expected"],
                         "Common patterns in the baseline": most_common or "—"})

    severity = {"high": 3, "medium": 2, "low": 1, "informational": 0}
    global_windows = [row for row in windows if row["scope"] == GLOBAL][-500:]
    timeline = ""
    if global_windows:
        timeline_frame = pd.DataFrame([
            {"time": pd.Timestamp(timestamp(row["start"])),
             **{key: row["metrics"][key]["observed"] for key in ("volume", "errors", "error_rate")},
             "anomaly_score": max(abs(metric["z"] or 0) for metric in row["metrics"].values()),
             "severity_level": severity.get(row["severity"], -1),
             "is_anomaly": row["severity"] in {"high", "medium", "low"}}
            for row in global_windows
        ]).set_index("time")
        data = chart_timeline(timeline_frame, f"{engine.config.interval}s")
        timeline = f'<figure><img src="data:image/png;base64,{data}" alt="Recent log volume, errors and flagged windows across all logs"></figure>'

    recent = list(range(len(alerts) - 1, -1, -1))
    priority = sorted(recent, key=lambda i: (severity.get(alerts[i]["severity"], -1),
                                              alerts[i]["notification"] is not None), reverse=True)
    warning = [i for i in recent if alerts[i]["notification"] == "early warning"][:1]
    informational = [i for i in recent if alerts[i]["severity"] == "informational" and alerts[i]["type"]][:1]
    indices = list(dict.fromkeys(priority[:23] + warning + informational + recent))[:30]
    explanations = explain_findings(alerts, explain_model, indices) if explain_model else None
    if explanations:
        print(f"Local explanations: {explanations['status']}")
    by_index = explanations["findings"] if explanations else {}
    cards = "".join(evidence_card(alerts[index], first=i == 0, model_explanation=by_index.get(str(index)))
                    for i, index in enumerate(indices))
    warning_metrics = (
        _t(pd.DataFrame([{"Measure": key.replace("_", " ").capitalize(), "Value": value}
                         for key, value in warning_validation.items()])) if warning_validation
        else "<p>Supply independent timestamped incidents with the replay command to measure warning accuracy.</p>"
    )
    labels_summary = (
        "<p>These scores compare anomalous sessions against block, instance or node labels.</p>"
        + _t(pd.DataFrame([{key.upper() if key in {"f1", "TP", "FP", "FN", "TN"} else key.title(): val
                            for key, val in session_validation.items()}]))
        if session_validation else "<p>No session label comparison was available for this run.</p>"
    )
    if session_scores is not None:
        session_temp = out / f"{stem}_sessions.csv.tmp"
        session_scores.to_csv(session_temp)
        session_temp.replace(out / f"{stem}_sessions.csv")
        labels_summary += f'<p><a href="{stem}_sessions.csv">Download session scores</a></p>'
    elif mode == "replay":
        write_text(out / f"{stem}_sessions.csv", "session_id,if_score,is_anomaly\n")
    metrics = [
        ("Lines read", engine.counters["lines"]), ("Message patterns", len(templates)),
        ("Earlier warnings", notifications["early warning"]), ("Incidents opened", len(incidents)),
    ]
    kpis = "".join(f'<div class="kpi"><span>{label}</span><b>{count:,}</b></div>' for label, count in metrics)
    source = html.escape(Path(cursor["path"]).name)
    duration = engine.config.interval / 60
    horizon = engine.config.horizon / 60
    heading = "Chronological replay" if mode == "replay" else "Local log monitor"
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LogPulse · {heading}</title><style>{CSS}</style></head><body>
<header><div class="shell"><h1>LogPulse · {heading}</h1>
<p>{source} · {duration:g}-minute windows · {horizon:g}-minute warning horizon</p>
<nav aria-label="Report sections"><a href="#normal">Normal activity</a><a href="#timeline">Timeline</a>
<a href="#findings">Findings</a><a href="#warnings">Warnings and incidents</a><a href="#validation">Validation</a></nav></div></header>
<main class="shell">
<section><h2>Run overview</h2><div class="kpis">{kpis}</div>
<p>The agent uses earlier windows to score each new window. Findings are scoped to all logs or a specific service or component.</p>
<p>Late lines excluded · {engine.counters['late']:,}. Lines without a usable timestamp · {engine.counters['undated']:,}.
Possible source gaps · {cursor['gaps']:,}.</p></section>
<section id="normal"><h2>Normal activity</h2>
<p>These profiles summarize the earlier windows accepted into each baseline. Services warm up on their own history while the all-logs profile continues to score aggregate activity.</p>
{_t(pd.DataFrame(profiles))}</section>
<section id="timeline"><h2>Activity timeline</h2>
<p>The chart shows up to 500 recent windows across all logs. Individual service findings appear below.</p>
{timeline or '<p>Waiting for the first complete window.</p>'}</section>
<section id="findings"><h2>Findings and evidence</h2>
<p>Up to 30 findings, starting with the highest-severity windows. The selection also includes a warning and an informational spike when available. Expected ranges reflect earlier baseline windows.</p>
{explanation_status_html(explanations)}
{cards or '<p>No findings yet.</p>'}</section>
<section id="warnings"><h2>Warnings and incidents</h2>
<p>The table shows warnings that preceded detected incidents in the same scope. Lead times use window closing timestamps. Recovery requires two consecutive windows with activity and normal or informational severity.</p>
{_t(pd.DataFrame(incidents[-30:]))}
<details><summary>Explore candidate patterns before incidents</summary>
<p>{discovery_period} Candidate lift compares event presence before detected incidents with presence in quiet windows. The comparison includes smoothing for rare events.</p>
{_t(precursor_table)}</details></section>
<section id="validation"><h2>Validation</h2>
<h3>Earlier warnings against independent incident times</h3>{warning_metrics}
<h3>Session detection against labels</h3>{labels_summary}</section>
<section><h2>Exports</h2><p><a href="{stem}_findings.json">Structured findings</a> ·
<a href="{stem}_windows.csv">All closed windows and baselines</a></p></section>
</main></body></html>"""
    findings = {
        "mode": mode, "config": asdict(engine.config), "format": engine.format,
        "source": cursor["path"], "ingest": {**engine.counters, "source_gaps": cursor["gaps"]},
        "profiles": profiles, "templates": templates, "findings": alerts, "incidents": incidents,
        "session_validation": session_validation, "warning_validation": warning_validation,
        "precursor_candidates": precursors, "precursor_cutoff": timestamp(cutoff) if cutoff is not None else None,
    }
    if explanations:
        findings["decision_explanations"] = explanations
    write_text(out / f"{stem}_findings.json", json.dumps(findings, indent=2, allow_nan=False))
    export_windows(out / f"{stem}_windows.csv", windows)
    write_text(report, page)
    return report
