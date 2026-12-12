"""The filter state store: which rows pass, and telling the table when
something changed.

LibraryFilter (proposal 0009 Step 5; pick sets from proposal 0032) is
a state store with a controller's wiring. It holds the rows it
filters — it is the single holder of the rows inside the UI, so the
table and the Course Builder read them through here and there is no
second copy to keep in step — and it holds the four dropdown pick
sets (packs, types, difficulties, playlists; empty means
unfiltered) plus the search, scored and favorites variables shared
with the app. Playlist membership lives here too (Proposal 0034):
the ordered playlist records the loader reads, handed over as data
through set_playlists (this module and library_sources are the
same layer, so the parser is not imported), with membership sets
derived from them; no row carries playlist state. It
decides which rows pass (filter_rows), and it tells its subscribers
when something changed (the app's refresh_on_filter_change), so the
table refreshes: a pick, scored or favorites change refreshes at
once, a search keystroke refreshes after a short pause (the
debounce), and a batch of changes refreshes once when the batch ends.

It does not touch the Treeview, the stores, or the status line. It
holds the search entry only for the small jobs that need a widget:
focusing and clearing the search box and moving the cursor after a
chart-filter change. The dropdown controls are the shell's; they read
the pick sets and write them through set_picks. It imports no
Tkinter and works on the widgets it is handed, so a Tk-free stand-in
can drive it in tests.
"""

from __future__ import annotations

import collections
import contextlib

from itgmania_library.library_constants import DIFFICULTY_ORDER
from itgmania_library.library_format import difficulty_sort_key
from itgmania_library.library_search import (
    CHART_FILTER_FIELDS,
    find_unreadable_directives,
    match_chart_query,
    parse_search_query,
)

SEARCH_DEBOUNCE_MS = 200


def difficulty_key(name) -> str:
    """The comparison key for a difficulty name: stripped and casefolded
    (issue #172), so "Hard", "hard" and "Hard " are one pick."""
    return str(name or "").strip().casefold()


def checked_picks(picks, name: str) -> frozenset:
    """A pick set as a frozenset, refusing a bare string.

    A leftover string where a set belongs would otherwise become a set
    of letters (or match by substring in a membership test), so it
    raises TypeError instead (proposal 0032).
    """
    if isinstance(picks, str):
        raise TypeError(f"{name} picks must be a set of names, not a string")
    checked = frozenset(picks)
    for pick in checked:
        if not isinstance(pick, str):
            raise TypeError(f"{name} picks must be strings, not {pick!r}")
    return checked


def compute_choices(rows):
    """The three dropdown choice lists for the loaded rows (pure).

    Returns (packs, types, difficulties), without the "All …" labels.
    Pack and Type are exact values, casefold-sorted with the raw
    string as tiebreak. Difficulty choices collapse by
    stripped-casefold key — one entry per key, since "Hard", "hard"
    and "Hard " already filter identically — with one canonical
    display spelling: the DIFFICULTY_ORDER name when it matches, else
    the most common raw spelling, ties by casefold (then raw, so the
    choice is deterministic).
    """
    packs = sorted(
        {str(row["Pack"]) for row in rows if row.get("Pack")},
        key=lambda value: (value.casefold(), value))
    types = sorted(
        {str(row["Type"]) for row in rows if row.get("Type")},
        key=lambda value: (value.casefold(), value))
    spellings: dict[str, collections.Counter] = {}
    for row in rows:
        if row.get("Difficulty"):
            raw = str(row["Difficulty"])
            spellings.setdefault(difficulty_key(raw), collections.Counter())[raw] += 1
    known = {name.casefold(): name for name in DIFFICULTY_ORDER}
    difficulties = []
    for key, counter in spellings.items():
        if key in known:
            difficulties.append(known[key])
        else:
            difficulties.append(sorted(
                counter.items(),
                key=lambda item: (-item[1], item[0].casefold(), item[0]))[0][0])
    difficulties.sort(key=lambda value: (difficulty_sort_key(value), value))
    return packs, types, difficulties


