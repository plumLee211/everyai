#!/usr/bin/env bash
# HyperFrames CLI wrapper: pinned local CLI, Node 22.19+, telemetry and update checks off.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="/opt/homebrew/opt/node@22/bin:$PATH"
export HYPERFRAMES_NO_TELEMETRY=1 HYPERFRAMES_NO_UPDATE_CHECK=1 DO_NOT_TRACK=1
export npm_config_cache="$ROOT/.npm-cache"
exec "$ROOT/node_modules/.bin/hyperframes" "$@"
