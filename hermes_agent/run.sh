#!/command/with-contenv bash
# shellcheck shell=bash
# ─────────────────────────────────────────────────────────────────────
# Hermes Agent HA Add-on Entrypoint
# ─────────────────────────────────────────────────────────────────────
set -euo pipefail

# ── Section 1: Read options ──────────────────────────────────────────
OPTIONS_FILE="/data/options.json"
if [ ! -f "$OPTIONS_FILE" ]; then
    echo "[run] FATAL: $OPTIONS_FILE not found"
    exit 1
fi

opt() { jq -r ".${1} // empty" "$OPTIONS_FILE"; }
opt_bool() { jq -r ".${1} // false" "$OPTIONS_FILE"; }

GIT_URL=$(opt git_url)
GIT_REF=$(opt git_ref)
GIT_TOKEN=$(opt git_token)
AUTO_UPDATE=$(opt_bool auto_update)
HASS_URL=$(opt hass_url)
HASS_TOKEN=$(opt homeassistant_token)
# shellcheck disable=SC2034  # consumed by resolve_profiles in profile-init.sh
HERMES_HOME_DIR=$(opt hermes_home)
# shellcheck disable=SC2034  # consumed by resolve_profiles in profile-init.sh
# Preserve the documented default even when upgrading from an options.json that
# predates profiles_base, while still allowing an explicit empty value to keep
# legacy flat profile directories.
PROFILES_BASE=$(jq -r 'if has("profiles_base") then (.profiles_base // "") else ".hermes/profiles" end' "$OPTIONS_FILE")
ENABLE_DASHBOARD=$(opt_bool enable_dashboard)
ENABLE_TERMINAL=$(opt_bool enable_terminal)
ENABLE_API=$(opt_bool enable_api)
ENABLE_DESKTOP_BACKEND=$(opt_bool enable_desktop_backend)
ENABLE_WEBAPP=$(opt_bool enable_webapp)

# Validate and normalize the API credential before nginx, installation, or any
# Hermes service can start. The disabled API preserves existing password behavior.
API_SERVER_LIB=""
for _candidate in \
    "/usr/local/lib/hermes-api-server.sh" \
    "$(dirname "${BASH_SOURCE[0]}")/api-server.sh"; do
    if [ -f "$_candidate" ]; then
        API_SERVER_LIB="$_candidate"
        break
    fi
done
if [ -z "$API_SERVER_LIB" ]; then
    echo "[run] FATAL: api-server.sh not found" >&2
    exit 1
fi
# shellcheck source=api-server.sh
source "$API_SERVER_LIB"
GATEWAY_LAUNCHER=""
for _candidate in \
    "/usr/local/lib/hermes-cli/hermes" \
    "/usr/local/lib/hermes-gateway-launcher.py" \
    "$(dirname "${BASH_SOURCE[0]}")/gateway-launcher.py"; do
    if [ -f "$_candidate" ]; then
        GATEWAY_LAUNCHER="$_candidate"
        break
    fi
done
if [ -z "$GATEWAY_LAUNCHER" ]; then
    echo "[run] FATAL: gateway-launcher.py not found" >&2
    exit 1
fi
GATEWAY_CHILD=""
for _candidate in \
    "/usr/local/lib/hermes-gateway-child.sh" \
    "$(dirname "${BASH_SOURCE[0]}")/gateway-child.sh"; do
    if [ -x "$_candidate" ]; then
        GATEWAY_CHILD="$_candidate"
        break
    fi
done
if [ -z "$GATEWAY_CHILD" ]; then
    echo "[run] FATAL: gateway-child.sh not found or not executable" >&2
    exit 1
fi
GATEWAY_SUPERVISOR=""
for _candidate in \
    "/usr/local/lib/hermes-gateway-supervisor.py" \
    "$(dirname "${BASH_SOURCE[0]}")/gateway-supervisor.py"; do
    if [ -f "$_candidate" ]; then
        GATEWAY_SUPERVISOR="$_candidate"
        break
    fi
done
if [ -z "$GATEWAY_SUPERVISOR" ]; then
    echo "[run] FATAL: gateway-supervisor.py not found" >&2
    exit 1
fi
GATEWAY_LOGGER=""
for _candidate in \
    "/usr/local/lib/hermes-gateway-logger.py" \
    "$(dirname "${BASH_SOURCE[0]}")/gateway-logger.py"; do
    if [ -f "$_candidate" ]; then
        GATEWAY_LOGGER="$_candidate"
        break
    fi
done
if [ -z "$GATEWAY_LOGGER" ]; then
    echo "[run] FATAL: gateway-logger.py not found" >&2
    exit 1
fi
if ! api_server_read_json_string \
    "$OPTIONS_FILE" access_password "" ACCESS_PASSWORD; then
    echo "[run] FATAL: could not read access_password" >&2
    exit 1
fi
api_server_validate_env_records "$OPTIONS_FILE" || exit 1
api_server_validate_options || exit 1

# ── Section 2: System setup ─────────────────────────────────────────
# Timezone: sync /etc/localtime + /etc/timezone from HA's TZ env var
if [ -n "$TZ" ] && [[ "$TZ" != *..* ]] && [ -f "/usr/share/zoneinfo/$TZ" ]; then
    ln -snf "/usr/share/zoneinfo/$TZ" /etc/localtime
    echo "$TZ" > /etc/timezone
    echo "[run] Timezone: $TZ"
fi

# IPv4 DNS priority (always enabled — no practical IPv6-only home networks)
if grep -q "^precedence ::ffff:0:0/96  100" /etc/gai.conf 2>/dev/null; then
    : # already active
elif grep -q "^#[[:space:]]*precedence ::ffff:0:0/96  100" /etc/gai.conf 2>/dev/null; then
    sed -i 's/^#[[:space:]]*\(precedence ::ffff:0:0\/96  100\)/\1/' /etc/gai.conf
else
    echo "precedence ::ffff:0:0/96  100" >> /etc/gai.conf
fi

# HA's s6 supervises this wrapper; keep upstream Hermes in foreground mode.
export HERMES_GATEWAY_NO_SUPERVISE=1

# ── Section 3: Profile resolution ────────────────────────────────────
# Source the profile-init library. Resolves the `profiles` list (or legacy
# `hermes_home`) into PROFILE_* arrays and per-profile port arrays.
PROFILE_INIT_LIB=""
for _candidate in \
    "/usr/local/lib/hermes-profile-init.sh" \
    "$(dirname "${BASH_SOURCE[0]}")/profile-init.sh"; do
    if [ -f "$_candidate" ]; then
        PROFILE_INIT_LIB="$_candidate"
        break
    fi
done
if [ -z "$PROFILE_INIT_LIB" ]; then
    echo "[run] FATAL: profile-init.sh not found"
    exit 1
fi
# shellcheck source=profile-init.sh
source "$PROFILE_INIT_LIB"

resolve_profiles || exit 1

PRIMARY_HOME="${PROFILE_HOMES[0]}"
export HERMES_HOME="$PRIMARY_HOME"

echo "[run] Profiles (${#PROFILE_DIRS[@]}):"
for i in "${!PROFILE_DIRS[@]}"; do
    prefix_label="${PROFILE_PATH_PREFIX[$i]:-/}"
    echo "[run]   [$i] ${PROFILE_NAMES[$i]} → ${PROFILE_HOMES[$i]} (route: $prefix_label)"
done

# ── Section 3b: System paths ─────────────────────────────────────────
BREW_DIR="$HOME/.linuxbrew"
NODE_DIR="$HOME/.npm-global"
GO_DIR="$HOME/.go"
CERTS_DIR="$HOME/.certs"
INGRESS_PORT=49169
HTTP_PORT=8080
HTTPS_PORT=8443
DESKTOP_BACKEND_PORT=9119

# Desktop backend lifecycle helpers. The feature is opt-in and validation runs
# before nginx or any Hermes service starts.
DESKTOP_BACKEND_LIB=""
for _candidate in \
    "/usr/local/lib/hermes-desktop-backend.sh" \
    "$(dirname "${BASH_SOURCE[0]}")/desktop-backend.sh"; do
    if [ -f "$_candidate" ]; then
        DESKTOP_BACKEND_LIB="$_candidate"
        break
    fi
done
if [ -z "$DESKTOP_BACKEND_LIB" ]; then
    echo "[run] FATAL: desktop-backend.sh not found"
    exit 1
