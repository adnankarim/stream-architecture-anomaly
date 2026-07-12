from __future__ import annotations

import json
import os
import queue
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import paho.mqtt.client as mqtt
import requests
import uvicorn
from deepsparse import compile_model
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse


HOST = os.getenv("HOST", "0.0.0.0")
PORT = int(os.getenv("PORT", "8002"))
SITE_ID = os.getenv("SITE_ID", "demo")
LINE_ID = os.getenv("LINE_ID", "line-001")
DEVICE_ID = os.getenv("DEVICE_ID", "edge-cam-001")
VIDEO_SOURCE = os.getenv("VIDEO_SOURCE", "/app/video/videoplayback.mp4")
MODEL_PATH = os.getenv("YOLO_MODEL", "/app/models/yolov8n.onnx")
CONFIDENCE_THRESHOLD = float(os.getenv("CONFIDENCE_THRESHOLD", "0.45"))
DETECTION_MIN_CONFIDENCE = float(os.getenv("DETECTION_MIN_CONFIDENCE", "0.25"))
NMS_THRESHOLD = float(os.getenv("NMS_THRESHOLD", "0.45"))
ALLOWED_DETECT_CLASSES = {"car", "truck"}
DETECT_CLASSES = ({
    label.strip().lower()
    for label in os.getenv("DETECT_CLASSES", "car,truck").split(",")
    if label.strip()
} & ALLOWED_DETECT_CLASSES) or set(ALLOWED_DETECT_CLASSES)
INFER_EVERY_N = max(1, int(os.getenv("INFER_EVERY_N", "6")))
STREAM_FPS = max(1, int(os.getenv("STREAM_FPS", "10")))
INPUT_SIZE = int(os.getenv("YOLO_INPUT_SIZE", "640"))
EVENT_COOLDOWN_SECONDS = float(os.getenv("EVENT_COOLDOWN_SECONDS", "5"))
HEARTBEAT_INTERVAL_SECONDS = float(os.getenv("HEARTBEAT_INTERVAL_SECONDS", "5"))
SYNC_RETRY_SECONDS = float(os.getenv("SYNC_RETRY_SECONDS", "8"))

EDGE_DATA_DIR = Path(os.getenv("EDGE_DATA_DIR", "/data"))
EDGE_DB_PATH = EDGE_DATA_DIR / "edge.db"
FRAMES_DIR = EDGE_DATA_DIR / "frames"
HLS_DIR = EDGE_DATA_DIR / "hls"
HLS_PLAYLIST = HLS_DIR / "stream.m3u8"
EDGE_CLEAN_START = os.getenv("EDGE_CLEAN_START", "true").lower() in {"1", "true", "yes", "on"}
HLS_ENABLED = os.getenv("HLS_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
HLS_SEGMENT_SECONDS = max(1, int(os.getenv("HLS_SEGMENT_SECONDS", "2")))
HLS_LIST_SIZE = max(3, int(os.getenv("HLS_LIST_SIZE", "6")))

MQTT_HOST = os.getenv("MQTT_HOST", "mosquitto")
MQTT_PORT = int(os.getenv("MQTT_PORT", "1883"))
MQTT_KEEPALIVE = int(os.getenv("MQTT_KEEPALIVE", "30"))
MQTT_BASE_TOPIC = f"factory/{SITE_ID}/line/{LINE_ID}/device/{DEVICE_ID}"
MQTT_EVENT_TOPIC = f"{MQTT_BASE_TOPIC}/events/anomaly"
MQTT_HEALTH_TOPIC = f"{MQTT_BASE_TOPIC}/health"
MQTT_TELEMETRY_TOPIC = f"{MQTT_BASE_TOPIC}/telemetry"
MQTT_ACK_TOPIC = f"{MQTT_BASE_TOPIC}/acks"
MQTT_CONFIG_TOPIC = f"{MQTT_BASE_TOPIC}/config"
UPLOAD_URL = os.getenv("UPLOAD_URL", "http://upload-api:8003/snapshots")
UPLOAD_API_TOKEN = os.getenv("UPLOAD_API_TOKEN", "")
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "https://localhost:8443,http://localhost:8001,http://127.0.0.1:8001",
    ).split(",")
    if origin.strip()
]

COCO_NAMES = [
    "person", "bicycle", "car", "motorcycle", "airplane", "bus", "train", "truck",
    "boat", "traffic light", "fire hydrant", "stop sign", "parking meter", "bench",
    "bird", "cat", "dog", "horse", "sheep", "cow", "elephant", "bear", "zebra",
    "giraffe", "backpack", "umbrella", "handbag", "tie", "suitcase", "frisbee",
    "skis", "snowboard", "sports ball", "kite", "baseball bat", "baseball glove",
    "skateboard", "surfboard", "tennis racket", "bottle", "wine glass", "cup",
    "fork", "knife", "spoon", "bowl", "banana", "apple", "sandwich", "orange",
    "broccoli", "carrot", "hot dog", "pizza", "donut", "cake", "chair", "couch",
    "potted plant", "bed", "dining table", "toilet", "tv", "laptop", "mouse",
    "remote", "keyboard", "cell phone", "microwave", "oven", "toaster", "sink",
    "refrigerator", "book", "clock", "vase", "scissors", "teddy bear",
    "hair drier", "toothbrush",
]

COLORS = {
    "car": (47, 139, 255),
    "truck": (245, 194, 47),
}

app = FastAPI(title="Factory Vision YOLO Edge Service")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET"],
    allow_headers=["*"],
)

