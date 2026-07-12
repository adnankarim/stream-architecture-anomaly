from __future__ import annotations

from io import BytesIO
import os
import re
import time

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from minio import Minio

from common import (
    CORS_ORIGINS,
    MINIO_ACCESS_KEY,
    MINIO_BUCKET,
    MINIO_ENDPOINT,
    MINIO_SECRET_KEY,
    public_image_url,
    utc_now_iso,
)


app = FastAPI(title="Factory Vision Snapshot Upload API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
)

UPLOAD_API_TOKEN = os.getenv("UPLOAD_API_TOKEN", "")
SAFE_SEGMENT_PATTERN = re.compile(r"[^A-Za-z0-9_.-]+")

client = Minio(
    MINIO_ENDPOINT,
    access_key=MINIO_ACCESS_KEY,
    secret_key=MINIO_SECRET_KEY,
    secure=False,
)


def require_upload_token(x_api_token: str | None = Header(default=None)) -> None:
    if UPLOAD_API_TOKEN and x_api_token != UPLOAD_API_TOKEN:
        raise HTTPException(status_code=401, detail="invalid or missing API token")


def safe_object_segment(value: str) -> str:
    segment = SAFE_SEGMENT_PATTERN.sub("_", value.strip())
    segment = segment.strip("._")
    if not segment:
        raise HTTPException(status_code=400, detail="invalid object path segment")
    return segment[:160]


@app.on_event("startup")
def ensure_bucket() -> None:
    last_error: Exception | None = None
    for _ in range(60):
        try:
            if not client.bucket_exists(MINIO_BUCKET):
                client.make_bucket(MINIO_BUCKET)
            return
        except Exception as exc:  # pragma: no cover - startup race
            last_error = exc
            time.sleep(1)
    raise RuntimeError(f"MinIO did not become ready: {last_error}")


@app.post("/snapshots")
async def upload_snapshot(
    file: UploadFile = File(...),
    device_id: str = Form(...),
    frame_id: str = Form(...),
    event_id: str = Form(...),
    _auth: None = Depends(require_upload_token),
) -> dict:
    payload = await file.read()
    if not payload:
        raise HTTPException(status_code=400, detail="snapshot file is empty")

    object_name = (
        f"{safe_object_segment(device_id)}/"
        f"{safe_object_segment(event_id)}/"
        f"{safe_object_segment(frame_id)}.jpg"
    )
    client.put_object(
        MINIO_BUCKET,
        object_name,
        BytesIO(payload),
        length=len(payload),
        content_type=file.content_type or "image/jpeg",
    )
    image_uri = f"s3://{MINIO_BUCKET}/{object_name}"
    return {
        "event_id": event_id,
        "device_id": device_id,
        "frame_id": frame_id,
        "image_uri": image_uri,
        "image_url": public_image_url(image_uri),
        "stored_at": utc_now_iso(),
    }


@app.get("/snapshots/{object_name:path}")
def get_snapshot(object_name: str) -> StreamingResponse:
    try:
        response = client.get_object(MINIO_BUCKET, object_name)
    except Exception as exc:  # pragma: no cover - minio maps many errors
        raise HTTPException(status_code=404, detail="snapshot not found") from exc
    return StreamingResponse(response.stream(32 * 1024), media_type="image/jpeg")


@app.get("/health")
def health() -> dict:
    return {"status": "online", "bucket": MINIO_BUCKET, "time_utc": utc_now_iso()}
