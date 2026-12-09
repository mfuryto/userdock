"""Test the published Debian packages in a disposable Linux VM."""

import errno
import fcntl
import os
import pty
import secrets
import select
import signal
import stat
import struct
import subprocess
import termios
import time
from pathlib import Path

LAB = Path("/lab")
CONFIG = Path("/etc/samba/smb.conf")
ACTIVE = "udpackageactive"
DISABLED = "udpackagedisabled"
SHARES = {"RetainedDocs": LAB / "retained-docs", "RetainedTeam": LAB / "retained-team"}
VERSION = "1.2.0"


def run(*args, input_text=None):
    return subprocess.run(
        args, input=input_text, capture_output=True, text=True, timeout=30, check=False
    )


def checked(*args, input_text=None):
    result = run(*args, input_text=input_text)
    assert result.returncode == 0, f"{args[0]} failed: {result.stderr or result.stdout}"
    return result.stdout


def install(version, expected_os):
    filename = f"/lab/packages/userdock_{version}_amd64.deb"
    print(checked("apt-get", "-y", "install", filename).strip())
    fields = checked(
        "dpkg-query",
        "-W",
        "-f=${db:Status-Abbrev} ${Version} ${Architecture}\n",
        "userdock",
    )
    assert fields.split() == ["ii", version, "amd64"], fields
    assert checked("/usr/bin/userdock", "--version").strip() == f"userdock {version}"
    assert expected_os in checked(
        "/usr/bin/userdock", "system", "doctor"
    )
    assert Path("/usr/share/man/man1/userdock.1.gz").is_file()
    print(f"PASS APT installed {version} amd64, CLI starts and man page is present")


def samba_fixture():
    checked("groupadd", "udpackageshare")
    password = secrets.token_hex(16)
    for name in ACTIVE, DISABLED:
        checked(
            "useradd",
            "--create-home",
            "--shell",
            "/bin/bash",
            "-G",
            "udpackageshare",
            name,
        )
        checked("smbpasswd", "-s", "-a", name, input_text=f"{password}\n{password}\n")
        auth = LAB / f"{name}.auth"
        fd = os.open(auth, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(f"username={name}\npassword={password}\n")
    checked("smbpasswd", "-d", DISABLED)
    with CONFIG.open("a") as config:
        for name, directory in SHARES.items():
            directory.mkdir()
            (directory / "marker.txt").write_text(f"{name} fixture data\n")
            os.chmod(directory, 0o2770)
            checked(
                "chgrp", "udpackageshare", str(directory), str(directory / "marker.txt")
            )
            os.chmod(directory / "marker.txt", 0o640)
            config.write(
                f"\n[{name}]\n    path = {directory}\n    read only = yes\n    valid users = @udpackageshare\n"
            )
    checked("testparm", "-s", str(CONFIG))
    checked("systemctl", "reload", "smbd.service")


def smb_verify():
    for name in SHARES:
        args = ("smbclient", f"//127.0.0.1/{name}", "-p", "1445")
        deadline = time.monotonic() + 8
        while True:
            downloaded = run(
                *args,
                "-A",
                str(LAB / f"{ACTIVE}.auth"),
                "-c",
                "get marker.txt /lab/readback",
            )
            if downloaded.returncode == 0:
                break
            assert time.monotonic() < deadline, downloaded.stdout + downloaded.stderr
            time.sleep(0.25)
        assert (LAB / "readback").read_text() == f"{name} fixture data\n"
        denied = run(*args, "-A", str(LAB / f"{DISABLED}.auth"), "-c", "ls")
        assert (
            denied.returncode != 0
            and "NT_STATUS_ACCOUNT_DISABLED" in denied.stdout + denied.stderr
        )


def tui_verify():
    pid, terminal = pty.fork()
    if pid == 0:
        os.environ.update(TERM="xterm-256color", LANG="C.UTF-8")
        os.execv("/usr/bin/userdock", ("userdock",))
    child_waited = False
    try:
        fcntl.ioctl(terminal, termios.TIOCSWINSZ, struct.pack("HHHH", 32, 145, 0, 0))
        received = bytearray()

        def wait_for(label, timeout=20):
            end = time.monotonic() + timeout
            while label.encode() not in received and time.monotonic() < end:
                if select.select([terminal], [], [], 0.2)[0]:
                    try:
                        chunk = os.read(terminal, 65536)
                    except OSError as error:
                        if error.errno != errno.EIO:
                            raise
                        break
                    if not chunk:
                        break
                    received.extend(chunk)
            assert label.encode() in received, f"TUI did not render {label!r}"

        wait_for(ACTIVE)
        wait_for(DISABLED)
        wait_for("Smb login")
        os.write(terminal, b"\x1b[C")
        time.sleep(0.4)
        os.write(terminal, b"\x1b[C")
        for name in SHARES:
            wait_for(name)
        os.write(terminal, b"q")
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if select.select([terminal], [], [], 0.2)[0]:
                try:
                    os.read(terminal, 65536)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
            finished, status = os.waitpid(pid, os.WNOHANG)
            if finished:
                child_waited = True
                assert os.waitstatus_to_exitcode(status) == 0, (
                    "TUI did not exit cleanly"
                )
                return
        raise AssertionError("TUI did not exit after q")
    finally:
        os.close(terminal)
        if not child_waited:
            try:
                os.kill(pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)


def snapshot():
    def metadata(path):
        info = path.stat()
        return info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)

    return (
        CONFIG.read_bytes(),
        metadata(CONFIG),
        checked("getent", "passwd", ACTIVE, DISABLED),
        checked("getent", "group", "udpackageshare"),
        tuple(
            checked("pdbedit", "-L", "-w", "-u", name) for name in (ACTIVE, DISABLED)
        ),
        tuple(
            (
                metadata(path),
                metadata(path / "marker.txt"),
                (path / "marker.txt").read_bytes(),
            )
            for path in SHARES.values()
        ),
    )


