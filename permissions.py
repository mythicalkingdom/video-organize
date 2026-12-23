#!/usr/bin/env python3
"""Find files and folders that Jellyfin's user cannot get at. Changes nothing.

Run it on the computer that runs Jellyfin: a network share does not show the
server's real owners and permissions. It needs no other file of this program,
so it can be copied to a server without a desktop and run there:

    sudo python3 permissions.py /srv/media/movies /srv/media/tv
"""

import argparse
import os
import shlex
import stat
import struct
import sys
from dataclasses import dataclass

try:
    import grp
    import pwd
except ImportError:             # Windows
    pwd = grp = None

SUPPORTED = pwd is not None
R, W, X = 4, 2, 1
NETWORK = {"cifs", "smb3", "smbfs", "nfs", "nfs4", "fuse.sshfs", "afpfs"}
# POSIX access lists, as Linux keeps them in an extended attribute
USER_OBJ, USER, GROUP_OBJ, GROUP, MASK, OTHER = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20


@dataclass
class Account:
    name: str
    uid: int
    groups: set


@dataclass
class Problem:
    path: str
    folder: bool
    owner: str
    group: str
    mode: str
    text: str
    need: int = 0           # permission bits that are missing
    above: bool = False     # a folder leading to the video folders


def account(user):
    """The account for a user name or number; None when there is no such user."""
    try:
        entry = pwd.getpwnam(user)
    except KeyError:
        if not user.isdigit():
            return None
        try:
            entry = pwd.getpwuid(int(user))
        except KeyError:        # a container's user need not be known here
            return Account(user, int(user), {int(user)})
    return Account(entry.pw_name, entry.pw_uid, set(os.getgrouplist(entry.pw_name, entry.pw_gid)))


def read_acl(path):
    """[(tag, permissions, id)] when the file has an access list, else None."""
    try:
        data = os.getxattr(path, "system.posix_acl_access")
    except (OSError, AttributeError):
        return None
    return [struct.unpack_from("<HHI", data, at) for at in range(4, len(data) - 7, 8)]


def granted(info, acl, who, want):
    """Whether this account has all the wanted bits, the way Linux decides it."""
    if who.uid == 0:
        return True
    if info.st_uid == who.uid:
        return (info.st_mode >> 6) & want == want
    if acl:
        mask = next((p for tag, p, _ in acl if tag == MASK), 7)
        for tag, perms, number in acl:
            if tag == USER and number == who.uid:
                return perms & mask & want == want
        groups = [perms for tag, perms, number in acl
                  if (tag == GROUP_OBJ and info.st_gid in who.groups) or (tag == GROUP and number in who.groups)]
        if groups:
            return any(perms & mask & want == want for perms in groups)
        return next((p for tag, p, _ in acl if tag == OTHER), 0) & want == want
    shift = 3 if info.st_gid in who.groups else 0
    return (info.st_mode >> shift) & want == want


def _name(lookup, number):
    try:
        return lookup(number)[0]
    except KeyError:
        return str(number)


def _problem(path, info, text, need=0, above=False):
    return Problem(path, stat.S_ISDIR(info.st_mode), _name(pwd.getpwuid, info.st_uid),
                   _name(grp.getgrgid, info.st_gid), stat.filemode(info.st_mode), text, need, above)


def lacking(path, info, who, want):
    """The wanted bits this account does not have."""
    acl = read_acl(path)
    return sum(bit for bit in (R, W, X) if want & bit and not granted(info, acl, who, bit))


def describe(need, folder):
    words = {R: "list" if folder else "read", W: "write in" if folder else "change", X: "open"}
    return "cannot " + ", ".join(words[bit] for bit in (X, R, W) if need & bit)


