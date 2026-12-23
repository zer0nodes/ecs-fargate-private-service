# Scenario D: autoscaling on requests per target

Date: 2026-12-19, region `eu-north-1`. Times are local (UTC+1). Scaling activities, alarm history, ECS events and CloudWatch metrics carry AWS timestamps. `probe.py` and `load_test.py` use the local clock, which was about 1.4 s behind AWS; the durations below that mix both are corrected for it.

Setup: target tracking policy `requests-per-task` on `ALBRequestCountPerTarget` with a target of 300 requests per minute per task, capacity 2 to 4, scale-out and scale-in cooldowns of 300 s. With the policy, AWS creates two CloudWatch alarms on `RequestCountPerTarget` (Sum, 60 s period):

| Alarm | Condition | Action |
|---|---|---|
| `AlarmHigh` | greater than 300 for 3 consecutive minutes | scale out |
| `AlarmLow` | less than 270 for 15 consecutive minutes | scale in |

## Commands

Started first and stopped after the service was back at 2 tasks:

```powershell
python scripts\probe.py --url <service_url>/health --interval 0.5
```

Then:

```powershell
python scripts\load_test.py --url <service_url> --rate 25 --duration 600
```

`load_test.py` creates one link and sends `GET /links/{code}`, which reads from DynamoDB and does not redirect. `probe.py` kept running after the load test on purpose: without any traffic the ALB publishes no `RequestCountPerTarget` data points, `AlarmLow` stays in `INSUFFICIENT_DATA` and the service never scales in.

## Result

| Measure | Value |
|---|---|
| Load test | 01:50:27 to 02:00:27: 15000 requests, 0 errors, 25.0 requests/s, p50 77 ms, p95 100 ms, max 160 ms |
| Requests per task during the load, 2 tasks | 802 per minute |
| `AlarmHigh` to `ALARM` | 01:55:41, 5 min 13 s after the load started |
| Scale-out 2 to 4 | desired count 4 at 01:55:41.668; 2 tasks started at 01:55:47; first responses from them at 01:56:17 and 01:56:18 (`probe.py`) |
| Requests per task during the load, 4 tasks | about 401 per minute, still above 300, so the service stayed at the maximum of 4 |
| `AlarmHigh` back to `OK` | 02:03:41 |
| `AlarmLow` to `ALARM` | 02:17:08, 16 min 40 s after the load ended |
| Scale-in 4 to 3 | desired count 3 at 02:17:08.758 |
| Scale-in 3 to 2 | desired count 2 at 02:23:08.739, 6 min after the previous step |
| Load end to desired count 2 | 22 min 40 s; the last extra task stopped at 02:23:16 |
| `probe.py` | 01:50:17 to 02:24:46: 3581 requests, 0 errors, all `v2`, longest gap between responses 0.69 s |
| `HTTPCode_Target_5XX_Count` | 0 in every minute |

Scale-in took two steps. Target tracking adds capacity in proportion to the metric, but removes it gradually to protect availability, so the first step removed one task even though the metric was far below the target. The 300 s scale-in cooldown starts when a scale-in activity completes (02:17:39). `AlarmLow` stays in `ALARM` and invokes the policy once a minute, so the second step started at the first invocation after the cooldown, at 02:23:08. This is why the service needed about 23 minutes instead of 15 to get back to 2 tasks.

## Scaling activities

```text
01:55:41.668  Setting desired count to 4.  monitor alarm AlarmHigh in state ALARM triggered policy requests-per-task
02:17:08.758  Setting desired count to 3.  monitor alarm AlarmLow in state ALARM triggered policy requests-per-task
02:23:08.739  Setting desired count to 2.  monitor alarm AlarmLow in state ALARM triggered policy requests-per-task
```

## Alarm history

```text
01:50:41  AlarmHigh  INSUFFICIENT_DATA to OK
01:53:08  AlarmLow   INSUFFICIENT_DATA to OK
01:55:41  AlarmHigh  OK to ALARM
02:03:41  AlarmHigh  ALARM to OK
02:17:08  AlarmLow   OK to ALARM
```

## ECS service events

```text
01:55:47  has started 2 tasks: (task ac12fdab…) (task ae3d4779…)
01:56:15  registered 2 targets in (target group shortener)
01:56:24  has reached a steady state
02:17:13  has stopped 1 running tasks: (task b82f2579…)
02:17:22  deregistered 1 targets in (target group shortener)
02:17:22  has begun draining connections on 1 tasks
02:23:16  has stopped 1 running tasks: (task 1daad5e8…)
02:23:26  deregistered 1 targets in (target group shortener)
02:23:26  has begun draining connections on 1 tasks
```

## Service state, polled about every 30 s

Only the lines where something changed. Columns: desired, running and pending tasks, target states, alarm states.

