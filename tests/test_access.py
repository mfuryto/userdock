import errno
import io
import os
import pwd
import struct
from dataclasses import replace
from types import SimpleNamespace

import pytest

from userdock import access
from userdock.posix_acl import UNDEFINED_ID, PosixACL


@pytest.fixture
def check(monkeypatch):
    account = pwd.getpwuid(os.getuid())
    groups = [account.pw_gid, *os.getgroups()]
    monkeypatch.setattr(access.os, "geteuid", lambda: 0)
    monkeypatch.setattr(access.pwd, "getpwnam", lambda _: account)
    monkeypatch.setattr(access.os, "getgrouplist", lambda *_: groups)

    def evaluate(path):
        report = access.check_access(account.pw_name, str(path))
        return {decision.operation: decision for decision in report.decisions}

    return evaluate


def test_owner_access_matches_native_check(check, tmp_path):
    target = tmp_path / "file"
    target.touch()
    target.chmod(0o600)
    decisions = check(target)
    for operation, flag in (
        ("Read file", os.R_OK),
        ("Modify file", os.W_OK),
        ("Execute file", os.X_OK),
    ):
        assert decisions[operation].allowed == os.access(target, flag)
    assert "owner allows" in decisions["Read file"].reason


def test_file_write_and_entry_removal_use_different_permissions(check, tmp_path):
    target = tmp_path / "file"
    target.touch()
    target.chmod(0o400)
    decisions = check(target)
    assert decisions["Modify file"].allowed is False
    assert decisions["Remove selected entry"].allowed is True
    target.unlink()


def test_missing_directory_search_blocks_file_access(check, tmp_path, monkeypatch):
    target = tmp_path / "file"
    target.touch()
    tmp_path.chmod(0o766)
    monkeypatch.setattr(
        access.pwd,
        "getpwnam",
        lambda name: SimpleNamespace(pw_name=name, pw_uid=os.getuid() + 1, pw_gid=0),
    )
    decisions = check(target)
    assert all(decision.allowed is False for decision in decisions.values())
    assert f"search at {str(tmp_path)!a}" in decisions["Read file"].reason


def test_directory_listing_and_creation_are_distinct(check, tmp_path):
    tmp_path.chmod(0o400)
    try:
        decisions = check(tmp_path)
        assert decisions["List names"].allowed is True
        assert decisions["Traverse directory"].allowed is False
        assert decisions["Create entry"].allowed is False
    finally:
        tmp_path.chmod(0o700)


def test_supplementary_group_and_sticky_parent():
    parent = access._Node(SimpleNamespace(st_mode=0o41777, st_uid=10, st_gid=20), "", 0)
    target = access._Node(
        SimpleNamespace(st_mode=0o100040, st_uid=30, st_gid=40), "", 0
    )
    decisions = access._evaluate(
        target, [access._Search("/shared", parent)], access._Entry(30, 1), 50, {20, 40}
    )
    assert decisions[0].allowed is True
    assert "group GID 40" in decisions[0].reason
    assert decisions[-1].allowed is False
    assert "sticky parent" in decisions[-1].reason


def test_read_only_mount_blocks_write_and_removal(check, tmp_path, monkeypatch):
    target = tmp_path / "file"
    target.touch()
    monkeypatch.setattr(
        access.os, "fstatvfs", lambda _: SimpleNamespace(f_flag=os.ST_RDONLY)
    )
    decisions = check(target)
    assert decisions["Read file"].allowed is True
    for operation in ("Modify file", "Remove selected entry"):
        assert decisions[operation].allowed is False
        assert "read-only" in decisions[operation].reason


def acl_bytes(entries):
    return struct.pack("<I", 2) + b"".join(
        struct.pack("<HHI", tag, bits, identifier) for tag, bits, identifier in entries
    )


def set_acl(path, kind, entries):
    try:
        os.setxattr(path, f"system.posix_acl_{kind}", acl_bytes(entries))
    except OSError as error:
        if error.errno == errno.EOPNOTSUPP:
            pytest.skip("test filesystem has no POSIX ACL support")
        raise


