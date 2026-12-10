# Implementation Proposal: Multi-select library dropdowns — checkbox popups over pick sets

| | |
|---|---|
| **Status** | Draft — for review |
| **Author** | Muse Spark 1.3 |
| **Date** | 2026-12-09 |
| **Base** | main `e8cff3e` (merge of PR #374, Proposal 0031 implementation) |
| **Related** | Roadmap theme 3, closing item; brain dump item 5 (2026-11-21); Proposal 0006 (dropdown persistence); Proposal 0031 (panel getter boundary, the enabling step) |

---

In plain language: the Pack, Type, and Difficulty dropdowns each allow one pick today, so "Hard and Challenge charts" or "these two packs" cannot be said. This proposal replaces each dropdown with a button that opens a checkbox popup: tick as many values as you like, the table refreshes as you tick, and the button label summarises the picks ("All difficulties", "Hard", "Hard +1"). The owner approved this shape on 2026-12-09 and agreed the alternatives are not workable. Behind the control, the filter holds a set of picks per dropdown instead of one string; the distribution panel's difficulty getter (Proposal 0031) returns that set, its banner names every picked difficulty, and a Difficulty bar click toggles that difficulty in or out of the set.

## 1. Background and Goal

This is the multi-select exploration that closes roadmap theme 3, and Proposal 0031 was its enabling step: the panel reads the difficulty through a getter, so changing what a difficulty pick is renegotiates one contract instead of unwinding a shared variable. The brain-dump item (2026-11-21) asked whether the three dropdowns can be multi-selectors; the answer is yes, with a custom control, because a readonly `ttk.Combobox` holds exactly one value.

This alters a component boundary and constructor contract (the filter's inputs), persists a changed settings shape, and has defensible design choices constraining later work (the playlist dropdown will reuse this control), so it gets a proposal. Done means: each of the three controls holds a set of picks, empty means unfiltered, the table/tree/panel all read the same sets, picks persist across restarts, and single-pick behaviour is indistinguishable from today.

## 2. Current State (measured on main `e8cff3e`)

The shell builds three readonly comboboxes in `_build` (`library_librarian.py`) over `pack_var`/`type_var`/`diff_var` StringVars seeded from settings. `LibraryFilter` (`library_filter.py`) holds those variables plus search/scored/favorites, installs write traces (a pick refreshes at once), and `filter_rows` compares each row against the one pick — pack and type exact, difficulty stripped and casefolded (issue #172). `set_choices(rows)` rebuilds the combobox values from the loaded rows and falls a stale pick back to its "All …" label. Picks persist as strings in `filter_pack`/`filter_type`/`filter_difficulty`, saved on `<<ComboboxSelected>>` and in every settings save (Proposal 0006).

The distribution panel reads difficulty via `get_difficulty` (Proposal 0031) in four places' worth of logic: `chart_click_decision` and `chart_clear_decision` (`library_distribution.py`) and `get_active_chart_filters` (`library_search.py`) all take one difficulty string, the banner names it, `aggregate_difficulty_distribution` highlights the one active bar, and `filter_rows(ignore_metric="Difficulty")` ignores the one pick. `apply_chart_filter(difficulty=…)` writes the variable inside a batch. The `diff:` search directive is a separate, ANDed criterion; the banner shows the dropdown's value in preference to the directive's.

## 3. The Decision: checkbox popups over pick sets

**Taken:** each dropdown becomes a button in the same place in the filter bar, opening a popup anchored under it with one checkbutton per value, an "All …" row that clears the set, and a scrollbar when the list is long (Pack; Type and Difficulty are short). Ticking refreshes the table at once and the popup stays open; clicking elsewhere or pressing Esc closes it. The button label is "All packs"/"All types"/"All difficulties" for an empty set, the value itself for one pick, and "<first> +N" for more, in the choices' display order. Semantics are OR within a dropdown, AND across dropdowns, search, scored, and favorites. The owner approved this shape 2026-12-09.

**Rejected:** a menu of checkbuttons. A Tk menu closes on every invoke, so picking three packs means reopening it three times. The owner agreed this is not workable.

**Rejected:** a permanently visible multi-select listbox in the filter bar. It eats vertical space the table wants, for controls used occasionally. The owner agreed this is not workable.

**Rejected:** keeping the combobox and adding an "…" button for extra picks. Two controls for one criterion, and the combobox would lie about the state whenever more than one value is picked.

**Rejected:** encoding the set in the existing StringVar (comma-joined). Pack names contain commas; the encoding would need escaping, and every reader would parse it. A set is the honest representation, which is what Proposal 0031 cleared the ground for.

## 4. Recommended Design in Detail

**Filter representation.** `LibraryFilter` holds three pick sets — packs, types, difficulties — as frozensets, empty meaning unfiltered. Its constructor drops `pack_var`/`type_var`/`diff_var` and the three combobox widgets; instead the shell passes the initial sets (from settings) and the filter exposes `set_picks(pack=…, type=…, difficulty=…)` (None leaves a set unchanged) plus read accessors the shell and panel use. `set_picks` notifies subscribers once per call, replacing the three write traces; `batch()` still coalesces a chart click's several writes into one refresh. `filter_rows` tests membership: pack/type exact, difficulty by stripped casefold against the set's casefolded form, preserving issue #172. `ignore_metric="Difficulty"` ignores the whole difficulty set.

**Choices and pruning.** `set_choices(rows)` becomes a pure computation returning the three choice lists (pack/type casefold-sorted, difficulty by `difficulty_sort_key`, as today) and pruning each pick set to values still present — a pick that vanished from the library drops out, and a set pruned to empty is unfiltered, the multi-select form of today's "All …" fallback. The shell hands the lists to the controls. Difficulty pruning compares casefolded, so a case-only rename keeps the pick.

**Settings.** The same three keys, `filter_pack`/`filter_type`/`filter_difficulty`, now hold lists of strings in choice order. Reading accepts a list of strings, a legacy single string (a one-element set, with "All …" meaning empty), and anything else as empty — so an existing settings file keeps its picks, and no key is renamed. A pick change saves at once, as `<<ComboboxSelected>>` does today; the control's change callback is the save trigger.

**Distribution panel.** `get_difficulty` returns the difficulty set. `get_active_chart_filters` takes the set and names it joined ("Hard, Challenge") in choice order; the banner and Clear follow from that, Clear emptying the set. A Difficulty bar click toggles that bar's difficulty in the set (casefolded membership), removing any redundant `diff:` directive as today; `apply_chart_filter(difficulty=…)` now carries a set. `aggregate_difficulty_distribution` highlights every picked bar. Meter/BPM clicks, the `diff:` directive, and Favorites only are unchanged.

**The control.** One reusable component (working name `MultiSelectButton`) in its own module: button factory in, choices and picks settable, change callback out, label summarised as above. It owns its popup (a borderless toplevel anchored under the button, checkbuttons in a scrollable frame, close on focus-out/Esc/button re-click) and nothing else — no filter, settings, or rows knowledge, so the theme-3 playlist dropdown can reuse it. Keyboard: the button is tab-reachable and opens on Space/Enter; checkbuttons are tab-reachable inside the popup.

**Staging.** Two implementation PRs. Stage 1: representation, settings shape, panel semantics, and tests, with the existing comboboxes writing singleton sets — user-invisible, and it proves the state change alone. Stage 2: the checkbox popup control replacing the comboboxes, with README/CHANGELOG. Either stage can be reviewed and merged without the other half-finished.

Legibility test: the filter is given the search/scored/favorites variables, three pick sets, and the search box; the panel is given a difficulty-set getter; each control is given choices, picks, and a callback. Those sentences are writable, which is the boundary working.

## 5. What Does Not Change

- Single-pick behaviour, the search box and directives (including `diff:`), Scored only, Favorites only, sort, tree view, and the song page.
- Settings keys' names, the settings file's location and atomic write, and every other key.
- The row path, snapshot schema, and layer placement; the new control is presentation, like the panel.
- Ground-clearing: the playlist dropdown (theme 3 read side, theme 5 creation) reuses the control; nothing here forecloses theme 4 courses or theme 6 recommendations, which read filtered rows, not picks.

## 6. Test Plan (for the implementation PRs)

- Filter: membership semantics per dropdown (OR within, AND across), empty set unfiltered, difficulty casefold membership, `ignore_metric` ignoring the set, pruning on `set_choices` (including case-only difficulty rename), `set_picks` notifying once, batch coalescing.
- Settings: list round-trip, legacy string read as singleton, "All …" and malformed values read as empty.
- Panel: banner naming several difficulties, Clear emptying the set, bar click toggling membership both ways, several bars highlighted, liveness pin updated to the set getter.
- Control (stage 2): label summary for 0/1/many picks, ticking reports the new set, All row clears, popup closes on Esc/focus-out, live-window wiring guard that the three controls drive the filter's sets.
- Mutation checks: AND-within-dropdown, and a click that replaces instead of toggling, each fail their pins. Full suite under Xvfb per stage; README/CHANGELOG in stage 2.

## 7. Open Questions for Reviewers

- **Q1.** Difficulty bar click toggles membership (recommended) versus replaces the set with the clicked difficulty — which matches how the chart should feel once several difficulties are picked?
- **Q2.** Same settings keys holding lists, legacy strings read as singletons (recommended), versus new keys (`filter_packs`…) with the old ones ignored?
- **Q3.** Two-stage implementation (recommended) versus one PR carrying representation and control together?

---

*Written by Muse Spark 1.3.*
