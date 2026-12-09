"""Read-only privilege evidence for one Linux account."""

import grp
import os
import pwd
import selectors
import subprocess
import time

from userdock.access import (
    AccessError,
    account_gids,
    lookup_access_account,
    require_access_admin,
)

ADMIN_GROUPS = {
    "sudo": "commonly referenced by sudo policy",
    "wheel": "commonly referenced by sudo or su policy",
    "admin": "may be referenced by local administration policy",
    "docker": "may grant access to the Docker daemon",
    "lxd": "may grant access to the LXD daemon",
    "incus-admin": "may grant access to Incus administration",
    "libvirt": "may grant access to the libvirt daemon",
    "podman": "may be used by local container administration policy",
    "adm": "may grant access to system logs",
    "systemd-journal": "may grant access to the system journal",
}
QUERY_TIMEOUT = 3
QUERY_OUTPUT_LIMIT = 64 * 1024


class _QueryError(RuntimeError):
    """A native inspection command could not supply a complete result."""


def _query(tool: str, *arguments: str) -> tuple[int, str]:
    # Use the system tools with a fixed environment and no inherited input.
    for directory in ("/usr/bin", "/bin"):
        try:
            process = subprocess.Popen(
                (f"{directory}/{tool}", *arguments),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"},
            )
        except FileNotFoundError:
            continue
        except OSError as error:
            raise _QueryError(f"{tool} could not be started.") from error
        break
    else:
        raise _QueryError(f"{tool} is unavailable in the system tool directories.")

    deadline = time.monotonic() + QUERY_TIMEOUT
    output = bytearray()
    with process, selectors.DefaultSelector() as ready:
        try:
            ready.register(process.stdout, selectors.EVENT_READ)
            while (remaining := deadline - time.monotonic()) > 0:
                if not ready.select(remaining):
                    break
                chunk = os.read(process.stdout.fileno(), 8192)
                if not chunk:
                    status = process.wait(timeout=max(0, deadline - time.monotonic()))
                    return status, output.decode("utf-8", errors="replace")
                output.extend(chunk)
                if len(output) > QUERY_OUTPUT_LIMIT:
                    raise _QueryError(f"{tool} exceeded the output limit.")
            raise _QueryError(f"{tool} timed out.")
        except subprocess.TimeoutExpired as error:
            raise _QueryError(f"{tool} timed out.") from error
        except OSError as error:
            raise _QueryError(f"{tool} output could not be read.") from error
        finally:
            if process.poll() is None:
                process.kill()


def _safe_output(text: str) -> str:
    return "".join(
        char if char.isprintable() or char == "\n" else ascii(char)[1:-1]
        for char in text.expandtabs().strip()
    )


def _sudo_policy(username: str) -> str:
    try:
        status, output = _query("sudo", "-n", "-N", "-l", f"--other-user={username}")
    except _QueryError as error:
        return f"Incomplete: {error}"
    output = _safe_output(output)
    if status or not output:
        result = f"Sudo policy listing unavailable or denied (exit {status})."
        return f"{result}\n{output}" if output else result
    return output


def _administrative_groups(account: pwd.struct_passwd) -> list[str]:
    try:
        gids = account_gids(account)
    except AccessError as error:
        return [str(error)]

    findings = []
    for name, description in ADMIN_GROUPS.items():
        try:
            gid = grp.getgrnam(name).gr_gid
        except KeyError:
            continue
        except OSError:
            findings.append(f"Incomplete: could not resolve group {name}.")
            continue
        if gid in gids:
            membership = "primary" if gid == account.pw_gid else "supplementary"
            findings.append(f"{name} (GID {gid}, {membership}): {description}.")
    return findings or ["No membership in the checked administrative groups."]


def _service_identities(account: pwd.struct_passwd) -> list[str]:
    try:
        status, output = _query(
            "systemctl",
            "--system",
            "--no-pager",
            "--no-ask-password",
            "--all",
            "--property=Id,LoadState,ActiveState,User,DynamicUser",
            "show",
            "--",
            "*.service",
        )
    except _QueryError as error:
        return [f"Incomplete: {error}"]
    if status:
        return [
            f"Incomplete: systemd query failed (exit {status}).",
            _safe_output(output),
        ]

    matches = []
    for block in output.split("\n\n"):
        properties = dict(
            line.split("=", 1) for line in block.splitlines() if "=" in line
        )
        unit = properties.get("Id", "")
        if not unit.endswith(".service") or properties.get("LoadState") != "loaded":
            continue
        user = properties.get("User", "")
        dynamic = properties.get("DynamicUser") == "yes"
        if user and (
            user == account.pw_name
            or user == str(account.pw_uid)
            or (user == "root" and account.pw_uid == 0)
        ):
            identity = f"User={user!a}"
        elif not user and not dynamic and account.pw_uid == 0:
            identity = "default system service identity (root)"
        else:
            continue
        state = properties.get("ActiveState", "unknown")
        suffix = ", DynamicUser=yes" if dynamic else ""
        matches.append(f"{unit!a} ({state!a}): {identity}{suffix}")
    return sorted(matches) or ["No matching identity among loaded system services."]


def privileged_access(username: str) -> str:
    """Show sudo policy, administrative groups, and system service identity clues."""
    require_access_admin()
    account = lookup_access_account(username)
    return "\n".join(
        [
            f"Privileged access for {account.pw_name!a} (UID {account.pw_uid})",
            *(
                ["UID 0 is the superuser identity in its user namespace."]
                if account.pw_uid == 0
                else []
            ),
            "",
            "Sudo policy on this host",
            _sudo_policy(account.pw_name),
            "",
            "Administrative groups",
            *_administrative_groups(account),
            "Group membership is evidence of a possible access path. Local policy controls access.",
            "",
            "Configured identity in loaded systemd system services",
            *_service_identities(account),
            "Coverage: loaded system services with a matching name, numeric UID, or default root identity.",
            "Service configuration does not establish live process credentials or filesystem access.",
        ]
    )
