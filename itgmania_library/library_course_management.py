"""The courses folder: where it is, and what course files it holds.

Tk-free companion to the Manage courses dialog
(course_management_dialog.py), Proposal 0040: resolving the one
selected courses folder from the setting and the known library
paths, scanning it for course files the way the game lists them
(the folder itself plus exactly one level of group folders), and
the stage 2 rename, duplicate, and delete operations, which
revalidate the root boundary immediately before mutating.
"""

from __future__ import annotations

import dataclasses
import importlib
import os
import shutil
import stat
from pathlib import Path

from itgmania_library.library_course import parse_course_document


@dataclasses.dataclass(frozen=True)
class CourseFile:
    """One .crs file found by the scan, readable or not.

    path:        the full path, as a string
    group:       the immediate group folder's name, "" at the root
    filename:    the file's name, extension spelled as on disk
    title:       the parsed #COURSE title, the filename stem when
                 the title is blank, the filename itself when the
                 file could not be read as a course
    entry_count: the number of entries, None when not readable
    status:      "ok", "unreadable", "not-a-course", or "not-utf8"
    """

    path: str
    group: str
    filename: str
    title: str
    entry_count: int | None
    status: str


@dataclasses.dataclass(frozen=True)
class CourseScan:
    """The result of scanning one courses folder.

    files:          the course files found, sorted for display
    reason:         why nothing could be listed (the folder is
                    missing, not a folder, or unreadable), or None
                    when the folder was scanned
    skipped_groups: group folders that could not be read; the rest
                    of the folder is still listed
    """

    files: tuple
    reason: str | None = None
    skipped_groups: tuple = ()


def resolve_courses_dir(setting, cache_dir, install_root):
    """The selected courses folder and where it came from.

    Returns (path, source) with source "setting", "cache",
    "install", or (None, None) when no folder was found
    (Proposal 0040, section 3). An explicit setting wins and is
    returned even when it does not exist: a chosen folder that has
    gone missing is reported honestly, never silently replaced by
    a derived one. Empty derives, in order: the user-data Courses
    folder beside the cache (the cache path's grandparent plus
    "Courses", only when the cache path ends in Cache/Songs, so an
    arbitrary cache path does not manufacture a root two levels
    up), then the install folder's Courses, only when the install
    root is known by provenance. A derived candidate must exist.
    The user-data folder comes first because that is where the
    game mounts the writable /Courses on a normal install and
    where the user's own courses accumulate.
    """
    chosen = _trimmed_path(setting)
    if chosen:
        return chosen, "setting"
    if cache_dir:
        cache_path = Path(_trimmed_path(cache_dir))
        if (cache_path.name.casefold() == "songs"
                and cache_path.parent.name.casefold() == "cache"):
            candidate = cache_path.parent.parent / "Courses"
            if _is_dir(candidate):
                return str(candidate), "cache"
    if install_root:
        candidate = Path(str(install_root)) / "Courses"
        if _is_dir(candidate):
            return str(candidate), "install"
    return None, None


def scan_courses(root):
    """The course files under one courses folder (Proposal 0040).

    Mirrors the engine's listing: *.crs files (extension
    case-insensitive) in the folder itself and in each immediate
    group folder, never deeper. Each file is read and parsed for
    its title and entry count; a file that cannot be read or
    parsed is still listed, with its status, because management
    must be able to see a broken course. Sorting is group (the
    root group first), then title, then filename, all casefolded.
    """
    if not root:
        return CourseScan((), reason="No courses folder was found.")
    root_path = Path(str(root))
    try:
        root_stat = os.stat(root_path)
    except FileNotFoundError:
        return CourseScan(
            (), reason=f"The courses folder does not exist: {root}")
    except OSError as exc:
        return CourseScan(
            (), reason=f"The courses folder could not be read: {exc}")
    if not stat.S_ISDIR(root_stat.st_mode):
        return CourseScan(
            (), reason=f"The courses folder is not a folder: {root}")
    try:
        root_entries = list(os.scandir(root_path))
    except OSError as exc:
        return CourseScan(
            (), reason=f"The courses folder could not be read: {exc}")
    found = []
    skipped = []
    hidden = _hidden_course_names(root_entries)
    root_entries = [e for e in root_entries
                    if e.name.casefold() not in hidden]
    for entry in root_entries:
        if _is_course_filename(entry.name) and _is_file(entry):
            found.append(_course_file(entry.path, ""))
    for entry in root_entries:
        if not _is_directory(entry) or _is_hidden_group(entry.name):
            continue
        try:
            group_entries = list(os.scandir(entry.path))
        except OSError:
            # One unreadable group folder does not hide the rest;
            # the dialog names it from skipped_groups.
            skipped.append(entry.name)
            continue
        group_hidden = _hidden_course_names(group_entries)
        for group_entry in group_entries:
            if group_entry.name.casefold() in group_hidden:
                continue
            if (_is_course_filename(group_entry.name)
                    and _is_file(group_entry)):
                found.append(
                    _course_file(group_entry.path, entry.name))
    found.sort(key=lambda course: (
        bool(course.group), course.group.casefold(),
        course.title.casefold(), course.filename.casefold(),
        course.path.casefold()))
    return CourseScan(tuple(found), skipped_groups=tuple(
        sorted(skipped, key=str.casefold)))


