[CmdletBinding()]
param(
    [string]$Region = "eu-north-1",
    [switch]$IncludeRegistry
)

$ErrorActionPreference = "Stop"

function Invoke-AwsQuery {
    param([string[]]$Arguments)
    $output = & aws @Arguments --region $Region --output json
    if ($LASTEXITCODE -ne 0) {
        throw "aws $($Arguments[0]) $($Arguments[1]) failed with exit code $LASTEXITCODE"
    }
    ($output -join "`n") | ConvertFrom-Json
}

function Find-Leftover {
    param([string]$Kind, [string[]]$Arguments)
    Invoke-AwsQuery $Arguments | ForEach-Object { "  {0,-16} {1}" -f $Kind, $_ }
}

Write-Output "Checking region $Region with AWS profile $($env:AWS_PROFILE ?? 'default')"

$findings = @(
    Find-Leftover "tagged resource" "resourcegroupstaggingapi", "get-resources",
        "--tag-filters", "Key=Project,Values=ecs-fargate-private-service",
        "--query", "ResourceTagMappingList[?!starts_with(ResourceARN,'arn:aws:ecr:') && !starts_with(ResourceARN,'arn:aws:ecs:') && !starts_with(ResourceARN,'arn:aws:ec2:')].ResourceARN"
    Find-Leftover "VPC" "ec2", "describe-vpcs",
        "--filters", "Name=tag:Project,Values=ecs-fargate-private-service",
        "--query", "Vpcs[].VpcId"
    Find-Leftover "load balancer" "elbv2", "describe-load-balancers",
        "--query", "LoadBalancers[].LoadBalancerArn"
    Find-Leftover "VPC endpoint" "ec2", "describe-vpc-endpoints",
        "--query", "VpcEndpoints[?State!='deleted'].VpcEndpointId"
    foreach ($cluster in Invoke-AwsQuery "ecs", "list-clusters", "--query", "clusterArns") {
        Find-Leftover "ECS service" "ecs", "list-services", "--cluster", $cluster,
            "--query", "serviceArns"
        Find-Leftover "ECS task" "ecs", "list-tasks", "--cluster", $cluster,
            "--desired-status", "RUNNING", "--query", "taskArns"
    }
    if ($IncludeRegistry) {
        Find-Leftover "ECR repository" "ecr", "describe-repositories",
            "--query", "repositories[].repositoryArn"
    }
)

if ($findings.Count -gt 0) {
    Write-Output "Found $($findings.Count) leftover resource(s):"
    $findings
    exit 1
}

Write-Output "Clean: nothing left in $Region."
