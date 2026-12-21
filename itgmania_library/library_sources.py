"""Where ITGmania's files are and how they are read and joined.

Reading Stats.xml, reading the cache, and joining the two.
"""

from __future__ import annotations

import dataclasses
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from itgmania_library.library_constants import GRADE_NAMES, RADAR_FIELDS, TAP_FIELDS, TECH_FIELDS
from itgmania_library.library_format import (
    format_bpm_display,
    number,
    parse_bpms,
    split_path,
    tag_map,
)


def _has_percentdp(value: str | None) -> bool:
    """True when a PercentDP value is a real record, not missing or empty.

    The value-level test behind `_has_best`: a HighScore with no
    PercentDP tag reads as None from findtext, and stats_index fills
    a missing tag with "", so both read as no record (issue #331).
    """
    return value not in (None, "")


def _has_best(entry: dict) -> bool:
    """True when a Stats.xml entry carries an actual score.

    An entry whose HighScore has a Grade but no PercentDP tag still
    carries the key — stats_index fills a missing tag with "" — so
    key presence is not enough: only a non-empty PercentDP record
    counts (issue #331). This is the one definition every "has a
    score" check in this module and the loader uses.
    """
    return _has_percentdp(entry.get("PercentDP"))


def stats_index(stats_file: Path) -> dict[tuple, dict]:
    root = ET.parse(stats_file).getroot()
    result: dict[tuple, dict] = {}
    song_scores = root.find("SongScores")
    if song_scores is None:
        return result
    for song in song_scores.findall("Song"):
        song_path = split_path(song.get("Dir", ""))
        for steps in song.findall("Steps"):
            steps_type = steps.get("StepsType", "").casefold()
            diff = steps.get("Difficulty", "").casefold()
            desc = (steps.get("Description") or "").strip().casefold()
            score_list = steps.find("HighScoreList")
            if score_list is None:
                continue
            scores = score_list.findall("HighScore")
            # On a numeric tie a HighScore with a PercentDP record wins
            # over one without: an empty record ties with a real 0.0
            # under number() and max() would keep whichever came first
            # (issue #331).
            best = max(
                scores,
                key=lambda score: (number(score.findtext("PercentDP")),
                                   _has_percentdp(score.findtext("PercentDP"))),
                default=None)
            best_data = {}
            if best is not None:
                best_data = {tag: best.findtext(tag, "") for tag in
                             ("Score", "Grade", "PercentDP", "MaxCombo", "DateTime")}
                taps = best.find("TapNoteScores")
                if taps is not None:
                    best_data.update({"tap_" + name: taps.findtext(name, "") for name in TAP_FIELDS})

            # Determine key: 4-tuple for Edit charts with a description, 3-tuple for non-Edit or empty description
            if diff == "edit" and desc:
                key = (song_path.casefold(), steps_type, diff, desc)
            else:
                key = (song_path.casefold(), steps_type, diff)

            entry = result.setdefault(key, {"plays": "0", "last_played": ""})
            plays = score_list.findtext("NumTimesPlayed", "0")
            if number(plays) > number(entry["plays"]):
                entry["plays"] = plays
            last_played = score_list.findtext("LastPlayed", "")
            if last_played > entry["last_played"]:
                entry["last_played"] = last_played
            # Several Stats.xml Song entries can normalize to the same key.
            # Merge them without letting a later, lower record replace the best.
            if best_data and (not _has_best(entry) or
                              number(best_data.get("PercentDP")) > number(entry.get("PercentDP"))):
                # best_data replaces the entry wholesale: drop any tap
                # counts the old record carried, or they survive beside
                # the new record's score (issue #331, Claude's review).
                for name in TAP_FIELDS:
                    entry.pop("tap_" + name, None)
                entry.update(best_data)
    return result


def machine_stats_path(stats_file: Path) -> Path | None:
    """The machine Stats.xml for a player Stats.xml, or None.

    The machine profile lives at Save/MachineProfile/Stats.xml, next to
    the player profiles (issue #262). Walk up from the player file to
    the Save folder by name — not by a fixed number of levels, since the
    profile folder may be LocalProfiles or LocalProfile — then down into
    MachineProfile/Stats.xml. None when no Save folder is above the
    file, so a player Stats.xml kept elsewhere simply has no machine
    file to read.
    """
    save = _save_folder(stats_file)
    if save is None:
        return None
    return save / "MachineProfile" / "Stats.xml"


def machine_stats_index(stats_file: Path) -> dict[tuple, dict]:
    """The machine profile's scores index, or {} when there is none.

    A missing machine file (a fresh install, or a Stats.xml that has
    never recorded a play) reads as no machine scores, not an error —
    the same as a player profile with no scores (issue #262). A file
    that cannot be read or parsed is treated the same way: the machine
    scores are secondary data, and a bad machine file must not fail a
    load whose player scores are fine.
    """
    machine_file = machine_stats_path(stats_file)
    if machine_file is None:
        return {}
    try:
        return stats_index(machine_file)
    except (OSError, ET.ParseError, LookupError):
        # LookupError is an XML declaration naming an encoding Python
        # does not know: the same failure the sync worker guards
        # against for the player file, and it must not fail a load or
        # kill a sync whose player scores are fine.
        return {}


def _save_folder(stats_file):
    """The ancestor folder named "Save" above a stats file, or None.

    The walk machine_stats_path does, shared by profile discovery
    and the profile-path resolver (proposal 0027, D2): by folder name
    (case-insensitive), not by a fixed number of levels, since the
    profile folder may be LocalProfiles or LocalProfile.
    """
    for parent in Path(stats_file).parents:
        if parent.name.casefold() == "save":
            return parent
    return None