def test_acl_evaluation_uses_pinned_object(check, tmp_path, monkeypatch):
    target = tmp_path / "file"
    target.touch()
    set_acl(
        target,
        "access",
        [
            (1, 6, UNDEFINED_ID),
            (2, 0, os.getuid()),
            (4, 0, UNDEFINED_ID),
            (16, 4, UNDEFINED_ID),
            (32, 0, UNDEFINED_ID),
        ],
    )

    original_read_node = access._read_node

    def replace_path(fd, info):
        if info.st_ino == target_info.st_ino and info.st_dev == target_info.st_dev:
            target.rename(tmp_path / "original")
            target.symlink_to(tmp_path / "missing")
        return original_read_node(fd, info)

    target_info = target.stat()
    monkeypatch.setattr(access, "_read_node", replace_path)
    decisions = check(target)
    assert decisions["Read file"].allowed is True
    assert "ACL owner allows" in decisions["Read file"].reason


def test_acl_precedence_and_mask():
    acl = PosixACL.decode(
        acl_bytes(
            [
                (1, 7, UNDEFINED_ID),
                (2, 7, 101),
                (2, 0, 102),
                (4, 2, UNDEFINED_ID),
                (8, 1, 201),
                (8, 4, 202),
                (16, 5, UNDEFINED_ID),
                (32, 7, UNDEFINED_ID),
            ]
        )
    )
    # Owner ignores the mask, a named user cannot fall through, and matching
    # groups must satisfy a combined request without pooling their permissions.
    assert acl.permission(100, set(), 100, 200, 7)[0] is True
    assert acl.permission(101, {200}, 100, 200, 2)[0] is False
    assert acl.permission(102, {201}, 100, 200, 1)[0] is False
    assert acl.permission(103, {200}, 100, 200, 2)[0] is False
    assert acl.permission(103, {201, 202}, 100, 200, 4)[0] is True
    assert acl.permission(103, {201, 202}, 100, 200, 5)[0] is False
    assert acl.permission(103, set(), 100, 200, 7)[0] is True


def test_directory_creation_requires_write_and_search_in_one_acl_entry():
    acl = PosixACL.decode(
        acl_bytes(
            [
                (1, 7, UNDEFINED_ID),
                (4, 2, UNDEFINED_ID),
                (8, 1, 201),
                (16, 3, UNDEFINED_ID),
                (32, 7, UNDEFINED_ID),
            ]
        )
    )
    info = SimpleNamespace(st_mode=0o40737, st_uid=100, st_gid=200)
    node = access._Node(info, mount_flags=0, acl=acl)
    decisions = {
        d.operation: d for d in access._evaluate(node, [], None, 101, {200, 201})
    }
    assert decisions["Traverse directory"].allowed is True
    assert decisions["Create entry"].allowed is False


def test_default_acl_is_inherited_but_does_not_restrict_access_to_directory(
    check, tmp_path
):
    set_acl(
        tmp_path,
        "default",
        [
            (1, 6, UNDEFINED_ID),
            (4, 0, UNDEFINED_ID),
            (32, 0, UNDEFINED_ID),
        ],
    )
    report = access.check_access("test", str(tmp_path))
    assert "default ACL applies" in str(report)
    assert check(tmp_path)["Create entry"].allowed is True
    child = tmp_path / "child"
    child.touch()
    assert child.stat().st_mode & 0o777 == 0o600


def test_malformed_acl_is_incomplete(check, tmp_path, monkeypatch):
    target = tmp_path / "file"
    target.touch()
    original_getxattr = os.getxattr

    def getxattr(path, name):
        if (
            name == "system.posix_acl_access"
            and os.stat(path).st_ino == target.stat().st_ino
        ):
            return b"malformed"
        return original_getxattr(path, name)

    monkeypatch.setattr(access.os, "getxattr", getxattr)
    decision = check(target)["Read file"]
    assert decision.allowed is None
    assert "ACL metadata is invalid" in decision.reason


