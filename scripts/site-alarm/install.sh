#!/usr/bin/env bash
set -euo pipefail
H="${1:?usage: install.sh root@host (never the AE box: it must outlive AE)}"; D="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ssh "$H" 'set -e; install -d -m 0755 /opt/site-alarm; install -d -m 0700 /var/lib/site-alarm; cd /opt/site-alarm
  [ -x venv/bin/python ] || python3 -m venv --without-pip venv
  venv/bin/python -c "import telethon" 2>/dev/null || { curl -fsS -o pip.pyz https://bootstrap.pypa.io/pip/pip.pyz; venv/bin/python pip.pyz -q install telethon==1.40.0; rm pip.pyz; }'
scp -q "$D/site_alarm.py" "$H:/opt/site-alarm/site_alarm.py"
scp -q "$D/site-alarm.service" "$D/site-alarm.timer" "$H:/etc/systemd/system/"
ssh "$H" 'set -e; test -s /etc/site-alarm.env || { echo "write /etc/site-alarm.env (0600) first: SITES, ONLINE_CHECK, TG_API_ID, TG_API_HASH" >&2; exit 1; }
  chown root:root /etc/site-alarm.env; chmod 600 /etc/site-alarm.env
  test -s /var/lib/site-alarm/owner.session || {
    run="systemd-run --pipe --wait -q -p EnvironmentFile=/etc/site-alarm.env /opt/site-alarm/venv/bin/python /opt/site-alarm/site_alarm.py"
    printf "%s\n" "no Telegram login yet: run these two on the host, then install.sh again" \
      "$run login-start # stdin: phone" "$run login-finish # stdin: code, then the 2FA password or an empty line" >&2
    exit 1
  }
  systemctl daemon-reload && systemctl start site-alarm.service && systemctl enable --now site-alarm.timer && systemctl is-active site-alarm.timer'
