"""Step 1 - Ingest: format detection and line-level field extraction.

Every supported format is turned into the same columns:
    timestamp, level, service, component, node, session_id, content, label (if known)
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Callable, Optional

import pandas as pd

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
BLK_RE = re.compile(r"blk_-?\d+")
INSTANCE_RE = re.compile(r"\[instance: ([0-9a-f\-]{36})\]")

# ---------------------------------------------------------------- BGL / Thunderbird
# "- 1117838570 2005.06.03 R02-M1-N0-C:J12-U11 2005-06-03-15.42.50.675872 R02-M1-N0-C:J12-U11 RAS KERNEL INFO msg"
BGL_RE = re.compile(
    r"^(?P<label>\S+) (?P<epoch>\d{9,11}) (?P<date>\d{4}\.\d{2}\.\d{2}) (?P<node>\S+) (?P<time>\d{4}-\d{2}-\d{2}-\d{2}\.\d{2}\.\d{2}\.\d+) (?P<node2>\S+) "
    r"(?P<type>\S+) (?P<component>\S+) (?P<level>\S+) ?(?P<content>.*)$"
)


def parse_bgl(line: str) -> Optional[dict]:
    m = BGL_RE.match(line)
    if not m:
        return None
    d = m.groupdict()
    try:
        ts = datetime.strptime(d["time"], "%Y-%m-%d-%H.%M.%S.%f")
    except ValueError:
        ts = pd.to_datetime(int(d["epoch"]), unit="s").to_pydatetime()
    return {
        "timestamp": ts,
        "level": d["level"].upper(),
        "service": d["type"],
        "component": d["component"],
        "node": d["node"],
        "session_id": d["node"],
        "content": d["content"],
        # BGL ground truth: '-' = normal, anything else is an alert category (e.g. KERNDTLB)
        "label": 0 if d["label"] == "-" else 1,
        "alert_type": None if d["label"] == "-" else d["label"],
    }


# ---------------------------------------------------------------- HDFS
# "081109 203615 148 INFO dfs.DataNode$PacketResponder: PacketResponder 1 for block blk_38865049064139660 terminating"
HDFS_RE = re.compile(
    r"^(?P<date>\d{6}) (?P<time>\d{6}) (?P<pid>\d+) (?P<level>\w+) (?P<component>[^:]+): (?P<content>.*)$"
)


def parse_hdfs(line: str) -> Optional[dict]:
    m = HDFS_RE.match(line)
    if not m:
        return None
    d = m.groupdict()
    ts = datetime.strptime(d["date"] + d["time"], "%y%m%d%H%M%S")
    blk = BLK_RE.search(d["content"])
    comp = d["component"]
    return {
        "timestamp": ts,
        "level": d["level"].upper(),
        "service": comp.split("$")[0].split(".")[-1] if "." in comp else comp,
        "component": comp,
        "node": None,
        "session_id": blk.group(0) if blk else None,
        "content": d["content"],
    }


# ---------------------------------------------------------------- OpenStack
# "nova-api.log.1.2017-05-16_13:53:08 2017-05-16 00:00:00.008 25746 INFO nova.osapi_compute.wsgi.server [req-...] msg"
OPENSTACK_RE = re.compile(
    r"^(?P<logfile>\S+) (?P<date>\d{4}-\d{2}-\d{2}) (?P<time>\d{2}:\d{2}:\d{2}\.\d+) (?P<pid>\d+) "
    r"(?P<level>\w+) (?P<component>\S+) (?:\[(?P<req>[^\]]*)\] )?(?P<content>.*)$"
)


def parse_openstack(line: str) -> Optional[dict]:
    m = OPENSTACK_RE.match(line)
    if not m:
        return None
    d = m.groupdict()
    ts = datetime.strptime(d["date"] + " " + d["time"], "%Y-%m-%d %H:%M:%S.%f")
    inst = INSTANCE_RE.search(d["content"])
    return {
        "timestamp": ts,
        "level": d["level"].upper(),
        "service": d["logfile"].split(".log")[0],  # nova-api / nova-compute / nova-scheduler
        "component": d["component"],
        "node": None,
        "session_id": inst.group(1) if inst else None,
        "content": d["content"],
    }


# ---------------------------------------------------------------- Generic fallback
GENERIC_TS = [
    (re.compile(r"(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?)"), None),
    (re.compile(r"(\d{2}/\w{3}/\d{4}:\d{2}:\d{2}:\d{2})"), "%d/%b/%Y:%H:%M:%S"),
]
GENERIC_LEVEL = re.compile(r"\b(TRACE|DEBUG|INFO|NOTICE|WARN|WARNING|ERROR|ERR|SEVERE|FATAL|CRITICAL|FAILURE)\b", re.I)


def parse_generic(line: str) -> Optional[dict]:
    ts = None
    for rx, fmt in GENERIC_TS:
        m = rx.search(line)
        if m:
            try:
                ts = pd.to_datetime(m.group(1).replace(",", "."), format=fmt) if fmt else pd.to_datetime(m.group(1).replace(",", "."))
            except Exception:
                ts = None
            break
    lv = GENERIC_LEVEL.search(line)
    return {
        "timestamp": ts,
        "level": lv.group(1).upper() if lv else "UNKNOWN",
        "service": None,
        "component": None,
        "node": None,
        "session_id": None,
        "content": line,
    }


PARSERS: dict[str, Callable[[str], Optional[dict]]] = {
    "bgl": parse_bgl,
    "thunderbird": parse_bgl,
    "hdfs": parse_hdfs,
    "openstack": parse_openstack,
    "generic": parse_generic,
}


def detect_format(lines: list[str]) -> str:
    probe = [l for l in lines[:200] if l.strip()]
    best, best_hits = "generic", 0
    for name in ("bgl", "hdfs", "openstack"):
        hits = sum(1 for l in probe if PARSERS[name](l) is not None)
        if hits > best_hits:
            best, best_hits = name, hits
    return best if best_hits >= 0.6 * max(len(probe), 1) else "generic"


def load_logs(path: str, fmt: str = "auto", max_lines: Optional[int] = None) -> tuple[pd.DataFrame, dict]:
    """Read a raw log file into a normalised DataFrame. Returns (df, ingest_stats)."""
    with open(path, "r", errors="replace") as fh:
        lines = []
        for i, l in enumerate(fh):
            if max_lines and i >= max_lines:
                break
            lines.append(l.rstrip("\n"))
    if fmt == "auto":
        fmt = detect_format(lines)
    parse = PARSERS[fmt]
    rows, failed = [], 0
    for i, l in enumerate(lines):
        if not l.strip():
            continue
        r = parse(l)
        if r is None:  # keep the line - never silently drop data
            failed += 1
            r = parse_generic(l)
        r["line_no"] = i + 1
        r["raw"] = l
        rows.append(r)
    df = pd.DataFrame(rows)
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    if df["timestamp"].isna().all():  # no time info at all: synthesise an ordering clock
        df["timestamp"] = pd.Timestamp("2000-01-01") + pd.to_timedelta(df["line_no"], unit="s")
    else:
        df["timestamp"] = df["timestamp"].ffill().bfill()
    df = df.sort_values(["timestamp", "line_no"], kind="stable").reset_index(drop=True)
    stats = {
        "file": path,
        "format": fmt,
        "lines_read": len(lines),
        "lines_parsed_by_format": len(rows) - failed,
        "lines_fallback_generic": failed,
        "parse_rate": round((len(rows) - failed) / max(len(rows), 1), 4),
    }
    return df, stats


def load_labels(df: pd.DataFrame, fmt: str, labels_path: Optional[str]) -> pd.DataFrame:
    """Attach ground-truth labels for validation.
    HDFS  -> anomaly_label.csv  (BlockId,Label with Normal/Anomaly)
    OpenStack -> anomaly_labels.txt (one anomalous instance id per line)
    BGL labels are already embedded in each line.
    """
    if not labels_path:
        return df
    if fmt == "hdfs":
        lab = pd.read_csv(labels_path)
        bad = set(lab.loc[lab["Label"].astype(str).str.lower().str.startswith("anom"), "BlockId"])
        df["label"] = df["session_id"].isin(bad).astype(int)
    else:
        with open(labels_path) as fh:
            ids = {l.strip() for l in fh if l.strip() and not l.startswith("#")}
        df["label"] = df["session_id"].isin(ids).astype(int)
    return df
