#!/usr/bin/env bash
set -euo pipefail

COPY_TSBUILDINFO=1
REFRESH_TSBUILDINFO=0
TARGET=""

while [ $# -gt 0 ]; do
  case "$1" in
    --no-tsbuildinfo) COPY_TSBUILDINFO=0; shift ;;
    --refresh-tsbuildinfo) REFRESH_TSBUILDINFO=1; shift ;;
    --help|-h)
      echo "usage: wt-setup.sh [--no-tsbuildinfo] [--refresh-tsbuildinfo] [worktree-path]"
      echo "links venv, app/node_modules, web/node_modules from the main checkout and copies app/tsconfig.tsbuildinfo."
      echo "linked deps are the main checkout's: pnpm/pip install here writes into them (unlink first to keep your own)."
      echo "note: venv is checked only against main's requirements.txt (not installed venv packages)."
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

linked=()
skipped=()
refused=()
app_refused=0

link_dep() {
  local rel="$1" lock="$2" installed_lock="${3:-}"
  local src="$MAIN/$rel" dst="$W/$rel"
  if [ ! -e "$src" ]; then
    return 0
  fi
  local lock_mismatch=0 installed_mismatch=0
  if [ -f "$W/$lock" ] && ! cmp -s "$MAIN/$lock" "$W/$lock"; then
    lock_mismatch=1
  fi
  if [ -n "$installed_lock" ] && [ -f "$W/$lock" ] && [ -f "$src/$installed_lock" ] && ! cmp -s "$W/$lock" "$src/$installed_lock"; then
    installed_mismatch=1
  fi
  if [ -L "$dst" ]; then
    if [ "$lock_mismatch" = "1" ]; then
      echo "wt-setup: WARNING: existing link $rel ($lock differs from main checkout; unlink $rel and install local deps in $W)" >&2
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
  local reason=""
  if [ "$lock_mismatch" = "1" ]; then
    reason="$lock differs from main checkout"
  elif [ "$installed_mismatch" = "1" ]; then
    reason="installed lock $src/$installed_lock differs from $W/$lock"
  fi
  if [ -n "$reason" ]; then
    echo "wt-setup: WARNING: refusing to link $rel ($reason; install local deps in $W instead)" >&2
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

if [ ${#linked[@]} -gt 0 ]; then
  echo "wt-setup: note: linked deps point to $MAIN; pnpm/pip install here writes into main's deps (unlink first to keep your own)." >&2
fi
echo "wt-setup: $W (linked: ${linked[*]:-none}; existing: ${skipped[*]:-none}; refused: ${refused[*]:-none}; tsbuildinfo: $ts_state)"
