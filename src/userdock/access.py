"""Read-only Linux POSIX access checks for one absolute path."""

import errno
import grp
import os
import pwd
import re
import stat
from collections import deque
from collections.abc import Generator
from contextlib import ExitStack, closing
from dataclasses import dataclass, replace
from itertools import chain, islice

from userdock.posix_acl import USER, PosixACL

RESOURCE_ACCOUNT_LIMIT = 128
ACCOUNT_COVERAGE = (
    "User list is incomplete. Candidates are local accounts and referenced UIDs. "
    "Other identities, including directory-service group members, may be missing."
)
RUNTIME_SCOPE = (
    "POSIX permission and mount estimate only. Runtime access can depend on process "
    "credentials, capabilities, security policy, and filesystem restrictions."
)


class AccessError(ValueError):
    """The requested check could not be completed."""


@dataclass(frozen=True)
class _Node:
    info: os.stat_result
    acl_note: str = ""
    mount_flags: int | None = None
    acl: PosixACL | None = None

    def permission(self, uid: int, gids: set[int], bit: int) -> tuple[bool | None, str]:
        if self.acl_note:
            return None, self.acl_note
        if self.acl is not None:
            return self.acl.permission(
                uid, gids, self.info.st_uid, self.info.st_gid, bit
            )
        if uid == self.info.st_uid:
            mode, source = self.info.st_mode >> 6, "owner"
        elif self.info.st_gid in gids:
            mode, source = self.info.st_mode >> 3, f"group GID {self.info.st_gid}"
        else:
            mode, source = self.info.st_mode, "other"
        allowed = mode & bit == bit
        return allowed, f"{source} {'allows' if allowed else 'denies'}"


@dataclass(frozen=True)
class Decision:
    operation: str
    allowed: bool | None
    reason: str

    def __str__(self) -> str:
        verdict = {True: "allowed", False: "denied", None: "incomplete"}[self.allowed]
        return f"{self.operation}: {verdict} — {self.reason}"


@dataclass(frozen=True)
class AccessReport:
    username: str
    uid: int
    gids: tuple[int, ...]
    path: str
    decisions: tuple[Decision, ...]
    notes: tuple[str, ...] = ()

    def __str__(self) -> str:
        groups = ", ".join(map(str, self.gids))
        return "\n".join(
            [
                f"Access for {self.username!a} (UID {self.uid}, GIDs {groups})",
                f"Path: {self.path!a}",
                *self.notes,
                *(str(decision) for decision in self.decisions),
                "",
                RUNTIME_SCOPE,
            ]
        )


def _read_acl(fd: int, kind: str) -> tuple[PosixACL | None, str]:
    # The procfs link refers to the held O_PATH descriptor even if the path changes.
    try:
        value = os.getxattr(f"/proc/self/fd/{fd}", f"system.posix_acl_{kind}")
    except OSError as error:
        if error.errno == errno.ENODATA:
            return None, ""
        return None, f"{kind} ACL metadata is unavailable"
    try:
        return PosixACL.decode(value), ""
    except ValueError:
        return None, f"{kind} ACL metadata is invalid"


def _read_node(fd: int, info: os.stat_result) -> _Node:
    acl, note = _read_acl(fd, "access")
    if acl is not None and acl.mode_bits() != info.st_mode & 0o777:
        note = "access ACL and mode bits disagree"
    try:
        mount_flags = os.fstatvfs(fd).f_flag
    except OSError:
        mount_flags = None
    return _Node(info, note, mount_flags, acl)


@dataclass(frozen=True)
class _Search:
    path: str
    node: _Node
    link_owner: int | None = None


@dataclass(frozen=True)
class _Entry:
    owner: int
    search_count: int
    is_link: bool = False


def _link_mount(fd: int) -> bytes:
    # Determine the mount of the pinned link, including procfs bind mounts.
    with open(f"/proc/self/fdinfo/{fd}", "rb") as source:
        lines = source.read(4096).splitlines()
    for line in lines:
        key, _, value = line.partition(b":")
        if key == b"mnt_id":
            return value.strip()
    raise AccessError("Incomplete: cannot identify the symbolic link mount.")