class CourseManagementError(Exception):
    """A course operation was refused or failed.

    The message is written for the user: the dialog shows it as
    it stands.
    """


# Windows reserved device names, refused before the first dot:
# CON.old is as reserved as CON (Proposal 0040, section 4.3).
_RESERVED_STEMS = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"COM{number}" for number in range(1, 10)]
    + [f"LPT{number}" for number in range(1, 10)])

_FORBIDDEN_STEM_CHARS = '<>:"/\\|?*'


def rename_course(root, path, new_stem):
    """Rename a course file, keeping its extension as spelled.

    The new stem is validated against Windows filename rules and
    the names the game hides. An existing destination is never
    replaced, including one created after validation: on Windows
    os.rename itself refuses it; on POSIX the source is linked
    to the destination (os.link fails if it exists, however
    recently it appeared) and then unlinked, so a crash leaves
    both names, never a replaced course. Where os.link is
    unsupported the failure is reported, never a fallback to
    os.rename. A case-only rename is allowed and changes the
    on-disk spelling. Returns the new path.
    """
    source = _validated_target(root, path)
    validate_course_stem(new_stem)
    filename = os.path.basename(source)
    destination = os.path.join(
        os.path.dirname(source), new_stem + filename[-4:])
    if destination == source:
        return source
    case_only = (os.path.normcase(destination)
                 == os.path.normcase(source))
    if not case_only and os.path.lexists(destination):
        raise CourseManagementError(
            f"A file named {os.path.basename(destination)} "
            "already exists in that folder.")
    try:
        if case_only or os.name == "nt":
            # A case-only rename names the same file, so there
            # is no other course to replace; on Windows rename
            # refuses an existing destination outright.
            os.rename(source, destination)
        else:
            os.link(source, destination)
            try:
                os.unlink(source)
            except OSError as exc:
                raise CourseManagementError(
                    "The course now has both its old and new "
                    f"names: the new name was created but the "
                    f"old one could not be removed ({exc})."
                ) from exc
    except FileExistsError as exc:
        raise CourseManagementError(
            f"A file named {os.path.basename(destination)} "
            "already exists in that folder.") from exc
    except CourseManagementError:
        raise
    except OSError as exc:
        raise CourseManagementError(
            f"The course could not be renamed: {exc}") from exc
    return destination


def duplicate_course(root, path):
    """Copy a course's exact bytes beside it, exclusively.

    The copy is the first non-colliding "name (copy).crs",
    "name (copy 2).crs", ... in the same folder, created with
    O_EXCL so a race cannot overwrite. Banner/background assets
    are not copied; relative paths in the copy still resolve
    because it stays in the same folder. Returns the new path.
    """
    source = _validated_target(root, path)
    filename = os.path.basename(source)
    stem, extension = filename[:-4], filename[-4:]
    folder = os.path.dirname(source)
    try:
        original = open(source, "rb")
    except OSError as exc:
        raise CourseManagementError(
            f"The course could not be read to copy it: {exc}"
        ) from exc
    with original:
        number = 1
        while True:
            suffix = (" (copy)" if number == 1
                      else f" (copy {number})")
            destination = os.path.join(
                folder, f"{stem}{suffix}{extension}")
            try:
                copy = open(destination, "xb")
            except FileExistsError:
                number += 1
                continue
            except OSError as exc:
                raise CourseManagementError(
                    "The copy could not be created: "
                    f"{exc}") from exc
            try:
                with copy:
                    shutil.copyfileobj(original, copy)
            except OSError as exc:
                # The partial copy is this operation's own file;
                # removing it is not a delete of user data.
                try:
                    os.unlink(destination)
                except OSError:
                    pass
                raise CourseManagementError(
                    f"The course could not be copied: {exc}"
                ) from exc
            return destination


