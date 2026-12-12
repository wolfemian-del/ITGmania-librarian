"""Tests for the pack and series tree view (Proposal 0025, stage 2).

Headless: the tree is built on fake Tk objects (the Treeview and
scrollbar are patched to fakes in), so these run without a display.
The live tree tests (opening a song page from a song row on a real
window, the view switch) stay in tests/test_library_librarian.py —
the windows-ui job runs exactly two test files, and a new file would
need a workflow edit only the owner can make.
"""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from itgmania_library import library_images as images
from itgmania_library import library_packs as packs
from itgmania_library import theme
from itgmania_library.library_filter import LibraryFilter
from itgmania_library.library_sources import parse_playlist_text
from itgmania_library.library_tree import LibraryTree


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


def make_filter(rows=()):
    """A real LibraryFilter on _ValueVars, holding the given rows."""
    search_var = _ValueVar("")
    filt = LibraryFilter(
        search_var, _ValueVar(False), _ValueVar(False),
        frozenset(), frozenset(), frozenset(), Mock(), Mock())
    filt.set_rows(list(rows))
    return filt


class FakeTreeview:
    """A minimal in-memory Treeview that keeps the hierarchy.

    The tree tests need a tree that actually keeps state — a Mock
    returns the same item for every insert and forgets parents — so
    this fake models the parts LibraryTree uses: insert, delete,
    get_children, item (including the "open" state), focus,
    selection, see, and the bind/configure calls it makes while
    being built. Everything else is a no-op.
    """

    def __init__(self):
        self._items = {}
        self._children = {"": []}
        self._focus = ""
        self._selection = set()
        # The last item see() scrolled into view, so tests can pin
        # the restore scrolling the focused row into view.
        self._seen = ""
        self._counter = 0
        # The headings and columns the tree sets while being built,
        # so tests can pin the layout (one label, in #0).
        self.headings = {}
        self.columns = {}
        # The region identify_region reports for any point; tests set
        # it to "heading" or "nothing" for the blank-click guard.
        self.region = "cell"

    def identify_region(self, x, y):
        return self.region

    def insert(self, parent, index, text="", values=(), **kwargs):
        item = f"item{self._counter}"
        self._counter += 1
        self._items[item] = {"text": text, "values": tuple(values),
                             "open": False}
        self._children.setdefault(parent, []).append(item)
        self._children[item] = []
        return item

    def delete(self, *items):
        for item in items:
            self._delete_subtree(item)

    def _delete_subtree(self, item):
        """Delete an item and its whole subtree, as Tk does.

        Deleting a series row deletes its packs and songs too, and
        clears the focus and selection when they pointed anywhere
        inside the deleted subtree — not only at the row itself.
        """
        for child in list(self._children.get(item, [])):
            self._delete_subtree(child)
        self._items.pop(item, None)
        for children in self._children.values():
            if item in children:
                children.remove(item)
        self._children.pop(item, None)
        if item == self._focus:
            self._focus = ""
        self._selection.discard(item)

    def get_children(self, item=""):
        return list(self._children.get(item, []))

    def item(self, item, option=None, **kwargs):
        if "open" in kwargs:
            if item in self._items:
                self._items[item]["open"] = kwargs["open"]
            return None
        if option is None:
            return dict(self._items.get(item, {}))
        return self._items.get(item, {}).get(option)

    def focus(self, item=None):
        if item is not None:
            self._focus = item
        return self._focus

    def selection(self):
        return tuple(self._selection)

    def selection_set(self, *items):
        self._selection = set(items)

    def see(self, item):
        self._seen = item

    def configure(self, **kwargs):
        return None

    def heading(self, column, text=None):
        if text is not None:
            self.headings[column] = text
        return None

    def column(self, column, **kwargs):
        self.columns[column] = kwargs
        return None

    def bind(self, event, callback, add=None):
        return None

    def grid(self, **kwargs):
        return None

    def yview(self, *args):
        return None


def make_tree(rows=(), pack_data=None, show_rows=None, on_open_song=None,
              is_active=None, count_label=None, image_cache=None,
              on_display_changed=None):
    """A real LibraryTree on a FakeTreeview, plus the fake it built.

    The Treeview and scrollbar are patched to fakes, and the Frame and
    Label calls (the tree container and the banner strip) are patched
    to Mocks, so no display is needed; the filter is real, so
    refresh_tree reads the rows it returns. pack_data is the mapping
    the tree reads through (a dict, or a callable returning one).
    image_cache is the ImageCache the strip loads banners through.
    """
    fake = FakeTreeview()
    if pack_data is None:
        pack_data = {}
    if not callable(pack_data):
        data = pack_data
        pack_data = lambda: data
    filt = make_filter(rows)
    with patch("itgmania_library.library_tree.ttk.Treeview",
               return_value=fake), patch(
                   "itgmania_library.library_tree.ttk.Scrollbar",
                   return_value=Mock()), patch(
                       "itgmania_library.library_tree.tk.Frame",
                       return_value=Mock()), patch(
                           "itgmania_library.library_tree.tk.Label",
                           return_value=Mock()):
        tree = LibraryTree(Mock(), filt, 1.0, pack_data,
                           show_rows or Mock(),
                           on_open_song=on_open_song,
                           is_active=is_active,
                           count_label=count_label,
                           image_cache=image_cache,
                           on_display_changed=on_display_changed)
    return tree, fake, filt


def row(pack, title, subtitle="", course_path=None, difficulty="Challenge",
        steps_type="dance-single", favorite=""):
    """One chart row, as the filter holds it.

    Course path is the song folder, as the cache reader stores it
    (the directory, not the chart file), so two charts for one song
    share a course path and two songs never do.
    """
    return {"Pack": pack, "Title": title, "Subtitle": subtitle,
            "Course path": course_path or f"/Songs/{pack}/{title}",
            "Difficulty": difficulty, "Type": steps_type,
            "Favorite": favorite, "Chart": "Single Challenge"}


def info(pack, series="", display_title=None, sort_title=None,
         ignored=False):
    """A PackInfo for a pack, with the fields the tree shows.

    folder is set (a real PackInfo from read_pack_data always has one
    for a pack the roots hold); a PackInfo with folder None is a
    "Series unknown" pack, which is what the unknown-group test wants.
    """
    from pathlib import Path
    return packs.PackInfo(
        pack=pack, series=series,
        display_title=display_title if display_title is not None else pack,
        sort_title=sort_title if sort_title is not None else pack,
        folder=Path("/Songs") / pack, folders=(Path("/Songs") / pack,),
        pack_ini_ignored=ignored)


def tree_texts(fake, item=""):
    """The tree's rows as (depth, text, values) tuples, in order."""
    out = []
    for child in fake.get_children(item):
        values = fake.item(child, "values")
        out.append((fake.item(child, "text"), values))
        out.extend(tree_texts(fake, child))
    return out


