# LogPulse – Day 1: Build the System's Eyes

A **Log Analysis Agent** that turns raw logs into structured data, baseline metrics, anomalies with evidence and early-warning signals. It covers every Day-1 step and milestone on the Bosch slide.

```
raw logs ─► 1 Ingest & explore ─► 2 Parse (mask + Drain) ─► 3 Key events & metrics
        ─► 4 Detect anomalies (stats + new events + IsolationForest) + evidence + precursors
        ─► 5 Insights ─► report.html · findings.json · findings.md · structured_logs.(parquet|csv)
```

## Quick start

Supply a local log file with `--input`. The raw benchmark datasets are downloaded separately. See [dataset setup](HANDOFF.md#setup) for HDFS, BGL, and OpenStack.

```bash
pip install -r requirements.txt
python run_day1.py --input path/to/BGL.log                      # BGL labels are inline -> auto validation
python run_day1.py --input path/to/HDFS.log --labels path/to/anomaly_label.csv
python run_day1.py --input path/to/openstack_abnormal.log --labels path/to/anomaly_labels.txt
open out/<name>/report.html
```
Useful flags: `--window 5min` (default picks ~200 windows), `--max-lines 1000000` (quick slice),
`--baseline-frac 0.3` (first 30% of time = "normal" baseline), `--contamination 0.05`, `--sim-th 0.4` (Drain).

Formats are auto-detected: **BGL / Thunderbird, HDFS, OpenStack**, plus a generic fallback (any line containing an ISO timestamp and a level).
Lines the format regex can't parse are kept through the generic parser, never dropped. The parse rate is reported.

Speed: about 35k lines/s on one core (500k lines in about 14 s). Full BGL (4.7M) takes about 2–3 min. For full HDFS (11M) use `--max-lines` first or a machine with ≥16 GB RAM.

### Local analysis and reporting

Once dependencies and logs are available locally, the entire run works offline. Anomaly detection uses rules and Isolation Forest fitted locally on the input. The agent uses deterministic rules to write key findings from the computed metrics, highest-priority alert, and earlier warning signals. The HTML and Markdown reports show the findings alongside log evidence, and the JSON retains the structured results.

## How each Day-1 step is implemented
| Slide step | Module | What it does |
|---|---|---|
| 1 Ingest & explore | `formats.py` | Format detection, field extraction (timestamp, level, service, component, node, session id = block/instance/node), labels, time range, parse rate |
| 2 Parse & structure | `parser.py` | Masks IPs, block ids, UUIDs, hex, paths, numbers (with units) and repeated tokens, then **Drain** template mining (dependency-free). Extracts response time, HTTP status and error codes. Writes Parquet/CSV |
| 3 Key events & metrics | `features.py` | Severity from level + keyword **signal classes** (crash, timeout, restart, resource, slow, io_error, network, auth, exception). Per-window volume, errors, warnings, error rate, p50/p95 latency, distinct events. Service × time error heatmap |
| 4 Detect early anomalies | `detect.py` | Robust z-score vs a **rolling past baseline** (no look-ahead) on volume, errors, error rate, warnings and p95 latency. **New event types** not seen in the baseline. **IsolationForest** on the window × event matrix (needs a supporting signal). **Log silence** (sudden volume drop). Session-level IsolationForest + rare-event rule |
| Normal vs real | `detect.py` | Each window gets a type: `benign_volume_spike` (volume up, no error/new-event change) vs `error_burst`, `new_failure_mode`, `latency_degradation`, `warning_buildup`, `log_silence`, `behaviour_change`. Severity: high, medium or low |
| Evidence | `detect.window_evidence` | For each anomaly: reasons, metrics, affected services/nodes, top events by **lift** vs normal, and real log snippets |
| Early signals | `detect.early_warning_signals` | Incidents = merged high windows. For each incident: the **first warning window and lead time**. **Precursor events and metrics** = more frequent in the 6 windows before incidents than in quiet windows (lift + median lead). These become the Day-2 prediction features |
| 5 Summarise & share | `agent.py`, `report.py` | Key findings, validation vs labels (precision/recall/F1), Day-2 hand-off, agent trace, HTML report |

## Outputs (`out/<name>/`)
- `report.html`: the checkpoint demo (self-contained, works offline)
- `findings.json` contains structured findings, anomaly evidence, early-warning signals, validation, and the agent trace.
- `findings.md`: key findings for slides
- `structured_logs.parquet|csv`, `templates.csv`, `window_metrics.csv`, `session_scores.csv`

## Using the organisers' AIT repo alongside this
`ait-aecid/anomaly-detection-log-datasets` gives hand-checked templates (`<dataset>_parse.py`), samples and baseline F1 scores (`evaluate.py`).
Quote their baselines in the demo (count-vector clustering F1 ≈ 0.96 on HDFS, new-event detection F1 ≈ 0.99 on BGL).
LogPulse adds time-window metrics, alert evidence, benign spike classification, and early-warning lead times in an offline report.

## Talking points for the Day-1 checkpoint
1. **How we explored:** format, time range, services, levels, parse rate, number of templates, and the top templates chart.
2. **Key patterns:** the dominant normal workflow templates, the error-prone services/nodes (heatmap) and the important events table.
3. **Early risk signals:** the precursor events table (lift and lead minutes), the warning lead time per incident, and how benign spikes are filtered out.
4. **Validation:** results against the provided known failure scenario or labels.
