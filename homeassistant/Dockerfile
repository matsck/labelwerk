# SPDX-License-Identifier: GPL-3.0-or-later
# Stickerbox as a Home Assistant app: the web app and the printer service
# (supvan-cups with this project's patches) in one image.
# Build from the repository's top folder:
#   docker build -f homeassistant/Dockerfile -t stickerbox-ha-app .

FROM rust:1.97-slim-trixie AS supvan
# The same commit as in install.sh (tests/ha_app.py checks that).
ARG SUPVAN_REPO=https://github.com/heeen/supvan-cups
ARG SUPVAN_BASE=908430b89a7fa5bb6298155e1074b8af306ef5a0
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ca-certificates pkg-config libdbus-1-dev
COPY patches/ /patches/
RUN git clone -q "$SUPVAN_REPO" /src \
 && cd /src \
 && git checkout -q -b stickerbox "$SUPVAN_BASE" \
 && git -c user.name=build -c user.email=build@localhost am -q /patches/0*.patch \
 && cargo build --release --locked --bin supvan-printer-app

FROM debian:trixie-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-flask python3-pil \
      python3-waitress python3-markdown poppler-utils fonts-dejavu-core fonts-dejavu-extra \
      libdbus-1-3 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --no-create-home --shell /usr/sbin/nologin stickerbox \
 && useradd --system --no-create-home --shell /usr/sbin/nologin supvan
COPY --from=supvan /src/target/release/supvan-printer-app /usr/bin/supvan-printer-app
COPY VERSION LICENSE /opt/stickerbox/
COPY app/ /opt/stickerbox/app/
COPY homeassistant/run.py /opt/stickerbox/run.py
RUN python3 -m compileall -q /opt/stickerbox

ARG BUILD_VERSION=dev
ARG BUILD_ARCH=amd64
LABEL io.hass.type="app" \
      io.hass.name="Stickerbox" \
      io.hass.version="$BUILD_VERSION" \
      io.hass.arch="$BUILD_ARCH" \
      org.opencontainers.image.source="https://github.com/matsck/stickerbox" \
      org.opencontainers.image.licenses="GPL-3.0-or-later"
CMD ["python3", "-u", "/opt/stickerbox/run.py"]
