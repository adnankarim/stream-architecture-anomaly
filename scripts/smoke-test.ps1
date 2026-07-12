$ErrorActionPreference = "Stop"

$DashboardApiUrl = if ($env:DASHBOARD_API_URL) { $env:DASHBOARD_API_URL } else { "http://localhost:8000" }
$EdgeUrl = if ($env:EDGE_URL) { $env:EDGE_URL } else { "http://localhost:8002" }
$UiUrl = if ($env:UI_URL) { $env:UI_URL } else { "https://localhost:8443" }
$PrometheusUrl = if ($env:PROMETHEUS_URL) { $env:PROMETHEUS_URL } else { "http://localhost:9090" }
$GrafanaUrl = if ($env:GRAFANA_URL) { $env:GRAFANA_URL } else { "http://localhost:3000" }
$GrafanaUser = if ($env:GRAFANA_ADMIN_USER) { $env:GRAFANA_ADMIN_USER } else { "admin" }
$GrafanaPassword = if ($env:GRAFANA_ADMIN_PASSWORD) { $env:GRAFANA_ADMIN_PASSWORD } else { "admin" }

function Assert-JsonEndpoint {
  param(
    [string]$Name,
    [string]$Url
  )
  Write-Host "Checking $Name -> $Url"
  $payload = Invoke-RestMethod -Uri $Url -TimeoutSec 15
  if ($null -eq $payload) {
    throw "$Name returned an empty payload"
  }
  return $payload
}

function Assert-HttpEndpoint {
  param(
    [string]$Name,
    [string]$Url,
    [switch]$InsecureTls,
    [switch]$Get
  )
  Write-Host "Checking $Name -> $Url"
  $args = if ($Get) { @("-fsS", $Url) } else { @("-fsSI", $Url) }
  if ($InsecureTls) {
    $args = @("-k") + $args
  }
  & curl.exe @args | Out-Null
  if ($LASTEXITCODE -ne 0) {
    throw "$Name failed"
  }
}

$ready = Assert-JsonEndpoint "edge readiness" "$EdgeUrl/ready"
if ($ready.ready -ne $true) {
  throw "edge is not ready"
}

$metrics = Assert-JsonEndpoint "dashboard metrics" "$DashboardApiUrl/metrics"
if ($null -eq $metrics.total_processed_events) {
  throw "metrics payload is missing total_processed_events"
}

Assert-HttpEndpoint "prometheus exposition" "$DashboardApiUrl/metrics/prometheus" -Get
Assert-JsonEndpoint "events API" "$DashboardApiUrl/events?limit=5" | Out-Null
Assert-HttpEndpoint "UI" $UiUrl -InsecureTls
Assert-HttpEndpoint "Prometheus" "$PrometheusUrl/-/ready" -Get
Write-Host "Checking Prometheus query -> factory_vision_processed_events"
$prometheusQuery = Invoke-RestMethod -Uri "$PrometheusUrl/api/v1/query?query=factory_vision_processed_events" -TimeoutSec 15
if ($prometheusQuery.status -ne "success" -or $prometheusQuery.data.result.Count -lt 1) {
  throw "Prometheus has no factory_vision_processed_events series"
}
Assert-HttpEndpoint "Grafana" "$GrafanaUrl/api/health" -Get
Write-Host "Checking Grafana dashboard provisioning"
$basicAuth = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("${GrafanaUser}:${GrafanaPassword}"))
$dashboards = Invoke-RestMethod -Uri "$GrafanaUrl/api/search?query=Factory%20Vision%20Overview" -Headers @{ Authorization = "Basic $basicAuth" } -TimeoutSec 15
if (!$dashboards -or $dashboards.Count -lt 1) {
  throw "Grafana dashboard was not provisioned"
}

Write-Host "Smoke test passed"
