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
import difflib
import hashlib
import math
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


def course_song_line(course_path: str, difficulty: str,
                     settings=None) -> str:
    """Format one #SONG entry for a CRS file.

    With non-default third-field settings (Proposal 0038) the
    canonical third field is written — secret keyword,
    nodifficult, award, then mods; default settings generate
    today's bytes exactly.
    """
    third = _third_field_text(settings) if settings else ""
    return f"#SONG:{course_path}:{difficulty}:{third};"


def course_song_lines(rows: list[dict]) -> list[str]:
    """Format generated lines from chart rows (Proposal 0038).

    Per row: an optional #GAINSECONDS line, an optional
    canonical #MODS line (stage 2), and the #SONG line. Rows
    read settings
    through row_entry_settings, so a
    row with no _entry_settings key generates today's single
    line byte-identical.
    """
    lines = []
    for row in rows:
        settings = row_entry_settings(row)
        if settings.gain is not None:
            lines.append(
                f"#GAINSECONDS:{format_course_gain(settings.gain)};")
        if settings.attacks:
            lines.append(canonical_mods_line(settings.attacks))
        lines.append(course_song_line(
            row["Course path"], row["Difficulty"], settings))
    return lines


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


# --- Per-entry settings (Proposal 0038) ------------------------------
# One frozen value rides on the queue row; parse records ride on
# the opened node. Stage 1 edits the third field and mid-course
# gain and timed attacks (stage 2).

_ENTRY_TRIM = " \t\r\n"


def _ascii_fold(text: str) -> str:
    """Fold A-Z only, as the game's byte-oriented compares do."""
    return "".join(
        chr(ord(char) + 32) if "A" <= char <= "Z" else char
        for char in text)


@dataclasses.dataclass(frozen=True)
class TimedAttack:
    """One timed #MODS attack (Proposal 0038).

    start/length are float32-normalized as the game stores them;
    a no-TIME attack's -10000 sentinel displays as start 0 while
    an END=-without-TIME length keeps its true value. mods is
    the canonical token join.
    """

    start: float = 0.0
    length: float = 0.0
    mods: str = ""


@dataclasses.dataclass(frozen=True)
class EntrySettings:
    """The editable per-entry settings (Proposal 0038).

    secret is None (the entry's default), "show", or "hide";
    award None means the theme decides, 0 is a real value;
    gain None inherits the sticky time bonus, 0.0 writes a
    bonus of zero from here. attacks holds only the attacks
    the user controls; preserved attacks stay on the node.
    """

    secret: str | None = None
    no_difficult: bool = False
    award: int | None = None
    mods: str = ""
    gain: float | None = None
    attacks: tuple = ()


_DEFAULT_SETTINGS = EntrySettings()


def row_entry_settings(row: dict) -> EntrySettings:
    """A row's settings; an absent key means all-default.

    Fresh rows are library dicts shared with the main table, so
    no add path writes the key into one — only applying the
    Entry settings modal writes it, onto a copy (Proposal 0038).
    """
    settings = row.get("_entry_settings")
    return settings if isinstance(settings, EntrySettings) \
        else _DEFAULT_SETTINGS


def entry_secret_default(path: str) -> str:
    """Whether an entry is "shown" or "hidden" by default.

    The engine's check order: an exact-case BEST/WORST/
    GRADEBEST/GRADEWORST prefix is a shown random pick; any
    other path ending in * is secret; everything else shown.
    """
    selector = str(path or "").strip()
    if selector.startswith(
            ("BEST", "WORST", "GRADEBEST", "GRADEWORST")):
        return "shown"
    if selector.endswith("*"):
        return "hidden"
    return "shown"


_KEYWORD_CONTROLS = {
    "showcourse": "the contents-list Show choice",
    "noshowcourse": "the contents-list Hide choice",
    "nodifficult": "the locked-difficulty checkbox",
}


# --- Created special entries (Proposal 0041) ---------------------
# A created random/ranked pick is a node-less queue row carrying
# this frozen marker beside its canonical selector. The marker
# is the authority for validation and reload; the selector is
# derived from it by special_entry_selector, never re-derived
# from row text to decide whether a row is special.

SPECIAL_ENTRY_KINDS = (
    "random", "pack-random", "most-played", "least-played",
    "best-grades", "worst-grades",
)
_RANKED_SPECIAL_KINDS = (
    "most-played", "least-played", "best-grades", "worst-grades")
_SPECIAL_SELECTOR_PREFIXES = {
    "most-played": "BEST",
    "least-played": "WORST",
    "best-grades": "GRADEBEST",
    "worst-grades": "GRADEWORST",
}
_RANKED_PREFIX_KINDS = {
    prefix: kind
    for kind, prefix in _SPECIAL_SELECTOR_PREFIXES.items()}
_SPECIAL_DIFFICULTY_NAMES = (
    "Beginner", "Easy", "Medium", "Hard", "Challenge")
_SPECIAL_RANDOM_DIFFICULTY_NAMES = (
    *_SPECIAL_DIFFICULTY_NAMES, "Edit")
_METER_TEXT = re.compile(r"([0-9]+)(?:\.\.([0-9]+))?")


@dataclasses.dataclass(frozen=True)
class SpecialEntry:
    """One created special entry's marker (Proposal 0041).

    kind is one of SPECIAL_ENTRY_KINDS; pack carries the exact
    group name for pack-random only, rank the 1-501 rank for
    the ranked kinds only. The other fields stay at their
    defaults, so the value is the complete thing a later queue
    persistence step must store beside the difficulty text.
    """

    kind: str
    pack: str = ""
    rank: int | None = None


def special_entry_selector(special: SpecialEntry) -> str:
    """The canonical selector a marker writes (Proposal 0041)."""
    if special.kind == "random":
        return "*"
    if special.kind == "pack-random":
        return f"{special.pack}/*"
    prefix = _SPECIAL_SELECTOR_PREFIXES.get(special.kind, "")
    return f"{prefix}{special.rank}"


def special_pack_error(pack) -> str | None:
    """Why a pack name cannot be written as ``<pack>/*``, or None.

    No spelling survives for these shapes (Proposal 0041
    section 3): the unsafe-text shapes, a blank name, leading
    whitespace of any kind (this builder's field reader strips
    every Unicode space, so a name starting with one reopens
    without it -- `` BEST Mix/*`` and an ideographic-space
    ``WORST/*`` alike -- while the game does not trim the
    selector; a trailing space survives inside the selector,
    before ``/*``, and is allowed), a first non-space/tab
    ``#``, and an exact-case ranked prefix, which the engine
    reads as a ranked pick before it reaches the group-random
    branch. A path separator is also refused: it would make
    the selector three pieces, which the game drops when no
    group matches the first piece and otherwise loads with no
    pack restriction.
    """
    if not isinstance(pack, str) or not pack.strip():
        return "Choose a pack for the random pick."
    if pack[:1].isspace():
        return ("That pack name starts with whitespace, which "
                "this builder would lose when it reopens the "
                "course, so it cannot be written safely.")
    if "/" in pack or "\\" in pack:
        return ("That pack name contains a path separator, so "
                "the game would not read it as one pack.")
    if _contains_unsafe_course_text(pack):
        return ("That pack name contains a semicolon, colon, "
                "newline, or '//', or ends with a backslash, so "
                "the game would misread the entry.")
    if pack.lstrip(" \t").startswith("#"):
        return ("That pack name starts with '#', which the game "
                "misreads at the start of an entry, so it cannot "
                "be written safely.")
    if pack.startswith(
            ("BEST", "WORST", "GRADEBEST", "GRADEWORST")):
        return ("That pack name starts with a ranked-pick word "
                "(BEST, WORST, GRADEBEST, or GRADEWORST), so "
                "the game would read the entry as a ranked "
                "pick, not a random song from the pack.")
    return None


def _special_difficulty_error(special, difficulty_text):
    """The difficulty-text refusal for a kind, or None."""
    if not isinstance(difficulty_text, str) \
            or not difficulty_text:
        return "Choose a difficulty for the special entry."
    if special.kind in _RANKED_SPECIAL_KINDS:
        if difficulty_text not in _SPECIAL_DIFFICULTY_NAMES:
            return ("Ranked picks take a named difficulty "
                    "(Beginner to Challenge) in this version.")
        return None
    if difficulty_text in _SPECIAL_RANDOM_DIFFICULTY_NAMES:
        return None
    match = _METER_TEXT.fullmatch(difficulty_text)
    if match is None:
        return ("Choose a difficulty name, a meter, or a "
                "meter range for the special entry.")
    digits = [group.lstrip("0") or "0"
              for group in match.groups() if group is not None]
    if any(len(group) > 2 for group in digits):
        return "Meters must be whole numbers from 1 to 99."
    low = int(digits[0])
    high = int(digits[-1])
    if not 1 <= low <= 99 or not 1 <= high <= 99:
        return "Meters must be whole numbers from 1 to 99."
    if low > high:
        return ("The meter range starts above where it ends; "
                "swap the two meters.")
    return None


def special_entry_error(special, difficulty_text) -> str | None:
    """Why a marker/difficulty pair cannot be written, or None.

    The one rule set behind the creation dialog and the
    validation backstop (Proposal 0041 sections 3 and 4.4):
    kind-specific fields, the rank bound revalidated here
    rather than trusted from a creation helper, pack safety,
    and the ranked-difficulty restriction.
    """
    if not isinstance(special, SpecialEntry):
        return "That special entry is not in a form that can be saved."
    if special.kind not in SPECIAL_ENTRY_KINDS:
        return "That special entry kind cannot be saved."
    if special.kind == "random":
        if special.pack or special.rank is not None:
            return "That random entry carries a pack or rank it should not."
    elif special.kind == "pack-random":
        if special.rank is not None:
            return "That pack-random entry carries a rank it should not."
        error = special_pack_error(special.pack)
        if error:
            return error
    else:
        if special.pack:
            return "That ranked entry carries a pack it should not."
        if isinstance(special.rank, bool) \
                or not isinstance(special.rank, int) \
                or not 1 <= special.rank <= 501:
            return "Rank must be a whole number from 1 to 501."
    return _special_difficulty_error(special, difficulty_text)


def special_entry_row(special: SpecialEntry,
                      difficulty_text: str) -> dict:
    """The queue row for a created special entry (Proposal 0041).

    Node-less, with the canonical selector in Course path and
    the opened-entry display label, so save-new, append, entry
    settings, duplicate, and undo use the existing paths.
    Raises ValueError naming the refusal for a pair the dialog
    must not write.
    """
    error = special_entry_error(special, difficulty_text)
    if error:
        raise ValueError(error)
    selector = special_entry_selector(special)
    return {
        "Pack": "",
        "Title": f"Random pick — {selector}",
        "Type": "",
        "Difficulty": difficulty_text,
        "Meter": "",
        "Time": "",
        "Course path": selector,
        "_special_entry": special,
    }


def row_special_entry(row: dict):
    """A row's created-special marker, or None (Proposal 0041)."""
    special = row.get("_special_entry")
    return special if isinstance(special, SpecialEntry) else None


def _special_row_error(row: dict) -> str | None:
    """The backstop refusal for a marked row, or None.

    None also when the row carries no marker at all; callers
    distinguish the three cases by the key's presence.
    """
    if "_special_entry" not in row:
        return None
    special = row.get("_special_entry")
    error = special_entry_error(special, row.get("Difficulty"))
    if error:
        return error
    if row.get("Course path") != special_entry_selector(special):
        return ("That special entry's selector does not match "
                "its kind, so it cannot be saved safely.")
    return None


def parse_special_rank(text):
    """Rank input as (rank, None) or (None, message)."""
    cleaned = str(text or "").strip()
    if not re.fullmatch(r"[0-9]+", cleaned):
        return None, "Rank must be a whole number from 1 to 501."
    digits = cleaned.lstrip("0") or "0"
    if len(digits) > 3:
        return None, "Rank must be a whole number from 1 to 501."
    rank = int(digits)
    if not 1 <= rank <= 501:
        return None, "Rank must be a whole number from 1 to 501."
    return rank, None


def special_meter_text(low_text, high_text):
    """Meter-range input as (difficulty text, None) or an error."""
    values = []
    for text in (low_text, high_text):
        cleaned = str(text or "").strip()
        if not re.fullmatch(r"[0-9]+", cleaned):
            return None, "Meters must be whole numbers from 1 to 99."
        digits = cleaned.lstrip("0") or "0"
        if len(digits) > 2:
            return None, "Meters must be whole numbers from 1 to 99."
        value = int(digits)
        if not 1 <= value <= 99:
            return None, "Meters must be whole numbers from 1 to 99."
        values.append(value)
    low, high = values
    if low > high:
        return None, ("The meter range starts above where it "
                      "ends; swap the two meters.")
    return (str(low) if low == high else f"{low}..{high}"), None


def special_pack_names(library_rows) -> list:
    """Pack names for the picker, first-seen order (Proposal 0041).

    Exact-case deduplication only: case-variant packs are
    distinct groups to the game and both stay listed. Blank
    pack names are excluded.
    """
    names = []
    seen = set()
    for row in library_rows:
        pack = row.get("Pack")
        if not isinstance(pack, str) or not pack.strip():
            continue
        if pack not in seen:
            seen.add(pack)
            names.append(pack)
    return names


def special_rank_hint(special, library_rows) -> str | None:
    """The creation hint for an over-large rank, or None.

    Quiet with no library loaded: an empty library_rows cannot
    be told from a not-yet-loaded one, and warning on every
    rank against a count of zero would misread an unloaded
    library as a small one (Proposal 0041 section 4.1). The
    count is distinct songs, not chart rows, and the wording
    is approximate because the matching pool for the chosen
    difficulty is smaller than the whole library.
    """
    if not isinstance(special, SpecialEntry) \
            or special.kind not in _RANKED_SPECIAL_KINDS \
            or isinstance(special.rank, bool) \
            or not isinstance(special.rank, int):
        return None
    rows = list(library_rows)
    if not rows:
        return None
    songs = len({row.get("Course path") for row in rows
                 if row.get("Course path")})
    if special.rank <= songs:
        return None
    pool = ("The pool of songs with a matching chart is "
            "smaller than the whole library, so a smaller rank "
            "can still be skipped when the course is played.")
    if special.kind in ("most-played", "least-played") \
            and special.rank > songs + 1:
        return (
            f"This library has about {songs} songs. On a "
            "library this size the game leaves this pick out "
            "when it loads the course, and may keep leaving it "
            "out after songs are added, until its course cache "
            f"is cleared. {pool}")
    return (
        f"This library has about {songs} songs. On a library "
        "this size this pick loads but cannot resolve until "
        f"enough matching songs exist. {pool}")


def special_entry_report(special, difficulty_text) -> str:
    """The status line for a created special entry."""
    names = {
        "random": "random song",
        "pack-random": f"random song from {special.pack}",
        "most-played": f"most-played #{special.rank}",
        "least-played": f"least-played #{special.rank}",
        "best-grades": f"best-grades #{special.rank}",
        "worst-grades": f"worst-grades #{special.rank}",
    }
    return f"Added {names[special.kind]} ({difficulty_text})."


def normalize_entry_mods(text: str, timed: bool = False):
    """Canonical mods join, or an error naming the problem.

    Returns (canonical, None) or (None, message). Format
    validation only (Proposal 0038): characters that would
    break the format or be silently reinterpreted are refused,
    and keyword tokens are refused naming the control that
    owns them. Tokens split on commas, trim exactly space,
    tab, CR, and LF, and keep their case — a vertical-tab or
    no-break-space prefix is not trimmed into a keyword, as
    in the game. Bare "award" stays a legal mod.
    """
    text = str(text or "")
    for char, name in ((";", "semicolons"), (":", "colons"),
                       ("#", "'#'"), ("\r", "newlines"),
                       ("\n", "newlines"),
                       ("\\", "backslashes")):
        if char in text:
            return None, f"Mods cannot contain {name}."
    if "//" in text:
        return None, "Mods cannot contain '//' comment markers."
    if timed and "=" in text:
        return None, (
            "Timed mods cannot contain '='; the game would "
            "truncate the mod string there.")
    tokens = []
    for raw in text.split(","):
        token = raw.strip(_ENTRY_TRIM)
        if not token:
            continue
        folded = _ascii_fold(token)
        if folded in _KEYWORD_CONTROLS:
            return None, (
                f"'{token}' is set with "
                f"{_KEYWORD_CONTROLS[folded]}, not typed as a mod.")
        if len(folded) > 5 and folded.startswith("award"):
            return None, (
                f"'{token}' is set with the Award lives field, "
                "not typed as a mod.")
        tokens.append(token)
    return ", ".join(tokens), None


def canonical_mods_line(attacks) -> str:
    """One canonical #MODS directive (Proposal 0038 stage 2).

    Explicit TIME=/LEN= per group, in source order, numbers
    in format_course_gain's shortest float32 form.
    """
    groups = "".join(
        f":TIME={format_course_gain(attack.start)}"
        f":LEN={format_course_gain(attack.length)}"
        f":MODS={attack.mods}"
        for attack in attacks)
    return f"#MODS{groups};"


_ATTACK_NUMBER = re.compile(
    r"[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?"
    r"|\.[0-9]+(?:[eE][+-]?[0-9]+)?")


def timed_attack_from_input(start_text, length_text, mods_text):
    """Validate attack fields into a TimedAttack, or an error.

    Returns (attack, None) or (None, message). Start/length
    use the details number grammar (plain decimal, optional
    exponent; no sign, inf/nan, or hex) and must fit a finite
    float32, so an out-of-range value is rejected rather
    than serialized as TIME=0. Length must be positive for
    an added or edited attack; mods must be non-empty and
    pass the timed format rules (Proposal 0038 stage 2).
    """
    values = []
    for label, text in (("Start", start_text),
                        ("Length", length_text)):
        cleaned = str(text or "").strip()
        if not _ATTACK_NUMBER.fullmatch(cleaned):
            return None, (
                f"Attack {label.lower()} must be a "
                "non-negative number of seconds.")
        value = float(cleaned)
        if value > 3.4028235e38:
            return None, (
                f"Attack {label.lower()} is larger than the "
                "game can read back.")
        values.append(_float32(value))
    start, length = values
    if length <= 0:
        return None, "Attack length must be greater than zero."
    canonical, error = normalize_entry_mods(mods_text, timed=True)
    if error:
        return None, error
    if not canonical:
        return None, "Attack mods cannot be empty."
    return TimedAttack(start, length, canonical), None


def _third_field_text(settings) -> str:
    """The canonical third field for generated rows."""
    parts = []
    if settings.secret == "show":
        parts.append("showcourse")
    elif settings.secret == "hide":
        parts.append("noshowcourse")
    if settings.no_difficult:
        parts.append("nodifficult")
    if settings.award is not None:
        parts.append(f"award{settings.award}")
    if settings.mods:
        parts.append(settings.mods)
    return ", ".join(parts)




def entry_settings_summary(row: dict) -> str:
    """The Settings column text for one queue row.

    Only non-default, explicit settings show; a criteria row
    summarizes its preserved prefix instead, suffixed once
    with "preserved", and is blank only when its prefix
    carries no gain or #MODS at all (Proposal 0038).
    """
    node = row.get("_course_entry")
    if node is not None and getattr(node, "kind", "") == "songselect":
        record = getattr(node, "criteria_prefix", None)
        if record is None:
            return ""
        parts = []
        if record.gain is not None:
            parts.append(
                f"gain {format_course_gain(record.gain)}s "
                "for later songs")
        if record.attack_count:
            parts.append(
                f"{record.attack_count} timed "
                f"attack{'s' if record.attack_count != 1 else ''}")
        elif record.zero_attack_mods:
            parts.append("preserved #MODS")
        if not parts:
            return ""
        return " · ".join(parts) + " · preserved"
    settings = row_entry_settings(row)
    parts = []
    if settings.secret == "hide":
        parts.append("hidden")
    elif settings.secret == "show":
        parts.append("shown")
    if settings.no_difficult:
        parts.append("locked difficulty")
    if settings.award is not None:
        parts.append(f"award {settings.award}")
    if settings.mods:
        parts.append(settings.mods)
    if settings.gain is not None:
        parts.append(
            f"gain {format_course_gain(settings.gain)}s from here")
    attacks = len(settings.attacks) + len(
        getattr(node, "preserved_attacks", ()) or ())
    if attacks:
        parts.append(
            f"{attacks} timed attack{'s' if attacks != 1 else ''}")
    return " · ".join(parts)


def first_entry_gain_shadow(rows: list):
    """Why Course details' time bonus is shadowed, or None.

    A position-0 gain override, or a position-0 criteria row's
    preserved prefix gain, emits after the anchored details
    line and wins, so the details field disables with the
    reason named (Proposal 0038). Derived from the current
    queue at open; no state is stored.
    """
    if not rows:
        return None
    row = rows[0]
    node = row.get("_course_entry")
    if node is not None and getattr(node, "kind", "") == "songselect":
        record = getattr(node, "criteria_prefix", None)
        if record is not None and record.gain is not None:
            return ("set in preserved text before the first "
                    "criteria entry — move that entry down to "
                    "edit the course time bonus")
        return None
    if row_entry_settings(row).gain is not None:
        return ("set on the first entry — edit or clear it in "
                "Entry settings")
    return None


def entry_gain_inherited(document, rows: list, details,
                         index: int) -> float:
    """The sticky time bonus a row inherits (Proposal 0038).

    Walks the queue before index with effect_snapshot's rules:
    a criteria prefix gain sets the sticky value for later
    songs (its own GAINSECONDS= does not), an unresolved
    entry's prefix gain still sets it, and an edited override
    replaces or clears what its occurrences would have set.
    """
    if details is not None:
        gain = float(details.gain)
    elif document is not None:
        gain = float(document.details.gain)
    else:
        gain = 0.0
    for row in rows[:index]:
        node = row.get("_course_entry")
        if node is not None and node.kind == "songselect":
            record = getattr(node, "criteria_prefix", None)
            if record is not None and record.gain is not None:
                gain = float(record.gain)
            continue
        settings = row_entry_settings(row)
        if node is None:
            if settings.gain is not None:
                gain = float(settings.gain)
        elif settings.gain != node.parsed_settings.gain:
            if settings.gain is not None:
                gain = float(settings.gain)
        elif node.gain_occurrences:
            gain = float(node.parsed_settings.gain)
    return gain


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
    # Convert stripped digits only: a zero-padded value past
    # Python's int digit limit is a small number or an
    # overflow, never a ValueError out of a course open.
    digits = match.group(1).lstrip("+-").lstrip("0") or "0"
    if len(digits) > 10:
        return 0
    number = int(digits)
    if match.group(1).startswith("-"):
        number = -number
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
    # Judged on the cleaned title: serialization strips
    # every Unicode space (a no-break space included), so
    # "\u00a0#1 Hits" would be written "#1 Hits" and lost
    # exactly as a space-padded leading '#' would.
    if cleaned.startswith("#"):
        return ("Course titles cannot start with '#': the game "
                "reads a '#' at the start of the title value as "
                "a new directive, so the title would be lost.")
    if _contains_unsafe_course_text(cleaned):
        return ("Course titles cannot contain semicolons, colons, "
                "newlines, '//' comment markers, or end with a "
                "backslash.")
    return None


