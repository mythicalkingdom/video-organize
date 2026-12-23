#!/bin/bash
# Build video-organize_<version>_all.deb into dist/.
#   packaging/build_deb.sh [version]
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(dirname "$HERE")"
VERSION="${1:-$(sed -n 's/^__version__ = "\(.*\)"/\1/p' "$ROOT/version.py")}"
STAGE="$(mktemp -d)"; trap 'rm -rf "$STAGE"' EXIT
chmod 755 "$STAGE"
LIB="$STAGE/usr/lib/video-organize"
DOC="$STAGE/usr/share/doc/video-organize"

install -d "$STAGE/DEBIAN" "$STAGE/usr/bin" "$LIB/icons" "$DOC" "$STAGE/usr/share/applications" \
    "$STAGE/usr/share/icons/hicolor/scalable/apps"
for f in "$ROOT"/*.py; do [ "$(basename "$f")" = build.py ] || install -m 644 "$f" "$LIB/"; done
install -m 755 "$HERE/video-organize.wrapper" "$STAGE/usr/bin/video-organize"
for n in 16 24 32 48 64 128 256; do
    install -m 644 "$ROOT/icons/video_organize-$n.png" "$LIB/icons/"
    install -d "$STAGE/usr/share/icons/hicolor/${n}x${n}/apps"
    install -m 644 "$ROOT/icons/video_organize-$n.png" \
        "$STAGE/usr/share/icons/hicolor/${n}x${n}/apps/video-organize.png"
done
install -m 644 "$ROOT/icons/video_organize.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/video-organize.svg"
install -m 644 "$HERE/video-organize.desktop" "$STAGE/usr/share/applications/"
install -m 644 "$ROOT/README.md" "$DOC/"
install -m 644 "$HERE/copyright" "$DOC/"

SIZE=$(du -sk --exclude=DEBIAN "$STAGE" | cut -f1)
sed -e "s/@VERSION@/$VERSION/" -e "s/@SIZE@/$SIZE/" "$HERE/control.in" > "$STAGE/DEBIAN/control"
mkdir -p "$ROOT/dist"
OUT="$ROOT/dist/video-organize_${VERSION}_all.deb"
dpkg-deb --root-owner-group -Zxz --build "$STAGE" "$OUT" >/dev/null
echo "built $OUT"
# Keep the three newest versions here; older ones are removed.
ls "$ROOT"/dist/video-organize_*_all.deb | sort -V | head -n -3 | while read -r old; do
    rm -- "$old"; echo "removed old $(basename "$old")"
done
