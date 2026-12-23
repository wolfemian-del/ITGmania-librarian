# Implementation Proposal: Course management — a courses folder, a course list, and rename/duplicate/delete

| | |
|---|---|
| **Status** | Draft — for review |
| **Author** | Muse Spark |
| **Date** | 2026-12-22 |
| **Base** | main `9dcf709` (merge of PR #413, Proposal 0039 stage 2) |
| **Related** | Roadmap theme 4 ("Courses and lists"), after Proposals 0034–0039; queue persistence follows this step |

---

The builder can open, edit, and save a course, but it has no idea where the user's courses live: Open and Append start wherever the file dialog last was, a fresh course has no preferred save folder, and there is no way to see, rename, duplicate, or delete course files without leaving the app. This proposal adds a Courses folder (a new `courses_dir` setting, derived when unset), a Manage courses dialog listing the `.crs` files in that folder and its group subfolders, and Open/Rename/Duplicate/Delete operations on them. The one real decision is where the folder comes from when the user has not set it — and, behind that, how much file-destroying power the dialog gets and under what confirmation.

## 1. Background and Goal

Theme 4's dependency order (roadmap, `docs/ROADMAP.md`) puts course management after per-entry settings (Proposal 0038, done) and the reload-baseline correctness work (Proposal 0039, done), and before queue persistence. Management was always named as the step that introduces a courses directory — a new settings key — which is why it gets a proposal; the destructive operations are the second reason, since their rules should be settled before they are built, not discovered in review.

This change creates one new component boundary (a Manage courses dialog with a small callback contract) and alters two existing constructor contracts (`DataPathsDialog` gains a fourth path variable; `CourseBuilder` gains two keyword-only callables). The scanning and file-operation logic lives behind a new Tk-free module so it is unit-testable without a window, following the standing rule that logic not needing the window lives in an `itgmania_library.library_*` module.

"Done" means: the user can point the app at their Courses folder once (or have it found for them), open Manage courses from the builder's Course menu, see every course the game would load from that folder, and open, rename, duplicate, or delete one — with the currently open course staying coherent throughout.

## 2. Current State (measured on main `9dcf709`)

- `itgmania_library/course_builder.py` (2,745 lines): `CourseBuilder.__init__` takes five positional inputs plus keyword-only geometry and the six Proposal 0035 callables. The Course ▾ menu offers New course, Open…, Course details…, Entry settings…, Save, Save as…, Append to .CRS…. There is no management entry.
- `open_course` and `append_to_existing` call `filedialog.askopenfilename` with no `initialdir`, so both start wherever the Windows dialog last was. `_save_as_dialog` sets `initialdir` only when a course is already open (its folder); a fresh course's Save new starts wherever the dialog last was too.
- The open-document state is `_document`, `_current_path`, and the baselines (`_baseline_bytes`, `_baseline_hash`, identities, effect baseline). `_save_current` re-reads `_current_path` and compares its hash before overwriting, and treats a missing file as an external change ("Course file deleted — recreate it?"). Any rename/delete of the open file has to reckon with this state.
- `itgmania_library/data_paths_dialog.py` (285 lines): three path rows (Cache / Songs, Player Stats.xml, Install Songs), a fixed 560×300 non-resizable window, modal grab. Its constructor takes the three shared `StringVar`s plus load/save callbacks, factories, DPI scale, and `paths_match_loaded`. Load requires only cache and stats; Install Songs empty means "discover it" (Proposal 0025, D6).
- `itgmania_library/library_librarian.py`: `_init_variables` seeds `cache_var`, `stats_var`, `install_songs_var` from settings; `_save_settings` writes `cache_dir`, `stats_file`, `install_songs_dir` and the rest; `_init_dialog` constructs `DataPathsDialog`; `_build` constructs `CourseBuilder` with click-time lambdas for the Proposal 0035 inputs, because the builder is built before the filter and table exist.
- `find_install_songs_dir` (`library_media.py`) returns `(songs_dir, install_root)`, where the root is known only by provenance (Proposal 0026): a saved Songs folder that matches no discovered install yields no root. A bare Songs folder's parent is therefore not a trustworthy install root.
- `parse_course_document(data)` (`library_course.py`) returns the document shell (including `title` and `details`) plus the entry nodes, raising `UnicodeDecodeError` for non-UTF-8 and `ValueError` for no `#COURSE` directive. Entry count is `len(nodes)`. Course type is *not* cheaply derivable without the library: `effect_snapshot` counts a first gain only from entries classified resolved/ambiguous/random-pick/criteria, and a freshly parsed node's song entries are all "unresolved" until resolved against the loaded library — so a type column computed from the parse alone would call a Survival course Nonstop whenever its first gain-bearing entry had not been resolved. This proposal therefore omits type from the list (see §3).
- Engine behaviour [CODE] (ITGmania v1.3.0): `SongManager::InitCoursesFromDisk` lists group directories directly under the virtual `/Courses`, then `*.crs` files in each group and in `/Courses` itself — root plus exactly one level. On Windows, `/Courses` is mounted from the user-data folder (`%APPDATA%\ITGmania\Courses`, `ArchHooks::MountUserFilesystems`), from the install folder when `Portable.ini` is present (`MountInitialFilesystems`), and from any `AdditionalCourseFoldersReadOnly`/`Writable` preferences (`StepMania.cpp`). The cache the Librarian already reads lives at `<user-data>/Cache/Songs`, so the user-data Courses folder is the cache path's grandparent plus `Courses` whenever the cache path has the standard shape.

## 3. The Decision: where the courses folder comes from, and what the dialog may do to files

**Folder source.** Recommendation: an explicit `courses_dir` setting wins; empty means derive, in this order — (1) `<cache grandparent>/Courses` when `cache_dir` ends in `Cache/Songs` and that folder exists, (2) `<install_root>/Courses` when an install root is known by provenance and that folder exists, (3) no folder, and the dialog says so and points at Data paths. The user-data folder comes first because that is where the game mounts the writable `/Courses` on a normal Windows install and where the user's own courses accumulate; the install folder holds bundled courses and may not be writable. Deriving from the Install Songs folder's parent instead was considered and rejected: Proposal 0026 established that a bare Songs folder does not identify an install root, so its parent may be an arbitrary folder that happens to contain a `Songs` directory, and deriving a delete-capable root from it would aim destructive operations at a guess. An always-explicit setting (no derivation) was also considered; it is simpler, but the common case — cache already configured, courses in the standard place — would still demand a manual step for a folder the app can already locate, which is the same reasoning that made Install Songs discoverable in Proposal 0025.

**Delete.** Recommendation: permanent deletion behind a confirmation naming the file and its full path. A recycle-bin delete needs either a new dependency or ctypes shell calls, and a home-grown trash folder invents a location the game does not know about and the user must be taught to empty; a `.crs` file is small, text, and usually reproducible, and the confirmation is the safeguard. This is the owner call most worth making explicitly, so it is Q1 in §7.

**List contents.** Recommendation: title, group, filename, and entry count, plus an honest status for files that cannot be read. No unresolved-entry counts (that makes opening the dialog depend on library state and costs a resolution pass per course) and no course type (not derivable from the parse alone, §2). Both can be added later without changing the component boundary.

**Rename scope.** Recommendation: filename only. The `#COURSE` title is edited in Course details, where the effect-warning machinery already lives; renaming the file must not rewrite its bytes.

## 4. Recommended Design in Detail

The one-sentence description of the new component: `CourseManagementDialog` lists the course files under one root folder and offers Open/Rename/Duplicate/Delete on the selected file, and everything it needs from the rest of the app — the root, the open course's path, and what to do on open and on rename — arrives through its constructor as callables it invokes at click time. It never reaches into the builder, the shell, or settings.

### 4.1 The setting and its derivation

- New settings key `courses_dir`, a string, default `""`. `_init_variables` seeds a `courses_var` from it; `_save_settings` writes it back alongside `install_songs_dir`, always present once saved (the `install_songs_dir` precedent). A settings file predating the key loads with `""` and derives.
- Data paths gains a fourth row, "Courses", bound to `courses_var`, with a Browse… folder picker whose `initialdir` is the currently resolved folder when one exists. Clearing the row returns to derivation. The window grows to fit four rows (560×340 canonical, to be confirmed against the real layout in implementation); it stays non-resizable and modal. Load never requires the Courses row, `paths_match_loaded` ignores it, and the first-run focus logic is unchanged — a missing courses folder is not a broken library.
- Derivation is a Tk-free function in the new module (§4.3): `resolve_courses_dir(setting, cache_dir, install_root)` returns `(path, source)` where source is `"setting"`, `"cache"`, `"install"`, or `None`. A non-empty setting is returned as-is even if it does not exist — an explicit choice that has gone missing is reported honestly, not silently replaced by a derived folder. The cache derivation requires the `Cache/Songs` tail (case-insensitive) so an arbitrary cache path does not manufacture a root two levels up; the install derivation requires a provenance-known root. Both derived candidates must exist to be returned.
- The shell owns the wiring: a `courses_dir_provider` callable computes `(path, source)` from `courses_var`, `cache_var`, and `find_install_songs_dir`'s root at call time, so editing Data paths takes effect without a reload. Nothing is cached at construction.

### 4.2 Constructor contracts

- `DataPathsDialog` gains one positional input, `courses_var`, after `install_songs_var`. Its docstring contract grows by one line: empty means "derive it".
- `CourseBuilder` gains two keyword-only optional callables, evaluated at click time like the Proposal 0035 inputs: `courses_dir_provider` (() -> (path, source)) and `open_data_paths` (() -> None). A missing provider disables the Manage courses… menu entry rather than removing it, so the menu layout never shifts; a missing `open_data_paths` hides the dialog's "Set folder…" affordance (§4.4).
- `CourseManagementDialog` (new file `itgmania_library/course_management_dialog.py`) takes: `parent` (the builder window), `button_factory`, `dpi_scale`, `courses_dir_provider`, `open_course` ((path) -> None), `current_path` (() -> str | None), `on_renamed` ((old, new) -> None), and optionally `open_data_paths`. The builder constructs it lazily on first use, supplying its own methods as the callbacks; the dialog holds no builder reference.

### 4.3 Scanning and file operations (Tk-free)

New module `itgmania_library/library_course_management.py`, no Tkinter, unit-tested with temporary directories:

- `CourseFile` record: `path`, `group` ("" for root), `filename`, `title`, `entry_count`, `status` (`"ok"`, `"unreadable"`, `"not-a-course"`, `"not-utf8"`). Title falls back to the filename stem when the parsed title is blank; a malformed file keeps its filename as title and entry count `None`, displayed as "—". Management must be able to rename or delete a broken course, so nothing is hidden for failing to parse.
- `scan_courses(root)` lists `*.crs` (extension case-insensitive) in the root and in each immediate subdirectory, mirroring the engine's root-plus-one-level rule; deeper files are not listed. Each file is read and parsed for title and entry count. Sorting is group, then title, then filename, all casefolded, with the root group first. A missing or non-directory root returns an empty list and a reason the dialog can show; an unreadable group folder is skipped with the rest still listed, and the dialog notes it.
- `rename_course(path, new_stem)` validates the stem against Windows filename rules (no `<>:"/\|?*` or control characters, no trailing dot or space, not a reserved device name — CON, PRN, AUX, NUL, COM1–9, LPT1–9 — and not empty), preserves the existing extension exactly as spelled, refuses if the target already exists (a case-only rename of the same file is allowed), and re-checks that the source still exists immediately before renaming. It returns the new path or raises a `CourseManagementError` with a user-readable message.
- `duplicate_course(path)` copies the exact bytes to the first non-colliding `name (copy).crs`, `name (copy 2).crs`, … in the same folder, creating the target exclusively so a race cannot overwrite. Banner/background assets are not copied; relative paths in the copy still resolve because it stays in the same folder.
- `delete_course(path)` unlinks the file after re-checking existence. No recursion, ever: the target must be a regular file.
- Safety bounds for all three operations: the target must be one of the scanned `.crs` files under the root or an immediate group folder; a symlinked file, or a file under a symlinked group folder, is listed and openable but refused for rename/duplicate/delete, so the dialog cannot be aimed outside the root through a link. The root itself may be a symlink when the user set it explicitly — that is their choice of root, and operations stay within it.

### 4.4 The dialog

- Opened from Course ▾ → Manage courses…, modal over the builder window, following the Course details modal precedent. Columns: Title, Group, File, Entries. A header line names the resolved folder and its source ("Courses folder: … (from your Cache / Songs path)"), or, when no folder resolved, explains that none was found and offers "Set folder…" (Data paths) when that callback exists. A Refresh button re-scans; there is no filesystem watching.
- Buttons: Open, Rename…, Duplicate, Delete…, Refresh, Close. Rename prompts for the new filename stem in a small entry dialog pre-filled with the current stem. Delete confirms with the filename and full path and the word "permanently". Every operation re-scans afterwards and keeps the selection on the affected file where it still exists.
- Open closes the management dialog first, then hands the path to the builder's existing open-and-edit path — including its parse-then-confirm-discard order, so a cancelled discard leaves the queue untouched and the user reopens Manage courses if they still want it. To make that possible, `open_course` is split into the picker step and a shared `_open_course_path(path)`; the menu's Open… behaviour is unchanged.
- Open-course coherence: if the selected file is the course currently open in the builder (compared by normalized absolute path, the `_same_file` precedent), Rename proceeds and reports through `on_renamed`, and the builder updates `_current_path` and its heading — baselines, bytes, and dirty state are untouched, because the file's contents did not change. Delete of the open course is refused with an explanation ("close it first" — New course detaches); detaching silently under a confirmation was considered and rejected as the surprising option. Duplicate of the open course is harmless and changes nothing in the builder.
- External changes are handled by Refresh plus the re-checks in §4.3; an operation on a file that vanished since the scan reports that and re-scans rather than failing obscurely.

### 4.5 Picker starting folders

The resolved courses folder, when it exists, becomes the `initialdir` for Open…, Append to .CRS…, and Save new when no course is open. Save as with a course open still starts in the open file's folder (the PR #392 rule wins). When no folder resolves, the pickers behave exactly as today.

### 4.6 Staging

Two implementation PRs, so the destructive operations land separately from the folder plumbing:

1. **Stage 1:** `courses_dir` setting and derivation, Data paths row, scanning module, Manage courses dialog with list/Open/Refresh, picker starting folders. No file is renamed, copied, or deleted in this stage.
2. **Stage 2:** Rename/Duplicate/Delete with their validations, confirmations, and open-course coherence.

Each stage updates changelog, user guide, architecture, and the roadmap line; stage 2's panel includes Codex for the Windows/Tk behaviour, as does stage 1's dialog layout.

## 5. What Does Not Change

- Queue persistence: still the next theme-4 step, untouched. Closing the builder still discards the queue exactly as today.
- Playlist creation: theme 5 library writing, not this. The dialog manages `.crs` files only.
- `AdditionalCourseFoldersReadOnly`/`Writable` mounts and profile `EditCourses` are not scanned; multiple mounted roots are a named bound, and the explicit setting is the escape hatch for a user whose courses live in an additional folder. Parsing those preferences is engine-fidelity work with its own mount-order and read-only/writable complications.
- No folder creation, rename, delete, or moving files between groups; no recursive operations; no filesystem watching.
- Course file bytes are never rewritten by management: rename changes the name, duplicate copies bytes exactly, delete removes the file. Title editing stays in Course details.
- The open/save baselines, effect warning, dirty and external-change checks, and append behaviour are unchanged except for the picker starting folders in §4.5.
- Load requirements, snapshot/manifest formats, and every other settings key are unchanged. No new dependency.

## 6. Test Plan (for the implementation PRs)

Stage 1:

- Derivation table tests: explicit setting wins and is returned even when missing; cache derivation with the standard tail, refused without it; install derivation only with a provenance root; user-data folder preferred over install when both exist; nothing found returns `(None, None)`.
- Scan tests on temporary trees: root and one group level listed, deeper files excluded, extension case-insensitivity, sorting, blank-title fallback, malformed/non-UTF-8/unreadable files listed with status, missing root, unreadable group folder skipped with the rest listed.
- Settings round-trip: `courses_dir` seeded, saved, and absent-key loads as `""`; Data paths row edits the shared variable and Browse stores the pick; Load still succeeds with the row empty or pointing nowhere.
- Dialog tests: header line for each source, no-folder state with and without the Data paths callback, Open handing the path to the callback and closing first, Refresh picking up a file added after open, picker `initialdir` rules including the Save-as-open-folder precedence. Never post a native menu in a test (the PR #398 rule); invoke menu entries instead.
- Wiring guard: builder without the new callables shows Manage courses… disabled and the pickers unchanged.

Stage 2:

- Rename validation table: each forbidden character, trailing dot/space, reserved names, empty stem, extension preservation, collision refusal, case-only rename allowed, vanished source.
- Duplicate naming sequence and exclusive creation; bytes identical; same-folder placement.
- Delete: confirmation declined writes nothing, confirmed removes exactly the selected file, open course refused, symlinked file/group refused for all three operations while remaining listed and openable.
- Open-course coherence: renaming the open course updates `_current_path` and the next Save writes to the new name under the external-change check; dirty state and baselines unchanged across the rename; duplicate/delete of other files leave the open document untouched.
- Mutation checks in fresh subprocesses with `__pycache__` cleared, naming the failing test for each: derivation preferring install over user-data, scan recursing past one level, rename dropping the extension, delete skipping the open-course refusal, duplicate overwriting a collision.
- Full suite green in both stages; `windows-ui` CI runs the builder tests. Windows checks for the owner, only where genuinely warranted: the four-row Data paths layout at 100% and the Manage courses dialog at the builder's minimum size — the layout facts Linux cannot settle.

## 7. Open Questions for Reviewers

- **Q1.** Permanent delete behind a named confirmation (recommendation), or recycle bin / soft-delete despite the dependency and invented-location costs?
- **Q2.** Derivation order user-data (from cache path) before install root (recommendation), or install first, or explicit-setting-only?
- **Q3.** Omitting course type and unresolved counts from the list (recommendation, §2/§3), or is a type column worth resolving every listed course against the library on open?
- **Q4.** Two stages with destructive operations second (recommendation), or one implementation PR?

---

*Written by Muse Spark. The scope this draft follows was prepared and audited against main `9dcf709` and the ITGmania v1.3.0 engine source before filing; the audit corrected the folder derivation from the Install Songs sibling to the user-data folder the game actually mounts writable.*
