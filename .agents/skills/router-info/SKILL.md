---
name: router-info
description: Read and manage the home router (TP-Link Archer VR600, Router Info dashboard) through its MCP server — devices, who is online or downloading, traffic history, WE quota, speed limits, quotas, website blocks, bans, Wi-Fi, DNS/NextDNS, port forwards, live connections, slow-internet diagnosis. Use when the user asks about their home network, internet, Wi-Fi or router.
---

# Router Info (home router)

The router at `192.168.1.1` runs **Router Info**, whose MCP server
(`router-info`, `http://192.168.1.1:8080/api/mcp`) exposes the router as tools,
resources and prompts. Its source is `~/projects/router-info`.

## Using it

- Prefer the `router-info` MCP tools (`mcp__router-info__*`) over scraping the
  dashboard or SSH. Start broad with `get_overview` or `list_devices`, then narrow.
- Devices are identified by MAC address; tools also accept an exact device name.
- Units: rates are **bytes/s**, totals **bytes**, speed limits **kbit/s**
  (1 Mbps = 1000). Present them readably.
- Days, quotas and history use **Africa/Cairo** time.
- Resources (`router://overview`, `router://devices`, `router://security`,
  `router://isp`, `router://devices/{device}/history`, …) are good context to
  attach; prompts (`diagnose_slow_internet`, `usage_report`, `security_review`,
  `limit_device`, `new_device_check`) are ready-made workflows.

Common questions:

| Question | Tools |
| --- | --- |
| Who is online / using bandwidth now? | `list_devices` (onlineOnly), `get_recent_traffic` |
| Who used the most data? | `get_traffic_history`, `list_groups` |
| Why is the internet slow? | `get_overview` (DSL sync, SNR, errors), `get_recent_traffic`, `list_connections`, `run_network_test`, `get_isp_usage` |
| How much WE quota is left? | `get_isp_usage` |
| What is this device talking to? | `list_connections` |
| Block a site / app | `set_website_block` (router), or `change_nextdns` when NextDNS is in use |
| Limit a device | `set_speed_limit`, `set_quota`, `set_full_speed`, `set_internet_paused` |

## Rules

- **Read before changing.** Gather current values, say what will change, and
  change only what was asked, with the least drastic option (a speed limit
  before a pause, a pause before a ban).
- **Never call `restart_router` unless the user explicitly asks for a restart
  in this conversation** — every device loses internet for ~2 minutes. The
  same goes for anything that triggers a reboot.
- `run_shell_command` runs as root on the router: diagnostics only (logs,
  routes, `/proc`), never to read credentials or to change settings a tool covers.
- Pass on any warning a tool returns (e.g. NextDNS connected but not in use).
- Firmware/Router Info updates are out of reach by design; do not look for
  workarounds.

## If the server is missing or refuses

- Not listed in `claude mcp list`: register it (the token is read from the
  agenix secret by the headers helper):

  ```bash
  claude mcp add-json --scope user router-info \
    '{"type":"http","url":"http://192.168.1.1:8080/api/mcp","headersHelper":"'"$HOME"'/.local/bin/router-info-mcp-headers"}'
  ```

- `401`: the token was revoked or the secret is missing. Create a new token in
  the dashboard (Ask anything → settings → **AI agents (MCP)**), store it with
  `just secret edit router-info-agent-token` in `~/system-conf`, and rebuild.
- A changing tool answers "can only read": the token is read-only; ask the
  user before switching to a token that can change things.
- `403`: requests must come from the LAN to exactly `192.168.1.1:8080`.
- Connection refused: Router Info is down; tell the user rather than
  restarting anything.
