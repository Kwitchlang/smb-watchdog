# SMB-Watchdog 1.1

## Labels

Add to each SMB-dependent application:

```yaml
labels:
  - "smb.watchdog=true"
  - "smb.restarterror=255,128"
```

`smb.watchdog=true` opts the container into discovery.
`smb.restarterror` is a comma-separated allow-list of exit codes for retrying
containers in Docker's `exited` state. Containers in `created` are always
eligible. Other states are ignored.

## Important manual-stop warning

Docker cannot reliably distinguish a manually stopped container from an
application crash when both produce the same exit code. If you manually stop a
labelled container and its exit code is in `smb.restarterror`, this watchdog
may start it again. Do not include exit codes commonly produced by your
intentional stop operation. Test this with your applications.

## Ping and SMB checks

TCP port 445 is always required. `PING_ENABLED=true` enables an additional
ICMP ping. `PING_REQUIRED=false` makes ping informational only, because some
networks block ICMP while SMB works. Set `PING_REQUIRED=true` only if you know
ICMP is allowed. The Compose file adds `NET_RAW` for ping.

A reachable TCP port does not prove a particular share is mountable. Docker's
actual CIFS mount is still the definitive test; failed starts are logged and
retried after the cooldown.

## Retry behaviour

- `created`: retry.
- `exited` with an allow-listed code: retry.
- `exited` with any other code: ignore.
- `running`, `restarting`, `paused`, `dead`: ignore.
- Per-container retry cooldown defaults to 30 seconds.
- Cooldown is in memory and resets if the watchdog restarts.
- Newly deployed labelled containers are discovered automatically.

## Environment variables

| Variable | Default | Meaning |
|---|---|---|
| SMB_HOST | 10.10.1.1 | TrueNAS host |
| SMB_PORT | 445 | SMB TCP port |
| CHECK_INTERVAL | 10 | Scan interval, seconds |
| CONNECT_TIMEOUT | 2 | Network timeout |
| CONTAINER_LABEL | smb.watchdog | Discovery label key |
| CONTAINER_LABEL_VALUE | true | Discovery label value |
| RESTART_ERROR_LABEL | smb.restarterror | Exit-code label key |
| RETRY_COOLDOWN | 30 | Minimum seconds between attempts |
| PING_ENABLED | true | Run ICMP ping |
| PING_REQUIRED | false | Require ping success as well as TCP |
| LOG_LEVEL | INFO | Logging level |

## Security

Docker socket access grants extensive control over the Docker Engine and is
effectively root-equivalent. Only deploy a trusted image and protect access
to the Docker host and watchdog configuration.
