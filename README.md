# SMB-Watchdog

A standalone Docker service that retries SMB-dependent containers across all
Compose/Portainer stacks.

This version is based on the previously working project structure and Docker
SDK implementation.

## Deploy

1. Put `compose.yaml`, `Dockerfile`, and `watchdog.py` in the same directory
   on the Docker host.
2. Configure the environment values in `compose.yaml`.
3. Deploy the Compose project (or create a Portainer stack using these files).
4. Check the `SMB-Watchdog` container logs.

The watchdog itself has no SMB volume mounts.

## Mark an application as SMB-dependent

The default label is retained from the original project:

```yaml
services:
  Jellyfin:
    image: linuxserver/jellyfin
    restart: "no"
    labels:
      - "requires.truenas=true"
    volumes:
      - SMB-TVShows:/tv
```

The label key and value are configurable through `CONTAINER_LABEL` and
`CONTAINER_LABEL_VALUE`. If you prefer the label from the original request,
set `CONTAINER_LABEL: "smb.watchdog"` and use:

```yaml
labels:
  - "smb.watchdog=true"
```

Do not add `depends_on` for the watchdog. It discovers labelled containers
through the Docker Engine API, regardless of which Compose project created them.

## Behaviour

- Containers in the `created` state are retried whenever SMB TCP port 445 is
  reachable. This preserves the original CIFS mount-failure recovery behaviour.
- Containers in the `exited` state are started only when their exit code is in
  `SMB_RESTART_EXIT_CODES`.
- `running` containers and transitional states are left alone.
- Exit codes not in the configured list are ignored.
- Newly created, labelled containers are discovered automatically.
- The watchdog does not delete, recreate, or modify containers.
- If a start fails because the CIFS mount is not ready, the watchdog logs the
  Docker error and tries again on the next scan.

## Configuration

| Variable | Default | Purpose |
|---|---:|---|
| `SMB_HOST` | `10.10.1.1` | TrueNAS address |
| `SMB_PORT` | `445` | SMB TCP port |
| `CHECK_INTERVAL` | `10` | Seconds between scans |
| `CONNECT_TIMEOUT` | `2` | TCP connection timeout |
| `CONTAINER_LABEL` | `requires.truenas` | Label key |
| `CONTAINER_LABEL_VALUE` | `true` | Label value |
| `SMB_RESTART_EXIT_CODES` | `1,2,125,126,127` | Comma-separated exit-code allowlist for exited containers |
| `LOG_LEVEL` | `INFO` | Python log level |

Example:

```yaml
SMB_RESTART_EXIT_CODES: "1,2,137,143"
```

Only include codes that you want the watchdog to recover. Exit codes are
application- and situation-dependent. For example, `137` can indicate an
out-of-memory kill, not necessarily an SMB-related failure. Exit code `0` is
not included by default.

## Important restart-policy note

Docker restart policies operate independently of this watchdog. If a managed
container uses `restart: always` or `restart: unless-stopped`, Docker may
restart it itself, without checking this exit-code allowlist.

If you want this watchdog's exit-code list to be authoritative for exited
containers, use `restart: "no"` on those managed services. The watchdog can
then start a stopped container only when its exit code is allowed (or when it
is in the `created` state following a failed initial start/mount).

A manually stopped container may have an exit code that is also in your
allowlist. Docker does not provide a reliable distinction between every
administrator stop and every application failure based on exit code alone.
Choose the allowlist accordingly.

## Important notes

1. The watchdog checks TCP port 445, not SMB share authentication or file
   access. The actual Docker start/mount is the definitive test.
2. The Docker socket grants extensive control over the Docker Engine and is
   effectively root-equivalent. Protect access to it.
3. Test with one non-critical SMB-dependent container before labelling all
   production containers.