class TreeStructureTests(unittest.TestCase):
    def test_series_parents_pack_rows_and_song_rows(self):
        rows = [row("Alpha", "Song A"), row("Alpha", "Song B"),
                row("Beta", "Song C")]
        data = {"Alpha": info("Alpha", series="Series 1"),
                "Beta": info("Beta", series="Series 1")}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        texts = tree_texts(fake)
        self.assertEqual(texts[0], ("Series 1", ("", 3)))
        self.assertEqual(texts[1], ("Alpha", ("Alpha", 2)))
        self.assertEqual(texts[2], ("Song A", ("", "")))
        self.assertEqual(texts[3], ("Song B", ("", "")))
        self.assertEqual(texts[4], ("Beta", ("Beta", 1)))
        self.assertEqual(texts[5], ("Song C", ("", "")))

    def test_display_rows_follow_the_tree_song_order(self):
        # Issue #361: Previous/Next walks this order in tree mode —
        # series, pack, then song — not the rows' load order.
        rows = [row("Beta", "Zeta"), row("Alpha", "Beta"),
                row("Beta", "Alpha"), row("Alpha", "Gamma")]
        data = {"Alpha": info("Alpha", series="S"),
                "Beta": info("Beta", series="S")}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        self.assertEqual(
            [(r["Pack"], r["Title"]) for r in tree.display_rows()],
            [("Alpha", "Beta"), ("Alpha", "Gamma"),
             ("Beta", "Alpha"), ("Beta", "Zeta")])

    def test_display_rows_put_series_unknown_songs_last(self):
        rows = [row("Ghost", "Song B"), row("Alpha", "Song A")]
        data = {"Alpha": info("Alpha", series="S")}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        self.assertEqual(
            [(r["Pack"], r["Title"]) for r in tree.display_rows()],
            [("Alpha", "Song A"), ("Ghost", "Song B")])

    def test_refresh_notifies_display_changed(self):
        # Issue #361: the song page re-reads its button state after
        # a tree refresh, as it does after a table refresh.
        calls = []
        tree, fake, _ = make_tree(
            [row("Alpha", "Song A")],
            {"Alpha": info("Alpha", series="S")},
            on_display_changed=lambda: calls.append(1))
        tree.refresh_tree()
        self.assertEqual(calls, [1])

    def test_each_row_shows_its_label_once_in_the_name_column(self):
        # The label lives in the tree (#0) column, headed "Name" —
        # there is no separate Name column repeating it.
        tree, fake, _ = make_tree(
            [row("Alpha", "Song A")],
            {"Alpha": info("Alpha", series="S")})
        tree.refresh_tree()
        self.assertEqual(fake.headings.get("#0"), "Name")
        self.assertEqual(sorted(fake.headings), ["#0", "Folder", "Songs"])
        texts = tree_texts(fake)
        self.assertEqual(texts[1], ("Alpha", ("Alpha", 1)))

    def test_pack_row_shows_display_title_and_folder_name(self):
        rows = [row("ddr-extreme", "Song A")]
        data = {"ddr-extreme": info("ddr-extreme", series="DDR",
                                     display_title="DDR EXTREME")}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        texts = tree_texts(fake)
        self.assertEqual(texts[1],
                         ("DDR EXTREME", ("ddr-extreme", 1)))

    def test_pack_ini_ignored_hint_on_the_pack_row(self):
        rows = [row("Alpha", "Song A")]
        data = {"Alpha": info("Alpha", series="S", ignored=True)}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        texts = tree_texts(fake)
        self.assertEqual(texts[1][0], "Alpha (Pack.ini ignored)")

    def test_no_series_and_series_unknown_groups(self):
        rows = [row("Alpha", "Song A"), row("Ghost", "Song B")]
        data = {"Alpha": info("Alpha", series="")}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        texts = tree_texts(fake)
        self.assertEqual(texts[0][0], "No series")
        self.assertEqual(texts[3][0], "Series unknown")

    def test_a_pack_missing_from_the_pack_data_is_series_unknown(self):
        # The Pack.ini read has not covered this pack (a stale mapping
        # after a load): it is unknown, never silently "No series".
        rows = [row("Alpha", "Song A")]
        tree, fake, _ = make_tree(rows, {})
        tree.refresh_tree()
        texts = tree_texts(fake)
        self.assertEqual(texts[0][0], "Series unknown")

    def test_counts_are_distinct_songs_not_chart_rows(self):
        # Two charts for one song count once; two songs count twice.
        rows = [row("Alpha", "Song A",
                    course_path="/Songs/Alpha/A"),
                row("Alpha", "Song A",
                    course_path="/Songs/Alpha/A",
                    difficulty="Hard"),
                row("Alpha", "Song B",
                    course_path="/Songs/Alpha/B")]
        data = {"Alpha": info("Alpha", series="S")}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        texts = tree_texts(fake)
        self.assertEqual(texts[0][1][1], 2)
        self.assertEqual(texts[1][1][1], 2)

    def test_songs_inside_a_pack_sort_by_title_not_load_order(self):
        rows = [row("Alpha", "Zebra"), row("Alpha", "Apple"),
                row("Alpha", "Mango")]
        data = {"Alpha": info("Alpha", series="S")}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        texts = tree_texts(fake)
        self.assertEqual([t[0] for t in texts[2:]],
                         ["Apple", "Mango", "Zebra"])

    def test_song_row_shows_the_subtitle(self):
        rows = [row("Alpha", "Song A", subtitle="Remix")]
        data = {"Alpha": info("Alpha", series="S")}
        tree, fake, _ = make_tree(rows, data)
        tree.refresh_tree()
        texts = tree_texts(fake)
        self.assertEqual(texts[2][0], "Song A — Remix")

    def test_empty_rows_give_an_empty_tree(self):
        tree, fake, _ = make_tree([], {})
        tree.refresh_tree()
        self.assertEqual(tree_texts(fake), [])


class TreePackOrderTests(unittest.TestCase):
    def test_the_strip_is_packed_before_the_tree_container(self):
        # Greptile on library_tree.py:262: the tree container was
        # packed first (expanding), so at the 900 px minimum window
        # the strip got the leftover slice and a banner was clipped
        # to it. The header is packed first now (top), then its text
        # frame, then the container. The Frame mock is shared by all
        # three frames, so the order of its pack calls is the order
        # they were packed in.
        fake = FakeTreeview()
        frame_mock = Mock()
        filt = make_filter([row("Alpha", "Song A")])
        with patch("itgmania_library.library_tree.ttk.Treeview",
                   return_value=fake), patch(
                       "itgmania_library.library_tree.ttk.Scrollbar",
                       return_value=Mock()), patch(
                           "itgmania_library.library_tree.tk.Frame",
                           return_value=frame_mock), patch(
                               "itgmania_library.library_tree.tk.Label",
                               return_value=Mock()):
            LibraryTree(Mock(), filt, 1.0, lambda: {}, Mock())
        sides = [call[2].get("side")
                 for call in frame_mock.mock_calls
                 if call[0] == "pack"]
        self.assertEqual(sides, ["top", "left", "left"])