fi
# shellcheck source=desktop-backend.sh
source "$DESKTOP_BACKEND_LIB"
desktop_backend_validate_options || exit 1
WEBAPP_LIB=""
for _candidate in \
    "/usr/local/lib/hermes-webapp.sh" \
    "$(dirname "${BASH_SOURCE[0]}")/webapp.sh"; do
    if [ -f "$_candidate" ]; then
        WEBAPP_LIB="$_candidate"
        break
    fi
done
if [ -z "$WEBAPP_LIB" ]; then
    echo "[run] FATAL: webapp.sh not found"
    exit 1
fi
# shellcheck source=webapp.sh
source "$WEBAPP_LIB"
webapp_validate_options || exit 1

# Start nginx early with loading page (replaced with full config after setup)
cat > /etc/nginx/nginx.conf << LOADCONF
worker_processes 1;
pid /var/run/nginx.pid;
error_log stderr warn;
events { worker_connections 64; }
http {
    server {
        listen ${INGRESS_PORT};
        location / { root /var/www; try_files /loading.html =404; }
        location = /health { return 200 "OK\n"; add_header Content-Type text/plain; }
    }
}
LOADCONF
nginx
echo "[run] Loading page active (ingress: $INGRESS_PORT)"

# Create persistent directories (only system infra — Hermes creates its own)
mkdir -p "$NODE_DIR/lib" "$GO_DIR/bin" "$CERTS_DIR"
for i in "${!PROFILE_DIRS[@]}"; do
    mkdir -p "${PROFILE_HOMES[$i]}"
done

# Go
export GOPATH="$GO_DIR"
export GOBIN="$GO_DIR/bin"
export PATH="$GOBIN:$PATH"

# Node global
export NPM_CONFIG_PREFIX="$NODE_DIR"
export PATH="$NODE_DIR/bin:$PATH"

# Homebrew: sync from image on first boot, then persistent
BREW_IMAGE="/home/linuxbrew/.linuxbrew"
if [ -d "$BREW_IMAGE" ] && [ ! -d "$BREW_DIR/bin" ]; then
    echo "[run] First boot: syncing Homebrew to persistent storage..."
    rsync -a "$BREW_IMAGE/" "$BREW_DIR/"
    echo "[run] Homebrew synced"
fi
if [ -d "$BREW_DIR/bin" ]; then
    export HOMEBREW_PREFIX="$BREW_DIR"
    export HOMEBREW_CELLAR="$BREW_DIR/Cellar"
    export HOMEBREW_REPOSITORY="$BREW_DIR/Homebrew"
    export PATH="$BREW_DIR/sbin:$BREW_DIR/bin:$PATH"
fi

# Snapshot PATH before adding any per-profile venv — used when building per-shell PATH.
BASE_PATH="$PATH"

# ── Section 4: Shell environment ─────────────────────────────────────
# ~/.bashrc: persistent, create-if-missing (user-editable)
if [ ! -f /config/.bashrc ]; then
    cat > /config/.bashrc << 'BASHRC'
# Source Hermes API keys (.env first, then profile overrides)
[ -f "${HERMES_HOME:=$HOME/.hermes}/.env" ] && set -a && . "$HERMES_HOME/.env" && set +a
# Source Hermes environment (paths, variables, tokens — overrides .env)
[ -f ~/.hermes_profile ] && . ~/.hermes_profile

# If not running interactively, stop here
case $- in
    *i*) ;;
      *) return;;
esac

# Working directory
cd ~

# History
HISTCONTROL=ignoreboth
shopt -s histappend
HISTSIZE=1000000
HISTFILESIZE=1000000

# Shell options
shopt -s checkwinsize
shopt -s globstar

# lesspipe
[ -x /usr/bin/lesspipe ] && eval "$(SHELL=/bin/sh lesspipe)"

# Prompt
PS1='\[\033[01;34m\]\w\[\033[00m\]\$ '

# Colors
if [ -x /usr/bin/dircolors ]; then
    test -r ~/.dircolors && eval "$(dircolors -b ~/.dircolors)" || eval "$(dircolors -b)"
    alias diff='diff --color=auto'
    alias egrep='egrep --color=auto'
    alias fgrep='fgrep --color=auto'
    alias grep='grep --color=auto'
    alias ls='ls --color=auto'
fi

# ls aliases
alias l='ls -CF'
alias la='ls -A'
alias ll='ls -l'
alias lla='ls -Al'

# Alias definitions
[ -f ~/.bash_aliases ] && . ~/.bash_aliases

# Bash completion
if ! shopt -oq posix; then
    if [ -f /usr/share/bash-completion/bash_completion ]; then
        . /usr/share/bash-completion/bash_completion
    elif [ -f /etc/bash_completion ]; then
        . /etc/bash_completion
    fi
fi

# Command-not-found handler
if [ -x /usr/lib/command-not-found ]; then
    command_not_found_handle() { /usr/lib/command-not-found -- "$1"; return $?; }
fi
BASHRC
    echo "[run] Created default .bashrc"
fi

# ~/.profile: persistent, create-if-missing (user-editable)
# Hermes autostart is handled by /usr/local/bin/start-hermes (via ttyd),
# not .profile, to avoid recursion when Hermes spawns login subshells.
if [ ! -f /config/.profile ]; then
    cat > /config/.profile << 'PROFILE'
# Source .bashrc for paths and aliases
[ -f ~/.bashrc ] && . ~/.bashrc
PROFILE
    echo "[run] Created default .profile"
fi

# ── Section 5: Hermes installation (single shared install) ───────────
# Upstream Hermes itself supports multiple profiles via per-profile HERMES_HOME
# directories (see https://hermes-agent.nousresearch.com/docs/user-guide/profiles).
# We therefore install one shared clone + venv and point each profile's
# HERMES_HOME at its own data directory at gateway start time.
SRC_DIR="$HOME/.hermes/hermes-agent"
VENV_DIR="$SRC_DIR/venv"
MARKER_FILE="$HOME/.hermes_install"

compute_marker() {
    local ref="${GIT_REF:-$(cd "$SRC_DIR" 2>/dev/null && git rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)}"
    local hash
    hash="$(cd "$SRC_DIR" 2>/dev/null && git rev-parse HEAD 2>/dev/null || echo none)"
    local subs
    subs="$(find "$SRC_DIR" -mindepth 2 -maxdepth 2 -name pyproject.toml -print 2>/dev/null | while IFS= read -r pyproject; do basename "$(dirname "$pyproject")"; done | sort | paste -sd,)"
    echo "${GIT_URL}|${ref}|${hash}|${subs}"
}

install_needed() {
    local current
    current=$(compute_marker)
    if [ ! -f "$MARKER_FILE" ]; then return 0; fi
    if [ "$(cat "$MARKER_FILE")" != "$current" ]; then return 0; fi
    if [ ! -f "$VENV_DIR/bin/activate" ]; then return 0; fi
    if [ ! -f "$VENV_DIR/bin/hermes" ]; then return 0; fi
    return 1
}

required_python_version() {
    local version="3.11"
    if [ -e "$SRC_DIR/.python-version" ] || [ -L "$SRC_DIR/.python-version" ]; then
        version=$(cat "$SRC_DIR/.python-version") || return 1
    fi
    if [[ ! "$version" =~ ^3\.[0-9]+(\.[0-9]+)?$ ]]; then
        echo "[run] FATAL: .python-version must contain 3.MINOR or 3.MINOR.PATCH" >&2
        return 1
    fi
    printf '%s\n' "$version"
}

