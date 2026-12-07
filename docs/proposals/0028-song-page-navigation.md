# Implementation Proposal: Song page Previous/Next: the `on_navigate` callback contract

| | |
|---|---|
| **Status** | Accepted — approved by the owner on 2026-12-07, with the review resolutions below |
| **Author** | Muse Spark 1.3 |
| **Date** | 2026-12-07 |
| **Base** | main `13a3b44` (merge of PR #358, profile switching) |
| **Related** | Issues #259, #263, #361; Proposal 0011; Proposal 0025; PR #360 |

## Review resolutions (2026-12-07)

- **Grok — Approve (review `6220486795`):** §4 matches the implementation in PR #360 head `9684ef5` (checked claim by claim); the §2 measured-on-main claims are correct (0 occurrences each, construction at `:703`, open at `:1045`); the §3 rejected alternatives are fairly stated, including three callbacks, which he calls defensible but not clearly better; Q1 and Q2 resolved as recommended below. One optional nit — §5 could mislead a reader skimming only that section into thinking PR #360 leaves the grid alone — applied as Revision 1.
- **Greptile — 5/5, no findings.** CI 8/8 green on the head.
- **Q1 (one callback vs three):** resolved — one callback, as recommended. Grok agrees: the protocol is closed, unknown actions do nothing, and a single optional parameter keeps the constructor list short.
- **Q2 (tree-view disable):** resolved — the disable stands, with tree-order navigation left to #361. Grok agrees: enabling flat-table neighbours while the tree is visible would move the user to a song that is not the visual neighbour.
- **Owner (Ian, 2026-12-07):** accepted; merges PR #362 then PR #360 in sequence.

## Revision 1 (2026-12-07, from Grok's review)

- §5 prefixed with "By this contract," so a reader skimming only that section cannot mistake it for a claim about PR #360 as a whole.

---

The song page gains Previous and Next buttons that step to the neighbouring song in the table. The page itself never touches the table: it asks the shell through one new optional constructor callback, `on_navigate`, whether neighbours exist and to open them. This proposal records that callback contract. It is written retrospectively: the implementation already exists in PR #360, which the review panel has approved, because issue #263 said no proposal was expected and GPT-6's round-1 review flagged that against the AGENTS.md rule. Acceptance records the contract as decided; it authorizes no new work.

## 1. Background and Goal

Issue #263 asks for Previous and Next on the song page, riding with the song-page overhaul in issue #259. The buttons must follow the table as it is now — filtered and sorted — one step per song, disabling at the ends, and they must stay correct when the table changes while the page is open. The modularity question is a boundary one: the page is a view of one song and must not reach into the table that owns the order, so the navigation contract between page and shell has to be set explicitly. "Done" means the contract below is accepted and the implementation in PR #360 is checked against it.

## 2. Current State (measured on main `13a3b44`)

On main, the song page has no Previous or Next buttons: it shows one song, and the user closes it and opens another from the table. `SongPage` already talks to the shell through callbacks — `on_play`, `on_stop`, `on_open_folder` — because the page owns its window and the shell owns everything outside it; the page holds no reference to the table. The shell opens the page from `_open_song_page` (`library_librarian.py:1045`) and constructs it once (`:703`). The table's order lives in the Treeview: there is no read-only accessor for it on main (`display_rows` does not exist — 0 occurrences), so nothing outside the table can ask what order the rows are in. No `on_navigate` exists anywhere on main (0 occurrences in `song_page.py` and `library_librarian.py`).

## 3. The Decision: one optional callback with a three-action string protocol

**Recommendation:** `SongPage` gains one optional constructor parameter, `on_navigate=None`, a callback taking a string action: `"previous"` and `"next"` open the neighbouring song, `"state"` answers `(has_previous, has_next)` for the buttons. `None` means there is no table to walk (a bare test instance), and both buttons stay disabled.

The alternatives, and why they are not the recommendation:

- **The page reads the table directly** (the table or the shell passed in): rejected. It breaks the page's table-blindness, couples the page to the table's widget API, and bypasses the shared order accessor that theme 3's multi-select exploration and theme 6's recommendations will need — the ground-clearing rule.
- **The shell pushes neighbour state into the page** (`set_neighbours(...)` after every refresh): rejected. A pushed copy goes stale — that is the exact failure the live refresh exists to prevent — while the page asking on demand (`"state"`) always reads the live order.
- **Three separate callbacks** (one per action): rejected. The constructor already carries three media callbacks; one parameter instead of three keeps the list short, and the protocol is closed — three values, anything else does nothing.
- **No new parameter; the shell reaches into the page's buttons:** rejected. It inverts the direction: the shell would own page internals.

## 4. Recommended Design in Detail

The boundary is: the page owns its buttons and their enabled state; the shell owns the order, the neighbour computation, and opening the next song. The page must not read the table, the tree, or the rows; the shell must not configure the page's buttons directly.

Constructor contract — one new input, optional:

1. `on_navigate=None`: `on_navigate(action)`, where `action` is `"previous"`, `"next"`, or `"state"`. `"previous"` / `"next"` open the neighbouring song through the shell's existing open path and return nothing; `"state"` returns `(has_previous, has_next)`. `None` leaves both buttons disabled.

How it is used:

- The page's button handler calls `on_navigate(direction)`; `refresh_navigation()` calls `on_navigate("state")` and configures the buttons. A closed page is a no-op.
- The shell answers through `_song_page_navigate`: neighbours come from `_song_page_neighbours`, the visible rows via the table's `display_rows()` accessor (added by the implementation), deduped by "Course path" at first occurrence. No anchor — the song was filtered out — answers `(False, False)` for `"state"` and does nothing for a move. While the tree view is active, `"state"` answers `(False, False)`: navigation follows the flat table, not the tree.
- The shell re-asks after every table refresh (a sort, a filter change, a load or a sync) and on view switches, so the buttons match the live order instead of the order at fill time.

Legibility: the song page shows one song and asks the shell — through one callback — where the neighbouring songs are and whether they exist.

## 5. What Does Not Change

By this contract, the chart grid, the sort order, and the media/preview callbacks are untouched. No settings key is added and the snapshot schema stays 7. The tree view's contents do not change, and navigation does not follow tree order (that is issue #361). The course builder and everything outside the song page are untouched.

## 6. Test Plan (for the implementation PR)

The implementation in PR #360 is checked against this contract by:

- Live navigation tests: Next walks each song once under Difficulty, Meter, BPM and Type sorts, disables at the last song, and Previous walks back and disables at the first.
- Refresh tests: a sort and a filter change while the page is open update the buttons; switching views does the same.
- The tree test: both buttons stay disabled while the tree is active and return when the flat table does.
- The anchor test: filtering the open song out leaves the page unmoved and records no swallowed Tk callback exception.
- Mutations for the contract: the dedupe drop, the display-changed callback dropped, the tree gate dropped, and the view-switch refresh dropped are each killed by exactly their tests. Full suite 1684 OK, 1 skip under Xvfb.
- The owner's Windows smoke: Next to the end under a Difficulty sort; sort or filter with the page open; tree view and back; the bold opened row.

## 7. Open Questions — Resolved

- **Q1.** Is the single-callback string protocol the right shape, or should the three actions be three callbacks? Recommendation: one callback — the constructor already carries three media callbacks, and the protocol is closed.
- **Q2.** Does the tree-view disable stand, with tree-order navigation as the follow-up in #361? Recommendation: yes — navigation follows the flat table, and the tree shows a different order.

---

*Written by Muse Spark 1.3.*
