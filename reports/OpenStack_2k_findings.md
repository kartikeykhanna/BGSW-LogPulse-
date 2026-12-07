# LogPulse Day 1 findings

## Key findings
- Ingested 2,000 lines spanning 0.25 h (2017-05-16 00:00:00.008000 to 2017-05-16 00:14:47.687000); 33 distinct event templates.
- 21 error lines (1.05%) and 189 warnings; most error-prone services: nova-api (21).
- 8 of 89 active windows flagged (0 high, 3 medium, 5 low); 0 volume spikes classified as benign (no error/new-event change).
- Anomaly types: behaviour_change=5, new_failure_mode=2, latency_degradation=1.
- 3 incident(s); 0 had an earlier warning window.

## Top anomalies
- **MEDIUM new_failure_mode** 2017-05-16 00:09:40: 1 new error/warning event type(s)
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:09:41.850 2931 WARNING nova.compute.manager [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] While synchronizing instance power states, found 1`
- **MEDIUM new_failure_mode** 2017-05-16 00:04:50: 1 new error/warning event type(s)
  - evidence: `nova-scheduler.log.1.2017-05-16_13:53:08 2017-05-16 00:04:59.397 25998 INFO nova.scheduler.host_manager [req-8ac8250d-9ea8-45a4-b1d5-c19ea4219fed - - - - -] The instance sync for host 'cp-1.slowvm1.tc`
- **MEDIUM latency_degradation** 2017-05-16 00:03:10: p95 response time 0.61s (z=3.9)
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:03:10.318 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`
- **LOW behaviour_change** 2017-05-16 00:01:00: unusual event mix (IsolationForest score 0.58)
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:01:01.698 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`
- **LOW behaviour_change** 2017-05-16 00:05:10: unusual event mix (IsolationForest score 0.57)
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:05:10.337 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`
- **LOW behaviour_change** 2017-05-16 00:11:20: unusual event mix (IsolationForest score 0.60)
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:11:25.147 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`
- **LOW behaviour_change** 2017-05-16 00:13:20: unusual event mix (IsolationForest score 0.59)
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:13:25.620 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`
- **LOW behaviour_change** 2017-05-16 00:07:10: unusual event mix (IsolationForest score 0.57)
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:07:15.581 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`

## Early-warning signals

## Day 2 hand-off
- Correlate: use the incident list + affected services/nodes to build a co-occurrence / lag graph and rank root-cause candidates.
- Predict: turn the precursor events/metrics into features over a sliding window and train a 'failure within next H minutes' classifier (chronological split, report lead time).
- Recommend: feed each incident's evidence pack to the LLM advisor for cause hypotheses + preventive actions.