hermes_runtime_works() {
    [ -f "$VENV_DIR/bin/activate" ] && [ -x "$VENV_DIR/bin/hermes" ] && \
        [ -x "$VENV_DIR/bin/python" ] || return 1
    local runtime_home status=0
    # Validate against the real, persistent primary home (the runtime the
    # gateway will actually use), not an empty scratch dir. Pointing a probe
    # at an empty HERMES_HOME makes the CLI scaffold a brand-new ~400MB
    # runtime there on every boot (~2m); pointing at the installed home reuses
    # it and costs ~10s. -B still defeats bytecode writes while we exercise the
    # same imports the gateway needs.
    runtime_home="${HERMES_HOME:-$PRIMARY_HOME}"
    (
        cd "$SRC_DIR" || exit 1
        HERMES_HOME="$runtime_home" HERMES_PROFILE="" \
            "$VENV_DIR/bin/python" -B -c '
import sys
expected = tuple(map(int, sys.argv[1].split(".")))
if sys.version_info[:len(expected)] != expected:
    sys.exit(1)
import os
from pathlib import Path

# A sticky profile selection (written by an interactive `hermes profile use`
# in a terminal) must not re-home this probe: the add-on owns HERMES_HOME and
# the gateway masks that selection during its own import
# (_import_fixed_profile_main). Mirror the masking here so the probe validates
# the add-on-managed primary home, not whichever profile was last selected.
_STICKY_FILENAME = "active_profile"
_roots = {Path.home() / ".hermes"}
_env_home = os.environ.get("HERMES_HOME", "").strip()
if _env_home:
    _roots.add(Path(_env_home).expanduser())
try:
    import hermes_constants  # noqa: F401
    _helper = getattr(hermes_constants, "get_default_hermes_root", None)
    if callable(_helper):
        _roots.add(Path(_helper()))
except Exception:
    pass
_sticky = frozenset(root / _STICKY_FILENAME for root in _roots)
_original_exists = Path.exists
_original_is_file = Path.is_file


def _masked(original, path, *args, **kwargs):
    try:
        if Path(str(path)) in _sticky:
            return False
    except (TypeError, ValueError):
        pass
    return original(path, *args, **kwargs)


def _exists_masked(path, *args, **kwargs):
    return _masked(_original_exists, path, *args, **kwargs)


def _is_file_masked(path, *args, **kwargs):
    return _masked(_original_is_file, path, *args, **kwargs)


Path.exists = _exists_masked
Path.is_file = _is_file_masked
try:
    import hermes_cli.main
    import hermes_cli.config
finally:
    Path.exists = _original_exists
    Path.is_file = _original_is_file
' "$1"
    ) || status=$?
    return "$status"
}

