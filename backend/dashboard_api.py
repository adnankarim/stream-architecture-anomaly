from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone

import asyncpg
import nats
import paho.mqtt.client as mqtt
import uvicorn
from fastapi import Body, Depends, Header, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, StreamingResponse
from nats.js.errors import NotFoundError

from common import CORS_ORIGINS, EVENT_STREAM, HEALTH_STREAM, MQTT_HOST, MQTT_PORT, NATS_URL, POSTGRES_DSN, TELEMETRY_STREAM, public_image_url, utc_now_iso
from contracts import normalize_detect_classes


app = FastAPI(title="Factory Vision Dashboard API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

pool: asyncpg.Pool | None = None
mqtt_client: mqtt.Client | None = None
DASHBOARD_API_TOKEN = os.getenv("DASHBOARD_API_TOKEN", "")


@app.on_event("startup")
async def startup() -> None:
    global pool, mqtt_client
    last_error: Exception | None = None
    for _ in range(60):
        try:
            pool = await asyncpg.create_pool(POSTGRES_DSN, min_size=1, max_size=5)
            break
        except Exception as exc:  # pragma: no cover - startup race
            last_error = exc
            await asyncio.sleep(1)
    else:
        raise RuntimeError(f"Postgres did not become ready: {last_error}")

    mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="dashboard-api-config")
    mqtt_client.loop_start()
    for _ in range(20):
        try:
            mqtt_client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except Exception:
            await asyncio.sleep(1)


@app.on_event("shutdown")
async def shutdown() -> None:
    if pool:
        await pool.close()
    if mqtt_client:
        mqtt_client.loop_stop()
        mqtt_client.disconnect()


def row_to_event(row: asyncpg.Record) -> dict:
    event_ts: datetime = row["event_ts"]
    image_uri = row["image_uri"]
    bbox = decode_json(row["bbox"], [])
    return {
        "id": row["event_id"],
        "event_id": row["event_id"],
        "time": event_ts.astimezone(timezone.utc).strftime("%H:%M:%S"),
        "timestamp": event_ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        "device": row["device_id"],
        "device_id": row["device_id"],
        "cls": row["detected_class"],
        "class": row["detected_class"],
        "confidence": float(row["confidence"]),
        "severity": "high" if row["confidence"] >= 0.92 else "medium",
        "status": row["status"].lower(),
        "bbox": bbox,
        "image_uri": image_uri,
        "image": public_image_url(image_uri),
        "model_version": row["model_version"],
        "event_type": row["event_type"],
    }


def decode_json(value, fallback):
    if value is None:
        return fallback
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return fallback
    return value


