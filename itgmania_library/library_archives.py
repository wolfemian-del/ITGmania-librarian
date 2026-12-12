"""Packages archive listings (Proposal 0033).

Tk-free seam for the game's Packages archives: the engine mounts
every ``*.zip``/``*.smzip`` under the virtual ``Packages/`` folder
at the virtual root, so archive contents list as if unpacked there
(StepMania.cpp:686-712, 837). This module finds those archives,
reads each one's central-directory index (never entry bytes), and
answers merged listings at a virtual directory. Its first consumer
is the explicit-banner step in ``library_packs`` (issue #343); the
contract is shaped for full ZIP-pack modeling (issue #348) to reuse
without change: per name, ``sources`` carries the file records in
engine mount-priority order, highest first, and each
``ArchiveEntry`` names its archive, normalized inner path, and raw
central-directory record ordinal.

This is a filesystem approximation, not full VFS equivalence.
Accepted divergences, documented rather than erased by hand-parsing
the central directory: ZIP64-required archives and end records
outside the engine's final-32-KiB search window list in full here
though the game lists a prefix or nothing; a partially corrupt
archive is absence here though the game keeps the entries read
before the error; entry names are normalized (backslashes to
slashes, leading slash and ``./`` dropped, ``..`` escapes skipped)
where the engine does not normalize; an archive exposed by another
archive's ``Packages/`` subtree is not discovered (the engine's
walk operates on the virtual tree); and a flag-less entry name
whose cp437 bytes are also valid UTF-8 reads as the UTF-8 reading
(see ``_decode_name``). Links are followed — the Packages folder
itself always, links below it too — with a resolved-path cycle
guard.

Tests: tests/test_library_archives.py.
"""

import dataclasses
import os
import zipfile
from pathlib import Path

__all__ = [
    "ArchiveEntry",
    "ArchiveName",
    "PackageArchives",
    "find_package_archives",
    "read_archive_index",
]

_ARCHIVE_SUFFIXES = (".zip", ".smzip")
_USABLE_METHODS = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)


@dataclasses.dataclass(frozen=True)
class ArchiveEntry:
    """One usable file record inside a Packages archive.

    archive: the archive file's path
    name:    the normalized inner path, POSIX separators, relative
             to the virtual root (``Songs/Alpha/Pack.ini``)
    record:  the raw central-directory index, counting every
             record including skipped ones — with ``archive`` and
             ``name`` it identifies exactly the record a plain
             open reaches (within one archive the last same-named
             record's data wins, first spelling kept).
    """
    archive: Path
    name: str
    record: int


@dataclasses.dataclass(frozen=True)
class ArchiveName:
    """One name in a merged archive listing at a virtual directory.

    name:    the leaf name (first spelling in mount-priority order)
    is_dir:  the engine's path-type answer: the type contributed
             by the highest-priority archive that has this leaf,
             a synthesized directory counting as having it as a
             directory (RageFileManager::GetFileType stops at the
             first mount with the path). ``is_dir`` true with a
             non-empty ``sources`` is a defined state.
    sources: the file records for this name in mount-priority
             order, highest first; empty for a pure directory.
             Opens fall through drivers in priority order, so an
             open consumer takes ``sources[0]`` even when
             ``is_dir`` is true; a type-gated consumer refuses.
    """
    name: str
    is_dir: bool
    sources: tuple = ()


def _decode_name(info):
    """An entry's name, recovering flag-less UTF-8 names.

    ``zipfile`` decodes names carrying UTF-8 flag bit 11 correctly;
    those are left alone (the recovery can corrupt a flagged name
    whose characters all exist in cp437 and whose cp437 bytes form
    valid UTF-8). A flag-less name decodes as cp437, so a name
    stored as UTF-8 bytes without the flag is recovered by
    re-encoding cp437 and decoding UTF-8, falling back to the
    cp437 reading when that fails. The engine stores name bytes
    raw and treats them as UTF-8, so the recovery matches the
    game's view; the cost is against archiver intent for a
    legitimate cp437 name whose bytes are also valid UTF-8.
    """
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        return name.encode("cp437").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def _normalized_parts(name):
    """(parts, is_directory_touch) for an entry name, or None.

    Backslashes become slashes; empty and ``.`` components drop
    out (a leading slash or ``./`` with them). A ``..`` component
    escapes the virtual root and the entry is skipped whole, as
    is a name that normalizes to nothing. A trailing slash marks
    a directory touch: the engine takes such a record as a
    directory even without the directory bit
    (RageUtil_FileDB.cpp:415-420).
    """
    text = name.replace("\\", "/")
    parts = []
    for part in text.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            return None
        parts.append(part)
    if not parts:
        return None
    return parts, text.endswith("/")


