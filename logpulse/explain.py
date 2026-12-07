"""Optional local explanations of decisions the detector has already made."""
from __future__ import annotations

from decimal import Decimal
from html import escape
import json
import re
from http.client import HTTPConnection, HTTPException


SCHEMA = {
    "type": "object",
    "properties": {
        "explanations": {
            "type": "array", "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "finding": {"type": "string"},
                    "explanation": {"type": "string", "maxLength": 220},
                    "evidence": {"type": "array", "minItems": 1, "maxItems": 3,
                                 "items": {"type": "string"}},
                },
                "required": ["finding", "explanation", "evidence"], "additionalProperties": False,
            },
        },
    },
    "required": ["explanations"], "additionalProperties": False,
}
SYSTEM_PROMPT = (
    "Explain each log finding in one plain English sentence of at most 25 words. "
    "First pick the evidence IDs for your explanation. Then use only the facts under those IDs. "
    "Compare an observed value to its expected value if both appear in one fact. "
    "Use the expected value, without listing the full range. Avoid repeating the classification or severity. "
    "Do not propose causes, forecasts, or repairs. Return only JSON. "
    'Example for the fact F2 "Observed error lines: 12; expected 2": '
    '{"explanation":"The window contained 12 error lines, compared with the usual 2.","evidence":["F2"]}.'
)
NUMBERS = re.compile(r"(?<![\w.])[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:\s*%)?(?![\w.]\d)")
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*(?::[A-Za-z0-9][A-Za-z0-9._-]*)?")


class LocalModelError(Exception):
    """The local runtime could not provide a usable explanation."""


