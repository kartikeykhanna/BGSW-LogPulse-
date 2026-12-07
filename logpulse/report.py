"""Step 5 - Summarise & share: charts, HTML evidence report, JSON/CSV hand-off files for Day 2."""
from __future__ import annotations

import base64
import html
import io
import json
import os

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

from .explain import explain_findings, explanation_html, explanation_status_html  # noqa: E402
from .parser import save_structured  # noqa: E402

INK, MUTED, GRID = "#1f2937", "#6b7280", "#e5e7eb"
BLUE, RED, AMBER, GREY, VIOLET = "#2563eb", "#dc2626", "#f59e0b", "#9ca3af", "#7c3aed"
SEV_COLOR = {3: RED, 2: AMBER, 1: VIOLET, 0: GREY}

plt.rcParams.update({"font.size": 9, "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "xtick.color": MUTED,
                     "ytick.color": MUTED, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6})


def _png(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode()


def chart_timeline(win: pd.DataFrame, window: str) -> str:
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(11, 5.2), sharex=True, gridspec_kw={"height_ratios": [2, 1.3]})
    width = pd.tseries.frequencies.to_offset(window).nanos / 8.64e13 * 0.9
    a1.bar(win.index, win["volume"], width=width, color=BLUE, alpha=0.35, label="log volume", align="edge")
    a1.bar(win.index, win["errors"], width=width, color=RED, alpha=0.8, label="error lines", align="edge")
    a1.set_ylabel("lines / window")
    for s in (3, 2, 1, 0):
        sub = win[(win["severity_level"] == s) & ((win["is_anomaly"] == 1) | (s == 0))]
        if len(sub):
            lab = {3: "high", 2: "medium", 1: "low", 0: "benign spike"}[s]
            a1.scatter(sub.index, sub["volume"] * 1.05 + 0.5, marker="v", s=36, color=SEV_COLOR[s], zorder=5, label=lab)
    a1.legend(loc="upper left", ncol=6, frameon=False, fontsize=8)
    a1.set_title("Log volume, errors and flagged windows", loc="left", color=INK, fontsize=11)
    a2.plot(win.index, win["error_rate"] * 100, color=RED, lw=1.4, label="error rate %")
    a2.set_ylabel("error rate %")
    ax3 = a2.twinx()
    ax3.plot(win.index, win["anomaly_score"], color=VIOLET, lw=1.0, alpha=0.7, label="anomaly score")
    ax3.set_ylabel("anomaly score", color=VIOLET); ax3.grid(False)
    ax3.spines["right"].set_visible(True)
    a2.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    return _png(fig)


def chart_bars(series: pd.Series, title: str, color: str = BLUE, log: bool = False, wrap: int = 70) -> str:
    s = series.sort_values()
    fig, ax = plt.subplots(figsize=(11, 0.32 * len(s) + 0.9))
    labels = [str(i)[:wrap] + ("…" if len(str(i)) > wrap else "") for i in s.index]
    ax.barh(labels, s.values, color=color, alpha=0.85)
    if log:
        ax.set_xscale("log")
    ax.set_title(title, loc="left", color=INK, fontsize=11)
    ax.grid(axis="y", visible=False)
    for y, v in enumerate(s.values):
        ax.text(v, y, f" {int(v):,}", va="center", fontsize=7.5, color=MUTED)
    return _png(fig)


