#!/usr/bin/env python3
"""
SMB-Watchdog

Finds containers marked with the configured Docker label.

Containers in the "created" state are retried when the SMB TCP endpoint is
reachable. Containers in the "exited" state are started only when their exit
code is included in SMB_RESTART_EXIT_CODES.

The watchdog does not mount SMB shares itself. Docker performs the configured
CIFS volume mount when a container is started.
"""

import logging
import os
import socket
import time

import docker
from docker.errors import APIError, DockerException, NotFound

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
SMB_HOST = os.getenv("SMB_HOST", "10.10.1.1")
SMB_PORT = int(os.getenv("SMB_PORT", "445"))
CHECK_INTERVAL = max(2, int(os.getenv("CHECK_INTERVAL", "10")))
CONNECT_TIMEOUT = max(1, float(os.getenv("CONNECT_TIMEOUT", "2")))
LABEL_KEY = os.getenv("CONTAINER_LABEL", "requires.truenas")
LABEL_VALUE = os.getenv("CONTAINER_LABEL_VALUE", "true")

# Comma-separated exit codes. An empty value disables exited-container recovery.
EXIT_CODES_RAW = os.getenv("SMB_RESTART_EXIT_CODES", "1,2,125,126,127")
try:
    RESTART_EXIT_CODES = {
        int(code.strip())
        for code in EXIT_CODES_RAW.split(",")
        if code.strip()
    }
except ValueError as exc:
    raise ValueError(
        "SMB_RESTART_EXIT_CODES must be a comma-separated list of integers"
    ) from exc

logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("smb-watchdog")


def smb_port_reachable() -> bool:
    """Return True when the TrueNAS SMB TCP port accepts a connection."""
    try:
        with socket.create_connection(
            (SMB_HOST, SMB_PORT), timeout=CONNECT_TIMEOUT
        ):
            return True
    except OSError as exc:
        log.debug(
            "SMB endpoint %s:%s is not reachable: %s",
            SMB_HOST, SMB_PORT, exc,
        )
        return False


def get_docker_client():
    docker_host = os.getenv("DOCKER_HOST", "unix:///var/run/docker.sock")
    return docker.DockerClient(base_url=docker_host, timeout=10)


def get_container_exit_code(container):
    """Read the most recent exit code after refreshing container state."""
    container.reload()
    state = container.attrs.get("State", {})
    exit_code = state.get("ExitCode")
    return int(exit_code) if exit_code is not None else None


def scan_and_start_eligible(client) -> None:
    # Docker performs label filtering across all Compose/Portainer projects.
    containers = client.containers.list(
        all=True,
        filters={"label": [f"{LABEL_KEY}={LABEL_VALUE}"]},
    )

    eligible = []

    for container in containers:
        try:
            container.reload()
            status = container.status

            if status == "created":
                # Preserve the original CIFS mount-failure recovery behaviour.
                eligible.append((container, "created", None))

            elif status == "exited":
                exit_code = get_container_exit_code(container)

                if exit_code in RESTART_EXIT_CODES:
                    eligible.append((container, "exited", exit_code))
                else:
                    log.debug(
                        "Skipping %s (%s): exited with code %s, not in "
                        "configured list %s.",
                        container.name,
                        container.id[:12],
                        exit_code,
                        sorted(RESTART_EXIT_CODES),
                    )

            # Running and transitional states are deliberately left alone.

        except NotFound:
            # A stack may have removed/recreated this container during the scan.
            continue
        except APIError as exc:
            log.warning(
                "Could not inspect container %s: %s",
                container.id[:12], exc,
            )

    if not eligible:
        log.debug("No labelled containers currently require recovery.")
        return

    if not smb_port_reachable():
        log.info(
            "TrueNAS SMB is not reachable at %s:%s; %d container(s) waiting.",
            SMB_HOST, SMB_PORT, len(eligible),
        )
        return

    log.info(
        "TrueNAS SMB TCP port is reachable. Checking %d eligible container(s).",
        len(eligible),
    )

    for container, previous_status, exit_code in eligible:
        try:
            # Refresh immediately before start in case Portainer or a user changed it.
            container.reload()

            if container.status not in ("created", "exited"):
                continue

            # Re-check exit code in case the container changed after discovery.
            if container.status == "exited":
                current_exit_code = get_container_exit_code(container)
                if current_exit_code not in RESTART_EXIT_CODES:
                    log.info(
                        "Skipping %s: exit code changed to %s.",
                        container.name, current_exit_code,
                    )
                    continue
                exit_code = current_exit_code

            name = container.name
            if previous_status == "exited":
                log.warning(
                    "Starting %s (%s) after exit code %s.",
                    name, container.id[:12], exit_code,
                )
            else:
                log.info(
                    "Attempting to start %s (%s) from Created state.",
                    name, container.id[:12],
                )

            # start() works for both Created and Exited containers.
            container.start()
            log.info("Start request succeeded for %s.", name)

        except NotFound:
            log.info(
                "Container %s was removed before it could be started.",
                container.id[:12],
            )
        except APIError as exc:
            # Expected if the CIFS mount/share is still unavailable.
            # Created containers remain eligible on the next scan. Exited
            # containers are retried on the next scan if their exit code matches.
            log.warning(
                "Could not start %s (%s): %s. Will retry.",
                getattr(container, "name", container.id[:12]),
                container.id[:12],
                exc,
            )
        except DockerException as exc:
            log.error(
                "Docker error while starting %s: %s",
                container.id[:12], exc,
            )


def main() -> None:
    log.info(
        "SMB-Watchdog starting. Target=%s:%s, interval=%ss, "
        "label=%s=%s, restart_exit_codes=%s",
        SMB_HOST,
        SMB_PORT,
        CHECK_INTERVAL,
        LABEL_KEY,
        LABEL_VALUE,
        sorted(RESTART_EXIT_CODES),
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
            scan_and_start_eligible(client)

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