class TreeCountTests(unittest.TestCase):
    def test_refresh_writes_the_footer_count_in_the_tables_shape(self):
        rows = [row("Alpha", "Song A"), row("Alpha", "Song B"),
                row("Beta", "Song C")]
        label = _ValueVar("0 charts")
        tree, _, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S"),
                   "Beta": info("Beta", series="S")},
            count_label=label)
        tree.refresh_tree()
        self.assertEqual(label.get(), "3 songs shown · 3 total")

    def test_refresh_counts_a_song_once_no_matter_its_charts(self):
        # The tree's rows are songs, so the footer counts distinct
        # songs — a song with two charts is one shown song, not two.
        rows = [row("Alpha", "Song A", difficulty="Challenge"),
                row("Alpha", "Song A", difficulty="Hard"),
                row("Beta", "Song B")]
        label = _ValueVar("0 charts")
        tree, _, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S"),
                   "Beta": info("Beta", series="S")},
            count_label=label)
        tree.refresh_tree()
        self.assertEqual(label.get(), "2 songs shown · 2 total")

    def test_refresh_writes_the_invalid_search_hint(self):
        # An unreadable directive matches nothing, so the tree is
        # empty — but the footer still names the unreadable value,
        # in the table's shape.
        rows = [row("Alpha", "Song A")]
        label = _ValueVar("0 charts")
        tree, _, filt = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            count_label=label)
        filt.search_var.set("meter:abc")
        tree.refresh_tree()
        self.assertEqual(
            label.get(),
            "0 songs shown · 1 total — Can't read the value in "
            "meter:abc")

    def test_refresh_appends_the_playlist_hint(self):
        # Proposal 0034: tree mode must not lose the playlist
        # hint — the tree is the footer's writer there.
        rows = [row("Alpha", "Song A", course_path="Alpha/Song A"),
                row("Beta", "Song B", course_path="Beta/Song B")]
        label = _ValueVar("0 charts")
        tree, _, filt = make_tree(
            rows, {"Alpha": info("Alpha", series="S"),
                   "Beta": info("Beta", series="S")},
            count_label=label)
        filt.set_playlists({"Warmup": parse_playlist_text(
            "Alpha/Song A\nGhost/Missing\n")})
        filt.set_picks(playlist=frozenset({"Warmup"}))
        tree.refresh_tree()
        self.assertEqual(
            label.get(),
            "1 songs shown · 2 total · "
            "1 playlist entry not matched")

    def test_refresh_reports_an_unreadable_playlist(self):
        rows = [row("Alpha", "Song A", course_path="Alpha/Song A")]
        label = _ValueVar("0 charts")
        tree, _, filt = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            count_label=label)
        filt.set_playlists({"Broken": None})
        filt.set_picks(playlist=frozenset({"Broken"}))
        tree.refresh_tree()
        self.assertEqual(
            label.get(),
            "0 songs shown · 1 total · "
            "1 playlist could not be read")

    def test_refresh_with_no_count_label_writes_nothing(self):
        tree, _, _ = make_tree([row("Alpha", "Song A")], {})
        tree.refresh_tree()  # no error, no label to write


class TreeFilterTests(unittest.TestCase):
    def test_a_filter_change_re_renders_the_tree(self):
        rows = [row("Alpha", "Song A"), row("Beta", "Song B")]
        data = {"Alpha": info("Alpha", series="S"),
                "Beta": info("Beta", series="S")}
        tree, fake, filt = make_tree(rows, data)
        tree.refresh_tree()
        self.assertEqual(len(tree_texts(fake)), 5)
        filt.set_rows([rows[0]])
        tree.refresh_on_filter_change()
        self.assertEqual(len(tree_texts(fake)), 3)

    def test_favorites_only_filters_the_tree(self):
        # Proposal 0030: the filter reaches the tree even though the
        # Favorite column is a table surface.
        rows = [row("Alpha", "Song A", favorite="★"),
                row("Beta", "Song B")]
        data = {"Alpha": info("Alpha", series="S"),
                "Beta": info("Beta", series="S")}
        tree, fake, filt = make_tree(rows, data)
        filt.favorites_var.set(True)
        tree.refresh_tree()
        self.assertEqual([text for text, _values in tree_texts(fake)],
                         ["S", "Alpha", "Song A"])

    def test_the_tree_pushes_the_filtered_rows_to_the_panel(self):
        rows = [row("Alpha", "Song A"), row("Beta", "Song B")]
        pushed = []
        tree, _, _ = make_tree(rows, {}, show_rows=pushed.append)
        tree.refresh_tree()
        self.assertEqual(pushed, [rows])

    def test_refresh_does_nothing_when_the_tree_is_not_active(self):
        rows = [row("Alpha", "Song A")]
        tree, fake, _ = make_tree(rows, {}, is_active=lambda: False)
        tree.refresh_on_filter_change()
        self.assertEqual(tree_texts(fake), [])

    def test_refresh_runs_when_the_tree_is_active(self):
        rows = [row("Alpha", "Song A")]
        tree, fake, _ = make_tree(rows, {}, is_active=lambda: True)
        tree.refresh_on_filter_change()
        self.assertEqual(len(tree_texts(fake)), 3)


class TreeOpenSongTests(unittest.TestCase):
    def _song_item(self, fake):
        # The first song row: series -> pack -> song.
        series = fake.get_children("")[0]
        pack = fake.get_children(series)[0]
        return fake.get_children(pack)[0]

    def test_opening_a_song_row_hands_over_its_chart_rows(self):
        rows = [row("Alpha", "Song A",
                    course_path="/Songs/Alpha/A"),
                row("Alpha", "Song A",
                    course_path="/Songs/Alpha/A",
                    difficulty="Hard"),
                row("Alpha", "Song B",
                    course_path="/Songs/Alpha/B")]
        opened = []
        tree, fake, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            on_open_song=opened.append)
        tree.refresh_tree()
        song_item = self._song_item(fake)
        tree._open_song(song_item)
        self.assertEqual(len(opened), 1)
        self.assertEqual(len(opened[0]), 2)
        self.assertEqual({r["Difficulty"] for r in opened[0]},
                         {"Challenge", "Hard"})

    def test_opening_a_series_or_pack_row_does_nothing(self):
        rows = [row("Alpha", "Song A")]
        opened = []
        tree, fake, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            on_open_song=opened.append)
        tree.refresh_tree()
        series = fake.get_children("")[0]
        pack = fake.get_children(series)[0]
        tree._open_song(series)
        tree._open_song(pack)
        self.assertEqual(opened, [])

    def test_opening_with_no_callback_does_nothing(self):
        rows = [row("Alpha", "Song A")]
        tree, fake, _ = make_tree(rows, {"Alpha": info("Alpha", series="S")})
        tree.refresh_tree()
        song_item = self._song_item(fake)
        tree._open_song(song_item)  # no error, no callback

    def test_double_click_on_a_heading_opens_nothing(self):
        rows = [row("Alpha", "Song A")]
        opened = []
        tree, fake, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            on_open_song=opened.append)
        tree.refresh_tree()
        fake.focus(self._song_item(fake))
        fake.region = "heading"
        tree._open_focused_song(Mock())
        self.assertEqual(opened, [])

    def test_double_click_on_blank_space_opens_nothing(self):
        rows = [row("Alpha", "Song A")]
        opened = []
        tree, fake, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            on_open_song=opened.append)
        tree.refresh_tree()
        fake.focus(self._song_item(fake))
        fake.region = "nothing"
        tree._open_focused_song(Mock())
        self.assertEqual(opened, [])

    def test_double_click_on_a_cell_opens_the_focused_song(self):
        rows = [row("Alpha", "Song A")]
        opened = []
        tree, fake, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            on_open_song=opened.append)
        tree.refresh_tree()
        fake.focus(self._song_item(fake))
        fake.region = "cell"
        tree._open_focused_song(Mock())
        self.assertEqual(len(opened), 1)

    def test_double_click_on_the_name_opens_the_focused_song(self):
        # Greptile P1 on #298 (Revision 4 regression): the label lives
        # in the tree (#0) column, which Tk reports as the "tree"
        # region, so a double-click on the song's name must open the
        # page just as a double-click on a data cell does.
        rows = [row("Alpha", "Song A")]
        opened = []
        tree, fake, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            on_open_song=opened.append)
        tree.refresh_tree()
        fake.focus(self._song_item(fake))
        fake.region = "tree"
        tree._open_focused_song(Mock())
        self.assertEqual(len(opened), 1)

    def test_enter_opens_the_focused_song_without_a_mouse_position(self):
        # The key path has no mouse position, so it keeps opening the
        # focused row even when the pointer sits over a heading.
        rows = [row("Alpha", "Song A")]
        opened = []
        tree, fake, _ = make_tree(
            rows, {"Alpha": info("Alpha", series="S")},
            on_open_song=opened.append)
        tree.refresh_tree()
        fake.focus(self._song_item(fake))
        fake.region = "heading"
        tree._open_focused_song_key()
        self.assertEqual(len(opened), 1)


