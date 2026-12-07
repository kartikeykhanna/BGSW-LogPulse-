"""Step 4 - Detect early anomalies (statistical + ML) and extract evidence.

Detectors on time windows
  * robust z-score (median/MAD vs a rolling past baseline) on volume, errors, error rate, p95 latency
  * new-template detector: an event type never seen during the baseline period appears
  * Isolation Forest on the window x event-type count matrix (behaviour change)
Each flagged window gets a type, so normal spikes are separated from real anomalies:
  benign_volume_spike | error_burst | new_failure_mode | latency_degradation | behaviour_change
Detectors on sessions (HDFS block, OpenStack instance, BGL node)
  * Isolation Forest on per-session event-count vectors + rare-event rule
"""
from __future__ import annotations

from typing import Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

Z_TH = 3.5


def robust_z(series: pd.Series, lookback: int = 24, min_periods: int = 5, counts: bool = False) -> pd.Series:
    """z-score of each point vs the median/MAD of the *previous* `lookback` windows (no peeking)."""
    s = series.astype(float)
    past = s.shift(1)
    med = past.rolling(lookback, min_periods=min_periods).median()
    mad = (past - med).abs().rolling(lookback, min_periods=min_periods).median()
    gmed = s.median()
    gmad = (s - gmed).abs().median()
    med = med.fillna(gmed)
    mad = mad.fillna(gmad)
    scale = 1.4826 * mad
    floor = max(1.4826 * gmad, s.std() * 0.1 if s.std() > 0 else 0, 1e-6)
    scale = scale.where(scale > floor, floor)
    if counts:  # Poisson noise floor: sparse counts (median ~0) must not give huge z for 3-5 events
        scale = np.maximum(scale, np.sqrt(med.clip(lower=0) + 1) * 1.5)
    return ((s - med) / scale).fillna(0)


