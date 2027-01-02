#!/usr/bin/env bash
# Run `docker compose` with the given arguments, and try again while a host port is in use.
#
# GitHub's runners sometimes have port 443 in use when a job first starts the
# stack, which failed about one Docker job in nine. Each time, this shows what
# holds the port, as a warning on the run page. Any other failure is final.
#
#     bash .github/scripts/compose-retry-busy-port.sh up -d --wait
#
# PORT_TRIES and PORT_DELAY (seconds) change how often and how long it waits.
set -uo pipefail

tries=${PORT_TRIES:-7}
delay=${PORT_DELAY:-20}
log=$(mktemp)
trap 'rm -f "$log"' EXIT

for ((try = 1; ; try++)); do
  docker compose "$@" 2>&1 | tee "$log"
  rc=${PIPESTATUS[0]}
  [ "$rc" -ne 0 ] || exit 0
  port=$(sed -nE 's/.*failed to bind host port (for )?(\[[^]]*\]|[0-9.]+):([0-9]+).*address already in use.*/\3/p' "$log" | head -n 1)
  [ -n "$port" ] || exit "$rc"

  # Every state, not only listeners: an open connection can hold the port too.
  holder=$(sudo -n ss -Htanp "sport = :$port" 2>&1 | head -n 5 | tr -s ' \n' ' ')
  echo "::warning title=Port $port is in use::Try $try of $tries. Held by: ${holder:-nothing that ss can see}"
  [ "$try" -lt "$tries" ] || exit "$rc"
  sleep "$delay"
done