class _ArchiveIndex:
    """One archive's listing state, built from its central directory.

    ``entries`` is the collapsed usable file entries.
    ``children`` maps a parent path key (lower-cased components)
    to leaf contributions: leaf key to [spelling, is_dir, source],
    where ``is_dir`` follows the last record touching the leaf
    (as the file itself, a directory touch, or an ancestor of a
    deeper entry) and ``source`` is the last usable file record
    for it, kept even when a later touch makes it a directory.
    """

    def __init__(self, archive):
        self.archive = archive
        self.entries = []
        self.children = {}
        self._entry_by_key = {}
        self._entry_position = {}

    def _touch(self, parts, is_dir):
        parent_key = tuple(part.lower() for part in parts[:-1])
        leaf_key = parts[-1].lower()
        leaves = self.children.setdefault(parent_key, {})
        leaf = leaves.get(leaf_key)
        if leaf is None:
            leaf = [parts[-1], is_dir, None]
            leaves[leaf_key] = leaf
        else:
            leaf[1] = is_dir
        return leaf

    def add(self, parts, is_directory_touch, record):
        for depth in range(1, len(parts)):
            self._touch(parts[:depth], True)
        leaf = self._touch(parts, is_directory_touch)
        if is_directory_touch:
            return
        key = tuple(part.lower() for part in parts)
        entry = self._entry_by_key.get(key)
        if entry is None:
            entry = ArchiveEntry(self.archive, "/".join(parts), record)
            self._entry_by_key[key] = entry
            self._entry_position[key] = len(self.entries)
            self.entries.append(entry)
        else:
            # First spelling kept, last record's identity kept.
            entry = dataclasses.replace(entry, record=record)
            self._entry_by_key[key] = entry
            self.entries[self._entry_position[key]] = entry
        leaf[2] = entry


def _read_archive_index(archive):
    """An archive's _ArchiveIndex, or None when unreadable.

    Filtering happens before duplicate collapse, as in the engine:
    encrypted entries, compression methods other than stored or
    deflated, and directory-bit entries (``external_attr & 0x10``,
    the engine's own test) are skipped and never touch the index,
    so a later duplicate that is skipped cannot win.
    """
    archive = Path(archive)
    index = _ArchiveIndex(archive)
    try:
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
    except (OSError, zipfile.BadZipFile, RuntimeError, ValueError):
        return None
    for record, info in enumerate(infos):
        if info.flag_bits & 0x1:
            continue
        if info.compress_type not in _USABLE_METHODS:
            continue
        if info.external_attr & 0x10:
            continue
        normalized = _normalized_parts(_decode_name(info))
        if normalized is None:
            continue
        parts, is_directory_touch = normalized
        index.add(parts, is_directory_touch, record)
    return index


def read_archive_index(archive):
    """The usable file entries of an archive, or None.

    Central-directory only: no decompression, no entry bytes.
    A corrupt, truncated, or missing archive is absence (None),
    never an exception.
    """
    index = _read_archive_index(archive)
    if index is None:
        return None
    return tuple(index.entries)


def _walk_packages_dir(root):
    """(archives, directories, files) under one Packages dir.

    ``archives`` is (relative parts, path) per archive file;
    ``directories`` and ``files`` are the relative parts of
    every directory and file below the root, which the overlay
    needs for its path-type decision. Recursive; a directory
    named ``something.zip`` is walked into, not collected (the
    engine's IsAFile check).
    Links are followed — the root itself always — with a
    cycle-only guard: a directory is skipped only when its
    resolved path is already on the current descent chain, so
    two links to one folder both list under their own names, as
    they do in the game's merged listing. Unreadable
    directories are skipped. Entries are visited in
    case-insensitive name order so discovery is deterministic.
    """
    found = []
    directories = []
    files = []
    stack = [(Path(root), (), ())]
    while stack:
        directory, parts, ancestors = stack.pop()
        try:
            resolved = directory.resolve()
        except OSError:
            continue
        if resolved in ancestors:
            continue
        ancestors = ancestors + (resolved,)
        try:
            with os.scandir(directory) as scan:
                entries = sorted(
                    scan, key=lambda e: (e.name.lower(), e.name))
        except OSError:
            continue
        subdirs = []
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=True):
                    child = parts + (entry.name,)
                    directories.append(child)
                    subdirs.append((Path(entry.path), child,
                                    ancestors))
                elif entry.is_file(follow_symlinks=True):
                    child = parts + (entry.name,)
                    files.append(child)
                    if entry.name.lower().endswith(
                            _ARCHIVE_SUFFIXES):
                        found.append((child, Path(entry.path)))
            except OSError:
                continue
        # Push reversed so the stack pops subdirectories in the
        # sorted order they were found.
        stack.extend(reversed(subdirs))
    return found, directories, files


class _VirtualNode:
    """One folder of the merged virtual Packages tree."""

    def __init__(self):
        self.archives = []  # (leaf name, path)
        self.children = {}  # lower-cased folder name -> _VirtualNode


