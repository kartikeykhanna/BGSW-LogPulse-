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
body{font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#1f2937;max-width:1180px;margin:28px auto;padding:0 20px;line-height:1.45}
h1{font-size:26px;margin:0}h2{font-size:18px;margin:34px 0 8px;border-bottom:2px solid #e5e7eb;padding-bottom:4px}
h3{font-size:14px;margin:16px 0 6px}.sub{color:#6b7280;margin:4px 0 18px}
.kpis{display:grid;grid-template-columns:repeat(6,1fr);gap:10px}.kpi{background:#f9fafb;border:1px solid #e5e7eb;border-radius:8px;padding:10px}
.kpi b{display:block;font-size:20px}.kpi span{font-size:11px;color:#6b7280;text-transform:uppercase;letter-spacing:.04em}
table{border-collapse:collapse;width:100%;font-size:12px;margin:6px 0}th,td{border-bottom:1px solid #e5e7eb;padding:5px 7px;text-align:left;vertical-align:top}
th{background:#f3f4f6;font-weight:600}code,pre{font-family:SFMono-Regular,Menlo,Consolas,monospace;font-size:11px}
pre{background:#0f172a;color:#e2e8f0;padding:8px 10px;border-radius:6px;white-space:pre-wrap;word-break:break-all;margin:4px 0}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:11px;font-weight:600;color:#fff}
.high{background:#dc2626}.medium{background:#f59e0b}.low{background:#7c3aed}.info{background:#9ca3af}
.card{border:1px solid #e5e7eb;border-radius:8px;padding:10px 14px;margin:10px 0}.muted{color:#6b7280}
img{max-width:100%}.ok{color:#059669}ul{margin:6px 0 6px 18px;padding:0}
"""


def _t(df: pd.DataFrame, cols=None, fmt=None) -> str:
    if df is None or len(df) == 0:
        return "<p class=muted>None.</p>"
    d = df[cols] if cols else df
    return d.to_html(index=False, escape=True, border=0, float_format=lambda x: f"{x:,.3f}")


def build_report(R: dict, out_dir: str) -> dict:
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
        "agent_trace": R["trace"], "llm_summary": R.get("llm_summary"),
    }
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
    I = lambda k: f'<img src="data:image/png;base64,{img[k]}">' if img.get(k) else ""
    kp = [("Lines", f"{ov['lines']:,}"), ("Time span", f"{ov['time_span_hours']} h"), ("Templates", ov["templates"]),
          ("Error lines", f"{ov['error_lines']:,}"), ("Anomalous windows", int(win["is_anomaly"].sum())),
          ("Incidents", len(R["early"]["incidents"]))]
    kpis = "".join(f'<div class=kpi><span>{k}</span><b>{v}</b></div>' for k, v in kp)

    trace = "".join(f"<tr><td>{html.escape(t['step'])}</td><td>{t['seconds']}s</td><td>{html.escape(t.get('note', ''))}</td></tr>" for t in R["trace"])
    findings_li = "".join(f"<li>{html.escape(b)}</li>" for b in R["insights"]["key_findings"])
    day2_li = "".join(f"<li>{html.escape(b)}</li>" for b in R["insights"]["day2_handoff"])

    cards = []
    for e in R["evidence"][:15]:
        te = "".join(f"<tr><td>{html.escape(str(t['event_id']))}</td><td>{int(t['count'])}</td><td>{t['lift_vs_normal']}</td>"
                     f"<td><code>{html.escape(str(t['template'])[:160])}</code></td></tr>" for t in e["top_events"])
        sn = "".join(f"<pre>{html.escape(s)}</pre>" for s in e["log_snippets"])
        aff = ", ".join(f"{k} ({v})" for k, v in e["affected"].items()) or "–"
        nodes = (" · nodes: " + ", ".join(f"{k} ({v})" for k, v in e["nodes"].items())) if e["nodes"] else ""
        m = e["metrics"]
        cards.append(f"""<div class=card><span class="pill {e['severity']}">{e['severity']}</span>
        <b>{html.escape(e['type'])}</b> &nbsp;<span class=muted>{e['window_start']} → {e['window_end']} · score {e['score']}</span>
        <div><b>Why:</b> {html.escape(e['reasons'])}</div>
        <div class=muted>volume {m['volume']} · errors {m['errors']} · warnings {m['warnings']} · error rate {m['error_rate']:.1%} · new events {m['new_events']}
        {(' · p95 ' + format(m['resp_p95'], '.2f') + 's') if 'resp_p95' in m else ''}</div>
        <div><b>Affected:</b> {html.escape(aff)}{html.escape(nodes)}</div>
        <h3>Top contributing events (lift = share in this window ÷ overall share)</h3>
        <table><tr><th>Event</th><th>Count</th><th>Lift</th><th>Template</th></tr>{te}</table>
        <h3>Log evidence</h3>{sn}</div>""")

    ew = R["early"]
    pe = pd.DataFrame(ew["precursor_events"])
    pm = pd.DataFrame(ew["precursor_metrics"])
    inc = pd.DataFrame(ew["incidents"])
    key_ev = R["key_events"].copy()
    if len(key_ev):
        key_ev["template"] = key_ev["template"].str.slice(0, 110)
    val = ""
    if R["validation"]:
        val = "<h2>Validation against known failures (ground-truth labels)</h2><table><tr><th>Level</th><th>Precision</th><th>Recall</th><th>F1</th><th>TP</th><th>FP</th><th>FN</th></tr>" + "".join(
            f"<tr><td>{k}</td><td>{v['precision']}</td><td>{v['recall']}</td><td>{v['f1']}</td><td>{v['TP']}</td><td>{v['FP']}</td><td>{v['FN']}</td></tr>"
            for k, v in R["validation"].items() if isinstance(v, dict)) + "</table>"
    llm = ""
    if R.get("llm_summary"):
        llm = f"<h2>Agent narrative (LLM, grounded on evidence pack)</h2><div class=card><pre style='background:#f9fafb;color:#1f2937'>{html.escape(R['llm_summary'])}</pre></div>"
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

    doc = f"""<!DOCTYPE html><html><head><meta charset=utf-8><title>LogPulse Day 1 report</title><style>{CSS}</style></head><body>
<h1>LogPulse · Day 1: the system's eyes</h1>
<p class=sub>{html.escape(os.path.basename(ing['file']))} · generated by the Log Analysis Agent</p>
<div class=kpis>{kpis}</div>
<h2>Key findings</h2><ul>{findings_li}</ul>
{llm}
<h2>1 · Ingest &amp; explore</h2><table>{ov_rows}</table>
{I('levels')}
<h2>2 · Parse &amp; structure</h2>
<p>Raw lines → masked (IPs, block ids, UUIDs, numbers, paths) → Drain template mining → structured table
(<code>{os.path.basename(paths['structured_logs'])}</code>) with timestamp, level, service, component, node, session id, event id, template, response time, HTTP status.</p>
{I('templates')}
<h2>3 · Key events &amp; baseline metrics</h2>
{I('signals')}
<h3>Important events (errors, warnings, restarts, timeouts)</h3>{_t(key_ev)}
{I('timeline')}{I('latency')}{I('heat')}
<h2>4 · Early anomalies with evidence</h2>
<p class=muted>Detectors: rolling robust z-score (median/MAD of the previous 24 windows, threshold {3.5}) on volume, errors, error rate and p95 latency;
new event types not seen in the baseline period; Isolation Forest on the window × event-type matrix. Volume spikes with no error or new-event change are classified as <b>benign</b>.</p>
{''.join(cards) or '<p class=muted>No anomalies flagged.</p>'}
{val}
{sess}
<h2>Early signals that indicate risk</h2>
<p class=muted>Events and metrics that appear more often in the 6 windows before each incident than in quiet windows. These are candidate features for Day 2 prediction.</p>
<h3>Incidents (merged consecutive medium/high windows)</h3>{_t(inc)}
<h3>Precursor events</h3>{_t(pe)}
<h3>Precursor metrics</h3>{_t(pm)}
<h2>5 · Hand-off to Day 2</h2><ul>{day2_li}</ul>
<p class=muted>Files: findings.json (evidence pack), window_metrics.csv, templates.csv, {os.path.basename(paths['structured_logs'])}{', session_scores.csv' if R['sessions'] is not None else ''}.</p>
<h2>Agent trace</h2><table><tr><th>Step</th><th>Time</th><th>Result</th></tr>{trace}</table>
</body></html>"""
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
    if R.get("llm_summary"):
        md += ["", "## Agent narrative", R["llm_summary"]]
    with open(os.path.join(out_dir, "findings.md"), "w") as fh:
        fh.write("\n".join(md))
    paths["findings_md"] = os.path.join(out_dir, "findings.md")
    return paths
