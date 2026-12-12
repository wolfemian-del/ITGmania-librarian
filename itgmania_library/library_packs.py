"""Pack and series data (Proposal 0025, stage 1b).

Tk-free helpers for the pack/series view: reading Pack.ini from each
pack's real folder, resolving pack and series banners, grouping packs
into series runs in the game's order, and the ordered-songs seam the
song-page Previous/Next navigation (issue #263) will use. The cache
carries no Series, so this is the one new read: one small Pack.ini per
pack folder, plus a directory listing per pack for the banner search.
It runs after a scan and when the view opens, never inside the scan
worker, and never touches the snapshot (Proposal 0025, D8).

The parser copies the engine's IniFile rules (v1.3.0, IniFile.cpp
and Group.cpp, read by Claude 2026-11-22): exact `[Group]`, case
-sensitive keys, trim only `\\r\\n\\t `, first `=` splits, last
duplicate wins, comments and line continuation as the engine has
them. The `Version=` gate, the banner rules and the sort order are
the engine's too (see the functions' docstrings).

Tests: tests/test_library_packs.py.
"""

import dataclasses
import os
from pathlib import Path

from itgmania_library.library_archives import PackageArchives

__all__ = [
    "PackInfo",
    "SeriesGroup",
    "SongEntry",
    "group_packs",
    "make_sort_string",
    "ordered_songs",
    "parse_pack_ini",
    "read_pack_data",
    "resolve_series_banner",
]

# The Pack.ini fields the view reads (Group.cpp:98-117). Year is read
# for free with the rest; Version is read only for the gate (a Pack.ini
# without a non-empty Version= is ignored whole); TranslitTitle is not
# needed (the tree uses Title/Subtitle as the sort approximation,
# Proposal 0025 §4).
_PACK_INI_FIELDS = ("DisplayTitle", "SortTitle", "Series", "Banner",
                    "SeriesBanner", "Year", "Version")

# The banner extensions, in the order the pack-banner search tries
# them (Proposal 0025 §4).
_BANNER_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".bmp")

# The characters the engine's Trim strips (RageUtil.h:443).
_TRIM_CHARS = "\r\n\t "


def parse_pack_ini(text):
    """A Pack.ini text as its [Group] fields, or {} with no [Group].

    The engine's IniFile rules (IniFile.cpp:37-114): a UTF-8 BOM is
    removed per line; a line ending in `\\` joins with the next (any
    trailing backslash, one erased), and a continuation still pending
    at end of file is dropped; lines split only at `\\n` (a preceding
    `\\r` is dropped); blank lines and lines starting `;`, `#`, `//`
    or `--` are comments; a section header is a line that starts with
    `[` and ends with `]`, its name untrimmed and case-sensitive, and
    a repeated header re-opens the first section; a `key=value` line
    before any header is ignored; the line splits at the first `=`;
    only the key is trimmed here, and a line with no `=` or an empty
    key is skipped. Keys are exact and case-sensitive, and a duplicate
    key is last-wins. Values are trimmed of `\\r\\n\\t ` when read
    (Group.cpp:98-117), which this does for the [Group] values.
    """
    if not isinstance(text, str):
        return {}
    # Join line continuations first (a trailing backslash joins the
    # next line), then split into lines; the BOM is stripped per line.
    lines = []
    pending = ""
    for raw in text.split("\n"):
        line = raw.removesuffix("\r").lstrip("\ufeff")
        if line.endswith("\\"):
            pending += line[:-1]
            continue
        lines.append(pending + line)
        pending = ""
    sections = {}
    current = None
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#", "//", "--")):
            continue
        # A section header starts with `[` and ends with `]` on the raw
        # line — leading or trailing whitespace breaks it — and the
        # name is everything between, untrimmed and case-sensitive.
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1]
            sections.setdefault(current, {})
            continue
        if current is None or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip(_TRIM_CHARS)
        if not key:
            continue
        sections[current][key] = value.strip(_TRIM_CHARS)
    group = sections.get("Group", {})
    return {key: group[key] for key in _PACK_INI_FIELDS if key in group}


