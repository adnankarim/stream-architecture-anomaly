# YOLO Models

Place an exported YOLOv8 ONNX model here to enable real detector inference through DeepSparse:

```powershell
yolo task=detect mode=export model=yolov8n.pt format=onnx opset=19
Move-Item yolov8n.onnx models\yolov8n-opset19.onnx
```

The Compose service mounts this folder at `/app/models` and uses:

```txt
YOLO_MODEL=/app/models/yolov8n-opset19.onnx
DETECT_CLASSES=car,truck
```

If the ONNX model is not present, the edge service still streams the video with a clearly labeled car/truck anomaly fallback overlay so the dashboard remains usable.