def _mount_types() -> dict[bytes, bytes]:
    with open("/proc/self/mountinfo", "rb") as source:
        data = source.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise AccessError("Incomplete: mount metadata exceeds the inspection limit.")
    mounts = {}
    for line in data.splitlines():
        entry, separator, filesystem = line.partition(b" - ")
        if separator:
            mounts[entry.split()[0]] = filesystem.split()[0]
    return mounts


def _inspect(path: str) -> tuple[_Node, list[_Search], _Entry | None, tuple[str, ...]]:
    if not path.startswith("/") or "\0" in path:
        raise AccessError("Enter an absolute Linux path.")
    if len(os.fsencode(path)) > 4095:
        raise AccessError("Path exceeds the inspection limit.")
    pending = deque(part for part in path.split("/") if part)
    if ".." in pending:
        raise AccessError("Parent (..) components in the input path are unsupported.")
    if len(pending) > 64:
        raise AccessError("Path exceeds the inspection limit.")

    flags = os.O_PATH | os.O_NOFOLLOW
    searches = []
    notes = []
    entry = None
    select_entry = True
    mount_types = None
    link_count = 0
    require_directory = path.endswith("/")
    with ExitStack() as stack:
        fd = os.open("/", flags | os.O_DIRECTORY)
        stack.callback(os.close, fd)
        target = _read_node(fd, os.fstat(fd))
        directories = [("/", fd, target)]
        while pending:
            if len(searches) >= 256:
                raise AccessError(
                    "Incomplete: expanded path exceeds the inspection limit."
                )
            parent_path, parent_fd, parent = directories[-1]
            component = pending.popleft()
            searches.append(_Search(parent_path, parent))
            if component in {".", ".."}:
                if component == ".." and len(directories) > 1:
                    directories.pop()
                _, fd, target = directories[-1]
                continue

            name = parent_path.rstrip("/") + "/" + component
            fd = os.open(component, flags, dir_fd=parent_fd)
            stack.callback(os.close, fd)
            info = os.fstat(fd)
            is_link = stat.S_ISLNK(info.st_mode)
            if select_entry and not pending:
                select_entry = False
                if not (require_directory and is_link):
                    entry = _Entry(info.st_uid, len(searches), is_link)

            if is_link:
                link_count += 1
                if link_count > 40:
                    raise AccessError(
                        "Incomplete: symbolic link loop or too many links."
                    )
                if mount_types is None:
                    mount_types = _mount_types()
                filesystem = mount_types.get(_link_mount(fd))
                if filesystem is None or filesystem in {
                    b"proc",
                    b"nsfs",
                    b"securityfs",
                }:
                    raise AccessError(
                        f"Incomplete: unsupported system link at {name!a}."
                    )
                # readlinkat with an empty name uses the pinned link, not its old pathname.
                destination = os.readlink("", dir_fd=fd)
                if len(os.fsencode(destination)) > 4095:
                    raise AccessError(
                        "Incomplete: link target exceeds the inspection limit."
                    )
                notes.append(f"Symbolic link: {name!a} → {destination!a}")
                searches.append(_Search(name, parent, info.st_uid))
                if destination.startswith("/"):
                    del directories[1:]
                _, fd, target = directories[-1]
                if destination.endswith("/") and not pending:
                    require_directory = True
                pending.extendleft(
                    reversed([part for part in destination.split("/") if part])
                )
                continue

            is_directory = stat.S_ISDIR(info.st_mode)
            if not is_directory and (pending or require_directory):
                raise AccessError(f"Incomplete: expected a directory at {name!a}.")
            if not (is_directory or stat.S_ISREG(info.st_mode)):
                raise AccessError("Only regular files and directories are supported.")
            target = _read_node(fd, info)
            if is_directory:
                directories.append((name, fd, target))

        if stat.S_ISDIR(target.info.st_mode):
            default_acl, note = _read_acl(fd, "default")
            if default_acl is not None:
                notes.append(
                    "The directory's default ACL applies to newly created children."
                )
            elif note:
                notes.append(f"Inheritance: {note}.")
    return target, searches, entry, tuple(notes)


def _search_permission(
    search: _Search, uid: int, gids: set[int]
) -> tuple[bool | None, str]:
    if search.link_owner is None:
        return search.node.permission(uid, gids, 1)
    info = search.node.info
    if (
        info.st_mode & stat.S_ISVTX
        and info.st_mode & stat.S_IWOTH
        and search.link_owner not in {uid, info.st_uid}
    ):
        try:
            with open("/proc/sys/fs/protected_symlinks", "rb") as source:
                setting = source.read(16).strip()
        except OSError:
            setting = b""
        if setting == b"1":
            return False, "protected_symlinks denies following this link"
        if setting != b"0":
            return None, "protected_symlinks setting is unavailable"
    return True, ""


