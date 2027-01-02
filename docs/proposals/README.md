# Proposals

Design proposals for changes that need one under `AGENTS.md`: a change that
creates or alters a component boundary or constructor contract, persists a
new settings key or file format, or has two or more defensible designs where
the choice constrains later work. Each proposal is reviewed like a pull
request and marked Accepted by the owner before implementation. The status
line in each file's header is the record; this index summarizes it.

`0000-template.md` is the blank template, not a proposal.

| Proposal | Title | Status | Implemented by |
| --- | --- | --- | --- |
| [0001](0001-course-builder-split.md) | Extract the Course Builder into `course_builder.py` | Accepted 2026-11-07 | PR #81 (merged 2026-11-08) |
| [0002](0002-layout-constants.md) | Move Layout Constants into `theme.py` | Accepted 2026-11-08 | PR #90 (merged 2026-11-08) |
| [0003](0003-course-builder-geometry.md) | Remember the Course Builder Window's Size and Position | Accepted 2026-11-08 | PR #96 (merged 2026-11-08) |
| [0004](0004-advanced-search-split.md) | Extract the Advanced Search Dialog into Its Own Component | Accepted 2026-11-08 | PR #99 (merged 2026-11-08) |
| [0005](0005-distribution-panel-split.md) | Extract the Distribution Panel into Its Own Component | Accepted 2026-11-09 | PRs #110, #111, #113 (merged 2026-11-10) |
| [0006](0006-filter-persistence.md) | Persist the Pack / Type / Difficulty Filter Dropdowns | Accepted 2026-11-10 | PR #117 (merged 2026-11-11) |
| [0007](0007-bpm-and-subtitle.md) | BPM semantics and the Subtitle column | Accepted 2026-11-11 | PRs #127, #128, #134 (merged 2026-11-11) |
| [0008](0008-settings-snapshot-split.md) | Split the Settings and Snapshot Machinery out of `LibraryApp` | Accepted 2026-11-12 | PRs #146, #148, #149 (merged 2026-11-12) |
| [0009](0009-libraryapp-split.md) | Split LibraryApp into Its Own Components | Accepted 2026-11-14 | PRs #163–#168 (proposal #161, acceptance #162; merged 2026-11-14) |
| [0010](0010-library-data-split.md) | Split library_data.py into Data Modules | Accepted 2026-11-14 | PRs #170, #174–#181 (proposal #169; merged 2026-11-14/15) |
| [0011](0011-song-page-media-previews.md) | Song Page with Media Previews | Accepted 2026-11-16 | PR #185 (merged 2026-11-16) |
| [0012](0012-package-move.md) | Move the app into the `itgmania_library` package | Accepted 2026-11-16 | PR #188 (merged 2026-11-16) |
| [0013](0013-song-page-sizing.md) | Size the song page by its contents, and scroll the chart list | Accepted 2026-11-17 | [#217](https://github.com/wolfemian-del/ITGmania-library-viewer/pull/217) |
| [0014](0014-startup-wiring.md) | Make the startup wiring plain | Accepted 2026-11-18 | PRs #234, #235 (issue #208) |
| [0015](0015-rename-to-librarian.md) | Rename the app to ITGmania Librarian | Accepted 2026-11-18 | – (issue #209) |
| [0016](0016-window-placement.md) | One placement rule for the dialogs: centered over the main window, remembered once moved | Accepted 2026-11-19 | PRs #243, #245–#248 (merged 2026-11-21) |
| [0017](0017-fonts-barlow-wendy.md) | Barlow Condensed body text and Wendy titles, bundled and loaded per-process | Accepted 2026-11-22 | PR #266 (merged 2026-11-22) |
| [0018](0018-manifest-incremental-refresh.md) | P1 — manifest-based incremental refresh | Accepted 2026-11-22 | PR #269 (proposal #268; merged 2026-11-23) |
| [0019](0019-p5-incremental-table-update.md) | P5 — incremental table update (the 14 s insert) | Accepted 2026-11-23 | PR #271 (merged 2026-11-23) |
| [0020](0020-p2-process-pool-parsing.md) | P2 — process-pool parsing of the changed-files list | Accepted 2026-11-23 | PR #281 (merged 2026-11-25) |
| [0021](0021-detach-filter-rows.md) | Detach instead of delete for filter-hidden rows | Accepted 2026-11-27 | PR #283 (merged 2026-11-27) |
| [0022](0022-changed-rows-tuple-rebuild.md) | Rebuild display tuples only for rows the loader says changed | Accepted 2026-11-23 | PR #277 (merged 2026-11-24) |
| [0023](0023-main-window-geometry.md) | Remember the main window's place and maximized state, and open it inside the work area | Accepted 2026-11-27 | PR #288 (merged 2026-11-28) |
| [0024](0024-clear-column-sort.md) | Clear the column sort back to unsorted | Accepted 2026-11-28 | PRs #291, #295, #311 (merged 2026-11-29/30) |
| [0025](0025-pack-series-view.md) | Pack and series view | Accepted 2026-11-28 | PRs #296, #298, #299, #320, #321, #322, #329, #333, #336, #338, #341, #342 (merged 2026-11-29–2026-12-04) |
| [0026](0026-static-ini-root.md) | Read Static.ini only from a known install root | Accepted 2026-12-01 | PR #318 (merged 2026-12-01) |
| [0027](0027-profile-switching.md) | Profile switching: a selector and a scores-only reload | Accepted 2026-12-05 | PRs #357 and #358 (merged 2026-12-06) |
| [0028](0028-song-page-navigation.md) | Song page Previous/Next: the `on_navigate` callback contract | Accepted 2026-12-07 | PR #362 (merged 2026-12-07; implementation PR #360) |
| [0029](0029-banner-header.md) | Tree-view banner header: a fixed-height header instead of the variable side strip | Accepted 2026-12-07 | PR #365 (merged 2026-12-07) |
| [0030](0030-favorites-column.md) | Favorites in the table: a stored Favorite column and a Favorites-only filter | Accepted 2026-12-08 | PR #368 |
| [0031](0031-distribution-panel-boundary.md) | Distribution panel boundary: filter reads as getter callbacks | Accepted 2026-12-09 | — |
| [0032](0032-multi-select-dropdowns.md) | Multi-select library dropdowns: checkbox popups over pick sets | Accepted 2026-12-10 | PR #375 |
| [0033](0033-packages-archive-listings.md) | Packages archive listings in the explicit-banner step | Accepted 2026-12-11 | PR #383 |
| [0034](0034-playlist-reading.md) | Playlist reading: a playlist filter dropdown and song-page membership | Accepted 2026-12-12 | PR #385 |
| [0035](0035-course-queue-helpers.md) | Course queue helpers, playlist/filter adds, and a validation preview | Accepted 2026-12-13 | — |
| [0036](0036-course-open-and-edit.md) | Open and edit an existing course, unknown directives preserved verbatim | Accepted 2026-12-14 | PR #391 |
| [0037](0037-course-headers.md) | Course headers: a Course details dialog over the anchored segments | Accepted 2026-12-15 | PR #393 |
| [0038](0038-course-entry-settings.md) | Per-entry course settings: an Entry settings dialog over the entry prefix and third field | Accepted 2026-12-16 | — |
| [0039](0039-reload-effect-baseline.md) | Reload-proof effect baseline: saved queue plus replayed Applies, and settle entry classification first (#406, #407, #408) | Accepted 2026-12-21 | PR #409 |
| [0040](0040-course-management.md) | Course management: a courses folder, a course list, and rename/duplicate/delete | Accepted 2026-12-23; Delete-backend amendment accepted 2026-12-25 | — |
| [0041](0041-add-special-entries.md) | Add special entries: random and ranked picks in the course builder | Accepted 2026-12-27 | PR #425 |
| [0042](0042-queue-persistence.md) | Queue persistence: the fresh course queue survives restart | Accepted 2026-12-28 | PR #427 |
| [0043](0043-course-scanner-fidelity.md) | Course scanner fidelity: the game's missing-`;` recovery, empty selectors, and colon-less directives | Accepted 2026-12-29 | — |
| [0044](0044-library-writing.md) | Library writing: the theme 5 safety architecture — toggle, plans, backups, audit, staged features | Accepted 2026-12-31 | — |
| [0045](0045-theme5-stage1-diagnostics-and-infrastructure.md) | Theme 5 stage 1: read-only diagnostics and the library-writing infrastructure | Proposed 2027-01-01 | — |
