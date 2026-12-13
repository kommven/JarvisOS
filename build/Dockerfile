# SPDX-License-Identifier: GPL-3.0
FROM debian:trixie
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        live-build \
        debootstrap \
        squashfs-tools \
        xorriso \
        isolinux \
        syslinux-common \
        grub-pc-bin \
        grub-efi-amd64-bin \
        grub-common \
        mtools \
        dosfstools \
        debian-archive-keyring \
        ca-certificates \
        rsync \
        git \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
ENTRYPOINT ["/src/build/build-iso.sh"]
