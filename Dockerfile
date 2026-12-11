FROM python:3.12-alpine

WORKDIR /app

RUN pip install --no-cache-dir docker

COPY watchdog.py /app/watchdog.py

CMD ["python", "-u", "/app/watchdog.py"]
