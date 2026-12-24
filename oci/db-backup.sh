#!/usr/bin/env bash
set -euo pipefail
umask 077

root=$(cd -- "$(dirname -- "$0")" && pwd -P)
backup_dir=/var/lib/contevanou-engine/backups
recipient_file=/etc/contevanou-engine/backup-recipient
stamp=$(TZ=Asia/Tokyo date +%F_%H%M%S)
install -d -m 0700 "$backup_dir"
if [[ ! -s $recipient_file ]]; then
    echo 'Set the age public recipient before enabling backups.' >&2
    exit 1
fi

compose=(docker compose -f "$root/compose.yaml")
work=$(mktemp -d "$backup_dir/.tmp.XXXXXX")
trap 'rm -f -- "$work/engine.dump" "$work/n8n.dump" "$work/databases.tar.age"; rmdir -- "$work"' EXIT
for database in engine n8n; do
    "${compose[@]}" exec -T --user postgres postgres pg_dump -U postgres -Fc --no-owner "$database" > "$work/$database.dump"
    "${compose[@]}" exec -T --user postgres postgres pg_restore --list < "$work/$database.dump" > /dev/null
done
tar -C "$work" -cf - engine.dump n8n.dump | age -R "$recipient_file" -o "$work/databases.tar.age"
mv -- "$work/databases.tar.age" "$backup_dir/$stamp.databases.tar.age"
find "$backup_dir" -maxdepth 1 -type f -name '*.databases.tar.age' -mtime +7 -delete
printf 'Backup ready %s\n' "$stamp"
