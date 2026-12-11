# Running MCP on a server

[`tools/mlog_mcp.py`](../tools/mlog_mcp.py) speaks JSON-RPC over stdin/stdout, which suits clients and tools on the same machine. A server needs a different shape: a long-running process, many clients, and a health check that others can poll. `tools/mlog_mcp_http.py` therefore adds only a **transport layer**; it imports `mlog_mcp.handle`, so the same method table serves both transports.

## Transport shape

```
POST /mcp     JSON-RPC request or batch → 200 with a response; notification (no id) → 202 empty
GET  /health  200 {"ok":true,"name","version","tools":16,"repo","uptime_s","pid"}
GET  /mcp     405 Allow: POST (server push is not provided in this version)
```

Session: the `initialize` response includes `Mcp-Session-Id`. Later requests may send it back, but do not have to; this version does not require it because tools use stateless request/response interactions.

## Security: read this first

**An unauthenticated mlog executor is a remote code execution entry point.** `mlog_sim` executes caller-supplied programs, and `world_js` evaluates JavaScript inside the game server. Therefore:

- The default bind address is `127.0.0.1`.
- Binding to a non-loopback address without `--token` makes the process **refuse to start**. `--insecure` can bypass this; do not use it.
- A container must bind to `0.0.0.0`, so the Dockerfile supplies `--insecure` itself but requires `MLOG_MCP_TOKEN`; without it, the process exits with status 2.

```bash
TOKEN=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
python tools/mlog_mcp_http.py --port 8765 --token "$TOKEN"
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8765/health
```

## Deployment options

| Option | File | When to use it |
|---|---|---|
| systemd | `deploy/mlogent-mcp.service` | A long-running Linux host with the repository at `/opt/mlogent` |
| Docker | `deploy/Dockerfile` | When the JVM should be isolated with the service, or for multiple identical deployments |
| Run directly | `python tools/mlog_mcp_http.py` | LAN debugging or a temporary tunnel such as ngrok |

For all three options, configure the Caddy/nginx reverse proxy described in `deploy/README.md` (TLS terminates at the proxy; increase `proxy_read_timeout` for long calls and turn `proxy_buffering` off).

## Runtime environment

The image **does not include a JVM**, so the simulation portions of `mlog_sim` / `mlog_validate`, along with `mlog_diff` / `mindcode_compile`, return `unsupported_environment`. To use these tools, mount a runtime into the container:

```bash
-e MLOG_JAR=/opt/mlogent/runtime/server-release.jar \
-e MLOG_JAVA=/opt/mlogent/runtime/jdk-21/bin/java \
-e MINDCODE_JAR=/opt/mlogent/runtime/mindcode-3.19.3.jar \
-e MINDCODE_JAVA=/opt/mlogent/runtime/jdk-25/bin/java
```

`mlogsim` requires Java 21+. Mindcode 3.19.3 requires Java 22+ (class 66).
The labeled mlog output from `mlog_extract` also works offline; selecting `format: "mindcode"` requires a Mindcode runtime.

When a runtime is missing, the service still starts and static tools remain available. This degraded mode is intentional, not a failure.

## Client setup

The public service uses `https://mcp.iliary.life/mcp`, with OAuth issuer `https://mcp.iliary.life`. Clients should use the published endpoint; account, token, and permission setup follows the existing service configuration.
In game, `/mcp` opens the client-native link for confirmation and then takes the user to the introduction site. The server console command `mcpguide` prints the public connection instructions and does not reveal account passwords or actual tokens.