class TreeExpandedStateTests(unittest.TestCase):
    """The expanded rows, focus, and selection across a rebuild
    (issue #301): a filter change or a score sync rebuilds the
    tree, and the user's place must survive it."""

    def _make(self, rows, data):
        tree, fake, filt = make_tree(rows, data)
        tree.refresh_tree()
        return tree, fake, filt

    def _rows(self, fake):
        # The (series, pack, first song) item ids, in order.
        series = fake.get_children("")[0]
        pack = fake.get_children(series)[0]
        song = fake.get_children(pack)[0]
        return series, pack, song

    def _two_pack_tree(self):
        rows = [row("Alpha", "Song A"), row("Alpha", "Song B"),
                row("Beta", "Song C")]
        data = {"Alpha": info("Alpha", series="Series 1"),
                "Beta": info("Beta", series="Series 1")}
        return self._make(rows, data)

    def test_an_open_series_and_pack_survive_a_rebuild(self):
        tree, fake, _ = self._two_pack_tree()
        series, pack, _ = self._rows(fake)
        fake.item(series, open=True)
        fake.item(pack, open=True)
        tree.refresh_tree()
        series, pack, _ = self._rows(fake)
        self.assertTrue(fake.item(series, "open"))
        self.assertTrue(fake.item(pack, "open"))

    def test_a_closed_row_stays_closed_after_a_rebuild(self):
        tree, fake, _ = self._two_pack_tree()
        series, pack, _ = self._rows(fake)
        fake.item(series, open=True)
        tree.refresh_tree()
        series, pack, _ = self._rows(fake)
        self.assertTrue(fake.item(series, "open"))
        self.assertFalse(fake.item(pack, "open"))

    def test_an_open_no_series_bucket_survives_a_rebuild(self):
        # The no-series bucket's series string is "" — a falsy key
        # the snapshot must still carry.
        tree, fake, _ = self._make(
            [row("Alpha", "Song A")],
            {"Alpha": info("Alpha", series="")})
        series = fake.get_children("")[0]
        fake.item(series, open=True)
        tree.refresh_tree()
        series = fake.get_children("")[0]
        self.assertEqual(fake.item(series, "text"), "No series")
        self.assertTrue(fake.item(series, "open"))

    def test_open_state_is_dropped_for_a_pack_that_no_longer_exists(self):
        tree, fake, filt = self._two_pack_tree()
        series, pack, _ = self._rows(fake)
        fake.item(series, open=True)
        fake.item(pack, open=True)
        filt.set_rows([row("Beta", "Song C")])
        tree.refresh_tree()
        series = fake.get_children("")[0]
        pack = fake.get_children(series)[0]
        self.assertEqual(fake.item(pack, "text"), "Beta")
        self.assertTrue(fake.item(series, "open"))
        self.assertFalse(fake.item(pack, "open"))

    def test_focus_survives_a_rebuild_when_the_row_still_exists(self):
        tree, fake, _ = self._two_pack_tree()
        _, _, song = self._rows(fake)
        fake.focus(song)
        tree.refresh_tree()
        _, _, song = self._rows(fake)
        self.assertEqual(fake.focus(), song)
        self.assertEqual(fake._seen, song)

    def test_ensure_row_focused_focuses_the_first_row(self):
        # Issue #352: entering tree mode with no focused row leaves
        # Enter with nothing to act on, so the first row takes item
        # focus. Selection is left alone.
        tree, fake, _ = self._two_pack_tree()
        series, _, _ = self._rows(fake)
        fake.focus("")
        tree.ensure_row_focused()
        self.assertEqual(fake.focus(), series)
        self.assertEqual(fake._seen, series)
        self.assertEqual(fake.selection(), ())
        self.assertEqual(tree.strip.title, "Series 1")

    def test_ensure_row_focused_keeps_an_existing_focus(self):
        tree, fake, _ = self._two_pack_tree()
        _, _, song = self._rows(fake)
        fake.focus(song)
        tree.ensure_row_focused()
        self.assertEqual(fake.focus(), song)

    def test_ensure_row_focused_is_a_no_op_on_an_empty_tree(self):
        tree, fake, _ = self._make([], {})
        tree.ensure_row_focused()
        self.assertEqual(fake.focus(), "")

    def test_focus_returns_to_the_same_song_when_titles_repeat(self):
        # Two songs in one pack share a title, so the label cannot
        # tell them apart: the restore matches by song folder, and
        # the focus returns to the first song, not the last one
        # with that title.
        rows = [row("Alpha", "Song A",
                    course_path="/Songs/Alpha/A1"),
                row("Alpha", "Song A",
                    course_path="/Songs/Alpha/A2")]
        tree, fake, _ = self._make(
            rows, {"Alpha": info("Alpha", series="S")})
        series = fake.get_children("")[0]
        pack = fake.get_children(series)[0]
        first = fake.get_children(pack)[0]
        fake.focus(first)
        tree.refresh_tree()
        series = fake.get_children("")[0]
        pack = fake.get_children(series)[0]
        first = fake.get_children(pack)[0]
        self.assertEqual(fake.focus(), first)

    def test_selection_survives_a_rebuild_when_the_row_still_exists(self):
        tree, fake, _ = self._two_pack_tree()
        _, _, song = self._rows(fake)
        fake.selection_set(song)
        tree.refresh_tree()
        _, _, song = self._rows(fake)
        self.assertEqual(fake.selection(), (song,))

    def test_focus_reseeds_and_selection_drops_when_the_row_is_gone(self):
        # Issue #352 panel review: a rebuild that drops the focused
        # identity must not leave Enter dead while the tree stays
        # active, so focus re-seeds to the first row. Selection is
        # still dropped with its row.
        tree, fake, filt = self._two_pack_tree()
        _, _, song = self._rows(fake)
        fake.focus(song)
        fake.selection_set(song)
        filt.set_rows([row("Beta", "Song C")])
        tree.refresh_tree()
        self.assertEqual(fake.focus(), fake.get_children("")[0])
        self.assertEqual(fake.selection(), ())

    def test_a_refresh_with_no_focused_row_focuses_the_first_row(self):
        # The startup-in-tree-mode path: the first load paints rows
        # after the shell's focus move found an empty tree, so the
        # refresh itself must seed item focus.
        tree, fake, _ = self._two_pack_tree()
        self.assertEqual(fake.focus(), fake.get_children("")[0])

    def test_the_strip_shows_the_focused_row_again_after_a_rebuild(self):
        # The rebuild clears the strip; restoring the focus must
        # show the focused row's banner again, not leave it blank.
        tree, fake, _ = self._two_pack_tree()
        _, _, song = self._rows(fake)
        fake.focus(song)
        tree.refresh_tree()
        self.assertEqual(tree.strip.title, "Alpha")
        self.assertEqual(tree.strip.folder, "Alpha")

    def test_expansion_and_focus_return_to_the_same_series_run(self):
        # Revision 2 (ChatGPT-6's Request changes, Greptile P1):
        # case-variant series interleave by SortTitle, giving two
        # parent rows with the same series string — the restore
        # must tell the runs apart, not open the last one when
        # the first was open.
        rows = [row("APack1", "Song 1"), row("aPack2", "Song 2"),
                row("APack3", "Song 3")]
        tree, fake, _ = self._make(rows, {
            "APack1": info("APack1", series="A", sort_title="m"),
            "aPack2": info("aPack2", series="a", sort_title="n"),
            "APack3": info("APack3", series="A", sort_title="o")})
        first, middle, last = fake.get_children("")
        self.assertEqual(
            [fake.item(s, "text") for s in (first, middle, last)],
            ["A", "a", "A"])
        fake.item(first, open=True)
        fake.focus(first)
        tree.refresh_tree()
        first, middle, last = fake.get_children("")
        self.assertTrue(fake.item(first, "open"))
        self.assertFalse(fake.item(middle, "open"))
        self.assertFalse(fake.item(last, "open"))
        self.assertEqual(fake.focus(), first)

    def test_the_open_state_follows_the_run_number_when_an_earlier_run_goes(self):
        # Revision 2: the run identity is the series string plus
        # the run number among the runs of that string, so when
        # the first "A" run disappears the surviving "A" run
        # takes its number — and its open state.
        rows = [row("APack1", "Song 1"), row("aPack2", "Song 2"),
                row("APack3", "Song 3")]
        tree, fake, filt = self._make(rows, {
            "APack1": info("APack1", series="A", sort_title="m"),
            "aPack2": info("aPack2", series="a", sort_title="n"),
            "APack3": info("APack3", series="A", sort_title="o")})
        first, _, _ = fake.get_children("")
        fake.item(first, open=True)
        filt.set_rows([row("aPack2", "Song 2"),
                       row("APack3", "Song 3")])
        tree.refresh_tree()
        first, last = fake.get_children("")
        self.assertEqual(fake.item(first, "text"), "a")
        self.assertTrue(fake.item(last, "open"))

    def test_a_multi_selection_survives_a_rebuild(self):
        # Revision 2 (Gemini's test-adequacy gap): the selection
        # tests only ever selected one row.
        tree, fake, _ = self._two_pack_tree()
        _, pack, song = self._rows(fake)
        other = fake.get_children(pack)[1]
        fake.selection_set(song, other)
        tree.refresh_tree()
        _, pack, song = self._rows(fake)
        other = fake.get_children(pack)[1]
        self.assertEqual(set(fake.selection()), {song, other})

    def test_a_multi_selection_drops_only_the_filtered_out_row(self):
        # Revision 2 (Gemini's test-adequacy gap): a partial
        # filter drops one selected row and keeps the other.
        tree, fake, filt = self._two_pack_tree()
        _, pack, song = self._rows(fake)
        other = fake.get_children(pack)[1]
        fake.selection_set(song, other)
        filt.set_rows([row("Alpha", "Song A")])
        tree.refresh_tree()
        _, _, song = self._rows(fake)
        self.assertEqual(fake.selection(), (song,))

    def test_an_open_pack_under_a_closed_series_survives_a_rebuild(self):
        # Revision 2 (Gemini's test-adequacy gap): the snapshot
        # walks a series' children even when the series is closed,
        # so the pack's open bit must survive while the series
        # stays closed.
        tree, fake, _ = self._two_pack_tree()
        series, pack, _ = self._rows(fake)
        fake.item(pack, open=True)
        tree.refresh_tree()
        series, pack, _ = self._rows(fake)
        self.assertFalse(fake.item(series, "open"))
        self.assertTrue(fake.item(pack, "open"))

    def test_a_rebuild_with_no_rows_drops_the_state(self):
        # Revision 2 (Gemini's test-adequacy gap): the early return
        # for an empty tree skips the restore, and the snapshot is
        # local to that rebuild — the state must not come back
        # when the rows return.
        tree, fake, filt = self._two_pack_tree()
        series, pack, song = self._rows(fake)
        fake.item(series, open=True)
        fake.item(pack, open=True)
        fake.focus(song)
        filt.set_rows([])
        tree.refresh_tree()
        self.assertEqual(fake.get_children(""), [])
        self.assertEqual(fake.focus(), "")
        self.assertEqual(fake.selection(), ())
        filt.set_rows([row("Alpha", "Song A"), row("Alpha", "Song B"),
                       row("Beta", "Song C")])
        tree.refresh_tree()
        series, pack, _ = self._rows(fake)
        self.assertFalse(fake.item(series, "open"))
        self.assertFalse(fake.item(pack, "open"))

