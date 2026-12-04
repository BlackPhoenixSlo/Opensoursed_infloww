#!/bin/bash
main() {
  set -euo pipefail
APP="Inflowwww"
PREFIX="Inflowwww"
BASE=""
VERSION="0.2.6"
DRIVE_X86_64="1X84gSdKl329wNtKR4lyG2mYFnWoU0gh4"
DRIVE_ARM64="1J_Xm2Wa7wfblM-xLB3Jfz8ejooOSdTk_"
SHA_X86_64=""
SHA_ARM64=""
  NEW=""

  say() { printf '%s\n' "$*"; }
  fail() { printf 'Stopped: %s\n' "$*" >&2; exit 1; }
  cleanup() { if [ -n "$NEW" ]; then rm -f "$NEW"; fi; }
  trap cleanup EXIT

  [ "$(uname -s)" = "Linux" ] || fail "this script is for Linux only."
  [ -n "$VERSION" ] || fail "this site has no $APP AppImage to update from. Download it from the download page."
  case "$(uname -m)" in
    x86_64 | amd64) ARCH=x86_64; DRIVE_ID="$DRIVE_X86_64"; SHA="$SHA_X86_64" ;;
    aarch64 | arm64) ARCH=arm64; DRIVE_ID="$DRIVE_ARM64"; SHA="$SHA_ARM64" ;;
    *) fail "no $APP AppImage for $(uname -m)." ;;
  esac
  NAME="$PREFIX-$VERSION-$ARCH.AppImage"
  [ -n "$BASE" ] || [ -n "$DRIVE_ID" ] || fail "this site has no $ARCH AppImage. Download it from the download page."

  lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }
  ours() { case "$(lower "$(basename "$1")")" in "$(lower "$PREFIX")"*.appimage) return 0 ;; esac; return 1; }

  PIDS=()
  TARGET="${TARGET:-}"
  for env in /proc/[0-9]*/environ; do
    image="$(tr '\0' '\n' < "$env" 2>/dev/null | sed -n 's/^APPIMAGE=//p' | head -n 1)" || continue
    [ -n "$image" ] && ours "$image" || continue
    pid="${env#/proc/}"
    pid="${pid%/environ}"
    [ "$pid" != "$$" ] || continue
    PIDS+=("$pid")
    [ -n "$TARGET" ] || TARGET="$image"
  done
  if [ -z "$TARGET" ]; then
    TARGET="$(ls -t "$HOME/Applications/$PREFIX"-*.AppImage "$HOME/Desktop/$PREFIX"-*.AppImage "$HOME/$PREFIX"-*.AppImage "$HOME/Downloads/$PREFIX"-*.AppImage 2>/dev/null | head -n 1 || true)"
  fi
  [ -n "$TARGET" ] && [ -f "$TARGET" ] ||
    fail "could not find your $APP AppImage. Open $APP and run the line again, or run it as: curl -fsSL <this link> | TARGET=/path/to/$PREFIX.AppImage bash"

  if [ -n "$SHA" ] && [ "$(sha256sum < "$TARGET" | cut -d' ' -f1)" = "$SHA" ]; then
    say "$APP $VERSION is already installed."
  else
    NEW="$(mktemp "$(dirname "$TARGET")/.$PREFIX.XXXXXXXX")" || fail "could not write next to $TARGET."
    say "Downloading $NAME..."
    { [ -n "$BASE" ] && curl -fL --progress-bar -o "$NEW" "$BASE/${NAME// /%20}"; } || {
      [ -n "$DRIVE_ID" ] && say "Trying the Google Drive copy..." &&
        curl -fL --progress-bar -o "$NEW" "https://drive.usercontent.google.com/download?id=$DRIVE_ID&export=download&confirm=t"
    } || fail "the download failed. Check your internet connection and run the line again."
    [ "$(head -c 4 "$NEW" | od -An -tx1 | tr -d ' \n')" = "7f454c46" ] ||
      fail "the download is not an AppImage. Run the line again, or download it from the download page."
    if [ -n "$SHA" ]; then
      [ "$(sha256sum < "$NEW" | cut -d' ' -f1)" = "$SHA" ] || fail "$NAME failed its SHA-256 check. Run the line again."
    fi
    chmod 755 "$NEW"
    mv -f "$NEW" "$TARGET" || fail "could not replace $TARGET."
    NEW=""
    say "Installed $APP $VERSION at $TARGET"
  fi

  if [ "${#PIDS[@]}" -gt 0 ]; then
    say "Closing $APP..."
    kill "${PIDS[@]}" 2>/dev/null || true
    alive() { for p in "${PIDS[@]}"; do kill -0 "$p" 2>/dev/null && return 0; done; return 1; }
    for _ in $(seq 1 20); do
      alive || break
      sleep 0.5
    done
    kill -9 "${PIDS[@]}" 2>/dev/null || true
  fi

  say "Opening $APP..."
  if command -v setsid >/dev/null; then
    setsid "$TARGET" >/dev/null 2>&1 < /dev/null &
  else
    nohup "$TARGET" >/dev/null 2>&1 < /dev/null &
  fi
}

main "$@"