def detect_windows(df: pd.DataFrame, metrics: pd.DataFrame, counts: pd.DataFrame,
                   baseline_frac: float = 0.3, contamination: float = 0.05,
                   min_errors: int = 3, seed: int = 42) -> pd.DataFrame:
    #Statistical,new event types, if
    w = metrics.copy()
    nonempty = w["volume"] > 0
    w["z_volume"] = robust_z(w["volume"], counts=True)
    w["z_errors"] = robust_z(w["errors"], counts=True)
    w["z_error_rate"] = robust_z(w["error_rate"])
    w["z_warnings"] = robust_z(w["warnings"], counts=True)
    w["z_resp_p95"] = robust_z(w["resp_p95"]) if "resp_p95" in w else 0.0

    # ---- new event types after the baseline period
    n_base = max(int(len(w) * baseline_frac), 1)
    base_end = w.index[min(n_base, len(w) - 1)]
    seen_in_base = set(df.loc[df["timestamp"] < base_end, "event_id"].unique())
    first_seen = df.groupby("event_id")["timestamp"].min()
    err_events = set(df.loc[(df["is_error"] == 1) | (df["is_warning"] == 1), "event_id"].unique())
    new_ev = first_seen[~first_seen.index.isin(seen_in_base)]
    win_floor = new_ev.dt.floor(pd.tseries.frequencies.to_offset(w.index.freq)) if w.index.freq else new_ev
    w["new_events"] = 0
    w["new_error_events"] = 0
    for ev, ts in win_floor.items():
        if ts in w.index:
            w.loc[ts, "new_events"] += 1
            if ev in err_events:
                w.loc[ts, "new_error_events"] += 1

    # ---- Isolation Forest on event-count vectors (log-scaled, row-normalised + volume)
    w["if_score"] = 0.0
    w["if_outlier"] = 0
    X = counts.reindex(w.index).fillna(0)
    X = X.loc[nonempty]
    if len(X) >= 10 and X.shape[1] >= 2:
        feats = np.log1p(X.values)
        feats = feats / (np.linalg.norm(feats, axis=1, keepdims=True) + 1e-9)
        feats = np.hstack([feats, np.log1p(X.values.sum(1, keepdims=True)) / 10])
        iso = IsolationForest(n_estimators=200, contamination=contamination, random_state=seed)
        base_rows = min(max(int(len(X) * baseline_frac), 10), len(X))
        iso.fit(feats[:base_rows] if base_rows >= 10 else feats)
        score = -iso.score_samples(feats)
        thr = np.quantile(-iso.score_samples(feats[:base_rows]), 1 - contamination)
        w.loc[X.index, "if_score"] = score
        w.loc[X.index, "if_outlier"] = (score > thr).astype(int)

    # ---- rules -> type & severity
    reasons, types, sev, score = [], [], [], []
    last_ts = w.index[-1]
    for ts, r in w.iterrows():
        rs = []
        err_spike = r["z_errors"] > Z_TH and r["errors"] >= min_errors
        rate_spike = r["z_error_rate"] > Z_TH and r["errors"] >= min_errors
        vol_spike = r["z_volume"] > Z_TH and r["volume"] > 0
        lat_spike = r.get("z_resp_p95", 0) > Z_TH
        new_err = r["new_error_events"] > 0
        new_any = r["new_events"] > 0
        ml = r["if_outlier"] == 1
        # a sudden drop in log volume (service stopped logging). Skip the last (usually partial) window.
        silence = r["z_volume"] < -Z_TH and ts != last_ts and r["volume"] < 0.2 * w["volume"].median()
        warn_spike = r["z_warnings"] > Z_TH and r["warnings"] >= max(min_errors, 5)
        partial_last = ts == last_ts and r["volume"] < 0.8 * w["volume"].median()
        support = (not partial_last) and max(r["z_errors"], r["z_error_rate"], abs(r["z_volume"]), r.get("z_resp_p95", 0)) > 2 or new_any
        if err_spike: rs.append(f"error count {int(r['errors'])} (z={r['z_errors']:.1f})")
        if rate_spike: rs.append(f"error rate {r['error_rate']:.1%} (z={r['z_error_rate']:.1f})")
        if vol_spike: rs.append(f"log volume {int(r['volume'])} (z={r['z_volume']:.1f})")
        if lat_spike: rs.append(f"p95 response time {r['resp_p95']:.2f}s (z={r['z_resp_p95']:.1f})")
        if new_err: rs.append(f"{int(r['new_error_events'])} new error/warning event type(s)")
        elif new_any: rs.append(f"{int(r['new_events'])} new event type(s)")
        if ml: rs.append(f"unusual event mix (IsolationForest score {r['if_score']:.2f})")
        if warn_spike: rs.append(f"warnings {int(r['warnings'])} (z={r['z_warnings']:.1f}) - warning build-up")
        if silence: rs.append(f"log volume dropped to {int(r['volume'])} (z={r['z_volume']:.1f}) - possible outage/stopped service")

        if new_err and (err_spike or rate_spike):
            t, s = "new_failure_mode", 3
        elif err_spike or rate_spike:
            t, s = "error_burst", 3 if r["fatal"] > 0 or max(r["z_errors"], r["z_error_rate"]) > 2 * Z_TH else 2
        elif new_err:
            t, s = "new_failure_mode", 2
        elif lat_spike:
            t, s = "latency_degradation", 2
        elif silence:
            t, s = "log_silence", 2
        elif warn_spike:
            t, s = "warning_buildup", 1
        elif ml and support:
            t, s = "behaviour_change", 1
        elif vol_spike and not (err_spike or rate_spike or new_err):
            t, s = "benign_volume_spike", 0
        else:
            t, s = "", -1
        sc = (max(r["z_errors"], 0) + max(r["z_error_rate"], 0) + 0.5 * max(r.get("z_resp_p95", 0), 0)
              + 3 * r["new_error_events"] + 2 * r["if_outlier"] + 0.3 * max(r["z_volume"], 0))
        reasons.append("; ".join(rs)); types.append(t); sev.append(s); score.append(round(float(sc), 2))
    w["anomaly_type"] = types
    w["severity_level"] = sev
    w["anomaly_score"] = score
    w["reasons"] = reasons
    w["is_anomaly"] = (w["severity_level"] >= 1).astype(int)
    w.loc[~nonempty & (w["anomaly_type"] != "log_silence"), "is_anomaly"] = 0
    return w


SEV_NAME = {0: "info", 1: "low", 2: "medium", 3: "high"}


