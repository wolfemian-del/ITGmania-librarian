import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

from itgmania_library import distribution_panel as dp
from itgmania_library import library_filter as filter_module
from itgmania_library import library_librarian as app
from itgmania_library.library_filter import LibraryFilter
from itgmania_library.library_sources import parse_playlist_text


class _ValueVar:
    """A minimal value-carrying stand-in for a Tk variable: get/set over a
    stored string, so tests can preset a value and observe the result."""

    def __init__(self, value, on_set=None):
        self.value = value
        self.on_set = on_set
        self._traces = []

    def get(self):
        return self.value

    def set(self, value):
        self.value = value
        if self.on_set is not None:
            self.on_set()
        for callback in self._traces:
            callback()

    def trace_add(self, mode, callback):
        """Record a write-trace callback, like tk.Variable.trace_add; set() fires it."""
        self._traces.append(callback)
        return f"trace-{len(self._traces)}"


class _FakeRoot:
    """A root.after stand-in that tracks pending callbacks: after() records
    them, after_cancel() drops them, and fire_pending() runs what is left."""

    def __init__(self):
        self._pending = {}
        self._next_id = 0

    def after(self, ms, callback):
        self._next_id += 1
        self._pending[self._next_id] = callback
        return self._next_id

    def after_cancel(self, after_id):
        self._pending.pop(after_id, None)

    def fire_pending(self):
        pending, self._pending = self._pending, {}
        for callback in pending.values():
            callback()


def make_filter(search="", pack="All packs", type_="All types",
                difficulty="All difficulties", scored=False,
                favorites=False, rows=(), playlist="All playlists",
                playlists=None):
    """A LibraryFilter on _ValueVars, holding the given rows, with a Mock
    table refresh subscribed (so set_rows and var changes notify it).
    playlists maps a name to playlist text (parsed here) or None for
    an unreadable playlist."""
    search_var = _ValueVar(search)
    scored_var = _ValueVar(scored)
    favorites_var = _ValueVar(favorites)
    filt = LibraryFilter(
        search_var, scored_var, favorites_var,
        app.read_saved_picks(pack, "All packs"),
        app.read_saved_picks(type_, "All types"),
        app.read_saved_picks(difficulty, "All difficulties"),
        Mock(), Mock(),
        playlist_picks=app.read_saved_picks(
            playlist, "All playlists"))
    filt.subscribe(Mock())
    if playlists is not None:
        filt.set_playlists({
            name: (None if text is None
                   else parse_playlist_text(text))
            for name, text in playlists.items()})
    filt.set_rows(list(rows))
    return filt


ROWS = [
    {"Title": "Song A", "Pack": "Pack1", "Type": "dance-single",
     "Difficulty": "Hard", "Grade": "AAA", "Favorite": "★", "Meter": 10},
    {"Title": "Song B", "Pack": "Pack2", "Type": "dance-double",
     "Difficulty": "Challenge", "Grade": "", "Favorite": "★", "Meter": 12},
    {"Title": "Song C", "Pack": "Pack1", "Type": "dance-single",
     "Difficulty": "Challenge", "Grade": "AA", "Favorite": "", "Meter": 11},
]


class FilterVariableWiringTests(unittest.TestCase):
    """filter_rows reads the pick sets and the shared variables: each
    narrows the rows it returns (proposal 0032)."""

    @staticmethod
    def titles(rows):
        return [row["Title"] for row in rows]

    def test_unfiltered_return_every_row(self):
        filt = make_filter(rows=ROWS)
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song A", "Song B", "Song C"])

    def test_pack_picks_narrow_the_rows(self):
        filt = make_filter(rows=ROWS)
        filt.set_picks(pack=frozenset({"Pack1"}))
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song A", "Song C"])

    def test_type_picks_narrow_the_rows(self):
        filt = make_filter(rows=ROWS)
        filt.set_picks(type=frozenset({"dance-double"}))
        self.assertEqual(self.titles(filt.filter_rows()), ["Song B"])

    def test_difficulty_picks_narrow_the_rows(self):
        filt = make_filter(rows=ROWS)
        filt.set_picks(difficulty=frozenset({"Challenge"}))
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song B", "Song C"])

    def test_scored_variable_keeps_only_scored_rows(self):
        filt = make_filter(rows=ROWS)
        filt.scored_var.set(True)
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song A", "Song C"])

    def test_favorites_variable_keeps_only_favorite_rows(self):
        # Proposal 0030: the predicate reads the stored Favorite flag.
        filt = make_filter(rows=ROWS)
        filt.favorites_var.set(True)
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song A", "Song B"])

    def test_search_text_narrows_the_rows(self):
        filt = make_filter(rows=ROWS)
        filt.search_var.set("song b")
        self.assertEqual(self.titles(filt.filter_rows()), ["Song B"])


