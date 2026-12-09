ARG UBUNTU_VERSION=22.04
FROM ubuntu:${UBUNTU_VERSION} AS guest
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        initramfs-tools linux-image-virtual python3-minimal samba smbclient systemd-sysv \
    && test -s /boot/initrd.img \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
COPY smb.conf /etc/samba/smb.conf
COPY scenario.py run.sh /lab/
COPY test.service /etc/systemd/system/userdock-ubuntu-package-test.service
RUN chmod 0755 /lab/run.sh \
    && mkdir -p /lab/packages /lab/private /lab/state /lab/cache /lab/lock \
        /etc/systemd/system/multi-user.target.wants \
    && chmod 0700 /lab/private \
    && ln -s ../userdock-ubuntu-package-test.service \
        /etc/systemd/system/multi-user.target.wants/userdock-ubuntu-package-test.service \
    && ln -sfn /lib/systemd/system/multi-user.target /etc/systemd/system/default.target \
    && ln -sfn /dev/null /etc/systemd/system/nmbd.service \
    && sed -i '\|^path-exclude=/usr/share/man/|d' /etc/dpkg/dpkg.cfg.d/excludes

FROM debian:12-slim
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        e2fsprogs qemu-system-x86 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
ARG UBUNTU_VERSION
ENV USERDOCK_TEST_UBUNTU_VERSION=${UBUNTU_VERSION}
COPY --from=guest / /vm/root/
COPY boot.sh /vm/boot.sh
ENTRYPOINT ["/bin/sh", "/vm/boot.sh"]
