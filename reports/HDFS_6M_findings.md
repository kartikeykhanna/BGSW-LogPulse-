# LogPulse Day 1 findings

## Key findings
- Ingested 6,000,000 lines spanning 29.95 h (2008-11-09 20:35:18 to 2008-11-11 02:32:04); 41 distinct event templates.
- 2,067 error lines (0.03%) and 359,101 warnings; most error-prone services: DataNode (2067).
- 72 of 360 active windows flagged (23 high, 17 medium, 32 low); 4 volume spikes classified as benign (no error/new-event change).
- Anomaly types: error_burst=38, warning_buildup=30, behaviour_change=2, new_failure_mode=2.
- Strongest early-warning signal: [E3] 'PacketResponder <NUM> for block <BLK> <*>' appears in 70.8% of pre-incident windows vs 32.4% of quiet ones (lift 2.15x, median lead 30.0 min).
- 6 incident(s); 3 had an earlier warning window (median lead 20 min, first signal: error_burst).
- Metrics elevated before incidents: volume x3.4.
- Validation against ground-truth labels (window level): precision 1.0, recall 0.2, F1 0.333.

## Top anomalies
- **HIGH error_burst** 2008-11-10 10:20:00: error count 6 (z=4.0); error rate 1.9% (z=181.1); unusual event mix (IsolationForest score 0.67)
  - evidence: `081110 102301 8462 INFO dfs.DataNode$BlockReceiver: Exception in receiveBlock for block blk_5678483308337211471 java.io.IOException: Connection reset by peer`
- **HIGH new_failure_mode** 2008-11-10 21:10:00: error count 52 (z=34.7); error rate 0.1% (z=11.9); log volume 41121 (z=11.3); 2 new error/warning event type(s); unusual event mix (IsolationForest score 0.73)
  - evidence: `081110 211133 29 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_1903429521169518417 on 10.251.109.236:50010 size 67108864`
- **HIGH error_burst** 2008-11-09 20:50:00: error count 37 (z=24.7); error rate 0.1% (z=9.4); log volume 37202 (z=10.0); unusual event mix (IsolationForest score 0.64)
  - evidence: `081109 205453 33 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_-8990396203057646559 on 10.250.13.240:50010 size 67108864`
- **HIGH error_burst** 2008-11-09 20:45:00: error count 37 (z=24.7); error rate 0.1% (z=8.5); log volume 41160 (z=11.2)
  - evidence: `081109 204917 35 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_3888635850409849568 on 10.251.107.227:50010 size 67108864`
- **HIGH error_burst** 2008-11-09 20:40:00: error count 35 (z=23.3); error rate 0.1% (z=8.9); log volume 37182 (z=10.0)
  - evidence: `081109 204002 317 INFO dfs.DataNode$DataXceiver: writeBlock blk_-3048100091565287612 received exception java.io.IOException: Could not read from stream`
- **HIGH error_burst** 2008-11-09 20:55:00: error count 25 (z=16.7); error rate 0.1% (z=5.7); log volume 40993 (z=11.1)
  - evidence: `081109 205506 27 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_-157357857026929660 on 10.251.197.226:50010 size 67108864`
- **HIGH error_burst** 2008-11-10 01:05:00: error count 74 (z=15.9); error rate 0.2% (z=9.2)
  - evidence: `081110 010714 29 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_-4347981409988678685 on 10.251.194.245:50010 size 67108864`
- **HIGH error_burst** 2008-11-10 21:05:00: error count 12 (z=8.0); log volume 165124 (z=47.1)
  - evidence: `081110 210610 19 WARN dfs.FSDataset: Unexpected error trying to delete block blk_7325438511489048627. BlockInfo not found in volumeMap.`

## Early-warning signals
- [E3] PacketResponder <NUM> for block <BLK> <*> (lift 2.15x)
- [E4] Received block <BLK> of size <NUM> from <IP> (lift 2.15x)
- [E5] BLOCK* NameSystem.addStoredBlock: blockMap updated: <IP> is added to <BLK> size <NUM> (lift 2.15x)
- [E1] Receiving block <BLK> src: <IP> dest: <IP> (lift 1.95x)
- [E2] BLOCK* NameSystem.allocateBlock: <PATH> <BLK> (lift 1.95x)

## Day 2 hand-off
- Correlate: use the incident list + affected services/nodes to build a co-occurrence / lag graph and rank root-cause candidates.
- Predict: turn the precursor events/metrics into features over a sliding window and train a 'failure within next H minutes' classifier (chronological split, report lead time).
- Recommend: feed each incident's evidence pack to the LLM advisor for cause hypotheses + preventive actions.