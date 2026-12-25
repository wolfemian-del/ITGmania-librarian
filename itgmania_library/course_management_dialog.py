"""The Manage courses dialog: the courses in the selected folder.

Tk-side companion to the scanning helpers in
library_course_management.py (Proposal 0040 stage 1). The dialog
lists the .crs files in the one selected courses folder and its
group folders, and offers Open and Refresh; rename, duplicate, and
delete are stage 2. Everything it needs from the rest of the app
arrives through its constructor as callables it invokes at click
time; it never reaches into the builder, the shell, or settings.
"""

from __future__ import annotations

try:
    import tkinter as tk
    from tkinter import ttk
except ImportError:
    tk = None
    ttk = None

from itgmania_library import theme
from itgmania_library.library_course_management import scan_courses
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


class CourseManagementDialog:
    """The Manage courses dialog (Proposal 0040 stage 1).

    parent:               the builder window, for the Toplevel
    button_factory:       makes a themed button (LibraryApp._button)
    dpi_scale:            the display scale factor
    courses_dir_provider: () -> (path, source), evaluated at open
                          and at every Refresh, so editing Data
                          paths takes effect without a reload
    open_course:          (path) -> None, the builder's
                          open-and-edit path; the dialog closes
                          first, then hands the path over
    open_data_paths:      () -> None, or None; when present, the
                          "Set folder…" affordance is offered in
                          the no-folder and install-derived states
    """

    def __init__(self, parent, button_factory, dpi_scale,
                 courses_dir_provider, open_course,
                 open_data_paths=None):
        self.parent = parent
        self._button = button_factory
        self.dpi_scale = dpi_scale
        self._courses_dir_provider = courses_dir_provider
        self._open_course = open_course
        self._open_data_paths = open_data_paths
        self._window = None
        self._tree = None
        self._header_var = None
        self._status_var = None
        self._buttons = {}
        self._files = []
        self._source = None
        self._folder_missing = False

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
        window.minsize(scale_pixels(560, self.dpi_scale),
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

    def refresh(self):
        """Re-scan the selected folder and redraw the list.

        The provider is asked again, so a folder set in Data paths
        since the dialog opened is the folder listed. The
        selection stays on the same file when it still exists.
        """
        if self._window is None or not self._window.winfo_exists():
            return
        selected_path = self._selected_path()
        path, source = self._courses_dir_provider()
        self._source = source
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
            if course.path == selected_path:
                self._tree.selection_set(str(index))
                self._tree.focus(str(index))
        self._status_var.set(self._status_text(scan))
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
            # user never chose, so it is list/Open only until the
            # folder is set explicitly (Proposal 0040, section 3);
            # the wording stands in stage 1, before the mutation
            # buttons land in stage 2.
            return (f"Courses folder: {path} (from your ITGmania "
                    "install folder). " + _ONE_FOLDER_NOTE
                    + " Rename, Duplicate, and Delete are not "
                    "available yet; when they arrive they will "
                    "stay off for a folder found this way until "
                    "it is set explicitly in Data paths.")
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

    def _selected_path(self):
        if self._tree is None:
            return None
        selection = self._tree.selection()
        if not selection:
            return None
        return self._files[int(selection[0])].path

    def _refresh_buttons(self):
        if not self._buttons:
            return
        open_button = self._buttons["Open"]
        open_button.configure(
            state="normal" if self._selected_path() else "disabled")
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
