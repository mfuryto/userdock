import asyncio
from pathlib import Path

from textual.containers import VerticalScroll
from textual.widgets import Button, DataTable, Input, Select, SelectionList, Static

from userdock.admin import AccountAdmin
from userdock.samba import parse_samba_users
from userdock.screens import (
    AccessDialog,
    ConfirmDialog,
    PasswordDialog,
    SambaShareDialog,
    UserDialog,
    UserFormResult,
)
from userdock.tui import UserDockApp


def test_tui_starts_in_read_only_mode():
    async def run() -> None:
        app = UserDockApp()
        async with app.run_test() as pilot:
            status = app.query_one("#status-line")
            assert "Read-only mode" in str(status.renderable)
            assert len(app.query_one("#users-table").columns) == 6
            assert len(app.query_one("#samba-shares-table").columns) == 6
            assert not app.query("#samba-users-table")
            assert app.show_system is False
            await pilot.press("s")
            assert app.show_system is True
            await pilot.press("right")
            assert app.query_one("TabbedContent").active == "groups-tab"
            assert app.query_one("#groups-table").has_focus

    asyncio.run(run())


def test_delete_has_mac_friendly_shortcut():
    delete_keys = {
        binding.key
        for binding in UserDockApp.BINDINGS
        if binding.action == "delete_record"
    }
    assert delete_keys == {"d", "delete"}


def test_user_dialog_fits_small_terminal():
    async def run() -> None:
        app = UserDockApp()
        async with app.run_test(size=(80, 16)) as pilot:
            app.push_screen(
                UserDialog(
                    "Edit user",
                    ("/bin/bash", "/bin/sh"),
                    "/usr/sbin/nologin",
                    name="testuser",
                    shell="/bin/bash",
                    editing=True,
                    groups=tuple(f"group-{number:02}" for number in range(30)),
                )
            )
            await pilot.pause()
            assert isinstance(app.screen, UserDialog)
            apply_button = app.screen.query_one("#apply", Button)
            groups = app.screen.query_one("#groups", SelectionList)
            shell = app.screen.query_one("#shell", Select)
            home = app.screen.query_one("#home", Select)
            form = app.screen.query_one("#user-form", VerticalScroll)
            assert app.screen.has_class("user-dialog")
            assert form.allow_vertical_scroll
            assert shell.virtual_region.bottom <= groups.virtual_region.y
            shell.value = "/usr/sbin/nologin"
            assert shell.value == "/usr/sbin/nologin"
            assert home.disabled
            assert groups.virtual_region.bottom <= apply_button.parent.virtual_region.y
            assert groups.virtual_size.height > groups.size.height

            groups.focus()
            await pilot.press(*(["down"] * 15))
            assert groups.highlighted == 15
            assert groups.scroll_y > 0

            apply_button.focus()
            await pilot.pause()
            assert apply_button.region.y >= 0
            assert apply_button.region.y < app.screen.size.height

    asyncio.run(run())


def test_password_dialog_masks_both_password_fields():
    async def run() -> None:
        app = UserDockApp()
        async with app.run_test() as pilot:
            app.push_screen(PasswordDialog("alice"))
            await pilot.pause()
            assert app.screen.query_one("#password").password
            assert app.screen.query_one("#confirm-password").password

    asyncio.run(run())


def test_successful_user_creation_opens_password_dialog(monkeypatch):
    app = UserDockApp()
    opened = []
    monkeypatch.setattr(app, "_change", lambda operation, success: True)
    monkeypatch.setattr(
        app,
        "push_screen",
        lambda screen, callback=None: opened.append((screen, callback)),
    )

    app._perform_create_user(
        UserFormResult("alice", "Alice", "/bin/bash", True, ())
    )

    assert len(opened) == 1
    assert isinstance(opened[0][0], PasswordDialog)
    assert opened[0][0].username == "alice"


def test_samba_share_tab_opens_share_dialogs(monkeypatch):
    fixture_dir = Path(__file__).parent / "fixtures"
    monkeypatch.setenv("USERDOCK_SAMBA_CONFIG", str(fixture_dir / "smb.conf"))
    samba_users = parse_samba_users(
        (fixture_dir / "pdbedit.txt").read_text(encoding="utf-8")
    )
    monkeypatch.setattr("userdock.tui.list_samba_users", lambda: samba_users)

    async def run() -> None:
        app = UserDockApp(samba_admin=object())
        async with app.run_test() as pilot:
            await pilot.press("right", "right", "n")
            assert isinstance(app.screen, SambaShareDialog)
            await pilot.press("escape", "e")
            assert isinstance(app.screen, SambaShareDialog)
            await pilot.press("escape", "d")
            assert isinstance(app.screen, ConfirmDialog)
            await pilot.press("escape", "right")
            assert app.query_one("TabbedContent").active == "system-tab"

    asyncio.run(run())


