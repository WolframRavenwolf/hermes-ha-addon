# Changelog

All notable changes to the Hermes Agent Home Assistant add-on are documented here.

The format follows the spirit of [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Versions match the add-on `version` in `config.yaml`.

## [1.3.19] - 2026-12-30

### Fixed
- When iOS notification setup requests a gateway restart, Hermes can report `no such gateway 'default'` because the add-on supervises the gateway without a native s6 slot. On compatible official Hermes checkouts with an empty `git_ref`, restart now hands the running gateway back to its external supervisor. A missing or unsupervised process still returns an error. Start, stop and `--all` keep their upstream behavior.
- Skip the restart patch on custom sources and explicit refs even with automatic updates off. When a previously patched checkout switches to branch updates, restore only verified add-on changes before pulling. If local edits prevent verification, keep the checkout and report the held update.

## [1.3.18] - 2026-12-22

### Added
- Package TigerVNC, Xfce and the supporting X11 utilities used by Hermes Agent Screen on both supported architectures. Agent Screen remains on-demand; ordinary Browser Automation stays headless by default.

### Security
- Keep Agent Screen browser profiles, cookies and login sessions in Home Assistant backups rather than applying an ownership-blind suffix exclusion that could omit complete valid Hermes profiles. Treat backup archives as sensitive credentials. Human-control leases are also preserved because externally placed screens can survive an add-on restart; a stale local lease can be released explicitly with `hermes computer-use screen stop --force`.
- Document that Hermes currently launches Chromium with `--no-sandbox` as root or in Docker. The add-on does not add another sandbox bypass, but a fully sandboxed Agent Screen requires an upstream runtime change or supported non-root execution model.

### Verification
- Static and unittest verification against official Hermes v1.0.8. No add-on image, Agent Screen session or Home Assistant Supervisor backup/restore test was performed.

## [1.3.17] - 2026-12-21

### Fixed
- Restore modern Dashboard access (#83) through Hermes' bundled Basic-auth provider when `access_password` is set, using username `hermes`. Prepare the existing verified scrypt hash and random signing secret once per profile before launching services; the primary Dashboard and Webapp reuse that profile's `.ha-webapp-auth` state. The Dashboard launcher makes these values available only during synchronous auth-provider discovery, removes all browser-auth variables after each profile environment load and keeps unrelated child processes free of the hash, secret and plaintext while leaving profile `.env` files unchanged. Native mode uses cookie sessions without HTML token scraping, nginx token guards or injected Bearer credentials. Retained older Hermes checkouts and passwordless installs keep the ephemeral-token fallback; a missing token disables Dashboard routes with guidance to set `access_password`.
- Preserve native cookie prefixes, profile routes, WebSocket upgrades and direct nginx Basic auth. Forward a bounded external scheme: direct HTTP/HTTPS use their own scheme, while ingress accepts only exact lower-case `http`/`https` from the HA proxy and otherwise uses its own scheme. Modern standalone Dashboards bind inside the container on all interfaces solely to engage Hermes' mandatory auth gate; no host port maps those profile listeners, nginx reaches them over loopback, and no broader trusted-proxy allowlist is configured. Legacy token-mode Dashboards stay loopback-only.

### Added
- Expose the opt-in primary Webapp at `/webapp/` through ingress and direct nginx HTTP/HTTPS, including when it is the only direct service enabled (#77). Strip the mount on proxying to `127.0.0.1:9120` and preserve the external prefix, host, scheme and WebSockets. The landing page opens it in a new tab because upstream CSP forbids framing. Keep `enable_webapp` off and port 9120 unmapped by default; direct mapped 9120 remains available.
- Include contributor PR #78, which stops forwarding WebSocket extension offers to ttyd to avoid compressed-input stalls, and PR #79, which preserves browser context menus in fresh tmux configurations.

### Verification
- Focused local RED/GREEN tests and shell/static checks only. No add-on container, browser or Home Assistant Supervisor verification was performed for this candidate.

## [1.3.16] - 2026-12-08

### Added
- Opt-in Hermes Webapp (the Desktop workspace in a browser) on container port 9120 via the new `enable_webapp` option, off and unmapped by default like the Desktop backend. The primary profile's gateway serves it; the add-on writes `webapp.enabled`, `webapp.host` and `webapp.port` before the first gateway starts, so no restart is required. Sign-in reuses the dashboard Basic-auth gate with username `hermes` and `access_password`; an exact scrypt hash of the password reaches only the primary gateway through its environment. The profile home keeps the verified hash together with the signing secret (`.ha-webapp-auth`, JSON, mode 0600, no plaintext), reuses both while the configured password still verifies and the secret still decodes to exactly 32 bytes, and replaces both when either fails, so browser sessions survive a gateway restart and an add-on restart and end with a password change; the unsalted SHA-256 fingerprint of the first revision is gone. The gateway launcher holds the three sign-in variables through Hermes' environment layers, so a profile `.env` cannot normally override the add-on option and an env plaintext password is removed before the provider resolves its settings; the reassert is not atomic with plugin discovery, so under a forced overlap one profile-`.env` value can win for that gateway process. The bundle is built in the background with a 2 GB node heap (`--max-old-space-size=2048`, appended only when `NODE_OPTIONS` sets none) and `RAYON_NUM_THREADS=2` unless already set, because `build_source_webapp()` applies no build limits and no build timeout of its own; the listener serves the bundle as soon as it exists. A failed build is not retried until the next start, is marked stale so the listener refuses an outdated bundle, and is reported in the primary profile's `logs/webapp-build.log`. The add-on pins the Hermes CLI to the target home (`-p default` at a machine root) so a sticky interactive `hermes profile use` cannot redirect the writes, tolerates `plugins.disabled` being unset, and clears the listener on profiles that are no longer primary. With `enable_webapp: false` every start also switches a `webapp.enabled` that was turned on by hand back to `false` — in the primary profile's home and in every additional profile home — in place, so `host`, `port` and comments stay and the block is never removed; a `config.yaml` without the word `webapp` starts no CLI at all (a key spelled with YAML escapes is not seen by that scan; the next normal spelling clears it). The background build runs niced under a deadline with the add-on's credentials and the Supervisor tokens removed from its environment (keys from the profile's own `.env` are still inherited, because the CLI loads that file itself); on shutdown only the build's wrapper is terminated, so the build's own process group is not signalled and a killed rebuild does not mark the bundle stale — the Supervisor stops the container in any case. Build dependencies under `.hermes/hermes-agent/.build` join `backup_exclude`. Addresses #69.

### Verification
- Maintainer verification of the merged release candidate on macOS: 292 unit tests run, 277 passed, 11 skipped, 4 failed - the build tests that call GNU `timeout`, which the host lacks; they pass on the contributor's Raspberry Pi. The 8 provider/environment contract tests passed against official Hermes v0.23.4 on the previous revision of this branch; this revision changes only the opt-out pre-check and the stored-secret check, both covered by the unit tests. No container, browser or Home Assistant Supervisor test was performed by the maintainer.
- Isolated add-on unittest coverage with Python 3.11.2 (`/usr/bin/python3 -m unittest discover -p 'test_*.py'` in `tests/`): 285 tests, 9 skipped (the opt-in Docker nginx runtime test and the eight provider/environment tests that need `HERMES_CHECKOUT`), 1–2 failures and 4 errors — the pre-existing ones that the untouched v1.3.14 tree shows here as well (baseline: 223 tests): the two pid/parent-death checks, which are timing-dependent and pass or fail between runs, the dashboard lifecycle-guard import, and three source-selector tests that need ruamel.yaml. The 62 added tests cover the sign-in state (reuse, rotation, retired fingerprint file, missing verifier, damaged hash, unexpected JSON, an unusable signing secret), the launcher's env guard (collapsing `.env`, plaintext removal, unset option), the boot-cost skip for profiles without a Webapp block, including a quoted and a flow-style key that must reach the CLI instead of being skipped, and the backup-exclude allowlist.
- The session contract is proven against the real provider: `tests/test_webapp_session_contract.py` mints a token through `BasicAuthProvider.complete_password_login`, re-initializes the state from disk and verifies the same token again, then changes the password and asserts the token is rejected; it also asserts that `_settings()` reports an empty `credential_id` when only the hash is set. `tests/test_webapp_env_integration.py` adds the regression the review asked for, through the real `hermes_cli.env_loader` and a conflicting profile `.env`: without the guard that layer supplies the credential (control), with the guard the add-on values survive, `_settings()` reports an empty `credential_id`, the configured password logs in and the `.env` password is rejected. Run both with the Hermes interpreter and `HERMES_CHECKOUT=<checkout>`: 8 tests, all pass on v0.23.4. Without that variable they skip, so the add-on repository stays testable on its own.
- `bash -n hermes_agent/run.sh hermes_agent/webapp.sh`, `py_compile` for the helper and the launcher, `config.yaml` parse, `git diff --check` passed.
- The documented build path was exercised on the target hardware: `hermes webapp --force-build --build-only` with the add-on's limits (2 GB heap, two build threads, niced, Supervisor tokens removed) finished successfully on a Raspberry Pi 4 with 8 GB, wrote a new receipt and bundle, and the already running listener served the new asset hash without a restart.
- `webapp_configure` was run against the real Hermes CLI in a throwaway `HERMES_HOME`: the block is written with `enabled`/`host`/`port`, existing comments and unrelated keys survive, switching the option off only flips `enabled` and keeps host/port, a profile without a block starts no CLI at all, and an unparseable `config.yaml` fails with a named FATAL instead of a traceback. The real CLI was also probed with a hand-written quoted key (`"webapp":`): it reads back as `true` and the opt-out clears it in place.
- The state helper ran against the real Hermes v0.23.4 plugin: a padded password verifies byte-exactly, the secret decodes to 32 bytes, the file is 0600 and holds no plaintext, hash and secret are reused on the second run, rotated on a password change and not rolled back when the old password returns.
- Not tested: a browser sign-in against a gateway that runs this code and a real add-on restart — the Pi runs the published add-on, so this branch's launcher and helper were not the ones under test. The image itself was not built (no Docker on the target); the bundle build path was, as described above. The session-survival claim rests on the v0.23.4 provider source (`credential_id` falls back to `password_hash`), the state reuse and the contract tests, not on an end-to-end restart.

## [1.3.15] - 2026-12-07

### Fixed
- Fetch the release tag together with a Stable release commit, so `hermes --version` reports the installed release instead of an older release plus a commit distance (for example `0.23.1+10972.g8fc0374` after updating to v0.23.4). With `auto_update` enabled, checkouts already on the release commit receive the tag on the next start. A failed tag fetch only prints a warning; existing tags are never moved. Reported in #64.

### Verification
- Isolated unit discovery: 227 passed, 3 skipped (Linux prctl, local nginx syntax and opt-in Docker nginx runtime checks), including real-Git tests for a Stable update, an already current checkout without the tag, a tag missing on origin, a local tag pointing elsewhere and a checkout ahead of Stable. No container, Raspberry Pi or Home Assistant Supervisor test was performed.

## [1.3.14] - 2026-11-27

### Fixed
- Let `auto_update` apply source updates when the add-on's own dashboard compatibility patches are the only local changes. Their content is verified byte for byte against the add-on's patcher run on the committed files; they are then restored before the update and re-applied after it in the same start. User edits, including edits to patched files, staged changes and untracked files still hold the update. An already current checkout keeps its patches, so startup does not rebuild the dashboard. Addresses #64.

### Verification
- Isolated unit discovery: 224 passed, 3 skipped (Linux prctl, local nginx syntax and opt-in Docker nginx runtime checks), including real-Git tests for patch-only, user-edited, staged, untracked, unverifiable, already current, diverged and conflicted checkouts. No container, Raspberry Pi or Home Assistant Supervisor test was performed.

## [1.3.13] - 2026-11-25

### Fixed
- Keep Hermes Desktop logins across add-on restarts while `access_password` stays unchanged. Since Hermes v0.23.2, Desktop sessions are bound to the configured password hash and signing secret; the launcher created a freshly salted hash on every start and supplied no stable secret, so each restart ended all sessions. It now stores the verified hash and a random signing secret in the primary profile's Hermes home (normally `/config/.hermes/.ha-desktop-auth.json`, mode 0600, no plaintext). Changing the password or logging out still ends sessions. The first start after this update requires one new login. Addresses #68.

### Verification
- Isolated unit discovery: 216 passed, 3 skipped (Linux prctl, local nginx syntax and opt-in Docker nginx runtime checks).
- A round-trip against the official Hermes v0.23.3 authentication code kept access and refresh tokens valid across a simulated restart, while logout and a password change still invalidated them; the previous launcher lost the session in the same check. No container, Desktop client or Home Assistant Supervisor test was performed.

## [1.3.12] - 2026-11-18

### Fixed
- Read saved source-channel choices with ruamel.yaml when the selected Hermes environment lacks PyYAML, keeping the native resolver in its compatible Python environment. Addresses #65.
- Hold source updates with a warning when local changes exist, preserving the checkout and allowing startup with the retained source. The update is deferred; generated patches and user edits are not discarded. Existing Git conflicts and invalid source targets still fail explicitly. Addresses #64.
- Prepare pnpm workspace dependencies and compile the dashboard through the selected checkout's native source-build helpers. Retain the legacy frontend path and expose package-manager errors in the bounded build log. Addresses #61.

### Verification
- Isolated unit discovery: 211 passed, 3 skipped (Linux prctl, local nginx syntax and opt-in Docker nginx runtime checks). The 49 source-selector/build/readiness tests passed separately.
- The production dashboard helper completed a real dependency installation and web build against official Hermes v0.23.1 in an isolated macOS checkout, producing index.html and 46 assets. No container, Raspberry Pi or Home Assistant Supervisor test was performed.

## [1.3.11] - 2026-11-09

### Fixed
- Use Hermes' package manager to prepare its selected Node/npm environment and use the native frontend builder when the checkout provides it. Prepare web dependencies first, retain the Vite fallback for older checkouts, and show bounded build failure output.
- Wait up to 30 checks for the dashboard session token with curl connection and total timeouts. If it remains unavailable, disable dashboard routes and direct token maps while keeping other add-on services running.

### Verification
- New focused RED/GREEN regressions - 7 passed; baseline failures reproduced for Node selection/native build, delayed and permanent token readiness, curl timeouts, and unavailable-token map suppression. Existing dashboard-unavailable routing and direct-port token-guard tests - 2 passed.
- Isolated add-on unittest coverage with Python 3.11.15 - 198 passed, 3 skipped: opt-in Docker nginx runtime test, rendered nginx syntax test without a local nginx binary, and a Linux-only prctl test. No add-on container or Home Assistant Supervisor smoke was performed.
- `bash -n hermes_agent/run.sh hermes_agent/nginx-render.sh`, `config.yaml` parse/version check, and `git diff --check` passed.

## [1.3.10] - 2026-10-24

### Fixed
- Validate the installed Hermes runtime against the persistent primary home instead of a fresh scratch directory. This avoids repeatedly scaffolding a separate runtime during startup checks. Ignore a saved interactive profile selection during the probe, matching the add-on-managed gateway's fixed home. Thanks to @alreli for #60.

## [1.3.9] - 2026-10-14

### Fixed
- Keep an existing official checkout available when a source lookup or fetch fails before applying an update. Avoid fetching the entire tag tree during startup. Saved-channel conflicts, invalid release identities and unsafe source changes remain errors. Addresses #56.
- Download the pinned Go archive with bounded retries and verify it before extraction so an interrupted transfer cannot install a partial archive. Addresses #57.

### Verification
- Isolated discovery and one targeted retry: 190 passed, 3 skipped (193 total), including startup timeout/failed-fetch regressions and the real curl/tar Go RUN expression against local HTTP. An unchanged timing-sensitive Desktop test failed once in discovery, then passed separately on the candidate and baseline. Exact pinned Hermes v0.21.7 native source resolver, shell syntax, Python AST, YAML and diff checks passed. Container and Home Assistant Supervisor validation have not been performed.

## [1.3.8] - 2026-10-12

### Fixed
- Fresh official installs with an empty `git_ref` select a verified published stable release rather than the moving default branch. A failed release lookup stops before cloning.
- For an existing official blank-ref checkout with `auto_update: true`, resolve the single shared source target through Hermes' native source-channel API and apply it before the add-on's existing Python/venv installation. Read saved per-install channel choices from every configured profile without changing their config files; conflicting choices stop startup. An unchosen stable default only moves forward. Git refuses updates that would overwrite local source edits.
- Preserve custom repository URLs and explicit branch/tag refs, including their prior branch-pull behavior. New clones no longer immediately pull a second time.

### Verified
- Local focused RED/GREEN source-selection regressions; complete isolated add-on unittest discovery: 168 passed, 3 skipped (171 total). Exact pinned Hermes v0.21.7 source resolver exercised against local Git and mocked HTTPS. Shell syntax, YAML, and diff checks passed. No add-on container or Home Assistant Supervisor smoke has been performed.
- Older official checkouts without the native source-channel API use the same verified published-release selector for Stable, or follow `main` when that channel was explicitly saved. An unavailable legacy non-Stable channel is held with an actionable warning while startup continues. No source update runs when the GitHub release cannot be verified.

## [1.3.7] - 2026-10-05

### Fixed
- Reject dashboard gateway Start/Stop/Restart requests with HTTP 409 and Home Assistant add-on lifecycle guidance before upstream Hermes can spawn native service-manager actions. The add-on's fixed gateway slots remain owned by its `run.sh` supervisor; this does not add individual slot controls.

### Verified
- Local focused RED/GREEN tests, pinned Hermes `439334127f` route-handler smoke, and full isolated unittest discovery. Container and Home Assistant Supervisor behavior have not been tested.

## [1.3.6] - 2026-10-04

### Fixed

- Keep the Hermes source root importable when the gateway launcher re-enters itself after a PM interpreter replacement. PM relaunches with `-I -c "sys.path.insert(0, <root>)..."`; the 1.3.5 identity re-exec (`<store-python> -I <launcher>`) dropped that insert, and `-I` ignores `PYTHONPATH`, so every supervised gateway start failed with `ModuleNotFoundError: No module named 'hermes_cli'` (gateway slot restart loop, API port down). The root is now carried in a private, consumed environment variable and restored before bootstrap.

### Verified

- New process-boundary regression test with a managed interpreter that does not have the source on its own path (the real PM store layout): fails on 1.3.5 with the production `ModuleNotFoundError`, passes with the fix.
- Full suite with Python 3.14.7: 150 run; the same 2 failures and 1 import error (`yaml` missing) occur identically on unpatched `main` in the test container.
- Live HA OS add-on (1.3.5, Hermes `1298c8e`): with the captured environment of a failing supervised start, the shipped launcher fails with the same traceback; the patched launcher completes `gateway status`.
- Container and Home Assistant Supervisor restart/update verification has not been performed for this candidate.

## [1.3.5] - 2026-10-04

### Fixed

- Preserve the real Hermes dependency-root helper while bypassing interactive sticky-profile selection for add-on-managed gateways.
- Run package-manager bootstrap before consuming the add-on's API/profile handoffs, and restore a real, discoverable gateway command after an interpreter replacement.
- Start dashboards through a real script with their exact assigned profile home, including primary, named, legacy flat and custom layouts.
- Keep the Desktop backend's script path and command arguments stable across interpreter replacement; read its Basic-auth password from stdin only after that replacement.
- Forward authenticated detailed-health requests to the selected profile API on ingress and enabled direct HTTP/HTTPS listeners, preserving existing web authentication and public liveness behavior.

### Verified

- Local automated regression checks and real process replacements with isolated synthetic bootstrap/CLI fixtures; no model or provider requests.
- Real task-local nginx requests over HTTP and HTTPS for two profiles: shared-key authentication, wrong/missing credentials, public health, existing web authentication and disabled direct API routes.
- Container and Home Assistant Supervisor restart/update verification has not been performed for this candidate.

## [1.3.4] - 2026-09-26

### Fixed

- Use the selected Hermes checkout's `.python-version` instead of forcing Python 3.11. Older revisions without that file retain the Python 3.11 default.
- Rebuild incompatible or broken virtual environments even when the installation marker matches. Validate CLI/config imports before recording a successful install, and restore the previous environment if a rebuild fails.
- Preserve healthy compatible environments and additional packages during ordinary source updates. An interpreter migration reinstalls the project's dependencies; manually added packages may need reinstalling for the new Python version.

### Verified

- Local regression suite: 138 passed, 2 skipped.
- Real Home Assistant Supervisor candidate test: Python 3.11 to 3.14 migration, both standalone gateway APIs, per-profile nginx routing and unauthenticated-request rejection. Exact candidate identity and scope are recorded in [`docs/verification/v1.3.4-ha-smoke.json`](../docs/verification/v1.3.4-ha-smoke.json).
- Native single-profile `hermes gateway restart` remains unresolved in #35; it did not restart or reload the isolated custom-path profile during this test.

## [1.3.3] - 2026-09-26

### Fixed

- Restore named-profile startup compatibility with current Hermes by setting `gateway.standalone: true` on add-on-managed named profiles before any gateway starts.
- Leave older Hermes revisions, the default profile, and legacy or custom flat profile homes untouched by capability-detecting standalone support instead of relying on version strings.

### Verified

- `PYTHONDONTWRITEBYTECODE=1 python -B -m unittest discover -s tests -q` with Python 3.11.15 - 129 tests OK, 2 skipped.
- Focused coverage verifies unsupported Hermes revisions, default and flat homes, missing/false/true named-profile values, write failure propagation, and configuration-before-start ordering under macOS Bash 3.2.
- Shell syntax for the touched scripts, Python syntax, YAML parsing, and `git diff --check` passed.

## [1.3.2] - 2026-08-27

### Changed

- Reduce backup size by excluding only regenerated shared venv, project/dashboard dependencies, profile LSP runtimes, and `.cache`/`.npm` caches. The first start or first LSP use after a restore can be slower and network-dependent; canonical state, user-managed tools, and browser profiles/login state remain backed up.

### Fixed

- Reduce Linux gateway-supervisor process-tree snapshots from 20 per second to one every two seconds while preserving 50 ms exit and signal responsiveness, immediate cleanup scans, and the existing non-Linux containment behavior.
- Publish add-on launcher processes with the recognized `hermes-gateway` command identity so Hermes Dashboard liveness correctly reports s6-supervised gateways as running.
- Preserve Linux virtualenv discovery while publishing that identity by starting a venv-local `hermes-gateway` interpreter symlink directly; this prevents startup from losing installed packages such as `hermes_cli`.
- Keep the per-slot supervisor out of Hermes Gateway process discovery by running it through ordinary venv Python and deriving the recognizable `hermes-gateway` alias only for the final child; status and update flows no longer treat the supervisor as an extra manual gateway.
- Keep older pinned Hermes revisions startable when they predate `--external-supervisor`: the add-on launcher feature-detects the installed Gateway parser and removes only the unsupported Python argument, while modern revisions retain the external supervisor handback marker.

### Verified

- `PYTHONDONTWRITEBYTECODE=1 python -B -m unittest discover -s tests -q` with Python 3.11.15 - 122 tests OK, 2 skipped.
- Shell syntax for every shipped `hermes_agent/*.sh` file, Python AST parsing, YAML parsing, and `git diff --check` passed.
- A real Home Assistant Supervisor backup/restore smoke proved that only rebuildable runtime data was excluded, canonical state and configuration survived restore, and the excluded runtime was reconstructed successfully.
- A real HAOS process-lifecycle smoke against live `/proc` command lines proved that only the gateway child matched Hermes discovery, exactly one update target existed, only the child carried `--external-supervisor`, update handback replaced the child through the fixed slot, and no detached restart watcher was launched.

## [1.3.1] - 2026-07-31

### Fixed

- Fail startup before nginx or Hermes services start when `enable_api` has no usable `access_password`.
- Read `access_password` losslessly from Supervisor JSON so trailing line breaks reach validation instead of being stripped by shell command substitution, and reject NUL before assigning it to a shell variable.
- Keep all four add-on-owned `API_SERVER_*` variables authoritative across shared and per-profile environment overrides, including stale canonical and `export` aliases from earlier `.env` files.
- Reassert add-on-owned API settings after Hermes loads profile, external-secret, and managed environment sources.
- Enforce enabled and disabled API settings on the final Hermes `GatewayConfig`, so stale profile or managed YAML cannot retain or replace the API listener.
- Keep Hermes' supported live provider-credential reloads while reasserting only add-on-owned slot identity, multiplex, foreground-supervision, and API values after each load.
- Pin every add-on-managed gateway process to its assigned profile independently of native supervised-child support, so a sticky interactive `active_profile` in an older persisted Hermes checkout cannot redirect the primary gateway or duplicate a worker.
- Protect each slot's assigned `HERMES_HOME` across profile, external-secret, and managed environment loads.
- Disable Hermes profile multiplexing in profile environment files, before the named-profile startup preflight, and in the final gateway config so only the add-on's explicit gateway slot owns each profile.
- Protect `HERMES_GATEWAY_NO_SUPERVISE=1` and `HERMES_S6_SUPERVISED_CHILD=1` against late profile, external-secret, and managed environment overrides so Hermes cannot redirect the tracked foreground child back into upstream s6 supervision.
- Run each gateway under a separately tracked per-slot subreaper/process-group supervisor and duplicate output through a separately tracked, fail-fast Python logger connected by a private FIFO. Clean-reexec the long-lived supervisor with only non-secret locale/path state while handing the complete original gateway environment through an anonymous unlinked file descriptor to the gateway child. Pass the original `run.sh` PID to both children, arm Linux parent-death handling before long-lived work, block TERM/INT across the supervisor reexec, and publish slot readiness only after the post-reexec parent check and handlers are active. Sanitize the logger environment before its blocking FIFO open, exit immediately on a durable log-file open or write failure, defer shutdown until readiness or startup cleanup, and treat logger or sink failure as a profile failure. Restart and shutdown now TERM/KILL same-group and session-detached descendants, reap adopted orphans, bound logger drain time, reap both direct children, and remove FIFO/readiness state before propagating any unsafe exit. A clean supervisor logs the gateway's actual status and returns success only after its owned descendant set is empty; an unsafe or unproven supervisor exit is container-fatal and never starts an overlapping slot replacement.
- Document that add-on-managed gateway slots are controlled through Home Assistant Supervisor rather than Hermes' native `gateway stop` or `gateway restart` service-manager commands.
- Reject malformed or unknown `profile_env_vars.profile` targets instead of silently retaining stale per-profile values.
- Correct API health guidance: `/v1/health` is public Hermes liveness, while `/v1/models` verifies Bearer authentication.

### Security

- Require enabled API credentials to contain at least 16 printable ASCII characters after trimming; reject Hermes' known placeholders, single-quote and backslash characters, dotenv interpolation syntax, controls, and non-ASCII input.
- Serialize enabled credentials as single-quoted literals that round-trip identically through Bash and python-dotenv; keep `API_SERVER_KEY` empty when the API is disabled.
- Keep rejected values out of startup errors, reject line breaks before dotenv serialization, and reject malformed or multiline `env_vars` and `profile_env_vars` records.

### Verified

- `PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B -m unittest discover -s tests -q` - 108 tests OK, 2 skipped.
- Shell syntax for every shipped `hermes_agent/*.sh` file, YAML parsing, and `git diff --check` passed.
- Differential comparison with Hermes' authoritative `has_usable_secret(..., min_length=16)` predicate matched all 30 credential cases in the supported single-line matrix; 2 CR/LF serialization-hardening cases were separately rejected.
- Complex safe credentials round-tripped byte-for-byte through both Bash and Hermes' production python-dotenv parser.

## [1.3.0] - 2026-07-19

### Added

- Add an opt-in Hermes Desktop remote backend on container port 9119 using the official `hermes serve` contract and the existing access password.
- Keep the Desktop port unmapped and the feature disabled by default; Home Assistant's Network settings choose the external host port.

### Security

- Require `access_password` whenever the Desktop backend is enabled.
- Warn that authenticated Desktop access provides full agent control, carries the accepted opt-in risk, and belongs only on a trusted LAN/VPN/Tailscale path rather than the public internet.

### Verified

- `PYTHONDONTWRITEBYTECODE=1 /usr/bin/python3 -B -m unittest discover -s tests -v` - 66 tests OK, 1 skipped.
- Shell syntax, Python AST, YAML parsing, public-repository hygiene, and `git diff --check` passed.
- An isolated Home Assistant test repository built and installed the add-on without changing the stopped production installation.
- The live remote backend enforced authentication, exposed the `default` and `worker` profiles, minted single-use WebSocket tickets, and rejected ticket reuse.
- The codesign-verified Hermes Desktop app connected through its real cookie-authenticated remote path and reached the expected provider onboarding for the credential-free test profile.
- Independent code reviews completed with no blocking findings.

## [1.2.1] - 2026-06-18

### Fixed

- Keep Dashboard Chat WebSockets open behind Home Assistant Ingress by enabling `ingress_stream` and rewriting proxied dashboard API `Origin` headers to the dashboard backend host.
- Fix direct-port Dashboard Chat WebSocket authentication when browsers send Basic auth plus the SPA `?token=` query parameter.

### Verified

- `git diff --check` - OK.
- `bash -n hermes_agent/nginx-render.sh hermes_agent/run.sh` - OK.
- `python3 -m py_compile hermes_agent/dashboard-patches.py` - OK.
- `uv run --with pytest python -m pytest -q tests/test_dashboard_ingress_patches.py` - 21 passed.
- `uv run --with pytest python -m pytest -q` - 53 passed, 1 skipped.
- Live Home Assistant local DEV add-on lifecycle smoke - `/dashboard/api/pty` streamed binary TUI frames, `/dashboard/api/ws` emitted `gateway.ready`, and `/dashboard/api/events` stayed open through both HA Ingress and direct HTTPS access.

## [1.2.0] - 2026-06-15

### Added

- Add `profiles_base` so bare multi-profile names can default to upstream-style `.hermes/profiles/<name>` storage.

### Changed

- Use one shared Hermes Agent clone and virtualenv for all profiles instead of installing Hermes separately for every profile.
- Preserve existing flat profile directories such as `/config/amy` during upgrades when the new `profiles_base` target does not exist yet.

### Fixed

- Fix the shared-install dashboard patch helper call so startup uses the shared `SRC_DIR` instead of removed per-profile variables.
- Correct Home Assistant option text and storage documentation for the shared install and `profiles_base` behavior.
- Fix the README OpenAI-compatible API authentication example formatting.

### Verified

- `git diff --check` - OK.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -q` - 53 tests OK, 1 skipped.
- `PYTHONDONTWRITEBYTECODE=1 <test-interpreter> -m pytest -q` - 52 passed, 1 skipped.
- `bash -n hermes_agent/run.sh hermes_agent/profile-init.sh hermes_agent/nginx-render.sh` - OK.
- YAML parse checks for `repository.yaml`, `hermes_agent/build.yaml`, `hermes_agent/config.yaml`, and `hermes_agent/translations/en.yaml` - OK.
- Live Home Assistant local DEV add-on smoke - two profiles started, `nginx -t` passed, one shared Hermes clone/venv was reused, restart reused the shared install marker, primary and secondary Dashboard/Terminal/API routes returned HTTP 200, HA Ingress Dashboard WebSockets returned `HTTP/1.1 101 Switching Protocols` for `/api/pty`, `/api/ws`, and `/api/events` on both root and `/profile/amy`, and legacy flat profile preservation passed.

## [1.1.2] - 2026-06-15

### Added

- Add this Home Assistant add-on changelog so users can see what changed before updating.

### Changed

- Clarify persistent storage documentation: container `/config` maps to the add-on's private `addon_config` storage, not the normal Home Assistant Core `/config` folder.
- Document where to find the same storage from HAOS/Samba via the `addon_configs` share.
- Correct the install-marker name shown in the storage tree for multi-profile aware versions.

### Fixed

- Fix the dashboard Chat tab behind Home Assistant Ingress by preserving WebSocket upgrades through the nginx `/dashboard/api/` proxy.
- Forward `Upgrade` and mapped `Connection` headers for dashboard API routes while keeping normal REST calls on the same path sane.
- Add regression coverage for primary and multi-profile dashboard API routes across Ingress, direct HTTP, and direct HTTPS render modes.

### Verified

- `git diff --check` - OK.
- `python3 -m pytest -q tests/test_dashboard_ingress_patches.py` - 18 passed.
- `python3 -m pytest -q` - 43 passed, 1 skipped.
- `bash -n hermes_agent/nginx-render.sh hermes_agent/run.sh` - OK.
- `python3 -m py_compile hermes_agent/dashboard-patches.py` - OK.
- Live Home Assistant local DEV add-on smoke - add-on started, `nginx -t` passed, dashboard returned HTTP 200 through Ingress, and `/dashboard/api/pty`, `/dashboard/api/ws`, and `/dashboard/api/events` returned `HTTP/1.1 101 Switching Protocols`.

## [1.1.1] - 2026-06-04

### Fixed

- Fix dashboard startup regression by executing the installed dashboard patch helper directly instead of relying on a non-guaranteed `python` alias.
- Use the helper's `#!/usr/bin/env python3` shebang, matching the Python executable installed in the add-on image.
- Add a regression assertion so startup does not reintroduce the bare `python` dependency.

### Verified

- `python3 -m unittest discover -s tests` - 43 tests OK, 1 skipped.
- `python3 -m py_compile hermes_agent/dashboard-patches.py tests/test_dashboard_ingress_patches.py tests/test_multi_profile.py` - OK.
- `bash -n hermes_agent/run.sh hermes_agent/profile-init.sh hermes_agent/nginx-render.sh` - OK.

## [1.1.0] - 2026-06-01

### Added

- Add multi-profile mode via `profiles`; the first profile keeps the existing root URLs and additional profiles are exposed under `/profile/<name>/...`.
- Add Home Assistant-compatible `profile_env_vars` for per-profile `.env` overrides.
- Render nginx routing per profile for dashboard, terminal, and API access.
- Add profile initialization support and per-profile tmux/session naming.
- Add regression tests for multi-profile behavior.

### Changed

- Keep Hermes Gateway in the foreground under Home Assistant s6 so Supervisor tracks the add-on lifecycle correctly.
- Update README and translations for multi-profile support.

### Notes

- Includes the v1.0.8 gateway foreground fix that was tagged but not published as a GitHub Release.
- Thanks to @imcvampire for the multi-profile work.

### Verified

- `python3 -m unittest discover -s tests -q` - 43 tests OK, 1 skipped.
- `git diff --check` - OK.
- `python3 -m py_compile hermes_agent/dashboard-patches.py tests/test_dashboard_ingress_patches.py tests/test_multi_profile.py` - OK.
- `bash -n hermes_agent/run.sh hermes_agent/nginx-render.sh hermes_agent/profile-init.sh` - OK.

## [1.0.8] - 2026-05-28

### Fixed

- Keep Hermes Gateway in the foreground under Home Assistant s6 supervision.
- Ensure Supervisor can correctly track the add-on lifecycle instead of losing sight of a backgrounded gateway process.
- Add a regression test for the foreground gateway behavior.

### Notes

- Tagged as v1.0.8 and later included in the v1.1.0 GitHub Release notes.

## [1.0.7] - 2026-05-17

### Fixed

- Fix dashboard asset loading behind Home Assistant Ingress for modern Hermes dashboard builds.
- Add an add-on-controlled `import.meta.url` fallback for dashboard base-path detection so API, plugin, router, and asset paths keep working when Home Assistant Ingress uses a long random prefix.
- Force Vite to emit relative dashboard asset URLs with `base: "./"` for modern and legacy dashboard sources.
- Rebuild stale dashboard bundles when `index.html` still contains absolute `/assets/...` references.
- Keep legacy dashboard compatibility patches and partial-patch repair behavior.
- Avoid polling `/v1/health` when the API server is disabled, preventing misleading nginx `connect() failed` log noise.

### Changed

- Update the landing page so `/v1/health` is shown as optional API server health, not Gateway health.

### Notes

- Thanks to @imcvampire for the logs and browser Network screenshot that exposed the remaining asset-path failure.

### Verified

- `python3 -m pytest -q` - 13 passed.
- `git diff --check` - OK.
- `python3 -m py_compile hermes_agent/dashboard-patches.py` - OK.
- `bash -n hermes_agent/run.sh` - OK.
- Independent code review passed with no blocking findings.

## [1.0.6] - 2026-05-16

### Fixed

- Fix Home Assistant add-on startup failure introduced in v1.0.5 when direct HTTP/HTTPS ports are enabled.
- Move `map_hash_bucket_size 128;` into the main nginx template before the first `map` block.
- Remove the late duplicate directive from the direct-ports include.
- Add a regression test that locks the directive ordering.

### Verified

- Verified on a real Home Assistant add-on installation with a fresh `/config` runtime.
- Upgrade/start path reached `nginx reloaded` and `All services started`.
- Ingress landing page, dashboard, dashboard deep links, dashboard assets, dashboard API, and `/v1/health` returned 200.

### Notes

- Thanks to @imcvampire for reporting the post-v1.0.5 dashboard startup problem.

## [1.0.5] - 2026-05-16

### Fixed

- Fix Home Assistant add-on startup failures caused by fragile dashboard source patching after upstream Hermes dashboard changes.
- Move dashboard source rewriting into a tested helper script instead of multi-expression `sed` calls.
- Skip source patches for modern Hermes dashboards that already support proxy prefixes via `X-Forwarded-Prefix`.
- Repair partially patched v1.0.4 dashboard sources from failed previous starts.
- Keep legacy fallback patches for older root-path-only Hermes dashboard sources.
- Forward the dashboard prefix from Home Assistant Ingress or custom reverse proxies to Hermes.
- Add regression tests for modern upstream, legacy fallback, and the `sed` delimiter failure class.

### Notes

- Thanks to @imcvampire for pinpointing the `sed` delimiter crash in PR #4.

## [1.0.4] - 2026-04-24

### Fixed

- Pass a loopback `Host` header to the upstream dashboard when proxying through nginx.
- Improve dashboard reverse-proxy compatibility after the v1.0.3 dashboard hardening work.

### Notes

- Tagged as v1.0.4 but not published as a separate GitHub Release.

## [1.0.3] - 2026-04-20

### Fixed

- Make the dashboard work fully behind Home Assistant Ingress, direct `/dashboard/` mounts, and custom reverse proxies.
- Replace the previous `BASE = "."` workaround with runtime base-path computation from `import.meta.url`.
- Patch `api.ts`, `usePlugins.ts`, and `vite.config.ts` idempotently in-container so API calls, plugin assets, router paths, and built HTML assets stay correctly prefixed.
- Fix the landing-page Gateway indicator by switching the probe to the public `/v1/health` endpoint instead of authenticated `/v1/models`.
- Protect direct-port `/dashboard/api/*` routes with the dashboard session token while keeping `/dashboard/api/status` public for health/status use.

### Added

- Add a README Security Model section covering Home Assistant Ingress, direct-port dashboard auth, and `/v1/*` API Bearer auth.

## [1.0.2] - 2026-04-20

### Fixed

- Restore dashboard compatibility with Hermes Agent v0.10.0 after upstream added a global auth middleware requiring an ephemeral Bearer token on `/api/` endpoints.
- Read the dashboard token from the HTML on startup and inject it server-side through nginx so Basic Auth and Home Assistant Ingress do not strip or consume it.

## [1.0.1] - 2026-04-20

### Added

- Add Web Dashboard support as a new tab alongside Hermes and Terminal through the Home Assistant sidebar.
- Add direct HTTP/HTTPS dashboard exposure through the `enable_dashboard` toggle.
- Expose dashboard pages for status, sessions, analytics, logs, cron, skills, config, and API keys.

### Fixed

- Fix Supervisor loop behavior by tracking the gateway PID correctly and always restarting the gateway, preventing container death on manual gateway restart.

## [1.0.0] - 2026-03-27

### Added

- Initial stable Home Assistant add-on packaging for Hermes Agent.
- Persistent AI agent with SQLite FTS5 long-term memory, self-improving skills, and multi-platform messaging.
- OpenAI-compatible API under `/v1/` for frontends such as Open WebUI and SillyTavern.
- Persistent web terminals backed by tmux through the Home Assistant sidebar.
- HTTP and HTTPS direct LAN access with auto-generated TLS certificates and optional Basic Auth.
- Full persistence for source code, venv, Homebrew, npm, Go, and agent data across add-on updates.
- Editable install so the agent can read and modify its own source code.
- Plugin architecture for custom tools, commands, and hooks.
- Container toolchain with Go 1.26, Node.js 22, Python 3.11, Chromium, GitHub CLI, Homebrew, uv, and common development tools.
- Support for `amd64` and `aarch64`.
