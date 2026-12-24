"""The courses folder: where it is, and what course files it holds.

Tk-free companion to the Manage courses dialog
(course_management_dialog.py), Proposal 0040 stage 1: resolving the
one selected courses folder from the setting and the known library
paths, and scanning it for course files the way the game lists them
(the folder itself plus exactly one level of group folders).
Nothing here writes: rename, duplicate, and delete are stage 2.
"""

from __future__ import annotations

import dataclasses
import os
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
