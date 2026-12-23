# Scenario C: bad release and circuit breaker rollback

Date: 2026-12-19, region `eu-north-1`. Times are local (UTC+1). ECS events, task timestamps and service deployments carry AWS timestamps. `probe.py` and the polling loops use the local clock, which was about 1.4 s behind AWS.

Setup:

- Service with 2 tasks, rolling update with 100% minimum healthy and 200% maximum.
- Deployment circuit breaker with rollback; health check grace period 30 s.
- Target group health check: `GET /health` every 10 s, unhealthy after 3 failures, deregistration delay 30 s.
- With `FAIL_HEALTHCHECK=true` the application answers `/health` with HTTP 500 and `"status": "failing"`.
- The circuit breaker threshold is 50% of the desired count, but at least 3, so 3 failed tasks.

## Commands

`probe.py` started first and stopped after the rollback:

```powershell
python scripts\probe.py --url <service_url>/health --interval 0.5
```

The bad release:

```powershell
terraform -chdir=infra/service plan -var fail_healthcheck=true -out=c.tfplan
terraform -chdir=infra/service apply c.tfplan
```

The plan was `1 to add, 1 to change, 1 to destroy`. The only change in content was `FAIL_HEALTHCHECK` from `"false"` to `"true"`; the image stayed `v2`. Terraform deregistered `shortener:4`, registered `shortener:5` and pointed the service at it.

## Result

| Measure | Value |
|---|---|
| New tasks | 4, started two at a time; each failed the ALB health check with HTTP 500 and was stopped by the scheduler 32 to 40 s after reaching `RUNNING` |
| Circuit breaker | `TRIGGERED` after 3 failed tasks, threshold 3 |
| Bad deployment | `rolloutState` `FAILED`; service deployment status `ROLLBACK_SUCCESSFUL` |
| Deployment created to rollback start | 3 min 46 s (02:42:30.347 to 02:46:16.337) |
| Deployment created to rollback complete | 5 min 7 s (`deployment completed` at 02:47:37) |
| Service after the rollback | `shortener:4`, 2 tasks, both targets healthy |
| `probe.py` | 02:42:11 to 02:48:01: 608 requests, 0 errors, all `v2`; only the two existing tasks answered; longest gap between responses 0.66 s |

The new tasks reported `v2` too, because only the health check changed. The proof that the ALB never sent traffic to them is the task IDs in the `probe.py` output: every response came from `ae3d4779…` or `ac12fdab…`, which were running before the deployment.

From `aws ecs describe-service-deployments`:

```text
status:                    ROLLBACK_SUCCESSFUL
statusReason:              Service deployment rolled back because the circuit breaker threshold was exceeded.
deploymentCircuitBreaker:  status TRIGGERED, failureCount 3, threshold 3
rollback.startedAt:        02:46:16.337
```

## Why it took almost 4 minutes to fail

- A new task needed 24 to 32 s from creation to `RUNNING`, including the image pull through the VPC endpoints.
- ECS ignores the ALB health status for the 30 s grace period after the task starts, then stops the unhealthy task.
- A stopped task is deregistered and drained for 30 s; it reached `STOPPED` 70 to 81 s after ECS started to stop it.
- With a 200% maximum, the service can run at most 4 tasks, and draining tasks count. ECS started the third and fourth tasks only after the first two had stopped (02:45:00 and 02:45:19).

## Rollback to an INACTIVE revision

Terraform replaces a task definition by deregistering the old revision first: `shortener:4` became `INACTIVE` at 02:42:29.264, before the deployment started. The rollback still worked. The circuit breaker returns to the last deployment that completed, and that deployment kept its two tasks running on `shortener:4` the whole time.

While the new tasks were in their grace period, ECS lowered the desired count of the old deployment to 1, but it never stopped an old task: both kept answering until the rollback restored the desired count to 2.

## Terraform state after the rollback

After the rollback, the Terraform state pointed to `shortener:5` while the service ran `shortener:4`. The next plan, without the variable, read the real value and brought them back in line:

