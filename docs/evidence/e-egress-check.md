# Scenario E: no route to the internet

Date: 2026-12-19, region `eu-north-1`. Times are local (UTC+1), except the `aws logs tail` timestamp, which is UTC.

Setup: tasks run in the private subnets `private-a` and `private-b`. Their route table has only the local route and the routes to the two gateway endpoints. There is no NAT gateway and no default route. The `task` security group allows outbound TCP 443 only to the `vpce` security group and to the S3 and DynamoDB prefix lists.

## Command

```powershell
.\scripts\egress-check.ps1
```

The script reads the Terraform outputs and starts one task with `aws ecs run-task`: the same task definition, private subnets and `task` security group as the service, `assignPublicIp` set to `DISABLED`, and the container command overridden to `python -m shortener.egress_check`. The network configuration and the overrides are passed as `file://` JSON. The script then waits with `aws ecs wait tasks-stopped` and prints the task log with `aws logs tail`.

`egress_check.py` opens a TCP connection to `example.com:443` with a 5 s timeout, calls `GetItem` on the `links` table and prints one JSON line. It exits with 0 only for `{"internet": "unreachable", "dynamodb": "ok"}`.

## Result

| Measure | Value |
|---|---|
| Task log | `{"internet": "unreachable", "dynamodb": "ok"}` |
| Container exit code and script exit code | 0 and 0 |
| Script run time, start to log printed | 69 s (01:47:56 to 01:49:05) |
| Task created to container started | 15.7 s, including a 4.4 s image pull through the `ecr.api`, `ecr.dkr` and S3 endpoints |
| Container run time | 7.1 s, mostly the 5 s connection timeout |
| Task network | `private-a` (10.20.10.0/24, `eu-north-1a`), private IP 10.20.10.5, no public IP |

## Script output

```text
Running egress check with AWS profile fargate-lab
01:48:06 task 8b6e9ba1a5c540fc940faa3447f2f2d0 started, waiting for it to stop
01:49:02 task 8b6e9ba1a5c540fc940faa3447f2f2d0 stopped: Essential container in task exited, exit code 0
2026-12-19T00:48:30 {"internet": "unreachable", "dynamodb": "ok"}
```

## Task details from `aws ecs describe-tasks`

```text
startedBy          egress-check
launchType         FARGATE, platform 1.4.0
taskDefinition     shortener:4
command            python -m shortener.egress_check
created            01:48:07.826
pullStarted        01:48:18.638
pullStopped        01:48:23.065
started            01:48:23.572
executionStopped   01:48:30.694
stopped            01:48:56.540
stopCode           EssentialContainerExited
exitCode           0
subnet             private-a, eu-north-1a
privateIPv4        10.20.10.5
```

## Network configuration

Routes of the `private` route table, associated with `private-a` and `private-b`:

```text
10.20.0.0/16   local                    active
pl-adae4bc4    vpce-03b185442be5ca8c8   active   DynamoDB gateway endpoint
pl-c3aa4faa    vpce-0cb7192bb4be28530   active   S3 gateway endpoint
```

There is no `0.0.0.0/0` route. The same table from the Phase 3 deployment: [03-route-table.png](../img/03-route-table.png).

Outbound rules of the `task` security group:

```text
tcp 443   pl-adae4bc4            DynamoDB prefix list
tcp 443   pl-c3aa4faa            S3 prefix list
tcp 443   sg-06d859d18050380a4   vpce security group
```

Network interfaces of the two service tasks, which use the same subnets and security group:

```text
eni-0ff323bfc7c0be735   private-a   10.20.10.55   no public IP
eni-0b034181d1e5a8b33   private-b   10.20.11.49   no public IP
```

The interface of the one-off task (`eni-04bd23b7bb3dba730`) is deleted when the task stops. It was created with `assignPublicIp` set to `DISABLED` in a subnet with `MapPublicIpOnLaunch` set to false.

## Why the connection fails

DNS still works inside the VPC, because the Amazon-provided resolver answers for `example.com`. The packet to the resolved public address has no route out of the private subnet, and the `task` security group would drop it anyway, because it allows 443 only to the endpoints and the prefix lists. `GetItem` succeeds because the DynamoDB prefix list is routed to the gateway endpoint. The log line reaches CloudWatch through the `logs` interface endpoint.

## Repeat run on 2026-12-23

The stack was destroyed after the first run, so the screenshot comes from a repeat run with the same script and image. The task ran in the other private subnet: `private-b` (10.20.11.26, `eu-north-1b`), no public IP. The script took 63 s and exited with 0.

```text
Running egress check with AWS profile fargate-lab
02:40:37 task fcbf62d5dbe54386a1fce5653b3b4883 started, waiting for it to stop
02:41:30 task fcbf62d5dbe54386a1fce5653b3b4883 stopped: Essential container in task exited, exit code 0
2026-12-23T01:41:06 {"internet": "unreachable", "dynamodb": "ok"}
```

The same log line in the ECS console: [07-egress-check.png](../img/07-egress-check.png).