def read_saved_picks(value, all_label: str) -> frozenset:
    """A saved filter setting as a pick set (proposal 0032).

    The current shape is a list of strings: non-empty string items
    are kept, others dropped, duplicates collapse, the "All …" label
    is dropped (other items kept), and a whitespace-only item is
    kept (it prunes at load). A legacy single string is a one-element
    set, except the "All …" label and the empty string, which mean
    empty. A wholly non-list, non-string value means empty, so a
    hand-edited or older settings file cannot break startup.
    """
    if isinstance(value, str):
        if not value or value == all_label:
            return frozenset()
        return frozenset({value})
    if isinstance(value, list):
        return frozenset(
            item for item in value
            if isinstance(item, str) and item and item != all_label)
    return frozenset()


def picks_for_settings(picks, difficulty: bool = False) -> list:
    """A pick set as the list written to settings, deterministically
    sorted by the choices' own keys (casefold for Pack/Type,
    difficulty_sort_key for Difficulty, each with the raw string as
    tiebreak), so a save before the library loads writes the picks
    back unchanged and the file does not reshuffle between runs."""
    picks = checked_picks(picks, "difficulty" if difficulty else "filter")
    if difficulty:
        return sorted(picks, key=lambda v: (difficulty_sort_key(v), v))
    return sorted(picks, key=lambda v: (v.casefold(), v))