class FilterWiringGuardTests(unittest.TestCase):
    """The wiring guard (proposal 0009 §6, pick sets from 0032): the
    filter's shared variables are the app's variables, set_rows
    refreshes, the traces, the debounce, and the panel's
    apply_chart_filter all land on the filter, and a batched change
    refreshes exactly once."""

    @staticmethod
    def make_app_and_filter(root=None):
        """A bare app wired the way _build wires it: shared variables,
        filter-bar controls, and the filter owning the picks."""
        instance = object.__new__(app.LibraryApp)
        instance.search_var = _ValueVar("")
        instance.scored_var = _ValueVar(False)
        instance.favorites_var = _ValueVar(False)
        instance.search_entry = Mock()
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance.playlist_filter = Mock()
        instance.root = root if root is not None else Mock()
        instance.refresh_table = Mock()
        instance._filter = LibraryFilter(
            instance.search_var, instance.scored_var,
            instance.favorites_var,
            frozenset(), frozenset(), frozenset(),
            instance.search_entry, instance.root)
        instance._filter_choices = ([], [], [], [])
        instance._filter.subscribe(instance._sync_filter_controls)
        instance._filter.subscribe(instance.refresh_table)
        return instance

    def test_the_filters_variables_are_the_apps_variables(self):
        instance = self.make_app_and_filter()
        filt = instance._filter
        self.assertIs(filt.search_var, instance.search_var)
        self.assertIs(filt.scored_var, instance.scored_var)
        self.assertIs(filt.favorites_var, instance.favorites_var)
        # The pick sets start empty (proposal 0032).
        self.assertEqual(filt.pack_picks(), frozenset())
        self.assertEqual(filt.type_picks(), frozenset())
        self.assertEqual(filt.difficulty_picks(), frozenset())
        self.assertEqual(filt.playlist_picks(), frozenset())
        # The subscription shows a pick change in the controls,
        # silently: no save, no write back into the filter.
        filt.set_picks(pack=frozenset({"Pack1"}))
        instance.pack_filter.set_selected.assert_called_with(
            frozenset({"Pack1"}))
        instance.pack_filter.set_choices.assert_called_with([])

    def test_set_rows_refreshes_and_the_rows_are_the_ones_shown(self):
        instance = self.make_app_and_filter()
        filt = instance._filter
        # Before any set_rows the filter holds nothing: a forgotten call
        # leaves the table silently empty, which is what this guard is for.
        self.assertEqual(filt.filter_rows(), [])
        filt.set_rows(list(ROWS))
        instance.refresh_table.assert_called_once_with()
        self.assertEqual(filt.filter_rows(), list(ROWS))

    def test_set_rows_marks_the_rows_replaced_for_the_notification(self):
        # Proposal 0022: the table's subscribed refresh reads the flag
        # to tell a load from a filter edit.
        instance = self.make_app_and_filter()
        filt = instance._filter
        seen = []
        filt.subscribe(lambda: seen.append(filt.rows_replaced()))
        filt.set_rows(list(ROWS))
        self.assertEqual(seen, [True])
        self.assertFalse(filt.rows_replaced())

    def test_a_filter_edit_leaves_the_rows_replaced_flag_clear(self):
        instance = self.make_app_and_filter()
        filt = instance._filter
        filt.set_rows(list(ROWS))
        seen = []
        filt.subscribe(lambda: seen.append(filt.rows_replaced()))
        instance._filter.set_picks(pack=frozenset({"Pack1"}))
        self.assertEqual(seen, [False])

    def test_set_rows_inside_a_batch_keeps_the_flag_until_the_batch_ends(self):
        # The load path: set_rows inside batch(), so the flag is still
        # set when the batch exit notifies.
        instance = self.make_app_and_filter()
        filt = instance._filter
        seen = []
        filt.subscribe(lambda: seen.append(filt.rows_replaced()))
        with filt.batch():
            filt.set_rows(list(ROWS))
            self.assertTrue(filt.rows_replaced())
            self.assertEqual(seen, [])
        self.assertEqual(seen, [True])
        self.assertFalse(filt.rows_replaced())

    def test_a_raising_subscriber_still_clears_the_rows_replaced_flag(self):
        instance = self.make_app_and_filter()
        filt = instance._filter

        def failing():
            raise RuntimeError("boom")

        filt.subscribe(failing)
        with self.assertRaises(RuntimeError):
            filt.set_rows(list(ROWS))
        self.assertFalse(filt.rows_replaced())

    def test_a_dropdown_pick_refreshes_through_the_filter(self):
        instance = self.make_app_and_filter()
        instance._filter.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        instance._filter.set_picks(pack=frozenset({"Pack1"}))
        instance.refresh_table.assert_called_once_with()

    def test_a_favorites_pick_refreshes_at_once(self):
        instance = self.make_app_and_filter()
        instance._filter.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        instance.favorites_var.set(True)
        instance.refresh_table.assert_called_once_with()

    def test_a_search_keystroke_schedules_the_debounce_on_the_filter(self):
        instance = self.make_app_and_filter()
        filt = instance._filter
        instance.search_var.set("song")
        # The trace lands on the filter: it schedules the debounce on
        # the filter's root, for the filter's own refresh.
        instance.root.after.assert_called_once_with(
            filter_module.SEARCH_DEBOUNCE_MS, filt._run_search_refresh)
        instance.refresh_table.assert_not_called()
        filt._run_search_refresh()
        instance.refresh_table.assert_called_once_with()

    def test_the_panels_apply_chart_filter_is_the_filters(self):
        instance = self.make_app_and_filter()
        filt = instance._filter
        panel = dp.DistributionPanel(
            button_factory=Mock(),
            get_search_text=instance.search_var.get,
            get_difficulty=filt.difficulty_picks,
            get_favorites_only=instance.favorites_var.get,
            get_playlist_picks=filt.playlist_picks,
            show_distribution_panel=Mock(get=Mock(return_value=False)),
            distribution_metric=Mock(get=Mock(return_value="Meter")),
            filter_rows=filt.filter_rows,
            apply_chart_filter=filt.apply_chart_filter,
            save_settings=Mock(), dpi_scale=1.0)
        # The panel holds the filter's own methods (bound-method equality
        # compares __func__ and __self__, so this is an identity check).
        self.assertEqual(panel._filter_rows, filt.filter_rows)
        self.assertEqual(panel._apply_chart_filter, filt.apply_chart_filter)
        # The filter getters read live values (proposal 0031): the
        # search/favorites variables' own .get methods, and the
        # filter's difficulty pick-set accessor (proposal 0032).
        self.assertEqual(panel._get_search_text, instance.search_var.get)
        self.assertEqual(panel._get_difficulty, filt.difficulty_picks)
        self.assertEqual(panel._get_favorites_only,
                         instance.favorites_var.get)
        self.assertEqual(panel._get_playlist_picks,
                         filt.playlist_picks)
        # A chart click through the panel lands on the filter: the
        # difficulty is set, the control shows it, and the table refreshes exactly once.
        filt.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        panel._apply_chart_filter(difficulty=frozenset({"Hard"}))
        instance.diff_filter.set_selected.assert_called_with(
            frozenset({"Hard"}))
        instance.refresh_table.assert_called_once_with()

    def test_apply_chart_filter_can_clear_favorites_in_the_same_batch(self):
        # The distribution banner's Clear (Proposal 0030) clears
        # Favorites only through the same batched update.
        instance = self.make_app_and_filter()
        filt = instance._filter
        filt.set_rows(list(ROWS))
        instance.favorites_var.set(True)
        instance.refresh_table.reset_mock()
        filt.apply_chart_filter(favorites=False)
        self.assertFalse(instance.favorites_var.get())
        instance.refresh_table.assert_called_once_with()

    def test_a_batched_change_refreshes_exactly_once(self):
        instance = self.make_app_and_filter()
        instance._filter.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        with instance._filter.batch():
            instance._filter.set_picks(pack=frozenset({"Pack1"}))
            instance._filter.set_picks(type=frozenset({"dance-single"}))
            instance._filter.set_picks(difficulty=frozenset({"Hard"}))
        instance.refresh_table.assert_called_once_with()

    def test_a_nested_batch_refreshes_exactly_once_at_the_outer_exit(self):
        # Issue #198: the old on/off flag refreshed when the inner block
        # ended; the depth count refreshes only when the outermost ends.
        instance = self.make_app_and_filter()
        instance._filter.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        with instance._filter.batch():
            instance._filter.set_picks(pack=frozenset({"Pack1"}))
            with instance._filter.batch():
                instance._filter.set_picks(type=frozenset({"dance-single"}))
            # The inner block ended: still no refresh.
            instance.refresh_table.assert_not_called()
            instance._filter.set_picks(difficulty=frozenset({"Hard"}))
        instance.refresh_table.assert_called_once_with()

    def test_a_pending_search_debounce_is_cancelled_by_the_outer_batch_exit_not_the_inner(self):
        # Issue #198: the inner exit must not cancel the pending debounce
        # (the outer exit does), or the old callback could fire a second
        # refresh after the batch's own.
        root = _FakeRoot()
        instance = self.make_app_and_filter(root=root)
        filt = instance._filter
        filt.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        # A search keystroke arms the debounce; nothing refreshes yet.
        instance.search_var.set("song")
        self.assertEqual(len(root._pending), 1)
        with filt.batch():
            with filt.batch():
                instance._filter.set_picks(pack=frozenset({"Pack1"}))
            # The inner block ended: the debounce is still pending.
            self.assertEqual(len(root._pending), 1)
            instance.refresh_table.assert_not_called()
        # The outer block ended: the debounce is cancelled, one refresh.
        self.assertEqual(len(root._pending), 0)
        instance.refresh_table.assert_called_once_with()
        # The old callback is gone: firing what is left refreshes nothing.
        root.fire_pending()
        instance.refresh_table.assert_called_once_with()

    def test_a_batch_body_that_raises_leaves_the_depth_at_zero(self):
        # The counter is decremented in a finally, so a raising body does
        # not leave the filter thinking it is still batching.
        instance = self.make_app_and_filter()
        filt = instance._filter
        filt.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        with self.assertRaises(RuntimeError):
            with filt.batch():
                raise RuntimeError("boom")
        instance._filter.set_picks(pack=frozenset({"Pack1"}))
        instance.refresh_table.assert_called_once_with()

    def test_a_pending_search_debounce_is_cancelled_by_a_batch(self):
        """ChatGPT-6, PR #167 review: a search debounce pending when a
        batch runs must be cancelled by the batch exit, so the old
        callback cannot fire a second refresh."""
        root = _FakeRoot()
        instance = self.make_app_and_filter(root=root)
        filt = instance._filter
        filt.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        # A search keystroke arms the debounce; nothing refreshes yet.
        instance.search_var.set("song")
        self.assertEqual(len(root._pending), 1)
        instance.refresh_table.assert_not_called()
        # A batched change cancels the pending debounce and refreshes once.
        with filt.batch():
            instance._filter.set_picks(pack=frozenset({"Pack1"}))
        instance.refresh_table.assert_called_once_with()
        # The old callback is gone: firing what is left refreshes nothing.
        root.fire_pending()
        instance.refresh_table.assert_called_once_with()