def main():
    product = Path("/sys/class/dmi/id/product_name")
    if (
        not product.is_file()
        or product.read_text().strip() != "UserDockLinuxPackageTest"
    ):
        raise SystemExit("Run this scenario through scripts/test-linux-packages.sh.")
    assert Path("/proc/1/comm").read_text().strip() == "systemd"
    options = dict(
        arg.split("=", 1)
        for arg in Path("/proc/cmdline").read_text().split()
        if arg.startswith("userdock_")
    )
    case = options["userdock_case"]
    distro, version = options["userdock_guest"].split(":")
    assert case in {"clean", "upgrade"}
    distro_name = {"ubuntu": "Ubuntu", "debian": "Debian GNU/Linux"}[distro]
    expected_os = f"{distro_name} {version}"
    os_release = Path("/etc/os-release").read_text().splitlines()
    assert f'VERSION_ID="{version}"' in os_release and f"ID={distro}" in os_release
    print(
        f"Case: {case}; {expected_os}; {checked('smbd', '--version').strip()}"
    )
    assert run("dpkg-query", "-W", "userdock").returncode != 0
    service_pid = checked(
        "systemctl", "show", "smbd.service", "-p", "MainPID", "--value"
    )
    assert int(service_pid) > 1

    if case == "clean":
        install(VERSION, expected_os)
        samba_fixture()
    else:
        install("1.1.2", expected_os)
        samba_fixture()
        smb_verify()
        tui_verify()
        before = snapshot()
        print("PASS pre-upgrade Samba authentication, shares, and UserDock 1.1.2 TUI")
        install(VERSION, expected_os)
        assert snapshot() == before, (
            "Samba configuration, accounts, or shared data changed"
        )
        assert (
            checked("systemctl", "show", "smbd.service", "-p", "MainPID", "--value")
            == service_pid
        )
        print(
            "PASS byte-identical smb.conf, Samba account records, file contents and permissions; smbd PID preserved"
        )

    smb_verify()
    tui_verify()
    assert ACTIVE in checked("/usr/bin/userdock", "users", "show", ACTIVE)
    assert "Read file: allowed" in checked(
        "/usr/bin/userdock",
        "access",
        ACTIVE,
        str(SHARES["RetainedDocs"] / "marker.txt"),
    )
    print(
        "PASS UserDock 1.2.0 CLI/TUI, both SMB shares, active account login and disabled account rejection"
    )


if __name__ == "__main__":
    main()
