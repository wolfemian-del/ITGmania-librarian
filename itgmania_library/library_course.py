"""The .crs text format, plus the pure queue helpers behind the builder.

Proposal 0035 added the queue logic that needs no window: expanding a
playlist's ordered records into chart rows (expand_playlist) and
validating a queue against the library (validate_queue). Both live
here at layer 0 beside find_ambiguous_course_entries, taking records
and rows as data; difficulty_key moved down with them so the filter
(layer 2) and expansion share one difficulty comparison.

Proposal 0036 adds the course-document model beside them: parsing a
course file into document-anchored segments plus one node per entry,
serializing the shell back with the current queue rows, resolving
entries against the library, and comparing effective gain/mods/course
type against the open/save baseline. The segments partition the file
exactly, so an unchanged open/save is byte-identical.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import stat
import struct
import tempfile
from typing import NamedTuple


COURSE_UNSAFE_CHARS = (";", ":", "\r", "\n")


def difficulty_key(name) -> str:
    """The comparison key for a difficulty name: stripped and casefolded
    (issue #172), so "Hard", "hard" and "Hard " are one pick."""
    return str(name or "").strip().casefold()


def course_song_line(course_path: str, difficulty: str) -> str:
    """Format one #SONG entry for a CRS file."""
    return f"#SONG:{course_path}:{difficulty}:;"


def course_song_lines(rows: list[dict]) -> list[str]:
    """Format #SONG lines from chart rows that already carry Course path and Difficulty."""
    return [course_song_line(row["Course path"], row["Difficulty"]) for row in rows]


@dataclasses.dataclass(frozen=True)
class CourseDetails:
    """The editable course-level fields (Proposal 0037).

    Text fields are "" when absent, lives/gain 0, repeat False, and
    meter None when the course has no Regular custom meter — an
    explicit meter of 0 is a real override in the game, distinct
    from absence, so it is not the default here.
    """

    translit: str = ""
    scripter: str = ""
    description: str = ""
    banner: str = ""
    background: str = ""
    lives: int = 0
    repeat: bool = False
    meter: int | None = None
    gain: float = 0.0


# Canonical field order for inserted directives and fresh-course
# header lines (Proposal 0037): gain last, immediately before the
# first song, where it is the anchored pre-first-entry gain.
_DETAILS_FIELDS = (
    "translit", "scripter", "description", "banner", "background",
    "lives", "repeat", "meter", "gain",
)
_DETAILS_TAGS = {
    "translit": "COURSETRANSLIT",
    "scripter": "SCRIPTER",
    "description": "DESCRIPTION",
    "banner": "BANNER",
    "background": "BACKGROUND",
    "lives": "LIVES",
    "repeat": "REPEAT",
    "meter": "METER",
    "gain": "GAINSECONDS",
}
_DETAILS_DEFAULTS = CourseDetails()


def _float32(value: float) -> float:
    """Round a float through float32, as the game stores gain."""
    try:
        return struct.unpack("f", struct.pack("f", value))[0]
    except (OverflowError, struct.error):
        return float("inf") if value > 0 else float("-inf")


def format_course_gain(gain: float) -> str:
    """The shortest decimal that round-trips this float32 gain.

    Integral values write without a decimal point (60, not 60.0)
    and 0.1 writes as 0.1, never its float64 expansion, so a
    save/reopen cycle reads back the same value (Proposal 0037).
    """
    value = _float32(float(gain))
    if value != value or value in (float("inf"), float("-inf")) \
            or value < 0:
        # Unreachable through the dialog/parser; guard explicit.
        return "0"
    if value == 0:
        return "0"
    if float(value).is_integer() and abs(value) < 1e16:
        return str(int(value))
    for precision in range(1, 18):
        text = format(value, f".{precision}g")
        if _float32(float(text)) == value:
            return text
    return format(value, ".17g")


def _details_line(field: str, details: CourseDetails) -> str | None:
    """One canonical header line for a non-default field, or None."""
    value = getattr(details, field)
    if value == getattr(_DETAILS_DEFAULTS, field):
        return None
    tag = _DETAILS_TAGS[field]
    if field == "repeat":
        return "#REPEAT:yes;"
    if field == "meter":
        return f"#METER:Regular:{value};"
    if field == "gain":
        return f"#GAINSECONDS:{format_course_gain(value)};"
    if field == "lives":
        return f"#LIVES:{value};"
    return f"#{tag}:{str(value).strip()};"


def format_new_course(title: str, song_lines: list[str],
                      newline: str = "\n",
                      details: CourseDetails | None = None) -> str:
    """Build a complete new CRS document body (including a trailing newline).

    Non-default details emit one header line each in canonical
    order after #COURSE and before the songs (Proposal 0037);
    default details emit nothing, byte-identical to before.
    """
    lines = [f"#COURSE:{title};"]
    if details is not None:
        for field in _DETAILS_FIELDS:
            line = _details_line(field, details)
            if line is not None:
                lines.append(line)
    lines.extend(song_lines)
    return newline.join(lines) + newline


_ASCII_WHITESPACE = " \t\n\v\f\r"
_INT_PREFIX = re.compile(r"[ \t\n\v\f\r]*([+-]?[0-9]+)")
_FLOAT_PREFIX = re.compile(
    r"[ \t\n\v\f\r]*([+-]?(?:"
    r"inf(?:inity)?|nan(?:\([0-9A-Za-z_]*\))?|"
    r"0[xX](?:[0-9A-Fa-f]+(?:\.[0-9A-Fa-f]*)?|\.[0-9A-Fa-f]+)"
    r"(?:[pP][+-]?[0-9]+)?|"
    r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?))",
    re.IGNORECASE)


def engine_string_to_int(value: str) -> int:
    """The game's StringToInt: std::stoi prefix parsing (Proposal 0037).

    Optional ASCII whitespace and sign, leading ASCII digits,
    trailing junk ignored; no digits or overflow reads 0, as the
    engine's default on a stoi throw. ASCII-only classes: the game
    works on bytes, so a no-break space or an Arabic-Indic digit
    is "no digits" here too.
    """
    match = _INT_PREFIX.match(str(value))
    if not match:
        return 0
    number = int(match.group(1))
    if number > 2147483647 or number < -2147483648:
        return 0
    return number


def engine_string_to_float(value: str) -> float:
    """The game's StringToFloat: strtof prefix parsing (Proposal 0037).

    Prefix parse including hex-float and exponent forms, no
    conversion reads 0, non-finite results (nan/inf spellings and
    overflow) read 0, and the result is rounded through float32
    as the game stores it. One known divergence: a long decimal
    can double-round (Python double, then float32) one float32
    step from strtof's single rounding — irrelevant at
    course-gain magnitudes, recorded so nobody re-derives it.
    """
    match = _FLOAT_PREFIX.match(str(value))
    if not match:
        return 0.0
    text = match.group(1)
    try:
        if text.lstrip("+-").lower().startswith("0x"):
            sign = -1.0 if text.startswith("-") else 1.0
            number = sign * float.fromhex(text.lstrip("+-"))
        else:
            number = float(text)
    except (ValueError, OverflowError):
        return 0.0
    number = _float32(number)
    if number != number or number in (float("inf"), float("-inf")):
        return 0.0
    return number


def relative_course_path(path: str, folder: str) -> str | None:
    """An image path relative to the course folder, forward slashes.

    None when it cannot be relativized (a different Windows drive
    makes os.path.relpath raise): the format cannot represent an
    absolute path, so the caller refuses and keeps the field
    (Proposal 0037).
    """
    try:
        relative = os.path.relpath(path, folder)
    except ValueError:
        return None
    return relative.replace(os.sep, "/")


def _contains_unsafe_course_text(value: str) -> bool:
    # A trailing backslash escapes the terminating ';' in the
    # game's reader and swallows it into the value (Proposal 0037).
    return ("//" in value
            or any(char in value for char in COURSE_UNSAFE_CHARS)
            or value.strip().endswith("\\"))