```json
{
  "mcpServers": {
    "mlog": {
      "type": "http",
      "url": "https://mcp.example.com/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

If a client supports stdio only and runs locally, use the stdio version (`python tools/mlog_mcp.py`): it needs no port, token, or reverse proxy.

## Multi-user permission profiles

The default `mlog_mcp_http.py` uses a single Bearer token. To assign different permissions and rate limits to different users, use `mlog_mcp_http_profiles.py`; its listener options, static token, and `/mcp` protocol are the same:

```bash
python tools/mlog_mcp_http_profiles.py --bind 127.0.0.1 --port 8765 --token "$MLOG_MCP_TOKEN"
```

It combines the available tools from `mlog_mcp` and `world_mcp`, then filters and rate-limits them using the JSON configuration named by `MLOG_USERS_FILE`. If that variable is unset, it reads `/etc/mlogent/users.json`. The configuration contains `profiles`, `users`, and an optional `static_profile`; user entries store the SHA-256 digest of the authorized password in `password_sha256`:

```json
{
  "static_profile": "runner",
  "profiles": {
    "reader": {"label": "read-only", "rpm": 30, "repo_code": false, "tools": ["mlog_doctor", "mlog_check"]},
    "runner": {"label": "full access", "rpm": 120, "repo_code": true, "tools": ["*"]}
  },
  "users": [
    {"name": "guest", "profile": "reader", "password_sha256": "<sha256>"}
  ]
}
```

`repo_code` is a separate permission for Python source code in the worktree. By default, `reader=false` and `runner=true`; custom profiles default to disabled. Only profiles allowed to call `mlog_kb` and set `repo_code=true` may use `kind=code` or read `repo_python_ast` evidence. Reader can still search the knowledge base and read knowledge evidence by default. Reader's `tools/list` hides `kind=code`, and the server checks permission again when handling search and evidence reads.

Setting `MLOG_OAUTH_PASSWORD` enables OAuth 2.1 Authorization Code + PKCE, dynamic client registration, and refresh tokens. OAuth login passwords are matched against the `users` table; the `MLOG_OAUTH_PASSWORD` environment variable maps to the `runner` profile. `MLOG_OAUTH_BASE` sets the published issuer URL, and `MLOG_OAUTH_STORE` sets the persistent state file. By default, state is written to the repository's `out/oauth_state.json` with file mode `0600`. Preserve this file and the `out/` data when backing up or migrating.

`/revoke` implements the RFC 7009 revocation endpoint; public clients must submit their own `client_id`. Revoking an access or refresh token revokes its entire grant family. Replaying an old refresh token after rotation revokes the whole family, including access tokens already issued to that family. GitHub login uses the `reader` profile by default. `MLOG_GITHUB_PROFILE` can select an exact profile defined in `MLOG_USERS_FILE`. If the configured profile is empty, misspelled, or undefined, GitHub login fails closed instead of silently switching to another profile.

Only an administrator on the server itself can disable a dynamic client. The command disables the client and revokes its authorization codes and tokens:

```bash
MLOG_OAUTH_STORE=/var/lib/mlogent/oauth_state.json \
  python tools/mlog_oauth_admin.py disable-client CLIENT_ID
```

Run this as the MCP service account and set `MLOG_OAUTH_STORE` to the state file actually used by the service. There is no corresponding anonymous HTTP administration endpoint.

### Server Runtime operations diagnostics

Ops tools are available only to an OAuth access token that satisfies all of these conditions: it explicitly contains the `ops:diagnostics` scope; the server's OAuth state contains an administrator-granted identity mapping; the authorization generation is still valid; and the current service instance has an enabled local Gateway configuration. Requesting the scope by itself, Reader or Runner ACLs, in-game player identity, a static MCP password, or an old token does not grant this permission. A dynamic OAuth access token's audience must match the current `MLOG_OAUTH_BASE`.

The repository's Linux HTTP MCP → UDS integration acceptance pins the V1 Runtime commit `2b69ab9b64ac31678ae73a681fd3192d308aea51`, reviewed in Mlogent-Ops PR #2. This contract requires the `degraded` and `accepting_tasks` capabilities and retains the `cleanup_failed` terminal state. Do not use an older Runtime version to bypass these field checks.

An administrator first derives the Ops Runtime subject ID from a verified GitHub numeric user ID or Google OpenID subject, then adds that ID to the Runtime root-owner policy. The subject ID is computed by SHA-256 over a bounded JSON encoding of issuer and subject, with the `mlogent_ops_` prefix; email addresses and display names are not passed to Runtime:

```bash
python tools/mlog_oauth_admin.py ops-subject https://github.com GITHUB_NUMERIC_USER_ID
python tools/mlog_oauth_admin.py ops-subject https://accounts.google.com GOOGLE_OPENID_SUBJECT
```

Grant or revoke the diagnostics scope explicitly in the OAuth state file. Revocation increments the authorization generation, so old access and refresh tokens do not regain Ops permission even if authorization is granted again later. The production OAuth state file must be read and written securely by the MCP service account:

```bash
sudo -u mlog env MLOG_OAUTH_STORE=/opt/mlogent/out/oauth_state.json \
  python tools/mlog_oauth_admin.py grant-ops https://github.com GITHUB_NUMERIC_USER_ID
