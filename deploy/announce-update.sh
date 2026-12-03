#!/usr/bin/env bash
set -u
c="${1:?relay container}"
s="${2:-60}"
case "$s" in ''|*[!0-9]*) echo "announce: seconds must be a whole number, skipping"; exit 0 ;; esac
if docker exec "$c" python3 -c '
import json, sys, urllib.error, urllib.request
body = json.dumps({"in_s": int(sys.argv[1])}).encode()
def announce(path):
    r = urllib.request.Request("http://127.0.0.1:8787" + path, data=body,
                               headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(r, timeout=10) as response:
        return response.read().decode()
try:
    result = announce("/_local/deploy-notice")
except urllib.error.HTTPError as e:
    if e.code not in (401, 404):
        raise
    result = announce("/admin/deploy-notice")
print(result)' "$s"; then
  echo "announce: tabs warned, waiting ${s}s"
  sleep "$s"
else
  echo "announce: WARN relay $c did not take the notice; deploying without the countdown"
fi
exit 0
