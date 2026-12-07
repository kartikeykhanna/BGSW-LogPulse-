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

## Chronological replay and local monitoring

Run the controlled demo from the project folder after installing dependencies. It generates its synthetic log and incident CSV locally.

```bash
python run_demo.py
open out/replay-demo/replay.html
```

### Explain findings with a local model

With [Ollama](https://docs.ollama.com/faq) installed, start its server with cloud features disabled in one terminal.

```bash
OLLAMA_NO_CLOUD=1 OLLAMA_HOST=127.0.0.1:11434 ollama serve
```

In another terminal, download a model once, then run the demo with explanations enabled.

```bash
ollama pull qwen2.5:1.5b
python run_demo.py --explain-model qwen2.5:1.5b
open out/replay-demo/replay.html
```

The same flag works with batch and replay commands. LogPulse requests explanations for up to three selected findings and displays the cited detector facts in the HTML and JSON reports. The model receives measured values and rule signals. Raw log lines, paths, and message templates stay outside the prompt. Detection and severity are computed before the request. If Ollama is unavailable or an explanation includes an unsupported number or evidence ID, the report still shows the deterministic findings.

### Replay an archive

Run a chronological analysis of an archive using fixed windows. The ordinary batch command still generates the original benchmark report.

```bash
python run_day1.py --mode replay --input data/HDFS.log --format hdfs \
  --window 1min --max-lines 500000 --labels data/preprocessed/anomaly_label.csv \
  --out out/replay-hdfs
open out/replay-hdfs/replay.html
```

The agent closes windows based on the latest event time minus the allowed lateness. The defaults are five-minute windows, 30 seconds of allowed lateness, eight accepted windows before a baseline is ready, and at most 24 windows in each rolling baseline. Appending input leaves the decisions for already-closed windows unchanged. An unfinished tail stays pending in the replay checkpoint. The reports count excluded late lines and lines without usable timestamps. Timestamps without a timezone are interpreted as UTC. Auto format uses the first nonblank line in these modes. Pass `--format` explicitly for files with a preamble.

The report shows an all-logs profile and profiles for parsed services or components. Findings include observed values, expected ranges, severity, rule signals, and source file, generation, and line number. LogPulse records when a warning leads to an incident detected in the same scope and when the incident returns to normal. JSON and CSV exports contain the structured results. Session scoring runs after replay using the observed event counts and can be validated against HDFS block or OpenStack instance labels.

### Test warnings against independent incident times

Supply a CSV with a `timestamp` and `scope` for each known incident. Scope can be `all`, `service:DataNode`, or `component:<name>`. Use an evaluation start to reserve a later period for scoring and keep candidate discovery in the earlier period.

```bash
python run_day1.py --mode replay --input data/operations.log --window 5min \
  --incidents data/known_incidents.csv --evaluation-start 2024-01-15T00:00:00Z \
  --warning-horizon 30 --out out/replay-validation
```

Warning evaluation matches each warning to at most one incident in the same scope. It reports precision, incident recall, false warnings per day, misses, and lead time. Warnings near the end with insufficient follow-up are counted separately. Block labels measure session detection. An independent incident timestamp is needed to measure warning lead against an actual outcome.

### Watch a growing log

```bash
python run_day1.py --mode watch --input data/operations.log --out out/local-monitor
open out/local-monitor/monitor.html
```

Run the same command and output directory after restarting. The SQLite checkpoint stores the byte position, pending lines, templates, baselines, and incident state together with closed windows. The monitor drains a renamed file before following its replacement when the old file is still accessible. It reports possible gaps if a rotated file is gone or the active file was truncated. Use `--once` to consume complete lines and exit without advancing the clock to wall time. Reload the browser page to see each report update.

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