def _request(method: str, path: str, payload: dict | None = None, timeout: int = 5) -> dict:
    # A direct connection does not use proxy settings or follow HTTP redirects.
    connection = HTTPConnection("127.0.0.1", 11434, timeout=timeout)
    try:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        connection.request(method, path, data, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            raise LocalModelError(f"Local Ollama returned HTTP {response.status} for {path}.")
        result = json.loads(response.read(4 * 1024 * 1024))
    except (OSError, HTTPException) as error:
        raise LocalModelError("Could not reach local Ollama or the request timed out.") from error
    except ValueError as error:
        raise LocalModelError("Local Ollama returned an unreadable response.") from error
    finally:
        connection.close()
    if not isinstance(result, dict):
        raise LocalModelError("Local Ollama returned an unexpected response.")
    return result


def _confirm_local_model(model: str) -> str:
    if not MODEL_NAME.fullmatch(model) or re.search(r"(?:^|[.:_-])(cloud|remote)(?:$|[.:_-])", model, re.I):
        raise LocalModelError("Choose an installed local model tag, for example qwen2.5:1.5b.")
    name = model if ":" in model else f"{model}:latest"
    models = _request("GET", "/api/tags").get("models")
    installed = {
        tag if ":" in tag else f"{tag}:latest"
        for entry in (models if isinstance(models, list) else []) if isinstance(entry, dict)
        for tag in (entry.get("name"), entry.get("model")) if isinstance(tag, str)
    }
    if name not in installed:
        raise LocalModelError(f"Model {name} is missing from local Ollama. Download it separately and retry.")
    info = _request("POST", "/api/show", {"model": name})
    if info.get("remote_host") or info.get("remote_model"):
        raise LocalModelError("The selected model points to a remote runtime. Choose a local model.")
    details = info.get("details")
    if not isinstance(details, dict) or details.get("format") != "gguf":
        raise LocalModelError("The model could not be verified as a local GGUF model.")
    return name


def _metric_value(key: str, value: float) -> str:
    if key == "error_rate":
        return f"{value * 100:.2f}".rstrip("0").rstrip(".") + "%"
    return f"{value:.4f}".rstrip("0").rstrip(".")


METRIC_NAMES = {
    "volume": "log lines", "errors": "error lines", "warnings": "warning lines",
    "error_rate": "error rate", "p95": "95th percentile response time in seconds",
    "resp_p95": "95th percentile response time in seconds", "new_events": "new message patterns",
    "fatal": "fatal log lines", "mix": "message mix distance",
}


def _relevant_metrics(finding: dict, reasons: list[str]) -> tuple[str, ...]:
    kind = finding["type"].replace("_", " ")
    signals = " ".join(reasons).lower()
    if kind in {"benign volume spike", "volume spike", "log silence", "possible log silence"}:
        return "volume", "errors", "warnings"
    if "error count" in signals or "error rate" in signals or "fatal log lines" in signals:
        return "errors", "error_rate", "fatal"
    if "warning count" in signals or kind == "warning buildup" or finding.get("notification") == "early warning":
        return "warnings", "errors"
    if kind == "latency degradation":
        return "p95", "resp_p95", "errors"
    if kind in {"behaviour change", "event mix change"}:
        return "mix", "warnings", "errors"
    return "errors", "warnings", "new_events"


def _facts(finding: dict) -> dict[str, str]:
    # Keep source lines, paths, template text, and service names out of the prompt.
    reasons = finding["signals"] if "signals" in finding else finding["reasons"].split("; ")
    facts = [reason for reason in reasons if reason][:3]
    for key in _relevant_metrics(finding, reasons):
        metric = finding["metrics"].get(key)
        if metric is None:
            continue
        observed = metric["observed"] if isinstance(metric, dict) else metric
        if observed is None:
            continue
        label = METRIC_NAMES[key]
        observed_text = _metric_value(key, observed)
        comparison = f"Observed {label}: {observed_text}."
        if isinstance(metric, dict) and metric["expected"] is not None:
            expected = _metric_value(key, metric["expected"])
            lower = _metric_value(key, metric["lower"])
            upper = _metric_value(key, metric["upper"])
            comparison = f"Observed {label}: {observed_text}; expected {expected}, with a range of {lower} to {upper}."
        facts.append(comparison)
    return {f"F{n}": fact for n, fact in enumerate(facts, start=1)}


def _select(findings: list[dict], indices: list[int]) -> list[int]:
    def order(index):
        row = findings[index]
        status = row.get("notification")
        priority = {"high": 0, "medium": 3, "info": 2, "informational": 2}.get(row["severity"], 4)
        if status == "early warning":
            priority = 1
        return priority, row.get("scope") == "all", index

    result = []
    used = set()
    ranked = sorted(indices, key=order)
    varied = [next((index for index in ranked if order(index)[0] == priority), None)
              for priority in (0, 1, 2)]
    for index in [i for i in varied if i is not None] + ranked:
        row = findings[index]
        decision = row.get("start", row.get("window_start")), row.get("notification"), row["type"]
        if decision in used:
            continue
        used.add(decision)
        result.append(index)
        if len(result) == 3:
            break
    return result


def _numbers(value: str) -> set:
    tokens = NUMBERS.findall(value)
    return {
        (Decimal(token.replace(",", "").replace("%", "").strip()), token.endswith("%"))
        for token in tokens
    }


def _validated(response: dict, requested: dict[str, dict]) -> dict:
    message = response.get("message")
    if not isinstance(message, dict) or not isinstance(message.get("content"), str):
        raise LocalModelError("Local Ollama returned no explanation text.")
    try:
        payload = json.loads(message["content"])
    except ValueError as error:
        raise LocalModelError("The local model returned invalid explanation JSON.") from error
    entries = payload.get("explanations") if isinstance(payload, dict) else None
    if not isinstance(entries, list):
        raise LocalModelError("The local model returned an unexpected explanation format.")
    result = {}
    for row in entries:
        if not isinstance(row, dict):
            continue
        key, text, refs = row.get("finding"), row.get("explanation"), row.get("evidence")
        if not isinstance(key, str) or key not in requested or key in result:
            continue
        facts = requested[key]["evidence"]
        if not isinstance(text, str) or not 15 <= len(text.strip()) <= 220 or not isinstance(refs, list):
            continue
        if not 1 <= len(refs) <= 3 or any(not isinstance(ref, str) or ref not in facts for ref in refs):
            continue
        support = {ref: facts[ref] for ref in refs}
        missing = _numbers(text) - _numbers(" ".join(support.values()))
        while missing and len(support) < 3:
            ref = max((candidate for candidate in facts if candidate not in support),
                      key=lambda candidate: len(missing & _numbers(facts[candidate])), default=None)
            if ref is None or not missing & _numbers(facts[ref]):
                break
            support[ref] = facts[ref]
            missing -= _numbers(facts[ref])
        if missing:
            continue
        result[key] = {"text": text.strip(), "evidence": support}
    return result


def explain_findings(findings: list[dict], model: str, indices: list[int] | None = None) -> dict:
    requested = {}
    for index in _select(findings, list(range(len(findings))) if indices is None else indices):
        row = findings[index]
        requested[str(index)] = {
            "finding": str(index), "classification": row["type"] or "recovery",
            "severity": row["severity"], "action": row.get("notification"),
            "evidence": _facts(row),
        }
    report = {"model": model, "findings": {}}
    if not requested:
        return {**report, "status": "No findings to explain."}
    try:
        name = _confirm_local_model(model)
        response = _request("POST", "/api/chat", {
            "model": name,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT},
                         {"role": "user", "content": json.dumps(list(requested.values()))}],
            "stream": False, "format": SCHEMA,
            "options": {"temperature": 0, "num_predict": 512, "num_ctx": 4096},
        }, timeout=60)
        if response.get("remote_host") or response.get("remote_model"):
            raise LocalModelError("Ollama reported a remote model response.")
        report["findings"] = _validated(response, requested)
    except LocalModelError as error:
        return {**report, "status": str(error)}
    count = len(report["findings"])
    report["status"] = (
        f"Explained {count} of {len(requested)} selected findings."
        if count else "The model response did not pass the evidence checks."
    )
    return report


def explanation_html(explanation: dict | None) -> str:
    if not explanation:
        return ""
    facts = "".join(
        f"<li><strong>{escape(ref)}</strong> {escape(fact)}</li>"
        for ref, fact in explanation["evidence"].items()
    )
    return (
        '<div class="model-explanation"><h4>Local model explanation</h4>'
        f'<p>{escape(explanation["text"])}</p>'
        f'<details><summary>Evidence cited by the explanation</summary><ul>{facts}</ul></details></div>'
    )


def explanation_status_html(report: dict | None) -> str:
    if not report:
        return ""
    return (
        f'<p class="muted"><strong>Local explanations · {escape(report["model"])}</strong> '
        f'{escape(report["status"])} The report shows detector evidence for each finding.</p>'
    )
