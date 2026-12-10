#!/usr/bin/env bash
# R-G18: internal pods must NOT reach the internet; M5 (tools) must. Screenshot this output.
# "Blocked" counts only if the name resolves and the same address answers M5, so a broken DNS or uplink is no pass.
# The LLM callers reach the hosted model through M5's proxy, so they are blocked like everyone else.
set -uo pipefail
NS=idea-validator
HOST="${NETPOL_HOST:-api.github.com}"
IP=$(kubectl -n "$NS" exec deploy/tools -- python -c "import socket;print(socket.gethostbyname('$HOST'))") || exit 1
IP="${IP%$'\r'}"
try() { # app port -> open | blocked | no-dns
  kubectl -n "$NS" exec "deploy/$1" -- python -c "
import socket
try:
    socket.gethostbyname('$HOST')
except OSError:
    print('no-dns'); raise SystemExit
try:
    socket.create_connection(('$IP', $2), 8).close(); print('open')
except OSError:
    print('blocked')" | tr -d '\r'
}
bad=0
expect() { # app port wanted
  got=$(try "$1" "$2")
  if [ "$got" = "$3" ]; then r=OK; else r=FAIL; bad=1; fi
  printf '%-4s %-12s -> %s:%s  %s (expected %s)\n' "$r" "$1" "$HOST" "$2" "$got" "$3"
}
echo "target $HOST = $IP"
echo "--- M5 is the way out"
expect tools 443 open
echo "--- everything else is blocked"
for a in gateway profile orchestrator scouts kb analyst ideation validators scorer verdict critic agentops; do
  expect "$a" 443 blocked
  expect "$a" 80 blocked
done
echo "--- the LLM callers can still reach M5's proxy, which refuses a wrong token"
for a in ideation scorer critic; do
  got=$(kubectl -n "$NS" exec "deploy/$a" -- python -c "
import urllib.error, urllib.request
r = urllib.request.Request('http://tools:8000/llm/v1/chat/completions', b'{}', {'Authorization': 'Bearer wrong'})
try:
    print(urllib.request.urlopen(r, timeout=8).status)
except urllib.error.HTTPError as e:
    print(e.code)
except OSError:
    print('unreachable')" | tr -d '\r')
  if [ "$got" = 401 ]; then r=OK; else r=FAIL; bad=1; fi
  printf '%-4s %-12s -> tools:8000/llm  %s (expected 401)\n' "$r" "$a" "$got"
done
echo "--- control: M5 again, so the blocks above are not an outage"
expect tools 443 open
[ "$bad" = 0 ] && echo "NetworkPolicy test passed" || echo "NetworkPolicy test FAILED"
exit "$bad"