sudo -u mlog env MLOG_OAUTH_STORE=/opt/mlogent/out/oauth_state.json \
  python tools/mlog_oauth_admin.py revoke-ops https://github.com GITHUB_NUMERIC_USER_ID
```

### Production HTTP deployment entry point

The repository's systemd template `deploy/mlogent-mcp.service` uses `tools/mlog_mcp_http_profiles.py`, which provides both the OAuth/profile dispatcher and the Ops Gateway. `tools/mlog_mcp_http.py` remains the older single-Bearer entry point; the Dockerfile and direct-run example still use it, without OAuth Profiles or Ops by default. Do not replace only one executable while leaving the old systemd `ExecStart` in place.

For a first install or upgrade to the Profiles/Ops entry point, first follow `deploy/README.md` to install or switch to the verified code at `/opt/mlogent`; then install the unit that matches that version and restart. The baseline unit keeps Ops disabled:

```bash
sudo install -D -o root -g root -m 0644 /opt/mlogent/deploy/mlogent-mcp.service \
  /etc/systemd/system/mlogent-mcp.service
sudo systemctl daemon-reload
sudo systemctl restart mlogent-mcp
```

Before upgrading, record `systemctl cat mlogent-mcp` and the current release directory. To roll back, restore the previously verified code and its matching unit, then run `daemon-reload` and `restart`. Do not roll back or overwrite the OAuth state file.

The baseline unit sets the reserved value `MLOG_OPS_SERVICE_INSTANCE=disabled`. The Gateway rejects this instance name and does not read an Ops configuration from the working directory. Ops is enabled only by opting in with a separate systemd drop-in. Public and DP services should use different `MLOG_OPS_SERVICE_INSTANCE` values (for example, `public` and `dp`), should not install the Ops drop-in, and should not pass `MLOG_OPS_GATEWAY_CONFIG`. Even if they share an old `out/ops_gateway.json` in the repository directory, the Gateway does not read that default path. If a service inherits an Ops configuration path, its `service_instance` value must exactly match the process environment.

Install the following read-only example configuration only for a service approved to run Ops. The Gateway requires the configuration path to be absolute and normalized; the file and its direct parent directory must be owned by root or the service UID, and must not be writable by group or other users. The file is opened with `O_NOFOLLOW` and limited to 4 KiB. It does not contain OAuth credentials:

```json
{
  "enabled": true,
  "socket_path": "/run/mlogent-server-runtime/ops.sock",
  "service_instance": "main"
}
```

Apply the configuration and optional drop-in only on a target already approved and configured to run Ops, and only during its approved maintenance window:

```bash
install -o root -g mlog -m 0640 deploy/ops-gateway.example.json /etc/mlogent/ops-gateway.json
install -o root -g root -m 0644 deploy/ops-gateway.env.example /etc/mlogent/ops-gateway.env
install -D -o root -g root -m 0644 deploy/ops-enabled-instance.conf \
  /etc/systemd/system/mlogent-mcp.service.d/ops.conf