class SubscriberFailureTests(unittest.TestCase):
    """Issue #199: a raising subscriber must not skip the rest."""

    def test_a_raising_subscriber_does_not_skip_the_rest(self):
        filt = make_filter(rows=ROWS)
        failing = Mock(side_effect=RuntimeError("boom"))
        second = Mock()
        filt.subscribe(failing)
        filt.subscribe(second)
        with self.assertRaises(RuntimeError):
            filt._notify()
        failing.assert_called_once_with()
        second.assert_called_once_with()

    def test_two_raising_subscribers_both_run_and_the_first_failure_is_raised(self):
        filt = make_filter(rows=ROWS)
        first = Mock(side_effect=ValueError("first"))
        second = Mock(side_effect=RuntimeError("second"))
        filt.subscribe(first)
        filt.subscribe(second)
        with self.assertRaises(ValueError) as caught:
            filt._notify()
        self.assertEqual(str(caught.exception), "first")
        first.assert_called_once_with()
        second.assert_called_once_with()

    def test_a_quiet_notify_raises_nothing(self):
        filt = make_filter(rows=ROWS)
        second = Mock()
        filt.subscribe(second)
        filt._notify()
        second.assert_called_once_with()


class PickSetTests(unittest.TestCase):
    """Proposal 0032 stage 1: pick-set membership, choices, pruning,
    settings reading/writing, and the combobox adapter."""

    @staticmethod
    def titles(rows):
        return [row["Title"] for row in rows]

    def test_or_within_a_dropdown_and_across_dropdowns(self):
        filt = make_filter(rows=ROWS)
        filt.set_picks(pack=frozenset({"Pack1", "Pack2"}))
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song A", "Song B", "Song C"])
        # AND across dropdowns: pack picks plus a type pick keep
        # only the row matching both criteria.
        filt.set_picks(type=frozenset({"dance-double"}))
        self.assertEqual(self.titles(filt.filter_rows()), ["Song B"])
        filt.set_picks(difficulty=frozenset({"Hard", "Challenge"}),
                       type=frozenset({"dance-single"}))
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song A", "Song C"])

    def test_empty_set_is_unfiltered_and_clearing_works(self):
        filt = make_filter(rows=ROWS)
        filt.set_picks(pack=frozenset({"Pack1"}))
        self.assertEqual(len(filt.filter_rows()), 2)
        filt.set_picks(pack=frozenset())
        self.assertEqual(len(filt.filter_rows()), 3)

    def test_difficulty_membership_folds_case_and_spaces(self):
        filt = make_filter(rows=ROWS)
        filt.set_picks(difficulty=frozenset({" hard "}))
        self.assertEqual(self.titles(filt.filter_rows()), ["Song A"])

    def test_ignore_metric_ignores_the_whole_difficulty_set(self):
        filt = make_filter(rows=ROWS)
        filt.set_picks(difficulty=frozenset({"Hard"}))
        self.assertEqual(len(filt.filter_rows()), 1)
        self.assertEqual(
            len(filt.filter_rows(ignore_metric="Difficulty")), 3)

    def test_set_picks_notifies_once_and_not_when_unchanged(self):
        filt = make_filter(rows=ROWS)
        seen = Mock()
        filt.subscribe(seen)
        filt.set_picks(pack=frozenset({"Pack1"}),
                       difficulty=frozenset({"Hard"}))
        seen.assert_called_once_with()
        filt.set_picks(pack=frozenset({"Pack1"}))
        seen.assert_called_once_with()
        filt.set_picks()  # None everywhere: unchanged
        seen.assert_called_once_with()

    def test_string_picks_are_rejected(self):
        filt = make_filter(rows=ROWS)
        with self.assertRaises(TypeError):
            filt.set_picks(difficulty="Hard")
        with self.assertRaises(TypeError):
            filt.apply_chart_filter(difficulty="Hard")
        with self.assertRaises(TypeError):
            LibraryFilter(_ValueVar(""), _ValueVar(False),
                          _ValueVar(False), "Pack1", frozenset(),
                          frozenset(), Mock(), Mock())

    def test_compute_choices_collapses_difficulty_spellings(self):
        rows = [
            {"Pack": "P", "Type": "dance-single", "Difficulty": "Hard"},
            {"Pack": "P", "Type": "dance-single", "Difficulty": "hard"},
            {"Pack": "P", "Type": "dance-single", "Difficulty": "Hard "},
            {"Pack": "Q", "Type": "dance-double", "Difficulty": "Expert"},
            {"Pack": "Q", "Type": "dance-double", "Difficulty": "expert"},
            {"Pack": "Q", "Type": "dance-double", "Difficulty": "expert"},
        ]
        packs, types, difficulties = filter_module.compute_choices(rows)
        self.assertEqual(packs, ["P", "Q"])
        self.assertEqual(types, ["dance-double", "dance-single"])
        # One Hard entry, canonical DIFFICULTY_ORDER spelling; the
        # unknown difficulty keeps its most common raw spelling.
        self.assertEqual(difficulties, ["Hard", "expert"])

    def test_prune_canonicalises_and_drops_stale_picks(self):
        filt = make_filter(rows=ROWS)
        filt.set_picks(pack=frozenset({"Pack1", "Ghost"}),
                       difficulty=frozenset({"hard", "Gone"}))
        choices = (*filter_module.compute_choices(ROWS), [])
        with filt.batch():
            filt.prune_picks(choices)
        self.assertEqual(filt.pack_picks(), frozenset({"Pack1"}))
        self.assertEqual(filt.difficulty_picks(), frozenset({"Hard"}))
        filt.set_picks(pack=frozenset({"Ghost"}))
        filt.prune_picks(choices)
        self.assertEqual(filt.pack_picks(), frozenset())

    def test_read_saved_picks_rules(self):
        read = filter_module.read_saved_picks
        self.assertEqual(read(["Pack2", "Pack1", "Pack1"], "All packs"),
                         frozenset({"Pack1", "Pack2"}))
        self.assertEqual(read(["All packs", "Pack1"], "All packs"),
                         frozenset({"Pack1"}))
        self.assertEqual(read(["", 42, None, " "], "All packs"),
                         frozenset({" "}))
        self.assertEqual(read("Pack1", "All packs"),
                         frozenset({"Pack1"}))
        self.assertEqual(read("All packs", "All packs"), frozenset())
        self.assertEqual(read("", "All packs"), frozenset())
        self.assertEqual(read(42, "All packs"), frozenset())
        self.assertEqual(read(None, "All packs"), frozenset())
        self.assertEqual(read({"Pack1": True}, "All packs"), frozenset())

    def test_picks_for_settings_is_deterministic(self):
        write = filter_module.picks_for_settings
        self.assertEqual(write(frozenset({"b", "A", "a"})),
                         ["A", "a", "b"])
        self.assertEqual(
            write(frozenset({"Challenge", "Hard", "Easy"}),
                  difficulty=True),
            ["Easy", "Hard", "Challenge"])
        # A pre-load save writes picks as read: ["Hard"] stays.
        self.assertEqual(write(frozenset({"Hard"}), difficulty=True),
                         ["Hard"])
        self.assertEqual(write(frozenset()), [])
        with self.assertRaises(TypeError):
            write("Hard", difficulty=True)
        with self.assertRaises(TypeError):
            write(frozenset({42}))

    def test_picks_for_settings_same_across_hash_seeds(self):
        # A list(set) implementation can pass in one process by luck;
        # two hash seeds make the order deterministic or fail.
        script = (
            "import json;"
            "from itgmania_library.library_filter import picks_for_settings;"
            "print(json.dumps(["
            "picks_for_settings(frozenset("
            "{'b', 'A', 'a', 'Pack', 'pack', 'PACK'})),"
            "picks_for_settings(frozenset("
            "{'Challenge', 'Hard', 'Easy'}), difficulty=True)]))"
        )
        outputs = []
        for seed in ("1", "2"):
            env = {**os.environ, "PYTHONHASHSEED": seed}
            result = subprocess.run(
                [sys.executable, "-c", script],
                cwd=Path(__file__).resolve().parents[1],
                env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            outputs.append(result.stdout.strip())
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(
            json.loads(outputs[0]),
            [["A", "a", "b", "PACK", "Pack", "pack"],
             ["Easy", "Hard", "Challenge"]])

    def test_a_string_getter_raises_in_the_panel(self):
        panel = object.__new__(dp.DistributionPanel)
        panel._get_difficulty = Mock(return_value="All difficulties")
        panel._get_search_text = Mock(return_value="")
        panel._get_favorites_only = Mock(return_value=False)
        with self.assertRaises(TypeError):
            panel.clear_chart_filter()
        panel._get_difficulty = Mock(return_value=frozenset({42}))
        with self.assertRaises(TypeError):
            panel.clear_chart_filter()

    def test_pick_change_replaces_the_set_and_saves(self):
        # The stage 2 form of the stage 1 combobox test: a user tick
        # in a control replaces that pick set and saves at once.
        instance = FilterWiringGuardTests.make_app_and_filter()
        instance._filter.set_picks(
            difficulty=frozenset({"Hard", "Challenge"}))
        instance._save_settings = Mock()
        instance._on_filter_pick_changed(
            "difficulty", frozenset({"Easy"}))
        self.assertEqual(instance._filter.difficulty_picks(),
                         frozenset({"Easy"}))
        instance._save_settings.assert_called_once_with()
        instance._on_filter_pick_changed("difficulty", frozenset())
        self.assertEqual(instance._filter.difficulty_picks(),
                         frozenset())


PLAYLIST_ROWS = [
    {"Title": "Song A", "Pack": "Pack1", "Course path": "Pack1/SongA",
     "Type": "dance-single", "Difficulty": "Hard", "Grade": "AAA",
     "Favorite": "★", "Meter": 10},
    {"Title": "Song A", "Pack": "Pack1", "Course path": "Pack1/SongA",
     "Type": "dance-single", "Difficulty": "Challenge", "Grade": "",
     "Favorite": "★", "Meter": 12},
    {"Title": "Song B", "Pack": "Pack1", "Course path": "Pack1/SongB",
     "Type": "dance-double", "Difficulty": "Hard", "Grade": "AA",
     "Favorite": "", "Meter": 11},
    {"Title": "Song C", "Pack": "Pack2", "Course path": "Pack2/SongC",
     "Type": "dance-single", "Difficulty": "Hard", "Grade": "",
     "Favorite": "★", "Meter": 9},
    {"Title": "Song D", "Pack": "Pack2", "Course path": "Pack2/SongD",
     "Type": "dance-single", "Difficulty": "Challenge",
     "Grade": "AAA", "Favorite": "", "Meter": 13},
]


class PlaylistFilterTests(unittest.TestCase):
    """Proposal 0034: the fourth pick set, the records store, the
    predicate clause, the unresolved hint and song membership."""

    @staticmethod
    def shown(filt):
        return [(row["Title"], row["Difficulty"])
                for row in filt.filter_rows()]

    def test_explicit_entries_keep_every_chart_of_the_song(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS, playlist=["Warmup"],
            playlists={"Warmup": "pack1/songa\nPack2/SongD\n"})
        self.assertEqual(
            self.shown(filt),
            [("Song A", "Hard"), ("Song A", "Challenge"),
             ("Song D", "Challenge")])
        self.assertEqual(filt.playlist_hint(), "")

    def test_wildcard_keeps_the_whole_pack_exact_case(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS, playlist=["Warmup"],
            playlists={"Warmup": "Pack1/*\n"})
        self.assertEqual(
            self.shown(filt),
            [("Song A", "Hard"), ("Song A", "Challenge"),
             ("Song B", "Hard")])
        self.assertEqual(filt.playlist_hint(), "")
        # A wrong-case wildcard matches nothing and is counted, as
        # the game ignores it.
        filt.set_playlists(
            {"Warmup": parse_playlist_text("pack1/*\n")})
        self.assertEqual(self.shown(filt), [])
        self.assertEqual(filt.playlist_hint(),
                         "1 playlist entry not matched")

    def test_two_picks_union_and_other_filters_still_apply(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS, playlist=["Warmup", "Stamina"],
            playlists={"Warmup": "Pack1/SongA\n",
                       "Stamina": "Pack2/*\n"})
        self.assertEqual(
            self.shown(filt),
            [("Song A", "Hard"), ("Song A", "Challenge"),
             ("Song C", "Hard"), ("Song D", "Challenge")])
        # AND across dimensions: pack, type, difficulty, scored,
        # favorites and search each narrow inside the union.
        filt.set_picks(pack=frozenset({"Pack2"}))
        self.assertEqual(self.shown(filt),
                         [("Song C", "Hard"), ("Song D", "Challenge")])
        filt.set_picks(pack=frozenset(),
                       type=frozenset({"dance-double"}))
        self.assertEqual(self.shown(filt), [])
        filt.set_picks(type=frozenset(),
                       difficulty=frozenset({"Challenge"}))
        self.assertEqual(
            self.shown(filt),
            [("Song A", "Challenge"), ("Song D", "Challenge")])
        # ignore_metric never ignores playlists.
        self.assertEqual(
            [(row["Title"], row["Difficulty"]) for row in
             filt.filter_rows(ignore_metric="Difficulty")],
            [("Song A", "Hard"), ("Song A", "Challenge"),
             ("Song C", "Hard"), ("Song D", "Challenge")])
        filt.set_picks(difficulty=frozenset())
        filt.scored_var.set(True)
        self.assertEqual(
            self.shown(filt),
            [("Song A", "Hard"), ("Song D", "Challenge")])
        filt.scored_var.set(False)
        filt.favorites_var.set(True)
        self.assertEqual(
            self.shown(filt),
            [("Song A", "Hard"), ("Song A", "Challenge"),
             ("Song C", "Hard")])
        filt.favorites_var.set(False)
        filt.search_var.set('"Song C"')
        self.assertEqual(self.shown(filt), [("Song C", "Hard")])

    def test_normalized_song_lines_match_and_near_misses_do_not(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS, playlist=["Warmup"],
            playlists={"Warmup": "Pack1\\SongA\n/Pack2//SongC/\n"})
        self.assertEqual(
            self.shown(filt),
            [("Song A", "Hard"), ("Song A", "Challenge"),
             ("Song C", "Hard")])
        self.assertEqual(filt.playlist_hint(), "")
        # Near-wildcards, surrounding spaces and title/folder-only
        # lines match nothing here and are counted (distinct
        # targets: the four Pack1 near-wildcards share one key).
        filt.set_playlists({"Warmup": parse_playlist_text(
            "Pack1\\*\n/Pack1/*\nPack1//*\nPack1/*/\n"
            " Pack1/SongA\nPack1/SongA \n"
            "Pack1/Song A\nSongA\n")})
        self.assertEqual(self.shown(filt), [])
        self.assertEqual(filt.playlist_hint(),
                         "5 playlist entries not matched")

    def test_absent_and_unreadable_picks_match_nothing(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS, playlist=["Ghost", "Broken"],
            playlists={"Broken": None, "Warmup": "Pack1/SongA\n"})
        self.assertEqual(self.shown(filt), [])
        # The absent pick counts as neither; the unreadable one
        # reports could-not-read, not zero unmatched.
        self.assertEqual(filt.playlist_hint(),
                         "1 playlist could not be read")
        filt.set_picks(playlist=frozenset({"Broken", "Warmup"}))
        self.assertEqual(
            self.shown(filt),
            [("Song A", "Hard"), ("Song A", "Challenge")])
        self.assertEqual(filt.playlist_hint(),
                         "1 playlist could not be read")

    def test_unresolved_counts_distinct_targets_per_playlist(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS, playlist=["Warmup", "Stamina"],
            playlists={
                "Warmup": "Pack1/SongA\nPack9/Nope\nPack9/Nope\n"
                          "Pack9/*\nPack2/*\n",
                "Stamina": "Pack9/Nope\n---Section\n"})
        # Warmup: Pack9/Nope once despite the duplicate, plus the
        # unresolved Pack9/*; the resolved Pack2/* does not count.
        # Stamina: the same entry counts again, per playlist.
        self.assertEqual(filt.playlist_hint(),
                         "3 playlist entries not matched")
        filt.set_picks(playlist=frozenset())
        self.assertEqual(filt.playlist_hint(), "")
        self.assertEqual(len(self.shown(filt)), len(PLAYLIST_ROWS))

    def test_set_playlists_is_silent_and_records_are_readable(self):
        filt = make_filter(rows=PLAYLIST_ROWS)
        seen = Mock()
        filt.subscribe(seen)
        records = parse_playlist_text("---Start\nPack1/SongA\n")
        filt.set_playlists({"Warmup": records, "Broken": None})
        seen.assert_not_called()
        self.assertEqual(filt.playlist_names(), ["Broken", "Warmup"])
        self.assertEqual(filt.playlist_records("Warmup"), records)
        self.assertIsNone(filt.playlist_records("Broken"))
        self.assertEqual(filt.playlist_records("Absent"), ())

    def test_membership_names_explicit_and_wildcard_in_name_order(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS,
            playlists={"Warmup": "pack1/songa\n",
                       "Stamina": "Pack1/*\n",
                       "Broken": None,
                       "Cool down": "Pack2/SongC\n"})
        self.assertEqual(
            filt.playlist_membership("Pack1/SongA", "Pack1"),
            ["Stamina", "Warmup"])
        self.assertEqual(
            filt.playlist_membership("Pack2/SongC", "Pack2"),
            ["Cool down"])
        self.assertEqual(
            filt.playlist_membership("Pack2/SongD", "Pack2"), [])
        # A wrong-case pack does not claim wildcard membership.
        self.assertEqual(
            filt.playlist_membership("Pack9/SongA", "pack1"), [])

    def test_playlist_picks_notify_and_reject_strings(self):
        filt = make_filter(rows=PLAYLIST_ROWS)
        seen = Mock()
        filt.subscribe(seen)
        filt.set_picks(playlist=frozenset({"Warmup"}))
        seen.assert_called_once_with()
        filt.set_picks(playlist=frozenset({"Warmup"}))
        seen.assert_called_once_with()
        with self.assertRaises(TypeError):
            filt.set_picks(playlist="Warmup")
        with self.assertRaises(TypeError):
            filt.apply_chart_filter(playlists="Warmup")
        with self.assertRaises(TypeError):
            LibraryFilter(_ValueVar(""), _ValueVar(False),
                          _ValueVar(False), frozenset(), frozenset(),
                          frozenset(), Mock(), Mock(),
                          playlist_picks="Warmup")

    def test_prune_drops_absent_playlists_and_can_be_silent(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS, playlist=["Warmup", "Ghost"],
            playlists={"Warmup": "Pack1/SongA\n"})
        choices = (*filter_module.compute_choices(PLAYLIST_ROWS),
                   ["Warmup"])
        seen = Mock()
        filt.subscribe(seen)
        # The Sync/switch path: prune without notifying, so the
        # preserving refresh is the one draw.
        filt.prune_picks(choices, notify=False)
        self.assertEqual(filt.playlist_picks(), frozenset({"Warmup"}))
        seen.assert_not_called()
        # A same-named playlist in the new profile keeps its pick;
        # pruning to no playlists clears it and refreshes.
        filt.prune_picks((*choices[:3], []))
        self.assertEqual(filt.playlist_picks(), frozenset())
        seen.assert_called_once_with()

    def test_apply_chart_filter_clears_playlists_only(self):
        filt = make_filter(
            rows=PLAYLIST_ROWS, playlist=["Warmup"],
            playlists={"Warmup": "Pack1/SongA\n"})
        filt.apply_chart_filter(playlists=frozenset())
        self.assertEqual(filt.playlist_picks(), frozenset())
        self.assertEqual(len(self.shown(filt)), len(PLAYLIST_ROWS))
        # A call with nothing to change neither refreshes nor
        # nudges the search cursor.
        filt.search_entry.reset_mock()
        seen = Mock()
        filt.subscribe(seen)
        filt.apply_chart_filter()
        seen.assert_not_called()
        filt.search_entry.icursor.assert_not_called()

    def test_saved_playlist_picks_round_trip(self):
        read = filter_module.read_saved_picks
        write = filter_module.picks_for_settings
        self.assertEqual(read(["Warmup", "Stamina"], "All playlists"),
                         frozenset({"Warmup", "Stamina"}))
        self.assertEqual(read("Warmup", "All playlists"),
                         frozenset({"Warmup"}))
        self.assertEqual(read("All playlists", "All playlists"),
                         frozenset())
        self.assertEqual(read(42, "All playlists"), frozenset())
        self.assertEqual(read(None, "All playlists"), frozenset())
        self.assertEqual(
            write(frozenset({"Warmup", "Cool down"})),
            ["Cool down", "Warmup"])
        filt = make_filter(rows=PLAYLIST_ROWS,
                           playlist=["Warmup", "Warmup"])
        self.assertEqual(filt.playlist_picks(), frozenset({"Warmup"}))


if __name__ == "__main__":
    unittest.main()
