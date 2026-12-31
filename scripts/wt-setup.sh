#!/usr/bin/env bash
set -euo pipefail

COPY_TSBUILDINFO=1
SHARE_BLOCKS=1
REFRESH_TSBUILDINFO=0
TARGET=""

while [ $# -gt 0 ]; do
  case "$1" in
    --no-tsbuildinfo) COPY_TSBUILDINFO=0; shift ;;
    --refresh-tsbuildinfo) REFRESH_TSBUILDINFO=1; shift ;;
    --no-share-blocks) SHARE_BLOCKS=0; shift ;;
    --help|-h)
      echo "usage: wt-setup.sh [--no-share-blocks] [--no-tsbuildinfo] [--refresh-tsbuildinfo] [worktree-path]"
      echo "links venv, app/node_modules, web/node_modules from the main checkout and copies app/tsconfig.tsbuildinfo."
      echo "macOS: tracked files become APFS clones of the same files in sibling checkouts (same contents, no disk of their own)."
      echo "linked deps are the main checkout's: pnpm/pip install here writes into them (unlink first to keep your own)."
      echo "note: venv is checked only against main's requirements.txt (not installed venv packages)."
      echo "main's deps do not match this worktree's lock: links a tree from \${WT_DEPS_DIR:-~/.cache/infloww-wt-deps}, built once per lock (scripts/wt_deps.py)."
      exit 0
      ;;
    -*)
      echo "wt-setup: unknown option: $1" >&2
      exit 2
      ;;
    *)
      if [ -n "$TARGET" ]; then
        echo "wt-setup: unexpected argument: $1" >&2
        exit 2
      fi
      TARGET="$1"
      shift
      ;;
  esac
done

W="${TARGET:-$(git rev-parse --show-toplevel)}"
W="$(cd "$W" && pwd -P)"
COMMON="$(git -C "$W" rev-parse --path-format=absolute --git-common-dir)"
GITDIR="$(git -C "$W" rev-parse --path-format=absolute --git-dir)"
MAIN="$(dirname "$COMMON")"

if [ "$GITDIR" = "$COMMON" ]; then
  echo "wt-setup: $W is the main checkout; nothing to link"
  exit 0
fi

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
STORE="${WT_DEPS_DIR:-$HOME/.cache/infloww-wt-deps}"
STORE="${STORE%/}"

linked=()
stored=()
skipped=()
refused=()
app_refused=0

