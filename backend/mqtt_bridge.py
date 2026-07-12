from __future__ import annotations

import asyncio
import os
import signal
from typing import Any

import nats
import paho.mqtt.client as mqtt
from nats.js.errors import NotFoundError

from common import (
    EVENT_STREAM,
    HEALTH_STREAM,
    TELEMETRY_STREAM,
    MQTT_HOST,
    MQTT_PORT,
    NATS_URL,
    json_bytes,
    json_loads,
)
from contracts import ALLOWED_ANOMALY_CLASSES, ASSIGNMENT_EVENT_TYPES


MQTT_EVENT_TOPIC = os.getenv("MQTT_EVENT_TOPIC", "factory/+/line/+/device/+/events/+")
MQTT_HEALTH_TOPIC = os.getenv("MQTT_HEALTH_TOPIC", "factory/+/line/+/device/+/health")
MQTT_TELEMETRY_TOPIC = os.getenv("MQTT_TELEMETRY_TOPIC", "factory/+/line/+/device/+/telemetry")


async def connect_nats() -> Any:
    last_error: Exception | None = None
    for _ in range(60):
        try:
            return await nats.connect(NATS_URL)
        except Exception as exc:  # pragma: no cover - startup race
            last_error = exc
            await asyncio.sleep(1)
    raise RuntimeError(f"NATS did not become ready: {last_error}")


async def ensure_stream(js: Any, name: str, subjects: list[str]) -> None:
    try:
        await js.stream_info(name)
    except NotFoundError:
        await js.add_stream(name=name, subjects=subjects)


def parse_topic(topic: str) -> dict:
    parts = topic.split("/")
    parsed = {"mqtt_topic": topic}
    try:
        parsed.update(
            {
                "site_id": parts[1],
                "line_id": parts[3],
                "device_id": parts[5],
            }
        )
    except IndexError:
        pass
    return parsed


def require_fields(payload: dict, fields: list[str], topic: str) -> None:
    missing = [field for field in fields if field not in payload or payload[field] in (None, "")]
    if missing:
        raise ValueError(f"{topic} missing required fields: {', '.join(missing)}")


def validate_event(payload: dict, topic: str) -> None:
    require_fields(
        payload,
        [
            "event_id",
            "idempotency_key",
            "event_type",
            "device_id",
            "frame_id",
            "detected_class",
            "confidence",
            "threshold",
            "bbox",
            "timestamp",
        ],
        topic,
    )
    if str(payload["event_type"]) not in ASSIGNMENT_EVENT_TYPES:
        raise ValueError(f"{topic} rejected event type {payload['event_type']!r}")
    if str(payload["detected_class"]).lower() not in ALLOWED_ANOMALY_CLASSES:
        raise ValueError(f"{topic} rejected class {payload['detected_class']!r}")
    float(payload["confidence"])
    float(payload["threshold"])
    if not isinstance(payload["bbox"], list) or len(payload["bbox"]) != 4:
        raise ValueError(f"{topic} bbox must be a 4-item list")


def validate_health(payload: dict, topic: str) -> None:
    require_fields(payload, ["device_id", "status", "timestamp", "time_sync_status"], topic)


def validate_telemetry(payload: dict, topic: str) -> None:
    require_fields(payload, ["device_id", "timestamp", "time_sync_status"], topic)


async def main() -> None:
    nc = await connect_nats()
    js = nc.jetstream()
    await ensure_stream(js, EVENT_STREAM, ["vision.events.*"])
    await ensure_stream(js, HEALTH_STREAM, ["vision.health"])
    await ensure_stream(js, TELEMETRY_STREAM, ["vision.telemetry"])

    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def publish(subject: str, topic: str, payload: bytes, validator) -> None:
        async def _publish() -> None:
            try:
                body = json_loads(payload)
                if isinstance(body, dict):
                    body.update(parse_topic(topic))
                validator(body, topic)
                await js.publish(subject, json_bytes(body))
            except Exception as exc:
                print(f"MQTT bridge publish failed for {topic}: {exc}")

        asyncio.run_coroutine_threadsafe(_publish(), loop)

    def on_connect(client: mqtt.Client, _userdata, _flags, reason_code, _properties=None) -> None:
        print(f"MQTT bridge connected: {reason_code}")
        client.subscribe(MQTT_EVENT_TOPIC, qos=1)
        client.subscribe(MQTT_HEALTH_TOPIC, qos=0)
        client.subscribe(MQTT_TELEMETRY_TOPIC, qos=0)

    def on_message(_client: mqtt.Client, _userdata, message: mqtt.MQTTMessage) -> None:
        topic = message.topic
        if "/events/" in topic:
            publish("vision.events.anomaly", topic, message.payload, validate_event)
        elif topic.endswith("/health"):
            publish("vision.health", topic, message.payload, validate_health)
        elif topic.endswith("/telemetry"):
            publish("vision.telemetry", topic, message.payload, validate_telemetry)

    mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="mqtt-ingest-bridge")
    mqtt_client.on_connect = on_connect
    mqtt_client.on_message = on_message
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

    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop_event.set)

    await stop_event.wait()
    mqtt_client.loop_stop()
    mqtt_client.disconnect()
    await nc.drain()


if __name__ == "__main__":
    asyncio.run(main())
