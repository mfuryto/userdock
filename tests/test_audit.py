import os
import stat
from types import SimpleNamespace

import pytest

from userdock import access, audit


@pytest.fixture
def as_admin(monkeypatch):
    monkeypatch.setattr(access.os, "geteuid", lambda: 0)


def test_world_writable_executable_audit_is_read_only(as_admin, tmp_path, monkeypatch):
    target = tmp_path / "program"
    target.write_text("example file")
    target.chmod(0o6777)
    original = target.stat()
    monkeypatch.setattr(audit.os, "fstatvfs", lambda _: SimpleNamespace(f_flag=0))

    report = audit.audit_access(str(target))

    assert "mode 6777" in report
    assert "World-writable mode" in report
    assert "can affect code run by another account" in report
    assert (
        f"setuid file: Executing an eligible program may set effective UID {original.st_uid}"
        in report
    )
    assert (
        f"setgid file: Executing an eligible program may set effective GID {original.st_gid}"
        in report
    )
    assert target.stat() == original
    assert target.read_text() == "example file"


def test_shared_sticky_setgid_directory_explains_both_bits(as_admin, tmp_path):
    directory = tmp_path / "shared"
    directory.mkdir()
    directory.chmod(0o3777)
    report = audit.audit_access(str(directory))
    assert "sticky bit limits who can remove or rename existing entries" in report
    assert f"new entries inherit GID {directory.stat().st_gid}" in report
    assert "setgid file" not in report


def test_world_writable_directory_without_search(as_admin, tmp_path):
    directory = tmp_path / "shared"
    directory.mkdir(mode=0o722)
    directory.chmod(0o722)
    report = audit.audit_access(str(directory))
    assert "lacks search permission needed to change entries" in report


def test_numeric_ownership_without_mappings(as_admin, tmp_path, monkeypatch):
    def unresolved(identifier):
        raise KeyError(identifier)

    monkeypatch.setattr(audit.pwd, "getpwuid", unresolved)
    monkeypatch.setattr(audit.grp, "getgrgid", unresolved)
    report = audit.audit_access(str(tmp_path))
    assert f"Unresolved owner (UID {tmp_path.stat().st_uid})" in report
    assert f"Unresolved group (GID {tmp_path.stat().st_gid})" in report
    assert "permissions still refer to this numeric ID" in report


@pytest.mark.parametrize(
    "execution_flag, label", [(os.ST_NOSUID, "nosuid"), (os.ST_NOEXEC, "noexec")]
)
def test_mount_restrictions_and_identity_lookup_failure(
    as_admin, tmp_path, monkeypatch, execution_flag, label
):
    target = tmp_path / "program"
    target.touch()
    target.chmod(0o4777)

    def unavailable(_):
        raise OSError("lookup failed")

    monkeypatch.setattr(audit.pwd, "getpwuid", unavailable)
    monkeypatch.setattr(
        audit.os,
        "fstatvfs",
        lambda _: SimpleNamespace(f_flag=os.ST_RDONLY | execution_flag),
    )
    report = audit.audit_access(str(target))
    assert "Incomplete owner check" in report
    assert "Unresolved owner" not in report
    assert "current mount is read-only" in report
    assert f"current mount is {label}" in report


def test_setgid_file_without_group_execute_has_no_identity_transition():
    mode = stat.S_IFREG | stat.S_ISGID | 0o701
    assert audit._special_bits(mode, 42, 43, 0) == [
        "setgid file: The group execute bit required for a setgid execution transition is clear."
    ]


def test_audit_resolves_only_the_target(as_admin, tmp_path):
    target = tmp_path / "restricted"
    target.touch()
    target.chmod(0o600)
    link = tmp_path / "alias"
    link.symlink_to(target)
    report = audit.audit_access(str(link))
    assert "Symbolic link:" in report
    assert "Regular file, mode 0600" in report
    assert "World-writable mode" not in report


def test_audit_requires_root_before_accessing_path(monkeypatch):
    monkeypatch.setattr(access.os, "geteuid", lambda: 1000)

    def unexpected(path):
        pytest.fail("unprivileged audit must not inspect a path")

    monkeypatch.setattr(audit, "inspect_access_path", unexpected)
    with pytest.raises(access.AccessError, match="administrator privileges"):
        audit.audit_access("/restricted")
