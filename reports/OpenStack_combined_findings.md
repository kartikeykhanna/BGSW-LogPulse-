# LogPulse Day 1 findings

## Key findings
- Ingested 70,746 lines spanning 34.77 h (2017-05-14 19:39:01.445000 to 2017-05-16 06:25:02.870000); 54 distinct event templates.
- 779 error lines (1.10%) and 6,631 warnings; most error-prone services: nova-api (755), nova-compute (23).
- 32 of 524 active windows flagged (2 high, 20 medium, 10 low); 0 volume spikes classified as benign (no error/new-event change).
- Anomaly types: latency_degradation=20, behaviour_change=10, new_failure_mode=2.
- Strongest early-warning signal: [E30] 'Successfully synced instances from host 'cp-<NUM>.slowvm1.tcloud-pg0.utah.cloudlab.us'.' appears in 50.0% of pre-incident windows vs 22.0% of quiet ones (lift 2.22x, median lead 5.5 min).
- 2 incident(s); 1 had an earlier warning window (median lead 6 min, first signal: behaviour_change).
- Validation against ground-truth labels (window level): precision 0.0, recall 0.0, F1 0.0.

## Top anomalies
- **HIGH new_failure_mode** 2017-05-16 06:25:00: error rate 30.0% (z=188.6); 3 new error/warning event type(s); unusual event mix (IsolationForest score 0.78)
  - evidence: `nova-api.log.1.2017-05-16_13:53:08 2017-05-16 06:25:02.869 25746 CRITICAL keystonemiddleware.auth_token [req-1cc7d50c-25a2-46b0-a668-9c00f589160c 113d3a99c3da401fbd62cc2caa5b96d2 54fadb412c4e40cdbaed9`
- **HIGH new_failure_mode** 2017-05-16 03:19:00: error count 26 (z=11.8); error rate 16.6% (z=109.7); 17 new error/warning event type(s)
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 03:19:45.356 2931 ERROR oslo_service.periodic_task   File "/usr/lib/python2.7/dist-packages/nova/virt/libvirt/imagecache.py", line 674, in update`
- **MEDIUM latency_degradation** 2017-05-14 19:43:00: log volume 121 (z=20.6); p95 response time 0.44s (z=27.6); warnings 12 (z=8.0) - warning build-up
  - evidence: `nova-compute.log.2017-05-14_21:27:09 2017-05-14 19:43:05.550 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances/_`
- **MEDIUM latency_degradation** 2017-05-16 00:10:00: log volume 117 (z=19.9); p95 response time 0.37s (z=23.1); warnings 12 (z=8.0) - warning build-up
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:10:00.349 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`
- **MEDIUM latency_degradation** 2017-05-16 00:01:00: log volume 124 (z=21.1); p95 response time 0.38s (z=23.6); warnings 14 (z=9.3) - warning build-up
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:01:01.698 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`
- **MEDIUM latency_degradation** 2017-05-16 00:03:00: log volume 135 (z=22.9); p95 response time 0.40s (z=25.1); warnings 13 (z=8.7) - warning build-up
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:03:10.318 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`
- **MEDIUM latency_degradation** 2017-05-14 19:40:00: log volume 140 (z=23.8); p95 response time 0.39s (z=24.7); warnings 14 (z=9.3) - warning build-up
  - evidence: `nova-compute.log.2017-05-14_21:27:09 2017-05-14 19:40:16.170 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances/_`
- **MEDIUM latency_degradation** 2017-05-16 00:05:00: log volume 132 (z=22.4); p95 response time 0.37s (z=23.5); warnings 14 (z=9.3) - warning build-up
  - evidence: `nova-compute.log.1.2017-05-16_13:55:31 2017-05-16 00:05:10.337 2931 WARNING nova.virt.libvirt.imagecache [req-addc1839-2ed5-4778-b57e-5854eb7b8b09 - - - - -] Unknown base file: /var/lib/nova/instances`

## Early-warning signals
- [E30] Successfully synced instances from host 'cp-<NUM>.slowvm1.tcloud-pg0.utah.cloudlab.us'. (lift 2.22x)

## Day 2 hand-off
- Correlate: use the incident list + affected services/nodes to build a co-occurrence / lag graph and rank root-cause candidates.
- Predict: turn the precursor events/metrics into features over a sliding window and train a 'failure within next H minutes' classifier (chronological split, report lead time).
- Recommend: feed each incident's evidence pack to the LLM advisor for cause hypotheses + preventive actions.