```text
01:50:28  2/2/0  healthy healthy                           AlarmHigh=INSUFFICIENT_DATA  AlarmLow=INSUFFICIENT_DATA
01:50:59  2/2/0  healthy healthy                           AlarmHigh=OK                 AlarmLow=INSUFFICIENT_DATA
01:53:32  2/2/0  healthy healthy                           AlarmHigh=OK                 AlarmLow=OK
01:56:04  4/2/2  healthy healthy                           AlarmHigh=ALARM              AlarmLow=OK
01:56:35  4/4/0  healthy healthy healthy healthy           AlarmHigh=ALARM              AlarmLow=OK
02:03:47  4/4/0  healthy healthy healthy healthy           AlarmHigh=OK                 AlarmLow=OK
02:17:13  4/4/0  healthy healthy healthy healthy           AlarmHigh=OK                 AlarmLow=ALARM
02:17:46  3/3/0  healthy healthy draining healthy          AlarmHigh=OK                 AlarmLow=ALARM
02:18:18  3/3/0  healthy healthy healthy                   AlarmHigh=OK                 AlarmLow=ALARM
02:23:34  2/2/0  draining healthy healthy                  AlarmHigh=OK                 AlarmLow=ALARM
02:24:05  2/2/0  healthy healthy                           AlarmHigh=OK                 AlarmLow=ALARM
```

## ALB metrics per minute

From CloudWatch, `AWS/ApplicationELB`: `RequestCount` (Sum), `RequestCountPerTarget` (Sum) and `HealthyHostCount` (Maximum). The 25 requests/s of the load test give 1500 requests per minute; `probe.py` adds about 104. The task count and the requests per task as a graph, rendered with `aws cloudwatch get-metric-widget-image`: [06-autoscaling.png](../img/06-autoscaling.png).

```text
minute  requests  per task  healthy tasks
01:49          0         0  2
01:50        850       425  2
01:51       1604       802  2
01:52       1604       802  2
01:53       1603       802  2
01:54       1604       802  2
01:55       1604       802  2
01:56       1603       521  4
01:57       1603       401  4
01:58       1624       406  4
01:59       1604       401  4
02:00        826       206  4
02:01        104        26  4
  ...        104        26  4
02:16        104        26  4
02:17        104        31  3
02:18        104        35  3
  ...        104        35  3
02:22        104        35  3
02:23          -         -  2
```

## `probe.py` output (excerpts)

Columns: time, HTTP status, version, task ID, Availability Zone.

The two new tasks start answering:

```text
01:56:15.925 200 v2 b82f257999944303a930359e2f6772bc eu-north-1a
01:56:16.507 200 v2 1daad5e8a602452aaaa9b110df2f66f2 eu-north-1b
01:56:17.084 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
01:56:17.669 200 v2 1daad5e8a602452aaaa9b110df2f66f2 eu-north-1b
01:56:18.243 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
01:56:18.843 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
```

First scale-in step, last response from `b82f2579…`:

```text
02:17:19.434 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
02:17:20.002 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
02:17:20.573 200 v2 b82f257999944303a930359e2f6772bc eu-north-1a
02:17:21.141 200 v2 1daad5e8a602452aaaa9b110df2f66f2 eu-north-1b
02:17:21.737 200 v2 1daad5e8a602452aaaa9b110df2f66f2 eu-north-1b
02:17:22.328 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
```

Second scale-in step, last response from `1daad5e8…`:

```text
02:23:25.382 200 v2 1daad5e8a602452aaaa9b110df2f66f2 eu-north-1b
02:23:25.959 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
02:23:26.528 200 v2 1daad5e8a602452aaaa9b110df2f66f2 eu-north-1b
02:23:27.103 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
02:23:27.689 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
```

Responses per task over the whole run:

```text
b82f2579…  eu-north-1a  01:50:17 to 02:17:20   857
1daad5e8…  eu-north-1b  01:50:18 to 02:23:26  1078
ae3d4779…  eu-north-1b  01:56:17 to 02:24:45   828
ac12fdab…  eu-north-1a  01:56:18 to 02:24:46   818
```

## `load_test.py` output (excerpt)

```text
01:50:27 GET <service_url>/links/LipirHh at 25/s for 600 s
01:50:37 requests 249 errors 0 rate 24.9/s p95 96 ms
01:51:07 requests 998 errors 0 rate 24.9/s p95 102 ms
01:56:47 requests 9498 errors 0 rate 25.0/s p95 98 ms
02:00:17 requests 14749 errors 0 rate 25.1/s p95 98 ms
requests: 15000, errors: 0, rate: 25.0/s, p50: 77 ms, p95: 100 ms, max: 160 ms
outcomes: 200=15000
```