def _profile_display_name(profile_dir):
    """The display name for a profile folder, from its Editable.ini.

    Proposal 0027, D2: [Editable] DisplayName, falling back to the
    folder name when absent or empty. Read with the settings store's
    tolerant idiom (library_media.py _read_preferences): utf-8-sig, a
    missing, unreadable, or badly encoded file means no name, never a
    crash; values split on the first "=" with no interpolation, so a
    "%" in a name is literal. Returns "" when there is no name.
    """
    try:
        text = (Path(profile_dir) / "Editable.ini").read_text(
            encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return ""
    in_editable = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#", "//", "--")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            in_editable = stripped[1:-1] == "Editable"
            continue
        if not in_editable or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() == "DisplayName":
            return value.strip()
    return ""


def discover_profiles(stats_file):
    """(folder, display name) pairs for the profiles beside a Stats.xml.

    Proposal 0027, D2: walk up from the stats file to the ancestor
    folder named "Save" (case-insensitive), then list
    Save/LocalProfiles/*/Stats.xml, sorted by folder name. A profile
    folder with no Stats.xml is skipped; no Save folder above the
    file, or no LocalProfiles folder, returns an empty list. The
    display name is read from each profile folder's Editable.ini
    ([Editable] DisplayName), falling back to the folder name when
    absent or empty; the path is rebuilt from the folder name, which
    is the profile ID.
    """
    save = _save_folder(stats_file)
    if save is None:
        return []
    local = save / "LocalProfiles"
    if not local.is_dir():
        return []
    try:
        entries = list(local.iterdir())
    except OSError:
        return []
    profiles = []
    for folder in sorted(entries, key=lambda entry: entry.name.casefold()):
        if not folder.is_dir() or not (folder / "Stats.xml").is_file():
            continue
        profiles.append(
            (folder.name, _profile_display_name(folder) or folder.name))
    return profiles


def profile_display_values(profiles):
    """Shown values for (folder, display name) pairs, disambiguating shared names.

    Proposal 0027, D2: a display name shared by two profiles shows the
    folder name alongside ("Ian (Ian_Pad)"), so the selector can tell
    them apart; a unique name shows as itself. Returns a list of
    (shown value, folder) pairs in the same order.

    The final labels are unique across the whole list: a generated
    label can still collide with another profile's literal display
    name (two profiles named "Sam" plus a profile literally named
    "Sam (A)" would otherwise produce two "Sam (A)" choices, and the
    selector's label-to-folder dict would map both to the same
    profile). A later collision takes a numeric suffix ("Sam (A) (2)"),
    so every shown value maps to exactly one folder.
    """
    counts = {}
    for _folder, display in profiles:
        counts[display] = counts.get(display, 0) + 1
    first_pass = [(f"{display} ({folder})" if counts[display] > 1 else display,
                   folder)
                  for folder, display in profiles]
    used = set()
    unique = []
    for shown, folder in first_pass:
        label = shown
        suffix = 2
        while label in used:
            label = f"{shown} ({suffix})"
            suffix += 1
        used.add(label)
        unique.append((label, folder))
    return unique


def profile_stats_path(stats_file, folder):
    """The Stats.xml path for a profile folder under the same Save tree.

    Proposal 0027, D2: builds Save/LocalProfiles/<folder>/Stats.xml
    from the stats file's Save ancestor (the same walk discovery
    uses), so a chosen folder resolves under the loaded profile's
    Save tree. None when no Save folder is above the file.
    """
    save = _save_folder(stats_file)
    if save is None:
        return None
    return save / "LocalProfiles" / folder / "Stats.xml"


def profile_display_for(stats_file):
    """(folder, display name) for one Stats.xml path.

    Proposal 0027, D2/Q4: the folder is the profile ID (its parent
    folder's name, or the file's stem when it has no parent folder
    name); the display name is read from the profile folder's
    Editable.ini, falling back to the folder name. Used for the
    selector's value when the loaded profile sits outside a Save tree
    and is not among the discovered choices.
    """
    stats_file = Path(stats_file)
    folder = stats_file.parent.name or stats_file.stem
    return folder, _profile_display_name(stats_file.parent) or folder


def rows_hold_player_scores(rows):
    """Whether any loaded row carries a player score (proposal 0027, Q2).

    "At least one player score" means some row has Best % not equal
    to "": Best % is a number when a score exists and "" when it does
    not, so a real 0.00% score is 0.0 and a truthiness test would miss
    it. Plays / Last played do not count — they are written whenever
    the entry exists even without a score. A row without a Best %
    field counts as unscored.
    """
    return any(row.get("Best %") not in ("", None) for row in rows)


def edit_fallback_index(scores: dict) -> dict[tuple, list[dict]]:
    """Group the scores dict's entries by their 3-tuple base key, once.

    _merged_edit_fallback used to scan the whole dict per undescribed Edit
    chart; the index is built once per load (or sync) and shared by every
    lookup in that run, so a parse is no longer quadratic in undescribed
    Edits times score entries (issue #203). The grouping is exactly the
    filter the fallback used: tuple keys of length 3 or 4, grouped by
    their first three elements, in the dict's order.
    """
    index: dict[tuple, list[dict]] = {}
    for key, entry in scores.items():
        if isinstance(key, tuple) and len(key) in (3, 4):
            index.setdefault(key[:3], []).append(entry)
    return index


def _merged_edit_fallback(edit_index: dict, base_key: tuple[str, str, str]) -> dict:
    """Rebuild the shared Edit score used when the cache chart has no description.

    stats_index keeps described Edits apart, but a cache chart without a
    description cannot be matched to one of them. In that case keep the
    pre-isolation result: the best score entry, the highest play count and
    the latest last-played date across the song's Edit entries (including an
    undescribed entry stored under the plain 3-tuple key). The candidates
    come from the once-per-run index, not a fresh scan (issue #203).
    """
    candidates = edit_index.get(base_key, [])
    if not candidates:
        return {}
    # Only entries with a real score compete: an empty PercentDP
    # record ties with a real 0.0 under max() and would keep the
    # first (issue #331).
    scored = [entry for entry in candidates if _has_best(entry)]
    merged = dict(max(scored, key=lambda entry: number(entry.get("PercentDP")))
                  if scored else candidates[0])
    plays = candidates[0].get("plays", "0")
    last_played = candidates[0].get("last_played", "")
    for entry in candidates[1:]:
        if number(entry.get("plays")) > number(plays):
            plays = entry.get("plays", "0")
        if entry.get("last_played", "") > last_played:
            last_played = entry.get("last_played", "")
    merged["plays"] = plays
    merged["last_played"] = last_played
    return merged


def _score_for_chart(scores: dict, base_key: tuple[str, str, str],
                     difficulty: str, description: str, edit_index: dict) -> dict:
    """Return the best Stats.xml entry for one chart.

    This is the score lookup parse_cache_file uses, factored out so the
    scores-only sync can run it over already-parsed rows. `description` is
    the value the score is keyed on: for the parse it is the chart's
    #DESCRIPTION (falling back to #CHARTNAME); for a sync it is the row's
    carried "Score description" field, falling back to the Chart field
    for a row that lacks it (the schema bump to 6 discards snapshots
    written before the field existed). `edit_index` is the once-per-run
    index edit_fallback_index built from `scores` (issue #203).
    """
    diff = difficulty.casefold()
    chart = (description or "").strip()
    if diff == "edit" and chart:
        score = scores.get((*base_key, chart.casefold()))
        if score is None:
            # The Stats entry itself has no description: use its shared key.
            score = scores.get(base_key, {})
    elif diff == "edit":
        # The cache chart has no description: fall back to the shared
        # result across the song's Edit entries, described or not.
        score = _merged_edit_fallback(edit_index, base_key)
    else:
        score = scores.get(base_key, {})
    return score or {}


def _apply_score_fields(row: dict, score: dict) -> None:
    """Rewrite a row's score-derived fields from one Stats.xml entry.

    Touches only the score fields (Score, Grade, Best %, Plays,
    Last played, the TAP_FIELDS, Max combo); every other field is left
    as it is. A missing entry blanks them, the way the parse does for
    an unscored chart — and so does an entry with no PercentDP record:
    an empty HighScoreList still produces an entry (plays and last
    played, no score), and writing Best % 0.0 for it would show a
    played-and-failed chart instead of an unscored one (issue #328).
    The guard is the shared `_has_best` check (issue #331), the same
    one _apply_machine_score_fields uses: the score fields are
    written only when the entry carries a PercentDP record.
    Plays and Last played are play data, not score data, so they are
    written whenever the entry exists.
    """
    has_best = _has_best(score)
    percent = number(score.get("PercentDP")) * 100
    row["Score"] = number(score.get("Score")) if has_best else ""
    row["Grade"] = (
        GRADE_NAMES.get(score.get("Grade", ""), score.get("Grade", ""))
        if has_best else "")
    row["Best %"] = round(percent, 2) if has_best else ""
    row["Plays"] = number(score.get("plays"))
    row["Last played"] = score.get("last_played", "")
    for name in TAP_FIELDS:
        row[name] = number(score.get("tap_" + name)) if has_best else ""
    row["Max combo"] = number(score.get("MaxCombo")) if has_best else ""


def _apply_machine_score_fields(row: dict, score: dict) -> None:
    """Rewrite a row's machine score fields from one machine Stats.xml entry.

    Only the machine Best % and Grade (issue #262): the raw machine
    Score is dance-points-based and only comparable within one chart,
    so it is not a column. A missing entry blanks them, the way
    _apply_score_fields blanks the player fields for an unscored chart
    — and so does an entry with no PercentDP record: an empty
    HighScoreList still produces an entry (plays and last played, no
    score), and writing Best % 0.0 for it would show "Machine 0%" on
    the song page for a chart the machine has never scored.
    """
    has_best = _has_best(score)
    percent = number(score.get("PercentDP")) * 100
    row["Machine Grade"] = (
        GRADE_NAMES.get(score.get("Grade", ""), score.get("Grade", ""))
        if has_best else "")
    row["Machine Best %"] = round(percent, 2) if has_best else ""


# The fields _apply_machine_score_fields owns, used to count changed rows.
_MACHINE_SCORE_FIELDS = ("Machine Grade", "Machine Best %")


def apply_favorite_flags(rows: list[dict], favorite_songs) -> int:
    """Re-derive each row's Favorite value from the favorite song set.

    Proposal 0030: the set read from the profile's favorites.txt is
    the source of truth, and the stored row value is its cache —
    "★" for every chart of a favorited song, "" otherwise. Matching
    casefolds the row's Course path against the set, like every
    other join in the app. Returns how many rows changed, so a
    delivery can rebuild display tuples when a flag moved. A row
    whose Course path is not text (a hand-edited snapshot) reads as
    not a favorite instead of failing the delivery.
    """
    folded = {song.casefold() for song in favorite_songs
              if isinstance(song, str)}
    changed = 0
    for row in rows:
        course_path = row.get("Course path")
        favorite = ("★" if isinstance(course_path, str)
                    and course_path.casefold() in folded else "")
        if row.get("Favorite") != favorite:
            row["Favorite"] = favorite
            changed += 1
    return changed


@dataclasses.dataclass(frozen=True)
class PlaylistRecord:
    """One ordered line of a playlist file (Proposal 0034).

    kind is "section", "song" or "wildcard". raw is the line exactly
    as written (line ending removed, nothing stripped), so records
    re-emit the file's lines in order, duplicates included, for
    theme 4's queue and theme 5's writing. derived is the value
    beside the raw line, never replacing it: a section's usable
    name (the remainder after "---", trimmed both sides), a
    wildcard's exact-case pack name, or a song line's match key
    (backslashes to slashes, empty path parts dropped, casefolded;
    surrounding spaces stay, so such a line matches nothing).
    """

    kind: str
    raw: str
    derived: str


def parse_playlist_text(text: str) -> tuple[PlaylistRecord, ...]:
    """Parse playlist file text into ordered records (Proposal 0034).

    Pure: text in, records out, in file order. A raw line beginning
    with "---" is a section marker ("---Warmup" included); its
    derived name is the remainder trimmed both sides, so a
    whitespace-only remainder gives an empty name. A line is a
    wildcard only when the raw line is exactly "<pack name>/*",
    recognized before any tidying: the pack name is non-empty and
    holds no path separator, and it keeps its exact case, so
    "pack/*" for a pack named "Pack", and near-wildcards such as
    "Pack\\*", "/Pack/*", "Pack//*", "Pack/*/" and "Pack/* ", are
    song lines that match nothing, as in the game. Every other
    non-blank line is a song entry whose derived key normalizes
    backslashes to slashes, drops empty path parts and casefolds;
    entry lines are not stripped. Blank and whitespace-only lines
    carry no record. A leading BOM is dropped and CRLF/CR line
    endings read as LF; neither is held in the records, so a later
    re-save could change them (theme 5 decides whether to keep
    them). Title and folder-only lines parse as song entries whose
    keys match no Course path; they are unsupported, not special.
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    records = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if not line.strip():
            continue
        if line.startswith("---"):
            records.append(PlaylistRecord(
                "section", line, line[3:].strip()))
            continue
        pack = line[:-2] if line.endswith("/*") else ""
        if pack and "/" not in pack and "\\" not in pack:
            records.append(PlaylistRecord("wildcard", line, pack))
            continue
        parts = [part for part in line.replace("\\", "/").split("/")
                 if part]
        records.append(PlaylistRecord(
            "song", line, "/".join(parts).casefold()))
    return tuple(records)


# The fields _apply_score_fields owns, used to count changed rows.
_SCORE_FIELDS = ("Score", "Grade", "Best %", "Plays", "Last played",
                 *TAP_FIELDS, "Max combo")


def _score_for_row(scores: dict, row: dict, edit_index: dict) -> dict:
    """Return the Stats.xml entry for one already-parsed row.

    The score key is re-derived from the row: the base key
    (Course path, Type, Difficulty), all casefolded, plus the scoring
    description the parse carried in the row ("Score description"),
    falling back to the row's Chart field for a row that lacks it.
    A hand-edited snapshot can carry a non-string "Score description"
    or Chart (the snapshot read rejects container values but tolerates
    scalar mistypes). Treat a non-string value as absent, so the
    lookup falls back instead of failing the whole sync on one bad
    row (issue #204). `edit_index` is the once-per-run index
    edit_fallback_index built from `scores` (issue #203).
    """
    base_key = (
        row["Course path"].casefold(),
        row["Type"].casefold(),
        row["Difficulty"].casefold(),
    )
    score_description = row.get("Score description")
    if not isinstance(score_description, str):
        score_description = ""
    chart = row["Chart"]
    if not isinstance(chart, str):
        chart = ""
    description = score_description or chart
    return _score_for_chart(scores, base_key, row["Difficulty"], description, edit_index)


def any_scores_match(rows: list[dict], scores: dict, edit_index: dict | None = None) -> bool:
    """True if at least one row finds a Stats.xml entry with an actual score.

    A Stats.xml can hold real scores that belong to another install:
    the index is non-empty and at least one entry carries a score, so
    the empty-scores refusal does not catch it, yet merging it would
    blank every score. The sync checks this first, so a file with no
    scores for this library is refused instead of merged. A row only
    counts as matching when its entry carries a PercentDP record: an
    entry with only plays/last_played (an empty HighScoreList) is not
    a score for the chart, and neither is one whose HighScore has a
    Grade but no PercentDP tag (issue #331). `edit_index` is the
    once-per-run index edit_fallback_index built from `scores`; a
    caller without one gets a fresh index for this call (issue #203).
    """
    if edit_index is None:
        edit_index = edit_fallback_index(scores)
    return any(_has_best(_score_for_row(scores, row, edit_index)) for row in rows)


def merge_scores(rows: list[dict], scores: dict, edit_index: dict | None = None,
                 machine_scores: dict | None = None,
                 machine_edit_index: dict | None = None
                 ) -> tuple[int, set[tuple[str, str, str, str]]]:
    """Re-derive the score fields of already-parsed rows, in place.

    The score key is re-derived from each row: the base key
    (Course path, Type, Difficulty), all casefolded, plus the scoring
    description the parse carried in the row ("Score description"),
    falling back to the row's Chart field for a row that lacks it.
    Returns (changed, changed_keys): the number of rows whose score
    fields changed, and the set of their chart keys. The count is not
    len(changed_keys) — two changed rows can share one chart key
    (Proposal 0019 Q1: the key is not guaranteed unique), so the set
    can be smaller than the count. The keys are the chart keys the
    table's diff uses (the same four fields as _chart_key_tuple in
    library_table), so no new identity is introduced. Rows are never
    added or removed -- a song added to the cache has no row to merge
    into and still needs a full refresh (issue #147).

    The parse carries the scoring description in the row, so the merge
    looks up the same entry the parse did -- including for an Edit chart
    carrying both #DESCRIPTION and a different #CHARTNAME. The schema
    bump to 6 discards snapshots written before this field existed, so
    they rebuild with it; the Chart fallback is only a defensive path
    for a row that somehow lacks the field. `edit_index` is the
    once-per-run index edit_fallback_index built from `scores`; a
    caller without one gets a fresh index for this call (issue #203).

    `machine_scores` is the machine Stats.xml index (issue #262): when
    given, each row's machine Best % and Grade are re-derived in the
    same pass, and a row counts as changed when its player or its
    machine fields changed (never twice — one row is one chart
    updated, however many of its scores moved). `machine_edit_index`
    is the once-per-run index built from `machine_scores` the same way.
    """
    if edit_index is None:
        edit_index = edit_fallback_index(scores)
    if machine_scores is not None and machine_edit_index is None:
        machine_edit_index = edit_fallback_index(machine_scores)
    changed = 0
    changed_keys = set()
    for row in rows:
        before = tuple(row.get(field) for field in _SCORE_FIELDS)
        machine_before = tuple(row.get(field) for field in _MACHINE_SCORE_FIELDS)
        score = _score_for_row(scores, row, edit_index)
        _apply_score_fields(row, score)
        if machine_scores is not None:
            machine_score = _score_for_row(machine_scores, row, machine_edit_index)
            _apply_machine_score_fields(row, machine_score)
        if (tuple(row.get(field) for field in _SCORE_FIELDS) != before
                or tuple(row.get(field) for field in _MACHINE_SCORE_FIELDS) != machine_before):
            changed += 1
            changed_keys.add((row.get("Course path", ""),
                              row.get("Type", ""),
                              row.get("Difficulty", ""),
                              row.get("Chart", "")))
    return changed, changed_keys


def merge_machine_scores(rows: list[dict], machine_scores: dict,
                         machine_edit_index: dict | None = None
                         ) -> tuple[int, set[tuple[str, str, str, str]]]:
    """Re-derive the machine score fields of already-parsed rows, in place.

    The machine counterpart of merge_scores (issue #262): the same join
    (_score_for_row over the machine index), writing only the machine
    fields. Returns (changed, changed_keys) in the same shape, so the
    table's diff can rebuild the machine columns for the rows that
    changed. Rows are never added or removed. `machine_edit_index` is
    the once-per-run index edit_fallback_index built from
    `machine_scores`; a caller without one gets a fresh index for this
    call (issue #203).
    """
    if machine_edit_index is None:
        machine_edit_index = edit_fallback_index(machine_scores)
    changed = 0
    changed_keys = set()
    for row in rows:
        before = tuple(row.get(field) for field in _MACHINE_SCORE_FIELDS)
        score = _score_for_row(machine_scores, row, machine_edit_index)
        _apply_machine_score_fields(row, score)
        if tuple(row.get(field) for field in _MACHINE_SCORE_FIELDS) != before:
            changed += 1
            changed_keys.add((row.get("Course path", ""),
                              row.get("Type", ""),
                              row.get("Difficulty", ""),
                              row.get("Chart", "")))
    return changed, changed_keys


@dataclasses.dataclass
class CacheFileParse:
    """One cache file's rows plus the facts the load summary reports.

    `damaged` is structural evidence only (issues #401/#402): the file
    is empty or whitespace, contains no complete MSD tag, or ends in
    an unterminated tag. A file cut exactly at a tag boundary is
    indistinguishable from a shorter valid cache and is not claimed
    damaged. Invalid UTF-8 is not evidence: the game copies legacy-
    encoded title/artist bytes into the cache unchanged, so such a
    file is healthy and its text reads with replacement characters.
    The check sees only line-start tags, like the tag reader, so
    damage visible only through a mid-line '#' is outside its bound.
    `no_music` means an explicit song-level #HASMUSIC value read as
    zero the way the game reads it, so the song is omitted. An absent
    tag is a named bound, not zero: v1.3.0 drops such a song (its
    has-music flag starts false and only the tag sets it), but
    game-written caches always carry the tag, and this reader keeps
    a file without one rather than omit it.
    """

    rows: list[dict]
    skipped_blocks: int = 0
    damaged: bool = False
    no_music: bool = False


def _has_music_value(value: str) -> bool:
    """Whether a #HASMUSIC value is nonzero as ITGmania reads it.

    The engine's SetHasMusic uses StringToInt, a std::stoi wrapper:
    leading whitespace and a sign are accepted, parsing stops at the
    first non-digit, and an invalid or out-of-int-range value reads
    as the exception value 0 (v1.3.0 NotesLoaderSSC.cpp, RageUtil.cpp).
    The MSD reader unescapes backslash forms before that conversion,
    so the value is unescaped here first: a backslash before a digit
    does not hide the number from the game.
    """
    value = re.sub(r"\\(.)", r"\1", value, flags=re.DOTALL)
    # ASCII only: std::stoi knows no Unicode digits or whitespace,
    # so the caller passes the raw, unstripped value.
    match = re.match(r"[ \t\n\v\f\r]*([+-]?)([0-9]+)", value)
    if match is None:
        return False
    digits = match.group(2).lstrip("0")
    if not digits:
        return False
    if len(digits) > 10:
        return False  # out of int range; stoi reads it as 0
    parsed = int(digits)
    if match.group(1) == "-":
        parsed = -parsed
    return -(2 ** 31) <= parsed < 2 ** 31


# One complete MSD tag at a line start, the shape tag_map reads, on
# newline-normalized text. Groups: (name, raw value).
_TAG_RE = re.compile(
    r"(?m)^#([^:;\n]+):((?:\\.|[^;\\\n]|\n(?!#))*);")


def _cache_text_is_damaged(text: str) -> bool:
    """Structural damage evidence in cache text; see CacheFileParse.

    Only the last line-start '#' region is judged, so the check costs
    a tail scan rather than a second whole-file tag pass: if that
    region does not begin a complete tag, the file ends in an
    unterminated tag (a cut inside the name counts, not only inside
    the value), and a file with no line-start '#' has no tags at all.
    """
    if not text.strip():
        return True
    start = text.rfind("\n#")
    if start >= 0:
        tail = text[start + 1:]
    elif text.startswith("#"):
        tail = text
    else:
        return True
    return _TAG_RE.match(tail) is None


def _song_level_has_music(song_text: str, chart_chunks: list[str]):
    """The raw value of the last song-level #HASMUSIC, or None.

    Song-level is where the engine reads it (v1.3.0
    NotesLoaderSSC.cpp): before the first #NOTEDATA, and again after
    a chart's #STEPFILENAME returns the loader to song state. A copy
    inside a chart, before its #STEPFILENAME, is chart data and does
    not count. (The engine also returns to song state after a #NOTES
    tag; caches never contain one, so that case is not modelled.)
    The value is raw and unstripped: _has_music_value unescapes it
    the way the MSD reader does, then applies std::stoi's ASCII
    rules to exactly what the game read.
    """
    value = None
    for match in _TAG_RE.finditer(song_text):
        if match.group(1).upper() == "HASMUSIC":
            value = match.group(2)
    for chunk in chart_chunks:
        if not re.search(r"(?mi)^#HASMUSIC:", chunk):
            continue
        in_song_state = False
        for match in _TAG_RE.finditer(chunk):
            name = match.group(1).upper()
            if name == "STEPFILENAME":
                in_song_state = True
            elif name == "HASMUSIC" and in_song_state:
                value = match.group(2)
    return value


def parse_cache_file_detailed(path: Path, scores: dict,
                              edit_index: dict | None = None,
                              machine_scores: dict | None = None,
                              machine_edit_index: dict | None = None
                              ) -> CacheFileParse:
    """Parse a cache file into rows and load-summary facts.

    skipped_blocks counts chart blocks dropped for missing
    #STEPSTYPE/#DIFFICULTY metadata (issue #18). `edit_index` is the
    once-per-run index edit_fallback_index built from `scores`; a
    caller without one gets a fresh index for this file (issue #203).
    `machine_scores` is the machine Stats.xml index (issue #262):
    when given, each row also carries its machine Best % and Grade;
    when None, the machine fields are blank. A caller that passes it
    should also pass `machine_edit_index`, built the same way from
    `machine_scores`.
    """
    if edit_index is None:
        edit_index = edit_fallback_index(scores)
    if machine_scores is not None and machine_edit_index is None:
        machine_edit_index = edit_fallback_index(machine_scores)
    # Cache text is decoded with replacement characters: legacy-
    # encoded title/artist bytes the game copied in unchanged are
    # healthy, not damage (issue #402), and the readable remainder
    # still parses. read_bytes bypasses text mode's universal-
    # newline translation; restore it so multiline tag values read
    # as they did before.
    text = path.read_bytes().decode("utf-8-sig", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    damaged = _cache_text_is_damaged(text)
    chunks = re.split(r"(?m)^#NOTEDATA:;\s*\r?\n", text)
    song_tags = tag_map(chunks[0])
    has_music = _song_level_has_music(chunks[0], chunks[1:])
    if has_music is not None and not _has_music_value(has_music):
        # The game writes this cache before rejecting the song for
        # having no music, so the file exists for a song the wheel
        # never shows (issue #401). Omit it, but keep the damage fact:
        # a truncated no-music file is both.
        return CacheFileParse([], 0, damaged, no_music=True)
    song_file = song_tags.get("SONGFILENAME", "")
    song_dir = split_path(song_file)
    song_dir = song_dir.rsplit("/", 1)[0] if "/" in song_dir else ""
    pack = song_dir.split("/", 1)[0] if song_dir else ""
    song_bpm_bounds = parse_bpms(song_tags.get("BPMS"))
    song_display_tag = song_tags.get("DISPLAYBPM")
    # The media tags (Proposal 0011, stage 1), read once per song:
    # the chart rows below carry them as hidden keys. A missing tag
    # reads as "", the way a missing Time does.
    song_music = song_tags.get("MUSIC", "")
    song_banner = song_tags.get("BANNER", "")
    song_background = song_tags.get("BACKGROUND", "")
    song_jacket = song_tags.get("JACKET", "")
    song_cdtitle = song_tags.get("CDTITLE", "")
    sample_start_tag = song_tags.get("SAMPLESTART", "")
    sample_length_tag = song_tags.get("SAMPLELENGTH", "")
    song_sample_start = (number(sample_start_tag)
                         if sample_start_tag else "")
    song_sample_length = (number(sample_length_tag)
                          if sample_length_tag else "")
    rows = []
    skipped_blocks = 0
    for chunk in chunks[1:]:
        tags = tag_map(chunk)
        chart_type = tags.get("STEPSTYPE", "")
        difficulty = tags.get("DIFFICULTY", "")
        if not chart_type or not difficulty:
            skipped_blocks += 1
            continue
        chart_bounds = parse_bpms(tags.get("BPMS")) or song_bpm_bounds
        chart_min = chart_bounds[0] if chart_bounds else ""
        chart_max = chart_bounds[1] if chart_bounds else ""
        display_tag = tags.get("DISPLAYBPM") or song_display_tag
        bpm_display = format_bpm_display(display_tag, chart_min, chart_max)
        radar_values = tags.get("RADARVALUES", "").split(",")
        radar = {name: number(value) for name, value in zip(RADAR_FIELDS, radar_values)}
        tech = [number(v, -1) for v in tags.get("TECHCOUNTS", "").split(",")]
        display_name = tags.get("CHARTNAME") or tags.get("DESCRIPTION", "")
        # Stats.xml keys an Edit by its description. #DESCRIPTION is that field;
        # #CHARTNAME is only a fallback for caches where the description landed
        # there instead (older SSC loading), not a replacement for it.
        score_description = tags.get("DESCRIPTION", "").strip() or tags.get("CHARTNAME", "").strip()
        base_key = (song_dir.casefold(), chart_type.casefold(), difficulty.casefold())
        score = _score_for_chart(scores, base_key, difficulty, score_description, edit_index)
        machine_score = {}
        if machine_scores is not None:
            machine_score = _score_for_chart(
                machine_scores, base_key, difficulty, score_description, machine_edit_index)
        row = {
            "Title": song_tags.get("TITLE", path.stem),
            "Subtitle": song_tags.get("SUBTITLE", ""), "Artist": song_tags.get("ARTIST", ""),
            "Pack": pack, "Type": chart_type, "Difficulty": difficulty, "Course path": song_dir,
            "Meter": number(tags.get("METER")),
            "Time": number(song_tags.get("MUSICLENGTH")) if song_tags.get("MUSICLENGTH") else "",
            "BPM": bpm_display, "bpm_min": chart_min, "bpm_max": chart_max,
            "Chart": display_name,
            # The Favorite flag (Proposal 0030) starts blank at parse;
            # the loader re-derives it from favorites.txt at delivery.
            "Favorite": "",
            # The description the score is keyed on (#DESCRIPTION, falling
            # back to #CHARTNAME): the merge reads it back, so a both-tags
            # Edit looks up the same entry the parse did (issue #152).
            "Score description": score_description,
            # The media tags (Proposal 0011, stage 1): hidden row keys,
            # never columns. Music is the chart's effective value — a
            # chart-level #MUSIC override wins, else the song's; only
            # #MUSIC has a chart-level override, so the other six ride
            # the song's tags. SongMusic is the song's own #MUSIC,
            # carried on every chart row (issue #193): the media record
            # reads it instead of inferring the song's file from the
            # charts, which could not tell a shared override from the
            # song's own music.
            "Music": tags.get("MUSIC") or song_music,
            "SongMusic": song_music,
            "Banner": song_banner,
            "Background": song_background,
            "Jacket": song_jacket,
            "CDTitle": song_cdtitle,
            "SampleStart": song_sample_start,
            "SampleLength": song_sample_length,
            # ITGmania formats #PEAKNPS as player-separated sections (P1|P2); take player 1.
            "Peak NPS": number(tags.get("PEAKNPS", "").split("|")[0]) if tags.get("PEAKNPS") else "",
            "Taps/Holds": radar.get("TapsAndHolds", ""), "Jumps": radar.get("Jumps", ""),
            "Holds": radar.get("Holds", ""), "Rolls": radar.get("Rolls", ""),
            "Mines": radar.get("Mines", ""), "Hands": radar.get("Hands", ""),
            "Lifts": radar.get("Lifts", ""),
            **{name: tech[i] if i < len(tech) and tech[i] >= 0 else ""
               for i, name in enumerate(TECH_FIELDS)},
        }
        _apply_score_fields(row, score)
        _apply_machine_score_fields(row, machine_score)
        rows.append(row)
    return CacheFileParse(rows, skipped_blocks, damaged)


def parse_cache_file(path: Path, scores: dict,
                     edit_index: dict | None = None,
                     machine_scores: dict | None = None,
                     machine_edit_index: dict | None = None
                     ) -> tuple[list[dict], int]:
    """Parse a cache file into (rows, skipped_blocks).

    The long-standing two-value form for callers that do not report
    the load summary; parse_cache_file_detailed carries the damaged
    and no-music facts as well.
    """
    result = parse_cache_file_detailed(
        path, scores, edit_index, machine_scores, machine_edit_index)
    return result.rows, result.skipped_blocks


# The process-pool parse (proposal 0020, §4.1): the scores travel once
# per worker, through the pool initializer, into these module globals.
# They are worker-process-only — the parent never reads them — and are
# set exactly once per worker, before any task runs. The machine scores
# travel the same way (issue #262).
_worker_scores = None
_worker_edit_index = None
_worker_machine_scores = None
_worker_machine_edit_index = None


def _init_pool_worker(scores, machine_scores=None):
    """Pool initializer (proposal 0020, D2): hand one worker its scores.

    Runs once per worker process when the pool starts, so the scores
    dict is pickled once per worker instead of once per file. The Edit
    fallback index is built here too, once per worker, for the same
    reason it is built once per scan on the parent. The machine scores
    (issue #262) travel the same way; None means no machine scores,
    and the parse blanks the machine fields.
    """
    global _worker_scores, _worker_edit_index
    global _worker_machine_scores, _worker_machine_edit_index
    _worker_scores = scores
    _worker_edit_index = edit_fallback_index(scores)
    _worker_machine_scores = machine_scores
    _worker_machine_edit_index = (
        edit_fallback_index(machine_scores)
        if machine_scores is not None else None)


class PoolParseError(Exception):
    """A cache file failed to parse inside a pool worker.

    Module-level so it pickles: a worker raises it, the pool carries
    it back to the parent, and the parent counts that one file as
    skipped. Any other exception from a future is an infrastructure
    failure, not evidence the file is bad, and the parent retries
    those files serially instead (proposal 0020, D6, Revision 1).
    """


def parse_cache_file_task(index, path):
    """Parse one cache file in a pool worker (proposal 0020, §4.1).

    Takes the file's position in the scanned list and its path as a
    string (cheap and unambiguous across processes) and returns
    (index, rows, skipped_blocks, damaged, no_music). The index is
    what the parent sorts on, so results can arrive in any order
    (proposal 0020, D3). A malformed file raises PoolParseError,
    which the parent counts as a skipped file; any other failure is
    an infrastructure failure and must not be mistaken for one
    (Revision 1). Module-level because only module-level functions
    cross the spawn boundary.
    """
    if _worker_scores is None:
        raise RuntimeError("pool worker was not initialised with scores")
    try:
        result = parse_cache_file_detailed(
            Path(path), _worker_scores, _worker_edit_index,
            _worker_machine_scores, _worker_machine_edit_index)
    except Exception as exc:
        # A parse failure is a fact about this file; wrap it so the
        # parent can tell it apart from a future that failed for an
        # infrastructure reason (proposal 0020, D6, Revision 1).
        raise PoolParseError(str(path)) from exc
    return (index, result.rows, result.skipped_blocks,
            result.damaged, result.no_music)


# The media fields whose image extensions stage 1 counts (Proposal
# 0011): the Pillow call is made with these numbers.
MEDIA_IMAGE_FIELDS = ("Banner", "Background", "Jacket")


def image_extension_counts(rows: list[dict]) -> dict[str, dict[str, int]]:
    """Count image-file extensions per media field, one count per song.

    Each song contributes once (its first row by "Course path"), so a
    16-chart song does not count sixteen times. The extension is the
    lowercased suffix of the row's value, or "" where the song has no
    file for that field; a non-string value (a hand-edited snapshot)
    counts as "".
    """
    counts = {field: {} for field in MEDIA_IMAGE_FIELDS}
    seen = set()
    for row in rows:
        song = row.get("Course path", "")
        if song in seen:
            continue
        seen.add(song)
        for field in MEDIA_IMAGE_FIELDS:
            value = row.get(field)
            suffix = (Path(value).suffix.casefold()
                      if isinstance(value, str) else "")
            counts[field][suffix] = counts[field].get(suffix, 0) + 1
    return counts


def looks_like_song_tree(cache: Path) -> bool:
    """Return whether the selected folder resembles Songs/Pack/Song/*.sm|*.ssc."""
    for pack in cache.iterdir():
        if not pack.is_dir():
            continue
        for song in pack.iterdir():
            if song.is_dir() and any(
                chart.is_file() and chart.suffix.casefold() in {".sm", ".ssc"}
                for chart in song.iterdir()
            ):
                return True
    return False


def cache_dir_candidates() -> list[Path]:
    """Usual ITGmania song-cache locations for this platform, best first.

    The cache lives under the engine's user-data root, which differs per
    platform (ITGmania v1.3.0, ArchHooks::MountUserFilesystems): Windows
    %APPDATA%\\ITGmania, macOS ~/Library/Application Support/ITGmania,
    Linux ~/.itgmania. The Windows entry is the default this app has
    always used.
    """
    # sys.platform (not os.name): pathlib dispatches on os.name, so keying
    # the Windows branch on it would make the branch untestable.
    if sys.platform == "win32":
        root = Path(os.getenv("APPDATA", str(Path.home() / "AppData" / "Roaming"))) / "ITGmania"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support" / "ITGmania"
    else:
        root = Path.home() / ".itgmania"
    return [root / "Cache" / "Songs"]


def first_existing_directory(candidates) -> Path | None:
    """First candidate that is actually a directory, else None."""
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return None


def invalid_paths_note(cache, stats):
    """The note naming whichever of the two paths cannot be used."""
    cache_ok, stats_ok = cache.is_dir(), stats.is_file()
    if cache_ok and stats_ok:
        return ""
    if not cache_ok and not stats_ok:
        return "The cache folder and Stats.xml were not found. Choose new paths."
    if not cache_ok:
        return "The cache folder was not found. Choose a new Cache / Songs folder."
    return "The Stats.xml file was not found. Choose a new Player Stats.xml."


def _normalized_source_path(path):
    """Normalize a source path for comparison (case, spelling, and ~)."""
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path))))


__all__ = [
    "CacheFileParse",
    "PlaylistRecord",
    "PoolParseError",
    "any_scores_match",
    "apply_favorite_flags",
    "cache_dir_candidates",
    "discover_profiles",
    "first_existing_directory",
    "invalid_paths_note",
    "looks_like_song_tree",
    "machine_stats_index",
    "machine_stats_path",
    "merge_machine_scores",
    "merge_scores",
    "parse_cache_file",
    "parse_cache_file_detailed",
    "parse_cache_file_task",
    "parse_playlist_text",
    "profile_display_for",
    "profile_display_values",
    "profile_stats_path",
    "rows_hold_player_scores",
    "stats_index",
]