def test_links_resolve_relative_and_absolute_targets(check, tmp_path):
    subdir = tmp_path / "subdir"
    subdir.mkdir()
    target = tmp_path / "target"
    target.touch()
    target.chmod(0o400)
    inside = subdir / "relative"
    inside.symlink_to("../target")
    outside = tmp_path / "absolute"
    outside.symlink_to(subdir)
    decisions = check(outside / "relative")
    assert decisions["Read file"].allowed is True
    assert decisions["Modify file"].allowed is False
    assert decisions["Remove symbolic link"].allowed is True
    assert "Remove selected entry" not in decisions
    directory = check(f"{outside}/")
    assert "Traverse directory" in directory
    assert not any(operation.startswith("Remove") for operation in directory)


def test_links_use_pinned_inode_and_keep_target_traversal_separate(
    check, tmp_path, monkeypatch
):
    link = tmp_path / "link"
    target = tmp_path / "target"
    target.mkdir()
    (target / "file").touch()
    link.symlink_to("target/file")
    original_readlink = os.readlink

    def replace_link(path, *, dir_fd=None):
        if dir_fd is not None:
            link.unlink()
            link.symlink_to("missing")
        return original_readlink(path, dir_fd=dir_fd)

    monkeypatch.setattr(access.os, "readlink", replace_link)
    assert check(link)["Read file"].allowed is True


def test_link_target_needs_search_but_removing_link_does_not():
    parent = access._Node(SimpleNamespace(st_mode=0o40777, st_uid=10, st_gid=20), "", 0)
    blocked = access._Node(
        SimpleNamespace(st_mode=0o40700, st_uid=10, st_gid=20), "", 0
    )
    target = access._Node(
        SimpleNamespace(st_mode=0o100777, st_uid=10, st_gid=20), "", 0
    )
    searches = [
        access._Search("/parent", parent),
        access._Search("/parent/link", parent, 10),
        access._Search("/blocked", blocked),
    ]
    decisions = access._evaluate(target, searches, access._Entry(10, 1, True), 50, {40})
    assert decisions[0].allowed is False
    assert "search at '/blocked'" in decisions[0].reason
    assert decisions[-1].allowed is True


def test_protected_symlinks_and_sticky_removal_use_separate_rules(monkeypatch):
    parent = access._Node(SimpleNamespace(st_mode=0o41777, st_uid=10, st_gid=20), "", 0)
    target = access._Node(
        SimpleNamespace(st_mode=0o100444, st_uid=10, st_gid=20), "", 0
    )
    searches = [
        access._Search("/shared", parent),
        access._Search("/shared/link", parent, 30),
    ]

    def protected_setting(path, mode):
        assert (path, mode) == ("/proc/sys/fs/protected_symlinks", "rb")
        return io.BytesIO(b"1\n")

    monkeypatch.setattr(access, "open", protected_setting, raising=False)
    decisions = access._evaluate(
        target, searches, access._Entry(30, 1, True), 50, set()
    )
    assert decisions[0].allowed is False
    assert "protected_symlinks" in decisions[0].reason
    assert decisions[-1].allowed is False
    assert "sticky parent" in decisions[-1].reason


def test_dangling_links_loops_system_links_and_long_paths(check, tmp_path):
    link = tmp_path / "bad\n[link]"
    link.symlink_to(tmp_path / "missing")
    with pytest.raises(
        access.AccessError, match="Incomplete: unable to inspect path"
    ) as error:
        check(link)
    assert "\n" not in str(error.value)
    link.unlink()
    link.symlink_to(link.name)
    with pytest.raises(
        access.AccessError, match="symbolic link loop or too many links"
    ):
        check(link)
    with pytest.raises(access.AccessError, match="unsupported system link"):
        check("/proc/self/fd/0")
    with pytest.raises(access.AccessError, match="inspection limit"):
        check("/a" * 65)


def test_access_refuses_unauthorized_requests(monkeypatch):
    monkeypatch.setattr(access.os, "geteuid", lambda: 1000)
    with pytest.raises(access.AccessError, match="administrator privileges"):
        access.check_access("root", "/etc/passwd")


