from __future__ import annotations

import asyncio
import json
import os
import signal
from datetime import datetime, timezone
from typing import Any

import asyncpg
import nats
import paho.mqtt.client as mqtt
from nats.aio.msg import Msg
from nats.js.errors import NotFoundError

from common import (
    EVENT_STREAM,
    HEALTH_STREAM,
    TELEMETRY_STREAM,
    MQTT_HOST,
    MQTT_PORT,
    NATS_URL,
    POSTGRES_DSN,
    json_loads,
    utc_now_iso,
)


async def connect_nats() -> Any:
    last_error: Exception | None = None
    for _ in range(60):
        try:
            return await nats.connect(NATS_URL)
        except Exception as exc:  # pragma: no cover - startup race
            last_error = exc
            await asyncio.sleep(1)
    raise RuntimeError(f"NATS did not become ready: {last_error}")


async def connect_postgres_pool() -> asyncpg.Pool:
    last_error: Exception | None = None
    for _ in range(60):
        try:
            return await asyncpg.create_pool(POSTGRES_DSN, min_size=1, max_size=5)
        except Exception as exc:  # pragma: no cover - startup race
            last_error = exc
            await asyncio.sleep(1)
    raise RuntimeError(f"Postgres did not become ready: {last_error}")


async def ensure_stream(js: Any, name: str, subjects: list[str]) -> None:
    try:
        await js.stream_info(name)
    except NotFoundError:
        await js.add_stream(name=name, subjects=subjects)


def mqtt_ack_topic(payload: dict) -> str:
    site_id = payload.get("site_id", "demo")
    line_id = payload.get("line_id", "line-001")
    device_id = payload["device_id"]
    return f"factory/{site_id}/line/{line_id}/device/{device_id}/acks"