def _read_pack_ini_file(path):
    """A Pack.ini file as its [Group] fields, or {} when unreadable.

    The engine reads bytes and never decodes, so a Pack.ini saved
    in an older Windows encoding (Notepad's "ANSI") still reads;
    try UTF-8 first, then Windows-1252, which decodes every byte.
    """
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = Path(path).read_text(encoding=encoding)
        except UnicodeError:
            continue
        except OSError:
            return {}
        return parse_pack_ini(text)
    return {}


def _list_dir(directory, listings=None):
    """The entries of a directory, or None when it cannot be listed.

    When `listings` is given, it is a per-read cache of directory
    listings (issue #339): the directory is listed once per read
    and the result reused, instead of once per lookup. A listing
    that fails is cached as None too (Revision 2, Greptile): a
    root that cannot be listed would otherwise be re-tried once
    per extension per pack, which stalls a slow network folder.
    The cache dies with the read, so a transient failure is only
    frozen for one load — the next read lists it fresh.
    """
    if listings is not None:
        key = os.fspath(directory)
        if key in listings:
            return listings[key]
        try:
            entries = os.listdir(directory)
        except OSError:
            listings[key] = None
            return None
        listings[key] = entries
        return entries
    try:
        return os.listdir(directory)
    except OSError:
        return None


def _find_in_dir(directory, name, listings=None):
    """An entry in a directory by case-insensitive name, or None.

    The engine's file layer matches names case-insensitively
    (RageUtil_FileDB.cpp:24-30), so on a case-sensitive filesystem
    the listing is compared lower-cased. `name` is a single entry
    name, not a path. `listings` is the per-read cache from
    `_list_dir` (issue #339); without it the directory is listed
    on every call.
    """
    entries = _list_dir(directory, listings)
    if entries is None:
        return None
    wanted = name.lower()
    for entry in entries:
        if entry.lower() == wanted:
            return Path(directory) / entry
    return None


def _star_match(name, mask):
    """Whether a name matches a mask where only `*` is a wildcard.

    The engine's wildcard is `*` only, one or two of them
    (FilenameDB::GetFilesSimpleMatch, RageUtil_FileDB.cpp:251);
    `?` and `[...]` are literal characters, unlike fnmatch. Both
    sides arrive lower-cased.
    """
    parts = mask.split("*")
    if len(parts) == 1:
        return name == mask
    if not name.startswith(parts[0]):
        return False
    rest = name[len(parts[0]):]
    for part in parts[1:-1]:
        found = rest.find(part)
        if found < 0:
            return False
        rest = rest[found + len(part):]
    return rest.endswith(parts[-1])


def _resolve_in_dirs(directories, value):
    """A SeriesBanner value resolved in merged directories, or None.

    The engine's rule (SongManager.cpp:407-411): a directory listing
    finds an entry with that name, file or folder, matched
    case-insensitively, with one or two `*` wildcards allowed — and
    `*` is the only wildcard: `?` and `[...]` are literal characters.
    The value is relative to the directory; a subfolder such as
    `art/series.png` works, the last element being the mask. A
    trailing slash lists the folder's entries: the empty last
    element is the mask `*` (RageUtil_FileDB.cpp:597), so the
    folder's first entry wins, not "no mask" (issue #315). The
    listing is the merged view over the directories (issue #335):
    the mounts' listings are merged (RageFileManager.cpp:503-563),
    sorted by lower-cased name and de-duplicated
    case-insensitively (issue #307), so the first match in the
    merged listing wins — not the first directory with a match.
    `..` parts are not collapsed, unlike the game, so a value
    containing `..` resolves to nothing here; the old
    single-directory lookup had the same gap. The merged listing
    skips `._` companion files, as the pack banner search does.
    That is a deliberate difference from the game for
    SeriesBanner: the game's listing carries full paths, and its
    strip only removes names whose first two characters are `._`
    (RageUtil.cpp:1059-1065), so a plain value naming a `._` file
    resolves in the game but not here — the viewer shows a real
    banner where the game would show its fallback. Returns the
    matched path, or None when nothing matches.
    """
    if not value:
        return None
    parts = value.replace("\\", "/").split("/")
    parents = [Path(directory) for directory in directories]
    for part in parts[:-1]:
        if not part or part == ".":
            continue
        walked = []
        for parent in parents:
            found = _find_in_dir(parent, part)
            if found is not None and found.is_dir():
                walked.append(found)
        if not walked:
            return None
        parents = walked
    mask = parts[-1] or "*"
    wanted = mask.lower()
    for path in _merged_listing(parents):
        if _star_match(path.name.lower(), wanted):
            return path
    return None


