#!/usr/bin/env bash
set -euo pipefail

# Google SDK native host tools are x86_64; Android remains native ARM64.
[[ $(uname -m) == aarch64 ]]
sudo dpkg --add-architecture amd64
sudo python3 - <<'PY'
from pathlib import Path
source = Path('/etc/apt/sources.list.d/ubuntu.sources')
text = source.read_text()
paragraphs = []
for paragraph in text.strip().split('\n\n'):
    lines = [line for line in paragraph.splitlines() if not line.startswith('Architectures:')]
    if any(line.startswith('Types:') for line in lines):
        lines.append('Architectures: arm64')
    paragraphs.append('\n'.join(lines))
source.write_text('\n\n'.join(paragraphs) + '\n')
Path('/etc/apt/sources.list.d/impad-sdk-amd64.sources').write_text('''Types: deb
URIs: http://archive.ubuntu.com/ubuntu/
Suites: noble noble-updates
Components: main universe
Architectures: amd64
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg

Types: deb
URIs: http://security.ubuntu.com/ubuntu/
Suites: noble-security
Components: main universe
Architectures: amd64
Signed-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg
''')
PY
sudo apt-get update -qq
sudo apt-get install -y --no-install-recommends --no-remove qemu-user-static binfmt-support

# Keep guest libraries in QEMU's sysroot so archive version skew cannot affect native packages.
sysroot=$(qemu-x86_64-static -help | awk '$1 == "QEMU_LD_PREFIX" && $2 == "=" {print $3}')
[[ "$sysroot" == /* && "$sysroot" != / ]]
packages_dir=$(mktemp -d)
trap 'rm -rf "$packages_dir"' EXIT
(
    cd "$packages_dir"
    apt-get download libc6:amd64 libgcc-s1:amd64 libstdc++6:amd64 zlib1g:amd64
    sudo mkdir -p "$sysroot"
    for package in ./*_amd64.deb; do
        sudo dpkg-deb -x "$package" "$sysroot"
    done
)
for directory in lib lib64; do
    if [[ ! -e "$sysroot/$directory" ]]; then
        sudo ln -s "usr/$directory" "$sysroot/$directory"
    fi
done
test -x "$sysroot/lib64/ld-linux-x86-64.so.2"
sudo update-binfmts --enable qemu-x86_64
