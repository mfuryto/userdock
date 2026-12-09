from __future__ import annotations

import shutil
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


@dataclass
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class CommandRunner:
    """Single mockable boundary for external programs. Password input uses stdin only."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.config_path = config_path

    def exists(self, command: str) -> bool:
        return shutil.which(command) is not None

    def run(
        self,
        args: Iterable[str],
        *,
        input_text: str | None = None,
        timeout: int = 30,
        pass_fds: tuple[int, ...] = (),
    ) -> CommandResult:
        argv = tuple(args)
        if self.config_path is not None:
            if argv[0] == "pdbedit":
                argv = (argv[0], f"--configfile={self.config_path}", *argv[1:])
            elif argv[0] == "smbpasswd":
                argv = (argv[0], "-c", str(self.config_path), *argv[1:])
        try:
            completed = subprocess.run(
                argv,
                input=input_text,
                text=True,
                capture_output=True,
                timeout=timeout,
                pass_fds=pass_fds,
                check=False,
            )
            return CommandResult(
                argv, completed.returncode, completed.stdout, completed.stderr
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return CommandResult(argv, 127, "", str(exc))