@dataclasses.dataclass(frozen=True)
class PackInfo:
    """What one pack's Pack.ini says, and where it came from.

    pack:             the folder name, the join key everywhere
    series:           the Series text ("" when the pack has none)
    display_title:    DisplayTitle, falling back to the folder name
    sort_title:       SortTitle, falling back to the folder name
    banner:           the Banner= value ("" when none)
    series_banner:    the SeriesBanner= value ("" when none)
    year:             the Year= value ("" when none)
    folder:           the pack folder that was found, or None when the
                      folder is in no known Songs root ("Series unknown")
    folders:          every root holding the pack folder, in root order
                      — the merged view the banner search uses
    pack_ini_found:   a Pack.ini file exists in that folder
    pack_ini_ignored: a Pack.ini exists but lacks a valid Version=,
                      so the game ignores the whole file (the tree shows
                      a hint for this)
    banner_path:      the resolved pack banner file, or None
    """
    pack: str
    series: str = ""
    display_title: str = ""
    sort_title: str = ""
    banner: str = ""
    series_banner: str = ""
    year: str = ""
    folder: object = None
    folders: tuple = ()
    pack_ini_found: bool = False
    pack_ini_ignored: bool = False
    banner_path: object = None


def _merged_listing(directories, listings=None):
    """The entries across directories as one merged listing.

    The engine's file layer merges the mounts' listings this way
    (RageFileManager.cpp GetDirListing): sorted by lower-cased name
    and de-duplicated case-insensitively. A name held by several
    roots keeps the first root's copy, matching the mount order
    the pack folder is taken from. Entries starting with `._` are
    macOS AppleDouble companion files, not images, so they are
    skipped — otherwise `._banner.png` sorts before `banner.png`
    and wins. `listings` is the per-read cache from `_list_dir`
    (issue #339); without it each directory is listed on every
    call.
    """
    groups = []
    paths = {}
    for directory in directories:
        entries = _list_dir(directory, listings)
        if entries is None:
            continue
        groups.append(entries)
        for entry in entries:
            paths.setdefault(entry.lower(), Path(directory) / entry)
    return [paths[name.lower()] for name in _merge_names(groups)]


def _merge_names(name_groups):
    """Names from ordered groups as one merged listing of names.

    The names-level form of _merged_listing's rule (Proposal
    0033): sorted by lower-cased name, de-duplicated
    case-insensitively with the first group's spelling kept, and
    ``._`` companion names skipped. Filesystem and archive names
    pass through this one sorter in the explicit-banner step, so
    the rule exists in exactly one place.
    """
    seen = {}
    for group in name_groups:
        for entry in group:
            if entry.startswith("._"):
                continue
            seen.setdefault(entry.lower(), entry)
    return [seen[name] for name in sorted(seen)]


