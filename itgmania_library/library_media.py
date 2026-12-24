"""Song media resolution (Proposal 0011, stage 2) and preview playback
(stage 4).

Tk-free helpers for the song page: where the game's song folders live,
how a media filename from the cache resolves to a file on disk, which
charts belong to one song, the media record the page is shown, and the
preview player seam — pygame-ce's mixer, imported lazily so the page
still opens without it.

The engine resolves the VFS path ``Songs/<pack>/<song>/<file>`` against
its mounts at open time, first hit wins per file (StepMania.cpp:715-725,
:826-837; RageFileManager.cpp:701-703). This module mirrors that order
for filesystem roots only: media inside Packages zips is out of scope
for v1, so a song whose media lives only in a zip shows placeholders.

Tests: tests/test_library_media.py.
"""

import dataclasses
import importlib.util
import math
import os
import re
from pathlib import Path, PureWindowsPath

try:
    import winreg
except ImportError:
    # winreg is Windows-only; the install discovery below guards on it
    # so the module still imports elsewhere (Proposal 0025, D6).
    winreg = None

from itgmania_library.library_format import chart_type_sort_key, difficulty_sort_key

__all__ = [
    "AUDIO_EXTENSIONS",
    "IMAGE_EXTENSIONS",
    "SongMedia",
    "SongPreviewPlayer",
    "build_song_media",
    "charts_for_song",
    "find_install_songs_dir",
    "install_songs_dir_for_exe",
    "normalize_sample_window",
    "open_song_folder",
    "packages_dirs",
    "player_available",
    "resolve_media_file",
    "song_roots",
]

# The engine's extension allowlists (RageSurface_Load.cpp:23-30 for
# images; RageSoundReader_FileReader.cpp:22-31, ActorUtil.cpp:536-540
# for audio). A filename outside its kind's list is "not found", so a
# path built from simfile text cannot open an arbitrary file.
IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".bmp"})
AUDIO_EXTENSIONS = frozenset({".ogg", ".oga", ".mp3", ".wav"})

# Preference keys in Preferences.ini (ITGmania v1.3.0, PrefsManager.cpp).
_SONG_WRITABLE_KEY = "AdditionalSongFoldersWritable"
_SONG_READONLY_KEY = "AdditionalSongFoldersReadOnly"
_SONG_DEPRECATED_KEY = "AdditionalSongFolders"
_FOLDERS_WRITABLE_KEY = "AdditionalFoldersWritable"
_FOLDERS_READONLY_KEY = "AdditionalFoldersReadOnly"
_FOLDERS_DEPRECATED_KEY = "AdditionalFolders"

# Registry keys for the install discovery (Proposal 0025, D6): the
# installer writes the default value $INSTDIR under the vendor key
# (HKLM for all-users, HKCU for JustMe), and the Uninstall entry's
# DisplayIcon / UninstallString carry an exe path. There is no
# InstallLocation value.
_INSTALL_REGISTRY_KEY = r"Software\ITGmania Developers\ITGmania"
_UNINSTALL_REGISTRY_KEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Uninstall\ITGmania")
_SMZIP_EXTENSION_KEY = r".smzip"

# A value starting with one of these is a VFS-top-relative path, not a
# song-relative one: the engine would resolve it against the VFS top.
_VFS_TOP_PREFIXES = ("songs/", "additionalsongs/")
_DRIVE_LETTER = re.compile(r"^[A-Za-z]:")
# A single path component that is a drive letter ("C:"): joining it
# onto a root drops the root on Windows (PureWindowsPath), so it is
# refused wherever it appears, not only at the start of a value.
_DRIVE_PART = re.compile(r"^[A-Za-z]:$")


def _split_list(value):
    """A comma-split preference value as its non-empty entries.

    The engine's MountFolders split drops empty pieces and trims
    nothing (StepMania.cpp:715-725, RageUtil.cpp split), so a space
    after a comma stays part of the folder name.
    """
    if not isinstance(value, str):
        return []
    return [entry for entry in value.split(",") if entry]


