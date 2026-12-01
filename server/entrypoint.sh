#!/bin/sh
# Umbrel (and plain Docker) may create the data volume owned by root. Take it over for the
# unprivileged app user, then drop root for the actual server process.
set -e
DATA="${DV_DATA_DIR:-/data}"
APP_UID=1000
APP_GID=1000

if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA"
  chown -R "$APP_UID:$APP_GID" "$DATA" || echo "warning: could not chown $DATA" >&2
  exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --init-groups "$@"
fi
exec "$@"