def _collapse_banner_value(value, pack_name):
    """The (dir parts, mask) of a Banner= value after CollapsePath.

    The game collapses the whole `/Songs/<pack>/<value>` path
    (SongManager.cpp:340-343, via GetDirListing), so the collapse
    starts from `["Songs", pack_name]` and the value's `..`
    segments cancel against the pack folder, then the Songs
    folder: one leading `..` lands in the Songs folder, two
    land at the virtual root, three escape and the value lists
    nothing. CollapsePath (RageUtil.cpp:1855, via NormalizePath):
    `.` segments drop out, `dir/..` pairs collapse, a leading
    `../` is kept. GetDirListing then rejects any path still
    containing the substring `/..` (RageFileManager.cpp:503-563),
    so a segment merely starting with `..` — `..b.png`, `...` —
    lists nothing too, not just a literal `..` segment. A trailing
    slash leaves an empty last element, which the game's listing
    turns into the mask `*` (RageUtil_FileDB.cpp:597). A value that
    ends in `.` or `..` without a slash is not collapsible —
    CollapsePath only treats `./` and `../` specially, with the
    slash — so it lists nothing. An empty value collapses to the
    pack folder with the `*` mask.
    """
    text = value.replace("\\", "/")
    if text.split("/")[-1] in (".", ".."):
        return None
    trailing_slash = text.endswith("/")
    kept = ["Songs", pack_name]
    for part in text.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if kept and kept[-1] != "..":
                kept.pop()
            else:
                kept.append(part)
            continue
        kept.append(part)
    if "/.." in "/" + "/".join(kept):
        return None
    if trailing_slash or not text:
        return kept, "*"
    return kept[:-1], kept[-1]


def _explicit_banner_leaf(folders, banner_value, roots, listings=None,
                          root_dirs=None, archives=None):
    """The leaf of the first explicit-banner match, or None.

    The game's rule (issue #315): collapse the value, list the
    matches in the folder it names, take the first match's leaf.
    The collapse is over the whole `/Songs/<pack>/<value>` path
    (issue #334), so the folder the value names can sit above
    the pack folder: a value in the Songs folder lists every
    configured Songs root merged, and a value at the virtual
    root lists the engine's `/` mounts — the install root and
    the AdditionalFolders parents (StepMania.cpp:826-827) — when
    `root_dirs` gives them. Without `root_dirs` the root lists
    the song roots' parents merged instead, an approximation
    that also covers the user-data folder and the parents of
    additional song folders, which the engine does not mount at
    `/` (MountUserFilesystems mounts each subfolder separately,
    ArchHooks_Win32Static.cpp:66-103; additional song folders
    mount at `/Songs`, StepMania.cpp:828-831); it only matters
    for a `../../` value naming a file in such a parent. The
    engine's root listing also carries the mount names
    themselves (Songs, Save, ...) through its mountpoints
    driver (RageFileManager.cpp:274-301); the viewer does not
    model those. ZIP packages in the Packages folder are also
    mounted at `/` (StepMania.cpp:686, 837); when `archives`
    (library_archives.PackageArchives) is given, their names are
    merged into the listing at whatever directory the collapsed
    value names — root, Songs folder, pack folder, or a
    subfolder below any of those — through the one shared merge,
    filesystem spelling winning a case-only duplicate
    (Proposal 0033, issue #343). The step proceeds when either
    filesystem directories or archive entries exist at that
    directory, so a folder that exists only inside an archive
    still lists. The user-data subfolders at `/Themes`, `/Save`,
    and so on (ArchHooks_Win32Static.cpp:66-103) remain
    unmodeled, so a value naming a file inside one falls
    through instead of blocking — a wildcard reaching into a
    user-data subfolder can instead match the install folder's
    copy of that subfolder and pick a different name than the
    game. An empty listing (no match, or a value that
    still escapes after collapsing) means the explicit step
    yields nothing and the extension search runs, as for a
    missing plain value.
    """
    if not folders:
        return None
    pack = folders[0].name
    collapsed = _collapse_banner_value(banner_value, pack)
    if collapsed is None:
        return None
    dir_parts, mask = collapsed
    if (len(dir_parts) >= 2 and dir_parts[0].lower() == "songs"
            and dir_parts[1].lower() == pack.lower()):
        start = folders
        rest = dir_parts[2:]
    elif dir_parts and dir_parts[0].lower() == "songs":
        start = roots
        rest = dir_parts[1:]
    else:
        if root_dirs is not None:
            start = list(root_dirs)
        else:
            seen = set()
            start = []
            for root in roots:
                parent = Path(root).parent
                if parent not in seen:
                    seen.add(parent)
                    start.append(parent)
        rest = dir_parts
    dirs = []
    for folder in start:
        current = Path(folder)
        for part in rest:
            found = _find_in_dir(current, part, listings)
            if found is None or not found.is_dir():
                current = None
                break
            current = found
        if current is not None:
            dirs.append(current)
    groups = []
    for directory in dirs:
        entries = _list_dir(directory, listings)
        if entries is not None:
            groups.append(entries)
    if archives is not None:
        groups.append([entry.name
                       for entry in archives.listing(tuple(dir_parts))])
    wanted = mask.lower()
    for name in _merge_names(groups):
        if _star_match(name.lower(), wanted):
            return name
    return None


