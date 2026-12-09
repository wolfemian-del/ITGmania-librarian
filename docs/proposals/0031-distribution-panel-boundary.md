# Implementation Proposal: Distribution panel boundary — filter reads as getter callbacks

| | |
|---|---|
| **Status** | Accepted — approved by the owner on 2026-12-09, with the review resolutions below |
| **Author** | Muse Spark 1.3 |
| **Date** | 2026-12-09 |
| **Base** | main `3ceeeb7` (merge of PR #372, tree-mode table controls) |
| **Related** | Roadmap theme 3, staged just before the multi-select exploration; Proposal 0005 (the panel split); Proposal 0030 (added `favorites_var`) |

---

In plain language: nothing the owner sees changes. The distribution panel currently holds three of the filter's Tk variables directly — the search text, the difficulty pick, and Favorites only — and reads them whenever it redraws or a bar is clicked. This proposal replaces those three shared variables with three getter callbacks that return the current values, so the panel no longer knows how the filter stores its state. That matters because the multi-select exploration, next in theme 3, changes exactly that representation for the dropdowns; unifying the panel's read path first means multi-select does not have to unwind the panel while changing the filter. The one real decision is where the boundary stops: the panel's own show/hide and metric variables stay shared, because the panel writes one and its radiobuttons bind the other.

## 1. Background and Goal

The roadmap stages this work in theme 3 immediately before the multi-select exploration, as its enabling step: the panel is the other holder of the filter variables, so its read path is unified before the filter representation changes underneath it. The owner's call (2026-11-22) was to unify via getter callbacks, preserving liveness — the panel's inputs stream in, so it needs a read path that stays live rather than values passed once at construction. The writes are already callbacks: a bar click and Clear go through `apply_chart_filter`. Only the read path changes.

This alters a component boundary and a constructor contract, which is why it gets a proposal. Done means: `DistributionPanel` holds no filter variable, every filter value it reads arrives through a getter at the moment of use, and its behaviour — chart, banner, click, Clear, visibility — is unchanged.

## 2. Current State (measured on main `3ceeeb7`)

`DistributionPanel.__init__` (`itgmania_library/distribution_panel.py`, 385 lines) takes ten inputs: `button_factory`, five shared Tk variables (`search_var`, `diff_var`, `favorites_var`, `show_distribution_panel`, `distribution_metric`), `filter_rows`, `apply_chart_filter`, `save_settings`, and `dpi_scale`. The shell wires it in `_build` (`library_librarian.py`), passing the app's own variables; the filter (`LibraryFilter`) holds the same search/difficulty/favorites variables and installs their traces.

The three filter variables are read, never written, by the panel — 10 reads across four methods: `clear_chart_filter` (difficulty, search, favorites), `_on_chart_click` (difficulty, search), `_metric_filter_present` (difficulty, search), and `show_rows` (difficulty, search, favorites, for the banner). The other two variables are different in kind: `show_distribution_panel` is written by `set_visible` and bound by the View menu checkbutton, and `distribution_metric` is bound by the panel's own Meter/Difficulty/BPM radiobuttons. Rows already arrive live two ways: pushed through `show_rows(visible_rows)` by the table and the tree (cached as `_last_visible_rows` for redraws on metric/visibility changes), and pulled through `filter_rows(ignore_metric=…)` when the chart's own metric is the active filter.

Construction sites outside the shell: three in tests (`tests/test_library_filter.py`, `tests/test_ui_distribution.py` ×2), plus bare-instance tests that set the variable attributes directly. `docs/ARCHITECTURE.md`'s constructor list for the panel is already stale — it says four shared variables, missing `favorites_var` from Proposal 0030.

## 3. The Decision: three named getters, panel state stays shared

**Taken:** replace `search_var`, `diff_var`, and `favorites_var` with three zero-argument getter callbacks — `get_search_text`, `get_difficulty`, `get_favorites_only` — each returning the filter's current value at call time. The shell passes the variables' `.get` methods (`self.search_var.get`, and so on), so liveness is identical to today: a redraw after any filter change reads the new values, exactly as reading the shared variable does now. When multi-select changes what a difficulty pick is, the getter's return shape is the one place the panel's contract renegotiates, instead of every read site holding the variable.

**Rejected:** one `get_filter_state` callback returning a tuple or record of the three values. It is one input instead of three, but it couples the panel to a state shape that multi-select is about to change, and every read site would unpack values it mostly does not need. Named getters keep each read site asking for exactly what it uses.

**Rejected:** passing the `LibraryFilter` itself. That is the widest coupling on offer — the panel could reach rows, traces, and every variable — where the point of the exercise is narrowing what it can touch. The existing `filter_rows`/`apply_chart_filter` callbacks already give it the two operations it needs.

**Rejected:** also converting `show_distribution_panel` and `distribution_metric` to getter/setter pairs. Those are the panel's own state, not the filter's representation: the View menu binds the show variable, the panel's radiobuttons bind the metric variable, and the settings save reads both. Getter/setter pairs would not remove the variables — something must still own them for the bindings — they would only add indirection around state multi-select will never touch.

**Rejected:** replacing the `show_rows` push and `_last_visible_rows` cache with a `visible_rows` getter. The panel still needs a notification to know when to redraw, so the push would survive as a bare "rows changed" signal plus a pull — more moving parts for the same liveness, and the shell would have to answer "the active view's rows" for it. The row path is not the boundary multi-select strains; the filter variables are.

## 4. Recommended Design in Detail

The constructor contract becomes ten inputs, three renamed in kind:

1. `button_factory` — unchanged.
2. `get_search_text` — zero-argument callable returning the current search text.
3. `get_difficulty` — zero-argument callable returning the current difficulty pick (`"All difficulties"` when unfiltered).
4. `get_favorites_only` — zero-argument callable returning whether Favorites only is on.
5. `show_distribution_panel` — unchanged (shared variable; panel writes it, View menu binds it).
6. `distribution_metric` — unchanged (shared variable; the panel's radiobuttons bind it).
7. `filter_rows` — unchanged.
8. `apply_chart_filter` — unchanged.
9. `save_settings` — unchanged.
10. `dpi_scale` — unchanged.

Inside the panel, the ten reads call the getters where they now call `.get()` on the variables; nothing else moves. The module docstring and class docstring are rewritten to describe the new contract, the shell's wiring comment likewise, and `docs/ARCHITECTURE.md`'s panel entry is corrected to the new input list (fixing the stale four-variable count in the same pass).

Legibility test: the distribution panel is the chart beside the table; it is given a button factory, three getters for the filter values it reads, its own show/metric variables, a row pull and a batched filter-change callback, the settings save, and the display scale. That sentence is writable and complete, which is the boundary working as intended.

## 5. What Does Not Change

- All user-visible behaviour: chart aggregation, banner text and Clear semantics (including clearing Favorites only, Proposal 0030), bar-click filtering, visibility funnel, metric switching, and redraw timing.
- The filter itself: variables, traces, debounce, `filter_rows`, and `apply_chart_filter` are untouched. Multi-select remains free to change the representation behind the getters.
- Settings keys and persistence: show/metric still persist through the same variables and save path.
- The row path: `show_rows` push, `_last_visible_rows`, and the `ignore_metric` pull are as they are.
- Layer placement: `distribution_panel` stays presentation (layer 3); no new imports.

## 6. Test Plan (for the implementation PR)

- Update the three test construction sites and the bare-instance attribute sets to the getter inputs; no test's assertions change meaning.
- Add a liveness pin: a panel built with getters over mutable values reflects a changed difficulty/search/favorites on the next `show_rows`/click without reconstruction — the property the shared variables provided and the getters must preserve.
- Add a wiring guard in the shell test that already pins `filter_rows`/`apply_chart_filter` identity: the panel's getters are the app variables' `.get` methods.
- Mutation check: a getter captured by value at construction (the stale-read failure this design must not introduce) fails the liveness pin.
- Full suite under Xvfb; no README change (no behaviour change), CHANGELOG only if the implementation PR judges it user-visible — it is not.

## Review resolutions

Grok approved at head `69c2a62` (CI 8/8 green; Greptile 4/5): Q1 three named getters and Q2 the panel-state distinction holds, both as recommended. Grok and Greptile both flagged the proposal's read count — 10 filter-variable reads across the four methods, not 9 — corrected in this acceptance commit.

## 7. Open Questions — Resolved

- **Q1.** Three named getters (recommended) versus one `get_filter_state` callback — is the narrower per-value contract worth two extra constructor inputs?
- **Q2.** Keeping `show_distribution_panel` and `distribution_metric` as shared variables (recommended) versus converting them too for uniformity — does the panel-state/filter-state distinction hold?

---

*Written by Muse Spark 1.3.*
