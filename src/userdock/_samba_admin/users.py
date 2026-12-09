from __future__ import annotations

from userdock._samba_admin.commands import CommandResult, CommandRunner
from userdock._samba_admin.identity import validate_username


class SambaUserManager:
    def __init__(self, runner: CommandRunner) -> None:
        self.runner = runner

    def exists(self, username: str) -> bool:
        validate_username(username)
        return self.runner.run(("pdbedit", "-L", "-u", username)).ok

    def create(self, username: str, password: str) -> CommandResult:
        validate_username(username)
        return self.runner.run(
            ("smbpasswd", "-s", "-a", username), input_text=f"{password}\n{password}\n"
        )

    def change_password(self, username: str, password: str) -> CommandResult:
        validate_username(username)
        return self.runner.run(
            ("smbpasswd", "-s", username), input_text=f"{password}\n{password}\n"
        )

    def enable(self, username: str) -> CommandResult:
        validate_username(username)
        return self.runner.run(("smbpasswd", "-e", username))

    def disable(self, username: str) -> CommandResult:
        validate_username(username)
        return self.runner.run(("smbpasswd", "-d", username))

    def delete(self, username: str) -> CommandResult:
        validate_username(username)
        return self.runner.run(("smbpasswd", "-x", username))