def parse_utc_timestamp(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    if not value:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(timezone.utc)


async def insert_event(pool: asyncpg.Pool, payload: dict, subject: str) -> None:
    raw = json.dumps(payload, separators=(",", ":"), default=str)
    await pool.execute(
        """
        INSERT INTO events (
          event_id, idempotency_key, event_type, site_id, line_id, device_id,
          frame_id, detected_class, confidence, threshold, bbox, image_uri,
          local_image_path, model_version, event_ts, status, mqtt_topic,
          nats_subject, raw_payload, synced_at
        )
        VALUES (
          $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11::jsonb,$12,$13,$14,$15::timestamptz,
          'DB_WRITTEN',$16,$17,$18::jsonb,now()
        )
        ON CONFLICT (event_id) DO UPDATE SET
          image_uri = EXCLUDED.image_uri,
          status = 'DB_WRITTEN',
          raw_payload = EXCLUDED.raw_payload,
          synced_at = now()
        """,
        payload["event_id"],
        payload["idempotency_key"],
        payload.get("event_type", "THRESHOLD_EXCEEDED"),
        payload.get("site_id", "demo"),
        payload.get("line_id", "line-001"),
        payload["device_id"],
        payload["frame_id"],
        payload["detected_class"],
        float(payload["confidence"]),
        float(payload.get("threshold", 0)),
        json.dumps(payload.get("bbox", [])),
        payload.get("image_uri"),
        payload.get("local_image_path"),
        payload.get("model_version"),
        parse_utc_timestamp(payload["timestamp"]),
        payload.get("mqtt_topic"),
        subject,
        raw,
    )


async def insert_health(pool: asyncpg.Pool, payload: dict) -> None:
    raw = json.dumps(payload, separators=(",", ":"), default=str)
    await pool.execute(
        """
        INSERT INTO device_health (
          device_id, site_id, line_id, status, fps, detections, cpu_temp,
          gpu_temp, disk_free_gb, unsynced_events, backend, model,
          detect_classes, time_sync_status, clock_utc, heartbeat_ts, raw_payload,
          updated_at
        )
        VALUES (
          $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13::jsonb,$14,$15::timestamptz,
          $16::timestamptz,$17::jsonb,now()
        )
        ON CONFLICT (device_id) DO UPDATE SET
          site_id = EXCLUDED.site_id,
          line_id = EXCLUDED.line_id,
          status = EXCLUDED.status,
          fps = EXCLUDED.fps,
          detections = EXCLUDED.detections,
          cpu_temp = EXCLUDED.cpu_temp,
          gpu_temp = EXCLUDED.gpu_temp,
          disk_free_gb = EXCLUDED.disk_free_gb,
          unsynced_events = EXCLUDED.unsynced_events,
          backend = EXCLUDED.backend,
          model = EXCLUDED.model,
          detect_classes = EXCLUDED.detect_classes,
          time_sync_status = EXCLUDED.time_sync_status,
          clock_utc = EXCLUDED.clock_utc,
          heartbeat_ts = EXCLUDED.heartbeat_ts,
          raw_payload = EXCLUDED.raw_payload,
          updated_at = now()
        """,
        payload["device_id"],
        payload.get("site_id", "demo"),
        payload.get("line_id", "line-001"),
        payload.get("status", "unknown"),
        payload.get("fps"),
        payload.get("detections"),
        payload.get("cpu_temp"),
        payload.get("gpu_temp"),
        payload.get("disk_free_gb"),
        payload.get("unsynced_events"),
        payload.get("backend"),
        payload.get("model"),
        json.dumps(payload.get("detect_classes", [])),
        payload.get("time_sync_status", "synced"),
        parse_utc_timestamp(payload.get("clock_utc") or payload.get("timestamp")),
        parse_utc_timestamp(payload.get("timestamp")),
        raw,
    )


async def insert_telemetry(pool: asyncpg.Pool, payload: dict) -> None:
    raw = json.dumps(payload, separators=(",", ":"), default=str)
    await pool.execute(
        """
        INSERT INTO device_telemetry (
          device_id, site_id, line_id, fps, detections, disk_free_gb,
          unsynced_events, mqtt_status, sync_queue_depth, stream_fps,
          infer_every_n, confidence_threshold, detect_classes, time_sync_status,
          telemetry_ts, raw_payload
        )
        VALUES (
          $1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13::jsonb,$14,$15::timestamptz,$16::jsonb
        )
        """,
        payload["device_id"],
        payload.get("site_id", "demo"),
        payload.get("line_id", "line-001"),
        payload.get("fps"),
        payload.get("detections"),
        payload.get("disk_free_gb"),
        payload.get("unsynced_events"),
        payload.get("mqtt_status"),
        payload.get("sync_queue_depth"),
        payload.get("stream_fps"),
        payload.get("infer_every_n"),
        payload.get("confidence_threshold"),
        json.dumps(payload.get("detect_classes", [])),
        payload.get("time_sync_status", "synced"),
        parse_utc_timestamp(payload.get("timestamp")),
        raw,
    )


async def main() -> None:
    pool = await connect_postgres_pool()
    nc = await connect_nats()
    js = nc.jetstream()
    await ensure_stream(js, EVENT_STREAM, ["vision.events.*"])
    await ensure_stream(js, HEALTH_STREAM, ["vision.health"])
    await ensure_stream(js, TELEMETRY_STREAM, ["vision.telemetry"])

    mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="consumer-worker")
    mqtt_client.loop_start()
    last_error: Exception | None = None
    for _ in range(60):
        try:
            mqtt_client.connect(MQTT_HOST, MQTT_PORT, keepalive=30)
            break
        except Exception as exc:  # pragma: no cover - startup race
            last_error = exc
            await asyncio.sleep(1)
    else:
        raise RuntimeError(f"MQTT broker did not become ready: {last_error}")

    async def event_cb(msg: Msg) -> None:
        payload = json_loads(msg.data)
        await insert_event(pool, payload, msg.subject)
        ack_payload = {
            "event_id": payload["event_id"],
            "status": "SYNCED",
            "db_written": True,
            "image_uri": payload.get("image_uri"),
            "timestamp": utc_now_iso(),
        }
        mqtt_client.publish(mqtt_ack_topic(payload), json.dumps(ack_payload), qos=1)
        await pool.execute(
            """
            INSERT INTO ack_log (event_id, device_id, status, image_uri, ack_payload)
            VALUES ($1,$2,$3,$4,$5::jsonb)
            ON CONFLICT (event_id) DO UPDATE SET
              status = EXCLUDED.status,
              image_uri = EXCLUDED.image_uri,
              ack_payload = EXCLUDED.ack_payload,
              acked_at = now()
            """,
            payload["event_id"],
            payload["device_id"],
            "SYNCED",
            payload.get("image_uri"),
            json.dumps(ack_payload),
        )
        await pool.execute(
            "UPDATE events SET status = 'SYNCED', synced_at = now() WHERE event_id = $1",
            payload["event_id"],
        )
        await msg.ack()

    async def health_cb(msg: Msg) -> None:
        payload = json_loads(msg.data)
        await insert_health(pool, payload)
        await msg.ack()

    async def telemetry_cb(msg: Msg) -> None:
        payload = json_loads(msg.data)
        await insert_telemetry(pool, payload)
        await msg.ack()

    await js.subscribe("vision.events.*", durable="postgres-events", cb=event_cb, manual_ack=True)
    await js.subscribe("vision.health", durable="postgres-health", cb=health_cb, manual_ack=True)
    await js.subscribe("vision.telemetry", durable="postgres-telemetry", cb=telemetry_cb, manual_ack=True)

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)
    print("Consumer worker online")
    await stop_event.wait()
    mqtt_client.loop_stop()
    mqtt_client.disconnect()
    await nc.drain()
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
