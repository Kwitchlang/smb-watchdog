FROM python:3.12-alpine
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apk add --no-cache iputils && pip install --no-cache-dir "docker>=7.1,<8"
WORKDIR /app
COPY watchdog.py /app/watchdog.py
CMD ["python", "/app/watchdog.py"]
