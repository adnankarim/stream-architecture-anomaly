# Factory Vision Anomaly Monitoring

Local Docker Compose implementation of a Jetson-to-cloud anomaly monitoring pipeline. The system simulates an edge device, runs YOLO inference through a DeepSparse-compatible ONNX model, emits cloud anomaly events, persists events and snapshots, exposes health/metrics, and provides a Next.js monitoring UI.

Domain adaptation note: this implementation uses a vehicle-oriented video/model as a stand-in for an industrial anomaly detector. YOLO `car` and `truck` detections are treated as anomaly classes, and the YOLO confidence is treated as anomaly confidence. The architecture, event contracts, queueing, persistence, UI, metrics, and edge buffering are directly reusable for textile inspection. To run against textile defects, replace `VIDEO_SOURCE`, `YOLO_MODEL`, and `DETECT_CLASSES` with a textile defect dataset/model.

## End-to-End System Design

```mermaid
flowchart LR
  browser["Operator browser"]
  caddy["Caddy TLS proxy<br/>https://localhost:8443"]
  ui["Next.js / React UI<br/>live feed, alerts, health, settings"]

  subgraph edge["Jetson simulation"]
    video["Video source<br/>./video/videoplayback.mp4"]
    yolo["yolo-edge<br/>DeepSparse + YOLOv8 ONNX<br/>classes: car, truck"]
    sqlite["SQLite outbox<br/>events, ACKs, config"]
    hls["MJPEG default<br/>HLS optional"]
  end

  subgraph ingest["Cloud ingestion"]
    mqtt["Mosquitto MQTT<br/>edge events, health, telemetry"]
    bridge["mqtt-bridge<br/>schema and class validation"]
    nats["NATS JetStream<br/>durable queue and backlog"]
    worker["consumer-worker<br/>durable consumers"]
  end

  subgraph storage["Persistence"]
    pg["Postgres<br/>event, health, telemetry metadata"]
    upload["upload-api"]
    minio["MinIO<br/>event snapshots"]
  end

  subgraph observe["Observability"]
    api["dashboard-api<br/>/events /health /metrics"]
    prom["Prometheus<br/>/metrics/prometheus"]
    graf["Grafana<br/>provisioned dashboard"]
  end

  video --> yolo
  yolo --> sqlite
  yolo --> hls
  yolo -- event snapshots --> upload --> minio
  yolo -- events, health, telemetry --> mqtt --> bridge --> nats --> worker --> pg
  worker -- ACKs --> mqtt --> yolo
  pg --> api
  api --> prom --> graf
  browser --> caddy --> ui
  ui -- JSON/SSE --> api
  ui -- snapshots --> upload
  ui -- video stream --> yolo
```

![Factory Vision system architecture](arch/f254e5ab-22a6-44dc-b579-299910177280.png)

The main design idea is to keep video and metadata separate. Video stays on the edge streaming path, selected event frames go to object storage, and small metadata messages go through MQTT and JetStream into Postgres.

## Quick Start

```powershell
docker compose up --build
```

If your Docker install uses the classic binary:

```powershell
docker-compose up -d --build
```

Open:

- UI: `https://localhost:8443`
- Dashboard API: `http://localhost:8000`
- JSON metrics: `http://localhost:8000/metrics`
- Prometheus metrics: `http://localhost:8000/metrics/prometheus`
- Prometheus: `http://localhost:9090`
- Grafana: `http://localhost:3000` with `admin/admin` unless `GRAFANA_ADMIN_PASSWORD` is set
- Grafana dashboard: `http://localhost:3000/d/factory-vision-overview/factory-vision-overview`
- Edge MJPEG stream: `http://localhost:8002/stream.mjpg`
- Edge HLS playlist: `http://localhost:8002/hls/stream.m3u8`

For a fully clean local run:

```powershell
docker compose down -v
docker compose up --build
```

`db-init` recreates Postgres tables on startup. `EDGE_CLEAN_START=true` clears the edge SQLite outbox, saved frames, and HLS working files so the system starts from a known state.

## System Capabilities