def _mount_check(node: _Node, flag: int, reason: str) -> tuple[bool | None, str]:
    if node.mount_flags is None:
        return None, "mount flags are unavailable"
    if node.mount_flags & flag:
        return False, reason
    return True, ""


def _decision(operation: str, checks: list[tuple[bool | None, str]]) -> Decision:
    # A known blocker still denies the operation when another check is unknown.
    for verdict in (False, None):
        reasons = [reason for allowed, reason in checks if allowed is verdict]
        if reasons:
            return Decision(operation, verdict, "; ".join(reasons))
    return Decision(
        operation, True, "; ".join(reason for _, reason in checks if reason)
    )


def _evaluate(
    target: _Node,
    searches: list[_Search],
    entry: _Entry | None,
    uid: int,
    gids: set[int],
) -> tuple[Decision, ...]:
    traversal = []
    for search in searches:
        allowed, reason = _search_permission(search, uid, gids)
        kind = "search" if search.link_owner is None else "follow link"
        traversal.append(
            (
                allowed,
                f"{kind} at {search.path!a}: {reason}" if allowed is not True else "",
            )
        )

    def check(node: _Node, bit: int, label: str) -> tuple[bool | None, str]:
        allowed, reason = node.permission(uid, gids, bit)
        return allowed, f"{label}: {reason}"

    write_mount = _mount_check(target, os.ST_RDONLY, "read-only mount")
    if stat.S_ISDIR(target.info.st_mode):
        decisions = [
            _decision(
                "Traverse directory", [*traversal, check(target, 1, "directory search")]
            ),
            _decision("List names", [*traversal, check(target, 4, "directory read")]),
            _decision(
                "Create entry",
                [
                    *traversal,
                    check(target, 3, "directory write and search"),
                    write_mount,
                ],
            ),
        ]
    else:
        decisions = [
            _decision("Read file", [*traversal, check(target, 4, "file read")]),
            _decision(
                "Modify file",
                [
                    *traversal,
                    check(target, 2, "file write"),
                    write_mount,
                ],
            ),
            _decision(
                "Execute file",
                [
                    *traversal,
                    check(target, 1, "file execute"),
                    _mount_check(target, os.ST_NOEXEC, "noexec mount"),
                ],
            ),
        ]

    if entry is not None:
        count = entry.search_count
        parent = searches[count - 1].node
        sticky_allows = not parent.info.st_mode & stat.S_ISVTX or uid in {
            entry.owner,
            parent.info.st_uid,
        }
        operation = "Remove symbolic link" if entry.is_link else "Remove selected entry"
        decisions.append(
            _decision(
                operation,
                [
                    *traversal[: count - 1],
                    check(parent, 3, "parent directory write and search"),
                    _mount_check(parent, os.ST_RDONLY, "read-only parent mount"),
                    (
                        sticky_allows,
                        "" if sticky_allows else "sticky parent requires ownership",
                    ),
                ],
            )
        )
    return tuple(decisions)


def require_access_admin() -> None:
    if os.geteuid() != 0:
        raise AccessError("UserDock requires administrator privileges.")


def inspect_access_path(
    path: str,
) -> tuple[_Node, list[_Search], _Entry | None, tuple[str, ...]]:
    try:
        return _inspect(path)
    except OSError as error:
        reason = os.strerror(error.errno) if error.errno else "filesystem error"
        raise AccessError(f"Incomplete: unable to inspect path ({reason}).") from error


def account_gids(account: pwd.struct_passwd) -> set[int]:
    try:
        gids = set(os.getgrouplist(account.pw_name, account.pw_gid))
    except OSError as error:
        raise AccessError("Incomplete: supplementary group lookup failed.") from error
    gids.add(account.pw_gid)
    return gids


def lookup_access_account(username: str) -> pwd.struct_passwd:
    try:
        return pwd.getpwnam(username)
    except (KeyError, ValueError) as error:
        raise AccessError(f"Unknown user {username!a}.") from error
    except OSError as error:
        raise AccessError("User lookup is unavailable.") from error


