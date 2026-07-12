from __future__ import annotations


ALLOWED_ANOMALY_CLASSES = frozenset({"car", "truck"})
ASSIGNMENT_EVENT_TYPES = frozenset({"NEW_ANOMALY_CLASS_DETECTED", "THRESHOLD_EXCEEDED"})


def normalize_detect_classes(value) -> list[str]:
    if isinstance(value, str):
        requested = {item.strip().lower() for item in value.split(",")}
    else:
        requested = {str(item).strip().lower() for item in value}
    return sorted(requested & ALLOWED_ANOMALY_CLASSES)