def _resolve_pack_banner_across(folders, banner_value, pack, roots,
                                listings=None, root_dirs=None,
                                archives=None):
    """The pack banner file for a pack's folders, or None.

    The engine's rule (SongManager.cpp:313, AddGroup — the explicit
    and extension listings are at 340-351): the explicit Banner=
    value first (a directory listing with the value as the pattern),
    then any *.png file in the pack folder, then *.jpg, *.jpeg,
    *.gif, *.bmp, then the same extensions for a file named after
    the pack beside the pack folder. The first match in that order
    wins. A match that is a folder, not a file, is a placeholder,
    not a banner — but only when no root holds it as a file
    (issue #316): the game opens the recorded path through the
    mounts in priority order, moving on when an open fails, so a
    folder in an earlier root does not block a file of the same
    name in a later root. That holds under the game's default
    ImageCache setting (LowResPreload); with ImageCache Off or
    Full the banner actor checks the path type first and a folder
    does block (Claude, PR #336). Microsoft's `_open`
    documentation lists EACCES when the path is a directory, so
    the directory-open inference has documentation behind it,
    but no run has confirmed it — this is the app's policy, the
    same inference the explicit step already rests on
    (issue #315). The pack folder is a merged view over the roots
    that hold it, so the extension steps run over one merged
    listing across the roots (issue #307), not root by root — a
    name that sorts first in the merged listing wins over a name
    in an earlier root. The beside-the-folder step looks in every
    root, not just the roots that hold the pack folder
    (issue #337): a file named after the pack beside where the
    pack folder would be counts even when that root holds no
    pack folder.
    """
    merged = _merged_listing(folders, listings)
    if banner_value:
        # Issue #315: the game records the leaf of the first match
        # of the collapsed value in the folder it names, and that
        # path is shown if a file of that name exists under the pack
        # folder. The collapse is over the whole
        # `/Songs/<pack>/<value>` path (issue #334), so the folder
        # the value names can sit above the pack folder. A value
        # that lists nothing falls through to the extension search,
        # as for a missing plain value; a leaf that is not a file
        # under the pack folder blocks it. The lookup takes the
        # first root where the leaf is a file: the game opens the
        # banner path through the mounts, moving on when an open
        # fails.
        leaf = _explicit_banner_leaf(folders, banner_value, roots,
                                     listings, root_dirs, archives)
        if leaf is not None:
            for folder in folders:
                match = _find_in_dir(folder, leaf, listings)
                if match is not None and match.is_file():
                    return match
            return None
    for ext in _BANNER_EXTENSIONS:
        for path in merged:
            if path.name.lower().endswith(ext.lower()):
                # Issue #316: the merged listing gives one name; the
                # first root where that name is a file wins. A folder
                # with no file anywhere still blocks.
                for folder in folders:
                    match = _find_in_dir(folder, path.name, listings)
                    if match is not None and match.is_file():
                        return match
                return None
    for ext in _BANNER_EXTENSIONS:
        # Issue #337: the beside step looks in every root, not
        # just the roots holding the pack folder — a root with no
        # pack folder still holds a file beside where it would be.
        blocked = False
        for root in roots:
            match = _find_in_dir(Path(root), pack + ext, listings)
            if match is None:
                continue
            if match.is_file():
                return match
            blocked = True
        if blocked:
            return None
    return None