resolve_dashboard_build_path() {
    local build_path=""
    if [ -x "$VENV_DIR/bin/python" ]; then
        build_path=$("$VENV_DIR/bin/python" -B -c '
import os
try:
    from pm import ensure
except ImportError:
    try:
        from hermes_constants import find_node_executable
    except (ImportError, AttributeError):
        raise SystemExit(0)
    node = find_node_executable("node")
    if node:
        print(os.path.dirname(node) + os.pathsep + os.environ["PATH"])
else:
    print(ensure("npm").env["PATH"])
') || return 1
    fi
    printf '%s\n' "${build_path:-$PATH}"
}

build_dashboard_frontend() {
    local build_path build_log status
    build_log=$(mktemp) || {
        echo "[run] WARNING: could not create dashboard build log" >&2
        return 1
    }
    if (
        cd "$SRC_DIR" || exit 1
        if [ -f pnpm-workspace.yaml ]; then
            # Workspace dependencies and the compatible pnpm/Node environment
            # belong to Hermes. Its launch preparer also preserves other UIs.
            "$VENV_DIR/bin/python" -B -c '
from pathlib import Path
import subprocess
import sys
from hermes_cli.source_build import source_build_env, prepare_launch_dependencies, build_source_web

try:
    root = Path.cwd()
    env = source_build_env()
    prepare_launch_dependencies(root, env=env)
    build_source_web(root, env=env)
except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
    # Keep the preparer/compiler output in the bounded log, not a traceback.
    print(f"Dashboard frontend build failed: {exc}", file=sys.stderr)
    raise SystemExit(1)
'
        else
            build_path=$(resolve_dashboard_build_path) || exit 1
            export PATH="$build_path"
            cd "$SRC_DIR/web" || exit 1
            npm install || exit 1
            if [ -f "$SRC_DIR/scripts/build/web.mjs" ]; then
                cd "$SRC_DIR" || exit 1
                node scripts/build/web.mjs
            else
                npx vite build --outDir ../hermes_cli/web_dist --emptyOutDir
            fi
        fi
    ) >"$build_log" 2>&1; then
        tail -n 5 "$build_log"
        rm -f "$build_log"
        return 0
    else
        status=$?
        echo "[run] Dashboard frontend build failed; last 20 output lines:" >&2
        tail -n 20 "$build_log" >&2
        rm -f "$build_log"
        return "$status"
    fi
}

install_hermes_core() {
    mkdir -p "$(dirname "$SRC_DIR")"

    local new_clone=false
    # The image supplies the selector; source/venv still belong to this add-on.
    local selector="/usr/local/lib/hermes-source-channel.py"
    if [ ! -f "$selector" ]; then
        selector="$(dirname "${BASH_SOURCE[0]:-/run.sh}")/source-channel.py"
    fi
    local -a profile_args=()
    local profile_home
    for profile_home in "${PROFILE_HOMES[@]}"; do
        profile_args+=(--home "$profile_home")
    done

    # Clone if missing
    if [ ! -d "$SRC_DIR/.git" ]; then
        local selection selected_ref pinned_sha
        selection=$(/usr/bin/python3 -B "$selector" clone "$SRC_DIR" \
            --url "$GIT_URL" --ref "$GIT_REF" "${profile_args[@]}") || return 1
        selected_ref="${selection%%$'\t'*}"
        pinned_sha="${selection#*$'\t'}"
        echo "[run] Cloning Hermes Agent..."
        local clone_url="$GIT_URL"
        if [ -n "$GIT_TOKEN" ]; then
            clone_url=$(echo "$GIT_URL" | sed "s|https://|https://${GIT_TOKEN}@|")
        fi
        local clone_args=()
        if [ -n "$selected_ref" ]; then
            clone_args+=(--branch "$selected_ref")
        fi
        # Keep an unverified or interrupted clone out of the persistent source path.
        if [ -e "$SRC_DIR" ] || [ -L "$SRC_DIR" ]; then
            echo "[run] FATAL: source path exists without a Git checkout" >&2
            return 1
        fi
        local staged_clone
        staged_clone=$(mktemp -d "${SRC_DIR}.clone.XXXXXX") || return 1
        if ! git clone "${clone_args[@]}" "$clone_url" "$staged_clone/source"; then
            rm -rf -- "$staged_clone"
            return 1
        fi
        if [ -n "$pinned_sha" ] && [ "$(cd "$staged_clone/source" && git rev-parse HEAD)" != "$pinned_sha" ]; then
            echo "[run] FATAL: cloned release differs from verified published commit" >&2
            rm -rf -- "$staged_clone"
            return 1
        fi
        mv -- "$staged_clone/source" "$SRC_DIR" || return 1
        rmdir -- "$staged_clone"
        new_clone=true
        (cd "$SRC_DIR" && git submodule update --init --recursive 2>/dev/null || true)
        echo "[run] Clone complete: $(cd "$SRC_DIR" && git log --oneline -1)"
    fi

    # Resolve official blank-ref updates using the selected source's native API.
    # Leave Python/venv installation and all gateway lifecycle work below intact.
    if [ "$AUTO_UPDATE" = "true" ] && [ "$new_clone" = "false" ] && \
        [ "$GIT_URL" = "https://github.com/NousResearch/hermes-agent.git" ] && [ -z "$GIT_REF" ]; then
        local source_python="/usr/bin/python3"
        if [ -x "$VENV_DIR/bin/python" ]; then
            source_python="$VENV_DIR/bin/python"
        fi
        "$source_python" -B "$selector" update "$SRC_DIR" "${profile_args[@]}" || return 1
    elif [ "$AUTO_UPDATE" = "true" ] && [ "$new_clone" = "false" ]; then
        # Preserve explicit refs and custom origins' existing branch/tag behavior.
        echo "[run] Pulling latest changes..."
        (
            cd "$SRC_DIR" || exit 1
            # A retained checkout can change channels between boots. Never stash
            # the restart patch across a pull or pop a pre-existing user stash.
            local prior_stash update_stash=""
            if grep -Fq 'HA-ADDON-RESTART-HANDBACK-PATCHED' hermes_cli/gateway.py 2>/dev/null; then
                /usr/bin/python3 -B "$selector" restore "$SRC_DIR" "${profile_args[@]}" || {
                    echo "[run] Warning: branch update held; reconcile local Hermes changes first" >&2
                    exit 0
                }
            elif ! git diff --quiet HEAD --; then
                # With only submodule edits, stash can succeed without creating an entry.
                prior_stash=$(git rev-parse --verify -q refs/stash || true)
                git stash --quiet || { echo "[run] Warning: branch update held; stash failed" >&2; exit 0; }
                update_stash=$(git rev-parse --verify -q refs/stash || true)
                if [ "$update_stash" = "$prior_stash" ]; then update_stash=""; fi
            fi
            git pull --ff-only 2>/dev/null || echo "[run] Warning: git pull failed (branch may have diverged)"
            if [ -n "$update_stash" ]; then
                [ "$(git rev-parse --verify -q refs/stash)" = "$update_stash" ] || exit 1
                git stash pop --quiet || exit 1
            fi
            git submodule update --init --recursive 2>/dev/null || true
        ) || return 1
    fi

    # Resolve the selected checkout's pin after clone/update, never from the image.
    local python_version backup_dir rebuild=false
    python_version=$(required_python_version) || return 1
    if ! hermes_runtime_works "$python_version"; then
        rebuild=true
    fi
    if install_needed || [ "$rebuild" = "true" ]; then
        # Build at the final path so executable shebangs remain valid. Keep the
        # old environment until a replacement passes installation and imports.
        # Ordinary source updates retain a healthy venv and its extra packages.
        backup_dir=$(mktemp -d "${VENV_DIR}.backup.XXXXXX") || return 1
        if [ "$rebuild" = "true" ] && { [ -e "$VENV_DIR" ] || [ -L "$VENV_DIR" ]; }; then
            mv -- "$VENV_DIR" "$backup_dir/venv" || return 1
            echo "[run] Previous venv saved at $backup_dir/venv until install succeeds"
        fi
        echo "[run] Installing Hermes with Python $python_version (editable)..."
        if (
            if [ "$rebuild" = "true" ]; then
                uv venv "$VENV_DIR" --python "$python_version" || exit 1
            fi
            cd "$SRC_DIR" || exit 1
            uv pip install --python "$VENV_DIR/bin/python" -e ".[all,dev]" 2>&1 | tail -5 || exit 1
            if [ -f "$SRC_DIR/mini-swe-agent/pyproject.toml" ]; then
                uv pip install --python "$VENV_DIR/bin/python" -e "$SRC_DIR/mini-swe-agent" 2>&1 | tail -3 || exit 1
            fi
            if [ -f "$SRC_DIR/tinker-atropos/pyproject.toml" ]; then
                uv pip install --python "$VENV_DIR/bin/python" -e "$SRC_DIR/tinker-atropos" 2>&1 | tail -3 || exit 1
            fi
            hermes_runtime_works "$python_version" || exit 1
            compute_marker > "$backup_dir/marker" || exit 1
            mv -- "$backup_dir/marker" "$MARKER_FILE" || exit 1
        ); then
            rm -rf -- "$backup_dir"
            echo "[run] Install complete"
        else
            echo "[run] FATAL: Python $python_version install/import validation failed" >&2
            if [ "$rebuild" = "true" ]; then
                rm -rf -- "$VENV_DIR"
                if [ -e "$backup_dir/venv" ] || [ -L "$backup_dir/venv" ]; then
                    mv -- "$backup_dir/venv" "$VENV_DIR" || return 1
                    echo "[run] Previous venv restored" >&2
                fi
            fi
            rm -rf -- "$backup_dir"
            return 1
        fi
    else
        echo "[run] Install up to date (marker and Python runtime match)"
    fi

    # Link image-installed npm packages into project node_modules
    if [ ! -e "$SRC_DIR/node_modules/agent-browser" ]; then
        mkdir -p "$SRC_DIR/node_modules"
        ln -snf /usr/lib/node_modules/agent-browser "$SRC_DIR/node_modules/agent-browser"
        (cd "$SRC_DIR" && npm audit fix --silent 2>/dev/null || true)
        echo "[run] Linked agent-browser into project"
    fi

    # Build dashboard web frontend (single build, shared by every profile)
    if [ -f "$SRC_DIR/web/package.json" ]; then
        local rebuild="false"
        local status_file
        status_file="$(mktemp)"

        local gateway_patch_skip=""
        # A later boot can enable branch updates on this same checkout.
        if [ "$GIT_URL" != "https://github.com/NousResearch/hermes-agent.git" ] || [ -n "$GIT_REF" ]; then
            gateway_patch_skip=1
        fi
        if ! HERMES_ADDON_SKIP_GATEWAY_PATCH="$gateway_patch_skip" \
            /usr/local/bin/hermes-dashboard-patches "$SRC_DIR" "$status_file"; then
            echo "[run] WARNING: dashboard compatibility patch failed - continuing startup"
        fi
        if [ -s "$status_file" ]; then
            rebuild="true"
        fi
        rm -f "$status_file"

        if grep -Eq '(src|href)="/assets/' "$SRC_DIR/hermes_cli/web_dist/index.html" 2>/dev/null; then
            rebuild="true"
        fi

        if [ "$rebuild" = "true" ] || [ ! -d "$SRC_DIR/hermes_cli/web_dist/assets" ]; then
            echo "[run] Building dashboard frontend..."
            if build_dashboard_frontend; then
                echo "[run] Dashboard frontend built"
            else
                echo "[run] Warning: dashboard frontend build failed (dashboard will not be available)"
            fi
        fi
    fi
}

install_hermes_core

# Keep the gateway process recognizable to Hermes core without replacing
# Python's argv[0] with a name that breaks Linux venv discovery. A relative
# symlink stays valid when the persisted add-on config is restored elsewhere.
GATEWAY_PYTHON="$VENV_DIR/bin/hermes-gateway"
if [ -e "$GATEWAY_PYTHON" ] && [ ! -L "$GATEWAY_PYTHON" ]; then
    echo "[run] FATAL: reserved gateway interpreter path already exists" >&2
    exit 1
fi
ln -snf python "$GATEWAY_PYTHON"

# Activate the shared venv for any tooling (e.g. dashboard module probe).
# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

# Verify version
HERMES_VERSION="$("$VENV_DIR/bin/hermes" --version 2>/dev/null | head -1 || echo "unknown")"
export HERMES_VERSION
echo "[run] Hermes version: $HERMES_VERSION"
desktop_backend_validate_runtime || exit 1
webapp_validate_runtime || exit 1

# ── Section 6: Initial config scaffolding (per profile) ──────────────
scaffold_profile_files() {
    local i="$1"
    local home="${PROFILE_HOMES[$i]}"
    local name="${PROFILE_NAMES[$i]}"

    if [ ! -f "$home/.env" ] && [ -f "$SRC_DIR/.env.example" ]; then
        cp -p "$SRC_DIR/.env.example" "$home/.env"
        chmod 600 "$home/.env"
        echo "[run] [$name] Created .env from source example (chmod 600)"
    fi
    if [ ! -f "$home/config.yaml" ] && [ -f "$SRC_DIR/cli-config.yaml.example" ]; then
        cp -p "$SRC_DIR/cli-config.yaml.example" "$home/config.yaml"
        echo "[run] [$name] Created config.yaml from source example"
    fi
    if [ ! -f "$home/SOUL.md" ]; then
        cat > "$home/SOUL.md" << 'SOUL_EOF'
# Hermes Agent Persona

<!--
This file defines the agent's personality and tone.
The agent will embody whatever you write here.
Edit this to customize how Hermes communicates with you.

Examples:
  - "You are a warm, playful assistant who uses kaomoji occasionally."
  - "You are a concise technical expert. No fluff, just facts."
  - "You speak like a friendly coworker who happens to know everything."

This file is loaded fresh each message -- no restart needed.
Delete the contents (or this file) to use the default personality.
-->
SOUL_EOF
        echo "[run] [$name] Created SOUL.md template"
    fi
}

for i in "${!PROFILE_DIRS[@]}"; do
    scaffold_profile_files "$i"
done

# tmux config (persistent, user-editable, shared by the profile servers)
if [ ! -f /config/.tmux.conf ]; then
    cat > /config/.tmux.conf << 'TMUX'
set -g default-terminal "tmux-256color"
set -g history-limit 100000
set -g mouse on

# Keep mouse scrolling, but do not open tmux's right-click menus over ttyd.
unbind-key -n MouseDown3Pane
unbind-key -n MouseDown3Status
unbind-key -n MouseDown3StatusLeft
unbind-key -n M-MouseDown3Pane
unbind-key -n M-MouseDown3Status
unbind-key -n M-MouseDown3StatusLeft
# Bookworm's tmux 3.3a does not know the Empty events added later.
run-shell 'tmux unbind-key -n MouseDown3Empty 2>/dev/null || true'
run-shell 'tmux unbind-key -n M-MouseDown3Empty 2>/dev/null || true'
TMUX
    echo "[run] Created default .tmux.conf"
fi

# ── Section 7: Environment variable passthrough ──────────────────────
# apply_env_vars_for_profile + upsert_env_var live in profile-init.sh
for i in "${!PROFILE_DIRS[@]}"; do
    apply_env_vars_for_profile "$i"
done

# HA integration: pass through if set (shared across profiles)
if [ -n "$HASS_TOKEN" ]; then
    export HASS_TOKEN
    echo "[run] HASS_TOKEN injected"
fi
if [ -n "$GIT_TOKEN" ]; then
    export GITHUB_TOKEN="$GIT_TOKEN"
    echo "[run] GITHUB_TOKEN injected"
fi
if [ -n "$HASS_URL" ]; then
    export HASS_URL
    echo "[run] HASS_URL: $HASS_URL"
fi

# nginx htpasswd (shared)
if [ -n "$ACCESS_PASSWORD" ]; then
    echo "hermes:$(printf '%s\n' "$ACCESS_PASSWORD" | openssl passwd -apr1 -stdin)" > /etc/nginx/.htpasswd
    echo "[run] Access password set (API key + nginx basic auth)"
else
    rm -f /etc/nginx/.htpasswd
fi

# ~/.hermes_profile: regenerated every start (shared, defaults to primary).
# HERMES_HOME is set only if unset, so ttyd subprocesses that pre-set it
# (per-profile sessions) keep their own profile.
cat > /config/.hermes_profile << ENVSH
: "\${HERMES_HOME:=$PRIMARY_HOME}"
export HERMES_HOME
export HERMES_GATEWAY_NO_SUPERVISE=1
export HERMES_VERSION="$HERMES_VERSION"
$([ -n "$GIT_TOKEN" ] && echo "export GITHUB_TOKEN=\"$GIT_TOKEN\"")
export GOBIN="$GO_DIR/bin"
export GOPATH="$GO_DIR"
$([ -n "$HASS_TOKEN" ] && echo "export HASS_TOKEN=\"$HASS_TOKEN\"")
$([ -n "$HASS_URL" ] && echo "export HASS_URL=\"$HASS_URL\"")
export HOMEBREW_CELLAR="$BREW_DIR/Cellar"
export HOMEBREW_PREFIX="$BREW_DIR"
export HOMEBREW_REPOSITORY="$BREW_DIR/Homebrew"
export NPM_CONFIG_PREFIX="$NODE_DIR"
export PATH="$VENV_DIR/bin:$BREW_DIR/sbin:$BREW_DIR/bin:$GO_DIR/bin:/usr/local/go/bin:$NODE_DIR/bin:\$PATH"
ENVSH

# ── Section 8: TLS certificates (shared) ─────────────────────────────
if [ ! -f "$CERTS_DIR/server.crt" ]; then
    echo "[run] Generating self-signed TLS certificates..."
    openssl req -x509 -new -nodes -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -keyout "$CERTS_DIR/ca.key" -out "$CERTS_DIR/ca.crt" \
        -days 3650 -subj "/CN=Hermes Agent CA" 2>/dev/null
    openssl req -new -nodes -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 \
        -keyout "$CERTS_DIR/server.key" -out /tmp/server.csr \
        -subj "/CN=hermes-agent" 2>/dev/null
    LAN_IP=$(hostname -I 2>/dev/null | awk '{print $1}' || echo "127.0.0.1")
    openssl x509 -req -in /tmp/server.csr \
        -CA "$CERTS_DIR/ca.crt" -CAkey "$CERTS_DIR/ca.key" \
        -CAcreateserial -out "$CERTS_DIR/server.crt" \
        -days 3650 -extfile <(printf "subjectAltName=DNS:hermes-agent,DNS:localhost,IP:127.0.0.1,IP:%s" "$LAN_IP") 2>/dev/null
    rm -f /tmp/server.csr "$CERTS_DIR/ca.srl"
    chmod 600 "$CERTS_DIR/server.key" "$CERTS_DIR/ca.key"
    echo "[run] TLS certificates generated (CA + server)"
    echo "[run] Install $CERTS_DIR/ca.crt on clients to avoid browser warnings"
else
    echo "[run] TLS certificates: using existing"
fi

# ── Section 9: Render nginx config ───────────────────────────────────
DASHBOARD_AVAILABLE="false"
if "$VENV_DIR/bin/python" -c "from hermes_cli.web_server import start_server" 2>/dev/null; then
    DASHBOARD_AVAILABLE="true"
fi

# Modern Hermes keeps credentials out of HTML. Use its bundled provider when
# present; retained older checkouts keep their ephemeral-token proxy contract.
prepare_dashboard_auth() {
    DASHBOARD_NATIVE_AUTH=false
    DASHBOARD_PASSWORD_HASHES=()
    DASHBOARD_AUTH_SECRETS=()
    WEBAPP_PASSWORD_HASH=""
    WEBAPP_AUTH_SECRET=""
    if [ -n "${ACCESS_PASSWORD//[[:space:]]/}" ] \
        && [ -f "$SRC_DIR/plugins/dashboard_auth/basic/__init__.py" ]; then
        DASHBOARD_NATIVE_AUTH=true
    fi
    local i state password_hash secret home
    for i in "${!PROFILE_DIRS[@]}"; do
        if { [ "$DASHBOARD_NATIVE_AUTH" = true ] && [ "$DASHBOARD_AVAILABLE" = true ]; } \
            || { [ "$i" = 0 ] && [ "$ENABLE_WEBAPP" = true ]; }; then
            home="${PROFILE_HOMES[$i]}"
            state=$(webapp_auth_state "$home") || return 1
            { IFS= read -r password_hash; IFS= read -r secret; } <<< "$state"
            case "$password_hash" in
                scrypt\$*) ;;
                *) echo "[run] FATAL: could not hash access_password for browser sign-in" >&2; return 1 ;;
            esac
            if [ -z "$secret" ]; then
                echo "[run] FATAL: could not prepare the browser signing secret" >&2
                return 1
            fi
            DASHBOARD_PASSWORD_HASHES[$i]="$password_hash"
            DASHBOARD_AUTH_SECRETS[$i]="$secret"
        fi
    done
    if [ "$ENABLE_WEBAPP" = true ]; then
        WEBAPP_PASSWORD_HASH="${DASHBOARD_PASSWORD_HASHES[0]}"
        WEBAPP_AUTH_SECRET="${DASHBOARD_AUTH_SECRETS[0]}"
    fi
}

