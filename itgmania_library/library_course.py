"""The .crs text format, plus the pure queue helpers behind the builder.

Proposal 0035 added the queue logic that needs no window: expanding a
playlist's ordered records into chart rows (expand_playlist) and
validating a queue against the library (validate_queue). Both live
here at layer 0 beside find_ambiguous_course_entries, taking records
and rows as data; difficulty_key moved down with them so the filter
(layer 2) and expansion share one difficulty comparison.
"""

from __future__ import annotations

import re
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


def format_new_course(title: str, song_lines: list[str], newline: str = "\n") -> str:
    """Build a complete new CRS document body (including a trailing newline)."""
    lines = [f"#COURSE:{title};", *song_lines]
    return newline.join(lines) + newline


def _contains_unsafe_course_text(value: str) -> bool:
    return "//" in value or any(char in value for char in COURSE_UNSAFE_CHARS)


def validate_course_fields(rows: list[dict], title: str | None = None) -> str | None:
    """Return a human-readable error if course fields are invalid, else None.

    When ``title`` is provided (not None), a blank title is rejected. Pass
    ``title=None`` to skip title checks (e.g. append flows that do not set one).

    Does not decide mixed-type policy; callers that care about mixed chart types
    should inspect the rows themselves after this returns None.
    """
    if title is not None:
        cleaned = title.strip()
        if not cleaned:
            return "Enter a title for this course."
        if _contains_unsafe_course_text(cleaned):
            return "Course titles cannot contain semicolons, colons, newlines, or '//' comment markers."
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

    kind: str       # empty | unsafe | mixed-types | ambiguous | duplicates | stale
    severity: str   # blocking | confirm | note
    message: str


def validate_queue(entries: list[dict],
                   library_rows: list[dict]) -> tuple[QueueIssue, ...]:
    """Validate a course queue against the library (Proposal 0035).

    The shared entry-validation seam: the builder's live preview
    renders these issues, and open-and-edit will reuse them. Course
    title/header validation is deliberately not here — appends need
    no title, and that check stays at save time. Issues come back
    blocking first, then confirm, then note, so a capped preview
    shows the most serious lines.
    """
    issues = []
    if not entries:
        issues.append(QueueIssue(
            "empty", "blocking", "Add at least one chart to the course."))
    else:
        error = validate_course_fields(entries)
        if error:
            issues.append(QueueIssue("unsafe", "blocking", error))
    types = mixed_chart_types(entries)
    if len(types) > 1:
        issues.append(QueueIssue(
            "mixed-types", "confirm",
            "Mixed chart types (" + ", ".join(types) + "): a .CRS entry "
            "stores the song and difficulty, not the chart type."))
    ambiguous = find_ambiguous_course_entries(entries, library_rows)
    if ambiguous:
        count = len(ambiguous)
        issues.append(QueueIssue(
            "ambiguous", "confirm",
            f"{count} entr{'y' if count == 1 else 'ies'} match"
            f"{'es' if count == 1 else ''} more than one chart in the "
            "library, so the .CRS line does not say which was picked."))
    identities = [_chart_identity(row) for row in entries]
    duplicates = len(identities) - len(set(identities))
    if duplicates:
        issues.append(QueueIssue(
            "duplicates", "note",
            f"{duplicates} duplicate chart(s) in the queue."))
    library_identities = {_chart_identity(row) for row in library_rows}
    stale = sum(1 for identity in identities
                if identity not in library_identities)
    if stale:
        issues.append(QueueIssue(
            "stale", "note",
            f"{stale} queued chart(s) changed or no longer in the library."))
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
            while index < len(text) and text[index] not in "\r\n":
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


__all__ = [
    "COURSE_UNSAFE_CHARS",
    "QueueIssue",
    "course_append_bytes",
    "course_song_line",
    "course_song_lines",
    "course_trailing_risk",
    "difficulty_key",
    "expand_playlist",
    "find_ambiguous_course_entries",
    "format_new_course",
    "mixed_chart_types",
    "parse_course_text",
    "validate_course_fields",
    "validate_queue",
]
