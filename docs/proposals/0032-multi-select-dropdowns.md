# Implementation Proposal: Multi-select library dropdowns — checkbox popups over pick sets

| | |
|---|---|
| **Status** | Draft — for review |
| **Author** | Muse Spark 1.3 |
| **Date** | 2026-12-09 |
| **Base** | main `e8cff3e` (merge of PR #374, Proposal 0031 implementation) |
| **Related** | Roadmap theme 3, closing item; brain dump item 5 (2026-11-21); Proposal 0006 (dropdown persistence); Proposal 0031 (panel getter boundary, the enabling step) |

---

In plain language: the Pack, Type, and Difficulty dropdowns each allow one pick today, so "Hard and Challenge charts" or "these two packs" cannot be said. This proposal replaces each dropdown with a button that opens a checkbox popup: tick as many values as you like, the table refreshes as you tick, and the button label summarises the picks ("All difficulties", "Hard", "Hard +1"). The owner approved this shape on 2026-12-09 and agreed the alternatives are not workable. Behind the control, the filter holds a set of picks per dropdown instead of one string; the distribution panel's difficulty getter (Proposal 0031) returns that set, its banner names every picked difficulty, and a Difficulty bar click toggles that difficulty in or out of the set (stage 2, with the control that can show several picks).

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

**Filter representation.** `LibraryFilter` holds three pick sets — packs, types, difficulties — as frozensets, empty meaning unfiltered; the filter is the one owner of the truth, and controls are told of changes by subscription. Its constructor drops `pack_var`/`type_var`/`diff_var` and the three combobox widgets; instead the shell passes the initial sets (from settings) and the filter exposes `set_picks(pack=…, type=…, difficulty=…)` plus read accessors the shell and panel use. In `set_picks` and `apply_chart_filter`, `None` means unchanged and `frozenset()` means clear — never a truthiness test — and a `str` argument raises `TypeError`, so a leftover string getter fails loudly instead of becoming a set of letters. `set_picks` goes through the existing refresh-unless-batching path (so `batch()` still coalesces a chart click's writes into one refresh), does not notify when nothing changed, and replaces the three write traces. `filter_rows` tests membership: pack/type exact, difficulty by stripped casefold key, preserving issue #172. `ignore_metric="Difficulty"` ignores the whole difficulty set, and the panel's `_metric_filter_present` tests the set for emptiness.

**Choices and pruning.** `compute_choices(rows)` is the pure half: it returns the three choice lists (pack/type casefold-sorted, difficulty by `difficulty_sort_key`). Difficulty choices collapse by stripped-casefold key — one entry per key, since "Hard", "hard", and "Hard " already filter identically today and would otherwise be three boxes for one pick — with one canonical display spelling (the `DIFFICULTY_ORDER` name when it matches, else the most common raw spelling, ties by casefold); difficulty picks are stored and compared by key. Pack and Type stay exact. The prune step runs inside the same `batch()` as today (one notification per load): each pick set is pruned to values still present, a set pruned to empty is unfiltered — the multi-select form of today's "All …" fallback — and a prune does not save by itself, so stale picks stay on disk until a real save, as pinned today. The shell hands the lists to the controls.

**Settings.** The same three keys, `filter_pack`/`filter_type`/`filter_difficulty`, now hold lists of strings, written deterministically sorted by the choices' own keys (`casefold` for Pack/Type, `difficulty_sort_key` for Difficulty) rather than by the live choices list, so a save before the library loads — which happens today via column sort or panel toggle — writes the picks back unchanged and the file does not reshuffle between runs; an empty set writes `[]`, never an "All …" label. Reading rules: list items that are non-empty strings are kept, others dropped, duplicates collapse, an "All …" label (legacy string or list item) means empty, a legacy single string is a one-element set, and a wholly non-list, non-string value means empty — so an existing settings file keeps its picks, no key is renamed, and an older build reading a list falls back to "All …" instead of failing. Picks not yet in the choices survive until the first prune. A user tick in the control saves at once, as `<<ComboboxSelected>>` does today; a chart click still does not save (Proposal 0006 Q2, pinned), and the next unrelated save captures it.

**Distribution panel.** `get_difficulty` returns the difficulty set (a frozenset of difficulty names). `get_active_chart_filters` returns the Difficulty entry's value as a structured value — the picks as a tuple in display order — never as banner text: the banner string ("Hard, Challenge") is built from it at the one place that prints it, `aggregate_difficulty_distribution` takes the set of casefolded keys and highlights every picked bar (Meter/BPM keep passing a string), and `chart_click_decision` decides membership from the set directly, never re-parsing display text. Clear empties the set. In stage 2, a Difficulty bar click toggles that bar's difficulty in the set, removing any redundant `diff:` directive as today; `apply_chart_filter(difficulty=…)` carries a set. One directive rule: when the active difficulty comes only from a `diff:` directive (empty set), a click on a different bar replaces it with that one pick and a click on the directive's own bar clears it, exactly as today — `diff:` is a substring match, so folding it into the set is not always possible. Meter/BPM clicks and Favorites only are unchanged.

**The control.** One reusable, domain-neutral component (working name `MultiSelectButton`) in its own module: button factory and a configurable empty-state label ("All packs", later "All playlists") in, an ordered choices sequence and a selected set settable without firing its callback, change callback out carrying the updated set, label summarised as above with the full selection in a tooltip. It owns its popup and nothing else — no filter, settings, or rows knowledge. The shell subscribes it to the filter, so a chart click or load updates its label and ticks silently; only a user tick calls `set_picks` and saves. Interaction contract: the popup is a borderless toplevel anchored under the button, checkbuttons in a scrollable frame; it closes on Esc, button re-click, focus-out, or a click outside button and popup (detected explicitly, since a click on a non-focus widget need not move focus, and the clicked target's normal action still proceeds); moving focus between checkbuttons does not close it; closing restores focus to the button. Keyboard: the button is tab-reachable and opens on Space/Enter; opening focuses the first selected item, else the first choice; Space/Enter toggles the focused checkbutton; Tab from the last item closes the popup and advances to the next main-window control, Shift-Tab from the first reverses.

**Staging.** Two implementation PRs, with the line redrawn by review (Revision 1). Stage 1: representation, settings shape, pruning, and the panel reading sets, behind a small adapter so the existing comboboxes show and write one value (empty-or-singleton sets; a multi-element set from a hand-edited settings file displays its first pick in choice order and a combobox selection replaces the set). A bar click in stage 1 still replaces or clears, exactly as today — genuinely user-invisible, single-pick behaviour identical to main, and the suite proves it. Stage 1 also migrates the ~255 test lines touching the three variables and updates `tools/probe_changed_keys.py` and `tools/time_table_refresh.py`, which write the variables directly. Stage 2: the checkbox popup control replacing the comboboxes, plus the multi-pick panel interaction (bar-click toggle, multi-active highlighting, multi-value banner), with README/CHANGELOG. Either stage can be reviewed and merged without the other half-finished.

Legibility test: the filter is given the search/scored/favorites variables, three pick sets, and the search box; the panel is given a getter returning a frozenset of difficulty names; each control is given choices, picks, and a callback. Those sentences are writable, which is the boundary working.

## 5. What Does Not Change

- Single-pick behaviour, the search box and directives (including `diff:`), Scored only, Favorites only, sort, tree view, and the song page.
- Settings keys' names, the settings file's location and atomic write, and every other key.
- The row path, snapshot schema, and layer placement; the new control is presentation, like the panel.
- Ground-clearing: the playlist dropdown (theme 3 read side, theme 5 creation) reuses the control; nothing here forecloses theme 4 courses or theme 6 recommendations, which read filtered rows, not picks.

## 6. Test Plan (for the implementation PRs)

- Filter: membership semantics per dropdown (OR within, AND across), empty set unfiltered, difficulty casefold membership, `ignore_metric` ignoring the set, pruning (including the three-spelling difficulty fixture collapsing to one choice), `set_picks` notifying once and not at all when unchanged, batch coalescing, `str` arguments rejected, clearing from a non-empty set.
- Settings: list round-trip in deterministic order (including a pre-load save writing picks back unchanged), legacy string read as singleton, the malformed-value reading rules, and the inverted `test_non_string_saved_filters_fall_back_at_startup` pin.
- Panel: stage 1 single-pick behaviour identical to main (replace/clear click, one active bar); stage 2 banner naming several difficulties, Clear emptying the set, bar click toggling membership both ways, the `diff:`-only directive rule, several bars highlighted, liveness pin updated to the set getter, chart click still not saving.
- Control (stage 2): label summary for 0/1/many picks, ticking reports the new set and saves, external changes update label/ticks without firing the callback, All row clears, popup closes on Esc/click-away/focus-out with focus restored, Tab leaving both ends, live-window wiring guard that the three controls drive the filter's sets.
- Mutation checks: AND-within-dropdown, toggle replaced by replace, directive left in the query after a toggle, sorted list replaced by `list(set)` (two processes, different `PYTHONHASHSEED`), and case-variant choices not collapsed, each fail their pins. Full suite under Xvfb per stage; README/CHANGELOG in stage 2.

## Revision 1 (2026-12-09)

Folded in from the PR #375 panel (Claude and ChatGPT-6 request-changes, Greptile 4/5): the staging line redrawn so stage 1 is genuinely single-pick and user-invisible (toggle and multi-pick panel interaction move to stage 2); the banner value structured, never display text; difficulty choices collapsed by casefold key with a canonical spelling; settings order deterministic and pre-load-safe, with pinned malformed-value reading rules; the `diff:`-only directive click rule; two-way sync with the filter as sole owner and no save on chart click; `None` versus empty set and `str` rejection; missed call sites (`_metric_filter_present`, the two tools scripts, test migration); `compute_choices` split from pruning; and the control's full interaction contract (click-away, focus restoration, Tab ends, initial focus, configurable empty label, tooltip).

## 7. Open Questions for Reviewers

- **Q1.** Difficulty bar click toggles membership (recommended) versus replaces the set with the clicked difficulty — which matches how the chart should feel once several difficulties are picked?
- **Q2.** Same settings keys holding lists, legacy strings read as singletons (recommended), versus new keys (`filter_packs`…) with the old ones ignored?
- **Q3.** Two-stage implementation (recommended) versus one PR carrying representation and control together?

---

*Written by Muse Spark 1.3.*
