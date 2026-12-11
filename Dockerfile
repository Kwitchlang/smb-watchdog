FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY watchdog.py .

RUN addgroup -S watchdog && adduser -S -G watchdog watchdog
USER watchdog

CMD ["python", "/app/watchdog.py"]
