"""Step 3 - Discover key events & metrics: event signals, baselines, windowed metrics."""
from __future__ import annotations

import re
from typing import Optional

import numpy as np
import pandas as pd

LEVEL_SEVERITY = {
    "TRACE": 0, "DEBUG": 0, "INFO": 1, "NOTICE": 1, "UNKNOWN": 1,
    "WARN": 2, "WARNING": 2,
    "ERR": 3, "ERROR": 3, "SEVERE": 3,
    "FATAL": 4, "FAILURE": 4, "CRITICAL": 4, "PANIC": 4,
}

# Keyword signals (checked on the message text). First match wins.
SIGNALS = [
    ("crash", r"\b(panic|segfault|core dump|core files|fatal|crash(ed)?|kernel panic|machine check)\b"),
    ("timeout", r"\b(time[d ]?out|timed out|deadline exceeded|no response|unreachable)\b"),
    ("restart", r"\b(restart(ed|ing)?|reboot(ed|ing)?|shutting down|shutdown|re-?initiali[sz]|respawn)\b"),
    ("resource", r"\b(out of memory|oom|no space|disk full|quota|memory|cpu|too many open files|resource)\b"),
    ("slow", r"\b(slow|latency|took too long|exceed(ed|s)? (the )?threshold|degraded|backlog|congest)"),
    ("io_error", r"\b(i/o error|ioerror|parity|ecc|corrupt(ed)?|checksum|bad block|cache .*error)\b"),
    ("network", r"\b(connection (refused|reset|closed)|broken pipe|socket|network|link down|packet loss)\b"),
    ("auth", r"\b(denied|unauthori[sz]ed|forbidden|authentication fail|invalid user|permission)\b"),
    ("exception", r"\b(exception|traceback|error|fail(ed|ure)?|cannot|can't|unable|invalid|refused|abort(ed)?)\b"),
]
_SIG_RX = [(n, re.compile(p, re.I)) for n, p in SIGNALS]


def _signal(text: str) -> str:
    for name, rx in _SIG_RX:
        if rx.search(text):
            return name
    return "none"


def annotate_events(df: pd.DataFrame) -> pd.DataFrame:
    df["severity"] = df["level"].map(LEVEL_SEVERITY).fillna(1).astype(int)
    # Signal per template (fast: classify unique templates, not every line)
    tpl_sig = {t: _signal(t) for t in df["template"].unique()}
    df["signal"] = df["template"].map(tpl_sig)
    # "corrected"/"recovered" messages are informational, not failures
    benign = df["template"].str.contains(r"\bcorrected\b|\brecovered\b|\bsuccess", case=False, regex=True)
    # keywords can promote INFO/unknown lines to errors, but an explicit WARN level stays a warning
    kw_err = df["signal"].isin(["crash", "timeout", "exception", "io_error"]) & ~benign & (df["severity"] != 2)
    df["is_error"] = ((df["severity"] >= 3) | kw_err).astype(int)
    df["is_warning"] = ((df["severity"] == 2) | (df["signal"].isin(["restart", "resource", "network", "auth", "slow"]) & (df["is_error"] == 0))).astype(int)
    if "http_status" in df:
        df.loc[df["http_status"] >= 500, "is_error"] = 1
        df.loc[(df["http_status"] >= 400) & (df["http_status"] < 500), "is_warning"] = 1
    df.loc[df["is_error"] == 1, "is_warning"] = 0  # each line counts once
    return df


def choose_window(df: pd.DataFrame, target_windows: int = 200) -> str:
    """Pick a window size giving ~target_windows buckets over the data span."""
    span = (df["timestamp"].max() - df["timestamp"].min()).total_seconds()
    for w, sec in [("10s", 10), ("30s", 30), ("1min", 60), ("5min", 300), ("15min", 900),
                   ("1h", 3600), ("6h", 21600), ("1D", 86400), ("7D", 604800)]:
        if span / sec <= target_windows:
            return w
    return "30D"


