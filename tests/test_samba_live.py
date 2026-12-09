import os
from types import SimpleNamespace

import pytest

from userdock._samba_admin.commands import CommandResult, CommandRunner
from userdock._samba_admin.users import SambaUserManager
from userdock.samba_live import LiveSambaAdmin


class FakeRunner:
    def __init__(self):
        self.calls = []

    def run(self, args, *, input_text=None, timeout=30):
        self.calls.append((tuple(args), input_text))
        return CommandResult(tuple(args), 0)


class FakeSambaUsers:
    def __init__(self):
        self.calls = []

    def create(self, username, password):
        self.calls.append(("create", username, password))
        return CommandResult(("smbpasswd",), 0)

    def change_password(self, username, password):
        self.calls.append(("change", username, password))
        return CommandResult(("smbpasswd",), 0)


def make_admin():
    admin = LiveSambaAdmin.__new__(LiveSambaAdmin)
    admin.runner = FakeRunner()
    admin.users = FakeSambaUsers()
    return admin


def test_existing_linux_user_gets_same_linux_and_samba_password(monkeypatch):
    monkeypatch.setattr(
        "userdock.samba_live.pwd.getpwnam",
        lambda name: SimpleNamespace(pw_name=name),
    )
    admin = make_admin()
    form = SimpleNamespace(
        name="alice",
        home="/home/alice",
        create_linux=False,
    )

    result = admin.create_user(form, "shared secret")

    assert result.ok
    assert admin.runner.calls == [
        (("chpasswd",), "alice:shared secret\n"),
    ]
    assert admin.users.calls == [("create", "alice", "shared secret")]
    assert all("shared secret" not in args for args, _input in admin.runner.calls)


def test_password_change_updates_both_linux_and_samba():
    admin = make_admin()
    result = admin.set_password("alice", "new shared secret")
    assert result.ok
    assert admin.runner.calls == [
        (("chpasswd",), "alice:new shared secret\n"),
    ]
    assert admin.users.calls == [("change", "alice", "new shared secret")]


class ShareRunner(FakeRunner):
    def __init__(self):
        super().__init__()
        self.reload_failures = 0
        self.syntax_valid = True

    def exists(self, command):
        return command in {"systemctl", "testparm", "pdbedit"}

    def run(self, args, *, input_text=None, timeout=30):
        argv = tuple(args)
        self.calls.append((argv, input_text))
        if argv[:2] == ("systemctl", "is-active"):
            return CommandResult(argv, int("smbd.service" not in argv))
        if argv[:2] == ("systemctl", "show"):
            return CommandResult(argv, 0, stdout="yes\n")
        if argv[:2] == ("systemctl", "reload") and self.reload_failures:
            self.reload_failures -= 1
            return CommandResult(argv, 1, stderr="reload failed")
        if argv[0] == "testparm" and not self.syntax_valid:
            return CommandResult(argv, 1, stderr="invalid configuration")
        return CommandResult(argv, 0)


@pytest.fixture
def samba_admin(tmp_path, monkeypatch):
    config = tmp_path / "smb.conf"
    config.write_text("# Site settings\n[global]\n   workgroup = EXISTING\n")
    config.chmod(0o640)
    runner = ShareRunner()
    monkeypatch.setenv("USERDOCK_SAMBA_CONFIG", str(config))
    monkeypatch.setattr("userdock.samba_live.CommandRunner", lambda: runner)
    monkeypatch.setattr("userdock._samba_admin.transaction.os.geteuid", lambda: 0)
    monkeypatch.setattr("userdock._samba_admin.filesystem.os.chown", lambda *args: None)
    admin = LiveSambaAdmin()
    admin.transaction.lock_path = tmp_path / "config.lock"
    return admin


def share_form(path, name="Files"):
    return SimpleNamespace(
        path=str(path),
        name=name,
        share_type="Public Read Only",
        writable=False,
        guest=True,
    )


def test_share_create_edit_and_delete_preserve_config(samba_admin, tmp_path):
    config = samba_admin.config_path
    path = tmp_path / "files"
    form = share_form(path)
    assert samba_admin.save_share(None, form).ok
    assert path.is_dir()
    assert path.stat().st_mode & 0o7777 == 0o755
    assert f"path = {path}" in config.read_text()
    assert config.stat().st_mode & 0o777 == 0o640
    assert len(list((tmp_path / "backups").glob("*.bak"))) == 1
    assert samba_admin.save_share("Files", share_form(path, "Renamed")).ok
    assert "[Renamed]" in config.read_text()
    assert samba_admin.delete_share("Renamed").ok
    assert "[Renamed]" not in config.read_text()
    assert "[Files]" not in config.read_text()
    assert "workgroup = EXISTING" in config.read_text()
    assert path.is_dir()