def window_evidence(df: pd.DataFrame, win: pd.DataFrame, window: str, counts: pd.DataFrame,
                    max_windows: int = 25, n_lines: int = 5) -> list[dict]:
    """Evidence pack per flagged window: metrics vs baseline, top contributing events, log snippets."""
    flagged = win[(win["is_anomaly"] == 1) | (win["anomaly_type"] == "benign_volume_spike")]
    flagged = flagged.sort_values(["severity_level", "anomaly_score"], ascending=False).head(max_windows)
    off = pd.tseries.frequencies.to_offset(window)
    base_rate = counts.sum() / max(counts.values.sum(), 1)
    out = []
    for ts, r in flagged.iterrows():
        sub = df[(df["timestamp"] >= ts) & (df["timestamp"] < ts + off)]
        ec = sub["event_id"].value_counts()
        share = ec / max(len(sub), 1)
        lift = (share / base_rate.reindex(share.index).replace(0, np.nan)).fillna(99).round(1)
        tpl = sub.drop_duplicates("event_id").set_index("event_id")["template"]
        top = (pd.DataFrame({"count": ec, "lift_vs_normal": lift, "template": tpl.reindex(ec.index)})
               .sort_values(["lift_vs_normal", "count"], ascending=False).head(5))
        errs = sub[(sub["is_error"] == 1) | (sub["is_warning"] == 1)]
        snip = (errs if not errs.empty else sub).sort_values("severity", ascending=False).drop_duplicates("event_id").head(n_lines)
        aff_col = "service" if sub["service"].notna().any() else "component"
        affected = errs[aff_col].value_counts().head(5).to_dict() if not errs.empty else {}
        nodes = errs["node"].value_counts().head(5).to_dict() if "node" in errs and errs["node"].notna().any() else {}
        out.append({
            "window_start": str(ts), "window_end": str(ts + off),
            "type": r["anomaly_type"], "severity": SEV_NAME.get(int(r["severity_level"]), "info"),
            "score": float(r["anomaly_score"]), "reasons": r["reasons"],
            "metrics": {k: (round(float(r[k]), 4) if isinstance(r[k], (float, np.floating)) else int(r[k]))
                        for k in ["volume", "errors", "warnings", "fatal", "error_rate", "new_events"] + (["resp_p95"] if "resp_p95" in r else [])},
            "affected": affected, "nodes": nodes,
            "top_events": [{"event_id": i, **{k: (v if not isinstance(v, (np.integer, np.floating)) else float(v)) for k, v in row.items()}}
                           for i, row in top.iterrows()],
            "log_snippets": snip["raw"].str.slice(0, 300).tolist(),
        })
    return out


def incidents_from_windows(win: pd.DataFrame, gap: int = 1) -> list[tuple]:
    """Incidents = merged consecutive *high* windows (or log silences); lower-severity windows before
    them are treated as early warnings. Falls back to medium windows if nothing is high.
    Returns [(start_ts, end_ts, peak_ts)]."""
    idx = list(win.index)
    is_hot = (win["severity_level"] >= 3) | (win["anomaly_type"] == "log_silence")
    if not is_hot.any():
        is_hot = win["severity_level"] >= 2
    hot = [i for i, h in enumerate(is_hot.values) if h]
    incs, cur = [], []
    for i in hot:
        if cur and i - cur[-1] > gap + 1:
            incs.append(cur); cur = []
        cur.append(i)
    if cur:
        incs.append(cur)
    res = []
    for c in incs:
        peak = max(c, key=lambda i: win.iloc[i]["anomaly_score"])
        res.append((idx[c[0]], idx[c[-1]], idx[peak]))
    return res


