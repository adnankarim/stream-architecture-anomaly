FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1
ENV TZ=UTC

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY common.py contracts.py db_init.py upload_api.py mqtt_bridge.py consumer_worker.py dashboard_api.py ./

CMD ["python", "dashboard_api.py"]