def validate_course_title(title: str) -> str | None:
    """Return a human-readable error if a course title is invalid."""
    cleaned = title.strip()
    if not cleaned:
        return "Enter a title for this course."
    if _contains_unsafe_course_text(cleaned):
        return ("Course titles cannot contain semicolons, colons, "
                "newlines, '//' comment markers, or end with a "
                "backslash.")
    return None


def validate_course_fields(rows: list[dict], title: str | None = None) -> str | None:
    """Return a human-readable error if course fields are invalid, else None.

    When ``title`` is provided (not None), a blank title is rejected. Pass
    ``title=None`` to skip title checks (e.g. append flows that do not set one).

    Does not decide mixed-type policy; callers that care about mixed chart types
    should inspect the rows themselves after this returns None.
    """
    if title is not None:
        error = validate_course_title(title)
        if error:
            return error
    if not rows:
        return "Add at least one chart to the course."
    if any(not row.get("Course path") or not row.get("Difficulty") for row in rows):
        return "One or more selected charts are missing a song path or difficulty."
    if any(_contains_unsafe_course_text(str(row.get("Course path", ""))) for row in rows):
        return "Song paths cannot contain semicolons, colons, newlines, or '//' comment markers."
    if any(_contains_unsafe_course_text(str(row.get("Difficulty", ""))) for row in rows):
        return "Difficulties cannot contain semicolons, colons, newlines, or '//' comment markers."
    return None


def find_ambiguous_course_entries(entries: list[dict], library_rows: list[dict]) -> list[dict]:
    """Return the queued entries a .CRS line cannot pin to one specific chart.

    A #SONG line records only the song (its course path) and a difficulty word —
    not the chart type, and not which Edit chart. An entry is ambiguous when the
    library holds another chart the same line could equally mean:

    - a chart for the same song at the same difficulty in a different chart
      type, or
    - for an Edit entry, a second Edit chart for the same song and chart type
      (the line cannot say which Edit was picked).

    Entries come back in queue order, each distinct (path, difficulty, type)
    once, however many times it was queued. Difficulty and type comparisons
    ignore case, matching how the table's filters compare them.
    """
    by_song: dict[str, list[dict]] = {}
    for row in library_rows:
        by_song.setdefault(row.get("Course path", ""), []).append(row)

    def key_of(row):
        return (str(row.get("Difficulty", "")).strip().casefold(),
                str(row.get("Type", "")).strip().casefold())

    flagged = []
    seen = set()
    for entry in entries:
        identity = (entry.get("Course path", ""), *key_of(entry))
        if identity in seen:
            continue
        seen.add(identity)
        difficulty, chart_type = key_of(entry)
        sibling_keys = [key_of(sibling)
                        for sibling in by_song.get(entry.get("Course path", ""), [])]
        cross_type = any(diff == difficulty and other_type != chart_type
                         for diff, other_type in sibling_keys)
        same_type_edits = sum(1 for diff, other_type in sibling_keys
                              if diff == "edit" and other_type == chart_type)
        if cross_type or (difficulty == "edit" and same_type_edits > 1):
            flagged.append(entry)
    return flagged


def mixed_chart_types(entries: list[dict]) -> list[str]:
    """The distinct chart types in a queue, sorted (Proposal 0035).

    The one mixed-type rule: the validation preview and the save-time
    confirmation both read it, so they can never disagree about what
    counts as mixed. Blank types are ignored, as the save dialog
    always has.
    """
    return sorted({row.get("Type", "") for row in entries if row.get("Type")})


def _chart_identity(row: dict) -> tuple:
    """A queued chart's identity for duplicate/stale checks (Proposal 0035).

    Course path exact as stored, Type and Difficulty folded the way
    find_ambiguous_course_entries folds them, Chart exact — so two
    distinct Edit charts of one song are different identities, and
    one disappearing while the other remains reads as stale.
    """
    return (
        row.get("Course path", ""),
        str(row.get("Type", "")).strip().casefold(),
        difficulty_key(row.get("Difficulty", "")),
        row.get("Chart", ""),
    )


class QueueIssue(NamedTuple):
    """One validation-preview issue: what kind, how serious, what to say.

    Severity is today's save-time policy made predictable (Proposal
    0035): empty/unsafe block a save, mixed-types/ambiguous ask
    "save anyway?", duplicates/stale are notes that never prompt.
    """

    kind: str       # empty | unsafe | mixed-types | ambiguous | duplicates
    #               | stale | unresolved | random-pick | criteria | effect
    severity: str   # blocking | confirm | note
    message: str


def _row_node(row: dict):
    """The opened-entry node a queue row carries, or None (Proposal 0036)."""
    node = row.get("_course_entry")
    return node if isinstance(node, CourseEntry) else None


def validate_queue(entries: list[dict],
                   library_rows: list[dict]) -> tuple[QueueIssue, ...]:
    """Validate a course queue against the library (Proposal 0035).

    The shared entry-validation seam: the builder's live preview
    renders these issues, and open-and-edit reuses them. Course
    title/header validation is deliberately not here — appends need
    no title, and that check stays at save time. Issues come back
    blocking first, then confirm, then note, so a capped preview
    shows the most serious lines.

    Opened entries (rows carrying a CourseEntry node, Proposal 0036)
    are exempt from the unsafe-fields and stale checks — their raw
    text already sits in a file the game reads, and unresolved or
    random-pick entries are reported as their own notes. Duplicates
    among opened entries count by raw text; ambiguous opened entries
    still flag, read from the node's stored classification.
    """
    issues = []
    concrete = [row for row in entries if _row_node(row) is None]
    opened = [row for row in entries if _row_node(row) is not None]
    if not entries:
        issues.append(QueueIssue(
            "empty", "blocking", "Add at least one chart to the course."))
    elif concrete:
        error = validate_course_fields(concrete)
        if error:
            issues.append(QueueIssue("unsafe", "blocking", error))
    types = mixed_chart_types(entries)
    if len(types) > 1:
        issues.append(QueueIssue(
            "mixed-types", "confirm",
            "Mixed chart types (" + ", ".join(types) + "): a .CRS entry "
            "stores the song and difficulty, not the chart type."))
    ambiguous = find_ambiguous_course_entries(concrete, library_rows)
    ambiguous_opened = sum(
        1 for row in opened
        if _row_node(row).classification == "ambiguous")
    ambiguous_count = len(ambiguous) + ambiguous_opened
    if ambiguous_count:
        issues.append(QueueIssue(
            "ambiguous", "confirm",
            f"{ambiguous_count} entr"
            f"{'y' if ambiguous_count == 1 else 'ies'} match"
            f"{'es' if ambiguous_count == 1 else ''} more than one chart "
            "in the library, so the .CRS line does not say which was "
            "picked."))
    identities = [
        ("node", _row_node(row).raw) if _row_node(row) is not None
        else ("chart", _chart_identity(row))
        for row in entries]
    duplicates = len(identities) - len(set(identities))
    if duplicates:
        issues.append(QueueIssue(
            "duplicates", "note",
            f"{duplicates} duplicate chart(s) in the queue."))
    library_identities = {_chart_identity(row) for row in library_rows}
    stale = sum(1 for row in concrete
                if _chart_identity(row) not in library_identities)
    if stale:
        issues.append(QueueIssue(
            "stale", "note",
            f"{stale} queued chart(s) changed or no longer in the library."))
    for classification, kind, wording in (
            ("unresolved", "unresolved",
             "could not be matched to the library"),
            ("random-pick", "random-pick",
             "are random picks, chosen by the game"),
            ("criteria", "criteria",
             "are #SONGSELECT criteria entries")):
        count = sum(1 for row in opened
                    if _row_node(row).classification == classification)
        if count:
            issues.append(QueueIssue(
                kind, "note",
                f"{count} entr{'y' if count == 1 else 'ies'} {wording}."))
    severity_order = {"blocking": 0, "confirm": 1, "note": 2}
    issues.sort(key=lambda issue: severity_order[issue.severity])
    return tuple(issues)