```text
  # aws_ecs_service.app will be updated in-place
      ~ task_definition                    = "shortener:4" -> (known after apply)
  # aws_ecs_task_definition.app must be replaced
                            name  = "FAIL_HEALTHCHECK"
                          ~ value = "true" -> "false"
Plan: 1 to add, 1 to change, 1 to destroy.
```

```powershell
terraform -chdir=infra/service plan -out=c-restore.tfplan
terraform -chdir=infra/service apply c-restore.tfplan
```

The restore was an ordinary rolling update to `shortener:6`:

| Measure | Value |
|---|---|
| Deployment created to `deployment completed` | 2 min 45 s (02:51:57.737 to 02:54:43) |
| `probe.py` | 02:51:39 to 02:54:45: 323 requests, 0 errors, longest gap 0.65 s |
| Afterwards | `shortener:6`, 2 healthy tasks in two Availability Zones; `terraform plan -detailed-exitcode` returned 0 |

## Deployments during the bad release

Polled every few seconds, local time; a line appears when something changed. Columns: deployment (last digits of the ID), status, rollout state, task definition, desired, running, pending and failed tasks.

```text
02:42:31  dep-053804 PRIMARY  IN_PROGRESS shortener:5  0 0 0 0
          dep-060833 ACTIVE   COMPLETED   shortener:4  2 2 0 0
02:42:36  dep-053804 PRIMARY  IN_PROGRESS shortener:5  1 0 0 0
          dep-060833 ACTIVE   COMPLETED   shortener:4  2 2 0 0
02:42:42  dep-053804 PRIMARY  IN_PROGRESS shortener:5  1 0 1 0
          dep-060833 ACTIVE   COMPLETED   shortener:4  2 2 0 0
02:43:01  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 0 2 0
          dep-060833 ACTIVE   COMPLETED   shortener:4  2 2 0 0
02:43:08  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 1 1 0
          dep-060833 ACTIVE   COMPLETED   shortener:4  2 2 0 0
02:43:21  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 2 0 0
          dep-060833 ACTIVE   COMPLETED   shortener:4  2 2 0 0
02:43:31  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 2 0 0
          dep-060833 ACTIVE   COMPLETED   shortener:4  1 2 0 0
02:43:40  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 1 0 1
          dep-060833 ACTIVE   COMPLETED   shortener:4  1 2 0 0
02:44:07  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 0 0 2
          dep-060833 ACTIVE   COMPLETED   shortener:4  1 2 0 0
02:45:07  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 0 1 2
          dep-060833 ACTIVE   COMPLETED   shortener:4  1 2 0 0
02:45:23  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 0 2 2
          dep-060833 ACTIVE   COMPLETED   shortener:4  1 2 0 0
02:45:42  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 1 1 2
          dep-060833 ACTIVE   COMPLETED   shortener:4  1 2 0 0
02:45:50  dep-053804 PRIMARY  IN_PROGRESS shortener:5  2 2 0 2
          dep-060833 ACTIVE   COMPLETED   shortener:4  1 2 0 0
02:46:20  dep-060833 PRIMARY  IN_PROGRESS shortener:4  1 2 0 0
          dep-053804 ACTIVE   FAILED      shortener:5  2 1 0 3
02:46:28  dep-060833 PRIMARY  IN_PROGRESS shortener:4  2 2 0 0
          dep-053804 ACTIVE   FAILED      shortener:5  0 0 0 3
02:46:34  dep-060833 PRIMARY  IN_PROGRESS shortener:4  2 2 0 0
          dep-053804 DRAINING FAILED      shortener:5  0 0 0 3
02:47:28  dep-060833 PRIMARY  IN_PROGRESS shortener:4  2 2 0 0
02:47:40  dep-060833 PRIMARY  COMPLETED   shortener:4  2 2 0 0
```

## ECS service events during the bad release

