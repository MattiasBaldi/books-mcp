#!/usr/bin/env bash
# Deploy to mb-server over Tailscale SSH: sync the books, pull the pushed code, rebuild, update the index.
set -euo pipefail

HOST="${DEPLOY_HOST:-mb-server@mb-server}"
REMOTE_DIR="${DEPLOY_DIR:-books-mcp}"
BOOKS_SRC="${BOOKS_SRC:-$HOME/Developer/itu/Bøger}"
SYNC_BOOKS=1

for arg in "$@"; do
  case "$arg" in
    --no-books) SYNC_BOOKS=0 ;;
    *) echo "usage: $0 [--no-books]" >&2; exit 2 ;;
  esac
done

cd "$(dirname "$0")/.."
if [[ -n "$(git status --porcelain)" ]]; then
  echo "Uncommitted changes; commit and push first." >&2
  exit 1
fi
git fetch -q origin
if [[ "$(git rev-parse HEAD)" != "$(git rev-parse '@{u}')" ]]; then
  echo "HEAD differs from its upstream; push (or pull) first." >&2
  exit 1
fi

if (( SYNC_BOOKS )); then
  echo "==> Syncing books from $BOOKS_SRC"
  rsync -rt --delete --prune-empty-dirs \
    --include='*/' --include='*.pdf' --include='*.PDF' --include='*.epub' --exclude='*' \
    -e "tailscale ssh" "$BOOKS_SRC/" "$HOST:$REMOTE_DIR/data/books/"
fi

echo "==> Pulling, rebuilding and indexing on $HOST"
tailscale ssh "$HOST" "set -e
  cd $REMOTE_DIR
  git pull --ff-only -q
  docker compose up -d --build --quiet-pull
  docker compose exec -T books-mcp books-mcp index"