def _read_ini_options(path):
    """The [Options] section of an engine INI file, or {}.

    Mirrors IniFile::ReadFile (ITGmania v1.3.0) for the values this
    module reads: a physical line ending in a backslash continues
    onto the next line with the backslash removed (a drive root
    such as ``D:\\`` therefore glues the following line into its
    value, and a continuation left open at end of file discards the
    whole logical line); comment lines start with ``;``, ``#``,
    ``//`` or ``--`` in the first column; a section header must
    start with ``[`` and end with ``]`` exactly, its name untrimmed,
    so ``[ Options ]`` and ``[Options] `` are not ``[Options]``;
    keys before any section and keys in other sections are ignored;
    the key is trimmed of spaces, tabs and line breaks, the value
    is not trimmed at all. A BOM at the start of a physical line is
    removed, as the engine does. The file is decoded as UTF-8; a
    missing or undecodable file means no values, never a crash.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return {}
    physical = text.split("\n")
    if text.endswith("\n"):
        physical.pop()
    options = {}
    section = None
    line = ""
    for index, raw in enumerate(physical):
        if index < len(physical) - 1 or text.endswith("\n"):
            # GetLine strips the \n and a \r before it; a final line
            # with no \n keeps a trailing \r.
            if raw.endswith("\r"):
                raw = raw[:-1]
        if raw.startswith("\ufeff"):
            raw = raw[1:]
        line += raw
        if line.endswith("\\"):
            line = line[:-1]
            continue
        if line:
            if line[0] in ";#":
                pass
            elif line[:2] in ("//", "--"):
                pass
            elif line[0] == "[" and line[-1] == "]":
                section = line[1:-1]
            elif section == "Options" and "=" in line:
                key, value = line.split("=", 1)
                key = key.strip("\r\n\t ")
                if key:
                    options[key] = value
        line = ""
    return options


def _read_preferences(path):
    """Preferences.ini [Options] values, or {} when it cannot be read.

    Only [Options] is read (PrefsManager::ReadPrefsFromDisk), with
    the engine's exact line rules; see _read_ini_options.
    """
    return _read_ini_options(path)


def _read_static_ini(install_root):
    """The [Options] section of <install>/Data/Static.ini, or {}.

    Static.ini overrides Preferences.ini, but only from the install
    folder — the install is always mounted read-only at /, so it is
    always visible there — and only from the [Options] section (the
    section Type.txt / -Type names is not read). It is parsed with
    the same engine line rules as Preferences.ini. A missing or
    unreadable file means no override, never a crash. Reading
    <user-data>/Data/Static.ini would be wrong (Proposal 0025, D7).
    """
    if install_root is None:
        return {}
    return _read_ini_options(Path(install_root) / "Data" / "Static.ini")


def _registry_value(hive, key_path, value_name):
    """A registry value as a string, or None when it cannot be read.

    Both registry views are tried, 64-bit then 32-bit: the installer
    is a 32-bit NSIS build with no SetRegView, so on a clean machine
    the vendor key lands only in WOW6432Node, which a 64-bit reader
    misses with the default flags (Proposal 0025, D6; Claude's
    finding 1 on PR #296).
    """
    if winreg is None:
        return None
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        try:
            key = winreg.OpenKey(hive, key_path, 0,
                                 winreg.KEY_READ | view)
        except OSError:
            continue
        try:
            value, _kind = winreg.QueryValueEx(key, value_name)
        except OSError:
            continue
        finally:
            winreg.CloseKey(key)
        if isinstance(value, str):
            return value
    return None


def _exe_path_from_command(command):
    """The exe path in a registry command string, or None.

    Handles a quoted path (with arguments after it), an unquoted path,
    and a trailing ",N" icon index as DisplayIcon carries.
    """
    if not isinstance(command, str):
        return None
    text = command.strip()
    if not text:
        return None
    if text.startswith('"'):
        end = text.find('"', 1)
        if end == -1:
            return None
        exe = text[1:end]
    else:
        lower = text.lower()
        idx = lower.find(".exe")
        exe = text[:idx + 4] if idx != -1 else text
    if "," in exe:
        head, _sep, tail = exe.rpartition(",")
        if tail.strip().isdigit():
            exe = head
    return exe.strip() or None


def _install_root_from_exe_path(exe_path):
    """The install root for an exe path, or None.

    The game installs its exe under <install>/Program/, so the root
    is the parent of Program. An exe elsewhere (an uninstaller at the
    install root, say) gives its own parent. Parsed as a Windows path
    (PureWindowsPath) so the registry values read correctly wherever
    this runs. Returned as the current OS's Path: Path() on a
    PureWindowsPath converts correctly on Python 3.12+, but on
    3.10/3.11 the Windows root becomes a literal backslash component
    on POSIX, so the path is wrong and is_dir() fails — as_posix()
    first keeps the conversion version-safe.
    """
    exe = _exe_path_from_command(exe_path)
    if not exe:
        return None
    path = PureWindowsPath(exe)
    if path.parent.name.casefold() == "program":
        root = path.parent.parent
    else:
        root = path.parent
    return Path(root.as_posix())


def install_songs_dir_for_exe(exe_path):
    """The Songs folder for an ITGmania.exe path, or None.

    The game installs its exe under <install>/Program/, so the root
    is the parent of Program and the Songs folder its child; an exe
    elsewhere gives its own parent's Songs folder. Returns None when
    the path cannot be parsed as an exe or its Songs folder does not
    exist on disk (Proposal 0025, D6: the picker accepts the exe).
    """
    root = _install_root_from_exe_path(exe_path)
    if root is None:
        return None
    candidate = Path(root) / "Songs"
    try:
        return candidate if candidate.is_dir() else None
    except OSError:
        # Inaccessible parent raises pre-3.14; not a usable install.
        return None


def _install_root_from_registry():
    """The install root from the Windows registry, or None.

    The default value $INSTDIR under the vendor key (HKLM then HKCU),
    then the Uninstall entry's DisplayIcon / UninstallString exe path
    (HKLM then HKCU). A candidate is accepted only if its Songs
    folder exists, so a stale key never shadows a later candidate
    that points at a real install. Returns None off Windows.
    """
    if winreg is None:
        return None
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        value = _registry_value(hive, _INSTALL_REGISTRY_KEY, "")
        if value and (Path(value) / "Songs").is_dir():
            return Path(value)
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for name in ("DisplayIcon", "UninstallString"):
            value = _registry_value(hive, _UNINSTALL_REGISTRY_KEY, name)
            root = _install_root_from_exe_path(value) if value else None
            if root is not None and (Path(root) / "Songs").is_dir():
                return root
    return None


def _install_root_from_smzip():
    """The install root from the .smzip file association, or None.

    The association's open command names the game's exe. Returns None
    off Windows.
    """
    if winreg is None:
        return None
    prog_id = _registry_value(
        winreg.HKEY_CLASSES_ROOT, _SMZIP_EXTENSION_KEY, "")
    if not prog_id:
        return None
    command = _registry_value(
        winreg.HKEY_CLASSES_ROOT, prog_id + r"\shell\open\command", "")
    return _install_root_from_exe_path(command) if command else None


def _common_install_roots():
    """The common install roots, in discovery order (Windows only).

    The official installer defaults to C:\\Games\\ITGmania for an
    Admin/Power account and to %USERPROFILE%\\Documents\\ITGmania for
    a JustMe account (Proposal 0025, D6).
    """
    if os.name != "nt":
        return []
    return [Path("C:/Games/ITGmania"),
            Path.home() / "Documents" / "ITGmania"]


def _root_for_songs_dir(songs_dir, common_roots):
    """The install root for a saved Songs folder, or None.

    Proposal 0026, D4: a saved Songs-folder setting yields a root only
    when it is one a fresh discovery run identifies. The registry,
    .smzip, and common-path sources are re-run and the saved folder is
    compared with each discovered install's Songs folder after
    os.path.normcase (case-insensitive on Windows); a match returns
    that install's root, no match returns None.
    """
    wanted = os.path.normcase(str(songs_dir))
    for root in (_install_root_from_registry(), _install_root_from_smzip()):
        if root is None:
            continue
        if os.path.normcase(str(Path(root) / "Songs")) == wanted:
            return root
    roots = (common_roots if common_roots is not None
             else _common_install_roots())
    for root in roots:
        if os.path.normcase(str(Path(root) / "Songs")) == wanted:
            return root
    return None


def _is_dir(path):
    """is_dir() that never raises on an inaccessible parent."""
    try:
        return path.is_dir()
    except OSError:
        return False


def find_install_songs_dir(saved_setting=None, common_roots=None):
    """The game's install Songs folder and its install root.

    Returns (songs_dir, install_root); (None, None) when nothing is
    found. Discovery order (Proposal 0025, D6): the saved
    install_songs_dir setting first, then the Windows registry, then
    the .smzip file association, then common install paths. Every
    candidate is accepted only if its Songs folder exists on disk. The
    saved setting may be a Songs folder or an exe path
    (Program/ITGmania.exe, D6); an exe gives the Songs folder beside
    it. The file-dialog fallback is a UI step, not part of this
    function. The common_roots argument exists so tests can supply
    fake roots; it defaults to the real common install paths.

    The install root is known only by provenance (Proposal 0026, D2):
    it is the root the source identified. A saved Songs-folder setting
    yields a root only when it matches a fresh discovery run (D4); a
    bare Songs folder never yields a root by itself.
    """
    if saved_setting:
        candidate = Path(saved_setting)
        if _is_dir(candidate):
            return candidate, _root_for_songs_dir(candidate, common_roots)
        # An exe path (the picker accepts Program/ITGmania.exe, D6):
        # the Songs folder beside it. A bad saved setting of either
        # kind falls through to discovery, as before.
        if candidate.suffix.lower() == ".exe":
            songs = install_songs_dir_for_exe(saved_setting)
            if songs is not None:
                return songs, _install_root_from_exe_path(saved_setting)
    for root in (_install_root_from_registry(), _install_root_from_smzip()):
        if root is None:
            continue
        candidate = Path(root) / "Songs"
        if _is_dir(candidate):
            return candidate, root
    roots = (common_roots if common_roots is not None
             else _common_install_roots())
    for root in roots:
        candidate = Path(root) / "Songs"
        if _is_dir(candidate):
            return candidate, root
    return None, None


def _song_folder_prefs(cache_dir, install_root):
    """The (Preferences.ini values, user-data root) for a cache dir.

    Shared by song_roots, root_mount_dirs and packages_dirs so the
    derivations cannot drift: the AdditionalFolders and AdditionalSongFolders
    entries come from the same Preferences.ini (with the install
    Static.ini override when install_root is given).
    """
    cache_dir = Path(cache_dir)
    user_data_root = cache_dir.parent.parent
    prefs = _read_preferences(user_data_root / "Save" / "Preferences.ini")
    if install_root is not None:
        prefs.update(_read_static_ini(install_root))
    return prefs, user_data_root


def _effective_list(prefs, deprecated_key, writable_key):
    """The effective list for a deprecated/writable key pair.

    The deprecated value wins over its Writable one whenever it is
    nonempty (PrefsManager.cpp:548-556).
    """
    deprecated = prefs.get(deprecated_key, "")
    if deprecated:
        return _split_list(deprecated)
    return _split_list(prefs.get(writable_key, ""))


def _additional_folder_mounts(prefs):
    """The AdditionalFolders mounts, highest first, de-duplicated.

    The one copy of this ordering (Proposal 0033): the effective
    writable list (deprecated value winning when nonempty) with
    later entries first, then the read-only entries later first.
    song_roots maps these to /Songs, root_mount_dirs appends the
    install root, and packages_dirs maps them to /Packages.
    """
    mounts = []
    for entry in reversed(_effective_list(
            prefs, _FOLDERS_DEPRECATED_KEY, _FOLDERS_WRITABLE_KEY)):
        mounts.append(Path(entry))
    for entry in reversed(_split_list(prefs.get(_FOLDERS_READONLY_KEY, ""))):
        mounts.append(Path(entry))
    seen = set()
    unique = []
    for mount in mounts:
        if mount not in seen:
            seen.add(mount)
            unique.append(mount)
    return unique


def song_roots(cache_dir, install_root=None, install_songs_dir=None):
    """The ordered song-folder roots for a cache dir, highest first.

    Derived from Preferences.ini and the cache dir every time (Proposal
    0011 Q7): the AdditionalSongFoldersWritable entries, then the
    ReadOnly entries, then the AdditionalFoldersWritable entries (each
    plus /Songs), then the AdditionalFoldersReadOnly entries (each plus
    /Songs), then the user-data Songs folder. Within one list the later
    entries outrank the earlier ones, since later mounts win. The
    deprecated AdditionalSongFolders / AdditionalFolders value wins over
    its Writable one whenever it is nonempty (PrefsManager.cpp:548-556).
    A missing or unreadable Preferences.ini means no additional folders.
    When install_root is given (Proposal 0025, D6/D7; Proposal 0026,
    D1), Data/Static.ini is read from <install_root>/Data/Static.ini
    and its [Options] section overrides Preferences.ini. When
    install_songs_dir is given, the install Songs folder is appended
    last, below the user-data Songs folder: it is the lowest-priority
    mount, so a pack split across roots takes the later mount's files
    (G6). The two are only the same folder when discovery identified
    the install. Static.ini is only ever read from the install folder,
    never from the user-data folder.
    """
    if cache_dir is None:
        return []
    prefs, user_data_root = _song_folder_prefs(cache_dir, install_root)

    roots = []
    for entry in reversed(_effective_list(
            prefs, _SONG_DEPRECATED_KEY, _SONG_WRITABLE_KEY)):
        roots.append(Path(entry))
    for entry in reversed(_split_list(prefs.get(_SONG_READONLY_KEY, ""))):
        roots.append(Path(entry))
    for mount in _additional_folder_mounts(prefs):
        roots.append(mount / "Songs")
    roots.append(user_data_root / "Songs")
    if install_songs_dir is not None:
        roots.append(Path(install_songs_dir))
    seen = set()
    unique = []
    for root in roots:
        if root not in seen:
            seen.add(root)
            unique.append(root)
    return unique


def root_mount_dirs(cache_dir, install_root=None):
    """The directories mounted at the engine's virtual root, highest first.

    The engine mounts the install folder at `/` and each
    AdditionalFolders entry at `/` (StepMania.cpp:826-827); the
    user-data folder is never mounted at `/` — MountUserFilesystems
    mounts each subfolder (/Songs, /Save, ...) separately
    (ArchHooks_Win32Static.cpp:66-103) — and additional song
    folders mount at `/Songs` (StepMania.cpp:828-831), so their
    parents contribute nothing to the root. The order follows
    song_roots: AdditionalFolders entries (later entries first),
    then the install root last. A missing or unreadable
    Preferences.ini means no additional folders.
    """
    if cache_dir is None:
        return []
    prefs, _user_data_root = _song_folder_prefs(cache_dir, install_root)
    mounts = _additional_folder_mounts(prefs)
    if install_root is not None:
        mounts.append(Path(install_root))
    seen = set()
    unique = []
    for mount in mounts:
        if mount not in seen:
            seen.add(mount)
            unique.append(mount)
    return unique


def packages_dirs(cache_dir, install_root=None):
    """The Packages folders, highest-priority first (Proposal 0033).

    The virtual Packages/ folder is fed by each AdditionalFolders
    entry, the user-data folder, and the install folder
    (ArchHooks_Win32Static.cpp:66-103, StepMania.cpp:826-837), in
    that priority order with later AdditionalFolders entries
    first. Derived from the shared AdditionalFolders helper, not
    from root_mount_dirs' output: that output already ends with
    the install root (or drops it when it is an AdditionalFolders
    entry), so the user-data folder cannot be slotted back into
    place from it. De-duplication is by Path equality (already
    case-insensitive on Windows), first copy kept, so a portable
    install lists its Packages folder once and an install root
    also listed in AdditionalFolders keeps that position. The
    directories are returned whether or not they exist; walking
    them is the archive seam's work, on the worker.
    """
    if cache_dir is None:
        return []
    prefs, user_data_root = _song_folder_prefs(cache_dir, install_root)
    dirs = [mount / "Packages"
            for mount in _additional_folder_mounts(prefs)]
    dirs.append(user_data_root / "Packages")
    if install_root is not None:
        dirs.append(Path(install_root) / "Packages")
    seen = set()
    unique = []
    for directory in dirs:
        if directory not in seen:
            seen.add(directory)
            unique.append(directory)
    return unique


def _song_dir_parts(song_dir):
    """A song dir as its path components, or None when it is not one."""
    if not isinstance(song_dir, str) or not song_dir:
        return None
    parts = [part for part in song_dir.replace("\\", "/").split("/")
             if part not in ("", ".")]
    if not parts or ".." in parts:
        return None
    if any(_DRIVE_PART.match(part) for part in parts):
        return None
    return parts


def _media_path(song_dir, filename):
    """A media filename resolved lexically under the song's pack folder.

    Returns the path relative to a root, or None when the value is not
    a song-relative file: absolute, drive-letter, or VFS-top-relative
    (starting with Songs/ or AdditionalSongs/), or escaping the pack
    folder with ... A bare filename, a subdirectory, and a .. that lands
    inside the pack folder are song-relative.
    """
    if not isinstance(filename, str) or not filename:
        return None
    value = filename.replace("\\", "/")
    if value.startswith("/") or _DRIVE_LETTER.match(value):
        return None
    if value.casefold().startswith(_VFS_TOP_PREFIXES):
        return None
    parts = _song_dir_parts(song_dir)
    if parts is None:
        return None
    stack = list(parts)
    for part in value.split("/"):
        if part in ("", "."):
            continue
        if _DRIVE_PART.match(part):
            return None
        if part == "..":
            if len(stack) <= 1:
                return None
            stack.pop()
            continue
        stack.append(part)
    return Path(*stack)


def resolve_media_file(song_dir, filename, roots, kind):
    """The first file for a media filename, probing the roots in order.

    ``kind`` is "image" or "audio"; anything else is a programming
    error and raises ValueError. A filename outside its kind's
    allowlist, a non-string or empty filename, and any value that is
    not a song-relative file under the pack folder (see _media_path)
    all read as "not found" and return None. Resolution is per file,
    not per folder, because the engine's priority is per file — a split
    pack can take its banner from one root and its music from another.
    """
    if kind == "image":
        allowed = IMAGE_EXTENSIONS
    elif kind == "audio":
        allowed = AUDIO_EXTENSIONS
    else:
        raise ValueError(f"unknown media kind: {kind!r}")
    if not isinstance(filename, str) or not filename:
        return None
    if Path(filename).suffix.casefold() not in allowed:
        return None
    relative = _media_path(song_dir, filename)
    if relative is None:
        return None
    for root in roots:
        candidate = Path(root) / relative
        if candidate.is_file():
            return candidate
    return None


def charts_for_song(library_rows, course_path):
    """The charts for one song, ordered by chart type then difficulty.

    The song's identity is its "Course path": every row sharing it is
    one of the song's charts. The order is the page's order — dance
    type rank first (issue #259), then the difficulty rank, then meter,
    then the chart's description, which is what separates two Edits
    of the same type and difficulty.
    """
    charts = [row for row in library_rows
              if row.get("Course path") == course_path]
    charts.sort(key=_chart_sort_key)
    return charts


def _chart_sort_key(row):
    """One chart's place in the page's order (issue #259)."""
    return (
        chart_type_sort_key(row.get("Type", "")),
        difficulty_sort_key(row.get("Difficulty", "")),
        _meter_sort_key(row.get("Meter")),
        str(row.get("Chart") or "").casefold(),
    )


def _meter_sort_key(value):
    """A meter as a sort key: a number sorts by itself; a missing,
    non-numeric, or unrepresentable meter sorts last."""
    if isinstance(value, bool):
        return (1, 0.0)
    if isinstance(value, (int, float)):
        try:
            return (0, value) if math.isfinite(value) else (1, 0.0)
        except OverflowError:
            # A damaged snapshot can hold an integer too big for
            # float() (PR #360 review): it is unrepresentable, so it
            # sorts last instead of blocking the song page.
            return (1, 0.0)
    try:
        converted = float(value)
    except (TypeError, ValueError):
        return (1, 0.0)
    # A damaged snapshot can also hold "nan" or "-inf" as a string
    # (PR #360 Revision 1 re-review): the converted number gets the
    # same finite check as a numeric meter.
    return (0, converted) if math.isfinite(converted) else (1, 0.0)


@dataclasses.dataclass(frozen=True)
class SongMedia:
    """The media record for one song, as the song page is shown it.

    Paths are files that exist, or None where no root holds the file.
    The length and sample window describe the song's music file, so
    when the opened chart carries its own #MUSIC the record carries
    that file with no length and no sample window. ``folder`` is the
    highest-priority root where the song's folder is a directory, or
    None.
    """

    banner: Path | None = None
    background: Path | None = None
    jacket: Path | None = None
    cd_title: Path | None = None
    music: Path | None = None
    music_length: float | None = None
    sample_start: float | None = None
    sample_length: float | None = None
    folder: Path | None = None


def _finite_float(value):
    """A row value as a finite float, or None when it is not one.

    The parse stores numbers as floats and missing values as "", but a
    hand-edited snapshot can hold anything: a non-numeric string, a
    non-finite float, or a value of the wrong type. All of those read as
    missing, so one bad row cannot fail the page open (Proposal 0011,
    stage 2 — the F1 carry-over from the stage-1 review).
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            number = float(value)
        except OverflowError:
            # A huge int from a hand-edited snapshot's JSON number
            # (10**10000): too large to convert, so it reads as missing
            # rather than raising into the page open or the Play action.
            return None
    elif isinstance(value, str):
        try:
            number = float(value)
        except ValueError:
            return None
    else:
        return None
    return number if math.isfinite(number) else None


def _media_value(row, key):
    """A row's media filename as a string, or None when it is not one."""
    value = row.get(key)
    return value if isinstance(value, str) and value else None


def build_song_media(song_dir, roots, rows):
    """Assemble the media record for one song from its chart rows.

    ``rows`` are the song's charts, with the opened chart first: the
    record's music is the opened chart's effective Music, and the length
    and sample window are included only when that music is the song's
    music. The song's music is stored, not inferred: every row carries
    the song's own #MUSIC as ``SongMusic`` (issue #193), so the record
    compares the opened chart's Music with it. A song under no root
    has no folder and no media, never a crash.
    """
    if not rows:
        return SongMedia()
    opened = rows[0]
    opened_music = _media_value(opened, "Music")
    song_music = _media_value(opened, "SongMusic")
    music_is_song_music = (
        opened_music is not None
        and song_music is not None
        and opened_music == song_music
    )
    folder = None
    parts = _song_dir_parts(song_dir)
    if parts is not None:
        for root in roots:
            candidate = Path(root).joinpath(*parts)
            if candidate.is_dir():
                folder = candidate
                break
    return SongMedia(
        banner=resolve_media_file(song_dir, _media_value(opened, "Banner"),
                                  roots, "image"),
        background=resolve_media_file(song_dir, _media_value(opened, "Background"),
                                      roots, "image"),
        jacket=resolve_media_file(song_dir, _media_value(opened, "Jacket"),
                                  roots, "image"),
        cd_title=resolve_media_file(song_dir, _media_value(opened, "CDTitle"),
                                    roots, "image"),
        music=resolve_media_file(song_dir, opened_music, roots, "audio"),
        music_length=(_finite_float(opened.get("Time"))
                      if music_is_song_music else None),
        sample_start=(_finite_float(opened.get("SampleStart"))
                      if music_is_song_music else None),
        sample_length=(_finite_float(opened.get("SampleLength"))
                       if music_is_song_music else None),
        folder=folder,
    )


def open_song_folder(path):
    """Open a song's folder in the file manager; True when it opened.

    Windows-only: os.startfile does not exist elsewhere, so off Windows
    this returns False and the folder button stays disabled. A missing
    path, or a path that is not a directory, also returns False.
    """
    if path is None:
        return False
    folder = Path(path)
    if not folder.is_dir():
        return False
    startfile = getattr(os, "startfile", None)
    if startfile is None:
        return False
    try:
        startfile(str(folder))
    except OSError:
        return False
    return True


# The engine's default sample length in seconds (Song.cpp:72): the
# fallback wherever the cache gives no usable window.
DEFAULT_SAMPLE_LENGTH = 12.0


def normalize_sample_window(start, length, music_length):
    """A sample window as (start, length) in seconds, fit to play.

    The cache values are post-normalisation — the engine tidies them
    before writing the cache (Song.cpp:387/:395) — so a real cache
    needs nothing here; this only handles the blank and garbage cases
    the page must not hand to play(): a blank, zero or negative length
    plays the default 12 s (stage-2 F5: a negative value is unusable);
    a blank or negative start, or a window running past the music
    length, starts at 0 for 12 s or to the end of the song, whichever
    is shorter (Proposal 0011 §4). A music length of zero or less is
    treated as unknown. The returned length is always positive.
    """
    start = _finite_float(start)
    length = _finite_float(length)
    total = _finite_float(music_length)
    if total is not None and total <= 0:
        total = None
    if length is None or length <= 0:
        length = DEFAULT_SAMPLE_LENGTH
    if (start is None or start < 0
            or (total is not None and start + length > total)):
        start = 0.0
        length = (DEFAULT_SAMPLE_LENGTH if total is None
                  else min(DEFAULT_SAMPLE_LENGTH, total))
    return start, length


def player_available():
    """Whether pygame-ce is installed — without importing it.

    The shell decides from this whether to hand the page its play
    callbacks; find_spec answers without importing anything, so the
    lazy design holds. A broken install reads as no player.
    """
    try:
        return importlib.util.find_spec("pygame") is not None
    except Exception:
        return False


def _import_mixer():
    """pygame's mixer module, imported lazily on the first play."""
    import pygame
    return pygame.mixer


class SongPreviewPlayer:
    """One song preview at a time through pygame-ce's mixer.

    The mixer is imported lazily on the first play, so the module
    imports cleanly without pygame-ce installed; the shell only hands
    the page its play callbacks when player_available() is true. A
    mixer may be passed in (the tests pass a stub) — otherwise the
    real one is imported on first use. Any audio failure — no device,
    a failed init, a missing or unreadable file — reads as "could not
    start" and never raises into the page.
    """

    def __init__(self, mixer=None):
        self._mixer = mixer
        self._initialized = False

    def play(self, path, start, length, music_length):
        """Start the preview; the effective length in seconds, or None.

        The window is normalized first (see normalize_sample_window),
        then the file plays from the effective start until stop() is
        called — the mixer takes no length, so the page owns the stop
        timer and stops it after the returned length. Returns None
        when the preview could not start. A mixer that cannot set the
        position for the file's format (WAV seeking is undocumented
        in pygame-ce's mixer docs, and an out-of-range start raises)
        falls back to playing from the start for the window length,
        rather than leaving the preview silent.
        """
        eff_start, eff_length = normalize_sample_window(start, length,
                                                        music_length)
        try:
            if self._mixer is None:
                self._mixer = _import_mixer()
            if not self._initialized:
                self._mixer.init()
                self._initialized = True
            self._mixer.music.load(str(path))
            try:
                self._mixer.music.play(loops=0, start=eff_start)
            except Exception:
                if eff_start == 0.0:
                    raise
                self._mixer.music.play(loops=0, start=0.0)
        except Exception:
            return None
        return eff_length

    def stop(self):
        """Stop the preview, if one is playing; never raises."""
        if self._mixer is None or not self._initialized:
            return
        try:
            self._mixer.music.stop()
        except Exception:
            pass