def expand_playlist(records, library_rows, display_order_rows,
                    type_picks, difficulty_picks):
    """Expand a playlist's ordered records into chart rows (Proposal 0035).

    Returns (rows, unresolved): the chart rows to append, in playlist
    file order, and the raw lines that contributed nothing, in record
    order. Records are read duck-typed (kind/raw/derived, Proposal
    0034) and never mutated; row dicts are not mutated either.

    Chart choice is the filter's matching: Type exact, Difficulty by
    difficulty_key, OR within a pick set and AND across. An empty
    pick set means Any — no restriction on that dimension. A song
    record matches by casefolded Course path against its derived
    key and contributes every matching chart in display order. A
    wildcard record matches its pack exact-case and contributes the
    pack's songs kept together — distinct songs by first appearance
    among the rows matching the choice in display order (a
    non-matching chart must not decide a song's place), each song's
    matching charts in that song's display order — at the record's
    position. Sections add nothing. Duplicate occurrences and
    repeated wildcards expand again.
    """
    type_picks = frozenset(type_picks)
    difficulty_keys = frozenset(
        difficulty_key(pick) for pick in difficulty_picks)

    def matches(row):
        if type_picks and row.get("Type") not in type_picks:
            return False
        if difficulty_keys and difficulty_key(
                row.get("Difficulty", "")) not in difficulty_keys:
            return False
        return True

    # Display position per row, so a song's charts and a wildcard's
    # songs order by the table's sort. Rows are the same dicts the
    # table sorted, but an equal dict from elsewhere still finds its
    # place by identity; anything unlisted keeps library order last.
    position_by_id = {}
    position_by_identity = {}
    for index, row in enumerate(display_order_rows):
        position_by_id.setdefault(id(row), index)
        position_by_identity.setdefault(_chart_identity(row), index)
    fallback = len(display_order_rows)

    def position(row, library_index):
        if id(row) in position_by_id:
            return position_by_id[id(row)]
        return position_by_identity.get(
            _chart_identity(row), fallback + library_index)

    # Index once per expansion: by song (casefolded path) and by pack
    # (exact case), each list already in display order.
    by_song: dict[str, list] = {}
    by_pack: dict[str, list] = {}
    indexed = sorted(
        ((position(row, index), row)
         for index, row in enumerate(library_rows)),
        key=lambda pair: pair[0])
    for _, row in indexed:
        course_path = row.get("Course path")
        if isinstance(course_path, str) and course_path:
            by_song.setdefault(course_path.casefold(), []).append(row)
        pack = row.get("Pack")
        if isinstance(pack, str) and pack:
            by_pack.setdefault(pack, []).append(row)

    rows = []
    unresolved = []
    for record in records:
        if record.kind == "section":
            continue
        if record.kind == "song":
            chosen = [row for row in by_song.get(record.derived, [])
                      if matches(row)]
        elif record.kind == "wildcard":
            matching = [row for row in by_pack.get(record.derived, [])
                        if matches(row)]
            # Keep each song together: group the matching rows by
            # song, songs in first-appearance order among the
            # matching rows, charts in display order within a song.
            songs: dict[str, list] = {}
            for row in matching:
                songs.setdefault(row.get("Course path", ""), []).append(row)
            chosen = [row for song_rows in songs.values()
                      for row in song_rows]
        else:
            chosen = []
        if chosen:
            rows.extend(chosen)
        else:
            unresolved.append(record.raw)
    return rows, unresolved


def _strip_course_comments(text: str) -> str:
    """Return a copy of CRS text with ``//`` comments removed, for scanning only.

    ITGmania ignores everything from ``//`` to the end of the line. A backslash
    escapes the next character, so an escaped slash pair is not a comment,
    while a ``//`` following an escaped backslash still starts one. Newlines
    are kept, so the copy keeps the original line structure. Callers scan this
    copy but must write the original text/bytes when appending.
    """
    out = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            out.append(text[index:index + 2])
            index += 2
            continue
        if char == "/" and text[index + 1:index + 2] == "/":
            while index < len(text) and text[index] != "\n":
                index += 1
            continue
        out.append(char)
        index += 1
    return "".join(out)


def parse_course_text(text: str) -> dict:
    """Parse CRS text into title, ordered song entries, and trailing-risk info.

    Returns a dict with:
      title: str | None
      songs: list of {path, difficulty, raw} in file order
      trailing_risk: 'MODS' | 'GAINSECONDS' | None
      has_course: bool
    """
    text = _strip_course_comments(text)
    course_match = re.search(r"#COURSE\s*:([^;]*);", text, re.IGNORECASE)
    title = course_match.group(1).strip() if course_match else None
    songs = []
    for match in re.finditer(
        r"#SONG\s*:([^:;\r\n]*):([^:;\r\n]*)(?::([^;]*))?;", text, re.IGNORECASE
    ):
        songs.append({
            "path": match.group(1).strip(),
            "difficulty": match.group(2).strip(),
            "raw": match.group(0),
        })
    song_starts = list(re.finditer(r"#(?:SONG|SONGSELECT)\s*:", text, re.IGNORECASE))
    trailing_risk = None
    if song_starts:
        trailing_risk = course_trailing_risk(text)
    return {
        "title": title,
        "songs": songs,
        "trailing_risk": trailing_risk,
        "has_course": course_match is not None,
    }


def course_trailing_risk(text: str) -> str | None:
    """Return 'MODS' or 'GAINSECONDS' if that directive follows the last #SONG or #SONGSELECT, else None."""
    text = _strip_course_comments(text)
    songs = list(re.finditer(r"#(?:SONG|SONGSELECT)\s*:", text, re.IGNORECASE))
    if not songs:
        return None
    risky = re.search(r"#(MODS|GAINSECONDS)\s*:", text[songs[-1].end():], re.IGNORECASE)
    if not risky:
        return None
    return risky.group(1).upper()


def course_append_bytes(existing: bytes, song_lines: list[str]) -> bytes:
    """Validate an existing CRS and return only the bytes safe to append."""
    text = existing.decode("utf-8-sig")
    parsed = parse_course_text(text)
    scan_text = _strip_course_comments(text)
    has_entries = bool(re.search(r"#(?:SONG|SONGSELECT)\s*:", scan_text, re.IGNORECASE))
    if not parsed["has_course"] or not has_entries:
        raise ValueError("The selected file must contain #COURSE and at least one #SONG or #SONGSELECT entry.")
    risk = parsed["trailing_risk"]
    if risk:
        raise ValueError(
            f"This course ends with #{risk}, which may affect the chart entries being appended. "
            "The existing course was left unchanged. Remove or resolve that directive in the course file, then try again."
        )
    if not song_lines:
        raise ValueError("Add at least one chart before appending to a course.")

    newline = b"\r\n" if b"\r\n" in existing else b"\n"
    prefix = newline if existing and not existing.endswith((b"\n", b"\r")) else b""
    return prefix + newline.join(line.encode("utf-8") for line in song_lines) + newline


# --- The course-document model (Proposal 0036) ---------------------------
#
# A course file is parsed into document-anchored segments (course-level
# directives wherever they occur, a #GAINSECONDS before the first
# entry, header and trailer text) plus one CourseEntry node per entry
# carrying the raw text around it: prefix chunks, the raw directive,
# and its same-line suffix. Every character belongs to exactly one
# segment, so serializing the shell with the rows seeded from the
# parse reproduces the file byte for byte. Prefix/raw/suffix travel
# with the entry when it moves; anchored segments keep their original
# entry slot and are never deleted or duplicated with an entry. That
# preserves raw association, not effective gameplay state — the effect
# comparison below names changed gain/mods/course type instead.

COURSE_LEVEL_TAGS = frozenset({
    "COURSE", "COURSETRANSLIT", "SCRIPTER", "DESCRIPTION", "REPEAT",
    "BANNER", "BACKGROUND", "LIVES", "METER",
})

# The engine's old-style difficulty synonyms (OldStyleStringToDifficulty
# in Difficulty.cpp, v1.3.0), mapped to the library's difficulty names.
_DIFFICULTY_ALIASES = {
    "beginner": "beginner",
    "easy": "easy", "basic": "easy", "light": "easy",
    "medium": "medium", "another": "medium", "trick": "medium",
    "standard": "medium", "difficult": "medium",
    "hard": "hard", "ssr": "hard", "maniac": "hard", "heavy": "hard",
    "challenge": "challenge", "smaniac": "challenge",
    "expert": "challenge", "oni": "challenge",
    "edit": "edit",
}


