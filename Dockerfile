FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN pip install --no-cache-dir "docker>=7.1,<8"

WORKDIR /app
COPY watchdog.py /app/watchdog.py

# The watchdog needs access to /var/run/docker.sock. Running as root inside
# this container avoids common socket permission failures.
CMD ["python", "/app/watchdog.py"]