def write_image(path, size=(100, 50), fmt="PNG", color=(200, 30, 30)):
    """Write a solid-colour image in the given format."""
    from PIL import Image
    Image.new("RGB", size, color).save(path, format=fmt)
    return Path(path)


def make_strip(image_cache=None, parent_width=None):
    """A real BannerStrip on Mock Tk objects, plus its image label Mock.

    The Frame and Label calls are patched to Mocks, so no display is
    needed; the strip's worker thread starts but blocks on its queue.
    The image label is the Mock the strip configures, so a test reads
    its configure calls to see what the strip showed. parent_width
    is the width the parent frame reports (issue #303): None means
    the parent reports a Mock, i.e. "not laid out yet". Each Mock
    keeps the kwargs it was built with (_ctor_kwargs), so a test can
    pin the header's fixed height and theme colors.
    """
    from itgmania_library.library_tree import BannerStrip
    labels = []
    def fake_label(parent, **kwargs):
        label = Mock()
        label._ctor_kwargs = kwargs
        labels.append(label)
        return label
    def fake_frame(parent, **kwargs):
        frame = Mock()
        frame._ctor_kwargs = kwargs
        return frame
    parent = Mock()
    if parent_width is not None:
        parent.winfo_width.return_value = parent_width
    with patch("itgmania_library.library_tree.tk.Frame",
               side_effect=fake_frame), patch(
                   "itgmania_library.library_tree.tk.Label",
                   side_effect=fake_label):
        strip = BannerStrip(parent, 1.0, image_cache)
    return strip, labels[0]


