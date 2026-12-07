#!/usr/bin/env python3
"""LogPulse Day 1 - run the Log Analysis Agent end to end.

Examples
  python run_day1.py --input data/BGL.log                       # auto-detect format, auto window
  python run_day1.py --input data/HDFS.log --labels data/anomaly_label.csv --window 5min
  python run_day1.py --input data/openstack_abnormal.log --format openstack --labels data/anomaly_labels.txt
  python run_day1.py --input data/BGL.log --max-lines 500000    # quick run on a slice
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from logpulse.agent import AgentConfig, LogAnalysisAgent  # noqa: E402
from logpulse.report import build_report  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="LogPulse Day-1 offline log analysis agent")
    ap.add_argument("--input", required=True, help="raw log file")
    ap.add_argument("--format", default="auto", choices=["auto", "bgl", "thunderbird", "hdfs", "openstack", "generic"])
    ap.add_argument("--labels", help="HDFS anomaly_label.csv or OpenStack anomaly_labels.txt (BGL labels are inline)")
    ap.add_argument("--window", help="pandas window size, e.g. 1min, 5min, 1h (default: auto ~200 windows)")
    ap.add_argument("--max-lines", type=int, help="only read the first N lines")
    ap.add_argument("--baseline-frac", type=float, default=0.3, help="first fraction of time used as 'normal' baseline")
    ap.add_argument("--contamination", type=float, default=0.05, help="Isolation Forest expected outlier share")
    ap.add_argument("--sim-th", type=float, default=0.4, help="Drain similarity threshold")
    # Older demo commands still pass this flag. All runs are now local.
    ap.add_argument("--no-llm", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--out", default=None, help="output folder (default: out/<input name>)")
    a = ap.parse_args()

    if not os.path.isfile(a.input):
        ap.error(
            f"--input must point to an existing log file. Checked {os.path.abspath(a.input)!r}. "
            "Use the path to your local log or see the dataset setup in HANDOFF.md."
        )
    if a.labels and not os.path.isfile(a.labels):
        ap.error(f"--labels must point to an existing labels file. Checked {os.path.abspath(a.labels)!r}.")

    out = a.out or os.path.join("out", os.path.splitext(os.path.basename(a.input))[0])
    cfg = AgentConfig(input_path=a.input, fmt=a.format, labels_path=a.labels, window=a.window,
                      max_lines=a.max_lines, baseline_frac=a.baseline_frac, contamination=a.contamination,
                      sim_th=a.sim_th)
    R = LogAnalysisAgent(cfg).run()
    paths = build_report(R, out)
    print("\nKey findings:")
    for b in R["insights"]["key_findings"]:
        print("  -", b)
    print("\nOutputs:")
    for k, v in paths.items():
        print(f"  {k:<16} {v}")


if __name__ == "__main__":
    main()