def _mount_sequence(node):
    """Archives under a virtual folder in engine mount order.

    Per directory the merged ``*.zip`` names (case-insensitive
    sort) then the merged ``*.smzip`` names, then subfolders
    popped last-first — the stack walk of StepMania.cpp:686-712,
    a depth-first descent through subfolders in reverse order.
    """
    sequence = []
    for suffix in _ARCHIVE_SUFFIXES:
        named = [(name, path) for name, path in node.archives
                 if name.lower().endswith(suffix)]
        named.sort(key=lambda item: (item[0].lower(), item[0]))
        sequence.extend(path for _name, path in named)
    for key in sorted(node.children, reverse=True):
        sequence.extend(_mount_sequence(node.children[key]))
    return sequence


def find_package_archives(packages_dirs):
    """Archive files under the Packages dirs, highest priority first.

    Discovery is an overlay of the virtual ``Packages/`` tree, as
    the engine enumerates it: archives de-duplicate by relative
    path within Packages (case-insensitively, per component, at
    every nesting level), keeping the copy from the
    highest-priority Packages directory — ``packages_dirs`` is
    already in mount-priority order — while differently-named
    archives in the same virtual folder from different roots all
    mount. The overlay is a path-type decision, not only a
    same-file one: the engine lists the merged ``*.zip`` names
    and applies IsAFile, whose GetFileType stops at the first
    mount that has the path, so a directory named ``foo.zip``
    in a higher-priority root hides an archive file ``foo.zip``
    in a lower one (archives nested inside that directory, and
    in a lower root's same-named directory — directory over
    directory — still mount). The converse holds too: the
    engine's walk descends only paths IsADirectory answers for,
    so a file in a higher-priority root — an archive or any
    plain file — stops the descent into a lower root's
    same-named directory, and archives under it never mount.
    Only the first root that has a path supplies its type: a
    shadowed file or directory in a middle root neither hides
    nor resurrects anything in a lower one. The survivors are
    ordered over the merged virtual tree in engine mount order
    reversed (last mounted wins opens, so it
    comes first); a per-root walk concatenated in root order is
    a different sequence and not this order.
    """
    surviving = {}
    # Relative path -> "file" or "directory", recorded only
    # from the first (highest-priority) root that has the
    # path, mirroring GetFileType stopping at the first mount.
    path_types = {}
    for root in packages_dirs:
        archives, directories, files = _walk_packages_dir(root)
        for parts, path in archives:
            key = tuple(part.lower() for part in parts)
            if path_types.get(key) == "directory":
                continue
            # A higher root's file at an ancestor path means
            # the merged tree has a file where this root has
            # the directory holding the archive: no descent.
            if any(path_types.get(key[:depth]) == "file"
                   for depth in range(1, len(key))):
                continue
            surviving.setdefault(key, (parts, path))
        for parts in directories:
            key = tuple(part.lower() for part in parts)
            path_types.setdefault(key, "directory")
        for parts in files:
            key = tuple(part.lower() for part in parts)
            path_types.setdefault(key, "file")
    tree = _VirtualNode()
    for parts, path in surviving.values():
        node = tree
        for part in parts[:-1]:
            node = node.children.setdefault(part.lower(),
                                            _VirtualNode())
        node.archives.append((parts[-1], path))
    return tuple(reversed(_mount_sequence(tree)))


class PackageArchives:
    """The merged archive listings for one pack-data read.

    Constructed from the Packages directories in mount-priority
    order (possibly empty). Discovery and index reads are lazy —
    first listing builds them, once per instance — and failures
    are cached as absence for the instance's lifetime, so a
    library with no explicit Banner= values pays nothing.
    """

    def __init__(self, packages_dirs):
        self._packages_dirs = tuple(
            Path(directory) for directory in packages_dirs)
        self._indexes = None

    def _ensure_indexes(self):
        if self._indexes is None:
            indexes = []
            for archive in find_package_archives(self._packages_dirs):
                index = _read_archive_index(archive)
                if index is not None:
                    indexes.append(index)
            self._indexes = indexes
        return self._indexes

    def listing(self, dir_parts):
        """The ArchiveNames at a virtual directory, unsorted.

        ``dir_parts`` is a tuple of path components (``()`` for
        the virtual root), matched case-insensitively. Sorting,
        de-duplication against filesystem names, and ``._``
        stripping belong to the caller's one shared merge.
        """
        parent_key = tuple(part.lower() for part in dir_parts)
        merged = {}
        for index in self._ensure_indexes():
            leaves = index.children.get(parent_key)
            if not leaves:
                continue
            for leaf_key, (spelling, is_dir, source) in \
                    leaves.items():
                name = merged.get(leaf_key)
                if name is None:
                    name = [spelling, is_dir, []]
                    merged[leaf_key] = name
                if source is not None:
                    name[2].append(source)
        return tuple(
            ArchiveName(spelling, is_dir, tuple(sources))
            for spelling, is_dir, sources in merged.values())
