# Day 1 hand-off

## Done
- Log Analysis Agent (`run_day1.py`, `logpulse/`) run on BGL, HDFS and OpenStack. Reports are in `reports/`.
- Patch applied: FATAL-level lines are treated as high-severity events (`logpulse/detect.py`).
- Results:
  - BGL: line-level F1 0.96 (P 0.93, R 1.0), node-level F1 0.77, median warning lead 20 min
  - HDFS (6M lines): block-level F1 0.835 (P 0.957, R 0.74), unsupervised
  - HDFS window-level F1 is not meaningful: every 5-min window contains an anomalous block
  - OpenStack: see reports/OpenStack_combined_report.html

## Setup
    python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt pyarrow
    mkdir data && cd data
    curl -L -o BGL.zip "https://zenodo.org/records/8196385/files/BGL.zip?download=1" && unzip BGL.zip
    curl -L -o HDFS_v1.zip "https://zenodo.org/records/8196385/files/HDFS_v1.zip?download=1" && unzip HDFS_v1.zip
    curl -L -o OpenStack.tar.gz "https://zenodo.org/records/8196385/files/OpenStack.tar.gz?download=1" && tar -xzf OpenStack.tar.gz
    cd ..

## Run
    python run_day1.py --input data/BGL.log --max-lines 300000 --window 5min --no-llm
    python run_day1.py --input data/HDFS.log --labels data/preprocessed/anomaly_label.csv --window 5min --max-lines 2000000 --no-llm
    cat data/openstack_normal1.log data/openstack_abnormal.log > data/openstack_combined.log
    python run_day1.py --input data/openstack_combined.log --labels data/anomaly_labels.txt --window 1min --baseline-frac 0.4 --no-llm

## Still to do for Day 1
1. LLM narrative: set LLM_API_KEY / LLM_BASE_URL / LLM_MODEL (Groq) and rerun without --no-llm. Never commit the key.
2. Validate against the organisers' known failure scenario. Screenshot the window, evidence, first warning and lead time.
3. Checkpoint slides: how we explored / key patterns / early risk signals, plus the results table.
4. Optional: AIT repo evaluate.py baselines for comparison; a Streamlit dashboard.

## Day 2 plan
Correlation graph (services/nodes), failure prediction ("failure in the next H min", chronological split, report lead time) on BGL, and an LLM advisor using findings.json.
