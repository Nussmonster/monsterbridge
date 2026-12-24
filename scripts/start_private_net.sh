#!/usr/bin/env bash
# Start local AVM private networks for the bridge test suite.
# Two networks are required because create() rejects identical local/peer genesis hashes.
set -euo pipefail
GOAL_BIN="${GOAL_BIN:-goal}"
ALGO_ROOT="${PRIVATE_NET_ROOT:-/tmp/bridgepriv}"
VOI_ROOT="${VOI_PRIVATE_NET_ROOT:-/tmp/voibridgepriv}"

if ! command -v "$GOAL_BIN" >/dev/null 2>&1; then
  echo "goal not found; set GOAL_BIN to the Algorand goal binary" >&2
  exit 1
fi

start_net() {
  local name="$1"
  local root="$2"
  if [[ ! -d "$root" ]]; then
    "$GOAL_BIN" network create -n "$name" -r "$root" --devMode -s
  else
    "$GOAL_BIN" network start -r "$root" || true
  fi
}

start_net bridgepriv "$ALGO_ROOT"
start_net voibridgepriv "$VOI_ROOT"
echo "ALGORAND_DATA=$ALGO_ROOT/Node"
echo "VOI_ALGORAND_DATA=$VOI_ROOT/Node"
