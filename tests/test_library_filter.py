import unittest
from unittest.mock import Mock

from itgmania_library import distribution_panel as dp
from itgmania_library import library_filter as filter_module
from itgmania_library import library_librarian as app
from itgmania_library.library_filter import LibraryFilter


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
                favorites=False, rows=()):
    """A LibraryFilter on _ValueVars, holding the given rows, with a Mock
    table refresh subscribed (so set_rows and var changes notify it)."""
    search_var = _ValueVar(search)
    pack_var = _ValueVar(pack)
    type_var = _ValueVar(type_)
    diff_var = _ValueVar(difficulty)
    scored_var = _ValueVar(scored)
    favorites_var = _ValueVar(favorites)
    filt = LibraryFilter(search_var, pack_var, type_var, diff_var, scored_var,
                         favorites_var,
                         Mock(), Mock(), Mock(), Mock(), Mock())
    filt.subscribe(Mock())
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
    """filter_rows reads the filter's six variables: each variable
    narrows the rows it returns, which is the wiring the LibraryFilter
    move preserves (the filter's variables are the app's variables)."""

    @staticmethod
    def titles(rows):
        return [row["Title"] for row in rows]

    def test_unfiltered_variables_return_every_row(self):
        filt = make_filter(rows=ROWS)
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song A", "Song B", "Song C"])

    def test_pack_variable_narrows_the_rows(self):
        filt = make_filter(rows=ROWS)
        filt.pack_var.set("Pack1")
        self.assertEqual(self.titles(filt.filter_rows()),
                         ["Song A", "Song C"])

    def test_type_variable_narrows_the_rows(self):
        filt = make_filter(rows=ROWS)
        filt.type_var.set("dance-double")
        self.assertEqual(self.titles(filt.filter_rows()), ["Song B"])

    def test_difficulty_variable_narrows_the_rows(self):
        filt = make_filter(rows=ROWS)
        filt.diff_var.set("Challenge")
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
    """The Step 5 wiring guard (proposal 0009 §6): the filter's six
    variables are the app's variables, set_rows refreshes, the traces,
    the debounce, and the panel's apply_chart_filter all land on the
    filter, and a batched change refreshes exactly once."""

    @staticmethod
    def make_app_and_filter(root=None):
        """A bare app holding the same six variables the filter was
        built from, the way __init__ shares them with _build."""
        instance = object.__new__(app.LibraryApp)
        instance.search_var = _ValueVar("")
        instance.pack_var = _ValueVar("All packs")
        instance.type_var = _ValueVar("All types")
        instance.diff_var = _ValueVar("All difficulties")
        instance.scored_var = _ValueVar(False)
        instance.favorites_var = _ValueVar(False)
        instance.search_entry = Mock()
        instance.pack_filter = Mock()
        instance.type_filter = Mock()
        instance.diff_filter = Mock()
        instance.root = root if root is not None else Mock()
        instance.refresh_table = Mock()
        instance._filter = LibraryFilter(
            instance.search_var, instance.pack_var, instance.type_var,
            instance.diff_var, instance.scored_var, instance.favorites_var,
            instance.search_entry, instance.pack_filter,
            instance.type_filter, instance.diff_filter, instance.root)
        instance._filter.subscribe(instance.refresh_table)
        return instance

    def test_the_filters_variables_are_the_apps_variables(self):
        instance = self.make_app_and_filter()
        filt = instance._filter
        self.assertIs(filt.search_var, instance.search_var)
        self.assertIs(filt.pack_var, instance.pack_var)
        self.assertIs(filt.type_var, instance.type_var)
        self.assertIs(filt.diff_var, instance.diff_var)
        self.assertIs(filt.scored_var, instance.scored_var)
        self.assertIs(filt.favorites_var, instance.favorites_var)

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
        instance.pack_var.set("Pack1")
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
        instance.pack_var.set("Pack1")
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
            get_difficulty=instance.diff_var.get,
            get_favorites_only=instance.favorites_var.get,
            show_distribution_panel=Mock(get=Mock(return_value=False)),
            distribution_metric=Mock(get=Mock(return_value="Meter")),
            filter_rows=filt.filter_rows,
            apply_chart_filter=filt.apply_chart_filter,
            save_settings=Mock(), dpi_scale=1.0)
        # The panel holds the filter's own methods (bound-method equality
        # compares __func__ and __self__, so this is an identity check).
        self.assertEqual(panel._filter_rows, filt.filter_rows)
        self.assertEqual(panel._apply_chart_filter, filt.apply_chart_filter)
        # The filter getters are the app variables' own .get methods
        # (proposal 0031), so the panel reads live values.
        self.assertEqual(panel._get_search_text, instance.search_var.get)
        self.assertEqual(panel._get_difficulty, instance.diff_var.get)
        self.assertEqual(panel._get_favorites_only,
                         instance.favorites_var.get)
        # A chart click through the panel lands on the filter: the
        # difficulty is set and the table refreshes exactly once.
        filt.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        panel._apply_chart_filter(difficulty="Hard")
        self.assertEqual(instance.diff_var.get(), "Hard")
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
            instance.pack_var.set("Pack1")
            instance.type_var.set("dance-single")
            instance.diff_var.set("Hard")
        instance.refresh_table.assert_called_once_with()

    def test_a_nested_batch_refreshes_exactly_once_at_the_outer_exit(self):
        # Issue #198: the old on/off flag refreshed when the inner block
        # ended; the depth count refreshes only when the outermost ends.
        instance = self.make_app_and_filter()
        instance._filter.set_rows(list(ROWS))
        instance.refresh_table.reset_mock()
        with instance._filter.batch():
            instance.pack_var.set("Pack1")
            with instance._filter.batch():
                instance.type_var.set("dance-single")
            # The inner block ended: still no refresh.
            instance.refresh_table.assert_not_called()
            instance.diff_var.set("Hard")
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
                instance.pack_var.set("Pack1")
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
        instance.pack_var.set("Pack1")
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
            instance.pack_var.set("Pack1")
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


if __name__ == "__main__":
    unittest.main()