def check_access(username: str, path: str) -> AccessReport:
    """Evaluate an NSS account using its UID and configured groups."""
    require_access_admin()
    account = lookup_access_account(username)
    gids = account_gids(account)
    target, searches, entry, notes = inspect_access_path(path)
    decisions = _evaluate(target, searches, entry, account.pw_uid, gids)
    return AccessReport(
        account.pw_name, account.pw_uid, tuple(sorted(gids)), path, decisions, notes
    )


def _referenced_uids(
    target: _Node, searches: list[_Search], entry: _Entry | None
) -> tuple[int, ...]:
    uids = [target.info.st_uid]
    nodes = [target]
    if entry is not None:
        parent = searches[entry.search_count - 1].node
        uids.extend((entry.owner, parent.info.st_uid))
        nodes.append(parent)
    for node in nodes:
        if node.acl is not None and not node.acl_note:
            uids.extend(uid for tag, uid in node.acl.entries if tag == USER)
    return tuple(dict.fromkeys(uids))


def _local_accounts() -> Generator[str, None, None]:
    # Bound local candidate collection independently of NSS enumeration. Account
    # records and supplementary memberships are still resolved through NSS.
    with open("/etc/passwd", "rb") as source:
        for raw in iter(lambda: source.readline(4097), b""):
            if len(raw) > 4096:
                raise AccessError(
                    "Local account enumeration stopped at an oversized record."
                )
            yield os.fsdecode(raw.partition(b":")[0])


def _resource_accounts(
    referenced: tuple[int, ...],
) -> tuple[list[tuple[pwd.struct_passwd, set[int]]], list[str], int]:
    accounts = {}
    problems = []
    failed = 0

    # Referenced UIDs come first, so a large local account list cannot mask them.
    try:
        with closing(_local_accounts()) as local:
            candidates = chain(referenced, local)
            for index, value in enumerate(
                islice(candidates, RESOURCE_ACCOUNT_LIMIT + 1)
            ):
                if index == RESOURCE_ACCOUNT_LIMIT:
                    problems.append(
                        f"Candidate limit reached ({RESOURCE_ACCOUNT_LIMIT})."
                    )
                    break
                try:
                    account = (
                        pwd.getpwuid(value)
                        if isinstance(value, int)
                        else pwd.getpwnam(value)
                    )
                except (KeyError, ValueError, OSError):
                    label = (
                        f"UID {value}"
                        if isinstance(value, int)
                        else f"account {value!a}"
                    )
                    problems.append(f"Could not resolve {label}.")
                    failed += 1
                    continue
                accounts[account.pw_name, account.pw_uid] = account
    except (OSError, AccessError):
        problems.append("Local account enumeration could not be completed.")

    evaluated = []
    for (name, uid), account in sorted(accounts.items()):
        label = f"{name!a} (UID {uid})"
        try:
            gids = account_gids(account)
        except AccessError:
            problems.append(f"{label}: supplementary group lookup failed.")
            failed += 1
            continue

        evaluated.append((account, gids))
    return evaluated, problems, failed


def resource_access(path: str) -> str:
    """Explain access to one resource for a bounded set of account candidates."""
    require_access_admin()
    target, searches, entry, notes = inspect_access_path(path)
    accounts, problems, failed = _resource_accounts(
        _referenced_uids(target, searches, entry)
    )
    rows = []
    no_access = 0
    for account, gids in accounts:
        uid = account.pw_uid
        label = f"{account.pw_name!a} (UID {uid})"
        decisions = _evaluate(target, searches, entry, uid, gids)
        relevant = [decision for decision in decisions if decision.allowed is not False]
        if relevant:
            rows.extend([f"\n{label}", *(f"  {decision}" for decision in relevant)])
        else:
            no_access += 1

    lines = [
        f"Resource access: {path!a}",
        ACCOUNT_COVERAGE,
        (
            f"Evaluated accounts: {len(accounts)}. "
            f"Denied for all checked operations: {no_access}. Failed lookups: {failed}."
        ),
        RUNTIME_SCOPE,
        *problems,
        *notes,
        *(rows or ["No evaluated account has an allowed or incomplete operation."]),
    ]
    return "\n".join(lines)