systemctl daemon-reload
systemctl restart mlogent-mcp
```

The checked-in MCP systemd template currently specifies `User=mlog` and `Group=mlog`; this describes the template only. Verify the effective identity on the target before using these values. The template does not establish the identity of an ECS task or Compose deployment, and it does not authorize changing a live service identity, volume ownership, or permissions. Any such change requires a separate Ops/ECS compatibility review and an approved maintenance window.

The reviewed Ops unit uses user `mlogent-ops-runtime`, group `mlogent-ops-gateway`, a 0750 RuntimeDirectory, and a 0660 socket; only the optional drop-in adds the MCP process to that connection group. For a target whose MCP service runs as `mlog`, Ops Runtime's `gateway_uid` must match the target's actual `id -u mlog`; Runtime checks it again using peer credentials. On a systemd target where inspection is authorized, compare the active configuration with `ExecStart`, effective UID/groups, drop-in, OAuth state file, and UDS:

```bash
systemctl show mlogent-mcp -p ExecStart -p User -p Group -p SupplementaryGroups -p EnvironmentFiles
id -u mlog
stat -c '%U:%G %a %n' /etc/mlogent/ops-gateway.json \
  /run/mlogent-server-runtime /run/mlogent-server-runtime/ops.sock
```

`/etc/mlogent/mcp.env` holds the OAuth issuer, provider, and static MCP credentials. Keep it root-owned with mode `0600`; systemd reads it before dropping privileges. `MLOG_OAUTH_STORE` should point to `/opt/mlogent/out/oauth_state.json`, which the unit is allowed to write.
Do not put real client secrets, passwords, or tokens in repository examples. Before changing an external ECS unit, Compose file, or other live launch configuration, first read its effective `ExecStart`, user, group, environment files, and UDS ACL from the running host; this repository template alone does not prove that a production instance uses this entry point.

If `MLOG_OPS_GATEWAY_CONFIG` is missing, the instance name does not match, the file is untrusted, or Runtime is unavailable, Ops tools will not appear in `tools/list` for authorized users, and direct calls fail safely. Enable only reviewed read-only actions in the target Runtime's `subjects` mapping. The current integration can request uptime, cpu, memory, disk, processes, network, and service_status, subject to that mapping and target-platform compatibility. In particular, do not assume `network` diagnostics are available on an ECS target; verify its approved Ops Runtime configuration and compatibility before enabling or documenting that capability. Any target-side configuration change requires the corresponding Ops/ECS review and approved maintenance. The Gateway does not expose service_logs.

OAuth tokens are checked against the live token and administrator authorization on every MCP tool discovery and call. If authorization is revoked after a call begins, the Gateway hides the result; an already-submitted synchronous command cannot be rolled back, so its result is treated as unknown and is not retried automatically. After revocation, an asynchronous start attempts to cancel the task it created. Revoking authorization does not prevent Runtime from cleaning up completed tasks.

Ops diagnostics are returned in `structuredContent`. stdout and stderr remain untrusted data; paginated responses preserve the `untrusted`, `truncated`, `eof`, and cursor markers. A non-zero Runtime exit code is returned as task state, not as an MCP protocol failure. request_id deduplication lasts 15 minutes, terminal results are retained for 5 minutes, and a Runtime restart clears in-memory tasks and deduplication records. Do not replay commands when a request result is unknown or the result is `result_expired` or `cleanup_failed`.

To disable Ops, first remove `/etc/systemd/system/mlogent-mcp.service.d/ops.conf`, then run `daemon-reload` and restart the MCP service. Keep the OAuth state file so dynamic clients and administrator grants are not lost. To roll back the whole MCP version, restore the previously verified release directory and its matching unit. The older `tools/mlog_mcp_http.py` entry point provides only the original single-Bearer path, so confirm client compatibility before switching back. A rollback should not change Reader/Runner ACLs or Ops Runtime command policy.

### Architecture and authorization boundaries

The OAuth baseline supports dynamic client registration, Authorization Code + PKCE, refresh-token rotation, `/revoke` token-family revocation, and administrator disabling of dynamic clients (Issue #17). Ops entitlement is a separate issuer/subject authorization generation stored independently; it does not reuse profile fields or ACL wildcards. Authorization codes record the current generation when issued. Access-token issuance and every MCP request check current authorization again. Revocation advances the generation, so an existing access token, refresh token, reused session, or later re-grant cannot restore Ops permission to an old token. OAuth `/revoke` continues to revoke the entire token family immediately through the existing mechanism.

The HTTP handler parses the bearer token first, then passes an OAuth access token to the dispatcher. A static MCP password is not passed as an OAuth token. `tools/list` checks Ops catalog access separately and queries capabilities from Runtime. `tools/call` independently intercepts the seven Ops tool names before profile ACL and game-world dispatch, and derives the subject ID from the verified issuer/subject; it does not accept a subject or scope from tool arguments. Reader ACL, Runner's `*`, Player identity, and Issue #16 Knowledge Runtime authorization remain managed by their existing paths and do not imply Ops entitlement.

The HTTP service uses `ThreadingHTTPServer`, handling each connection on its own thread. The Ops UDS client allows at most 4 concurrent execution requests and reserves 2 additional bounded slots for control requests. It does not queue or automatically retry requests, and separately limits connection time, response-read time, and the overall deadline. The Ops branch returns before scheduling game-world work, so an offline or unhealthy Runtime does not wake the game server; other MCP requests continue through their existing ACL, resource scheduling, and handling paths.

Set `MLOG_USERS_FILE`, `MLOG_GITHUB_PROFILE`, `MLOG_OAUTH_BASE`, `MLOG_OAUTH_STORE`, and `MLOG_OAUTH_PASSWORD` in the service environment file; do not put them in the repository. The count from `/health` under `tools` includes only `mlog_mcp` tools; use MCP `tools/list` for the complete permission-filtered result.

## Operations

- **Health check:** `GET /health` is **cheap** (it does not probe the JVM or run doctor), so it can be called every 10 seconds. To inspect the executor, call the MCP tool `mlog_doctor`.
- **Logs:** one line per request, written to stderr; `--quiet` turns them off. Under systemd, use `journalctl -u mlogent-mcp -f`.
- **Concurrency:** `mlog_sim` runs in a separate process, with a maximum duration of 45 seconds per run. A service process runs one simulation at a time; another concurrent simulation receives `simulation_busy`. Other RPCs can continue during simulation.
- **Power grid:** `mlog_sim` with `power=grid` uses the original in-game power grid. `power_profile` accepts a finite series of `tick` and `power_per_second` points and updates the sandbox power source in the current simulation. See the [tool guide](../tools/README.md).
- **Release and rollback:** record the Git commit or image digest for the deployment package, and keep the previous verified artifact. Query the MCP interface version via `GET /health`'s `version` or `initialize`'s `serverInfo.version`; check the package source in `PACKAGE.txt`. After upgrading, check `/health` and `tools/list`; to roll back, switch to the previous artifact.
- **Blueprint history:** revisions from `mlog_inject` are written by default to `out/_mlog_revisions/` in `mlog-revision/v1` format. In a deployed container, put this directory on a persistent volume or set `MLOG_REVISION_DIR` to a persistent path writable by the service user. Records contain the original blueprint and check results; retain and back them up when switching service versions. Operators currently clean up records as needed.
- **Rate limits and isolation:** the reverse proxy can use nginx `limit_req` to limit request rates. The profiles entry point filters tools and applies rate limits per user, but all profiles still share one process and the `out/` directory; it does not provide filesystem tenant isolation. Deploy separate instances when isolation is required.

## Differences from the stdio version

| | stdio (`mlog_mcp.py`) | HTTP (`mlog_mcp_http.py`) |
|---|---|---|
| Client location | Same host | Any host |
| Authentication | Determined by the process that starts it | Bearer token |
| Concurrency | Single stream | Multiple connections; simulations run separately from other RPCs |
| Health check | None | `GET /health` |
| Code | Current MCP tool table | The same `handle()` and tool table |

Tests are under `tests/mcphttp/` (no JVM required) and cover transport, authentication, simulation input checks, timeouts, and concurrency.