state_lock = threading.Lock()
inference_lock = threading.Lock()
recent_events: deque[dict[str, Any]] = deque(maxlen=80)
last_event_by_class: dict[str, float] = {}
sync_queue: queue.Queue[str] = queue.Queue(maxsize=1000)
stop_event = threading.Event()
hls_restart_event = threading.Event()
mqtt_connected = False
mqtt_status = "disconnected"
config_lock = threading.Lock()
runtime_config: dict[str, Any] = {
    "enabled": True,
    "confidence_threshold": CONFIDENCE_THRESHOLD,
    "nms_threshold": NMS_THRESHOLD,
    "detect_classes": sorted(DETECT_CLASSES),
    "infer_every_n": INFER_EVERY_N,
    "stream_fps": STREAM_FPS,
    "event_cooldown_seconds": EVENT_COOLDOWN_SECONDS,
    "updated_at": None,
    "source": "env",
}

latest_health: dict[str, Any] = {
    "site_id": SITE_ID,
    "line_id": LINE_ID,
    "device_id": DEVICE_ID,
    "status": "starting",
    "fps": 0.0,
    "detections": 0,
    "model": MODEL_PATH,
    "backend": "deepsparse-yolov8-onnx",
    "threshold": CONFIDENCE_THRESHOLD,
    "detect_classes": sorted(DETECT_CLASSES),
    "source": VIDEO_SOURCE,
    "last_heartbeat": None,
    "time_sync_status": "synced",
    "clock_utc": None,
    "mqtt_status": mqtt_status,
}
hls_status: dict[str, Any] = {
    "enabled": HLS_ENABLED,
    "status": "starting" if HLS_ENABLED else "disabled",
    "playlist": str(HLS_PLAYLIST),
    "last_frame_at": None,
    "last_error": None,
}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now_utc().isoformat(timespec="milliseconds").replace("+00:00", "Z")


def json_dumps(payload: dict[str, Any]) -> str:
    return json.dumps(payload, separators=(",", ":"), default=str)


def severity_for(confidence: float, label: str) -> str:
    if confidence >= 0.92:
        return "high"
    if label in ALLOWED_DETECT_CLASSES:
        return "medium"
    return "low"


def get_confidence_threshold() -> float:
    with config_lock:
        return float(runtime_config["confidence_threshold"])


def get_nms_threshold() -> float:
    with config_lock:
        return float(runtime_config["nms_threshold"])


def get_detect_classes() -> set[str]:
    with config_lock:
        return set(runtime_config["detect_classes"])


def get_infer_every_n() -> int:
    with config_lock:
        return max(1, int(runtime_config["infer_every_n"]))


def get_stream_fps() -> int:
    with config_lock:
        return max(1, int(runtime_config["stream_fps"]))


def get_event_cooldown_seconds() -> float:
    with config_lock:
        return max(0.0, float(runtime_config["event_cooldown_seconds"]))


def current_runtime_config() -> dict[str, Any]:
    with config_lock:
        return dict(runtime_config)


def clamp_float(value: Any, low: float, high: float) -> float:
    return min(high, max(low, float(value)))


def clamp_int(value: Any, low: int, high: int) -> int:
    return min(high, max(low, int(value)))


