#!/usr/bin/env bash
set -euo pipefail

MODE="slim"
LINK_DEPS=1
TARGET=""

while [ $# -gt 0 ]; do
  case "$1" in
    --full) MODE="full"; shift ;;
    --no-link-deps) LINK_DEPS=0; shift ;;
    --help|-h)
      echo "usage: slim-worktree.sh [--full] [--no-link-deps] [worktree-path]"
      echo "slim drops the media mirrors, web/public and docs/screenshots: app builds and mirror tests need --full."
      echo "linked deps are the main checkout's: pnpm/pip install here writes into them (use --no-link-deps to keep your own)."
      exit 0
      ;;
    *) TARGET="$1"; shift ;;
  esac
done

W="${TARGET:-$(git rev-parse --show-toplevel)}"
W="$(cd "$W" && pwd -P)"
COMMON="$(git -C "$W" rev-parse --path-format=absolute --git-common-dir)"
GITDIR="$(git -C "$W" rev-parse --path-format=absolute --git-dir)"
MAIN="$(dirname "$COMMON")"

if [ "$GITDIR" = "$COMMON" ]; then
  echo "refusing to modify sparse-checkout on main checkout: $W" >&2
  exit 2
fi

if [ "$MODE" = "full" ]; then
  git -C "$W" sparse-checkout disable
else
  git -C "$W" sparse-checkout set --no-cone \
    '/*' \
    '!/app/public/of-mirror/' \
    '!/app/public/fansly-mirror/' \
    '!/app/public/privacy-mirror/' \
    '!/app/public/loyalfans-mirror/' \
    '!/web/public/' \
    '!/docs/screenshots/'
  echo "slim: skipped app/public/{of,fansly,privacy,loyalfans}-mirror, web/public, docs/screenshots; app builds and mirror tests need --full (undo: slim-worktree.sh --full)" >&2
fi

if [ "$LINK_DEPS" = "1" ]; then
  for rel in venv app/node_modules web/node_modules; do
    src="$MAIN/$rel"
    dst="$W/$rel"
    if [ -e "$src" ] && [ ! -e "$dst" ] && [ ! -L "$dst" ]; then
      mkdir -p "$(dirname "$dst")"
      ln -s "$src" "$dst"
    fi
  done
fi

kb="$(du -sk "$W" | awk '{print $1}')"
echo "slim-worktree ($MODE): $W -> ${kb} KB"