def early_warning_signals(df: pd.DataFrame, win: pd.DataFrame, counts: pd.DataFrame,
                          lookback: int = 6, top: int = 10) -> dict:
    """Which events / metrics rise in the `lookback` windows BEFORE incidents (vs quiet windows)?
    This is the bridge to Day-2 prediction: high-lift precursors = candidate predictive features."""
    incs = incidents_from_windows(win)
    idx = list(win.index)
    pos = {t: i for i, t in enumerate(idx)}
    pre, inc_rows = set(), set()
    for s, e, _ in incs:
        a, b = pos[s], pos[e]
        inc_rows.update(range(a, b + 1))
        pre.update(range(max(0, a - lookback), a))
    pre -= inc_rows
    quiet = [i for i in range(len(idx)) if i not in pre and i not in inc_rows and win.iloc[i]["volume"] > 0]
    result = {"incidents": [], "precursor_events": [], "precursor_metrics": []}
    for s, e, p in incs:  # earliest flagged window in the look-back = how early we would have warned
        a = pos[s]
        early_i = [i for i in range(max(0, a - lookback), a) if win.iloc[i]["is_anomaly"] == 1]
        lead = (idx[a] - idx[early_i[0]]).total_seconds() / 60 if early_i else 0.0
        result["incidents"].append({
            "start": str(s), "end": str(e), "peak": str(p),
            "type": win.loc[p, "anomaly_type"], "peak_reasons": win.loc[p, "reasons"],
            "first_warning": str(idx[early_i[0]]) if early_i else None,
            "first_warning_type": win.iloc[early_i[0]]["anomaly_type"] if early_i else None,
            "warning_lead_minutes": round(lead, 1)})
    if not incs or not pre or not quiet:
        return result
    C = counts.reindex(idx).fillna(0)
    pre_rate = (C.iloc[sorted(pre)] > 0).mean()
    quiet_rate = (C.iloc[quiet] > 0).mean()
    lift = (pre_rate + 0.01) / (quiet_rate + 0.01)
    cand = lift[(pre_rate >= 0.2) & (lift >= 1.5)].sort_values(ascending=False).head(top)
    tpl = df.drop_duplicates("event_id").set_index("event_id")["template"]
    sig = df.drop_duplicates("event_id").set_index("event_id")["signal"]
    # lead time: how long before each incident start did the precursor first appear (within lookback)
    for ev, l in cand.items():
        leads = []
        for s, _, _ in incs:
            a = pos[s]
            hits = [i for i in range(max(0, a - lookback), a) if C.iloc[i].get(ev, 0) > 0]
            if hits:
                leads.append((idx[a] - idx[hits[0]]).total_seconds() / 60)
        result["precursor_events"].append({
            "event_id": ev, "template": tpl.get(ev, ""), "signal": sig.get(ev, ""),
            "seen_before_incidents_pct": round(100 * float(pre_rate[ev]), 1),
            "seen_in_quiet_windows_pct": round(100 * float(quiet_rate[ev]), 1),
            "lift": round(float(l), 2),
            "median_lead_minutes": round(float(np.median(leads)), 1) if leads else None,
        })
    for m in [c for c in ["warnings", "errors", "error_rate", "volume", "distinct_events", "resp_p95"] if c in win]:
        pv, qv = win.iloc[sorted(pre)][m].mean(), win.iloc[quiet][m].mean()
        eps = max(float(win[m].mean()) * 0.05, 1e-9)  # smoothing so 0-baselines don't explode
        result["precursor_metrics"].append({"metric": m, "before_incidents": round(float(pv), 4),
                                            "quiet_periods": round(float(qv), 4),
                                            "ratio": round(float((pv + eps) / (qv + eps)), 2)})
    result["precursor_metrics"].sort(key=lambda d: -d["ratio"])
    return result


def detect_sessions(df: pd.DataFrame, contamination: float = 0.03, seed: int = 42,
                    rare_th: float = 0.005, top: int = 15) -> Optional[pd.DataFrame]:
    """Session-level detection (block / instance / node). Returns per-session scores or None."""
    s = df.dropna(subset=["session_id"])
    if s["session_id"].nunique() < 20:
        return None
    M = s.groupby(["session_id", "event_id"]).size().unstack(fill_value=0)
    out = score_session_counts(M, contamination, seed, rare_th)
    agg = s.groupby("session_id").agg(lines=("line_no", "size"), errors=("is_error", "sum"),
                                      start=("timestamp", "min"), end=("timestamp", "max"))
    out = out.join(agg)
    if "label" in s and s["label"].notna().any():
        out["label"] = s.groupby("session_id")["label"].max()
    return out.sort_values("if_score", ascending=False)


def score_session_counts(M: pd.DataFrame, contamination: float = 0.03, seed: int = 42,
                         rare_th: float = 0.005) -> pd.DataFrame:
    feats = np.log1p(M.values)
    iso = IsolationForest(n_estimators=200, contamination=contamination, random_state=seed).fit(feats)
    out = pd.DataFrame(index=M.index)
    out["if_score"] = -iso.score_samples(feats)
    out["if_outlier"] = (iso.predict(feats) == -1).astype(int)
    doc_freq = (M > 0).mean()
    rare = doc_freq[doc_freq < rare_th].index
    out["rare_events"] = (M[rare] > 0).sum(1) if len(rare) else 0
    out["is_anomaly"] = ((out["if_outlier"] == 1) | (out["rare_events"] > 0)).astype(int)
    return out


def evaluate(pred: pd.Series, truth: pd.Series) -> dict:
    p, t = pred.astype(int), truth.fillna(0).astype(int)
    tp = int(((p == 1) & (t == 1)).sum()); fp = int(((p == 1) & (t == 0)).sum())
    fn = int(((p == 0) & (t == 1)).sum()); tn = int(((p == 0) & (t == 0)).sum())
    prec = tp / (tp + fp) if tp + fp else 0.0
    rec = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"TP": tp, "FP": fp, "FN": fn, "TN": tn, "precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 3)}
