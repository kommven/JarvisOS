#!/bin/bash
# SPDX-License-Identifier: GPL-3.0
# Runs in the installed system after Calamares copies the live image.
set -eu
mkdir -p /etc/hearth
touch /etc/hearth/installed
rm -f /etc/sudoers.d/hearth-live
if [[ -f /etc/lightdm/lightdm.conf.d/50-hearth.conf ]]; then
    cat > /etc/lightdm/lightdm.conf.d/50-hearth.conf <<'EOF'
[Seat:*]
greeter-session=lightdm-gtk-greeter
user-session=openbox
EOF
fi
if command -v snapper >/dev/null 2>&1 && findmnt -n -o FSTYPE / | grep -q btrfs; then
    snapper -c root create-config / || true
fi
