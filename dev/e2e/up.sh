#!/bin/sh
# Start throwaway HA + mosquitto for the e2e test (ports: HA 18123, MQTT 11883).
set -e
cd "$(dirname "$0")"
docker rm -f ledpl-ha ledpl-mq >/dev/null 2>&1 || true
docker network create ledpl-net >/dev/null 2>&1 || true
rm -rf config/.storage config/*.db* config/*.log* config/.HA_VERSION config/.cloud config/led_playlist config/secrets.yaml
docker run -d --name ledpl-mq --network ledpl-net -p 11883:1883 \
  -v "$PWD/mosquitto.conf:/mosquitto/config/mosquitto.conf:ro" eclipse-mosquitto:2 >/dev/null
docker run -d --name ledpl-ha --network ledpl-net -p 18123:8123 -e TZ=Europe/Brussels \
  -v "$PWD/config:/config" \
  -v "$PWD/../../custom_components/led_playlist:/config/custom_components/led_playlist:ro" \
  ghcr.io/home-assistant/home-assistant:stable >/dev/null
echo started
