# SMB Watchdog

A small Docker service that checks whether an SMB server is accepting TCP connections on port 445. When SMB is available, it finds Docker containers labelled `smb.watchdog=true` and starts eligible stopped containers whose exit code is in a configurable allowlist.

It uses the Docker Engine API through `/var/run/docker.sock`. It does **not** mount SMB shares itself.

## Project files

- `watchdog.py` — monitoring and recovery loop
- `Dockerfile` — image definition
- `requirements.txt` — Python dependencies
- `docker-compose.yml` — example watchdog deployment
- `.env.example` — configuration reference

## Build and run

From this directory:

```sh
docker compose up -d --build
docker compose logs -f smb-watchdog
```

Edit the environment values in `docker-compose.yml` before deploying. In Portainer, create a stack from this Compose file or build/push the image to a registry and change the `image:` value.

## Mark containers for monitoring

Add this label to each service that should be considered:

```yaml
services:
  jellyfin:
    image: jellyfin/jellyfin
    restart: "no"
    labels:
      - "smb.watchdog=true"
    volumes:
      - SMB-TVShows:/media/tv
```

The watchdog discovers labelled containers across Compose stacks; they do not need to be in the same Compose project.

**Restart policy:** For strict exit-code control, use `restart: "no"` on managed services. Docker restart policies operate independently and can restart containers without waiting for this watchdog or checking its allowlist. If you retain `unless-stopped` or `always`, Docker may restart a container before the watchdog can inspect its exit code.

## Configuration

| Variable | Default | Meaning |
|---|---:|---|
| `SMB_HOST` | `10.10.1.1` | SMB server hostname or IP |
| `SMB_PORT` | `445` | SMB TCP port |
| `CHECK_INTERVAL` | `10` | Seconds between SMB checks |
| `CONNECT_TIMEOUT` | `3` | TCP connection timeout in seconds |
| `RESTART_DELAY` | `5` | Pause between container start attempts |
| `RETRY_DELAY` | `30` | Minimum seconds between attempts for the same container |
| `SMB_RESTART_EXIT_CODES` | `1,2,125,126,127` | Comma-separated exit-code allowlist |
| `WATCH_LABEL` | `smb.watchdog` | Label key to select |
| `WATCH_LABEL_VALUE` | `true` | Required label value |
| `LOG_LEVEL` | `INFO` | Python log level |

Example custom exit-code list:

```yaml
SMB_RESTART_EXIT_CODES: "1,2,137,143"
```

Only include codes you have decided should trigger a restart. Exit codes are application- and situation-dependent; for example, `137` can indicate an out-of-memory kill, not necessarily an SMB failure.

## Recovery behaviour

1. The watchdog attempts a TCP connection to `SMB_HOST:SMB_PORT`.
2. While SMB is unavailable, it does not start managed containers.
3. Once SMB is available, it queries Docker for containers with the configured label.
4. Running containers are left alone.
5. An `exited` container is started only when its exit code is in the allowlist.
6. A container in `created` state is also attempted, because it may have failed to start (for example, while Docker was mounting a volume). Created containers have no exit code, so they are not filtered by the allowlist.
7. Failed start attempts are logged and retried after `RETRY_DELAY`.

The watchdog checks all labelled containers whenever SMB is available, not just on the first transition from unavailable to available. This lets it recover a container that fails after SMB has already returned.

## Security note

Access to the Docker socket effectively grants control over the Docker daemon and is highly privileged. The `:ro` mount prevents writing to the socket filesystem mount, but **does not** make Docker API access read-only. Use this image only in an environment you trust. For stronger isolation, consider a Docker socket proxy restricted to the container operations this service needs.

## Notes and limitations

- This checks TCP port 445, not an authenticated SMB share mount or file read/write. A port can accept connections while a particular share, credential, or path is still broken.
- The watchdog starts stopped containers; it does not issue `docker restart` against running containers.
- Docker's own restart policy may act before the watchdog. Use `restart: "no"` on managed services if the allowlist must be authoritative.
- The default exit-code list is only an example. Tune it to the actual exit codes observed in your workloads.
