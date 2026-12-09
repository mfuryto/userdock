from __future__ import annotations

import os
from pathlib import Path

from userdock._samba_admin.commands import CommandRunner


def samba_config_override() -> Path | None:
    value = os.environ.get("USERDOCK_SAMBA_CONFIG") or os.environ.get("SAMBACTL_CONFIG")
    return Path(value).expanduser().absolute() if value else None


def detect_smb_conf(runner: CommandRunner) -> Path:
    override = samba_config_override()
    if override is not None:
        if not override.is_file():
            raise FileNotFoundError(f"Samba configuration is not a file: {override}")
        return override
    if runner.exists("smbd"):
        result = runner.run(("smbd", "-b"))
        for line in result.stdout.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "CONFIGFILE" and value.strip():
                candidate = Path(value.strip())
                if candidate.is_file():
                    return candidate
    for candidate in (Path("/etc/samba/smb.conf"), Path("/usr/local/etc/smb.conf")):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("No smb.conf found; set USERDOCK_SAMBA_CONFIG to its path")


def backup_directory(config_path: Path) -> Path:
    return config_path.parent / "backups"
