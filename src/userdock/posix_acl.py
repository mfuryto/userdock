"""Linux POSIX ACL xattr decoding and permission checks."""

from dataclasses import dataclass
from struct import iter_unpack, unpack_from

OWNER, USER, OWNING_GROUP, GROUP, MASK, OTHER = 1, 2, 4, 8, 16, 32
UNDEFINED_ID = 0xFFFFFFFF


@dataclass(frozen=True)
class PosixACL:
    entries: dict[tuple[int, int], int]

    @classmethod
    def decode(cls, value: bytes) -> "PosixACL":
        if len(value) < 4 or (len(value) - 4) % 8 or unpack_from("<I", value)[0] != 2:
            raise ValueError("invalid POSIX ACL header")

        entries = {}
        for tag, permissions, identifier in iter_unpack("<HHI", memoryview(value)[4:]):
            key = (tag, identifier)
            if (
                tag not in {OWNER, USER, OWNING_GROUP, GROUP, MASK, OTHER}
                or permissions > 7
                or key in entries
                or (identifier != UNDEFINED_ID) != (tag in {USER, GROUP})
            ):
                raise ValueError("invalid POSIX ACL entry")
            entries[key] = permissions

        required = {(tag, UNDEFINED_ID) for tag in (OWNER, OWNING_GROUP, OTHER)}
        if not required <= entries.keys() or (
            any(tag in {USER, GROUP} for tag, _ in entries)
            and (MASK, UNDEFINED_ID) not in entries
        ):
            raise ValueError("incomplete POSIX ACL")
        return cls(entries)

    def mode_bits(self) -> int:
        owner = self.entries[OWNER, UNDEFINED_ID]
        group = self.entries.get(
            (MASK, UNDEFINED_ID), self.entries[OWNING_GROUP, UNDEFINED_ID]
        )
        other = self.entries[OTHER, UNDEFINED_ID]
        return (owner << 6) | (group << 3) | other

    def with_mode(self, mode: int) -> "PosixACL":
        """Apply the access ACL changes associated with chmod."""
        entries = self.entries.copy()
        group_class = MASK if (MASK, UNDEFINED_ID) in entries else OWNING_GROUP
        entries[OWNER, UNDEFINED_ID] = (mode >> 6) & 7
        entries[group_class, UNDEFINED_ID] = (mode >> 3) & 7
        entries[OTHER, UNDEFINED_ID] = mode & 7
        return PosixACL(entries)

    def permission(
        self, uid: int, gids: set[int], owner: int, group: int, requested: int
    ) -> tuple[bool, str]:
        mask = self.entries.get((MASK, UNDEFINED_ID), 7)
        if uid == owner:
            candidates = [self.entries[OWNER, UNDEFINED_ID]]
            source = "ACL owner"
        elif (USER, uid) in self.entries:
            candidates = [self.entries[USER, uid] & mask]
            source = f"ACL user UID {uid} with mask {mask:o}"
        else:
            matches = [
                (gid, bits & mask)
                for (tag, gid), bits in self.entries.items()
                if tag == GROUP and gid in gids
            ]
            if group in gids:
                matches.append((group, self.entries[OWNING_GROUP, UNDEFINED_ID] & mask))
            if matches:
                candidates = [bits for _, bits in matches]
                names = ", ".join(
                    str(gid) for gid in sorted({gid for gid, _ in matches})
                )
                source = f"ACL groups (GIDs {names}) with mask {mask:o}"
            else:
                candidates = [self.entries[OTHER, UNDEFINED_ID]]
                source = "ACL other"

        # Linux requires one matching group entry to satisfy the whole request.
        allowed = any(bits & requested == requested for bits in candidates)
        return allowed, f"{source} {'allows' if allowed else 'denies'}"
