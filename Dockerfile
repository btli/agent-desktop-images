# syntax=docker/dockerfile:1
# Build for linux/amd64 with --build-context controls=<controller repository>.
FROM rust:1.95-trixie AS controller
WORKDIR /build
COPY --from=controls Cargo.toml Cargo.lock messaging.json ./
COPY --from=controls src/ ./src/
RUN cargo build --locked --release

FROM node:24-trixie-slim AS mcp
RUN apt-get update && apt-get install -y --no-install-recommends python3-minimal && \
    rm -rf /var/lib/apt/lists/*
ARG CHROME_DEVTOOLS_MCP_VERSION=1.16.0
RUN npm install --prefix /opt/desktop-mcp --no-fund --no-audit --omit=dev \
    "chrome-devtools-mcp@${CHROME_DEVTOOLS_MCP_VERSION}"
RUN --mount=type=bind,from=controls,source=mcp,target=/mnt/mcp \
    src=/opt/desktop-mcp/node_modules/chrome-devtools-mcp/out/Default/gen/src && \
    install -m 0644 /mnt/mcp/scope-pages.mjs "$src/" && \
    python3 /mnt/mcp/scope-mcp.py "$src" && \
    node /mnt/mcp/test_scope.mjs "$src" && \
    chmod -R a+rX /opt/desktop-mcp

FROM debian:trixie-slim
RUN test "$(dpkg --print-architecture)" = amd64 && \
    apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates curl gpg tini dbus-x11 util-linux socat libatomic1 \
        tigervnc-standalone-server novnc websockify xauth \
        openbox alacritty rofi thunar tint2 wmctrl xclip xdotool \
        x11-utils x11-xserver-utils imagemagick jq at-spi2-core \
        libegl1 libegl-mesa0 libgbm1 libgl1-mesa-dri \
        fonts-liberation fonts-dejavu fonts-noto-core fonts-noto-cjk \
        fonts-noto-color-emoji fonts-crosextra-carlito fonts-crosextra-caladea && \
    rm -rf /var/lib/apt/lists/*

# Limit apt trust to Google's package signing key and its signing subkeys.
RUN set -eu; \
    key=EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796; \
    keyring=/usr/share/keyrings/google-chrome.gpg; \
    curl -fsSL --retry 3 https://dl.google.com/linux/linux_signing_key.pub -o /tmp/google.pub; \
    gpg --batch --dearmor -o "$keyring" /tmp/google.pub; \
    chmod 0644 "$keyring"; \
    echo "deb [arch=amd64 signed-by=$keyring,$key] https://dl.google.com/linux/chrome/deb/ stable main" \
        > /etc/apt/sources.list.d/google-chrome.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends google-chrome-stable; \
    rm -f /tmp/google.pub /etc/apt/sources.list.d/google-chrome.list; \
    rm -rf /var/lib/apt/lists/*

ARG CUA_DRIVER_VERSION=0.76.3
RUN set -eu; \
    release="cua-driver-rs-${CUA_DRIVER_VERSION}-linux-x86_64"; \
    curl -fsSL --retry 3 "https://github.com/trycua/cua/releases/download/cua-driver-rs-v${CUA_DRIVER_VERSION}/${release}.tar.gz" -o /tmp/cua.tar.gz; \
    echo '2e64775534a45cd8261759035f84916983e18f1b667bb17a0c116ac74bd20c9b  /tmp/cua.tar.gz' > /tmp/cua.sha256; \
    sha256sum -c /tmp/cua.sha256; \
    install -d /opt/cua-driver; \
    tar -xzf /tmp/cua.tar.gz -C /opt/cua-driver --strip-components=1 \
        "$release/cua-driver" "$release/LICENSE" "$release/THIRD_PARTY_NOTICES.md"; \
    rm -f /tmp/cua.tar.gz /tmp/cua.sha256

RUN groupadd --gid 1000 desktop && \
    useradd --uid 1000 --gid desktop --create-home --home-dir /home/desktop --shell /bin/bash desktop && \
    install -d -o desktop -g desktop -m 0700 /data /data/home && \
    install -d -m 1777 /tmp/.X11-unix && \
    install -d /etc/agent-desktop /usr/local/share/agent-desktop/skills/chrome-devtools

COPY --from=mcp /usr/local/bin/node /usr/local/bin/node
COPY --from=mcp /opt/desktop-mcp /opt/desktop-mcp
COPY --from=controller /build/target/release/desktop-control /usr/local/bin/desktop-control
COPY --from=controls --chmod=0644 messaging.json /etc/agent-desktop/
COPY --chmod=0644 alacritty.toml openbox.xml tint2rc /etc/agent-desktop/
COPY --chmod=0755 desktop-session desktop-ui messaging-apps devtools-mcp cua-driver /usr/local/bin/
COPY --chmod=0644 skills/chrome-devtools/SKILL.md /usr/local/share/agent-desktop/skills/chrome-devtools/

# A bind mount lets builds omit the policy file entirely when LINE is disabled.
ARG INSTALL_LINE=false
RUN --mount=type=bind,target=/mnt/image \
    if [ "$INSTALL_LINE" = true ]; then \
        install -D -m 0644 /mnt/image/chrome-policy.json /etc/opt/chrome/policies/managed/agent-desktop.json; \
    fi

ENV HOME=/data/home SHELL=/bin/bash XDG_RUNTIME_DIR=/tmp/desktop-runtime \
    DISPLAY=:1 XAUTHORITY=/tmp/desktop-runtime/Xauthority XDG_SESSION_TYPE=x11
USER 1000:1000
WORKDIR /data
RUN test "$(cua-driver --version)" = "cua-driver ${CUA_DRIVER_VERSION}" && \
    node -e 'process.exit(Number(process.versions.node.split(".")[0]) < 24 ? 1 : 0)'
VOLUME ["/data"]
ENTRYPOINT ["/usr/bin/tini", "-g", "--", "dbus-run-session", "--", "/usr/local/bin/desktop-session"]
CMD []