def _proposed_id(value: str | None, *, group: bool = False) -> int | None:
    if value is None:
        return None
    kind = "GID" if group else "UID"
    if re.fullmatch(r"[0-9]+", value):
        digits = value.lstrip("0") or "0"
        if len(digits) > 10 or int(digits) >= 0xFFFFFFFF:
            raise AccessError(f"Proposed {kind} is out of range.")
        return int(digits)
    if not group:
        return lookup_access_account(value).pw_uid
    try:
        return grp.getgrnam(value).gr_gid
    except (KeyError, ValueError) as error:
        raise AccessError(f"Unknown group {value!a}.") from error
    except OSError as error:
        raise AccessError("Group lookup is unavailable.") from error


def _project_node(
    node: _Node, uid: int | None, gid: int | None, mode: int | None
) -> _Node:
    fields = list(node.info)
    if uid is not None:
        fields[stat.ST_UID] = uid
    if gid is not None:
        fields[stat.ST_GID] = gid
    acl = node.acl
    if mode is not None:
        fields[stat.ST_MODE] = stat.S_IFMT(node.info.st_mode) | mode
        if acl is not None:
            acl = acl.with_mode(mode)
    return replace(node, info=os.stat_result(fields), acl=acl)


def _describe_impact(before: Decision, after: Decision) -> str | None:
    if before.allowed is None or after.allowed is None:
        outcome = "Uncertain"
    elif before.allowed == after.allowed:
        return None
    else:
        outcome = "Gains" if after.allowed else "Loses"
    status = {True: "allowed", False: "denied", None: "incomplete"}
    return (
        f"{outcome} {before.operation.lower()}: "
        f"{status[before.allowed]} ({before.reason}) → "
        f"{status[after.allowed]} ({after.reason})"
    )


def simulate_access(
    path: str,
    *,
    owner: str | None = None,
    group: str | None = None,
    mode: str | None = None,
) -> str:
    """Compare a hypothetical change on one captured resource with current access."""
    require_access_admin()
    if owner is None and group is None and mode is None:
        raise AccessError("Specify an owner, group, or mode to simulate.")
    if mode is not None and not re.fullmatch(r"[0-7]{3,4}", mode):
        raise AccessError(
            "Enter an octal mode with three or four digits, for example 0640."
        )
    new_uid = _proposed_id(owner)
    new_gid = _proposed_id(group, group=True)
    new_mode = int(mode, 8) if mode is not None else None
    target, searches, entry, notes = inspect_access_path(path)
    projected = _project_node(target, new_uid, new_gid, new_mode)
    inode = (target.info.st_dev, target.info.st_ino)
    future_searches = [
        replace(search, node=_project_node(search.node, new_uid, new_gid, new_mode))
        if (search.node.info.st_dev, search.node.info.st_ino) == inode
        else search
        for search in searches
    ]
    future_entry = (
        replace(entry, owner=projected.info.st_uid)
        if entry is not None and not entry.is_link
        else entry
    )

    # Prioritize both the original and proposed owner before local enumeration.
    referenced = tuple(
        dict.fromkeys(
            (
                target.info.st_uid,
                projected.info.st_uid,
                *_referenced_uids(target, searches, entry),
            )
        )
    )
    accounts, problems, failed = _resource_accounts(referenced)
    rows = []
    for account, gids in accounts:
        uid = account.pw_uid
        before = _evaluate(target, searches, entry, uid, gids)
        after = _evaluate(projected, future_searches, future_entry, uid, gids)
        changes = [
            change
            for old, new in zip(before, after, strict=True)
            if (change := _describe_impact(old, new)) is not None
        ]
        if changes:
            rows.extend(
                [
                    f"\n{account.pw_name!a} (UID {uid})",
                    *(f"  {line}" for line in changes),
                ]
            )

    current, future = target.info, projected.info
    return "\n".join(
        [
            f"Simulated access changes: {path!a}",
            (
                f"UID {current.st_uid} → {future.st_uid}, GID {current.st_gid} → {future.st_gid}, "
                f"mode {stat.S_IMODE(current.st_mode):04o} → {stat.S_IMODE(future.st_mode):04o}."
            ),
            ACCOUNT_COVERAGE,
            f"Evaluated accounts: {len(accounts)}. Failed lookups: {failed}.",
            RUNTIME_SCOPE,
            *problems,
            *notes,
            *(rows or ["No access changes found for the evaluated accounts."]),
        ]
    )
