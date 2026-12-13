"""A button that opens a checkbox popup to pick several values (proposal 0032).

MultiSelectButton is the reusable, domain-neutral replacement for the
library's single-pick dropdowns (and, later, the playlist dropdown):
a button in the filter bar whose popup holds one checkbutton per
value, an "All …" row that clears the set, and a scrollbar when the
list is long. It owns its popup and nothing else — no filter,
settings, or rows knowledge. The shell subscribes it to the filter,
so a chart click or a load updates its label and ticks silently;
only a user tick calls the change callback, carrying the updated set.

The label summarises the picks: the empty-state label for an empty
set, the value itself for one pick, and "<first> +N" for more, in
the choices' display order; the full selection is in the tooltip.
Choices and the selected set are settable without firing the
callback, so an external change never writes back.

Interaction contract (proposal 0032 §4): the popup is a borderless
toplevel anchored under the button. It closes on Esc, button
re-click, focus-out, or an explicit click outside the button and
popup (the clicked target's normal action still proceeds); moving
focus between checkbuttons does not close it; closing restores focus
to the button when focus was inside the popup. The button is
tab-reachable and opens on Space/Enter; opening focuses the first
selected item, else the first choice; Space/Enter toggles the
focused checkbutton; Tab from the last item closes the popup and
advances to the next main-window control, Shift-Tab from the first
reverses. The popup closes when its choices change underneath it
(a load), and a tick never closes it.
"""

from __future__ import annotations

try:
    import tkinter as tk
except ImportError:
    tk = None

from itgmania_library import theme
from itgmania_library.library_geometry import scale_pixels

__all__ = ["MultiSelectButton"]

# Rows visible in the popup before it scrolls (the All row sits
# above them, outside the scroll area).
_MAX_VISIBLE_ROWS = 11
# The widest the popup grows for long values, in canonical pixels.
_MAX_POPUP_WIDTH = 420
_TOOLTIP_DELAY_MS = 500
# The longest button label, in characters; a longer pick is
# truncated with an ellipsis (the tooltip keeps the full name),
# so a long pack name cannot crowd out the filter bar. 14 keeps
# the filter row inside the 900-pixel minimum window even with
# every dropdown's label maxed (issue #386).
_MAX_LABEL_CHARS = 14


def _plain_button(parent, text, command):
    """A plain button, for callers without the shell's themed factory."""
    return tk.Button(parent, text=text, command=command)