@dataclasses.dataclass(frozen=True)
class AnchoredSegment:
    """Document-owned raw text, emitted at its original entry slot.

    slot is how many entries preceded the segment at parse (clamped to
    the current queue length at serialize); trailer segments carry
    slot=None and always emit after the last current entry. order is
    the segment's source offset, the key that interleaves it with the
    entry prefix chunks at its slot.
    """

    slot: int | None
    order: float
    text: str


@dataclasses.dataclass(frozen=True)
class CourseEntry:
    """One opened entry's node, carried in its queue row (Proposal 0036).

    prefix is a tuple of (order, text) chunks — the raw text since the
    previous entry's suffix ended, split where anchored segments sit
    inside it. raw is the directive text, suffix its same-line
    trailing text through the newline. classification is the stored
    resolution result (resolved / ambiguous / unresolved /
    random-pick / criteria), read by validation, append refusals, and
    the effect comparison rather than re-derived. following_hash
    fingerprints the text that followed the entry at open, so an
    unterminated entry whose following text changed can be repaired;
    None (a duplicate) always repairs. generated marks a duplicated
    node, whose text gets a joining newline like generated text.
    """

    entry_id: int
    prefix: tuple
    raw: str
    suffix: str
    kind: str               # "song" | "songselect"
    path: str = ""
    difficulty: str = ""
    criteria: str = ""
    classification: str = "unresolved"
    unterminated: bool = False
    following_hash: str | None = None
    generated: bool = False


@dataclasses.dataclass(frozen=True)
class DetailsOccurrence:
    """One editable course-level directive occurrence (Proposal 0037).

    span is the value field's trimmed span within its anchored
    segment's text, directive_span the whole directive's span
    there (meter clear deletes it), value the interpreted value
    as the game reads it. colon_less marks a '#LIVES;' shape whose
    rewrite must insert the missing colon. delete_range is the
    whole-text range meter clear removes: the directive alone, or
    its whole line when alone on it (computed at parse time from
    the whole text, never judged inside the segment).
    """

    field: str
    segment_order: float
    span: tuple
    directive_span: tuple
    value: object
    colon_less: bool = False
    delete_range: tuple | None = None


@dataclasses.dataclass(frozen=True)
class CourseDocument:
    """The document shell: anchored segments and title location only.

    Deliberately no entries field — parse_course_document returns the
    nodes separately, the builder seeds queue rows from them, and
    serialization reads nodes back out of the current rows, so the
    queue is the single source of truth for entries. details and
    occurrences are the parsed header values and their spans
    (Proposal 0037).
    """

    anchored: tuple
    bom: bool
    newline: str
    title: str
    title_segment_order: float | None
    title_span: tuple | None
    title_colon_less: bool = False
    details: CourseDetails = _DETAILS_DEFAULTS
    occurrences: tuple = ()


class _Directive(NamedTuple):
    name: str           # upper-cased directive name
    start: int          # offset of '#'
    end: int            # offset just past ';' (or the recovery point)
    value_start: int    # offset just past ':' (== end - 1 for '#NAME;')
    value_end: int      # offset of ';' (or the recovery point)
    terminated: bool


def _scan_directives(text: str) -> list[_Directive]:
    """Scan directives offset-preservingly (Proposal 0036).

    Recognition is pinned: '#' immediately followed by the name, names
    matched case-insensitively, a name must not be followed by another
    name character (#SONGFOO: is an unknown directive, not an entry),
    and ':' or ';' must follow the name immediately — the engine
    compares the name untrimmed, so '#SONG :...' is not a song to the
    game and is plain text here. Comments and backslash escapes are
    respected inside and outside values. A '#' that is the first
    non-blank character of a line while a value is open ends that
    value (the engine's MsdFile::ReadBuf recovery), so a missing ';'
    does not swallow the next directive. The two line rules differ,
    as in the game: that recovery treats both '\r' and '\n' as a
    line start, but a comment ends only at '\n', so a CR-only
    file's comment swallows the rest of the file here exactly as
    it does there while its missing-';' entries still recover.
    """
    directives = []
    index = 0
    length = len(text)
    while index < length:
        char = text[index]
        if char == "\\" and index + 1 < length:
            index += 2
            continue
        if char == "/" and text[index + 1:index + 2] == "/":
            while index < length and text[index] != "\n":
                index += 1
            continue
        if char != "#":
            index += 1
            continue
        name_end = index + 1
        while name_end < length and (
                text[name_end].isalnum() or text[name_end] == "_"):
            name_end += 1
        if name_end == index + 1 or name_end >= length or \
                text[name_end] not in ":;":
            index += 1
            continue
        name = text[index + 1:name_end].upper()
        if text[name_end] == ";":
            directives.append(_Directive(
                name, index, name_end + 1, name_end, name_end, True))
            index = name_end + 1
            continue
        value_start = name_end + 1
        cursor = value_start
        terminated = False
        in_comment = False
        # Only blanks seen since the last line break ('\r' or '\n').
        at_line_start = False
        while cursor < length:
            char = text[cursor]
            if in_comment:
                if char == "\n":
                    in_comment = False
                    at_line_start = True
                cursor += 1
                continue
            if char == "\\" and cursor + 1 < length:
                at_line_start = False
                cursor += 2
                continue
            if char == "/" and text[cursor + 1:cursor + 2] == "/":
                in_comment = True
                at_line_start = False
                cursor += 2
                continue
            if char == ";":
                terminated = True
                break
            if char == "#" and at_line_start:
                break
            if char in "\r\n":
                at_line_start = True
            elif char not in " \t":
                at_line_start = False
            cursor += 1
        end = cursor + 1 if terminated else cursor
        directives.append(_Directive(
            name, index, end, value_start, cursor, terminated))
        index = end
    return directives


def _directive_fields(text: str, directive: _Directive) -> list[tuple]:
    """A directive value's fields as (start, end) spans in text.

    Split on unescaped ':' outside comments. Field values are stripped
    for interpretation by the caller; raw text never is.
    """
    fields = []
    start = directive.value_start
    cursor = start
    in_comment = False
    while cursor < directive.value_end:
        char = text[cursor]
        if in_comment:
            if char == "\n":
                in_comment = False
            cursor += 1
            continue
        if char == "\\" and cursor + 1 < directive.value_end:
            cursor += 2
            continue
        if char == "/" and text[cursor + 1:cursor + 2] == "/":
            in_comment = True
            cursor += 2
            continue
        if char == ":":
            fields.append((start, cursor))
            start = cursor + 1
        cursor += 1
    fields.append((start, directive.value_end))
    return fields


def _field_value(text: str, span: tuple) -> str:
    """A field's interpreted value: comments stripped, then trimmed."""
    return _strip_course_comments(text[span[0]:span[1]]).strip()


def _numeric_field_value(text: str, span: tuple) -> str:
    """A numeric field's raw value for the engine helpers.

    Comments are stripped but whitespace is not: Python's
    Unicode-aware strip would skip a no-break space the game's
    byte-oriented parser stops at (PR #394 panel). The helpers
    skip ASCII whitespace themselves.
    """
    return _strip_course_comments(text[span[0]:span[1]])


def _field_span(text: str, span: tuple) -> tuple:
    """A field's trimmed span, ending before any trailing comment."""
    start, end = span
    cursor = start
    while cursor < end:
        if text[cursor] == "\\" and cursor + 1 < end:
            cursor += 2
            continue
        if text[cursor] == "/" and text[cursor + 1:cursor + 2] == "/":
            end = cursor
            break
        cursor += 1
    while start < end and text[start] in " \t\r\n":
        start += 1
    while end > start and text[end - 1] in " \t\r\n":
        end -= 1
    return (start, end)