@pytest.fixture
def resource(monkeypatch):
    parent = access._Node(os.stat_result((0o40755, 2, 1, 1, 10, 20, 0, 0, 0, 0)), "", 0)
    acl = PosixACL.decode(
        acl_bytes(
            [
                (1, 6, UNDEFINED_ID),
                (2, 4, 40),
                (2, 4, 60),
                (4, 4, UNDEFINED_ID),
                (16, 4, UNDEFINED_ID),
                (32, 0, UNDEFINED_ID),
            ]
        )
    )
    target = access._Node(
        os.stat_result((0o100640, 3, 1, 1, 10, 20, 0, 0, 0, 0)), "", 0, acl
    )
    inspected = []

    def inspect(path):
        inspected.append(path)
        return target, [access._Search("/directory", parent)], access._Entry(10, 1), ()

    def account(name, uid):
        return SimpleNamespace(pw_name=name, pw_uid=uid, pw_gid=99)

    local = {
        name: account(name, uid)
        for name, uid in (
            ("owner", 10),
            ("group-member", 20),
            ("denied", 30),
            ("failed", 50),
        )
    }
    referenced = {
        10: local["owner"],
        40: account("directory-user", 40),
        70: account("proposed-owner", 70),
    }

    def groups(name, gid):
        if name == "failed":
            raise OSError("NSS lookup failed")
        return [gid, 20] if name == "group-member" else [gid]

    monkeypatch.setattr(access.os, "geteuid", lambda: 0)
    monkeypatch.setattr(access, "_inspect", inspect)
    monkeypatch.setattr(access, "_local_accounts", lambda: (name for name in local))
    monkeypatch.setattr(access.pwd, "getpwnam", local.__getitem__)
    monkeypatch.setattr(access.pwd, "getpwuid", referenced.__getitem__)
    monkeypatch.setattr(access.os, "getgrouplist", groups)
    return inspected


def test_resource_access_reuses_inspection_and_explains_coverage(resource):
    report = access.resource_access("/directory/file")
    assert resource == ["/directory/file"]
    assert "User list is incomplete" in report
    assert "Evaluated accounts: 4. Denied for all checked operations: 1." in report
    assert "Could not resolve UID 60." in report
    assert "'failed' (UID 50): supplementary group lookup failed." in report
    assert "ACL owner allows" in report
    assert "ACL groups (GIDs 20) with mask 4 allows" in report
    assert "'directory-user' (UID 40)" in report
    assert "ACL user UID 40 with mask 4 allows" in report
    assert "'denied'" not in report
    assert report.count("'owner' (UID 10)") == 1


def test_resource_access_bounds_nss_candidates(resource, monkeypatch):
    names_read = []
    names_looked_up = []

    def local_accounts():
        for i in range(1000):
            name = f"user-{i}"
            names_read.append(name)
            yield name

    def lookup(name):
        names_looked_up.append(name)
        raise KeyError(name)

    monkeypatch.setattr(access, "_local_accounts", local_accounts)
    monkeypatch.setattr(access.pwd, "getpwnam", lookup)
    monkeypatch.setattr(access, "RESOURCE_ACCOUNT_LIMIT", 4)
    report = access.resource_access("/directory/file")
    assert "Candidate limit reached (4)." in report
    assert "'directory-user' (UID 40)" in report
    assert names_read == ["user-0", "user-1"]
    assert names_looked_up == ["user-0"]


def test_resource_access_checks_privilege_before_inspection(resource, monkeypatch):
    monkeypatch.setattr(access.os, "geteuid", lambda: 1000)
    with pytest.raises(access.AccessError, match="administrator privileges"):
        access.resource_access("/directory/file")
    assert resource == []


