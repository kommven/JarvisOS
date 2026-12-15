#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0
# Build the hybrid Hearth OS ISO. On Debian this runs live-build directly.
# On any other Linux it bootstraps a Debian trixie chroot and builds there.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROFILE="${HEARTH_PROFILE:-desktop}"
SUITE="${DEBIAN_SUITE:-trixie}"
MIRROR="${DEBIAN_MIRROR:-http://deb.debian.org/debian}"
BUNDLE_RUNTIMES="${BUNDLE_RUNTIMES:-1}"
NONFREE="${INCLUDE_NONFREE_FIRMWARE:-0}"

if [[ "$(id -u)" -ne 0 ]]; then
    echo "live-build needs root. Re-run: sudo $0" >&2
    exit 1
fi

if [[ "${PROFILE}" != "desktop" && "${PROFILE}" != "slim" ]]; then
    echo "HEARTH_PROFILE must be desktop or slim." >&2
    exit 1
fi

host_id=""
if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    host_id=$(. /etc/os-release && printf '%s' "${ID:-}")
fi

if [[ "${HEARTH_IN_DEBIAN:-}" != "1" && "${host_id}" != "debian" ]]; then
    chroot_dir="${HEARTH_DEBIAN_CHROOT:-/var/tmp/hearthos-debian-chroot}"
    if [[ ! -x "${chroot_dir}/usr/bin/lb" ]]; then
        apt-get update
        apt-get install -y debootstrap
        mkdir -p "${chroot_dir}"
        debootstrap "${SUITE}" "${chroot_dir}" "${MIRROR}"
        chroot "${chroot_dir}" apt-get update
        chroot "${chroot_dir}" apt-get install -y --no-install-recommends \
            live-build debootstrap squashfs-tools xorriso isolinux syslinux-common \
            grub-pc-bin grub-efi-amd64-bin grub-common mtools dosfstools \
            debian-archive-keyring ca-certificates rsync git
    fi
    for path in /proc /sys /dev; do
        mkdir -p "${chroot_dir}${path}"
        if ! mountpoint -q "${chroot_dir}${path}"; then
            mount --bind "${path}" "${chroot_dir}${path}"
        fi
    done
    mkdir -p "${chroot_dir}/src"
    if ! mountpoint -q "${chroot_dir}/src"; then
        mount --bind "${ROOT}" "${chroot_dir}/src"
    fi
    chroot "${chroot_dir}" env \
        HEARTH_IN_DEBIAN=1 \
        HEARTH_PROFILE="${PROFILE}" \
        DEBIAN_SUITE="${SUITE}" \
        DEBIAN_MIRROR="${MIRROR}" \
        DEBIAN_SECURITY_MIRROR="${DEBIAN_SECURITY_MIRROR:-http://security.debian.org/debian-security}" \
        BUNDLE_RUNTIMES="${BUNDLE_RUNTIMES}" \
        INCLUDE_NONFREE_FIRMWARE="${NONFREE}" \
        bash /src/build/build-iso.sh
    exit $?
fi

if ! command -v lb >/dev/null 2>&1; then
    apt-get update
    apt-get install -y --no-install-recommends \
        live-build debootstrap squashfs-tools xorriso isolinux syslinux-common \
        grub-pc-bin grub-efi-amd64-bin grub-common mtools dosfstools \
        debian-archive-keyring ca-certificates rsync git
fi

work="${HEARTH_WORKDIR:-${ROOT}/build/work}"
rm -rf "${work}"
mkdir -p "${work}"
rsync -a "${ROOT}/live/" "${work}/"
if [[ "${PROFILE}" == "slim" ]]; then
    rm -f "${work}/config/package-lists/hearth-desktop.list.chroot"
fi
mkdir -p "${work}/config/includes.chroot/usr/lib/hearth" \
    "${work}/config/includes.chroot/etc/hearth"
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' \
    "${ROOT}/agent/hearth/" "${work}/config/includes.chroot/usr/lib/hearth/hearth/"
cp "${ROOT}/agent/hearth/data/permissions.json" \
    "${work}/config/includes.chroot/etc/hearth/permissions.json"
printf 'BUNDLE_RUNTIMES=%s\n' "${BUNDLE_RUNTIMES}" \
    > "${work}/config/includes.chroot/etc/hearth/build-flags"
chmod 0755 "${work}/auto/config" "${work}/auto/build" "${work}/auto/clean" \
    "${work}/config/hooks/normal/"*.hook.chroot \
    "${work}/config/includes.chroot/usr/bin/hearth" \
    "${work}/config/includes.chroot/usr/bin/jarvis-shell" \
    "${work}/config/includes.chroot/usr/bin/jarvis-wallpaper" \
    "${work}/config/includes.chroot/usr/bin/hearth-colibri" \
    "${work}/config/includes.chroot/usr/sbin/hearth-install" \
    "${work}/config/includes.chroot/usr/sbin/hearth-setup-runtimes" \
    "${work}/config/includes.chroot/usr/sbin/hearth-on-login" \
    "${work}/config/includes.chroot/usr/sbin/hearth-prepare-login" \
    "${work}/config/includes.chroot/usr/sbin/hearth-update" \
    "${work}/config/includes.chroot/usr/share/hearth/calamares-post.sh" \
    "${work}/config/includes.chroot/etc/xdg/openbox/autostart"
chmod 0440 "${work}/config/includes.chroot/etc/sudoers.d/hearth-live" \
    "${work}/config/includes.chroot/etc/sudoers.d/hearth-update"

cd "${work}"
./auto/config
./auto/build

mkdir -p "${ROOT}/out"
iso=$(ls -1t "${work}"/*.iso | head -n 1)
cp -f "${iso}" "${ROOT}/out/hearthos-amd64.iso"
(
    cd "${ROOT}/out"
    sha256sum hearthos-amd64.iso > SHA256SUMS
)
echo "Wrote ${ROOT}/out/hearthos-amd64.iso"
ls -lh "${ROOT}/out/hearthos-amd64.iso"
