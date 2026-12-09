# UserDock

UserDock is a keyboard-first terminal interface and CLI for managing local
Linux users, groups, and optional Samba access. It is designed for fast
operation and conservative handling of privileged access.

The 1.2 release is built on Ubuntu 22.04 LTS and targets Jammy and newer
Debian-compatible systems on x86-64.
The account core also detects Fedora/RHEL, Arch, SUSE, Alpine, and NixOS
families, but these platforms are not advertised as verified until their test
matrices and native packages are complete.

## Features

- Create, edit, lock, unlock, and delete local users
- Set passwords securely and require a password change at the next login
- Select login shells or disable interactive login with `nologin`
- Assign supplementary groups while creating or editing users
- Rename users while safely moving conventional home directories
- Create, rename, manage membership in, and delete user groups
- Optionally create and manage Samba logins alongside Linux users
- Create private, group, and public Samba shares when Samba is installed
- Apply collaborative permissions so members of a group share can edit files
  created by other group members
- Protect privileged access groups and hide internal system groups by default
- Preserve hidden group membership during user edits
- Guard removal of home directories and validate all account names
- Navigate with arrow keys in small terminal windows
- Inspect the host through script-friendly CLI commands

## Administrator access

UserDock intentionally requires effective root privileges for every run. It is
never installed setuid. Start it with:

```bash
sudo userdock
```

## Install on Debian or Ubuntu

Download `userdock_1.2.0_amd64.deb` from the GitHub release, then install it
with APT:

```bash
sudo rm -f /usr/local/bin/userdock  # only when replacing the old standalone install
sudo apt install ./userdock_1.2.0_amd64.deb
sudo userdock
```

APT registers the package and can later remove it with
`sudo apt remove userdock`. UserDock still requires administrator privileges
when it runs. The first command removes only the older manually installed
standalone copy; omit it on a new installation.

## Install the standalone Linux release

Download `userdock-linux-x86_64` from the GitHub release, then install it for
root-only execution:

```bash
sudo install -o root -g root -m 0750 userdock-linux-x86_64 /usr/local/bin/userdock
sudo userdock
```

The standalone x86-64 binary contains its Python runtime and dependencies.

## Optional Samba administration

UserDock manages Samba shares and logins directly through the host's Samba tools.
Install Samba to enable this feature. Live share changes use `testparm` and an
active Samba service that supports reload through systemd. UserDock validates
changes, backs up `smb.conf` in its sibling `backups` directory, and restores
and reloads the previous configuration when a change fails.

Set `USERDOCK_SAMBA_CONFIG` to select a custom `smb.conf`. The earlier
`SAMBACTL_CONFIG` variable remains a fallback for existing installations.
Use the configuration served by the active Samba service.
The bundled configuration code carries its original
[MIT notice](src/userdock/_samba_admin/LICENSE).

## Keyboard controls

- `↑` / `↓`: move through records and form choices
- `←` / `→`: change the main section
- `n`: create a user or group
- `e`: edit the selected user or group
- `Enter`: manage membership in the selected group
- `Space`: toggle a selection or group membership
- `l`: lock or unlock the selected user
- `p`: set or change the selected user's password
- `a`: check access for the selected user
- `i`: inspect privileged access for the selected user
- `v`: report access to one path
- `m`: simulate access changes for one path
- `u`: audit access metadata for one path
- `d` (or `Delete`): delete the selected editable record
- `s`: show or hide internal system entries
- `r`: refresh account data
- `q`: quit

## CLI

```bash
sudo userdock system doctor
sudo userdock users list
sudo userdock users show USERNAME
sudo userdock groups list
sudo userdock access USER /absolute/path
sudo userdock resource-access /absolute/path
sudo userdock privileged-access USER
sudo userdock simulate-access /absolute/path --owner USER --group GROUP --mode 0640
sudo userdock audit-access /absolute/path
```

### Check access

