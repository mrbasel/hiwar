#!/bin/sh
#
# backup.sh — dump the database, keeping the newest few dumps
#
# Installed as /usr/local/bin/rawi-backup by the Ansible config (postgres.yml); run each
# night as postgres by rawi-backup.timer. The dumps are on the same disk as
# the database: copy one off the server to keep it. To restore into an empty
# database made by the Ansible config's postgres.yml (the indexes are built again):
#   sudo -u postgres pg_restore -d rawi --no-owner --role=deploy /var/backups/rawi/<dump>
#
set -eu
DIR=/var/backups/rawi
KEEP=3 # named by date, so `sort -r` puts the newest first

dump=$DIR/rawi-$(date +%F).dump
pg_dump --format=custom --file="$dump.tmp" rawi
mv "$dump.tmp" "$dump"
echo "$dump: $(du -h "$dump" | cut -f1)"
find "$DIR" -name "rawi-*.dump" | sort -r | tail -n +$((KEEP + 1)) | xargs -r rm -v
