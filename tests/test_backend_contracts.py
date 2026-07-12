import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from fastapi import HTTPException

import common
import dashboard_api
import mqtt_bridge
import upload_api


def valid_event(**overrides):
    payload = {
        "event_id": "EVT-TEST",
        "idempotency_key": "edge-cam-001:frame-1:car:THRESHOLD_EXCEEDED",
        "event_type": "THRESHOLD_EXCEEDED",
        "device_id": "edge-cam-001",
        "frame_id": "frame-1",
        "detected_class": "car",
        "confidence": 0.82,
        "threshold": 0.45,
        "bbox": [10, 20, 100, 160],
        "timestamp": "2026-07-11T12:00:00.000Z",
    }
    payload.update(overrides)
    return payload


class MqttBridgeValidationTests(unittest.TestCase):
    def test_accepts_assignment_event_types_for_allowed_classes(self):
        mqtt_bridge.validate_event(valid_event(event_type="THRESHOLD_EXCEEDED", detected_class="car"), "test/topic")
        mqtt_bridge.validate_event(
            valid_event(event_type="NEW_ANOMALY_CLASS_DETECTED", detected_class="truck"),
            "test/topic",
        )

    def test_rejects_classes_outside_anomaly_contract(self):
        with self.assertRaisesRegex(ValueError, "rejected class"):
            mqtt_bridge.validate_event(valid_event(detected_class="bus"), "test/topic")

    def test_rejects_unknown_event_type(self):
        with self.assertRaisesRegex(ValueError, "rejected event type"):
            mqtt_bridge.validate_event(valid_event(event_type="OTHER"), "test/topic")

    def test_rejects_invalid_bbox_shape(self):
        with self.assertRaisesRegex(ValueError, "bbox must be a 4-item list"):
            mqtt_bridge.validate_event(valid_event(bbox=[1, 2, 3]), "test/topic")


class DashboardConfigTests(unittest.TestCase):
    def test_normalize_config_clamps_values_and_filters_classes(self):
        config = dashboard_api.normalize_config(
            {
                "confidence_threshold": 2,
                "nms_threshold": -1,
                "detect_classes": ["car", "truck", "bus"],
                "infer_every_n": 500,
                "stream_fps": 0,
                "event_cooldown_seconds": -5,
            }
        )
        self.assertEqual(config["confidence_threshold"], 0.99)
        self.assertEqual(config["nms_threshold"], 0.01)
        self.assertEqual(config["detect_classes"], ["car", "truck"])
        self.assertEqual(config["infer_every_n"], 120)
        self.assertEqual(config["stream_fps"], 1)
        self.assertEqual(config["event_cooldown_seconds"], 0.0)

    def test_normalize_config_rejects_empty_class_intersection(self):
        with self.assertRaises(HTTPException) as context:
            dashboard_api.normalize_config({"detect_classes": ["bus"]})
        self.assertEqual(context.exception.status_code, 400)


class SecurityHelperTests(unittest.TestCase):
    def test_dashboard_write_token_is_optional_until_configured(self):
        original = dashboard_api.DASHBOARD_API_TOKEN
        try:
            dashboard_api.DASHBOARD_API_TOKEN = ""
            self.assertIsNone(dashboard_api.require_dashboard_write_token(None))
            dashboard_api.DASHBOARD_API_TOKEN = "secret"
            with self.assertRaises(HTTPException) as context:
                dashboard_api.require_dashboard_write_token("wrong")
            self.assertEqual(context.exception.status_code, 401)
            self.assertIsNone(dashboard_api.require_dashboard_write_token("secret"))
        finally:
            dashboard_api.DASHBOARD_API_TOKEN = original

    def test_upload_token_is_optional_until_configured(self):
        original = upload_api.UPLOAD_API_TOKEN
        try:
            upload_api.UPLOAD_API_TOKEN = ""
            self.assertIsNone(upload_api.require_upload_token(None))
            upload_api.UPLOAD_API_TOKEN = "upload-secret"
            with self.assertRaises(HTTPException) as context:
                upload_api.require_upload_token(None)
            self.assertEqual(context.exception.status_code, 401)
            self.assertIsNone(upload_api.require_upload_token("upload-secret"))
        finally:
            upload_api.UPLOAD_API_TOKEN = original

    def test_snapshot_object_segments_are_sanitized(self):
        self.assertEqual(upload_api.safe_object_segment(" edge/../cam 001 "), "edge_.._cam_001")
        with self.assertRaises(HTTPException):
            upload_api.safe_object_segment("../")


class MetricsRenderingTests(unittest.TestCase):
    def test_prometheus_render_contains_core_metrics_and_labels(self):
        text = dashboard_api.render_prometheus_metrics(
            {
                "processed_events": 3,
                "current_queue_backlog": 1,
                "devices_reporting": 1,
                "data_available": True,
                "event_distribution_by_type": {"THRESHOLD_EXCEEDED": 2},
                "event_distribution_by_class": {"car": 3},
                "event_status_distribution": {"SYNCED": 3},
                "queue_backlog": {
                    "consumers": [
                        {
                            "stream": "VISION_EVENTS",
                            "consumer": "postgres-events",
                            "pending": 1,
                            "ack_pending": 0,
                        }
                    ]
                },
            }
        )
        self.assertIn("factory_vision_processed_events 3.0", text)
        self.assertIn('factory_vision_events_by_type{event_type="THRESHOLD_EXCEEDED"} 2.0', text)
        self.assertIn('factory_vision_events_by_class{detected_class="car"} 3.0', text)
        self.assertIn('factory_vision_jetstream_consumer_pending{stream="VISION_EVENTS",consumer="postgres-events"} 1.0', text)


class PublicImageUrlTests(unittest.TestCase):
    def test_public_image_url_only_exposes_configured_bucket(self):
        original_bucket = common.MINIO_BUCKET
        original_base = common.PUBLIC_UPLOAD_BASE_URL
        try:
            common.MINIO_BUCKET = "frames"
            common.PUBLIC_UPLOAD_BASE_URL = "http://localhost:8003"
            self.assertEqual(
                common.public_image_url("s3://frames/device/event/frame.jpg"),
                "http://localhost:8003/snapshots/device/event/frame.jpg",
            )
            self.assertIsNone(common.public_image_url("s3://other/device/event/frame.jpg"))
            self.assertIsNone(common.public_image_url(None))
        finally:
            common.MINIO_BUCKET = original_bucket
            common.PUBLIC_UPLOAD_BASE_URL = original_base


if __name__ == "__main__":
    unittest.main()
