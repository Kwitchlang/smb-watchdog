import logging
import os
import signal
import socket
import sys
import time
from typing import Optional

import docker
from docker.errors import APIError, DockerException, NotFound

def env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer; got {raw!r}") from exc
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}")
    return value

def parse_exit_codes(raw: str) -> set[int]:
    try:
        return {int(item.strip()) for item in raw.split(",") if item.strip()}
    except ValueError as exc:
        raise ValueError(
            "SMB_RESTART_EXIT_CODES must be a comma-separated list of integers"
        ) from exc

SMB_HOST = os.getenv("SMB_HOST", "10.10.1.1")
SMB_PORT = env_int("SMB_PORT", 445)
CHECK_INTERVAL = env_int("CHECK_INTERVAL", 10)
CONNECT_TIMEOUT = env_int("CONNECT_TIMEOUT", 3)
RESTART_DELAY = env_int("RESTART_DELAY", 5, minimum=0)
RETRY_DELAY = env_int("RETRY_DELAY", 30)
EXIT_CODES = parse_exit_codes(os.getenv("SMB_RESTART_EXIT_CODES", "1,2,125,126,127"))
LABEL = os.getenv("WATCH_LABEL", "smb.watchdog")
LABEL_VALUE = os.getenv("WATCH_LABEL_VALUE", "true")

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stdout,
)
log = logging.getLogger("smb-watchdog")

running = True
last_attempt: dict[str, float] = {}

def stop_handler(signum, frame):
    global running
    log.info("Shutdown signal received")
    running = False

signal.signal(signal.SIGTERM, stop_handler)
signal.signal(signal.SIGINT, stop_handler)

def smb_available() -> bool:
    """Check TCP reachability of the SMB service, not ICMP reachability."""
    try:
        with socket.create_connection(
            (SMB_HOST, SMB_PORT), timeout=CONNECT_TIMEOUT
        ):
            return True
    except OSError as exc:
        log.debug("SMB check failed: %s", exc)
        return False

def get_exit_code(container) -> Optional[int]:
    container.reload()
    state = container.attrs.get("State", {})
    code = state.get("ExitCode")
    return int(code) if code is not None else None

def recover_containers(client: docker.DockerClient) -> None:
    try:
        containers = client.containers.list(
            all=True,
            filters={"label": f"{LABEL}={LABEL_VALUE}"},
        )
    except DockerException:
        log.exception("Could not list Docker containers")
        return

    for container in containers:
        if not running:
            break

        try:
            container.reload()
            status = container.status
            name = container.name

            # Never interrupt a running container or interfere with transitional states.
            if status == "running":
                continue
            if status not in ("exited", "created"):
                log.debug("Skipping %s: state is %s", name, status)
                continue

            exit_code = get_exit_code(container) if status == "exited" else None
            if status == "exited" and exit_code not in EXIT_CODES:
                log.info(
                    "Skipping %s: exit code %s is not in configured list %s",
                    name, exit_code, sorted(EXIT_CODES),
                )
                continue

            now = time.monotonic()
            previous_attempt = last_attempt.get(container.id, 0)
            if now - previous_attempt < RETRY_DELAY:
                continue

            reason = f"exit code {exit_code}" if exit_code is not None else "created state"
            log.warning("Starting labelled container %s (%s)", name, reason)
            last_attempt[container.id] = now

            try:
                container.start()
                log.info("Start request succeeded for %s", name)
            except APIError as exc:
                # Keep the retry timestamp so a failing mount/start does not hammer Docker.
                log.error("Could not start %s: %s", name, exc)

            if RESTART_DELAY:
                time.sleep(RESTART_DELAY)

        except NotFound:
            log.info("Container disappeared during recovery; skipping")
        except DockerException:
            log.exception("Docker error while processing container %s", container.name)
        except Exception:
            log.exception("Unexpected error while processing a container")

def main() -> None:
    log.info(
        "SMB Watchdog starting. Target=%s:%s interval=%ss label=%s=%s exit_codes=%s",
        SMB_HOST, SMB_PORT, CHECK_INTERVAL, LABEL, LABEL_VALUE, sorted(EXIT_CODES),
    )

    try:
        client = docker.from_env()
        client.ping()
        log.info("Connected to Docker Engine")
    except DockerException:
        log.exception("Could not connect to Docker Engine; check Docker socket access")
        raise

    smb_was_available = False

    while running:
        available = smb_available()

        if not available:
            if smb_was_available:
                log.warning("SMB service became unavailable")
            else:
                log.warning("SMB service unavailable at %s:%s", SMB_HOST, SMB_PORT)
            smb_was_available = False
        else:
            if not smb_was_available:
                log.info("SMB service is available; checking labelled containers")
            smb_was_available = True
            recover_containers(client)

        # Sleep in small increments so SIGTERM is handled promptly.
        remaining = CHECK_INTERVAL
        while running and remaining > 0:
            time.sleep(min(1, remaining))
            remaining -= 1

    client.close()
    log.info("SMB Watchdog stopped")

if __name__ == "__main__":
    main()