def _pack_info_for(pack, roots, listings=None, root_dirs=None,
                   archives=None):
    """The PackInfo for one pack folder name, from the ordered roots.

    The pack folder is taken from the first root (in song_roots order,
    highest first) that holds it — the winning mount (G6: the later
    mount wins, same as for media). The Pack.ini is opened through
    the merged view, so the first root holding one wins, and a pack
    split across roots takes the winning mount's Pack.ini; when the
    first root's folder has none, a later root's is used. The banner
    search uses the same merged view. A folder found in no root is
    "Series unknown", never silently "No series".
    """
    folders = []
    for root in roots:
        candidate = Path(root) / pack
        if candidate.is_dir():
            folders.append(candidate)
    if not folders:
        return PackInfo(pack=pack, display_title=pack, sort_title=pack)
    folder = folders[0]
    pack_ini = None
    for candidate in folders:
        ini = _find_in_dir(candidate, "Pack.ini", listings)
        if ini is not None and ini.is_file():
            pack_ini = ini
            break
    pack_ini_found = pack_ini is not None
    fields = _read_pack_ini_file(pack_ini) if pack_ini_found else {}
    # The Version= gate (Group.cpp:87-93,142-147): only a non-empty
    # Version= lets the rest of the file be read. Any non-empty text
    # counts, even "abc". Without it the whole file is ignored, Series
    # included, and the pack carries the ignored hint.
    ignored = bool(pack_ini_found) and not fields.get("Version", "")
    if ignored:
        fields = {}
    series = fields.get("Series", "")
    display_title = fields.get("DisplayTitle", "") or pack
    sort_title = fields.get("SortTitle", "") or pack
    banner_value = fields.get("Banner", "")
    return PackInfo(
        pack=pack,
        series=series,
        display_title=display_title,
        sort_title=sort_title,
        banner=banner_value,
        series_banner=fields.get("SeriesBanner", ""),
        year=fields.get("Year", ""),
        folder=folder,
        folders=tuple(folders),
        pack_ini_found=pack_ini_found,
        pack_ini_ignored=ignored,
        banner_path=_resolve_pack_banner_across(
            folders, banner_value, pack, roots, listings, root_dirs,
            archives),
    )


def read_pack_data(pack_names, roots, root_dirs=None,
                   packages_dirs=None):
    """The pack → PackInfo mapping for the given packs and roots.

    A small Tk-free data function (Proposal 0025, D8): given the set
    of Pack values from the loaded rows and the ordered song roots, it
    returns what each pack's Pack.ini says and which banner the game
    would choose. It does not touch the snapshot, the table, or the
    filter. Pack.ini is read fresh each time, matching how the game
    only reads it at load/reload. Directory listings are cached for
    the duration of the read (issue #339): a directory is listed
    once and the result reused across packs and lookups, so a
    banner-less pack stops re-listing each Songs root per
    extension. The cache is created here and discarded with the
    call, so a later read sees a changed library. `root_dirs` is
    the engine's `/` mounts (library_media.root_mount_dirs); a
    `../../` value lists them, and without it the song roots'
    parents are listed instead (see _explicit_banner_leaf).
    `packages_dirs` is the Packages folders in mount-priority
    order (library_media.packages_dirs); one lazy
    PackageArchives is built for the read and discarded with it,
    so a library with no explicit Banner= values pays no archive
    walk (Proposal 0033).
    """
    listings = {}
    archives = PackageArchives(packages_dirs or ())
    return {pack: _pack_info_for(pack, roots, listings, root_dirs,
                                 archives)
            for pack in pack_names}


