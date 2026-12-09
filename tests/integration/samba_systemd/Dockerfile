FROM python:3.11-bookworm AS guest
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        linux-image-amd64 samba smbclient systemd-sysv \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
COPY smb.conf /etc/samba/smb.conf
COPY scenario.py run.sh /lab/
COPY test.service /etc/systemd/system/userdock-live-test.service
RUN chmod 0755 /lab/run.sh \
    && mkdir -p /lab/private /lab/state /lab/cache /lab/lock /source \
        /etc/systemd/system/multi-user.target.wants \
    && chmod 0700 /lab/private \
    && ln -s ../userdock-live-test.service \
        /etc/systemd/system/multi-user.target.wants/userdock-live-test.service \
    && ln -sfn /lib/systemd/system/multi-user.target /etc/systemd/system/default.target

FROM debian:12-slim
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        e2fsprogs qemu-system-x86 \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*
COPY --from=guest / /vm/root/
COPY boot.sh /vm/boot.sh
ENTRYPOINT ["/bin/sh", "/vm/boot.sh"]
