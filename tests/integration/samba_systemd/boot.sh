#!/bin/sh
set -eu

tar -C /vm/root/source -xf -
truncate -s 3G /vm/debian.ext4
mkfs.ext4 -q -F -d /vm/root /vm/debian.ext4

echo "Booting the isolated Debian guest with QEMU."
if timeout 180 qemu-system-x86_64 \
    -accel tcg -smp 2 -m 1536 -nodefaults -no-reboot -display none \
    -serial stdio -nic none \
    -smbios type=1,manufacturer=UserDock,product=SambaIntegrationTest \
    -kernel /vm/root/boot/vmlinuz-* -initrd /vm/root/boot/initrd.img-* \
    -drive file=/vm/debian.ext4,format=raw,if=virtio \
    -append "root=/dev/vda rootwait rw console=ttyS0 systemd.log_color=0" \
    > /vm/serial.log 2>&1 &&
    grep -q 'USERDOCK_SYSTEMD_TEST_EXIT=0' /vm/serial.log; then
    grep -E 'run.sh.*(systemd |Version |Unit:|PASS |Reload|status=1|USERDOCK_SYSTEMD_TEST_EXIT)' \
        /vm/serial.log | tr -d '\r'
else
    tail -150 /vm/serial.log >&2
    exit 1
fi
