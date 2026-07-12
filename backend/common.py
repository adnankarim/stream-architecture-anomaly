from __future__ import annotations

import json
import os
from datetime import datetime, timezone


DEFAULT_CORS_ORIGINS = "https://localhost:8443,http://localhost:8001,http://127.0.0.1:8001"
POSTGRES_DSN = os.getenv(
    "POSTGRES_DSN",
    "postgresql://vision:vision@postgres:5432/vision",
)
NATS_URL = os.getenv("NATS_URL", "nats://nats:4222")
MQTT_HOST = os.getenv("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MINIO_ENDPOINT = os.getenv("MINIO_ENDPOINT", "minio:9000")
MINIO_ACCESS_KEY = os.getenv("MINIO_ACCESS_KEY", "minioadmin")
MINIO_SECRET_KEY = os.getenv("MINIO_SECRET_KEY", "minioadmin")
MINIO_BUCKET = os.getenv("MINIO_BUCKET", "frames")
PUBLIC_UPLOAD_BASE_URL = os.getenv("PUBLIC_UPLOAD_BASE_URL", "http://127.0.0.1:8003")
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ORIGINS", DEFAULT_CORS_ORIGINS).split(",")
    if origin.strip()
]

EVENT_STREAM = "VISION_EVENTS"
HEALTH_STREAM = "VISION_HEALTH"
TELEMETRY_STREAM = "VISION_TELEMETRY"
EVENT_SUBJECT = "vision.events.anomaly"
HEALTH_SUBJECT = "vision.health"
TELEMETRY_SUBJECT = "vision.telemetry"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    return utc_now().isoformat(timespec="milliseconds").replace("+00:00", "Z")


def json_bytes(payload: dict) -> bytes:
    return json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")


def json_loads(data: bytes | str) -> dict:
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    return json.loads(data)


def public_image_url(image_uri: str | None) -> str | None:
    if not image_uri or not image_uri.startswith(f"s3://{MINIO_BUCKET}/"):
        return None
    object_name = image_uri.removeprefix(f"s3://{MINIO_BUCKET}/")
    return f"{PUBLIC_UPLOAD_BASE_URL}/snapshots/{object_name}"