def test_access_dialog_checks_selected_user(monkeypatch):
    monkeypatch.setattr(AccountAdmin, "can_change", property(lambda _: True))

    def check(user, path):
        assert (user, path) == ("example", "/srv/example")
        return "Read file: allowed"

    monkeypatch.setattr("userdock.screens.check_access", check)

    async def run() -> None:
        app = UserDockApp()
        async with app.run_test() as pilot:
            table = app.query_one("#users-table", DataTable)
            table.clear()
            table.add_row("example", "1000", "User", "Yes", "-", "-")
            table.focus()
            await pilot.press("a")
            assert isinstance(app.screen, AccessDialog)
            app.screen.query_one("#access-path", Input).value = "/srv/example"
            await pilot.press("enter")
            await pilot.pause()
            assert str(app.screen.query_one("#access-result", Static).renderable) == (
                "Read file: allowed"
            )
            await pilot.press("escape")
            assert not isinstance(app.screen, AccessDialog)

    asyncio.run(run())


def test_resource_access_dialog_reports_and_scrolls(monkeypatch):
    monkeypatch.setattr(AccountAdmin, "can_change", property(lambda _: True))
    summary = "User list is incomplete.\n" + "\n".join(
        f"Account {index}: Read file allowed" for index in range(30)
    )

    def report(path):
        assert path == "/srv/example"
        return summary

    monkeypatch.setattr("userdock.screens.resource_access", report)

    async def run() -> None:
        app = UserDockApp()
        async with app.run_test(size=(80, 20)) as pilot:
            await pilot.press("v")
            assert isinstance(app.screen, AccessDialog)
            app.screen.query_one("#access-path", Input).value = "/srv/example"
            await pilot.press("enter")
            await pilot.pause()
            assert str(app.screen.query_one("#access-result", Static).renderable) == summary
            scroll = app.screen.query_one("#access-scroll", VerticalScroll)
            assert scroll.has_focus
            await pilot.press("down", "down")
            await pilot.pause()
            assert scroll.scroll_y > 0

    asyncio.run(run())


def test_privileged_access_dialog_uses_selected_user(monkeypatch):
    monkeypatch.setattr(AccountAdmin, "can_change", property(lambda _: True))
    report = "Privileged access for example\nSudo policy on this host"

    def inspect(user):
        assert user == "example"
        return report

    monkeypatch.setattr("userdock.tui.privileged_access", inspect)

    async def run() -> None:
        app = UserDockApp()
        async with app.run_test() as pilot:
            table = app.query_one("#users-table", DataTable)
            table.clear()
            table.add_row("example", "1000", "User", "Yes", "-", "-")
            table.focus()
            await pilot.press("i")
            result = app.screen.query_one("#privilege-result", Static)
            assert str(result.renderable) == report
            await pilot.press("escape")
            assert not app.screen.query("#privilege-result")

    asyncio.run(run())


def test_simulate_access_dialog_submits_proposal(monkeypatch):
    monkeypatch.setattr(AccountAdmin, "can_change", property(lambda _: True))

    def simulate(path, **proposal):
        assert path == "/srv/example"
        assert proposal == {"owner": None, "group": "staff", "mode": "0640"}
        return "Simulation only\n'example': Gains read file"

    monkeypatch.setattr("userdock.screens.simulate_access", simulate)

    async def run() -> None:
        app = UserDockApp()
        async with app.run_test(size=(80, 20)) as pilot:
            await pilot.press("m")
            assert isinstance(app.screen, AccessDialog)
            app.screen.query_one("#access-path", Input).value = "/srv/example"
            app.screen.query_one("#simulation-group", Input).value = "staff"
            app.screen.query_one("#simulation-mode", Input).value = "0640"
            await pilot.press("enter")
            await pilot.pause()
            assert "Gains read file" in str(
                app.screen.query_one("#access-result", Static).renderable
            )

    asyncio.run(run())


def test_audit_access_dialog_shows_findings(monkeypatch):
    monkeypatch.setattr(AccountAdmin, "can_change", property(lambda _: True))

    def audit(path):
        assert path == "/srv/example"
        return "Findings\nWorld-writable mode"

    monkeypatch.setattr("userdock.screens.audit_access", audit)

    async def run() -> None:
        app = UserDockApp()
        async with app.run_test() as pilot:
            await pilot.press("u")
            assert isinstance(app.screen, AccessDialog)
            app.screen.query_one("#access-path", Input).value = "/srv/example"
            await pilot.press("enter")
            assert str(app.screen.query_one("#access-result", Static).renderable) == (
                "Findings\nWorld-writable mode"
            )

    asyncio.run(run())