def _concrete_selector_error(path) -> str | None:
    """Why a concrete chart's path cannot be written, or None.

    The game reads a selector by its shape before it looks
    for a song (issue #424): a first non-space/tab ``#``
    makes its reader drop the entry, an exact-case ranked
    prefix makes it a ranked pick, and a trailing ``*``
    makes it a random pick. No spelling of the chosen song
    survives those readings, so the save is refused, as
    Proposal 0041 already refuses such pack names for
    pack-random picks. Created special entries never reach
    here -- their marker exempts them, and their selector
    is one of these shapes on purpose.
    """
    if not isinstance(path, str):
        return None
    if path.lstrip(" \t").startswith("#"):
        return (
            f'"{path}" cannot be saved into a course: its '
            "pack name starts with '#', which the game "
            "misreads at the start of an entry and drops, "
            "so the chosen song would not play. To save "
            "this chart, rename the pack folder, start "
            "ITGmania so it picks up the new name, choose "
            "Load / refresh here, then remove this entry "
            "and add the chart again from the new name "
            "(the old name may still be listed).")
    if path.startswith(
            ("BEST", "WORST", "GRADEBEST", "GRADEWORST")):
        return (
            f'"{path}" cannot be saved into a course: its '
            "pack name starts with a ranked-pick word "
            "(BEST, WORST, GRADEBEST, or GRADEWORST), so "
            "the game would read the entry as a ranked "
            "pick, not the chosen song. To save this "
            "chart, rename the pack folder, start "
            "ITGmania so it picks up the new name, choose "
            "Load / refresh here, then remove this entry "
            "and add the chart again from the new name "
            "(the old name may still be listed).")
    if path.endswith("*"):
        return (
            f'"{path}" cannot be saved into a course: it '
            "ends with '*', so the game would read the "
            "entry as a random pick, not the chosen song. "
            "To save this chart, rename the song or pack "
            "folder, start ITGmania so it picks up the "
            "new name, choose Load / refresh here, then "
            "remove this entry and add the chart again "
            "from the new name (the old name may still be "
            "listed).")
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
    # Selector-misread block (issue #424): concrete rows
    # only. Opened rows keep their raw text untouched, and
    # a row carrying a special marker is judged by the
    # backstop below, never by its selector's shape.
    for row in rows:
        if row.get("_course_entry") is not None \
                or "_special_entry" in row:
            continue
        error = _concrete_selector_error(row.get("Course path"))
        if error:
            return error
    # Created-special backstop (Proposal 0041): a marked row
    # whose marker fails its kind's safety rules blocks the
    # save here, in preview and at save time alike, rather
    # than merely losing its random-pick exemptions. Opened
    # rows carry no marker and are untouched by it.
    for row in rows:
        if row.get("_course_entry") is not None:
            continue
        error = _special_row_error(row)
        if error:
            return error
    # Generated-text backstop (Proposal 0038): settings mods on
    # concrete node-less rows only. Opened, random-pick,
    # unresolved, and criteria rows are exempt — their text
    # already sits in a file the game reads.
    for row in rows:
        if row.get("_course_entry") is not None:
            continue
        settings = row_entry_settings(row)
        _canonical, error = normalize_entry_mods(settings.mods)
        if error:
            return error
        for attack in settings.attacks:
            _canonical, error = normalize_entry_mods(
                attack.mods, timed=True)
            if error:
                return error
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


def _selector_identity(value):
    """A selector field's identity component.

    Text is itself; a scalar from a hand-edited snapshot is a
    tagged non-string, so it never equals the blank text it
    encodes as and a restored placeholder cannot heal back
    onto the damaged row it came from.
    """
    if isinstance(value, str):
        return value
    return ("non-string", type(value).__name__, repr(value))


def _folded_selector_identity(value):
    """_selector_identity, folded the way Type/Difficulty are."""
    if isinstance(value, str):
        return value.strip().casefold()
    return _selector_identity(value)


def chart_identity(row: dict) -> tuple:
    """A queued chart's identity for duplicate/stale checks (Proposal 0035).

    Course path exact as stored, Type and Difficulty folded the way
    find_ambiguous_course_entries folds them, Chart exact — so two
    distinct Edit charts of one song are different identities, and
    one disappearing while the other remains reads as stale. A
    scalar selector field from a hand-edited snapshot matches no
    stored text (it encodes blank, Proposal 0042), while a scalar
    Chart name matches its own text, which is its identity.
    """
    return (
        _selector_identity(row.get("Course path")),
        _folded_selector_identity(row.get("Type")),
        _folded_selector_identity(row.get("Difficulty")),
        _queue_text(row.get("Chart")),
    )


def _ranked_selector_meaning(selector: str):
    """(kind, rank) for an exact-case ranked selector, or None.

    The rank is as the game reads the suffix (Proposal 0041
    section 4.4): StringToInt prefix parsing, so BEST2foo is
    rank 2, while no numeric prefix or a suffix outside C++
    int range falls back to 0 and lands on rank 1 after the
    clamp; a parseable rank past 501 clamps to the 501st.
    """
    for prefix in ("GRADEBEST", "GRADEWORST", "BEST", "WORST"):
        if not selector.startswith(prefix):
            continue
        suffix = selector[len(prefix):]
        match = re.match(r"[ \t\n\v\f\r]*([+-]?[0-9]+)", suffix)
        if match is None:
            return _RANKED_PREFIX_KINDS[prefix], 1
        digits = match.group(1).lstrip("+-").lstrip("0") or "0"
        if len(digits) > 10:
            return _RANKED_PREFIX_KINDS[prefix], 1
        # Convert the stripped digits, never the original
        # match: 5,000 leading zeroes would hit Python's
        # int digit limit and stop a course open halfway.
        value = int(digits)
        if match.group(1).startswith("-"):
            value = -value
        if value > 2147483647 or value < -2147483648:
            return _RANKED_PREFIX_KINDS[prefix], 1
        return _RANKED_PREFIX_KINDS[prefix], max(1, min(501, value))
    return None


def _selector_meaning(selector) -> tuple:
    """A random pick's selector by meaning (Proposal 0041).

    Canonicalizes only where the engine's reading is clear: a
    ranked prefix by kind and rank, ``*`` as itself, and a
    two-piece trailing-``*`` selector (backslashes normalized)
    by ``<pack>/*`` with the second piece ignored and the pack
    name exact-case. One leading slash is dropped first: the
    game loads ``/Pack/*`` as that group pick and its course
    cache rewrites it without the slash. Any other shape keys
    by its stripped text.
    """
    text = str(selector or "").strip()
    ranked = _ranked_selector_meaning(text)
    if ranked is not None:
        return ("ranked", *ranked)
    if text == "*":
        return ("random",)
    normalized = text.replace("\\", "/")
    if normalized.startswith("/") \
            and not normalized.startswith("//"):
        normalized = normalized[1:]
    parts = normalized.split("/")
    if normalized.endswith("*") and len(parts) == 2 and parts[0]:
        return ("pack-random", parts[0])
    return ("selector", text)


def _difficulty_meaning(difficulty) -> tuple:
    """A pick's difficulty by meaning (Proposal 0041).

    Names through the alias slot, so an opened ``medium``
    matches a created ``Medium``; well-formed meter text
    (ASCII digits only) as the engine's repaired interval, so
    ``9``, ``9..9``, and ``9..3`` are the same pick; anything
    else by difficulty_key.
    """
    text = str(difficulty or "").strip()
    match = _METER_TEXT.fullmatch(text)
    if match is not None:
        values = []
        for group in match.groups():
            if group is None:
                continue
            digits = group.lstrip("0") or "0"
            values.append(
                int(digits) if len(digits) <= 18 else 10 ** 18)
        low = max(1, values[0])
        high = max(low, values[-1])
        return ("meter", low, high)
    return ("difficulty", _difficulty_slot(text))


def _effective_gains(entries: list) -> list:
    """Each row's effective sticky time bonus, in queue order.

    Duplicate counting keys a pick by the bonus it actually
    plays under, not only its own override: two ``*`` picks
    separated by a ``#GAINSECONDS:30;`` entry inherit
    different bonuses although both overrides are None. The
    walk mirrors entry_gain_inherited's update rules (a
    criteria prefix gain sets the sticky value for later
    songs; an edited override replaces or clears what its
    occurrences would have set). validate_queue has no
    course details, so the bonus in force before the queue
    is an unknown sentinel: two picks inheriting it match,
    and neither matches an explicit 0 by accident.
    """
    sticky = ("course-details",)
    gains = []
    for row in entries:
        node = _row_node(row)
        if node is not None and node.kind == "songselect":
            gains.append(sticky)
            record = getattr(node, "criteria_prefix", None)
            if record is not None and record.gain is not None:
                sticky = _float32(float(record.gain))
            continue
        settings = row_entry_settings(row)
        if node is None:
            own = settings.gain
        elif settings.gain != node.parsed_settings.gain:
            own = settings.gain
        elif node.gain_occurrences:
            own = node.parsed_settings.gain
        else:
            own = None
        if own is not None:
            sticky = _float32(float(own))
        gains.append(sticky)
    return gains


def _pick_settings_key(row: dict, selector: str,
                       effective_gain) -> tuple:
    """Effective entry settings for duplicate counting.

    Attacks compare as an ordered list, not a multiset: the
    game applies them in array order. An opened row with
    preserved attacks takes its list from the attack
    directives flattened in file order — joining the clean
    and preserved lists in either order would lose that
    interleaving — while any other row uses its effective
    attacks. The secret choice is read through the selector's
    default, so a written keyword that restates the default
    is the same pick as no keyword. The gain is the effective
    sticky bonus at this queue position (see
    _effective_gains), not the row's own override alone.
    """
    settings = row_entry_settings(row)
    node = _row_node(row)
    if node is not None and node.preserved_attacks:
        attacks = tuple(
            attack
            for directive in node.attack_directives
            for attack in directive.attacks)
    else:
        attacks = tuple(settings.attacks)
    secret = settings.secret
    if secret is None:
        secret = "show" if entry_secret_default(selector) \
            == "shown" else "hide"
    return (secret, settings.no_difficult, settings.award,
            settings.mods, effective_gain, attacks)


def _pick_duplicate_key(row: dict, effective_gain) -> tuple:
    """A random pick's duplicate key, created or opened."""
    node = _row_node(row)
    selector = node.path if node is not None \
        else row.get("Course path", "")
    difficulty = node.difficulty if node is not None \
        else row.get("Difficulty", "")
    return ("pick", _selector_meaning(selector),
            _difficulty_meaning(difficulty),
            _pick_settings_key(
                row, str(selector or ""), effective_gain))


class QueueIssue(NamedTuple):
    """One validation-preview issue: what kind, how serious, what to say.

    Severity is today's save-time policy made predictable (Proposal
    0035): empty/unsafe block a save, mixed-types/ambiguous ask
    "save anyway?", duplicates/stale are notes that never prompt.
    """

    kind: str       # empty | unsafe | mixed-types | ambiguous | duplicates
    #               | stale | unresolved | random-pick | criteria
    #               | malformed-entries | pack-vanished | effect
    severity: str   # blocking | confirm | note
    message: str
    # The exact prospective-vs-intended differences this
    # issue names (Proposal 0043 stage 2): confirming the
    # issue authorises exactly these at the re-read
    # backstop, and no unlisted difference.
    confirmed: tuple = ()


def _row_node(row: dict):
    """The opened-entry node a queue row carries, or None (Proposal 0036)."""
    node = row.get("_course_entry")
    return node if isinstance(node, CourseEntry) else None


def validate_queue(entries: list[dict],
                   library_rows: list[dict],
                   library_loaded: bool = True
                   ) -> tuple[QueueIssue, ...]:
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
    among opened entries count by raw text, except random picks,
    which key by selector/difficulty/settings meaning across the
    created/opened boundary (Proposal 0041); ambiguous opened
    entries still flag, read from the node's stored classification.
    A created special entry is exempt from ambiguous and stale
    but stays inside the unsafe-fields backstop, and a created
    pack random whose pack left the library gets its own note.
    ``library_loaded=False`` silences only the stale note, for
    a queue restored before the first load completes
    (Proposal 0042 section 4.2).
    """
    issues = []
    concrete = [row for row in entries if _row_node(row) is None]
    opened = [row for row in entries if _row_node(row) is not None]
    ordinary = [row for row in concrete
                if "_special_entry" not in row]
    created_special = [
        row for row in concrete
        if row_special_entry(row) is not None
        and _special_row_error(row) is None]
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
    ambiguous = find_ambiguous_course_entries(ordinary, library_rows)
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
    effective_gains = _effective_gains(entries)

    def duplicate_key(index, row):
        node = _row_node(row)
        if node is not None:
            if node.classification == "random-pick":
                return _pick_duplicate_key(
                    row, effective_gains[index])
            return ("node", node.raw)
        if "_special_entry" in row:
            return _pick_duplicate_key(
                row, effective_gains[index])
        return ("chart", chart_identity(row))

    identities = [duplicate_key(index, row)
                  for index, row in enumerate(entries)]
    duplicates = len(identities) - len(set(identities))
    if duplicates:
        issues.append(QueueIssue(
            "duplicates", "note",
            f"{duplicates} duplicate chart(s) in the queue."))
    library_identities = {chart_identity(row) for row in library_rows}
    # Before any load completes, absence cannot be told from
    # not-yet-loaded, so the stale note stays quiet (Proposal
    # 0042 section 4.2); a completed load that found zero
    # charts still counts every unmatched row stale.
    stale = sum(1 for row in ordinary
                if chart_identity(row) not in library_identities) \
        if library_loaded else 0
    if stale:
        issues.append(QueueIssue(
            "stale", "note",
            f"{stale} queued chart(s) changed or no longer in the library."))
    # A created pack random whose pack is no longer in the
    # loaded library (Proposal 0041): a note, never blocking,
    # because the library at play time may differ. Quiet with
    # no library loaded, since absence cannot be told from
    # not-yet-loaded; opened pack randoms keep today's
    # behaviour and do not count here.
    if library_rows:
        packs = set(special_pack_names(library_rows))
        vanished = sum(
            1 for row in created_special
            if row_special_entry(row).kind == "pack-random"
            and row_special_entry(row).pack not in packs)
        if vanished:
            issues.append(QueueIssue(
                "pack-vanished", "note",
                f"{vanished} entr"
                f"{'y picks' if vanished == 1 else 'ies pick'} "
                "from a pack not in the library and will be "
                "left out by the game."))
    # One combined malformed-entries note, first among these
    # notes: it is the one the preview must not hide behind
    # "and N more issues", and combining the two malformed
    # kinds keeps pack-vanished second, as Proposal 0041
    # promised (behind only the malformed note).
    malformed_entry = sum(
        1 for row in opened
        if _row_node(row).classification == "invalid-entry")
    malformed_criteria = sum(
        1 for row in opened
        if _row_node(row).classification == "invalid-criteria")
    malformed = malformed_entry + malformed_criteria
    if malformed:
        if malformed_entry and malformed_criteria:
            message = (
                f"{malformed} entries are malformed entries "
                "the game drops "
                f"({malformed_entry} #SONG, "
                f"{malformed_criteria} #SONGSELECT).")
        elif malformed_criteria:
            message = (
                "1 entry is a malformed #SONGSELECT entry "
                "the game drops."
                if malformed == 1 else
                f"{malformed} entries are malformed "
                "#SONGSELECT entries the game drops.")
        else:
            message = (
                "1 entry is a malformed entry "
                "the game drops."
                if malformed == 1 else
                f"{malformed} entries are malformed "
                "entries the game drops.")
        issues.append(QueueIssue(
            "malformed-entries", "note", message))
    for classification, kind, singular, plural in (
            ("unresolved", "unresolved",
             "could not be matched to the library",
             "could not be matched to the library"),
            ("random-pick", "random-pick",
             "is a random pick, chosen by the game",
             "are random picks, chosen by the game"),
            ("criteria", "criteria",
             "is a #SONGSELECT criteria entry",
             "are #SONGSELECT criteria entries")):
        count = sum(1 for row in opened
                    if _row_node(row).classification == classification)
        if classification == "random-pick":
            # Created special entries count in the same note
            # as opened random picks (Proposal 0041).
            count += len(created_special)
        if count:
            wording = singular if count == 1 else plural
            issues.append(QueueIssue(
                kind, "note",
                f"{count} entr{'y' if count == 1 else 'ies'} "
                f"{wording}."))
    severity_order = {"blocking": 0, "confirm": 1, "note": 2}
    # Within notes, the combined malformed-entries note
    # leads and pack-vanished follows (Proposal 0041):
    # duplicate/stale/random-pick notes must not push them
    # past the preview's two lines.
    note_order = {"malformed-entries": 0,
                  "pack-vanished": 1}
    issues.sort(key=lambda issue: (
        severity_order[issue.severity],
        note_order.get(issue.kind, 3)))
    return tuple(issues)


# --- Queue persistence record (Proposal 0042) ---------------------
# The fresh queue's settings record: course_queue_record encodes
# it, decode_course_queue restores it against the library, and
# heal_queue_placeholders re-resolves placeholder rows whenever
# a library (re)load gives them another chance to match. The
# encoder never writes a record the decoder would reject:
# selector identity fields keep only strings (a scalar blanks),
# other text fields are stringified, a display Meter/Time that
# is not a finite non-bool number is written as "", and a
# node-carrying
# or invalid special row is refused outright. Details and entry
# settings arrive only from their dialogs or this decoder, both
# of which validate them, so they need no normalization here.

_QUEUE_RECORD_VERSION = 1
_QUEUE_INT_MAX = 2147483647
_QUEUE_FLOAT32_MAX = 3.4028235e38
_MISSING = object()


class _QueueRecordMalformed(Exception):
    """Internal: the stored queue record cannot be read."""


def _queue_text(value) -> str:
    """An identity/display field as stored text (Proposal 0042)."""
    return "" if value is None else str(value)


def _queue_identity_text(value) -> str:
    """A selector identity field as stored text (Proposal 0042).

    Only a string is a selector: a scalar Course path, Type, or
    Difficulty from a hand-edited snapshot encodes as "", so
    the restored placeholder is invalid and save-blocked,
    rather than str() turning 0 or False into a selector that
    passes validation. Chart keeps _queue_text instead: its
    text is the identity, and chart_identity normalizes both
    sides, so a scalar chart name still heals.
    """
    return value if isinstance(value, str) else ""


def _display_number(value):
    """A display Meter/Time as stored, or "" when not storable.

    The one acceptance rule encoder and decoder share verbatim
    (Proposal 0042 section 4.1): a non-bool number whose
    float() conversion succeeds and is finite is kept as
    itself — 1e300 included — while NaN, infinity, a bool, a
    non-number, and an integer too large to convert all read
    as "" here; the decoder treats that "" result for a
    non-empty stored value as malformed.
    """
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        return ""
    try:
        number = float(value)
    except OverflowError:
        return ""
    return value if math.isfinite(number) else ""


def _settings_record(settings: EntrySettings):
    """Entry settings as a record dict, or None when all-default.

    Written whole otherwise, so an explicit award 0 and gain
    0.0 survive the round trip (Proposal 0042 section 4.1).
    """
    if settings == _DEFAULT_SETTINGS:
        return None
    return {
        "secret": settings.secret,
        "no_difficult": settings.no_difficult,
        "award": settings.award,
        "mods": settings.mods,
        "gain": settings.gain,
        "attacks": [
            {"start": attack.start, "length": attack.length,
             "mods": attack.mods}
            for attack in settings.attacks],
    }


def _details_record(details: CourseDetails) -> dict:
    """Course details as a record dict, written whole always,
    so an explicit meter 0 survives (Proposal 0042 section 4.1)."""
    return {
        "translit": details.translit,
        "scripter": details.scripter,
        "description": details.description,
        "banner": details.banner,
        "background": details.background,
        "lives": details.lives,
        "repeat": details.repeat,
        "meter": details.meter,
        "gain": details.gain,
    }


def _encode_queue_entry(row: dict) -> dict:
    """One fresh queue row as a record entry (Proposal 0042).

    A node-carrying row is refused rather than encoded without
    its node, and so is a marked special row the validation
    backstop would refuse: either record would restore as
    something other than the row on screen.
    """
    if row.get("_course_entry") is not None:
        raise ValueError(
            "An opened course entry cannot be stored in the "
            "saved queue record.")
    settings = _settings_record(row_entry_settings(row))
    if "_special_entry" in row:
        error = _special_row_error(row)
        if error:
            raise ValueError(error)
        special = row_special_entry(row)
        marker = {"kind": special.kind}
        if special.kind == "pack-random":
            marker["pack"] = special.pack
        elif special.kind in _RANKED_SPECIAL_KINDS:
            marker["rank"] = special.rank
        entry = {
            "kind": "special",
            "special": marker,
            "difficulty": _queue_text(row.get("Difficulty")),
        }
    else:
        entry = {
            "kind": "chart",
            "course_path": _queue_identity_text(
                row.get("Course path")),
            "type": _queue_identity_text(row.get("Type")),
            "difficulty": _queue_identity_text(
                row.get("Difficulty")),
            "chart": _queue_text(row.get("Chart")),
            "pack": _queue_text(row.get("Pack")),
            "title": _queue_text(row.get("Title")),
            "meter": _display_number(row.get("Meter")),
            "time": _display_number(row.get("Time")),
        }
    if settings is not None:
        entry["settings"] = settings
    return entry


def course_queue_record(title, details, entries):
    """The settings record mirroring a fresh queue, or None.

    None means wholly empty — no entries, an empty title, and
    default details — so the settings key is absent rather
    than holding an empty record (Proposal 0042 section 3).
    The title is stored exactly as typed. Duplicate entries,
    order, and count are preserved; there is no entry cap.
    Raises ValueError for a node-carrying or invalid special
    row, which a fresh queue must never hold.
    """
    title_text = "" if title is None else str(title)
    if details is None:
        details = _DETAILS_DEFAULTS
    entries = list(entries or [])
    if not entries and not title_text \
            and details == _DETAILS_DEFAULTS:
        return None
    return {
        "version": _QUEUE_RECORD_VERSION,
        "kind": "fresh",
        "title": title_text,
        "details": _details_record(details),
        "entries": [_encode_queue_entry(row) for row in entries],
    }


def _required_string(record: dict, field: str) -> str:
    value = record.get(field, _MISSING)
    if not isinstance(value, str):
        raise _QueueRecordMalformed(field)
    return value


def _optional_string(record: dict, field: str) -> str:
    value = record.get(field, _MISSING)
    if value is _MISSING:
        return ""
    if not isinstance(value, str):
        raise _QueueRecordMalformed(field)
    return value


def _decode_bounded_int(value, nullable: bool):
    """An award/lives/meter value: a non-bool int in the range
    the dialogs enforce, or null where the type allows."""
    if value is None and nullable:
        return None
    if isinstance(value, bool) or not isinstance(value, int) \
            or not 0 <= value <= _QUEUE_INT_MAX:
        raise _QueueRecordMalformed("bounded int")
    return value


def _decode_bounded_gain(value, nullable: bool):
    """A gain/attack-time value: finite, non-negative, no
    larger than the float32 maximum the dialogs enforce, and
    float32-normalized as they normalize it. The conversion
    is guarded before any comparison, so a hand-edited
    integer with hundreds of digits is malformed, never an
    exception (Proposal 0042 section 4.1)."""
    if value is None and nullable:
        return None
    if isinstance(value, bool) \
            or not isinstance(value, (int, float)):
        raise _QueueRecordMalformed("bounded gain")
    try:
        number = float(value)
    except OverflowError:
        raise _QueueRecordMalformed("bounded gain") from None
    if not math.isfinite(number) or number < 0 \
            or number > _QUEUE_FLOAT32_MAX:
        raise _QueueRecordMalformed("bounded gain")
    return 0.0 if number == 0 else _float32(number)


def _decode_display_number(value):
    """A stored display Meter/Time: "" or the shared
    acceptance rule's number, else malformed."""
    if value == "":
        return ""
    number = _display_number(value)
    if number == "":
        raise _QueueRecordMalformed("display number")
    return number


