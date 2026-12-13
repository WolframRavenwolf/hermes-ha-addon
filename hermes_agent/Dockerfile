ARG BUILD_FROM
FROM ${BUILD_FROM}

# ── System packages ──────────────────────────────────────────────────
RUN apt-get update && apt-get install -y --no-install-recommends \
        # Prerequisites
        git nginx rsync tmux \
        # System packages
        ripgrep ffmpeg \
        # Dependencies
        build-essential python3-dev libffi-dev \
        # Chromium (Browser Automation)
        chromium \
        # Hermes Agent Screen (TigerVNC + minimal Xfce desktop)
        tigervnc-standalone-server \
        xfce4-panel xfwm4 xfdesktop4 xfce4-settings xfce4-terminal \
        dbus-x11 x11-xserver-utils x11-utils x11-xkb-utils xauth fonts-dejavu-core \
        # SQLite with FTS5 (Memory)
        sqlite3 libsqlite3-dev \
        # Homebrew deps
        file \
        # Python deps
        python3-pip python3-venv python3-yaml \
        # Important Extras
        iputils-ping less netcat-openbsd \
        # Standard Extras
        bash-completion command-not-found nano openssh-client wget \
        # Optional Extras
        bat bc dnsutils fd-find ghostscript htop imagemagick moreutils tree unzip vim yq zip \
    && rm -rf /var/lib/apt/lists/* \
    && ln -s /usr/bin/batcat /usr/local/bin/bat

ENV LANG=C.UTF-8 \
    PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium

# ── uv (Astral) ─────────────────────────────────────────────────────
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy

# ── Node.js 22 ──────────────────────────────────────────────────────
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/* \
    && npm install -g agent-browser

# ── GitHub CLI ───────────────────────────────────────────────────────
RUN curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg \
        -o /usr/share/keyrings/githubcli-archive-keyring.gpg \
    && echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
        > /etc/apt/sources.list.d/github-cli.list \
    && apt-get update && apt-get install -y --no-install-recommends gh \
    && rm -rf /var/lib/apt/lists/*

# ── Go 1.26 ─────────────────────────────────────────────────────────
RUN ARCH=$(dpkg --print-architecture) \
    && case "$ARCH" in \
        amd64) SHA256=031f088e5d955bab8657ede27ad4e3bc5b7c1ba281f05f245bcc304f327c987a ;; \
        arm64) SHA256=a290581cfe4fe28ddd737dde3095f3dbeb7f2e4065cab4eae44dfc53b760c2f7 ;; \
        *) echo "Unsupported Go architecture: $ARCH" >&2; exit 1 ;; \
    esac \
    && archive=$(mktemp) \
    && trap 'rm -f "$archive"' EXIT \
    && curl -fsSL --retry 3 --retry-all-errors --retry-delay 1 \
        --connect-timeout 30 --max-time 300 \
        -o "$archive" "https://go.dev/dl/go1.26.1.linux-${ARCH}.tar.gz" \
    && printf '%s  %s\n' "$SHA256" "$archive" | sha256sum -c - \
    && tar -C /usr/local -xz -f "$archive"
ENV PATH="/usr/local/go/bin:${PATH}"

# ── ttyd (compiled from source for glibc forkpty) ────────────────────
ARG TTYD_VERSION=1.7.7
RUN apt-get update && apt-get install -y --no-install-recommends \
        cmake libjson-c-dev libwebsockets-dev \
    && git clone --branch "$TTYD_VERSION" --depth 1 \
        https://github.com/tsl0922/ttyd.git /tmp/ttyd \
    && cd /tmp/ttyd && mkdir build && cd build \
    && cmake .. -DCMAKE_BUILD_TYPE=Release \
    && make -j"$(nproc)" && make install \
    && rm -rf /tmp/ttyd \
    && apt-get purge -y cmake \
    && apt-get autoremove -y && rm -rf /var/lib/apt/lists/* \
    && ttyd --version

# ── Homebrew (Linuxbrew) ────────────────────────────────────────────
RUN useradd -r -m -s /bin/bash -d /home/linuxbrew linuxbrew \
    && mkdir -p /opt/linuxbrew \
    && chown -R linuxbrew:linuxbrew /opt/linuxbrew
RUN su - linuxbrew -c \
    'NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"' \
    && /home/linuxbrew/.linuxbrew/bin/brew --version

# ── Addon files ──────────────────────────────────────────────────────
COPY run.sh /
COPY api-server.sh /usr/local/lib/hermes-api-server.sh
COPY source-channel.py /usr/local/lib/hermes-source-channel.py
COPY gateway-launcher.py /usr/local/lib/hermes-gateway-launcher.py
COPY gateway-launcher.py /usr/local/lib/hermes-cli/hermes
COPY dashboard-launcher.py /usr/local/lib/hermes-dashboard-launcher.py
COPY gateway-child.sh /usr/local/lib/hermes-gateway-child.sh
COPY gateway-supervisor.py /usr/local/lib/hermes-gateway-supervisor.py
COPY gateway-logger.py /usr/local/lib/hermes-gateway-logger.py
COPY nginx-render.sh /usr/local/lib/hermes-nginx-render.sh
COPY profile-init.sh /usr/local/lib/hermes-profile-init.sh
COPY desktop-backend.sh /usr/local/lib/hermes-desktop-backend.sh
COPY webapp.sh /usr/local/lib/hermes-webapp.sh
COPY webapp-auth-state.py /usr/local/bin/hermes-webapp-auth-state
COPY desktop-backend-launcher.py /usr/local/bin/hermes-desktop-backend
COPY nginx.conf.tpl /etc/nginx/nginx.conf.tpl
COPY nginx-ports.conf.tpl /etc/nginx/nginx-ports.conf.tpl
COPY landing.html.tpl /var/www/landing.html.tpl
COPY loading.html /var/www/loading.html
COPY brew-wrapper.sh /usr/local/bin/brew-wrapper
COPY dashboard-patches.py /usr/local/bin/hermes-dashboard-patches
RUN chmod +x /run.sh /usr/local/bin/brew-wrapper /usr/local/bin/hermes-dashboard-patches /usr/local/bin/hermes-desktop-backend /usr/local/lib/hermes-gateway-child.sh

# ── nginx dirs ───────────────────────────────────────────────────────
RUN mkdir -p /var/www /var/log/nginx /run/nginx

# Runtime HOME (build uses /root, runtime uses /config = addon persistent storage)
ENV HOME=/config

CMD ["/run.sh"]