class LibraryFilter:
    """Decide which rows pass, and tell the table when something changed.

    search_var, scored_var, favorites_var: the variables shared with
        the app; the filter reads them and installs their traces.
    pack_picks, type_picks, difficulty_picks: the initial pick sets
        (from settings); empty means unfiltered. The filter owns
        them from here: controls read them through the accessors and
        write them through set_picks.
    search_entry: the search box widget, for focus, clear, and the
        cursor nudge after a chart-filter change.
    root: for after() scheduling of the search debounce.
    playlist_picks: the initial playlist pick set (from settings,
        Proposal 0034), keyword-only with an empty default so the
        existing positional call sites keep working; the shell
        passes the saved picks explicitly.

    The filter holds the rows it filters (set via set_rows(rows))
    and the playlist records (set via set_playlists(records)). It
    exposes set_rows(rows), library_rows(), rows_replaced(),
    pack_picks()/type_picks()/difficulty_picks()/playlist_picks(),
    set_picks(...), set_playlists(records), playlist_names(),
    playlist_records(name), playlist_membership(course_path, pack),
    prune_picks(choices), filter_rows(ignore_metric=None),
    search_hint(), playlist_hint(), batch(), apply_chart_filter,
    focus_search, clear_search, and subscribe(callback) — the
    callback is invoked when something changed, so the table
    refreshes.
    """

    def __init__(self, search_var, scored_var, favorites_var,
                 pack_picks, type_picks, difficulty_picks,
                 search_entry, root, *, playlist_picks=frozenset()):
        self.search_var = search_var
        self.scored_var = scored_var
        self.favorites_var = favorites_var
        self._pack_picks = checked_picks(pack_picks, "pack")
        self._type_picks = checked_picks(type_picks, "type")
        self._difficulty_picks = checked_picks(difficulty_picks, "difficulty")
        self._playlist_picks = checked_picks(playlist_picks, "playlist")
        self.search_entry = search_entry
        self.root = root
        # The playlist records by name (Proposal 0034): ordered
        # records, or None for a playlist file that could not be
        # read. The derived membership sets beside them: casefolded
        # explicit song keys and exact-case wildcard packs, per
        # playlist. Both are replaced wholesale by set_playlists,
        # which never notifies by itself.
        self._playlists: dict = {}
        self._playlist_songs: dict = {}
        self._playlist_wildcards: dict = {}
        # The loaded library's song keys and pack names, derived in
        # set_rows for playlist_hint's unresolved count.
        self._loaded_song_keys = frozenset()
        self._loaded_packs = frozenset()
        # The rows the filter filters, and the table refresh it notifies.
        self._rows: list[dict] = []
        self._subscribers = []
        self._batch_depth = 0
        # Whether set_rows replaced the rows since the last
        # notification (Proposal 0022): the table's subscribed refresh
        # reads it to tell a load (replaced rows, rebuild every tuple)
        # from a filter edit (visibility only, rebuild none).
        self._rows_replaced = False
        self._search_refresh_after_id = None
        # The variable traces: a scored or favorites pick refreshes at
        # once, a search keystroke refreshes after a short pause.
        # Pick-set changes refresh through set_picks instead.
        self.search_var.trace_add("write", lambda *_: self._schedule_search_refresh())
        for var in (self.scored_var, self.favorites_var):
            var.trace_add("write", lambda *_: self._refresh_unless_batching())

    def pack_picks(self) -> frozenset:
        """The picked packs; empty means unfiltered."""
        return self._pack_picks

    def type_picks(self) -> frozenset:
        """The picked chart types; empty means unfiltered."""
        return self._type_picks

    def difficulty_picks(self) -> frozenset:
        """The picked difficulties; empty means unfiltered."""
        return self._difficulty_picks

    def playlist_picks(self) -> frozenset:
        """The picked playlists; empty means unfiltered."""
        return self._playlist_picks

    def set_playlists(self, records):
        """Replace the playlist records and derive membership sets.

        records maps each playlist name to its ordered records —
        objects with kind ("section", "song" or "wildcard"), raw
        and derived attributes, as parse_playlist_text produces —
        or to None when the playlist file could not be read
        (Proposal 0034). The mapping is copied, so the loader's
        dict can be replaced without aliasing. Never notifies by
        itself: the shell's delivery step decides when the draw
        happens, so a Sync/switch can update records, choices and
        picks silently and let the preserving refresh draw once.
        """
        self._playlists = {
            name: (None if playlist is None else tuple(playlist))
            for name, playlist in records.items()}
        self._playlist_songs = {}
        self._playlist_wildcards = {}
        for name, playlist in self._playlists.items():
            if playlist is None:
                continue
            self._playlist_songs[name] = frozenset(
                record.derived for record in playlist
                if record.kind == "song")
            self._playlist_wildcards[name] = frozenset(
                record.derived for record in playlist
                if record.kind == "wildcard")

    def playlist_names(self) -> list:
        """The loaded profile's playlist names, in sorted order —
        the same order the loader derives and the dropdown lists."""
        return sorted(self._playlists)

    def playlist_records(self, name):
        """A playlist's ordered records, for theme 4's queue builder.

        Empty for an absent name; None for a playlist whose file
        could not be read, so unreadable is never mistaken for
        empty. The records keep file order, sections, duplicates
        and Pack/* positions, so a wildcard can be expanded where
        it sits without reaching into private filter state.
        """
        return self._playlists.get(name, ())

    def playlist_membership(self, course_path, pack) -> list:
        """The playlists containing a song, in name order.

        For the song page (Proposal 0034): a playlist contains the
        song when an explicit entry's casefolded key matches the
        song's Course path casefolded, or a Pack/* record's
        exact-case pack matches the song's pack. Unreadable
        playlists contain nothing here; playlist_hint reports
        them when picked. A non-text course path matches no
        explicit entry, as with the Favorite flag.
        """
        song_key = (course_path.casefold()
                    if isinstance(course_path, str) else None)
        names = []
        for name in sorted(self._playlists):
            if song_key is not None and song_key in (
                    self._playlist_songs.get(name, ())):
                names.append(name)
            elif pack in self._playlist_wildcards.get(name, ()):
                names.append(name)
        return names

    def set_picks(self, pack=None, type=None, difficulty=None,
                  playlist=None):
        """Replace pick sets; None means unchanged, empty means clear.

        Never a truthiness test: frozenset() clears a set that None
        would leave alone. A str argument raises TypeError. Refreshes
        through the refresh-unless-batching path, and does not notify
        when nothing changed. Difficulty callers pass canonical names
        (the choice spelling), as the control and chart click do;
        membership compares by key, but the stored spelling is what
        settings write until a load prune canonicalises it.
        """
        updates = {}
        if pack is not None:
            updates["_pack_picks"] = checked_picks(pack, "pack")
        if type is not None:
            updates["_type_picks"] = checked_picks(type, "type")
        if difficulty is not None:
            updates["_difficulty_picks"] = checked_picks(
                difficulty, "difficulty")
        if playlist is not None:
            updates["_playlist_picks"] = checked_picks(
                playlist, "playlist")
        changed = False
        for attribute, picks in updates.items():
            if getattr(self, attribute) != picks:
                setattr(self, attribute, picks)
                changed = True
        if changed:
            self._refresh_unless_batching()

    def set_rows(self, rows):
        """Hold the rows the filter filters, and refresh the table.

        The refresh goes through _refresh_unless_batching, so a set_rows
        inside batch() is covered by the batch exit's refresh instead of
        refreshing twice; a set_rows on its own refreshes at once, so a
        forgotten call cannot leave the table silently empty.
        """
        self._rows = rows
        self._loaded_song_keys = frozenset(
            row["Course path"].casefold() for row in rows
            if isinstance(row.get("Course path"), str))
        self._loaded_packs = frozenset(
            row["Pack"] for row in rows
            if isinstance(row.get("Pack"), str))
        self._rows_replaced = True
        self._refresh_unless_batching()

    def rows_replaced(self):
        """Whether set_rows replaced the rows since the last notification.

        The table's subscribed refresh reads this (Proposal 0022): a
        load replaces the rows, and its fresh dicts may carry new values
        for unchanged keys, so the table rebuilds every tuple; a filter
        edit leaves the rows alone, so the table rebuilds none.
        """
        return self._rows_replaced

    def library_rows(self):
        """Every chart row in the loaded library.

        The filter is the single holder of the rows inside the UI
        (option C, PR #168 review): the table and the Course Builder
        read them through here, so there is no second copy to keep
        in step.
        """
        return self._rows

    def prune_picks(self, choices, *, notify=True):
        """Prune each pick set to the choices still present after a load.

        choices is the four choice lists: compute_choices(rows)
        plus the loaded profile's playlist names, as
        (*compute_choices(rows), playlist_names) (Proposal 0034).
        A set pruned to empty is unfiltered — the multi-select form
        of the old "All …" fallback. Difficulty picks are
        canonicalised to the choice spelling for their key;
        playlist picks prune to the profile's names exactly, so a
        same-named playlist in a new profile keeps its pick and a
        missing one drops. Called inside batch() by the app's
        on_library_changed on a load, so the table refreshes
        exactly once for the whole load; outside a batch a change
        refreshes at once. The Sync/switch delivery passes
        notify=False: it must update picks without notifying —
        batch()'s exit refresh would destroy the selection the
        preserving refresh is about to keep (Proposal 0034) — and
        its own refresh draws once afterwards. A prune does not
        save by itself, so stale picks stay on disk until a real
        save, as pinned before proposal 0032.
        """
        packs, types, difficulties, playlists = choices
        canonical = {difficulty_key(name): name for name in difficulties}
        pruned = {
            "_pack_picks": frozenset(
                pick for pick in self._pack_picks if pick in set(packs)),
            "_type_picks": frozenset(
                pick for pick in self._type_picks if pick in set(types)),
            "_difficulty_picks": frozenset(
                canonical[difficulty_key(pick)]
                for pick in self._difficulty_picks
                if difficulty_key(pick) in canonical),
            "_playlist_picks": frozenset(
                pick for pick in self._playlist_picks
                if pick in set(playlists)),
        }
        changed = False
        for attribute, picks in pruned.items():
            if getattr(self, attribute) != picks:
                setattr(self, attribute, picks)
                changed = True
        if changed and notify:
            self._refresh_unless_batching()

    def subscribe(self, callback):
        """Register a callback invoked when something changed (the table refresh).

        A callback that raises does not stop the others: _notify runs every
        subscriber, then re-raises the first failure (issue #199).
        """
        self._subscribers.append(callback)

    def _notify(self):
        # Issue #199: a raising subscriber used to skip the rest and
        # propagate at once. Notify everyone first, then report the
        # first failure by re-raising it — the failure stays loud (it
        # still reaches the caller, the way it does today), but no
        # subscriber is left untold.
        first_failure = None
        for callback in self._subscribers:
            try:
                callback()
            except Exception as failure:
                if first_failure is None:
                    first_failure = failure
        # The flag is read by the callbacks above, so it clears once
        # they have run — even when one raised, so a failure cannot
        # leave every later refresh rebuilding all tuples. A flag stuck
        # set would only cost a slow refresh, never a stale cell.
        self._rows_replaced = False
        if first_failure is not None:
            raise first_failure

    def filter_rows(self, ignore_metric=None):
        """Return the rows that pass every filter.

        The pack, type, difficulty, playlist, scored, favorites and
        search criteria all apply: OR within a pick set, AND across
        them. A playlist pick keeps a row when its casefolded
        Course path is an explicit entry of a picked playlist or
        its exact-case Pack is named by a picked Pack/* record
        (Proposal 0034); a pick naming an absent or unreadable
        playlist contributes nothing, so it matches no rows rather
        than erroring, and pruning removes it on delivery.

        ignore_metric ("Meter", "Difficulty" or "BPM") leaves out
        that chart's own filter, both the search directive and, for
        Difficulty, the whole pick set. The distribution chart uses
        this to keep showing every bar after you click one. A
        playlist is not a chart metric, so no ignore_metric leaves
        the playlist clause out.
        """
        query_text = self.search_var.get().strip()
        criteria = parse_search_query(query_text) if query_text else None
        ignored_field = CHART_FILTER_FIELDS.get(ignore_metric)
        if criteria and ignored_field:
            criteria = {**criteria, "directives": [
                directive for directive in criteria["directives"] if directive[0] != ignored_field]}
        # The difficulty pick folds case and surrounding spaces, the
        # way the distribution chart groups difficulties (issue
        # #172), so a click on a bar shows exactly the rows the bar
        # counts.
        difficulty_keys = (
            frozenset() if ignore_metric == "Difficulty"
            else frozenset(difficulty_key(pick)
                           for pick in self._difficulty_picks))
        # The picked playlists' membership unions, computed once
        # per call, not per row (Proposal 0034).
        playlist_songs = frozenset().union(*(
            self._playlist_songs.get(name, frozenset())
            for name in self._playlist_picks))
        playlist_wildcards = frozenset().union(*(
            self._playlist_wildcards.get(name, frozenset())
            for name in self._playlist_picks))
        rows = []
        for row in self._rows:
            if self._pack_picks and row["Pack"] not in self._pack_picks:
                continue
            if self._type_picks and row["Type"] not in self._type_picks:
                continue
            if difficulty_keys:
                row_key = difficulty_key(row["Difficulty"])
                if row_key not in difficulty_keys:
                    continue
            if self._playlist_picks:
                course_path = row.get("Course path")
                explicit = (isinstance(course_path, str)
                            and bool(course_path)
                            and course_path.casefold() in playlist_songs)
                if not explicit and row.get("Pack") not in (
                        playlist_wildcards):
                    continue
            if self.scored_var.get() and not row["Grade"]:
                continue
            if self.favorites_var.get() and not row.get("Favorite"):
                continue
            if criteria and not match_chart_query(row, criteria):
                continue
            rows.append(row)
        return rows

    def search_hint(self) -> str:
        """Hint naming the first unreadable search directive, or "" when none."""
        unreadable = find_unreadable_directives(self.search_var.get())
        return f"Can't read the value in {unreadable[0]}" if unreadable else ""

    def playlist_hint(self) -> str:
        """The picked playlists' unresolved-entry hint, or "" when none.

        In search_hint's shape (Proposal 0034): the footer appends
        it after a separator, as "3 playlist entries not matched"
        or "1 playlist could not be read" (both, joined by " · ",
        when both apply). Only while playlist picks are active.
        Distinct unresolved targets count once per picked playlist,
        however often they occur: an explicit entry with no such
        Course path in the loaded rows, and a Pack/* record whose
        exact-case pack matches no loaded song — so a wrong-case
        pack/*, a near-wildcard, an entry with surrounding spaces
        and a title or folder-only line all count, without claiming
        the game skips them. A picked playlist whose file could
        not be read reports distinctly instead of folding into
        the count; a pick absent from the records (another
        profile's, awaiting prune) counts as neither.
        """
        if not self._playlist_picks:
            return ""
        unmatched = 0
        unreadable = 0
        for name in self._playlist_picks:
            if name not in self._playlists:
                continue
            records = self._playlists[name]
            if records is None:
                unreadable += 1
                continue
            targets = {(record.kind, record.derived)
                       for record in records
                       if record.kind in ("song", "wildcard")}
            for kind, derived in targets:
                loaded = (self._loaded_song_keys if kind == "song"
                          else self._loaded_packs)
                if derived not in loaded:
                    unmatched += 1
        parts = []
        if unmatched:
            noun = "entry" if unmatched == 1 else "entries"
            parts.append(f"{unmatched:,} playlist {noun} not matched")
        if unreadable:
            noun = "playlist" if unreadable == 1 else "playlists"
            parts.append(f"{unreadable:,} {noun} could not be read")
        return " · ".join(parts)

    @contextlib.contextmanager
    def batch(self):
        """Change several filter values, then refresh the table once.

        Each filter value refreshes the table by itself when it changes (the search box after a
        short delay), so one chart click that sets two of them would rebuild the table and the chart
        several times. Inside this block those automatic refreshes are skipped, and one refresh runs
        when the block ends. The depth is counted, not a flag: a batch
        started inside another refreshes only when the outermost block
        ends, so nested batches refresh once (issue #198).
        """
        self._batch_depth += 1
        try:
            yield
        finally:
            self._batch_depth -= 1
        if self._batch_depth:
            return
        if self._search_refresh_after_id is not None:
            self.root.after_cancel(self._search_refresh_after_id)
            self._search_refresh_after_id = None
        self._notify()

    def apply_chart_filter(self, difficulty=None, query=None,
                           favorites=None, playlists=None):
        """Apply a distribution chart's filter change as one batched update (proposal 0005).

        The distribution panel computes the new values and calls this; a value left
        as None is not written, so the writes are exactly the ones the chart action
        calls for. difficulty and playlists are pick sets
        (frozenset() clears); a str raises TypeError. The favorites
        flag rides along for the panel's Clear button, which names
        Favorites only in its banner (Proposal 0030) and so clears
        it with the chart filters; playlists rides along the same
        way (Proposal 0034), so Clear removes exactly what the
        banner names in one batched refresh. Applying a change ends
        with the search cursor at the end of the box, as a chart
        click or Clear always has; a call with nothing to change
        neither refreshes nor nudges.
        """
        if (difficulty is None and query is None and favorites is None
                and playlists is None):
            return
        # Checked before the batch so a bad value writes nothing.
        if difficulty is not None:
            difficulty = checked_picks(difficulty, "difficulty")
        if playlists is not None:
            playlists = checked_picks(playlists, "playlist")
        with self.batch():
            if difficulty is not None:
                self.set_picks(difficulty=difficulty)
            if playlists is not None:
                self.set_picks(playlist=playlists)
            if query is not None:
                self.search_var.set(query)
            if favorites is not None:
                self.favorites_var.set(favorites)
        self.search_entry.icursor("end")

    def focus_search(self):
        self.search_entry.focus_set()
        self.search_entry.selection_range(0, "end")

    def clear_search(self):
        self.search_var.set("")
        self.search_entry.focus_set()

    def _refresh_unless_batching(self):
        if not self._batch_depth:
            self._notify()

    def _schedule_search_refresh(self):
        """Refresh the table once the user pauses typing in the search box."""
        if self._batch_depth:
            return
        if self._search_refresh_after_id is not None:
            self.root.after_cancel(self._search_refresh_after_id)
        self._search_refresh_after_id = self.root.after(
            SEARCH_DEBOUNCE_MS, self._run_search_refresh)

    def _run_search_refresh(self):
        self._search_refresh_after_id = None
        self._notify()
