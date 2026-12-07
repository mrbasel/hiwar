#!/usr/bin/env bash
#
# activate.sh — switch the site to a new release, on the server
#
# Brings the database up to the release's schema, points /srv/rawi/current at
# DIR, restarts the API and waits for /api/health to report semantic search.
# If it doesn't come up, points the link back at what it was and restarts
# again. Then removes all but the newest few releases. Installed as
# /usr/local/bin/rawi-activate by the Ansible config (app.yml); run by the GitHub deploy
# workflow.
#
# A release first gets the pipeline's Python environment (pipeline.ingest and
# pipeline.worker run from the live release), then its migrations
# (services/api/drizzle) are applied, as the deploy role, which owns the
# database. Migrations aren't undone by a rollback, so each has to leave the
# schema working for the release before it too.
#
# Usage:
#   rawi-activate release /srv/rawi/releases/<sha>
#
set -euo pipefail

ROOT=/srv/rawi
HEALTH=http://127.0.0.1:3000/api/health
KEEP_RELEASES=5
# Over its socket, as the user running this (see the Ansible config, postgres.yml).
DATABASE_URL="postgresql:///rawi?host=/var/run/postgresql"
# uv and Python 3.12 are installed by the Ansible config (base.yml).
export UV_PYTHON_INSTALL_DIR=/opt/uv/python UV_PYTHON_DOWNLOADS=never UV_CACHE_DIR=$ROOT/.uv-cache

kind=${1:?usage: rawi-activate release DIR}
target=$(realpath "${2:?usage: rawi-activate release DIR}")
[[ $kind == release ]] || { echo "unknown kind: $kind" >&2; exit 2; }
link=$ROOT/current
parent=$ROOT/releases
keep=$KEEP_RELEASES
[[ $(dirname "$target") == "$parent" ]] || { echo "$target is not in $parent" >&2; exit 2; }

point() {
  ln -sfn "$1" "$link.tmp"
  mv -T "$link.tmp" "$link"
}

healthy() {
  for _ in $(seq 60); do
    if curl -fsS --max-time 2 "$HEALTH" 2>/dev/null | grep -q '"semantic":true'; then
      return 0
    fi
    sleep 1
  done
  return 1
}

if [[ -f $target/pyproject.toml ]]; then
  echo "installing the pipeline's dependencies"
  UV_PROJECT_ENVIRONMENT=$target/.venv uv sync --frozen --no-default-groups --project "$target" --quiet
fi

echo "migrating the database"
(cd "$target/api" && DATABASE_URL=$DATABASE_URL node dist/db/migrate.js)

previous=$(readlink "$link" || true)
touch "$target" # newest, so pruning keeps it even if it's an older commit
point "$target"
echo "$link -> $target"

sudo -n systemctl restart rawi
if healthy; then
  echo "healthy: $(curl -fsS "$HEALTH")"
else
  echo "the API didn't come up healthy; recent logs:" >&2
  sudo -n journalctl -u rawi -n 30 --no-pager >&2 || true
  if [[ -n $previous && -e $previous ]]; then
    echo "rolling back to $previous" >&2
    point "$previous"
    sudo -n systemctl restart rawi
    healthy && echo "rolled back" >&2 || echo "and the rollback isn't healthy either" >&2
  fi
  exit 1
fi

# Newest first by modification time, never the one now live or an upload.
find "$parent" -mindepth 1 -maxdepth 1 -type d ! -name incoming -printf '%T@ %p\n' | sort -rn | cut -d' ' -f2- \
  | grep -vxF "$target" | tail -n +"$keep" | while read -r old; do
    echo "removing $old"
    rm -rf "$old"
  done
