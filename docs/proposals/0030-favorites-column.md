# Implementation Proposal: Favorites in the table — a stored Favorite column and a Favorites-only filter

| | |
|---|---|
| **Status** | Accepted — approved by the owner on 2026-12-08, with the review resolutions below |
| **Author** | Muse (Muse Spark 1.3) |
| **Date** | 2026-12-08 |
| **Base** | main `7d95316` (PR #366 merged — the Proposal 0029 banner header) |
| **Related** | Issue #258 (the visible half); Proposal 0027 D4/Q3 (the read half, and the storage decision this proposal revisits); roadmap theme 3 |

---

The game already knows your favorites — Simply Love keeps them in `favorites.txt` in your profile folder — and since Proposal 0027 the Librarian reads that file into memory on every load, sync, and profile switch, but shows nothing about it. This proposal is the visible half of issue #258: a Favorite column in the table (a ★ on every chart of a favorited song) and a "Favorites only" checkbox beside "Scored only" that filters the table — and the tree, for free — to favorites. The one real decision is where the flag lives: the roadmap already promises favorites a column, and a column that sorts, exports, and validates like every other column has to store its value in the row, which means a snapshot schema bump and revisiting Proposal 0027's "the seam #258 needs is the set, not the schema." This proposal argues that price is worth paying, and says why the cheaper alternatives cost more than they look.

## Review resolutions (2026-12-08)

Grok reviewed the draft (Approve, no blocking findings); Greptile reviewed it at 5/5 with no notes. The owner accepted the proposal on 2026-12-08, settling the open questions as recommended.

- **Q1 — stored value: ★/blank, confirmed.** The grade stars already prove the glyph in this UI; it is scannable at column width and exports as itself.
- **Q2 — position and group: Score group after "Best %", visible by default, confirmed.** The flag is profile-derived like its Score-group neighbours, and existing saved layouts get placement handling beside "Best %".
- **Q3 — matching: casefolded, confirmed.** Consistency with every other join in the app outweighs mirroring the theme's exact, case-sensitive match.
- **Q4 — schema bump and the 0027 reversal: confirmed.** Re-derivation at every delivery is a sufficient answer to Proposal 0027's staleness concern; the set remains the source of truth and the stored row value is its cache, refreshed before anything is drawn. Snapshot schema 7 → 8.
- Grok's two optional nits required no text change: the §4 key count is design-section arithmetic, and the distribution panel's "Filtered by" banner naming Favorites is already in the §6 test plan.

## Implementation note (2026-12-08, PR #369 panel)

Two sentences above were inaccurate as implemented, and the panel caught both. First, §4's "No component boundary or constructor contract changes" is wrong in its second half: no boundary moves, but `LibraryFilter` and `DistributionPanel` each gain a required `favorites_var` constructor input, and `LibraryFilter.apply_chart_filter` gains an optional `favorites` argument. The banner §4 asks for needs the variable, and Clear uses the argument to clear Favorites only in the same batched update as the chart filters — so Clear removes exactly the filters the banner names, which §4 did not specify. Second, §4's sort sentence undersells the blanks-last rule: blank Favorite values partition as missing in both directions, so favorites come first whichever way the heading is toggled. That is the accepted no-special-case design, stated accurately.

## 1. Background and Goal

Issue #258 was filed from the owner's 2026-11-21 brain dump: show Simply Love favorites in the table and filter to them. Proposal 0027 folded the read half into profile switching (D4) — the loader reads `favorites.txt` beside the stats file into an in-memory set on every load, snapshot restore, Sync, and switch — and deliberately left the display and filter work to #258, with the representation (a column? a marker?) and the filter (a control? a `favorite:` search word?) as the owner's calls. The roadmap's playlist decision (2026-11-22) already leans on the representation: a column per playlist does not scale, "while Favorites keeps its column because it is one set." The owner settled both calls on 2026-12-08: a column, and a proposal first.

This change creates no new component boundary. It adds one column to the existing column machinery (`library_constants.py` HEADERS/groups, the table's display tuples), one boolean to the existing filter store (`library_filter.py`), and one checkbox to the filter row. The coupling it adds is between the loader's favorite set and the rows: the flag is written into each row from the set at every delivery. That coupling is the subject of §3.

Done means: a favorited song's charts show ★ in a Favorite column; "Favorites only" filters table, tree, count, and distribution panel to favorites; the flag follows the profile on switch and a favorite added in game shows after a Sync; suite green; README, ARCHITECTURE, ROADMAP, and CHANGELOG updated.

## 2. Current State (measured on main `7d95316`)

- **The set exists and nothing reads it.** `LibraryLoader.favorite_songs` is a set of `Pack/SongFolder` lines, parsed from `favorites.txt` beside the stats file (UTF-8-SIG, stripped, blank lines and `---` section headers skipped, lines stored exactly as stripped — no casefolding or slash normalization), re-read on every load, restore, Sync, and switch, before `on_library_changed` (`library_loader.py:1515-1557`). A missing or unreadable file reads as an empty set. Outside tests, nothing consumes the set. The delivery comments already anticipate this proposal: a favorite-only change forces `changed_keys=None` "so a future favorite column never draws the old set" (`library_loader.py:1313-1325,1381-1387`).
- **Every column value comes from the row dict.** `HEADERS` has 42 columns in six groups (`library_constants.py:68-83`); the display tuple is built by iterating `HEADERS` and taking `row.get(col, "")`, with only Time/float formatting special-cased (`library_table.py:98-113`). Sort reads `row.get(column)` directly and partitions missing values (`library_table.py:611-632`). CSV export writes `self._loader.rows` verbatim with `fieldnames=HEADERS` (`library_librarian.py:1670-1686`). No column is derived from outside the row today.
- **Snapshot validation requires every HEADERS key in every row** (`library_stores.py:83-96,195-205`), rows are written verbatim, and the schema is 7 (`library_stores.py:22`). The machine-score fields are the precedent for a stored column addition: written into rows by `_apply_machine_score_fields()` at parse and merge, placed in their own non-default group, and their addition bumped the schema from 6 to 7.
- **Existing-user layouts:** saved column order keeps its order and columns absent from it are appended in HEADERS order, with only Time, BPM, and Subtitle getting place-beside-neighbour handling (`library_table.py:231-259`); a column with no saved visibility choice follows `DEFAULT_VISIBLE_COLUMNS` (Song & chart + Score, minus Subtitle). So a new column in a default group appears for existing users, but at the far right unless placement handling is added.
- **The filter store holds five variables** — search, pack, type, difficulty, scored — and its predicate is the single place filtering happens: the table, the tree, and the distribution panel all go through `filter_rows()` (`library_filter.py:57-86,175-212`). "Scored only" is the boolean-control precedent: a checkbutton in the filter row, not persisted across restarts (search isn't either; the three dropdowns are). The distribution panel's "Filtered by" banner names only Difficulty/Meter/BPM, so a favorites filter would narrow its chart without being named there.
- **The search language has no boolean field.** Directives are `field:value` over text, grade, and numeric aliases (`library_search.py:43-97`); unknown prefixes become free text; the matcher is a pure function over the row dict. A `favorite:` word would need new grammar (empty value? yes/no?), hint handling for invalid values, and the flag in the row or the set plumbed into a currently pure matcher.
- **Matching:** a row's `Course path` is `Pack/SongFolder` in the normal case, derived from `#SONGFILENAME`. Every score join casefolds (`library_sources.py:50-83,449-452,642`). The Simply Love theme matches favorites.txt lines exactly, case-sensitively (issue #258).
- **Tests today:** sibling-read tests in `tests/test_library_loader.py` (`SiblingReadTests`, including exact set, missing file, profile replacement, favorite-only `changed_keys=None`, and schema-still-7/no-favorite-key); no `tests/fixtures/favorites.txt` — favorites files are created inline in temp profile folders.

## 3. The Decision: the flag is stored in the row, re-derived from the set at every delivery

**Recommendation: a stored Favorite column.** `HEADERS` gains "Favorite" (43 columns), in the Score group after "Best %", visible by default; the stored value is "★" for a favorite chart and "" otherwise. The value is written into each row from the loader's set at every delivery — load, snapshot restore, Sync, switch — in the same place the set is re-read, before `on_library_changed`, so no tuple is ever drawn from a stale flag. The snapshot schema bumps 7 → 8. The filter is a "Favorites only" checkbutton whose predicate reads the row flag. Matching is casefolded.

This revisits Proposal 0027's storage decision, so the reversal needs naming. 0027 D4/Q3 chose the set over the schema because favorites.txt "can change in the game while the app is closed" and storing the flag would "duplicate a source of truth." That concern was about staleness, and re-derivation at every delivery closes it: the set remains the source of truth, the row value is its cache, and the cache is refreshed from a fresh read before anything is drawn — including at snapshot restore, which re-reads the siblings before delivery. The snapshot's stored flag is only ever a placeholder that gets overwritten before display. What the schema bump buys is uniformity: the column sorts, exports, filters, and validates exactly like the other 42, with no special cases. Schema bumps are routine here (seven so far); an old snapshot is discarded once and rebuilt on the first Load.

The alternatives, priced:

- **A derived column** (in HEADERS, computed from the set at display time) avoids the schema bump and pays for it three times over: snapshot validation must exempt the column or every new snapshot is discarded on next read; the sort heading must special-case the set or it sorts every row as missing; CSV export writes a blank column or special-cases the fill. Three permanent special cases to simulate a stored column is worse than one routine schema bump.
- **A marker** (a ★ prefixed to the Title at display time) is the cheapest option — no HEADERS change, no schema bump, no snapshot or CSV effects — and it is the honest runner-up. It cannot be toggled under View → Columns, cannot be sorted by, disappears if Title is hidden, and means revisiting the roadmap's "Favorites keeps its column." The owner chose the column on 2026-12-08 with that price stated.
- **A `favorite:` search word** instead of a filter control: no new control, and Advanced Search would preserve the directive as "other" text, but boolean grammar is new to the search language, invalid values need hint handling, and the pure row-only matcher still needs the flag — which the stored column provides, so the word stays possible later without rework. The checkbutton is discoverable and the "Scored only" precedent is exact.

Two smaller decisions ride along. **Matching is casefolded**, like every other join in the app: a favorites.txt line whose pack or song-folder case differs from the cache-derived Course path still flags the song. This diverges from the theme's exact match — a hand-edited line with wrong case would show a favorite the game does not honor — but the score joins already chose forgiving over exact for the same reason, and a case-only collision between two distinct paths is theoretical. **The toggle does not persist**, following "Scored only": a favorites-only view is a session lens, not a saved state, and persisting it would need a new settings key for a checkbox.

## 4. Recommended Design in Detail

No component boundary or constructor contract changes. The one-sentence description: the loader's favorite set stays the source of truth, and at every delivery each row's Favorite value is re-derived from it before the table draws, so the column, the filter, sort, and export all read the row like every other column.

- **The column.** "Favorite" joins `HEADERS` after "Best %" and the Score group after "Best %", so it is visible by default on fresh installs and for existing users with no saved choice. Existing saved layouts get placement handling beside "Best %" (the Time/BPM/Subtitle pattern), not an append at the far right. The stored value is "★" or ""; ★ already renders in the table as the grade stars (`GRADE_NAMES`), so no font question arises. Sort needs no special case: blanks partition as missing, so one direction puts favorites first. CSV export includes the column automatically.
- **Applying the flag.** Parse produces rows with Favorite "" (the machine-fields default pattern); a small apply step in the loader writes "★"/"" into every row from the set, called wherever the siblings are re-read and before `on_library_changed`: load, snapshot restore, Sync, switch. The set lookup is casefolded (a casefolded view of the set against each row's casefolded Course path). The existing favorite-change detection and `changed_keys=None` rebuild stay as they are — they are what make a favorite-only change redraw.
- **The schema.** `SNAPSHOT_SCHEMA` 7 → 8. Validation then requires the Favorite key like every other HEADERS key; schema-7 snapshots are discarded once and rebuilt. No migration code — that is the established bump behavior.
- **The filter.** `LibraryFilter` gains a sixth variable, favorites-only boolean, wired like scored (trace, refresh hookup); the predicate keeps rows whose Favorite value is non-empty. The shell adds a "Favorites only" checkbutton beside "Scored only" in the filter row. Because the predicate lives in `filter_rows()`, the table, tree, count, and distribution panel all honor it with no further wiring. The distribution panel's "Filtered by" banner learns to name it, so its chart never narrows unexplained. The toggle is not persisted and starts off, like Scored.
- **Docs.** README: the column and the checkbox, and that favorites come from `favorites.txt` beside Stats.xml. ARCHITECTURE: the rows section (43 columns, 55 keys, Favorite in the Score group), the state table's Favorites-and-playlists row (the set now has a reader), and the filter description. ROADMAP theme 3: #258's visible half done. CHANGELOG Unreleased: a Favorites entry.

## 5. What Does Not Change

- `favorites.txt` is read-only; adding or removing favorites stays in-game. No new path setting — the file is read beside the configured Stats.xml, as today.
- Playlist UI: the Playlists listing is still read and still undisplayed; the playlist dropdown filter and song-page membership are the follow-on the roadmap stages separately.
- No favorite indication on the song page or in tree song rows. The filter reaches the tree; the column is a table surface.
- The search language: no `favorite:` word in this change (the stored flag keeps it possible later).
- Settings keys: no new key. Column layout keys keep their shape; the toggle is session-only.
- The set's parse: same file, same skipping rules, same missing-file behavior. Only the lookup gains casefolding.
- Snapshot contents otherwise: same rows, same validation, one more key and one version number.

## 6. Test Plan (for the implementation PR)

- **Apply and matching:** a favorites fixture (a `---` section header, a favorited song, a non-favorite, and a line whose case differs from the cache path) drives the flag: every chart of a favorited song shows ★, others blank, the case-differing line still matches. A missing favorites.txt flags nothing.
- **Delivery refresh:** a favorite added to the file shows after a Sync; switching profiles moves the flags with the profile; a snapshot restore after favorites.txt changed while the app was closed shows the current flags, not the snapshot's — this is the staleness test the whole design rests on.
- **Filter:** Favorites only keeps only favorited rows in the table and the tree; the distribution banner names the filter.
- **Layout:** an existing saved layout gains Favorite beside Best %, visible; reset layout includes it; hiding it under View → Columns works and persists.
- **Schema:** a schema-7 snapshot is discarded once; a schema-8 snapshot round-trips with the key present. The existing schema-still-7/no-favorite-key assertions in `SiblingReadTests` are updated to the new contract, not deleted silently.
- **Mutation checks:** dropping the restore re-derivation fails the staleness test; dropping the placement handling fails the layout test; exact matching instead of casefold fails the case test; a predicate that reads the set instead of the row fails nothing — so the test that pins the design is the CSV export carrying ★, which only the stored value satisfies.
- **Full suite expectation:** green under Xvfb, as today. The live check is the owner's, on Windows: the column shows ★ on real favorites, the checkbox filters, and a favorite added in game appears after a Sync. No other smoke is needed; the surfaces are the table, one checkbox, and the filter store, all covered above.

## 7. Open Questions — Resolved

- **Q1.** The stored value — **★/blank, confirmed** on acceptance (Grok's recommendation).
- **Q2.** Position and group — **Score group after "Best %", visible by default, confirmed** on acceptance (Grok's recommendation).
- **Q3.** Matching — **casefolded, confirmed** on acceptance, diverging from the theme's exact match for consistency with every other join (§3).
- **Q4.** The schema bump and the 0027 reversal — **confirmed** on acceptance: re-derivation at every delivery is sufficient, because restore re-reads the siblings before delivery and the stored value is overwritten before any tuple is drawn (§3).

---

*Written by Muse (Muse Spark 1.3). The representation and process calls are the owner's (2026-12-08: a column, proposal first); the proposal was accepted by the owner on 2026-12-08 after Grok's Approve and Greptile's 5/5.*
