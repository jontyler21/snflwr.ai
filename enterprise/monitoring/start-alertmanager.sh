#!/bin/sh
# Starts Alertmanager with snflwr.ai's own email settings. They come from
# .env.production, so that nobody has to keep them in a second place.
set -eu
umask 077

# A value inside single quotes in YAML
quoted() {
    printf "'%s'" "$(printf '%s' "$1" | sed "s/'/''/g")"
}

# Port 465 is encrypted from the start, which Alertmanager knows by itself
from_the_start=""
if [ "${SMTP_USE_SSL:-}" = "true" ]; then
    from_the_start="  smtp_force_implicit_tls: true"
fi

printf '%s' "$SMTP_PASSWORD" > /tmp/smtp-password
cat > /tmp/alertmanager.yml <<EOF
global:
  smtp_smarthost: $(quoted "$SMTP_HOST:$SMTP_PORT")
  smtp_from: $(quoted "$SMTP_FROM_EMAIL")
  smtp_auth_username: $(quoted "$SMTP_USERNAME")
  smtp_auth_password_file: /tmp/smtp-password
  smtp_require_tls: ${SMTP_USE_TLS}
${from_the_start}
route:
  receiver: operator
  group_by: ['alertname']
  group_wait: 30s
  group_interval: 5m
  repeat_interval: 12h
  routes:
    - matchers: ['severity="critical"']
      receiver: operator
      repeat_interval: 2h
receivers:
  - name: operator
    email_configs:
      - to: $(quoted "$ADMIN_EMAIL")
        send_resolved: true
EOF

exec /bin/alertmanager --config.file=/tmp/alertmanager.yml --storage.path=/alertmanager