| Capability | Implementation |
| --- | --- |
| Run locally with Docker Compose | `docker-compose.yml` starts edge, UI, MQTT, NATS JetStream, worker, Postgres, MinIO, APIs, Prometheus, Grafana, and Caddy. |
| Queue/consumer service | `mqtt-bridge` validates MQTT messages and publishes to NATS JetStream. `consumer-worker` uses durable consumers and persists to Postgres. |
| Event type: new anomaly class detected | `NEW_ANOMALY_CLASS_DETECTED` is emitted once when the clean edge state first observes `car` or `truck`. |
| Event type: confidence threshold exceeded | `THRESHOLD_EXCEEDED` is emitted when anomaly confidence is at or above `CONFIDENCE_THRESHOLD`. |
| Upload frame for retraining | Event snapshots are uploaded through `upload-api` to MinIO; Postgres stores the `s3://frames/...` URI. |
| Metrics/health endpoint | `dashboard-api` exposes `/metrics`, `/metrics/prometheus`, `/health`, `/devices/health`, `/devices/{id}/telemetry`, and `/time`. |
| Total processed events | `/metrics` returns `processed_events` and Prometheus exposes `factory_vision_processed_events`. |
| Current queue backlog | `/metrics` reads JetStream consumer pending and ack-pending counts. |
| Event distribution by type | `/metrics` returns `event_distribution_by_type`; Prometheus exposes `factory_vision_events_by_type`. |
| Jetson simulation | `yolo-edge` reads video sequentially, runs DeepSparse YOLOv8 ONNX inference, streams annotated frames, and publishes telemetry. |
| Live camera feed | UI shows MJPEG by default. HLS is produced by the edge and can be tested with `https://localhost:8443?video=hls` in browsers with native HLS support. |
| Anomaly result per processed frame | The system uses real YOLO detections as anomaly results for `car` and `truck`; no fake filler rows are seeded in the UI. |
| Visual alert above threshold | UI highlights threshold events and shows recent alerts/events from the persisted API. |
| Cloud ingestion/health panel | UI Health tab displays API status, cloud metrics, heartbeat, telemetry, HLS health, and sync state. |
| Local disk vs MQTT reasoning | Covered in "Local Disk vs MQTT". |
| Production considerations | Covered in "How To Move This To Production". |

## Event Flow

The edge emits two event types from the same anomaly contract.

`NEW_ANOMALY_CLASS_DETECTED`

- Trigger: first observed clean-start anomaly class, currently `car` or `truck`.
- Why: captures a representative frame for review and future retraining.
- Frequency: once per class per clean edge database lifecycle.

`THRESHOLD_EXCEEDED`

- Trigger: `confidence >= CONFIDENCE_THRESHOLD`.
- Why: alarm path for high-confidence anomalies.
- Frequency: cooldown-limited per class with `event_cooldown_seconds`.

Example payload:

```json
{
  "event_id": "EVT-1234ABCD",
  "idempotency_key": "edge-cam-001:edge-cam-001-123:truck:THRESHOLD_EXCEEDED",
  "event_type": "THRESHOLD_EXCEEDED",
  "site_id": "site-001",
  "line_id": "line-001",
  "device_id": "edge-cam-001",
  "frame_id": "edge-cam-001-123",
  "detected_class": "truck",
  "confidence": 0.82,
  "threshold": 0.45,
  "bbox": [100, 120, 360, 320],
  "image_uri": "s3://frames/edge-cam-001/EVT-1234ABCD/edge-cam-001-123.jpg",
  "model_version": "/app/models/yolov8n-opset19.onnx",
  "timestamp": "2026-07-11T12:00:00.000Z"
}
```

## Why This Architecture

### Queue choice: NATS JetStream

I chose NATS JetStream because it is lightweight enough for a local Docker Compose deployment but still gives durable streams, replay, acknowledgements, durable consumers, and backlog visibility. That makes it a better fit than in-memory queues or MQTT alone for the cloud side.

Why not RabbitMQ: RabbitMQ is mature and has a good management UI, but it is heavier for this system and the routing needs are simple.

