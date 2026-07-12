from __future__ import annotations

import asyncio

import asyncpg

from common import POSTGRES_DSN, utc_now_iso


SCHEMA_SQL = """
DROP TABLE IF EXISTS ack_log;
DROP TABLE IF EXISTS events;
DROP TABLE IF EXISTS device_health;
DROP TABLE IF EXISTS device_telemetry;
DROP TABLE IF EXISTS device_config;

CREATE TABLE events (
  event_id TEXT PRIMARY KEY,
  idempotency_key TEXT UNIQUE NOT NULL,
  event_type TEXT NOT NULL,
  site_id TEXT NOT NULL,
  line_id TEXT NOT NULL,
  device_id TEXT NOT NULL,
  frame_id TEXT NOT NULL,
  detected_class TEXT NOT NULL,
  confidence DOUBLE PRECISION NOT NULL,
  threshold DOUBLE PRECISION NOT NULL,
  bbox JSONB NOT NULL,
  image_uri TEXT,
  local_image_path TEXT,
  model_version TEXT,
  event_ts TIMESTAMPTZ NOT NULL,
  status TEXT NOT NULL DEFAULT 'DB_WRITTEN',
  mqtt_topic TEXT,
  nats_subject TEXT,
  raw_payload JSONB NOT NULL,
  received_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  synced_at TIMESTAMPTZ
);

CREATE INDEX idx_events_device_ts ON events (device_id, event_ts DESC);
CREATE INDEX idx_events_class_ts ON events (detected_class, event_ts DESC);
CREATE INDEX idx_events_type_ts ON events (event_type, event_ts DESC);

CREATE TABLE device_health (
  device_id TEXT PRIMARY KEY,
  site_id TEXT NOT NULL,
  line_id TEXT NOT NULL,
  status TEXT NOT NULL,
  fps DOUBLE PRECISION,
  detections INTEGER,
  cpu_temp DOUBLE PRECISION,
  gpu_temp DOUBLE PRECISION,
  disk_free_gb DOUBLE PRECISION,
  unsynced_events INTEGER,
  backend TEXT,
  model TEXT,
  detect_classes JSONB,
  time_sync_status TEXT,
  clock_utc TIMESTAMPTZ,
  heartbeat_ts TIMESTAMPTZ NOT NULL,
  raw_payload JSONB NOT NULL,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE device_telemetry (
  id BIGSERIAL PRIMARY KEY,
  device_id TEXT NOT NULL,
  site_id TEXT NOT NULL,
  line_id TEXT NOT NULL,
  fps DOUBLE PRECISION,
  detections INTEGER,
  disk_free_gb DOUBLE PRECISION,
  unsynced_events INTEGER,
  mqtt_status TEXT,
  sync_queue_depth INTEGER,
  stream_fps INTEGER,
  infer_every_n INTEGER,
  confidence_threshold DOUBLE PRECISION,
  detect_classes JSONB,
  time_sync_status TEXT,
  telemetry_ts TIMESTAMPTZ NOT NULL,
  raw_payload JSONB NOT NULL,
  received_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_device_telemetry_device_ts ON device_telemetry (device_id, telemetry_ts DESC);

CREATE TABLE device_config (
  device_id TEXT PRIMARY KEY,
  site_id TEXT NOT NULL,
  line_id TEXT NOT NULL,
  config_payload JSONB NOT NULL,
  mqtt_topic TEXT NOT NULL,
  retained BOOLEAN NOT NULL DEFAULT true,
  published_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE ack_log (
  event_id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  status TEXT NOT NULL,
  image_uri TEXT,
  ack_payload JSONB NOT NULL,
  acked_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


async def wait_for_postgres() -> asyncpg.Connection:
    last_error: Exception | None = None
    for _ in range(60):
        try:
            return await asyncpg.connect(POSTGRES_DSN)
        except Exception as exc:  # pragma: no cover - startup race
            last_error = exc
            await asyncio.sleep(1)
    raise RuntimeError(f"Postgres did not become ready: {last_error}")


async def main() -> None:
    conn = await wait_for_postgres()
    try:
        await conn.execute(SCHEMA_SQL)
        print(f"Postgres schema reset at {utc_now_iso()}")
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
