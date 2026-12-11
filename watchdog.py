
import os
import time
import socket
import logging
import docker

# Configuration
SMB_HOST = os.getenv("SMB_HOST", "10.10.1.1")
SMB_PORT = int(os.getenv("SMB_PORT", "445"))
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "10"))
RESTART_DELAY = int(os.getenv("RESTART_DELAY", "5"))
RETRY_DELAY = int(os.getenv("RETRY_DELAY", "30"))

EXIT_CODES = {
    int(code.strip())
    for code in os.getenv(
        "SMB_RESTART_EXIT_CODES", "1,2,125,126,127"
    ).split(",")
    if code.strip()
}

LABEL = "smb.watchdog"
LABEL_VALUE = "true"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

docker_client = docker.from_env()

# Track last restart attempt per container
last_attempt = {}


def smb_available():
    """Check whether the SMB service is accepting connections."""
    try:
        with socket.create_connection(
            (SMB_HOST, SMB_PORT), timeout=3
        ):
            return True
    except (OSError, TimeoutError):
        return False


def recover_containers():
    """Find and recover labelled containers."""

    containers = docker_client.containers.list(
        all=True,
        filters={"label": f"{LABEL}={LABEL_VALUE}"}
    )

    for container in containers:
        try:
            container.reload()

            status = container.status
            name = container.name

            # Never interfere with running containers
            if status == "running":
                continue

            # Only process stopped or created containers
            if status not in ("exited", "created"):
                continue

            # Avoid repeatedly attempting failed starts
            now = time.time()
            if now - last_attempt.get(container.id, 0) < RETRY_DELAY:
                continue

            if status == "exited":
                exit_code = container.attrs["State"]["ExitCode"]

                if exit_code not in EXIT_CODES:
                    logging.info(
                        f"Skipping {name}: exit code {exit_code} "
                        "not in allowed list"
                    )
                    continue

            else:
                exit_code = None

            logging.warning(
                f"Recovering {name}: status={status}, "
                f"exit_code={exit_code}"
            )

            last_attempt[container.id] = now

            container.start()

            logging.info(f"Successfully started {name}")

            time.sleep(RESTART_DELAY)

        except docker.errors.APIError as error:
            logging.error(
                f"Docker API error for {container.name}: {error}"
            )

        except Exception as error:
            logging.exception(
                f"Unexpected error processing {container.name}: {error}"
            )


def main():
    logging.info(
        f"SMB Watchdog starting. "
        f"Target={SMB_HOST}:{SMB_PORT}, "
        f"interval={CHECK_INTERVAL}s, "
        f"exit_codes={sorted(EXIT_CODES)}, "
        f"label={LABEL}={LABEL_VALUE}"
    )

    smb_was_available = False

    while True:
        available = smb_available()

        if not available:
            if smb_was_available:
                logging.warning("SMB server became unavailable!")

            smb_was_available = False

            logging.warning(
                f"SMB unavailable: {SMB_HOST}:{SMB_PORT}"
            )

        else:
            if not smb_was_available:
                logging.info("SMB server is available!")

            smb_was_available = True
            recover_containers()

        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
