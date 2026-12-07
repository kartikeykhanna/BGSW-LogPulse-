# LogPulse Day 1 findings

## Key findings
- Ingested 4,747,963 lines spanning 5152.29 h (2005-06-03 15:42:50.363779 to 2006-01-04 08:00:05.233639); 1495 distinct event templates.
- 1,096,037 error lines (23.08%) and 26,276 warnings; most error-prone services: RAS (1051027), NULL (44704), KERNEL (306).
- 886 of 3618 active windows flagged (784 high, 59 medium, 43 low); 148 volume spikes classified as benign (no error/new-event change).
- Anomaly types: error_burst=678, new_failure_mode=163, warning_buildup=38, behaviour_change=5, log_silence=2.
- 422 incident(s); 205 had an earlier warning window (median lead 300 min, first signal: log_silence).
- Validation against ground-truth labels (window level): precision 0.579, recall 0.771, F1 0.662.

## Top anomalies
- **HIGH error_burst** 2005-06-14 10:00:00: error count 160077 (z=496.4); error rate 100.0% (z=33.0); log volume 160082 (z=260.6); unusual event mix (IsolationForest score 0.51)
  - evidence: `- 1118768400 2005.06.14 R24-M0-N1-C:J10-U01 2005-06-14-10.00.00.026776 R24-M0-N1-C:J10-U01 RAS KERNEL FATAL machine check: i-fetch......................0`
- **HIGH error_burst** 2005-06-14 11:00:00: error count 92635 (z=287.3); error rate 100.0% (z=33.0); log volume 92641 (z=150.8); unusual event mix (IsolationForest score 0.46)
  - evidence: `- 1118772000 2005.06.14 R26-M1-N8-C:J11-U01 2005-06-14-11.00.00.071002 R26-M1-N8-C:J11-U01 RAS KERNEL FATAL force load/store alignment...............0`
- **HIGH error_burst** 2005-06-14 09:00:00: error count 91352 (z=283.3); error rate 100.0% (z=33.0); log volume 91369 (z=148.8)
  - evidence: `KERNSTOR 1118765123 2005.06.14 R10-M0-N5-C:J09-U11 2005-06-14-09.05.23.409965 R10-M0-N5-C:J09-U11 RAS KERNEL FATAL data storage interrupt`
- **HIGH error_burst** 2005-09-20 12:00:00: error count 66981 (z=207.7); error rate 92.6% (z=30.1); log volume 72336 (z=117.7)
  - evidence: `- 1127243158 2005.09.20 NULL 2005-09-20-12.05.58.880002 NULL RAS MMCS ERROR idoproxydb hit ASSERT condition: ASSERT expression=0 Source file=idotransportmgr.cpp Source line=1043 Function=int IdoTransp`
- **HIGH new_failure_mode** 2005-11-17 04:00:00: error rate 67.4% (z=17.1); 54 new error/warning event type(s); unusual event mix (IsolationForest score 0.56)
  - evidence: `KERNSOCK 1132229209 2005.11.17 R62-M1-NC-I:J18-U11 2005-11-17-04.06.49.182412 R62-M1-NC-I:J18-U11 RAS KERNEL FATAL MailboxMonitor::serviceMailboxes() lib_ido_error: -1019 socket closed`
- **HIGH new_failure_mode** 2005-12-09 09:00:00: error rate 91.4% (z=30.1); 47 new error/warning event type(s); unusual event mix (IsolationForest score 0.54)
  - evidence: `KERNMC 1134150604 2005.12.09 R55-M1-N3-C:J06-U11 2005-12-09-09.50.04.958213 R55-M1-N3-C:J06-U11 RAS KERNEL FATAL machine check interrupt (bit=0x06): L3 major internal error`
- **HIGH error_burst** 2005-06-13 17:00:00: error count 32776 (z=101.6); error rate 99.9% (z=32.9); log volume 32805 (z=53.4)
  - evidence: `- 1118707830 2005.06.13 R22-M0-N8-I:J18-U11 2005-06-13-17.10.30.031661 R22-M0-N8-I:J18-U11 RAS APP FATAL ciod: LOGIN chdir(/home/fier/BGL/Issues/ikuo/Bug2/cp2k.hack/tests/QS) failed: No such file or d`
- **HIGH error_burst** 2005-06-11 18:00:00: error count 24321 (z=75.4); error rate 100.0% (z=33.0); log volume 24322 (z=39.6)
  - evidence: `KERNDTLB 1118538000 2005.06.11 R30-M0-N9-C:J16-U01 2005-06-11-18.00.00.090368 R30-M0-N9-C:J16-U01 RAS KERNEL FATAL data TLB error interrupt`

## Early-warning signals

## Day 2 hand-off
- Correlate: use the incident list + affected services/nodes to build a co-occurrence / lag graph and rank root-cause candidates.
- Predict: turn the precursor events/metrics into features over a sliding window and train a 'failure within next H minutes' classifier (chronological split, report lead time).
- Recommend: feed each incident's evidence pack to the LLM advisor for cause hypotheses + preventive actions.