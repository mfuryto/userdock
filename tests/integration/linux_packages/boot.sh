#!/bin/sh
set -eu

tar -C /vm/root/lab/packages -xf -
truncate -s 3G /vm/guest.ext4
mkfs.ext4 -q -F -d /vm/root /vm/guest.ext4
kernel_links=/vm/root/boot
if [ "${USERDOCK_TEST_GUEST%:*}" = debian ]; then
    kernel_links=/vm/root
fi
kernel=$(basename "$(readlink "$kernel_links/vmlinuz")")
initrd=$(basename "$(readlink "$kernel_links/initrd.img")")

status=0
for scenario in clean upgrade; do
    printf '\n=== %s %s ===\n' "$USERDOCK_TEST_GUEST" "$scenario"
    log="/vm/$scenario.log"
    if timeout 200 qemu-system-x86_64 \
        -accel tcg -smp 2 -m 1536 -nodefaults -no-reboot -display none \
        -serial stdio -nic none \
        -smbios type=1,manufacturer=UserDock,product=UserDockLinuxPackageTest \
        -kernel "/vm/root/boot/$kernel" -initrd "/vm/root/boot/$initrd" \
        -drive file=/vm/guest.ext4,format=raw,if=virtio,snapshot=on \
        -append "root=/dev/vda rootwait rw console=ttyS0 systemd.log_color=0 userdock_case=$scenario userdock_guest=$USERDOCK_TEST_GUEST" \
        > "$log" 2>&1 && grep -q 'USERDOCK_PACKAGE_TEST_EXIT=0' "$log"; then
        grep -E 'Case:|PASS |USERDOCK_PACKAGE_TEST_EXIT=' "$log" | tr -d '\r'
    else
        tail -150 "$log" >&2
        status=1
    fi
done
exit "$status"
