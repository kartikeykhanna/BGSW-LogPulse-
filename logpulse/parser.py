"""Step 2 - Parse & structure: masking + Drain log-template mining (pure Python, no deps).

Drain (He et al., ICWS 2017) groups log messages with a fixed-depth tree:
length -> first tokens -> leaf clusters, merged by token similarity.
If the `drain3` package is installed you can swap it in, but this
implementation is dependency-free so the pipeline runs anywhere.
"""
from __future__ import annotations

import re
import pandas as pd

# Order matters: specific patterns first.
MASKS = [
    (re.compile(r"blk_-?\d+"), "<BLK>"),
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I), "<UUID>"),
    (re.compile(r"req-<UUID>"), "<REQ>"),
    (re.compile(r"(?:/?\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})(?::\d+)?"), "<IP>"),
    (re.compile(r"\b[A-Z]\d{2}-M\d-N[\dA-F](?:-[A-Z]:J\d{2}-U\d{2})?\b"), "<NODE>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b"), "<HEX>"),
    (re.compile(r"\b[0-9a-f]{16,}\b"), "<HEX>"),
    (re.compile(r"(?<![\w/])(?:/[\w.\-]+){2,}"), "<PATH>"),
    (re.compile(r"(?<![A-Za-z<\d])[-+]?\d+(?:\.\d+)?(?:ms|us|ns|s|sec|kb|mb|gb|KB|MB|GB|%)?(?![\w>])"), "<NUM>"),
]
WILDCARD = "<*>"


_REPEAT = re.compile(r"(<[A-Z]+>)(?:[\s,]+\1)+")


def mask(text: str) -> str:
    for rx, tok in MASKS:
        text = rx.sub(tok, text)
    return _REPEAT.sub(r"\1+", text)  # "<BLK> <BLK> <BLK>" -> "<BLK>+"


class _Cluster:
    __slots__ = ("cid", "tokens", "size")

    def __init__(self, cid: int, tokens: list[str]):
        self.cid, self.tokens, self.size = cid, tokens, 0

    @property
    def template(self) -> str:
        return " ".join(self.tokens)


class Drain:
    def __init__(self, depth: int = 4, sim_th: float = 0.4, max_children: int = 100):
        self.depth = max(depth - 2, 1)
        self.sim_th = sim_th
        self.max_children = max_children
        self.tree: dict = {}
        self.clusters: list[_Cluster] = []
        self._cache: dict[str, int] = {}

    @staticmethod
    def _is_var(tok: str) -> bool:
        return tok.startswith("<") and tok.endswith(">") or any(c.isdigit() for c in tok)

    def _leaf(self, tokens: list[str]) -> list:
        node = self.tree.setdefault(len(tokens), {})
        for tok in tokens[: self.depth]:
            key = WILDCARD if self._is_var(tok) else tok
            if key not in node and len(node) >= self.max_children:
                key = WILDCARD
            node = node.setdefault(key, {})
        return node.setdefault("__leaf__", [])

    def _sim(self, tpl: list[str], toks: list[str]) -> tuple[float, int]:
        same = params = 0
        for a, b in zip(tpl, toks):
            if a == WILDCARD:
                params += 1
            elif a == b:
                same += 1
        return same / max(len(tpl), 1), params

    def add(self, masked: str) -> int:
        cid = self._cache.get(masked)
        if cid is not None:
            self.clusters[cid].size += 1
            return cid
        toks = masked.split()
        if not toks:
            toks = ["<EMPTY>"]
        leaf = self._leaf(toks)
        best, best_sim, best_params = None, -1.0, -1
        for c in leaf:
            s, p = self._sim(c.tokens, toks)
            if s > best_sim or (s == best_sim and p > best_params):
                best, best_sim, best_params = c, s, p
        if best is not None and best_sim >= self.sim_th:
            best.tokens = [a if a == b else WILDCARD for a, b in zip(best.tokens, toks)]
        else:
            best = _Cluster(len(self.clusters), toks)
            self.clusters.append(best)
            leaf.append(best)
        best.size += 1
        self._cache[masked] = best.cid
        return best.cid

    def snapshot(self) -> dict:
        def save_tree(node):
            return {
                key: [cluster.cid for cluster in value] if key == "__leaf__" else save_tree(value)
                for key, value in node.items()
            }

        return {
            "clusters": [[cluster.tokens, cluster.size] for cluster in self.clusters],
            "tree": save_tree(self.tree),
            "cache": self._cache,
        }

    def restore(self, state: dict) -> None:
        def load_tree(node):
            return {
                key: [self.clusters[cid] for cid in value] if key == "__leaf__" else load_tree(value)
                for key, value in node.items()
            }

        self.clusters = []
        for cid, (tokens, size) in enumerate(state["clusters"]):
            cluster = _Cluster(cid, tokens)
            cluster.size = size
            self.clusters.append(cluster)
        self.tree = {int(length): load_tree(node) for length, node in state["tree"].items()}
        self._cache = state["cache"].copy()


def assign_templates(df: pd.DataFrame, drain: Drain) -> pd.DataFrame:
    masked = df["content"].fillna("").astype(str).map(mask)
    cids = [drain.add(message) for message in masked]
    df = df.copy()
    df["masked"] = masked
    df["event_id"] = [f"E{cid + 1}" for cid in cids]
    df["template"] = [drain.clusters[cid].template for cid in cids]
    return df


def parse_templates(df: pd.DataFrame, sim_th: float = 0.4, depth: int = 4) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Adds `masked`, `event_id`, `template` columns. Returns (df, templates_table)."""
    df = assign_templates(df, Drain(depth=depth, sim_th=sim_th))
    templates = (
        df.groupby(["event_id", "template"])
        .agg(count=("line_no", "size"), first_seen=("timestamp", "min"), last_seen=("timestamp", "max"))
        .reset_index()
        .sort_values("count", ascending=False)
    )
    return df, templates


def extract_params(df: pd.DataFrame) -> pd.DataFrame:
    """Pull common numeric/status fields out of the message (response time, HTTP status, error codes)."""
    c = df["content"].fillna("")
    df["resp_time_s"] = pd.to_numeric(c.str.extract(r"\btime:?\s*([\d.]+)", expand=False), errors="coerce")
    df["http_status"] = pd.to_numeric(c.str.extract(r"\bstatus:?\s*(\d{3})\b", expand=False), errors="coerce")
    df["error_code"] = c.str.extract(r"\b(?:errno|error code|code)[=: ]+(\w+)", flags=re.I, expand=False)
    return df


def save_structured(df: pd.DataFrame, out_base: str) -> str:
    cols = [c for c in ["line_no", "timestamp", "level", "service", "component", "node", "session_id",
                        "event_id", "template", "content", "resp_time_s", "http_status", "error_code",
                        "severity", "is_error", "is_warning", "signal", "label", "alert_type"] if c in df.columns]
    try:
        df[cols].to_parquet(out_base + ".parquet", index=False)
        return out_base + ".parquet"
    except Exception:  # pyarrow not installed -> CSV
        df[cols].to_csv(out_base + ".csv", index=False)
        return out_base + ".csv"
