#!/bin/bash
# Installs and opens the app on macOS: from the .dmg in ~/Downloads, or downloaded here when VERSION is set. Paste in Terminal: curl -fsSL <this file's URL> | bash
main() {
  set -euo pipefail
APP="Inflowwww"
DMG_PREFIX="Inflowwww"
DMG_BASE=""
VERSION="0.2.6"
DRIVE_ARM64="1ZEcgL4diGMK8XcKVd6S0Y_Vlp4honh0F"
DRIVE_X64="1jc7YFWmmf4pUCAgpEP5JZTbQRu99hZ3u"
SHA_ARM64=""
SHA_X64=""
  APPS_DIR="${APPS_DIR:-/Applications}"
  TARGET="$APPS_DIR/$APP.app"

  TMP=""
  MNT=""
  STAGE=""
  OPENED=false

  say() { printf '%s\n' "$*"; }
  fail() { printf 'Stopped: %s\n' "$*" >&2; exit 1; }
  version_of() {
    defaults read "$1/Contents/Info" CFBundleShortVersionString 2>/dev/null || true
  }
  cleanup() {
    if [ -n "$MNT" ]; then
      hdiutil detach -quiet "$MNT" >/dev/null 2>&1 || rmdir "$MNT" 2>/dev/null || TMP=""
    fi
    if [ -n "$TMP" ]; then rm -rf "$TMP"; fi
    if [ -n "$STAGE" ]; then
      if [ -d "$STAGE/previous.app" ] && ! "$OPENED"; then
        if { [ -e "$TARGET" ] && ! mv "$TARGET" "$STAGE/failed.app"; } ||
          ! mv "$STAGE/previous.app" "$TARGET"; then
          printf 'Previous app is at %s/previous.app\n' "$STAGE" >&2
          return
        fi
      fi
      rm -rf "$STAGE"
    fi
  }
  trap cleanup EXIT

  [ "$(uname -s)" = "Darwin" ] || fail "this script is for macOS only."

  if [ ! -d "$TARGET" ] || { [ -n "$VERSION" ] && [ "$(version_of "$TARGET")" != "$VERSION" ]; }; then
    if [ "$(uname -m)" = "arm64" ]; then
      ARCH=arm64
      DRIVE_ID="$DRIVE_ARM64"
      SHA="$SHA_ARM64"
    else
      ARCH=x64
      DRIVE_ID="$DRIVE_X64"
      SHA="$SHA_X64"
    fi
    if [ -n "$VERSION" ]; then
      NAME="$DMG_PREFIX-$VERSION-$ARCH.dmg"
      TMP="$(mktemp -d)"
      DMG="$TMP/$NAME"
      if [ -f "$HOME/Downloads/$NAME" ]; then
        cp "$HOME/Downloads/$NAME" "$DMG" || fail "could not stage $NAME."
      else
        say "Downloading $NAME..."
        { [ -n "$DMG_BASE" ] && curl -fL --progress-bar -o "$DMG" "$DMG_BASE/$NAME"; } || {
          [ -n "$DRIVE_ID" ] && say "Trying the Google Drive copy..." &&
            curl -fL --progress-bar -o "$DMG" "https://drive.usercontent.google.com/download?id=$DRIVE_ID&export=download&confirm=t"
        } || fail "the download failed. Check your internet connection and run the line again."
      fi
      if [ -n "$SHA" ]; then
        hash="$(shasum -a 256 < "$DMG")" || fail "could not check $NAME."
        [ "${hash%% *}" = "$SHA" ] || fail "$NAME failed its SHA-256 check. Remove that file from Downloads if present and try again."
      fi
    else
      DMG="$(ls -t "$HOME/Downloads/$DMG_PREFIX"-*"$ARCH"*.dmg 2>/dev/null | head -n 1 || true)"
      [ -n "$DMG" ] || fail "$APP is not in $APPS_DIR and there is no $DMG_PREFIX-*.dmg for this Mac in your Downloads folder. Download the .dmg first, then run this again."
    fi

    say "Installing $APP from $(basename "$DMG")..."
    if [ -z "$TMP" ]; then TMP="$(mktemp -d)"; fi
    MNT="$TMP/mount"
    mkdir "$MNT"
    hdiutil attach -nobrowse -readonly -noautoopen -mountpoint "$MNT" "$DMG" >/dev/null ||
      fail "could not open $(basename "$DMG"). The download may be incomplete: download it again."
    SOURCE="$MNT/$APP.app"
    [ -d "$SOURCE" ] || fail "$APP.app is not inside $(basename "$DMG")."
    if [ -n "$VERSION" ]; then
      [ "$(version_of "$SOURCE")" = "$VERSION" ] || fail "expected $APP version $VERSION in $(basename "$DMG")."
    fi
    STAGE="$(mktemp -d "$APPS_DIR/.$APP.XXXXXXXX")" || fail "could not stage $APP in $APPS_DIR."
    STAGED_APP="$STAGE/$APP.app"
    ditto "$SOURCE" "$STAGED_APP" || fail "could not copy $APP into $APPS_DIR."
    if ! xattr -dr com.apple.quarantine "$STAGED_APP" 2>/dev/null ||
      xattr -p com.apple.quarantine "$STAGED_APP" >/dev/null 2>&1; then
      fail "could not clear the macOS download block on the staged $APP."
    fi
    if [ -d "$TARGET" ]; then
      osascript -e "quit app \"$APP\"" >/dev/null 2>&1 || true
      for ((attempt = 0; attempt < 20; attempt++)); do
        pgrep -x "$APP" >/dev/null || break
        sleep 0.5
      done
      if pgrep -x "$APP" >/dev/null; then
        fail "$APP is still running. Close it and run the line again."
      fi
      mv "$TARGET" "$STAGE/previous.app" || fail "could not move the previous $APP."
    fi
    mv "$STAGED_APP" "$TARGET" || fail "could not install $APP in $APPS_DIR."
    say "Installed $TARGET"
  else
    # downloaded apps carry this flag; without a paid Apple certificate macOS refuses to open them while it is set
    xattr -dr com.apple.quarantine "$TARGET" 2>/dev/null || true
    if xattr -p com.apple.quarantine "$TARGET" >/dev/null 2>&1; then
      fail "could not clear the macOS download block on $TARGET. Run: sudo xattr -dr com.apple.quarantine \"$TARGET\""
    fi
  fi

  say "Opening $APP..."
  open "$TARGET" || fail "could not open $APP."
  OPENED=true
}

main "$@"