# Called only in the dashboard child, so no sign-in secrets leak to siblings.
dashboard_auth_environment() {
    local i="$1"
    [ "${DASHBOARD_NATIVE_AUTH:-false}" = true ] || return 0
    unset HERMES_DASHBOARD_BASIC_AUTH_PASSWORD
    export HERMES_DASHBOARD_BASIC_AUTH_USERNAME="hermes"
    export HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH="${DASHBOARD_PASSWORD_HASHES[$i]}"
    export HERMES_DASHBOARD_BASIC_AUTH_SECRET="${DASHBOARD_AUTH_SECRETS[$i]}"
}

prepare_dashboard_auth || exit 1

if [ -n "$ACCESS_PASSWORD" ]; then
    AUTH_BASIC_ON='auth_basic "Hermes Agent"; auth_basic_user_file /etc/nginx/.htpasswd;'
    AUTH_BASIC_OFF='auth_basic off;'
else
    AUTH_BASIC_ON='# no authentication'
    AUTH_BASIC_OFF=''
fi

# Per-profile dashboard tokens — populated after dashboards start.
# Use a placeholder until then so generated nginx config is still valid.
# (Consumed by emit_token_maps / emit_profile_locations in nginx-render.sh.)
# shellcheck disable=SC2034
DASHBOARD_TOKENS=()
for i in "${!PROFILE_DIRS[@]}"; do
    DASHBOARD_TOKENS[$i]="PENDING_TOKEN_$i"
done

# Nginx rendering helpers (sourced from a separate library for testability)
# Resolve adjacent file when run.sh is executed locally; container puts the lib in /usr/local/lib.
NGINX_RENDER_LIB=""
for _candidate in \
    "/usr/local/lib/hermes-nginx-render.sh" \
    "$(dirname "${BASH_SOURCE[0]}")/nginx-render.sh"; do
    if [ -f "$_candidate" ]; then
        NGINX_RENDER_LIB="$_candidate"
        break
    fi
done
if [ -z "$NGINX_RENDER_LIB" ]; then
    echo "[run] FATAL: nginx-render.sh not found"
    exit 1
fi
# shellcheck source=nginx-render.sh
source "$NGINX_RENDER_LIB"