def resolve_series_banner(series, pack_infos):
    """The series banner file for a series, or None.

    The engine's rule (SongManager.cpp:399-413,834-857): the first
    pack in byte-order of folder name whose SeriesBanner value
    resolves (a directory listing finds an entry with that name, file
    or folder) wins. The named folder is the merged view over the
    pack's roots (issue #335): the first match in the merged listing
    wins, not the first root with a match. A value that resolves to a folder, or to a
    non-image file, counts as resolved — it blocks later packs — but
    shows a placeholder, not an image, so this returns None for it.
    When no pack supplies a working banner, the fallback is the
    alphabetically-first pack's ordinary banner, without skipping a
    bannerless first pack. `pack_infos` is the packs in this series.
    """
    ordered = sorted(
        [info for info in pack_infos if info.series == series],
        key=lambda info: info.pack)
    for info in ordered:
        if not info.series_banner or not info.folders:
            continue
        resolved = _resolve_in_dirs(info.folders, info.series_banner)
        if resolved is None:
            continue
        # It resolved, so later packs cannot supply one — but a folder
        # or a non-image file is a placeholder, not a banner.
        if resolved.is_file() and resolved.suffix.lower() in _BANNER_EXTENSIONS:
            return resolved
        return None
    if not ordered:
        return None
    return ordered[0].banner_path


def _ascii_upper(text):
    """The engine's MakeUpper for a sort key (StdString.h:38-43).

    MakeSortString (SongUtil.cpp:450-451) calls MakeUpper on a
    std::string, which takes the inline std::string& overload:
    toupper per byte in the "C" locale — ASCII a-z only. The
    g_UpperCase table (RageUtil.cpp:1406-1422) belongs to the
    two-argument char* overload, which a one-argument call cannot
    reach. So à-þ stay as they are (é stays é), and so do ß, ÷, ÿ,
    µ and everything above U+00FF. Python's str.upper() would turn
    ß into SS (two characters), ÿ into Ÿ, µ into Μ, and uppercase
    Greek and Cyrillic, none of which the engine does.
    """
    out = []
    for char in text:
        code = ord(char)
        if 0x61 <= code <= 0x7A:
            out.append(chr(code - 0x20))
        else:
            out.append(char)
    return "".join(out)


def make_sort_string(text):
    """The engine's MakeSortString (SongUtil.cpp:450-463).

    Upper-cases the string, drops one leading `.`, and prefixes `~`
    (char 126) when the first character is not A-Z or 0-9, so names
    starting with a symbol sort last. An empty string stays empty:
    the engine only prefixes `~` inside `if (s.size() > 0)`, so a
    song with no subtitle sorts before one with a subtitle.
    """
    upper = _ascii_upper(text or "")
    if not upper:
        return ""
    if upper.startswith("."):
        upper = upper[1:]
    if not upper or not (("A" <= upper[0] <= "Z")
                         or ("0" <= upper[0] <= "9")):
        return "~" + upper
    return upper


def pack_sort_key(info):
    """A pack's sort key in the game's order (SongUtil.cpp:946-975).

    `"1" + MakeSortString(series) + '\\x01' + MakeSortString(sort
    title)` for a pack with a series, `"1" + MakeSortString(sort
    title)` for a pack without one.
    """
    sort_title = make_sort_string(info.sort_title)
    if info.series:
        return "1" + make_sort_string(info.series) + "\x01" + sort_title
    return "1" + sort_title


@dataclasses.dataclass(frozen=True)
class SeriesGroup:
    """One run of packs under a series (or the no-series / unknown
    buckets) in the tree's order.

    series:  the Series text, "" for "No series", None for
             "Series unknown"
    packs:   the PackInfos in this group, in SortTitle order
    """
    series: object
    packs: tuple


