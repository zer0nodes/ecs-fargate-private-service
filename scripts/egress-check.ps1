[CmdletBinding()]
param(
    [string]$Region = "eu-north-1"
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true

$serviceStack = Join-Path (Split-Path $PSScriptRoot -Parent) "infra/service"

Write-Output "Running egress check with AWS profile $($env:AWS_PROFILE ?? 'default')"

$cluster = terraform -chdir="$serviceStack" output -raw cluster_name
$taskDefinition = terraform -chdir="$serviceStack" output -raw task_definition_arn
$subnets = terraform -chdir="$serviceStack" output -json private_subnet_ids | ConvertFrom-Json
$securityGroup = terraform -chdir="$serviceStack" output -raw task_security_group_id
$logGroup = terraform -chdir="$serviceStack" output -raw log_group_name

$workDir = Join-Path ([IO.Path]::GetTempPath()) (New-Guid)
New-Item -ItemType Directory -Path $workDir | Out-Null
try {
    $network = Join-Path $workDir "network.json"
    $overrides = Join-Path $workDir "overrides.json"
    @{ awsvpcConfiguration = @{ subnets = @($subnets); securityGroups = @($securityGroup); assignPublicIp = "DISABLED" } } | ConvertTo-Json -Depth 3 | Set-Content -Path $network
    @{ containerOverrides = @(@{ name = "app"; command = @("python", "-m", "shortener.egress_check") }) } | ConvertTo-Json -Depth 4 | Set-Content -Path $overrides
    $run = aws ecs run-task --cluster $cluster --task-definition $taskDefinition --launch-type FARGATE --started-by egress-check --network-configuration "file://$network" --overrides "file://$overrides" --region $Region --output json | ConvertFrom-Json
}
finally {
    Remove-Item -Path $workDir -Recurse -Force
}

if ($run.failures) {
    throw "run-task failed: $($run.failures.reason -join ', ')"
}
$taskArn = $run.tasks[0].taskArn
$taskId = $taskArn.Split("/")[-1]
Write-Output "$(Get-Date -Format HH:mm:ss) task $taskId started, waiting for it to stop"

aws ecs wait tasks-stopped --cluster $cluster --tasks $taskArn --region $Region
$task = aws ecs describe-tasks --cluster $cluster --tasks $taskArn --region $Region --query "tasks[0]" --output json | ConvertFrom-Json
$exitCode = $task.containers[0].exitCode
Write-Output "$(Get-Date -Format HH:mm:ss) task $taskId stopped: $($task.stoppedReason), exit code $($exitCode ?? 'none')"

aws logs tail $logGroup --log-stream-names "ecs/app/$taskId" --format short --region $Region
exit ($exitCode ?? 1)