def chart_heatmap(m: pd.DataFrame, title: str) -> str:
    if m is None or m.empty:
        return ""
    m = m.T
    fig, ax = plt.subplots(figsize=(11, 0.35 * len(m) + 1.4))
    ax.imshow(np.log1p(m.values), aspect="auto", cmap="Reds", interpolation="nearest")
    ax.set_yticks(range(len(m))); ax.set_yticklabels([str(i)[:40] for i in m.index])
    n = m.shape[1]; step = max(n // 8, 1)
    ax.set_xticks(range(0, n, step)); ax.set_xticklabels([pd.Timestamp(c).strftime("%m-%d %H:%M") for c in m.columns[::step]], rotation=0)
    ax.grid(False); ax.set_title(title, loc="left", color=INK, fontsize=11)
    return _png(fig)


def chart_latency(win: pd.DataFrame) -> str:
    if "resp_p95" not in win or win["resp_p95"].max() <= 0:
        return ""
    fig, ax = plt.subplots(figsize=(11, 2.6))
    ax.plot(win.index, win["resp_p50"], color=BLUE, lw=1.2, label="p50")
    ax.plot(win.index, win["resp_p95"], color=AMBER, lw=1.4, label="p95")
    hot = win[win["anomaly_type"] == "latency_degradation"]
    ax.scatter(hot.index, hot["resp_p95"], color=RED, zorder=5, s=24, label="latency anomaly")
    ax.set_ylabel("seconds"); ax.legend(frameon=False, ncol=3)
    ax.set_title("Response time per window", loc="left", color=INK, fontsize=11)
    ax.xaxis.set_major_formatter(mdates.ConciseDateFormatter(mdates.AutoDateLocator()))
    return _png(fig)


# ---------------------------------------------------------------------------------------------- HTML
CSS = """
:root{color-scheme:light;--ink:#18263a;--muted:#526176;--line:#dbe3ed;--paper:#fff;--wash:#f2f5f9;--accent:#1d4ed8}
*{box-sizing:border-box}
body{margin:0;background:var(--wash);color:var(--ink);font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
.shell{width:min(100% - 32px,1120px);margin-inline:auto}
header{background:#13233b;color:#fff;padding:38px 0 24px}
h1{margin:0;font-size:clamp(30px,5vw,50px);line-height:1.1;letter-spacing:-.04em}
h2{margin:0 0 8px;font-size:clamp(21px,3vw,27px);line-height:1.22;letter-spacing:-.02em}
h3{font-size:17px;margin:18px 0 6px}
p{margin:6px 0 14px}header p{color:#d8e5f8;overflow-wrap:anywhere}a{color:var(--accent)}
nav{display:flex;flex-wrap:wrap;gap:8px 20px;margin-top:22px}
nav a{color:#e6efff;text-underline-offset:4px}
main{padding:24px 0 48px}
section{margin:18px 0;padding:clamp(14px,3vw,26px);border:1px solid var(--line);border-radius:14px;background:var(--paper);scroll-margin-top:16px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(135px,1fr));gap:10px;margin-bottom:18px}
.kpi{background:#f6f8fc;border:1px solid var(--line);border-radius:9px;padding:10px 12px}
.kpi b{display:block;font-size:22px;font-variant-numeric:tabular-nums}.kpi span,.muted{color:var(--muted)}
ul{margin:8px 0;padding-left:22px}li+li{margin-top:4px}
figure{margin:12px 0}img{display:block;width:auto;max-width:100%;height:auto}
.table-wrap{overflow:auto}table{border-collapse:collapse;width:100%;font-size:13px;margin:6px 0}
th,td{border-bottom:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{background:#f1f5fa;font-weight:650}code,pre{font:12px/1.5 ui-monospace,Menlo,Consolas,monospace}
pre{background:#13233b;color:#eff5ff;padding:10px 12px;border-radius:7px;white-space:pre-wrap;overflow-wrap:anywhere;margin:6px 0}
.pill{display:inline-block;padding:2px 8px;border-radius:100px;font-size:12px;font-weight:650}
.high{background:#fee2e2;color:#991b1b}.medium{background:#fef3c7;color:#78350f}
.low{background:#ede9fe;color:#5b21b6}.info{background:#e2e8f0;color:#334155}
.card{border:1px solid var(--line);border-radius:10px;padding:14px;margin:12px 0;overflow-wrap:anywhere}
.card h3{margin:6px 0}.signals{display:flex;flex-wrap:wrap;gap:6px 18px;margin:10px 0}
.signals div{min-width:70px}.signals dt{font-size:12px;color:var(--muted)}.signals dd{margin:0;font-weight:650}
details{margin:10px 0}summary{cursor:pointer;color:var(--accent);font-weight:600}
.model-explanation{padding:10px 14px;margin:14px 0;background:#f1f5fb;border-left:3px solid var(--accent)}
.model-explanation h4{margin:0 0 4px}.model-explanation p{margin-bottom:6px}
:focus-visible{outline:2px solid #2563eb;outline-offset:3px}
"""

FINDING_EXPLANATIONS = {
    "benign_volume_spike": "Log volume rose and the rules classified the window as informational.",
    "error_burst": "The number or share of error lines rose above the detector's threshold.",
    "new_failure_mode": "A warning or error message pattern appeared for the first time after the initial baseline.",
    "latency_degradation": "The measured p95 rose above the detector's threshold. The p95 is the time at or below which 95% of measured responses finished.",
    "log_silence": "Log volume fell sharply. Check the service and whether its collector is still receiving logs.",
    "warning_buildup": "The warning count rose above the detector's threshold.",
    "behaviour_change": "The mix of message patterns was unusual and another signal supported the flag.",
}


def _t(df: pd.DataFrame) -> str:
    if df is None or len(df) == 0:
        return "<p class=muted>No results for this run.</p>"
    table = df.to_html(index=False, escape=True, border=0, na_rep="—", float_format=lambda x: f"{x:,.3f}")
    return f'<div class="table-wrap">{table}</div>'


def _finding_card(finding: dict, show_evidence: bool = False, model_explanation: dict | None = None) -> str:
    kind = finding["type"]
    severity = finding["severity"]
    label = "Informational" if severity == "info" else f"{severity.title()} severity"
    metrics = finding["metrics"]
    values = [
        ("Log lines", f"{metrics['volume']:,}"), ("Errors", f"{metrics['errors']:,}"),
        ("Warnings", f"{metrics['warnings']:,}"), ("Error rate", f"{metrics['error_rate']:.1%}"),
        ("New patterns", f"{metrics['new_events']:,}"),
    ]
    if "resp_p95" in metrics:
        values.append(("p95 response", f"{metrics['resp_p95']:.2f} s"))
    counts = "".join(f"<div><dt>{label}</dt><dd>{value}</dd></div>" for label, value in values)
    affected = ", ".join(f"{name} ({count:,})" for name, count in finding["affected"].items())
    nodes = ", ".join(f"{name} ({count:,})" for name, count in finding["nodes"].items())
    entities = (
        f"<p><strong>Services or components with errors or warnings</strong> {html.escape(affected)}</p>" if affected else ""
    )
    if nodes:
        entities += f"<p><strong>Nodes with errors or warnings</strong> {html.escape(nodes)}</p>"
    signals = "".join(
        f"<li>{html.escape(reason)}</li>" for reason in finding["reasons"].split("; ") if reason
    )
    events = pd.DataFrame(finding["top_events"]).rename(columns={
        "event_id": "Event", "count": "Count", "lift_vs_normal": "Relative frequency", "template": "Message pattern",
    })
    snippets = "".join(f"<pre>{html.escape(line)}</pre>" for line in finding["log_snippets"])
    return f"""<article class="card">
      <span class="pill {html.escape(severity, quote=True)}">{html.escape(label)}</span>
      <h3>{html.escape(kind.replace('_', ' ').capitalize())}</h3>
      <p class="muted">{html.escape(finding['window_start'])} to {html.escape(finding['window_end'])}</p>
      <p>{html.escape(FINDING_EXPLANATIONS.get(kind, 'The detector flagged a change in this window.'))}</p>
      <dl class="signals">{counts}</dl>
      {entities}
      <p><strong>Signals observed</strong></p><ul>{signals}</ul>
      {explanation_html(model_explanation)}
      <details{' open' if show_evidence else ''}><summary>View log evidence and event patterns</summary>
        <h4>Representative log lines</h4>{snippets or '<p class="muted">No log lines were available for this window.</p>'}
        <h4>Event patterns in this window</h4>
        <p class="muted">Relative frequency compares each pattern’s share in this window with its share across the run.</p>
        {_t(events)}
      </details>
    </article>"""


def build_report(R: dict, out_dir: str, explain_model: str | None = None) -> dict:
    os.makedirs(out_dir, exist_ok=True)
    df, win, ov, ing = R["df"], R["windows"], R["overview"], R["ingest"]
    paths = {}

    # ---------------- data hand-off files
    paths["structured_logs"] = save_structured(df, os.path.join(out_dir, "structured_logs"))
    R["templates"].to_csv(os.path.join(out_dir, "templates.csv"), index=False)
    win.to_csv(os.path.join(out_dir, "window_metrics.csv"))
    if R["sessions"] is not None:
        R["sessions"].to_csv(os.path.join(out_dir, "session_scores.csv"))
    findings = {
        "ingest": ing, "overview": ov, "window": R["window"], "insights": R["insights"],
        "validation": R["validation"], "anomalies": R["evidence"], "early_warning": R["early"],
        "agent_trace": R["trace"],
    }
    explanations = explain_findings(R["evidence"], explain_model) if explain_model else None
    if explanations:
        findings["decision_explanations"] = explanations
        print(f"Local explanations: {explanations['status']}")
    with open(os.path.join(out_dir, "findings.json"), "w") as fh:
        json.dump(findings, fh, indent=2, default=str)
    paths["findings_json"] = os.path.join(out_dir, "findings.json")

    # ---------------- charts
    img = {
        "timeline": chart_timeline(win, R["window"]),
        "templates": chart_bars(R["templates"].set_index("event_id")["count"].head(15)
                                .rename(lambda e: f"{e}: " + R["templates"].set_index("event_id").loc[e, "template"]),
                                "Top 15 event templates (log scale)", BLUE, log=True),
        "levels": chart_bars(pd.Series(ov["levels"]), "Log levels", BLUE),
        "signals": chart_bars(pd.Series({k: v for k, v in ov["signals"].items() if k != "none"}) if len(ov["signals"]) > 1 else pd.Series(ov["signals"]),
                              "Event signals (keyword classes)", RED),
        "heat": chart_heatmap(R["svc_err"], "Error lines per service/component over time (log colour scale)"),
        "latency": chart_latency(win),
    }

    # ---------------- HTML
    def chart(key: str, description: str) -> str:
        if not img[key]:
            return ""
        return f'<figure><img src="data:image/png;base64,{img[key]}" alt="{html.escape(description, quote=True)}"></figure>'

    kp = [("Lines", f"{ov['lines']:,}"), ("Time span", f"{ov['time_span_hours']} h"), ("Templates", ov["templates"]),
          ("Error lines", f"{ov['error_lines']:,}"), ("Anomalous windows", int(win["is_anomaly"].sum())),
          ("Incidents", len(R["early"]["incidents"]))]
    kpis = "".join(f'<div class=kpi><span>{k}</span><b>{v}</b></div>' for k, v in kp)

    trace = "".join(f"<tr><td>{html.escape(t['step'])}</td><td>{t['seconds']}s</td><td>{html.escape(t.get('note', ''))}</td></tr>" for t in R["trace"])
    findings_li = "".join(f"<li>{html.escape(b)}</li>" for b in R["insights"]["key_findings"])
    day2_li = "".join(f"<li>{html.escape(b)}</li>" for b in R["insights"]["day2_handoff"])

    by_index = explanations["findings"] if explanations else {}
    cards = "".join(_finding_card(e, show_evidence=i == 0, model_explanation=by_index.get(str(i)))
                    for i, e in enumerate(R["evidence"]))
    ranked = '<p>Windows are ranked by severity and then by anomaly score. Higher deviation scores indicate larger changes from the detector’s baseline.</p>'
    findings_section = ranked + cards if cards else '<p>No anomalous or informational windows were flagged.</p>'

    ew = R["early"]
    warned = sum(incident["first_warning"] is not None for incident in ew["incidents"])
    warning_summary = (
        f"<p><strong>{warned} of {len(ew['incidents'])}</strong> detected incidents had an earlier flagged window within six windows of their start.</p>"
        if ew["incidents"] else "<p>No incidents were available for warning analysis.</p>"
    )
    inc = pd.DataFrame([
        {"Incident start": i["start"], "Incident type": i["type"].replace("_", " ").capitalize(),
         "First earlier flag": i["first_warning"] or "No earlier flag",
         "Earlier flag type": (i["first_warning_type"] or "").replace("_", " ").capitalize() or "—",
         "Lead time": f"{i['warning_lead_minutes']:g} min" if i["first_warning"] else "—"}
        for i in ew["incidents"]
    ])
    candidate_tables = ""
    if ew["precursor_events"] or ew["precursor_metrics"]:
        pe = pd.DataFrame(ew["precursor_events"]).rename(columns={
            "event_id": "Event", "template": "Message pattern", "signal": "Signal",
            "seen_before_incidents_pct": "Before incidents (%)",
            "seen_in_quiet_windows_pct": "Comparison windows (%)",
            "lift": "Lift", "median_lead_minutes": "Median lead (min)",
        })
        pm = pd.DataFrame(ew["precursor_metrics"]).rename(columns={
            "metric": "Metric", "before_incidents": "Before incidents", "quiet_periods": "Comparison windows",
            "ratio": "Ratio",
        })
        candidate_tables = f"""<details><summary>Compare event patterns and metrics before incidents</summary>
        <p>Lift compares how often a pattern appeared before incidents with how often it appeared in other active windows outside the incident and lookback periods. It includes smoothing for rare events.</p>
        <h3>Candidate event patterns</h3>{_t(pe)}
        <h3>Metrics before incidents</h3>{_t(pm)}</details>"""
    key_ev = R["key_events"].rename(columns={
        "event_id": "Event", "template": "Message pattern", "signal": "Signal", "count": "Count",
        "max_severity": "Highest log severity", "services": "Services",
        "first_seen": "First seen", "last_seen": "Last seen",
    })
    level_labels = {"window_level": "Time windows", "session_level": "Sessions (blocks, instances or nodes)",
                    "line_level_error_flag": "Individual log error flags"}
    validation_rows = pd.DataFrame([
        {"Compared unit": level_labels[k], "Precision": f"{v['precision']:.1%}", "Recall": f"{v['recall']:.1%}",
         "F1": v["f1"], "Correct flags": v["TP"], "False flags": v["FP"], "Missed": v["FN"]}
        for k, v in R["validation"].items() if k in level_labels
    ])
    val = (
        "<p>Precision is the share of flags that matched a label. Recall is the share of labelled anomalies detected. F1 balances the two.</p>"
        + _t(validation_rows) if not validation_rows.empty else "<p>No ground-truth comparison was available for this run.</p>"
    )
    sess = ""
    if R["sessions"] is not None:
        s = R["sessions"].reset_index().head(15)
        sess = "<h2>Most anomalous sessions (block / instance / node)</h2>" + _t(s.round({c: 3 for c in s.select_dtypes("number").columns}))
    ov_rows = "".join(f"<tr><th>{html.escape(str(k))}</th><td>{html.escape(str(v))}</td></tr>" for k, v in
                      {**{"File": ing["file"], "Detected format": ing["format"], "Parse rate": f"{ing['parse_rate']:.1%}",
                          "Time range": f"{ov['time_start']} → {ov['time_end']}", "Window size": R["window"],
                          "Services": ", ".join(f"{k} ({v})" for k, v in list(ov["services"].items())[:8]) or "–",
                          "Components": ", ".join(f"{k} ({v})" for k, v in list(ov["components"].items())[:8]) or "–",
                          "Distinct nodes / sessions": f"{ov['nodes']} / {ov['sessions']}"},
                       **({"Labelled anomalous lines": f"{ov['labelled_anomalous_lines']} ({ov['labelled_anomaly_pct']}%)"} if "labelled_anomalous_lines" in ov else {}),
                       **({"Alert categories": ", ".join(f"{k} ({v})" for k, v in ov['alert_types'].items())} if "alert_types" in ov else {})}.items())

    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>LogPulse findings</title><style>{CSS}</style></head><body>
<header><div class="shell">
  <h1>LogPulse findings</h1>
  <p>{html.escape(os.path.basename(ing['file']))} · {html.escape(ing['format'].upper())} · {html.escape(R['window'])} windows</p>
  <nav aria-label="Report sections"><a href="#overview">Overview</a><a href="#timeline">Timeline</a>
    <a href="#findings">Findings</a><a href="#warnings">Earlier warning signals</a>
    <a href="#patterns">Recurring patterns</a><a href="#validation">Validation</a></nav>
</div></header>
<main class="shell">
  <section id="overview"><h2>Run overview</h2><div class="kpis">{kpis}</div>
    <h3>Key findings</h3><ul>{findings_li}</ul>
    <details><summary>View input and parsing details</summary><div class="table-wrap"><table>{ov_rows}</table></div>
    {chart('levels', 'Number of log lines at each log level')}</details>
  </section>
  <section id="timeline"><h2>Activity timeline</h2>
    <p>Compare total log volume with errors. Markers identify flagged windows, including informational spikes.</p>
    {chart('timeline', 'Log volume, errors, error rate and flagged windows over time')}
    {chart('latency', 'Median and 95th percentile response time by window')}
    {chart('heat', 'Error counts by service or component over time')}
  </section>
  <section id="findings"><h2>Findings and evidence</h2>{explanation_status_html(explanations)}{findings_section}</section>
  <section id="warnings"><h2>Earlier warning signals</h2>
    {warning_summary}
    <p>Lead time is the gap between an earlier flag and the start of a detected incident in the recorded logs. This analysis looks back after the incident has been identified.</p>
    {_t(inc)}{candidate_tables}
  </section>
  <section id="patterns"><h2>Recurring message patterns</h2>
    <p>LogPulse groups messages by replacing values such as IP addresses and block IDs with placeholders. Each event ID represents one recurring message pattern.</p>
    {chart('templates', 'Most frequent message patterns, shown on a logarithmic scale')}
    <details><summary>View important events and their signal types</summary>
      {chart('signals', 'Number of log lines in each keyword signal category')}{_t(key_ev)}</details>
  </section>
  <section id="validation"><h2>Validation against known labels</h2>{val}{sess}</section>
  <section id="run-details"><h2>Run details</h2>
    <details><summary>View agent trace</summary><div class="table-wrap"><table><tr><th>Step</th><th>Time</th><th>Result</th></tr>{trace}</table></div></details>
    <details><summary>View hand-off notes</summary><ul>{day2_li}</ul></details>
    <p><a href="findings.json">Structured findings</a> · <a href="window_metrics.csv">Window metrics</a>
    · <a href="templates.csv">Event templates</a> · <a href="findings.md">Markdown summary</a></p>
  </section>
</main></body></html>"""
    paths["report"] = os.path.join(out_dir, "report.html")
    with open(paths["report"], "w") as fh:
        fh.write(doc)

    # markdown summary for slides / README
    md = ["# LogPulse Day 1 findings", "", "## Key findings", *[f"- {b}" for b in R["insights"]["key_findings"]], "",
          "## Top anomalies"]
    for e in [e for e in R["evidence"] if e["type"] != "benign_volume_spike"][:8]:
        md += [f"- **{e['severity'].upper()} {e['type']}** {e['window_start']}: {e['reasons']}",
               f"  - evidence: `{e['log_snippets'][0][:200] if e['log_snippets'] else ''}`"]
    md += ["", "## Early-warning signals", *[f"- [{p['event_id']}] {p['template'][:100]} (lift {p['lift']}x)" for p in ew["precursor_events"][:6]],
           "", "## Day 2 hand-off", *[f"- {b}" for b in R["insights"]["day2_handoff"]]]
    with open(os.path.join(out_dir, "findings.md"), "w") as fh:
        fh.write("\n".join(md))
    paths["findings_md"] = os.path.join(out_dir, "findings.md")
    return paths