class BannerStripTests(unittest.TestCase):
    def test_selecting_a_series_row_shows_its_banner(self):
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "series.png")
            rows = [row("Alpha", "Song A")]
            data = {"Alpha": info("Alpha", series="S")}
            # The series banner resolves through the pack's SeriesBanner.
            data["Alpha"] = packs.PackInfo(
                pack="Alpha", series="S", display_title="Alpha",
                sort_title="Alpha", series_banner="series.png",
                folder=Path(directory), folders=(Path(directory),),
                banner_path=banner)
            cache = images.ImageCache(Mock(side_effect=lambda i: f"photo-{i.size}"))
            tree, fake, _ = make_tree(rows, data, image_cache=cache)
            tree.refresh_tree()
            # Prime the cache so the strip displays at once (a hit).
            cache.get(banner, (256, 80))
            series = fake.get_children("")[0]
            fake.focus(series)
            tree._on_select()
            self.assertEqual(tree.strip.title, "S")
            self.assertEqual(tree.strip.count, 1)
            self.assertIsNotNone(tree.strip._image)

    def test_selecting_a_pack_row_shows_that_packs_banner(self):
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png")
            rows = [row("Alpha", "Song A")]
            data = {"Alpha": packs.PackInfo(
                pack="Alpha", series="S", display_title="Alpha",
                sort_title="Alpha", folder=Path(directory),
                folders=(Path(directory),), banner_path=banner)}
            cache = images.ImageCache(Mock(side_effect=lambda i: f"photo-{i.size}"))
            tree, fake, _ = make_tree(rows, data, image_cache=cache)
            tree.refresh_tree()
            cache.get(banner, (256, 80))
            series = fake.get_children("")[0]
            pack = fake.get_children(series)[0]
            fake.focus(pack)
            tree._on_select()
            self.assertEqual(tree.strip.title, "Alpha")
            self.assertEqual(tree.strip.folder, "Alpha")
            self.assertEqual(tree.strip.count, 1)
            self.assertIsNotNone(tree.strip._image)

    def test_selecting_a_song_row_shows_its_packs_banner(self):
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png")
            rows = [row("Alpha", "Song A")]
            data = {"Alpha": packs.PackInfo(
                pack="Alpha", series="S", display_title="Alpha",
                sort_title="Alpha", folder=Path(directory),
                folders=(Path(directory),), banner_path=banner)}
            cache = images.ImageCache(Mock(side_effect=lambda i: f"photo-{i.size}"))
            tree, fake, _ = make_tree(rows, data, image_cache=cache)
            tree.refresh_tree()
            cache.get(banner, (256, 80))
            series = fake.get_children("")[0]
            pack = fake.get_children(series)[0]
            song = fake.get_children(pack)[0]
            fake.focus(song)
            tree._on_select()
            self.assertEqual(tree.strip.title, "Alpha")
            self.assertIsNotNone(tree.strip._image)

    def test_a_series_banner_resolving_to_a_folder_shows_a_placeholder(self):
        with tempfile.TemporaryDirectory() as directory:
            # The SeriesBanner value resolves to a folder, not a file:
            # the engine counts it as resolved (it blocks later packs)
            # but the strip shows a placeholder, not an image.
            folder = Path(directory) / "art.png"
            folder.mkdir()
            rows = [row("Alpha", "Song A")]
            data = {"Alpha": packs.PackInfo(
                pack="Alpha", series="S", display_title="Alpha",
                sort_title="Alpha", series_banner="art.png",
                folder=Path(directory), folders=(Path(directory),))}
            cache = images.ImageCache(Mock(side_effect=lambda i: f"photo-{i.size}"))
            tree, fake, _ = make_tree(rows, data, image_cache=cache)
            tree.refresh_tree()
            series = fake.get_children("")[0]
            fake.focus(series)
            tree._on_select()
            self.assertIsNone(tree.strip._image)

    def test_a_stale_decode_is_ignored(self):
        # A decode for an older generation (the selection moved on
        # while it was decoding) never reaches the strip. The stale
        # path is a real image, so without the generation check the
        # decode would display — the check, not a missing file, is
        # what keeps it off the strip.
        with tempfile.TemporaryDirectory() as directory:
            stale = write_image(Path(directory) / "stale.png")
            current = write_image(Path(directory) / "current.png")
            strip, _label = make_strip(images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}")))
            # A Mock queue: a real decode left running would hold
            # the file open while the TemporaryDirectory is removed
            # (WinError 32 on Windows, Codex on PR #321).
            strip._queue = Mock()
            strip.show(stale, "A", "a", 1)
            generation = strip._generation
            strip.show(current, "B", "b", 2)
            from PIL import Image as _Image
            resized = _Image.open(stale).convert("RGBA")
            strip._on_decoded(generation, stale, (256, 80), resized)
            self.assertEqual(strip.title, "B")
            self.assertIsNone(strip._image)

    def test_no_cache_means_always_a_placeholder(self):
        strip, _label = make_strip(None)
        strip.show(Path("/tmp/a.png"), "A", "a", 1)
        self.assertIsNone(strip._image)
        self.assertEqual(strip.title, "A")

    def test_rebuilding_with_the_pack_removed_clears_the_strip(self):
        # Greptile on library_tree.py:291: _rebuild cleared
        # _strip_info but never the strip, so a removed pack's old
        # banner, title, folder, and count lingered — and a decode
        # queued before the rebuild could still display afterwards.
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png")
            rows = [row("Alpha", "Song A")]
            data = {"Alpha": packs.PackInfo(
                pack="Alpha", series="S", display_title="Alpha",
                sort_title="Alpha", folder=Path(directory),
                folders=(Path(directory),), banner_path=banner)}
            cache = images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}"))
            tree, fake, filt = make_tree(rows, data, image_cache=cache)
            tree.refresh_tree()
            cache.get(banner, (256, 80))
            pack = fake.get_children(fake.get_children("")[0])[0]
            fake.focus(pack)
            tree._on_select()
            self.assertIsNotNone(tree.strip._image)
            generation = tree.strip._generation
            filt.set_rows([])
            tree.refresh_tree()
            self.assertIsNone(tree.strip._image)
            self.assertEqual(tree.strip.title, "")
            self.assertEqual(tree.strip.folder, "")
            self.assertEqual(tree.strip.count, "")
            # A decode queued before the rebuild must not display now.
            from PIL import Image as _Image
            resized = _Image.open(banner).convert("RGBA")
            tree.strip._on_decoded(generation, banner, (256, 80),
                                   resized)
            self.assertIsNone(tree.strip._image)

    def test_a_decode_for_a_file_replaced_before_put_does_not_display(self):
        # Greptile on library_images.py:175: put() re-keyed at put
        # time, so a banner replaced between the worker decode and
        # the UI put was cached under the new file's key. The key
        # captured before the decode travels with the result, and
        # put discards it when the file changed in the meantime.
        with tempfile.TemporaryDirectory() as directory:
            path = write_image(Path(directory) / "banner.png",
                               color=(200, 30, 30))
            strip, _label = make_strip(images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}")))
            # A Mock queue: a real decode left running would hold
            # the file open while the TemporaryDirectory is removed
            # (WinError 32 on Windows, Codex on PR #321).
            strip._queue = Mock()
            key = images.image_cache_key(path, (256, 80))
            from PIL import Image as _Image
            red = _Image.open(path).convert("RGBA")
            strip.show(path, "A", "a", 1)
            generation = strip._generation
            time.sleep(0.01)
            write_image(path, size=(200, 100), color=(30, 30, 200))
            strip._on_decoded(generation, path, (256, 80), red, key)
            self.assertIsNone(strip._image)
            self.assertIsNone(strip._cache.peek(path, (256, 80)))

    def test_an_uncached_banner_is_enqueued_for_the_worker(self):
        # GLM (test adequacy): the headless strip tests never
        # exercised the cache-miss → worker handoff — they primed
        # the cache or called _on_decoded directly. Only the live
        # test pins it, and that test is display-gated. So show()
        # on a miss must enqueue the decode request for the worker.
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png")
            strip, _label = make_strip(images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}")))
            strip._queue = Mock()
            strip.show(banner, "A", "a", 1)
            strip._queue.put.assert_called_once_with(
                (1, banner, strip._box))

    def test_a_single_song_reads_1_song_not_1_songs(self):
        # Claude: the strip's count read "1 songs" — no singular.
        strip, _label = make_strip(None)
        strip.show(Path("/tmp/a.png"), "A", "a", 1)
        texts = [c.kwargs.get("text")
                 for c in strip._count_label.configure.call_args_list]
        self.assertIn("1 song", texts)
        strip.show(Path("/tmp/b.png"), "A", "a", 2)
        texts = [c.kwargs.get("text")
                 for c in strip._count_label.configure.call_args_list]
        self.assertIn("2 songs", texts)

    def test_a_long_title_wraps_at_the_text_frames_width(self):
        # Proposal 0029: the text sits beside the banner, so a long
        # DisplayTitle wraps at the text frame's width — the frame
        # width less the banner's display width — not at the
        # banner's width.
        def photo_factory(image):
            photo = Mock()
            photo.width.return_value = image.size[0]
            return photo
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png",
                                 size=(100, 50))
            strip, _label = make_strip(
                images.ImageCache(photo_factory), parent_width=557)
            strip._cache.get(banner, strip._box)
            strip.show(banner, "X" * 120, "Y" * 120, 3)
            for label in (strip._title_label, strip._folder_label,
                          strip._count_label):
                widths = [c.kwargs.get("wraplength")
                          for c in label.configure.call_args_list]
                self.assertIn(457, widths)

    def test_a_long_title_wraps_at_the_reserve_without_a_banner(self):
        # Without a banner the header shows the placeholder, and the
        # parent is not laid out yet, so the text wraps at the text
        # reserve (256) instead of widening the header.
        strip, _label = make_strip(None)
        strip.show(None, "X" * 120, "Y" * 120, 3)
        for label in (strip._title_label, strip._folder_label,
                      strip._count_label):
            widths = [c.kwargs.get("wraplength")
                      for c in label.configure.call_args_list]
            self.assertIn(256, widths)


