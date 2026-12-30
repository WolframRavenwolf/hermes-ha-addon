# Hermes Agent Home Assistant Add-on

> The self-improving AI agent built by Nous Research. Home Assistant add-on by Wolfram Ravenwolf.

[![Hermes Agent running in Home Assistant](hermes-ha-addon.png)](https://github.com/WolframRavenwolf/hermes-ha-addon/releases/download/v1.0.0/hermes-ha-addon.mp4)

[Hermes Agent](https://hermes-agent.nousresearch.com/) packaged as a [Home Assistant](https://home-assistant.io/) add-on/app. Persistent AI agent with memory, self-improving skills, multi-platform messaging, and a plugin architecture for custom tools.

## Features

- **Persistent memory** -- SQLite FTS5 long-term memory that survives restarts
- **Self-improving skills** -- agent learns and creates new capabilities over time
- **Multi-platform messaging** -- Telegram, Discord, WhatsApp, and more via the gateway
- **OpenAI-compatible API** -- connect any chat frontend ([Open WebUI](https://github.com/open-webui/open-webui), [SillyTavern](https://github.com/SillyTavern/SillyTavern), etc.) via `/v1/`
- **Hermes Desktop backend** -- opt-in remote backend for the official Hermes Desktop app on a dedicated port
- **Plugin architecture** -- custom tools, commands, and hooks without forking
- **Self-modifiable source** -- editable install lets the agent read and modify its own code
- **Web dashboard** -- browser-based management UI for config, API keys, sessions, analytics, logs, cron, and skills
- **Persistent web terminal** -- full CLI access via tmux-backed ttyd through the Home Assistant sidebar
- **HTTP + HTTPS** -- direct LAN access with auto-generated TLS certificates
- **Full persistence** -- source code, venv, Homebrew, npm, Go, and all agent data survive add-on updates

## Installation

1. Add this repository to Home Assistant: **Settings > Apps > Install app > ⋮ > Repositories**
2. Paste the repository URL and click **Add**
3. Find **Hermes Agent** in the store and click **Install**
4. Start the add-on and open **Hermes Agent** from the sidebar
5. The setup wizard runs automatically -- configure your model and API keys

## Configuration

Add-on-level options are configured in the Home Assistant UI (Settings > Apps > Hermes Agent > Configuration):

| Option                | Default                                            | Description                                                                     |
| --------------------- | -------------------------------------------------- | ------------------------------------------------------------------------------- |
| `git_url`             | `https://github.com/NousResearch/hermes-agent.git` | Git repository URL (clear to reset to default)                                  |
| `git_ref`             |                                                    | Branch or tag for initial clone (empty = published Stable release for official URL; custom URL uses its default branch) |
| `git_token`           |                                                    | Token for private repos + exported as `GITHUB_TOKEN` for gh CLI                 |
| `auto_update`         | `false`                                            | Update shared source at startup using the selected channel on official blank-ref checkouts; see below |
| `hass_url`            | `http://homeassistant.local:8123`                  | Home Assistant URL for API access                                               |
| `homeassistant_token` |                                                    | Long-lived access token for Home Assistant API integration                      |
| `enable_dashboard`    | `false`                                            | Enable web dashboard on direct HTTP/HTTPS ports                                 |
| `enable_terminal`     | `false`                                            | Enable web terminal on direct HTTP/HTTPS ports                                  |
| `enable_api`          | `false`                                            | Enable the OpenAI-compatible API server; requires a non-placeholder access password of at least 16 safe ASCII characters |
| `enable_desktop_backend` | `false`                                         | Enable the official Hermes Desktop remote backend on container port 9119        |
| `enable_webapp`       | `false`                                            | Enable the primary Hermes Webapp at /webapp/ through ingress and direct HTTP/HTTPS; optional direct port 9120 |
| `access_password`     |                                                    | Password for HTTP/HTTPS, native Dashboard/Webapp sign-in, API, and Hermes Desktop access (username: `hermes`); enabled API keys use printable ASCII excluding single-quote, backslash, and dotenv interpolation syntax |
| `env_vars`            | `OPENROUTER_API_KEY` (example)                     | Hermes `.env` variables; names must be shell-variable identifiers and values must be single-line |
| `hermes_home`         | `.hermes`                                          | Single-profile mode: agent profile directory (relative to ~). Ignored if `profiles` is non-empty |
| `profiles`            | `[]`                                               | Multi-profile mode: list of profile directories run concurrently. First entry is the primary |
| `profiles_base`       | `.hermes/profiles`                                 | Default parent dir for non-dotted profile names. Entries starting with `.` are taken as-is (legacy `.hermes` keeps working). Set to empty to disable the prefix |
| `profile_env_vars`    | `[]`                                               | Per-profile `.env` overrides: each entry is `{profile, name, value}` where `profile` matches a directory in `profiles` |

API keys can be configured in two places: `env_vars` above (convenient, via Home Assistant UI) or each profile's `.env` directly (full list, via terminal or `hermes setup`). Environment names must be standard shell-variable identifiers, and configured values must not contain CR or LF. Non-empty top-level `env_vars` are written to every profile's `.env` on each start, overriding existing entries. Each `profile_env_vars.profile` must exactly match an entry in `profiles`; matching entries layer on top of the shared set.

### Hermes source updates

The add-on version and the persisted Hermes source checkout have separate update paths. Updating the add-on replaces its packaged scripts; `auto_update` controls source updates at startup and defaults to `false`. All profiles share one checkout and add-on-managed Python environment.

For the official `git_url` with empty `git_ref`, a fresh install clones the latest **published stable GitHub release** (`vX.Y.Z`), verifies its tag and commit against the official origin, and stops if the release cannot be verified. It does not fall back to `main`. An existing checkout is not switched merely by upgrading the add-on. With `auto_update: false`, no source update is attempted.

With `auto_update: true` on an existing official blank-ref checkout, the add-on consults the checkout's native Hermes source-channel resolver before its ordinary Python/venv installation and before gateways start. A saved `hermes update --set-channel main`, `stable`, or other supported channel in any configured profile applies to the shared checkout; conflicting explicit choices stop startup and name the affected profile homes. No profile config is rewritten. An unchosen default follows Stable **forward only**: a checkout already newer than the latest published release stays where it is. An explicitly saved Stable choice can select an older stable release. Local source changes hold the update with a warning and startup continues with the retained source; the add-on does not discard or automatically reconcile user edits, including edits to its generated patches. When the add-on's own unmodified dashboard compatibility patches are the only local changes, it restores them before the update and re-applies them after it. The add-on still owns the shared venv and gateways; it does not run the full `hermes update` lifecycle or migrate its package manager.

For an existing official checkout, a source lookup or fetch failure before an update is applied holds the update with a warning and starts the retained source. The updater fetches only a needed target instead of the entire tag tree; for a Stable release it adds just that release's tag so `hermes --version` reports the release, and a failed tag fetch only prints a warning. Conflicting profile choices, invalid release metadata or identity, and unresolved Git conflicts still stop startup. If an update is held because of local changes, inspect and reconcile those changes in the source checkout before retrying; setting `auto_update: false` disables automatic retries. A fresh installation without a usable checkout must obtain and verify its source before it can start.

Older official checkouts without Hermes' native source-channel API still follow a verified published Stable release (forward-only unless Stable was explicitly saved); an explicit `main` selection follows the main branch. If the release lookup is unavailable, the update is held with a warning and startup continues with the existing source. A saved non-Stable channel on an old checkout cannot be resolved without the native API: startup warns and retains the existing checkout. Manually upgrade to a current published Hermes release to resume that channel. A saved non-Stable channel on a *fresh* official checkout also needs manual bootstrap of a native-capable checkout; startup fails instead of choosing another channel silently.

An explicit `git_ref` (branch or tag) or custom `git_url` keeps the previous Git clone and branch-pull behavior and bypasses the official Stable selector. `git_ref` is used only on the first clone; changing it later does not switch an existing checkout. A fixed tag is detached and cannot follow future tags through `git pull`. For a release pin, use a tag and leave `auto_update: false`.

With the official `git_url` and an empty `git_ref`, compatible Hermes versions can restart an add-on-managed gateway during mobile notification setup even when there is no native s6 slot. The running gateway must identify its external supervisor. This compatibility patch is skipped for custom URLs and explicit refs. If a change to branch updates leaves a previously patched checkout with additional local edits, the add-on holds the update rather than risk a conflict in `gateway.py`.

### Running multiple profiles concurrently

Set `profiles` to run several Hermes instances in the same add-on. Non-dotted names are placed under `profiles_base` (default `.hermes/profiles`) to match upstream's [profile layout](https://hermes-agent.nousresearch.com/docs/user-guide/profiles); entries starting with `.` are taken as-is. Per-profile env overrides live in a flat `profile_env_vars` list (Home Assistant Supervisor only allows nested objects two levels deep):

```yaml
profiles:
  - .hermes              # primary, kept as-is (leading "."): /config/.hermes
  - amy                  # bare name, prefixed by profiles_base: /config/.hermes/profiles/amy
  - bob                  # same: /config/.hermes/profiles/bob
profile_env_vars:
  # `profile` matches the entry above exactly (use the string you put in `profiles`).
  - profile: amy
    name: OPENROUTER_API_KEY
    value: amy-only-key
  - profile: amy
    name: SOME_AMY_VAR
    value: amy-special
```

A single shared install at `~/.hermes/hermes-agent` (clone + venv) backs every profile — only the per-profile `.env`, `config.yaml`, `SOUL.md`, sessions, memories, and logs live under each profile's directory.

The first entry is the **primary** — it keeps the existing root URLs (`/hermes/`, `/dashboard/`, `/terminal/`, `/v1/`). Each additional profile is exposed under `/profile/<name>/...`. Per-profile ports allocate from a base + index (`8642`, `49269`, `49369`, `49469`).

**Upgrade note:** If you already used bare profile names with earlier multi-profile add-on versions, existing flat directories such as `/config/amy` are preserved automatically when the new `.hermes/profiles/amy` directory does not exist yet. To keep flat paths intentionally, set `profiles_base` to an empty string. To adopt the upstream-style layout, move the profile data to `/config/.hermes/profiles/<name>`.

**Note:** Values added via `env_vars` are not removed or reset from `.env` when cleared or removed in the Home Assistant UI -- edit each profile's `.env` directly to remove them.

**Gateway lifecycle:** The add-on owns every configured gateway slot and automatically restarts a slot whenever its process exits. The dashboard's gateway Start/Stop/Restart buttons return HTTP 409 with Home Assistant guidance: upstream Hermes lifecycle commands target its own service manager, not these add-on-managed slots. Native CLI `hermes gateway start`, `stop`, and `restart` are likewise not supported as add-on lifecycle controls. Start, stop, or restart the whole Home Assistant add-on through Supervisor instead; this affects all configured profiles and add-on services.

Hermes-internal configuration (model, platforms, memory, tools) is managed via the terminal:

```bash
hermes setup          # Interactive first-time setup
hermes config edit    # Edit config directly
hermes doctor         # Diagnostics and dependency check
hermes gateway setup  # Configure messaging platforms
```

## Access

The add-on is accessible via the **Home Assistant Sidebar** (landing page with embedded terminal, mode switching, and status display) and, optionally, via direct URLs. Replace `homeassistant.local` with your Home Assistant hostname or IP.

Direct HTTP/HTTPS access requires at least one of `enable_dashboard` (**Enable Web Dashboard**), `enable_terminal` (**Enable Web Terminal**), `enable_api` (**Enable API Server**) or `enable_webapp` (**Enable Hermes Webapp**) in the add-on configuration. Set an **Access Password** to secure these ports (username: `hermes`). On modern Hermes, the Dashboard also uses native sign-in with these credentials through ingress and direct ports. The separate Hermes Desktop backend requires `enable_desktop_backend`, an access password, and an explicit host-port mapping for container port 9119 under **Network**. The Webapp requires `enable_webapp` and the same access password; its `/webapp/` nginx route works without mapping port 9120.

### Web Terminal & Dashboard

| URL                                            | Description                                                              |
| ---------------------------------------------- | ------------------------------------------------------------------------ |
| `https://homeassistant.local:8443/hermes/`     | Hermes Agent (starts hermes, crash drops to shell)                       |
| `https://homeassistant.local:8443/dashboard/`  | Web dashboard (config, API keys, sessions, analytics, logs)              |
| `https://homeassistant.local:8443/webapp/`     | Primary Desktop workspace in a new tab (requires `enable_webapp`)       |
| `https://homeassistant.local:8443/terminal/`   | Shell terminal (non-login shell -- plain shell, hermes not auto-started) |
| `https://homeassistant.local:8443/cert/ca.crt` | CA certificate download (for trusting self-signed HTTPS)                 |

In the browser terminals (sidebar or direct access), newly generated tmux
configurations keep mouse scrolling enabled but stop tmux's right-click menus
from overlapping the browser's context menu. Terminal apps can still receive
ordinary right-clicks when they request mouse events. On Windows and Linux,
hold **Shift** while dragging to select terminal text for browser copy without
turning off tmux mouse mode.

Upgrades leave the existing `/config/.tmux.conf` untouched. To opt in on an
existing installation, back up that file **inside the add-on**, then add:

```tmux
unbind-key -n MouseDown3Pane
unbind-key -n MouseDown3Status
unbind-key -n MouseDown3StatusLeft
unbind-key -n M-MouseDown3Pane
unbind-key -n M-MouseDown3Status
unbind-key -n M-MouseDown3StatusLeft
run-shell 'tmux unbind-key -n MouseDown3Empty 2>/dev/null || true'
run-shell 'tmux unbind-key -n M-MouseDown3Empty 2>/dev/null || true'
```

Fresh tmux servers read the file at startup. To reload the entire file without
restarting, run these commands inside the add-on:
`tmux -L terminal-hermes source-file /config/.tmux.conf` and
`tmux -L hermes-hermes source-file /config/.tmux.conf` for the default profile's
running servers (replace the final `hermes` with the profile name for a named
profile). To restore the stock tmux menus, remove those lines and let the tmux
servers start afresh at the next add-on restart. Reloading the file alone does
not restore previously removed bindings.

### Hermes Desktop remote backend

The official Hermes Desktop app can use the add-on's primary Hermes installation as a remote backend:

1. Set a strong `access_password`.
2. Enable `enable_desktop_backend`.
3. Under the add-on's **Network** settings, map container port `9119` to the host port you want to use (normally `9119`).
4. In Hermes Desktop, add `http://homeassistant.local:9119` as the remote backend URL, replacing the hostname and host port when necessary.
5. Log in with username `hermes` and the configured access password.

This opt-in endpoint provides powerful, full agent control. The add-on does not claim process or secret isolation from authenticated agent activity. Enable it only when you accept that risk, and expose it only on a trusted LAN, VPN, or Tailscale path. Do not publish port 9119 directly to the internet.

The Desktop backend derives and pins Hermes' machine root from the primary `HERMES_HOME` before Hermes loads its configuration. Standard Hermes profiles below that machine root remain available through Hermes Desktop; legacy flat profiles outside that root are not promised through this endpoint.

### Hermes Webapp (Desktop workspace in a browser)

Clients that cannot run the native Desktop app (Intel Macs, phones, tablets) can use the same Desktop workspace in a browser:

1. Set a strong `access_password`.
2. Enable `enable_webapp`.
3. Start the add-on after saving the options. The add-on writes the listener settings before the first gateway starts, so no additional restart is needed.
4. Open the landing page's **Webapp** link. It opens the primary workspace at `./webapp/` in a new tab through HA ingress or direct nginx access. Direct HTTPS is `https://homeassistant.local:8443/webapp/`; enabling the Webapp alone enables those nginx listeners.
5. Sign in with username `hermes` and the configured access password. For a separate direct listener, optionally map container port `9120` under **Network** and open `http://homeassistant.local:9120`.

Upstream Webapp CSP sets `frame-ancestors 'none'`, so the workspace cannot run inside the sidebar iframe. The new-tab link preserves the HA ingress path and leaves the profile switcher controlling the existing Hermes, Dashboard and Terminal frames. No secondary-profile Webapp route is exposed.

The gateway of the primary profile serves the Webapp; no extra process runs. The build needs a Hermes checkout that provides `hermes webapp --build-only`: with an older retained checkout the add-on stops startup with a fatal message instead of serving an unbuildable UI, consistent with the Desktop backend's runtime check. On first start the bundle is built in the background — roughly 7 minutes and 900 MB of build dependencies on a Raspberry Pi 4, measured with that node heap and thread cap and without other load on the system. The build is capped to `--max-old-space-size=2048` and two build threads (an explicit value you already set is kept), because Hermes' source build applies no limits of its own and has no build timeout; its native bundler (rolldown) parallelizes through rayon, which reads `RAYON_NUM_THREADS`. The build runs without the add-on's access password and without the Supervisor tokens, but it inherits the keys of the profile's own `.env`, because the Hermes CLI loads that file when it starts. The port answers only once the build finished; progress is in the primary profile's `logs/webapp-build.log` (normally `/config/.hermes/logs/webapp-build.log`). Later starts only verify the build receipt and rebuild only when it is invalidated.

If the background build fails — no network, no disk space — nothing retries until the next add-on start: the port stays unavailable and the log above holds the error. A failed rebuild of an existing bundle also marks it stale, so the listener refuses the outdated UI instead of serving it until the next successful build. Check the log before reporting the feature as broken.

The Webapp is the documented Desktop workspace, so it carries the same powerful, full agent control as the Desktop backend. Enable it only when you accept that risk, and expose it only on a trusted LAN, VPN, or Tailscale path. Do not publish port 9120 directly to the internet. Use HTTPS (for example through a reverse proxy or Tailscale) where you need microphone, clipboard, or notification features, because browsers require a secure context for them. Only the primary profile gets the Webapp; additional profiles keep their own gateway without it. The add-on owns `webapp.enabled`, `webapp.host` and `webapp.port` in the primary profile's `config.yaml`: it writes them from the option on every start while the option is on, and clears `webapp.enabled` when the option is switched off; other keys in the `webapp` block are left untouched. Neither the password hash nor the signing secret is a config value: the add-on keeps both in the primary profile's home as `.ha-webapp-auth` (mode 0600, no plaintext) and reuses them while the configured password still verifies and the secret is still a valid 32-byte key, so browser sessions survive an add-on restart and end when `access_password` changes or the stored state is damaged. Each add-on-managed Dashboard uses the same state helper in its own profile home when native Basic auth is available and `access_password` is nonblank. The primary Dashboard and Webapp reuse one prepared state. The Dashboard launcher makes its username, password hash and signing secret available only during synchronous auth-provider discovery, removes browser-auth variables after every profile environment load and keeps unrelated child processes free of those credentials. Profile `.env` files remain unchanged. The gateway launcher separately preserves the primary Webapp's sign-in values through gateway configuration. Keep the bundled `basic` auth plugin enabled; `hermes plugins enable basic` restores it if you disabled it.

### OpenAI-compatible API

Connect [Open WebUI](https://github.com/open-webui/open-webui), [SillyTavern](https://github.com/SillyTavern/SillyTavern), etc.

OpenAI-compatible API access requires `enable_api` (**Enable API Server**) in the add-on configuration. The **Access Password** doubles as the server API key. Surrounding whitespace is ignored; the remaining value must contain at least 16 printable ASCII characters, cannot be a common placeholder value, and cannot contain single-quote or backslash characters or the dotenv interpolation sequence `${`. Line breaks are rejected before the value is written to profile `.env` files. Use it as the Bearer token for authenticated `/v1/*` requests.

| URL / Endpoint                                                | Method | Description                                       |
| ------------------------------------------------------------- | ------ | ------------------------------------------------- |
| `https://homeassistant.local:8443/v1/chat/completions`        | POST   | Chat Completions (stateless)                      |
| `https://homeassistant.local:8443/v1/responses`               | POST   | Responses API (stateful via previous_response_id) |
| `https://homeassistant.local:8443/v1/responses/{response_id}` | GET    | Retrieve a stored response                        |
| `https://homeassistant.local:8443/v1/responses/{response_id}` | DELETE | Delete a stored response                          |
| `https://homeassistant.local:8443/v1/models`                  | GET    | List available models                             |
| `https://homeassistant.local:8443/v1/health`                  | GET    | Public Hermes API liveness check                |

`/health` is nginx's unauthenticated root liveness response. `/v1/health` is also unauthenticated and confirms that the Hermes API listener is responding. Neither endpoint validates the Bearer key; use an authenticated endpoint such as `/v1/models` for that.

### Ports

All direct ports are configurable in the Home Assistant add-on network settings. Use the HTTPS port (8443) with an access password for secure browser access. The HTTP port (8080) is intended for TLS-terminating reverse proxies and disabled by default. Ports 9119 (Desktop backend) and 9120 (Webapp) are opt-in and unmapped by default.

| Port     | Description                                          |
| -------- | ---------------------------------------------------- |
| **8080** | HTTP access (all URLs above, replace 8443 with 8080) |
| **8443** | HTTPS access (TLS with self-signed cert)             |
| **9119** | Hermes Desktop remote backend (plain HTTP; trusted LAN/VPN/Tailscale only) |
| **9120** | Hermes Webapp (plain HTTP; trusted LAN/VPN/Tailscale only) |

### SSH

Via Home Assistant host + docker exec, no SSH server in container required. Port 22222 is the default for the Advanced SSH & Web Terminal add-on (adjust if yours differs).

```bash
# Plain shell (new session, not shared with web terminal)
ssh -p 22222 -t root@homeassistant.local "docker exec -it \$(docker ps -qf name=hermes_agent) bash"

# Hermes (shared tmux session — same as Home Assistant sidebar "Hermes" tab)
# Replace <profile> with the sanitized profile name (e.g. "hermes" for the primary `.hermes`, "amy" for `amy`).
ssh -p 22222 -t root@homeassistant.local "docker exec -it \$(docker ps -qf name=hermes_agent) tmux -L hermes-<profile> -u new -A -s hermes-<profile> /usr/local/bin/start-hermes"

# Terminal (shared tmux session — same as Home Assistant sidebar "Terminal" tab)
ssh -p 22222 -t root@homeassistant.local "docker exec -it \$(docker ps -qf name=hermes_agent) tmux -L terminal-<profile> -u new -A -s terminal-<profile> bash"

# Copy files (e.g. upload a custom SOUL.md — works even when add-on is stopped)
scp -P 22222 SOUL.md "root@homeassistant.local:/mnt/data/supervisor/addon_configs/*hermes_agent/.hermes/"
```

### TLS Certificates

On first start, self-signed certificates are auto-generated in `~/.certs/`. To trust the HTTPS connection and avoid browser warnings, install the CA certificate on your devices:

1. Click **CA Cert** in the add-on titlebar (or download from `/cert/ca.crt`)
2. Install the certificate:
   - **Windows**: Double-click the .crt file → Install Certificate → Local Machine → Trusted Root Certification Authorities
   - **macOS**: Double-click → Keychain Access → set to "Always Trust"
   - **Android**: Settings → Security → Install certificate → CA certificate → select the file
   - **iOS**: Open the .crt file → Install Profile → Settings → General → About → Certificate Trust Settings → enable
   - **Linux**: Copy to `/usr/local/share/ca-certificates/` and run `sudo update-ca-certificates`

To use your own certificates instead of self-signed:

1. Stop the add-on
2. Replace `~/.certs/server.crt` and `~/.certs/server.key` with your own
3. Optionally replace `~/.certs/ca.crt` if you have a custom CA
4. Start the add-on

The add-on will use existing certificates and never overwrite them.

## Security Model

Authentication layers differ by access path:

- **Home Assistant Ingress** (sidebar): protected by Home Assistant's session auth. Modern Dashboard and opt-in Webapp access also require Hermes' native sign-in when `access_password` is set. The Webapp opens in a new tab because upstream CSP forbids framing.
- **Direct HTTP/HTTPS Ports** (8080/8443): nginx Basic auth (username `hermes`, password = `access_password`) protects the enabled browser service routes, including native Dashboard API and WebSocket routes and `/webapp/`. The landing page, certificate download and nginx liveness remain public.
- **Native Dashboard sessions**: modern Hermes uses its bundled Basic-auth provider, HttpOnly cookies and a verified scrypt hash plus a random signing secret persisted per profile as `.ha-webapp-auth` (0600). The primary Dashboard and Webapp reuse that profile's prepared state, with separate upstream cookie prefixes. Native mode never scrapes HTML session tokens or injects Bearer credentials. To engage Hermes' mandatory gate, each modern standalone Dashboard binds on all container interfaces; no host port maps these per-profile listeners, nginx reaches them over loopback, and every protected request still requires native authentication. No arbitrary non-loopback peer is added to Hermes' trusted proxies. Direct HTTP/HTTPS forward their own scheme; ingress accepts only exact lower-case `http` or `https` from HA's forwarded scheme header and otherwise falls back to its own scheme. Keep the internal ingress listener behind Home Assistant.
- **Legacy Dashboard fallback**: older Hermes checkouts without the bundled provider, or installs without a nonblank `access_password`, retain the ephemeral session-token path. The old upstream Dashboard embeds that token in its HTML; nginx uses the acquired token for API calls and direct-port guards. The add-on does not inject a token into HTML. If no token is exposed, Dashboard routes fail closed with guidance to set `access_password` or inspect the logs. Legacy `/dashboard/api/status` stays public; a separate Dashboard process restart requires an add-on restart to refresh nginx's token cache.
- **OpenAI-compatible API** (`/v1/*` except `/v1/health`): Bearer token authentication. The `access_password` doubles as the API key and is sent in the standard Authorization header. `/v1/health` is public liveness and sends no credential; use `/v1/models` to verify authentication.
- **Gateway configuration authority**: the gateway launcher preserves Hermes' normal profile, external-secret, and managed-environment reloads, then reasserts the add-on-owned profile home, disabled multiplex setting, foreground-supervision controls, and `API_SERVER_HOST`, `API_SERVER_PORT`, `API_SERVER_ENABLED`, and `API_SERVER_KEY` values after every load. At the final gateway-config boundary it again disables Hermes profile multiplexing and either removes the API platform or enables it with the add-on-owned host, port, and key. Each add-on-managed gateway slot also masks a sticky interactive `active_profile` selection independently of the installed Hermes revision; runtimes with native supervised-child support receive that signal as defense in depth. The add-on supervises each gateway through a per-slot subreaper/process-group leader and a separate environment-empty, fail-fast logger child. The long-lived slot supervisor clean-reexecs with only non-secret locale/path state and passes the complete original gateway environment to the child through an anonymous unlinked file descriptor. The supervisor and logger bind themselves to the original `run.sh` parent; TERM/INT remain blocked across the clean reexec until the post-reexec handlers and parent check are active, and `run.sh` does not treat slot startup as complete until that ready handshake succeeds. A durable log-file open or write error terminates that logger and triggers a controlled restart. The slot supervisor adopts session-detached background subprocesses, applies bounded TERM/KILL cleanup, and reaps them before reporting clean containment. It logs the gateway's actual exit status, returns success only after the owned descendant set is empty, and makes an unsafe or unproven supervisor exit container-fatal instead of starting an overlapping replacement, so PID ownership, descendants, log draining, restart, and shutdown remain explicitly owned by the add-on.
- **Hermes Desktop backend** (`:9119` when enabled and mapped): Hermes Basic-auth login using username `hermes` and `access_password`. This endpoint exposes the full Desktop backend contract, including chat, WebSockets, PTY, events, profiles, and agent control. It is disabled and unmapped by default. Enabling it is an explicit risk decision; keep it on a trusted LAN/VPN/Tailscale path and do not expose it directly to the internet.

- **Hermes Webapp** (`/webapp/` through ingress/direct nginx when enabled, or optional mapped `:9120`): the same Basic-auth sign-in against the dashboard gate, username `hermes` and `access_password`. An exact scrypt hash of the password is handed to the primary gateway through its environment — neither the plaintext nor a hash is written to `config.yaml`; the verified scrypt hash and the signing secret are kept in the profile home as `.ha-webapp-auth` (mode 0600) and reused while `access_password` still verifies, so browser sessions survive gateway and add-on restarts. Disabled and unmapped by default; treat it like the Desktop backend.

If you expose direct ports to the internet, place a network-perimeter gate (firewall, VPN, reverse proxy with stronger auth) in front — Basic Auth alone is not brute-force resistant.

## Architecture

Five service families in a Debian Bookworm container:

1. **Hermes Gateway** (`hermes gateway run`) -- persistent AI agent daemon with OpenAI-compatible API server and messaging platform connectors. Logs visible in the Home Assistant add-on log and in `~/.hermes/logs/gateway.log`.
2. **Hermes Dashboard** (`hermes dashboard`) -- browser-based management UI (FastAPI + React) for config, API keys, sessions, analytics, logs, cron jobs, and skills.
3. **ttyd** (×2 per profile) -- web terminals backed by persistent tmux sessions (`hermes-<name>` + `terminal-<name>`)
4. **nginx** -- HTTP, HTTPS, and Home Assistant ingress proxy routing to dashboard + terminal + API + the opt-in primary Webapp. Multi-profile setups serve `/profile/<name>/...` for non-primary profiles.
5. **Hermes Desktop backend** (`hermes serve`, optional) -- official root-level HTTP/WebSocket backend on container port 9119, using the primary Hermes machine root and Basic-auth login.
6. **Hermes Webapp listener** (optional) -- the primary gateway additionally serves the browser-hosted Desktop workspace on container port 9120 whenever `webapp.enabled` is set; the add-on writes that setting from the `enable_webapp` option.

### Shell Environment

The Hermes tab uses a dedicated `start-hermes` wrapper (sources .bashrc, starts hermes, fallback shell on error). The Terminal tab provides a plain shell with all paths configured.

| File                | Persistent? | Purpose                                         |
| ------------------- | ----------- | ----------------------------------------------- |
| `~/.bashrc`         | Yes         | Sources .hermes_profile + .env, prompt, aliases |
| `~/.hermes_profile` | Regenerated | Env vars, PATH, tokens (from add-on config)     |
| `~/.profile`        | Yes         | Sources .bashrc (login shell init)              |
| `~/.tmux.conf`      | Yes         | Terminal config (mouse scroll, history)         |

### Persistent Storage

Inside the add-on container, `~` is `/config`. That path is the add-on's private `addon_config` mount, not the normal Home Assistant Core `/config` folder. It survives add-on updates and is included in Home Assistant backups.

### Home Assistant backups

Home Assistant backups exclude only rebuildable Hermes runtime dependencies and caches: the shared Python venv, project and dashboard `node_modules`, each profile's generated LSP runtimes, `.cache`, and `.npm`. The shared runtime dependencies are regenerated during startup, while caches repopulate when needed. LSP packages are reinstalled automatically on first LSP use when auto-install is enabled; with a manual install strategy, run `hermes lsp install <server-id>`. The first start or first LSP use after a restore can therefore be slower and network-dependent while dependencies are downloaded again.

Canonical source and profile state remain backed up, including local source changes, configuration, credentials, state databases, sessions, memories, skills, plugins, and secrets. User-managed tools and browser profiles/login state remain backed up, including Homebrew, global npm, Go, Bun, certificates, shell configuration, and Agent Screen state. Agent Screen backups can therefore contain active cookies and login sessions; protect backup archives as sensitive credentials. Restored sessions may remain authenticated until they expire or are revoked. The add-on does not exclude Agent Screen browser-profile paths: suffix-based exclusions can collide with valid Hermes profile homes. A future ownership-anchored privacy design is tracked separately. If a retained human-control lease becomes stale after a restore or local screen restart, run `hermes computer-use screen stop --force` for the affected profile before starting the screen again.

### Agent Screen Chromium sandbox limitation

Agent Screen itself remains on-demand and ordinary Browser Automation stays headless by default. However, the current Hermes Chromium launcher automatically adds `--no-sandbox` when it runs as root or detects Docker. This disables Chromium renderer sandboxing in those environments. Home Assistant add-ons run in a container as root, so this applies to both Agent Screen's persistent browser and Hermes-launched Chromium in this add-on today. Packaging TigerVNC/Xfce does not change that launcher policy.

This add-on intentionally does not add a sandbox-bypass flag of its own. A fully sandboxed Agent Screen requires an upstream Hermes runtime change (or a supported non-root container execution model). Until then, operators whose policy forbids `--no-sandbox` should keep Agent Screen disabled in this add-on.

From the HAOS host or Samba, look for the `addon_configs` share/folder. The host-side path usually looks like this:

```text
/mnt/data/supervisor/addon_configs/<repo_or_slug>_hermes_agent/
```

For example, a locally installed/custom repository may appear as something like:

```text
/mnt/data/supervisor/addon_configs/a0b1c2d3_hermes_agent/
```

The exact prefix is installation-specific, but the important bit is: use `addon_configs`, not the regular Home Assistant Core config folder.

The default single-profile layout after a successful first start is:

```text
~ (/config inside the add-on, addon_configs/..._hermes_agent on the host)
├── .certs/                    # TLS certificates (auto-generated or custom)
├── .go/                       # Go workspace
├── .hermes/                   # Primary HERMES_HOME (official installer layout)
│   ├── hermes-agent/          # Git clone (source code, agent-modifiable)
│   │   └── venv/              # Python venv (editable install)
│   ├── logs/                  # Gateway logs
│   ├── memories/              # Long-term memory (MEMORY.md, USER.md)
│   ├── sessions/              # Conversation state
│   ├── skills/                # Auto-created + installed skills
│   ├── .env                   # API keys (chmod 600)
│   ├── SOUL.md                # Agent personality
│   ├── config.yaml            # Hermes config (model, platforms, tools)
│   └── state.db               # SQLite FTS5 state
├── .linuxbrew/                # Homebrew
├── .npm-global/               # npm global packages
├── .bash_aliases              # Custom aliases and functions (optional, user-created)
├── .bashrc                    # Shell config
├── .hermes_install            # Shared install marker for the Hermes clone + venv
├── .hermes_profile            # Env vars + PATH (regenerated)
├── .profile                   # Sources .bashrc (login shell init)
└── .tmux.conf                 # tmux config

/media/                        # Home Assistant media directory (shared, visible in Home Assistant media browser)
/share/                        # Home Assistant shared directory (shared between all add-ons)
```

Directories are created lazily during startup. If `/config/.hermes/hermes-agent` is missing inside the add-on terminal, the add-on likely has not completed the clone/install step yet; check the add-on log around the `[run] [hermes] Cloning Hermes Agent`, `Creating venv`, and `Installing Hermes` lines.

### Container Toolchain

Pre-installed at build time:

- **Languages**: Go 1.26, Node.js 22, Python 3.11
- **Browser**: Chromium, agent-browser, Agent Screen (TigerVNC + minimal Xfce)
- **Dev tools**: bat, bc, fd-find, gh (GitHub CLI), git, htop, jq, moreutils, nano, ripgrep, tree, vim, yq
- **Graphics**: ghostscript, imagemagick
- **Media**: ffmpeg
- **Networking**: curl, dnsutils, netcat, openssh-client, ping, wget
- **Package managers**: go, Homebrew (Linuxbrew), npm, uv
- **System**: bash-completion, command-not-found, rsync, sqlite3, tmux, unzip/zip

### Supported Architectures

- `amd64`
- `aarch64`

## Changelog

Release notes for Home Assistant update screens live in [`hermes_agent/CHANGELOG.md`](hermes_agent/CHANGELOG.md). GitHub Releases carry the same user-facing release notes for tagged versions.

## License

This Home Assistant add-on/app is [MIT licensed](LICENSE). Hermes Agent itself is also [MIT licensed](https://github.com/NousResearch/hermes-agent/blob/main/LICENSE).

---

Copyright (c) 2026 Wolfram Ravenwolf