def _suffix_end(text: str, raw_end: int, directive_starts: set) -> int:
    """Where same-line trailing text after a directive ends.

    Through the newline inclusive, or up to the next directive's '#'
    if one starts on the same line outside a comment — so a trailing
    comment stays with its entry and two directives on one line
    partition cleanly.
    """
    cursor = raw_end
    length = len(text)
    while cursor < length:
        char = text[cursor]
        if char == "/" and text[cursor + 1:cursor + 2] == "/":
            while cursor < length and text[cursor] != "\n":
                cursor += 1
            continue
        if char == "\\" and cursor + 1 < length:
            cursor += 2
            continue
        if char in "\r\n":
            if char == "\r" and text[cursor + 1:cursor + 2] == "\n":
                return cursor + 2
            return cursor + 1
        if char == "#" and cursor in directive_starts:
            return cursor
        cursor += 1
    return length


def _following_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


_TAG_FIELDS = {
    "COURSETRANSLIT": "translit",
    "SCRIPTER": "scripter",
    "DESCRIPTION": "description",
    "BANNER": "banner",
    "BACKGROUND": "background",
    "LIVES": "lives",
    "REPEAT": "repeat",
}


def _details_occurrences(text, directives, anchored, first_entry_start):
    """Occurrence records plus effective details (Proposal 0037).

    Every occurrence the dialog can edit: the eight course-level
    tags besides #COURSE, only Regular/bare #METER under the
    game's strict recognition, and only the anchored
    pre-first-entry #GAINSECONDS. Effective values are the last
    occurrence's, except repeat (any yes) and meter (last
    Regular/bare).
    """
    def segment_for(directive):
        for segment in anchored:
            start = segment.order
            if start <= directive.start < start + len(segment.text):
                return segment
        return None

    # First pass: which directives are recorded meter occurrences,
    # so alone-on-line can be judged against all of them at once.
    meter_directives = []
    for directive in directives:
        if directive.name != "METER":
            continue
        if text[directive.value_start - 1] != ":":
            continue  # colon-less #METER; is ignored by the game
        fields = _directive_fields(text, directive)
        if len(fields) not in (1, 2):
            continue
        if len(fields) == 2:
            name = _strip_course_comments(
                text[fields[0][0]:fields[0][1]])
            if name.casefold() != "regular":
                continue
        meter_directives.append(directive)

    def meter_delete_range(directive):
        # CR and LF are both line breaks (CR-only files, PR #394
        # panel): alone-on-line judged against either.
        line_start = max(text.rfind("\n", 0, directive.start),
                         text.rfind("\r", 0, directive.start)) + 1
        breaks = [at for at in (text.find("\n", directive.end),
                                text.find("\r", directive.end))
                  if at >= 0]
        if breaks:
            line_end = min(breaks) + 1
            # CRLF is one break: consume the LF completing the pair
            # (PR #394 Revision 1 panel).
            if text[line_end - 1] == "\r" and line_end < len(text) \
                    and text[line_end] == "\n":
                line_end += 1
        else:
            line_end = len(text)
        remaining = list(text[line_start:line_end])
        for other in meter_directives:
            for index in range(max(other.start, line_start),
                               min(other.end, line_end)):
                remaining[index - line_start] = " "
        if "".join(remaining).strip(" \t\r\n"):
            return (directive.start, directive.end)
        return (line_start, line_end)

    occurrences = []
    for directive in directives:
        colon_less = text[directive.value_start - 1] != ":"
        fields = _directive_fields(text, directive)
        if directive.name in _TAG_FIELDS:
            field = _TAG_FIELDS[directive.name]
            span = _field_span(text, fields[0])
            raw_value = _field_value(text, fields[0])
            if field == "lives":
                value = max(engine_string_to_int(
                    _numeric_field_value(text, fields[0])), 0)
            elif field == "repeat":
                value = "yes" in raw_value.casefold()
            else:
                value = raw_value
        elif directive.name == "METER":
            if directive not in meter_directives:
                continue
            field = "meter"
            span = _field_span(text, fields[-1])
            value = max(engine_string_to_int(
                _numeric_field_value(text, fields[-1])), 0)
        elif directive.name == "GAINSECONDS" \
                and directive.start < first_entry_start:
            field = "gain"
            span = _field_span(text, fields[0])
            value = max(engine_string_to_float(
                _numeric_field_value(text, fields[0])), 0.0)
        else:
            continue
        segment = segment_for(directive)
        if segment is None:
            continue
        base = segment.order
        occurrences.append(DetailsOccurrence(
            field=field,
            segment_order=segment.order,
            span=(span[0] - base, span[1] - base),
            directive_span=(directive.start - base,
                            directive.end - base),
            value=value,
            colon_less=colon_less and field != "meter",
            delete_range=(meter_delete_range(directive)
                          if field == "meter" else None),
        ))
    values = {}
    for occurrence in occurrences:
        if occurrence.field == "repeat":
            values["repeat"] = bool(
                values.get("repeat") or occurrence.value)
        else:
            values[occurrence.field] = occurrence.value
    return tuple(occurrences), CourseDetails(**values)


def parse_course_document(data: bytes) -> tuple[CourseDocument, list]:
    """Parse course bytes into a document shell plus entry nodes.

    Raises UnicodeDecodeError for a file that is not UTF-8 and
    ValueError for one with no #COURSE directive — both refused at
    open exactly as append refuses them today. A file with #COURSE
    and no entries opens as an empty queue of anchored segments only.
    """
    bom = data.startswith(b"\xef\xbb\xbf")
    text = data.decode("utf-8-sig")
    directives = _scan_directives(text)
    course_directives = [d for d in directives if d.name == "COURSE"]
    if not course_directives:
        raise ValueError(
            "The selected file does not contain a #COURSE directive, "
            "so it is not a readable course.")
    newline = "\n"
    first_break = text.find("\n")
    if first_break > 0 and text[first_break - 1] == "\r":
        newline = "\r\n"
    entry_directives = [d for d in directives
                        if d.name in ("SONG", "SONGSELECT")]
    directive_starts = {d.start for d in directives}
    first_entry_start = (entry_directives[0].start
                         if entry_directives else len(text))

    def is_anchored(directive):
        return (directive.name in COURSE_LEVEL_TAGS
                or (directive.name == "GAINSECONDS"
                    and directive.start < first_entry_start))

    # The header boundary: everything before the first entry is
    # anchored except from the first #MODS onward, or except the
    # comment lines directly above the first song when there is no
    # #MODS (Proposal 0036). Anchored directives inside the prefix
    # region (a #GAINSECONDS after the #MODS, course-level tags) stay
    # anchored; order keys preserve the unchanged byte sequence.
    if not entry_directives:
        prefix_start = len(text)
    else:
        mods = [d for d in directives
                if d.name == "MODS" and d.start < first_entry_start]
        if mods:
            prefix_start = mods[0].start
        else:
            line_start = text.rfind("\n", 0, first_entry_start) + 1
            prefix_start = line_start
            if text[line_start:first_entry_start].strip():
                prefix_start = first_entry_start
            else:
                cursor = line_start
                while cursor > 0:
                    prev_end = cursor - 1  # the newline itself
                    if prev_end > 0 and text[prev_end - 1] == "\r":
                        prev_end -= 1
                    prev_start = text.rfind("\n", 0, prev_end) + 1
                    if text[prev_start:prev_end].lstrip().startswith("//"):
                        prefix_start = prev_start
                        cursor = prev_start
                    else:
                        break

    anchored = []
    prefix_chunks: list[list] = [[] for _ in entry_directives]

    def split_region(start, end, slot, chunks):
        """Partition [start, end) into anchored segments and chunks.

        Anchored directives own their same-line suffix; the gaps are
        prefix chunks for the following entry (chunks None for the
        trailer, where gaps are anchored too — handled by the caller
        merging the whole trailer instead).
        """
        cursor = start
        for directive in directives:
            if directive.start < start or directive.start >= end:
                continue
            if not is_anchored(directive):
                continue
            if directive.start > cursor:
                chunks.append((cursor, text[cursor:directive.start]))
            seg_end = _suffix_end(text, directive.end, directive_starts)
            anchored.append(AnchoredSegment(
                slot, directive.start, text[directive.start:seg_end]))
            cursor = seg_end
        if end > cursor:
            chunks.append((cursor, text[cursor:end]))

    if not entry_directives:
        if text:
            anchored.append(AnchoredSegment(0, 0, text))
    else:
        if prefix_start > 0:
            anchored.append(AnchoredSegment(
                0, 0, text[:prefix_start]))
        split_region(prefix_start, first_entry_start, 0,
                     prefix_chunks[0])
        suffix_ends = []
        for directive in entry_directives:
            if directive.terminated:
                suffix_ends.append(_suffix_end(
                    text, directive.end, directive_starts))
            else:
                suffix_ends.append(directive.end)
        for index in range(len(entry_directives) - 1):
            split_region(suffix_ends[index],
                         entry_directives[index + 1].start,
                         index + 1, prefix_chunks[index + 1])
        trailer_start = suffix_ends[-1]
        if trailer_start < len(text):
            anchored.append(AnchoredSegment(
                None, trailer_start, text[trailer_start:]))

    # The title is the last #COURSE directive's first field, as the
    # game reads it; record which anchored segment holds its span.
    title_directive = course_directives[-1]
    title_field = _directive_fields(text, title_directive)[0]
    title_span = _field_span(text, title_field)
    title = _field_value(text, title_field)
    title_segment_order = None
    title_relative_span = None
    for segment in anchored:
        seg_start = segment.order
        seg_end = seg_start + len(segment.text)
        if seg_start <= title_directive.start < seg_end:
            title_segment_order = segment.order
            title_relative_span = (title_span[0] - seg_start,
                                   title_span[1] - seg_start)
            break

    entries = []
    for index, directive in enumerate(entry_directives):
        fields = _directive_fields(text, directive)
        suffix_end = suffix_ends[index] if entry_directives else 0
        if directive.name == "SONGSELECT":
            node = CourseEntry(
                entry_id=index,
                prefix=tuple(prefix_chunks[index]),
                raw=text[directive.start:directive.end],
                suffix=text[directive.end:suffix_end],
                kind="songselect",
                criteria=":".join(
                    _field_value(text, span) for span in fields),
                classification="criteria",
                unterminated=not directive.terminated,
                following_hash=_following_hash(text[suffix_end:]),
            )
        else:
            node = CourseEntry(
                entry_id=index,
                prefix=tuple(prefix_chunks[index]),
                raw=text[directive.start:directive.end],
                suffix=text[directive.end:suffix_end],
                kind="song",
                path=_field_value(text, fields[0]) if fields else "",
                difficulty=(_field_value(text, fields[1])
                            if len(fields) > 1 else ""),
                classification="unresolved",
                unterminated=not directive.terminated,
                following_hash=_following_hash(text[suffix_end:]),
            )
        entries.append(node)

    occurrences, details = _details_occurrences(
        text, directives, anchored, first_entry_start)
    document = CourseDocument(
        anchored=tuple(anchored), bom=bom, newline=newline,
        title=title, title_segment_order=title_segment_order,
        title_span=title_relative_span,
        title_colon_less=text[title_directive.value_start - 1] != ":",
        details=details, occurrences=occurrences)
    return document, entries


