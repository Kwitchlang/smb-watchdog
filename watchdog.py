#!/usr/bin/env python3
import logging
import os
import socket
import subprocess
import time

import docker
from docker.errors import APIError, DockerException, NotFound

LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
SMB_HOST = os.getenv("SMB_HOST", "10.10.1.1")
SMB_PORT = int(os.getenv("SMB_PORT", "445"))
CHECK_INTERVAL = max(2, int(os.getenv("CHECK_INTERVAL", "10")))
CONNECT_TIMEOUT = max(1, float(os.getenv("CONNECT_TIMEOUT", "2")))
CONTAINER_LABEL = os.getenv("CONTAINER_LABEL", "smb.watchdog")
CONTAINER_LABEL_VALUE = os.getenv("CONTAINER_LABEL_VALUE", "true")
RESTART_ERROR_LABEL = os.getenv("RESTART_ERROR_LABEL", "smb.restarterror")
RETRY_COOLDOWN = max(0, int(os.getenv("RETRY_COOLDOWN", "30")))
PING_ENABLED = os.getenv("PING_ENABLED", "true").lower() in ("1", "true", "yes", "on")
PING_REQUIRED = os.getenv("PING_REQUIRED", "false").lower() in ("1", "true", "yes", "on")

logging.basicConfig(level=LOG_LEVEL,
                    format="%(asctime)s %(levelname)s %(message)s",
                    datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger("smb-watchdog")
last_attempt = {}
last_smb_status = None


def ping_host():
    if not PING_ENABLED:
        return None
    try:
        result = subprocess.run(
            ["ping", "-c", "1", "-W", str(max(1, int(CONNECT_TIMEOUT))), SMB_HOST],
            capture_output=True, text=True, timeout=CONNECT_TIMEOUT + 2, check=False
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired) as exc:
        log.debug("Ping to %s failed: %s", SMB_HOST, exc)
        return False


def smb_port_reachable():
    try:
        with socket.create_connection((SMB_HOST, SMB_PORT), timeout=CONNECT_TIMEOUT):
            return True
    except OSError as exc:
        log.debug("SMB endpoint %s:%s unavailable: %s", SMB_HOST, SMB_PORT, exc)
        return False


def check_truenas():
    ping_ok = ping_host()
    tcp_ok = smb_port_reachable()
    # TCP/445 is always required. ICMP is advisory unless explicitly required.
    ready = tcp_ok and (not PING_REQUIRED or ping_ok is True)
    return ready, ping_ok, tcp_ok


def get_docker_client():
    return docker.DockerClient(
        base_url=os.getenv("DOCKER_HOST", "unix:///var/run/docker.sock"),
        timeout=10
    )


def restart_codes(container):
    raw = container.labels.get(RESTART_ERROR_LABEL, "")
    codes = set()
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            code = int(part)
            if 0 <= code <= 255:
                codes.add(code)
            else:
                log.warning("%s: invalid exit code %r in %s (valid range 0-255)",
                            container.name, part, RESTART_ERROR_LABEL)
        except ValueError:
            log.warning("%s: invalid value %r in %s; use comma-separated integers",
                        container.name, part, RESTART_ERROR_LABEL)
    return codes


def eligibility(container):
    state = container.attrs.get("State", {})
    status = state.get("Status", container.status)

    if status == "created":
        return True, "state=created"

    if status == "exited":
        code = state.get("ExitCode")
        allowed = restart_codes(container)
        if code in allowed:
            return True, f"exit_code={code}"
        return False, f"exit_code={code} not in {sorted(allowed)}"

    return False, f"state={status}"


def scan_and_start(client):
    global last_smb_status

    containers = client.containers.list(
        all=True,
        filters={"label": [f"{CONTAINER_LABEL}={CONTAINER_LABEL_VALUE}"]}
    )

    eligible = []
    for container in containers:
        try:
            container.reload()
            ok, reason = eligibility(container)
            if ok:
                eligible.append((container, reason))
        except NotFound:
            continue
        except APIError as exc:
            log.warning("Could not inspect %s: %s", container.id[:12], exc)

    if not eligible:
        log.debug("No labelled containers eligible for a start attempt.")
        return

    ready, ping_ok, tcp_ok = check_truenas()
    status_tuple = (ready, ping_ok, tcp_ok)
    if status_tuple != last_smb_status:
        if ready:
            if ping_ok is False and not PING_REQUIRED:
                log.warning("ICMP ping failed, but TCP/%s is reachable; continuing (PING_REQUIRED=false).",
                            SMB_PORT)
            else:
                log.info("TrueNAS readiness checks passed: %s:%s", SMB_HOST, SMB_PORT)
        else:
            log.warning("TrueNAS not ready (ping=%s, TCP/%s=%s); %d container(s) waiting.",
                        "disabled" if ping_ok is None else ("ok" if ping_ok else "failed"),
                        SMB_PORT, tcp_ok, len(eligible))
        last_smb_status = status_tuple

    if not ready:
        return

    now = time.monotonic()
    for container, original_reason in eligible:
        try:
            container.reload()
            ok, reason = eligibility(container)
            if not ok:
                continue

            previous = last_attempt.get(container.id)
            if previous is not None and now - previous < RETRY_COOLDOWN:
                log.debug("%s cooldown: %.1fs remaining", container.name,
                          RETRY_COOLDOWN - (now - previous))
                continue

            log.info("Starting %s (%s; %s).", container.name,
                     container.id[:12], reason or original_reason)
            last_attempt[container.id] = now
            container.start()
            log.info("Docker accepted start request for %s.", container.name)

        except NotFound:
            log.info("Container %s was removed before start.", container.id[:12])
        except APIError as exc:
            log.warning("Start failed for %s (%s): %s. Will retry.",
                        getattr(container, "name", container.id[:12]),
                        container.id[:12], exc)
        except DockerException as exc:
            log.error("Docker error starting %s: %s", container.id[:12], exc)


def main():
    global_client = None
    log.info("Starting SMB-Watchdog: SMB=%s:%s interval=%ss label=%s=%s "
             "restart-label=%s cooldown=%ss ping=%s ping-required=%s",
             SMB_HOST, SMB_PORT, CHECK_INTERVAL, CONTAINER_LABEL,
             CONTAINER_LABEL_VALUE, RESTART_ERROR_LABEL, RETRY_COOLDOWN,
             PING_ENABLED, PING_REQUIRED)

    while True:
        try:
            global_client = get_docker_client()
            global_client.ping()
            break
        except DockerException as exc:
            log.warning("Waiting for Docker Engine: %s", exc)
            time.sleep(CHECK_INTERVAL)

    log.info("Connected to Docker Engine.")
    while True:
        try:
            scan_and_start(global_client)
        except DockerException as exc:
            log.error("Docker API unavailable: %s", exc)
            try:
                global_client.close()
            except Exception:
                pass
            time.sleep(CHECK_INTERVAL)
            try:
                global_client = get_docker_client()
                global_client.ping()
                log.info("Reconnected to Docker Engine.")
            except DockerException as reconnect_exc:
                log.warning("Docker still unavailable: %s", reconnect_exc)
                continue
        except Exception:
            log.exception("Unexpected watchdog error; continuing.")
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