Why not Redis Streams: Redis Streams would be simple, but operational semantics around replay, retention, and consumer observability are less explicit for this use case.

Why not LocalStack/SQS: SQS would be reasonable if production were definitely AWS, but this repository intentionally stays cloud-free and locally runnable.

### MQTT at the edge

MQTT is used for edge-to-cloud transport, retained config, health, telemetry, and ACK messages. It fits industrial device communication well: small messages, topic hierarchy, retained config, low overhead, and broad device support.

MQTT is not the final cloud durability boundary. The bridge forwards validated MQTT payloads into JetStream so database writes can lag, retry, or replay without relying only on broker delivery.

### Local disk vs MQTT

I would use a hybrid approach: local disk first, MQTT for transport.

Local disk is the edge source of truth. The edge writes event metadata to SQLite and saves frames before upload or MQTT publish. This protects data during network loss, broker restart, cloud outage, or power interruption. It also enables idempotent retry and ACK reconciliation.

MQTT is the live transport. It gives real-time visibility and remote configuration. MQTT-only would be simpler but could lose data if the device cannot publish at the moment an anomaly happens. Disk-only would preserve data but would make live cloud monitoring and alerting much harder. The hybrid adds more state management, but it is the safer production direction for edge devices.

### Persistence choices

Postgres stores metadata because events, health, telemetry, ACKs, and config are relational and queryable. MinIO stores snapshots because binary frames should not bloat Postgres. SQLite stores the edge outbox because it is embedded, durable, and easy to inspect on-device.

Why not store images in Postgres: it would simplify dependencies but make backups, retention, and query performance worse as frame volume grows.

Why not file-only cloud storage: object storage alone would not answer event filtering, metrics, health history, or dashboard queries well.

### Streaming choice

The edge exposes both MJPEG and HLS. The UI defaults to MJPEG because it works in all common browsers without extra client libraries and is easy to debug. HLS is generated for a production-style segmented stream path and is available at `/hls/stream.m3u8`; the UI can use it via `?video=hls` in browsers with native HLS support.

Why not WebSockets for video: WebSockets are useful for metadata, but video over MJPEG/HLS is simpler to inspect, cache, and keep separate from event messages.

### UI choice: Next.js / React

The UI is a real operational monitoring surface, not a landing page. Next.js gives a production build, a single browser-facing origin, and clean rewrites to the backend services. React keeps the live tabs, filters, settings, and polling/SSE state manageable.

### Observability choice: Prometheus and Grafana

`/metrics` is human/UI-oriented JSON. `/metrics/prometheus` exposes scrape-friendly time series for processed events, backlog, event distribution, device reporting, and JetStream consumer state. Grafana is included as an observability companion with a provisioned dashboard.

Prometheus does not replace the app UI. The UI is for operators watching current video/events; Prometheus/Grafana are for trends, alerting, and service health.

## Metrics and Health API

`GET /metrics` returns:

```json
{
  "status": "ok",
  "processed_events": 12,
  "current_queue_backlog": 0,
  "event_distribution_by_type": {
    "NEW_ANOMALY_CLASS_DETECTED": 2,
    "THRESHOLD_EXCEEDED": 10
  },
  "event_distribution_by_class": {
    "car": 4,
    "truck": 8
  },
  "devices_reporting": 1,
  "latest_event": {
    "event_type": "THRESHOLD_EXCEEDED",
    "detected_class": "truck",
    "confidence": 0.82
  }
}
```

Useful Prometheus queries:

```promql
factory_vision_processed_events
factory_vision_queue_backlog
factory_vision_events_by_type
factory_vision_events_by_class
factory_vision_jetstream_consumer_pending
```

## Service Boundaries and Code Quality

The services are intentionally small:

- `yolo-edge`: video capture, inference, local outbox, snapshot creation, MQTT publish, MJPEG/HLS streaming.
- `upload-api`: snapshot upload/read API backed by MinIO.
- `mqtt-bridge`: MQTT validation and JetStream publication.
- `consumer-worker`: durable queue consumption, Postgres writes, MQTT ACKs.
- `dashboard-api`: events, health, telemetry, config, metrics.
- `factory-vision-ui`: Next.js/React browser UI and service rewrites.