render_nginx_config() {
    # Render ports config if any direct-port service enabled
    local include_ports
    if [ "$ENABLE_DASHBOARD" = "true" ] || [ "$ENABLE_TERMINAL" = "true" ] || [ "$ENABLE_API" = "true" ] || [ "$ENABLE_WEBAPP" = "true" ]; then
        cp /etc/nginx/nginx-ports.conf.tpl /etc/nginx/ports.conf
        emit_token_maps | substitute_marker /etc/nginx/ports.conf '%%DASHBOARD_TOKEN_MAPS%%'
        emit_profile_locations http | substitute_marker /etc/nginx/ports.conf '%%HTTP_PROFILE_LOCATIONS%%'
        emit_profile_locations https | substitute_marker /etc/nginx/ports.conf '%%HTTPS_PROFILE_LOCATIONS%%'
        sed -i \
            -e "s|%%HTTP_PORT%%|${HTTP_PORT}|g" \
            -e "s|%%HTTPS_PORT%%|${HTTPS_PORT}|g" \
            -e "s|%%CERTS_DIR%%|${CERTS_DIR}|g" \
            -e "s|%%AUTH_BASIC_ON%%|${AUTH_BASIC_ON}|g" \
            -e "s|%%AUTH_BASIC_OFF%%|${AUTH_BASIC_OFF}|g" \
            /etc/nginx/ports.conf
        include_ports="include /etc/nginx/ports.conf;"
        echo "[run] Direct ports: enabled (HTTP: $HTTP_PORT, HTTPS: $HTTPS_PORT)"
    else
        include_ports="# direct ports disabled"
        echo "[run] Direct ports: disabled (Ingress only)"
    fi

    cp /etc/nginx/nginx.conf.tpl /etc/nginx/nginx.conf
    emit_upstreams | substitute_marker /etc/nginx/nginx.conf '%%UPSTREAMS%%'
    emit_dashboard_maps | substitute_marker /etc/nginx/nginx.conf '%%DASHBOARD_MAPS%%'
    emit_profile_locations ingress | substitute_marker /etc/nginx/nginx.conf '%%INGRESS_PROFILE_LOCATIONS%%'
    sed -i \
        -e "s|%%INGRESS_PORT%%|${INGRESS_PORT}|g" \
        -e "s|%%CERTS_DIR%%|${CERTS_DIR}|g" \
        -e "s|%%HERMES_VERSION%%|${HERMES_VERSION}|g" \
        -e "s|%%INCLUDE_PORTS%%|${include_ports}|g" \
        /etc/nginx/nginx.conf
}

render_nginx_config

# Render landing page
ADDON_SLUG=$(hostname | tr '-' '_')
SHOW_TERMINAL="false"
[ "$ENABLE_TERMINAL" = "true" ] && SHOW_TERMINAL="true"
SHOW_DASHBOARD="$DASHBOARD_AVAILABLE"
SHOW_DASHBOARD_PORTS="false"
if [ "$ENABLE_DASHBOARD" = "true" ] && [ "$DASHBOARD_AVAILABLE" = "true" ]; then
    SHOW_DASHBOARD_PORTS="true"
fi
SHOW_API="false"
[ "$ENABLE_API" = "true" ] && SHOW_API="true"

# Build profiles JSON for the landing page renderer
build_profiles_json() {
    local i pref
    printf '['
    for i in "${!PROFILE_DIRS[@]}"; do
        [ "$i" -gt 0 ] && printf ','
        pref="${PROFILE_PATH_PREFIX[$i]}"
        printf '{"name":%s,"prefix":%s,"primary":%s}' \
            "$(jq -Rn --arg n "${PROFILE_NAMES[$i]}" '$n')" \
            "$(jq -Rn --arg p "$pref" '$p')" \
            "$([ "$i" -eq 0 ] && echo true || echo false)"
    done
    printf ']'
}
PROFILES_JSON="$(build_profiles_json)"

render_landing_page() {
    local profiles_json_esc
    cp /var/www/landing.html.tpl /var/www/landing.html
    # PROFILES_JSON contains JSON; use a different delimiter so braces don't collide.
    profiles_json_esc=$(printf '%s' "$PROFILES_JSON" | sed 's|[\\/&]|\\&|g')
    sed -i \
        -e "s|%%HERMES_VERSION%%|${HERMES_VERSION}|g" \
        -e "s|%%ADDON_SLUG%%|${ADDON_SLUG}|g" \
        -e "s|%%SHOW_TERMINAL%%|${SHOW_TERMINAL}|g" \
        -e "s|%%SHOW_DASHBOARD%%|${SHOW_DASHBOARD}|g" \
        -e "s|%%SHOW_DASHBOARD_PORTS%%|${SHOW_DASHBOARD_PORTS}|g" \
        -e "s|%%SHOW_API%%|${SHOW_API}|g" \
        -e "s|%%SHOW_WEBAPP%%|${ENABLE_WEBAPP}|g" \
        -e "s|%%PROFILES_JSON%%|${profiles_json_esc}|g" \
        /var/www/landing.html
}

echo "[run] Nginx configured (ingress: $INGRESS_PORT, HTTP: $HTTP_PORT, HTTPS: $HTTPS_PORT)"

# ── Section 10: Start services (per profile) ─────────────────────────
RUN_SH_PID=$$
GATEWAY_PIDS=()
GATEWAY_LOGGER_PIDS=()
GATEWAY_LOG_PIPES=()
GATEWAY_READY_FILES=()
TTYD_HERMES_PIDS=()
TTYD_TERMINAL_PIDS=()
DASHBOARD_PIDS=()
DESKTOP_BACKEND_PID=""

start_gateway_for_profile() {
    local i="$1"
    local home="${PROFILE_HOMES[$i]}"
    local name="${PROFILE_NAMES[$i]}"
    local port="${API_PORTS[$i]}"

    echo "[run] [$name] Starting gateway (API port: $port)..."
    mkdir -p "$home/logs"
    local log_pipe="/run/hermes-gateway-${i}.fifo"
    local ready_file="/run/hermes-gateway-${i}.ready"
    rm -f -- "$log_pipe" "$ready_file"
    mkfifo -m 600 "$log_pipe"
    /usr/bin/env -i PATH="/usr/bin:/bin" \
        "$VENV_DIR/bin/python" "$GATEWAY_LOGGER" \
        "$home/logs/gateway.log" "$log_pipe" "$RUN_SH_PID" &
    local logger_pid=$!
    GATEWAY_LOGGER_PIDS[$i]="$logger_pid"
    GATEWAY_LOG_PIPES[$i]="$log_pipe"
    GATEWAY_READY_FILES[$i]="$ready_file"
    (
        cd "$home"
        export HERMES_HOME="$home"
        export PATH="$VENV_DIR/bin:$BASE_PATH"
        export HERMES_S6_SUPERVISED_CHILD="1"
        export HERMES_ADDON_PROFILE_HOME="$home"
        export HERMES_ADDON_MULTIPLEX_PROFILES="false"
        export HERMES_ADDON_GATEWAY_NO_SUPERVISE="1"
        export HERMES_ADDON_SUPERVISED_CHILD="1"
        export HERMES_ADDON_API_HOST="127.0.0.1"
        export HERMES_ADDON_API_PORT="$port"
        export HERMES_ADDON_API_ENABLED="$ENABLE_API"
        if [ "$ENABLE_API" = "true" ]; then
            export HERMES_ADDON_API_KEY="$ACCESS_PASSWORD"
        else
            export HERMES_ADDON_API_KEY=""
        fi
        # Only the primary gateway serves the Webapp listener, so only it
        # receives the sign-in credential. The add-on option stays
        # authoritative: an exact scrypt hash of the configured password
        # travels in the environment, so neither config.yaml nor the gateway
        # ever holds the plaintext, like the Desktop backend.
        if [ "$i" = "0" ] && [ "$ENABLE_WEBAPP" = "true" ]; then
            unset HERMES_DASHBOARD_BASIC_AUTH_PASSWORD
            export HERMES_DASHBOARD_BASIC_AUTH_USERNAME="hermes"
            export HERMES_DASHBOARD_BASIC_AUTH_PASSWORD_HASH="$WEBAPP_PASSWORD_HASH"
            export HERMES_DASHBOARD_BASIC_AUTH_SECRET="$WEBAPP_AUTH_SECRET"
        fi
        exec "$GATEWAY_CHILD" \
            "$VENV_DIR/bin/python" \
            "$GATEWAY_SUPERVISOR" \
            "$GATEWAY_LAUNCHER" \
            "$ready_file" \
            "$RUN_SH_PID" \
            > "$log_pipe" 2>&1
    ) &
    local pid=$!
    GATEWAY_PIDS[$i]="$pid"
    local ready_pid=""
    local ready=false
    for _ in $(seq 1 100); do
        if [ -f "$ready_file" ]; then
            IFS= read -r ready_pid < "$ready_file" || true
            if [ "$ready_pid" = "$pid" ]; then
                ready=true
                break
            fi
        fi
        if ! kill -0 "$pid" 2>/dev/null; then
            break
        fi
        sleep 0.05
    done
    if [ "$ready" != "true" ]; then
        local startup_status
        if kill -0 "$pid" 2>/dev/null; then
            kill -TERM "$pid" 2>/dev/null || true
            local waited=0
            while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt 20 ]; do
                sleep 0.1
                waited=$((waited + 1))
            done
            if kill -0 "$pid" 2>/dev/null; then
                kill -KILL "$pid" 2>/dev/null || true
            fi
        fi
        set +e
        wait "$pid" 2>/dev/null
        startup_status=$?
        set -e
        cleanup_gateway_logger "$i"
        echo "[run] [$name] FATAL: gateway supervisor failed before readiness (code: $startup_status)" >&2
        return 70
    fi
    echo "[run] [$name] Gateway PID: $pid (logger PID: $logger_pid)"
}

