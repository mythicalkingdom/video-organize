#!/bin/bash
# Build the Windows program on Linux: the exe with PyInstaller under wine, and (with "installer")
# the setup program with Inno Setup under wine.
#   packaging/win/build-win.sh              dist/VideoOrganize.exe
#   packaging/win/build-win.sh installer    that, and dist/installer/VideoOrganize_setup.exe
#
# PyInstaller cannot cross-compile, so it runs inside wine with a Windows Python (same approach as
# the other video projects).  Wine prefix, in this order: $VO_WINEPREFIX, an existing
# ~/.local/share/video_cleanup-wine, else a new private one at ~/.local/share/video_organize-wine
# (Windows Python from python.org, PyInstaller from PyPI).
# Inno Setup 6 or 7 must be installed in INNO_PREFIX (default ~/.wine) or give ISCC=/path/ISCC.exe.
set -euo pipefail
cd "$(dirname "$0")/../.."
PYVER=${PYVER:-3.11.9}
command -v wine >/dev/null || { echo "wine is not installed (apt install wine)" >&2; exit 1; }

export WINEARCH=win64 WINEDEBUG=-all
if [ -n "${VO_WINEPREFIX:-}" ]; then WINEPREFIX=$VO_WINEPREFIX
elif [ -f "$HOME/.local/share/video_cleanup-wine/drive_c/Python/python.exe" ]; then WINEPREFIX=$HOME/.local/share/video_cleanup-wine
else WINEPREFIX=$HOME/.local/share/video_organize-wine; fi
export WINEPREFIX
PYDIR='C:\Python'
PYEXE="$WINEPREFIX/drive_c/Python/python.exe"
if [ ! -f "$PYEXE" ]; then
  echo "== first run: installing Windows Python $PYVER into $WINEPREFIX"
  CACHE=${XDG_CACHE_HOME:-$HOME/.cache}/video_organize
  INST="$CACHE/python-$PYVER-amd64.exe"
  mkdir -p "$CACHE"
  [ -f "$INST" ] || { curl -fL --progress-bar -o "$INST.part" "https://www.python.org/ftp/python/$PYVER/python-$PYVER-amd64.exe" && mv -f "$INST.part" "$INST"; }
  wine "$INST" /quiet InstallAllUsers=0 "TargetDir=$PYDIR" Include_launcher=0 Include_test=0 \
       Include_doc=0 Include_pip=1 Shortcuts=0 PrependPath=0 > /dev/null 2>&1 || true
  [ -f "$PYEXE" ] || { echo "installing Python under wine failed" >&2; exit 1; }
fi
wine "$PYDIR\\python.exe" -c "import PyInstaller" 2>/dev/null ||
  wine "$PYDIR\\python.exe" -m pip install --quiet --disable-pip-version-check --no-warn-script-location pyinstaller

echo "== building dist/VideoOrganize.exe"
LOG=$(mktemp)
rm -f dist/VideoOrganize.exe
wine "$PYDIR\\python.exe" build.py > "$LOG" 2>&1 || { tail -15 "$LOG"; echo "build failed, full log: $LOG" >&2; exit 1; }
rm -f "$LOG"
[ -f dist/VideoOrganize.exe ] || { echo "dist/VideoOrganize.exe was not produced" >&2; exit 1; }
echo "dist/VideoOrganize.exe  ($(du -h dist/VideoOrganize.exe | cut -f1))"

if [ "${1:-}" = installer ]; then
  INNO_PREFIX=${INNO_PREFIX:-$HOME/.wine}
  ISCC=${ISCC:-$(ls -d "$INNO_PREFIX"/drive_c/Program\ Files/Inno\ Setup*/ISCC.exe "$INNO_PREFIX"/drive_c/Program\ Files\ \(x86\)/Inno\ Setup*/ISCC.exe 2>/dev/null | tail -1 || true)}
  [ -n "$ISCC" ] || { echo "Inno Setup not found under wine ($INNO_PREFIX); install it there or set ISCC and INNO_PREFIX" >&2; exit 1; }
  echo "== Inno Setup: $ISCC"
  VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' version.py)
  rm -f dist/installer/VideoOrganize_setup.exe
  WINEPREFIX=$INNO_PREFIX wine "$ISCC" "/DMyAppVersion=$VERSION" packaging/win/video_organize.iss 2>&1 | tail -4
  [ -f dist/installer/VideoOrganize_setup.exe ] || { echo "the installer was not produced" >&2; exit 1; }
  echo "dist/installer/VideoOrganize_setup.exe  ($(du -h dist/installer/VideoOrganize_setup.exe | cut -f1))"
fi