def delete_course(root, path):
    """Send a course file to the Recycle Bin.

    On Windows only through send2trash.win.modern, imported
    directly: the top-level send2trash chooses its backend at
    import and silently binds a legacy fallback that can
    destroy a file permanently on a drive with no Recycle Bin
    (Proposal 0040, section 3). A failure is reported and never
    retried by unlinking; whether the file remains after a
    native failure is the caller's to observe, not promised
    here.
    """
    source = _validated_target(root, path)
    trash = _load_trash()
    try:
        trash(source)
    except OSError as exc:
        raise CourseManagementError(
            "The course could not be sent to the Recycle Bin: "
            f"{exc}. It has not been deleted any other way."
        ) from exc


def trash_unavailable_reason():
    """Why Delete is unavailable, or None when it can run.

    The import check is the only preflight: whether a
    particular volume can recycle is not detectable in advance,
    so a volume-specific failure is reported when Delete is
    attempted (Proposal 0040, section 4.4).
    """
    try:
        _load_trash()
    except CourseManagementError as exc:
        return str(exc)
    return None


def _load_trash():
    """The safe trash function, or CourseManagementError.

    Lazy and guarded, so a missing package disables Delete
    instead of crashing startup.
    """
    module_name = ("send2trash.win.modern" if os.name == "nt"
                   else "send2trash")
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise CourseManagementError(
            "Delete is unavailable: the send2trash package's "
            "safe Recycle Bin backend could not be loaded "
            f"({exc}). Run pip install -r requirements.txt, "
            "then reopen Manage courses.") from exc
    return module.send2trash


def validate_course_stem(stem):
    """A new filename stem the game and Windows both accept."""
    if not stem or not str(stem).strip():
        raise CourseManagementError(
            "The new name cannot be empty.")
    stem = str(stem)
    bad = [char for char in stem
           if char in _FORBIDDEN_STEM_CHARS or ord(char) < 32]
    if bad:
        raise CourseManagementError(
            "The new name cannot contain "
            + " ".join(sorted(set(bad))) + ".")
    if stem.endswith((".", " ")):
        raise CourseManagementError(
            "The new name cannot end with a dot or a space.")
    if stem.split(".", 1)[0].upper() in _RESERVED_STEMS:
        raise CourseManagementError(
            f"{stem} is a reserved Windows device name.")
    if stem.startswith("._"):
        raise CourseManagementError(
            "A name starting with ._ would be hidden by the "
            "game.")
    if stem.casefold().startswith("ignore-"):
        raise CourseManagementError(
            "A name starting with ignore- would hide itself "
            "and the course without that prefix in the game.")


