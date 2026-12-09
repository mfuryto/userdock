"""Verify UserDock against the packaged smbd unit in a disposable VM."""

import os
import secrets
import shutil
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

from userdock.samba_live import LiveSambaAdmin

LAB = Path("/lab")


def checked(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=15, check=False)
    assert result.returncode == 0, f"{args[0]}: {result.stderr or result.stdout}"
    return result.stdout


def must(result):
    assert result.ok, result.message


def wait_share(auth, share, *, present=True):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        smb = subprocess.run(
            ("smbclient", "-g", "-L", "127.0.0.1", "-p", "1445", "-A", str(auth)),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if smb.returncode == 0:
            shares = {
                line.split("|")[1]
                for line in smb.stdout.splitlines()
                if line.startswith("Disk|")
            }
            if (share in shares) == present:
                return
        time.sleep(0.25)
    raise AssertionError(
        f"Expected SMB share {share!r} present={present}: {smb.stderr}"
    )


def form(name, directory):
    return SimpleNamespace(
        name=name,
        path=str(LAB / directory),
        share_type="Public Read Only",
        writable=False,
        guest=True,
        group="",
    )


def main():
    product = Path("/sys/class/dmi/id/product_name")
    if (
        os.environ.get("USERDOCK_SAMBA_TEST_VM") != "1"
        or not product.is_file()
        or product.read_text().strip() != "SambaIntegrationTest"
    ):
        raise SystemExit("Run this scenario through scripts/test-samba-systemd.sh.")

    assert Path("/proc/1/comm").read_text().strip() == "systemd"
    assert shutil.which("systemctl") == "/usr/bin/systemctl"
    unit = checked(
        "systemctl", "show", "smbd.service", "-p", "FragmentPath", "--value"
    ).strip()
    assert unit in {
        "/lib/systemd/system/smbd.service",
        "/usr/lib/systemd/system/smbd.service",
    }, unit
    print(checked("systemctl", "--version").splitlines()[0])
    print(checked("smbd", "--version").strip())
    print("Unit:", unit)

    admin = LiveSambaAdmin()
    assert admin.config_path == Path("/etc/samba/smb.conf")
    assert admin.services.detect() == ["smbd.service"]
    can_reload, detail = admin.services.can_reload()
    assert can_reload, detail
    pid_query = ("systemctl", "show", "smbd.service", "-p", "MainPID", "--value")
    main_pid = checked(*pid_query).strip()
    assert int(main_pid) > 1
    print("PASS UserDock detects smbd.service and its reload capability")

    user, password = "udsystemdtest", secrets.token_hex(16)
    must(
        admin.create_user(
            SimpleNamespace(name=user, home="/lab/home", create_linux=True), password
        )
    )
    auth = LAB / "auth"
    fd = os.open(auth, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(f"username={user}\npassword={password}\n")

    must(admin.save_share(None, form("Initial", "initial")))
    wait_share(auth, "Initial")
    must(admin.save_share("Initial", form("Stable", "stable")))
    wait_share(auth, "Stable")
    wait_share(auth, "Initial", present=False)
    assert checked(*pid_query).strip() == main_pid
    print("PASS share creation and rename appear over SMB without restarting smbd")

    original = admin.config_path.read_bytes()
    (LAB / "rollback-baseline.conf").write_bytes(original)
    dropin = Path("/etc/systemd/system/smbd.service.d/99-userdock-fault.conf")
    dropin.parent.mkdir(exist_ok=True)
    # The packaged ExecReload still runs. The second command fails for the
    # proposed configuration and succeeds for the exact original bytes.
    dropin.write_text(
        "[Service]\nExecReload=/usr/bin/cmp -s /etc/samba/smb.conf /lab/rollback-baseline.conf\n"
    )
    checked("systemctl", "daemon-reload")
    failed = admin.save_share("Stable", form("Rejected", "rejected"))
    assert not failed.ok and "verified rollback succeeded" in failed.message, (
        failed.message
    )
    assert admin.config_path.read_bytes() == original
    assert not (LAB / "rejected").exists()
    backups = admin.config_path.parent / "backups"
    assert any(path.read_bytes() == original for path in backups.glob("*.bak"))
    wait_share(auth, "Stable")
    wait_share(auth, "Rejected", present=False)
    assert checked("systemctl", "is-active", "smbd.service").strip() == "active"
    assert checked(*pid_query).strip() == main_pid
    journal = checked("journalctl", "-u", "smbd.service", "--no-pager", "-o", "cat")
    _, failure, recovery = journal.partition("status=1/FAILURE")
    assert failure and "Reloaded smbd.service" in recovery, journal
    print(
        "PASS systemd recorded the failed reload followed by a successful rollback reload"
    )
    print(
        "PASS rollback restored the config byte-for-byte and kept the original SMB share"
    )
    print(
        "\n".join(
            line
            for line in journal.splitlines()
            if "eload" in line or "status=1" in line
        )
    )

    dropin.unlink()
    checked("systemctl", "daemon-reload")
    must(admin.delete_share("Stable"))
    wait_share(auth, "Stable", present=False)
    assert (LAB / "stable").is_dir()
    print("PASS deleting the share reloads Samba and leaves its directory in place")


if __name__ == "__main__":
    main()
