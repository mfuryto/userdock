ARG GUEST_IMAGE=ubuntu:22.04
FROM ${GUEST_IMAGE} AS guest
ARG KERNEL_PACKAGE=linux-image-virtual
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        initramfs-tools "$KERNEL_PACKAGE" python3 samba smbclient systemd-sysv \
    && (test -s /boot/initrd.img || test -s /initrd.img) \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
COPY smb.conf /etc/samba/smb.conf
COPY scenario.py run.sh /lab/
COPY test.service /etc/systemd/system/userdock-linux-package-test.service
RUN chmod 0755 /lab/run.sh \
    && mkdir -p /lab/packages /lab/private /lab/state /lab/cache /lab/lock \
        /etc/systemd/system/multi-user.target.wants \
    && chmod 0700 /lab/private \
    && ln -s ../userdock-linux-package-test.service \
        /etc/systemd/system/multi-user.target.wants/userdock-linux-package-test.service \
    && ln -sfn /lib/systemd/system/multi-user.target /etc/systemd/system/default.target \
    && ln -sfn /dev/null /etc/systemd/system/nmbd.service \
    && for file in /etc/dpkg/dpkg.cfg.d/*; do \
        if [ -f "$file" ]; then sed -i '\|^path-exclude=/usr/share/man/|d' "$file"; fi; \
    done

FROM debian:12-slim
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        e2fsprogs qemu-system-x86 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
ARG GUEST_IMAGE
ENV USERDOCK_TEST_GUEST=${GUEST_IMAGE}
COPY --from=guest / /vm/root/
COPY boot.sh /vm/boot.sh
ENTRYPOINT ["/bin/sh", "/vm/boot.sh"]