def check(roots, who, write=False, progress=lambda text: None):
    """Problems under the video folders. Nothing inside a folder that is closed is listed."""
    problems, seen, count = [], set(), 0

    def look(path, above=False):
        """Check one entry; True when its contents are worth checking."""
        try:
            info = os.stat(path)
        except FileNotFoundError:
            if os.path.islink(path):
                info = os.lstat(path)
                problems.append(_problem(path, info, "link to something that is not there"))
            return False
        except OSError as error:
            problems.append(Problem(path, False, "?", "?", "?", f"could not check: {error.strerror}; try sudo"))
            return False
        folder = stat.S_ISDIR(info.st_mode)
        if above:
            want = X
        elif folder:
            want = R | X | (W if write else 0)
        else:       # Jellyfin rewrites NFO files; videos it only reads
            want = R | (W if write and path.lower().endswith(".nfo") else 0)
        need = lacking(path, info, who, want)
        if need:
            problems.append(_problem(path, info, describe(need, folder), need, above))
        if not folder or need & (R | X):
            return False
        key = (info.st_dev, info.st_ino)
        if key in seen:             # a link back to a folder already checked
            return False
        seen.add(key)
        return True

    closed = []
    for root in roots:
        root = os.path.abspath(root)
        parent, above = os.path.dirname(root), []
        while parent not in above:
            above.append(parent)
            parent = os.path.dirname(parent)
        for folder in reversed(above):
            if folder not in closed:
                before = len(problems)
                look(folder, above=True)
                if len(problems) > before:
                    closed.append(folder)
        if not os.path.isdir(root):
            problems.append(Problem(root, True, "?", "?", "?", "folder not found; try sudo"))
            continue
        pending = [root]
        while pending:
            path = pending.pop()
            if not look(path):
                continue
            try:
                with os.scandir(path) as entries:
                    for entry in entries:
                        count += 1
                        if count % 2000 == 0:
                            progress(f"Checking permissions: {count} ...")
                        if entry.is_dir():
                            pending.append(entry.path)
                        else:
                            look(entry.path)
            except OSError as error:
                problems.append(Problem(path, True, "?", "?", "?",
                                        f"you cannot list this folder ({error.strerror}); run with sudo"))
    return sorted(problems, key=lambda p: p.path)


def suggestions(problems, roots, who, write=False):
    """Commands that would give the account access. They are only shown, never run."""
    user = who.name
    lines = [f"sudo setfacl -m u:{user}:x {shlex.quote(p.path)}" for p in problems if p.above and p.need]
    rights = "rwX" if write else "rX"
    for root in roots:
        root = os.path.abspath(root)
        if any(p.need and not p.above and (p.path == root or p.path.startswith(os.path.join(root, "")))
               for p in problems):
            lines.append(f"sudo setfacl -R -m u:{user}:{rights} {shlex.quote(root)}")
            lines.append(f"sudo setfacl -R -d -m u:{user}:{rights} {shlex.quote(root)}")
    return lines


def network_mounts(roots, table="/proc/mounts"):
    """Those of the folders that are on a network share."""
    try:
        with open(table, encoding="utf-8", errors="replace") as f:
            mounts = [(line.split()[1].replace("\\040", " "), line.split()[2]) for line in f]
    except OSError:
        return []
    found = []
    for root in roots:
        path = os.path.abspath(root)
        best = max((m for m in mounts if path == m[0] or path.startswith(os.path.join(m[0], ""))),
                   key=lambda m: len(m[0]), default=None)
        if best and best[1] in NETWORK:
            found.append(root)
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="List what Jellyfin's user cannot get at in the video folders. Changes nothing.")
    parser.add_argument("folders", nargs="+", help="video folders")
    parser.add_argument("--user", default="jellyfin", help="the user Jellyfin runs as (default: jellyfin)")
    parser.add_argument("--write", action="store_true",
                        help="also require writing, for NFO files and deleting from Jellyfin")
    args = parser.parse_args(argv)
    if not SUPPORTED:
        parser.error("this check works on Linux and macOS only")
    who = account(args.user)
    if who is None:
        parser.error(f"there is no user '{args.user}' here; give --user")
    for root in network_mounts(args.folders):
        print(f"Warning: {root} is a network share. Run this on the server instead.", file=sys.stderr)
    problems = check(args.folders, who, args.write,
                     lambda text: print(text, file=sys.stderr))
    if not problems:
        print(f"'{who.name}' can get at everything.")
        return 0
    for p in problems:
        print(f"{p.mode} {p.owner}:{p.group}  {p.text}  {p.path}")
    print(f"\n{len(problems)} problem(s) for '{who.name}'.")
    commands = suggestions(problems, args.folders, who, args.write)
    if commands:
        print("Commands that would fix this (needs the acl package; check them before running):")
        print("\n".join("  " + line for line in commands))
    return 1


if __name__ == "__main__":
    sys.exit(main())
