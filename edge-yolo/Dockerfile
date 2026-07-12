FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV YOLO_CONFIG_DIR=/tmp/Ultralytics

RUN apt-get update \
  && apt-get install -y --no-install-recommends ffmpeg libgl1 libglib2.0-0 libgomp1 ca-certificates \
  && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py ./

ENV HOST=0.0.0.0
ENV PORT=8002
ENV SITE_ID=demo
ENV LINE_ID=line-001
ENV DEVICE_ID=edge-cam-001
ENV VIDEO_SOURCE=/app/video/videoplayback.mp4
ENV YOLO_MODEL=/app/models/yolov8n-opset19.onnx
ENV CONFIDENCE_THRESHOLD=0.45
ENV DETECTION_MIN_CONFIDENCE=0.25
ENV DETECT_CLASSES=car,truck
ENV INFER_EVERY_N=6
ENV STREAM_FPS=10
ENV EDGE_DATA_DIR=/data
ENV EDGE_CLEAN_START=true
ENV MQTT_HOST=mosquitto
ENV MQTT_PORT=1883
ENV UPLOAD_URL=http://upload-api:8003/snapshots

EXPOSE 8002

CMD ["python", "server.py"]