Shared backend contracts live in `backend/contracts.py`, which keeps allowed anomaly classes and event types consistent across validation, dashboard config, and tests. The test suite covers event validation, config normalization, metrics rendering, token helpers, and snapshot URL handling.

## Security Notes

Current hardening:

- Caddy serves the browser-facing path over local TLS at `https://localhost:8443`.
- Caddy sets HSTS, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, and `Permissions-Policy`.
- CORS defaults allow only local UI origins.
- Event ingestion validates required fields, event types, anomaly classes, confidence/threshold values, and bbox shape.
- Runtime config is limited to `car` and `truck`.
- Config writes can require `DASHBOARD_API_TOKEN`.
- Snapshot uploads can require `UPLOAD_API_TOKEN`.
- Snapshot object path segments are sanitized before writing to object storage.
- `npm audit --omit=dev` reports 0 vulnerabilities after the PostCSS override.

Current local limitations:

- MQTT, Postgres, MinIO, and Grafana use local development credentials.
- API token enforcement is optional so the local stack runs without extra setup.
- MQTT is not using per-device certificates.
- Config updates are retained MQTT messages but are not signed.

Production changes I would add:

- mTLS or per-device credentials for MQTT and edge API calls.
- Signed configuration updates and model manifests.
- Secret manager or Docker/Kubernetes secrets instead of Compose literals.
- Private object storage or short-lived signed URLs for frames.
- Network segmentation between edge ingress, queue, database, object storage, and UI.
- Audit logs for config changes, model updates, replay, and operator actions.
- Image scanning, dependency scanning, pinned base images, and SBOM generation.

## How To Move This To Production

The production path has four main workstreams: model/domain readiness, Jetson reliability, AWS cloud migration, and security/operations.

First, replace the vehicle proxy with a textile defect model trained and calibrated on representative circular-knitting data. Use class-specific thresholds, per-machine validation, drift monitoring, and retraining workflows based on the `NEW_ANOMALY_CLASS_DETECTED` snapshot path.

Second, harden the edge runtime on real Jetson Orin hardware. Benchmark throughput, thermals, frame drops, camera failures, disk pressure, restarts, and offline periods. Enforce time synchronization through NTP or chrony and surface clock drift as a health alert.

Third, move the local cloud services to AWS while keeping the same contracts:

| Local service | AWS production target | Why |
| --- | --- | --- |
| Mosquitto MQTT | AWS IoT Core | Managed MQTT, per-device certificates, policies, fleet provisioning, and rules engine. |
| NATS JetStream | Amazon SQS or Kinesis | SQS is simple for durable event processing; Kinesis is better if multiple consumers need ordered stream analytics. |
| consumer-worker | ECS Fargate, EKS, or Lambda | Fargate is a good first step for long-running consumers with Docker parity. Lambda fits bursty serverless event handling. |
| Postgres | Amazon RDS PostgreSQL | Managed backups, replication, monitoring, patching, and predictable relational queries. |
| MinIO | Amazon S3 | Durable object storage for anomaly frames and retraining datasets. |
| dashboard-api / upload-api | ECS Fargate behind ALB or API Gateway | Keeps the existing container model while adding managed routing, TLS, and scaling. |
| Next.js UI | S3 + CloudFront or ECS Fargate | Static export/CloudFront is cheapest if the UI is static; Fargate works if Next server features are required. |
| Prometheus/Grafana | Amazon Managed Prometheus + Managed Grafana or self-hosted Grafana | Managed observability reduces operational burden. |
| Compose secrets | AWS Secrets Manager / SSM Parameter Store | Central secret rotation and audited access. |

Fourth, add production reliability patterns around the AWS path. Use SQS/Kinesis dead-letter queues, retry budgets, idempotency keys, schema versioning, replay tooling, database migrations, structured logs, OpenTelemetry traces, and alerts for missed heartbeats, queue backlog, upload failures, high anomaly rate, and no-event conditions.