def _decode_entry_settings(value) -> EntrySettings:
    """Stored entry settings, defaults for missing fields.

    Mods are validated and stored canonical, as the dialog
    stores them; an attack's start/length/mods are required,
    its length positive, its mods non-empty — the timed
    attack dialog's rules (Proposal 0042 section 4.1).
    """
    if value is _MISSING:
        return _DEFAULT_SETTINGS
    if not isinstance(value, dict):
        raise _QueueRecordMalformed("settings")
    secret = value.get("secret")
    if secret is not None and secret not in ("show", "hide"):
        raise _QueueRecordMalformed("secret")
    no_difficult = value.get("no_difficult", False)
    if not isinstance(no_difficult, bool):
        raise _QueueRecordMalformed("no_difficult")
    mods, error = normalize_entry_mods(
        _optional_string(value, "mods"))
    if error:
        raise _QueueRecordMalformed("mods")
    attacks_value = value.get("attacks", [])
    if not isinstance(attacks_value, list):
        raise _QueueRecordMalformed("attacks")
    attacks = []
    for item in attacks_value:
        if not isinstance(item, dict) or any(
                field not in item
                for field in ("start", "length", "mods")):
            raise _QueueRecordMalformed("attack")
        start = _decode_bounded_gain(item["start"], False)
        length = _decode_bounded_gain(item["length"], False)
        if length <= 0 or not isinstance(item["mods"], str):
            raise _QueueRecordMalformed("attack")
        attack_mods, error = normalize_entry_mods(
            item["mods"], timed=True)
        if error or not attack_mods:
            raise _QueueRecordMalformed("attack mods")
        attacks.append(TimedAttack(start, length, attack_mods))
    return EntrySettings(
        secret=secret,
        no_difficult=no_difficult,
        award=_decode_bounded_int(value.get("award"), True),
        mods=mods,
        gain=_decode_bounded_gain(value.get("gain"), True),
        attacks=tuple(attacks),
    )


def _decode_course_details(value) -> CourseDetails:
    """Stored course details, defaults for missing fields.

    Text is kept exactly as stored unless it carries an
    unsafe shape the details dialog refuses; lives is a
    plain int (null is malformed), meter nullable, gain a
    plain bounded number (Proposal 0042 section 4.1).
    """
    if value is _MISSING:
        return _DETAILS_DEFAULTS
    if not isinstance(value, dict):
        raise _QueueRecordMalformed("details")
    values = {}
    for field in ("translit", "scripter", "description",
                  "banner", "background"):
        text = _optional_string(value, field)
        if _contains_unsafe_course_text(text):
            raise _QueueRecordMalformed(field)
        values[field] = text
    repeat = value.get("repeat", False)
    if not isinstance(repeat, bool):
        raise _QueueRecordMalformed("repeat")
    values["lives"] = _decode_bounded_int(
        value.get("lives", 0), False)
    values["repeat"] = repeat
    values["meter"] = _decode_bounded_int(
        value.get("meter"), True)
    values["gain"] = _decode_bounded_gain(
        value.get("gain", 0.0), False)
    return CourseDetails(**values)


def _decode_queue_entry(value) -> dict:
    """One stored entry as a queue row (Proposal 0042).

    A chart entry becomes a placeholder row, which
    heal_queue_placeholders then resolves against the
    library; a special entry restores through
    special_entry_row, so the validation backstop's rules
    are the restore rules. Identity fields and the special
    marker/difficulty are required; display fields and
    settings take defaults when missing. Unknown extra keys
    are ignored at every level.
    """
    if not isinstance(value, dict):
        raise _QueueRecordMalformed("entry")
    settings = _decode_entry_settings(
        value.get("settings", _MISSING))
    kind = value.get("kind", _MISSING)
    if kind == "chart":
        row = {
            "Pack": _optional_string(value, "pack"),
            "Title": _optional_string(value, "title"),
            "Type": _required_string(value, "type"),
            "Difficulty": _required_string(value, "difficulty"),
            "Meter": _decode_display_number(
                value.get("meter", "")),
            "Time": _decode_display_number(
                value.get("time", "")),
            "Course path": _required_string(value, "course_path"),
            "Chart": _required_string(value, "chart"),
            "_restored_placeholder": True,
        }
    elif kind == "special":
        marker = value.get("special", _MISSING)
        if not isinstance(marker, dict):
            raise _QueueRecordMalformed("special")
        special_kind = marker.get("kind", _MISSING)
        pack = marker.get("pack", "")
        if not isinstance(special_kind, str) \
                or not isinstance(pack, str):
            raise _QueueRecordMalformed("special")
        special = SpecialEntry(
            special_kind, pack=pack, rank=marker.get("rank"))
        difficulty = _required_string(value, "difficulty")
        if special_entry_error(special, difficulty):
            raise _QueueRecordMalformed("special")
        row = special_entry_row(special, difficulty)
    else:
        raise _QueueRecordMalformed("entry kind")
    if settings != _DEFAULT_SETTINGS:
        row["_entry_settings"] = settings
    return row


def _folded_chart_identity(row: dict) -> tuple:
    """The folded fallback key (Proposal 0042 section 4.2):
    Course path separators normalized and casefolded, Type
    and Difficulty folded, Chart exact."""
    path = row.get("Course path")
    return (
        path.replace("\\", "/").casefold()
        if isinstance(path, str)
        else _selector_identity(path),
        _folded_selector_identity(row.get("Type")),
        _folded_selector_identity(row.get("Difficulty")),
        _queue_text(row.get("Chart")),
    )


def heal_queue_placeholders(rows, library_rows) -> list:
    """Resolve placeholder rows against the library in place
    in a new list (Proposal 0042 section 4.2).

    Only rows flagged ``_restored_placeholder`` are touched;
    every other row passes through as the same object. A
    placeholder heals by exact identity first — even when a
    case-variant folder also exists — and otherwise by the
    folded key only when the folded candidates share one
    exact identity, so a stored ``Pack/SONG`` facing both
    ``Pack/song`` and ``Pack/Song`` stays a placeholder
    rather than silently changing which chart it means.
    Several library rows sharing the one identity are
    indistinguishable; the first in library order heals. A
    healed row is a copy of the library row carrying the
    placeholder's entry settings and ``_queue_id``, with
    the placeholder flag cleared; an unhealed placeholder
    is kept exactly as it was.
    """
    rows = list(rows)
    if not any(row.get("_restored_placeholder") for row in rows):
        return rows
    exact = {}
    folded = {}
    for library_row in library_rows or []:
        identity = chart_identity(library_row)
        exact.setdefault(identity, library_row)
        folded.setdefault(
            _folded_chart_identity(library_row),
            {}).setdefault(identity, library_row)
    healed_rows = []
    for row in rows:
        if not row.get("_restored_placeholder"):
            healed_rows.append(row)
            continue
        match = exact.get(chart_identity(row))
        if match is None:
            candidates = folded.get(
                _folded_chart_identity(row), {})
            if len(candidates) == 1:
                match = next(iter(candidates.values()))
        if match is None:
            healed_rows.append(row)
            continue
        healed = dict(match)
        healed.pop("_restored_placeholder", None)
        healed.pop("_special_entry", None)
        healed.pop("_course_entry", None)
        settings = row_entry_settings(row)
        if settings != _DEFAULT_SETTINGS:
            healed["_entry_settings"] = settings
        else:
            healed.pop("_entry_settings", None)
        if "_queue_id" in row:
            healed["_queue_id"] = row["_queue_id"]
        else:
            healed.pop("_queue_id", None)
        healed_rows.append(healed)
    return healed_rows