def init_edge_store() -> None:
    EDGE_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if EDGE_CLEAN_START:
        if EDGE_DB_PATH.exists():
            EDGE_DB_PATH.unlink()
        if FRAMES_DIR.exists():
            shutil.rmtree(FRAMES_DIR)
        if HLS_DIR.exists():
            shutil.rmtree(HLS_DIR)
    FRAMES_DIR.mkdir(parents=True, exist_ok=True)
    HLS_DIR.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(EDGE_DB_PATH, timeout=30) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS local_events (
              event_id TEXT PRIMARY KEY,
              idempotency_key TEXT UNIQUE NOT NULL,
              event_type TEXT NOT NULL,
              site_id TEXT NOT NULL,
              line_id TEXT NOT NULL,
              device_id TEXT NOT NULL,
              frame_id TEXT NOT NULL,
              detected_class TEXT NOT NULL,
              confidence REAL NOT NULL,
              threshold REAL NOT NULL,
              bbox TEXT NOT NULL,
              image_uri TEXT,
              image_url TEXT,
              local_image_path TEXT,
              model_version TEXT,
              event_ts TEXT NOT NULL,
              status TEXT NOT NULL,
              mqtt_topic TEXT,
              sync_attempts INTEGER NOT NULL DEFAULT 0,
              last_error TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS ack_log (
              event_id TEXT PRIMARY KEY,
              status TEXT NOT NULL,
              image_uri TEXT,
              ack_payload TEXT NOT NULL,
              acked_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS device_config (
              config_key TEXT PRIMARY KEY,
              payload TEXT NOT NULL,
              applied_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS anomaly_class_registry (
              detected_class TEXT PRIMARY KEY,
              first_seen_at TEXT NOT NULL,
              frame_id TEXT NOT NULL,
              event_id TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_local_events_status ON local_events (status, event_ts)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_local_events_ts ON local_events (event_ts DESC)")


def db_connect() -> sqlite3.Connection:
    conn = sqlite3.connect(EDGE_DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def save_runtime_config(source: str) -> None:
    payload = current_runtime_config()
    payload["source"] = source
    with db_connect() as conn:
        conn.execute(
            """
            INSERT INTO device_config (config_key, payload, applied_at)
            VALUES ('runtime', ?, ?)
            ON CONFLICT(config_key) DO UPDATE SET
              payload = excluded.payload,
              applied_at = excluded.applied_at
            """,
            (json_dumps(payload), now_iso()),
        )


def normalize_config(payload: dict[str, Any]) -> dict[str, Any]:
    updates: dict[str, Any] = {}
    if "enabled" in payload:
        updates["enabled"] = bool(payload["enabled"])
    if "confidence_threshold" in payload:
        updates["confidence_threshold"] = clamp_float(payload["confidence_threshold"], 0.01, 0.99)
    if "nms_threshold" in payload:
        updates["nms_threshold"] = clamp_float(payload["nms_threshold"], 0.01, 0.99)
    if "detect_classes" in payload:
        if isinstance(payload["detect_classes"], str):
            requested = {item.strip().lower() for item in payload["detect_classes"].split(",")}
        else:
            requested = {str(item).strip().lower() for item in payload["detect_classes"]}
        allowed = sorted(requested & ALLOWED_DETECT_CLASSES)
        if allowed:
            updates["detect_classes"] = allowed
    if "infer_every_n" in payload:
        updates["infer_every_n"] = clamp_int(payload["infer_every_n"], 1, 120)
    if "stream_fps" in payload:
        updates["stream_fps"] = clamp_int(payload["stream_fps"], 1, 30)
    if "event_cooldown_seconds" in payload:
        updates["event_cooldown_seconds"] = clamp_float(payload["event_cooldown_seconds"], 0.0, 300.0)
    return updates


def apply_runtime_config(payload: dict[str, Any], source: str) -> dict[str, Any]:
    updates = normalize_config(payload)
    if not updates:
        return current_runtime_config()
    with config_lock:
        runtime_config.update(updates)
        runtime_config["updated_at"] = now_iso()
        runtime_config["source"] = source
    save_runtime_config(source)
    if any(key in updates for key in ("stream_fps", "infer_every_n", "confidence_threshold", "detect_classes")):
        hls_restart_event.set()
    update_health(
        threshold=get_confidence_threshold(),
        detect_classes=sorted(get_detect_classes()),
        config=current_runtime_config(),
    )
    return current_runtime_config()


def count_unsynced_events() -> int:
    with db_connect() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM local_events WHERE status != 'SYNCED'").fetchone()
        return int(row["total"] if row else 0)


def enqueue_event(event_id: str) -> None:
    try:
        sync_queue.put_nowait(event_id)
    except queue.Full:
        update_local_event_status(event_id, "RETRY_PENDING", "local sync queue full")


def update_health(**fields: Any) -> None:
    heartbeat = now_iso()
    with state_lock:
        latest_health.update(fields)
        latest_health["last_heartbeat"] = heartbeat
        latest_health["timestamp"] = heartbeat
        latest_health["clock_utc"] = heartbeat
        latest_health["time_sync_status"] = "synced"
        latest_health["mqtt_status"] = mqtt_status
        latest_health["unsynced_events"] = count_unsynced_events()


def insert_local_event(payload: dict[str, Any]) -> None:
    current = now_iso()
    with db_connect() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO local_events (
              event_id, idempotency_key, event_type, site_id, line_id, device_id,
              frame_id, detected_class, confidence, threshold, bbox, image_uri,
              image_url, local_image_path, model_version, event_ts, status,
              mqtt_topic, created_at, updated_at
            )
            VALUES (
              :event_id, :idempotency_key, :event_type, :site_id, :line_id, :device_id,
              :frame_id, :detected_class, :confidence, :threshold, :bbox, :image_uri,
              :image_url, :local_image_path, :model_version, :timestamp, :status,
              :mqtt_topic, :created_at, :updated_at
            )
            """,
            {
                **payload,
                "bbox": json_dumps({"xyxy": payload["bbox"]}),
                "created_at": current,
                "updated_at": current,
            },
        )


def record_new_anomaly_class(label: str, timestamp_iso: str, frame_id: str, event_id: str) -> bool:
    with db_connect() as conn:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO anomaly_class_registry (
              detected_class, first_seen_at, frame_id, event_id
            )
            VALUES (?, ?, ?, ?)
            """,
            (label, timestamp_iso, frame_id, event_id),
        )
        return cursor.rowcount == 1


def anomaly_class_seen(label: str) -> bool:
    with db_connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM anomaly_class_registry WHERE detected_class = ?",
            (label,),
        ).fetchone()
        return row is not None


def update_local_event_status(
    event_id: str,
    status: str,
    last_error: str | None = None,
    *,
    image_uri: str | None = None,
    image_url: str | None = None,
    mqtt_topic: str | None = None,
    increment_attempts: bool = False,
) -> None:
    with db_connect() as conn:
        conn.execute(
            """
            UPDATE local_events
            SET status = ?,
                last_error = COALESCE(?, last_error),
                image_uri = COALESCE(?, image_uri),
                image_url = COALESCE(?, image_url),
                mqtt_topic = COALESCE(?, mqtt_topic),
                sync_attempts = sync_attempts + ?,
                updated_at = ?
            WHERE event_id = ?
            """,
            (
                status,
                last_error,
                image_uri,
                image_url,
                mqtt_topic,
                1 if increment_attempts else 0,
                now_iso(),
                event_id,
            ),
        )

    with state_lock:
        for event in recent_events:
            if event["event_id"] == event_id:
                event["status"] = status.lower()
                if image_url:
                    event["image"] = image_url
                if image_uri:
                    event["image_uri"] = image_uri
                break


def row_to_payload(row: sqlite3.Row) -> dict[str, Any]:
    bbox_payload = json.loads(row["bbox"])
    return {
        "event_id": row["event_id"],
        "id": row["event_id"],
        "idempotency_key": row["idempotency_key"],
        "event_type": row["event_type"],
        "site_id": row["site_id"],
        "line_id": row["line_id"],
        "device_id": row["device_id"],
        "device": row["device_id"],
        "frame_id": row["frame_id"],
        "detected_class": row["detected_class"],
        "class": row["detected_class"],
        "cls": row["detected_class"],
        "confidence": row["confidence"],
        "threshold": row["threshold"],
        "bbox": bbox_payload.get("xyxy", []),
        "image_uri": row["image_uri"],
        "image_url": row["image_url"],
        "image": row["image_url"],
        "local_image_path": row["local_image_path"],
        "model_version": row["model_version"],
        "timestamp": row["event_ts"],
        "status": row["status"],
        "mqtt_topic": row["mqtt_topic"],
    }


def row_to_ui_event(row: sqlite3.Row) -> dict[str, Any]:
    event = row_to_payload(row)
    ts = datetime.fromisoformat(event["timestamp"].replace("Z", "+00:00"))
    event["time"] = ts.astimezone(timezone.utc).strftime("%H:%M:%S")
    event["severity"] = severity_for(float(event["confidence"]), event["detected_class"])
    event["status"] = str(event["status"]).lower()
    return event


def recent_local_events(limit: int = 80) -> list[dict[str, Any]]:
    with db_connect() as conn:
        rows = conn.execute(
            "SELECT * FROM local_events ORDER BY event_ts DESC LIMIT ?",
            (limit,),
        ).fetchall()
    return [row_to_ui_event(row) for row in rows]


def save_snapshot(frame: np.ndarray, detection: dict[str, Any], frame_id: str) -> str:
    device_dir = FRAMES_DIR / DEVICE_ID
    device_dir.mkdir(parents=True, exist_ok=True)
    snapshot = frame.copy()
    x1, y1, x2, y2 = detection["bbox"]
    label = detection["class"]
    confidence = detection["confidence"]
    color = COLORS.get(label, (47, 139, 255))
    cv2.rectangle(snapshot, (x1, y1), (x2, y2), color, 2)
    caption = f"{label} {confidence:.2f}"
    (text_width, text_height), _ = cv2.getTextSize(caption, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
    label_y = max(24, y1 - 8)
    cv2.rectangle(
        snapshot,
        (x1, label_y - text_height - 9),
        (x1 + text_width + 12, label_y + 4),
        color,
        -1,
    )
    cv2.putText(
        snapshot,
        caption,
        (x1 + 6, label_y - 4),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (3, 10, 15),
        2,
        cv2.LINE_AA,
    )
    path = device_dir / f"{frame_id}.jpg"
    cv2.imwrite(str(path), snapshot, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
    return str(path)


def upload_snapshot(event_id: str, frame_id: str, local_image_path: str) -> tuple[str | None, str | None]:
    if not UPLOAD_URL:
        return None, None
    headers = {"X-API-Token": UPLOAD_API_TOKEN} if UPLOAD_API_TOKEN else None
    with open(local_image_path, "rb") as handle:
        response = requests.post(
            UPLOAD_URL,
            files={"file": (Path(local_image_path).name, handle, "image/jpeg")},
            data={"device_id": DEVICE_ID, "frame_id": frame_id, "event_id": event_id},
            headers=headers,
            timeout=8,
        )
    response.raise_for_status()
    payload = response.json()
    return payload.get("image_uri"), payload.get("image_url")


def sync_one_event(event_id: str) -> None:
    with db_connect() as conn:
        row = conn.execute("SELECT * FROM local_events WHERE event_id = ?", (event_id,)).fetchone()
    if row is None or row["status"] == "SYNCED":
        return

    try:
        image_uri = row["image_uri"]
        image_url = row["image_url"]
        if not image_uri and row["local_image_path"]:
            image_uri, image_url = upload_snapshot(row["event_id"], row["frame_id"], row["local_image_path"])
            update_local_event_status(row["event_id"], "IMAGE_UPLOADED", image_uri=image_uri, image_url=image_url)

        with db_connect() as conn:
            refreshed = conn.execute("SELECT * FROM local_events WHERE event_id = ?", (event_id,)).fetchone()
        if refreshed is None:
            return

        payload = row_to_payload(refreshed)
        payload["status"] = "MQTT_PUBLISHED"
        info = mqtt_client.publish(MQTT_EVENT_TOPIC, json_dumps(payload), qos=1)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise RuntimeError(f"MQTT publish failed with rc={info.rc}")
        info.wait_for_publish(timeout=3)
        update_local_event_status(
            row["event_id"],
            "MQTT_PUBLISHED",
            image_uri=image_uri,
            image_url=image_url,
            mqtt_topic=MQTT_EVENT_TOPIC,
            increment_attempts=True,
        )
    except Exception as exc:
        update_local_event_status(event_id, "RETRY_PENDING", str(exc), increment_attempts=True)


def enqueue_pending_events() -> None:
    with db_connect() as conn:
        rows = conn.execute(
            """
            SELECT event_id FROM local_events
            WHERE status != 'SYNCED'
            ORDER BY event_ts ASC
            LIMIT 50
            """
        ).fetchall()
    for row in rows:
        enqueue_event(row["event_id"])


def sync_worker() -> None:
    last_retry = 0.0
    while not stop_event.is_set():
        try:
            event_id = sync_queue.get(timeout=1)
            sync_one_event(event_id)
            sync_queue.task_done()
        except queue.Empty:
            pass
        except Exception as exc:  # pragma: no cover - defensive worker guard
            print(f"edge sync worker error: {exc}")

        now = time.monotonic()
        if now - last_retry >= SYNC_RETRY_SECONDS:
            enqueue_pending_events()
            last_retry = now


def add_events(detections: list[dict[str, Any]], frame: np.ndarray, frame_number: int) -> None:
    timestamp = now_utc()
    timestamp_iso = timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    accepted: list[dict[str, Any]] = []

    for index, detection in enumerate(sorted(detections, key=lambda item: item["confidence"], reverse=True)[:5]):
        label = detection["class"].lower()
        confidence = float(detection["confidence"])
        monotonic_now = time.monotonic()
        threshold_exceeded = confidence >= get_confidence_threshold()
        threshold_allowed = monotonic_now - last_event_by_class.get(label, 0.0) >= get_event_cooldown_seconds()
        should_emit_threshold = threshold_exceeded and threshold_allowed
        should_check_new_class = label in ALLOWED_DETECT_CLASSES and not anomaly_class_seen(label)

        if not should_emit_threshold and not should_check_new_class:
            continue

        frame_id = f"{DEVICE_ID}-{int(timestamp.timestamp() * 1000)}-{frame_number:06d}-{index}"
        local_image_path = save_snapshot(frame, detection, frame_id)

        def emit(event_type: str, event_id: str | None = None) -> dict[str, Any]:
            event_id = event_id or f"EVT-{uuid.uuid4().hex[:8].upper()}"
            payload = {
                "event_id": event_id,
                "id": event_id,
                "idempotency_key": f"{DEVICE_ID}:{frame_id}:{label}:{event_type}",
                "event_type": event_type,
                "site_id": SITE_ID,
                "line_id": LINE_ID,
                "device_id": DEVICE_ID,
                "device": DEVICE_ID,
                "frame_id": frame_id,
                "detected_class": label,
                "class": label,
                "cls": label,
                "confidence": round(confidence, 4),
                "threshold": get_confidence_threshold(),
                "bbox": detection["bbox"],
                "image_uri": None,
                "image_url": None,
                "image": None,
                "local_image_path": local_image_path,
                "model_version": MODEL_PATH,
                "timestamp": timestamp_iso,
                "status": "PENDING_LOCAL",
                "mqtt_topic": None,
            }
            insert_local_event(payload)
            enqueue_event(event_id)
            return {
                **payload,
                "time": timestamp.strftime("%H:%M:%S"),
                "severity": severity_for(confidence, label),
                "status": "pending_local",
            }

        if should_check_new_class:
            new_class_event_id = f"EVT-{uuid.uuid4().hex[:8].upper()}"
        else:
            new_class_event_id = ""
        if should_check_new_class and record_new_anomaly_class(label, timestamp_iso, frame_id, new_class_event_id):
            accepted.append(emit("NEW_ANOMALY_CLASS_DETECTED", new_class_event_id))

        if should_emit_threshold:
            last_event_by_class[label] = monotonic_now
            accepted.append(emit("THRESHOLD_EXCEEDED"))

    if accepted:
        with state_lock:
            for event in accepted:
                recent_events.appendleft(event)


def letterbox(frame: np.ndarray, size: int) -> tuple[np.ndarray, float, tuple[int, int]]:
    height, width = frame.shape[:2]
    scale = min(size / width, size / height)
    resized_width = int(round(width * scale))
    resized_height = int(round(height * scale))
    resized = cv2.resize(frame, (resized_width, resized_height), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    pad_x = (size - resized_width) // 2
    pad_y = (size - resized_height) // 2
    canvas[pad_y : pad_y + resized_height, pad_x : pad_x + resized_width] = resized
    return canvas, scale, (pad_x, pad_y)


def parse_yolov8_output(
    output: np.ndarray,
    frame_shape: tuple[int, int, int],
    scale: float,
    pad: tuple[int, int],
) -> list[dict[str, Any]]:
    predictions = output[0] if output.ndim == 3 else output
    if predictions.shape[0] < predictions.shape[1]:
        predictions = predictions.T

    frame_height, frame_width = frame_shape[:2]
    pad_x, pad_y = pad
    boxes: list[list[int]] = []
    confidences: list[float] = []
    labels: list[str] = []

    for row in predictions:
        scores = row[4:]
        class_id = int(np.argmax(scores))
        confidence = float(scores[class_id])
        if confidence < DETECTION_MIN_CONFIDENCE:
            continue

        label = COCO_NAMES[class_id] if class_id < len(COCO_NAMES) else str(class_id)
        if label.lower() not in get_detect_classes():
            continue

        x_center, y_center, width, height = row[:4]
        x1 = int((x_center - width / 2 - pad_x) / scale)
        y1 = int((y_center - height / 2 - pad_y) / scale)
        x2 = int((x_center + width / 2 - pad_x) / scale)
        y2 = int((y_center + height / 2 - pad_y) / scale)
        x1 = max(0, min(frame_width - 1, x1))
        y1 = max(0, min(frame_height - 1, y1))
        x2 = max(0, min(frame_width - 1, x2))
        y2 = max(0, min(frame_height - 1, y2))
        if x2 <= x1 or y2 <= y1:
            continue

        boxes.append([x1, y1, x2 - x1, y2 - y1])
        confidences.append(confidence)
        labels.append(label.lower())

    indices = cv2.dnn.NMSBoxes(boxes, confidences, DETECTION_MIN_CONFIDENCE, get_nms_threshold())
    detections: list[dict[str, Any]] = []
    for index in np.array(indices).flatten().tolist() if len(indices) else []:
        x, y, width, height = boxes[index]
        detections.append(
            {
                "class": labels[index],
                "confidence": confidences[index],
                "bbox": [x, y, x + width, y + height],
            }
        )
    return detections


def run_yolo(frame: np.ndarray) -> list[dict[str, Any]]:
    if engine is None:
        return []

    image, scale, pad = letterbox(frame, INPUT_SIZE)
    blob = cv2.dnn.blobFromImage(image, scalefactor=1 / 255.0, size=(INPUT_SIZE, INPUT_SIZE), swapRB=True, crop=False)
    with inference_lock:
        outputs = engine.run([blob.astype(np.float32)])
    output = outputs[0] if isinstance(outputs, (list, tuple)) else outputs
    return parse_yolov8_output(np.asarray(output), frame.shape, scale, pad)


def fallback_detections(frame: np.ndarray, frame_number: int) -> list[dict[str, Any]]:
    # Fallback stays inside the requested class allowlist so the UI never shows unrelated YOLO classes.
    enabled_classes = get_detect_classes()
    label = "truck" if "truck" in enabled_classes else "car" if "car" in enabled_classes else ""
    if not label:
        return []
    height, width = frame.shape[:2]
    drift = int((np.sin(frame_number / 16) + 1) * width * 0.12)
    x1 = int(width * 0.22) + drift
    y1 = int(height * 0.48)
    x2 = min(width - 8, x1 + int(width * 0.22))
    y2 = min(height - 8, y1 + int(height * 0.24))
    return [{"class": label, "confidence": 0.82, "bbox": [x1, y1, x2, y2]}]


def draw_overlay(frame: np.ndarray, detections: list[dict[str, Any]], fps: float) -> np.ndarray:
    annotated = frame.copy()
    for detection in detections:
        label = detection["class"]
        confidence = detection["confidence"]
        x1, y1, x2, y2 = detection["bbox"]
        color = COLORS.get(label, (47, 139, 255))
        cv2.rectangle(annotated, (x1, y1), (x2, y2), color, 2)
        caption = f"{label} {confidence:.2f}"
        (text_width, text_height), _ = cv2.getTextSize(caption, cv2.FONT_HERSHEY_SIMPLEX, 0.55, 2)
        label_y = max(24, y1 - 8)
        cv2.rectangle(
            annotated,
            (x1, label_y - text_height - 9),
            (x1 + text_width + 12, label_y + 4),
            color,
            -1,
        )
        cv2.putText(
            annotated,
            caption,
            (x1 + 6, label_y - 4),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (3, 10, 15),
            2,
            cv2.LINE_AA,
        )

    backend = "DeepSparse YOLOv8 ONNX" if engine is not None else "DeepSparse model missing"
    classes = ",".join(sorted(get_detect_classes()))
    header = f"{backend} | {DEVICE_ID} | {classes} | FPS {fps:.1f}"
    cv2.rectangle(annotated, (10, 10), (650, 44), (3, 10, 15), -1)
    cv2.putText(annotated, header, (18, 34), cv2.FONT_HERSHEY_SIMPLEX, 0.62, (235, 245, 252), 2, cv2.LINE_AA)
    return annotated


def open_capture() -> cv2.VideoCapture:
    source: str | int = VIDEO_SOURCE
    if VIDEO_SOURCE.isdigit():
        source = int(VIDEO_SOURCE)
    return cv2.VideoCapture(source)


def frame_generator():
    frame_number = 0
    last_inference: list[dict[str, Any]] = []
    last_tick = time.perf_counter()
    fps = 0.0
    update_health(status="online" if engine is not None else "fallback", model_error=model_error)

    capture = open_capture()
    if not capture.isOpened():
        update_health(status="source_error", model_error=f"Unable to open {VIDEO_SOURCE}")
        return

    while True:
        started = time.perf_counter()
        ok, frame = capture.read()
        if not ok:
            capture.release()
            capture = open_capture()
            ok, frame = capture.read()
            if not ok:
                time.sleep(1)
                continue

        frame_number += 1
        if current_runtime_config().get("enabled", True) and frame_number % get_infer_every_n() == 1:
            last_inference = run_yolo(frame) if engine is not None else fallback_detections(frame, frame_number)
            if last_inference:
                add_events(last_inference, frame, frame_number)

        elapsed = time.perf_counter() - last_tick
        if elapsed > 0:
            fps = (fps * 0.8) + ((1 / elapsed) * 0.2)
        last_tick = time.perf_counter()

        update_health(
            status="online" if engine is not None else "fallback",
            fps=round(fps, 1),
            detections=len(last_inference),
            backend="deepsparse-yolov8-onnx" if engine is not None else "mock-anomaly-fallback",
            model_error=model_error,
            detect_classes=sorted(get_detect_classes()),
            model=MODEL_PATH,
            source=VIDEO_SOURCE,
            threshold=get_confidence_threshold(),
            config=current_runtime_config(),
        )

        annotated = draw_overlay(frame, last_inference, fps)
        ok, jpeg = cv2.imencode(".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 82])
        if ok:
            payload = jpeg.tobytes()
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n"
                + f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii")
                + payload
                + b"\r\n"
            )

        sleep_for = (1 / get_stream_fps()) - (time.perf_counter() - started)
        if sleep_for > 0:
            time.sleep(sleep_for)


def clear_hls_files() -> None:
    HLS_DIR.mkdir(parents=True, exist_ok=True)
    for path in HLS_DIR.glob("*"):
        if path.is_file():
            path.unlink(missing_ok=True)


def set_hls_status(**fields: Any) -> None:
    with state_lock:
        hls_status.update(fields)


def start_hls_encoder(width: int, height: int, fps: int) -> subprocess.Popen:
    clear_hls_files()
    return subprocess.Popen(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{width}x{height}",
            "-r",
            str(fps),
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "zerolatency",
            "-g",
            str(max(2, fps * HLS_SEGMENT_SECONDS)),
            "-sc_threshold",
            "0",
            "-pix_fmt",
            "yuv420p",
            "-f",
            "hls",
            "-hls_time",
            str(HLS_SEGMENT_SECONDS),
            "-hls_list_size",
            str(HLS_LIST_SIZE),
            "-hls_flags",
            "delete_segments+append_list+omit_endlist",
            "-hls_segment_filename",
            str(HLS_DIR / "segment_%05d.ts"),
            str(HLS_PLAYLIST),
        ],
        stdin=subprocess.PIPE,
    )


def hls_worker() -> None:
    if not HLS_ENABLED:
        set_hls_status(status="disabled")
        return

    while not stop_event.is_set():
        process: subprocess.Popen | None = None
        capture: cv2.VideoCapture | None = None
        try:
            capture = open_capture()
            if not capture.isOpened():
                raise RuntimeError(f"Unable to open {VIDEO_SOURCE}")

            ok, frame = capture.read()
            if not ok:
                raise RuntimeError("Unable to read initial frame for HLS")

            height, width = frame.shape[:2]
            fps = max(1, min(30, get_stream_fps()))
            process = start_hls_encoder(width, height, fps)
            if process.stdin is None:
                raise RuntimeError("ffmpeg HLS stdin is unavailable")

            frame_number = 0
            last_inference: list[dict[str, Any]] = []
            last_tick = time.perf_counter()
            measured_fps = 0.0
            set_hls_status(status="online", width=width, height=height, fps=fps, last_error=None)

            while not stop_event.is_set():
                if hls_restart_event.is_set():
                    hls_restart_event.clear()
                    set_hls_status(status="restarting", last_error=None, last_frame_at=now_iso())
                    break
                started = time.perf_counter()
                if frame_number > 0:
                    ok, frame = capture.read()
                    if not ok:
                        capture.release()
                        capture = open_capture()
                        ok, frame = capture.read()
                        if not ok:
                            raise RuntimeError("Unable to loop video source for HLS")

                frame_number += 1
                if current_runtime_config().get("enabled", True) and frame_number % get_infer_every_n() == 1:
                    last_inference = run_yolo(frame) if engine is not None else fallback_detections(frame, frame_number)
                    if last_inference:
                        add_events(last_inference, frame, frame_number)

                elapsed = time.perf_counter() - last_tick
                if elapsed > 0:
                    measured_fps = (measured_fps * 0.8) + ((1 / elapsed) * 0.2)
                last_tick = time.perf_counter()

                annotated = draw_overlay(frame, last_inference, measured_fps)
                process.stdin.write(annotated.tobytes())
                process.stdin.flush()
                if process.poll() is not None:
                    raise RuntimeError("ffmpeg HLS encoder exited")

                set_hls_status(
                    status="online",
                    fps=fps,
                    measured_fps=round(measured_fps, 1),
                    last_frame_at=now_iso(),
                    playlist_ready=HLS_PLAYLIST.exists(),
                )

                sleep_for = (1 / fps) - (time.perf_counter() - started)
                if sleep_for > 0:
                    time.sleep(sleep_for)
        except Exception as exc:
            set_hls_status(status="error", last_error=str(exc), last_frame_at=now_iso())
            print(f"HLS worker error: {exc}")
            stop_event.wait(2)
        finally:
            if capture is not None:
                capture.release()
            if process is not None:
                try:
                    if process.stdin:
                        process.stdin.close()
                except Exception:
                    pass
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()


def on_mqtt_connect(client: mqtt.Client, _userdata, _flags, reason_code, _properties=None) -> None:
    global mqtt_connected, mqtt_status
    mqtt_connected = True
    mqtt_status = "connected"
    print(f"edge MQTT connected: {reason_code}")
    client.subscribe(MQTT_ACK_TOPIC, qos=1)
    client.subscribe(MQTT_CONFIG_TOPIC, qos=1)
    enqueue_pending_events()


def on_mqtt_disconnect(_client: mqtt.Client, _userdata, _flags, reason_code, _properties=None) -> None:
    global mqtt_connected, mqtt_status
    mqtt_connected = False
    mqtt_status = f"disconnected:{reason_code}"


def on_mqtt_message(_client: mqtt.Client, _userdata, message: mqtt.MQTTMessage) -> None:
    try:
        payload = json.loads(message.payload.decode("utf-8"))
        if message.topic == MQTT_CONFIG_TOPIC:
            applied = apply_runtime_config(payload, "mqtt-retained")
            print(f"edge config applied: {json_dumps(applied)}")
            return

        event_id = payload["event_id"]
        status = payload.get("status", "SYNCED")
        image_uri = payload.get("image_uri")
        with db_connect() as conn:
            conn.execute(
                """
                INSERT INTO ack_log (event_id, status, image_uri, ack_payload, acked_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(event_id) DO UPDATE SET
                  status = excluded.status,
                  image_uri = excluded.image_uri,
                  ack_payload = excluded.ack_payload,
                  acked_at = excluded.acked_at
                """,
                (event_id, status, image_uri, json_dumps(payload), now_iso()),
            )
        update_local_event_status(event_id, status, image_uri=image_uri)
    except Exception as exc:
        print(f"edge ACK handling failed: {exc}")


mqtt_client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{DEVICE_ID}-edge")
mqtt_client.on_connect = on_mqtt_connect
mqtt_client.on_disconnect = on_mqtt_disconnect
mqtt_client.on_message = on_mqtt_message
mqtt_client.reconnect_delay_set(min_delay=1, max_delay=15)


def mqtt_connection_worker() -> None:
    global mqtt_status
    mqtt_client.loop_start()
    while not stop_event.is_set():
        if not mqtt_client.is_connected():
            try:
                mqtt_client.connect(MQTT_HOST, MQTT_PORT, keepalive=MQTT_KEEPALIVE)
            except Exception as exc:
                mqtt_status = f"connect_failed:{exc}"
                time.sleep(2)
                continue
        time.sleep(2)
    mqtt_client.loop_stop()
    mqtt_client.disconnect()


def heartbeat_worker() -> None:
    while not stop_event.is_set():
        try:
            disk = shutil.disk_usage(EDGE_DATA_DIR)
            with state_lock:
                payload = dict(latest_health)
            timestamp = now_iso()
            payload.update(
                {
                    "site_id": SITE_ID,
                    "line_id": LINE_ID,
                    "device_id": DEVICE_ID,
                    "status": payload.get("status", "unknown"),
                    "timestamp": timestamp,
                    "clock_utc": timestamp,
                    "time_sync_status": "synced",
                    "disk_free_gb": round(disk.free / (1024**3), 2),
                    "unsynced_events": count_unsynced_events(),
                    "mqtt_status": mqtt_status,
                    "upload_url": UPLOAD_URL,
                    "config": current_runtime_config(),
                }
            )
            if mqtt_client.is_connected():
                mqtt_client.publish(MQTT_HEALTH_TOPIC, json_dumps(payload), qos=0)
                telemetry_payload = {
                    "site_id": SITE_ID,
                    "line_id": LINE_ID,
                    "device_id": DEVICE_ID,
                    "timestamp": timestamp,
                    "time_sync_status": "synced",
                    "fps": payload.get("fps", 0.0),
                    "detections": payload.get("detections", 0),
                    "disk_free_gb": payload["disk_free_gb"],
                    "unsynced_events": payload["unsynced_events"],
                    "mqtt_status": mqtt_status,
                    "sync_queue_depth": sync_queue.qsize(),
                    "stream_fps": get_stream_fps(),
                    "infer_every_n": get_infer_every_n(),
                    "confidence_threshold": get_confidence_threshold(),
                    "detect_classes": sorted(get_detect_classes()),
                }
                mqtt_client.publish(MQTT_TELEMETRY_TOPIC, json_dumps(telemetry_payload), qos=0)
        except Exception as exc:
            print(f"edge heartbeat failed: {exc}")
        stop_event.wait(HEARTBEAT_INTERVAL_SECONDS)


model_error = ""
engine = None
model_file = Path(MODEL_PATH)
if model_file.exists():
    try:
        runtime_model_dir = Path("/tmp/deepsparse-model")
        runtime_model_dir.mkdir(parents=True, exist_ok=True)
        runtime_model = runtime_model_dir / model_file.name
        shutil.copyfile(model_file, runtime_model)
        engine = compile_model(
            str(runtime_model),
            batch_size=1,
            input_shapes=[[1, 3, INPUT_SIZE, INPUT_SIZE]],
        )
    except Exception as exc:  # pragma: no cover - depends on provided ONNX
        model_error = str(exc)
else:
    model_error = f"ONNX model not found at {MODEL_PATH}"

init_edge_store()
threading.Thread(target=mqtt_connection_worker, name="mqtt-connection", daemon=True).start()
threading.Thread(target=sync_worker, name="event-sync", daemon=True).start()
threading.Thread(target=heartbeat_worker, name="edge-heartbeat", daemon=True).start()
threading.Thread(target=hls_worker, name="hls-worker", daemon=True).start()


@app.get("/stream.mjpg")
def stream_mjpeg() -> StreamingResponse:
    return StreamingResponse(frame_generator(), media_type="multipart/x-mixed-replace; boundary=frame")


@app.get("/hls/stream.m3u8")
def hls_playlist() -> FileResponse:
    for _ in range(60):
        if HLS_PLAYLIST.exists():
            return FileResponse(
                HLS_PLAYLIST,
                media_type="application/vnd.apple.mpegurl",
                headers={"Cache-Control": "no-store"},
            )
        time.sleep(0.25)
    return JSONResponse({"detail": "HLS playlist not ready", "hls": hls_status}, status_code=503)


@app.get("/hls/health")
def hls_health() -> JSONResponse:
    with state_lock:
        return JSONResponse(dict(hls_status))


@app.get("/hls/{segment_name}")
def hls_segment(segment_name: str) -> FileResponse:
    if "/" in segment_name or "\\" in segment_name or not segment_name.endswith(".ts"):
        return JSONResponse({"detail": "invalid segment"}, status_code=404)
    segment_path = HLS_DIR / segment_name
    if not segment_path.exists():
        return JSONResponse({"detail": "segment not found"}, status_code=404)
    return FileResponse(
        segment_path,
        media_type="video/mp2t",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/events")
def events() -> JSONResponse:
    local_events = recent_local_events()
    if local_events:
        return JSONResponse(local_events)
    with state_lock:
        return JSONResponse(list(recent_events))


@app.get("/health")
def health() -> JSONResponse:
    update_health()
    with state_lock:
        payload = dict(latest_health)
        payload["hls"] = dict(hls_status)
        return JSONResponse(payload)


@app.get("/ready")
def ready() -> Response:
    source_exists = VIDEO_SOURCE.isdigit() or Path(VIDEO_SOURCE).exists()
    return JSONResponse(
        {
            "ready": source_exists,
            "model_loaded": engine is not None,
            "model_error": model_error,
            "backend": "deepsparse-yolov8-onnx" if engine is not None else "mock-anomaly-fallback",
            "detect_classes": sorted(get_detect_classes()),
            "config": current_runtime_config(),
            "mqtt_connected": mqtt_client.is_connected(),
            "mqtt_config_topic": MQTT_CONFIG_TOPIC,
            "mqtt_telemetry_topic": MQTT_TELEMETRY_TOPIC,
            "hls": dict(hls_status),
            "hls_url": "/hls/stream.m3u8",
            "edge_db": str(EDGE_DB_PATH),
            "frames_dir": str(FRAMES_DIR),
            "time_sync_status": "synced",
            "clock_utc": now_iso(),
        },
        status_code=200 if source_exists else 503,
    )


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