def window_metrics(df: pd.DataFrame, window: str) -> pd.DataFrame:
    """One row per time window with volume / error / latency / diversity metrics."""
    g = df.set_index("timestamp").groupby(pd.Grouper(freq=window))
    m = pd.DataFrame({
        "volume": g.size(),
        "errors": g["is_error"].sum(),
        "warnings": g["is_warning"].sum(),
        "fatal": g["severity"].apply(lambda s: int((s >= 4).sum())),
        "distinct_events": g["event_id"].nunique(),
        "distinct_sessions": g["session_id"].nunique(),
    })
    if "resp_time_s" in df and df["resp_time_s"].notna().any():
        m["resp_p50"] = g["resp_time_s"].median()
        m["resp_p95"] = g["resp_time_s"].quantile(0.95)
    if "label" in df and df["label"].notna().any():
        m["true_anomalous_lines"] = g["label"].sum()
    m = m.fillna(0)
    m["error_rate"] = np.where(m["volume"] > 0, m["errors"] / m["volume"].clip(lower=1), 0.0)
    m.index.name = "window_start"
    return m


def service_window_errors(df: pd.DataFrame, window: str, by: str = "service", top: int = 12) -> pd.DataFrame:
    col = by if df[by].notna().any() else "component"
    keep = df.loc[df["is_error"] == 1, col].value_counts().head(top).index
    sub = df[df[col].isin(keep) & (df["is_error"] == 1)]
    if sub.empty:
        return pd.DataFrame()
    return sub.groupby([pd.Grouper(key="timestamp", freq=window), col]).size().unstack(fill_value=0)


def event_count_matrix(df: pd.DataFrame, window: str) -> pd.DataFrame:
    return df.groupby([pd.Grouper(key="timestamp", freq=window), "event_id"]).size().unstack(fill_value=0)


def key_events(df: pd.DataFrame, top: int = 15) -> pd.DataFrame:
    """Important events: errors/warnings/restarts/timeouts ranked by count and severity."""
    imp = df[(df["is_error"] == 1) | (df["is_warning"] == 1) | (df["signal"] != "none")]
    if imp.empty:
        return pd.DataFrame()
    t = (imp.groupby(["event_id", "template", "signal"])
         .agg(count=("line_no", "size"), max_severity=("severity", "max"),
              services=("service", lambda s: ", ".join(map(str, s.dropna().unique()[:4]))),
              first_seen=("timestamp", "min"), last_seen=("timestamp", "max"))
         .reset_index()
         .sort_values(["max_severity", "count"], ascending=[False, False]))
    return t.head(top)


def overview(df: pd.DataFrame, templates: pd.DataFrame) -> dict:
    o = {
        "lines": int(len(df)),
        "time_start": str(df["timestamp"].min()),
        "time_end": str(df["timestamp"].max()),
        "time_span_hours": round((df["timestamp"].max() - df["timestamp"].min()).total_seconds() / 3600, 2),
        "templates": int(len(templates)),
        "levels": df["level"].value_counts().to_dict(),
        "signals": df["signal"].value_counts().to_dict(),
        "services": df["service"].value_counts().head(15).to_dict() if df["service"].notna().any() else {},
        "components": df["component"].value_counts().head(15).to_dict() if df["component"].notna().any() else {},
        "nodes": int(df["node"].nunique()) if "node" in df else 0,
        "sessions": int(df["session_id"].nunique()),
        "error_lines": int(df["is_error"].sum()),
        "warning_lines": int(df["is_warning"].sum()),
    }
    if "label" in df and df["label"].notna().any():
        o["labelled_anomalous_lines"] = int(df["label"].fillna(0).sum())
        o["labelled_anomaly_pct"] = round(100 * df["label"].fillna(0).mean(), 2)
    if "alert_type" in df and df["alert_type"].notna().any():
        o["alert_types"] = df["alert_type"].value_counts().head(10).to_dict()
    return o