def decode_course_queue(value, library_rows) -> tuple:
    """Restore a stored queue record against the library.

    Returns (title, details, entries, status,
    placeholder_count), where status is "restored",
    "absent" (value is None), "malformed", or "future";
    malformed and future return an empty title, default
    details, and no entries. Never raises on settings-shaped
    input (Proposal 0042 section 4.1).

    Future is distinguished by the discriminator alone: a
    version that is a higher non-bool integer, or a kind
    string this version does not know, is future however
    the rest of the record reads, so a downgrade preserves
    a newer queue instead of discarding it. Anything else
    unreadable — a missing or wrongly-typed required field,
    an out-of-range number, one bad entry among good ones —
    is malformed whole, never a silently dropped entry.
    Missing optional fields (title, details, entries, and
    the display/settings fields within them) take their
    defaults, and unknown extra keys are ignored at every
    level. Chart entries heal against library_rows exactly
    as heal_queue_placeholders resolves them; the count is
    the placeholders still unmatched after that.
    """
    if value is None:
        return ("", CourseDetails(), [], "absent", 0)
    if not isinstance(value, dict):
        return ("", CourseDetails(), [], "malformed", 0)
    version = value.get("version", _MISSING)
    kind = value.get("kind", _MISSING)
    if (isinstance(version, int)
            and not isinstance(version, bool)
            and version > _QUEUE_RECORD_VERSION) \
            or (isinstance(kind, str) and kind != "fresh"):
        return ("", CourseDetails(), [], "future", 0)
    try:
        if isinstance(version, bool) \
                or not isinstance(version, int) \
                or version != _QUEUE_RECORD_VERSION \
                or kind != "fresh":
            raise _QueueRecordMalformed("discriminator")
        title = _optional_string(value, "title")
        details = _decode_course_details(
            value.get("details", _MISSING))
        entries_value = value.get("entries", [])
        if not isinstance(entries_value, list):
            raise _QueueRecordMalformed("entries")
        entries = [_decode_queue_entry(entry)
                   for entry in entries_value]
    except _QueueRecordMalformed:
        return ("", CourseDetails(), [], "malformed", 0)
    entries = heal_queue_placeholders(entries, library_rows)
    placeholders = sum(
        1 for row in entries if row.get("_restored_placeholder"))
    return (title, details, entries, "restored", placeholders)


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
        position_by_identity.setdefault(chart_identity(row), index)
    fallback = len(display_order_rows)

    def position(row, library_index):
        if id(row) in position_by_id:
            return position_by_id[id(row)]
        return position_by_identity.get(
            chart_identity(row), fallback + library_index)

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

    The reading is the scanner's (Proposal 0043 stage 2),
    so a recognised colon-less #COURSE or entry counts
    exactly as it does at open, and an inert trailing
    directive -- one the appended text would activate --
    counts for neither eligibility nor trailing risk.
    """
    directives = _scan_directives(text)
    courses = [d for d in directives if d.name == "COURSE"]
    title = None
    if courses:
        params = _directive_parameters(
            text, courses[-1],
            closed_by_hash=_closed_by_hash(text, courses[-1]))
        title = params[0].strip() if params else ""
    songs = []
    for directive in directives:
        if directive.name != "SONG":
            continue
        params = _directive_parameters(
            text, directive,
            closed_by_hash=_closed_by_hash(text, directive))
        songs.append({
            "path": params[0].strip() if params else "",
            "difficulty": (
                params[1].strip() if len(params) > 1 else ""),
            "raw": text[directive.start:directive.end],
        })
    return {
        "title": title,
        "songs": songs,
        "trailing_risk": course_trailing_risk(text),
        "has_course": bool(courses),
    }


def _entry_loadable(text: str, directive) -> bool:
    """Whether the game loads this entry directive.

    An empty-selector #SONG (invalid-entry) and a
    #SONGSELECT ParseCourseSongSelect drops
    (invalid-criteria) consume no pending mods and no
    sticky gain, so they cannot be the entry a trailing
    #MODS or #GAINSECONDS was written for (PR #437
    panel). Classification is library-independent, as
    the effect snapshot reads an activated entry.
    """
    if directive.name == "SONGSELECT":
        raw = text[directive.start:directive.end]
        return criteria_classification(
            raw,
            closed_by_hash=_closed_by_hash(
                text, directive)) == "criteria"
    params = _directive_parameters(
        text, directive,
        closed_by_hash=_closed_by_hash(text, directive))
    return bool(params) and params[0] != "" and not \
        params[0].lstrip(" \t").startswith("#")


def course_trailing_risk(text: str) -> str | None:
    """Return 'MODS' or 'GAINSECONDS' if that directive
    follows the last entry the game can load, else None.

    Only the colon forms are a trailing risk (Proposal
    0043 stage 2): a colon-less directive after the last
    entry is either already recognised with no value --
    a #GAINSECONDS resetting the bonus to 0, a #MODS with
    no attacks -- or inert text the append confirmation
    names when the appended entries would activate it.
    The last entry is the last loadable one: a bare
    #SONG, #SONG:;, or #SONGSELECT:; after a colon-form
    #MODS or #GAINSECONDS is dropped by the game, so the
    appended chart would inherit the timed mods or time
    bonus silently if it counted as the last entry
    (PR #437 panel). With no loadable entry at all, any
    colon form is a risk wherever it sits: nothing the
    game loads consumes it, so the appended chart becomes
    the first loaded entry and inherits it, even where a
    dropped entry follows the directive (PR #437
    Revision 1 panel).
    """
    directives = _scan_directives(text)
    entries = [d for d in directives
               if d.name in ("SONG", "SONGSELECT")]
    if not entries:
        return None
    loadable = [d for d in entries if _entry_loadable(text, d)]
    boundary = loadable[-1] if loadable else None
    for directive in directives:
        if boundary is not None and \
                directive.start <= boundary.start:
            continue
        if directive.name in ("MODS", "GAINSECONDS") and \
                text[directive.value_start - 1] == ":":
            return directive.name
    return None


def course_append_bytes(existing: bytes, song_lines: list[str]) -> bytes:
    """Validate an existing CRS and return only the bytes safe to append.

    The existing bytes are never rewritten. Where the file
    ends inside an unterminated directive, the addition
    begins with a lone ';' line: placed after any trailing
    line break the directive already carries, it terminates
    that directive with its exact opened parameter intact,
    where the appended '#' alone would recovery-trim the
    parameter and can switch a dropped entry on (Proposal
    0043 stage 1, Revision 2). A lone trailing backslash
    needs no ';' -- the joining line break is escaped and
    recovery preserves the parameter -- and a directive
    ending inside an open comment cannot be terminated by
    appended bytes at all, so the backstop refuses it with
    that remedy named.
    """
    text = existing.decode("utf-8-sig")
    parsed = parse_course_text(text)
    # Eligibility is judged on the pre-append reading
    # (Proposal 0043 stage 2): a recognised colon-less
    # #COURSE or entry counts, an inert trailing one --
    # which the appended text would activate -- does not.
    has_entries = any(
        directive.name in ("SONG", "SONGSELECT")
        for directive in _scan_directives(text))
    if not parsed["has_course"] or not has_entries:
        raise ValueError(
            "The selected file must contain #COURSE and "
            "at least one #SONG or #SONGSELECT entry.")
    risk = parsed["trailing_risk"]
    if risk:
        raise ValueError(
            f"This course ends with #{risk}, which may "
            "affect the chart entries being appended. "
            "The existing course was left unchanged. "
            "Remove or resolve that directive in the "
            "course file, then try again.")
    if not song_lines:
        raise ValueError("Add at least one chart before appending to a course.")

    newline = b"\r\n" if b"\r\n" in existing else b"\n"
    directives = _scan_directives(text)
    last = directives[-1] if directives else None
    repair = (
        last is not None and not last.terminated
        and last.end == len(text)
        and not _lone_backslash(text, last)
        and _open_comment_start(text, last) is None)
    if repair:
        prefix = b";" + newline
    elif existing and not existing.endswith((b"\n", b"\r")):
        prefix = newline
    else:
        prefix = b""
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


class _PieceDirective(NamedTuple):
    """One directive's serializer repair state (Proposal 0043).

    raw is the directive text as opened; closed_by_hash and
    following_hash record its boundary at open, so the
    serializer can tell a rewritten value or a changed
    following context from an untouched directive whose
    exact parameter recovery already preserves.
    chunk_order names the prefix chunk holding it, for
    entry-prefix records; anchored records leave it None.
    span is clipped to the containing piece: a directive
    whose value runs past the piece (a title above the
    comment lines over the first song, say) is spanning,
    its raw longer than its span, and following_hash then
    fingerprints the text after the piece, so an untouched
    spanning directive is never mistaken for a rewrite of
    its shortened emitted slice.
    """

    name: str
    raw: str
    terminated: bool
    closed_by_hash: bool
    following_hash: str | None
    chunk_order: float | None = None
    span: tuple = (0, 0)
    spanning: bool = False
    # Recognised without a colon (Proposal 0043 stage 2):
    # its raw alone may not scan as a directive at all --
    # recovery recognition depends on the following '#'
    # -- so the repair pass needs the flag, not a rescan.
    colon_less: bool = False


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
    directives: tuple = ()


@dataclasses.dataclass(frozen=True)
class ThirdFieldToken:
    """One third-field token record (Proposal 0038).

    span is the significant span within raw, raw_span the
    whole token between commas; discontinuous marks a comment
    inside the token splitting its significant text, whose
    whole span surgery must spend when its family changes.
    """

    kind: str       # secret | no_difficult | award | mod | empty
    span: tuple
    raw_span: tuple
    value: object = None
    discontinuous: bool = False


@dataclasses.dataclass(frozen=True)
class GainOccurrence:
    """One prefix #GAINSECONDS occurrence (Proposal 0038).

    span/directive_span are within the prefix chunk named by
    chunk_order; delete_range is in whole-text coordinates,
    applied only to the owning queue position's pieces.
    """

    chunk_order: float
    span: tuple
    directive_span: tuple
    value: float
    colon_less: bool = False
    delete_range: tuple | None = None


@dataclasses.dataclass(frozen=True)
class AttackDirective:
    """One prefix #MODS directive record (Proposal 0038)."""

    chunk_order: float
    directive_span: tuple
    delete_range: tuple | None
    clean: bool
    attacks: tuple = ()
    raw: str = ""


@dataclasses.dataclass(frozen=True)
class CriteriaPrefix:
    """A criteria entry's display-only preserved prefix.

    Feeds only the summary column, the disabled modal, and
    first_entry_gain_shadow; never consulted by the
    serializer, so it cannot turn into a rewrite.
    """

    gain: float | None = None
    attack_count: int = 0
    zero_attack_mods: bool = False


@dataclasses.dataclass(frozen=True)
class CourseEntry:
    """One opened entry's node, carried in its queue row (Proposal 0036).

    prefix is a tuple of (order, text) chunks — the raw text since the
    previous entry's suffix ended, split where anchored segments sit
    inside it. raw is the directive text, suffix its same-line
    trailing text through the newline. classification is the stored
    resolution result (resolved / ambiguous / unresolved /
    random-pick / criteria / invalid-criteria /
    invalid-entry), read by validation, append refusals, and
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
    # An unterminated directive closed by a following '#'
    # (rather than end of file): the game trims trailing
    # whitespace from its last value (Proposal 0039).
    closed_by_hash: bool = False
    following_hash: str | None = None
    generated: bool = False
    # Recognised without a colon (Proposal 0043 stage 2).
    colon_less: bool = False
    # Per-entry settings parse records (Proposal 0038).
    parsed_settings: EntrySettings = _DEFAULT_SETTINGS
    third_tokens: tuple = ()
    gain_occurrences: tuple = ()
    attack_directives: tuple = ()
    preserved_attacks: tuple = ()
    preserved_notes: tuple = ()
    criteria_prefix: CriteriaPrefix | None = None
    # Proposal 0043 stage 1: prefix directives' repair
    # state, and the selector/difficulty parameters exactly
    # as the game's reader returns them at open (comment-
    # stripped, recovery-trimmed only), for the save-time
    # re-read backstop's untouched-shape allowance.
    prefix_directives: tuple = ()
    exact_path: str = ""
    exact_difficulty: str = ""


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


def _colon_less_end(text: str, name_end: int) -> int | None:
    """Where a colon-less directive ends, or None.

    The recovery shape (Proposal 0043 stage 2): after the
    name, only spaces, tabs, line breaks, and comments,
    with at least one line break outside a comment (a
    comment's terminating newline counts), then a '#'.
    Recovery trims trailing whitespace from the name
    parameter however much of it there is, so the name
    reads exact; the span ends at that '#' exclusive,
    which need not start a recognised directive. Bare at
    end of file the name parameter is taken as-is, and a
    comment running to end of file immediately after the
    name leaves it exact too -- but a trailing space or
    line break at end of file, an escaped line break, or
    any other text in between leaves the parameter
    untrimmed in the middle, and the game loads no such
    directive.
    """
    length = len(text)
    if name_end >= length:
        return length
    if text[name_end:name_end + 2] == "//" and \
            "\n" not in text[name_end:]:
        return length
    cursor = name_end
    saw_break = False
    while cursor < length:
        char = text[cursor]
        if char in " \t":
            cursor += 1
            continue
        if char in "\r\n":
            saw_break = True
            cursor += 1
            continue
        if char == "/" and text[cursor + 1:cursor + 2] == "/":
            newline = text.find("\n", cursor)
            if newline == -1:
                return None
            saw_break = True
            cursor = newline + 1
            continue
        if char == "#" and saw_break:
            return cursor
        return None
    return None


def _colon_less_line_end(text: str, directive) -> int:
    """Where a colon-less entry's own line ends.

    The directive span runs to the recovery '#' exclusive,
    across blank lines and comment lines, but those lines
    are text between entries: they travel with the
    following entry (Proposal 0036), so deleting the
    bare entry must not delete the comments under it, as
    deleting the terminated shape does not (PR #437
    panel). The entry node therefore owns only its name
    line -- trailing spaces/tabs, a same-line comment,
    and the line break -- and the rest partitions as the
    following entry's prefix or the trailer, exactly as
    it does after a ';'.
    """
    cursor = directive.value_start
    length = len(text)
    while cursor < length and text[cursor] in " \t":
        cursor += 1
    if text[cursor:cursor + 2] == "//":
        newline = text.find("\n", cursor)
        return length if newline == -1 else newline + 1
    if cursor < length and text[cursor] in "\r\n":
        if text[cursor:cursor + 2] == "\r\n":
            return cursor + 2
        return cursor + 1
    return cursor


def _scan_directives(text: str) -> list[_Directive]:
    """Scan directives offset-preservingly (Proposal 0036).

    Recognition is pinned: '#' immediately followed by the name, names
    matched case-insensitively, a name must not be followed by another
    name character (#SONGFOO: is an unknown directive, not an entry),
    and ':' or ';' must follow the name immediately — the engine
    compares the name untrimmed, so '#SONG :...' is not a song to the
    game and is plain text here. Comments and backslash escapes are
    respected inside and outside values. A '#' met while the
    current field is still blank -- right after a ':', after a
    line break, or after an escaped line break -- ends that
    value (the engine's MsdFile::ReadBuf recovery, Proposal
    0043 stage 1), so a missing ';' does not swallow the next
    directive, mid-line or otherwise. A name with no colon
    at all is recognised in the shapes the game recovers it
    (Proposal 0043 stage 2): only spaces, tabs, line breaks,
    and comments -- with at least one line break, a comment's
    terminating newline counting -- before a following '#',
    which recovery-trimming leaves the name exact; bare at
    end of file; or with a comment running to end of file
    immediately after the name. Its span runs to the
    recovery '#' exclusive (or end of file), value_start
    immediately after the name, so a rewrite inserts
    ':value' there, the only position where the game
    re-reads the name exactly. A colon-less name is not
    recognised while an earlier unrecognised '#...' on
    the same field is still open -- '#NOTE old #COURSE'
    is one unknown value to the game, which never sees
    the #COURSE, so it is not a title here either
    (PR #437 panel); the open field's blank state is
    tracked with the same transitions as a recognised
    value, so a line break or a ':' before the name
    recovery-closes the unknown value and the name is
    recognised, as the game recognises it. A '#' with
    no name characters adds nothing to the game's
    buffer, so where the field is still blank the next
    '#' is still its first non-blank character and
    starts a new value: '##COURSE', '# #LIVES', and
    their kin recognise the second directive, where
    treating the first '#' as field text hid it
    (PR #437 Revision 1 panel). The two line rules differ,
    as in the game: that recovery treats both '\r' and '\n' as a
    line start, but a comment ends only at '\n', so a CR-only
    file's comment swallows the rest of the file here exactly as
    it does there while its missing-';' entries still recover.
    """
    directives = []
    index = 0
    length = len(text)
    # An unrecognised '#...' the game is still inside:
    # None, or its current field's blank state, tracked
    # with a recognised value's transitions. A colon-less
    # name met while it is open and non-blank is part of
    # that unknown value, not a directive (PR #437
    # panel). A recognised ':' or ';' form inside it is
    # still recognised here -- that half of the
    # outside-value bound family stands -- and consuming
    # it closes the unknown value, as its ';' or recovery
    # point closes the game's.
    open_blank = None
    while index < length:
        char = text[index]
        if char == "\\" and index + 1 < length:
            if open_blank is not None:
                open_blank = text[index + 1] in "\r\n"
            index += 2
            continue
        if char == "/" and text[index + 1:index + 2] == "/":
            while index < length and text[index] != "\n":
                index += 1
            continue
        if char != "#":
            if open_blank is not None:
                if char == ";":
                    open_blank = None
                elif char == ":" or char in "\r\n":
                    open_blank = True
                elif char not in " \t":
                    open_blank = False
            index += 1
            continue
        name_end = index + 1
        while name_end < length and (
                text[name_end].isalnum() or text[name_end] == "_"):
            name_end += 1
        if name_end == index + 1:
            # ReadBuf's first '#' only opens a value and
            # adds nothing to its buffer, so a second '#'
            # met while the field is still blank starts
            # the real value ('##COURSE'); inside a
            # non-blank unknown field it is field text
            # and the field stays non-blank.
            if open_blank is None or open_blank:
                open_blank = True
            index += 1
            continue
        name = text[index + 1:name_end].upper()
        if name_end >= length or text[name_end] not in ":;":
            if open_blank is not None and not open_blank:
                index += 1
                continue
            end = _colon_less_end(text, name_end)
            if end is None:
                open_blank = False
                index += 1
                continue
            directives.append(_Directive(
                name, index, end, name_end, name_end, False))
            open_blank = None
            index = end
            continue
        if text[name_end] == ";":
            directives.append(_Directive(
                name, index, name_end + 1, name_end, name_end, True))
            open_blank = None
            index = name_end + 1
            continue
        value_start = name_end + 1
        cursor = value_start
        terminated = False
        in_comment = False
        # Proposal 0043 stage 1: the engine's field-blank
        # recovery. field_blank means the current field's
        # processed text since the last ':' or line break
        # holds only spaces/tabs (comments contribute only
        # their terminating newline; an escaped character
        # contributes both its characters). A '#' met while
        # it holds ends the value unterminated, exactly as
        # MsdFile::ReadBuf starts a new value there.
        field_blank = True
        while cursor < length:
            char = text[cursor]
            if in_comment:
                if char == "\n":
                    in_comment = False
                    field_blank = True
                cursor += 1
                continue
            if char == "\\" and cursor + 1 < length:
                # An escaped line break leaves the processed
                # parameter ending in that break, so the next
                # line's '#' recovers; any other escaped
                # character is non-blank field content.
                field_blank = text[cursor + 1] in "\r\n"
                cursor += 2
                continue
            if char == "/" and text[cursor + 1:cursor + 2] == "/":
                in_comment = True
                cursor += 2
                continue
            if char == ";":
                terminated = True
                break
            if char == "#" and field_blank:
                break
            if char == ":":
                field_blank = True
            elif char in "\r\n":
                field_blank = True
            elif char not in " \t":
                field_blank = False
            cursor += 1
        end = cursor + 1 if terminated else cursor
        directives.append(_Directive(
            name, index, end, value_start, cursor, terminated))
        open_blank = None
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


def _closed_by_hash(text: str, directive: _Directive) -> bool:
    """An unterminated directive closed by a following '#'.

    The scanner's recovery point is that '#' itself; end of
    file (or a comment swallowing the rest) leaves the
    recovery point at the text's end. The game trims
    trailing whitespace from the last value only in the
    following-'#' case (Proposal 0039 stage 1).
    """
    return (not directive.terminated
            and directive.end < len(text)
            and text[directive.end] == "#")


def _colon_less_recovery_raw(raw: str) -> bool:
    """Whether raw alone is a colon-less recovery directive.

    Its recognition depended on the following '#' that
    closed it, which the raw text does not carry
    (Proposal 0043 stage 2), so a rescan of the raw alone
    finds no directive; appending that '#' restores the
    shape the game read.
    """
    directives = _scan_directives(raw + "#")
    return bool(
        directives and directives[0].start == 0
        and directives[0].end == len(raw)
        and raw[directives[0].value_start - 1] != ":")


def _open_comment_start(text: str, directive: _Directive):
    """Offset of a comment still open at a directive's end.

    None when the value ends outside a comment. A repair
    ';' appended inside such a comment would be comment
    text, not a terminator, so exact preservation places
    it before the comment instead -- and appended bytes,
    which cannot reach before it, cannot repair the shape
    at all (Proposal 0043 stage 1, Revision 2).
    """
    cursor = directive.value_start
    comment_start = None
    while cursor < directive.value_end:
        char = text[cursor]
        if comment_start is not None:
            if char == "\n":
                comment_start = None
            cursor += 1
            continue
        if char == "\\" and cursor + 1 < directive.value_end:
            cursor += 2
            continue
        if char == "/" and text[cursor + 1:cursor + 2] == "/":
            comment_start = cursor
            cursor += 2
            continue
        cursor += 1
    return comment_start


def _directive_parameters(text: str, directive: _Directive,
                          closed_by_hash: bool = False) -> list:
    """A directive's parameters exactly as the game reads them.

    Comments are stripped (their terminating newline stays,
    as it enters the engine's parameter) and nothing else is
    trimmed, except that a value closed by a following '#'
    has trailing space/tab/CR/LF trimmed from its last
    parameter -- the missing-';' recovery trim (Proposal
    0043 stage 1). A colon-less terminated directive
    ('#SONG;') has no parameters at all.
    """
    if text[directive.value_start - 1] != ":":
        return []
    fields = _directive_fields(text, directive)
    parameters = [
        _strip_course_comments(text[start:end])
        for start, end in fields]
    if closed_by_hash and parameters:
        parameters[-1] = parameters[-1].rstrip(" \t\r\n")
    return parameters


def _exact_empty_selector(node) -> bool:
    """Whether a #SONG node's selector parameter is exactly empty.

    Judged on the engine parameter, not the field reader's
    trimmed interpretation (Proposal 0043 stage 1): a
    recovery-emptied or comment-to-EOF selector is empty,
    while a terminated whitespace-only, no-break-space, or
    escaped-space selector is a non-empty selector that
    merely fails lookup.
    """
    directives = _scan_directives(node.raw)
    if not directives:
        # A colon-less recovery #SONG has no selector
        # parameter at all (Proposal 0043 stage 2).
        return bool(node.closed_by_hash
                    and _colon_less_recovery_raw(node.raw))
    parameters = _directive_parameters(
        node.raw, directives[0],
        closed_by_hash=node.closed_by_hash)
    return not parameters or parameters[0] == ""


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


def _alone_line_delete_range(text, directive, siblings):
    """Whole-line delete range when alone on its line.

    CR and LF are both line breaks (CR-only files, PR #394
    panel); CRLF is one break, so the LF completing the pair
    is consumed too. Alone is judged after removing every
    sibling directive on the line, so two directives sharing
    an otherwise-empty line delete the line once between them.
    """
    line_start = max(text.rfind("\n", 0, directive.start),
                     text.rfind("\r", 0, directive.start)) + 1
    breaks = [at for at in (text.find("\n", directive.end),
                            text.find("\r", directive.end))
              if at >= 0]
    if breaks:
        line_end = min(breaks) + 1
        if text[line_end - 1] == "\r" and line_end < len(text) \
                and text[line_end] == "\n":
            line_end += 1
    else:
        line_end = len(text)
    remaining = list(text[line_start:line_end])
    for other in siblings:
        for index in range(max(other.start, line_start),
                           min(other.end, line_end)):
            remaining[index - line_start] = " "
    if "".join(remaining).strip(" \t\r\n"):
        return (directive.start, directive.end)
    return (line_start, line_end)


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
        return _alone_line_delete_range(
            text, directive, meter_directives)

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



def _canonical_join(text: str) -> str:
    """Comma tokens trimmed (exact set), empties dropped, joined."""
    return ", ".join(
        token for token in
        (part.strip(_ENTRY_TRIM) for part in str(text).split(","))
        if token)


def _tokenize_third_field(text, span, base):
    """Third-field token records (Proposal 0038).

    Splits on commas outside comments only — the engine
    removes comments before splitting, so a comma inside a
    comment separates nothing. Interpretation trims exactly
    space/tab/CR/LF and ASCII-folds A-Z only, with no
    backslash unescaping: a vertical-tab-prefixed or escaped
    keyword spelling records as a mod, as the game reads it.
    Spans are relative to base (the directive start).
    """
    start, end = span
    raw_spans = []
    cursor = start
    token_start = start
    in_comment = False
    while cursor < end:
        char = text[cursor]
        if in_comment:
            if char == "\n":
                in_comment = False
            cursor += 1
            continue
        if char == "\\" and cursor + 1 < end:
            cursor += 2
            continue
        if char == "/" and text[cursor + 1:cursor + 2] == "/":
            in_comment = True
            cursor += 2
            continue
        if char == ",":
            raw_spans.append((token_start, cursor))
            token_start = cursor + 1
        cursor += 1
    raw_spans.append((token_start, end))
    tokens = []
    for raw_start, raw_end in raw_spans:
        significant = []
        cursor = raw_start
        in_comment = False
        while cursor < raw_end:
            char = text[cursor]
            if in_comment:
                if char == "\n":
                    # The game keeps the newline ending a comment
                    # in the token text, so a comment splitting a
                    # word does not join it: showcou//c<LF>rse is
                    # a mod, not the keyword (PR #398 panel).
                    significant.append((char, cursor))
                    in_comment = False
                cursor += 1
                continue
            if char == "\\" and cursor + 1 < raw_end:
                significant.append((char, cursor))
                significant.append((text[cursor + 1], cursor + 1))
                cursor += 2
                continue
            if char == "/" and text[cursor + 1:cursor + 2] == "/":
                in_comment = True
                cursor += 2
                continue
            significant.append((char, cursor))
            cursor += 1
        while significant and significant[0][0] in _ENTRY_TRIM:
            significant.pop(0)
        while significant and significant[-1][0] in _ENTRY_TRIM:
            significant.pop()
        if not significant:
            tokens.append(ThirdFieldToken(
                "empty", (raw_start - base, raw_start - base),
                (raw_start - base, raw_end - base)))
            continue
        value_text = "".join(char for char, _pos in significant)
        discontinuous = any(
            significant[i + 1][1] != significant[i][1] + 1
            for i in range(len(significant) - 1))
        span_rel = (significant[0][1] - base,
                    significant[-1][1] + 1 - base)
        raw_rel = (raw_start - base, raw_end - base)
        folded = _ascii_fold(value_text)
        if folded == "showcourse":
            kind, value = "secret", "show"
        elif folded == "noshowcourse":
            kind, value = "secret", "hide"
        elif folded == "nodifficult":
            kind, value = "no_difficult", True
        elif len(folded) > 5 and folded.startswith("award"):
            kind = "award"
            value = engine_string_to_int(value_text[5:])
        else:
            kind, value = "mod", value_text
        tokens.append(ThirdFieldToken(
            kind, span_rel, raw_rel, value, discontinuous))
    return tuple(tokens)


def _third_field_settings(tokens):
    """Settings from token records: first secret/award win."""
    secret = None
    award = None
    award_seen = False
    no_difficult = False
    mods = []
    for token in tokens:
        if token.kind == "secret" and secret is None:
            secret = token.value
        elif token.kind == "no_difficult":
            no_difficult = True
        elif token.kind == "award" and not award_seen:
            award_seen = True
            award = token.value if token.value >= 0 else None
        elif token.kind == "mod":
            mods.append(token.value)
    return secret, no_difficult, award, ", ".join(mods)


def _parse_attack_directive(text, directive):
    """(clean, attacks) for one #MODS directive (Proposal 0038).

    Effective attacks follow the engine: TIME/LEN persist
    across groups within the directive, END= converts at the
    completing MODS= into that persistent length (END=-9999 is
    the engine's unset sentinel and converts nothing), the
    no-TIME sentinel is -10000 (displayed
    as start 0, but END=10 alone yields length 10010),
    non-positive length clamps to 0, and a mods value is cut
    at a second '='. Clean means terminated, no comment or
    escape, every field KEY=VALUE with a known key, no second
    '=' in a MODS value, and no partial group trailing.
    """
    fields = _directive_fields(text, directive)
    raw = text[directive.start:directive.end]
    clean = directive.terminated and "\\" not in raw
    cursor = 0
    while clean and cursor < len(raw):
        if raw[cursor:cursor + 2] == "//":
            clean = False
        cursor += 1
    attacks = []
    start = -10000.0
    length = 0.0
    # The engine's unset END sentinel; an explicit END=-9999
    # therefore leaves the current length alone.
    end_value = -9999.0
    last_mods_index = -1
    for index, span in enumerate(fields):
        field_text = _strip_course_comments(text[span[0]:span[1]])
        if "=" not in field_text:
            clean = False
            continue
        key, _eq, rest = field_text.partition("=")
        key = _ascii_fold(key.strip(_ENTRY_TRIM)).upper()
        if key not in ("TIME", "LEN", "END", "MODS"):
            clean = False
            continue
        value = rest.split("=")[0]
        if key == "MODS" and "=" in rest:
            clean = False
        if key == "TIME":
            start = max(engine_string_to_float(value), 0.0)
        elif key == "LEN":
            length = engine_string_to_float(value)
        elif key == "END":
            end_value = engine_string_to_float(value)
        else:
            last_mods_index = index
            if end_value != -9999.0:
                # END converts into the persistent length, so a
                # later group with no LEN/END inherits it, as in
                # the engine (PR #398 panel).
                length = end_value - start
                end_value = -9999.0
            if length <= 0:
                length = 0.0
            attacks.append(TimedAttack(
                start=_float32(0.0 if start == -10000.0 else start),
                length=_float32(length),
                mods=_canonical_join(value)))
    if last_mods_index != len(fields) - 1:
        clean = False
    if text[directive.value_start - 1] != ":":
        clean = False
    return clean, tuple(attacks)


def document_has_anchored_gain(document, rows=None,
                               title=None, details=None) -> bool:
    """Whether anchored text carries a #GAINSECONDS directive.

    The append confirmation reads this from the file text, so
    an explicit zero folded into details by save-new — equal
    to the default details value — still asks before being
    left unappended (Proposal 0038). The scan runs over the
    repaired joined output (Proposal 0043 stage 2), not the
    opened segments in isolation: a sole colon-less anchored
    gain is recognised only by the entry '#' after it, which
    no segment alone carries. Only directives standing in
    anchored pieces count -- a per-entry gain override in a
    prefix chunk is written on append, not lost.
    """
    if document is None:
        return False
    text, placed = _repaired_joined(
        document, list(rows) if rows is not None else [],
        document.title if title is None else title, details)
    anchored_spans = [
        (offset, offset + len(piece.text))
        for piece, offset in placed if piece.anchored]
    return any(
        directive.name == "GAINSECONDS"
        and any(start <= directive.start < end
                for start, end in anchored_spans)
        for directive in _scan_directives(text))


def _prefix_records(text, directives, chunks, kind):
    """Gain/attack records for one entry's prefix.

    Returns (gain_occurrences, attack_directives,
    preserved_attacks, preserved_notes, parsed_gain,
    clean_attacks, criteria_prefix). Criteria entries get
    only the display record: no occurrence or directive
    records, so the serializer can never rewrite their prefix.
    """
    def chunk_for(directive):
        for order, chunk in chunks:
            if order <= directive.start < order + len(chunk):
                return order, chunk
        return None

    gain_directives = [
        d for d in directives
        if d.name == "GAINSECONDS" and chunk_for(d) is not None]
    mods_directives = [
        d for d in directives
        if d.name == "MODS" and chunk_for(d) is not None]
    parsed_gain = None
    for directive in gain_directives:
        fields = _directive_fields(text, directive)
        parsed_gain = max(engine_string_to_float(
            _numeric_field_value(text, fields[0])), 0.0)
    if kind == "songselect":
        attack_count = 0
        zero_attack = False
        for directive in mods_directives:
            _clean, attacks = _parse_attack_directive(
                text, directive)
            attack_count += len(attacks)
            if not attacks:
                zero_attack = True
        return ((), (), (), (), None, (),
                CriteriaPrefix(parsed_gain, attack_count,
                               zero_attack))
    occurrences = []
    for directive in gain_directives:
        order, _chunk = chunk_for(directive)
        fields = _directive_fields(text, directive)
        span = _field_span(text, fields[0])
        occurrences.append(GainOccurrence(
            chunk_order=order,
            span=(span[0] - order, span[1] - order),
            directive_span=(directive.start - order,
                            directive.end - order),
            value=max(engine_string_to_float(
                _numeric_field_value(text, fields[0])), 0.0),
            colon_less=text[directive.value_start - 1] != ":",
            delete_range=_alone_line_delete_range(
                text, directive, gain_directives)))
    attack_records = []
    preserved = []
    notes = []
    clean_attacks = []
    parsed_directives = [
        (directive, *_parse_attack_directive(text, directive))
        for directive in mods_directives]
    # Only clean directives are deletion siblings: an unclean
    # directive sharing the line is preserved text, so its
    # presence must keep the line (PR #399 panel).
    clean_directives = [
        directive for directive, clean, _attacks
        in parsed_directives if clean]
    for directive, clean, attacks in parsed_directives:
        order, _chunk = chunk_for(directive)
        attack_records.append(AttackDirective(
            chunk_order=order,
            directive_span=(directive.start - order,
                            directive.end - order),
            delete_range=_alone_line_delete_range(
                text, directive, clean_directives),
            clean=clean, attacks=attacks,
            raw=text[directive.start:directive.end]))
        if clean:
            clean_attacks.extend(attacks)
        elif attacks:
            preserved.extend(attacks)
        else:
            notes.append(text[directive.start:directive.end])
    return (tuple(occurrences), tuple(attack_records),
            tuple(preserved), tuple(notes), parsed_gain,
            tuple(clean_attacks), None)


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

    def records_in(start, end, chunk_order=None, base=None):
        """Repair state for the directives inside [start, end).

        span is relative to base, the containing segment or
        chunk's start, so the serializer can map it through
        that piece's rewrites to the emitted text.
        """
        if base is None:
            base = start
        return tuple(
            _PieceDirective(
                directive.name,
                text[directive.start:directive.end],
                directive.terminated,
                _closed_by_hash(text, directive),
                _following_hash(
                    text[min(directive.end, end):]),
                chunk_order,
                (directive.start - base,
                 min(directive.end, end) - base),
                directive.end > end,
                text[directive.value_start - 1] != ":")
            for directive in directives
            if start <= directive.start < end)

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
                slot, directive.start, text[directive.start:seg_end],
                records_in(directive.start, seg_end,
                           base=directive.start)))
            cursor = seg_end
        if end > cursor:
            chunks.append((cursor, text[cursor:end]))

    if not entry_directives:
        if text:
            anchored.append(AnchoredSegment(
                0, 0, text, records_in(0, len(text))))
    else:
        if prefix_start > 0:
            anchored.append(AnchoredSegment(
                0, 0, text[:prefix_start],
                records_in(0, prefix_start)))
        split_region(prefix_start, first_entry_start, 0,
                     prefix_chunks[0])
        raw_ends = []
        suffix_ends = []
        for directive in entry_directives:
            if directive.terminated:
                raw_ends.append(directive.end)
                suffix_ends.append(_suffix_end(
                    text, directive.end, directive_starts))
            elif text[directive.value_start - 1] != ":":
                # Colon-less: the node owns its name line
                # only; blank and comment lines under it
                # partition with the following entry.
                raw_end = _colon_less_line_end(text, directive)
                raw_ends.append(raw_end)
                suffix_ends.append(raw_end)
            else:
                raw_ends.append(directive.end)
                suffix_ends.append(directive.end)
        for index in range(len(entry_directives) - 1):
            split_region(suffix_ends[index],
                         entry_directives[index + 1].start,
                         index + 1, prefix_chunks[index + 1])
        trailer_start = suffix_ends[-1]
        if trailer_start < len(text):
            anchored.append(AnchoredSegment(
                None, trailer_start, text[trailer_start:],
                records_in(trailer_start, len(text))))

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
        chunks = tuple(prefix_chunks[index])
        (gain_occurrences, attack_directives, preserved_attacks,
         preserved_notes, parsed_gain, clean_attacks,
         criteria_prefix) = _prefix_records(
             text, directives, chunks,
             "songselect" if directive.name == "SONGSELECT"
             else "song")
        prefix_directives = tuple(
            record
            for order, chunk in chunks
            for record in records_in(
                order, order + len(chunk), chunk_order=order,
                base=order))
        parameters = _directive_parameters(
            text, directive,
            closed_by_hash=_closed_by_hash(text, directive))
        if directive.name == "SONGSELECT":
            node = CourseEntry(
                entry_id=index,
                prefix=chunks,
                raw=text[directive.start:raw_ends[index]],
                suffix=text[raw_ends[index]:suffix_end],
                kind="songselect",
                criteria=":".join(
                    _field_value(text, span) for span in fields),
                classification=criteria_classification(
                    text[directive.start:raw_ends[index]],
                    closed_by_hash=_closed_by_hash(text, directive)),
                unterminated=not directive.terminated,
                closed_by_hash=_closed_by_hash(text, directive),
                following_hash=_following_hash(text[suffix_end:]),
                colon_less=text[directive.value_start - 1] != ":",
                criteria_prefix=criteria_prefix,
                prefix_directives=prefix_directives,
            )
        else:
            tokens = ()
            secret = no_difficult = award = None
            mods = ""
            if len(fields) >= 3:
                tokens = _tokenize_third_field(
                    text, fields[2], directive.start)
                (secret, no_difficult,
                 award, mods) = _third_field_settings(tokens)
            node = CourseEntry(
                entry_id=index,
                prefix=chunks,
                raw=text[directive.start:raw_ends[index]],
                suffix=text[raw_ends[index]:suffix_end],
                kind="song",
                path=_field_value(text, fields[0]) if fields else "",
                difficulty=(_field_value(text, fields[1])
                            if len(fields) > 1 else ""),
                classification="unresolved",
                unterminated=not directive.terminated,
                closed_by_hash=_closed_by_hash(text, directive),
                following_hash=_following_hash(text[suffix_end:]),
                colon_less=text[directive.value_start - 1] != ":",
                parsed_settings=EntrySettings(
                    secret=secret,
                    no_difficult=bool(no_difficult),
                    award=award, mods=mods, gain=parsed_gain,
                    attacks=clean_attacks),
                third_tokens=tokens,
                gain_occurrences=gain_occurrences,
                attack_directives=attack_directives,
                preserved_attacks=preserved_attacks,
                preserved_notes=preserved_notes,
                prefix_directives=prefix_directives,
                exact_path=parameters[0] if parameters else "",
                exact_difficulty=(parameters[1]
                                  if len(parameters) > 1 else ""),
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
    entry_raw: str | None = None
    # The piece's directives as opened (Proposal 0043
    # stage 1 repair state); generated pieces carry none.
    directives: tuple = ()
    # Document-anchored text (not an entry prefix chunk),
    # so the joined-output gain scan can tell an anchored
    # #GAINSECONDS from a per-entry one (stage 2).
    anchored: bool = False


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


def _piece_text_mapped(text, source_start, segment_order, rewrites,
                deletions, extra_spans=(), before=(), after=(),
                at_eof=False):
    """One emitted piece with its rewrites and deletions applied.

    before/after are the emitted neighbours as (text,
    source_start) pairs, source_start None for generated or
    entry text, so deletion whitespace is judged on the
    emitted line a directive sits on, across piece boundaries
    (a meter in an anchored segment beside a #MODS in the
    prefix chunk). Spaces/tabs between two deletions on one
    line are swallowed with them; indentation after a
    deletion that consumed its line break is the next line's
    and stays. When deletions and spaces are all a line
    holds, the line goes whole — indentation and break
    included — instead of leaving an empty line behind
    (PR #399 panel). Spaces beside surviving text stay
    byte-identical.
    """
    spans = list(rewrites.get(segment_order, ()))
    spans.extend(extra_spans)
    segments = list(before) + [(text, source_start)] + list(after)
    context = "".join(segment_text
                      for segment_text, _start in segments)
    piece_at = sum(len(segment_text)
                   for segment_text, _start in before)
    deleted = [False] * len(context)
    cursor = 0
    for segment_text, segment_start in segments:
        if segment_start is not None:
            for index in range(len(segment_text)):
                offset = segment_start + index
                if any(start <= offset < end
                       for start, end in deletions):
                    deleted[cursor + index] = True
        cursor += len(segment_text)
    # Union overlapping/touching deletions (cross-mechanism,
    # Proposal 0038): a gain clear overlapping a meter clear
    # through a line-crossing comment deletes once. Clusters
    # then join across same-line spaces/tabs, but not across
    # indentation following a deleted line break.
    clusters = []
    index = 0
    while index < len(context):
        if not deleted[index]:
            index += 1
            continue
        end = index
        while end < len(context) and deleted[end]:
            end += 1
        if clusters and context[clusters[-1][1] - 1] \
                not in "\r\n" and set(
                    context[clusters[-1][1]:index]) <= {" ", "\t"}:
            clusters[-1] = (clusters[-1][0], end)
        else:
            clusters.append((index, end))
        index = end
    merged = []
    for start, end in clusters:
        if end <= piece_at or start >= piece_at + len(text):
            continue
        line_start = max(context.rfind("\n", 0, start),
                         context.rfind("\r", 0, start)) + 1
        if line_start == 0 and not (
                before == () and source_start == 0):
            # The line may extend past the known neighbours;
            # only the file's first line is certainly whole.
            line_start = None
        breaks = [at for at in (context.find("\n", end),
                                context.find("\r", end))
                  if at >= 0]
        if end > start and deleted[end - 1] \
                and context[end - 1] in "\r\n":
            # The cluster already consumed its line break; a
            # following blank line is the file's and stays.
            line_end = break_end = end
        elif breaks:
            line_end = min(breaks)
            break_end = line_end + 1
            if context[line_end] == "\r" \
                    and context[break_end:break_end + 1] == "\n":
                break_end += 1
        elif at_eof:
            line_end = break_end = len(context)
        else:
            line_end = break_end = None
        if line_start is not None and line_end is not None \
                and all(deleted[at] or context[at] in " \t"
                        for at in range(line_start, line_end)):
            start, end = line_start, break_end
        start = max(start, piece_at) - piece_at
        end = min(end, piece_at + len(text)) - piece_at
        if start < end:
            merged.append((start, end, ""))
    # A value rewrite inside its own piece's deletion is
    # subsumed by it rather than applied.
    spans = [
        span for span in spans
        if not any(span[0] >= start and span[1] <= end
                   for start, end, _repl in merged)]
    spans.extend(merged)
    if spans:
        text = _apply_rewrites(text, spans)
    return text, spans, merged


def _piece_text(text, source_start, segment_order, rewrites,
                deletions, extra_spans=(), before=(), after=(),
                at_eof=False):
    """_piece_text_mapped's text alone; see its docstring."""
    return _piece_text_mapped(
        text, source_start, segment_order, rewrites, deletions,
        extra_spans, before, after, at_eof)[0]


def _map_piece_records(records, spans, deletions):
    """Opened directive records mapped to emitted piece text.

    A record a deletion covers is gone and drops out; the
    rest keep their opened raw text and boundary state,
    with span moved through the piece's rewrites so the
    repair pass and backstop can find the directive as
    emitted even where a rewrite merged it with what
    follows in the joined output (Proposal 0043 stage 1).
    """
    def map_offset(offset, is_end):
        shift = 0
        for start, end, replacement in sorted(spans):
            if offset >= end:
                shift += len(replacement) - (end - start)
            elif start < offset < end:
                return start + shift + (
                    len(replacement) if is_end else 0)
            else:
                break
        return offset + shift

    mapped = []
    for record in records:
        start, end = record.span
        if any(d_start <= start and end <= d_end
               for d_start, d_end, _repl in deletions):
            continue
        mapped.append(record._replace(span=(
            map_offset(start, False), map_offset(end, True))))
    return tuple(mapped)


def _last_significant(text, start, end):
    """Offset just past the last significant char in a span.

    Significant means outside comments and not space/tab/CR/LF.
    Returns start when the span holds nothing significant.
    """
    last = start
    cursor = start
    in_comment = False
    while cursor < end:
        char = text[cursor]
        if in_comment:
            if char == "\n":
                in_comment = False
            cursor += 1
            continue
        if char == "\\" and cursor + 1 < end:
            last = cursor + 2
            cursor += 2
            continue
        if char == "/" and text[cursor + 1:cursor + 2] == "/":
            in_comment = True
            cursor += 2
            continue
        if char not in _ENTRY_TRIM:
            last = cursor + 1
        cursor += 1
    return last


def _rewrite_third_field(node, settings) -> str:
    """Token surgery inside raw for changed families (0038).

    Removing a keyword removes every token of that family with
    one adjacent comma, so a shadowed duplicate cannot
    resurrect; setting one replaces the first token's place
    or appends before any trailing comment. Comments, extra
    fields, and untouched spellings are preserved; the one
    exception is a comment inside a changed token, whose
    whole span is spent.
    """
    parsed = node.parsed_settings
    secret_changed = settings.secret != parsed.secret
    nodiff_changed = settings.no_difficult != parsed.no_difficult
    award_changed = settings.award != parsed.award
    mods_changed = settings.mods != parsed.mods
    if not (secret_changed or nodiff_changed
            or award_changed or mods_changed):
        return node.raw
    directives = _scan_directives(node.raw)
    directive = directives[0] if directives else None
    if directive is None or \
            node.raw[directive.value_start - 1] != ":":
        # Colon-less #SONG (terminated, bare, or recovery,
        # Proposal 0043 stage 2): no field structure to
        # preserve, but its comment text is carried
        # verbatim into the regenerated line, never
        # silently dropped by a settings edit.
        comments = _comments_in(node.raw)
        result = (f"#SONG:{node.path}:{node.difficulty}:"
                  f"{_third_field_text(settings)};")
        if comments:
            result += " " + "\n".join(comments)
            if not result.endswith("\n"):
                result += "\n"
        if not _third_field_matches(result, settings, comments):
            raise AssertionError(
                "third-field regenerate does not re-read "
                "as target with its comments preserved")
        return result
    fields = _directive_fields(node.raw, directive)
    if len(fields) < 3:
        insert_at = _last_significant(
            node.raw, directive.value_start, directive.value_end)
        missing = ":" * (3 - len(fields))
        addition = missing + _third_field_text(settings)
        return (node.raw[:insert_at] + addition
                + node.raw[insert_at:])
    tokens = node.third_tokens
    replacements = {}
    removals = set()
    appends = []

    def plan_family(kind, changed, new_text):
        if not changed:
            return
        family = [i for i, token in enumerate(tokens)
                  if token.kind == kind]
        if new_text is None:
            removals.update(family)
        elif family:
            replacements[family[0]] = new_text
            removals.update(family[1:])
        else:
            appends.append(new_text)

    plan_family(
        "secret", secret_changed,
        {"show": "showcourse", "hide": "noshowcourse"}.get(
            settings.secret))
    plan_family(
        "no_difficult", nodiff_changed,
        "nodifficult" if settings.no_difficult else None)
    plan_family(
        "award", award_changed,
        f"award{settings.award}"
        if settings.award is not None else None)
    plan_family(
        "mod", mods_changed, settings.mods or None)
    spans = []
    for index, text in replacements.items():
        token = tokens[index]
        span = token.raw_span if token.discontinuous else token.span
        spans.append((span[0], span[1], text))
    removal_spans = []
    for index in removals:
        token = tokens[index]
        # Delete the significant text and one adjacent comma as
        # separate spans, so a comment beside the token stands
        # (clearing the mods of "2x // a, b" leaves the comment
        # in an otherwise empty field). A discontinuous token
        # spends its whole span, comment included.
        if token.discontinuous:
            removal_spans.append(token.raw_span)
        else:
            removal_spans.append(token.span)
        start, end = token.raw_span
        if index + 1 < len(tokens) and end < len(node.raw) \
                and node.raw[end] == ",":
            comma_end = end + 1
            while comma_end < len(node.raw) \
                    and node.raw[comma_end] in " \t":
                comma_end += 1
            removal_spans.append((end, comma_end))
        elif index > 0 and start > 0 and node.raw[start - 1] == ",":
            comma_start = start - 1
            while comma_start > 0 \
                    and node.raw[comma_start - 1] in " \t":
                comma_start -= 1
            comma_end = start
            while comma_end < token.span[0] \
                    and node.raw[comma_end] in " \t":
                comma_end += 1
            removal_spans.append((comma_start, comma_end))
    merged = []
    for start, end in sorted(removal_spans):
        # Merge across a whitespace-only gap too (the space
        # or line break before a removed token's comma, so
        # adjacent removals leave no empty slot between
        # commas); a gap holding a comment keeps the spans
        # separate so it stands.
        if merged and (start <= merged[-1][1] or all(
                char in _ENTRY_TRIM
                for char in node.raw[merged[-1][1]:start])):
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    # Tokens still standing after removals/replacements decide
    # the append separator: no survivor needs no comma, a
    # trailing empty token already carries its comma (reusing
    # it, never doubling it), anything else needs ", ".
    surviving = [
        index for index, token in enumerate(tokens)
        if token.kind != "empty" and index not in removals]
    trailing_comma = bool(
        surviving and len(tokens) > 1
        and tokens[-1].kind == "empty"
        and surviving[-1] == len(tokens) - 2)
    if appends:
        field_start, field_end = fields[2]
        insert_at = _last_significant(
            node.raw, field_start, field_end)
        # A trailing empty token ("noshowcourse , ") puts the
        # insertion point inside the merged removal of the last
        # significant token and its following comma. Replace
        # that removal with the appended settings plus the
        # separator suffix it carried, instead of emitting an
        # insertion overlapping a deletion (PR #398 panel).
        # The same holds inside a replacement span, which a
        # comment-split token's whole-span replacement can
        # produce ("awar//c<LF>d2" with mods replaced and a
        # setting appended): fold the appends into it.
        containing = [
            (start, end) for start, end in merged
            if start < insert_at < end]
        if containing:
            start, end = containing[0]
            suffix = node.raw[insert_at:end]
            if not all(char in " \t," for char in suffix):
                suffix = ""
            spans.append(
                (start, end, ", ".join(appends) + suffix))
            merged.remove((start, end))
            appends = []
        else:
            for position, (start, end, text) in enumerate(spans):
                if start < insert_at < end:
                    spans[position] = (
                        start, end,
                        text + ", " + ", ".join(appends))
                    appends = []
                    break
    spans.extend((start, end, "") for start, end in merged)
    if appends:
        field_start, field_end = fields[2]
        insert_at = _last_significant(
            node.raw, field_start, field_end)
        if insert_at == field_start:
            addition = ", ".join(appends)
            # Before a leading comment, with a space so the
            # comment stays a comment.
            if node.raw[field_start:field_end].lstrip(
                    _ENTRY_TRIM).startswith("//"):
                addition += " "
            spans.append((field_start, field_start, addition))
        elif not surviving:
            # Every significant token is being removed, so the
            # appends stand alone: no leading comma.
            spans.append((insert_at, insert_at,
                          ", ".join(appends)))
        elif trailing_comma:
            spans.append((insert_at, insert_at,
                          " " + ", ".join(appends)))
        else:
            # A removal ending at the insertion point may leave
            # a separator comma standing before it ("reverse,
            # noshowcourse," cleared and appended to), or may
            # have taken the separator with it ("reverse,
            # noshowcourse"). Only the second needs a comma.
            separator = ", "
            for start, end in merged:
                if start < insert_at <= end:
                    before = start
                    while before > field_start and \
                            node.raw[before - 1] in _ENTRY_TRIM:
                        before -= 1
                    if before > field_start and \
                            node.raw[before - 1] == ",":
                        separator = ""
                    break
            spans.append((insert_at, insert_at,
                          separator + ", ".join(appends)))
    if not spans:
        return node.raw
    try:
        result = _apply_rewrites(node.raw, spans)
    except AssertionError:
        result = None
    if result is not None and _third_field_matches(result, settings):
        return result
    # Surgery on a comment-split token with several families
    # changing at once can still fuse tokens or overlap spans
    # in shapes no separator rule covers. Rather than crash or
    # write values the game reads differently, rebuild the
    # field token by token: untouched tokens keep their exact
    # text and comments outside a changed token stand, so
    # only a changed token's own comment is spent — the
    # proposal's one exception, never a whole-field erase
    # (PR #398 panel). Extra fields after it stand.
    field_start, field_end = fields[2]
    rebuilt = _rebuild_third_field(node, settings)
    result = (node.raw[:field_start] + rebuilt
              + node.raw[field_end:])
    if not _third_field_matches(result, settings):
        # A model bug, never a silent wrong write.
        raise AssertionError(
            "third-field rebuild does not re-read as target")
    return result


def _comments_in(text):
    """Comment texts (// to line end) in a fragment, in order."""
    comments = []
    cursor = 0
    while cursor < len(text):
        if text[cursor] == "\\" and cursor + 1 < len(text):
            cursor += 2
            continue
        if text[cursor:cursor + 2] == "//":
            end = text.find("\n", cursor)
            if end == -1:
                end = len(text)
            comments.append(text[cursor:end])
            cursor = end
            continue
        cursor += 1
    return comments


def _has_unterminated_comment(text):
    """Whether a comment in text runs to its end unclosed."""
    cursor = 0
    while cursor < len(text):
        if text[cursor] == "\\" and cursor + 1 < len(text):
            cursor += 2
            continue
        if text[cursor:cursor + 2] == "//":
            end = text.find("\n", cursor)
            if end == -1:
                return True
            cursor = end
            continue
        cursor += 1
    return False


def _rebuild_third_field(node, settings) -> str:
    """Token-by-token third field (the surgery fallback).

    Untouched tokens keep their exact raw text; a changed
    family's first token is replaced in place (comment
    material beside a non-discontinuous token stands), its
    duplicates and cleared tokens drop leaving any comment
    beside them, and a discontinuous changed token spends
    its whole span, comment included. Settings with no
    token append. Comment-only pieces join by line break,
    never by a comma that would leave an empty slot.
    """
    parsed = node.parsed_settings
    new_text = {}
    if settings.secret != parsed.secret:
        new_text["secret"] = {
            "show": "showcourse",
            "hide": "noshowcourse"}.get(settings.secret)
    if settings.no_difficult != parsed.no_difficult:
        new_text["no_difficult"] = (
            "nodifficult" if settings.no_difficult else None)
    if settings.award != parsed.award:
        new_text["award"] = (
            f"award{settings.award}"
            if settings.award is not None else None)
    if settings.mods != parsed.mods:
        new_text["mod"] = settings.mods or None
    pieces = []          # (text, comment_only)
    seen = set()
    for token in node.third_tokens:
        raw_start, raw_end = token.raw_span
        raw_text = node.raw[raw_start:raw_end]
        if token.kind == "empty":
            comments = _comments_in(raw_text)
            if comments:
                pieces.append(("\n".join(comments), True))
            continue
        if token.kind not in new_text:
            pieces.append((raw_text, False))
            continue
        first = token.kind not in seen
        seen.add(token.kind)
        replacement = new_text[token.kind] if first else None
        if token.discontinuous:
            # The one spent comment: inside a changed token.
            if replacement is not None:
                pieces.append((replacement, False))
            continue
        prefix = node.raw[raw_start:token.span[0]]
        suffix = node.raw[token.span[1]:raw_end]
        if replacement is not None:
            pieces.append(
                (prefix + replacement + suffix, False))
        else:
            comments = _comments_in(prefix + suffix)
            if comments:
                pieces.append(("\n".join(comments), True))
    for kind in ("secret", "no_difficult", "award", "mod"):
        if kind in new_text and kind not in seen \
                and new_text[kind] is not None:
            pieces.append((new_text[kind], False))
    rebuilt = ""
    previous_comment_only = False
    for text, comment_only in pieces:
        if not rebuilt:
            rebuilt = text
        elif comment_only and not previous_comment_only:
            # The comma goes before the comment, so the next
            # token can follow its line break with no empty
            # slot between commas.
            if _has_unterminated_comment(rebuilt):
                rebuilt += "\n"
            rebuilt += "," + text
        elif comment_only or previous_comment_only:
            if not rebuilt.endswith("\n"):
                rebuilt += "\n"
            rebuilt += text
        else:
            if _has_unterminated_comment(rebuilt):
                rebuilt += "\n"
            rebuilt += "," + text
        previous_comment_only = comment_only
    if _has_unterminated_comment(rebuilt):
        # Do not let a trailing comment swallow the field
        # terminator or an extra field after it.
        rebuilt += "\n"
    return rebuilt


def _third_field_matches(raw, settings, comments=()) -> bool:
    """Whether raw's third field re-reads as settings.

    The surgery verifier: secret, no-difficult, award, and the
    canonical mods join must all match the target, so a fused
    token ("ShowCourseaward5") or a swallowed separator is
    caught before it is written. comments, when given, must
    each stand verbatim in raw -- the colon-less regenerate
    branch's preservation check (Proposal 0043 stage 2).
    """
    if any(comment not in raw for comment in comments):
        return False
    directives = _scan_directives(raw)
    if not directives:
        return False
    fields = _directive_fields(raw, directives[0])
    if len(fields) < 3:
        return False
    tokens = _tokenize_third_field(raw, fields[2], 0)
    secret, no_difficult, award, mods = _third_field_settings(tokens)
    return (
        secret == settings.secret
        and no_difficult == settings.no_difficult
        and award == settings.award
        and mods == _canonical_join(settings.mods))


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

    Per-entry rewrites derive here too (Proposal 0038) — this is
    load-bearing: effect_snapshot and the deliberate-edit
    re-baseline read these pieces, so a rewrite derived only at
    serialize time would save correctly while the warning saw
    the old text. Deletions union per queue position, never
    globally: duplicate copies share source offsets, and one
    copy's clear must not reach its twin. Criteria rows derive
    no rewrites or ranges at all.
    """
    title_value = document.title if title is None else title.strip()
    rewrites, meter_deletions, insertions = _details_rewrites(
        document, title_value, details)
    pieces = []
    # Emitted neighbours for _piece_text's line judgement: the
    # previous entry (with its generated lines), then this
    # slot's items, generated lines, and entry.
    prev_emitted = ()
    trailer = [segment for segment in document.anchored
               if segment.slot is None]
    for slot in range(len(rows) + 1):
        row = rows[slot] if slot < len(rows) else None
        node = _row_node(row) if row is not None else None
        settings = row_entry_settings(row) if row is not None \
            else _DEFAULT_SETTINGS
        # This position's entry plan.
        gain_deletions = []
        attack_deletions = []
        chunk_spans: dict = {}
        generated = []
        entry_raw = node.raw if node is not None else None
        if node is not None and node.kind == "song":
            parsed = node.parsed_settings
            entry_raw = _rewrite_third_field(node, settings)
            gain = settings.gain
            if gain is not None:
                gain = _float32(float(gain))
            if gain != parsed.gain:
                if gain is None:
                    gain_deletions = [
                        occurrence.delete_range
                        for occurrence in node.gain_occurrences
                        if occurrence.delete_range is not None]
                elif node.gain_occurrences:
                    occurrence = node.gain_occurrences[-1]
                    replacement = format_course_gain(gain)
                    if occurrence.colon_less:
                        replacement = ":" + replacement
                    chunk_spans.setdefault(
                        occurrence.chunk_order, []).append(
                            (occurrence.span[0],
                             occurrence.span[1], replacement))
                else:
                    generated.append(
                        f"#GAINSECONDS:"
                        f"{format_course_gain(gain)};"
                        + document.newline)
            if settings.attacks != parsed.attacks:
                # Delete every clean directive and insert one
                # canonical directive before the entry, after
                # any inserted gain line. Preserved directives
                # (unclean, with attacks) are never rewritten;
                # the modal makes that list read-only. A
                # zero-attack preserved directive stands.
                attack_deletions = [
                    record.delete_range
                    for record in node.attack_directives
                    if record.clean
                    and record.delete_range is not None]
                if settings.attacks:
                    generated.append(
                        canonical_mods_line(settings.attacks)
                        + document.newline)
        elif row is not None and node is None:
            if settings.gain is not None:
                generated.append(
                    f"#GAINSECONDS:"
                    f"{format_course_gain(settings.gain)};"
                    + document.newline)
            if settings.attacks:
                generated.append(
                    canonical_mods_line(settings.attacks)
                    + document.newline)
        prefix_deletions = (
            list(meter_deletions) + gain_deletions
            + attack_deletions)
        # Raw slot items first, so each piece's deletion
        # whitespace can be judged against its emitted
        # neighbours. Insertions are generated text (no
        # source); anchored segments and prefix chunks carry
        # their source offsets.
        items = []
        for segment in document.anchored:
            if segment.slot is None:
                continue
            if segment.slot == slot or (
                    slot == len(rows) and segment.slot > slot):
                items.append((segment.order, segment.text,
                              segment.order, segment.order, (),
                              segment.directives, True))
        if slot == 0:
            for order, text in insertions:
                items.append((order, text, None, None, (), (),
                              False))
        if node is not None:
            for order, chunk in node.prefix:
                items.append((order, chunk, order, None,
                              chunk_spans.get(order, ()),
                              tuple(
                                  record for record in
                                  node.prefix_directives
                                  if record.chunk_order == order),
                              False))
        items.sort(key=lambda item: item[0])
        if slot < len(rows):
            if node is not None:
                entry_text = entry_raw + node.suffix
            else:
                entry_text = course_song_line(
                    str(row.get("Course path", "")),
                    str(row.get("Difficulty", "")),
                    settings) + document.newline
            following = [(text, None) for text in generated]
            following.append((entry_text, None))
            at_eof = False
        elif trailer:
            following = [(segment.text, segment.order)
                         for segment in trailer]
            at_eof = False
        else:
            following = []
            at_eof = True
        slot_pieces = []
        for index, (order, text, source_start,
                    segment_order, extra,
                    records, anchored) in enumerate(items):
            if source_start is None:
                slot_pieces.append(_Piece(
                    "text", text, join_before=True))
                continue
            before = prev_emitted + tuple(
                (item_text, item_start)
                for _order, item_text, item_start,
                _segment, _extra, _records, _anch in items[:index])
            after = tuple(
                (item_text, item_start)
                for _order, item_text, item_start,
                _segment, _extra, _records, _anch
                in items[index + 1:]) \
                + tuple(following)
            emitted, spans, deletions = _piece_text_mapped(
                text, source_start, segment_order, rewrites,
                prefix_deletions, extra, before=before,
                after=after, at_eof=at_eof)
            slot_pieces.append(_Piece(
                "text", emitted,
                source_start=source_start,
                directives=_map_piece_records(
                    records, spans, deletions),
                anchored=anchored))
        if node is not None and node.generated and slot_pieces:
            first = slot_pieces[0]
            if first.text and not first.text.startswith(("\n", "\r")):
                slot_pieces[0] = first._replace(join_before=True)
        pieces.extend(slot_pieces)
        for text in generated:
            pieces.append(_Piece("text", text, join_before=True))
        if slot < len(rows):
            if node is not None:
                join = (node.generated and not node.prefix
                        and not generated
                        and not node.raw.startswith(("\n", "\r")))
                pieces.append(_Piece(
                    "entry", entry_text, node, join,
                    entry_raw=entry_raw,
                    directives=(_PieceDirective(
                        "SONGSELECT" if node.kind == "songselect"
                        else "SONG",
                        node.raw,
                        not node.unterminated,
                        node.closed_by_hash,
                        node.following_hash,
                        span=(0, len(entry_raw)),
                        colon_less=bool(
                            node.colon_less
                            and entry_raw == node.raw)),)))
            else:
                pieces.append(_Piece(
                    "entry", entry_text, None, True))
            prev_emitted = tuple(
                [(text, None) for text in generated]
                + [(entry_text, None)])
        elif items:
            prev_emitted = tuple(
                (item_text, item_start)
                for _order, item_text, item_start,
                _segment, _extra, _records, _anch in items)
    for segment in trailer:
        text, spans, deletions = _piece_text_mapped(
            segment.text, segment.order, segment.order,
            rewrites, meter_deletions,
            before=prev_emitted, at_eof=True)
        pieces.append(_Piece(
            "text", text, source_start=segment.order,
            directives=_map_piece_records(
                segment.directives, spans, deletions),
            anchored=True))
        prev_emitted = ((segment.text, segment.order),)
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


def _field_blank_at(text: str, directive: _Directive) -> bool:
    """The scanner's field-blank state at a directive's end.

    Replays the value with _scan_directives' transitions
    (Proposal 0043 stage 1), so the repair pass and the
    backstop judge a following '#' exactly as the scanner
    would meet it in the joined output.
    """
    field_blank = True
    in_comment = False
    cursor = directive.value_start
    while cursor < directive.value_end:
        char = text[cursor]
        if in_comment:
            if char == "\n":
                in_comment = False
                field_blank = True
            cursor += 1
            continue
        if char == "\\" and cursor + 1 < directive.value_end:
            field_blank = text[cursor + 1] in "\r\n"
            cursor += 2
            continue
        if char == "/" and text[cursor + 1:cursor + 2] == "/":
            in_comment = True
            cursor += 2
            continue
        if char == ":":
            field_blank = True
        elif char in "\r\n":
            field_blank = True
        elif char not in " \t":
            field_blank = False
        cursor += 1
    return field_blank


def _recovery_closes(field_blank: bool, following: str) -> bool:
    """Whether following text recovery-closes a directive.

    True only when the first significant following content
    is a '#' met while the field is blank, after nothing
    but spaces, tabs, line breaks, and comments -- the
    boundary the game itself would draw there. Plain text,
    a ';', or an escaped '#' first means the directive
    would absorb the following text instead.
    """
    cursor = 0
    length = len(following)
    while cursor < length:
        char = following[cursor]
        if char == "/" and following[cursor + 1:cursor + 2] == "/":
            while cursor < length and following[cursor] != "\n":
                cursor += 1
            continue
        if char == "#":
            return field_blank
        if char in "\r\n":
            field_blank = True
        elif char not in " \t":
            return False
        cursor += 1
    return False


def _repair_placement(text, directive) -> int:
    """Where a repair ';' goes, as a piece-text offset.

    Immediately after the last parameter's last significant
    character (Proposal 0043 section 4.5) -- not after the
    first field, which would destroy a multi-field #MODS,
    and not after trailing whitespace or a trailing
    comment, which would leave them inside the parameter.
    An escaped whitespace character is significant with its
    backslash, so the ';' lands after it, never where the
    backslash would escape the ';' itself.
    """
    fields = _directive_fields(text, directive)
    start, end = fields[-1] if fields else (
        directive.value_start, directive.value_end)
    return _last_significant(text, start, end)


def _lone_backslash(text, directive) -> bool:
    """Whether a directive ends in one unescaped backslash.

    Such a value cannot be ';'-terminated as it stands:
    the backslash would escape the terminator (Proposal
    0043 section 4.5's end-of-file shape, live on main
    before this stage). A backslash that is only comment
    text does not count: the value ends before the
    comment, and the terminator belongs there.
    """
    if directive.end == 0 or text[directive.end - 1] != "\\":
        return False
    if _open_comment_start(text, directive) is not None:
        return False
    backslashes = 0
    cursor = directive.end - 1
    while cursor >= 0 and text[cursor] == "\\":
        backslashes += 1
        cursor -= 1
    return backslashes % 2 == 1


def _boundary_repairs(joined: str, placed: list,
                      newline: str) -> list:
    """Repair insertions for the joined output.

    placed is [(piece, offset)] in emission order. Returns
    [(offset, text)] insertions into joined, decided per
    intended directive (Proposal 0043 section 4.5): no
    insertion where the prospective following text still
    recovery-closes an unrewritten directive that was
    closed by a following '#' at open, so its exact
    parameter is preserved by recovery trimming; a ';' at
    the exact end of an unrewritten directive that stood
    unterminated at end of file at open once following
    text appears -- after the trailing line break it
    already carries, before an open trailing comment --
    so the parameter the game read at end of file, line
    break included, is the parameter it reads after the
    edit, where recovery trimming alone would shorten it
    and can switch a dropped entry on (Revision 2,
    departing from section 4.5's placement wording at the
    owner's direction); a ';' after the last parameter's
    last significant character where a rewrite or a
    changed following context would otherwise let the
    directive absorb what follows; and for a lone trailing
    backslash, a line break first -- with the ';' after it
    only where the following text would not recovery-close
    the directive, and nothing at all where it remains
    last. A colon-less directive (stage 2) whose following
    '#' was deleted or moved away is terminated with a
    ';' immediately after its name, so it stays recognised
    with the reading it had at open. An untouched
    directive in an unchanged context is never repaired,
    so an unchanged document stays byte-identical.
    """
    insertions = []
    for piece, offset in placed:
        for record in piece.directives:
            start, end = record.span
            raw = piece.text[start:end]
            scanned = _scan_directives(raw)
            # A spanning record's emitted slice is only the
            # piece's portion of its opened raw; compare
            # against that portion, so the shortened slice
            # alone never reads as a rewrite (an untouched
            # title above a comment chunk stays untouched).
            rewritten = raw != (
                record.raw[:len(raw)] if record.spanning
                else record.raw)
            following = joined[offset + end:]
            context_changed = (
                record.following_hash is None
                or _following_hash(following)
                != record.following_hash)
            if not rewritten and not context_changed:
                continue
            if record.colon_less and not rewritten:
                # A colon-less directive whose recognition
                # depended on the following '#' (Proposal
                # 0043 stage 2): where that following text
                # still recovery-closes it exactly at its
                # raw end, nothing is inserted; where the
                # following text was deleted or moved away,
                # a ';' immediately after the name keeps it
                # recognised -- after the trailing line
                # break or inside its comment, the ';'
                # would not terminate it at all. A bare or
                # comment-to-EOF directive still last, as
                # opened, needs nothing.
                joined_scan = _scan_directives(raw + following)
                if joined_scan and joined_scan[0].start == 0 \
                        and joined_scan[0].name == record.name \
                        and joined_scan[0].end == len(raw):
                    continue
                if not following and not record.closed_by_hash:
                    continue
                if len(raw) > len(record.name):
                    insertions.append((
                        offset + start + 1 + len(record.name),
                        ";"))
                continue
            if not scanned:
                continue
            directive = scanned[0]
            if directive.terminated:
                continue
            if not rewritten and not record.closed_by_hash \
                    and not following:
                # Still last, as at open: a duplicate copy
                # whose following_hash is None reaches here
                # with a changed context, but terminating it
                # before its trailing line break would trim
                # the exact parameter it duplicates.
                continue
            if not rewritten and not record.closed_by_hash \
                    and not record.spanning and following \
                    and not _lone_backslash(raw, directive):
                # End-of-file origin: terminate at the exact
                # end of the opened text (before an open
                # trailing comment, where a ';' would be
                # comment text), preserving the parameter
                # whole -- trailing line break, spaces, and
                # all -- instead of letting recovery trim
                # it into a different reading.
                comment_start = _open_comment_start(
                    raw, directive)
                placement = (
                    end if comment_start is None
                    else start + comment_start)
                insertions.append((offset + placement, ";"))
                continue
            if _lone_backslash(raw, directive):
                if not following.strip(" \t\r\n"):
                    continue
                if following[:1] in ("\r", "\n"):
                    # A joining line break already follows;
                    # the backslash escapes it, so recovery
                    # at a following '#' preserves the exact
                    # parameter with no terminator.
                    if _recovery_closes(True, following):
                        continue
                    break_end = 1
                    if following[:2] == "\r\n":
                        break_end = 2
                    insertions.append(
                        (offset + end + break_end, ";"))
                    continue
                insertion = newline
                if not _recovery_closes(True, following):
                    insertion += ";"
                insertions.append((offset + end, insertion))
                continue
            placement = _repair_placement(raw, directive)
            fields = _directive_fields(raw, directive)
            significant = bool(fields) and placement > fields[-1][0]
            if _recovery_closes(
                    _field_blank_at(raw, directive), following) \
                    and not (rewritten and significant):
                # Recovery preserves the exact parameter of
                # an unrewritten directive, and of a rewrite
                # that leaves the field blank; a rewritten
                # non-blank value is terminated outright, so
                # its reading no longer depends on what
                # follows it.
                continue
            insertions.append((
                offset + start + placement, ";"))
    return insertions


def _joined_pieces(document, rows, title, details):
    """The prospective joined text and its placed pieces.

    The joining rule is stated about the output: if the
    text emitted so far ends inside an open // comment and
    anything follows, the document newline is inserted
    first, so a last-line comment cannot swallow the next
    song on a reorder. Generated text additionally gets a
    joining newline whenever the previous segment does not
    end with one.
    """
    pieces = _ordered_pieces(document, rows, title, details)
    out = ""
    placed = []
    for piece in pieces:
        if not piece.text:
            continue
        if out and _ends_in_open_comment(out):
            out += document.newline
        elif (piece.join_before and out
                and not out.endswith(("\n", "\r"))):
            out += document.newline
        placed.append((piece, len(out)))
        out += piece.text
    return out, placed


def _repaired_joined(document, rows, title, details):
    """The prospective text with boundary repairs applied.

    Returns (text, placed) with each piece's offset moved
    through the repair insertions, so a reader of the
    repaired text (the effect snapshot) can still pair an
    entry piece with the directive the game will read
    there. This is the exact text serialize writes.
    """
    out, placed = _joined_pieces(document, rows, title, details)
    repairs = _boundary_repairs(out, placed, document.newline)
    for at, insertion in sorted(repairs, reverse=True):
        out = out[:at] + insertion + out[at:]
    placed = [
        (piece, offset + sum(
            len(insertion) for at, insertion in repairs
            if at <= offset))
        for piece, offset in placed]
    return out, placed


def serialize_course_document(document: CourseDocument, rows: list,
                              title: str | None,
                              details: CourseDetails | None = None) -> bytes:
    """Serialize the shell with the current queue rows and title.

    Anchored segments emit at their slots, entry nodes emit
    prefix/raw/suffix from the rows, node-less rows emit a
    generated #SONG line. Boundary repairs (Proposal 0043
    stage 1) insert the missing ';' -- or, after a lone
    trailing backslash, a line break -- where a rewrite, a
    delete, or a reorder would otherwise let an
    unterminated directive absorb the text after it; a
    directive that stood unterminated at end of file is
    terminated after the trailing line break it already
    carries, so its exact parameter stands, and where the
    following text still recovery-closes a hash-closed
    directive, nothing is inserted. An unchanged document
    triggers no repair and round-trips byte-identical,
    BOM included.
    """
    out, _placed = _repaired_joined(
        document, rows, title, details)
    data = out.encode("utf-8")
    if document.bom:
        data = b"\xef\xbb\xbf" + data
    return data


_RANDOM_PICK = re.compile(
    # Case-sensitive prefix, any suffix (or none): the game
    # compares only the prefix and reads the suffix with
    # StringToInt, so BEST and BESTfoo load like BEST1 (#397).
    r"^(?:BEST|WORST|GRADEBEST|GRADEWORST)")
_METER_RANGE = re.compile(r"^(\d+)\.\.(\d+)$")
_METER_SINGLE = re.compile(r"^\d+$")


def _difficulty_slot(name) -> str:
    """The difficulty slot a name means, aliases included."""
    key = difficulty_key(name)
    return _DIFFICULTY_ALIASES.get(key, key)


def course_library_index(library_rows: list) -> tuple:
    """The library lookup maps resolve_course_entries matches on.

    Built once and passed back in when several queues re-resolve
    against the same library (a reload re-resolves the current
    queue, the saved baseline queue, and every recorded Apply's
    before/after queues — Proposal 0039 stage 2), so the
    full-library scan happens once per reload, not once per queue.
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
    return by_path, by_bare


def resolve_course_entries(entries: list, library_rows: list = (),
                           index: tuple | None = None) -> list:
    """Resolve opened entry nodes to display rows (Proposal 0036).

    Returns one row dict per node, the node attached under
    "_course_entry" with its classification stored on it. Matching
    mirrors the engine's spelling rules: path separators normalized
    and compared casefolded, difficulty compared through the alias
    table. A #SONGSELECT node is "criteria" when the game loads
    it and "invalid-criteria" when ParseCourseSongSelect drops
    it for a text-decidable reason (Proposal 0039 stage 1).
    A selector whose first non-space/tab character is #,
    or whose parameter is exactly empty in the engine's
    parameter model, is "invalid-entry": the game's reader
    drops it before any song lookup (issue #424; Proposal
    0043 stage 1), so it never resolves, however well the
    library matches. A terminated whitespace-only selector
    is not empty and stays unresolved. Classification is
    otherwise by the first field: *, any selector
    ending in * with two or more non-empty '/'-pieces
    (Pack/*, Pack/foo*, Pack/foo/bar*, the shape written
    Pack\\/foo*; written Pack//foo* is a comment in both
    readers, so its selector is just Pack), and an exact-case
    BEST/WORST/GRADEBEST/GRADEWORST prefix with any suffix are
    random picks; a fixed or
    bare song with a meter value or range resolves, is ambiguous, or
    is unresolved like any other fixed song. Library rows are copied,
    never mutated.
    """
    if index is None:
        index = course_library_index(library_rows)
    by_path, by_bare = index

    rows = []
    for node in entries:
        if node.kind == "songselect":
            row = {"Pack": "", "Title": node.criteria, "Type": "",
                   "Difficulty": "", "Meter": "", "Time": ""}
            row["_course_entry"] = dataclasses.replace(
                node, classification=criteria_classification(
                    node.raw, closed_by_hash=node.closed_by_hash))
            rows.append(row)
            continue
        selector = node.path.strip()
        # The raw field decides: the field reader strips
        # every Unicode space, but the game's reader drops
        # the entry only when space/tab precede the # --
        # a pack named with a non-breaking space before #
        # loads as a fixed song and must resolve here too.
        raw_field = (node.raw.split(":", 2)[1]
                     if node.raw.count(":") >= 1 else selector)
        if _exact_empty_selector(node) or \
                raw_field.lstrip(" \t").startswith("#"):
            row = {"Pack": "", "Title": selector, "Type": "",
                   "Difficulty": node.difficulty,
                   "Meter": "", "Time": ""}
            row["_course_entry"] = dataclasses.replace(
                node, classification="invalid-entry")
            row["_entry_settings"] = node.parsed_settings
            rows.append(row)
            continue
        normalized = selector.replace("\\", "/")
        parts = normalized.split("/")
        is_random = (
            selector == "*"
            or _RANDOM_PICK.match(selector) is not None
            or (normalized.endswith("*")
                and len([part for part in parts if part]) >= 2))
        if is_random:
            row = {"Pack": "", "Title": f"Random pick — {selector}",
                   "Type": "", "Difficulty": node.difficulty,
                   "Meter": "", "Time": ""}
            row["_course_entry"] = dataclasses.replace(
                node, classification="random-pick")
            row["_entry_settings"] = node.parsed_settings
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
            # Stripped digits only, as in _difficulty_meaning:
            # zero-padding past the int digit limit must not
            # stop a course open halfway.
            bounds = []
            for group in range_match.groups():
                digits = group.lstrip("0") or "0"
                bounds.append(
                    int(digits) if len(digits) <= 18
                    else 10 ** 18)
            low, high = bounds
            matches = [row for row in candidates
                       if _meter_in(row, low, high)]
        elif _METER_SINGLE.match(difficulty):
            digits = difficulty.lstrip("0") or "0"
            meter = (int(digits) if len(digits) <= 18
                     else 10 ** 18)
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
        row["_entry_settings"] = node.parsed_settings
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


_CRITERIA_LIST_NAMES = ("TITLE", "GROUP", "ARTIST", "GENRE")
_CRITERIA_RANGE_NAMES = ("METER", "BPMRANGE", "DURATION")
# StringToSongSort's names plus the old-style aliases, all
# compared case-insensitively and untrimmed in the game.
_CRITERIA_SORT_NAMES = (
    "RANDOMIZE", "MOSTPLAYS", "FEWESTPLAYS", "TOPGRADES",
    "LOWESTGRADES", "BEST", "WORST", "GRADEBEST", "GRADEWORST")


def _split_minding_escaped(text: str, delimiter: str) -> list:
    """The game's split_minding_escaped_delims, empties dropped.

    Escaped delimiters are hidden behind a placeholder, the
    rest split, and the escaped spelling restored — the
    engine's own algorithm, placeholder collisions included.
    Empty pieces vanish, as split's bIgnoreEmpty default
    drops them.
    """
    escaped = "||escaped-delim||"
    regular = "||regular-delim||"
    hidden = text.replace("\\" + delimiter, escaped)
    hidden = hidden.replace(delimiter, regular)
    hidden = hidden.replace(escaped, "\\" + delimiter)
    return [piece for piece in hidden.split(regular) if piece]


def _ascii_upper(text: str) -> str:
    """Upper-case ASCII letters only, as the game's byte compare."""
    return "".join(
        chr(ord(char) - 32) if "a" <= char <= "z" else char
        for char in text)


def _criteria_fields(raw: str,
                     closed_by_hash: bool = False) -> list | None:
    """A #SONGSELECT directive's (name, value) fields, or None.

    None exactly when v1.3.0 ParseCourseSongSelect drops
    the entry for a text-decidable reason (Proposal 0039
    stage 1): a field not splitting on unescaped '=' into
    exactly two parts once empty pieces are discarded, an
    empty TITLE/GROUP/ARTIST/GENRE comma list, a malformed
    METER/BPMRANGE/DURATION range, or a SORT value that is
    not exactly two comma pieces naming an accepted sort.
    Names compare case-insensitively but untrimmed, as the
    engine's EqualsNoCase. A colon-less directive has no
    fields and loads, so it returns an empty list; one
    empty field (the '#SONGSELECT:;' shape) is dropped.
    When a following '#' closed an unterminated entry,
    trailing whitespace is trimmed from the last field, as
    MsdFile::ReadBuf trims it; at end of file it is not.
    Library-dependent drops stay unmodelled bounds: the
    SORT index check for the MostPlays/FewestPlays families
    only, and the play-time skip when fewer songs match
    than the sort position needs.
    """
    directives = _scan_directives(raw)
    if not directives:
        # A colon-less recovery #SONGSELECT has zero
        # sub-parameters and loads (Proposal 0043
        # stage 2); its raw alone carries no following
        # '#' to recognise it by.
        if closed_by_hash and _colon_less_recovery_raw(raw):
            return []
        return None
    directive = directives[0]
    if raw[directive.value_start - 1] != ":":
        return []
    spans = _directive_fields(raw, directive)
    fields = []
    for index, span in enumerate(spans):
        field = _numeric_field_value(raw, span)
        if closed_by_hash and index == len(spans) - 1:
            field = field.rstrip(" \r\n\t")
        parts = _split_minding_escaped(field, "=")
        if len(parts) != 2:
            return None
        name, value = parts
        upper = _ascii_upper(name)
        if upper in _CRITERIA_LIST_NAMES:
            if not _split_minding_escaped(value, ","):
                return None
        elif upper in _CRITERIA_RANGE_NAMES:
            values = [piece for piece in value.split("-") if piece]
            if not 1 <= len(values) <= 2:
                return None
            if (engine_string_to_float(values[0])
                    > engine_string_to_float(values[-1])):
                return None
        elif upper == "SORT":
            pieces = [piece for piece in value.split(",") if piece]
            if len(pieces) != 2:
                return None
            if _ascii_upper(pieces[0]) not in _CRITERIA_SORT_NAMES:
                return None
        fields.append((name, value))
    return fields


def criteria_classification(raw: str,
                            closed_by_hash: bool = False) -> str:
    """"criteria" if the game loads this #SONGSELECT, else
    "invalid-criteria" (Proposal 0039 stage 1, #406)."""
    if _criteria_fields(raw, closed_by_hash) is None:
        return "invalid-criteria"
    return "criteria"


def _criteria_gain(raw: str,
                   closed_by_hash: bool = False) -> float:
    """A criteria entry's own GAINSECONDS= value (#397).

    Derived from the raw directive at snapshot time through
    the shared validation helper, so a dropped entry never
    contributes gain and classification cannot drift from
    it (Proposal 0039 stage 1). The value reads with
    StringToInt, so 30.9 is 30 and 0.5 is 0; the last
    well-formed copy wins; absent reads 0.
    """
    fields = _criteria_fields(raw, closed_by_hash)
    if fields is None:
        return 0.0
    gain = 0.0
    for name, value in fields:
        if _ascii_upper(name) == "GAINSECONDS":
            gain = float(engine_string_to_int(value))
    return gain

def effect_snapshot(document: CourseDocument, rows: list,
                    details: CourseDetails | None = None,
                    title: str | None = None) -> tuple:
    """Snapshot effective state keyed by entry identity (Proposal 0036).

    Returns (per_entry, course_type): per_entry maps each row's
    stable identity to (gain, pending mods), course_type is one of
    Endless / Oni / Survival / Nonstop. A criteria entry's gain
    is its own GAINSECONDS=, not the sticky prefix value, which
    still applies to later songs (#397).

    The scan runs over the repaired joined text -- the exact
    prospective bytes (Proposal 0043 section 4.5), title edit
    included -- not over the pieces in isolation: editing the
    gain in #GAINSECONDS:#MODS:...; rewrites the chunk to
    #GAINSECONDS:30#MODS:...; before repair, where a per-piece
    scan swallows the mods into the gain value and warns they
    changed, while the repaired bytes the game will read keep
    them. Entry pieces pair with rows by their repaired
    offset, so an entry the prospective text absorbs is
    absent here exactly as it is absent there, and an inert
    directive a reorder activates appears as an additional
    ("extra", offset) record in sequence (stage 2), so an
    extra zero-gain criteria entry is visible even when the
    course type and the surviving entries are unchanged.
    Pending mods are consumed by loaded song and criteria
    entries, passing through invalid and unresolved ones,
    as the game assigns and clears attacks for a loaded
    #SONGSELECT. An all-empty #MODS -- colon-less, #MODS;,
    #MODS:;, #MODS::; -- has zero sub-parameters and
    contributes no pending attack.
    """
    gain = 0.0
    pending_mods: list[tuple] = []
    repeat = False
    lives = 0
    first_gain = None
    per_entry = {}
    text, placed = _repaired_joined(
        document, rows,
        document.title if title is None else title, details)
    entry_at = {}
    row_by_node = {
        id(node): row for row in rows
        if (node := _row_node(row)) is not None}
    generated_rows = [
        row for row in rows if _row_node(row) is None]
    for piece, offset in placed:
        if piece.kind != "entry":
            continue
        if piece.node is not None:
            row = row_by_node.get(id(piece.node))
        elif generated_rows:
            row = generated_rows.pop(0)
        else:
            row = None
        if row is not None:
            entry_at[offset] = (row, piece)
    for directive in _scan_directives(text):
        if directive.start not in entry_at:
            fields = _directive_fields(text, directive)
            value = _field_value(text, fields[0])
            if directive.name == "GAINSECONDS":
                gain = engine_string_to_float(
                    _numeric_field_value(text, fields[0]))
            elif directive.name == "MODS":
                # The whole directive, every TIME/LEN/END/MODS
                # field: recording only the first field made
                # directives sharing TIME look identical even
                # when LEN or the mods differed (PR #392
                # panel). An all-empty shape creates no
                # attacks in the game and records none here.
                if any(_field_value(text, span)
                       for span in fields):
                    pending_mods.append(tuple(
                        _field_value(text, span)
                        for span in fields))
            elif directive.name == "REPEAT":
                if "yes" in value.casefold():
                    repeat = True
            elif directive.name == "LIVES":
                lives = max(engine_string_to_int(
                    _numeric_field_value(text, fields[0])), 0)
            elif directive.name in ("SONG", "SONGSELECT"):
                # An activated entry no queue row owns: an
                # inert trailing directive carried by a
                # reorder to where a following '#' activates
                # it (Proposal 0043 stage 2). Classified
                # library-independently, as the backstop
                # reads it.
                raw = text[directive.start:directive.end]
                closed = _closed_by_hash(text, directive)
                if directive.name == "SONGSELECT":
                    classification = criteria_classification(
                        raw, closed_by_hash=closed)
                else:
                    params = _directive_parameters(
                        text, directive, closed_by_hash=closed)
                    if not params or params[0] == "" or \
                            params[0].lstrip(" \t").startswith(
                                "#"):
                        classification = "invalid-entry"
                    else:
                        classification = "unresolved"
                if classification in ("invalid-criteria",
                                      "invalid-entry"):
                    continue
                entry_gain = (
                    _criteria_gain(raw, closed_by_hash=closed)
                    if classification == "criteria" else gain)
                per_entry[("extra", directive.start)] = (
                    entry_gain, tuple(pending_mods))
                if classification == "criteria":
                    if first_gain is None:
                        first_gain = entry_gain
                    pending_mods = []
            continue
        row, piece = entry_at[directive.start]
        node = _row_node(row)
        classification = node.classification if node else "resolved"
        if classification in ("invalid-criteria",
                              "invalid-entry"):
            # The game drops the entry: not effect-bearing at
            # all, so pending mods pass through to the next
            # loaded entry and are never attributed here
            # (Proposal 0039 stage 1; issue #424).
            continue
        if classification == "criteria":
            entry_gain = _criteria_gain(
                piece.entry_raw
                or (node.raw if node is not None else ""),
                closed_by_hash=bool(
                    node is not None and node.closed_by_hash))
        else:
            entry_gain = gain
        per_entry[_row_identity(row)] = (entry_gain, tuple(pending_mods))
        if classification in ("resolved", "ambiguous",
                              "random-pick", "criteria"):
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


def adjust_entry_effect_baseline(baseline: tuple,
                                 old_snapshot: tuple,
                                 new_snapshot: tuple) -> tuple:
    """Replace-rule re-baseline on applying entry settings.

    A per-entry override replaces the sticky value rather
    than shifting it, so details' delta arithmetic would
    double-count (Proposal 0038). Per entry and field, the
    baseline moves to the new value only where that entry's
    value actually changed and its baseline equalled the old
    value — the changed condition keeps coincidental equality
    from manufacturing a warning on untouched inheritors.
    """
    baseline_entries, baseline_type = baseline
    old_entries, old_type = old_snapshot
    new_entries, new_type = new_snapshot
    adjusted = {}
    for identity, (gain, mods) in baseline_entries.items():
        if identity in old_entries and identity in new_entries:
            old_gain, old_mods = old_entries[identity]
            new_gain, new_mods = new_entries[identity]
            if new_gain != old_gain and gain == old_gain:
                gain = new_gain
            if new_mods != old_mods and mods == old_mods:
                mods = new_mods
        adjusted[identity] = (gain, mods)
    if new_type != old_type and baseline_type == old_type:
        baseline_type = new_type
    return adjusted, baseline_type


def effect_warning(document: CourseDocument, rows: list,
                   baseline: tuple,
                   details: CourseDetails | None = None,
                   title: str | None = None,
                   include_baseline: bool = True) -> QueueIssue | None:
    """The confirm issue naming changed effect, or None (Proposal 0036).

    Two comparisons kept distinct (Proposal 0043 stage 2).
    Gain, timed mods, and course type compare against the
    open/save baseline snapshot, as before: added and
    duplicated entries have no baseline entry and are judged
    through the course type and their effect on survivors.
    Added and removed entries and changed title/details
    (lives included) compare the prospective bytes against
    the intended reading -- the queue and the dialog values
    as shown -- so a deliberate add, delete, title change,
    or lives edit raises no new warning, while an inert
    directive a reorder activates, an entry a changed
    boundary would lose, and a parameter a transition no
    repair could preserve would trim or extend are named
    here, with their exact differences carried on the issue
    as the confirmed list the backstop checks. Confirming
    authorises exactly those differences; an unlisted one
    still refuses. include_baseline=False is the
    title/details-only save, where the prospective
    comparison still runs even though the baseline
    confirmations stay gated on an entry change.
    """
    parts = []
    confirmed = ()
    if include_baseline:
        baseline_entries, baseline_type = baseline
        current_entries, current_type = effect_snapshot(
            document, rows, details, title=title)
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
    title_value = document.title if title is None else title
    text, _placed = _repaired_joined(
        document, rows, title_value, details)
    intended = _document_intended_directives(
        document, rows, title_value, details)
    differences = _reading_differences(intended, text)
    if differences:
        confirmed = tuple(
            difference.key for difference in differences)
        parts.extend(
            difference.description
            for difference in differences)
    if not parts:
        return None
    message = "; ".join(parts) + "."
    message = message[0].upper() + message[1:]
    return QueueIssue("effect", "confirm", message, confirmed)


def _backstop_remedy(name: str, index: int,
                     append: bool = False) -> str:
    """The remedy a backstop refusal names (Proposal 0043).

    Only remedies that exist for that parameter on that
    write route: editing the field for a title or details
    value, removing and re-adding the chart (or keeping an
    entry after it, or moving the chart just added above
    it) for a selector, which has no editable field in the
    queue, and keeping or restoring an entry after it for
    any other parameter. Append can do none of those to
    the target file -- appending is itself the entry after
    it -- so its remedy is terminating the directive in
    the course file first, before any trailing comment,
    where appended bytes cannot reach (Revision 2).
    """
    if append:
        return ("Add the missing ';' after that directive "
                "in the course file (before any trailing "
                "comment on its line), then append again.")
    if name == "COURSE":
        return "Edit the course title, then save again."
    if name in ("COURSETRANSLIT", "SCRIPTER", "DESCRIPTION",
                "BANNER", "BACKGROUND", "LIVES", "REPEAT",
                "METER"):
        return ("Edit that field in Course details, then "
                "save again.")
    if name == "SONG" and index == 0:
        return ("Remove and re-add that chart, keep another "
                "entry after it, or move the chart you added "
                "above it, then save again.")
    return ("Keep or restore an entry after it, or move "
            "the chart you added above it, then save again.")


def _intended_directive(name, params, record=None, raw="",
                        context_changed=False, semantic=None):
    return {
        "name": name,
        "params": list(params),
        "record": record,
        "raw": raw,
        "context_changed": context_changed,
        "semantic": semantic or {},
    }


def _fresh_intended_directives(rows, title, details):
    """The intended reading of a fresh course, stated
    semantically from the title, details, and rows -- so a
    leading-'#' title or description, whose written text
    the game reads as a new directive, differs from the
    intended reading however the bytes scan."""
    intended = [_intended_directive(
        "COURSE", [title.strip()],
        semantic={0: (title.strip(), None, True)})]
    if details is not None:
        for field in _DETAILS_FIELDS:
            line = _details_line(field, details)
            if line is None:
                continue
            directive = _scan_directives(line)[0]
            params = _directive_parameters(line, directive)
            # A free-text value is stated from the stored
            # details, never from the written line: the line
            # strips a leading no-break space, so a restored
            # "\u00a0#1 Hits" description is written
            # #DESCRIPTION:#1 Hits; and re-reads empty --
            # stating the intended value from that line
            # would call the empty reading intended.
            if field in ("translit", "scripter",
                         "description", "banner",
                         "background"):
                semantic = {0: (
                    str(getattr(details, field)).strip(),
                    None, True)}
            else:
                semantic = {0: (params[0], None)}
            intended.append(_intended_directive(
                directive.name, params, semantic=semantic))
    for row in rows:
        settings = row_entry_settings(row)
        if settings.gain is not None:
            intended.append(_intended_directive(
                "GAINSECONDS",
                [format_course_gain(settings.gain)]))
        if settings.attacks:
            line = canonical_mods_line(settings.attacks)
            directive = _scan_directives(line)[0]
            intended.append(_intended_directive(
                "MODS", _directive_parameters(line, directive)))
        intended.append(_intended_directive(
            "SONG",
            [str(row.get("Course path", "")),
             str(row.get("Difficulty", "")),
             _third_field_text(settings)],
            semantic={
                0: (str(row.get("Course path", "")), None),
                1: (str(row.get("Difficulty", "")), None)}))
    return intended


def _document_intended_directives(document, rows, title, details):
    """The intended reading of an opened course's save.

    One intended directive per opened record in emission
    order, plus generated directives, with parameters
    stated as opened (exact engine parameters) where
    unrewritten and as emitted where rewritten. An opened
    entry's selector is held to its exact opened parameter
    (Proposal 0043 section 4.5): the stored node's stripped
    path must never mask a boundary transition that trims
    the selector into a different reading -- a selector
    ending in a backslash and line break, or a lone space,
    switching on when a chart is added after it. Its
    difficulty and the last title/details values are stated
    semantically from the stored node and the dialog
    values, with the opened exact parameter as an allowance
    where the value is unchanged: a re-read parameter equal
    to the opened exact parameter is that reading preserved,
    whatever else in the following text changed, so
    stability is judged by what closes the directive, not
    by a hash of the whole suffix after it. A rewritten
    title/details value keeps the padding around the span
    it replaced, so its semantic check accepts that padding.
    """
    joined, placed = _joined_pieces(document, rows, title, details)
    repairs = _boundary_repairs(joined, placed, document.newline)
    intended = []
    entry_index = 0
    for piece, offset in placed:
        if piece.kind == "entry":
            row = rows[entry_index] if entry_index < len(rows) \
                else {}
            entry_index += 1
            node = piece.node
            if node is None:
                settings = row_entry_settings(row)
                intended.append(_intended_directive(
                    "SONG",
                    [str(row.get("Course path", "")),
                     str(row.get("Difficulty", "")),
                     _third_field_text(settings)],
                    semantic={
                        0: (str(row.get("Course path", "")), None),
                        1: (str(row.get("Difficulty", "")), None)}))
                continue
            record = piece.directives[0]
            start, end = record.span
            raw = piece.text[start:end]
            following = joined[offset + len(piece.text):]
            context_changed = (
                record.following_hash is None
                or _following_hash(following)
                != record.following_hash)
            if raw != record.raw:
                scanned = _scan_directives(raw)
                params = _directive_parameters(
                    raw, scanned[0]) if scanned else []
            else:
                scanned = _scan_directives(record.raw)
                params = _directive_parameters(
                    record.raw, scanned[0],
                    closed_by_hash=record.closed_by_hash) \
                    if scanned else []
            semantic = {}
            if node.kind == "song":
                if params:
                    params[0] = node.exact_path
                else:
                    params = [node.exact_path]
                semantic = {
                    1: (node.difficulty,
                        node.exact_difficulty),
                }
            intended.append(_intended_directive(
                record.name, params, record, raw,
                context_changed, semantic))
            continue
        if not piece.directives:
            for directive in _scan_directives(piece.text):
                intended.append(_intended_directive(
                    directive.name,
                    _directive_parameters(piece.text, directive),
                    raw=piece.text[directive.start:directive.end]))
            continue
        for record in piece.directives:
            start, end = record.span
            raw = piece.text[start:end]
            following = joined[offset + end:]
            context_changed = (
                record.following_hash is None
                or _following_hash(following)
                != record.following_hash)
            rewritten = raw != (
                record.raw[:len(raw)] if record.spanning
                else record.raw)
            if rewritten:
                scanned = _scan_directives(raw)
                params = _directive_parameters(
                    raw, scanned[0]) if scanned else []
                # A repair ';' inside the directive truncates
                # its last parameter at the placement point.
                for at, insertion in repairs:
                    if insertion == ";" and \
                            offset + start <= at < offset + end:
                        fields = _directive_fields(
                            raw, scanned[0]) if scanned else []
                        if fields and params:
                            field_start, _field_end = fields[-1]
                            params[-1] = _strip_course_comments(
                                raw[field_start:
                                    at - offset - start])
            else:
                scanned = _scan_directives(record.raw)
                params = _directive_parameters(
                    record.raw, scanned[0],
                    closed_by_hash=record.closed_by_hash) \
                    if scanned else []
            intended.append(_intended_directive(
                record.name, params, record, raw,
                context_changed))
    # Semantic title/details: the last occurrence of each
    # tag carries the dialog value; earlier copies keep
    # their opened exact parameters.
    title_value = document.title if title is None \
        else title.strip()
    details_value = document.details if details is None \
        else details
    last_by_name = {}
    for index, item in enumerate(intended):
        last_by_name[item["name"]] = index
    for name, value, opened in (
            ("COURSE", title_value, document.title),
            ("COURSETRANSLIT", details_value.translit,
             document.details.translit),
            ("SCRIPTER", details_value.scripter,
             document.details.scripter),
            ("DESCRIPTION", details_value.description,
             document.details.description),
            ("BANNER", details_value.banner,
             document.details.banner),
            ("BACKGROUND", details_value.background,
             document.details.background)):
        index = last_by_name.get(name)
        if index is None:
            continue
        item = intended[index]
        allowance = None
        if value.strip() == opened.strip() and item["params"]:
            allowance = item["params"][0]
        item["semantic"][0] = (value.strip(), allowance, True)
    return intended


def _difficulty_fallback_equivalent(intended: str,
                                    reread: str) -> bool:
    """The one trailing-whitespace equivalence granted.

    A difficulty parameter ending in a single backslash,
    repaired to that parameter plus the escaped whitespace
    (line break, CR, or space/tab): neither spelling
    matches a difficulty word or a meter range, so the
    game falls back to a meter range either way and the
    interpretation is demonstrably unchanged (Proposal
    0043 section 4.5). No other parameter gets this.
    """
    # Symmetric: an append can also trim the escaped
    # whitespace the opened reading carried, and both
    # spellings fall back the same way.
    shorter, longer = sorted((intended, reread), key=len)
    if not shorter.endswith("\\") or shorter.endswith("\\\\"):
        return False
    if not longer.startswith(shorter):
        return False
    extra = longer[len(shorter):]
    if not extra or extra.strip(" \t\r\n"):
        return False
    word = shorter.rstrip(" \t\r\n").casefold()
    return word not in _DIFFICULTY_ALIASES and \
        not _METER_RANGE.match(word) and \
        not _METER_SINGLE.match(word)


class _ReadingDifference(NamedTuple):
    """One prospective-vs-intended reading difference.

    key is the exact confirmed-list entry authorising
    this difference and no other (Proposal 0043 stage 2);
    description names it for a confirmation; refusal is
    the backstop explanation when it is unconfirmed.
    """

    key: tuple
    description: str
    refusal: str


def _reread_entry_loadable(name: str, params) -> bool:
    """Whether a re-read entry directive loads in the game."""
    if name == "SONG":
        return bool(params) and params[0] != "" and not \
            params[0].lstrip(" \t").startswith("#")
    if name == "SONGSELECT":
        if not params:
            return True
        if params == [""]:
            return False
        raw = "#SONGSELECT:" + ":".join(params) + ";"
        return criteria_classification(raw) == "criteria"
    return False


_FREE_TEXT_LABELS = {
    "COURSE": "course title",
    "COURSETRANSLIT": "translit",
    "SCRIPTER": "scripter",
    "DESCRIPTION": "description",
    "BANNER": "banner path",
    "BACKGROUND": "background path",
}


# The #METER difficulty slots the game applies
# (Proposal 0037): Beginner/Easy/Regular/Difficult/
# Challenge/Edit, compared untrimmed and
# case-insensitively. The details dialog displays only
# Regular, but a difference that gains or loses another
# slot's meter is a real change the confirmation must
# name, not a no-effect (PR #437 Revision 1 panel).
_METER_SLOTS = frozenset({
    "beginner", "easy", "regular", "difficult",
    "challenge", "edit"})


def _meter_slot_value(params):
    """A #METER directive's (slot, custom meter), or None.

    None where the game ignores the directive: no
    parameters at all (a bare #METER, which the details
    reader likewise skips), a two-field shape whose
    first field is not a slot name exactly (untrimmed,
    so '#METER: Regular:5;' is ignored, as the strict
    recognition the details reader uses), or more
    fields than that recognition allows. A one-field
    shape is the Regular slot, whatever its text.
    """
    if len(params) == 1:
        return ("regular",
                max(engine_string_to_int(params[0]), 0))
    if len(params) == 2 and \
            params[0].casefold() in _METER_SLOTS:
        return (params[0].casefold(),
                max(engine_string_to_int(params[1]), 0))
    return None


def _extra_directive_description(name: str, params,
                                 reread, index: int):
    """Name an activated directive, or None if it is inert.

    A confirmation must name a change the game will
    actually make (PR #437 panel): a bare #METER the
    game ignores, a bare #MODS with no attacks, a bare
    #REPEAT with no yes, an empty-selector #SONG the
    game drops, an unknown directive, and a last-wins
    directive a later copy overrides -- a bare #COURSE
    before a later #COURSE:Final; does not clear the
    title -- all change nothing and prompt for nothing.
    The same holds where the activated value equals the
    value already in force.
    """
    if name == "SONGSELECT":
        if _reread_entry_loadable(name, params):
            return "an extra criteria entry would appear"
        return None
    if name == "SONG":
        if _reread_entry_loadable(name, params):
            return "an extra song entry would appear"
        return None
    if name == "MODS":
        if not any(param.strip(" \t\r\n") for param in params):
            return None
        if not any(_reread_entry_loadable(other, other_params)
                   for other, other_params in reread[index + 1:]):
            return None
        return ("a #MODS directive would become active and "
                "apply timed mods to the next loaded entry")
    if name == "GAINSECONDS":
        value = engine_string_to_float(params[0]) \
            if params else 0.0
        prior = 0.0
        for other, other_params in reread[:index]:
            if other == "GAINSECONDS":
                prior = engine_string_to_float(
                    other_params[0]) if other_params else 0.0
        if value == prior:
            return None
        for other, other_params in reread[index + 1:]:
            if other == "GAINSECONDS":
                return None
            if other == "SONG" and _reread_entry_loadable(
                    other, other_params):
                break
        else:
            return None
        if value == 0:
            return ("a trailing #GAINSECONDS directive would "
                    "become active and reset the time bonus "
                    "to 0")
        return ("a #GAINSECONDS directive would become "
                f"active and change the time bonus to "
                f"{value:g} for the following songs")
    if name == "LIVES":
        if any(other == "LIVES"
               for other, _params in reread[index + 1:]):
            return None
        value = max(engine_string_to_int(params[0]), 0) \
            if params else 0
        prior = 0
        for other, other_params in reread[:index]:
            if other == "LIVES":
                prior = max(
                    engine_string_to_int(other_params[0]), 0) \
                    if other_params else 0
        if value == prior:
            return None
        if value == 0:
            return ("a trailing #LIVES directive would become "
                    "active and reset lives to 0")
        return ("a #LIVES directive would become active and "
                f"change lives to {value}")
    if name in _FREE_TEXT_LABELS:
        if any(other == name
               for other, _params in reread[index + 1:]):
            return None
        value = params[0].strip() if params else ""
        prior = ""
        for other, other_params in reread[:index]:
            if other == name:
                prior = other_params[0].strip() \
                    if other_params else ""
        if value == prior:
            return None
        label = _FREE_TEXT_LABELS[name]
        if not value:
            return (f"a trailing #{name} directive would "
                    f"become active and clear the {label}")
        return (f"a #{name} directive would become active "
                f"and change the {label} to {value!r}")
    if name == "METER":
        slot_value = _meter_slot_value(params)
        if slot_value is None:
            return None
        slot, value = slot_value
        prior = None
        for position, (other, other_params) in enumerate(reread):
            if other != "METER":
                continue
            other_slot_value = _meter_slot_value(other_params)
            if other_slot_value is None or \
                    other_slot_value[0] != slot:
                continue
            if position > index:
                return None
            if position < index:
                prior = other_slot_value[1]
        if value == prior:
            return None
        if slot == "regular":
            return ("a #METER directive would become active "
                    f"and set the custom meter to {value}")
        return ("a #METER directive would become active and "
                f"set the {slot.capitalize()} custom meter "
                f"to {value}")
    if name == "REPEAT":
        value = bool(params) and \
            "yes" in params[0].casefold()
        if not value:
            return None
        if any(other == "REPEAT" and other_params and
               "yes" in other_params[0].casefold()
               for position, (other, other_params)
               in enumerate(reread) if position != index):
            return None
        return ("a #REPEAT directive would become active "
                "and make the course repeat")
    return None


def _missing_directive_description(name: str, params,
                                   intended, index: int):
    """Name a lost directive, or None if losing it is inert.

    The mirror of the extra rule: a directive the game
    ignores, or a last-wins copy a later intended copy
    overrides, changes nothing by being lost.
    """
    if name == "SONGSELECT":
        if _reread_entry_loadable(name, params):
            return "a criteria entry would be lost"
        return None
    if name == "SONG":
        if _reread_entry_loadable(name, params):
            return "a song entry would be lost"
        return None
    if name == "MODS" and not any(
            param.strip(" \t\r\n") for param in params):
        return None
    if name == "METER":
        slot_value = _meter_slot_value(params)
        if slot_value is None:
            return None
        # Last wins per slot, not per directive: a later
        # Regular copy does not override a lost Difficult
        # one, and the reverse.
        if any(item["name"] == "METER" and
               _meter_slot_value(item["params"]) is not None
               and _meter_slot_value(item["params"])[0]
               == slot_value[0]
               for item in intended[index + 1:]):
            return None
    if name == "REPEAT" and not (
            params and "yes" in params[0].casefold()):
        return None
    if name in _FREE_TEXT_LABELS or name == "LIVES":
        if any(item["name"] == name
               for item in intended[index + 1:]):
            return None
    if name not in _FREE_TEXT_LABELS and name not in (
            "LIVES", "METER", "REPEAT", "GAINSECONDS",
            "MODS"):
        return None
    return f"the #{name} directive would be lost"


def _criteria_numeric_trim_inert(index: int, want: str,
                                 got: str, item) -> bool:
    """Whether trimming a numeric criteria field is inert.

    Trailing whitespace alone does not prove it: the
    engine's split discards empty pieces but a space is
    not empty, so 'GAINSECONDS= ' loads where
    'GAINSECONDS=' is dropped, 'METER= ' loads a 0..0
    range where 'METER=' is dropped, and 'METER=1- '
    is dropped (1 to 0) where 'METER=1-' loads 1..1
    (PR #437 Revision 1 panel). The trim is inert only
    where the whole entry's classification is the same
    before and after and the field's parsed numbers are
    equal -- the range's low and high as the engine
    reads them (first and last non-empty piece), the
    gain as its StringToInt value -- so 'METER=9 ' to
    'METER=9' still prompts for nothing.
    """
    if want.rstrip(" \t\r\n") != got.rstrip(" \t\r\n"):
        return False

    def field_and_numbers(param):
        parts = _split_minding_escaped(param, "=")
        if not parts:
            return "", None
        field = _ascii_upper(parts[0].strip(" \t\r\n"))
        value = parts[1] if len(parts) > 1 else ""
        if field == "GAINSECONDS":
            return field, (engine_string_to_int(value),)
        if field in _CRITERIA_RANGE_NAMES:
            pieces = [piece for piece in value.split("-")
                      if piece]
            if not pieces:
                return field, None
            return field, (
                engine_string_to_float(pieces[0]),
                engine_string_to_float(pieces[-1]))
        return field, None

    want_field, want_numbers = field_and_numbers(want)
    got_field, got_numbers = field_and_numbers(got)
    if want_field not in _CRITERIA_RANGE_NAMES and \
            want_field != "GAINSECONDS":
        return False
    if want_field != got_field or \
            want_numbers != got_numbers:
        return False
    params = list(item.get("params", []))
    if index >= len(params):
        params.extend([""] * (index + 1 - len(params)))
    before = list(params)
    before[index] = want
    after = list(params)
    after[index] = got
    return _reread_entry_loadable("SONGSELECT", before) == \
        _reread_entry_loadable("SONGSELECT", after)


def _value_difference_description(name: str, index: int,
                                  want: str, got: str,
                                  item):
    """Name a parameter change, or None if it changes nothing.

    The message names the song or field and the played
    consequence (PR #437 panel), not just the directive:
    a difficulty trimmed from 'Hard ' to 'Hard' selects
    the Hard chart where the game fell back to a meter
    range, while a numeric criteria field trimmed of
    trailing whitespace where the entry's classification
    and the field's parsed numbers are unchanged
    ('METER=9 ' to 'METER=9', but not 'METER=1- ' to
    'METER=1-') and a difficulty neither spelling of
    which the game recognises change nothing and prompt
    for nothing.
    Where the trim is an open comment's, the remedy the
    confirmation previously dropped is named.
    """
    if name == "SONGSELECT" and \
            _criteria_numeric_trim_inert(
                index, want, got, item):
        return None
    if name == "GAINSECONDS" and \
            engine_string_to_float(want) == \
            engine_string_to_float(got):
        return None
    if name == "LIVES" and \
            engine_string_to_int(want) == \
            engine_string_to_int(got):
        return None
    if name == "METER":
        # Judged on the whole directive's slot and value,
        # not the changed parameter's integer reading:
        # 'Difficult ' to 'Difficult' in the first field
        # switches a slot the game ignored to one it
        # applies, though both spellings read as 0.
        params = list(item.get("params", []))
        if index >= len(params):
            params.extend([""] * (index + 1 - len(params)))
        before = list(params)
        before[index] = want
        after = list(params)
        after[index] = got
        if _meter_slot_value(before) == \
                _meter_slot_value(after):
            return None
    if name == "REPEAT" and \
            ("yes" in want.casefold()) == \
            ("yes" in got.casefold()):
        return None
    advice = ""
    if "//" in item.get("raw", "") and \
            want.rstrip(" \t\r\n") == got:
        advice = ("; adding ';' before the comment in the "
                  "course file would keep the original "
                  "reading")
    if name == "SONG" and index == 1:
        def recognised(value):
            return value.casefold() in _DIFFICULTY_ALIASES \
                or _METER_RANGE.match(value) is not None \
                or _METER_SINGLE.match(value) is not None
        if not recognised(want) and not recognised(got):
            return None
        selector = item["params"][0] if item["params"] else ""
        message = (
            f"the difficulty for {selector!r} (#SONG) "
            f"would read as {got!r} instead of {want!r}")
        if recognised(got) and not recognised(want):
            message += (
                ", so the game would select that chart "
                "instead of falling back to a meter range "
                "as it does now")
        elif recognised(want) and not recognised(got):
            message += (
                ", so the game would fall back to a meter "
                "range instead of selecting that chart")
        else:
            message += ", so a different chart may be played"
        return message + advice
    if name == "SONG" and index == 0:
        return (f"the song selector (#SONG) would read as "
                f"{got!r} instead of {want!r}, so a "
                "different song may be played" + advice)
    label = _FREE_TEXT_LABELS.get(name)
    if label is not None:
        return (f"the {label} (#{name}) would read as "
                f"{got!r} instead of {want!r}" + advice)
    return (f"the #{name} value would read as {got!r} "
            f"instead of {want!r}" + advice)


def _reading_differences(intended, text: str,
                         append: bool = False) -> list:
    """Every difference between intended and re-read text.

    The comparison the backstop refuses on and the
    stage 2 confirmations name (Proposal 0043 sections
    4.3 and 4.5): the directive sequence and exact engine
    parameters, library-independent, with the same
    allowances the backstop has always granted --
    rewrite padding around a title/details span, the
    difficulty-fallback escaped-whitespace equivalence,
    and recovery trimming of trailing whitespace on a
    parameter where that whitespace is not load-bearing.
    A deliberate add, delete, title change, or lives edit
    is already in the intended reading, so it produces
    no difference here; an inert directive activated by
    a reorder or an append, a directive lost to a changed
    boundary, and a parameter trimmed or extended by a
    transition no repair could preserve each produce
    exactly one named difference.
    """
    verb = "Appending" if append else "Saving"
    reread = []
    for directive in _scan_directives(text):
        reread.append((
            directive.name,
            _directive_parameters(
                text, directive,
                closed_by_hash=_closed_by_hash(text, directive))))
    differences = []

    def refuse(name, index, detail):
        return (
            f"{verb} would change how the game reads "
            f"this course: {detail} "
            "Nothing was written. "
            + _backstop_remedy(name, index, append))

    def compare_params(intended_index, item, name, params):
        wanted = list(item["params"])
        if name == "SONG":
            wanted += [""] * (2 - len(wanted))
            params = params + [""] * (2 - len(params))
        for index in range(max(len(wanted), len(params))):
            want = wanted[index] if index < len(wanted) else ""
            got = params[index] if index < len(params) else ""
            semantic = item["semantic"].get(index)
            if semantic is not None:
                value, allowance = semantic[:2]
                padded = len(semantic) > 2 and semantic[2]
                if got == value or got == allowance:
                    continue
                # A title/details rewrite replaces only the
                # trimmed span, so the padding around it
                # stays in the parameter the game reads:
                # " New " is the renamed title, not a
                # different one. A value ending in a
                # backslash gets no such pass -- the
                # whitespace after it is escaped field
                # content, and trimming it is exactly the
                # boundary change that must surface.
                if padded and got.strip() == value and \
                        not value.endswith("\\"):
                    continue
                if name == "SONG" and index == 1 and \
                        _difficulty_fallback_equivalent(
                            value, got):
                    continue
                description = _value_difference_description(
                    name, index, value, got, item)
                if description is None:
                    continue
                differences.append(_ReadingDifference(
                    ("value", intended_index, name, index,
                     value, got),
                    description,
                    refuse(name, index, description + ".")))
                continue
            if got == want:
                continue
            # Recovery trimming trailing whitespace the
            # opened reading carried at end of file is the
            # boundary working as the game draws it, not a
            # masked difference. Never for a selector, a
            # difficulty, or a criteria parameter, where
            # that whitespace is load-bearing: a lone space
            # selector trimmed to empty changes its
            # classification, SORT=BEST,1,<LF> trimmed of
            # its line break becomes a loadable criteria
            # entry, and the game does not trim a
            # difficulty before lookup, so "Hard " falls
            # back to a meter range where "Hard" selects
            # the Hard chart. Those parameters are held
            # exact, and a selector ending in a backslash
            # likewise surfaces rather than passing trimmed.
            if name != "SONGSELECT" and \
                    not (name == "SONG" and index in (0, 1)) and \
                    got == want.rstrip(" \t\r\n") and \
                    not want.rstrip(" \t\r\n").endswith("\\"):
                continue
            if name == "SONG" and index == 1 and \
                    _difficulty_fallback_equivalent(want, got):
                continue
            description = _value_difference_description(
                name, index, want, got, item)
            if description is None:
                continue
            differences.append(_ReadingDifference(
                ("value", intended_index, name, index,
                 want, got),
                description,
                refuse(name, index, description + ".")))

    def add_missing(index):
        item = intended[index]
        description = _missing_directive_description(
            item["name"], item["params"], intended, index)
        if description is None:
            return
        differences.append(_ReadingDifference(
            ("missing", index, item["name"],
             tuple(item["params"])),
            description,
            refuse(item["name"], 0,
                   f"the #{item['name']} directive "
                   "would be lost or read as "
                   "something else.")))

    def add_extra(index):
        name, params = reread[index]
        description = _extra_directive_description(
            name, params, reread, index)
        if description is None:
            return
        differences.append(_ReadingDifference(
            ("extra", index, name, tuple(params)),
            description,
            refuse(name, 0,
                   f"an extra #{name} directive "
                   "would appear.")))

    # Align on name and parameters together, so an extra
    # empty #SONG activated before the appended song is
    # the insertion, not a changed selector on the
    # appended entry with the appended entry extra.
    intended_keys = [
        (item["name"], tuple(item["params"]))
        for item in intended]
    reread_names = [name for name, _params in reread]
    reread_keys = [
        (name, tuple(params)) for name, params in reread]
    matcher = difflib.SequenceMatcher(
        a=intended_keys, b=reread_keys, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                compare_params(
                    i1 + offset, intended[i1 + offset],
                    reread_names[j1 + offset],
                    reread[j1 + offset][1])
            continue
        paired = min(i2 - i1, j2 - j1)
        for offset in range(paired):
            item = intended[i1 + offset]
            name, params = reread[j1 + offset]
            if item["name"] == name:
                compare_params(i1 + offset, item, name, params)
            else:
                add_missing(i1 + offset)
                add_extra(j1 + offset)
        for index in range(i1 + paired, i2):
            add_missing(index)
        for index in range(j1 + paired, j2):
            add_extra(index)
    return differences


def _verify_intended(intended, text: str, confirmed=(),
                     append: bool = False):
    """Compare an intended reading against bytes' reading.

    Returns None when they agree, or a refusal explanation
    naming a remedy that exists for the parameter that
    differs. A difference on the exact confirmed list
    (stage 2's warning/append confirmations) passes; any
    other unsurfaced difference refuses -- a yes to one
    named change does not authorise an unlisted one. The
    refusal names the write route it blocks: append
    remedies differ from save remedies (Revision 2).
    """
    confirmed = set(confirmed)
    for difference in _reading_differences(
            intended, text, append):
        if difference.key not in confirmed:
            return difference.refusal
    return None


def verify_course_write(data: bytes, document, rows: list,
                        title: str,
                        details: CourseDetails | None = None,
                        confirmed=()) -> str | None:
    """The re-read backstop for a save (Proposal 0043).

    Pure verifier called by the builder's write paths on
    the exact prospective bytes, never by
    serialize_course_document itself, which dirty checks
    also call. It re-reads the bytes about to be written
    and compares the reading -- directive sequence and
    exact engine parameters, library-independent -- against
    the intended reading stated from the stored nodes, the
    generated rows, and the title/details dialog values,
    refusing with an explanation on any unsurfaced
    difference. Legitimate boundary repairs and deliberate
    title/details changes pass.
    """
    text = data.decode("utf-8-sig")
    if document is None:
        intended = _fresh_intended_directives(rows, title, details)
    else:
        intended = _document_intended_directives(
            document, rows, title, details)
    return _verify_intended(intended, text, confirmed)


def _append_intended(existing_text: str, rows: list) -> list:
    """An append's intended reading: the existing file's
    directives exactly as opened, plus the generated
    directives for the queued rows."""
    intended = []
    for directive in _scan_directives(existing_text):
        intended.append(_intended_directive(
            directive.name,
            _directive_parameters(
                existing_text, directive,
                closed_by_hash=_closed_by_hash(
                    existing_text, directive)),
            raw=existing_text[directive.start:directive.end]))
    intended.extend(_fresh_intended_directives(rows, "", None)[1:])
    return intended


def _text_course_type(text: str) -> str:
    """A course text's type as the game reads it, for the
    append confirmation's before/after naming. Library-
    independent: a song with a non-empty selector counts
    as loaded, a criteria entry by its text validity."""
    gain = 0.0
    lives = 0
    repeat = False
    first_gain = None
    for directive in _scan_directives(text):
        fields = _directive_fields(text, directive)
        value = _field_value(text, fields[0])
        if directive.name == "GAINSECONDS":
            gain = engine_string_to_float(
                _numeric_field_value(text, fields[0]))
        elif directive.name == "LIVES":
            lives = max(engine_string_to_int(
                _numeric_field_value(text, fields[0])), 0)
        elif directive.name == "REPEAT":
            if "yes" in value.casefold():
                repeat = True
        elif directive.name == "SONGSELECT":
            raw = text[directive.start:directive.end]
            closed = _closed_by_hash(text, directive)
            if criteria_classification(
                    raw, closed_by_hash=closed) == "criteria":
                if first_gain is None:
                    first_gain = _criteria_gain(
                        raw, closed_by_hash=closed)
        elif directive.name == "SONG":
            params = _directive_parameters(
                text, directive,
                closed_by_hash=_closed_by_hash(text, directive))
            if params and params[0] != "" and not \
                    params[0].lstrip(" \t").startswith("#"):
                if first_gain is None:
                    first_gain = gain
    if repeat:
        return "Endless"
    if lives > 0:
        return "Oni"
    if first_gain is not None and first_gain > 0:
        return "Survival"
    return "Nonstop"


@dataclasses.dataclass(frozen=True)
class CourseAppendCandidate:
    """One append's prospective output (Proposal 0043 stage 2).

    addition is the exact bytes to append and candidate
    the exact resulting file bytes; confirmation names
    any activation or reading change those bytes would
    cause in the existing course, or None; confirmed is
    the exact difference list a yes authorises at the
    backstop. The builder confirms against this object
    and writes this addition, never rebuilding or
    reserializing after confirmation.
    """

    addition: bytes
    candidate: bytes
    confirmation: str | None = None
    confirmed: tuple = ()
    # The queued rows the candidate was built from, copied
    # so the backstop verifies the confirmed candidate
    # itself, never a queue mutated during confirmation.
    rows: tuple = ()


def course_append_candidate(existing: bytes,
                            rows: list) -> CourseAppendCandidate:
    """Preflight an append (Proposal 0043 stage 2).

    Eligibility and the trailing colon-form #MODS /
    #GAINSECONDS refusal are judged on the pre-append
    reading, exactly as course_append_bytes judges them,
    and keep precedence: a file with no recognised
    #COURSE or no recognised entry is refused even where
    the appended text would activate a bare trailing
    directive into eligibility. The candidate bytes are
    then compared whole -- entries, title, details
    including repeat, lives, gain, pending mods, and
    course type -- against the intended reading, so a
    trailing bare #LIVES, #COURSE, #DESCRIPTION, or
    #REPEAT the appended entries would activate is named
    for explicit confirmation, with the before/after
    course type, instead of changing the course silently
    or refusing at the backstop with nothing to confirm.
    """
    addition = course_append_bytes(
        existing, course_song_lines(rows))
    candidate = existing + addition
    existing_text = existing.decode("utf-8-sig")
    intended = _append_intended(existing_text, rows)
    differences = _reading_differences(
        intended, candidate.decode("utf-8-sig"), append=True)
    snapshot = tuple(dict(row) for row in rows)
    if not differences:
        return CourseAppendCandidate(
            addition, candidate, rows=snapshot)
    confirmation = (
        "Appending would change how the game reads the "
        "existing course: "
        + "; ".join(difference.description
                    for difference in differences)
        + ".")
    before_type = _text_course_type(existing_text)
    after_type = _text_course_type(
        candidate.decode("utf-8-sig"))
    if before_type != after_type:
        confirmation += (
            f" Course type would change from {before_type} "
            f"to {after_type}.")
    return CourseAppendCandidate(
        addition, candidate, confirmation,
        tuple(difference.key for difference in differences),
        snapshot)


def verify_course_append(existing: bytes, addition: bytes,
                         rows: list,
                         confirmed=()) -> str | None:
    """The re-read backstop for an append (Proposal 0043).

    The intended reading is the existing file's directives
    exactly as opened plus the generated lines for the
    queued rows; the candidate bytes are the existing file
    plus the exact addition about to be appended, so a
    trailing directive the appended text would swallow or
    change refuses with nothing written.
    """
    existing_text = existing.decode("utf-8-sig")
    intended = _append_intended(existing_text, rows)
    text = existing_text + addition.decode("utf-8-sig")
    return _verify_intended(
        intended, text, confirmed, append=True)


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
    "AttackDirective",
    "CourseAppendCandidate",
    "CourseDetails",
    "CourseDocument",
    "CourseEntry",
    "CriteriaPrefix",
    "DetailsOccurrence",
    "EntrySettings",
    "GainOccurrence",
    "QueueIssue",
    "SPECIAL_ENTRY_KINDS",
    "SpecialEntry",
    "ThirdFieldToken",
    "TimedAttack",
    "adjust_effect_baseline",
    "adjust_entry_effect_baseline",
    "canonical_mods_line",
    "chart_identity",
    "course_append_bytes",
    "course_append_candidate",
    "course_library_index",
    "course_queue_record",
    "course_song_line",
    "course_song_lines",
    "course_trailing_risk",
    "decode_course_queue",
    "difficulty_key",
    "document_has_anchored_gain",
    "effect_snapshot",
    "entry_gain_inherited",
    "entry_secret_default",
    "entry_settings_summary",
    "engine_string_to_float",
    "engine_string_to_int",
    "format_course_gain",
    "effect_warning",
    "expand_playlist",
    "find_ambiguous_course_entries",
    "first_entry_gain_shadow",
    "format_new_course",
    "heal_queue_placeholders",
    "mixed_chart_types",
    "normalize_entry_mods",
    "parse_course_document",
    "parse_course_text",
    "parse_special_rank",
    "relative_course_path",
    "resolve_course_entries",
    "row_entry_settings",
    "row_special_entry",
    "serialize_course_document",
    "special_entry_error",
    "special_entry_report",
    "special_entry_row",
    "special_entry_selector",
    "special_meter_text",
    "special_pack_error",
    "special_pack_names",
    "special_rank_hint",
    "timed_attack_from_input",
    "validate_course_fields",
    "validate_course_title",
    "validate_queue",
    "verify_course_append",
    "verify_course_write",
    "write_course_bytes_atomically",
]