def test_simulation_includes_new_owner_and_reuses_one_inspection(resource):
    report = access.simulate_access("/directory/file", owner="70")
    assert resource == ["/directory/file"]
    assert "UID 10 → 70, GID 20 → 20, mode 0640 → 0640" in report
    assert "'proposed-owner' (UID 70)\n  Gains read file" in report
    assert "'owner' (UID 10)\n  Loses read file" in report
    assert "User list is incomplete." in report
    assert "Could not resolve UID 60" in report


def test_simulation_uses_proposed_group_and_acl_mask(resource, monkeypatch):
    monkeypatch.setattr(access.grp, "getgrnam", lambda name: SimpleNamespace(gr_gid=99))
    report = access.simulate_access("/directory/file", group="new-group", mode="0600")
    assert "GID 20 → 99, mode 0640 → 0600" in report
    assert "'group-member' (UID 20)\n  Loses read file" in report
    assert "'directory-user' (UID 40)\n  Loses read file" in report
    assert "ACL user UID 40 with mask 0 denies" in report
    assert "'denied' (UID 30)" not in report
    report = access.simulate_access("/directory/file", group="new-group")
    assert "'denied' (UID 30)\n  Gains read file" in report
    assert "ACL groups (GIDs 99) with mask 4 allows" in report


def test_simulation_projects_acl_mode_like_native_chmod(check, tmp_path):
    target = tmp_path / "file"
    target.write_text("contents")
    set_acl(
        target,
        "access",
        [
            (1, 6, UNDEFINED_ID),
            (2, 4, os.getuid()),
            (4, 4, UNDEFINED_ID),
            (16, 4, UNDEFINED_ID),
            (32, 0, UNDEFINED_ID),
        ],
    )
    original = target.stat()
    acl = os.getxattr(target, "system.posix_acl_access")

    report = access.simulate_access(str(target), mode="0400")
    assert "Loses modify file" in report
    assert target.stat().st_mode == original.st_mode
    assert (target.stat().st_uid, target.stat().st_gid) == (
        original.st_uid,
        original.st_gid,
    )
    assert os.getxattr(target, "system.posix_acl_access") == acl
    assert target.read_text() == "contents"

    # Compare the projected ACL on a separate fixture against Linux chmod.
    copy = tmp_path / "native"
    copy.touch()
    os.setxattr(copy, "system.posix_acl_access", acl)
    copy.chmod(0o400)
    assert PosixACL.decode(os.getxattr(copy, "system.posix_acl_access")) == (
        PosixACL.decode(acl).with_mode(0o400)
    )


def test_simulation_symlink_keeps_link_removal_separate(check, tmp_path):
    link = tmp_path / "link"
    target = tmp_path / "target"
    target.touch()
    target.chmod(0o600)
    link.symlink_to(target)
    report = access.simulate_access(str(link), mode="0000")
    assert "Symbolic link:" in report
    assert "Loses read file" in report
    assert "Loses remove symbolic link" not in report
    assert target.stat().st_mode & 0o777 == 0o600


def test_simulation_changes_sticky_removal_with_ownership(resource, monkeypatch):
    inspect = access._inspect

    def sticky_parent(path):
        target, searches, entry, notes = inspect(path)
        info = os.stat_result((0o41777, 2, 1, 1, 80, 20, 0, 0, 0, 0))
        parent = replace(searches[0].node, info=info)
        return target, [replace(searches[0], node=parent)], entry, notes

    monkeypatch.setattr(access, "_inspect", sticky_parent)
    report = access.simulate_access("/directory/file", owner="70")
    assert "Gains remove selected entry: denied (sticky parent requires ownership)" in report
    assert "Loses remove selected entry: allowed" in report


@pytest.mark.parametrize(
    ("proposal", "message"),
    [
        ({}, "Specify an owner"),
        ({"mode": "u+w"}, "octal mode"),
        ({"owner": "4294967295"}, "UID is out of range"),
        ({"owner": "unknown"}, "Unknown user"),
    ],
)
def test_simulation_rejects_invalid_proposals_before_inspecting(
    resource, proposal, message
):
    with pytest.raises(access.AccessError, match=message):
        access.simulate_access("/directory/file", **proposal)
    assert resource == []
