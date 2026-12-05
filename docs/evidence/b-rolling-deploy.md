# Scenario B: rolling deploy from v1 to v2

Date: 2026-12-05, region `eu-north-1`. Times are local (UTC+1).

Setup: service `shortener` with 2 tasks in 2 Availability Zones, rolling deployment with 100% minimum healthy and 200% maximum, deployment circuit breaker with rollback, ALB health check every 10 s with a healthy threshold of 2, deregistration delay 30 s.

## Commands

Terminal 1, started before the deploy and stopped with Ctrl+C after `COMPLETED`:

```powershell
python scripts\probe.py --url <service_url>/health --interval 0.5
```

Terminal 2:

```powershell
.\scripts\deploy.ps1 -Tag v2
```

## Result

| Measure | Value |
|---|---|
| Deploy time measured by `deploy.ps1` (start of `terraform apply` to `rolloutState = COMPLETED`, polled every 10 s) | 181 s |
| ECS deployment created to deployment completed (service events) | 23:47:10 to 23:49:59, 169 s |
| First response from v2 | 23:47:48.957 |
| Last response from v1 | 23:49:07.505 |
| Window with mixed v1 and v2 responses | 79 s |
| `probe.py` summary, from just before the apply to Ctrl+C at 23:55:54 | `requests: 928, errors: 0` |

The build was fully cached, so `v2` has the same image digest as `v1` and ECR only added the `v2` tag to the existing image. The new task definition revision `shortener:3` changes the image tag and `APP_VERSION`, which is the version that `/health` reports.

## `deploy.ps1` output (excerpt)

```text
v2: digest: sha256:5d9d529964cc5e8817d04bd0bbeacd2d248de8816b7d12f94c942c4dbcac29d3 size: 2001

  # aws_ecs_service.app will be updated in-place
  # aws_ecs_task_definition.app must be replaced

Plan: 1 to add, 1 to change, 1 to destroy.

Apply this plan? Type yes: yes
aws_ecs_task_definition.app: Destroying... [id=shortener]
aws_ecs_task_definition.app: Destruction complete after 0s
aws_ecs_task_definition.app: Creating...
aws_ecs_task_definition.app: Creation complete after 1s [id=shortener]
aws_ecs_service.app: Modifying...
aws_ecs_service.app: Modifications complete after 1s

Apply complete! Resources: 1 added, 1 changed, 1 destroyed.

23:47:23 rolloutState IN_PROGRESS
23:50:07 rolloutState COMPLETED
Rollout COMPLETED after 181 s
```

## ECS service events

```text
23:47:24  has started 1 tasks: (task 4f0c3eb7…)
23:47:45  registered 1 targets in (target group shortener)
23:47:46  has started 1 tasks: (task d518acaf…)
23:48:05  registered 1 targets in (target group shortener)
23:48:35  has stopped 1 running tasks: (task 8d9d61d0…)
23:48:45  deregistered 1 targets in (target group shortener)
23:48:45  has begun draining connections on 1 tasks
23:48:56  has stopped 1 running tasks: (task 260806e1…)
23:49:06  deregistered 1 targets in (target group shortener)
23:49:06  has begun draining connections on 1 tasks
23:49:59  deployment completed
23:49:59  has reached a steady state
```

## `probe.py` output (excerpts)

Columns: time, HTTP status, version, task ID, Availability Zone. Screenshot of the switch: [04-rolling-deploy.png](../img/04-rolling-deploy.png).

The first new task starts receiving traffic:

```text
23:47:46.669 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:47:47.259 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
23:47:47.824 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:47:48.391 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
23:47:48.957 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
23:47:49.521 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
23:47:50.086 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:47:50.667 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
23:47:51.244 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
```

The second new task joins:

```text
23:48:07.823 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:48:08.413 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
23:48:08.980 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:48:09.566 200 v2 d518acaf4d8841d7a70a58af0e330ca4 eu-north-1b
23:48:10.132 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:48:10.698 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:48:11.262 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
```

The first old task leaves the target group (last response 23:48:44.614):

```text
23:48:42.860 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:48:43.458 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
23:48:44.045 200 v2 d518acaf4d8841d7a70a58af0e330ca4 eu-north-1b
23:48:44.614 200 v1 8d9d61d01f0f4a33bf8570f6861164e5 eu-north-1a
23:48:45.181 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
23:48:45.753 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
23:48:46.322 200 v2 d518acaf4d8841d7a70a58af0e330ca4 eu-north-1b
23:48:46.890 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
```

The second old task leaves, only v2 answers from 23:49:08.071:

```text
23:49:04.056 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
23:49:04.646 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
23:49:05.213 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
23:49:05.780 200 v2 d518acaf4d8841d7a70a58af0e330ca4 eu-north-1b
23:49:06.347 200 v2 d518acaf4d8841d7a70a58af0e330ca4 eu-north-1b
23:49:06.938 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
23:49:07.505 200 v1 260806e1945b48b2bfbef35e08d259c5 eu-north-1b
23:49:08.071 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
23:49:08.660 200 v2 d518acaf4d8841d7a70a58af0e330ca4 eu-north-1b
23:49:09.250 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
```

The run ends with Ctrl+C:

```text
23:55:53.990 200 v2 d518acaf4d8841d7a70a58af0e330ca4 eu-north-1b
23:55:54.555 200 v2 4f0c3eb73285408ca6f93a8e9df5e288 eu-north-1a
requests: 928, errors: 0
```

## State after the deploy

- 2 tasks on `shortener:3`, one in `eu-north-1a` and one in `eu-north-1b`, both targets `healthy`.
- `/health` through the ALB returns `"version":"v2"` from both tasks.
- `terraform plan -detailed-exitcode` returns 0.