class _Piece(NamedTuple):
    kind: str           # "text" | "entry"
    text: str
    node: object = None
    join_before: bool = False
    source_start: float | None = None


def _details_rewrites(document, title_value, details):
    """Span rewrites, deletions, and insertions for a details edit.

    Returns (rewrites, deletions, insertions): rewrites maps a
    segment order to (start, end, replacement) spans in that
    segment's text; deletions are whole-text ranges (meter clear);
    insertions are (order key, text) slot-0 segments. Unchanged
    fields rewrite nothing whatever their spelling (Proposal 0037).
    """
    rewrites: dict = {}
    deletions: list = []
    insertions: list = []

    def rewrite(occurrence, replacement):
        if occurrence.colon_less:
            replacement = ":" + replacement
        rewrites.setdefault(occurrence.segment_order, []).append(
            (occurrence.span[0], occurrence.span[1], replacement))

    if (document.title_segment_order is not None
            and document.title_span is not None
            and title_value != document.title):
        replacement = title_value
        if document.title_colon_less:
            replacement = ":" + replacement
        rewrites.setdefault(document.title_segment_order, []).append(
            (document.title_span[0], document.title_span[1],
             replacement))
    if details is None:
        return rewrites, deletions, insertions
    parsed = document.details
    by_field: dict = {}
    for occurrence in document.occurrences:
        by_field.setdefault(occurrence.field, []).append(occurrence)
    for index, field in enumerate(_DETAILS_FIELDS):
        new_value = getattr(details, field)
        if field == "gain":
            new_value = _float32(float(new_value))
        if new_value == getattr(parsed, field):
            continue
        occurrences = by_field.get(field, [])
        default = getattr(_DETAILS_DEFAULTS, field)
        if field == "repeat":
            if new_value:
                if occurrences:
                    rewrite(occurrences[-1], "yes")
                else:
                    insertions.append(
                        (0.5 + index / 100,
                         "#REPEAT:yes;" + document.newline))
            else:
                for occurrence in occurrences:
                    if occurrence.value:
                        rewrite(occurrence, "no")
            continue
        if field == "meter" and new_value is None:
            # Union overlapping delete ranges: an in-directive
            # comment over a line break can make two directives'
            # whole-line ranges overlap without being identical,
            # and applying both would half-delete one (PR #394).
            ranges = sorted(
                occurrence.delete_range
                for occurrence in occurrences
                if occurrence.delete_range is not None)
            for start, end in ranges:
                if deletions and start <= deletions[-1][1]:
                    deletions[-1] = (
                        deletions[-1][0],
                        max(deletions[-1][1], end))
                else:
                    deletions.append((start, end))
            continue
        if new_value == default:
            # Cleared: every occurrence, so a shadowed earlier
            # duplicate cannot resurrect. Lives/gain write explicit
            # 0 (empty lives logs a stoi warning in the game).
            replacement = "0" if field in ("lives", "gain") else ""
            for occurrence in occurrences:
                rewrite(occurrence, replacement)
            continue
        if occurrences:
            if field == "gain":
                replacement = format_course_gain(new_value)
            elif field in ("lives", "meter"):
                replacement = str(new_value)
            else:
                replacement = str(new_value).strip()
            rewrite(occurrences[-1], replacement)
        else:
            line = _details_line(field, details)
            insertions.append(
                (0.5 + index / 100, line + document.newline))
    return rewrites, deletions, insertions


def _apply_rewrites(text, spans):
    """Apply (start, end, replacement) spans, descending, no overlap."""
    applied = []
    for start, end, replacement in sorted(
            spans, key=lambda span: span[0], reverse=True):
        if any(start < done_end and end > done_start
               for done_start, done_end in applied):
            # Overlapping rewrites are a model bug, never a
            # silent skip (PR #394 panel).
            raise AssertionError(
                f"overlapping course rewrites at {start}:{end}")
        text = text[:start] + replacement + text[end:]
        applied.append((start, end))
    return text


def _piece_text(text, source_start, segment_order, rewrites, deletions):
    spans = list(rewrites.get(segment_order, ()))
    if source_start is not None:
        for delete_start, delete_end in deletions:
            start = max(delete_start, source_start)
            end = min(delete_end, source_start + len(text))
            if start < end:
                spans.append((start - source_start,
                              end - source_start, ""))
    if spans:
        text = _apply_rewrites(text, spans)
    return text


