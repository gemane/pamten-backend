#!/usr/bin/env bash
#
# Follows the README's "Getting started" word for word and checks what it promises: the API
# runs, with a database and the sample data behind it, a sample account can sign in, and the
# frontend's own address may call it. CI's job `Start guide` runs this on an empty machine for
# every pull request, because nobody who works here follows the guide any more: until December
# 2026 it did not say to create the database, and nobody noticed (findings item 447).
#
# To run it yourself, take a fresh clone. The server is stopped at the end, the database stays.
set -eo pipefail
cd "$(dirname "$0")/.."

# the lines of the first bash block under the heading, without the empty ones
mapfile -t guide < <(awk '/^## Getting started/ {here = 1}
                          here && /^```bash/ {inside = 1; next}
                          inside && /^```/ {exit}
                          inside && NF' README.md)
[ "${#guide[@]}" -gt 1 ] || { echo "no commands under \"Getting started\" in README.md" >&2; exit 1; }

# every line but the last ends by itself; one that fails ends the check with its name
for line in "${guide[@]::${#guide[@]}-1}"; do
  echo "\$ $line"
  eval "$line" </dev/null || { echo "the guide fails at: $line" >&2; exit 1; }
done

# the last one is the server, and it stays
server=${guide[-1]%%  #*}
echo "\$ $server"
eval "$server &"
trap 'kill %1; wait %1 || true' EXIT

api=http://localhost:8000
for _ in $(seq 60); do
  health=$(curl -s "$api/health") && break
  sleep 1
done

# check <what is wrong without it> <the text to find> <the answer>
check() {
  case "$3" in
    *"$2"*) echo "ok: $1" ;;
    *) printf 'NOT TRUE: %s\n  looked for: %s\n  in: %s\n' "$1" "$2" "$3" >&2; exit 1 ;;
  esac
}
check "the API answers, with a database behind it" '"database":"ok"' "$health"
check "the search finds the sample data" '"name":"Tesselane Systems, Inc."' "$(curl -s "$api/v1/search/?q=tesselane")"
check "a sample account can sign in" '"access_token"' \
      "$(curl -s -H 'Content-Type: application/json' "$api/v1/auth/login" \
              -d '{"email": "viewer@example.com", "password": "Tesselane-Sample-1"}')"
check "the frontend's address may call it" "access-control-allow-origin: http://localhost:5173" \
      "$(curl -s -D - -H 'Origin: http://localhost:5173' "$api/v1/search/?q=anything")"
