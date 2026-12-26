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

from itgmania_library import library_recycle_bin
from itgmania_library.library_course import parse_course_document
from itgmania_library.library_recycle_bin import (
    delete_outcome_message,
)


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
    # Listed paths keep the configured root's spelling (a
    # mapped drive, a short 8.3 name, a link): realpath here
    # would rewrite all three in the list, the Delete
    # confirmation, and the opened course's path. Containment
    # is still decided by realpath in _validated_target, and
    # the OS resolves a link followed by ".." when listing,
    # so the folder listed is the folder operations act on.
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
    ["CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"]
    + [f"COM{number}" for number in range(0, 10)]
    + [f"LPT{number}" for number in range(0, 10)])

# Windows also reserves the superscript spellings COM\u00b9,
# COM\u00b2, COM\u00b3 and the LPT equivalents.
_SUPERSCRIPT_DIGITS = str.maketrans(
    "\u00b9\u00b2\u00b3", "123")

_FORBIDDEN_STEM_CHARS = '<>:"/\\|?*'


def rename_course(root, path, new_stem):
    """Rename a course file, keeping its extension as spelled.

    The new stem is validated against Windows filename rules and
    the names the game hides, including an existing
    ignore-<new name> marker beside it, which would hide the
    renamed course from the game and this list alike. An
    existing destination is never replaced, including one
    created after validation: on Windows os.rename itself
    refuses it; on POSIX the source is linked to the
    destination (os.link fails if it exists, however recently
    it appeared) and then unlinked, so a crash leaves both
    names, never a replaced course. Where os.link is
    unsupported the failure is reported, never a fallback to
    os.rename. A case-only rename is allowed and changes the
    on-disk spelling, including on case-insensitive volumes
    where the destination spelling already resolves to the
    same file. Returns the new path.
    """
    source = _validated_target(root, path)
    validate_course_stem(new_stem)
    filename = os.path.basename(source)
    folder = os.path.dirname(source)
    destination = os.path.join(
        folder, new_stem + filename[-4:])
    if destination == source:
        return source
    if _ignore_marker_exists(
            folder, os.path.basename(destination)):
        raise CourseManagementError(
            f"ignore-{os.path.basename(destination)} is in "
            "that folder, so the game would hide a course "
            "with the new name. Remove the marker first, or "
            "choose another name.")
    folded_equal = (destination.casefold()
                    == source.casefold())
    destination_exists = os.path.lexists(destination)
    same_file = False
    if destination_exists:
        try:
            same_file = os.path.samefile(source, destination)
        except OSError:
            same_file = False
    if destination_exists and not same_file:
        raise CourseManagementError(
            f"A file named {os.path.basename(destination)} "
            "already exists in that folder.")
    # A destination that already resolves to the source itself
    # is a case-only spelling change on a case-insensitive
    # volume; os.rename changes the spelling and there is no
    # other course to replace. But when both spellings are
    # real entries in the folder (a hard link under the other
    # case on a case-sensitive volume), the destination is a
    # different name for the file and renaming onto it would
    # silently keep both names; refuse it as a collision.
    # Everywhere else the no-replace primitive below guards
    # the race.
    spelling_only = folded_equal and same_file
    if spelling_only:
        try:
            entries = os.listdir(folder)
        except OSError:
            entries = []
        if (filename in entries
                and os.path.basename(destination) in entries):
            raise CourseManagementError(
                f"A file named {os.path.basename(destination)} "
                "already exists in that folder.")
    try:
        if spelling_only or os.name == "nt":
            os.rename(source, destination)
        else:
            os.link(source, destination)
            try:
                os.unlink(source)
            except OSError as exc:
                raise CourseManagementError(
                    "The course now has both its old and new "
                    "names: the new name was created but the "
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
            if _ignore_marker_exists(
                    folder, os.path.basename(destination)):
                # The copy would be hidden by the marker;
                # the next free name is the first usable one.
                number += 1
                continue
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

    On Windows through the app's own IFileOperation wrapper
    (library_recycle_bin), never send2trash: its sink's veto
    does not stop a permanent delete where Windows cannot
    recycle (Proposal 0040, section 3 as amended). Returns
    the outcome, "recycled" or "permanently-deleted"; the
    refused, no-confirmed-result, and failed outcomes raise
    CourseManagementError carrying the section 4.4 wording,
    so success is announced only for the recycled row. Off
    Windows the top-level send2trash function is the backend
    and a call returning normally counts as recycled. A
    failure is reported and never retried by unlinking.
    """
    source = _validated_target(root, path)
    filename = os.path.basename(source)
    if os.name == "nt":
        try:
            result = library_recycle_bin.recycle_delete(source)
        except library_recycle_bin.RecycleUnavailable as exc:
            raise CourseManagementError(
                _trash_unavailable_message(exc)) from exc
        if result.outcome in ("recycled",
                              "permanently-deleted"):
            return result.outcome
        raise CourseManagementError(delete_outcome_message(
            result.outcome, filename, result.exists))
    trash = _load_send2trash()
    try:
        trash(source)
    except OSError as exc:
        exists = library_recycle_bin._file_exists(source)
        raise CourseManagementError(delete_outcome_message(
            "failed", filename, exists)) from exc
    return "recycled"
def trash_unavailable_reason():
    """Why Delete is unavailable, or None when it can run.

    The import check is the only preflight: whether a
    particular volume can recycle is not detectable in
    advance, so a volume-specific failure is reported when
    Delete is attempted (Proposal 0040, section 4.4).
    """
    if os.name == "nt":
        reason = library_recycle_bin.unavailable_reason()
        if reason is not None:
            return _trash_unavailable_message(reason)
        return None
    try:
        _load_send2trash()
    except CourseManagementError as exc:
        return str(exc)
    return None


def _trash_unavailable_message(detail):
    backend = ("pywin32" if os.name == "nt"
               else "send2trash[nativelib]")
    return (
        f"Delete is unavailable: {backend} could not be "
        f"loaded ({detail}). Run pip install -r "
        "requirements.txt, then reopen Manage courses.")


def _load_send2trash():
    """The off-Windows trash function, or an error.

    Lazy and guarded, so a missing package disables Delete
    instead of crashing startup. Never called on Windows,
    where neither send2trash backend is reachable.
    """
    try:
        module = importlib.import_module("send2trash")
    except ImportError as exc:
        raise CourseManagementError(
            _trash_unavailable_message(exc)) from exc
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
    # DOS device parsing trims the part before the first dot,
    # so "NUL .old" is as reserved as "NUL".
    head = stem.split(".", 1)[0].strip().upper().translate(
        _SUPERSCRIPT_DIGITS)
    if head in _RESERVED_STEMS:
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
    set it explicitly; containment is stated relative to it,
    and a root spelled through a link followed by ".." is
    resolved by the OS, never by textual ".." removal, which
    would name a different folder than the scan listed. This
    protects against stale selections and filesystem changes
    made before revalidation, not a concurrent process
    swapping a checked folder between validation and mutation.
    Returns the target spelled as it was listed, under the
    configured root, so a rename's new path and the builder's
    heading keep that spelling; containment above is the
    realpath check, not the spelling returned.
    """
    if not root or not path:
        raise CourseManagementError(
            "No course is selected in a courses folder.")
    root_text = str(root)
    path_text = str(path)
    parts, spelled_under_root = _root_relative_parts(
        root_text, path_text)
    if (parts is None or len(parts) > 2
            or not _is_course_filename(parts[-1])):
        raise CourseManagementError(
            "That file is not a course in the selected folder "
            "or one of its group folders.")
    try:
        source_stat = os.lstat(path_text)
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
    parent_text = os.path.dirname(path_text)
    if len(parts) == 2:
        try:
            group_stat = os.lstat(parent_text)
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
    if len(parts) == 1 and not spelled_under_root:
        # A path spelled some other way can still arrive
        # through a group folder linked back to the root:
        # realpath collapses that link, so the relative form
        # looks root-level. The spelled parent is a link
        # whose own parent resolves to the root; refuse it
        # as the group link it is. A link to the root from
        # outside the root is the explicit-root case and
        # stays allowed.
        try:
            parent_stat = os.lstat(parent_text)
        except OSError:
            parent_stat = None
        if (parent_stat is not None
                and not stat.S_ISDIR(parent_stat.st_mode)
                and os.path.normcase(os.path.realpath(
                    os.path.dirname(parent_text)))
                == os.path.normcase(
                    os.path.realpath(root_text))):
            raise CourseManagementError(
                f"The group folder "
                f"{os.path.basename(parent_text)} is a link "
                "or not a folder, so its courses cannot be "
                "renamed, duplicated, or deleted here. They "
                "can still be opened.")
    expected_parent = os.path.realpath(root_text)
    if len(parts) == 2:
        expected_parent = os.path.join(expected_parent, parts[0])
    actual_parent = os.path.realpath(parent_text)
    if (os.path.normcase(actual_parent)
            != os.path.normcase(expected_parent)):
        raise CourseManagementError(
            f"{parts[-1]} resolves outside its folder in the "
            "selected courses folder (its group folder may be "
            "a link or junction), so it cannot be renamed, "
            "duplicated, or deleted here. It can still be "
            "opened.")
    return os.path.join(parent_text, parts[-1])


def _scan_spelling(text):
    """A path spelled as Path(text) spells it in the scan.

    Separators become os.sep and "." and empty segments
    vanish, except a leading double separator (a UNC
    share); ".." segments are kept for the OS to resolve.
    Written out rather than Path(text) so the rewrite does
    not depend on the running platform's path flavour.
    """
    text = str(text).replace("/", os.sep)
    if text.startswith(os.sep * 2):
        prefix = os.sep * 2
    elif text.startswith(os.sep):
        prefix = os.sep
    else:
        prefix = ""
    parts = [part for part in text.split(os.sep)
             if part not in ("", ".")]
    if not parts:
        return prefix or "."
    return prefix + os.sep.join(parts)


def _root_relative_parts(root_text, path_text):
    """The path's parts under the root, and how they were got.

    Returns (parts, spelled_under_root); parts is None when
    the path is outside. The scan hands back paths spelled
    under the configured root, so a textual prefix is the
    honest relative form: it keeps a root spelled through a
    link followed by ".." intact for the OS to resolve, where
    abspath would collapse the ".." as text and name another
    folder, and it keeps a group folder's own name visible to
    the link check. A path spelled some other way (the real
    folder while the root is a link) falls back to comparing
    the resolved folders, and the caller then checks the
    spelled parent separately, since realpath collapses a
    group link back to the root.
    """
    # The scan lists paths under Path(root), which rewrites
    # the spelling (forward slashes from Browse become
    # backslashes on Windows, "." segments and duplicate
    # separators vanish); apply the same rewrite to both
    # spellings here or the prefix misses, the realpath
    # fallback collapses a junction group to its target,
    # and the group check below never sees the junction's
    # own name. ".." segments stay: the OS resolves those.
    root_trimmed = _scan_spelling(root_text).rstrip(os.sep)
    if root_trimmed.endswith(":"):
        root_trimmed += os.sep
    path_spelling = _scan_spelling(path_text)
    prefix = root_trimmed
    if not prefix.endswith(os.sep):
        prefix += os.sep
    if path_spelling.startswith(prefix):
        relative = path_spelling[len(prefix):]
        return relative.split(os.sep), True
    parent = os.path.realpath(os.path.dirname(path_text))
    relative = os.path.relpath(
        parent, os.path.realpath(root_text))
    filename = os.path.basename(path_text)
    if relative == ".":
        return [filename], False
    parts = relative.split(os.sep)
    if os.path.isabs(relative) or ".." in parts:
        return None, False
    return parts + [filename], False


def _ignore_marker_exists(folder, filename):
    """Whether an ignore-<filename> marker hides this name.

    The engine matches the marker case-insensitively, so the
    folder listing is compared casefolded.
    """
    wanted = ("ignore-" + filename).casefold()
    try:
        entries = os.scandir(folder)
    except OSError:
        return False
    with entries:
        return any(entry.name.casefold() == wanted
                   for entry in entries)


def same_path(first, second):
    """Normalized-path equality, the samefile fallback.

    A path spelled through a link followed by ".." must not
    be collapsed as text: abspath would name a different
    folder and could call two different files the same.
    Such spellings compare as written (made absolute by
    joining the working directory); the rest normalize.
    """
    def spelled(path):
        text = str(path)
        if not os.path.isabs(text):
            text = os.path.join(os.getcwd(), text)
        return os.path.normcase(text)

    if (".." in str(first).split(os.sep)
            or ".." in str(second).split(os.sep)):
        return spelled(first) == spelled(second)
    return (os.path.normcase(os.path.abspath(first))
            == os.path.normcase(os.path.abspath(second)))


def suffix_neighbours(course, courses):
    """Other scanned courses whose filename ends with this one.

    Course scores are reassigned to the first course whose path
    merely ends with the old filename, so a listed neighbour
    like Hard Stamina.crs can inherit Stamina.crs's scores
    (Proposal 0040, section 5) — as can the same filename in
    another group. The check covers the selected folder only,
    which is what the scan has.
    """
    folded = course.filename.casefold()
    return [other.filename for other in courses
            if other.path != course.path
            and other.filename.casefold().endswith(folded)]


def score_consequence(course, courses, new_filename=None):
    """The score wording for a rename/delete confirmation.

    Scores are filed under the file's path. A case-only rename
    gets no warning at all, neighbour included, since the game
    matches course paths ignoring case. A rename whose new
    filename ends with the old one can carry the scores over
    by the same suffix match. Otherwise the scores generally
    stop showing under the course and a later file given the
    old name inherits them; a suffix neighbour can be handed
    them, with one of two score lists for the same difficulty
    possibly lost.
    """
    filename = course.filename
    if (new_filename is not None
            and new_filename.casefold() == filename.casefold()):
        return ""
    parts = []
    if (new_filename is not None
            and new_filename.casefold().endswith(
                filename.casefold())):
        parts.append(
            "Course high scores are filed under the file's "
            "path. The new filename ends with the old one, so "
            "the scores may carry over to the new name by the "
            "game's suffix match.")
    else:
        parts.append(
            "Course high scores are filed under the file's "
            "path, so this course's scores will generally no "
            "longer show under it, and a later file given the "
            "old name will inherit them.")
    neighbours = suffix_neighbours(course, courses)
    if neighbours:
        names = ", ".join(neighbours)
        parts.append(
            f"{names} is also listed: the orphaned scores can "
            "be handed to it, and one of the two score lists "
            "for the same difficulty can be lost.")
    return " ".join(parts)


def rename_confirmation(course, new_filename, courses):
    text = f"Rename {course.filename} to {new_filename}?"
    consequence = score_consequence(
        course, courses, new_filename)
    if consequence:
        text += "\n\n" + consequence
    return text


def delete_confirmation(course, courses):
    return (f"Delete {course.filename}?\n\n{course.path}\n\n"
            "The file will be sent to the Recycle Bin.\n\n"
            + score_consequence(course, courses))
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