def _ordered_pieces(document: CourseDocument, rows: list,
                    title: str | None,
                    details: CourseDetails | None = None) -> list[_Piece]:
    """The emission order: anchored segments and prefix chunks merged
    by order key at each slot, then the slot's entry; trailer last.

    Title and details span rewrites apply inside their segments
    (descending, so same-segment fields cannot shift each other);
    inserted details segments join slot 0 at fractional order keys
    with a joining newline whenever the previous text does not end
    in a line break (Proposal 0037).
    """
    title_value = document.title if title is None else title.strip()
    rewrites, deletions, insertions = _details_rewrites(
        document, title_value, details)
    pieces = []
    for slot in range(len(rows) + 1):
        items = []
        for segment in document.anchored:
            if segment.slot is None:
                continue
            if segment.slot == slot or (
                    slot == len(rows) and segment.slot > slot):
                text = _piece_text(
                    segment.text, segment.order, segment.order,
                    rewrites, deletions)
                items.append((segment.order, _Piece(
                    "text", text, source_start=segment.order)))
        if slot == 0:
            for order, text in insertions:
                items.append((order, _Piece(
                    "text", text, join_before=True)))
        node = _row_node(rows[slot]) if slot < len(rows) else None
        if node is not None:
            for order, chunk in node.prefix:
                text = _piece_text(
                    chunk, order, None, rewrites, deletions)
                items.append((order, _Piece(
                    "text", text, source_start=order)))
        items.sort(key=lambda item: item[0])
        slot_pieces = [piece for _order, piece in items]
        if node is not None and node.generated and slot_pieces:
            first = slot_pieces[0]
            if first.text and not first.text.startswith(("\n", "\r")):
                slot_pieces[0] = first._replace(join_before=True)
        pieces.extend(slot_pieces)
        if slot < len(rows):
            row = rows[slot]
            if node is not None:
                join = (node.generated and not node.prefix
                        and not node.raw.startswith(("\n", "\r")))
                pieces.append(_Piece(
                    "entry", node.raw + node.suffix, node, join))
            else:
                line = course_song_line(
                    str(row.get("Course path", "")),
                    str(row.get("Difficulty", "")))
                pieces.append(_Piece(
                    "entry", line + document.newline, None, True))
    for segment in document.anchored:
        if segment.slot is None:
            text = _piece_text(
                segment.text, segment.order, segment.order,
                rewrites, deletions)
            pieces.append(_Piece(
                "text", text, source_start=segment.order))
    return pieces


def _ends_in_open_comment(text: str) -> bool:
    """Whether text ends inside an open // comment (no newline after)."""
    line_start = text.rfind("\n") + 1
    tail = text[line_start:]
    cursor = 0
    while cursor < len(tail):
        if tail[cursor] == "\\" and cursor + 1 < len(tail):
            cursor += 2
            continue
        if tail[cursor] == "/" and tail[cursor + 1:cursor + 2] == "/":
            return True
        cursor += 1
    return False


def _repair_unterminated(raw: str) -> str:
    """Insert ';' after raw's last non-whitespace, non-comment char.

    Appending it to the raw text as-is would put it after the line
    break (changing the difficulty to "Hard\\n") or inside a trailing
    comment (leaving the entry unterminated) — Proposal 0036.
    """
    last_significant = -1
    cursor = 0
    in_comment = False
    while cursor < len(raw):
        char = raw[cursor]
        if in_comment:
            if char == "\n":
                in_comment = False
            cursor += 1
            continue
        if char == "\\" and cursor + 1 < len(raw):
            last_significant = cursor + 1
            cursor += 2
            continue
        if char == "/" and raw[cursor + 1:cursor + 2] == "/":
            in_comment = True
            cursor += 2
            continue
        if char not in " \t\r\n":
            last_significant = cursor
        cursor += 1
    if last_significant < 0:
        return raw + ";"
    return raw[:last_significant + 1] + ";" + raw[last_significant + 1:]


def serialize_course_document(document: CourseDocument, rows: list,
                              title: str | None,
                              details: CourseDetails | None = None) -> bytes:
    """Serialize the shell with the current queue rows and title.

    Anchored segments emit at their slots, entry nodes emit
    prefix/raw/suffix from the rows, node-less rows emit a generated
    #SONG line. The joining rule is stated about the output: if the
    text emitted so far ends inside an open // comment and anything
    follows, the document newline is inserted first, so a last-line
    comment cannot swallow the next song on a reorder. Generated text
    additionally gets a joining newline whenever the previous segment
    does not end with one. An unterminated entry whose following
    emitted text differs from what followed it at open gets its ';'
    repaired in. An unchanged document triggers none of these and
    round-trips byte-identical, BOM included.
    """
    pieces = _ordered_pieces(document, rows, title, details)
    out = ""
    for index, piece in enumerate(pieces):
        if not piece.text:
            continue
        if out and _ends_in_open_comment(out):
            out += document.newline
        elif (piece.join_before and out
                and not out.endswith(("\n", "\r"))):
            out += document.newline
        text = piece.text
        node = piece.node
        if piece.kind == "entry" and node is not None \
                and node.unterminated:
            following = "".join(
                later.text for later in pieces[index + 1:])
            if node.following_hash is None or \
                    _following_hash(following) != node.following_hash:
                text = _repair_unterminated(node.raw) + node.suffix
        out += text
    data = out.encode("utf-8")
    if document.bom:
        data = b"\xef\xbb\xbf" + data
    return data


_RANDOM_PICK = re.compile(
    r"^(BEST|WORST|GRADEBEST|GRADEWORST)\d+$")  # case-sensitive, as the game
_METER_RANGE = re.compile(r"^(\d+)\.\.(\d+)$")
_METER_SINGLE = re.compile(r"^\d+$")


def _difficulty_slot(name) -> str:
    """The difficulty slot a name means, aliases included."""
    key = difficulty_key(name)
    return _DIFFICULTY_ALIASES.get(key, key)


def resolve_course_entries(entries: list, library_rows: list) -> list:
    """Resolve opened entry nodes to display rows (Proposal 0036).

    Returns one row dict per node, the node attached under
    "_course_entry" with its classification stored on it. Matching
    mirrors the engine's spelling rules: path separators normalized
    and compared casefolded, difficulty compared through the alias
    table. Classification is by the first field: only *, Pack/*, and
    BEST/WORST/GRADEBEST/GRADEWORST<n> are random picks; a fixed or
    bare song with a meter value or range resolves, is ambiguous, or
    is unresolved like any other fixed song. Library rows are copied,
    never mutated.
    """
    by_path: dict[str, list] = {}
    by_bare: dict[str, list] = {}
    for row in library_rows:
        course_path = row.get("Course path")
        if isinstance(course_path, str) and course_path:
            by_path.setdefault(
                course_path.replace("\\", "/").casefold(), []).append(row)
            folder = course_path.replace("\\", "/").rsplit("/", 1)[-1]
            by_bare.setdefault(folder.casefold(), []).append(row)
        title = row.get("Title")
        if isinstance(title, str) and title:
            by_bare.setdefault(title.casefold(), []).append(row)

    rows = []
    for node in entries:
        if node.kind == "songselect":
            row = {"Pack": "", "Title": node.criteria, "Type": "",
                   "Difficulty": "", "Meter": "", "Time": ""}
            row["_course_entry"] = dataclasses.replace(
                node, classification="criteria")
            rows.append(row)
            continue
        selector = node.path.strip()
        normalized = selector.replace("\\", "/")
        is_random = (
            selector == "*"
            or _RANDOM_PICK.match(selector) is not None
            or (normalized.endswith("/*")
                and normalized.count("/") == 1
                and len(normalized) > 2))
        if is_random:
            row = {"Pack": "", "Title": f"Random pick — {selector}",
                   "Type": "", "Difficulty": node.difficulty,
                   "Meter": "", "Time": ""}
            row["_course_entry"] = dataclasses.replace(
                node, classification="random-pick")
            rows.append(row)
            continue
        if "/" in normalized:
            candidates = by_path.get(normalized.casefold(), [])
        else:
            seen = set()
            candidates = []
            for row in by_bare.get(normalized.casefold(), []):
                if id(row) not in seen:
                    seen.add(id(row))
                    candidates.append(row)
        difficulty = node.difficulty.strip()
        range_match = _METER_RANGE.match(difficulty)
        if range_match:
            low, high = int(range_match.group(1)), int(range_match.group(2))
            matches = [row for row in candidates
                       if _meter_in(row, low, high)]
        elif _METER_SINGLE.match(difficulty):
            meter = int(difficulty)
            matches = [row for row in candidates
                       if _meter_in(row, meter, meter)]
        else:
            slot = _difficulty_slot(difficulty)
            matches = [row for row in candidates
                       if _difficulty_slot(row.get("Difficulty", ""))
                       == slot]
        if len(matches) == 1:
            row = dict(matches[0])
            classification = "resolved"
        elif len(matches) > 1:
            row = dict(matches[0])
            # The file does not say which chart: Type and Chart blank,
            # Meter blank unless every match agrees. The library's
            # Course path and Difficulty stay, so the ambiguity
            # warning keys on them (Proposal 0036).
            row["Type"] = ""
            row["Chart"] = ""
            meters = {str(match.get("Meter", "")) for match in matches}
            if len(meters) > 1:
                row["Meter"] = ""
            classification = "ambiguous"
        else:
            pack = (normalized.split("/", 1)[0]
                    if "/" in normalized else "")
            row = {"Pack": pack, "Title": selector, "Type": "",
                   "Difficulty": node.difficulty, "Meter": "",
                   "Time": ""}
            classification = "unresolved"
        row["_course_entry"] = dataclasses.replace(
            node, classification=classification)
        rows.append(row)
    return rows