def test_failed_share_reload_restores_config_and_removes_new_empty_directory(
    samba_admin, tmp_path
):
    config = samba_admin.config_path
    original = config.read_bytes()
    samba_admin.runner.reload_failures = 1
    target = tmp_path / "new_share"
    result = samba_admin.save_share(None, share_form(target))
    assert not result.ok
    assert "verified rollback succeeded" in result.message
    assert config.read_bytes() == original
    assert not target.exists()
    assert (
        sum(argv[:2] == ("systemctl", "reload") for argv, _ in samba_admin.runner.calls)
        == 2
    )


def test_invalid_share_configuration_changes_nothing(samba_admin, tmp_path):
    original = samba_admin.config_path.read_bytes()
    samba_admin.runner.syntax_valid = False
    target = tmp_path / "invalid"
    result = samba_admin.save_share(None, share_form(target))
    assert not result.ok
    assert "invalid configuration" in result.message
    assert samba_admin.config_path.read_bytes() == original
    assert not target.exists()
    assert not (tmp_path / "backups").exists()


def test_native_account_commands_use_selected_config_and_password_stdin(
    tmp_path, monkeypatch
):
    config = tmp_path / "custom smb.conf"
    calls = []

    def run(args, **kwargs):
        calls.append((args, kwargs["input"]))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("userdock._samba_admin.commands.subprocess.run", run)
    users = SambaUserManager(CommandRunner(config))
    assert users.exists("alice")
    assert users.create("alice", "shared secret").ok
    assert users.disable("alice").ok
    assert users.enable("alice").ok
    assert users.delete("alice").ok
    assert calls == [
        (("pdbedit", f"--configfile={config}", "-L", "-u", "alice"), None),
        (
            ("smbpasswd", "-c", str(config), "-s", "-a", "alice"),
            "shared secret\nshared secret\n",
        ),
        (("smbpasswd", "-c", str(config), "-d", "alice"), None),
        (("smbpasswd", "-c", str(config), "-e", "alice"), None),
        (("smbpasswd", "-c", str(config), "-x", "alice"), None),
    ]


@pytest.mark.parametrize("import_verified", [True, False])
def test_rename_preserves_password_via_memory_and_checks_import(
    monkeypatch, import_verified
):
    password_hash = "1" * 32
    operations = []
    expected = f"newname:1001:{'X' * 32}:{password_hash}:[DU         ]:LCT-00000001:"

    class RenameRunner:
        def run(self, args, *, pass_fds=()):
            argv = tuple(args)
            operations.append(argv)
            assert password_hash not in " ".join(argv)
            if argv == ("pdbedit", "-L"):
                return CommandResult(argv, 0, stdout="oldname:1001:Test User\n")
            if argv[-1] == "oldname":
                entry = f"oldname:1001:{'X' * 32}:{password_hash}:[DU         ]:LCT-00000001:"
                return CommandResult(argv, 0, stdout=entry + "\n")
            if argv[:2] == ("pdbedit", "-i"):
                (fd,) = pass_fds
                assert argv[2] == f"smbpasswd:/proc/self/fd/{fd}"
                assert os.fstat(fd).st_mode & 0o777 == 0o600
                assert os.read(fd, 2048).decode() == expected + "\n"
                return CommandResult(argv, 0)
            assert argv == ("pdbedit", "-L", "-w", "-u", "newname")
            stdout = expected + "\n" if import_verified else ""
            return CommandResult(argv, 0, stdout=stdout)

    monkeypatch.setattr(
        "userdock.samba_live.pwd.getpwnam", lambda name: SimpleNamespace(pw_uid=1001)
    )
    admin = make_admin()
    admin.runner = RenameRunner()

    def delete(name):
        operations.append(("delete", name))
        return CommandResult(("smbpasswd", "-x", name), 0)

    admin.users.delete = delete
    result = admin.rename_user("oldname", "newname")
    assert result.ok is import_verified
    assert (("delete", "oldname") in operations) is import_verified
    assert ("delete", "newname") not in operations
