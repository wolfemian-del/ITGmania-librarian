"""The Manage courses dialog: the courses in the selected folder.

Tk-side companion to the scanning and file-operation helpers in
library_course_management.py (Proposal 0040). The dialog lists
the .crs files in the one selected courses folder and its group
folders, and offers Open, Rename, Duplicate, Delete, and
Refresh. Everything it needs from the rest of the app arrives
through its constructor as callables it invokes at click time;
it never reaches into the builder, the shell, or settings. The
install-derived read-only policy lives here, at the dialog
boundary: the Tk-free operations enforce containment only,
since they cannot tell an install-derived root from a chosen
one.
"""

from __future__ import annotations

import os

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:
    tk = None
    ttk = None
    messagebox = None

from itgmania_library import theme
from itgmania_library.library_course_management import (
    CourseManagementError,
    delete_course,
    duplicate_course,
    rename_course,
    scan_courses,
    trash_unavailable_reason,
    validate_course_stem,
)
from itgmania_library.library_geometry import scale_pixels
from itgmania_library.window_placement import WindowPlacement

# How a file that could not be read as a course is labelled in the
# Title column; its entry count shows as an em dash.
_STATUS_LABELS = {
    "unreadable": "unreadable",
    "not-a-course": "not a course",
    "not-utf8": "not UTF-8",
}

# The dialog manages one selected folder; the game mounts more
# than one root into /Courses, so the header says so rather than
# implying the list is every course the game loads.
_ONE_FOLDER_NOTE = (
    "This lists that folder only; the game may load courses from "
    "other folders this manager does not show.")

# Shown after every rename and duplicate, unconditionally:
# whether a name was used before cannot be detected (there is
# no history, and the dialog is not given the cache path), and
# FastLoad trusts an existing Cache/Courses entry without
# comparing contents (Proposal 0040, section 4.4).
_STALE_CACHE_NOTE = (
    "The game may keep showing old contents from its cache "
    "under a reused name until Reload Songs/Courses.")


def _suffix_neighbours(course, courses):
    """Other scanned courses whose filename ends with this one.

    Course scores are reassigned to the first course whose path
    merely ends with the old filename, so a listed neighbour
    like Hard Stamina.crs can inherit Stamina.crs's scores
    (Proposal 0040, section 5) — as can the same filename in
    another group. The check covers the selected folder only,
    which is what the scan has.
    """
    folded = course.filename.casefold()
    return [other.filename for other in courses
            if other.path != course.path
            and other.filename.casefold().endswith(folded)]


def _score_consequence(course, courses, new_filename=None):
    """The score wording for a rename/delete confirmation.

    Scores are filed under the file's path. A case-only rename
    gets no warning at all, neighbour included, since the game
    matches course paths ignoring case. A rename whose new
    filename ends with the old one can carry the scores over
    by the same suffix match. Otherwise the scores generally
    stop showing under the course and a later file given the
    old name inherits them; a suffix neighbour can be handed
    them, with one of two score lists for the same difficulty
    possibly lost.
    """
    filename = course.filename
    if (new_filename is not None
            and new_filename.casefold() == filename.casefold()):
        return ""
    parts = []
    if (new_filename is not None
            and new_filename.casefold().endswith(
                filename.casefold())):
        parts.append(
            "Course high scores are filed under the file's "
            "path. The new filename ends with the old one, so "
            "the scores may carry over to the new name by the "
            "game's suffix match.")
    else:
        parts.append(
            "Course high scores are filed under the file's "
            "path, so this course's scores will generally no "
            "longer show under it, and a later file given the "
            "old name will inherit them.")
    neighbours = _suffix_neighbours(course, courses)
    if neighbours:
        names = ", ".join(neighbours)
        parts.append(
            f"{names} is also listed: the orphaned scores can "
            "be handed to it, and one of the two score lists "
            "for the same difficulty can be lost.")
    return " ".join(parts)


def _rename_confirmation(course, new_filename, courses):
    text = (f"Rename {course.filename} to {new_filename}?")
    consequence = _score_consequence(
        course, courses, new_filename)
    if consequence:
        text += "\n\n" + consequence
    return text


def _delete_confirmation(course, courses):
    text = (f"Delete {course.filename}?\n\n{course.path}\n\n"
            "The file will be sent to the Recycle Bin.\n\n"
            + _score_consequence(course, courses))
    return text