Run `sudo userdock access USER /absolute/path`, or select a user in the Users tab
and press `a` to enter a path. Press `s` to show system accounts in the TUI.
The check uses the account's UID and system-resolved groups. It reads metadata
for one existing file or directory and its ancestors.

The report evaluates mode bits and POSIX access ACLs, including named users,
matching groups, and the ACL mask. It checks directory search permissions and
mount restrictions for writes and file execution. A directory's default ACL
is reported as inheritance information for new children.

Ordinary symbolic links are resolved using relative or absolute targets. The
report shows which links were followed. For a path ending in a link without a
trailing slash, removal uses the link's ownership and its parent directory's
permissions and sticky bit. Read, write, and execution decisions use the
resolved target. Broken links, loops, unsupported system links such as procfs
magic links, and missing permission evidence can give incomplete results.

Enter an absolute path with up to 64 components and no `..` components. Relative
link targets can contain `..`. Resolution follows at most 40 links with a bounded
number of component checks.

Runtime access can also depend on process credentials, capabilities, SELinux,
AppArmor, and filesystem policy. Directory removal can additionally depend on
whether the directory is empty or is a mount point.

### Resource access

Run `sudo userdock resource-access /absolute/path`, or press `v` in the TUI
and enter a path. Use the arrow keys to scroll the report. The report lists
each evaluated account with an allowed or incomplete operation and explains
the decision. Accounts denied every checked operation are counted in the summary.

UserDock inspects the path once and considers up to 128 candidates. It first
looks up referenced owners and named user ACL entries for the target and the
directory used for removal, then reads account names from `/etc/passwd`.
Account and group lookups use the system's name service (NSS).
The report marks coverage as incomplete because other identities, such as
directory-service users with access through a group, can be absent.
It also shows when candidate limits or failed lookups reduce coverage.

### Privileged access

Run `sudo userdock privileged-access USER`, or select an account in the Users tab
and press `i`. Press `s` to show system accounts. The report shows:

- The native sudo policy listing for the account on the current host, including
  command restrictions and run-as identities supplied by policy. UserDock uses
  `sudo -n -N -l` for listing only, with password prompts and credential-cache
  updates disabled. The installed sudo must support `-N`. Host audit logging
  can still record a listing.
- Membership in known administrative groups, with primary and supplementary
  membership identified. Effective access depends on the local policy and
  service configuration.
- Loaded systemd system services whose configured user matches the account by
  name or UID, including services with the default root identity when checking
  UID 0. This is a view of loaded unit configuration. Offline units, per-user
  managers, and live process credentials are outside its scope.

Native queries run on demand with a three-second timeout and a 64 KiB output
limit each. Unavailable tools or incomplete results appear in the report.

### Simulate access changes

Run `sudo userdock simulate-access /absolute/path` with at least one of
`--owner USER_OR_UID`, `--group GROUP_OR_GID`, or `--mode OCTAL`. In the TUI,
press `m`, enter the path, fill in the proposed fields and select **Simulate**.
Blank fields keep their current values. An octal mode has three or four digits.
Names are resolved through NSS.

The report shows which evaluated accounts gain or lose individual operations
and explains the before-and-after decisions. Incomplete decisions are reported
as uncertain. It uses the resource report's 128-candidate limit and includes
both the current and proposed owner among the first candidates.

The proposal is calculated in memory for one resolved target. For a final
symbolic link, the proposal applies to the target and the removal check still
uses the link entry. A mode change updates the access ACL's mode-linked entries
in the simulation, including the mask when present. The report estimates POSIX
access. It does not predict whether a real change would succeed or model
privilege transitions, changes to children, or default ACL inheritance.

### Audit access

Run `sudo userdock audit-access /absolute/path`, or press `u` in the TUI
and enter a path. The audit reads metadata for one resolved file or directory
using the same path handling as the access check. Inspection is limited to the
target and its path components.

