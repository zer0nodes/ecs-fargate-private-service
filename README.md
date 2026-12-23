# Private container service on ECS Fargate

A URL shortener API (FastAPI and DynamoDB) running on Amazon ECS Fargate in private subnets with no route to the internet, behind an Application Load Balancer, built with Terraform.

[![CI](https://github.com/zer0nodes/ecs-fargate-private-service/actions/workflows/ci.yml/badge.svg)](https://github.com/zer0nodes/ecs-fargate-private-service/actions/workflows/ci.yml)

## Architecture

```mermaid
flowchart TB
    user(["Client"])
    dev(["deploy.ps1"])
    ecr[("ECR")]
    logs["CloudWatch Logs"]
    ddb[("DynamoDB: links")]
    s3[("S3: image layers")]

    subgraph VPC["VPC 10.20.0.0/16, two Availability Zones"]
        subgraph PUB["Public subnets"]
            alb["Application Load Balancer"]
        end
        subgraph PRIV["Private subnets, no route to the internet"]
            svc["ECS service: 2 to 4 Fargate tasks"]
            ife["Interface endpoints: ecr.api, ecr.dkr, logs"]
        end
        gwe["Gateway endpoints: S3, DynamoDB"]
    end

    user -->|"HTTP 80"| alb
    alb -->|"8080"| svc
    svc -->|"443"| ife
    svc -->|"443"| gwe
    ife -.-> ecr
    ife -.-> logs
    gwe -.-> s3
    gwe -.-> ddb
    dev -->|"docker push"| ecr
```

| Subnet | CIDR | Availability Zone | Default route | Contents |
|---|---|---|---|---|
| `public-a` | 10.20.0.0/24 | first | Internet gateway | ALB |
| `public-b` | 10.20.1.0/24 | second | Internet gateway | ALB |
| `private-a` | 10.20.10.0/24 | first | none | Fargate tasks, endpoint interfaces |
| `private-b` | 10.20.11.0/24 | second | none | Fargate tasks, endpoint interfaces |

| Endpoint | Type | Used for |
|---|---|---|
| `com.amazonaws.<region>.ecr.api` | Interface | Registry authentication and image metadata |
| `com.amazonaws.<region>.ecr.dkr` | Interface | Docker registry protocol |
| `com.amazonaws.<region>.logs` | Interface | The `awslogs` log driver |
| `com.amazonaws.<region>.s3` | Gateway | Image layers, which ECR stores in S3 |
| `com.amazonaws.<region>.dynamodb` | Gateway | Application data |

| Security group | Inbound | Outbound |
|---|---|---|
| `alb` | TCP 80 from `allowed_cidrs` (default `0.0.0.0/0`) | TCP 8080 to `task` |
| `task` | TCP 8080 from `alb` | TCP 443 to `vpce`, to the S3 prefix list and to the DynamoDB prefix list |
| `vpce` | TCP 443 from `task` | none |

The API:

| Request | Response |
|---|---|
| `POST /links` with `{"url": "https://..."}` | `201` with `code`, `shortUrl` and `url`; `400` for a non-HTTP(S) URL or one longer than 2048 characters |
| `GET /{code}` | `302` to the stored URL, increments `hits`; `404` for an unknown code |
| `GET /links/{code}` | `200` with `code`, `url`, `hits` and `createdAt`; `404` |
| `GET /health` | `200` with `status`, `version`, `taskId` and `az`; `500` when `fail_healthcheck` is on |

![ECS service with two tasks in two Availability Zones](docs/img/01-service-running.png)

## What this demonstrates

- **No internet egress.** Tasks have no public IP, no NAT gateway and no default route. They still pull images, write logs and use DynamoDB, all through VPC endpoints.
- **Least privilege in the network and in IAM.** The task security group allows outbound 443 only to the endpoints and two prefix lists. The task role can call `GetItem`, `PutItem` and `UpdateItem` on one table. The execution role can only pull images and write logs. The container runs as a non-root user.
- **Zero-downtime deploys.** A rolling update with 100% minimum healthy and 200% maximum replaces tasks while the ALB keeps serving.
- **Automatic rollback.** The deployment circuit breaker stops a release whose tasks fail health checks and returns the service to the previous revision.
- **Request-based autoscaling.** Target tracking on requests per target scales the service from 2 to 4 tasks under load and back.
- **Repeatable infrastructure.** Two Terraform stacks, immutable image tags, a deploy script, and a cleanup check that looks for anything billable left behind.

| Scenario | How | Result | Evidence |
|---|---|---|---|
| A. Basic flow | Create a link, call it without following the redirect, read the stats | `201`; `302` with the right `Location` twice; `hits` 2; `404` for an unknown code; `400` for `ftp://`; `/health` answered from tasks in both Availability Zones | [01](docs/img/01-service-running.png) |
| B. Rolling deploy | `probe.py` in the background, `deploy.ps1 -Tag v2` | `v1` to `v2` in 181 s, 79 s with both versions answering, 928 requests and 0 errors | [evidence](docs/evidence/b-rolling-deploy.md), [04](docs/img/04-rolling-deploy.png) |
| C. Bad release | `probe.py` in the background, `terraform apply -var fail_healthcheck=true` | Every new task answered `/health` with 500; after 3 failed tasks the deployment was `FAILED` (3 min 46 s) and the rollback to the previous revision was complete after 5 min 7 s; 608 requests and 0 errors, all answered by the tasks that were already running | [evidence](docs/evidence/c-circuit-breaker.md), [05](docs/img/05-circuit-breaker.png) |
| D. Autoscaling | `probe.py` in the background, `load_test.py` at 25 requests/s for 10 minutes | 2 to 4 tasks 5 min 13 s after the load started; back to 2 in two steps, 22 min 40 s after the load ended; 15000 requests at 25 per second with 0 errors (p95 100 ms) | [evidence](docs/evidence/d-autoscaling.md), [06](docs/img/06-autoscaling.png) |
| E. No egress | `egress-check.ps1` | `{"internet": "unreachable", "dynamodb": "ok"}`, exit code 0; no default route; no public IP on the task | [evidence](docs/evidence/e-egress-check.md), [07](docs/img/07-egress-check.png) |

![Healthy tasks and requests per task during the load test](docs/img/06-autoscaling.png)

## Network egress model

The tasks run in private subnets whose route table holds only the local route and the routes that the two gateway endpoints add. There is no NAT gateway and no `0.0.0.0/0` route, so a container cannot open a connection to an arbitrary address even if the code or a dependency tries to.

Everything the service needs from AWS goes through a VPC endpoint:

- `ecr.api` and `ecr.dkr`: the Fargate agent authenticates to ECR and downloads the image manifest.
- `s3` (gateway): ECR serves the image layers from S3, so a pull fails without this endpoint.
- `logs`: the `awslogs` driver sends container output to CloudWatch Logs.
- `dynamodb` (gateway): the application reads and writes the `links` table.

Not needed, and not created: `ecs`, `ecs-agent` and `ecs-telemetry` (only the EC2 launch type uses them), `sts` (the task role credentials come from the local container credentials endpoint), `secretsmanager`, `ssm` and `ssmmessages`.

The interface endpoints have private DNS enabled, so the standard service host names resolve to their private addresses inside the VPC. That requires `enable_dns_support` and `enable_dns_hostnames` on the VPC.

Scenario E runs a one-off task with the service's task definition, subnets and security group and overrides the command with `python -m shortener.egress_check`. The task tries a TCP connection to `example.com:443` and a `GetItem` on the table. Result: `{"internet": "unreachable", "dynamodb": "ok"}`. DNS still resolves the public name, but the packet has no route out of the subnet, and the security group would drop it anyway.

![Log of the one-off egress check task](docs/img/07-egress-check.png)

![VPC endpoints](docs/img/02-endpoints.png)

![Private route table without a default route](docs/img/03-route-table.png)

## Deployment safety

`deploy.ps1 -Tag <tag>` builds the image, pushes it to ECR under an immutable tag, writes the tag to `infra/service/image.auto.tfvars`, shows the Terraform plan, asks for confirmation, applies it and polls the rollout until its `rolloutState` is `COMPLETED` or `FAILED`. It looks the deployment up by task definition, not by its position in the list: after a rollback the first deployment in the list is the restored one, and that one ends as `COMPLETED`. A release that was rolled back therefore ends with `Rollout FAILED` and exit code 1.

With 100% minimum healthy and 200% maximum, ECS starts the new tasks next to the old ones. A new task gets traffic only after the ALB health check (`GET /health` every 10 s, healthy after 2 successes) passes. The old tasks are deregistered with a 30 s deregistration delay and stopped. The service never drops below 2 healthy tasks.

The deployment circuit breaker counts tasks of the new deployment that fail to start or fail health checks. The threshold is 50% of the desired count, but at least 3, so 3 failures here. With `rollback = true`, ECS then marks the deployment `FAILED` and returns the service to the last completed revision.

- **Scenario B:** `v1` to `v2` in 181 s from `terraform apply` to `COMPLETED`. For 79 s both versions answered. `probe.py` sent 928 requests with 0 errors.
- **Scenario C:** with `fail_healthcheck=true` every new task answered `/health` with 500. ECS stopped each one after the 30 s grace period. After the third failure, 3 min 46 s into the deployment, the circuit breaker marked it `FAILED` and rolled back; the rollback was complete after 5 min 7 s. `probe.py` sent 608 requests with 0 errors, all answered by the two tasks that were already running. The rollback worked even though Terraform had already deregistered the previous revision: the tasks of the last completed deployment keep running on an `INACTIVE` revision. The restore with `fail_healthcheck=false` was an ordinary rolling update of 2 min 45 s.

After an automatic rollback, the Terraform state still points to the bad task definition revision while the service runs the previous one. The next `terraform apply` with the correct configuration brings them back in line.

![Rolling deploy seen by probe.py](docs/img/04-rolling-deploy.png)

![Service events with the circuit breaker rollback, from the repeat run](docs/img/05-circuit-breaker.png)

## Design decisions and trade-offs

| Decision | Why | Alternative and its cost |
|---|---|---|
| VPC endpoints instead of a NAT gateway | Tasks cannot reach anything outside the AWS services they need | A NAT gateway is simpler and cheaper here, but lets a container connect to any address |
| Task egress limited to the `vpce` group and two prefix lists | Least privilege on the network, not only in IAM | Allowing `0.0.0.0/0` on 443 works and restricts nothing |
| Two Terraform stacks | The image must exist before the service; the registry survives `destroy` of the service; no `-target` | One stack with `-target`: fewer folders, a fragile workflow |
| Immutable image tags | It is always clear what runs; a rollback is the previous tag | `latest`: nobody knows what is deployed |
| Rolling update 100/200 with the circuit breaker | Zero downtime and automatic rollback without extra services | Blue/green: more control, more moving parts |
| Scaling on requests per target | Predictable for a demo and a good fit for an I/O-bound API | CPU: simpler, but follows traffic less closely |
| `X86_64` | Builds natively on a typical Windows machine | `ARM64`: about 20% cheaper, but builds through emulation |
| DynamoDB | No database server; reached through a free gateway endpoint; shows the task role well | RDS: another network layer and an hourly cost |
| Storage interface with an in-memory variant | The container runs and is tested locally without AWS | DynamoDB Local: one more tool |

**NAT gateway compared with interface endpoints** in `eu-north-1`:

| Option | Per hour | Per GB processed |
|---|---|---|
| 3 interface endpoints in 2 Availability Zones | 6 × 0.0105 = 0.063 USD | 0.01 USD |
| 1 NAT gateway with its public IPv4 address | 0.046 + 0.005 = 0.051 USD | 0.046 USD |
| 2 NAT gateways, one per Availability Zone | 0.102 USD | 0.046 USD |

A single NAT gateway is about 0.012 USD per hour cheaper, but every gigabyte through it costs 0.036 USD more, so the endpoints win above about 0.33 GB per hour (roughly 240 GB per month). Against two NAT gateways, which a highly available setup needs, the endpoints are always cheaper. The gateway endpoints for S3 and DynamoDB are free either way. The deciding factor is not price: the endpoints remove the path to the internet.

## Deploy it yourself

Requirements: an AWS account, AWS CLI 2.32 or later (for `aws login`), Terraform 1.15 or later, Docker Desktop, PowerShell 7 and Python 3.13. The default region is `eu-north-1`. To limit who can reach the ALB, copy `infra/service/terraform.tfvars.example` to `infra/service/terraform.tfvars` and set `allowed_cidrs`. For another region, set `aws_region` in both stacks and pass `-Region` to the scripts.

```powershell
aws login --profile lab
$env:AWS_PROFILE = "lab"
terraform -chdir=infra/registry init
terraform -chdir=infra/registry apply
terraform -chdir=infra/service init
.\scripts\deploy.ps1 -Tag v1
```

`deploy.ps1` creates the whole service stack on the first run. If Terraform reports `No valid credential sources found`, add `credential_process = aws configure export-credentials --profile lab --format process` to a second profile and use that one.

Try it:

```powershell
$url = terraform -chdir=infra/service output -raw service_url
python scripts\probe.py --url "$url/health"
python scripts\load_test.py --url $url
.\scripts\egress-check.ps1
```

`probe.py` runs until Ctrl+C, so start it in a second terminal. `load_test.py` sends 25 requests per second for 10 minutes by default.

Run the tests locally:

```powershell
python -m pip install -r app/requirements-dev.txt
pytest app
```

## Cost

Hourly rates in `eu-north-1` (AWS Price List, December 2026):

| Item | USD per hour |
|---|---|
| Application Load Balancer | 0.024, plus 0.0076 per LCU-hour |
| 2 public IPv4 addresses for the ALB | 0.010 |
| 3 interface endpoints in 2 Availability Zones | 0.063 |
| 2 Fargate tasks with 0.25 vCPU and 0.5 GB | 0.027 |
| DynamoDB on demand, ECR storage, CloudWatch Logs | close to 0 at demo volume |
| **Total** | **about 0.124, or about 3 USD per day** |

Each extra task adds about 0.014 USD per hour. The ALB and the endpoints are billed for every started hour. The endpoints are half of the bill.

Actual cost of the project from Cost Explorer, before credits, read on 2026-12-23 (AWS still marks December as estimated):

| Day | What ran | USD |
|---|---|---|
| 2026-12-02 | Network and endpoints for 3 h 25 min, the service for the last 30 minutes | 0.29 |
| 2026-12-05 | Full stack for 59 minutes, scenario B | 0.12 |
| 2026-12-19 | Full stack for 1 h 51 min, scenarios A, C, D and E | 0.26 |
| 2026-11-29 to 2026-12-22 | Image storage in ECR | less than 0.01 |
| **Total** | | **0.67** |

The interface endpoints were 0.44 USD of that, about two thirds, because on the first day they ran for hours before the service did. For the ALB and the endpoints, the 59 minutes counted as one hour and the 1 h 51 min as two, so short sessions cost more than the hourly rate suggests. The 28-minute repeat run on 2026-12-23 is not in this data yet; at the rates above it is about 0.10 USD.

## Cleanup

```powershell
terraform -chdir=infra/service destroy
terraform -chdir=infra/registry destroy
.\scripts\verify-clean.ps1 -IncludeRegistry
```

Destroy the service stack at the end of every session; the registry stack costs only image storage and can stay. Deleting the ECS service and the interface endpoints takes a few minutes. `verify-clean.ps1` looks for resources with the project tag and checks the VPC, load balancers, VPC endpoints, ECS services and running tasks explicitly. Without `-IncludeRegistry` it skips ECR. AWS keeps returning the tags of some deleted resources for a while, so the script ignores ECS and EC2 ARNs in the tag search and relies on the explicit checks. The VPC check covers the rest of the network, because AWS does not delete a VPC that still has subnets, endpoints or security groups in it.

## Production gaps

- **HTTPS:** an ACM certificate and a 443 listener, with port 80 redirecting to it.
- **WAF** on the ALB.
- **Secrets:** the app has none today; credentials would go to Secrets Manager or SSM Parameter Store, which also needs their endpoints.
- **Alarms:** ALB 5xx and latency, unhealthy hosts, failed deployments.
- **Blue/green deployments** to test a release before it gets traffic and to switch back instantly.
- **Enhanced image scanning** with Amazon Inspector instead of basic scanning on push.