```text
02:42:38  has started 1 tasks: (task 753f3a0b…)
02:42:57  has started 1 tasks: (task 65eedf87…)
02:42:58  registered 1 targets in (target-group shortener)
02:43:39  (task 753f3a0b…) (port 8080) is unhealthy in (target-group shortener) due to (reason Health checks failed with these codes: [500])
02:43:39  has stopped 1 running tasks: (task 753f3a0b…)
02:43:48  (service shortener, taskSet dep-053804) has begun draining connections on 1 tasks.
02:43:48  deregistered 1 targets in (target-group shortener)
02:43:48  deregistered 1 targets in (target-group shortener)
02:43:59  (task 65eedf87…) (port 8080) is unhealthy in (target-group shortener) due to (reason Health checks failed with these codes: [500])
02:43:59  has stopped 1 running tasks: (task 65eedf87…)
02:44:09  (service shortener, taskSet dep-053804) has begun draining connections on 1 tasks.
02:44:09  deregistered 1 targets in (target-group shortener)
02:44:09  deregistered 1 targets in (target-group shortener)
02:45:03  has started 1 tasks: (task 419910de…)
02:45:22  has started 1 tasks: (task 50511f26…)
02:45:33  registered 1 targets in (target-group shortener)
02:46:14  (task 419910de…) (port 8080) is unhealthy in (target-group shortener) due to (reason Health checks failed with these codes: [500])
02:46:14  has stopped 1 running tasks: (task 419910de…)
02:46:15  deregistered 1 targets in (target-group shortener)
02:46:16  (deployment dep-053804) deployment failed: tasks failed to start.
02:46:16  rolling back to deployment dep-060833.
02:46:24  (service shortener, taskSet dep-053804) has begun draining connections on 1 tasks.
02:46:24  (task 50511f26…) (port 8080) is unhealthy in (target-group shortener) due to (reason Health checks failed with these codes: [500])
02:46:24  deregistered 1 targets in (target-group shortener)
02:46:25  has stopped 1 running tasks: (task 50511f26…)
02:46:26  deregistered 1 targets in (target-group shortener)
02:46:35  (service shortener, taskSet dep-053804) has begun draining connections on 1 tasks.
02:47:37  (deployment dep-060833) deployment completed.
02:47:37  has reached a steady state.
```

## Tasks of the bad revision

From `aws ecs describe-tasks`. Every task stopped with `ServiceSchedulerInitiated` and the reason `Task failed ELB health checks in (target-group shortener)`.

```text
task       zone  created       RUNNING       stopping      STOPPED
753f3a0b…  1a    02:42:38.589  02:43:06.946  02:43:39.192  02:45:00.099
65eedf87…  1b    02:42:57.413  02:43:22.885  02:43:59.950  02:45:19.709
419910de…  1a    02:45:03.355  02:45:35.408  02:46:14.866  02:47:24.535
50511f26…  1b    02:45:22.842  02:45:46.914  02:46:24.946  02:47:35.374
```

## Target health during the bad release

Polled about every 10 s, local time. The two existing targets stayed healthy; the new ones went from `initial` to `unhealthy` and `draining` and never received traffic.

```text
02:42:16  10.20.11.60=healthy 10.20.10.149=healthy
02:43:07  10.20.11.60=healthy 10.20.10.72=initial 10.20.10.149=healthy
02:43:19  10.20.11.178=initial 10.20.11.60=healthy 10.20.10.72=unhealthy 10.20.10.149=healthy
02:43:52  10.20.11.178=unhealthy 10.20.11.60=healthy 10.20.10.72=draining 10.20.10.149=healthy
02:44:09  10.20.11.178=draining 10.20.11.60=healthy 10.20.10.72=draining 10.20.10.149=healthy
02:44:50  10.20.11.60=healthy 10.20.10.149=healthy
02:45:36  10.20.10.97=initial 10.20.11.60=healthy 10.20.10.149=healthy
02:45:50  10.20.11.60=healthy 10.20.10.97=initial 10.20.11.119=initial 10.20.10.149=healthy
02:46:03  10.20.11.60=healthy 10.20.10.97=unhealthy 10.20.11.119=unhealthy 10.20.10.149=healthy
02:46:17  10.20.11.60=healthy 10.20.10.97=draining 10.20.11.119=unhealthy 10.20.10.149=healthy
02:46:30  10.20.11.60=healthy 10.20.10.97=draining 10.20.11.119=draining 10.20.10.149=healthy
02:46:55  10.20.11.60=healthy 10.20.10.149=healthy
```

## `probe.py` output (excerpts)

Columns: time, HTTP status, version, task ID, Availability Zone.

