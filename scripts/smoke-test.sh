#!/usr/bin/env bash
set -euo pipefail

DASHBOARD_API_URL="${DASHBOARD_API_URL:-http://localhost:8000}"
EDGE_URL="${EDGE_URL:-http://localhost:8002}"
UI_URL="${UI_URL:-https://localhost:8443}"
PROMETHEUS_URL="${PROMETHEUS_URL:-http://localhost:9090}"
GRAFANA_URL="${GRAFANA_URL:-http://localhost:3000}"
GRAFANA_ADMIN_USER="${GRAFANA_ADMIN_USER:-admin}"
GRAFANA_ADMIN_PASSWORD="${GRAFANA_ADMIN_PASSWORD:-admin}"

echo "Checking edge readiness"
curl -fsS "${EDGE_URL}/ready" >/dev/null

echo "Checking dashboard JSON metrics"
curl -fsS "${DASHBOARD_API_URL}/metrics" >/dev/null

echo "Checking Prometheus exposition"
curl -fsS "${DASHBOARD_API_URL}/metrics/prometheus" >/dev/null

echo "Checking events API"
curl -fsS "${DASHBOARD_API_URL}/events?limit=5" >/dev/null

echo "Checking UI"
curl -k -fsSI "${UI_URL}" >/dev/null

echo "Checking Prometheus"
curl -fsS "${PROMETHEUS_URL}/-/ready" >/dev/null
curl -fsS "${PROMETHEUS_URL}/api/v1/query?query=factory_vision_processed_events" | grep -q "factory_vision_processed_events"

echo "Checking Grafana"
curl -fsS "${GRAFANA_URL}/api/health" >/dev/null
curl -fsS -u "${GRAFANA_ADMIN_USER}:${GRAFANA_ADMIN_PASSWORD}" "${GRAFANA_URL}/api/search?query=Factory%20Vision%20Overview" | grep -q "Factory Vision Overview"

echo "Smoke test passed"
