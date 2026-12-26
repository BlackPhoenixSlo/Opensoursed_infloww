#!/usr/bin/env bash
#
#
#
#
#

set -euo pipefail
cd "$(dirname "$0")/.."

SRC=loginExtensionMulti
VERSION=$(python3 -c 'import json,sys; print(json.load(open("'"$SRC"'/manifest.json"))["version"])')
ZIP="infloww-rea-login-capture-${VERSION}.zip"

untracked=$(git ls-files --others --exclude-standard -- "$SRC")
if [[ -n "$untracked" ]]; then
  printf 'not in git, so it would be missing from the zip: %s\n' $untracked >&2
  exit 2
fi

dirty=$(git -C "$SRC" diff --name-only HEAD -- . ':(exclude)README.md')
if [[ -n "$dirty" ]]; then
  printf 'uncommitted change, commit it first: %s\n' $dirty >&2
  exit 2
fi

FILES=()
while IFS= read -r f; do
  [[ "$f" == README.md ]] || FILES+=("$f")
done < <(git -C "$SRC" ls-files)
[[ ${#FILES[@]} -gt 0 ]] || { echo "git lists no files in $SRC" >&2; exit 2; }

for f in "${FILES[@]}"; do
  [[ -f "$SRC/$f" ]] || { echo "missing source file: $SRC/$f" >&2; exit 2; }
done

# Validate args before anything destructive: an unknown flag used to fall through to the rebuild.
MODE=build
case "$#" in
  0) ;;
  1) case "$1" in
       --check) MODE=check ;;
       *) echo "unknown arg: $1 (expected --check, or no argument to build)" >&2; exit 2 ;;
     esac ;;
  *) echo "too many args: expected --check, or no argument to build" >&2; exit 2 ;;
esac

if [[ "$MODE" == "check" ]]; then
  [[ -f "$ZIP" ]] || { echo "no $ZIP to check — run without --check to build it" >&2; exit 2; }
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  unzip -q "$ZIP" -d "$tmp"
  rc=0
  for f in "${FILES[@]}"; do
    if [[ ! -f "$tmp/$f" ]]; then
      echo "MISSING in $ZIP: $f"; rc=1; continue
    fi
    if ! cmp -s "$SRC/$f" "$tmp/$f"; then
      echo "DIFFERS from source: $f"; rc=1
    fi
  done
  while IFS= read -r got; do
    printf '%s\n' "${FILES[@]}" | grep -qxF "$got" || { echo "EXTRA in $ZIP: $got"; rc=1; }
  done < <(cd "$tmp" && find . -type f | sed 's|^\./||')
  if [[ $rc -eq 0 ]]; then
    echo "$ZIP matches $SRC/ — ${#FILES[@]}/${#FILES[@]} entries, manifest $VERSION"
  fi
  exit $rc
fi

rm -f "$ZIP"
(cd "$SRC" && zip -q -X "../$ZIP" "${FILES[@]}")
echo "built $ZIP from $SRC/ (manifest $VERSION)"
"$0" --check