def row_to_health(row: asyncpg.Record | None) -> dict:
    if row is None:
        return {
            "device_id": "edge-cam-001",
            "status": "starting",
            "data_available": False,
            "fps": 0.0,
            "detections": 0,
            "unsynced_events": 0,
            "time_sync_status": "unknown",
            "clock_utc": utc_now_iso(),
        }
    raw_payload = decode_json(row["raw_payload"], {})
    return {
        "device_id": row["device_id"],
        "site_id": row["site_id"],
        "line_id": row["line_id"],
        "status": row["status"],
        "fps": float(row["fps"] or 0),
        "detections": row["detections"] or 0,
        "cpu_temp": row["cpu_temp"],
        "gpu_temp": row["gpu_temp"],
        "disk_free_gb": row["disk_free_gb"],
        "unsynced_events": row["unsynced_events"] or 0,
        "backend": row["backend"],
        "model": row["model"],
        "source": raw_payload.get("source"),
        "threshold": raw_payload.get("threshold"),
        "mqtt_status": raw_payload.get("mqtt_status"),
        "upload_url": raw_payload.get("upload_url"),
        "config": raw_payload.get("config"),
        "data_available": True,
        "detect_classes": decode_json(row["detect_classes"], []),
        "time_sync_status": row["time_sync_status"],
        "clock_utc": row["clock_utc"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        if row["clock_utc"]
        else utc_now_iso(),
        "last_heartbeat": row["heartbeat_ts"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def row_to_telemetry(row: asyncpg.Record) -> dict:
    telemetry_ts: datetime = row["telemetry_ts"]
    return {
        "device_id": row["device_id"],
        "site_id": row["site_id"],
        "line_id": row["line_id"],
        "fps": float(row["fps"] or 0),
        "detections": row["detections"] or 0,
        "disk_free_gb": row["disk_free_gb"],
        "unsynced_events": row["unsynced_events"] or 0,
        "mqtt_status": row["mqtt_status"],
        "sync_queue_depth": row["sync_queue_depth"] or 0,
        "stream_fps": row["stream_fps"],
        "infer_every_n": row["infer_every_n"],
        "confidence_threshold": row["confidence_threshold"],
        "detect_classes": decode_json(row["detect_classes"], []),
        "time_sync_status": row["time_sync_status"],
        "timestamp": telemetry_ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def config_topic(site_id: str, line_id: str, device_id: str) -> str:
    return f"factory/{site_id}/line/{line_id}/device/{device_id}/config"


def normalize_config(payload: dict) -> dict:
    config: dict = {}
    if "enabled" in payload:
        config["enabled"] = bool(payload["enabled"])
    if "confidence_threshold" in payload:
        config["confidence_threshold"] = min(0.99, max(0.01, float(payload["confidence_threshold"])))
    if "nms_threshold" in payload:
        config["nms_threshold"] = min(0.99, max(0.01, float(payload["nms_threshold"])))
    if "detect_classes" in payload:
        allowed = normalize_detect_classes(payload["detect_classes"])
        if not allowed:
            raise HTTPException(status_code=400, detail="detect_classes must include car or truck")
        config["detect_classes"] = allowed
    if "infer_every_n" in payload:
        config["infer_every_n"] = min(120, max(1, int(payload["infer_every_n"])))
    if "stream_fps" in payload:
        config["stream_fps"] = min(30, max(1, int(payload["stream_fps"])))
    if "event_cooldown_seconds" in payload:
        config["event_cooldown_seconds"] = min(300.0, max(0.0, float(payload["event_cooldown_seconds"])))
    return config


def ensure_mqtt_connected() -> mqtt.Client:
    if mqtt_client is None:
        raise HTTPException(status_code=503, detail="MQTT client is not initialized")
    if not mqtt_client.is_connected():
        mqtt_client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
    return mqtt_client


def require_dashboard_write_token(x_api_token: str | None = Header(default=None)) -> None:
    if DASHBOARD_API_TOKEN and x_api_token != DASHBOARD_API_TOKEN:
        raise HTTPException(status_code=401, detail="invalid or missing API token")


async def jetstream_backlog() -> dict:
    consumers = [
        (EVENT_STREAM, "postgres-events"),
        (HEALTH_STREAM, "postgres-health"),
        (TELEMETRY_STREAM, "postgres-telemetry"),
    ]
    nc = None
    details = []
    total_pending = 0
    try:
        nc = await nats.connect(NATS_URL, connect_timeout=1)
        js = nc.jetstream()
        for stream, durable in consumers:
            try:
                info = await js.consumer_info(stream, durable)
                pending = int(getattr(info, "num_pending", 0) or 0)
                ack_pending = int(getattr(info, "num_ack_pending", 0) or 0)
                redelivered = int(getattr(info, "num_redelivered", 0) or 0)
                total_pending += pending + ack_pending
                details.append(
                    {
                        "stream": stream,
                        "consumer": durable,
                        "pending": pending,
                        "ack_pending": ack_pending,
                        "redelivered": redelivered,
                        "status": "online",
                    }
                )
            except NotFoundError:
                details.append(
                    {
                        "stream": stream,
                        "consumer": durable,
                        "pending": None,
                        "ack_pending": None,
                        "redelivered": None,
                        "status": "not_found",
                    }
                )
        return {"status": "online", "total": total_pending, "consumers": details}
    except Exception as exc:
        return {"status": "unavailable", "total": None, "error": str(exc), "consumers": details}
    finally:
        if nc is not None:
            await nc.close()


def records_to_count_map(rows: list[asyncpg.Record], key: str = "bucket") -> dict:
    return {str(row[key] or "unknown"): int(row["total"] or 0) for row in rows}


async def collect_metrics() -> dict:
    assert pool is not None
    total_events, by_type, by_class, by_status, latest, device_count, latest_heartbeat = await asyncio.gather(
        pool.fetchval("SELECT COUNT(*) FROM events"),
        pool.fetch("SELECT event_type AS bucket, COUNT(*) AS total FROM events GROUP BY event_type ORDER BY event_type"),
        pool.fetch("SELECT detected_class AS bucket, COUNT(*) AS total FROM events GROUP BY detected_class ORDER BY detected_class"),
        pool.fetch("SELECT status AS bucket, COUNT(*) AS total FROM events GROUP BY status ORDER BY status"),
        pool.fetchrow("SELECT event_id, event_type, detected_class, confidence, event_ts FROM events ORDER BY event_ts DESC, received_at DESC LIMIT 1"),
        pool.fetchval("SELECT COUNT(*) FROM device_health"),
        pool.fetchval("SELECT MAX(heartbeat_ts) FROM device_health"),
    )
    backlog = await jetstream_backlog()
    latest_payload = None
    if latest:
        event_ts: datetime = latest["event_ts"]
        latest_payload = {
            "event_id": latest["event_id"],
            "event_type": latest["event_type"],
            "detected_class": latest["detected_class"],
            "confidence": float(latest["confidence"]),
            "timestamp": event_ts.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
    return {
        "status": "ok",
        "time_utc": utc_now_iso(),
        "processed_events": int(total_events or 0),
        "total_processed_events": int(total_events or 0),
        "current_queue_backlog": backlog["total"],
        "queue_backlog": backlog,
        "event_distribution_by_type": records_to_count_map(by_type),
        "event_distribution_by_class": records_to_count_map(by_class),
        "event_status_distribution": records_to_count_map(by_status),
        "latest_event": latest_payload,
        "devices_reporting": int(device_count or 0),
        "latest_heartbeat": latest_heartbeat.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        if latest_heartbeat
        else None,
        "data_available": bool((total_events or 0) or (device_count or 0)),
    }


def prometheus_label(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def metric_value(value) -> float:
    if value is None:
        return 0.0
    return float(value)


def render_prometheus_metrics(payload: dict) -> str:
    lines = [
        "# HELP factory_vision_processed_events Total events persisted by the cloud consumer.",
        "# TYPE factory_vision_processed_events counter",
        f"factory_vision_processed_events {metric_value(payload.get('processed_events'))}",
        "# HELP factory_vision_queue_backlog Current JetStream consumer backlog.",
        "# TYPE factory_vision_queue_backlog gauge",
        f"factory_vision_queue_backlog {metric_value(payload.get('current_queue_backlog'))}",
        "# HELP factory_vision_devices_reporting Devices with health records.",
        "# TYPE factory_vision_devices_reporting gauge",
        f"factory_vision_devices_reporting {metric_value(payload.get('devices_reporting'))}",
        "# HELP factory_vision_data_available Whether events or device health have been observed.",
        "# TYPE factory_vision_data_available gauge",
        f"factory_vision_data_available {1 if payload.get('data_available') else 0}",
        "# HELP factory_vision_events_by_type Events grouped by assignment event type.",
        "# TYPE factory_vision_events_by_type gauge",
    ]
    for event_type, total in payload.get("event_distribution_by_type", {}).items():
        lines.append(
            f'factory_vision_events_by_type{{event_type="{prometheus_label(event_type)}"}} {metric_value(total)}'
        )

    lines.extend(
        [
            "# HELP factory_vision_events_by_class Events grouped by anomaly class.",
            "# TYPE factory_vision_events_by_class gauge",
        ]
    )
    for detected_class, total in payload.get("event_distribution_by_class", {}).items():
        lines.append(
            f'factory_vision_events_by_class{{detected_class="{prometheus_label(detected_class)}"}} {metric_value(total)}'
        )

    lines.extend(
        [
            "# HELP factory_vision_events_by_status Events grouped by cloud status.",
            "# TYPE factory_vision_events_by_status gauge",
        ]
    )
    for status, total in payload.get("event_status_distribution", {}).items():
        lines.append(
            f'factory_vision_events_by_status{{status="{prometheus_label(status)}"}} {metric_value(total)}'
        )

    lines.extend(
        [
            "# HELP factory_vision_jetstream_consumer_pending Pending messages by JetStream consumer.",
            "# TYPE factory_vision_jetstream_consumer_pending gauge",
            "# HELP factory_vision_jetstream_consumer_ack_pending Ack-pending messages by JetStream consumer.",
            "# TYPE factory_vision_jetstream_consumer_ack_pending gauge",
        ]
    )
    for consumer in payload.get("queue_backlog", {}).get("consumers", []):
        stream = prometheus_label(consumer.get("stream", "unknown"))
        durable = prometheus_label(consumer.get("consumer", "unknown"))
        labels = f'stream="{stream}",consumer="{durable}"'
        lines.append(f"factory_vision_jetstream_consumer_pending{{{labels}}} {metric_value(consumer.get('pending'))}")
        lines.append(
            f"factory_vision_jetstream_consumer_ack_pending{{{labels}}} {metric_value(consumer.get('ack_pending'))}"
        )
    return "\n".join(lines) + "\n"


@app.get("/metrics")
async def metrics() -> dict:
    return await collect_metrics()


@app.get("/metrics/prometheus", response_class=PlainTextResponse)
async def prometheus_metrics() -> PlainTextResponse:
    payload = await collect_metrics()
    return PlainTextResponse(render_prometheus_metrics(payload), media_type="text/plain; version=0.0.4")


@app.get("/events")
async def events(limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    assert pool is not None
    rows = await pool.fetch(
        "SELECT * FROM events ORDER BY event_ts DESC, received_at DESC LIMIT $1",
        limit,
    )
    return [row_to_event(row) for row in rows]


@app.get("/events/stream")
async def event_stream() -> StreamingResponse:
    async def generate():
        last_seen: str | None = None
        while True:
            assert pool is not None
            rows = await pool.fetch(
                "SELECT * FROM events ORDER BY event_ts DESC, received_at DESC LIMIT 1"
            )
            if rows:
                event = row_to_event(rows[0])
                if event["event_id"] != last_seen:
                    last_seen = event["event_id"]
                    yield f"event: anomaly\ndata: {json.dumps(event)}\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(generate(), media_type="text/event-stream")


@app.websocket("/ws/events")
async def websocket_events(websocket: WebSocket) -> None:
    await websocket.accept()
    last_seen: str | None = None
    try:
        while True:
            assert pool is not None
            rows = await pool.fetch(
                "SELECT * FROM events ORDER BY event_ts DESC, received_at DESC LIMIT 1"
            )
            if rows:
                event = row_to_event(rows[0])
                if event["event_id"] != last_seen:
                    last_seen = event["event_id"]
                    await websocket.send_json({"type": "anomaly", "data": event})
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        return


@app.get("/events/{event_id}")
async def event_detail(event_id: str) -> dict:
    assert pool is not None
    row = await pool.fetchrow("SELECT * FROM events WHERE event_id = $1", event_id)
    if row is None:
        raise HTTPException(status_code=404, detail="event not found")
    return row_to_event(row)


@app.get("/devices/{device_id}/events")
async def device_events(device_id: str, limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    assert pool is not None
    rows = await pool.fetch(
        "SELECT * FROM events WHERE device_id = $1 ORDER BY event_ts DESC LIMIT $2",
        device_id,
        limit,
    )
    return [row_to_event(row) for row in rows]


@app.get("/devices/health")
async def devices_health() -> list[dict]:
    assert pool is not None
    rows = await pool.fetch("SELECT * FROM device_health ORDER BY updated_at DESC")
    return [row_to_health(row) for row in rows]


@app.get("/devices/{device_id}/telemetry")
async def device_telemetry(device_id: str, limit: int = Query(50, ge=1, le=500)) -> list[dict]:
    assert pool is not None
    rows = await pool.fetch(
        "SELECT * FROM device_telemetry WHERE device_id = $1 ORDER BY telemetry_ts DESC LIMIT $2",
        device_id,
        limit,
    )
    return [row_to_telemetry(row) for row in rows]


@app.get("/devices/{device_id}/config")
async def device_config(device_id: str) -> dict:
    assert pool is not None
    row = await pool.fetchrow("SELECT * FROM device_config WHERE device_id = $1", device_id)
    if row is None:
        return {
            "device_id": device_id,
            "site_id": "demo",
            "line_id": "line-001",
            "config": None,
            "retained": False,
            "detail": "no retained config stored",
        }
    return {
        "device_id": row["device_id"],
        "site_id": row["site_id"],
        "line_id": row["line_id"],
        "config": decode_json(row["config_payload"], {}),
        "mqtt_topic": row["mqtt_topic"],
        "retained": row["retained"],
        "published_at": row["published_at"].astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


@app.post("/devices/{device_id}/config")
async def publish_device_config(
    device_id: str,
    payload: dict = Body(...),
    site_id: str = Query("demo"),
    line_id: str = Query("line-001"),
    _auth: None = Depends(require_dashboard_write_token),
) -> dict:
    assert pool is not None
    config = normalize_config(payload)
    if not config:
        raise HTTPException(status_code=400, detail="no supported config keys provided")
    config["updated_at"] = utc_now_iso()
    topic = config_topic(site_id, line_id, device_id)
    body = json.dumps(config, separators=(",", ":"), default=str)
    client = ensure_mqtt_connected()
    info = client.publish(topic, body, qos=1, retain=True)
    info.wait_for_publish(timeout=3)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        raise HTTPException(status_code=503, detail=f"MQTT publish failed with rc={info.rc}")
    await pool.execute(
        """
        INSERT INTO device_config (device_id, site_id, line_id, config_payload, mqtt_topic, retained)
        VALUES ($1,$2,$3,$4::jsonb,$5,true)
        ON CONFLICT (device_id) DO UPDATE SET
          site_id = EXCLUDED.site_id,
          line_id = EXCLUDED.line_id,
          config_payload = EXCLUDED.config_payload,
          mqtt_topic = EXCLUDED.mqtt_topic,
          retained = true,
          published_at = now()
        """,
        device_id,
        site_id,
        line_id,
        body,
        topic,
    )
    return {
        "device_id": device_id,
        "site_id": site_id,
        "line_id": line_id,
        "mqtt_topic": topic,
        "retained": True,
        "config": config,
        "published_at": utc_now_iso(),
    }


@app.get("/health")
async def latest_health(device_id: str = "edge-cam-001") -> dict:
    assert pool is not None
    row = await pool.fetchrow("SELECT * FROM device_health WHERE device_id = $1", device_id)
    return row_to_health(row)


@app.get("/time")
def time_sync() -> dict:
    return {"time_utc": utc_now_iso(), "time_sync_status": "synced"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