def _validated_target(root, path):
    """The operation target, revalidated against the root.

    Every operation takes the resolved root as well as the path
    and revalidates immediately before mutating, never relying
    on an earlier scan (Proposal 0040, section 4.3): the
    root-relative path is exactly a root-level .crs or one
    immediate group folder plus .crs; the source still exists
    and is a regular file, not a link; and containment holds by
    realpath — the expected parent is realpath(root) for a
    root-level file, else that joined with the file's own group
    folder name, and normcase(realpath(parent)) must equal
    normcase(expected), so a group folder linked to a sibling
    group, back to the root, or out of the tree (a Windows
    junction included: is_symlink does not report junctions)
    is refused. The root itself may be a symlink when the user
    set it explicitly; containment is stated relative to it.
    This protects against stale selections and filesystem
    changes made before revalidation, not a concurrent process
    swapping a checked folder between validation and mutation.
    Returns the target as an absolute path.
    """
    if not root or not path:
        raise CourseManagementError(
            "No course is selected in a courses folder.")
    root_abs = os.path.abspath(str(root))
    path_abs = os.path.abspath(str(path))
    relative = os.path.relpath(path_abs, root_abs)
    parts = relative.split(os.sep)
    if (os.path.isabs(relative) or ".." in parts
            or len(parts) > 2
            or not _is_course_filename(parts[-1])):
        raise CourseManagementError(
            "That file is not a course in the selected folder "
            "or one of its group folders.")
    try:
        source_stat = os.lstat(path_abs)
    except FileNotFoundError as exc:
        raise CourseManagementError(
            f"{parts[-1]} no longer exists. Refresh the list."
        ) from exc
    except OSError as exc:
        raise CourseManagementError(
            f"{parts[-1]} could not be checked: {exc}") from exc
    if not stat.S_ISREG(source_stat.st_mode):
        raise CourseManagementError(
            f"{parts[-1]} is not a regular file (it may be a "
            "link), so it cannot be renamed, duplicated, or "
            "deleted here. It can still be opened.")
    if len(parts) == 2:
        try:
            group_stat = os.lstat(os.path.dirname(path_abs))
        except OSError as exc:
            raise CourseManagementError(
                f"The group folder {parts[0]} could not be "
                f"checked: {exc}") from exc
        if not stat.S_ISDIR(group_stat.st_mode):
            raise CourseManagementError(
                f"The group folder {parts[0]} is a link or not "
                "a folder, so its courses cannot be renamed, "
                "duplicated, or deleted here. They can still "
                "be opened.")
    expected_parent = os.path.realpath(root_abs)
    if len(parts) == 2:
        expected_parent = os.path.join(expected_parent, parts[0])
    actual_parent = os.path.realpath(os.path.dirname(path_abs))
    if (os.path.normcase(actual_parent)
            != os.path.normcase(expected_parent)):
        raise CourseManagementError(
            f"{parts[-1]} resolves outside its folder in the "
            "selected courses folder (its group folder may be "
            "a link or junction), so it cannot be renamed, "
            "duplicated, or deleted here. It can still be "
            "opened.")
    return path_abs


def _is_course_filename(name):
    return name.casefold().endswith(".crs")


def _is_file(entry):
    try:
        return entry.is_file()
    except OSError:
        return False


def _is_directory(entry):
    try:
        return entry.is_dir()
    except OSError:
        return False


def _course_file(path, group):
    filename = os.path.basename(path)
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return CourseFile(path, group, filename, filename, None,
                          "unreadable")
    try:
        document, nodes = parse_course_document(data)
    except UnicodeError:
        return CourseFile(path, group, filename, filename, None,
                          "not-utf8")
    except ValueError:
        return CourseFile(path, group, filename, filename, None,
                          "not-a-course")
    title = document.title.strip() or Path(filename).stem
    return CourseFile(path, group, filename, title, len(nodes),
                      "ok")


def _trimmed_path(value):
    """A typed path, trimmed only when trimming loses nothing.

    Surrounding spaces are usually typing noise, but a folder
    name may really end in a space on POSIX; keep the raw value
    there (on Windows a trailing space is ignored on the last
    path part but kept in the middle, so always trim) when it
    names an existing folder (preferring what was typed).
    """
    if not value:
        return ""
    raw = str(value)
    trimmed = raw.strip()
    if not trimmed:
        return ""
    if raw != trimmed and os.name != "nt" and _is_dir(Path(raw)):
        return raw
    return trimmed


def _is_dir(path):
    """is_dir() that never raises on an inaccessible parent.

    Path.is_dir() raises PermissionError before Python 3.14 when
    a parent folder cannot be searched; a candidate the app
    cannot stat is simply not a usable folder here.
    """
    try:
        return path.is_dir()
    except OSError:
        return False


def _hidden_course_names(entries):
    """Names the game hides: ignore- markers and their targets.

    An ignore-foo.crs marker hides itself and foo.crs beside it
    (engine FilenameDB). ._* names are kept: course listings
    return full paths, so the resource-fork filter never
    matches them (cref 21.6).
    """
    hidden = set()
    for entry in entries:
        name = entry.name.casefold()
        if name.startswith("ignore-"):
            hidden.add(name)
            hidden.add(name[len("ignore-"):])
    return hidden


def _is_hidden_group(name):
    # CVSOrSVN: CVS and .hg case-insensitive, .svn case-exact.
    folded = name.casefold()
    return (folded.endswith("cvs") or folded.endswith(".hg")
            or name.endswith(".svn"))
