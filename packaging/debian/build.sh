#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."

version=${1:?Usage: bash packaging/debian/build.sh VERSION}
[[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT

install -d "$stage/DEBIAN" "$stage/usr/share/icons/hicolor/256x256/apps" dist
cat > "$stage/DEBIAN/control" <<EOF
Package: time-life-flow
Version: $version
Architecture: all
Section: office
Priority: optional
Maintainer: Time Life Flow <ToReTo-Family@users.noreply.github.com>
Depends: python3 (>= 3.11), python3-tk, python3-pil (>= 9.1), python3-pil.imagetk (>= 9.1), fonts-dejavu-core
Homepage: https://github.com/ToReTo-Family/time-life-flow
Description: Offline desktop planner and personal budget
 Calendar, task templates, reminders and personal budget using local SQLite.
EOF

# Copy the runtime allowlist into a new staging directory.
install -Dm755 packaging/debian/time-life-flow "$stage/usr/bin/time-life-flow"
install -Dm644 launch.pyw "$stage/usr/lib/time-life-flow/launch.pyw"
for file in src/time_life_flow/*.py; do
    install -Dm644 "$file" "$stage/usr/lib/time-life-flow/$file"
done
install -Dm644 packaging/debian/time-life-flow.desktop "$stage/usr/share/applications/time-life-flow.desktop"
install -Dm644 src/time_life_flow/fonts/LICENSE.txt "$stage/usr/share/doc/time-life-flow/copyright.inter"
/usr/bin/python3 - "$stage/usr/share/icons/hicolor/256x256/apps/time-life-flow.png" <<'PY'
import sys
from PIL import Image

with Image.open('src/time_life_flow/time-life-flow.ico') as icon:
    icon.resize((256, 256), Image.Resampling.LANCZOS).save(sys.argv[1])
PY
dpkg-deb --root-owner-group --build "$stage" dist/time-life-flow.deb
