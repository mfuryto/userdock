from userdock.cli import main


def test_cli_help(capsys):
    try:
        main(["--help"])
    except SystemExit as error:
        assert error.code == 0

    assert "Manage local Linux users and groups" in capsys.readouterr().out


def test_cli_reports_version(capsys):
    try:
        main(["--version"])
    except SystemExit as error:
        assert error.code == 0

    assert "userdock 1.2.0" in capsys.readouterr().out


def test_cli_requires_administrator_privileges(monkeypatch, capsys):
    monkeypatch.setattr("userdock.cli.os.geteuid", lambda: 1000)
    assert main(["system", "doctor"]) == 1
    assert "requires administrator privileges" in capsys.readouterr().err


def test_access_cli_dispatches_to_shared_check(monkeypatch, capsys):
    monkeypatch.setattr("userdock.cli.os.geteuid", lambda: 0)

    def check(user, path):
        assert (user, path) == ("alice", "/srv/example")
        return "Access report"

    monkeypatch.setattr("userdock.cli.check_access", check)
    assert main(["access", "alice", "/srv/example"]) == 0
    assert capsys.readouterr().out == "Access report\n"


def test_resource_access_cli(monkeypatch, capsys):
    monkeypatch.setattr("userdock.cli.os.geteuid", lambda: 0)

    def report(path):
        assert path == "/srv/example"
        return "User list is incomplete."

    monkeypatch.setattr("userdock.cli.resource_access", report)
    assert main(["resource-access", "/srv/example"]) == 0
    assert capsys.readouterr().out == "User list is incomplete.\n"


def test_privileged_access_cli(monkeypatch, capsys):
    monkeypatch.setattr("userdock.cli.os.geteuid", lambda: 0)

    def report(user):
        assert user == "example"
        return "Sudo policy on this host"

    monkeypatch.setattr("userdock.cli.privileged_access", report)
    assert main(["privileged-access", "example"]) == 0
    assert capsys.readouterr().out == "Sudo policy on this host\n"


def test_simulate_access_cli(monkeypatch, capsys):
    monkeypatch.setattr("userdock.cli.os.geteuid", lambda: 0)

    def simulate(path, **proposal):
        assert path == "/srv/example"
        assert proposal == {"owner": "example", "group": None, "mode": "0640"}
        return "Simulated access changes"

    monkeypatch.setattr("userdock.cli.simulate_access", simulate)
    assert main(["simulate-access", "/srv/example", "--owner", "example", "--mode", "0640"]) == 0
    assert capsys.readouterr().out == "Simulated access changes\n"


def test_audit_access_cli(monkeypatch, capsys):
    monkeypatch.setattr("userdock.cli.os.geteuid", lambda: 0)

    def audit(path):
        assert path == "/srv/example"
        return "Access audit findings"

    monkeypatch.setattr("userdock.cli.audit_access", audit)
    assert main(["audit-access", "/srv/example"]) == 0
    assert capsys.readouterr().out == "Access audit findings\n"
