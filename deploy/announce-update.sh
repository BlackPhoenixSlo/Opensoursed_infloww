#!/usr/bin/env bash
set -u
c="${1:?relay container}"
s="${2:-60}"
case "$s" in ''|*[!0-9]*) echo "announce: seconds must be a whole number, skipping"; exit 0 ;; esac
if docker exec "$c" python3 -c '
import json, sys, urllib.request
r = urllib.request.Request("http://127.0.0.1:8787/admin/deploy-notice", data=json.dumps({"in_s": int(sys.argv[1])}).encode(),
                           headers={"Content-Type": "application/json"}, method="POST")
print(urllib.request.urlopen(r, timeout=10).read().decode())' "$s"; then
  echo "announce: tabs warned, waiting ${s}s"
  sleep "$s"
else
  echo "announce: WARN relay $c did not take the notice; deploying without the countdown"
fi
exit 0