Around the third failure and the start of the rollback, only the two existing tasks answer:

```text
02:46:12.806 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
02:46:13.421 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
02:46:13.988 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
02:46:14.560 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
02:46:15.130 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
02:46:15.710 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
02:46:16.291 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
```

During the restore, the first response from a new task and the last response from an old one:

```text
02:52:29.695 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
02:52:30.267 200 v2 ff5faa8b24ba4ce690e58da8ff9f9bae eu-north-1b
02:52:30.840 200 v2 ff5faa8b24ba4ce690e58da8ff9f9bae eu-north-1b
02:52:31.407 200 v2 ac12fdab72ea4189be82c9bdfe677085 eu-north-1a
```

```text
02:53:49.467 200 v2 85e27b93bbd240c8b8461d8412ddd94e eu-north-1a
02:53:50.035 200 v2 ff5faa8b24ba4ce690e58da8ff9f9bae eu-north-1b
02:53:50.604 200 v2 ae3d477957aa46d48bb83ed633a5f67c eu-north-1b
02:53:51.175 200 v2 85e27b93bbd240c8b8461d8412ddd94e eu-north-1a
02:53:51.743 200 v2 ff5faa8b24ba4ce690e58da8ff9f9bae eu-north-1b
```

## ECS service events during the restore

```text
02:52:08  has started 1 tasks: (task ff5faa8b…)
02:52:27  registered 1 targets in (target-group shortener)
02:52:28  has started 1 tasks: (task 85e27b93…)
02:52:49  registered 1 targets in (target-group shortener)
02:53:20  has stopped 1 running tasks: (task ac12fdab…)
02:53:29  (service shortener, taskSet dep-060833) has begun draining connections on 1 tasks.
02:53:29  deregistered 1 targets in (target-group shortener)
02:53:41  has stopped 1 running tasks: (task ae3d4779…)
02:53:50  (service shortener, taskSet dep-060833) has begun draining connections on 1 tasks.
02:53:50  deregistered 1 targets in (target-group shortener)
02:54:43  (deployment dep-390506) deployment completed.
02:54:43  has reached a steady state.
```

## Repeat run on 2026-12-23

The stack was destroyed after the first run, so scenario C ran again on a new stack with the same image: `shortener:7` as the good revision and `shortener:8` as the bad one. The result was the same. The stack was destroyed afterwards, so this run has no restore.

| Measure | Value |
|---|---|
| Bad deployment | 4 new tasks; each failed the ALB health check with HTTP 500 and was stopped 35 to 39 s after reaching `RUNNING` |
| Circuit breaker | `TRIGGERED`, `failureCount` 3, `threshold` 3; service deployment status `ROLLBACK_SUCCESSFUL` |
| Deployment created to rollback start | 3 min 50 s (02:48:47.108 to 02:52:37.313) |
| Deployment created to rollback complete | 5 min 12 s (`deployment completed` at 02:53:59) |
| `probe.py` | 02:48:20 to 02:54:12: 611 requests, 0 errors, only the two existing tasks answered; longest gap 0.63 s |

ECS service events around the rollback:

```text
02:52:36  (task d747420b…) (port 8080) is unhealthy in (target-group shortener) due to (reason Health checks failed with these codes: [500]).
02:52:36  has stopped 1 running tasks: (task d747420b…).
02:52:37  (deployment dep-551488) deployment failed: tasks failed to start.
02:52:37  rolling back to deployment dep-493681.
02:53:59  (deployment dep-493681) deployment completed.
02:53:59  has reached a steady state.
```

The same events in the ECS console, filtered by `deployment`: [05-circuit-breaker.png](../img/05-circuit-breaker.png). The log above shortens the deployment IDs to their last six digits.

This run also checked that a deployment script notices the rollback. `deploy.ps1` polls the deployment that uses the task definition it has just released. The same polling loop, started right after `terraform apply`, printed:

```text
02:48:53 rolloutState IN_PROGRESS
02:52:46 rolloutState FAILED
Rollout FAILED after 246 s
```

and exited with 1. Reading `deployments[0]` would hide the failure: the bad deployment is first in the list only until the rollback starts, then the restored deployment takes its place and ends as `COMPLETED`.
