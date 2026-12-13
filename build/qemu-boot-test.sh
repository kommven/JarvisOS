#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0
# Boot the ISO under QEMU and wait until the assistant answers "hello".
# Usage: build/qemu-boot-test.sh [bios|uefi|both] [path-to.iso]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:-both}"
ISO="${2:-${ROOT}/out/hearthos-amd64.iso}"
TIMEOUT="${HEARTH_QEMU_TIMEOUT:-1200}"

if [[ ! -f "${ISO}" ]]; then
    echo "ISO not found: ${ISO}" >&2
    exit 1
fi
if ! command -v qemu-system-x86_64 >/dev/null 2>&1; then
    echo "Install qemu-system-x86 first." >&2
    exit 1
fi

find_ovmf() {
    local candidate
    for candidate in \
        /usr/share/OVMF/OVMF_CODE_4M.fd \
        /usr/share/OVMF/OVMF_CODE.fd \
        /usr/share/ovmf/OVMF.fd \
        /usr/share/qemu/OVMF.fd
    do
        if [[ -f "${candidate}" ]]; then
            printf '%s\n' "${candidate}"
            return 0
        fi
    done
    return 1
}

boot_one() {
    local firmware=$1
    local logdir="${ROOT}/out/qemu-${firmware}"
    mkdir -p "${logdir}"
    local serial="${logdir}/serial.log"
    local monitor="${logdir}/monitor.sock"
    rm -f "${serial}" "${monitor}" "${logdir}/screen.ppm" "${logdir}/screen.png"
    local -a args=(
        -m 2560
        -smp 2
        -no-reboot
        -machine "pc,accel=tcg"
        -cdrom "${ISO}"
        -boot d
        -vga std
        -display none
        -serial "file:${serial}"
        -device virtio-rng-pci
        -netdev user,id=net0
        -device virtio-net-pci,netdev=net0
        -monitor "unix:${monitor},server,nowait"
    )
    if [[ "${firmware}" == "uefi" ]]; then
        local ovmf
        ovmf=$(find_ovmf)
        args+=(-drive "if=pflash,format=raw,readonly=on,file=${ovmf}")
    fi
    echo "Booting ${firmware} from ${ISO}"
    qemu-system-x86_64 "${args[@]}" &
    local qemu_pid=$!
    local deadline=$((SECONDS + TIMEOUT))
    local ok=0
    while (( SECONDS < deadline )); do
        if ! kill -0 "${qemu_pid}" 2>/dev/null; then
            echo "${firmware}: QEMU exited before the assistant answered." >&2
            break
        fi
        if [[ -f "${serial}" ]] && grep -q "HEARTH_AUTOTEST_OK" "${serial}"; then
            ok=1
            break
        fi
        if [[ -f "${serial}" ]] && grep -q "HEARTH_AUTOTEST_FAIL" "${serial}"; then
            echo "${firmware}: assistant self-test failed." >&2
            break
        fi
        sleep 5
    done
    if [[ -S "${monitor}" ]]; then
        printf 'screendump %s\n' "${logdir}/screen.ppm" | socat - "UNIX-CONNECT:${monitor}" || true
        if [[ -f "${logdir}/screen.ppm" ]]; then
            python3 - "${logdir}/screen.ppm" "${logdir}/screen.png" <<'PY' || true
import struct, sys, zlib
ppm, png = sys.argv[1], sys.argv[2]
data = open(ppm, "rb").read()
if not data.startswith(b"P6"):
    raise SystemExit(0)
header, raw = data.split(b"\n", 3)[0:1], None
# Re-parse a binary PPM that may use extra comment lines.
lines = []
rest = data
if rest.startswith(b"P6"):
    rest = rest[2:]
    while len(lines) < 3:
        rest = rest.lstrip(b"\n")
        if rest.startswith(b"#"):
            rest = rest.split(b"\n", 1)[1]
            continue
        part, rest = rest.split(b"\n", 1)
        lines.append(part)
    width, height = map(int, lines[0].split())
    raw = rest
    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + raw[y * width * 3:(y + 1) * width * 3] for y in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    open(png, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(rows, 9)) + chunk(b"IEND", b""))
PY
        fi
    fi
    kill "${qemu_pid}" 2>/dev/null || true
    wait "${qemu_pid}" 2>/dev/null || true
    if [[ "${ok}" -ne 1 ]]; then
        echo "----- ${firmware} serial (tail) -----" >&2
        tail -n 80 "${serial}" >&2 || true
        return 1
    fi
    echo "${firmware}: HEARTH_AUTOTEST_OK"
    grep "HEARTH_AUTOTEST_OK" "${serial}"
}

rc=0
case "${MODE}" in
    bios) boot_one bios || rc=1 ;;
    uefi) boot_one uefi || rc=1 ;;
    both)
        boot_one bios || rc=1
        boot_one uefi || rc=1
        ;;
    *)
        echo "mode must be bios, uefi, or both" >&2
        exit 2
        ;;
esac
exit "${rc}"
