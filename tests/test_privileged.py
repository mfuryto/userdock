import subprocess
import sys
from types import SimpleNamespace

import pytest

from userdock import privileged


def _account(name="example", uid=1001, gid=20):
    return SimpleNamespace(pw_name=name, pw_uid=uid, pw_gid=gid)


def test_privileged_report_lists_policy_groups_and_matching_services(monkeypatch):
    account = _account()
    monkeypatch.setattr(privileged, "require_access_admin", lambda: None)
    monkeypatch.setattr(privileged, "lookup_access_account", lambda name: account)
    monkeypatch.setattr(privileged, "account_gids", lambda account: {20, 30, 40})
    groups = {"sudo": 20, "docker": 30}

    def get_group(name):
        return SimpleNamespace(gr_gid=groups[name])

    def query(tool, *args):
        if tool == "sudo":
            assert args == ("-n", "-N", "-l", "--other-user=example")
            return 0, "    (www-data) /usr/bin/true\n"
        assert tool == "systemctl"
        assert args == (
            "--system",
            "--no-pager",
            "--no-ask-password",
            "--all",
            "--property=Id,LoadState,ActiveState,User,DynamicUser",
            "show",
            "--",
            "*.service",
        )
        return 0, (
            "Id=worker.service\nLoadState=loaded\nActiveState=active\n"
            "User=example\nDynamicUser=no\n\n"
            "Id=numeric.service\nLoadState=loaded\nActiveState=inactive\n"
            "User=1001\nDynamicUser=no\n\n"
            "Id=elsewhere.service\nLoadState=loaded\nUser=other\n"
        )

    monkeypatch.setattr(privileged.grp, "getgrnam", get_group)
    monkeypatch.setattr(privileged, "_query", query)
    report = privileged.privileged_access("example")
    assert "(www-data) /usr/bin/true" in report
    assert "sudo (GID 20, primary)" in report
    assert "docker (GID 30, supplementary)" in report
    assert "'worker.service' ('active'): User='example'" in report
    assert "'numeric.service' ('inactive'): User='1001'" in report
    assert "elsewhere.service" not in report
    assert "possible access path" in report


def test_sudo_errors_preserve_diagnostics_and_escape_terminal_controls(monkeypatch):
    monkeypatch.setattr(
        privileged, "_query", lambda *args: (1, "sudo: policy unavailable\x1b[2J\r")
    )
    report = privileged._sudo_policy("example")
    assert "unavailable or denied (exit 1)" in report
    assert r"\x1b[2J" in report
    assert "\x1b" not in report


def test_systemd_default_root_does_not_include_unmatched_dynamic_users(monkeypatch):
    monkeypatch.setattr(
        privileged,
        "_query",
        lambda *args: (
            0,
            (
                "Id=system.service\nLoadState=loaded\nUser=\nDynamicUser=no\n\n"
                "Id=dynamic.service\nLoadState=loaded\nUser=\nDynamicUser=yes\n\n"
                "Id=masked.service\nLoadState=masked\nUser=root\n"
            ),
        ),
    )
    rows = privileged._service_identities(_account("root", 0, 0))
    assert len(rows) == 1
    assert "system.service" in rows[0]
    assert "default system service identity" in rows[0]


def test_unavailable_tools_are_incomplete(monkeypatch):
    def unavailable(tool, *args):
        raise privileged._QueryError(f"{tool} is unavailable.")

    monkeypatch.setattr(privileged, "_query", unavailable)
    assert privileged._sudo_policy("example") == "Incomplete: sudo is unavailable."
    assert privileged._service_identities(_account()) == [
        "Incomplete: systemctl is unavailable."
    ]


def test_privileged_access_requires_root(monkeypatch):
    monkeypatch.setattr(privileged.os, "geteuid", lambda: 1000)

    def unexpected(*args):
        pytest.fail("unprivileged inspection should never reach a native tool")

    monkeypatch.setattr(privileged, "_query", unexpected)
    with pytest.raises(privileged.AccessError, match="administrator privileges"):
        privileged.privileged_access("root")


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("import time; time.sleep(5)", "timed out"),
        ("print('x' * 10000)", "exceeded the output limit"),
    ],
)
def test_native_queries_are_bounded(code, message, monkeypatch):
    popen = subprocess.Popen

    def child(command, **kwargs):
        assert command == ("/usr/bin/sudo", "-n", "-N", "-l", "--other-user=example")
        assert kwargs["stdin"] == subprocess.DEVNULL
        return popen((sys.executable, "-c", code), **kwargs)

    monkeypatch.setattr(privileged.subprocess, "Popen", child)
    monkeypatch.setattr(privileged, "QUERY_TIMEOUT", 1)
    monkeypatch.setattr(privileged, "QUERY_OUTPUT_LIMIT", 512)
    with pytest.raises(privileged._QueryError, match=message):
        privileged._query("sudo", "-n", "-N", "-l", "--other-user=example")