def _meter_in(row: dict, low: int, high: int) -> bool:
    try:
        meter = float(row.get("Meter"))
    except (TypeError, ValueError):
        return False
    return low <= meter <= high


def _row_identity(row: dict) -> tuple:
    """A queue row's stable identity for effect/changed comparisons."""
    node = _row_node(row)
    if node is not None:
        return ("entry", node.entry_id)
    if "_queue_id" in row:
        return ("queue", row["_queue_id"])
    return ("row", id(row))


def effect_snapshot(document: CourseDocument, rows: list,
                    details: CourseDetails | None = None) -> tuple:
    """Snapshot effective state keyed by entry identity (Proposal 0036).

    Returns (per_entry, course_type): per_entry maps each row's
    stable identity to (gain, pending mods), course_type is one of
    Endless / Oni / Survival / Nonstop.
    """
    gain = 0.0
    pending_mods: list[tuple] = []
    repeat = False
    lives = 0
    first_gain = None
    per_entry = {}
    # Walk slots in emission order, pairing each entry piece with its
    # row: pieces and rows advance together.
    pieces = _ordered_pieces(document, rows, document.title, details)
    row_index = 0
    for piece in pieces:
        if piece.kind == "text":
            for directive in _scan_directives(piece.text):
                fields = _directive_fields(piece.text, directive)
                value = _field_value(piece.text, fields[0])
                if directive.name == "GAINSECONDS":
                    gain = engine_string_to_float(
                        _numeric_field_value(piece.text, fields[0]))
                elif directive.name == "MODS":
                    # The whole directive, every TIME/LEN/END/MODS
                    # field: recording only the first field made
                    # directives sharing TIME look identical even
                    # when LEN or the mods differed (PR #392 panel).
                    pending_mods.append(tuple(
                        _field_value(piece.text, span)
                        for span in fields))
                elif directive.name == "REPEAT":
                    if "yes" in value.casefold():
                        repeat = True
                elif directive.name == "LIVES":
                    lives = max(engine_string_to_int(
                        _numeric_field_value(piece.text, fields[0])), 0)
            continue
        row = rows[row_index]
        row_index += 1
        node = _row_node(row)
        classification = node.classification if node else "resolved"
        entry_gain = 0.0 if classification == "criteria" else gain
        per_entry[_row_identity(row)] = (entry_gain, tuple(pending_mods))
        if classification != "unresolved":
            if first_gain is None:
                first_gain = entry_gain
            pending_mods = []
    if repeat:
        course_type = "Endless"
    elif lives > 0:
        course_type = "Oni"
    elif first_gain is not None and first_gain > 0:
        course_type = "Survival"
    else:
        course_type = "Nonstop"
    return per_entry, course_type


def adjust_effect_baseline(baseline: tuple, old_snapshot: tuple,
                           new_snapshot: tuple) -> tuple:
    """Delta-only effect re-baseline on applying details (0037).

    Each baseline entry's gain shifts by that entry's gain delta
    between the snapshots taken under the old and new details, and
    the baseline course type moves only when the old current type
    still equalled it — so a deliberate lives/gain change warns
    about nothing, and a description-only apply cannot forgive a
    warning earlier queue edits earned. Timed mods are untouched.
    """
    baseline_entries, baseline_type = baseline
    old_entries, old_type = old_snapshot
    new_entries, new_type = new_snapshot
    adjusted = {}
    for identity, (gain, mods) in baseline_entries.items():
        if identity in old_entries and identity in new_entries:
            gain = gain + (new_entries[identity][0]
                           - old_entries[identity][0])
        adjusted[identity] = (gain, mods)
    if old_type == baseline_type:
        baseline_type = new_type
    return adjusted, baseline_type


def effect_warning(document: CourseDocument, rows: list,
                   baseline: tuple,
                   details: CourseDetails | None = None) -> QueueIssue | None:
    """The confirm issue naming changed effect, or None (Proposal 0036).

    Compares each surviving entry's effective gain and timed mods
    against the open/save baseline snapshot, plus the course type.
    Added and duplicated entries have no baseline entry and are judged
    through the course type and their effect on survivors.
    """
    baseline_entries, baseline_type = baseline
    current_entries, current_type = effect_snapshot(
        document, rows, details)
    gain_changed = 0
    mods_changed = 0
    for identity, (gain, mods) in current_entries.items():
        if identity not in baseline_entries:
            continue
        base_gain, base_mods = baseline_entries[identity]
        if gain != base_gain:
            gain_changed += 1
        if mods != base_mods:
            mods_changed += 1
    parts = []
    if gain_changed:
        parts.append(
            f"Time bonus changed for {gain_changed} "
            f"song{'s' if gain_changed != 1 else ''}")
    if mods_changed:
        parts.append(
            f"timed mods changed for {mods_changed} "
            f"song{'s' if mods_changed != 1 else ''}")
    if current_type != baseline_type:
        if baseline_type == "Survival":
            parts.append("course is no longer Survival")
        else:
            parts.append(
                f"course type changed from {baseline_type} "
                f"to {current_type}")
    if not parts:
        return None
    message = "; ".join(parts) + "."
    message = message[0].upper() + message[1:]
    return QueueIssue("effect", "confirm", message)


def write_course_bytes_atomically(data: bytes, path: str) -> None:
    """Write course bytes atomically (Proposal 0036).

    A temporary file in the same directory — its name never ends in
    .crs, so the game cannot pick up a half-written course — flushed
    and fsynced, given the original's permission bits when
    overwriting, then os.replace'd over os.path.realpath(path), so
    saving through a symlink writes the target. A failure at any
    point leaves the original untouched and removes the temp file.
    """
    target = os.path.realpath(path)
    directory = os.path.dirname(target) or "."
    mode = None
    try:
        mode = stat.S_IMODE(os.stat(target).st_mode)
    except OSError:
        mode = None
    handle, temp_path = tempfile.mkstemp(
        dir=directory, prefix=".course-", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # mkstemp creates 0600; a brand-new course instead gets
        # what a plain create would give it, 0666 masked by the
        # process umask (0644 under the usual 022; Windows mode
        # bits do not carry this, and chmod there is harmless).
        if mode is None:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        os.chmod(temp_path, mode)
        os.replace(temp_path, target)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


__all__ = [
    "COURSE_LEVEL_TAGS",
    "COURSE_UNSAFE_CHARS",
    "AnchoredSegment",
    "CourseDetails",
    "CourseDocument",
    "CourseEntry",
    "DetailsOccurrence",
    "QueueIssue",
    "adjust_effect_baseline",
    "course_append_bytes",
    "course_song_line",
    "course_song_lines",
    "course_trailing_risk",
    "difficulty_key",
    "effect_snapshot",
    "engine_string_to_float",
    "engine_string_to_int",
    "format_course_gain",
    "effect_warning",
    "expand_playlist",
    "find_ambiguous_course_entries",
    "format_new_course",
    "mixed_chart_types",
    "parse_course_document",
    "parse_course_text",
    "relative_course_path",
    "resolve_course_entries",
    "serialize_course_document",
    "validate_course_fields",
    "validate_course_title",
    "validate_queue",
    "write_course_bytes_atomically",
]
