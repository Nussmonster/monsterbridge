#!/usr/bin/env bash
# Start a local AVM private network for the bridge test suite.
set -euo pipefail
ROOT_DIR="${PRIVATE_NET_ROOT:-/tmp/bridgepriv}"
GOAL_BIN="${GOAL_BIN:-goal}"
if ! command -v "$GOAL_BIN" >/dev/null 2>&1; then
  echo "goal not found; set GOAL_BIN to the Algorand goal binary" >&2
  exit 1
fi
if [[ ! -d "$ROOT_DIR" ]]; then
  "$GOAL_BIN" network create -n bridgepriv -r "$ROOT_DIR" --devMode -s
else
  "$GOAL_BIN" network start -r "$ROOT_DIR" || true
fi
echo "ALGORAND_DATA=$ROOT_DIR/Node"