class MultiSelectButton:
    """A button opening a checkbox popup over a set of picks.

    parent: the widget the button packs into; the popup anchors under
        the button.
    choices: the ordered values, one checkbutton each.
    selected: the picked values (a set; empty means unfiltered).
    empty_label: the label (and All row) for an empty set, e.g.
        "All packs".
    on_change: called with the updated frozenset after a user tick
        (and only then — set_choices/set_selected never call it).
    button_factory: (parent, text, command) -> button; the shell's
        themed button factory. A plain tk.Button when None.
    dpi_scale: the display scale factor (issue #51).
    """

    def __init__(self, parent, *, choices=(), selected=(),
                 empty_label="All", on_change=None, button_factory=None,
                 dpi_scale=1.0):
        self._parent = parent
        self._empty_label = empty_label
        self._on_change = on_change
        self._dpi_scale = dpi_scale
        self._choices = list(choices)
        self._selected = frozenset(selected)
        self._popup = None
        self._popup_checks = []  # checkbuttons in popup order, All row first
        self._check_vars = {}  # choice -> BooleanVar, while the popup is open
        self._all_var = None
        self._tooltip = None
        self._tooltip_after_id = None
        factory = button_factory or _plain_button
        self.button = factory(parent, self._label_text(), self.toggle)
        # Space invokes a button natively; Return has no native
        # binding on tk.Button, so open on it explicitly.
        self.button.bind("<Key-Return>", lambda _event: self.toggle())
        self.button.bind("<Enter>", lambda _event: self._schedule_tooltip())
        self.button.bind("<Leave>", lambda _event: self._hide_tooltip())
        self.button.bind("<ButtonPress-1>",
                         lambda _event: self._hide_tooltip(), add="+")
        # A click on a non-focus widget need not move focus, so
        # focus-out alone cannot catch every click outside the popup:
        # watch button presses on the main window too. The binding
        # lives on the toplevel, so it also sees clicks on its
        # descendants; clicks inside the popup (a separate toplevel)
        # never reach it.
        parent.winfo_toplevel().bind(
            "<ButtonPress-1>", self._on_root_button_press, add="+")

    @property
    def popup(self):
        """The open popup toplevel, or None."""
        return self._popup

    def is_open(self):
        """Whether the popup is open."""
        return self._popup is not None

    def selected(self):
        """The picked values, as a frozenset."""
        return self._selected

    def label_text(self):
        """The button's current label."""
        return self.button["text"]

    def tooltip_text(self):
        """The full selection, in display order, for the tooltip."""
        return ", ".join(self._display_order(self._selected))

    def set_choices(self, choices):
        """Replace the choice list, silently.

        A popup open over changed choices closes (a load): its
        checkbuttons no longer match the list. An unchanged list is
        a no-op, so a tick — which refreshes through the filter —
        never closes the popup.
        """
        choices = list(choices)
        if choices == self._choices:
            return
        self._choices = choices
        if self._popup is not None:
            self.close()
        self.button.configure(text=self._label_text())

    def set_selected(self, selected):
        """Replace the pick set, silently (no callback).

        The label and, when the popup is open, the ticks follow.
        """
        selected = frozenset(selected)
        if selected == self._selected:
            return
        self._selected = selected
        self.button.configure(text=self._label_text())
        # A tooltip already showing names the old selection.
        self._hide_tooltip()
        self._sync_checkbuttons()

    def toggle(self):
        """Open the popup, or close it when it is open."""
        if self._popup is not None:
            self.close()
        else:
            self.open()

    def open(self):
        """Open the popup, focused on the first pick, else the first choice."""
        if self._popup is not None:
            return
        self._hide_tooltip()
        popup = tk.Toplevel(self._parent)
        popup.overrideredirect(True)
        popup.transient(self._parent.winfo_toplevel())
        # Position it under the button before anything maps it:
        # building the rows calls update_idletasks, which maps a
        # fresh toplevel at the desktop origin, and Windows Tk 9
        # then ignores the position in the geometry set afterwards
        # (PR #377 panel). The size is set below, once measured;
        # the position may shift then only to stay on screen.
        popup.geometry(
            f"+{self.button.winfo_rootx()}"
            f"+{self.button.winfo_rooty() + self.button.winfo_height()}")
        popup.bind("<Escape>", lambda _event: self.close())
        popup.bind("<FocusOut>", lambda _event: self._close_if_focus_left())
        popup.bind("<Destroy>", self._on_popup_destroyed)
        self._popup = popup
        self._check_vars = {}
        self._popup_checks = []
        outer = tk.Frame(popup, bg=theme.BG_INPUT, highlightthickness=1,
                         highlightbackground=theme.BORDER)
        outer.pack(fill="both", expand=True)
        self._all_var = tk.BooleanVar(value=not self._selected)
        all_row = self._checkbutton(
            outer, self._empty_label, self._all_var, self._on_all_row)
        all_row.pack(fill="x", anchor="w")
        divider = tk.Frame(outer, bg=theme.BORDER,
                           height=scale_pixels(1, self._dpi_scale))
        divider.pack(fill="x")
        canvas = tk.Canvas(outer, bg=theme.BG_INPUT, highlightthickness=0)
        scrollbar = tk.Scrollbar(outer, orient="vertical",
                                 command=canvas.yview)
        canvas.configure(yscrollcommand=scrollbar.set)
        interior = tk.Frame(canvas, bg=theme.BG_INPUT)
        canvas.create_window((0, 0), window=interior, anchor="nw")
        interior.bind("<Configure>", lambda _event: canvas.configure(
            scrollregion=canvas.bbox("all")))
        for choice in self._choices:
            var = tk.BooleanVar(value=self._is_picked(choice))
            check = self._checkbutton(
                interior, choice, var,
                lambda _choice=choice: self._on_choice_toggled())
            check.pack(fill="x", anchor="w")
            self._check_vars[choice] = var
            self._popup_checks.append(check)
        self._popup_checks.insert(0, all_row)
        popup.bind("<MouseWheel>", lambda event: canvas.yview_scroll(
            -1 if event.delta > 0 else 1, "units"))
        popup.bind("<Button-4>", lambda _event: canvas.yview_scroll(-1, "units"))
        popup.bind("<Button-5>", lambda _event: canvas.yview_scroll(1, "units"))
        # Tab leaves the popup at either end: Tab from the last item
        # closes it and advances to the next main-window control,
        # Shift-Tab from the first reverses. Tab between items keeps
        # its default move to the next checkbutton. Shift-Tab arrives
        # as ISO_Left_Tab on X11 and as Tab with Shift on Windows, so
        # both patterns are bound; on each platform exactly one
        # matches a press.
        self._popup_checks[0].bind(
            "<Shift-Tab>", lambda _event: self._tab_out(forward=False))
        self._popup_checks[0].bind(
            "<Shift-ISO_Left_Tab>",
            lambda _event: self._tab_out(forward=False))
        self._popup_checks[-1].bind(
            "<Tab>", lambda _event: self._tab_out(forward=True))
        popup.update_idletasks()
        row_height = all_row.winfo_reqheight()
        list_height = interior.winfo_reqheight()
        visible_height = min(list_height, row_height * _MAX_VISIBLE_ROWS)
        canvas.configure(height=visible_height)
        if list_height > visible_height:
            scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        popup.update_idletasks()
        width = self._popup_width(outer.winfo_reqwidth())
        height = outer.winfo_reqheight()
        x = self.button.winfo_rootx()
        y = self.button.winfo_rooty() + self.button.winfo_height()
        screen_width = popup.winfo_screenwidth()
        screen_height = popup.winfo_screenheight()
        if x + width > screen_width:
            x = max(0, screen_width - width)
        if y + height > screen_height and (
                self.button.winfo_rooty() - height >= 0):
            y = self.button.winfo_rooty() - height
        popup.geometry(f"{width}x{height}+{x}+{y}")
        popup.lift()
        # The window maps on the idle pass after the geometry lands;
        # only then does the focus request stick.
        popup.update_idletasks()
        # Opening focuses the first selected item, else the first
        # choice; the All row only when there is no choice to focus.
        first = self._first_selected_check()
        if first is None and len(self._popup_checks) > 1:
            first = self._popup_checks[1]
        elif first is None:
            first = self._popup_checks[0]
        self._scroll_into_view(canvas, interior, first, visible_height)
        first.focus_set()

    def _popup_width(self, requested_width):
        """The popup's width: at least the button's, at most the
        DPI-scaled cap, however wide the choices ask to be."""
        return max(self.button.winfo_width(),
                   min(requested_width,
                       scale_pixels(_MAX_POPUP_WIDTH,
                                    self._dpi_scale)))

    def close(self):
        """Close the popup, restoring focus to the button when focus was inside it."""
        popup = self._popup
        if popup is None:
            return
        # Focus was inside the popup when the click-outside target
        # took none, or when Esc/Tab closed it: the button is the
        # place to return to. When focus already moved to the clicked
        # target (a search box, say), leave it there — the click's
        # normal action proceeds. Read before clearing _popup: the
        # check needs it.
        had_focus = self._focus_inside_popup()
        self._popup = None
        self._check_vars = {}
        self._all_var = None
        self._popup_checks = []
        popup.destroy()
        if had_focus:
            self.button.focus_set()

    def _checkbutton(self, parent, text, variable, command):
        """One popup row, styled like the filter bar's checkbuttons."""
        check = tk.Checkbutton(
            parent, text=text, variable=variable, command=command,
            bg=theme.BG_INPUT, fg=theme.TEXT_PRIMARY,
            activebackground=theme.BG_INPUT,
            activeforeground=theme.TEXT_PRIMARY,
            selectcolor=theme.BG_INPUT, font=theme.FONT_BODY,
            anchor="w")
        # Tk binds Return on checkbuttons only on X11; Windows
        # gets Space alone, so bind it here. Returning "break"
        # stops the X11 class binding toggling a second time.
        check.bind("<Key-Return>", self._on_row_return)
        return check

    @staticmethod
    def _on_row_return(event):
        event.widget.invoke()
        return "break"

    @staticmethod
    def _scroll_into_view(canvas, interior, check, visible_height):
        """Scroll the choice list so check's row is visible.

        Opening focuses the first selected row, which in a long
        list can sit below the fold; focus without visibility
        leaves keyboard users nowhere they can see.
        """
        list_height = interior.winfo_reqheight()
        if list_height <= visible_height:
            return
        # The All row sits above the canvas, so a choice row's
        # offset inside the interior is its own winfo_y.
        top = check.winfo_y()
        bottom = top + check.winfo_reqheight()
        first_fraction, last_fraction = canvas.yview()
        if top < first_fraction * list_height:
            canvas.yview_moveto(top / list_height)
        elif bottom > last_fraction * list_height:
            canvas.yview_moveto(
                (bottom - visible_height) / list_height)

    @staticmethod
    def _pick_key(value):
        """The key picks match choices by: stripped and casefolded,
        as the filter matches difficulties (issue #172). A chart
        click can add a spelling the choice list canonicalised
        away ("foo" against "Foo"); matching by key keeps that
        row ticked instead of showing an empty popup."""
        return value.strip().casefold()

    def _is_picked(self, choice):
        key = self._pick_key(choice)
        return any(self._pick_key(pick) == key for pick in self._selected)

    def _canonical(self, pick):
        """The choice spelling for a pick, or the pick itself when
        no choice matches it by key (a pre-load pick)."""
        key = self._pick_key(pick)
        for choice in self._choices:
            if self._pick_key(choice) == key:
                return choice
        return pick

    def _display_order(self, picks):
        """Picks in the choices' display order, spelled as the
        choices spell them; picks not in the choices (a pre-load
        pick) after them, casefold-sorted, so the order is
        deterministic either way."""
        order = {choice: index for index, choice in enumerate(self._choices)}
        canonical = {self._canonical(pick) for pick in picks}
        return sorted(canonical, key=lambda pick: (
            order.get(pick, len(order)), pick.casefold(), pick))

    def _label_text(self):
        ordered = self._display_order(self._selected)
        if not ordered:
            return self._empty_label
        suffix = f" +{len(ordered) - 1}" if len(ordered) > 1 else ""
        first = ordered[0]
        # Truncate only the first name: the "+N" suffix is the
        # part that says several picks are active, so the cap
        # must never swallow it.
        room = _MAX_LABEL_CHARS - len(suffix)
        if len(first) > room:
            first = first[:room - 1].rstrip() + "…"
        return first + suffix

    def _first_selected_check(self):
        """The checkbutton of the first pick in display order, or None."""
        for choice in self._display_order(self._selected):
            if choice in self._check_vars:
                return self._popup_checks[
                    1 + self._choices.index(choice)]
        return None

    def _sync_checkbuttons(self):
        """Set the popup's ticks from the pick set, without firing the callback.

        Setting a BooleanVar does not run its checkbutton's command,
        so this never writes back.
        """
        if self._popup is None:
            return
        for choice, var in self._check_vars.items():
            var.set(self._is_picked(choice))
        if self._all_var is not None:
            self._all_var.set(not self._selected)

    def _update_selection(self, picks):
        """Record a user tick's pick set, refresh the label and
        ticks, and report it to the callback when it changed.
        External updates go through set_selected, silently."""
        changed = picks != self._selected
        self._selected = picks
        self.button.configure(text=self._label_text())
        self._hide_tooltip()
        self._sync_checkbuttons()
        if changed and self._on_change is not None:
            self._on_change(self._selected)

    def _on_choice_toggled(self):
        """A user tick: the new set is what the checkbuttons now show."""
        self._update_selection(
            frozenset(choice for choice, var in self._check_vars.items()
                      if var.get()))

    def _on_all_row(self):
        """The "All …" row: it clears a non-empty set; an already
        empty set leaves it checked and reports nothing."""
        if self._selected:
            self._update_selection(frozenset())
        elif self._all_var is not None:
            self._all_var.set(True)

    def _on_root_button_press(self, event):
        """A click on the main window while the popup is open: close,
        unless the click is on the button (its command toggles) or
        inside the popup."""
        if self._popup is None:
            return
        widget = event.widget
        if widget is self.button:
            return
        if self._is_descendant(widget, self._popup):
            return
        self.close()

    @staticmethod
    def _is_descendant(widget, ancestor):
        """Whether widget sits inside ancestor's widget tree."""
        while widget is not None:
            if widget is ancestor:
                return True
            widget = getattr(widget, "master", None)
        return False

    def _focus_inside_popup(self):
        """Whether the input focus is on a widget inside the popup.

        focus_get() is application-global — it returns the focused
        widget whatever widget it is called on — so the check is
        whether that widget sits inside the popup.
        """
        if self._popup is None:
            return False
        focused = self._popup.focus_get()
        return focused is not None and self._is_descendant(
            focused, self._popup)

    def _close_if_focus_left(self):
        """A FocusOut inside the popup: close once focus has settled
        outside it. Moving focus between checkbuttons leaves focus
        inside, so the popup stays; the check runs after idle, when
        the move has landed."""
        if self._popup is None:
            return

        def check():
            if self._popup is not None and not self._focus_inside_popup():
                self.close()

        self._popup.after_idle(check)

    def _tab_out(self, forward):
        """Tab past the popup's end: close it and move focus to the
        next (or previous) main-window control after the button."""
        self.close()
        neighbour = (self.button.tk_focusNext() if forward
                     else self.button.tk_focusPrev())
        if neighbour is not None:
            neighbour.focus_set()
        return "break"

    def _on_popup_destroyed(self, event):
        """The popup destroyed without close() (its parent going
        away): forget it, so is_open() does not lie."""
        if event.widget is self._popup:
            self._popup = None

    def _schedule_tooltip(self):
        """Show the full selection after a hover pause; nothing to
        show for an empty set, whose label already says so."""
        if not self._selected:
            return
        self._cancel_tooltip()
        self._tooltip_after_id = self.button.after(
            _TOOLTIP_DELAY_MS, self._show_tooltip)

    def _show_tooltip(self):
        self._tooltip_after_id = None
        if (self._tooltip is not None or not self._selected
                or self._popup is not None):
            return
        tip = tk.Toplevel(self._parent)
        tip.overrideredirect(True)
        tip.transient(self._parent.winfo_toplevel())
        tip.geometry(
            f"+{self.button.winfo_rootx()}"
            f"+{self.button.winfo_rooty() + self.button.winfo_height() + 4}")
        tk.Label(tip, text=self.tooltip_text(), bg=theme.BG_INPUT,
                 fg=theme.TEXT_PRIMARY, font=theme.FONT_SMALL,
                 padx=scale_pixels(6, self._dpi_scale),
                 pady=scale_pixels(3, self._dpi_scale)).pack()
        tip.update_idletasks()
        self._tooltip = tip

    def _hide_tooltip(self):
        self._cancel_tooltip()
        tip, self._tooltip = self._tooltip, None
        if tip is not None:
            tip.destroy()

    def _cancel_tooltip(self):
        if self._tooltip_after_id is not None:
            try:
                self.button.after_cancel(self._tooltip_after_id)
            except tk.TclError:
                pass
            self._tooltip_after_id = None