class BannerHeaderTests(unittest.TestCase):
    """The header's fixed height and text reserve (Proposal 0029):
    the banner is contained in (frame width - 256, 80), the header
    stays 80 tall, and the tree takes the full frame width."""

    def test_the_display_box_reserves_the_text_width_at_a_wide_frame(self):
        strip, _label = make_strip(parent_width=2000)
        self.assertEqual(strip._display_box(), (1744, 80))

    def test_the_display_box_reserves_the_text_width_at_900px(self):
        strip, _label = make_strip(parent_width=900)
        self.assertEqual(strip._display_box(), (644, 80))

    def test_the_display_box_reserves_the_text_width_with_the_panel_open(self):
        strip, _label = make_strip(parent_width=557)
        self.assertEqual(strip._display_box(), (301, 80))

    def test_the_display_box_falls_back_to_the_reserve_before_the_parent_is_laid_out(self):
        strip, _label = make_strip(parent_width=1)
        self.assertEqual(strip._display_box(), (256, 80))

    def test_show_displays_the_banner_at_the_reserved_box(self):
        # Only the reserved box is primed: if show() peeked at the
        # fallback box it would miss and no image would display.
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png")
            cache = images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}"))
            strip, _label = make_strip(cache, parent_width=900)
            cache.get(banner, (644, 80))
            strip.show(banner, "A", "a", 1)
            self.assertIsNotNone(strip._image)
            self.assertEqual(strip._box, (644, 80))

    def test_the_header_height_is_80_for_a_tall_banner_a_short_banner_and_no_banner(self):
        # The header height is structural: the frame is built at a
        # fixed 80 pixels with propagation off, and the image label
        # carries the same fixed height, so a short banner or the
        # placeholder cannot collapse it. show(), _display() and
        # clear() never touch the height, so the pin is that it
        # survives each state. The live geometry (the frame really
        # measuring 80) is pinned by LiveBannerHeaderTests.
        with tempfile.TemporaryDirectory() as directory:
            tall = write_image(Path(directory) / "tall.png",
                               size=(200, 200))
            short = write_image(Path(directory) / "short.png",
                                size=(100, 50))
            cache = images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}"))
            strip, _label = make_strip(cache, parent_width=557)
            strip._frame.pack_propagate.assert_called_once_with(False)
            cache.get(tall, (301, 80))
            cache.get(short, (301, 80))
            strip.show(tall, "A", "a", 1)
            self.assertEqual(strip._frame._ctor_kwargs["height"], 80)
            self.assertEqual(
                strip._image_label._ctor_kwargs["height"], 80)
            strip.show(short, "A", "a", 1)
            self.assertEqual(strip._frame._ctor_kwargs["height"], 80)
            strip.clear()
            self.assertEqual(strip._frame._ctor_kwargs["height"], 80)

    def test_the_header_uses_the_theme_colors(self):
        # Issue #350: the white panel was a placeholder, not a
        # conscious choice. The header takes the table background
        # color, with the theme's text colors on its labels.
        strip, image_label = make_strip()
        self.assertEqual(strip._frame._ctor_kwargs["bg"],
                         theme.BG_TABLE)
        self.assertEqual(image_label._ctor_kwargs["bg"],
                         theme.BG_TABLE)
        self.assertEqual(image_label._ctor_kwargs["fg"],
                         theme.TEXT_MUTED)
        self.assertEqual(strip._title_label._ctor_kwargs["fg"],
                         theme.TEXT_PRIMARY)
        self.assertEqual(strip._folder_label._ctor_kwargs["fg"],
                         theme.TEXT_MUTED)
        self.assertEqual(strip._count_label._ctor_kwargs["fg"],
                         theme.TEXT_MUTED)

    def test_the_tree_takes_the_full_frame_width(self):
        # There is no minimum-width cap left to apply: the header
        # sits above the tree, so the tree container takes the full
        # frame width at every window size, and the strip has no
        # set_tree_min_width to call. The live widths are pinned by
        # LiveBannerHeaderTests.
        strip, _label = make_strip()
        self.assertFalse(hasattr(strip, "set_tree_min_width"))
        self.assertFalse(hasattr(strip, "_tree_min_width_px"))

    def test_a_wide_banner_leaves_the_text_frame_its_reserve(self):
        # Proposal 0029, Revision 1 (Greptile P2): a banner wider
        # than the frame at 80 tall used to take the text's room.
        # The box reserves 256 for the text, so the text frame keeps
        # the reserve even when the banner is very wide.
        def photo_factory(image):
            photo = Mock()
            photo.width.return_value = image.size[0]
            return photo
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png",
                                 size=(2000, 100))
            strip, _label = make_strip(
                images.ImageCache(photo_factory), parent_width=557)
            strip._cache.get(banner, strip._box)
            strip.show(banner, "A", "a", 1)
            widths = [c.kwargs.get("wraplength")
                      for c in strip._title_label.configure.call_args_list]
            self.assertIn(256, widths)

    def test_a_long_title_and_folder_at_the_minimum_window_leave_the_header_at_80(self):
        # Proposal 0029, Revision 1 (Greptile P2): wrapped text used
        # to grow the header past 80. The outer frame is pinned, so
        # a long title and folder clip instead of growing it, and the
        # text wraps beside the banner.
        def photo_factory(image):
            photo = Mock()
            photo.width.return_value = image.size[0]
            return photo
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png",
                                 size=(100, 50))
            strip, _label = make_strip(
                images.ImageCache(photo_factory), parent_width=557)
            strip._cache.get(banner, strip._box)
            strip.show(banner, "X" * 120, "Y" * 120, 3)
            self.assertEqual(strip._frame._ctor_kwargs["height"], 80)
            for label in (strip._title_label, strip._folder_label,
                          strip._count_label):
                widths = [c.kwargs.get("wraplength")
                          for c in label.configure.call_args_list]
                self.assertIn(457, widths)

    def test_a_width_only_resize_re_fits_and_the_displayed_image_is_unchanged(self):
        # Proposal 0029, Revision 1 (Greptile P2): the box tuple
        # changes on every width-only resize, so the re-fit fires —
        # but a standard banner's fitted size does not change, so
        # the displayed image is the same size afterwards.
        def photo_factory(image):
            photo = Mock()
            photo.width.return_value = image.size[0]
            return photo
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png",
                                 size=(256, 80))
            cache = images.ImageCache(photo_factory)
            strip, _label = make_strip(cache, parent_width=2000)
            cache.get(banner, (1744, 80))
            cache.get(banner, (644, 80))
            strip.show(banner, "A", "a", 1)
            self.assertEqual(strip._box, (1744, 80))
            self.assertEqual(strip._photo_width(strip._image), 256)
            strip._parent.winfo_width.return_value = 900
            strip._on_parent_resized(Mock())
            self.assertEqual(strip._box, (644, 80))
            self.assertEqual(strip._photo_width(strip._image), 256)

    def test_a_resize_re_fits_the_banner_at_the_new_box(self):
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png")
            cache = images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}"))
            strip, _label = make_strip(cache, parent_width=2000)
            cache.get(banner, (1744, 80))
            strip.show(banner, "A", "a", 1)
            self.assertEqual(strip._box, (1744, 80))
            strip._parent.winfo_width.return_value = 900
            cache.get(banner, (644, 80))
            strip._on_parent_resized(Mock())
            self.assertEqual(strip._box, (644, 80))
            self.assertIsNotNone(strip._image)

    def test_a_resize_with_an_uncached_banner_re_queues_at_the_new_box(self):
        # A Mock queue: a real decode left running would hold the
        # file open while the TemporaryDirectory is removed
        # (WinError 32 on Windows, Codex on PR #321).
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png")
            cache = images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}"))
            strip, _label = make_strip(cache, parent_width=2000)
            strip._queue = Mock()
            strip.show(banner, "A", "a", 1)
            generation = strip._generation
            strip._parent.winfo_width.return_value = 900
            strip._on_parent_resized(Mock())
            self.assertEqual(strip._box, (644, 80))
            self.assertEqual(strip._generation, generation + 1)
            strip._queue.put.assert_called_with(
                (generation + 1, banner, (644, 80)))

    def test_a_shrink_clears_the_photo_at_once(self):
        # PR #366, Revision 1 (Codex, Gemini 4 Hydrogen): a shrink
        # used to keep the old photo while the new size decoded —
        # but a photo fitted for the wide frame is wider than the
        # narrowed header and pushes the text frame out of it, and
        # a failed decode would leave it there indefinitely. So a
        # shrink with a cache miss clears the photo at once.
        def photo_factory(image):
            photo = Mock()
            photo.width.return_value = image.size[0]
            return photo
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png",
                                 size=(2000, 100))
            cache = images.ImageCache(photo_factory)
            strip, _label = make_strip(cache, parent_width=2000)
            strip._queue = Mock()
            cache.get(banner, (1744, 80))
            strip.show(banner, "A", "a", 1)
            self.assertIsNotNone(strip._image)
            # The photo is 1600 wide at the 2000 frame — wider
            # than the 644 box the 900 frame will ask for.
            self.assertEqual(strip._photo_width(strip._image), 1600)
            strip._image_label.winfo_reqwidth.return_value = 76
            strip._parent.winfo_width.return_value = 900
            strip._on_parent_resized(Mock())
            self.assertIsNone(strip._image)
            self.assertEqual(strip._box, (644, 80))
            # The placeholder sets the text width at the new
            # frame, so a failed decode leaves the text readable.
            widths = [c.kwargs.get("wraplength")
                      for c in strip._title_label.configure.call_args_list]
            self.assertIn(824, widths)
            # The placeholder is shown, not just an empty image
            # slot: the label's text is "No banner" (PR #366,
            # Revision 2: Codex).
            self.assertIn(
                {"image": "", "text": "No banner"},
                [c.kwargs for c in
                 strip._image_label.configure.call_args_list])
            strip._on_decoded(strip._generation, banner, (644, 80),
                              None)
            self.assertIsNone(strip._image)
            strip._queue.put.assert_called_with(
                (strip._generation, banner, (644, 80)))

    def test_a_grow_keeps_the_photo_until_the_new_size_arrives(self):
        # The other half of the shrink fix (PR #366, Revision 1):
        # on a grow the old photo is narrower than the new box, so
        # it fits beside the text and stays up while the new size
        # decodes — and a failed decode leaves it up too.
        def photo_factory(image):
            photo = Mock()
            photo.width.return_value = image.size[0]
            return photo
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png",
                                 size=(256, 80))
            cache = images.ImageCache(photo_factory)
            strip, _label = make_strip(cache, parent_width=900)
            strip._queue = Mock()
            cache.get(banner, (644, 80))
            strip.show(banner, "A", "a", 1)
            self.assertIsNotNone(strip._image)
            # The old photo is 256 wide — narrower than the 1744
            # box the grown frame will ask for, so it fits beside
            # the text (PR #366, Revision 2: ChatGPT-6).
            self.assertEqual(strip._photo_width(strip._image), 256)
            strip._parent.winfo_width.return_value = 2000
            strip._on_parent_resized(Mock())
            self.assertIsNotNone(strip._image)
            self.assertEqual(strip._box, (1744, 80))
            # A failed decode leaves the old photo, not the placeholder.
            strip._on_decoded(strip._generation, banner, (1744, 80),
                              None)
            self.assertIsNotNone(strip._image)
            strip._queue.put.assert_called_with(
                (strip._generation, banner, (1744, 80)))

    def test_a_clear_then_a_resize_does_not_bring_the_banner_back(self):
        # Revision 2 (ChatGPT-6, Greptile P2): clear() left the
        # banner path set, so a later resize re-displayed the
        # removed pack's banner with blank labels.
        with tempfile.TemporaryDirectory() as directory:
            banner = write_image(Path(directory) / "banner.png",
                                 size=(400, 200))
            cache = images.ImageCache(
                Mock(side_effect=lambda i: f"photo-{i.size}"))
            strip, _label = make_strip(cache, parent_width=2000)
            cache.get(banner, (1744, 80))
            strip.show(banner, "A", "a", 1)
            self.assertIsNotNone(strip._image)
            strip.clear()
            self.assertIsNone(strip._image)
            # The narrow box is already decoded, so a stale path
            # would re-display the banner on the resize instead of
            # staying cleared.
            cache.get(banner, (301, 80))
            strip._parent.winfo_width.return_value = 557
            strip._on_parent_resized(Mock())
            self.assertIsNone(strip._image)
            self.assertEqual(strip.title, "")

    def test_the_placeholder_text_wraps_beside_the_placeholder(self):
        # No banner: the text wraps at the frame width less the
        # placeholder label's width ("No banner" is 76 pixels),
        # not at a cap.
        strip, _label = make_strip(parent_width=557)
        strip._image_label.winfo_reqwidth.return_value = 76
        strip.show(None, "A", "a", 1)
        widths = [c.kwargs.get("wraplength")
                  for c in strip._title_label.configure.call_args_list
                  if "wraplength" in c.kwargs]
        self.assertEqual(widths[-1], 481)

    def test_a_height_only_resize_does_nothing(self):
        # The box depends on the width only: a resize that leaves
        # the width alone (a height-only change) leaves the box
        # alone, so nothing re-fits and the photo stays up.
        strip, _label = make_strip(parent_width=2000)
        generation = strip._generation
        strip._on_parent_resized(Mock())
        self.assertEqual(strip._generation, generation)
        self.assertEqual(strip._box, (1744, 80))

    def test_a_resize_with_no_banner_updates_the_text_width(self):
        strip, _label = make_strip(parent_width=2000)
        strip._image_label.winfo_reqwidth.return_value = 76
        strip.show(None, "A", "a", 1)
        strip._parent.winfo_width.return_value = 557
        strip._on_parent_resized(Mock())
        widths = [c.kwargs.get("wraplength")
                  for c in strip._title_label.configure.call_args_list
                  if "wraplength" in c.kwargs]
        self.assertEqual(widths[-1], 481)


if __name__ == "__main__":
    unittest.main()