# Install the dedicated hermes startup wrapper (shared, sources .bashrc).
# Each ttyd subprocess sets HERMES_HOME via env before exec, so .bashrc sources
# the right .env for that session.
install_start_hermes_wrapper() {
    cat > /usr/local/bin/start-hermes << 'WRAPPER'
#!/bin/bash
source ~/.bashrc
hermes
ret=$?
if [ $ret -eq 0 ]; then exit 0; fi
echo ""
echo "Hermes exited with code $ret. Shell is available for debugging."
echo "Run 'hermes' to restart, or 'exit' to close."
exec bash
WRAPPER
    chmod +x /usr/local/bin/start-hermes
}

start_ttyd_for_profile() {
    local i="$1"
    local home="${PROFILE_HOMES[$i]}"
    local name="${PROFILE_NAMES[$i]}"
    local prefix="${PROFILE_PATH_PREFIX[$i]}"
    local hermes_port="${TTYD_HERMES_PORTS[$i]}"
    local term_port="${TTYD_TERMINAL_PORTS[$i]}"

    echo "[run] [$name] Starting ttyd (hermes: $hermes_port, terminal: $term_port)..."
    # tmux server env is captured on first new-session and shared by every
    # later session on the same socket. With one shared socket, profile-N's
    # session would inherit profile-0's HERMES_HOME. Use a per-profile
    # socket (`-L`) so each tmux server inherits the right env.
    env HERMES_HOME="$home" \
        ttyd \
            --port "$hermes_port" \
            --interface 127.0.0.1 \
            --base-path "${prefix}/hermes/" \
            --writable -d 3 \
            tmux -L "hermes-${name}" -u new -A -s "hermes-${name}" /usr/local/bin/start-hermes &
    TTYD_HERMES_PIDS[$i]=$!

    env HERMES_HOME="$home" \
        ttyd \
            --port "$term_port" \
            --interface 127.0.0.1 \
            --base-path "${prefix}/terminal/" \
            --writable -d 3 \
            tmux -L "terminal-${name}" -u new -A -s "terminal-${name}" /usr/bin/bash &
    TTYD_TERMINAL_PIDS[$i]=$!
    echo "[run] [$name] ttyd PIDs: hermes=${TTYD_HERMES_PIDS[$i]} terminal=${TTYD_TERMINAL_PIDS[$i]}"
}

start_dashboard_for_profile() {
    local i="$1"
    local home="${PROFILE_HOMES[$i]}"
    local name="${PROFILE_NAMES[$i]}"
    local port="${DASHBOARD_PORTS[$i]}"
    local host="127.0.0.1"
    [ "${DASHBOARD_NATIVE_AUTH:-false}" = true ] && host="0.0.0.0"

    if [ "$DASHBOARD_AVAILABLE" != "true" ]; then
        echo "[run] [$name] Dashboard: not available (web_server module not found)"
        return
    fi
    echo "[run] [$name] Starting dashboard (port: $port)..."
    (
        cd "$home"
        export HERMES_HOME="$home"
        dashboard_auth_environment "$i"
        # A real script survives PM's interpreter handback; its import-time
        # profile mask keeps this exact assigned home even with sticky selection.
        exec "$VENV_DIR/bin/python" /usr/local/lib/hermes-dashboard-launcher.py dashboard --host "$host" --port "${port}" --skip-build --no-open
    ) &
    DASHBOARD_PIDS[$i]=$!
    echo "[run] [$name] Dashboard PID: ${DASHBOARD_PIDS[$i]}"
}

# Legacy fallback only: read the ephemeral token exposed by older dashboards.
# Modern native-auth dashboards keep their session credentials out of HTML.
inject_dashboard_token_for_profile() {
    local i="$1"
    local name="${PROFILE_NAMES[$i]}"
    local port="${DASHBOARD_PORTS[$i]}"

    if [ "$DASHBOARD_AVAILABLE" != "true" ]; then
        return
    fi
    # Native login uses HttpOnly sessions; never scrape or inject HTML tokens.
    [ "${DASHBOARD_NATIVE_AUTH:-false}" = true ] && return 0
    echo "[run] [$name] Waiting for dashboard token..."
    local token=""
    for attempt in $(seq 1 30); do
        token=$(curl --connect-timeout 2 --max-time 3 -s "http://127.0.0.1:${port}/" 2>/dev/null \
            | grep -oP '__HERMES_SESSION_TOKEN__="\K[^"]+' || true)
        if [ -n "$token" ]; then
            break
        fi
        if [ "$attempt" -lt 30 ]; then
            sleep 2
        fi
    done
    if [ -z "$token" ]; then
        echo "[run] [$name] Warning: dashboard token unavailable after 30 attempts; dashboard routes disabled. Set access_password for modern Hermes sign-in, or check the dashboard logs."
        return 1
    fi
    # shellcheck disable=SC2034  # consumed by emit_token_maps / emit_profile_locations in nginx-render.sh
    DASHBOARD_TOKENS[$i]="$token"
    echo "[run] [$name] Dashboard token obtained (${#token} chars)"
}

reload_nginx() {
    echo "[run] Reloading nginx with full config..."
    nginx -s reload
    echo "[run] nginx reloaded"
}

# ── Section 11: Signal handling ──────────────────────────────────────
gateway_group_alive() {
    local pid="$1"
    kill -0 -- "-$pid" 2>/dev/null
}

signal_gateway_tree() {
    local pid="$1"
    local signal="$2"
    if gateway_group_alive "$pid"; then
        kill -s "$signal" -- "-$pid" 2>/dev/null || true
    elif kill -0 "$pid" 2>/dev/null; then
        kill -s "$signal" "$pid" 2>/dev/null || true
    fi
}

cleanup_gateway_descendants() {
    local pid="$1"
    if ! gateway_group_alive "$pid"; then
        return
    fi
    kill -TERM -- "-$pid" 2>/dev/null || true
    local waited=0
    while gateway_group_alive "$pid" && [ "$waited" -lt 20 ]; do
        sleep 0.1
        waited=$((waited + 1))
    done
    if gateway_group_alive "$pid"; then
        kill -KILL -- "-$pid" 2>/dev/null || true
    fi
}

stop_gateway_tree() {
    local pid="$1"
    local name="$2"
    signal_gateway_tree "$pid" TERM
    local waited=0
    while { kill -0 "$pid" 2>/dev/null || gateway_group_alive "$pid"; } \
        && [ "$waited" -lt 100 ]; do
        sleep 0.1
        waited=$((waited + 1))
    done
    if kill -0 "$pid" 2>/dev/null || gateway_group_alive "$pid"; then
        echo "[run] [$name] FATAL: gateway slot supervisor did not prove containment before timeout" >&2
        return 70
    fi
    local supervisor_status
    set +e
    wait "$pid" 2>/dev/null
    supervisor_status=$?
    set -e
    if [ "$supervisor_status" -ne 0 ]; then
        echo "[run] [$name] FATAL: unsafe gateway supervisor exit: $supervisor_status" >&2
        return "$supervisor_status"
    fi
    return 0
}

