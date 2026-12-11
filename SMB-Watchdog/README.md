# SMB-Watchdog

A standalone Docker service that retries SMB-dependent containers across all
Compose/Portainer stacks.

## Deploy

1. Put `compose.yaml`, `Dockerfile`, and `watchdog.py` in the same directory
   on the Docker host.
2. Deploy the Compose project (or create a Portainer stack using these files).
3. Check the `SMB-Watchdog` container logs.

The watchdog itself has no SMB volume mounts.

## Mark an application as SMB-dependent

Add this label to the service in its own Compose/Portainer stack:

```yaml
services:
  Jellyfin:
    image: linuxserver/jellyfin
    restart: always
    labels:
      - "requires.truenas=true"
    volumes:
      - SMB-TVShows:/tv
```

Do not add `depends_on` for the watchdog. The watchdog discovers labelled
containers through the Docker Engine API, regardless of which Compose project
created them.

## Behaviour and safety

- Only containers whose Docker state is `created` are retried.
- `running` containers are left alone.
- `exited` containers are deliberately ignored. This avoids restarting
  containers that an administrator intentionally stopped.
- The watchdog checks TCP port 445, then asks Docker to start eligible
  containers. If the actual CIFS mount fails, it logs the error and retries
  on the next scan.
- Newly created, labelled containers are discovered automatically.
- The watchdog does not delete, recreate, or modify containers.

## Configuration

Environment variables:

| Variable | Default | Purpose |
|---|---:|---|
| `SMB_HOST` | `10.10.1.1` | TrueNAS address |
| `SMB_PORT` | `445` | SMB TCP port |
| `CHECK_INTERVAL` | `10` | Seconds between scans |
| `CONNECT_TIMEOUT` | `2` | TCP connection timeout |
| `CONTAINER_LABEL` | `requires.truenas` | Label key |
| `CONTAINER_LABEL_VALUE` | `true` | Label value |
| `LOG_LEVEL` | `INFO` | Python log level |

## Important notes

1. Mount failures are retried only while Docker reports the container state as
   `created`. This matches the reported CIFS start-failure case.
2. A container that is `exited` for another reason is not automatically
   restarted by this watchdog. Docker's own restart policy remains responsible
   for containers that have successfully started and subsequently exit.
3. The Docker socket grants extensive control over the Docker Engine and is
   effectively root-equivalent. Only deploy this trusted image and protect
   access to the socket.
4. This checks SMB TCP reachability first, not share authentication. The
   actual Docker start/mount is the definitive test; failed attempts are logged
   and retried.
5. Test with one non-critical SMB-dependent container before labelling all
   production containers.
