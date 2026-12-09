"""Contextual findings from read-only metadata for one Linux resource."""

import grp
import os
import pwd
import stat

from userdock.access import RUNTIME_SCOPE, inspect_access_path, require_access_admin


def _ownership(uid: int, gid: int) -> tuple[list[str], list[str]]:
    identities = []
    findings = []
    for label, kind, identifier, lookup in (
        ("Owner", "UID", uid, lambda: pwd.getpwuid(uid).pw_name),
        ("Group", "GID", gid, lambda: grp.getgrgid(gid).gr_name),
    ):
        try:
            name = lookup()
        except KeyError:
            identities.append(f"{label}: {kind} {identifier} (unresolved)")
            findings.append(
                f"Unresolved {label.lower()} ({kind} {identifier}): permissions still "
                "refer to this numeric ID. Verify the intended identity and host name-service mapping."
            )
        except OSError:
            identities.append(f"{label}: {kind} {identifier} (lookup unavailable)")
            findings.append(
                f"Incomplete {label.lower()} check ({kind} {identifier}): "
                "the system identity lookup failed."
            )
        else:
            identities.append(f"{label}: {name!a} ({kind} {identifier})")
    return identities, findings


def _world_writable(mode: int, flags: int) -> str:
    if stat.S_ISDIR(mode):
        if not mode & stat.S_IXOTH:
            detail = "The other class lacks search permission needed to change entries."
        elif mode & stat.S_ISVTX:
            detail = (
                "The other class can create entries. The sticky bit limits who can "
                "remove or rename existing entries."
            )
        else:
            detail = (
                "The other class can create, remove, or rename entries when the path "
                "is reachable. Verify that shared write access is intended."
            )
    elif mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
        detail = (
            "The other class can modify file contents when the path is reachable. "
            "This can affect code run by another account. Verify who should be able to write."
        )
    else:
        detail = (
            "The other class can modify file contents when the path is reachable. "
            "Verify that shared write access is intended."
        )
    if flags & os.ST_RDONLY:
        detail = f"The current mount is read-only. On a writable mount: {detail}"
    return f"World-writable mode: {detail}"


def _special_bits(mode: int, uid: int, gid: int, flags: int) -> list[str]:
    findings = []
    if stat.S_ISDIR(mode):
        if mode & stat.S_ISUID:
            findings.append(
                "setuid directory: this bit does not switch users on Linux."
            )
        if mode & stat.S_ISGID:
            findings.append(
                f"setgid directory: new entries inherit GID {gid}, and new "
                "subdirectories inherit setgid. Verify that this sharing policy is intended."
            )
        return findings

    for bit, identity, execute in (
        (
            stat.S_ISUID,
            f"effective UID {uid}",
            stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH,
        ),
        (stat.S_ISGID, f"effective GID {gid}", stat.S_IXGRP),
    ):
        if not mode & bit:
            continue
        name = "setuid" if bit == stat.S_ISUID else "setgid"
        if not mode & execute:
            detail = (
                "This file lacks execute permission."
                if bit == stat.S_ISUID
                else "The group execute bit required for a setgid execution transition is clear."
            )
        elif flags & os.ST_NOEXEC:
            detail = "The current mount is noexec, which blocks direct execution."
        elif flags & os.ST_NOSUID:
            detail = (
                "The current mount is nosuid, which suppresses this identity change."
            )
        else:
            detail = (
                f"Executing an eligible program may set {identity}. "
                "Verify that the program and its write permissions are trusted."
            )
        findings.append(f"{name} file: {detail}")
    return findings


def audit_access(path: str) -> str:
    """Audit one resolved file or directory without reading resource contents."""
    require_access_admin()
    target, _, _, notes = inspect_access_path(path)
    info = target.info
    mode = info.st_mode
    flags = target.mount_flags or 0
    identities, findings = _ownership(info.st_uid, info.st_gid)
    if mode & stat.S_IWOTH:
        findings.append(_world_writable(mode, flags))
    findings.extend(_special_bits(mode, info.st_uid, info.st_gid, flags))
    if target.mount_flags is None:
        findings.append("Incomplete mount check: mount flags are unavailable.")
    if target.acl_note:
        findings.append(f"Incomplete access ACL evidence: {target.acl_note}.")

    kind = "Directory" if stat.S_ISDIR(mode) else "Regular file"
    return "\n".join(
        [
            f"Access audit: {path!a}",
            *notes,
            f"{kind}, mode {stat.S_IMODE(mode):04o}",
            *identities,
            "",
            "Findings",
            *(findings or ["No findings for the checked conditions."]),
            "",
            RUNTIME_SCOPE,
        ]
    )