cleanup_gateway_logger() {
    local i="$1"
    local logger_pid="${GATEWAY_LOGGER_PIDS[$i]:-}"
    local log_pipe="${GATEWAY_LOG_PIPES[$i]:-}"
    local ready_file="${GATEWAY_READY_FILES[$i]:-}"
    if [ -n "$logger_pid" ]; then
        local waited=0
        while kill -0 "$logger_pid" 2>/dev/null && [ "$waited" -lt 20 ]; do
            sleep 0.1
            waited=$((waited + 1))
        done
        if kill -0 "$logger_pid" 2>/dev/null; then
            kill -TERM "$logger_pid" 2>/dev/null || true
            waited=0
            while kill -0 "$logger_pid" 2>/dev/null && [ "$waited" -lt 10 ]; do
                sleep 0.1
                waited=$((waited + 1))
            done
        fi
        if kill -0 "$logger_pid" 2>/dev/null; then
            kill -KILL "$logger_pid" 2>/dev/null || true
        fi
        wait "$logger_pid" 2>/dev/null || true
    fi
    if [ -n "$log_pipe" ]; then
        rm -f -- "$log_pipe"
    fi
    if [ -n "$ready_file" ]; then
        rm -f -- "$ready_file"
    fi
    unset 'GATEWAY_LOGGER_PIDS[i]' 'GATEWAY_LOG_PIPES[i]' 'GATEWAY_READY_FILES[i]'
}

SHUTDOWN_PENDING=false

request_shutdown() {
    SHUTDOWN_PENDING=true
}

start_gateway_signal_safe() {
    # Bash runs traps between commands. Defer termination until the supervisor
    # has published its post-reexec ready state or startup cleanup has finished.
    local start_status
    trap request_shutdown SIGTERM SIGINT
    set +e
    start_gateway_for_profile "$@"
    start_status=$?
    set -e
    trap shutdown SIGTERM SIGINT
    if [ "$SHUTDOWN_PENDING" = "true" ]; then
        shutdown
    fi
    return "$start_status"
}

supervise_gateway_profile() {
    local i="$1"
    local pid="${GATEWAY_PIDS[$i]:-}"
    local logger_pid="${GATEWAY_LOGGER_PIDS[$i]:-}"
    if [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null; then
        if [ -n "$pid" ]; then
            set +e; wait "$pid" 2>/dev/null; EXIT_CODE=$?; set -e
        else
            EXIT_CODE=127
        fi
        cleanup_gateway_logger "$i"
        if [ "$EXIT_CODE" -ne 0 ]; then
            echo "[run] [${PROFILE_NAMES[$i]}] FATAL: unsafe gateway supervisor exit: $EXIT_CODE" >&2
            return "$EXIT_CODE"
        fi
        echo "[run] [${PROFILE_NAMES[$i]}] Gateway slot exited with containment proven; restarting in 3s..."
        echo "[run] (Use the shutdown handler to stop the container.)"
        sleep 3
        start_gateway_signal_safe "$i"
    elif [ -z "$logger_pid" ] || ! kill -0 "$logger_pid" 2>/dev/null; then
        if [ -n "$logger_pid" ]; then
            set +e; wait "$logger_pid" 2>/dev/null; LOGGER_EXIT_CODE=$?; set -e
        else
            LOGGER_EXIT_CODE=127
        fi
        echo "[run] [${PROFILE_NAMES[$i]}] Gateway logger exited (code: $LOGGER_EXIT_CODE); restarting gateway tree in 3s..."
        stop_gateway_tree "$pid" "${PROFILE_NAMES[$i]}"
        cleanup_gateway_logger "$i"
        sleep 3
        start_gateway_signal_safe "$i"
    fi
}

shutdown() {
    echo ""
    echo "[run] Shutting down..."
    local shutdown_status=0
    nginx -s quit 2>/dev/null || true
    echo "[run] nginx stopped"
    desktop_backend_stop
    if [ -n "${WEBAPP_BUILD_PID:-}" ] && kill -0 "$WEBAPP_BUILD_PID" 2>/dev/null; then
        kill -TERM "$WEBAPP_BUILD_PID" 2>/dev/null || true
        echo "[run] Webapp bundle build stopped"
    fi
    for i in "${!PROFILE_DIRS[@]}"; do
        for pid in "${TTYD_TERMINAL_PIDS[$i]:-}" "${TTYD_HERMES_PIDS[$i]:-}" "${DASHBOARD_PIDS[$i]:-}"; do
            if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
                kill "$pid" 2>/dev/null || true
            fi
        done
    done
    echo "[run] ttyd + dashboards stopped"
    for i in "${!PROFILE_DIRS[@]}"; do
        local pid="${GATEWAY_PIDS[$i]:-}"
        if [ -n "$pid" ]; then
            local gateway_status
            set +e
            stop_gateway_tree "$pid" "${PROFILE_NAMES[$i]}"
            gateway_status=$?
            set -e
            if [ "$gateway_status" -ne 0 ]; then
                shutdown_status="$gateway_status"
            fi
        fi
        cleanup_gateway_logger "$i"
        if [ -n "$pid" ]; then
            echo "[run] [${PROFILE_NAMES[$i]}] Gateway stopped"
        fi
    done
    echo "[run] Shutdown complete"
    exit "$shutdown_status"
}

# Register signal handler BEFORE starting services
trap shutdown SIGTERM SIGINT

# Supporting Hermes revisions require named profiles to opt into the add-on's
# existing one-gateway-per-profile topology. Complete every config write before
# the first gateway so a partial topology can never be launched.
configure_profile_topology "$VENV_DIR/bin/python" "$VENV_DIR/bin/hermes"

# The Webapp listener belongs to the primary gateway and reads host/port once,
# at startup. Write both before the first gateway so no restart is needed.
webapp_configure "${PROFILE_HOMES[0]}" || exit 1
webapp_warn_if_basic_auth_disabled "${PROFILE_HOMES[0]}"
# Only the primary gateway serves the Webapp. A profile that was primary before
# a reorder would otherwise keep its own listener enabled and collide on the
# published port.
if [ "${#PROFILE_DIRS[@]}" -gt 1 ]; then
    for i in "${!PROFILE_DIRS[@]}"; do
        [ "$i" = "0" ] && continue
        ( ENABLE_WEBAPP=false; webapp_configure "${PROFILE_HOMES[$i]}" )
    done
fi

install_start_hermes_wrapper

for i in "${!PROFILE_DIRS[@]}"; do
    start_gateway_signal_safe "$i"
    start_ttyd_for_profile "$i"
    start_dashboard_for_profile "$i"
done

desktop_backend_start

for i in "${!PROFILE_DIRS[@]}"; do
    if ! inject_dashboard_token_for_profile "$i"; then
        DASHBOARD_AVAILABLE="false"
        SHOW_DASHBOARD="false"
        SHOW_DASHBOARD_PORTS="false"
        echo "[run] Dashboard disabled after token acquisition failure; other add-on services will continue"
        break
    fi
done

render_landing_page

# Re-render nginx now that we have real dashboard tokens
render_nginx_config

reload_nginx

webapp_start_build "${PROFILE_HOMES[0]}"

echo "[run] All services started"
BASE_URL="${HASS_URL:-http://localhost}"
BASE_SCHEME="${BASE_URL%%://*}"
BASE_HOST="${BASE_URL#*://}"
BASE_HOST="${BASE_HOST%%:*}"
BASE_HOST="${BASE_HOST%%/*}"
if [ "$BASE_SCHEME" = "https" ]; then
    BASE_URL="${BASE_SCHEME}://${BASE_HOST}:${HTTPS_PORT}"
else
    BASE_URL="${BASE_SCHEME}://${BASE_HOST}:${HTTP_PORT}"
fi
echo "─────────────────────────────────────────────"
echo " ${HERMES_VERSION}"
for i in "${!PROFILE_DIRS[@]}"; do
    prefix="${PROFILE_PATH_PREFIX[$i]}"
    label="${PROFILE_NAMES[$i]}"
    echo " Profile ${label} (PID ${GATEWAY_PIDS[$i]}):"
    echo "   Hermes:    ${BASE_URL}${prefix}/hermes/"
    [ "$DASHBOARD_AVAILABLE" = "true" ] && echo "   Dashboard: ${BASE_URL}${prefix}/dashboard/"
    echo "   Terminal:  ${BASE_URL}${prefix}/terminal/"
    echo "   API:       ${BASE_URL}${prefix}/v1/"
done
[ "$ENABLE_DESKTOP_BACKEND" = "true" ] && echo " Desktop:    container port ${DESKTOP_BACKEND_PORT} (use the Home Assistant Network host port)"
[ "$ENABLE_WEBAPP" = "true" ] && echo " Webapp:     ${BASE_URL}/webapp/ (also optional container port ${WEBAPP_PORT}; builds in the background)"
echo "─────────────────────────────────────────────"

# ── Section 12: Supervisor loop ──────────────────────────────────────
while true; do
    desktop_backend_supervise
    for i in "${!PROFILE_DIRS[@]}"; do
        supervise_gateway_profile "$i"
    done
    sleep 5
done

shutdown
