"""The Build-a-course dialog: queue charts and save or append .CRS files.

Tk-side companion to the course helpers in library_course.py. The component
owns its dialog and queue; everything it needs from the main window arrives
through its constructor.
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import re
import struct
try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except ImportError:
    tk = None
    filedialog = None
    messagebox = None
    ttk = None

from itgmania_library import row_tints
from itgmania_library import theme
from itgmania_library.course_management_dialog import (
    CourseManagementDialog,
)
from itgmania_library.library_course import (
    CourseDetails,
    EntrySettings,
    SpecialEntry,
    adjust_effect_baseline,
    adjust_entry_effect_baseline,
    chart_identity,
    course_append_candidate,
    course_library_index,
    course_queue_record,
    course_song_lines,
    criteria_classification,
    decode_course_queue,
    document_has_anchored_gain,
    effect_snapshot,
    effect_warning,
    entry_gain_inherited,
    entry_secret_default,
    entry_settings_summary,
    expand_playlist,
    find_ambiguous_course_entries,
    first_entry_gain_shadow,
    format_course_gain,
    format_new_course,
    heal_queue_placeholders,
    mixed_chart_types,
    normalize_entry_mods,
    parse_course_document,
    parse_special_rank,
    relative_course_path,
    resolve_course_entries,
    row_entry_settings,
    row_special_entry,
    serialize_course_document,
    special_entry_report,
    special_entry_row,
    special_meter_text,
    special_pack_names,
    special_rank_hint,
    timed_attack_from_input,
    validate_course_fields,
    validate_course_title,
    verify_course_append,
    verify_course_write,
    validate_queue,
    write_course_bytes_atomically,
)
from itgmania_library.library_course_management import same_path
from itgmania_library.library_format import format_duration, number
from itgmania_library.library_geometry import (
    scale_pixels,
)
from itgmania_library.window_placement import WindowPlacement

# A bulk add (filtered rows or a playlist expansion) confirms before
# appending more than this many charts in one operation, so one
# misclick cannot queue an unfiltered library (Proposal 0035). The
# count is this operation's append, not the queue's resulting total:
# 100 adds unprompted, 101 prompts.
BULK_ADD_CONFIRM_THRESHOLD = 100

# How many unresolved playlist lines the status report lists before
# "and N more" (Proposal 0035); the ambiguity save dialog caps its
# listing the same way.
REPORT_LIST_LIMIT = 20

# Title typing reports the queue record after this pause, the
# search-refresh debounce precedent (Proposal 0042 section 4.3).
TITLE_REPORT_DEBOUNCE_MS = 200


class CourseBuilder:
    """The course-builder dialog and its chart queue.

    parent:         the main window (the dialog's parent)
    status:         the main window's status variable (set on save/append)
    button_factory: makes a themed button (LibraryApp._button)
    selected_rows:  callable returning the main table's selected chart rows
    library_rows:   callable returning every chart row in the loaded library
                    (the save-time ambiguity check compares the queue against it)

    The Proposal 0035 inputs are keyword-only, optional callables
    evaluated at click time (the builder is constructed before the
    filter and table exist); a missing input disables its button
    rather than removing it, so the layout never shifts:
    filtered_rows:      () -> filtered rows in table order (Add filtered)
    playlist_names:     () -> the loaded profile's playlist names
    playlist_records:   (name) -> ordered records, () absent, None unreadable
    chart_picks:        () -> (type_picks, difficulty_picks) from the filter
    chart_choices:      () -> (types, difficulties) for the ask dialog
    display_order_rows: () -> every library row in table sort order

    The Proposal 0040 inputs follow the same rule: a missing
    courses_dir_provider disables Manage courses… rather than
    removing it, and the pickers start wherever they last were.
    courses_dir_provider: () -> (path, source), the resolved
                        courses folder, evaluated at click time
    open_data_paths:    () -> None, or None; handed to the Manage
                        courses dialog for its "Set folder…"
                        affordance

    The Proposal 0042 inputs persist the fresh queue. Without
    report_queue, persistence is off and behaviour is exactly
    as before, saved_queue included (it is ignored rather than
    restored into a queue whose edits would go nowhere):
    saved_queue:    the raw settings record, or None
    report_queue:   (record or None) -> "" on success, else the
                    error text; None clears the record
    library_loaded: () -> whether a library load has completed;
                    without it an empty row list reads as not
                    loaded, as before
    """

    # The display scale factor (1.0 at 100% DPI): bare instances in tests
    # have no window to measure, so they read canonical units as-is.
    _dpi_scale = 1.0

    def __init__(self, parent, status, button_factory, selected_rows, library_rows,
                 saved_geometry=None, report_geometry=None, dpi_scale=1.0, *,
                 filtered_rows=None, playlist_names=None, playlist_records=None,
                 chart_picks=None, chart_choices=None, display_order_rows=None,
                 courses_dir_provider=None, open_data_paths=None,
                 saved_queue=None, report_queue=None,
                 library_loaded=None):
        self.parent = parent
        self._status = status
        self._button = button_factory
        self._selected_rows = selected_rows
        self._library_rows = library_rows
        self._filtered_rows = filtered_rows
        self._playlist_names = playlist_names
        self._playlist_records = playlist_records
        self._chart_picks = chart_picks
        self._chart_choices = chart_choices
        self._display_order_rows = display_order_rows
        self._courses_dir_provider = courses_dir_provider
        self._open_data_paths = open_data_paths
        # Fresh-queue persistence (Proposal 0042). The last
        # successfully persisted record is seeded from the raw
        # saved value and classified on first open; a failed
        # report leaves a three-state pending operation (None,
        # ("record", record), or ("clear", None)) that survives
        # the dialog closing and is authoritative on reopen.
        # _queue_seam_baseline is the encoded queue the refresh
        # seam last reported or restored, so a no-op refresh —
        # including one rendering a healed spelling — writes
        # nothing. Held rows are a selection pre-populated at
        # open, unpersisted until the first user change.
        self._saved_queue = saved_queue
        self._report_queue = report_queue
        self._library_loaded_cb = library_loaded
        self._queue_last_persisted = saved_queue
        self._queue_pending = None
        self._queue_pending_error = ""
        self._queue_seam_baseline = None
        self._queue_held = False
        self._queue_persistence_disabled = False
        self._queue_mutation_report = False
        self._queue_status_note = None
        self._suppress_title_report = False
        self._title_report_due = False
        self._title_debounce_id = None
        # The Manage courses dialog, built lazily on first use
        # against the builder window then open (Proposal 0040).
        self._management_dialog = None
        # Window geometry memory (issue #25, proposal 0003, proposal 0016): the
        # geometry to restore on open, and the callback that receives a new one
        # when the owner has moved or resized the window. Both are optional;
        # without them the window opens centered at the theme default and
        # reports nothing. The placement owns the saved value.
        self._placement = WindowPlacement(
            parent, dpi_scale, saved_geometry, report_geometry,
            min_size=theme.COURSE_BUILDER_MIN_SIZE)
        # The display scale factor (issue #51): 1.0 at 100% DPI, 1.5 at
        # 150%. Geometry and pixel sizes are stored in canonical 100%
        # units and scaled to physical pixels on open.
        self._dpi_scale = dpi_scale
        self.window = None
        self.entries: list[dict] = []
        self._last_removal = None  # [(index, row), ...] of the latest removal, for Undo remove (issue #85)
        self.title_var = None
        self.tree = None
        self.count_var = None
        # The dialog's own status line and validation preview
        # (Proposal 0035), built in open_dialog; the report text
        # persists until the next add replaces it.
        self._dialog_status_var = None
        self._status_text = None
        self._status_scroll = None
        self._status_width = None
        self._preview_labels = []
        self._buttons = {}
        self._move_menu = None
        self._course_menu = None
        self._save_button = None
        self._heading_var = None
        # Open-document state (Proposal 0036): at most one document
        # shell beside the queue, its current path, and the open/save
        # baselines dirty, external-change, changed-entries, and the
        # effect warning compare against. A fresh queue has none.
        self._document = None
        self._current_path = None
        self._baseline_bytes = None
        self._baseline_hash = None
        self._baseline_identities = ()
        self._effect_baseline = None
        # Retained effect-baseline state (Proposal 0039 stage 2):
        # the saved queue/details the baseline snapshot came from
        # and the deliberate Applies since open/save, replayed on
        # reload. Set and cleared with _effect_baseline.
        self._effect_baseline_rows = None
        self._effect_baseline_details = None
        self._effect_baseline_applies = []
        # Exact prospective-vs-intended differences the user
        # confirmed at validate, handed to the backstop
        # (Proposal 0043 stage 2); reset on every validate.
        self._confirmed_differences = ()
        self._next_identity = 0
        # Course details state (Proposal 0037): one value beside
        # the title, seeded at open, default for a fresh course.
        self._details = CourseDetails()
        self._details_dialog = None
        self._details_vars = {}
        self._details_browse_buttons = {}
        self._details_buttons = {}
        self._details_gain_entry = None
        # Entry settings state (Proposal 0038).
        self._entry_dialog = None
        self._entry_vars = {}
        self._entry_widgets = {}
        self._entry_buttons = {}
        self._entry_index = None
        # Add special state (Proposal 0041).
        self._special_menu = None
        self._special_dialog = None
        self._special_update = None
        self._special_kind = None
        self._special_vars = {}
        self._special_widgets = {}
        self._special_buttons = {}
        # The tint exists from construction so selection bookkeeping never meets
        # None (issue #92); open_dialog replaces it with one bound to the queue tree.
        self._tint = row_tints.SelectedRowTint(None)

    def _geometry_for_open(self):
        """The geometry string to open the dialog with (issue #25).

        The remembered geometry when it is still on screen, otherwise the
        theme default centered over the main window (Proposal 0016).
        """
        return self._placement.geometry_for_open(theme.COURSE_BUILDER_GEOMETRY)

    # --- Open-document state (Proposal 0036) -------------------------

    def _title_text(self):
        return self.title_var.get() if self.title_var is not None else ""

    # --- Fresh-queue persistence (Proposal 0042) ---------------------
    #
    # Two questions replace the old single dirty check for fresh
    # queues: _is_dirty asks whether closing would lose work
    # (a persisted fresh queue loses nothing; held pre-populated
    # rows alone are not work), and _would_erase_queue asks
    # whether New/Open would erase the persisted or pending
    # record (title alone counts, held rows alone do not). A
    # bare builder with no report_queue keeps the old answers
    # to both, prompts included.

    def _queue_persistence_enabled(self):
        return getattr(self, "_report_queue", None) is not None

    def _queue_persistence_working(self):
        """Enabled and not future-disabled for this session."""
        return self._queue_persistence_enabled() and not getattr(
            self, "_queue_persistence_disabled", False)

    def _queue_last(self):
        if hasattr(self, "_queue_last_persisted"):
            return self._queue_last_persisted
        return getattr(self, "_saved_queue", None)

    def _queue_pending_state(self):
        return getattr(self, "_queue_pending", None)

    def _encode_fresh_queue(self):
        return course_queue_record(
            self._title_text(),
            getattr(self, "_details", CourseDetails()),
            self.entries)

    @staticmethod
    def _queue_failure_note(record, error):
        if record is None:
            return ("Could not remove the saved course queue "
                    f"yet: {error}")
        return f"Could not save the course queue yet: {error}"

    def _report_queue_value(self, record):
        """Report one record (or None to clear); "" or the error.

        A report equal to the last successfully persisted
        record writes nothing and drops any pending operation:
        settings already holds exactly that record, so a stale
        pending write must not outlive the queue returning to
        it (record A persisted, B fails, Undo returns to A).
        Skipping the call, rather than relying on the settings
        store's dedup, keeps an unchanged queue from capturing
        unrelated live settings variables in a whole-file save.
        """
        if not self._queue_persistence_working():
            return ""
        self._queue_seam_baseline = record
        if record == self._queue_last():
            self._queue_pending = None
            self._queue_pending_error = ""
            self._clear_queue_failure_status()
            return ""
        error = self._report_queue(record) or ""
        if error:
            # The pending state is tagged, never a bare record:
            # a pending clear's payload is None, which must not
            # read as no pending operation on reopen.
            self._queue_pending = (
                ("clear", None) if record is None
                else ("record", record))
            self._queue_pending_error = error
        else:
            self._queue_last_persisted = record
            self._queue_pending = None
            self._queue_pending_error = ""
            self._clear_queue_failure_status()
        return error

    def _clear_queue_failure_status(self):
        """Drop a queue-save failure note success has overtaken.

        Remove/Undo/Duplicate set no status of their own, so a
        "could not save yet" note would otherwise stay on
        screen after a later report succeeds (PR #427 panel);
        the restore-time "not been saved yet" variants are
        the same warning in other words. The note is the
        status tail wherever it was appended, so keeping the
        text before the earliest marker keeps any add report.
        """
        self._queue_status_note = None
        var = getattr(self, "_dialog_status_var", None)
        if var is None:
            return
        try:
            text = var.get()
        except Exception:
            return
        if not isinstance(text, str):
            return
        markers = ("Could not save the course queue yet",
                   "Could not remove the saved course "
                   "queue yet",
                   "The saved course queue could not be "
                   "removed yet",
                   "It has not been saved yet",
                   "The restored queue has not been "
                   "saved yet")
        indices = [text.find(marker) for marker in markers]
        indices = [index for index in indices if index >= 0]
        if indices:
            self._set_dialog_status(
                text[:min(indices)].rstrip(),
                _append_queue_note=False)

    def _report_current_queue(self):
        """Report the fresh queue as it stands; "" or the error."""
        try:
            record = self._encode_fresh_queue()
        except ValueError as exc:
            return str(exc)
        return self._report_queue_value(record)

    def _explicit_clear_queue(self):
        """The transition clear (Open/Save/New), never the seam."""
        if not self._queue_persistence_working():
            return ""
        return self._report_queue_value(None)

    def _retry_pending_queue(self):
        pending = self._queue_pending_state()
        if pending is None \
                or not self._queue_persistence_working():
            return ""
        return self._report_queue_value(pending[1])

    def _note_queue_mutation(self):
        """A user change to the queue, before it refreshes.

        Clears the held flag, so the first change reports the
        whole queue including formerly held rows, and forces
        the refresh seam to report even when the encoded queue
        is unchanged (a same-value details apply still counts,
        and a pending write retries at the next mutation).
        """
        self._queue_held = False
        self._queue_mutation_report = True

    def _seam_report_queue(self):
        """The mutation seam, at the end of refresh_queue.

        Reports the fresh queue when a mutation path noted a
        change, or when the encoded queue moved from the seam
        baseline (a placeholder healing on reload). A no-op
        refresh reports nothing, held rows report nothing, and
        with a document open the seam does nothing — which is
        why Open/Save clear explicitly at the transition.
        """
        forced = getattr(self, "_queue_mutation_report", False)
        self._queue_mutation_report = False
        if not self._queue_persistence_working():
            return
        if getattr(self, "_document", None) is not None:
            return
        if getattr(self, "_queue_held", False):
            return
        try:
            record = self._encode_fresh_queue()
        except ValueError as exc:
            note = self._queue_failure_note(object(), str(exc))
            self._queue_status_note = note
            self._set_dialog_status(note, _append_queue_note=False)
            return
        if not forced and record == getattr(
                self, "_queue_seam_baseline", None):
            return
        error = self._report_queue_value(record)
        if error:
            # Show it now, and append it to the status the
            # mutation path sets after refreshing, so an add
            # report cannot overwrite the failure.
            note = self._queue_failure_note(record, error)
            self._queue_status_note = note
            self._set_dialog_status(note, _append_queue_note=False)

    # Title reporting: a write trace, debounced, flushed before
    # close, app exit, and every destructive transition.
    # Programmatic sets (restore, New, Open) are suppressed, a
    # title typed over a document reports nothing, and typing
    # is a first user change for held rows.

    def _set_title_programmatic(self, text):
        self._cancel_title_debounce()
        self._suppress_title_report = True
        try:
            if self.title_var is not None:
                self.title_var.set(text)
        finally:
            self._suppress_title_report = False

    def _title_var_written(self, *_args):
        if getattr(self, "_suppress_title_report", False):
            return
        if not self._queue_persistence_working():
            return
        if getattr(self, "_document", None) is not None:
            return
        self._queue_held = False
        self._title_report_due = True
        if getattr(self, "_title_debounce_id", None) is not None:
            self._cancel_title_after()
        window = getattr(self, "window", None)
        if window is not None:
            try:
                self._title_debounce_id = window.after(
                    TITLE_REPORT_DEBOUNCE_MS,
                    self._title_debounce_fired)
            except Exception:
                self._title_debounce_id = None

    def _cancel_title_after(self):
        after_id = getattr(self, "_title_debounce_id", None)
        self._title_debounce_id = None
        if after_id is None:
            return
        window = getattr(self, "window", None)
        if window is not None:
            try:
                window.after_cancel(after_id)
            except Exception:
                pass  # the window is already gone

    def _cancel_title_debounce(self):
        self._title_report_due = False
        self._cancel_title_after()

    def _title_debounce_fired(self):
        self._title_debounce_id = None
        self._flush_title_report()

    def _flush_title_report(self):
        if not getattr(self, "_title_report_due", False):
            return ""
        self._cancel_title_debounce()
        if not self._queue_persistence_working():
            return ""
        if getattr(self, "_document", None) is not None:
            return ""
        self._queue_held = False
        try:
            record = self._encode_fresh_queue()
        except ValueError as exc:
            error = str(exc)
            note = self._queue_failure_note(object(), error)
            self._queue_status_note = note
            self._set_dialog_status(note, _append_queue_note=False)
            return error
        error = self._report_queue_value(record)
        if error:
            note = self._queue_failure_note(record, error)
            self._queue_status_note = note
            self._set_dialog_status(note, _append_queue_note=False)
        return error

    def _document_dirty(self):
        document = getattr(self, "_document", None)
        if document is None:
            return False
        current = serialize_course_document(
            document, self.entries, self._title_text(),
            getattr(self, "_details", None))
        return current != self._baseline_bytes

    def _fresh_content(self):
        """Entries, non-default details, or any title text."""
        return bool(self.entries) or bool(self._title_text()) or (
            getattr(self, "_details", CourseDetails())
            != CourseDetails())

    def _is_dirty(self):
        """Whether closing would lose work (Proposals 0036/0042).

        A dirty document always would. A fresh queue would
        only when it cannot be saved: a bare builder (entries
        or non-default details, a title alone still not, as
        before) or a future-disabled session (title included,
        since none of it will be written). A persisted or
        pending fresh queue, and held rows alone, close
        silently; a pending write gets its own question.
        """
        if getattr(self, "_document", None) is not None:
            return self._document_dirty()
        if not self._queue_persistence_enabled():
            return bool(self.entries) or (
                getattr(self, "_details", CourseDetails())
                != CourseDetails())
        if getattr(self, "_queue_persistence_disabled", False):
            return self._fresh_content()
        return False

    def _would_erase_queue(self):
        """Whether New/Open would erase work (Proposal 0042).

        A dirty document, any fresh content in a bare or
        future-disabled session (the queue on screen is the
        only copy; a bare builder keeps its old title-alone
        answer), or a persisted or pending fresh record —
        title alone included, a queue whose first write failed
        included. Held rows alone, untouched, erase nothing.
        """
        if getattr(self, "_document", None) is not None:
            return self._document_dirty()
        if not self._queue_persistence_enabled():
            return bool(self.entries) or (
                getattr(self, "_details", CourseDetails())
                != CourseDetails())
        if getattr(self, "_queue_persistence_disabled", False):
            return self._fresh_content()
        pending = self._queue_pending_state()
        if pending is not None and pending[0] == "record":
            return True
        if pending is not None and pending[0] == "clear":
            # The record is already consumed (or malformed and
            # discarded); only held rows or nothing stand here.
            return False
        return self._queue_last() is not None

    def _discard_message(self, action):
        if getattr(self, "_current_path", None):
            name = os.path.basename(self._current_path)
            return (f"{action} discards the unsaved changes to "
                    f"{name}. Continue anyway?")
        queued = len(self.entries)
        details = getattr(self, "_details", CourseDetails()) \
            != CourseDetails()
        if not self._queue_persistence_enabled():
            # A bare builder keeps today's wording exactly.
            if details:
                if queued:
                    return (f"{action} discards the {queued} "
                            "queued chart(s) and the unsaved "
                            "course details. Continue anyway?")
                return (f"{action} discards the unsaved course "
                        "details. Continue anyway?")
            return (f"{action} discards the {queued} queued "
                    "chart(s). Continue anyway?")
        parts = []
        if queued:
            parts.append(f"the {queued} queued chart(s)")
        if self._title_text():
            parts.append("the course title")
        if details:
            parts.append("the unsaved course details")
        if not parts:
            parts.append("the saved course queue")
        if len(parts) == 1:
            named = parts[0]
        elif len(parts) == 2:
            named = f"{parts[0]} and {parts[1]}"
        else:
            named = ", ".join(parts[:-1]) + f", and {parts[-1]}"
        return (f"{action} discards {named}. Continue anyway?")

    def _confirm_discard(self, action):
        """Confirm New/Open erasing the queue or document."""
        self._flush_title_report()
        if not self._would_erase_queue():
            return True
        return messagebox.askyesno(
            "Discard course queue?", self._discard_message(action),
            parent=self.window)

    def _pending_close_message(self):
        pending = self._queue_pending_state()
        error = getattr(self, "_queue_pending_error", "")
        detail = f" ({error})" if error else ""
        if pending is not None and pending[0] == "clear":
            return (
                "The saved course queue could not be removed "
                f"yet{detail}. Closing keeps that removal "
                "pending: reopening the builder will not bring "
                "the old saved queue back, and removing it "
                "will be retried when the app quits. "
                "Close anyway?")
        return (
            "The course queue could not be saved yet"
            f"{detail}. Closing keeps it in the builder: "
            "reopening restores it, and saving will be retried "
            "when the app quits. Close anyway?")

    def _pending_exit_message(self):
        pending = self._queue_pending_state()
        error = getattr(self, "_queue_pending_error", "")
        detail = f" ({error})" if error else ""
        if pending is not None and pending[0] == "clear":
            return (
                "The saved course queue could not be removed "
                f"yet{detail}. Quitting anyway means the "
                "old saved queue will reappear at next open. "
                "Quit anyway?")
        return (
            "The course queue could not be saved yet"
            f"{detail}. Quitting anyway discards it; reopening "
            "later restores the last successfully saved queue. "
            "Quit anyway?")

    def _confirm_close(self, window):
        """The builder close sequence (Proposal 0042).

        Flush the title, retry a pending write before the
        geometry save, then ask the unsaved-work question and
        the pending-write question; agreeing to close keeps
        the pending write for reopen and app exit. Returns
        True when the window may be destroyed.
        """
        self._flush_title_report()
        self._retry_pending_queue()
        if self._is_dirty() and not messagebox.askyesno(
                "Discard course queue?",
                self._discard_message("Closing this window"),
                parent=window):
            return False
        if self._queue_pending_state() is not None \
                and not messagebox.askyesno(
                    "Course queue not saved yet",
                    self._pending_close_message(), parent=window):
            return False
        return True

    @staticmethod
    def _is_created_special(row):
        return row_special_entry(row) is not None

    def _row_identity(self, row):
        node = row.get("_course_entry")
        if node is not None:
            return ("entry", node.entry_id)
        if "_queue_id" in row:
            return ("queue", row["_queue_id"])
        return ("row", id(row))

    def _entries_changed(self):
        """Whether the entry sequence differs from the baseline.

        Compared by stable identity, so a library reload that
        re-resolves display rows never counts as a change.
        """
        if getattr(self, "_document", None) is None:
            return True
        current = tuple(self._row_identity(row) for row in self.entries)
        return current != self._baseline_identities

    def _fresh_identity(self):
        identity = self._next_identity
        self._next_identity += 1
        return identity

    def _prepare_added_rows(self, rows):
        """Rows about to enter the queue, with identities if needed.

        Charts added while a document is open carry a _queue_id from
        the same counter as entry ids, on a copy — library rows are
        never mutated. A fresh queue's rows stay as they are until a
        save assigns identities.
        """
        if getattr(self, "_document", None) is None:
            return list(rows)
        prepared = []
        for row in rows:
            if row.get("_course_entry") is not None \
                    or "_queue_id" in row:
                prepared.append(row)
            else:
                copied = dict(row)
                copied["_queue_id"] = self._fresh_identity()
                prepared.append(copied)
        return prepared

    def _assign_queue_ids(self):
        """Give every node-less row a _queue_id (at save).

        Saving never attaches nodes: rows stay node-less so append of
        the saved queue keeps working. Rows are copied before the key
        is set, so a library row shared with the table is not mutated.
        """
        prepared = []
        for row in self.entries:
            if row.get("_course_entry") is None \
                    and "_queue_id" not in row:
                row = dict(row)
                row["_queue_id"] = self._fresh_identity()
            prepared.append(row)
        self.entries = prepared

    @staticmethod
    def _copy_queue_rows(rows):
        """Shallow row copies for retained baseline state.

        Nodes and settings are shared frozen objects; the row
        dictionaries are the copies, so later queue edits (which
        replace rows) cannot reach the retained queue. A node-less
        row with no _queue_id is identified by id(row) in effect
        snapshots, so it is retained as the same object — copying
        it would change its identity and orphan its baseline
        entry. Save paths assign queue ids before _rebaseline, so
        saved rows always carry a stable identity.
        """
        return [dict(row)
                if row.get("_course_entry") is not None
                or "_queue_id" in row else row
                for row in rows]

    def _clear_effect_baseline(self):
        """Drop the effect baseline and its retained state."""
        self._effect_baseline = None
        self._effect_baseline_rows = None
        self._effect_baseline_details = None
        self._effect_baseline_applies = []

    def _rebaseline(self, data, path):
        """Record the open/save baselines for the current queue."""
        self._current_path = path
        self._baseline_bytes = data
        self._baseline_hash = hashlib.sha256(data).hexdigest()
        self._baseline_identities = tuple(
            self._row_identity(row) for row in self.entries)
        if self._document is not None:
            details = getattr(self, "_details", None)
            self._effect_baseline = effect_snapshot(
                self._document, self.entries, details)
            # The saved queue/details the snapshot came from,
            # retained immutably for reload replay, with no
            # deliberate Applies yet (Proposal 0039 stage 2).
            # The save paths' position-0 fold and queue-id
            # assignment already ran, so retained rows carry
            # final identities and folded settings.
            self._effect_baseline_rows = self._copy_queue_rows(
                self.entries)
            self._effect_baseline_details = details
            self._effect_baseline_applies = []
        else:
            self._clear_effect_baseline()
        self._update_heading_and_save_button()

    def _reload_confirmed_save(self, data):
        """Re-read a just-saved file into the queue.

        Only after a confirmed reading difference
        (Proposal 0043 stage 2, PR #437 panel): the saved
        reading is then not the queue that was shown -- an
        inert directive a reorder activated is a real
        entry now, a lost entry is gone, a trimmed
        difficulty reads as trimmed -- so the queue,
        document, details, and title are re-seeded from
        the exact bytes written, as opening the file
        would seed them. Without this the activated entry
        stayed invisible and moving the entry back made
        it inert again with no prompt. Returns False,
        leaving the queue as it was, if the bytes do not
        re-read as a course; the write already succeeded,
        so a re-read failure must not fail the save.
        """
        if not getattr(self, "_confirmed_differences", ()):
            return False
        try:
            document, nodes = parse_course_document(data)
        except (UnicodeError, ValueError):
            return False
        self._document = document
        self._details = document.details
        self.entries = resolve_course_entries(
            nodes, self._library_rows())
        self._last_removal = None
        self._next_identity = max(
            [node.entry_id for node in nodes], default=-1) + 1
        self._set_title_programmatic(document.title)
        return True

    def _detach_document(self):
        self._document = None
        self._current_path = None
        self._baseline_bytes = None
        self._baseline_hash = None
        self._baseline_identities = ()
        self._clear_effect_baseline()
        self._update_heading_and_save_button()

    def _update_heading_and_save_button(self):
        if getattr(self, "_heading_var", None) is not None:
            if self._current_path:
                self._heading_var.set(
                    os.path.basename(self._current_path))
            else:
                self._heading_var.set("Build a new course")
        button = getattr(self, "_save_button", None)
        if button is not None:
            label = "Save" if self._current_path else "Save new .CRS…"
            button.configure(text=label)
            self._buttons.pop("Save", None)
            self._buttons.pop("Save new .CRS…", None)
            self._buttons[label] = button

    def _refresh_course_menu_state(self):
        # Entry settings enablement is evaluated at popup time
        # against the current selection (Proposal 0038): no
        # selection-change binding exists for menu state. Split
        # from posting so tests can assert enablement without
        # tk_popup, which blocks on Windows until dismissed.
        # Manage courses… follows its provider the same way
        # (Proposal 0040): disabled, never removed, when the
        # builder was built without one.
        selected = self._selected_indices() if self.tree else []
        self._course_menu.entryconfigure(
            2, state="normal"
            if getattr(self, "_courses_dir_provider", None)
            is not None else "disabled")
        self._course_menu.entryconfigure(
            4, state="normal" if len(selected) == 1 else "disabled")

    def _popup_special_menu(self):
        button = self._buttons["Add special ▾"]
        self._special_menu.tk_popup(
            button.winfo_rootx(),
            button.winfo_rooty() + button.winfo_height())

    def _popup_course_menu(self):
        self._refresh_course_menu_state()
        button = self._buttons["Course ▾"]
        self._course_menu.tk_popup(
            button.winfo_rootx(),
            button.winfo_rooty() + button.winfo_height())

    def _library_loaded(self):
        """Whether a library load has completed (Proposal 0042).

        Without the callable an empty row list reads as not
        loaded, as before; with it, a loaded-empty library
        counts stale rows and a not-yet-loaded one does not
        report every restored chart stale.
        """
        loaded_cb = getattr(self, "_library_loaded_cb", None)
        if loaded_cb is not None:
            return bool(loaded_cb())
        return bool(self._library_rows())

    def _restore_saved_queue(self):
        """Restore the fresh queue on open; the status note.

        The source is the pending state when one is outstanding
        (a pending record restores, a pending clear restores
        nothing), else the last persisted record — the raw
        saved value on first open, classified here. A future
        record disables persistence for the session, clears
        included, and the builder opens empty; a malformed
        record is discarded and its clear reported through the
        pending-write path. The selection pre-populates only
        an empty restored queue, held unpersisted until the
        first user change (future-disabled: unheld, unsaved
        fresh content). Restoring rewrites nothing: the seam
        baseline is the encoded restored queue, held rows
        excluded, so the restore render reports nothing and a
        healed spelling reaches settings on the next mutation.
        """
        pending = self._queue_pending_state()
        if pending is not None and pending[0] == "record":
            value = pending[1]
        elif pending is not None and pending[0] == "clear":
            value = None
        else:
            value = self._queue_last()
        title, details, entries, status, placeholders = \
            decode_course_queue(value, self._library_rows())
        notes = []
        self._queue_held = False
        if status == "future":
            self._queue_persistence_disabled = True
            self._queue_last_persisted = value
            self._queue_seam_baseline = None
            title, details, entries = "", CourseDetails(), []
            notes.append(
                "The saved course queue was made by a newer "
                "version and was left untouched; queue changes "
                "will not be saved in this session.")
        else:
            self._queue_persistence_disabled = False
            if status == "malformed":
                self._queue_last_persisted = value
                self._queue_seam_baseline = None
                title, details, entries = "", CourseDetails(), []
                notes.append(
                    "Saved course queue could not be read and "
                    "was discarded.")
                error = self._explicit_clear_queue()
                if error:
                    notes.append(self._queue_failure_note(
                        None, error))
            elif pending is not None and pending[0] == "clear":
                self._queue_seam_baseline = None
                notes.append(
                    "The saved course queue could not be "
                    "removed yet; the old saved queue stays "
                    "removed.")
            elif status == "restored":
                # The baseline is the encoded restored queue:
                # healed spellings and dropped unknown keys do
                # not rewrite the record on a no-op refresh.
                self._queue_seam_baseline = course_queue_record(
                    title, details, entries)
            else:  # absent
                self._queue_seam_baseline = None
        self.entries = list(entries)
        self._details = details
        self._set_title_programmatic(title)
        restored_parts = []
        if status == "restored" and title:
            restored_parts.append("title")
        if status == "restored" \
                and details != CourseDetails():
            restored_parts.append("details")
        restored_note = (
            "Restored the saved course "
            + " and ".join(restored_parts) + "."
            if restored_parts else "")
        selected = list(self._selected_rows())
        if not self.entries and selected:
            self.entries.extend(
                self._prepare_added_rows(selected))
            self._last_removal = None
            if self._queue_persistence_working():
                self._queue_held = True
                if restored_note:
                    notes.append(restored_note)
                if pending is not None \
                        and pending[0] == "record":
                    notes.append(
                        "The restored queue has not been "
                        "saved yet.")
                notes.append(
                    "Selection added to the queue; it will be "
                    "saved when the queue is first changed.")
            else:
                notes.append("Selection added to the queue.")
        elif self.entries and status == "restored":
            count = len(self.entries)
            if selected:
                notes.append(
                    f"Restored saved queue ({count} entries); "
                    "selection not added.")
            else:
                notes.append(
                    f"Restored saved queue ({count} entries).")
            if placeholders and self._library_loaded():
                # Before any load every entry is unmatched by
                # construction; the count would be false the
                # moment the library arrives (PR #427 panel).
                notes.append(
                    f"{placeholders} "
                    f"entr{'y' if placeholders == 1 else 'ies'} "
                    "could not be matched to the library.")
            if pending is not None and pending[0] == "record":
                notes.append(
                    "It has not been saved yet.")
        elif restored_note:
            notes.append(restored_note)
            if pending is not None and pending[0] == "record":
                notes.append("It has not been saved yet.")
        return " ".join(notes)

    def open_dialog(self):
        if self.window is not None and self.window.winfo_exists():
            self.window.lift()
            self.window.focus_force()
            return

        # A title debounce from the previous window must not
        # report over the queue this open restores.
        self._cancel_title_debounce()
        window = tk.Toplevel(self.parent)
        self.window = window
        window.title("Build a course")
        window.geometry(self._geometry_for_open())
        window.minsize(scale_pixels(theme.COURSE_BUILDER_MIN_SIZE[0], self._dpi_scale),
                          scale_pixels(theme.COURSE_BUILDER_MIN_SIZE[1], self._dpi_scale))
        window.configure(bg=theme.BG_WINDOW)
        window.transient(self.parent)
        self.entries: list[dict] = []
        self._last_removal = None  # a reopened window starts a fresh queue, with nothing to undo
        # A reopened builder can never Save a fresh selection over the
        # previous file (Proposal 0036).
        self._document = None
        self._current_path = None
        self._baseline_bytes = None
        self._baseline_hash = None
        self._baseline_identities = ()
        self._clear_effect_baseline()
        self._details = CourseDetails()
        self._queue_held = False
        self._queue_mutation_report = False
        self._entry_dialog = None
        self._special_dialog = None
        # The management dialog is parented to the builder window,
        # which is recreated here, so it is rebuilt lazily against
        # the new window (Proposal 0040).
        self._management_dialog = None

        side_pad = scale_pixels(12, self._dpi_scale)
        self._heading_var = tk.StringVar(value="Build a new course")
        tk.Label(window, textvariable=self._heading_var,
                 fg=theme.TEXT_TITLE,
                 bg=theme.BG_WINDOW, font=theme.FONT_COURSE_TITLE).pack(
                     anchor="w", padx=side_pad,
                     pady=(scale_pixels(4, self._dpi_scale),
                           scale_pixels(2, self._dpi_scale)))
        tk.Label(window,
                 text="Select charts in the library, then add them "
                      "here and arrange the course order.",
                 fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(
                     anchor="w", padx=side_pad,
                     pady=(0, scale_pixels(2, self._dpi_scale)))

        title_row = tk.Frame(
            window, bg=theme.BG_WINDOW,
            padx=scale_pixels(18, self._dpi_scale))
        title_row.pack(
            fill="x", pady=(0, scale_pixels(2, self._dpi_scale)))
        tk.Label(title_row, text="Course title", width=13,
                 anchor="w", fg=theme.TEXT_FIELD_LABEL,
                 bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(side="left")
        self.title_var = tk.StringVar()
        self.title_var.trace_add("write", self._title_var_written)
        tk.Entry(title_row, textvariable=self.title_var,
                 bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
                 insertbackground=theme.CURSOR, relief="flat",
                 font=theme.FONT_ENTRY_LARGE,
                 highlightthickness=scale_pixels(
                     1, self._dpi_scale),
                 highlightbackground=theme.BORDER,
                 highlightcolor=theme.ACCENT).pack(
                     side="left", fill="x", expand=True)

        # The queue and everything under it (Proposal 0035). The
        # controls, preview and status line pack from the bottom
        # BEFORE the queue, so at the 720x440 minimum the queue
        # shrinks and every control keeps its requested size —
        # packing the queue first is what used to lose the buttons
        # at minimum size. Pack order from the bottom: status line,
        # preview, row 2, row 1, then the expanding queue last, so
        # row 1 ends up above row 2 and both above the preview.
        queue_frame = tk.Frame(window, bg=theme.BG_WINDOW)
        columns = ("Pack", "Title", "Type", "Difficulty",
                   "Settings", "Meter", "Time")
        self.tree = ttk.Treeview(
            queue_frame, columns=columns, show="headings",
            selectmode="extended")
        # Seven columns wholly inside the 720px minimum viewport
        # (Proposal 0038): 645px requested, Title stretches.
        widths = {"Pack": 100, "Title": 150, "Type": 75,
                  "Difficulty": 85, "Settings": 120,
                  "Meter": 55, "Time": 60}
        minwidths = {"Pack": 90, "Title": 120, "Type": 75,
                     "Difficulty": 85, "Settings": 110,
                     "Meter": 55, "Time": 60}
        for column in columns:
            self.tree.heading(column, text=column)
            self.tree.column(
                column,
                width=scale_pixels(widths[column], self._dpi_scale),
                minwidth=scale_pixels(
                    minwidths[column], self._dpi_scale),
                stretch=column == "Title",
                anchor="w" if column in (
                    "Pack", "Title", "Settings") else "center")
        queue_scroll = ttk.Scrollbar(queue_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=queue_scroll.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        queue_scroll.grid(row=0, column=1, sticky="ns")
        queue_frame.grid_rowconfigure(0, weight=1)
        queue_frame.grid_columnconfigure(0, weight=1)
        # Difficulty tints and the white selected-row tag, shared with the song table (row_tints).
        row_tints.configure_tree_tags(self.tree)
        self._tint = row_tints.SelectedRowTint(self.tree)  # a new tree starts with no rows selected
        self.tree.bind("<<TreeviewSelect>>", self._tint.on_select)
        # The Remove button has keyboard equivalents while the queue has focus.
        self.tree.bind("<Delete>", self._remove_on_key)
        self.tree.bind("<BackSpace>", self._remove_on_key)
        # So does Undo remove. Tk names the key "z" or "Z" depending on Caps Lock (and Shift),
        # so both are bound; without the second, Ctrl+Z does nothing while Caps Lock is on.
        self.tree.bind("<Control-z>", self._undo_on_key)
        self.tree.bind("<Control-Z>", self._undo_on_key)
        # Entry settings routes (Proposal 0038).
        self.tree.bind("<Double-Button-1>", self._entry_settings_on_click)
        self.tree.bind("<Button-3>", self._entry_settings_on_click)
        self.tree.bind("<Button-2>", self._entry_settings_on_click)
        self.tree.bind("<Return>", self._entry_settings_on_return)

        gap = scale_pixels(6, self._dpi_scale)
        self._buttons = {}

        def make_button(parent, text, command, primary=False, enabled=True):
            button = self._button(parent, text, command, primary=primary)
            if not enabled:
                button.configure(state="disabled")
            self._buttons[text] = button
            return button

        # Row 1: the three add sources, then the save actions.
        row1 = tk.Frame(window, bg=theme.BG_WINDOW, padx=side_pad,
                        pady=scale_pixels(1, self._dpi_scale))
        make_button(row1, "Add selected charts", self.add_selected,
                    primary=True).pack(side="left")
        make_button(row1, "Add filtered", self.add_filtered,
                    enabled=self._filtered_rows is not None).pack(
                        side="left", padx=(gap, 0))
        playlist_ready = all(callback is not None for callback in (
            self._playlist_names, self._playlist_records,
            self._chart_picks, self._chart_choices,
            self._display_order_rows))
        make_button(row1, "Add playlist…", self.add_playlist,
                    enabled=playlist_ready).pack(side="left", padx=(gap, 0))
        # Add special ▾ (Proposal 0041): always enabled — a
        # random or ranked entry needs no library, and only
        # the pack item needs packs, which its dialog reports.
        self._special_menu = tk.Menu(window, tearoff=0)
        for label, kind in (
                ("Random song…", "random"),
                ("Random from pack…", "pack-random")):
            self._special_menu.add_command(
                label=label,
                command=lambda kind=kind:
                    self.open_add_special(kind))
        self._special_menu.add_separator()
        for label, kind in (
                ("Most played…", "most-played"),
                ("Least played…", "least-played"),
                ("Best grades…", "best-grades"),
                ("Worst grades…", "worst-grades")):
            self._special_menu.add_command(
                label=label,
                command=lambda kind=kind:
                    self.open_add_special(kind))
        make_button(row1, "Add special ▾",
                    self._popup_special_menu).pack(
                        side="left", padx=(gap, 0))
        # Course ▾ plus one primary save button (Proposal 0036): row 1
        # has no room for Open/Save/Save-as as three more buttons at
        # the minimum size. The primary label follows whether a file
        # is open; the menu follows the Move to ▾ precedent.
        self._course_menu = tk.Menu(window, tearoff=0)
        self._course_menu.add_command(
            label="New course", command=self.new_course)
        self._course_menu.add_command(
            label="Open…", command=self.open_course)
        self._course_menu.add_command(
            label="Manage courses…",
            command=self.open_course_management,
            state="normal"
            if self._courses_dir_provider is not None
            else "disabled")
        self._course_menu.add_command(
            label="Course details…", command=self.open_course_details)
        self._course_menu.add_command(
            label="Entry settings…", command=self.open_entry_settings)
        self._course_menu.add_separator()
        self._course_menu.add_command(
            label="Save", command=self.save_course)
        self._course_menu.add_command(
            label="Save as…", command=self.save_as)
        self._course_menu.add_separator()
        self._course_menu.add_command(
            label="Append to .CRS…", command=self.append_to_existing)
        self._save_button = make_button(
            row1, "Save new .CRS…", self.save_course, primary=True)
        self._save_button.pack(side="right")
        make_button(row1, "Course ▾", self._popup_course_menu).pack(
            side="right", padx=(0, gap))

        # Row 2: queue editing. Move to top/bottom live in a menu:
        # as two buttons the row measured wider than the minimum
        # window (Proposal 0035).
        row2 = tk.Frame(window, bg=theme.BG_WINDOW, padx=side_pad,
                        pady=scale_pixels(1, self._dpi_scale))
        make_button(row2, "Remove", self.remove_entries).pack(side="left")
        make_button(row2, "Undo remove", self.undo_remove).pack(
            side="left", padx=(gap, 0))
        make_button(row2, "Duplicate", self.duplicate_entries).pack(
            side="left", padx=(gap, 0))
        make_button(row2, "Move up", lambda: self.move_entry(-1)).pack(
            side="left", padx=(gap, 0))
        make_button(row2, "Move down", lambda: self.move_entry(1)).pack(
            side="left", padx=(gap, 0))
        self._move_menu = tk.Menu(window, tearoff=0)
        self._move_menu.add_command(
            label="Move to top", command=lambda: self.move_to_end(True))
        self._move_menu.add_command(
            label="Move to bottom",
            command=lambda: self.move_to_end(False))
        make_button(row2, "Move to ▾", self._popup_move_menu).pack(
            side="left", padx=(gap, 0))
        make_button(row2, "Clear", self.clear_queue).pack(
            side="left", padx=(gap, 0))

        # The validation preview: the summary line plus issue lines,
        # capped at four lines total and reserving that full height
        # whether or not every line is used, so the queue does not
        # jump as issues come and go (Proposal 0035).
        preview = tk.Frame(window, bg=theme.BG_WINDOW, padx=side_pad)
        self.count_var = tk.StringVar(value="0 charts · 0:00 total")
        summary = tk.Label(preview, textvariable=self.count_var,
                           fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                           font=theme.FONT_SMALL, anchor="w")
        summary.pack(fill="x")
        self._preview_labels = []
        for _ in range(3):
            label = tk.Label(preview, text="", fg=theme.TEXT_MUTED,
                             bg=theme.BG_WINDOW, font=theme.FONT_SMALL,
                             anchor="w")
            label.pack(fill="x")
            self._preview_labels.append(label)

        # The dialog's own status report: add reports land here, where
        # the builder cannot cover them, not in the main window's
        # status variable and not in a message box (Proposal 0035).
        # A read-only text box capped at three lines with a scrollbar:
        # a long "Not matched" list scrolls inside it instead of
        # growing until it pushes the add/save buttons off the
        # minimum-size window (PR #390 panel).
        self._dialog_status_var = tk.StringVar(value="")
        status_frame = tk.Frame(window, bg=theme.BG_WINDOW)
        status_text = tk.Text(
            status_frame, height=1, wrap="word",
            fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
            font=theme.FONT_SMALL, relief="flat", borderwidth=0,
            highlightthickness=0, padx=0, pady=0,
            insertwidth=0, takefocus=0)
        status_scroll = ttk.Scrollbar(
            status_frame, orient="vertical", command=status_text.yview)
        status_text.configure(yscrollcommand=status_scroll.set,
                              state="disabled")
        # Pack the text and place the scrollbar over a reserved
        # gutter: sharing a grid row let the scrollbar's requested
        # height centre and clip the text inside the capped frame
        # (PR #390 Revision 1 panel). The gutter stays reserved
        # when the scrollbar is hidden, so wrapping does not
        # change as it comes and goes.
        status_text.pack(
            fill="x", padx=(0, scale_pixels(18, self._dpi_scale)))
        self._status_text = status_text
        self._status_scroll = status_scroll
        self._status_frame = status_frame
        self._status_width = None
        # A report set in a wide window wraps to fewer lines than
        # the same report narrowed; recount when the width moves.
        status_text.bind("<Configure>", self._status_resized)

        status_frame.pack(side="bottom", fill="x", padx=side_pad,
                          pady=(0, scale_pixels(4, self._dpi_scale)))
        preview.pack(side="bottom", fill="x")
        row2.pack(side="bottom", fill="x")
        row1.pack(side="bottom", fill="x")
        queue_frame.pack(fill="both", expand=True, padx=side_pad)

        def _close(_event=None):
            # Closing prompts only when work would be lost
            # (Proposals 0036/0042): a persisted fresh queue and
            # a clean opened course close silently; a pending
            # write is retried first and kept if still failing.
            if not self._confirm_close(window):
                return "break"
            self.save_window_geometry()
            window.destroy()
            return "break"

        window.bind("<Escape>", _close)
        # The X button gets the same discard prompt as Escape.
        window.protocol("WM_DELETE_WINDOW", _close)
        # A new window does not always take keyboard focus by itself (seen on Windows);
        # without this, Escape would go to the main window instead of closing this one.
        window.focus_force()
        self._placement.record_opening(window)

        if not self._queue_persistence_enabled():
            self._refresh_preview()  # the preview shows even with an empty queue
            self.add_selected()
            return
        note = self._restore_saved_queue()
        # Render under the seam baseline the restore set, so
        # opening is never itself a settings save, then put
        # the restore note where an add report would land.
        self.refresh_queue()
        if note:
            self._set_dialog_status(note)

    @staticmethod
    def _kept_entries_and_selection(entries, selected, keep):
        """Entries passing keep, with selection remapped.

        A reload that removes previous-library charts must not
        drop the selection of a special entry it keeps: its
        position shifts, so the old indices are translated
        through the filter rather than reused or cleared.
        """
        kept = []
        remapped = []
        for index, row in enumerate(entries):
            if keep(row):
                if index in selected:
                    remapped.append(len(kept))
                kept.append(row)
        return kept, remapped

    def _refresh_special_dialog(self):
        """Re-read the library into an open Add special dialog.

        The dialog snapshots its pack choices (and rank hint)
        when it opens, but a library reload can land while it
        is open: without this the picker still offers a pack
        the reload removed and cannot offer one it added. A
        chosen pack that vanished is cleared, which disables
        Add until another is chosen; the no-packs note follows
        the new list either way.
        """
        dialog = getattr(self, "_special_dialog", None)
        if dialog is None:
            return
        try:
            if not dialog.winfo_exists():
                return
        except Exception:
            return
        if getattr(self, "_special_kind", None) == "pack-random":
            packs = special_pack_names(self._library_rows())
            pack_box = self._special_widgets.get("pack")
            if pack_box is not None:
                pack_box.configure(values=packs)
            if self._special_vars["pack"].get() not in packs:
                self._special_vars["pack"].set("")
            note = self._special_widgets.get("no_packs")
            if note is not None:
                if packs:
                    note.grid_remove()
                else:
                    note.grid(
                        row=self._special_pack_note_row, column=0,
                        columnspan=2, sticky="w",
                        pady=(0, scale_pixels(
                            6, self._dpi_scale)))
        update = getattr(self, "_special_update", None)
        if update is not None:
            update()

    def _heal_last_removal(self, library_rows):
        """Re-resolve the undo snapshot against a new library.

        A removed placeholder whose chart returned comes back
        healed, a removed ordinary row takes the refreshed
        display fields of its exact-identity library row
        (settings and queue id carried), and a row whose
        identity is gone returns as it was, so Undo never
        restores pre-reload details (Proposal 0042).
        """
        if not self._last_removal:
            return
        indices = [index for index, _row in self._last_removal]
        rows = [row for _index, row in self._last_removal]
        healed = heal_queue_placeholders(rows, library_rows)
        by_identity = {}
        for library_row in library_rows:
            by_identity.setdefault(
                chart_identity(library_row),
                library_row)
        resolved = []
        for original, row in zip(rows, healed):
            if original.get("_restored_placeholder") \
                    or original.get("_course_entry") is not None \
                    or self._is_created_special(original):
                resolved.append(row)
                continue
            match = by_identity.get(
                chart_identity(original))
            if match is None:
                resolved.append(row)
                continue
            refreshed = dict(match)
            refreshed.pop("_restored_placeholder", None)
            refreshed.pop("_special_entry", None)
            refreshed.pop("_course_entry", None)
            if "_entry_settings" in original:
                refreshed["_entry_settings"] = \
                    original["_entry_settings"]
            else:
                refreshed.pop("_entry_settings", None)
            if "_queue_id" in original:
                refreshed["_queue_id"] = original["_queue_id"]
            else:
                refreshed.pop("_queue_id", None)
            resolved.append(refreshed)
        self._last_removal = list(zip(indices, resolved))

    def _placeholder_healing_note(self, before):
        """Status text for placeholders after a reload.

        The remaining unmatched count — including when none
        healed, since the reload is when the count first
        becomes knowable if restore ran before any load — or
        the matched note when all healed, so a restore-time
        count does not stay on screen after the library
        arrives (PR #427 panel). A still-pending write's
        failure note rides along: the reload seam does not
        retry an unchanged record, and this status must not
        silently replace the failure warning.
        """
        if not before:
            return None
        remaining = sum(
            1 for row in self.entries
            if row.get("_restored_placeholder"))
        if not remaining:
            note = "Restored entries matched to the library."
        else:
            note = (
                f"{remaining} "
                f"entr{'y' if remaining == 1 else 'ies'} "
                "could not be matched to the library.")
        pending = self._queue_pending_state()
        if pending is not None:
            error = getattr(self, "_queue_pending_error", "")
            if error:
                note += " " + self._queue_failure_note(
                    pending[1], error)
        return note

    def on_library_reloaded(self):
        """Ask what to do with the queue after the main window loads a fresh library.

        The queued rows came from the previous library, so if it changed they may
        no longer match what a save would suggest. The owner's choice (issue #82,
        option 1) is to ask here, at reload time; agreeing clears the queue so it
        can be rebuilt from the new library. Called by LibraryApp after a load;
        does nothing unless the dialog is open. With an empty queue there is
        nothing to ask about, but a removal remembered for Undo remove still holds
        rows from the previous library, so it is forgotten here. Restored
        placeholder rows heal first and are never asked about (Proposal 0042).

        With a document open (Proposal 0036) the node-carrying entries
        are file text, not library rows: they re-resolve silently,
        entry ids kept, and only node-less rows from the old library
        are asked about, those rows only. Created special entries
        (Proposal 0041) are not previous-library charts either:
        neither branch counts or removes them, and a fresh queue
        of only special entries reloads silently.
        """
        if self.window is None or not self.window.winfo_exists():
            return
        self._refresh_special_dialog()
        if getattr(self, "_document", None) is not None:
            self._reload_with_document()
            return
        # Placeholders retry first, healed or not, and are
        # excluded from the prompt by position — healing
        # clears the flag, so remember which rows they were
        # before it runs (Proposal 0042). They just matched
        # the new library or are still waiting for it; neither
        # is a previous-library chart the prompt exists for.
        library_rows = self._library_rows()
        placeholder_at = {
            index for index, row in enumerate(self.entries)
            if row.get("_restored_placeholder")}
        self.entries = heal_queue_placeholders(
            self.entries, library_rows)
        concrete = [row for index, row in enumerate(self.entries)
                    if index not in placeholder_at
                    and row.get("_course_entry") is None
                    and not self._is_created_special(row)]
        if not concrete:
            # No prompt. With only specials and placeholders
            # queued, the undo snapshot heals instead of being
            # forgotten; an empty queue still forgets it, as
            # before. The refresh runs either way, so a
            # pack-vanished note can appear (Proposal 0041)
            # and a healed placeholder reports through the seam.
            if self.entries:
                self._heal_last_removal(library_rows)
            else:
                self._last_removal = None
            self.refresh_queue(self._selected_indices())
            note = self._placeholder_healing_note(
                len(placeholder_at))
            if note:
                self._set_dialog_status(note)
            return
        queued = len(concrete)
        has_special = any(self._is_created_special(row)
                          for row in self.entries)
        kept = []
        if has_special:
            kept.append("Special entries are kept.")
        if placeholder_at:
            kept.append(
                "Restored placeholder entries are kept.")
        question = (
            "Clear the queued chart(s) so they can be rebuilt "
            "from the reloaded library?")
        if kept:
            question += " " + " ".join(kept)
        # Either answer is a first user change for held rows
        # and reports the resulting queue (Proposal 0042).
        if messagebox.askyesno(
                "Library reloaded",
                f"The library was reloaded while a course is being built. The {queued} queued "
                "chart(s) came from the previous library and may no longer match it.\n\n"
                + question,
                parent=self.window):
            selected_before = self._selected_indices()
            entries = []
            selected = []
            for index, row in enumerate(self.entries):
                if index in placeholder_at \
                        or row.get("_course_entry") is not None \
                        or self._is_created_special(row):
                    if index in selected_before:
                        selected.append(len(entries))
                    entries.append(row)
            self.entries = entries
            self._last_removal = None  # the remembered removal belonged to the cleared queue
            if not has_special and not placeholder_at:
                self._detach_document()
            self._note_queue_mutation()
            self.refresh_queue(selected)
        else:
            # Keeping the queue still refreshes (Proposal 0035), so
            # entries the reload made stale show in the preview at
            # once, with the selection preserved; the remembered
            # removal heals against the new library and stays
            # undoable (Proposal 0042).
            self._heal_last_removal(library_rows)
            self._note_queue_mutation()
            self.refresh_queue(self._selected_indices())
        note = self._placeholder_healing_note(
            len(placeholder_at))
        if note:
            self._set_dialog_status(note)

    def _reresolve_queue(self, rows, index, library_rows=()):
        """One queue re-resolved against a library index.

        Node rows re-resolve through resolve_course_entries with
        entry settings restored by entry id, so a classification
        change never resets an edit (0038); node-less rows carry
        over verbatim (copied when they carry a stable queue id,
        the same object when id(row) is their identity). The
        current queue, the saved baseline queue, and every
        recorded Apply queue all pass through here on reload, so
        they are read under exactly the same rules (0039 stage 2).
        Flagged placeholder rows saved into the course heal here
        too (Proposal 0042), in every queue alike, so baseline
        and current heal under the same library and a reload
        alone warns about nothing; a heal that respells the
        Course path or Difficulty changes the serialized
        document, which is what marks it dirty.
        """
        rows = heal_queue_placeholders(rows, library_rows)
        nodes = [row["_course_entry"] for row in rows
                 if row.get("_course_entry") is not None]
        saved_settings = {
            row["_course_entry"].entry_id:
                row_entry_settings(row)
            for row in rows
            if row.get("_course_entry") is not None
            and row["_course_entry"].kind == "song"}
        resolved_by_id = {
            row["_course_entry"].entry_id: row
            for row in resolve_course_entries(nodes, index=index)}
        reresolved = []
        for row in rows:
            node = row.get("_course_entry")
            if node is None:
                reresolved.append(
                    dict(row) if "_queue_id" in row else row)
                continue
            new_row = dict(resolved_by_id[node.entry_id])
            if node.entry_id in saved_settings:
                new_row["_entry_settings"] = saved_settings[
                    node.entry_id]
            reresolved.append(new_row)
        return reresolved

    def _reload_with_document(self):
        """Library reload with a document open (Proposal 0036).

        The effect baseline is the queue as last opened or saved,
        re-resolved under the reloaded library, with each
        deliberate Apply's adjustment to it replayed in order
        (Proposal 0039 stage 2, issue #407). Comparing current
        and baseline under the same library means a reload alone
        warns about nothing, an edit whose effect a missing song
        hid still warns when the song appears, and an edit the
        new library makes neutral stops warning. The retained
        queues are replaced by their re-resolved forms, so a
        second reload starts from the state the first produced.
        Everything is computed before anything is assigned, and
        the re-baseline runs before the node-less prompt, so
        agreeing to remove those rows still compares as an edit:
        the saved queue keeps them.
        """
        self._last_removal = None  # undo must not restore old-library rows
        selected = self._selected_indices()
        details = getattr(self, "_details", None)
        baseline = getattr(self, "_effect_baseline", None)
        saved_rows = getattr(self, "_effect_baseline_rows", None)
        saved_details = getattr(
            self, "_effect_baseline_details", None)
        applies = getattr(self, "_effect_baseline_applies", [])
        # One library index for every queue this reload
        # re-resolves, however many Apply records replay.
        library_rows = self._library_rows()
        index = course_library_index(library_rows)
        # Remember the placeholder positions before healing
        # clears their flags: they are excluded from the
        # node-less prompt below (Proposal 0042).
        placeholder_at = {
            position for position, row in enumerate(self.entries)
            if row.get("_restored_placeholder")}
        entries = self._reresolve_queue(
            self.entries, index, library_rows)
        newly_unresolved = 0
        newly_resolved = 0
        for old_row, new_row in zip(self.entries, entries):
            node = old_row.get("_course_entry")
            if node is None:
                continue
            was = node.classification
            now = new_row["_course_entry"].classification
            if was != "unresolved" and now == "unresolved":
                newly_unresolved += 1
            elif was == "unresolved" and now != "unresolved":
                newly_resolved += 1
        if self._document is not None:
            if baseline is not None and saved_rows is not None:
                new_saved_rows = self._reresolve_queue(
                    saved_rows, index, library_rows)
                new_baseline = effect_snapshot(
                    self._document, new_saved_rows, saved_details)
                new_applies = []
                for kind, before_rows, before_details, \
                        after_rows, after_details in applies:
                    new_before = self._reresolve_queue(
                        before_rows, index, library_rows)
                    new_after = self._reresolve_queue(
                        after_rows, index, library_rows)
                    adjust = (adjust_effect_baseline
                              if kind == "details"
                              else adjust_entry_effect_baseline)
                    new_baseline = adjust(
                        new_baseline,
                        effect_snapshot(
                            self._document, new_before,
                            before_details),
                        effect_snapshot(
                            self._document, new_after,
                            after_details))
                    new_applies.append(
                        (kind, new_before, before_details,
                         new_after, after_details))
            elif baseline is None:
                # No baseline existed: establish the saved state
                # from the post-reload queue and details, with an
                # empty Apply list, as the snapshot baseline was
                # established before stage 2.
                new_saved_rows = self._copy_queue_rows(entries)
                saved_details = details
                new_applies = []
                new_baseline = effect_snapshot(
                    self._document, entries, details)
            else:
                # A baseline with no retained saved queue cannot
                # arise through _rebaseline; if state was built
                # by hand, keep the #395 delta rule for this
                # reload and establish the retained state from
                # the post-reload queue.
                before_snapshot = effect_snapshot(
                    self._document, self.entries, details)
                after_snapshot = effect_snapshot(
                    self._document, entries, details)
                new_baseline = adjust_entry_effect_baseline(
                    baseline, before_snapshot, after_snapshot)
                new_saved_rows = self._copy_queue_rows(entries)
                saved_details = details
                new_applies = []
            self._effect_baseline = new_baseline
            self._effect_baseline_rows = new_saved_rows
            self._effect_baseline_details = saved_details
            self._effect_baseline_applies = new_applies
        self.entries = entries
        # Created special entries and restored placeholders
        # are not previous-library charts: the question counts,
        # and the removal filter removes, only concrete
        # node-less rows (Proposals 0041/0042).
        node_less = [row for position, row
                     in enumerate(self.entries)
                     if position not in placeholder_at
                     and row.get("_course_entry") is None
                     and not self._is_created_special(row)]
        has_opened = any(row.get("_course_entry") is not None
                         for row in self.entries)
        has_special = any(self._is_created_special(row)
                          for row in self.entries)
        kept = []
        if has_opened:
            kept.append("the opened course entries")
        if has_special:
            kept.append("the special entries")
        if placeholder_at:
            kept.append("the restored placeholder entries")
        if kept:
            if len(kept) > 2:
                kept_text = (", ".join(kept[:-1])
                             + f", and {kept[-1]}")
            else:
                kept_text = " and ".join(kept)
            removal_question = (
                "Remove those chart(s), keeping "
                + kept_text + "?")
        else:
            # Saved-new queue: no opened entries to keep, and the
            # file stays attached either way.
            removal_question = (
                "Remove those chart(s)? The saved file stays "
                "attached, so Save still writes to it.")
        if node_less and messagebox.askyesno(
                "Library reloaded",
                f"The library was reloaded while a course is open. "
                f"{len(node_less)} queued chart(s) were added from the "
                "previous library and may no longer match it.\n\n"
                + removal_question,
                parent=self.window):
            kept_entries = []
            kept_selected = []
            for position, row in enumerate(self.entries):
                if position in placeholder_at \
                        or row.get("_course_entry") is not None \
                        or self._is_created_special(row):
                    if position in selected:
                        kept_selected.append(len(kept_entries))
                    kept_entries.append(row)
            self.entries = kept_entries
            selected = kept_selected
        self.refresh_queue(selected)
        healing_note = self._placeholder_healing_note(
            len(placeholder_at))
        if newly_unresolved or newly_resolved or healing_note:
            parts = []
            if newly_unresolved:
                parts.append(
                    f"{newly_unresolved} "
                    f"entr{'y' if newly_unresolved == 1 else 'ies'} "
                    "newly unresolved")
            if newly_resolved:
                parts.append(
                    f"{newly_resolved} newly resolved")
            if healing_note:
                clause = healing_note.rstrip(".")
                if parts:
                    # A clause after "; " reads lowercase; as
                    # the whole status it keeps its capital.
                    clause = clause[0].lower() + clause[1:]
                parts.append(clause)
            self._set_dialog_status("; ".join(parts) + ".")

    def confirm_discard_for_app_exit(self):
        """Ask whether quitting the app may discard the queue (issue #87).

        The main window calls this on its single exit path: destroying the
        root would tear this dialog down without running its own close
        prompt, so the discard decision has to be asked for here, where the
        queue lives. Returns True when quitting may proceed — the dialog is
        closed, nothing is dirty, or the user agrees to discard it
        (Proposal 0036: a clean opened course quits silently).

        With queue persistence (Proposal 0042) the title flushes
        and a pending write retries even when the builder window
        is already closed — that state is exactly what the old
        early return would abandon — and only an agreed exit
        drops it, after both the unsaved-work question and the
        pending-write question have been asked. With the window
        closed, only the pending question runs, parented to the
        still-live main window: closing already settled the
        dirty-document question, and the builder object still
        carries that discarded state.
        """
        self._flush_title_report()
        window_open = self.window is not None \
            and self.window.winfo_exists()
        self._retry_pending_queue()
        if window_open and self._is_dirty() \
                and not messagebox.askyesno(
                    "Discard course queue?",
                    self._discard_message("Quitting the app"),
                    parent=self.window):
            return False
        if self._queue_pending_state() is not None:
            parent = self.window if window_open else getattr(
                    self, "parent", None)
            if not messagebox.askyesno(
                    "Course queue not saved yet",
                    self._pending_exit_message(), parent=parent):
                return False
            # Only this agreed exit drops the pending write.
            self._queue_pending = None
            self._queue_pending_error = ""
        return True

    def save_window_geometry(self):
        """Remember the dialog's place if the owner moved or resized it (issue #25).

        Called when the dialog closes and when the app exits with the dialog
        open. A dialog closed where it opened records nothing, so it
        re-centers over the main window next time (Proposal 0016); the rule
        is WindowPlacement.save's. Does nothing when the dialog is closed,
        and nothing while the window is minimized or maximized.
        """
        self._placement.save(self.window)

    def add_selected(self):
        added = 0
        for row in self._prepare_added_rows(self._selected_rows()):
            self.entries.append(row)
            added += 1
        if added:
            self._last_removal = None  # the queue changed, so the remembered positions no longer apply
            self._note_queue_mutation()
            self.refresh_queue()

    def _append_rows(self, rows):
        """Append rows once, forgetting the remembered removal."""
        rows = self._prepare_added_rows(rows)
        if rows:
            self.entries.extend(rows)
            self._last_removal = None  # the queue changed, so positions no longer apply
            self._note_queue_mutation()
        self.refresh_queue()

    def _confirm_bulk_add(self, count, description):
        """Confirm a bulk append above the threshold (Proposal 0035)."""
        if count <= BULK_ADD_CONFIRM_THRESHOLD:
            return True
        return messagebox.askyesno(
            "Add many charts?", description, parent=self.window)

    def add_filtered(self):
        """Append the filtered rows in table order (Proposal 0035)."""
        if self._filtered_rows is None:
            return
        rows = list(self._filtered_rows())
        if not rows:
            self._set_dialog_status(
                "Added 0 charts: no charts match the current filter.")
            return
        if not self._confirm_bulk_add(
                len(rows),
                f"Add {len(rows):,} filtered charts to the queue?"):
            self._set_dialog_status("Added 0 charts (cancelled).")
            return
        self._append_rows(rows)
        self._set_dialog_status(
            f"Added {len(rows)} filtered chart(s) to the queue.")

    def add_playlist(self):
        """Pick a playlist and add its songs in file order (Proposal 0035)."""
        if any(callback is None for callback in (
                self._playlist_names, self._playlist_records,
                self._chart_picks, self._chart_choices,
                self._display_order_rows)):
            return
        names = list(self._playlist_names())
        if not names:
            self._set_dialog_status(
                "Added 0 charts: the loaded profile has no playlists.")
            return
        self._pick_playlist(names, self._add_playlist_named)

    def _pick_playlist(self, names, on_pick):
        """A small dialog listing playlist names; on_pick(name) on choice."""
        dialog = tk.Toplevel(self.window)
        dialog.title("Add playlist")
        dialog.configure(bg=theme.BG_WINDOW)
        dialog.transient(self.window)
        tk.Label(dialog, text="Add which playlist?",
                 fg=theme.TEXT_PRIMARY, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).pack(
                     anchor="w", padx=scale_pixels(18, self._dpi_scale),
                     pady=(scale_pixels(14, self._dpi_scale),
                           scale_pixels(8, self._dpi_scale)))
        listbox = tk.Listbox(
            dialog, bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
            font=theme.FONT_BODY, relief="flat",
            highlightthickness=scale_pixels(1, self._dpi_scale),
            highlightbackground=theme.BORDER,
            selectbackground=theme.SELECTION_BG,
            height=min(len(names), 12), exportselection=False)
        for name in names:
            listbox.insert("end", name)
        listbox.selection_set(0)
        listbox.pack(fill="both", expand=True,
                     padx=scale_pixels(18, self._dpi_scale))
        buttons = tk.Frame(dialog, bg=theme.BG_WINDOW,
                           padx=scale_pixels(18, self._dpi_scale),
                           pady=scale_pixels(12, self._dpi_scale))
        buttons.pack(fill="x")

        def choose(_event=None):
            selection = listbox.curselection()
            if not selection:
                return
            name = names[selection[0]]
            dialog.destroy()
            on_pick(name)

        self._button(buttons, "Cancel", dialog.destroy).pack(side="right")
        self._button(buttons, "Add", choose, primary=True).pack(
            side="right", padx=(0, scale_pixels(8, self._dpi_scale)))
        listbox.bind("<Double-Button-1>", choose)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        # Modal while open: a second click on Add playlist... must
        # not stack a second picker behind this one.
        dialog.grab_set()
        dialog.focus_force()
        listbox.focus_set()

    def _add_playlist_named(self, name):
        """Resolve the chart choice, then expand and add (Proposal 0035).

        Both pick sets non-empty: used as-is, no dialog. Either
        empty: ask once for the empty dimension(s) only. The asked
        choice is for this add only and never writes back into the
        filter picks.
        """
        records = self._playlist_records(name)
        if records is None:
            self._set_dialog_status(
                f"Added 0 charts from {name}: the playlist file "
                "could not be read.")
            return
        type_picks, difficulty_picks = self._chart_picks()
        type_picks = frozenset(type_picks)
        difficulty_picks = frozenset(difficulty_picks)
        if type_picks and difficulty_picks:
            self._expand_and_add(name, records, type_picks, difficulty_picks)
        else:
            self._ask_chart_choice(
                type_picks, difficulty_picks,
                lambda types, difficulties: self._expand_and_add(
                    name, records, types, difficulties))

    def _ask_chart_choice(self, type_picks, difficulty_picks, on_choice):
        """Ask for each empty dimension: single choice plus Any.

        on_choice(type_picks, difficulty_picks) receives the
        resolved pick sets — a one-element set, or empty for Any —
        for this add only. Cancelling adds nothing.
        """
        types, difficulties = self._chart_choices()
        dialog = tk.Toplevel(self.window)
        dialog.title("Choose charts")
        dialog.configure(bg=theme.BG_WINDOW)
        dialog.transient(self.window)
        tk.Label(dialog,
                 text="No Type/Difficulty filter is set for every "
                      "dimension. Which charts should each song "
                      "contribute?",
                 fg=theme.TEXT_PRIMARY, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY, justify="left",
                 wraplength=scale_pixels(360, self._dpi_scale)).pack(
                     anchor="w", padx=scale_pixels(18, self._dpi_scale),
                     pady=(scale_pixels(14, self._dpi_scale),
                           scale_pixels(10, self._dpi_scale)))
        variables = {}
        for label, picks, choices in (
                ("Type", type_picks, types),
                ("Difficulty", difficulty_picks, difficulties)):
            if picks:
                continue
            row = tk.Frame(dialog, bg=theme.BG_WINDOW,
                           padx=scale_pixels(18, self._dpi_scale))
            row.pack(fill="x", pady=(0, scale_pixels(8, self._dpi_scale)))
            tk.Label(row, text=label, width=13, anchor="w",
                     fg=theme.TEXT_FIELD_LABEL, bg=theme.BG_WINDOW,
                     font=theme.FONT_BODY).pack(side="left")
            variable = tk.StringVar(value="Any")
            variables[label] = variable
            ttk.Combobox(row, textvariable=variable,
                         values=["Any", *choices], state="readonly",
                         font=theme.FONT_BODY).pack(
                             side="left", fill="x", expand=True)
        buttons = tk.Frame(dialog, bg=theme.BG_WINDOW,
                           padx=scale_pixels(18, self._dpi_scale),
                           pady=scale_pixels(12, self._dpi_scale))
        buttons.pack(fill="x")

        def choose():
            resolved = {}
            for label, picks in (("Type", type_picks),
                                 ("Difficulty", difficulty_picks)):
                if picks:
                    resolved[label] = picks
                else:
                    value = variables[label].get()
                    resolved[label] = (frozenset() if value == "Any"
                                       else frozenset({value}))
            dialog.destroy()
            on_choice(resolved["Type"], resolved["Difficulty"])

        self._button(buttons, "Cancel", dialog.destroy).pack(side="right")
        self._button(buttons, "Add", choose, primary=True).pack(
            side="right", padx=(0, scale_pixels(8, self._dpi_scale)))
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.grab_set()
        dialog.focus_force()

    def _expand_and_add(self, name, records, type_picks, difficulty_picks):
        """Expand, confirm if large, append once, report (Proposal 0035).

        The atomic sequence: declining the confirmation appends
        nothing, and the report always states Added N — including
        zero — with unresolved raw lines listed after it, capped.
        """
        rows, unresolved = expand_playlist(
            records, self._library_rows(), self._display_order_rows(),
            type_picks, difficulty_picks)
        description = f"Add {len(rows):,} charts from {name} to the queue?"
        if unresolved:
            description += (
                f"\n\n{len(unresolved)} playlist "
                f"entr{'y' if len(unresolved) == 1 else 'ies'} "
                "matched no chart and will be listed, not added.")
        if not self._confirm_bulk_add(len(rows), description):
            self._set_dialog_status(
                f"Added 0 charts from {name} (cancelled).")
            return
        self._append_rows(rows)
        report = f"Added {len(rows)} charts from {name}."
        if unresolved:
            listed = unresolved[:REPORT_LIST_LIMIT]
            report += ("\nNot matched: " + ", ".join(listed))
            if len(unresolved) > len(listed):
                report += f", and {len(unresolved) - len(listed)} more"
        self._set_dialog_status(report)

    # --- Add special entries (Proposal 0041) ----------------

    _SPECIAL_DESCRIPTIONS = {
        "random": (
            "Random song",
            "The game chooses a song with a matching chart. "
            "Hidden on the course contents list; the game may "
            "hide it again after a restart even if you show it "
            "in Entry settings."),
        "pack-random": (
            "Random song from a pack",
            "The game chooses a song from the pack, with a "
            "matching chart. Hidden on the course contents "
            "list; the game may hide it again after a restart "
            "even if you show it in Entry settings."),
        "most-played": (
            "Most played song",
            "Ranked by the machine profile's play counts among "
            "songs with a matching chart, not the current "
            "player's profile. Shown on the course contents "
            "list. Outside an Endless course, when more than "
            "one matching song is available the previous song "
            "is excluded before ranking, so consecutive ranked "
            "picks shift (Most played #1, #2, #3 gives the "
            "1st, 3rd, and 4th). Ranked picks take a named "
            "difficulty in this version."),
        "least-played": (
            "Least played song",
            "Ranked by the machine profile's play counts among "
            "songs with a matching chart, not the current "
            "player's profile. Shown on the course contents "
            "list. Outside an Endless course, when more than "
            "one matching song is available the previous song "
            "is excluded before ranking, so consecutive ranked "
            "picks shift. Ranked picks take a named difficulty "
            "in this version."),
        "best-grades": (
            "Best grades song",
            "Ranked by the machine profile's grade counts, "
            "across every difficulty of the chart type, among "
            "songs with a matching chart — not the current "
            "player's profile. Shown on the course contents "
            "list. Outside an Endless course, when more than "
            "one matching song is available the previous song "
            "is excluded before ranking, so consecutive ranked "
            "picks shift. Ranked picks take a named difficulty "
            "in this version."),
        "worst-grades": (
            "Worst grades song",
            "Ranked by the machine profile's grade counts, "
            "across every difficulty of the chart type, among "
            "songs with a matching chart — not the current "
            "player's profile. Shown on the course contents "
            "list. Outside an Endless course, when more than "
            "one matching song is available the previous song "
            "is excluded before ranking, so consecutive ranked "
            "picks shift. Ranked picks take a named difficulty "
            "in this version."),
    }

    def open_add_special(self, kind):
        """The Add special entry modal for one kind (0041)."""
        if getattr(self, "_special_dialog", None) is not None:
            try:
                if self._special_dialog.winfo_exists():
                    self._special_dialog.lift()
                    self._special_dialog.focus_force()
                    return
            except Exception:
                pass
        ranked = kind in (
            "most-played", "least-played",
            "best-grades", "worst-grades")
        packs = special_pack_names(self._library_rows())
        self._special_kind = kind
        dialog = tk.Toplevel(self.window)
        self._special_dialog = dialog
        dialog.title("Add special entry")
        dialog.configure(bg=theme.BG_WINDOW)
        dialog.transient(self.window)
        pad = scale_pixels(18, self._dpi_scale)
        gap = scale_pixels(6, self._dpi_scale)
        frame = tk.Frame(dialog, bg=theme.BG_WINDOW, padx=pad,
                         pady=scale_pixels(14, self._dpi_scale))
        frame.pack(fill="both", expand=True)
        frame.grid_columnconfigure(1, weight=1)
        name, description = self._SPECIAL_DESCRIPTIONS[kind]
        tk.Label(frame, text=name, anchor="w",
                 fg=theme.TEXT_TITLE, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).grid(
                     row=0, column=0, columnspan=2, sticky="w",
                     pady=(0, gap))
        description_label = tk.Label(
            frame, text=description, anchor="w", justify="left",
            fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
            font=theme.FONT_BODY,
            wraplength=scale_pixels(460, self._dpi_scale))
        description_label.grid(
            row=1, column=0, columnspan=2, sticky="w",
            pady=(0, scale_pixels(10, self._dpi_scale)))
        self._special_vars = {
            "pack": tk.StringVar(value=""),
            "rank": tk.StringVar(value="1"),
            "difficulty_mode": tk.StringVar(value="name"),
            "difficulty_name": tk.StringVar(value="Medium"),
            "meter_low": tk.StringVar(value="9"),
            "meter_high": tk.StringVar(value="9"),
        }
        self._special_widgets = {"description": description_label}
        self._special_buttons = {}
        row_index = 2
        first_control = None

        def add_label(text):
            tk.Label(frame, text=text, anchor="w", width=13,
                     fg=theme.TEXT_FIELD_LABEL,
                     bg=theme.BG_WINDOW,
                     font=theme.FONT_BODY).grid(
                         row=row_index, column=0, sticky="w",
                         pady=(0, gap), padx=(0, gap))

        if kind == "pack-random":
            add_label("Pack")
            pack_box = ttk.Combobox(
                frame, textvariable=self._special_vars["pack"],
                values=packs, state="readonly",
                font=theme.FONT_BODY)
            pack_box.grid(row=row_index, column=1, sticky="ew",
                          pady=(0, gap))
            self._special_widgets["pack"] = pack_box
            first_control = pack_box
            row_index += 1
            # Always created, with its row reserved, so a
            # library reload landing while the dialog is open
            # can show or hide it as packs come and go.
            note = tk.Label(
                frame,
                text="No packs are loaded, so no pack can "
                     "be chosen yet.",
                anchor="w", fg=theme.TEXT_MUTED,
                bg=theme.BG_WINDOW, font=theme.FONT_SMALL)
            self._special_widgets["no_packs"] = note
            self._special_pack_note_row = row_index
            if not packs:
                note.grid(row=row_index, column=0, columnspan=2,
                          sticky="w", pady=(0, gap))
            row_index += 1
        if ranked:
            add_label("Rank")
            rank_box = tk.Spinbox(
                frame, from_=1, to=501, increment=1, width=8,
                textvariable=self._special_vars["rank"],
                bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
                insertbackground=theme.CURSOR, relief="flat",
                font=theme.FONT_BODY,
                highlightthickness=scale_pixels(
                    1, self._dpi_scale),
                highlightbackground=theme.BORDER,
                highlightcolor=theme.ACCENT)
            rank_box.grid(row=row_index, column=1, sticky="w",
                          pady=(0, gap))
            self._special_widgets["rank"] = rank_box
            first_control = rank_box
            row_index += 1
        # Difficulty: a name, or (random kinds only) a meter
        # range. Ranked kinds offer neither Edit nor meter.
        add_label("Difficulty")
        difficulty_row = tk.Frame(frame, bg=theme.BG_WINDOW)
        difficulty_row.grid(row=row_index, column=1, sticky="w",
                            pady=(0, gap))
        name_radio = tk.Radiobutton(
            difficulty_row, text="Name", value="name",
            variable=self._special_vars["difficulty_mode"],
            bg=theme.BG_WINDOW, fg=theme.TEXT_PRIMARY,
            selectcolor=theme.BG_INPUT,
            activebackground=theme.BG_WINDOW,
            font=theme.FONT_BODY)
        name_radio.pack(side="left", padx=(0, gap))
        self._special_widgets["difficulty_name_radio"] = name_radio
        names = (("Beginner", "Easy", "Medium", "Hard",
                  "Challenge") if ranked else
                 ("Beginner", "Easy", "Medium", "Hard",
                  "Challenge", "Edit"))
        name_box = ttk.Combobox(
            difficulty_row,
            textvariable=self._special_vars["difficulty_name"],
            values=names, state="readonly", font=theme.FONT_BODY,
            width=14)
        name_box.pack(side="left")
        self._special_widgets["difficulty_name"] = name_box
        if first_control is None:
            first_control = name_box
        row_index += 1
        if not ranked:
            add_label("")
            meter_row = tk.Frame(frame, bg=theme.BG_WINDOW)
            meter_row.grid(row=row_index, column=1, sticky="w",
                           pady=(0, gap))
            meter_radio = tk.Radiobutton(
                meter_row, text="Meter", value="meter",
                variable=self._special_vars["difficulty_mode"],
                bg=theme.BG_WINDOW, fg=theme.TEXT_PRIMARY,
                selectcolor=theme.BG_INPUT,
                activebackground=theme.BG_WINDOW,
                font=theme.FONT_BODY)
            meter_radio.pack(side="left", padx=(0, gap))
            self._special_widgets["meter_radio"] = meter_radio
            for field in ("meter_low", "meter_high"):
                spin = tk.Spinbox(
                    meter_row, from_=1, to=99, increment=1,
                    width=5,
                    textvariable=self._special_vars[field],
                    bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
                    insertbackground=theme.CURSOR, relief="flat",
                    font=theme.FONT_BODY,
                    highlightthickness=scale_pixels(
                        1, self._dpi_scale),
                    highlightbackground=theme.BORDER,
                    highlightcolor=theme.ACCENT)
                spin.pack(side="left", padx=(0, gap))
                self._special_widgets[field] = spin
                if field == "meter_low":
                    tk.Label(meter_row, text="to", anchor="w",
                             fg=theme.TEXT_MUTED,
                             bg=theme.BG_WINDOW,
                             font=theme.FONT_BODY).pack(
                                 side="left", padx=(0, gap))
            row_index += 1
        hint_label = tk.Label(
            frame, text="", anchor="w", justify="left",
            fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
            font=theme.FONT_SMALL,
            wraplength=scale_pixels(460, self._dpi_scale))
        hint_label.grid(row=row_index, column=0, columnspan=2,
                        sticky="w", pady=(0, gap))
        self._special_widgets["hint"] = hint_label
        row_index += 1
        error_label = tk.Label(
            frame, text="", anchor="w", justify="left",
            fg=theme.TEXT_ERROR, bg=theme.BG_WINDOW,
            font=theme.FONT_SMALL,
            wraplength=scale_pixels(460, self._dpi_scale))
        error_label.grid(row=row_index, column=0, columnspan=2,
                         sticky="w", pady=(0, gap))
        self._special_widgets["error"] = error_label
        row_index += 1
        buttons = tk.Frame(frame, bg=theme.BG_WINDOW)
        buttons.grid(row=row_index, column=0, columnspan=2,
                     sticky="ew")

        def cancel(_event=None):
            self._special_dialog = None
            self._special_update = None
            dialog.destroy()
            return "break"

        def confirm(_event=None):
            error = self._confirm_add_special()
            if error:
                error_label.configure(text=error)
                return "break"
            return "break"

        cancel_button = self._button(buttons, "Cancel", cancel)
        cancel_button.pack(side="right")
        add_button = self._button(
            buttons, "Add", confirm, primary=True)
        add_button.pack(
            side="right", padx=(0, scale_pixels(8, self._dpi_scale)))
        self._special_buttons = {
            "Cancel": cancel_button, "Add": add_button}

        def update(*_args):
            # Any change makes an earlier refusal stale: a
            # reversed-meter error must not stay visible after
            # switching to a named difficulty, nor an unsafe-
            # pack error after choosing another pack.
            error_label.configure(text="")
            mode = self._special_vars["difficulty_mode"].get()
            name_box.configure(
                state="readonly" if mode == "name" else "disabled")
            for field in ("meter_low", "meter_high"):
                widget = self._special_widgets.get(field)
                if widget is not None:
                    widget.configure(
                        state="normal" if mode == "meter"
                        else "disabled")
            if kind == "pack-random":
                add_button.configure(
                    state="normal"
                    if self._special_vars["pack"].get()
                    else "disabled")
            hint = ""
            if ranked:
                rank, error = parse_special_rank(
                    self._special_vars["rank"].get())
                if not error:
                    hint = special_rank_hint(
                        SpecialEntry(kind, rank=rank),
                        self._library_rows()) or ""
            hint_label.configure(text=hint)

        self._special_update = update
        for variable in self._special_vars.values():
            variable.trace_add("write", update)
        update()
        dialog.bind("<Escape>", cancel)
        dialog.bind("<Return>", confirm)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        dialog.focus_force()
        if first_control is not None:
            first_control.focus_set()

    def _confirm_add_special(self):
        """Confirm the dialog; an error message, or None."""
        kind = self._special_kind
        variables = self._special_vars
        if kind == "pack-random":
            pack = variables["pack"].get()
            if not pack:
                return "Choose a pack for the random pick."
            special = SpecialEntry(kind, pack=pack)
        elif kind in ("most-played", "least-played",
                      "best-grades", "worst-grades"):
            rank, error = parse_special_rank(
                variables["rank"].get())
            if error:
                return error
            special = SpecialEntry(kind, rank=rank)
        else:
            special = SpecialEntry(kind)
        if variables["difficulty_mode"].get() == "meter":
            difficulty, error = special_meter_text(
                variables["meter_low"].get(),
                variables["meter_high"].get())
            if error:
                return error
        else:
            difficulty = variables["difficulty_name"].get()
        try:
            row = special_entry_row(special, difficulty)
        except ValueError as exc:
            return str(exc)
        report = special_entry_report(special, difficulty)
        dialog = self._special_dialog
        self._special_dialog = None
        self._special_update = None
        if dialog is not None:
            dialog.destroy()
        rows = self._prepare_added_rows([row])
        self.entries.extend(rows)
        self._last_removal = None  # positions no longer apply
        self._note_queue_mutation()
        self.refresh_queue([len(self.entries) - 1])
        self._set_dialog_status(report)
        return None

    def refresh_queue(self, selected_indices=None):
        # A queue-save failure note stored for the next status
        # belongs to the mutation that just refreshed; a new
        # refresh supersedes it (Proposal 0042).
        self._queue_status_note = None
        selected_indices = selected_indices or []
        valid = [index for index in selected_indices if 0 <= index < len(self.entries)]
        if self.tree is not None:
            self.tree.delete(*self.tree.get_children())
            for index, row in enumerate(self.entries):
                self.tree.insert("", "end", iid=str(index), values=(
                    row.get("Pack", ""), row.get("Title", ""), row.get("Type", ""),
                    row.get("Difficulty", ""),
                    entry_settings_summary(row), row.get("Meter", ""),
                    format_duration(row.get("Time", 0)) if row.get("Time", "") != "" else "",
                ), tags=row_tints.row_tags(
                    row, index in valid))  # a kept selection is born white-tagged
            if valid:
                self.tree.selection_set(*(str(index) for index in valid))
                self.tree.focus(str(valid[0]))
                self.tree.see(str(valid[0]))
        self._refresh_preview()
        self._tint.reset(str(index) for index in valid)
        # The mutation seam reports after refreshing, so the
        # preview the user sees is the queue being saved.
        self._seam_report_queue()

    def _refresh_preview(self):
        """Recompute the summary line and validation preview (Proposal 0035).

        Runs inside refresh_queue, so every add/remove/move/clear
        and both reload branches update it. The preview is capped
        at four lines total — summary, at most two issue lines
        (blocking first, as validate_queue orders them), then
        "and N more issues" — in labels whose height is reserved
        whether or not they carry text.
        """
        total_seconds = sum(number(row.get("Time")) for row in self.entries)
        summary = (f"{len(self.entries)} charts · "
                   f"{format_duration(total_seconds)} total")
        meters = []
        for row in self.entries:
            try:
                meters.append(float(row.get("Meter")))
            except (TypeError, ValueError, OverflowError):
                pass  # a missing or unreadable meter is simply not counted
        if meters:
            def show(value):
                return str(int(value)) if float(value).is_integer() else str(value)
            low, high = min(meters), max(meters)
            summary += (f" · meter {show(low)}" if low == high
                        else f" · meters {show(low)}–{show(high)}")
        if self.count_var is not None:
            self.count_var.set(summary)
        labels = getattr(self, "_preview_labels", [])
        if not labels:
            return
        library_rows = self._library_rows()
        library_loaded = self._library_loaded()
        issues = list(validate_queue(
            self.entries, library_rows,
            library_loaded=library_loaded))
        if getattr(self, "_document", None) is not None \
                and getattr(self, "_effect_baseline", None) is not None:
            warning = effect_warning(
                self._document, self.entries, self._effect_baseline,
                getattr(self, "_details", None),
                title=self._title_text())
            if warning is not None:
                # First among confirms, so the four-line cap cannot
                # hide it behind "and N more" (Proposal 0036).
                index = next(
                    (i for i, issue in enumerate(issues)
                     if issue.severity == "confirm"), len(issues))
                issues.insert(index, warning)
        lines = [(issue.message,
                  theme.TEXT_ERROR if issue.severity == "blocking"
                  else theme.TEXT_MUTED)
                 for issue in issues[:2]]
        if len(issues) > 2:
            lines.append((f"and {len(issues) - 2} more issues",
                          theme.TEXT_MUTED))
        for index, label in enumerate(labels):
            text, color = (lines[index] if index < len(lines)
                           else ("", theme.TEXT_MUTED))
            label.configure(text=text, fg=color)

    def _set_dialog_status(self, text, _append_queue_note=True):
        """Put an add report in the dialog's capped status box.

        A queue-save failure from the refresh seam is appended
        to the next status a mutation path sets, so the add
        report cannot overwrite it (Proposal 0042). While a
        write is still pending, every later status carries
        the failure note too: a no-save status (a cancelled
        bulk add, "no charts match") must not silently
        replace the warning (PR #427 panel). A status that
        already carries the warning in restore-time words
        ("not been saved yet", "could not be removed yet")
        is left as it stands, so reopening does not say it
        twice.
        """
        if _append_queue_note:
            note = getattr(self, "_queue_status_note", None)
            self._queue_status_note = None
            if note and note not in text:
                text = f"{text} {note}" if text else note
            pending = self._queue_pending_state()
            error = getattr(self, "_queue_pending_error", "")
            if pending is not None and error \
                    and "not been saved yet" not in text \
                    and "could not be removed yet" not in text:
                failure = self._queue_failure_note(
                    pending[1], error)
                if failure not in text:
                    text = (f"{text} {failure}"
                            if text else failure)
        if getattr(self, "_dialog_status_var", None) is not None:
            self._dialog_status_var.set(text)
        widget = getattr(self, "_status_text", None)
        if widget is None:
            return
        try:
            if not widget.winfo_exists():
                return
        except Exception:
            return
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")
        widget.yview_moveto(0)
        # Height is fitted after idle so wrapping uses the box's
        # real width.
        widget.after_idle(self._fit_status_height)

    def _status_resized(self, event):
        """Refit the status box when its width changes.

        Height changes also fire <Configure>; only a width change
        can change the wrapped line count, so those are the only
        ones acted on — that also keeps the refit from looping.
        """
        if event.width == getattr(self, "_status_width", None):
            return
        self._status_width = event.width
        self._fit_status_height()

    def _fit_status_height(self):
        """Grow the status box to its report, capped at 3 lines.

        The rest scrolls, and the scrollbar shows only when there
        is something to scroll. displaylines counts the line
        breaks crossed, not the lines: one line is None, two
        lines is (1,) — hence the +1 (PR #390 Revision 1 panel).
        """
        widget = getattr(self, "_status_text", None)
        if widget is None:
            return
        try:
            if not widget.winfo_exists():
                return
            lines = widget.count("1.0", "end-1c", "displaylines")
            count = (lines[0] if isinstance(lines, tuple)
                     else lines or 0) + 1
            capped = max(1, min(3, count))
            if int(widget.cget("height")) != capped:
                widget.configure(height=capped)
            scroll = getattr(self, "_status_scroll", None)
            if scroll is not None:
                if count > capped:
                    scroll.place(relx=1.0, rely=0, relheight=1.0,
                                 anchor="ne")
                else:
                    scroll.place_forget()
        except Exception:
            pass

    def _remove_on_key(self, _event=None):
        self.remove_entries()
        return "break"

    def remove_entries(self):
        indices = sorted((int(item) for item in self.tree.selection()), reverse=True)
        if indices:
            # Remember the removal (ascending, with positions) so Undo remove can put the
            # entries back where they were; a new removal replaces the remembered one.
            self._last_removal = [(index, self.entries[index]) for index in reversed(indices)]
        for index in indices:
            del self.entries[index]
        if not indices:
            self.refresh_queue()
            return
        # Keep a selection where the removal happened, so repeated removals (the Remove
        # button or the Delete key) do not need a fresh click each time: the entry that
        # slid into the first removed slot, or the new last entry when the tail was
        # removed. An emptied queue selects nothing.
        keep = min(indices[-1], len(self.entries) - 1)
        self._note_queue_mutation()
        self.refresh_queue([keep] if keep >= 0 else [])

    def _undo_on_key(self, _event=None):
        self.undo_remove()
        return "break"

    def undo_remove(self):
        """Put back the entries the last removal took out (issue #85, option A).

        Only the most recent removal is remembered, with its positions, and
        anything else that changes the queue — adding entries, moving them, a
        library reload clearing the queue, reopening the window — forgets it,
        because the stored positions would no longer mean the same thing. The
        restored entries come back selected, so the user sees what returned.
        """
        if not self._last_removal:
            return
        restored = []
        for index, row in self._last_removal:
            self.entries.insert(index, row)
            restored.append(index)
        self._last_removal = None
        self._note_queue_mutation()
        self.refresh_queue(restored)

    def move_entry(self, direction):
        moving = {int(item) for item in self.tree.selection()}
        selected_before = sorted(moving)
        if direction < 0:
            for index in sorted(moving):
                if index > 0 and index - 1 not in moving:
                    self.entries[index - 1], self.entries[index] = (
                        self.entries[index], self.entries[index - 1])
                    moving.remove(index)
                    moving.add(index - 1)
        else:
            for index in sorted(moving, reverse=True):
                if index + 1 < len(self.entries) and index + 1 not in moving:
                    self.entries[index + 1], self.entries[index] = (
                        self.entries[index], self.entries[index + 1])
                    moving.remove(index)
                    moving.add(index + 1)
        if sorted(moving) != selected_before:
            self._last_removal = None  # entries moved, so the remembered positions no longer apply
            self._note_queue_mutation()
        self.refresh_queue(sorted(moving))

    def _popup_move_menu(self):
        button = self._buttons["Move to ▾"]
        self._move_menu.tk_popup(
            button.winfo_rootx(),
            button.winfo_rooty() + button.winfo_height())

    def _selected_indices(self):
        if self.tree is None:
            return []
        try:
            return sorted(
                int(item) for item in self.tree.selection())
        except Exception:
            return []

    def duplicate_entries(self):
        """Copy each selected entry in after its original (Proposal 0035).

        Multi-select order is preserved and the copies come back
        selected. No selection changes nothing and keeps the
        remembered removal.
        """
        selected = self._selected_indices()
        if not selected:
            return
        for index in reversed(selected):
            copied = dict(self.entries[index])
            node = copied.get("_course_entry")
            if node is not None:
                # The copy is independent, under a fresh entry_id,
                # even when byte-identical (Proposal 0036).
                # A criteria copy is classified as its repaired
                # serialization reads, and cannot move on
                # reload (Proposal 0039 stage 1). A copy of a
                # hash-closed original recovery-trims like the
                # original, so it validates with the trim; a
                # copy of an end-of-file original is repaired
                # after its trailing line break, preserving
                # the exact parameter, so it keeps the
                # original's classification and closure
                # (Proposal 0043 stage 1, Revision 2).
                extra = {}
                if node.kind == "songselect" \
                        and node.closed_by_hash:
                    extra = {
                        "classification": criteria_classification(
                            node.raw, closed_by_hash=True),
                        "closed_by_hash": True,
                    }
                copied["_course_entry"] = dataclasses.replace(
                    node, entry_id=self._fresh_identity(),
                    following_hash=None, generated=True, **extra)
                copied.pop("_queue_id", None)
            elif "_queue_id" in copied:
                copied["_queue_id"] = self._fresh_identity()
            elif getattr(self, "_document", None) is not None:
                copied["_queue_id"] = self._fresh_identity()
            self.entries.insert(index + 1, copied)
        copies = [index + 1 + rank for rank, index in enumerate(selected)]
        self._last_removal = None  # the queue changed, so positions no longer apply
        self._note_queue_mutation()
        self.refresh_queue(copies)

    def move_to_end(self, top):
        """Move the selected entries as a block to an end (Proposal 0035).

        Relative order is preserved and the selection follows.
        Already at the end (or no selection) is a no-op that keeps
        the remembered removal, as move_entry does.
        """
        selected = self._selected_indices()
        if not selected:
            return
        chosen = set(selected)
        block = [self.entries[index] for index in selected]
        rest = [row for index, row in enumerate(self.entries)
                if index not in chosen]
        moved = block + rest if top else rest + block
        if moved == self.entries:
            self.refresh_queue(selected)
            return
        self.entries = moved
        self._last_removal = None  # entries moved, so positions no longer apply
        self._note_queue_mutation()
        start = 0 if top else len(rest)
        self.refresh_queue(list(range(start, start + len(block))))

    def clear_queue(self):
        """Empty the queue after confirming the count (Proposal 0035).

        With a document open and a non-empty queue, Clear also
        detaches from the file (Proposal 0036), so Clear-then-add
        cannot silently overwrite it under its old header/trailer;
        the confirmation names the file. Clear on an already-empty
        queue does nothing and does not detach, and a cancelled Clear
        changes nothing.
        """
        if not self.entries:
            return
        queued = len(self.entries)
        if getattr(self, "_document", None) is not None:
            name = os.path.basename(self._current_path or "the course")
            question = (
                f"Remove all {queued} queued chart(s) and close "
                f"{name}? Saving will ask for a new file instead of "
                "overwriting it.")
        else:
            question = f"Remove all {queued} queued chart(s)?"
        if not messagebox.askyesno(
                "Clear course queue?", question, parent=self.window):
            return
        self.entries = []
        self._last_removal = None  # the remembered removal belonged to the cleared queue
        if getattr(self, "_document", None) is not None:
            self._detach_document()
            # Clear-detach resets the details; the title keeps its
            # text, as today (Proposal 0037, settled divergence),
            # and that title becomes the fresh record (0042).
            self._details = CourseDetails()
        # Clearing fresh entries leaves title/details and their
        # record standing; clearing only held rows reports
        # only what remains, which the seam's skip-equal rule
        # leaves unwritten (Proposal 0042).
        self._note_queue_mutation()
        self.refresh_queue()
        # The report above already carried the current title.
        self._cancel_title_debounce()

    def validate(self, title=None, prompt_always=False,
                 append=False):
        """Save-time validation (Proposals 0035 and 0036).

        Blocking: empty queue (saving an emptied course is blocked as
        a stated decision), an unsafe edited title, unsafe concrete
        entries. Opened entries and an unedited title are exempt —
        their text already sits in a file the game reads. The
        mixed-type, ambiguous, and baseline effect confirmations
        fire only when the entry sequence changed from the
        open/save baseline, unless prompt_always (append, which
        writes into a file whose contents it does not model);
        the prospective-vs-intended comparison (Proposal 0043
        stage 2) runs on a title- or details-only save too, so
        a difference such a save surfaces is confirmable here
        rather than refused unconfirmably at the backstop, and
        confirming it stores the exact difference list the
        backstop checks. Append validation
        (append=True) skips the restored-details check below
        and the open document's effect warning entirely:
        appending never writes the details or that file,
        so a leading-'#' value or an inert trailing
        directive in the open course that would prompt on
        save must not block or prompt on append (PR #437
        panel); the append candidate's own confirmation
        covers the target file.
        """
        self._confirmed_differences = ()
        error = None
        if not self.entries:
            error = "Add at least one chart to the course."
            if getattr(self, "_details", CourseDetails()) \
                    != CourseDetails():
                error += (" The course details cannot be saved "
                          "until a chart is added.")
        elif title is not None and self._title_changed(title):
            error = validate_course_title(title)
        if error is None and not append and \
                getattr(self, "_document", None) is None:
            # Restored details (Proposal 0042) bypass the
            # details dialog's changed-field validation, so
            # a leading-'#' free-text value restored from a
            # saved queue is blocked here, naming the field,
            # rather than written where the game reads it
            # as a new directive (Proposal 0043 stage 1).
            # Judged on the normalized stored value:
            # serialization strips a leading no-break space
            # too, so "\u00a0#1 Hits" is written "#1 Hits".
            details = getattr(self, "_details", CourseDetails())
            for field, label in (
                    ("translit", "Translit"),
                    ("scripter", "Scripter"),
                    ("description", "Description"),
                    ("banner", "Banner"),
                    ("background", "Background")):
                if str(getattr(details, field)).strip(
                        ).startswith("#"):
                    error = (
                        f"{label} cannot start with '#': the "
                        "game reads a '#' at the start of the "
                        "value as a new directive, so it would "
                        "be lost. Edit it in Course details, "
                        "then save again.")
                    break
        if error is None:
            concrete = [row for row in self.entries
                        if row.get("_course_entry") is None]
            if concrete:
                error = validate_course_fields(concrete)
        if error:
            # One title for every validation error: the message says what is wrong, and this check runs for
            # both saving a new course and appending to one.
            messagebox.showerror("Course problem", error, parent=self.window)
            return False

        entries_changed = self._entries_changed()
        anyway = ("Append the charts anyway?" if append
                  else "Save the course anyway?")
        warning = None
        if not append \
                and getattr(self, "_document", None) is not None \
                and getattr(self, "_effect_baseline", None) \
                is not None:
            warning = effect_warning(
                self._document, self.entries,
                self._effect_baseline,
                getattr(self, "_details", None),
                title=title if title is not None
                else self._title_text(),
                include_baseline=bool(
                    prompt_always or entries_changed))
        if not prompt_always and not entries_changed:
            if warning is not None:
                if not messagebox.askyesno(
                        "Course effect changed",
                        warning.message
                        + "\n\nSave the course anyway?",
                        parent=self.window):
                    return False
                self._confirmed_differences = warning.confirmed
            return True

        types = mixed_chart_types(self.entries)
        if len(types) > 1:
            description = (
                "This course contains multiple chart types:\n\n" + "\n".join(types) +
                "\n\nA .CRS entry stores the song and difficulty, not its specific chart type. "
                "ITGmania may resolve an entry to a different chart type when the course is played.\n\n"
                + anyway
            )
            if not messagebox.askyesno("Mixed chart types", description, parent=self.window):
                return False

        concrete = [row for row in self.entries
                    if row.get("_course_entry") is None
                    and "_special_entry" not in row]
        ambiguous = find_ambiguous_course_entries(
            concrete, self._library_rows())
        ambiguous.extend(
            row for row in self.entries
            if row.get("_course_entry") is not None
            and row["_course_entry"].classification == "ambiguous")
        if ambiguous:
            # Capped at 20 plus "and N more" (Proposal 0035): bulk
            # adds make a thousand-line listing reachable, with the
            # Yes/No buttons potentially off screen.
            listing = "\n".join(
                f"{row.get('Title', '')} — {row.get('Difficulty', '')}"
                for row in ambiguous[:REPORT_LIST_LIMIT])
            if len(ambiguous) > REPORT_LIST_LIMIT:
                listing += f"\nand {len(ambiguous) - REPORT_LIST_LIMIT} more"
            description = (
                "A .CRS entry stores the song and difficulty, not the chart type or which "
                "Edit chart. More than one chart in the library matches each of these "
                "entries, so the entry does not say which chart was picked:\n\n" + listing +
                "\n\n" + anyway
            )
            if not messagebox.askyesno("Ambiguous chart entries", description, parent=self.window):
                return False

        if warning is not None:
            if not messagebox.askyesno(
                    "Course effect changed",
                    warning.message
                    + "\n\nSave the course anyway?",
                    parent=self.window):
                return False
            self._confirmed_differences = warning.confirmed
        return True

    def _title_changed(self, title):
        document = getattr(self, "_document", None)
        if document is None:
            return True
        return title.strip() != document.title

    # --- Course details (Proposal 0037) ------------------------------

    def _details_from_input(self, raw):
        """Validate dialog input into a CourseDetails, or an error.

        raw maps field name to the typed string (repeat a bool).
        Returns (details, None) or (None, message naming the field).
        Text is trimmed before comparison and storage; validation
        runs per changed field only, so an existing value the
        builder would refuse to write round-trips untouched while
        another field is edited.
        """
        current = getattr(self, "_details", CourseDetails())
        values = {}
        labels = {
            "translit": "Translit", "scripter": "Scripter",
            "description": "Description", "banner": "Banner",
            "background": "Background", "lives": "Lives",
            "meter": "Custom meter", "gain": "Time bonus",
        }
        for field in ("translit", "scripter", "description",
                      "banner", "background"):
            text = str(raw.get(field, "")).strip()
            values[field] = text
            # Judged on the normalized stored text, which
            # strips a leading no-break space as readily as
            # a space: "\u00a0#foo" would be stored and
            # written "#foo", and lost the same way.
            if text != getattr(current, field) and \
                    text.startswith("#"):
                return None, (
                    f"{labels[field]} cannot start with '#': "
                    "the game reads a '#' at the start of the "
                    "value as a new directive, so it would be "
                    "lost.")
            if text != getattr(current, field) and (
                    any(char in text for char in (";", ":", "\r", "\n"))
                    or "//" in text or text.endswith("\\")):
                return None, (
                    f"{labels[field]} cannot contain semicolons, "
                    "colons, newlines, '//' comment markers, or end "
                    "with a backslash. A colon would truncate the "
                    "value in the game.")
        for field in ("lives", "meter"):
            text = str(raw.get(field, "")).strip()
            if not text:
                values[field] = 0 if field == "lives" else None
                continue
            if not re.fullmatch(r"[0-9]+", text):
                return None, (
                    f"{labels[field]} must be a non-negative whole "
                    "number" + (", or blank for no custom meter."
                                 if field == "meter"
                                 else ", or blank for 0."))
            number = int(text)
            if number > 2147483647:
                return None, (
                    f"{labels[field]} is larger than the game can "
                    "read back (at most 2,147,483,647).")
            values[field] = number
        gain_text = str(raw.get("gain", "")).strip()
        if not gain_text:
            values["gain"] = 0.0
        elif not re.fullmatch(
                r"[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?"
                r"|\.[0-9]+(?:[eE][+-]?[0-9]+)?", gain_text):
            return None, (
                "Time bonus must be a non-negative number of "
                "seconds, or blank for 0.")
        else:
            gain = float(gain_text)
            if gain > 3.4028235e38:
                return None, (
                    "Time bonus is larger than the game can read "
                    "back.")
            # Normalised through float32 at Apply, as the game
            # stores it, so display and file agree (Proposal 0037).
            values["gain"] = struct.unpack(
                "f", struct.pack("f", gain))[0]
        values["repeat"] = bool(raw.get("repeat", False))
        return CourseDetails(**values), None

    def _apply_details(self, details):
        """Replace the details state, delta-rebaselining the effect
        warning so a deliberate lives/gain change warns about
        nothing and an earlier queue-edit warning survives
        (Proposal 0037)."""
        document = getattr(self, "_document", None)
        if document is not None \
                and getattr(self, "_effect_baseline", None) is not None:
            before_details = getattr(self, "_details", None)
            old_snapshot = effect_snapshot(
                document, self.entries, before_details)
            new_snapshot = effect_snapshot(
                document, self.entries, details)
            # Compute the adjusted baseline and the Apply record
            # before assigning anything, so a failure leaves
            # details, baseline, and records exactly as they were
            # (Proposal 0039 stage 2). The record replays this
            # adjustment after a reload; the saved queue itself
            # is never edited.
            new_baseline = adjust_effect_baseline(
                self._effect_baseline, old_snapshot, new_snapshot)
            record = ("details",
                      self._copy_queue_rows(self.entries),
                      before_details,
                      self._copy_queue_rows(self.entries),
                      details)
            applies = list(getattr(
                self, "_effect_baseline_applies", []))
            applies.append(record)
            self._effect_baseline = new_baseline
            self._effect_baseline_applies = applies
        self._details = details
        self._note_queue_mutation()
        self.refresh_queue()

    def open_course_details(self):
        """The Course details… modal (Proposal 0037)."""
        if getattr(self, "_details_dialog", None) is not None:
            try:
                if self._details_dialog.winfo_exists():
                    self._details_dialog.lift()
                    self._details_dialog.focus_force()
                    return
            except Exception:
                pass
        details = getattr(self, "_details", CourseDetails())
        dialog = tk.Toplevel(self.window)
        self._details_dialog = dialog
        dialog.title("Course details")
        dialog.configure(bg=theme.BG_WINDOW)
        dialog.transient(self.window)
        pad = scale_pixels(18, self._dpi_scale)
        gap = scale_pixels(6, self._dpi_scale)
        frame = tk.Frame(dialog, bg=theme.BG_WINDOW, padx=pad,
                         pady=scale_pixels(14, self._dpi_scale))
        frame.pack(fill="both", expand=True)
        seed = {
            "translit": details.translit,
            "scripter": details.scripter,
            "description": details.description,
            "banner": details.banner,
            "background": details.background,
            "lives": "" if details.lives == 0 else str(details.lives),
            "meter": ("" if details.meter is None
                      else str(details.meter)),
            "gain": ("" if details.gain == 0
                     else format_course_gain(details.gain)),
        }
        self._details_vars = {}
        self._details_browse_buttons = {}
        self._details_buttons = {}
        rows = [
            ("translit", "Translit", None),
            ("scripter", "Scripter", None),
            ("description", "Description", None),
            ("banner", "Banner", "browse"),
            ("background", "Background", "browse"),
            ("lives", "Lives", None),
            ("repeat", "Endless (repeat)", "check"),
            ("meter", "Custom meter (Regular)", None),
            ("gain", "Time bonus (seconds; applies to fixed "
                     "songs from this point)", None),
        ]
        for row, (field, label, kind) in enumerate(rows):
            tk.Label(frame, text=label, anchor="w",
                     fg=theme.TEXT_FIELD_LABEL, bg=theme.BG_WINDOW,
                     font=theme.FONT_BODY).grid(
                         row=row, column=0, sticky="w",
                         pady=(0, gap), padx=(0, gap))
            if kind == "check":
                variable = tk.BooleanVar(value=details.repeat)
                self._details_vars[field] = variable
                tk.Checkbutton(
                    frame, variable=variable, bg=theme.BG_WINDOW,
                    fg=theme.TEXT_PRIMARY, selectcolor=theme.BG_INPUT,
                    activebackground=theme.BG_WINDOW,
                    font=theme.FONT_BODY).grid(
                        row=row, column=1, sticky="w", pady=(0, gap))
                continue
            variable = tk.StringVar(value=seed[field])
            self._details_vars[field] = variable
            entry = tk.Entry(
                frame, textvariable=variable, width=42,
                bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
                insertbackground=theme.CURSOR, relief="flat",
                font=theme.FONT_BODY,
                highlightthickness=scale_pixels(1, self._dpi_scale),
                highlightbackground=theme.BORDER,
                highlightcolor=theme.ACCENT)
            entry.grid(row=row, column=1, sticky="ew",
                       pady=(0, gap))
            if field == "gain":
                self._details_gain_entry = entry
            if kind == "browse":
                button = self._button(
                    frame, "Browse…",
                    lambda field=field: self._browse_details_image(field))
                if not getattr(self, "_current_path", None):
                    button.configure(state="disabled")
                button.grid(row=row, column=2, sticky="w",
                            padx=(gap, 0), pady=(0, gap))
                self._details_browse_buttons[field] = button
        frame.grid_columnconfigure(1, weight=1)
        # A position-0 override shadows the time bonus: disable
        # the field with the reason named rather than accepting
        # an edit that would do nothing (Proposal 0038).
        shadow = first_entry_gain_shadow(self.entries)
        if shadow is not None and self._details_gain_entry:
            self._details_gain_entry.configure(state="disabled")
        hint = tk.Label(
            frame,
            text=("Empty banner means the same-basename image beside "
                 "the course file. The time bonus makes the course "
                 "Survival unless the first entry is a #SONGSELECT "
                 "criteria entry, which does not receive it; it "
                 "still applies to later fixed songs."
                 + (f" The time bonus is {shadow}."
                    if shadow is not None else "")),
            fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
            font=theme.FONT_SMALL, justify="left",
            wraplength=scale_pixels(520, self._dpi_scale))
        hint.grid(row=len(rows), column=0, columnspan=3, sticky="w",
                  pady=(gap, gap))
        buttons = tk.Frame(frame, bg=theme.BG_WINDOW)
        buttons.grid(row=len(rows) + 1, column=0, columnspan=3,
                     sticky="e")

        def apply(_event=None):
            raw = {field: variable.get()
                   for field, variable in self._details_vars.items()}
            new_details, error = self._details_from_input(raw)
            if error is not None:
                messagebox.showerror(
                    "Course details", error, parent=dialog)
                return "break"
            if shadow is not None:
                # Applying other fields preserves the shadowed
                # details gain untouched (Proposal 0038).
                new_details = dataclasses.replace(
                    new_details, gain=details.gain)
            self._details_dialog = None
            dialog.destroy()
            self._apply_details(new_details)
            return "break"

        def cancel(_event=None):
            self._details_dialog = None
            dialog.destroy()
            return "break"

        cancel_button = self._button(buttons, "Cancel", cancel)
        cancel_button.pack(side="right")
        apply_button = self._button(
            buttons, "Apply", apply, primary=True)
        apply_button.pack(side="right", padx=(0, gap))
        self._details_buttons = {
            "Apply": apply_button, "Cancel": cancel_button}
        dialog.bind("<Escape>", cancel)
        dialog.bind("<Return>", apply)
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        dialog.focus_force()

    # --- Entry settings (Proposal 0038) ---------------------

    def _entry_settings_on_click(self, event):
        """Double/right-click: select that row alone, then open."""
        if self.tree is None:
            return None
        if self.tree.identify_region(event.x, event.y) == "heading":
            return None
        item = self.tree.identify_row(event.y)
        if not item:
            return None
        self.tree.selection_set(item)
        self.tree.focus(item)
        self.open_entry_settings(int(item))
        return "break"

    def _entry_settings_on_return(self, _event=None):
        selected = self._selected_indices()
        if len(selected) != 1:
            return None
        self.open_entry_settings(selected[0])
        return "break"

    def _entry_from_input(self, raw, current, gain_editable,
                          attacks=None):
        """Validate modal input into EntrySettings, or an error.

        Validation runs per changed field only, as in details,
        so an existing value the builder would refuse to write
        round-trips untouched while another field is edited.
        Attacks arrive already validated by the list editor;
        None carries the current tuple through (preserved
        read-only list, criteria).
        """
        secret = raw["secret"]
        values = {
            "secret": None if secret == "default" else secret,
            "no_difficult": bool(raw["no_difficult"]),
            "attacks": (current.attacks if attacks is None
                        else tuple(attacks)),
        }
        award_text = str(raw["award"]).strip()
        seed_award = "" if current.award is None else str(current.award)
        if award_text == seed_award:
            values["award"] = current.award
        elif not award_text:
            values["award"] = None
        elif not re.fullmatch(r"[0-9]+", award_text):
            return None, (
                "Award lives must be a non-negative whole number, "
                "or blank for the theme to decide.")
        elif int(award_text) > 2147483647:
            return None, (
                "Award lives is larger than the game can read "
                "back (at most 2,147,483,647).")
        else:
            values["award"] = int(award_text)
        mods_text = str(raw["mods"])
        if mods_text == current.mods:
            values["mods"] = current.mods
        else:
            canonical, error = normalize_entry_mods(mods_text)
            if error:
                return None, error
            values["mods"] = canonical
        gain_text = str(raw["gain"]).strip()
        seed_gain = ("" if current.gain is None
                     else format_course_gain(current.gain))
        if not gain_editable or gain_text == seed_gain:
            values["gain"] = current.gain
        elif not gain_text:
            values["gain"] = None
        elif not re.fullmatch(
                r"[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?"
                r"|\.[0-9]+(?:[eE][+-]?[0-9]+)?", gain_text):
            return None, (
                "Time bonus must be a non-negative number of "
                "seconds, or blank to inherit.")
        else:
            gain = float(gain_text)
            if gain > 3.4028235e38:
                return None, (
                    "Time bonus is larger than the game can read "
                    "back.")
            values["gain"] = struct.unpack(
                "f", struct.pack("f", gain))[0]
        return EntrySettings(**values), None

    def _apply_entry_settings(self, index, settings):
        """Replace one row's settings, replace-rule re-baselining
        the effect warning so a deliberate edit warns about
        nothing and a pre-existing warning survives (0038)."""
        document = getattr(self, "_document", None)
        old_snapshot = None
        if document is not None \
                and getattr(self, "_effect_baseline", None) is not None:
            old_snapshot = effect_snapshot(
                document, self.entries,
                getattr(self, "_details", None))
        row = dict(self.entries[index])
        row["_entry_settings"] = settings
        if old_snapshot is not None:
            # Snapshot the prospective queue and compute the
            # adjusted baseline and Apply record before assigning
            # anything, so a failure cannot leave a half-applied
            # row, baseline, or record behind (PR #398 panel;
            # Proposal 0039 stage 2). The record's before/after
            # queues differ only in this row's settings; added
            # and duplicated rows record the same way as opened
            # ones, with no identity guard.
            prospective = list(self.entries)
            prospective[index] = row
            details = getattr(self, "_details", None)
            new_snapshot = effect_snapshot(
                document, prospective, details)
            new_baseline = adjust_entry_effect_baseline(
                self._effect_baseline, old_snapshot, new_snapshot)
            record = ("entry",
                      self._copy_queue_rows(self.entries),
                      details,
                      self._copy_queue_rows(prospective),
                      details)
            applies = list(getattr(
                self, "_effect_baseline_applies", []))
            applies.append(record)
            self._effect_baseline = new_baseline
            self._effect_baseline_applies = applies
        self.entries[index] = row
        self._note_queue_mutation()
        self.refresh_queue([index])
        if self.tree is not None:
            self.tree.focus_set()

    def open_entry_settings(self, index=None):
        """The Entry settings… modal for one entry (0038)."""
        if getattr(self, "_entry_dialog", None) is not None:
            try:
                if self._entry_dialog.winfo_exists():
                    self._entry_dialog.lift()
                    self._entry_dialog.focus_force()
                    return
            except Exception:
                pass
        if index is None:
            selected = self._selected_indices()
            if len(selected) != 1:
                return
            index = selected[0]
        if not 0 <= index < len(self.entries):
            return
        row = self.entries[index]
        node = row.get("_course_entry")
        criteria = node is not None and node.kind == "songselect"
        current = row_entry_settings(row)
        self._entry_index = index
        dialog = tk.Toplevel(self.window)
        self._entry_dialog = dialog
        dialog.title("Entry settings")
        dialog.configure(bg=theme.BG_WINDOW)
        dialog.transient(self.window)
        pad = scale_pixels(18, self._dpi_scale)
        gap = scale_pixels(6, self._dpi_scale)
        frame = tk.Frame(dialog, bg=theme.BG_WINDOW, padx=pad,
                         pady=scale_pixels(14, self._dpi_scale))
        frame.pack(fill="both", expand=True)
        heading = str(row.get("Title", "") or "Entry")
        if row.get("Difficulty"):
            heading += f" — {row['Difficulty']}"
        tk.Label(frame, text=heading, anchor="w",
                 fg=theme.TEXT_TITLE, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).grid(
                     row=0, column=0, columnspan=2, sticky="w",
                     pady=(0, gap))
        path = node.path if node is not None else row.get(
            "Course path", "")
        default_word = entry_secret_default(path)
        if default_word == "hidden":
            default_label = "Default (hidden for a random pick)"
        else:
            default_label = "Default (shown)"
        self._entry_vars = {}
        self._entry_widgets = {}
        state = "disabled" if criteria else "normal"
        # Contents-list secret: Default / Show / Hide.
        tk.Label(frame, text="On the contents list", anchor="w",
                 fg=theme.TEXT_FIELD_LABEL, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).grid(
                     row=1, column=0, sticky="w", pady=(0, gap),
                     padx=(0, gap))
        secret_var = tk.StringVar(
            value=current.secret or "default")
        self._entry_vars["secret"] = secret_var
        secret_row = tk.Frame(frame, bg=theme.BG_WINDOW)
        secret_row.grid(row=1, column=1, sticky="w", pady=(0, gap))
        first_control = None
        for value, label in (("default", default_label),
                             ("show", "Show"), ("hide", "Hide")):
            button = tk.Radiobutton(
                secret_row, text=label, value=value,
                variable=secret_var, bg=theme.BG_WINDOW,
                fg=theme.TEXT_PRIMARY, selectcolor=theme.BG_INPUT,
                activebackground=theme.BG_WINDOW,
                font=theme.FONT_BODY, state=state)
            button.pack(side="left", padx=(0, gap))
            self._entry_widgets[f"secret_{value}"] = button
            if first_control is None:
                first_control = button
        # Locked difficulty.
        nodiff_var = tk.BooleanVar(value=current.no_difficult)
        self._entry_vars["no_difficult"] = nodiff_var
        nodiff = tk.Checkbutton(
            frame,
            text="Use this difficulty at every course difficulty",
            variable=nodiff_var, bg=theme.BG_WINDOW,
            fg=theme.TEXT_PRIMARY, selectcolor=theme.BG_INPUT,
            activebackground=theme.BG_WINDOW,
            font=theme.FONT_BODY, state=state)
        nodiff.grid(row=2, column=0, columnspan=2, sticky="w",
                    pady=(0, gap))
        self._entry_widgets["no_difficult"] = nodiff

        def add_entry(row_index, field, label, seed, hint=None):
            tk.Label(frame, text=label, anchor="w",
                     fg=theme.TEXT_FIELD_LABEL, bg=theme.BG_WINDOW,
                     font=theme.FONT_BODY).grid(
                         row=row_index, column=0, sticky="w",
                         pady=(0, gap), padx=(0, gap))
            variable = tk.StringVar(value=seed)
            self._entry_vars[field] = variable
            entry = tk.Entry(
                frame, textvariable=variable, width=42,
                bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
                insertbackground=theme.CURSOR, relief="flat",
                font=theme.FONT_BODY,
                highlightthickness=scale_pixels(1, self._dpi_scale),
                highlightbackground=theme.BORDER,
                highlightcolor=theme.ACCENT, state=state)
            entry.grid(row=row_index, column=1, sticky="ew",
                       pady=(0, gap))
            self._entry_widgets[field] = entry
            if hint:
                tk.Label(frame, text=hint, anchor="w",
                         fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                         font=theme.FONT_SMALL, justify="left",
                         wraplength=scale_pixels(
                             520, self._dpi_scale)).grid(
                                 row=row_index + 1, column=0,
                                 columnspan=2, sticky="w",
                                 pady=(0, gap))
            return entry

        add_entry(
            3, "award", "Award lives",
            "" if current.award is None else str(current.award),
            "Blank lets the theme decide; 0 is a real value. "
            "Only used in Oni (battery-lives) courses; granted "
            "at the end of this song.")
        add_entry(
            5, "mods", "Whole-song mods", current.mods,
            "Comma-separated, for example reverse, 2x, 50% wave.")
        inherited = entry_gain_inherited(
            getattr(self, "_document", None), self.entries,
            getattr(self, "_details", None), index)
        gain_editable = not criteria and not (
            index == 0 and current.gain is None)
        gain_entry = add_entry(
            7, "gain", "Time bonus from this song onward",
            "" if current.gain is None
            else format_course_gain(current.gain),
            "Blank inherits "
            f"{format_course_gain(inherited)}s. It stays in "
            "effect for later songs until changed again. Only "
            "used in Survival (time-meter) courses; the theme's "
            "minimum time still applies.")
        if not gain_editable and not criteria:
            gain_entry.configure(state="disabled")

        # Timed attacks (stage 2): list over Start/Length/Mods
        # fields with Add/Update/Remove. Preserved attacks
        # (unclean directives) make the whole list read-only:
        # regenerating around one could reorder overlapping
        # attacks. A zero-attack preserved directive is a
        # note and does not block editing.
        preserved_attacks = tuple(
            getattr(node, "preserved_attacks", ()) or ())
        attacks_readonly = criteria or bool(preserved_attacks)
        self._entry_attacks = list(current.attacks)
        self._entry_attacks_readonly = attacks_readonly
        attack_state = "disabled" if attacks_readonly else "normal"
        tk.Label(frame, text="Timed attacks", anchor="w",
                 fg=theme.TEXT_FIELD_LABEL, bg=theme.BG_WINDOW,
                 font=theme.FONT_BODY).grid(
                     row=9, column=0, sticky="nw", pady=(0, gap),
                     padx=(0, gap))
        attack_box = tk.Frame(frame, bg=theme.BG_WINDOW)
        attack_box.grid(row=9, column=1, sticky="ew",
                        pady=(0, gap))
        attack_list = tk.Listbox(
            attack_box, height=4, exportselection=False,
            bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
            selectbackground=theme.ACCENT,
            selectforeground=theme.TEXT_ON_ACCENT,
            relief="flat", font=theme.FONT_BODY,
            highlightthickness=scale_pixels(1, self._dpi_scale),
            highlightbackground=theme.BORDER,
            highlightcolor=theme.ACCENT, state=attack_state)
        attack_scroll = tk.Scrollbar(
            attack_box, orient="vertical",
            command=attack_list.yview)
        attack_list.configure(yscrollcommand=attack_scroll.set)
        attack_list.pack(side="left", fill="both", expand=True)
        attack_scroll.pack(side="right", fill="y")
        self._entry_widgets["attacks"] = attack_list
        # Display in source order for opened entries.
        display_attacks = []
        if node is not None and node.attack_directives:
            for record in node.attack_directives:
                for attack in record.attacks:
                    display_attacks.append(
                        (attack, not record.clean))
        else:
            display_attacks = [
                (attack, False) for attack in current.attacks]
            display_attacks += [
                (attack, True) for attack in preserved_attacks]

        def attack_label(attack, preserved=False):
            label = (
                f"{format_course_gain(attack.start)}s for "
                f"{format_course_gain(attack.length)}s: "
                f"{attack.mods}")
            return f"Preserved: {label}" if preserved else label

        def refresh_attack_list(select=None):
            attack_list.configure(state="normal")
            attack_list.delete(0, "end")
            if attacks_readonly and display_attacks:
                rows = display_attacks
            else:
                rows = [(attack, False)
                        for attack in self._entry_attacks]
            for attack, preserved in rows:
                attack_list.insert(
                    "end", attack_label(attack, preserved))
            if select is not None and rows:
                select = max(0, min(select, len(rows) - 1))
                attack_list.selection_set(select)
                attack_list.see(select)
            attack_list.configure(state=attack_state)
            # Programmatic selection does not fire
            # <<ListboxSelect>>, so refill the fields here:
            # after Remove they would otherwise still hold the
            # removed attack's values, and Update would write
            # them over the survivor (PR #399 panel).
            fill_attack_fields()

        attack_fields = tk.Frame(frame, bg=theme.BG_WINDOW)
        attack_fields.grid(row=10, column=1, sticky="ew",
                           pady=(0, gap))
        for column, (field, label, width) in enumerate((
                ("attack_start", "Start", 8),
                ("attack_length", "Length", 8),
                ("attack_mods", "Mods", 24))):
            tk.Label(attack_fields, text=label, anchor="w",
                     fg=theme.TEXT_FIELD_LABEL,
                     bg=theme.BG_WINDOW,
                     font=theme.FONT_SMALL).grid(
                         row=0, column=column * 2, sticky="w",
                         padx=(0, gap))
            variable = tk.StringVar(value="")
            self._entry_vars[field] = variable
            entry = tk.Entry(
                attack_fields, textvariable=variable,
                width=width, bg=theme.BG_INPUT,
                fg=theme.TEXT_PRIMARY,
                insertbackground=theme.CURSOR, relief="flat",
                font=theme.FONT_BODY,
                highlightthickness=scale_pixels(
                    1, self._dpi_scale),
                highlightbackground=theme.BORDER,
                highlightcolor=theme.ACCENT, state=attack_state)
            entry.grid(row=0, column=column * 2 + 1, sticky="ew",
                       padx=(0, gap))
            self._entry_widgets[field] = entry
        attack_fields.grid_columnconfigure(5, weight=1)
        attack_buttons = tk.Frame(frame, bg=theme.BG_WINDOW)
        attack_buttons.grid(row=11, column=1, sticky="w",
                            pady=(0, gap))

        def selected_attack():
            selection = attack_list.curselection()
            return selection[0] if selection else None

        def refresh_attack_buttons():
            selected = selected_attack()
            editable = not attacks_readonly
            self._entry_attack_buttons["Add"].configure(
                state="normal" if editable else "disabled")
            for name in ("Update selected", "Remove selected"):
                self._entry_attack_buttons[name].configure(
                    state="normal" if editable
                    and selected is not None else "disabled")

        def fill_attack_fields(_event=None):
            selected = selected_attack()
            if selected is not None and not attacks_readonly \
                    and selected < len(self._entry_attacks):
                attack = self._entry_attacks[selected]
                self._entry_vars["attack_start"].set(
                    format_course_gain(attack.start))
                self._entry_vars["attack_length"].set(
                    format_course_gain(attack.length))
                self._entry_vars["attack_mods"].set(attack.mods)
            elif not attacks_readonly:
                for field in ("attack_start", "attack_length",
                              "attack_mods"):
                    self._entry_vars[field].set("")
            refresh_attack_buttons()

        def read_attack_fields():
            attack, error = timed_attack_from_input(
                self._entry_vars["attack_start"].get(),
                self._entry_vars["attack_length"].get(),
                self._entry_vars["attack_mods"].get())
            if error is not None:
                messagebox.showerror(
                    "Entry settings", error, parent=dialog)
            return attack

        def add_attack():
            attack = read_attack_fields()
            if attack is None:
                return
            self._entry_attacks.append(attack)
            refresh_attack_list(len(self._entry_attacks) - 1)

        def update_attack():
            selected = selected_attack()
            if selected is None:
                return
            attack = read_attack_fields()
            if attack is None:
                return
            self._entry_attacks[selected] = attack
            refresh_attack_list(selected)

        def remove_attack():
            selected = selected_attack()
            if selected is None:
                return
            del self._entry_attacks[selected]
            refresh_attack_list(
                min(selected, len(self._entry_attacks) - 1)
                if self._entry_attacks else None)

        self._entry_attack_buttons = {}
        for name, command in (("Add", add_attack),
                              ("Update selected", update_attack),
                              ("Remove selected", remove_attack)):
            button = self._button(attack_buttons, name, command)
            button.pack(side="left", padx=(0, gap))
            self._entry_attack_buttons[name] = button
            self._entry_widgets[f"attack_{name}"] = button
        attack_list.bind("<<ListboxSelect>>", fill_attack_fields)
        refresh_attack_list()
        tk.Label(
            frame,
            text="Start and length are seconds into this song; "
                 "for example 10, 5, reverse, 2x.",
            anchor="w", fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
            font=theme.FONT_SMALL, justify="left",
            wraplength=scale_pixels(520, self._dpi_scale)).grid(
                row=12, column=0, columnspan=2, sticky="w",
                pady=(0, gap))
        notes = []
        if index == 0 and current.gain is None and not criteria:
            notes.append(
                "The first entry's time bonus is the course "
                "time bonus — set it in Course details.")
        elif index == 0 and current.gain is not None:
            notes.append(
                "This overrides the course time bonus from the "
                "first entry; clearing it returns to the "
                "Course details value.")
        if node is not None \
                and node.classification == "unresolved":
            notes.append(
                "This entry does not match the library, so in "
                "the game its time bonus and timed mods apply "
                "to the next matching song.")
        if node is not None \
                and node.classification == "invalid-entry":
            notes.append(
                "The game drops this malformed entry, so its "
                "time bonus and timed mods apply to the next "
                "song; its other settings have no effect.")
        if preserved_attacks and not criteria:
            notes.append(
                "Some timed attacks on this entry are preserved "
                "as written and cannot be edited here, so the "
                "whole timed-attack list is read-only; hand-edit "
                "the course file to change them.")
        for note in getattr(node, "preserved_notes", ()) or ():
            notes.append(f"Preserved as written: {note}")
        if criteria:
            summary = entry_settings_summary(row)
            preserved = (
                f"Preserved before this entry: {summary}. "
                if summary else "")
            notes.append(
                preserved
                + "Criteria entries are preserved as written "
                "and are not editable yet.")
        note_row = 13
        for note in notes:
            tk.Label(frame, text=note, anchor="w",
                     fg=theme.TEXT_MUTED, bg=theme.BG_WINDOW,
                     font=theme.FONT_SMALL, justify="left",
                     wraplength=scale_pixels(
                         520, self._dpi_scale)).grid(
                             row=note_row, column=0, columnspan=2,
                             sticky="w", pady=(0, gap))
            note_row += 1
        frame.grid_columnconfigure(1, weight=1)
        buttons = tk.Frame(frame, bg=theme.BG_WINDOW)
        buttons.grid(row=note_row, column=0, columnspan=2,
                     sticky="e")

        def apply(_event=None):
            # Typed attack values that were never Added (or
            # Updated into the selection) would otherwise be
            # dropped silently (PR #399 panel). Ask, unless
            # the fields already match the selected attack.
            if not attacks_readonly:
                typed = tuple(
                    self._entry_vars[field].get()
                    for field in ("attack_start",
                                  "attack_length",
                                  "attack_mods"))
                if any(value.strip() for value in typed):
                    selected = selected_attack()
                    current_attack = (
                        self._entry_attacks[selected]
                        if selected is not None
                        and selected < len(self._entry_attacks)
                        else None)
                    parsed, error = timed_attack_from_input(
                        *typed)
                    if current_attack is None or error is not None \
                            or parsed != current_attack:
                        if current_attack is not None:
                            question = (
                                "The Start/Length/Mods values "
                                "have not been updated into the "
                                "selected timed attack. Update "
                                "the selected attack with them "
                                "before applying?")
                        else:
                            question = (
                                "The Start/Length/Mods values "
                                "have not been added as a timed "
                                "attack. Add them before "
                                "applying?")
                        answer = messagebox.askyesnocancel(
                            "Entry settings", question,
                            parent=dialog)
                        if answer is None:
                            return "break"
                        if answer:
                            attack = read_attack_fields()
                            if attack is None:
                                return "break"
                            if current_attack is not None:
                                self._entry_attacks[
                                    selected] = attack
                            else:
                                self._entry_attacks.append(attack)
            raw = {
                "secret": self._entry_vars["secret"].get(),
                "no_difficult": self._entry_vars[
                    "no_difficult"].get(),
                "award": self._entry_vars["award"].get(),
                "mods": self._entry_vars["mods"].get(),
                "gain": self._entry_vars["gain"].get(),
            }
            settings, error = self._entry_from_input(
                raw, current, gain_editable,
                attacks=None if attacks_readonly
                else self._entry_attacks)
            if error is not None:
                messagebox.showerror(
                    "Entry settings", error, parent=dialog)
                return "break"
            self._entry_dialog = None
            dialog.destroy()
            self._apply_entry_settings(index, settings)
            return "break"

        def cancel(_event=None):
            self._entry_dialog = None
            self._entry_vars = {}
            self._entry_widgets = {}
            dialog.destroy()
            return "break"

        if criteria:
            close_button = self._button(buttons, "Close", cancel,
                                        primary=True)
            close_button.pack(side="right")
            self._entry_buttons = {"Close": close_button}
            first_control = close_button
        else:
            cancel_button = self._button(buttons, "Cancel", cancel)
            cancel_button.pack(side="right")
            apply_button = self._button(
                buttons, "Apply", apply, primary=True)
            apply_button.pack(side="right", padx=(0, gap))
            self._entry_buttons = {
                "Apply": apply_button, "Cancel": cancel_button}
        dialog.bind("<Escape>", cancel)
        # No Return-to-apply binding in either stage (0038).
        dialog.protocol("WM_DELETE_WINDOW", cancel)
        dialog.grab_set()
        dialog.focus_force()
        if first_control is not None:
            first_control.focus_set()

    def _browse_details_image(self, field):
        """Pick a banner/background image, relativized (Proposal 0037)."""
        # The picker starts in the folder as spelled. An
        # image picked under that spelling keeps the spelled
        # remainder, so a linked subfolder stays named as
        # the game will traverse it; otherwise the relative
        # path is computed between the real folders, so a
        # course folder reached through a link (or a mapped
        # drive) still relativizes to the plain filename,
        # and a current path through a link followed by ".."
        # does not relativize against a different folder.
        folder = os.path.dirname(self._current_path)
        path = filedialog.askopenfilename(
            parent=self._details_dialog or self.window,
            title="Choose image", initialdir=folder,
            filetypes=[("Image files", "*.png *.jpg *.jpeg *.gif *.bmp"),
                       ("All files", "*.*")])
        if not path:
            return
        resolved_image = os.path.join(
            os.path.realpath(os.path.dirname(path)),
            os.path.basename(path))
        relative = relative_course_path(
            resolved_image, os.path.realpath(folder))
        # A ".." in either spelling would make the textual
        # prefix name a different folder than the OS
        # resolves, so only keep the spelled remainder
        # when neither path has one.
        if folder and ".." not in folder.replace(
                "\\", "/").split("/") and ".." not in path.replace(
                    "\\", "/").split("/"):
            under = os.path.join(
                os.path.normcase(os.path.abspath(folder)), "")
            picked = os.path.abspath(path)
            if os.path.normcase(picked).startswith(under):
                relative = picked[len(under):].replace(
                    os.sep, "/")
        if relative is None:
            messagebox.showerror(
                "Cannot use that image",
                "That image is on a different drive, so its path "
                "cannot be written relative to the course file. "
                "The field was left as it was.",
                parent=self._details_dialog or self.window)
            return
        self._details_vars[field].set(relative)

    def new_course(self):
        """Detach from the open file and start fresh (Proposal 0036).

        The held flag clears only on success, and the record
        clears explicitly rather than through the seam: after
        a restored title-only record pre-populates held rows,
        a seam-silent reset would leave the old title to
        restore at next open (Proposal 0042).
        """
        if not self._confirm_discard("Starting a new course"):
            return
        self.entries = []
        self._last_removal = None
        self._set_title_programmatic("")
        self._detach_document()
        self._details = CourseDetails()
        self._queue_held = False
        error = self._explicit_clear_queue()
        self.refresh_queue()
        report = "New course."
        if error:
            report += " " + self._queue_failure_note(None, error)
        self._set_dialog_status(report)

    def _courses_initialdir(self):
        """The resolved courses folder, for picker starting folders.

        The folder when it exists, else None and the pickers
        behave exactly as before Proposal 0040 (section 4.5).
        """
        provider = getattr(self, "_courses_dir_provider", None)
        if provider is None:
            return None
        path, _source = provider()
        if path and os.path.isdir(path):
            return path
        return None

    def _course_renamed(self, old_path, new_path):
        """The open course was renamed in Manage courses.

        Only the current path and heading move; baselines,
        bytes, and dirty state are untouched, because the
        file's contents did not change (Proposal 0040,
        section 4.4). The next Save writes to the new name
        under the usual external-change check.
        """
        # The dialog compared before the operation (samefile,
        # so a symlinked root still recognised the open
        # course); after the rename the old path is gone and
        # that comparison cannot be repeated here.
        if not getattr(self, "_current_path", None):
            return
        self._current_path = new_path
        self._update_heading_and_save_button()

    def open_course_management(self):
        """Open Manage courses… (Proposal 0040).

        The dialog is built lazily on first use, supplying this
        builder's own methods as its callbacks; it holds no
        builder reference. Without a provider the menu entry is
        disabled and this does nothing.
        """
        provider = getattr(self, "_courses_dir_provider", None)
        if provider is None:
            return
        dialog = getattr(self, "_management_dialog", None)
        if dialog is None:
            dialog = CourseManagementDialog(
                parent=self.window, button_factory=self._button,
                dpi_scale=self._dpi_scale,
                courses_dir_provider=provider,
                open_course=self._open_course_path,
                current_path=lambda: getattr(
                    self, "_current_path", None),
                on_renamed=self._course_renamed,
                open_data_paths=getattr(
                    self, "_open_data_paths", None))
            self._management_dialog = dialog
        dialog.open()

    def open_course(self):
        """Open an existing .crs into the queue (Proposal 0036).

        The picker starts in the resolved courses folder when one
        exists (Proposal 0040, section 4.5); the open itself is
        _open_course_path, shared with Manage courses.
        """
        options = {}
        initialdir = self._courses_initialdir()
        if initialdir is not None:
            options["initialdir"] = initialdir
        path = filedialog.askopenfilename(
            parent=self.window, title="Open course",
            filetypes=[("ITGmania course files", "*.crs"),
                       ("All files", "*.*")],
            **options,
        )
        if not path:
            return
        self._open_course_path(path)

    def _open_course_path(self, path):
        """Open the course at path into the queue (Proposal 0036).

        The file is read, parsed, and resolved into temporary state
        first; only then is discarding the current queue/document
        confirmed. A cancelled confirmation or a failed open
        leaves everything exactly as it was.
        """
        try:
            with open(path, "rb") as handle:
                data = handle.read()
        except OSError as exc:
            messagebox.showerror(
                "Could not read course", str(exc), parent=self.window)
            return
        try:
            document, nodes = parse_course_document(data)
        except UnicodeError as exc:
            messagebox.showerror(
                "Could not read course",
                f"The course could not be read as UTF-8.\n\n{exc}",
                parent=self.window)
            return
        except ValueError as exc:
            messagebox.showwarning(
                "Not a readable course", str(exc), parent=self.window)
            return
        rows = resolve_course_entries(nodes, self._library_rows())
        if not self._confirm_discard("Opening this course"):
            return
        # Opening consumes the saved queue: the explicit clear
        # reports after the confirmation and before the
        # document attaches, since the seam does nothing once
        # a document is open (Proposal 0042). A failed clear
        # stays pending and the opened course proceeds.
        self._queue_held = False
        clear_error = self._explicit_clear_queue()
        self._document = document
        self._details = document.details
        self.entries = rows
        self._last_removal = None
        self._next_identity = max(
            [node.entry_id for node in nodes], default=-1) + 1
        self._set_title_programmatic(document.title)
        self._rebaseline(data, path)
        self.refresh_queue()
        unresolved = sum(
            1 for row in rows
            if row["_course_entry"].classification == "unresolved")
        invalid = sum(
            1 for row in rows
            if row["_course_entry"].classification
            == "invalid-entry")
        report = (f"Opened {os.path.basename(path)}: "
                  f"{len(rows)} entries.")
        if unresolved:
            report += (f" {unresolved} could not be matched to the "
                       "library.")
        if invalid:
            report += (
                f" {invalid} malformed entr"
                f"{'y is' if invalid == 1 else 'ies are'} "
                "dropped by the game.")
        if clear_error:
            report += " " + self._queue_failure_note(
                None, clear_error)
        self._set_dialog_status(report)

    def save_course(self):
        """The primary save button: overwrite, or save-new if fresh."""
        if getattr(self, "_current_path", None):
            self._save_current()
        else:
            self.save_new()

    def _serialized_bytes(self, title):
        if getattr(self, "_document", None) is not None:
            return serialize_course_document(
                self._document, self.entries, title,
                getattr(self, "_details", None))
        body = format_new_course(
            title, course_song_lines(self.entries),
            details=getattr(self, "_details", None))
        return body.encode("utf-8")

    def _save_current(self):
        title = self.title_var.get().strip()
        # Prospective output (Proposal 0043 stage 1): the
        # exact repaired bytes are built first, every
        # confirmation is computed against them, and those
        # same bytes -- never a reserialization -- are what
        # the backstop verifies and the write replaces.
        data = self._serialized_bytes(title)
        if not self.validate(title):
            return
        path = self._current_path
        if not os.path.exists(path):
            # Deletion is an external change like any other.
            if not messagebox.askyesno(
                    "Course file deleted",
                    f"{os.path.basename(path)} no longer exists on "
                    "disk. Recreate it?",
                    parent=self.window):
                return
        else:
            try:
                with open(path, "rb") as handle:
                    current = handle.read()
            except OSError as exc:
                messagebox.showerror(
                    "Could not read course", str(exc),
                    parent=self.window)
                return
            if hashlib.sha256(current).hexdigest() \
                    != self._baseline_hash:
                if not messagebox.askyesno(
                        "Course changed on disk",
                        f"{os.path.basename(path)} changed on disk "
                        "since it was opened. Overwrite those changes?",
                        parent=self.window):
                    return
        refusal = verify_course_write(
            data, getattr(self, "_document", None),
            self.entries, title,
            getattr(self, "_details", None),
            confirmed=getattr(
                self, "_confirmed_differences", ()))
        if refusal is not None:
            messagebox.showerror(
                "Could not save course", refusal,
                parent=self.window)
            return
        try:
            write_course_bytes_atomically(data, path)
        except OSError as exc:
            messagebox.showerror(
                "Could not save course", str(exc), parent=self.window)
            return
        self._reload_confirmed_save(data)
        self._assign_queue_ids()
        self._rebaseline(data, path)
        self.refresh_queue()
        self._status.set(
            f"Saved course with {len(self.entries)} charts to {path}")
        self._set_dialog_status(f"Saved {os.path.basename(path)}.")

    def save_new(self):
        self._save_as_dialog("Save new course")

    def save_as(self):
        self._save_as_dialog("Save course as")

    def _save_as_dialog(self, dialog_title):
        """Save to a chosen path, which becomes current (Proposal 0036).

        Save-new and Save-as behave the same: after writing, the path
        is current, the baselines are the exact bytes written, and a
        fresh queue gains the document shell constructed from those
        bytes — so the next Save overwrites under the external-change
        check. Rows are not given nodes by the save.
        """
        title = self.title_var.get().strip()
        # Prospective output, as in _save_current: build the
        # exact bytes first, confirm against them, write
        # those same bytes (Proposal 0043 stage 1).
        data = self._serialized_bytes(title)
        if not self.validate(title):
            return
        if getattr(self, "_current_path", None):
            initial = os.path.basename(self._current_path)
        else:
            safe_name = re.sub(
                r'[<>:"/\\|?*]+', "_", title).strip(" .") or "Course"
            initial = safe_name + ".crs"
        options = {}
        if getattr(self, "_current_path", None):
            # Save-as starts in the open file's folder, not wherever
            # the dialog last was (PR #392 panel); that rule wins
            # over the courses folder (Proposal 0040, section 4.5).
            options["initialdir"] = os.path.dirname(
                self._current_path)
        else:
            # Save new starts in the resolved courses folder when
            # one exists (Proposal 0040, section 4.5).
            initialdir = self._courses_initialdir()
            if initialdir is not None:
                options["initialdir"] = initialdir
        path = filedialog.asksaveasfilename(
            parent=self.window, title=dialog_title,
            defaultextension=".crs",
            filetypes=[("ITGmania course files", "*.crs")],
            initialfile=initial, confirmoverwrite=True, **options,
        )
        if not path:
            return
        if getattr(self, "_current_path", None):
            details = getattr(self, "_details", CourseDetails())
            relative = [value for value in
                        (details.banner, details.background)
                        if value and not value.startswith("/")]
            old_folder = os.path.normcase(os.path.realpath(
                os.path.dirname(self._current_path)))
            new_folder = os.path.normcase(os.path.realpath(
                os.path.dirname(path)))
            if relative and old_folder != new_folder \
                    and not messagebox.askyesno(
                        "Banner paths are relative",
                        "The banner/background path is relative to "
                        "the course file's folder, so saving into a "
                        "different folder changes which image it "
                        "finds. The path itself will not be "
                        "rewritten, and no image file is copied.\n\n"
                        "Save there anyway?",
                        parent=self.window):
                return
        refusal = verify_course_write(
            data, getattr(self, "_document", None),
            self.entries, title,
            getattr(self, "_details", None),
            confirmed=getattr(
                self, "_confirmed_differences", ()))
        if refusal is not None:
            messagebox.showerror(
                "Could not save course", refusal,
                parent=self.window)
            return
        try:
            write_course_bytes_atomically(data, path)
        except OSError as exc:
            messagebox.showerror(
                "Could not save course", str(exc), parent=self.window)
            return
        # Saving a fresh queue consumes the saved record: the
        # explicit clear reports after the file write and
        # before the document shell attaches (the position-0
        # fold and queue-id assignment below are document
        # state, never encoded). Save-as from a document has
        # no record to clear (Proposal 0042).
        self._cancel_title_debounce()
        self._queue_held = False
        clear_error = ""
        was_fresh = getattr(self, "_document", None) is None
        if was_fresh:
            clear_error = self._explicit_clear_queue()
        folded = False
        reloaded = self._reload_confirmed_save(data)
        if was_fresh and not reloaded:
            document, _nodes = parse_course_document(data)
            self._document = document
            # Save-new position-0 fold (Proposal 0038): the
            # shell's anchored gain is the override, so fold it
            # into details and clear the row, exactly the state
            # reopening produces; generating it again would
            # duplicate it.
            if self.entries:
                first = row_entry_settings(self.entries[0])
                if first.gain is not None:
                    self._details = dataclasses.replace(
                        getattr(self, "_details", CourseDetails()),
                        gain=first.gain)
                    row = dict(self.entries[0])
                    row["_entry_settings"] = dataclasses.replace(
                        first, gain=None)
                    self.entries[0] = row
                    folded = True
        self._assign_queue_ids()
        self._rebaseline(data, path)
        self.refresh_queue()
        self._status.set(
            f"Saved course with {len(self.entries)} charts to {path}")
        dialog_report = ""
        if folded:
            dialog_report = (
                "The first entry's time bonus is now the "
                "course time bonus.")
        if clear_error:
            note = self._queue_failure_note(None, clear_error)
            dialog_report = (
                f"{dialog_report} {note}" if dialog_report
                else note)
        if dialog_report:
            self._set_dialog_status(dialog_report)
        messagebox.showinfo(
            "Course saved",
            f"Saved {title} with {len(self.entries)} charts.\n\n{path}",
            parent=self.window)

    def _same_file(self, first, second):
        try:
            return os.path.samefile(first, second)
        except OSError:
            return same_path(first, second)

    def append_to_existing(self):
        # Append serializes generated lines, so it has no honest line
        # for an opened entry (Proposal 0036): refuse any queue
        # carrying a node, plain resolved entries included.
        if any(row.get("_course_entry") is not None
               for row in self.entries):
            messagebox.showwarning(
                "Cannot append opened entries",
                "This queue contains entries opened from a course "
                "file. Appending would regenerate them and drop their "
                "directives and original spelling. Use Save or "
                "Save as… for the opened course, or start a new "
                "course with the charts you want to append.",
                parent=self.window)
            return
        if not self.validate(prompt_always=True, append=True):
            return
        options = {}
        initialdir = self._courses_initialdir()
        if initialdir is not None:
            options["initialdir"] = initialdir
        path = filedialog.askopenfilename(
            parent=self.window, title="Choose course to append to",
            filetypes=[("ITGmania course files", "*.crs"), ("All files", "*.*")],
            **options,
        )
        if not path:
            return
        if getattr(self, "_current_path", None) \
                and self._same_file(path, self._current_path):
            messagebox.showwarning(
                "Cannot append to the open course",
                "That file is the course currently open. Appending "
                "to it would leave the open document stale, and the "
                "next Save would drop the appended lines. Add the "
                "charts to the queue and Save instead.",
                parent=self.window)
            return
        details_lost = (
            getattr(self, "_details", CourseDetails())
            != CourseDetails()
            or document_has_anchored_gain(
                getattr(self, "_document", None),
                self.entries, self._title_text(),
                getattr(self, "_details", None)))
        if details_lost:
            if not messagebox.askyesno(
                    "Details will not be appended",
                    "Appending writes the queued charts only; "
                    "the course details set in this dialog will "
                    "not be written to that file. They stay in "
                    "the builder, so they can still be saved as "
                    "a new course.\n\n"
                    "Append the charts anyway?",
                    parent=self.window):
                return

        try:
            with open(path, "rb") as handle:
                existing = handle.read()
        except (OSError, UnicodeError) as exc:
            messagebox.showerror("Could not read course", str(exc), parent=self.window)
            return
        try:
            # Prospective output (Proposal 0043 stage 2):
            # the candidate object carries the exact
            # addition bytes and any activation the append
            # would cause; confirmation is asked against
            # it, and that same addition -- never rebuilt
            # or reserialized -- is what is verified and
            # written. Declining discards it.
            candidate = course_append_candidate(
                existing, self.entries)
        except UnicodeError as exc:
            messagebox.showerror(
                "Could not read course",
                "The course could not be read as "
                f"UTF-8.\n\n{exc}",
                parent=self.window)
            return
        except ValueError as exc:
            title = "Cannot append safely" if "ends with #" in str(exc) else "Not a readable course"
            messagebox.showwarning(title, str(exc), parent=self.window)
            return
        if candidate.confirmation is not None and \
                not messagebox.askyesno(
                    "Course reading would change",
                    candidate.confirmation
                    + "\n\nAppend the charts anyway?",
                    parent=self.window):
            return
        addition = candidate.addition
        refusal = verify_course_append(
            existing, addition, list(candidate.rows),
            confirmed=candidate.confirmed)
        if refusal is not None:
            messagebox.showwarning(
                "Cannot append safely", refusal,
                parent=self.window)
            return
        # The candidate was confirmed against the bytes
        # read above; if the target changed during the
        # dialogs, appending the stale candidate onto it
        # would write a reading nobody confirmed
        # (PR #437 panel). Re-read and require exact
        # equality, aborting to retry rather than
        # silently appending onto a different file. The
        # final check and the append share one handle
        # (PR #437 Revision 1 panel): closing and
        # reopening by path would let the path resolve
        # to a different file between the comparison and
        # the write. One handle narrows that race -- the
        # bytes compared are the bytes of the file the
        # addition lands in -- but without locking it
        # cannot exclude a concurrent writer changing
        # that same file between the read and the write.
        try:
            handle = open(path, "r+b")
        except OSError as exc:
            # Opening read/write is the append attempt
            # itself: a read-only target fails here, where
            # the old separate append open reported it.
            messagebox.showerror(
                "Could not append to course", str(exc),
                parent=self.window)
            return
        with handle:
            try:
                current = handle.read()
            except OSError as exc:
                messagebox.showerror(
                    "Could not read course", str(exc),
                    parent=self.window)
                return
            if current != existing:
                messagebox.showwarning(
                    "Course changed on disk",
                    f"{os.path.basename(path)} changed on "
                    "disk while the append was being "
                    "confirmed, so nothing was appended. "
                    "Append again to confirm against the "
                    "current file.",
                    parent=self.window)
                return
            try:
                handle.seek(0, os.SEEK_END)
                handle.write(addition)
                handle.flush()
            except OSError as exc:
                messagebox.showerror(
                    "Could not append to course", str(exc),
                    parent=self.window)
                return

        self._status.set(f"Appended {len(self.entries)} charts to {path}")
        # Append consumes nothing and reports nothing for an
        # already-persisted queue — healed spellings stay
        # unrewritten — but a successful append is the first
        # user change for held rows and persists them whole
        # (Proposal 0042).
        if getattr(self, "_queue_held", False) \
                and self._queue_persistence_working():
            self._queue_held = False
            self._cancel_title_debounce()
            error = self._report_current_queue()
            if error:
                self._set_dialog_status(
                    self._queue_failure_note(object(), error))
        messagebox.showinfo("Course updated", f"Appended {len(self.entries)} charts.\n\n{path}",
                            parent=self.window)
