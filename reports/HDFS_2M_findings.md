# LogPulse Day 1 findings

## Key findings
- Ingested 2,000,000 lines spanning 13.92 h (2008-11-09 20:35:18 to 2008-11-10 10:30:41); 37 distinct event templates.
- 1,348 error lines (0.07%) and 206,101 warnings; most error-prone services: DataNode (1348).
- 33 of 168 active windows flagged (7 high, 7 medium, 19 low); 2 volume spikes classified as benign (no error/new-event change).
- Anomaly types: warning_buildup=18, error_burst=13, behaviour_change=1, new_failure_mode=1.
- Strongest early-warning signal: [E3] 'PacketResponder <NUM> for block <BLK> <*>' appears in 53.8% of pre-incident windows vs 29.7% of quiet ones (lift 1.78x, median lead 17.5 min).
- 3 incident(s); 0 had an earlier warning window.
- Validation against ground-truth labels (window level): precision 1.0, recall 0.196, F1 0.328.

## Top anomalies
- **HIGH error_burst** 2008-11-10 10:20:00: error count 6 (z=3.5); error rate 1.9% (z=125.1)
  - evidence: `081110 102301 8462 INFO dfs.DataNode$BlockReceiver: Exception in receiveBlock for block blk_5678483308337211471 java.io.IOException: Connection reset by peer`
- **HIGH error_burst** 2008-11-09 20:50:00: error count 37 (z=21.6); error rate 0.1% (z=6.5); log volume 37202 (z=8.7)
  - evidence: `081109 205453 33 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_-8990396203057646559 on 10.250.13.240:50010 size 67108864`
- **HIGH error_burst** 2008-11-09 20:45:00: error count 37 (z=21.6); error rate 0.1% (z=5.8); log volume 41160 (z=9.7)
  - evidence: `081109 204917 35 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_3888635850409849568 on 10.251.107.227:50010 size 67108864`
- **HIGH error_burst** 2008-11-09 20:40:00: error count 35 (z=20.4); error rate 0.1% (z=6.1); log volume 37182 (z=8.7)
  - evidence: `081109 204002 317 INFO dfs.DataNode$DataXceiver: writeBlock blk_-3048100091565287612 received exception java.io.IOException: Could not read from stream`
- **HIGH error_burst** 2008-11-10 01:05:00: error count 74 (z=15.9); error rate 0.2% (z=9.2)
  - evidence: `081110 010714 29 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_-4347981409988678685 on 10.251.194.245:50010 size 67108864`
- **HIGH error_burst** 2008-11-09 20:55:00: error count 25 (z=14.6); error rate 0.1% (z=4.0); log volume 40993 (z=9.7)
  - evidence: `081109 205506 27 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_-157357857026929660 on 10.251.197.226:50010 size 67108864`
- **HIGH error_burst** 2008-11-10 01:00:00: error count 29 (z=11.6); error rate 0.1% (z=5.8)
  - evidence: `081110 010150 19 WARN dfs.FSDataset: Unexpected error trying to delete block blk_-2148703141779886222. BlockInfo not found in volumeMap.`
- **MEDIUM error_burst** 2008-11-09 23:30:00: error count 26 (z=5.8); error rate 0.1% (z=4.2)
  - evidence: `081109 233110 30 WARN dfs.FSNamesystem: BLOCK* NameSystem.addStoredBlock: Redundant addStoredBlock request received for blk_-2726681188210800275 on 10.250.19.16:50010 size 67108864`

## Early-warning signals
- [E3] PacketResponder <NUM> for block <BLK> <*> (lift 1.78x)
- [E4] Received block <BLK> of size <NUM> from <IP> (lift 1.78x)
- [E5] BLOCK* NameSystem.addStoredBlock: blockMap updated: <IP> is added to <BLK> size <NUM> (lift 1.78x)
- [E1] Receiving block <BLK> src: <IP> dest: <IP> (lift 1.71x)
- [E2] BLOCK* NameSystem.allocateBlock: <PATH> <BLK> (lift 1.71x)

## Day 2 hand-off
- Correlate: use the incident list + affected services/nodes to build a co-occurrence / lag graph and rank root-cause candidates.
- Predict: turn the precursor events/metrics into features over a sliding window and train a 'failure within next H minutes' classifier (chronological split, report lead time).
- Recommend: feed each incident's evidence pack to the LLM advisor for cause hypotheses + preventive actions.