Fifth, move from local credentials to production security and deployment controls: mTLS or AWS IoT certificates per Jetson, signed config/model updates, private S3 objects or short-lived signed URLs, VPC network segmentation, container image scanning, SBOMs, and CI/CD with integration and load tests.

The recommended migration sequence:

1. Containerize and deploy the existing APIs/workers to ECS Fargate with RDS PostgreSQL and S3.
2. Replace local MQTT with AWS IoT Core using per-device certificates.
3. Replace JetStream with SQS first for simplicity; move to Kinesis later only if ordered stream analytics or multiple independent consumers become important.
4. Add CloudWatch logs/metrics, managed Prometheus/Grafana dashboards, and alarms for backlog, heartbeats, upload errors, and event spikes.
5. Add OTA model/config delivery with signed artifacts and a controlled rollout strategy by site, line, and device.
6. Run a pilot on a small number of Jetsons, compare cloud events with operator ground truth, tune thresholds, then scale fleet onboarding.

## Verification

The stack was built and smoke-tested locally:

```powershell
docker-compose up -d --build
powershell -ExecutionPolicy Bypass -File .\scripts\smoke-test.ps1
```

Smoke test coverage:

- Edge readiness at `/ready`.
- Dashboard JSON metrics at `/metrics`.
- Prometheus exposition at `/metrics/prometheus`.
- Prometheus query for `factory_vision_processed_events`.
- Events API at `/events`.
- TLS UI endpoint at `https://localhost:8443`.
- Prometheus readiness.
- Grafana health and dashboard provisioning.

Additional local checks:

```powershell
npm ci
npm run build
npm audit --omit=dev --audit-level=moderate
docker compose config --quiet
```

CI is configured in `.github/workflows/ci.yml` for Python syntax checks, backend contract tests, Next.js build, and Docker Compose config validation.

## Key Configuration

```yaml
YOLO_MODEL: /app/models/yolov8n-opset19.onnx
CONFIDENCE_THRESHOLD: 0.45
DETECTION_MIN_CONFIDENCE: 0.25
DETECT_CLASSES: car,truck
INFER_EVERY_N: 6
STREAM_FPS: 10
EDGE_CLEAN_START: "true"
```

Runtime config can be pushed through the dashboard API:

```powershell
Invoke-RestMethod -Method Post `
  -Uri http://localhost:8000/devices/edge-cam-001/config `
  -ContentType application/json `
  -Body '{"confidence_threshold":0.5,"detect_classes":["car","truck"],"infer_every_n":6,"stream_fps":10,"event_cooldown_seconds":5}'
```

## Repository Map

```text
backend/
  contracts.py          # shared anomaly/event contracts
  dashboard_api.py      # events, health, telemetry, config, metrics
  mqtt_bridge.py        # MQTT validation and JetStream publishing
  consumer_worker.py    # durable consumers and Postgres persistence
  upload_api.py         # snapshot upload/read API backed by MinIO
  db_init.py            # local schema reset
edge-yolo/
  server.py             # DeepSparse inference, stream, outbox, event creation
app/
  layout.jsx            # Next.js root layout
  page.jsx              # React app entry
  config.json/route.js  # runtime UI config endpoint
src/
  App.jsx               # client-side monitoring UI
monitoring/
  prometheus.yml
  grafana/
scripts/
  smoke-test.ps1
  smoke-test.sh
tests/
  test_backend_contracts.py
docker-compose.yml
next.config.mjs
models/
  yolov8n-opset19.onnx
video/
  videoplayback.mp4
```

## Final Assessment

This system implements a complete local edge-to-cloud architecture: two event types, queue/consumer processing, persistence, health/metrics, live stream, monitoring UI, local disk buffering, MQTT transport, and production migration guidance.

The only domain-specific adaptation is the anomaly class source. `car` and `truck` are used as anomaly stand-ins instead of textile defect classes, while the core system remains ready for a textile model and dataset swap.
#
#   s t r e a m - a r c h i t e c t u r e - a n o m a l y  
 