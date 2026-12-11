"""The MultiSelectButton control (proposal 0032 stage 2): label summary,
tick reporting, silent external updates, and the popup's interaction
contract — Esc, click-away, focus-out, Tab at both ends, focus restore,
and closing when the choices change underneath it.

Live Tk: skipped when Tk or a display is not available. Under Xvfb a
window never holds the input focus on its own, so a test that needs a
widget focused forces it (focus_force) before generating keys, and a
test that needs to know focus was restored spies on focus_set — the
call is the control's behaviour; whether Tk lets it stick is the
window manager's.
"""

import sys
import time
import unittest

try:
    import tkinter as tk
except ImportError:
    tk = None

from itgmania_library.multi_select_button import MultiSelectButton


class MultiSelectButtonTests(unittest.TestCase):
    def setUp(self):
        if tk is None:
            self.skipTest("Tkinter is not installed")
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("No display available for Tk")
        self.root.deiconify()
        self.root.geometry("600x400+10+10")
        self.addCleanup(self._destroy_root)
        # The neighbours the Tab tests advance to, in focus order
        # around the control's button.
        self.before = tk.Button(self.root, text="Before")
        self.before.pack()
        self.frame = tk.Frame(self.root)
        self.frame.pack()
        self.after = tk.Button(self.root, text="After")
        self.after.pack()
        self.entry = tk.Entry(self.root)
        self.entry.pack()
        self.label = tk.Label(self.root, text="A label")
        self.label.pack()
        self.root.update()
        # The window needs the input focus for focus_set to stick;
        # a real window has it once the user is clicking around.
        self.before.focus_force()
        self.root.update()

    def _destroy_root(self):
        # A test may warp the real pointer over a widget; left
        # there, it leaks into later tests on a display without a
        # window manager and disturbs them (PR #377 panel).
        try:
            self.root.event_generate(
                "<Motion>", warp=True, x=2000, y=2000)
        except tk.TclError:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _control(self, choices=("Pack1", "Pack2", "Pack3"), selected=(),
                 empty_label="All packs", dpi_scale=1.0):
        seen = []
        control = MultiSelectButton(
            self.frame, choices=list(choices), selected=set(selected),
            empty_label=empty_label, dpi_scale=dpi_scale,
            on_change=lambda picks: seen.append(set(picks)))
        control.button.pack()
        self.root.update()
        control.calls = seen
        # Spy on the focus restore: the call is the behaviour; the
        # window manager decides whether it sticks.
        restores = []
        original = control.button.focus_set
        control.button.focus_set = lambda: (
            restores.append(True), original())
        control.restores = restores
        return control

    def _focus(self, widget):
        widget.focus_force()
        self.root.update()

    def _press_space(self, widget):
        """A Space keypress on a focused checkbutton (toggles at once)."""
        widget.event_generate("<KeyPress-space>")
        self.root.update()

    def _open_with_space(self, control):
        """Space on the button: the native binding invokes after a
        short delay, so the loop turns past it."""
        self._focus(control.button)
        control.button.event_generate("<Key-space>")
        time.sleep(0.15)
        self.root.update()
        self.assertTrue(control.is_open())

    def _find(self, widget, winfo_class):
        """The first descendant of widget (or itself) of a Tk class."""
        if widget.winfo_class() == winfo_class:
            return widget
        for child in widget.winfo_children():
            found = self._find(child, winfo_class)
            if found is not None:
                return found
        return None

    def test_label_summarises_zero_one_and_many_picks(self):
        control = self._control()
        self.assertEqual(control.label_text(), "All packs")
        control.set_selected({"Pack2"})
        self.assertEqual(control.label_text(), "Pack2")
        control.set_selected({"Pack2", "Pack1"})
        # Display order, not the order the picks were made in.
        self.assertEqual(control.label_text(), "Pack1 +1")
        control.set_selected({"Pack3", "Pack2", "Pack1"})
        self.assertEqual(control.label_text(), "Pack1 +2")

    def test_label_shows_a_pick_not_yet_in_the_choices(self):
        control = self._control(selected={"Ghost"})
        self.assertEqual(control.label_text(), "Ghost")

    def test_tooltip_names_the_full_selection(self):
        control = self._control()
        self.assertEqual(control.tooltip_text(), "")
        control.set_selected({"Pack2", "Pack1"})
        self.assertEqual(control.tooltip_text(), "Pack1, Pack2")
        control._show_tooltip()
        self.root.update()
        tip = control._tooltip
        self.assertIsNotNone(tip)
        self.assertEqual(
            next(child for child in tip.winfo_children()
                 if child.winfo_class() == "Label")["text"],
            "Pack1, Pack2")
        control._hide_tooltip()
        self.assertIsNone(control._tooltip)

    def test_ticking_reports_the_new_set_and_keeps_the_popup_open(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        self.assertTrue(control.is_open())
        control._popup_checks[2].invoke()
        self.root.update()
        self.assertEqual(control.calls, [{"Pack2"}])
        self.assertEqual(control.selected(), frozenset({"Pack2"}))
        self.assertEqual(control.label_text(), "Pack2")
        self.assertTrue(control.is_open())
        control._popup_checks[3].invoke()
        self.root.update()
        self.assertEqual(control.calls, [{"Pack2"}, {"Pack2", "Pack3"}])
        self.assertEqual(control.label_text(), "Pack2 +1")

    def test_unticking_reports_the_new_set(self):
        control = self._control(selected={"Pack1", "Pack2"})
        control.button.invoke()
        self.root.update()
        control._popup_checks[1].invoke()
        self.root.update()
        self.assertEqual(control.calls, [{"Pack2"}])
        self.assertEqual(control.label_text(), "Pack2")

    def test_external_change_updates_label_and_ticks_without_firing(self):
        control = self._control(selected={"Pack1"})
        control.button.invoke()
        self.root.update()
        control.set_selected({"Pack2", "Pack3"})
        self.assertEqual(control.calls, [])
        self.assertEqual(control.label_text(), "Pack2 +1")
        self.assertEqual(
            [var.get() for var in control._check_vars.values()],
            [False, True, True])
        self.assertFalse(control._all_var.get())
        control.set_selected(set())
        self.assertEqual(control.label_text(), "All packs")
        self.assertTrue(control._all_var.get())

    def test_open_popup_closes_when_choices_change(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        self.assertTrue(control.is_open())
        control.set_choices(["Pack1", "Pack2", "Pack3", "Pack4"])
        self.assertFalse(control.is_open())
        # The same list again is no change: a tick's refresh never
        # closes the popup it came from.
        control.button.invoke()
        self.root.update()
        control.set_choices(["Pack1", "Pack2", "Pack3", "Pack4"])
        self.assertTrue(control.is_open())

    def test_all_row_clears_the_set(self):
        control = self._control(selected={"Pack1", "Pack3"})
        control.button.invoke()
        self.root.update()
        control._popup_checks[0].invoke()
        self.root.update()
        self.assertEqual(control.calls, [set()])
        self.assertEqual(control.selected(), frozenset())
        self.assertEqual(control.label_text(), "All packs")
        self.assertTrue(control._popup_checks[0]["text"] == "All packs")

    def test_all_row_when_already_empty_reports_nothing(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        control._popup_checks[0].invoke()
        self.root.update()
        self.assertEqual(control.calls, [])
        self.assertEqual(control.selected(), frozenset())
        self.assertTrue(control._all_var.get())

    def test_button_reclick_closes_the_popup(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        self.assertTrue(control.is_open())
        control.button.invoke()
        self.root.update()
        self.assertFalse(control.is_open())

    def test_esc_closes_and_restores_focus_to_the_button(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        self._focus(control._popup_checks[1])
        control.popup.event_generate("<Escape>")
        self.root.update()
        self.assertFalse(control.is_open())
        self.assertEqual(control.restores, [True])

    def test_click_outside_on_a_plain_widget_closes_and_restores_focus(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        self._focus(control._popup_checks[1])
        self.label.event_generate("<ButtonPress-1>", x=2, y=2)
        self.root.update()
        self.assertFalse(control.is_open())
        self.assertEqual(control.restores, [True])

    def test_click_outside_on_a_button_lets_its_action_proceed(self):
        clicked = []
        self.after.configure(command=lambda: clicked.append(True))
        control = self._control()
        control.button.invoke()
        self.root.update()
        self._focus(control._popup_checks[1])
        # A generated press on the outside button reaches the
        # toplevel click-away handler and closes the popup. The
        # release half of a synthetic click does not deliver
        # reliably on Windows Tk 9 (PR #377 panel) — ButtonUp
        # checks the real pointer — so the button's action is
        # driven through invoke(), the same command a real
        # release runs, instead of a generated release.
        self.after.event_generate("<ButtonPress-1>", x=5, y=5)
        self.root.update()
        self.assertFalse(control.is_open())
        self.after.invoke()
        self.root.update()
        self.assertEqual(clicked, [True])

    def test_focus_out_closes_and_leaves_focus_where_it_went(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        self._focus(control._popup_checks[1])
        self._focus(self.entry)
        self.assertFalse(control.is_open())
        self.assertEqual(control.restores, [])
        self.assertIs(self.root.focus_get(), self.entry)

    def test_tab_from_last_item_closes_and_advances(self):
        control = self._control()
        advanced = []
        original = self.after.focus_set
        self.after.focus_set = lambda: (advanced.append(True), original())
        control.button.invoke()
        self.root.update()
        last = control._popup_checks[-1]
        self._focus(last)
        last.event_generate("<KeyPress-Tab>")
        self.root.update()
        self.assertFalse(control.is_open())
        self.assertEqual(advanced, [True])

    def test_shift_tab_from_first_item_closes_and_reverses(self):
        control = self._control()
        reversed_ = []
        original = self.before.focus_set
        self.before.focus_set = lambda: (reversed_.append(True), original())
        control.button.invoke()
        self.root.update()
        first = control._popup_checks[0]
        self._focus(first)
        # Shift-Tab arrives as ISO_Left_Tab on X11 (which Windows
        # Tk rejects as a keysym) and as Tab with Shift held on
        # Windows; generate the platform's own sequence. The
        # plain <Shift-Tab> binding is also pinned directly, so
        # deleting either binding fails a test somewhere.
        self.assertTrue(first.bind("<Shift-Tab>"))
        self.assertTrue(first.bind("<Shift-ISO_Left_Tab>"))
        if sys.platform == "win32":
            first.event_generate("<Key>", keysym="Tab", state=1)
        else:
            first.event_generate(
                "<Key>", keysym="ISO_Left_Tab", state=1)
        self.root.update()
        self.assertFalse(control.is_open())
        self.assertEqual(reversed_, [True])

    def test_button_opens_on_space_and_on_return(self):
        control = self._control()
        self._open_with_space(control)
        control.close()
        self.root.update()
        self._focus(control.button)
        control.button.event_generate("<KeyPress-Return>")
        self.root.update()
        self.assertTrue(control.is_open())

    def test_opening_focuses_the_first_selected_else_the_first_choice(self):
        control = self._control(selected={"Pack2"})
        control.button.invoke()
        self.root.update()
        self.assertIs(self.root.focus_get(), control._popup_checks[2])
        control.close()
        self.root.update()
        control.set_selected(set())
        # Closing the popup drops the window's input focus under
        # Xvfb; a real window manager hands it back, so force it.
        self._focus(control.button)
        control.button.invoke()
        self.root.update()
        self.assertIs(self.root.focus_get(), control._popup_checks[1])

    def test_space_and_return_toggle_the_focused_checkbutton(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        check = control._popup_checks[1]
        self._focus(check)
        self._press_space(check)
        self.assertEqual(control.calls, [{"Pack1"}])
        # Tk binds Return on checkbuttons only on X11, so clear
        # the class binding: what toggles now is the control's
        # own row binding, as it must on Windows.
        self.root.bind_class("Checkbutton", "<Key-Return>", "")
        try:
            check.event_generate("<KeyPress-Return>")
            self.root.update()
        finally:
            self.root.bind_class(
                "Checkbutton", "<Key-Return>", "tk::CheckbuttonInvoke %W")
        self.assertEqual(control.calls, [{"Pack1"}, set()])

    def test_return_toggles_exactly_once_with_class_binding_intact(self):
        # The row binding returns "break": with Tk's X11 class
        # binding also present, one Enter must toggle once, not
        # twice (which would cancel itself out). On Windows the
        # class binding does not exist, so this is the same
        # single toggle there.
        control = self._control()
        control.button.invoke()
        self.root.update()
        check = control._popup_checks[1]
        self._focus(check)
        check.event_generate("<KeyPress-Return>")
        self.root.update()
        self.assertEqual(control.calls, [{"Pack1"}])
        self.assertEqual(control.selected(), frozenset({"Pack1"}))

    def test_long_list_scrolls_and_a_short_one_does_not(self):
        control = self._control(choices=[f"Pack{i}" for i in range(30)])
        control.button.invoke()
        self.root.update()
        scrollbar = self._find(control.popup, "Scrollbar")
        self.assertEqual(scrollbar.winfo_manager(), "pack")
        control.close()
        self.root.update()
        short = self._control(choices=["A", "B"])
        short.button.invoke()
        self.root.update()
        scrollbar = self._find(short.popup, "Scrollbar")
        self.assertEqual(scrollbar.winfo_manager(), "")

    def test_popup_sits_under_the_button(self):
        control = self._control()
        control.button.invoke()
        self.root.update()
        self.assertEqual(control.popup.winfo_x(),
                         control.button.winfo_rootx())
        self.assertEqual(control.popup.winfo_y(),
                         control.button.winfo_rooty()
                         + control.button.winfo_height())

    def test_long_pick_name_is_truncated_on_the_button(self):
        long_name = "A very long pack name that crowds the bar"
        control = self._control(choices=[long_name], selected={long_name})
        self.assertLessEqual(len(control.label_text()), 24)
        self.assertTrue(control.label_text().endswith("…"))
        # The tooltip keeps the full name.
        self.assertEqual(control.tooltip_text(), long_name)
        # With a second pick, only the first name truncates: the
        # "+1" suffix survives the cap.
        control = self._control(
            choices=[long_name, "Pack2"],
            selected={long_name, "Pack2"})
        self.assertLessEqual(len(control.label_text()), 24)
        self.assertTrue(control.label_text().endswith("… +1"))
        self.assertEqual(
            control.tooltip_text(), f"{long_name}, Pack2")

    def test_pick_spelled_differently_still_ticks_its_choice(self):
        # A chart click can add "foo" against the choice "Foo":
        # the row ticks by stripped-casefold key, and the label
        # uses the choice's spelling.
        control = self._control(
            choices=["Foo", "Hard"], selected={"foo"},
            empty_label="All difficulties")
        self.assertEqual(control.label_text(), "Foo")
        control.button.invoke()
        self.root.update()
        self.assertEqual(
            [var.get() for var in control._check_vars.values()],
            [True, False])
        self.assertFalse(control._all_var.get())
        # Ticking another row keeps the pick, canonicalised,
        # instead of quietly dropping it.
        control._popup_checks[2].invoke()
        self.root.update()
        self.assertEqual(control.calls, [{"Foo", "Hard"}])

    def test_opening_scrolls_the_focused_pick_into_view(self):
        choices = [f"Pack{i}" for i in range(30)]
        control = self._control(choices=choices, selected={"Pack29"})
        control.button.invoke()
        self.root.update()
        canvas = self._find(control.popup, "Canvas")
        self.assertGreater(canvas.yview()[0], 0)
        self.assertIs(self.root.focus_get(), control._popup_checks[-1])

    def test_silent_update_hides_a_visible_tooltip(self):
        control = self._control(selected={"Pack1"})
        control._show_tooltip()
        self.root.update()
        self.assertIsNotNone(control._tooltip)
        control.set_selected({"Pack2"})
        self.assertIsNone(control._tooltip)

    def test_user_tick_hides_a_visible_tooltip(self):
        control = self._control(selected={"Pack1"})
        control.button.invoke()
        self.root.update()
        # A tooltip cannot show while the popup is open, so stand
        # one up directly: the tick path must still hide it,
        # since it names the pre-tick selection.
        tip = tk.Toplevel(self.root)
        control._tooltip = tip
        control._popup_checks[2].invoke()
        self.root.update()
        self.assertEqual(control.calls, [{"Pack1", "Pack2"}])
        self.assertIsNone(control._tooltip)
        self.assertFalse(tip.winfo_exists())

    def test_popup_width_cap_scales_with_dpi(self):
        # The 420 canonical-pixel cap doubles at 200% scaling.
        # Pinned on the width calculation directly: the canvas's
        # requested width keeps a real popup under the cap, so a
        # live popup cannot show the cap binding.
        control = self._control(dpi_scale=2.0)
        self.assertEqual(control._popup_width(2000), 840)
        control = self._control(dpi_scale=1.0)
        self.assertEqual(control._popup_width(2000), 420)

    def test_button_is_tab_reachable(self):
        control = self._control()
        self.assertNotEqual(control.button.cget("takefocus"), 0)


if __name__ == "__main__":
    unittest.main()