link_dep() {
  local rel="$1" lock="$2" installed_lock="${3:-}"
  local src="$MAIN/$rel" dst="$W/$rel"
  if [ ! -e "$src" ] && [ ! -f "$W/$lock" ]; then
    return 0
  fi
  local lock_mismatch=0 installed_mismatch=0
  if [ -f "$W/$lock" ] && ! cmp -s "$MAIN/$lock" "$W/$lock"; then
    lock_mismatch=1
  fi
  if [ -n "$installed_lock" ] && [ -f "$W/$lock" ] && [ -f "$src/$installed_lock" ] && ! cmp -s "$W/$lock" "$src/$installed_lock"; then
    installed_mismatch=1
  fi
  local reason="" shared="" current=""
  if [ ! -e "$src" ]; then
    reason="main checkout has no $rel"
  elif [ "$lock_mismatch" = "1" ]; then
    reason="$lock differs from main checkout"
  elif [ "$installed_mismatch" = "1" ]; then
    reason="installed lock $src/$installed_lock differs from $W/$lock"
  fi
  [ -L "$dst" ] && current="$(readlink "$dst")"
  if [ -n "$reason" ] && { [ ! -e "$dst" ] || [ "$current" = "$src" ] || [[ "$current" == "$STORE"/* ]]; } \
    && shared="$(python3 "$HERE/wt_deps.py" "$rel" "$W")"; then
    [ "$rel" = "app/node_modules" ] && app_refused=1
    if [ "$current" = "$shared" ]; then
      skipped+=("$rel")
    else
      mkdir -p "$(dirname "$dst")"
      ln -sfn "$shared" "$dst"
      stored+=("$rel")
    fi
    return 0
  fi
  if [[ "$current" == "$STORE"/* ]]; then
    if [ -n "$reason" ]; then
      echo "wt-setup: WARNING: existing link $rel ($reason, and no shared tree for $W/$lock could be built; it may hold another lock's deps)" >&2
      [ "$rel" = "app/node_modules" ] && app_refused=1
      skipped+=("$rel")
    else
      ln -sfn "$src" "$dst"
      linked+=("$rel")
    fi
    return 0
  fi
  if [ -L "$dst" ]; then
    if [ "$lock_mismatch" = "1" ]; then
      echo "wt-setup: WARNING: existing link $rel ($lock differs from main checkout; fix any wt-deps error above, unlink $rel and rerun bash scripts/wt-setup.sh in $W)" >&2
      [ "$rel" = "app/node_modules" ] && app_refused=1
    fi
    if [ "$installed_mismatch" = "1" ]; then
      echo "wt-setup: WARNING: existing link $rel installed lock ($src/$installed_lock) differs from $W/$lock" >&2
    fi
    skipped+=("$rel")
    return 0
  fi
  if [ -e "$dst" ]; then
    skipped+=("$rel")
    return 0
  fi
  if [ -n "$reason" ]; then
    echo "wt-setup: WARNING: refusing to link $rel ($reason; the shared tree could not be built: fix the wt-deps error above and rerun bash scripts/wt-setup.sh in $W)" >&2
    refused+=("$rel")
    [ "$rel" = "app/node_modules" ] && app_refused=1
    return 0
  fi
  mkdir -p "$(dirname "$dst")"
  ln -s "$src" "$dst"
  linked+=("$rel")
}

link_dep "venv" "requirements.txt" ""
link_dep "app/node_modules" "app/pnpm-lock.yaml" ".pnpm/lock.yaml"
link_dep "web/node_modules" "web/pnpm-lock.yaml" ".pnpm/lock.yaml"

ts_state="skipped"
if [ "$app_refused" = "1" ]; then
  ts_state="skipped (lock mismatch)"
elif [ "$COPY_TSBUILDINFO" = "1" ] && [ -f "$MAIN/app/tsconfig.tsbuildinfo" ] && [ -d "$W/app" ]; then
  if [ ! -f "$W/app/tsconfig.tsbuildinfo" ] || [ "$REFRESH_TSBUILDINFO" = "1" ]; then
    PY="$MAIN/venv/bin/python"; [ -x "$PY" ] || PY=python3
    if command -v "$PY" >/dev/null 2>&1 && "$PY" - "$MAIN/app" "$W/app" <<'PY'
import json, os, sys
src_dir, dst_dir = os.path.realpath(sys.argv[1]), os.path.realpath(sys.argv[2])
try:
    raw = open(os.path.join(src_dir, "tsconfig.tsbuildinfo"), encoding="utf-8").read()
    d = json.loads(raw)
except Exception:
    sys.exit(1)
if not (isinstance(d, dict) and isinstance(d.get("version"), str) and isinstance(d.get("fileNames"), list) and "fileInfos" in d):
    sys.exit(1)
def fix(p):
    if p.startswith("./node_modules/") or p.startswith("../"):
        rel = os.path.relpath(os.path.realpath(os.path.join(src_dir, p)), dst_dir).replace(os.sep, "/")
        return rel if rel.startswith(".") else "./" + rel
    return p
d["fileNames"] = [fix(f) for f in d["fileNames"]]
dst = os.path.join(dst_dir, "tsconfig.tsbuildinfo")
tmp = f"{dst}.{os.getpid()}.tmp"
with open(tmp, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(d, separators=(",", ":")))
os.replace(tmp, dst)
PY
    then
      ts_state="copied"
    else
      echo "wt-setup: WARNING: skipping invalid or truncated $MAIN/app/tsconfig.tsbuildinfo" >&2
      ts_state="skipped (invalid)"
    fi
  else
    ts_state="kept"
  fi
fi

if [ "$SHARE_BLOCKS" = "1" ] && [ "$(uname)" = "Darwin" ] && command -v python3 >/dev/null 2>&1; then
  python3 "$(dirname "${BASH_SOURCE[0]}")/wt_share_blocks.py" "$W" || echo "wt-setup: WARNING: block sharing failed; the worktree only uses more disk" >&2
fi

if [ ${#linked[@]} -gt 0 ]; then
  echo "wt-setup: note: linked deps point to $MAIN; pnpm/pip install here writes into main's deps (unlink first to keep your own)." >&2
fi
echo "wt-setup: $W (linked: ${linked[*]:-none}; shared store: ${stored[*]:-none}; existing: ${skipped[*]:-none}; refused: ${refused[*]:-none}; tsbuildinfo: $ts_state)"
