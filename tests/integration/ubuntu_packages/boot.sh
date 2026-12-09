#!/bin/sh
set -eu

tar -C /vm/root/lab/packages -xf -
truncate -s 3G /vm/ubuntu.ext4
mkfs.ext4 -q -F -d /vm/root /vm/ubuntu.ext4
kernel=$(basename "$(readlink /vm/root/boot/vmlinuz)")
initrd=$(basename "$(readlink /vm/root/boot/initrd.img)")

status=0
for scenario in clean upgrade; do
    printf '\n=== Ubuntu %s %s ===\n' "$USERDOCK_TEST_UBUNTU_VERSION" "$scenario"
    log="/vm/$scenario.log"
    if timeout 200 qemu-system-x86_64 \
        -accel tcg -smp 2 -m 1536 -nodefaults -no-reboot -display none \
        -serial stdio -nic none \
        -smbios type=1,manufacturer=UserDock,product=UserDockUbuntuPackageTest \
        -kernel "/vm/root/boot/$kernel" -initrd "/vm/root/boot/$initrd" \
        -drive file=/vm/ubuntu.ext4,format=raw,if=virtio,snapshot=on \
        -append "root=/dev/vda rootwait rw console=ttyS0 systemd.log_color=0 userdock_case=$scenario userdock_ubuntu=$USERDOCK_TEST_UBUNTU_VERSION" \
        > "$log" 2>&1 && grep -q 'USERDOCK_UBUNTU_TEST_EXIT=0' "$log"; then
        grep -E 'Case:|PASS |USERDOCK_UBUNTU_TEST_EXIT=' "$log" | tr -d '\r'
    else
        tail -150 "$log" >&2
        status=1
    fi
done
exit "$status"
