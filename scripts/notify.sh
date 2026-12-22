#!/usr/bin/env bash
#
#
#
#
set -uo pipefail

SEV="${1:?severity required}"; TITLE="${2:?title required}"; BODY="${3:-}"
ONLY="${4:-}"
CFG="${WATCHDOG_CONFIG:-/root/fastt/watchdog.env}"
# shellcheck disable=SC1090
[ -f "$CFG" ] && . "$CFG"

HOST="$(hostname -s 2>/dev/null || echo host)"
TS="$(date -u '+%Y-%m-%d %H:%M UTC')"
case "$SEV" in
  crit) ICON="🚨" ;;
  warn) ICON="⚠️" ;;
  ok)   ICON="✅" ;;
  *)    ICON="•"  ;;
esac
TEXT="$ICON $TITLE"
[ -n "$BODY" ] && TEXT="$TEXT
$BODY"
TEXT="$TEXT
— $HOST $TS"

curl_config() {
  local key value
  while [ "$#" -gt 0 ]; do
    key="$1"; value="$2"; shift 2
    value="${value//\\/\\\\}"
    value="${value//\"/\\\"}"
    value="${value//$'\n'/\\n}"
    value="${value//$'\r'/\\r}"
    value="${value//$'\t'/\\t}"
    value="${value//$'\v'/\\v}"
    printf '%s = "%s"\n' "$key" "$value"
  done
}

send() {
  local response rc=0
  response="$(curl -q -fsS --max-time 20 -w '%{http_code}' -K - 2>/dev/null)" || rc=$?
  [ -z "${NOTIFY_STATUS:-}" ] || printf 'http=%s ' "${response: -3}" >> "$NOTIFY_STATUS"
  [ "$rc" = 0 ] || return 1
  case "${response: -3}" in
    2[0-9][0-9]) printf '%s' "${response%???}" ;;
    *) return 1 ;;
  esac
}

send_whatsapp() {
  { printf 'get\n'; curl_config url 'https://api.callmebot.com/whatsapp.php' \
    data-urlencode "phone=$WHATSAPP_PHONE" data-urlencode "text=$TEXT" \
    data-urlencode "apikey=$WHATSAPP_APIKEY"; } | send >/dev/null
}

send_webhook() {
  local payload
  command -v jq >/dev/null 2>&1 &&
    payload="$(jq -nc --arg s "$SEV" --arg t "$TITLE" --arg b "$BODY" \
                   --arg h "$HOST" --arg ts "$TS" \
              '{severity:$s,title:$t,body:$b,host:$h,ts:$ts}')" || return 1
  curl_config url "$ALERT_WEBHOOK_URL" header 'Content-Type: application/json' data "$payload" | send >/dev/null
}

send_telegram() {
  curl_config url "https://api.telegram.org/bot${TELEGRAM_TOKEN}/sendMessage" \
    data "chat_id=$TELEGRAM_CHAT_ID" data-urlencode "text=$TEXT" | send | python3 -c '
import json, os, sys
d = json.load(sys.stdin)
r = d.get("result")
m = r.get("message_id") if isinstance(r, dict) else None
if os.environ.get("NOTIFY_STATUS") and d.get("ok") is True and isinstance(m, int):
    open(os.environ["NOTIFY_STATUS"], "a").write(f"msg={m} ")
sys.exit(d.get("ok") is not True)
' 2>/dev/null
}

delivered=
failed=

deliver() {
  local channel="$1"
  [[ -z "$ONLY" || "$ONLY" = "$channel" ]] || return 0
  if "send_$channel"; then
    delivered="${delivered:+$delivered,}$channel"
    [ -z "${NOTIFY_STATUS:-}" ] || printf '%s ok\n' "$channel" >> "$NOTIFY_STATUS"
  else
    failed="${failed:+$failed,}$channel"
    [ -z "${NOTIFY_STATUS:-}" ] || printf '%s failed\n' "$channel" >> "$NOTIFY_STATUS"
  fi
}

if [ -n "${WHATSAPP_PHONE:-}" ] && [ -n "${WHATSAPP_APIKEY:-}" ]; then
  deliver whatsapp
fi
if [ -n "${ALERT_WEBHOOK_URL:-}" ]; then
  deliver webhook
fi
if [ -n "${TELEGRAM_TOKEN:-}" ] && [ -n "${TELEGRAM_CHAT_ID:-}" ]; then
  deliver telegram
fi

LOG="${WATCHDOG_LOG:-/var/log/fastt-watchdog.log}"
outcome="${delivered:+delivered=$delivered}"
printf '%s [%s] %s %s %s%s\n' "$TS" "$SEV" "$TITLE" "${BODY//$'\n'/ | }" \
  "${outcome:-NOT DELIVERED}" "${failed:+ failed=$failed}" >> "$LOG" 2>/dev/null || true

if [ "${5:-}" = --allow-unconfigured ] && [ -z "$delivered$failed" ]; then
  exit 4
fi

[ -n "$delivered" ] || exit 3
