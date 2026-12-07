#!/usr/bin/env python3
"""LogPulse Day 1 - run the Log Analysis Agent end to end.

Examples
  python run_day1.py --input data/BGL.log                       # auto-detect format, auto window
  python run_day1.py --input data/HDFS.log --labels data/anomaly_label.csv --window 5min
  python run_day1.py --input data/openstack_abnormal.log --format openstack --labels data/anomaly_labels.txt
  python run_day1.py --input data/BGL.log --max-lines 500000    # quick run on a slice
"""
import argparse
import math
import os
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from logpulse.agent import AgentConfig, LogAnalysisAgent  # noqa: E402
from logpulse.report import build_report  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description="LogPulse Day-1 offline log analysis agent")
    ap.add_argument("--input", required=True, help="raw log file")
    ap.add_argument("--mode", choices=["batch", "replay", "watch"], default="batch",
                    help="original batch report, chronological replay, or incremental local monitoring")
    ap.add_argument("--format", default="auto", choices=["auto", "bgl", "thunderbird", "hdfs", "openstack", "generic"])
    ap.add_argument("--labels", help="HDFS anomaly_label.csv or OpenStack anomaly_labels.txt (BGL labels are inline)")
    ap.add_argument("--window", help="fixed window size, e.g. 1min, 5min, 1h (batch auto, replay/watch 5min)")
    ap.add_argument("--max-lines", type=int, help="only read the first N lines")
    ap.add_argument("--baseline-frac", type=float, default=0.3, help="first fraction of time used as 'normal' baseline")
    ap.add_argument("--contamination", type=float, default=0.05, help="Isolation Forest expected outlier share")
    ap.add_argument("--sim-th", type=float, default=0.4, help="Drain similarity threshold")
    # Older demo commands still pass this flag. All runs are now local.
    ap.add_argument("--no-llm", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--explain-model", metavar="MODEL",
                    help="explain selected findings with an installed local Ollama model (batch or replay)")
    ap.add_argument("--out", help="output folder (defaults to a folder under out/ based on input and mode)")
    ap.add_argument("--warmup", type=int, default=8, help="accepted windows before a scoped replay baseline is ready")
    ap.add_argument("--lookback", type=int, default=24, help="maximum history windows in each replay baseline")
    ap.add_argument("--lateness", type=int, default=30, help="allowed out-of-order arrival in seconds")
    ap.add_argument("--warning-horizon", type=int, default=30, help="warning-to-incident matching horizon in minutes")
    ap.add_argument("--incidents", help="independent replay evaluation CSV with timestamp and scope columns")
    ap.add_argument("--evaluation-start", help="UTC timestamp marking the start of the replay evaluation period")
    ap.add_argument("--poll-seconds", type=float, default=2, help="wait between watch-mode polls")
    ap.add_argument("--once", action="store_true", help="watch mode only: read available complete lines and exit")
    a = ap.parse_args(argv)

    if not os.path.isfile(a.input):
        ap.error(
            f"--input must point to an existing log file. Checked {os.path.abspath(a.input)!r}. "
            "Use the path to your local log or see the dataset setup in HANDOFF.md."
        )
    if a.labels and not os.path.isfile(a.labels):
        ap.error(f"--labels must point to an existing labels file. Checked {os.path.abspath(a.labels)!r}.")
    if a.max_lines is not None and a.max_lines < 1:
        ap.error("--max-lines must be positive.")
    if a.incidents and a.mode != "replay":
        ap.error("--incidents requires --mode replay.")
    if a.incidents and not os.path.isfile(a.incidents):
        ap.error(f"--incidents must point to an existing CSV. Checked {os.path.abspath(a.incidents)!r}.")
    if a.evaluation_start and not a.incidents:
        ap.error("--evaluation-start requires --incidents.")
    if a.once and a.mode != "watch":
        ap.error("--once requires watch mode.")
    if a.explain_model and (a.mode == "watch" or a.no_llm):
        ap.error("--explain-model requires batch or replay mode and cannot be combined with --no-llm.")

    name = Path(a.input).stem
    if a.mode != "batch":
        from logpulse.monitor import run_chronological
        from logpulse.replay import ReplayConfig

        if a.mode == "watch" and (a.max_lines is not None or a.labels):
            ap.error("Watch mode follows the full source. Use replay mode for --max-lines or --labels.")
        if not 2 <= a.warmup <= a.lookback:
            ap.error("Warmup must be at least 2 windows and no larger than lookback.")
        if a.lateness < 0 or a.warning_horizon < 1 or not math.isfinite(a.poll_seconds) or a.poll_seconds <= 0:
            ap.error("Lateness must be nonnegative. Warning horizon and poll interval must be positive.")
        if not 0 < a.contamination <= 0.5 or not 0 < a.sim_th <= 1:
            ap.error("Contamination must be in (0, 0.5] and template similarity in (0, 1].")
        try:
            seconds = pd.Timedelta(a.window or "5min").total_seconds()
            if not math.isfinite(seconds) or seconds < 1 or not seconds.is_integer():
                raise ValueError
        except (ValueError, OverflowError):
            ap.error("--window must be a fixed interval in whole seconds, for example 5min.")
        config = ReplayConfig(int(seconds), a.lateness, a.warmup, a.lookback, a.warning_horizon * 60,
                              a.sim_th, a.contamination)
        try:
            run_chronological(a, Path(a.out or f"out/{a.mode}-{name}"), config)
        except ValueError as error:
            ap.error(str(error))
        except KeyboardInterrupt:
            print("\nStopped. The last committed checkpoint remains available in watch mode.")
        return

    out = a.out or os.path.join("out", name)
    cfg = AgentConfig(input_path=a.input, fmt=a.format, labels_path=a.labels, window=a.window,
                      max_lines=a.max_lines, baseline_frac=a.baseline_frac, contamination=a.contamination,
                      sim_th=a.sim_th)
    R = LogAnalysisAgent(cfg).run()
    paths = build_report(R, out, a.explain_model)
    print("\nKey findings:")
    for b in R["insights"]["key_findings"]:
        print("  -", b)
    print("\nOutputs:")
    for k, v in paths.items():
        print(f"  {k:<16} {v}")


if __name__ == "__main__":
    main()
