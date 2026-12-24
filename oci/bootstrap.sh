#!/usr/bin/env bash
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo 'Run with sudo on the dedicated OCI instance.' >&2
    exit 1
fi
. /etc/os-release
if [[ $ID != ubuntu || $VERSION_ID != 24.04 ]]; then
    echo 'This bootstrap targets Ubuntu 24.04.' >&2
    exit 1
fi
if [[ $(hostname -s) != contevanou-engine ]]; then
    echo 'Set and verify the dedicated OCI VM hostname first.' >&2
    exit 1
fi

engine_path=$(cd -- "$(dirname -- "$0")" && pwd -P)
config=/etc/contevanou-engine
data=/var/lib/contevanou-engine
umask 077
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y docker.io docker-compose-v2 unattended-upgrades age
timedatectl set-timezone Asia/Tokyo
systemctl enable --now docker apt-daily.timer apt-daily-upgrade.timer

install -d -m 0700 "$config" "$data" "$data/backups"
install -d -m 0755 "$config/integrations" "$data/metrics"
# The host directory is root-only. Each secret is mounted only into its Compose service.
for secret_file in postgres-admin engine-db n8n-db n8n-key dashboard-password; do
    if [[ ! -s $config/$secret_file ]]; then
        python3 -c 'import secrets; print(secrets.token_urlsafe(36))' > "$config/$secret_file"
    fi
    chmod 0444 "$config/$secret_file"
done
if [[ ! -e $config/engine.env ]]; then
    install -m 0600 "$engine_path/engine.env.example" "$config/engine.env"
fi
if [[ ! -e $config/dashboard.env ]]; then
    install -m 0600 /dev/null "$config/dashboard.env"
fi
if [[ ! -e $config/tunnel-token ]]; then
    install -m 0444 /dev/null "$config/tunnel-token"
fi
if [[ ! -e $config/shopify-webhook ]]; then
    install -m 0444 /dev/null "$config/shopify-webhook"
fi

if [[ ! -s /home/ubuntu/.ssh/authorized_keys ]]; then
    echo 'The ubuntu user needs an installed SSH public key before SSH settings are applied.' >&2
    exit 1
fi
install -d -m 0755 /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/00-contevanou.conf <<'SSH'
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
X11Forwarding no
SSH
/usr/sbin/sshd -t
effective_ssh=$(/usr/sbin/sshd -T)
for line in 'passwordauthentication no' 'kbdinteractiveauthentication no' 'pubkeyauthentication yes' 'permitrootlogin no'; do
    grep -Fxq "$line" <<< "$effective_ssh"
done
systemctl reload ssh.service

cat > /etc/systemd/system/contevanou-metrics.service <<SYSTEMD
[Unit]
Description=CONTÉVANOU host metrics

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 $engine_path/host-metrics.py $data/metrics/host.json
SYSTEMD
cat > /etc/systemd/system/contevanou-metrics.timer <<'SYSTEMD'
[Unit]
Description=CONTÉVANOU metrics every five minutes

[Timer]
OnBootSec=20s
OnUnitActiveSec=5min

[Install]
WantedBy=timers.target
SYSTEMD
cat > /etc/systemd/system/contevanou-backup.service <<SYSTEMD
[Unit]
Description=CONTÉVANOU encrypted PostgreSQL backup
After=docker.service
Requires=docker.service
ConditionPathExists=/etc/contevanou-engine/backup-recipient

[Service]
Type=oneshot
ExecStart=/bin/bash $engine_path/db-backup.sh
SYSTEMD
cat > /etc/systemd/system/contevanou-backup.timer <<'SYSTEMD'
[Unit]
Description=CONTÉVANOU PostgreSQL daily backup

[Timer]
OnCalendar=*-*-* 03:30:00 Asia/Tokyo
Persistent=true

[Install]
WantedBy=timers.target
SYSTEMD
systemctl daemon-reload
systemctl enable --now contevanou-metrics.timer contevanou-backup.timer
systemctl start contevanou-metrics.service
docker compose -f "$engine_path/compose.yaml" up -d --build --wait postgres monitor dashboard
docker compose -f "$engine_path/compose.yaml" ps
