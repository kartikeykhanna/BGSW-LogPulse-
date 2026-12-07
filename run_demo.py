"""Generate the controlled HDFS example and run the offline replay."""
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

from run_day1 import main as run_agent


START = datetime(2024, 1, 1, tzinfo=timezone.utc)
INCIDENT_TIME = START + timedelta(minutes=105, seconds=19)


def demo_lines():
    for window in range(29):
        start = START + timedelta(minutes=window * 5)
        count = 100 if window == 13 else 20
        for i in range(count):
            moment = start + timedelta(seconds=i % 60)
            block = (window * 20 + i) % 60
            yield f"{moment:%y%m%d %H%M%S} 1 INFO dfs.DataNode: Received block blk_{block} from 10.0.0.1"
        if window == 19:
            moment = start + timedelta(seconds=19)
            for i in range(16):
                yield f"{moment:%y%m%d %H%M%S} 1 WARN dfs.DataNode: Disk queue is slow for block blk_{i}"
        if start <= INCIDENT_TIME < start + timedelta(minutes=5):
            for i in range(55):
                yield f"{INCIDENT_TIME:%y%m%d %H%M%S} 1 FATAL dfs.DataNode: Exception writing block blk_{i}"


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--explain-model", metavar="MODEL", help="use an installed local Ollama model for explanations")
    args = cli.parse_args()
    out = Path(__file__).resolve().parent / "out" / "replay-demo"
    inputs = out / "demo-input"
    inputs.mkdir(parents=True, exist_ok=True)
    log = inputs / "HDFS-demo-synthetic.log"
    incidents = inputs / "HDFS-demo-incidents.csv"
    log.write_text("\n".join(demo_lines()) + "\n", encoding="utf-8")
    incidents.write_text(f"timestamp,scope\n{INCIDENT_TIME.isoformat()},service:DataNode\n", encoding="utf-8")
    flags = ["--mode", "replay", "--format", "hdfs", "--input", str(log),
             "--incidents", str(incidents), "--window", "5min", "--out", str(out)]
    if args.explain_model:
        flags.extend(["--explain-model", args.explain_model])
    run_agent(flags)


if __name__ == "__main__":
    main()
