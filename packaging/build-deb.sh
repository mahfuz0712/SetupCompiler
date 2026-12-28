#!/bin/sh
# build-deb.sh [out-dir]  ->  setupcompiler_<version>_all.deb  (version from pyproject.toml)
set -eu
HERE=$(cd "$(dirname "$0")/.." && pwd)
OUT=${1:-$HERE/dist}
VER=$(sed -n 's/^version = "\(.*\)"/\1/p' "$HERE/pyproject.toml" | head -n1)
ROOT=$(mktemp -d)
mkdir -p "$ROOT/DEBIAN" "$ROOT/usr/lib/python3/dist-packages" "$ROOT/usr/bin" "$ROOT/usr/share/applications" \
         "$ROOT/usr/share/mime/packages" "$ROOT/usr/share/doc/setupcompiler"
cp -r "$HERE/src/mmr" "$ROOT/usr/lib/python3/dist-packages/mmr"
find "$ROOT/usr/lib/python3/dist-packages/mmr" -name __pycache__ -prune -exec rm -rf {} +
cat > "$ROOT/usr/bin/mmr" <<'SH'
#!/usr/bin/python3
import sys
from mmr.cli import main
sys.exit(main())
SH
cat > "$ROOT/usr/bin/mmr-compiler" <<'SH'
#!/usr/bin/python3
import sys
from mmr.compiler_gui import main
sys.exit(main())
SH
chmod 0755 "$ROOT/usr/bin/mmr" "$ROOT/usr/bin/mmr-compiler"
cp "$HERE/packaging/data/mmr-setup.desktop" "$HERE/packaging/data/mmr-compiler.desktop" "$ROOT/usr/share/applications/"
cp "$HERE/packaging/data/mmr-mime.xml" "$ROOT/usr/share/mime/packages/mmr.xml"
cp "$HERE/LICENCE" "$ROOT/usr/share/doc/setupcompiler/copyright"
cat > "$ROOT/DEBIAN/control" <<CTL
Package: setupcompiler
Version: $VER
Section: utils
Priority: optional
Architecture: all
Depends: python3 (>= 3.11), python3-pyqt5, python3-pycryptodome | python3-pycryptodomex, pkexec | policykit-1, shared-mime-info, desktop-file-utils
Maintainer: Mohammad Mahfuz Rahman <noreply@users.noreply.github.com>
Homepage: https://github.com/mahfuz0712/SetupCompiler
Description: MMR setup compiler and installer
 Pack an app folder into a verified .mmr installer, install it with a
 Windows-style wizard or with the "mmr" command (like dpkg), list and
 uninstall installed apps.
CTL
cat > "$ROOT/DEBIAN/postinst" <<'SH'
#!/bin/sh
set -e
command -v update-mime-database >/dev/null 2>&1 && update-mime-database /usr/share/mime || true
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database -q /usr/share/applications || true
if [ "$1" = configure ] && command -v xdg-mime >/dev/null 2>&1; then :; fi
exit 0
SH
cat > "$ROOT/DEBIAN/postrm" <<'SH'
#!/bin/sh
set -e
command -v update-mime-database >/dev/null 2>&1 && update-mime-database /usr/share/mime || true
exit 0
SH
chmod 0755 "$ROOT/DEBIAN/postinst" "$ROOT/DEBIAN/postrm"
find "$ROOT/usr" -type d -exec chmod 0755 {} +
mkdir -p "$OUT"
dpkg-deb --root-owner-group --build "$ROOT" "$OUT/setupcompiler_${VER}_all.deb"
rm -rf "$ROOT"
echo "$OUT/setupcompiler_${VER}_all.deb"