def _same_path(first, second):
    """Normalized-path equality, the samefile fallback."""
    return (os.path.normcase(os.path.abspath(first))
            == os.path.normcase(os.path.abspath(second)))


class CourseManagementDialog:
    """The Manage courses dialog (Proposal 0040).

    parent:               the builder window, for the Toplevel
    button_factory:       makes a themed button (LibraryApp._button)
    dpi_scale:            the display scale factor
    courses_dir_provider: () -> (path, source), evaluated at open
                          and at every Refresh, so editing Data
                          paths takes effect without a reload
    open_course:          (path) -> None, the builder's
                          open-and-edit path; the dialog closes
                          first, then hands the path over
    current_path:         () -> str | None, the course open in
                          the builder, for rename/delete
                          coherence
    on_renamed:           (old, new) -> None, told when the open
                          course was renamed
    open_data_paths:      () -> None, or None; when present, the
                          "Set folder…" affordance is offered in
                          the no-folder and install-derived states
    """

    def __init__(self, parent, button_factory, dpi_scale,
                 courses_dir_provider, open_course, current_path,
                 on_renamed, open_data_paths=None):
        self.parent = parent
        self._button = button_factory
        self.dpi_scale = dpi_scale
        self._courses_dir_provider = courses_dir_provider
        self._open_course = open_course
        self._current_path = current_path
        self._on_renamed = on_renamed
        self._open_data_paths = open_data_paths
        self._window = None
        self._tree = None
        self._header_var = None
        self._status_var = None
        self._buttons = {}
        self._files = []
        self._root = None
        self._source = None
        self._folder_missing = False
        self._trash_reason = None

    def open(self):
        """Open the dialog, modal over the builder window."""
        if self._window is not None and self._window.winfo_exists():
            self._window.lift()
            self._window.focus_force()
            return
        window = tk.Toplevel(self.parent)
        self._window = window
        window.title("Manage courses")
        window.geometry(WindowPlacement(
            self.parent, self.dpi_scale).geometry_for_open("760x480"))
        # Six operation buttons, plus Set folder… in the states
        # that offer it, set the minimum width.
        window.minsize(scale_pixels(680, self.dpi_scale),
                       scale_pixels(360, self.dpi_scale))
        window.configure(bg=theme.BG_WINDOW)
        window.transient(self.parent)

        pad = scale_pixels(18, self.dpi_scale)
        gap = scale_pixels(8, self.dpi_scale)
        self._header_var = tk.StringVar(value="")
        self._header_label = tk.Label(
            window, textvariable=self._header_var, anchor="w",
            justify="left", fg=theme.TEXT_MUTED,
            bg=theme.BG_WINDOW, font=theme.FONT_BODY,
            wraplength=scale_pixels(720, self.dpi_scale))
        self._header_label.pack(
            fill="x", padx=pad,
            pady=(scale_pixels(14, self.dpi_scale), gap))

        # Bottom rows are packed before the expanding list, so
        # at the minimum size the list shrinks instead of the
        # buttons being pushed out of the window entirely.
        button_row = tk.Frame(window, bg=theme.BG_WINDOW, padx=pad)
        button_row.pack(
            side="bottom", fill="x",
            pady=(scale_pixels(12, self.dpi_scale),
                  scale_pixels(16, self.dpi_scale)))
        self._status_var = tk.StringVar(value="")
        self._status_label = tk.Label(
            window, textvariable=self._status_var, anchor="w",
            justify="left", fg=theme.TEXT_MUTED,
            bg=theme.BG_WINDOW, font=theme.FONT_SMALL,
            wraplength=scale_pixels(720, self.dpi_scale))
        self._status_label.pack(
            side="bottom", fill="x", padx=pad, pady=(gap, 0))
        list_frame = tk.Frame(window, bg=theme.BG_WINDOW)
        list_frame.pack(fill="both", expand=True, padx=pad)
        self._tree = ttk.Treeview(
            list_frame, columns=("title", "group", "file", "entries"),
            show="headings", selectmode="browse")
        for column, heading, width in (
                ("title", "Title", 260), ("group", "Group", 130),
                ("file", "File", 190), ("entries", "Entries", 70)):
            self._tree.heading(column, text=heading)
            self._tree.column(
                column, width=scale_pixels(width, self.dpi_scale),
                minwidth=scale_pixels(50, self.dpi_scale),
                stretch=column == "title",
                anchor="center" if column == "entries" else "w")
        scrollbar = ttk.Scrollbar(
            list_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scrollbar.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self._tree.bind("<<TreeviewSelect>>",
                        lambda _event: self._refresh_buttons())
        self._tree.bind("<Double-Button-1>",
                        self._open_double_clicked)
        self._tree.bind("<Return>",
                        lambda _event: self._open_selected())

        # The header and status wrap to the window's width, so a
        # long folder path stays readable at the minimum size.
        window.bind("<Configure>", self._wrap_to_width)

        self._buttons = {}
        # "Set folder…" is built always and shown only in the
        # states that offer it, so Refresh can reveal or hide it
        # without rebuilding the row.
        set_folder = self._button(
            button_row, "Set folder…", self._set_folder)
        self._buttons["Set folder…"] = set_folder
        close = self._button(button_row, "Close", self.close)
        close.pack(side="right")
        self._buttons["Close"] = close
        refresh = self._button(button_row, "Refresh", self.refresh)
        refresh.pack(side="right", padx=(0, gap))
        self._buttons["Refresh"] = refresh
        for text, command in (
                ("Delete…", self._delete_selected),
                ("Duplicate", self._duplicate_selected),
                ("Rename…", self._rename_selected)):
            button = self._button(button_row, text, command)
            button.pack(side="right", padx=(0, gap))
            self._buttons[text] = button
        open_button = self._button(
            button_row, "Open", self._open_selected, primary=True)
        open_button.pack(side="right", padx=(0, gap))
        self._buttons["Open"] = open_button

        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda _event: self.close() or "break")
        self.refresh()
        window.grab_set()
        window.focus_force()
        self._tree.focus_set()

    def _wrap_to_width(self, event):
        if event.widget is not self._window:
            return
        width = max(scale_pixels(200, self.dpi_scale),
                    event.width - scale_pixels(36, self.dpi_scale))
        self._header_label.configure(wraplength=width)
        self._status_label.configure(wraplength=width)

    def close(self):
        """Dismiss the dialog, releasing the modal grab."""
        window = self._window
        if window is not None and window.winfo_exists():
            if window.grab_status():
                window.grab_release()
            window.destroy()
        self._window = None
        self._tree = None
        self._buttons = {}
        self._files = []

    def refresh(self, select_path=None, note=None):
        """Re-scan the selected folder and redraw the list.

        The provider is asked again, so a folder set in Data paths
        since the dialog opened is the folder listed. The
        selection stays on the same file when it still exists,
        or moves to select_path after an operation ("" for no
        selection, after a delete); note is appended to the
        status line.
        """
        if self._window is None or not self._window.winfo_exists():
            return
        selected_path = (select_path if select_path is not None
                         else self._selected_path())
        path, source = self._courses_dir_provider()
        self._root = path
        self._source = source
        self._trash_reason = trash_unavailable_reason()
        self._header_var.set(self._header_text(path, source))
        scan = scan_courses(path) if path else None
        self._folder_missing = bool(scan is not None and scan.reason)
        self._files = list(scan.files) if scan is not None else []
        self._tree.delete(*self._tree.get_children())
        for index, course in enumerate(self._files):
            title = course.title
            label = _STATUS_LABELS.get(course.status)
            if label is not None:
                title = f"{title} ({label})"
            entries = ("—" if course.entry_count is None
                       else str(course.entry_count))
            self._tree.insert(
                "", "end", iid=str(index),
                values=(title, course.group, course.filename,
                        entries))
            if (selected_path is not None
                    and _same_path(course.path, selected_path)):
                self._tree.selection_set(str(index))
                self._tree.focus(str(index))
        status = self._status_text(scan)
        if (self._trash_reason
                and source not in (None, "install")):
            status = f"{status} {self._trash_reason}".strip()
        if note:
            status = f"{status} {note}".strip()
        self._status_var.set(status)
        self._refresh_buttons()

    @staticmethod
    def _header_text(path, source):
        """The header line naming the folder and its source."""
        if source == "setting":
            return (f"Courses folder: {path} (set in Data paths). "
                    + _ONE_FOLDER_NOTE)
        if source == "cache":
            return (f"Courses folder: {path} (from your Cache / "
                    "Songs path). " + _ONE_FOLDER_NOTE)
        if source == "install":
            # An install-derived root holds bundled courses the
            # user never chose, so it is list/Open only until
            # the folder is set explicitly (Proposal 0040,
            # section 3).
            return (f"Courses folder: {path} (from your ITGmania "
                    "install folder). " + _ONE_FOLDER_NOTE
                    + " Rename, Duplicate, and Delete are off "
                    "for a folder found this way until it is "
                    "set explicitly in Data paths.")
        return ("No courses folder was found. Set one in Data "
                "paths (File → Data paths…), and the courses in "
                "it will be listed here.")

    @staticmethod
    def _status_text(scan):
        if scan is None:
            return ""
        if scan.reason:
            return scan.reason
        parts = []
        if scan.files:
            count = len(scan.files)
            parts.append(
                f"{count} course{'' if count == 1 else 's'}")
        else:
            parts.append("No .crs courses found in this folder.")
        if scan.skipped_groups:
            names = ", ".join(scan.skipped_groups)
            parts.append(
                f"Could not read group folder(s): {names}.")
        return " ".join(parts)

    def _selected_course(self):
        if self._tree is None:
            return None
        selection = self._tree.selection()
        if not selection:
            return None
        return self._files[int(selection[0])]

    def _selected_path(self):
        course = self._selected_course()
        return course.path if course is not None else None

    def _mutations_allowed(self):
        """Whether Rename/Duplicate/Delete may run at all.

        An install-derived root is list/Open only until the
        folder is set explicitly; the handlers refuse as well
        as the buttons disabling (Proposal 0040, section 4.4).
        """
        return (self._source not in (None, "install")
                and not self._folder_missing)

    def _refresh_buttons(self):
        if not self._buttons:
            return
        selected = self._selected_path() is not None
        self._buttons["Open"].configure(
            state="normal" if selected else "disabled")
        mutable = selected and self._mutations_allowed()
        for text in ("Rename…", "Duplicate"):
            self._buttons[text].configure(
                state="normal" if mutable else "disabled")
        self._buttons["Delete…"].configure(
            state="normal" if mutable and not self._trash_reason
            else "disabled")
        # "Set folder…" is offered where the header points at Data
        # paths: no folder found, or an install-derived folder
        # whose mutations are off until it is set explicitly.
        set_folder = self._buttons["Set folder…"]
        if (self._open_data_paths is not None
                and (self._source in (None, "install")
                     or self._folder_missing)):
            try:
                set_folder.pack_info()
            except tk.TclError:
                set_folder.pack(side="left")
        else:
            set_folder.pack_forget()

    def _refuse_mutation(self):
        """Why a mutation handler refuses, shown on the status line."""
        if self._source == "install":
            self._status_var.set(
                "Rename, Duplicate, and Delete are off for a "
                "folder found from the install folder until it "
                "is set explicitly in Data paths.")
        elif self._selected_course() is None:
            self._status_var.set("Select a course first.")
        else:
            self._status_var.set(
                "No courses folder is available to change.")
        return None

    def _is_open_course(self, path):
        """Whether path is the builder's open course.

        Compared before the operation, by samefile first with a
        normalized-path fallback, so a course opened through its
        real folder is still recognised when managed through a
        symlinked root (Proposal 0040, section 4.4).
        """
        current = self._current_path()
        if not current:
            return False
        try:
            return os.path.samefile(path, current)
        except OSError:
            return _same_path(path, current)

    def _rename_selected(self):
        course = self._selected_course()
        if course is None or not self._mutations_allowed():
            return self._refuse_mutation()
        stem = self._prompt_new_stem(course)
        if stem is None:
            return None
        try:
            validate_course_stem(stem)
        except CourseManagementError as exc:
            messagebox.showerror(
                "Rename course", str(exc), parent=self._window)
            return None
        new_filename = stem + course.filename[-4:]
        if new_filename == course.filename:
            return None
        if not messagebox.askyesno(
                "Rename course",
                _rename_confirmation(
                    course, new_filename, self._files),
                parent=self._window):
            return None
        was_open = self._is_open_course(course.path)
        try:
            new_path = rename_course(
                self._root, course.path, stem)
        except CourseManagementError as exc:
            return self._operation_failed(exc)
        if was_open:
            self._on_renamed(course.path, new_path)
        self.refresh(
            select_path=new_path,
            note=f"Renamed to {new_filename}. "
            + _STALE_CACHE_NOTE)
        return new_path

    def _duplicate_selected(self):
        course = self._selected_course()
        if course is None or not self._mutations_allowed():
            return self._refuse_mutation()
        was_open = self._is_open_course(course.path)
        try:
            new_path = duplicate_course(self._root, course.path)
        except CourseManagementError as exc:
            return self._operation_failed(exc)
        note = (f"Duplicated as {os.path.basename(new_path)}. ")
        if was_open:
            note += ("The copy holds the saved file, not "
                     "unsaved edits. ")
        note += _STALE_CACHE_NOTE
        self.refresh(select_path=new_path, note=note)
        return new_path

    def _delete_selected(self):
        course = self._selected_course()
        if course is None or not self._mutations_allowed():
            return self._refuse_mutation()
        if self._trash_reason:
            self._status_var.set(self._trash_reason)
            return None
        if self._is_open_course(course.path):
            messagebox.showwarning(
                "Course is open",
                f"{course.filename} is the course currently "
                "open in the builder. Close it first (Course "
                "▾ → New course), then delete it.",
                parent=self._window)
            return None
        if not messagebox.askyesno(
                "Delete course",
                _delete_confirmation(course, self._files),
                parent=self._window):
            return None
        try:
            delete_course(self._root, course.path)
        except CourseManagementError as exc:
            return self._operation_failed(exc)
        self.refresh(
            select_path="",
            note=f"Sent {course.filename} to the Recycle Bin.")
        return course.path

    def _operation_failed(self, exc):
        """Report a refused/failed operation and re-scan.

        A file that vanished since the scan is reported and the
        list re-scans rather than failing obscurely.
        """
        messagebox.showerror(
            "Manage courses", str(exc), parent=self._window)
        self.refresh()
        return None

    def _prompt_new_stem(self, course):
        """Ask for the new filename stem, pre-filled.

        A small modal entry dialog; returns the stem as typed,
        or None when cancelled. Validation is the Tk-free
        operation's, so its message is the one shown.
        """
        window = tk.Toplevel(self._window)
        window.title("Rename course")
        window.configure(bg=theme.BG_WINDOW)
        window.transient(self._window)
        window.resizable(False, False)
        pad = scale_pixels(18, self.dpi_scale)
        gap = scale_pixels(8, self.dpi_scale)
        tk.Label(
            window,
            text=f"New name for {course.filename} "
            f"(the {course.filename[-4:]} extension is kept):",
            anchor="w", fg=theme.TEXT_PRIMARY,
            bg=theme.BG_WINDOW, font=theme.FONT_BODY,
        ).pack(fill="x", padx=pad, pady=(pad, gap))
        var = tk.StringVar(value=course.filename[:-4])
        entry = tk.Entry(
            window, textvariable=var, width=44,
            bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
            insertbackground=theme.TEXT_PRIMARY,
            font=theme.FONT_BODY)
        entry.pack(fill="x", padx=pad)
        result = []

        def accept():
            result.append(var.get())
            window.destroy()

        def cancel():
            window.destroy()

        row = tk.Frame(window, bg=theme.BG_WINDOW)
        row.pack(fill="x", padx=pad, pady=(gap, pad))
        cancel_button = self._button(row, "Cancel", cancel)
        cancel_button.pack(side="right")
        rename_button = self._button(
            row, "Rename", accept, primary=True)
        rename_button.pack(side="right", padx=(0, gap))
        window.bind("<Return>", lambda _event: accept())
        window.bind("<Escape>", lambda _event: cancel())
        window.protocol("WM_DELETE_WINDOW", cancel)
        entry.selection_range(0, "end")
        entry.focus_set()
        window.grab_set()
        self._window.wait_window(window)
        if self._window.winfo_exists():
            self._window.grab_set()
        return result[0] if result else None

    def _open_double_clicked(self, event):
        # Only a double-click on a row opens it; a heading or
        # empty space below the list must not open the selection.
        if self._tree.identify_row(event.y):
            self._open_selected()

    def _open_selected(self):
        """Close first, then hand the path to the builder.

        Closing first keeps the builder's parse-then-confirm-
        discard order intact: a cancelled discard leaves the
        queue untouched, and the user reopens Manage courses if
        they still want it (Proposal 0040, section 4.4).
        """
        path = self._selected_path()
        if path is None:
            return
        self.close()
        self._open_course(path)

    def _set_folder(self):
        """Close first, then open Data paths.

        A second window's grab would steal the modal grab and Tk
        never hands it back, Data paths is transient to the main
        window, and its Load can raise the builder's
        library-reloaded prompt; closing first removes all three
        problems (Proposal 0040, section 4.4).
        """
        if self._open_data_paths is None:
            return
        self.close()
        self._open_data_paths()
