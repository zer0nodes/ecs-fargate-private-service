[CmdletBinding()]
param(
    [string]$Tag = (git -C $PSScriptRoot rev-parse --short HEAD),
    [string]$Region = "eu-north-1"
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true

$root = Split-Path $PSScriptRoot -Parent
$registryStack = Join-Path $root "infra/registry"
$serviceStack = Join-Path $root "infra/service"

Write-Output "Deploying tag $Tag with AWS profile $($env:AWS_PROFILE ?? 'default')"

$repository = terraform -chdir="$registryStack" output -raw repository_url
$image = "${repository}:$Tag"

docker build --platform linux/amd64 --provenance=false --tag $image (Join-Path $root "app")

$dockerConfig = Join-Path ([IO.Path]::GetTempPath()) (New-Guid)
New-Item -ItemType Directory -Path $dockerConfig | Out-Null
try {
    $token = aws ecr get-login-password --region $Region
    $auth = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes("AWS:$token"))
    @{ auths = @{ $repository.Split("/")[0] = @{ auth = $auth } } } | ConvertTo-Json -Depth 3 | Set-Content -Path (Join-Path $dockerConfig "config.json")
    docker --config $dockerConfig push $image
}
finally {
    Remove-Item -Path $dockerConfig -Recurse -Force
}

Set-Content -Path (Join-Path $serviceStack "image.auto.tfvars") -Value "image_tag = `"$Tag`""

terraform -chdir="$serviceStack" plan "-out=deploy.tfplan"
if ((Read-Host "Apply this plan? Type yes") -ne "yes") {
    Write-Output "Deployment stopped before apply."
    exit 1
}

$started = Get-Date
terraform -chdir="$serviceStack" apply deploy.tfplan

$cluster = terraform -chdir="$serviceStack" output -raw cluster_name
$service = terraform -chdir="$serviceStack" output -raw service_name
$taskDefinition = terraform -chdir="$serviceStack" output -raw task_definition_arn
$state = ""
do {
    Start-Sleep -Seconds 10
    $previous = $state
    $state = aws ecs describe-services --cluster $cluster --services $service --region $Region --query "services[0].deployments[?taskDefinition=='$taskDefinition'].rolloutState | [0]" --output text
    if ($state -ne $previous) {
        Write-Output "$(Get-Date -Format HH:mm:ss) rolloutState $state"
    }
} while ($state -eq "IN_PROGRESS")

Write-Output "Rollout $state after $([int]((Get-Date) - $started).TotalSeconds) s"
if ($state -ne "COMPLETED") {
    exit 1
}