def group_packs(pack_infos):
    """The packs grouped into series runs in the game's order.

    Sorts the packs by the engine's composite key, then groups by
    runs of equal Series — so case-variant series ("ITL Online" vs
    "ITL online") give repeated parent rows, not one merged group
    (D9, G2). Packs with no Series sit under one "No series" group,
    and packs whose folder was not found sit under one "Series
    unknown" group, after the series groups: the series are the
    primary organisation, the ungrouped packs follow, and the
    unfound packs are last as the "couldn't find" bucket.
    """
    series_packs = [info for info in pack_infos
                    if info.folder is not None and info.series]
    no_series = [info for info in pack_infos
                 if info.folder is not None and not info.series]
    unknown = [info for info in pack_infos if info.folder is None]
    groups = []
    for info in sorted(series_packs, key=pack_sort_key):
        if groups and groups[-1].series == info.series:
            groups[-1] = SeriesGroup(
                groups[-1].series, groups[-1].packs + (info,))
        else:
            groups.append(SeriesGroup(info.series, (info,)))
    by_sort_title = lambda info: make_sort_string(info.sort_title)
    if no_series:
        groups.append(SeriesGroup(
            "", tuple(sorted(no_series, key=by_sort_title))))
    if unknown:
        groups.append(SeriesGroup(
            None, tuple(sorted(unknown, key=by_sort_title))))
    return groups


@dataclasses.dataclass(frozen=True)
class SongEntry:
    """One song in the active view's order, with its chart rows.

    pack:        the pack folder name the song belongs to
    song_folder: the song folder (the "Course path" directory)
    rows:        the chart rows for that song, in the table's order
    """
    pack: str
    song_folder: str
    rows: tuple


def ordered_songs(rows, pack_data):
    """The songs in the active view's order, as SongEntries.

    A pure function over the filtered chart rows plus the pack map —
    the shared seam for the song-page Previous/Next accessor (issue
    #263): that accessor returns the active view's order, the table's
    in flat mode and the tree's in tree mode, and neither order is
    read back from a Treeview. Songs are grouped by song folder within
    each pack, ordered by the game's title rule (the transliterated
    main title, then the transliterated subtitle, through
    MakeSortString, ties by song file path, case-insensitively), using
    Title/Subtitle as the approximation — the cache keeps no
    transliterated fields (Proposal 0025 §4).
    """
    by_pack = {}
    for row in rows:
        by_pack.setdefault(row.get("Pack") or "", []).append(row)
    known_packs = [pack for pack in by_pack if pack in pack_data]
    groups = group_packs([pack_data[pack] for pack in known_packs])
    entries = []
    seen = set()
    for group in groups:
        for info in group.packs:
            seen.add(info.pack)
            entries.extend(_song_entries_for_pack(info.pack, by_pack))
    # Packs the pack map does not know (no Pack.ini read yet) keep
    # their rows, after the grouped packs, in Pack order.
    for pack in sorted(set(by_pack) - seen):
        entries.extend(_song_entries_for_pack(pack, by_pack))
    return entries


def _song_entries_for_pack(pack, by_pack):
    """A pack's songs as SongEntries, in the game's title order."""
    songs = {}
    for row in by_pack.get(pack, []):
        # "Course path" already is the song directory (the cache
        # reader strips the .sm filename), so it is the song key
        # as-is — stripping one more component would merge every
        # song in the pack into one entry.
        folder = row.get("Course path") or ""
        songs.setdefault(folder, []).append(row)
    return [SongEntry(pack=pack, song_folder=folder,
                      rows=tuple(songs[folder]))
            for folder in sorted(
                songs, key=lambda f: _song_sort_key(f, songs[f]))]


def _song_sort_key(folder, rows):
    """A song folder's sort key: the game's title rule.

    The transliterated main title, then the transliterated subtitle,
    through MakeSortString, ties by song folder path,
    case-insensitively — using Title/Subtitle as the approximation
    (the cache keeps no transliterated fields). The first row carries
    the song's title.
    """
    first = rows[0] if rows else {}
    return (make_sort_string(first.get("Title") or ""),
            make_sort_string(first.get("Subtitle") or ""),
            folder.lower())
