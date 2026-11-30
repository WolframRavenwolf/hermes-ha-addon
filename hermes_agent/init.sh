#!/command/with-contenv bash
# shellcheck shell=bash
# ─────────────────────────────────────────────────────────────────────
# hermes-workspace container-init for the Hermes Agent Home Assistant add-on
#
# Purpose
#   Install (and keep current) the hermes-workspace app inside the
#   add-on's persistent storage so it is available at every container
#   start and survives add-on updates.
#
# Design
#   * Data lives in /config (the add-on's persistent storage), OUTSIDE
#     the add-on image, so an image upgrade replaces only this script
#     and re-creates the app from source on the next boot.
#   * Idempotent: the install is skipped when the marker file
#     /config/.hermes-workspace-install-marker is present.
#   * Never blocks the add-on startup: a failure while installing only
#     warns and logs; the Hermes gateway itself keeps starting.
#   * Does NOT start the workspace dev server here. The add-on starts
#     its agent gateway on port 8642 (profile 0) BEFORE the workspace
#     dev server is launched (see run.sh Section 11), so the workspace
#     dev server can reuse the add-on's agent API instead of binding
#     8642 itself (which would conflict).
#
# Source of truth: outsourc-e/hermes-workspace (https://hermes-workspace.com)
# ─────────────────────────────────────────────────────────────────────
set -u

# ── Paths (persistent) ──────────────────────────────────────────────
WORKSPACE_DIR="${WORKSPACE_DIR:-/config/hermes-workspace}"
MARKER_FILE="${MARKER_FILE:-/config/.hermes-workspace-install-marker}"
LOG_FILE="${LOG_FILE:-/config/.hermes-workspace-init.log}"
SKILL_LINK_DIR="${HOME}/.hermes/skills"

# ── Helpers ─────────────────────────────────────────────────────────
log() { echo "[workspace-init] $*" | tee -a "$LOG_FILE"; }
warn() { echo "[workspace-init][warn] $*" | tee -a "$LOG_FILE" >&2; }

require_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    warn "missing command: $1 (try: apt-get install -y $2)"
  fi
}

# ── 1. Prerequisites ────────────────────────────────────────────────
log "Checking prerequisites ..."

# node22 is installed by the add-on image; verify
if ! command -v node >/dev/null 2>&1; then
  warn "node not found - the add-on image must provide it"
else
  local_node_major="$(node -v | sed -E 's/v([0-9]+).*/\1/')"
  if [ "${local_node_major:-0}" -lt 22 ]; then
    warn "node $(node -v) too old (need 22+)"
  else
    log "node $(node -v) OK"
  fi
fi

require_cmd git git
require_cmd curl

# pnpm (the workspace build tool). The add-on image only ships node/npm;
# enable it via corepack, then fall back to a global npm install.
if ! command -v pnpm >/dev/null 2>&1; then
  log "pnpm not found - enabling via corepack"
  if command -v corepack >/dev/null 2>&1; then
    corepack enable pnpm 2>/dev/null || true
  fi
  if ! command -v pnpm >/dev/null 2>&1; then
    log "installing pnpm globally (npm install -g pnpm)"
    npm install -g pnpm >>"$LOG_FILE" 2>&1 || true
  fi
fi
if command -v pnpm >/dev/null 2>&1; then
  log "pnpm $(pnpm --version) OK"
else
  warn "pnpm unavailable - the workspace npm install will be skipped"
fi

# ── 2. Install (idempotent) ─────────────────────────────────────────
if [ -f "$MARKER_FILE" ]; then
  log "Marker present -> workspace already installed, reuse $WORKSPACE_DIR"
else
  log "Installing hermes-workspace into $WORKSPACE_DIR"

  if [ -d "$WORKSPACE_DIR/.git" ]; then
    # Existing checkout (e.g. after an add-on update) - pull the latest
    if git -C "$WORKSPACE_DIR" pull --ff-only 2>>"$LOG_FILE"; then
      log "workspace updated"
    else
      warn "git pull failed (workspace may be locally modified); reusing checkout"
    fi
  else
    git clone --depth 1 https://github.com/outsourc-e/hermes-workspace.git "$WORKSPACE_DIR" 2>>"$LOG_FILE" \
      || { warn "git clone failed (is the network up?)"; exit 0; }
  fi

  # .env (point the workspace at the add-on's agent gateway on 8642)
  if [ ! -f "$WORKSPACE_DIR/.env" ]; then
    cp "$WORKSPACE_DIR/.env.example" "$WORKSPACE_DIR/.env" 2>>"$LOG_FILE" || true
    {
      echo
      echo "# ── hermes-workspace container-init (add-on) ──"
      echo "HERMES_API_URL=http://127.0.0.1:8642"
    } >> "$WORKSPACE_DIR/.env"
    log ".env ready"
  fi

  # npm dependency install
  if command -v pnpm >/dev/null 2>&1; then
    (
      cd "$WORKSPACE_DIR" || exit 1
      pnpm install --frozen-lockfile 2>>"$LOG_FILE" || pnpm install 2>>"$LOG_FILE"
    )
    log "npm dependencies installed"
  else
    warn "skipping npm install (pnpm unavailable)"
  fi

  # Link bundled skills into the add-on's Hermes skills directory
  mkdir -p "$SKILL_LINK_DIR" 2>>"$LOG_FILE" || true
  if [ -d "$WORKSPACE_DIR/skills" ]; then
    for skill_path in "$WORKSPACE_DIR/skills"/*/; do
      [ -e "$SKILL_LINK_DIR/$(basename "$skill_path")" ] && continue
      ln -sf "$skill_path" "$SKILL_LINK_DIR/$(basename "$skill_path")" 2>>"$LOG_FILE" || true
    done
    log "skills linked: $(ls -1 "$WORKSPACE_DIR/skills" 2>/dev/null | tr '\n' ' ')"
  fi

  # Marker (after successful install)
  short="$(cd "$WORKSPACE_DIR" 2>/dev/null && git rev-parse --short HEAD 2>/dev/null || echo unknown)"
  echo "workspace-$short" > "$MARKER_FILE"
  log "Install complete (tag: $short)"
fi

log "container-init done"