Findings explain world-writable mode, unresolved owner or group IDs, and
setuid/setgid bits. The report accounts for sticky directories, read-only mounts,
and execution restrictions where relevant. A setgid directory is reported as
group inheritance. Failed identity or metadata lookups are shown as incomplete.
Use the findings to check whether the configured sharing or execution behavior
is expected for that resource.

## Development

UserDock requires Python 3.10 or newer.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[dev]'
ruff check .
pytest
```

### Optional Samba integration test

On x86-64 Linux with a working Docker daemon, run:

```bash
./scripts/test-samba-systemd.sh
```

The first run builds a local test image using Docker Hub and Debian package
mirrors. Allow several GB of Docker storage and about 2 GB of available memory.
Later runs can reuse the image layers. The test needs neither KVM nor a Samba
installation on the host.

The runner copies the current UserDock source into a disposable Debian VM
with networking disabled. The VM starts systemd as PID 1 and uses the
packaged `smbd.service` and real `systemctl`. The test checks service detection
and share visibility after reload with `smbclient`. A guest-only systemd
drop-in then fails the reload for a proposed configuration. The test checks
the failed and successful reloads in the journal, byte-for-byte restoration of
the configuration, and visibility of the restored share.

The command prints the result and exits nonzero on failure. It removes the
runner container and VM disk at exit. Docker keeps the test image for reuse.
The regular `pytest` suite runs independently of this test.

#### Run from GitHub

Once the workflow is on the repository's default branch, open **Actions** and
select **Samba integration test**. Click **Run workflow**, choose the branch to
test, then click **Run workflow** again. Open the resulting run to see the Samba
and systemd test output. Starting the workflow requires write access to the
repository. [GitHub Actions manual runs](https://docs.github.com/en/actions/how-tos/manage-workflow-runs/manually-run-a-workflow)

### Optional Linux package integration tests

On x86-64 Linux with Docker and `curl`, run:

```bash
./scripts/test-linux-packages.sh jammy
./scripts/test-linux-packages.sh noble
./scripts/test-linux-packages.sh resolute
./scripts/test-linux-packages.sh bookworm
./scripts/test-linux-packages.sh trixie
```

Use `jammy` for Ubuntu 22.04 LTS, `noble` for Ubuntu 24.04 LTS, and `resolute`
for Ubuntu 26.04 LTS. Use `bookworm` for Debian 12 and `trixie` for Debian 13.
The earlier `test-ubuntu-packages.sh` and `test-jammy-packages.sh` commands
still work.

The script downloads the published AMD64 packages for UserDock 1.1.2 and
1.2.0 and checks their pinned SHA-256 sums. Each scenario boots from a fresh
VM disk for the selected distribution. The guest runs real systemd and Samba,
with SMB available on loopback. Allow several GB of Docker disk space and about 2 GB of
available memory. The downloads and image build require network access.

- The clean-install test installs 1.2.0 with APT and checks the CLI, TUI, and
  installed man page.
- The upgrade test installs 1.1.2, creates two Samba shares and an active and
  a disabled account, and verifies them over SMB. After upgrading to 1.2.0,
  it compares the Samba configuration, account records, file contents,
  ownership, and permissions, then repeats the SMB and UserDock checks.

The script prints the result of both scenarios and exits nonzero if either
fails. The test container and VM disk are removed when the run ends.

#### Run the Linux package tests from GitHub

Once the workflow is on the default branch, open **Actions → Linux package
integration test → Run workflow**. Choose the branch that contains the test
recipe and start the run. The workflow runs separate jobs for Jammy, Noble,
Resolute, Bookworm, and Trixie. Each job runs both scenarios using the published
packages.
The regular push and pull request CI runs independently.

## Project layout

```text
src/userdock/   Application package
tests/          Automated tests
docs/           Requirements and design notes
scripts/        Release build and installation helpers
```

Security issues should be reported privately as described in `SECURITY.md`.
