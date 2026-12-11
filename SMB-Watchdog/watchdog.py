#!/usr/bin/env python3
"""
SMB-Watchdog

Retries Docker containers marked with the label:
    requires.truenas=true

Only containers in the "created" state are retried. Containers in "exited"
state are intentionally ignored so a user-initiated stop is respected.

The watchdog does not mount SMB shares itself. It asks Docker to start the
container; Docker performs the configured CIFS volume mount. If that fails,
the container remains eligible for another attempt on the next scan.
"""

import logging
import os
import socket
import time
from typing import Optional

import docker
from docker.errors import APIError, DockerException, NotFound

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
SMB_HOST = os.getenv("SMB_HOST", "10.10.1.1")
SMB_PORT = int(os.getenv("SMB_PORT", "445"))
CHECK_INTERVAL = max(2, int(os.getenv("CHECK_INTERVAL", "10")))
CONNECT_TIMEOUT = max(1, float(os.getenv("CONNECT_TIMEOUT", "2")))
LABEL_KEY = os.getenv("CONTAINER_LABEL", "requires.truenas")
LABEL_VALUE = os.getenv("CONTAINER_LABEL_VALUE", "true")

logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("smb-watchdog")


def smb_port_reachable() -> bool:
    """Return True when the TrueNAS SMB TCP port accepts a connection."""
    try:
        with socket.create_connection((SMB_HOST, SMB_PORT), timeout=CONNECT_TIMEOUT):
            return True
    except OSError as exc:
        log.debug("SMB endpoint %s:%s is not reachable: %s", SMB_HOST, SMB_PORT, exc)
        return False


def get_docker_client():
    docker_host = os.getenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    return docker.DockerClient(base_url=docker_host, timeout=10)


def scan_and_start_created(client) -> None:
    # Label filtering is performed by the Docker Engine, across all Compose projects.
    containers = client.containers.list(
        all=True,
        filters={"label": [f"{LABEL_KEY}={LABEL_VALUE}"]},
    )

    eligible = []
    for container in containers:
        try:
            container.reload()
            if container.status == "created":
                eligible.append(container)
        except NotFound:
            # A stack may have removed/recreated this container during the scan.
            continue
        except APIError as exc:
            log.warning("Could not inspect container %s: %s", container.id[:12], exc)

    if not eligible:
        log.debug("No labelled containers in Created state.")
        return

    if not smb_port_reachable():
        log.info(
            "TrueNAS SMB is not reachable at %s:%s; %d container(s) waiting.",
            SMB_HOST, SMB_PORT, len(eligible)
        )
        return

    log.info(
        "TrueNAS SMB TCP port is reachable. Checking %d eligible container(s).",
        len(eligible),
    )

    for container in eligible:
        try:
            # Refresh immediately before start in case Portainer or a user changed it.
            container.reload()
            if container.status != "created":
                continue

            name = container.name
            log.info("Attempting to start %s (%s).", name, container.id[:12])
            container.start()
            log.info("Start request succeeded for %s.", name)

        except NotFound:
            log.info("Container %s was removed before it could be started.", container.id[:12])
        except APIError as exc:
            # This is expected when the CIFS mount/share is not ready yet.
            # Keep the container in Created and retry on the next scan.
            log.warning(
                "Could not start %s (%s): %s. Will retry.",
                getattr(container, "name", container.id[:12]),
                container.id[:12],
                exc,
            )
        except DockerException as exc:
            log.error("Docker error while starting %s: %s", container.id[:12], exc)


def main() -> None:
    log.info(
        "SMB-Watchdog starting. Target=%s:%s, interval=%ss, label=%s=%s",
        SMB_HOST, SMB_PORT, CHECK_INTERVAL, LABEL_KEY, LABEL_VALUE
    )

    while True:
        try:
            client = get_docker_client()
            client.ping()
            break
        except DockerException as exc:
            log.warning("Waiting for Docker Engine: %s", exc)
            time.sleep(CHECK_INTERVAL)

    log.info("Connected to Docker Engine.")

    while True:
        try:
            scan_and_start_created(client)
        except DockerException as exc:
            log.error("Docker API unavailable; will retry: %s", exc)
            try:
                client.close()
            except Exception:
                pass
            time.sleep(CHECK_INTERVAL)
            try:
                client = get_docker_client()
                client.ping()
                log.info("Reconnected to Docker Engine.")
            except DockerException as reconnect_exc:
                log.warning("Docker is still unavailable: %s", reconnect_exc)
                continue
        except Exception:
            log.exception("Unexpected watchdog error; continuing.")

        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
