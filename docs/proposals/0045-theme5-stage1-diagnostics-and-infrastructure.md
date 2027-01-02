# Implementation Proposal: Theme 5 stage 1 — read-only diagnostics and the library-writing infrastructure

| | |
|---|---|
| **Status** | Proposed — for review |
| **Author** | Muse (Muse Spark 1.3) |
| **Date** | 2027-01-01 |
| **Base** | main `a021f30` (PR #437 merged — Proposal 0043 stage 2, closing #411; Proposal 0044 accepted 2026-12-31 and merged via PR #435) |
| **Related** | Proposal 0044 (the accepted theme 5 safety architecture this stage implements against, especially §§4.1–4.9, 6, 7); Proposal 0042 (settings-record carry-through precedent); Proposal 0040 (Recycle Bin sink); Proposal 0034 (playlist records and matching); Proposal 0033 (Packages archive listings); issue #348 (ZIP-pack mount modelling, incomplete — this proposal states its ZIP rule and does not close it); issues #433, #436, #438 (open, untouched by this proposal) |

In plain language: this is the first stage of theme 5, and it still
writes nothing to the song library. It adds a **Library diagnostics**
report the owner can run at any time — cache files whose songs are
gone, song folders with no chart file, duplicated songs, and
favorites, playlist, and course entries that name songs which are not
there — each row showing the evidence for its verdict, and the whole
report exportable as a text file. Alongside it, because Proposal 0044
requires the safety machinery to land before any feature can write, it
builds that machinery and leaves it switched off: the Library writing
settings dialog with its master switch and risk-class gates, the
write-layer module that later stages must go through, the backup
store, and the audit log. Nothing in this stage can delete a cache
file; that remains stage 3's decision, taken later with this report's
false-positive rate known. The one real decision is how the scan
classifies what it finds — above all, when it must refuse to call a
cache file an orphan — because stage 3 will one day act on exactly
those rows.

## 1. Background and Goal

Proposal 0044 settled theme 5's safety architecture and staged the
features in ascending irreversibility. Its stage 1 (§4.7) is read-only
diagnostics — orphan cache files, ghosts, duplicate songs, broken
references, each as report rows with evidence — with the
infrastructure landing in the same stage even though diagnostics need
no gate: toggle record and UI, write-layer module, plan types, backup
store, audit log, and the settings-lock primitive, with their platform
details pinned here (§§4.1, 4.5). Stage 1 was expressly given a short
proposal of its own because its classification states need decisions:
unreadable cache, missing `#SONGFILENAME`, the collision pair sharing
one cache file, case-variant paths, what "duplicate" means, and the
broken-reference matching rules. This is that proposal. It also pins
what 0044 left to stage 1 by name: the settings lock's platform
implementation and bounded-wait value (§4.1), the identifier suffix
length (§4.5), the fresh-gate reader mechanism (§4.9 input 2), the
off-Windows recycle adapter's accepted outcome evidence (§4.5), the
exit-during-apply choice (§4.3), and a disposition for every §4.8
bound — settled here, or deferred with its owning stage named. Q1–Q4
of 0044 §7 stand as recommendations; §4.10 dispositions each for this
stage.

The modularity question, stated up front: this creates two new
component boundaries and moves none. The write layer 0044 §4.9
describes becomes a module, `library_writing.py`, constructed with
exactly the eight enumerated inputs and no others; this proposal adds
no ninth input and proposes no amendment to that contract. The
diagnostics scan becomes a second Tk-free module,
`library_diagnostics.py`, which owns classification and nothing else:
it reads the mount model, the cache folder, and the reference files,
and returns report rows; the dialog that shows them and the shell that
supplies the configured paths stay outside it. Two dialog modules sit
above those. The settings store gains the §4.1 lock around its
read-modify-write, which changes its save contract in one named way
(§4.3 below) and no key's meaning.

Done means: a user who never enables library writing can run the scan,
read why every row says what it says, and export the report; the scan
refuses to classify rather than guess when a configured root is
missing or a ZIP archive cannot be read; the toggle, gates, backup
store, and audit log exist, default off, exercised by tests against
synthetic plans in temporary directories; and stage 2 can be proposed
against working infrastructure instead of paper. Cache removal is not
authorized by this stage, and no user-facing entry point in it builds
a plan.

## 2. Current State (measured on main `a021f30`)

The code citations below were read on the stage 2 checkout at
`d206eba` (base `bcea5cf`); PR #437 touched no proposal documents and
none of the modules cited for their current shape except course
classification, where the merged stage 2 behaviour is what
`resolve_course_entries` now implements. Where a claim rests on the
older base it says so.

**Settings.** [CODE] `LibraryApp._save_settings` in
`library_librarian.py` rebuilds the settings dict from known keys on
every save, so a new key must be emitted by the shell on every save or
an unrelated save drops it; Proposal 0042's `course_queue` is the
carry-through precedent, including verbatim preservation of a record
this version does not understand, and its report seam
(`_report_course_queue`) is transactional — on save failure the
previous value is restored. [CODE] `SettingsStore` in
`library_stores.py` owns `settings.json`: `load()` returns `{}` both
for a missing file and for a read or decode error, distinguished only
by `last_read_error`; `save()` skips the write when the new dict
equals its baseline (Python equality, so `false` equals `0`), and
otherwise writes through `write_file_atomically` — a pid/thread-unique
temp file beside the target, then `os.replace`, with no fsync. There
is no cross-process lock anywhere; two instances sharing a config
directory race on the whole file today. The config directory is
`settings_path.parent` (`%APPDATA%\ITGmania Librarian` on Windows),
already holding `settings.json`, `library_cache.json`, and
`library_cache_manifest.json`, with whole-directory rename migration
from the old app name. The File menu (`_build_menubar`) holds Load /
refresh, Sync scores, Export CSV, Data paths, and Exit; there is no
general settings dialog. [CODE] `_close_app` is the single exit path:
course-builder discard prompt, Data paths dismissal, geometry saves,
loader cancel, root destroy — in that order.

**The cache reader.** [CODE] The loader's worker
(`LibraryLoader._load_worker` in `library_loader.py`) walks the flat
`Cache/Songs` folder with one `os.scandir`, skipping the game's
write-temp names (`new.<name>.new`) and non-files, and the manifest
(Proposal 0018, format 2) records each file's name, mtime, size,
`song_dir`, row count, and damaged / no-music flags so a warm refresh
re-parses only changed files. [CODE] `parse_cache_file_detailed` in
`library_sources.py` decodes UTF-8-SIG with replacement (invalid UTF-8
is healthy legacy bytes, not damage, issue #402), judges structural
damage by `_cache_text_is_damaged` (empty, no complete tag, or an
unterminated final tag), reads song-level tags from the text before
the first `#NOTEDATA` through `tag_map` in `library_format.py`, and
derives the row's Course path from `#SONGFILENAME` via `split_path`,
which strips through the first `Songs`/`AdditionalSongs` component
wherever it occurs and drops the filename. A file with no
`#SONGFILENAME` produces rows whose Course path is `""`; an explicit
song-level `#HASMUSIC` reading as zero (the game's `StringToInt`
rules, `_has_music_value`) omits the song entirely, because the game
writes the cache before rejecting it (issue #401). Snapshot schema is
9. Nothing today enumerates the song roots themselves: the app reads
the cache and infers the library from it, so a song folder with no
cache file, and a cache file with no song folder, are both invisible
as such.

**The mount model as it stands.** [CODE] `song_roots`,
`root_mount_dirs`, and `packages_dirs` in `library_media.py` derive
the ordered roots from `Preferences.ini` (with the install
`Static.ini` override, Proposal 0026) and the cache directory, fresh
on every call: additional song folders, then additional-folder
`Songs`, then the user-data `Songs`, then the install `Songs` last,
highest priority first, de-duplicated by path equality. The functions
return bare paths — which entries the user configured in
`Preferences.ini` and which are derived defaults is not recorded, and
a missing root is returned like any other; walking them is the
caller's work. [CODE] Proposal 0033's `library_archives.py` lists
Packages ZIP contents without extracting: `find_package_archives`
overlays the virtual `Packages/` tree in mount order, and
`PackageArchives.listing(dir_parts)` answers the names at a virtual
directory, case-insensitively, with discovery and index reads lazy and
failures cached as absence for the instance's lifetime. A pack
installed as a ZIP still groups under "Series unknown" (issue #348):
archive contents feed exactly one banner lookup today, and no song
inside an archive is enumerated as a song anywhere.

**Favorites, playlists, courses — the reference readers.** [CODE]
Favorites are read by `LibraryLoader._read_favorites`: lines stripped,
blank lines and `---` headers skipped, into a set — order, sections,
and duplicates are discarded, and a missing, unreadable, or badly
encoded file reads as empty. Matching is `apply_favorite_flags` in
`library_sources.py`: the row's Course path casefolded against the
set, no separator normalization, so a `Pack\Song` line matches
nothing. [CODE] Playlists are read by `_read_playlists` into ordered
`PlaylistRecord`s via `parse_playlist_text` (Proposal 0034): section,
song, and wildcard kinds, raw line preserved, a song's derived key
backslash-normalized, empty parts dropped, casefolded, surrounding
spaces kept so such a line matches nothing; a wildcard is exactly
`<pack>/*` with the pack name exact-case, and membership
(`LibraryFilter.playlist_membership` in `library_filter.py`) compares
explicit entries casefolded and wildcards exact-case. An unreadable
playlist file maps to `None`, never to empty. Both files live beside
the configured `Stats.xml`; the machine theme's `Other/Playlists/` is
not read. [CODE] Courses: `resolve_courses_dir` and `scan_courses` in
`library_course_management.py` resolve the one selected courses
folder (explicit setting, else user-data, else install) and list
`*.crs` at its root plus one group level, each file carrying a status
of ok, unreadable, not-a-course, or not-utf8. Entry classification is
`resolve_course_entries` in `library_course.py`: path separators
normalized and compared casefolded, difficulty through the alias
table, `*`, trailing-`*` selectors, and exact-case
`BEST`/`WORST`/`GRADEBEST`/`GRADEWORST` prefixes as random picks,
`#SONGSELECT` as criteria or invalid-criteria, a leading-`#` or
exactly-empty selector as invalid-entry, and otherwise resolved,
ambiguous, or unresolved against chart rows. That classification is
chart-level — it needs the loaded rows — and it lives inside the
builder's open-and-edit flow, not behind a reusable selector-kind
function.

**The recycle sink.** [CODE] `library_recycle_bin.py` is the Proposal
0040 Windows sink: `recycle_delete` returns a `RecycleResult` whose
outcome `classify_outcome` decides from evidence — `recycled`,
`refused`, `permanently-deleted`, `no-confirmed-result`, `failed` —
raising `RecycleUnavailable` only when pywin32 cannot load, with
`unavailable_reason()` as the preflight query. [CODE] Off Windows,
`delete_course` in `library_course_management.py` calls the top-level
`send2trash` function and counts a normal return as recycled without
checking the target went; `trash_unavailable_reason()` beside it is
the availability seam 0044 §4.9 input 4 already names. The sink's
contract is one validated regular file; `_validated_target` in the
same module is the confinement template — realpath containment
revalidated immediately before mutation, listed paths keeping their
configured spelling, and a group folder reached through a junction
refused because `is_symlink` does not report junctions, so containment
is decided by comparing realpaths, not by link tests alone.

**Layers and guards.** [CODE] `tests/test_layer_enforcement.py` pins
every module's layer and the exact set of Tk-importing modules; a
module may import only strictly lower layers. `library_course.py` and
`library_recycle_bin.py` sit at layer 0, `library_archives.py` and
`library_course_management.py` at 1, `library_sources.py`,
`library_media.py`, and `library_filter.py` at 2, `library_loader.py`
and `library_stores.py` at 3, the shell at 5. `tests/test_theme.py`
holds the window-source list every new dialog must join. The owner's
library scale, for pricing the scan: 7,499 cache files and 42,375
rows measured 2026-11-22 (`docs/ROADMAP.md`), a warm Load about 40 s
of which parsing is 26–29 s, and a manifest-warm refresh about 1 s in
the worker. Engine claims in this proposal rest on Proposal 0044's
terrain (§2.2) and the scouting reports committed with it, on the
ITGmania v1.3.0 basis (`8a3bf8884a`); they are cited, not re-derived.

## 3. The Decision: classify conservatively, build the machinery, arm nothing

**The scan's verdicts are graded by what stage 3 may one day do with
them.** In plain language: a row that could lead to a deletion must be
certain, and every uncertainty gets its own named row instead of being
folded into "orphan". Concretely (§4.6): an orphan verdict requires a
readable, undamaged cache file whose `#SONGFILENAME` names a
well-formed `Pack/Song` that is absent from every filesystem root
*and* from every readable Packages archive, with every configured root
present, every root listable, the INI files read, no second cache
file claiming the identity, and no present song sharing its mangled
cache filename. Anything short of that — unreadable, damaged, missing
or unrecognized identity, a missing or unlistable root, an unreadable
INI or archive, a folder that exists but cannot be listed — is a
different row that stage 3 may not seed from. The rejected alternative, a binary orphan/not-orphan
scan with warnings in prose, is how a missing mount becomes a mass
deletion; 0044 §2.2 already established that orphan detection, not
deletion, is the dangerous part, and this proposal spends its
complexity there.

**Duplicates are structural, never musical.** A duplicate row means
the same virtual path claimed twice — the same `Pack/Song` folder in
two roots, two cache files claiming one song, folders differing only
in capitals — not two packs containing a song of the same title, which
is ordinary in a real library and would flood the report with false
positives. Title-based duplicate detection is rejected outright; if a
later theme wants "same song, different pack" as a browsing aid, it is
theme 6's signal to design, not a diagnostic verdict.

**Broken references are judged by each file's own matching rule.**
Favorites by the app's and game's case-insensitive whole-line match,
playlists by Proposal 0034's normalized key and exact-case wildcard,
course entries by the builder's selector classification at song
level. One shared matcher would misreport in both directions: a
backslash favorite is broken in the app and must say so, while a
backslash playlist entry resolves and must not be flagged. Random
picks and `#SONGSELECT` criteria are exempt — they name no fixed song
— and malformed entries are reported as malformed, not as broken
references, because the fix the user needs differs.

**The infrastructure lands whole, in its own implementation PR,
before the diagnostics PR.** The alternative — one stage 1 PR carrying
settings lock, write layer, toggle dialog, scan, and report dialog —
is a single review surface larger than any the panel has taken, and
the settings lock touches every save the app makes, which deserves
isolation: if it regresses, it regresses alone. Splitting the other
way, diagnostics first, is defensible — it is the user-visible half
and needs no gate — but the scan's mount-model provider is also the
write layer's input 5, and building the provider twice, once for each
half, invites the drift `library_media.py`'s shared derivation exists
to prevent. Recommendation: PR 1, infrastructure (toggle record and
dialog, settings lock, write layer with plan types, backup store,
audit log, recycle adapter, exit pin), tested against synthetic plans;
PR 2, diagnostics (mount enumeration, classification, report dialog,
export). Both are stateful work for panel purposes — Claude and
ChatGPT-6, with one static test-adequacy lane — and each triggers
Greptile automatically as a non-draft PR. No plan-building entry point
ships in either: the first apply remains stage 2's, as 0044 §4.7
states, and the prune, reconcile, and acknowledgement *actions* that
operate on a backup store no stage has filled yet are pinned here but
built with stage 2, §4.5 below naming the one exception (acknowledging
a dangling intent, which must exist wherever the surfacing does).

**No new dependency.** The settings lock is `msvcrt` on Windows and
`fcntl` elsewhere, both standard library; the Python-only option is
the recommendation, not the fallback. A `filelock`-style package was
considered and rejected: it would add a Windows install requirement to
save roughly forty lines whose semantics — owner-counted in-process,
bounded wait, released by the OS on death — this proposal must pin
exactly anyway, and a package's defaults would still need auditing
against 0044 §4.1. Everything else here is standard library.

## 4. Recommended Design in Detail

### 4.1 Modules and boundaries

In plain language: four new modules, each with one job, and the
existing modules change only where this proposal names the change.

- `library_writing.py` (layer 1, Tk-free) — the write layer of 0044
  §4.9: the toggle-record decoder, the settings-lock primitive, plan
  and sub-operation types, the §4.2 class/confinement table as code,
  gate checking, revalidation, apply, the backup store, and the audit
  log. It imports only the standard library and layer-0 modules
  (`library_constants`, `library_recycle_bin` for the outcome
  vocabulary's shape). It must not import the settings store, the
  loader, or any feature module, and it learns no domain rules: what
  an orphan is and how a playlist serializes stay with their stages.
  The one-sentence description a standalone reader needs first is
  0044 §4.9's: *given a plan and the constructor inputs below, it
  decides whether the plan may apply, shows what it will do, refuses
  whole if any precondition fails before the first mutation, and
  otherwise applies operations and their sub-operations in order,
  stopping and reporting exactly where it stopped if one fails.*
- `library_diagnostics.py` (layer 3, Tk-free) — the scan: mount
  enumeration, cache-identity reading through the new
  `library_sources` helper (§4.6), classification, and the report
  value. It imports `library_sources`, `library_media`,
  `library_archives`, `library_course`, and
  `library_course_management`, all strictly below layer 3. It writes
  nothing, anywhere; its only outputs are the report value and
  progress callbacks.
- `library_writing_dialog.py` (layer 3) — the Library writing dialog:
  toggle switches, first-enable explanation, backup/audit status,
  dangling-intent surfacing, audit export. It receives callbacks from
  the shell for committing a toggle change and never writes settings
  itself.
- `diagnostics_dialog.py` (layer 4) — the Library diagnostics dialog:
  run/cancel, progress, grouped rows with evidence, export. It
  receives the configured paths and a scan callable from the shell.

Both dialogs join the Tk-module set in
`tests/test_layer_enforcement.py`, all four modules join its `LAYERS`
table, both dialogs join `WINDOW_SOURCES` in `tests/test_theme.py`,
and the layer diagram in `docs/ARCHITECTURE.md` gains the four boxes
in the PR that adds each. The shell (`library_librarian.py`) wires
everything: File-menu entries, the confirm-and-apply service's
construction, the fresh-gate reader, the mount-model provider, and
the exit pin. Feature stages build plans and hand them to that
service; no stage writes to the library except through it.

### 4.2 The toggle record and its dialog

The record is 0044 §4.1's, unchanged: one settings key,
`library_writing`, version 1, `enabled`, `gate_generation`,
`first_enable_explained`, and the five class switches, absent until
first touched, absence meaning all-closed. The decoder in
`library_writing.py` implements §4.1's pinned degenerate forms exactly
— version judged first, a non-bool integer version above 1 preserved
verbatim as a future record with gates closed, every other malformed
shape reported and resettable, unknown top-level and class keys
preserved on rewrite, a known class the record omits reading closed —
and returns one of three states beside the record: usable, future, or
malformed, so the dialog and the gate checker read the same verdict.
The shell holds the record verbatim from load and emits it on every
save once held, following the `course_queue` carry-through; §4.3's
merge rule is what makes that safe against a second instance.

The dialog is **File → Library writing…**, below Data paths, a
dedicated dialog as 0044 §4.1 requires — Data paths' Cancel semantics
are not inherited, because there is no Cancel: every switch commits
transactionally the moment it is flipped, a failed save flips it back
and says why in the dialog, and Close simply closes. Layout, top to
bottom: the master switch first, with one plain sentence under it —
library writing is off, and the app will not write to the song
library, profile, or cache while it is off, course files excepted as
today; then "Enable all" as a button above the class list, live while
the master is off; then the five class switches, each with a plain
description of what it arms and, until its stage lands, the words "no
feature uses this yet" — configuring a class before its feature
exists is the kill-switch design working as intended, and enable-all
setting a not-yet-used class is exactly why it is an action and not a
standing state (0044 §3). A class added by a later stage arrives
disabled. The first off-to-on transition of a record whose
`first_enable_explained` is false shows the explanation panel in the
dialog — what enabling means, that each class can be left off, that
every write is previewed and recorded — with Enable and Not now
buttons; only Enable commits, writing `enabled: true` and
`first_enable_explained: true` in the same save, so no later re-enable
re-shows it and a configured-but-never-enabled record still shows it
on its first enable. Below the switches, the backup and audit section
(§4.5): backup count and total size, audit log size, recent activity,
Export audit log, and any dangling intent or stale apply lock, named
with its holder. A future or malformed record replaces the switches
with a banner saying this version cannot read the saved setting, every
gate is closed, and an explicit Reset button — the only overwrite
path, confirmed, forced past the equality dedup, and verified by
re-read before success is reported (§4.3).

### 4.3 The settings lock and transactional saves

In plain language: two copies of the app sharing one settings file can
no longer silently undo each other's safety switch, and a save that
cannot be made safely fails loudly instead of erasing the file.

The lock is an OS advisory lock on `settings.lock` in the config
directory, held only for the read-modify-write of `settings.json` and
never for an apply, exactly as 0044 §4.1 pins. Platform
implementation, pinned here: on Windows, `msvcrt.locking` with
`LK_NBLCK` on byte 0 of the opened lock file, retried; elsewhere,
`fcntl.flock` with `LOCK_EX | LOCK_NB`, retried. The bounded wait is
**5 seconds**, polling every 25 ms: a settings save is a small JSON
write, so five seconds covers a slow disk or an antivirus scan many
times over, while a genuinely stuck holder fails the save with the
gate state unchanged and the failure reported, rather than hanging
the UI. The lock is owner-counted in-process — a registry keyed by
the lock file's realpath, holding a re-entrant thread lock and a depth
count — so nested saves in one instance cannot deadlock against
themselves, a second thread in the same instance waits within the
same bound, and the OS lock is taken at depth 0→1 and released at
1→0. Because the OS releases it if the holder dies, it cannot go
stale. The lock file itself is created if absent — its parent directory
created first, as the atomic writer already does, so a first-run save
before the config directory exists still locks — and never deleted;
its contents are meaningless and it is not a settings key.

`SettingsStore.save` changes in one named way. Every save now runs
inside the lock and, inside that one hold: re-reads `settings.json`
from disk; if the file exists but cannot be read or decoded, refuses
the save — raising, file untouched — for unrelated saves, toggle
changes, and the reset alike, since merging an empty dict over an
unreadable file would erase a record this version must preserve
(0044 §4.1, and [CODE] `load()` returning `{}` for both cases is why
the check must be explicit). Absence is confirmed absence only: a
missing file merges as no record. For an unrelated save, the on-disk
`library_writing` record — or its absence — overrides whatever the
shell's dict carries, so saving a filter in one window can never
re-enable writing another window turned off, and the shell's held
copy is refreshed from the merged result. Other keys merge by changed key, not whole dict: the store diffs the
caller's dict against its own baseline, applies only keys whose value
changed (and keys the caller newly presents) onto the re-read disk
dict, and leaves every unchanged key at its on-disk value, so a
window with no local edits writes nothing and cannot overwrite
another window's newer path or filter with its stale copy — comparing
the caller against disk instead would turn that no-op into exactly
that overwrite. A key present in the baseline and absent from the
caller's dict is a deletion only for keys the shell's rebuild is
known to drop deliberately; unknown keys on disk are preserved, as
the carry-through precedent requires. Two instances changing the
*same* key still race last-writer-wins; that narrower race is 0044
§4.8's named bound, not claimed away. The equality dedup compares the
merged dict against the re-read disk dict, not only the in-memory
baseline, and a `force` parameter bypasses it for the reset and for
any toggle save whose record differs from disk only in value types
Python equality conflates (`false`/`0`, `true`/`1`), with success
verified by a fresh re-read inside the same hold. The baseline is
updated from what was actually written, so the next save's dedup
stays honest. How the refusal surfaces for unrelated saves, which
0044 left to stage 1: the save raises, the shell's existing
"Could not save settings" status path reports it, and the app keeps
running on its in-memory state with the file preserved — the same
shape as a disk-full failure today, never a silent overwrite.

A toggle change is its own transaction, not a ride on the next
unrelated save. The dialog hands the shell the record it opened on
and the intended change; under the lock, the shell re-reads the disk
dict, compares its record with the opened one, and refuses —
reloading the dialog state and saying another window changed it — if
they differ. A committed change writes the disk dict with only
`library_writing` replaced, so it cannot clobber another instance's
filter pick either, increments `gate_generation` exactly once if
`enabled` or `classes` changed (enable-all is one save, one
increment; a no-op change writes nothing and increments nothing), and
is forced and re-read-verified as above. Turning the master off
writes `enabled: false` and leaves `classes` exactly as they were.
The toggle dialog never writes under the apply lock: a kill switch
that waits for the plan it is killing is not one (0044 §4.1).

The fresh-gate reader (0044 §4.9 input 2) is pinned to the
**settings-lock mechanism**, not an atomic snapshot: each call takes
the lock briefly, re-reads `settings.json`, decodes the record, and
returns it with its `gate_generation`. The atomic-snapshot alternative
is genuinely defensible — `os.replace` means an unlocked read always
sees a whole old or whole new file — and it is cheaper per operation.
It is rejected because the generation comparison is the kill switch,
and one mechanism for both committing and observing a gate change is
easier to reason about and to test than two: a read either happens
before a commit or after it, never interleaved with the merge. The
cost is bounded and small: one short lock hold per operation or due
plan-work sub-operation, against operations that move files. A reader
call that cannot acquire the lock within the bound, cannot read the
file, or decodes a future or malformed record returns gates-closed,
and the apply stops before its next operation, reported — fail
closed, never fail open on a snapshot. A missing settings file reads
as the absent record, all-closed at generation 0, so a plan requiring
any gate stops rather than proceeding on defaults.

### 4.4 The write layer: plans, gates, confinement, apply

The confirm-and-apply service is constructed with exactly 0044 §4.9's
eight inputs — config directory; fresh-gate reader; confirmation
seam; recycle sink and its availability query; mount-model provider;
clock; identifier generator; optional running-game detector, default
none — and no others. Stage 1 supplies the detector as none, so
confirmations state the closed-game requirement plainly (Q4, §4.10);
stage 2 filling input 8 changes no constructor. Refreshing loaded
state after an apply stays the shell's, returned outcome in hand, and
is not an input.

A plan is 0044 §4.3's pure value: operations of the five kinds
(create directory, create file exclusively, replace file with
expected current identity, recycle path, move path), app-state
sub-operations of the two kinds (manifest-entry removal as plan work,
backup disposition/cleanup as restorative accounting), targets in
configured spelling, counts and engine-visible consequences in user
terms, and preconditions. Each operation carries a *target kind* from
an enumerated vocabulary — playlist-file, favorites-file, cache-file,
song-root-file (with its file subtype where §4.2 distinguishes one:
simfile, audio, banner/other), backup-file, pack-directory,
song-directory, course-entry-file, stats-payload — and the write
layer, never the feature, maps the pair *(operation kind, target
kind)* to exactly one risk class, one confinement root, and one
target-shape allowlist, enforcing all three at plan build and again
at revalidation. The pair, not the shape alone, is the key, because
0044 §4.2's table is operation-dependent: creating or replacing a
playlist or favorites file is `profile_text` while recycling a
playlist file is `in_place`; creating a banner or Pack.ini is
`additive`, replacing or recycling one is `in_place`, and creating,
replacing, or recycling a simfile or audio file is `structural`
since it removes the song in effect; a stage 4 title or artist edit
is a simfile *replace* and must not demand move permissions, and
disabling `in_place` must block a playlist recycle. A pair with no
row in §4.2's table is invalid at build, never defaulted. A plan's required-class set
is the union of its operations' classes, plus the containing gate for
a sub-operation-only plan, exactly as §4.2 states; there is no
highest-class shortcut. Overlapping operations are invalid at build
with §4.4's one ordered exception (a create-directory parenting a
later create-file or move destination). Plans are built, shown,
confirmed, and applied or discarded in one sitting, never persisted;
a profile switch, path-setting change, or library reload while a
confirmation is open discards the plan, and a declined, refused, or
partially applied plan is never reusable.

Confirmation is the shell-owned seam: `service.confirm(plan)`, called
on the UI thread, hands the seam the plan's counts, targets,
sub-operations in their own terms, reference breakage, and
engine-visible consequence, told the running-game state input 8
establishes, and returns a single-use prepared token on confirmation
or nothing on decline; `service.apply(prepared)` is the worker-thread
half, and a prepared token whose confirmation context changed —
profile, paths, reload — is discarded by the shell, never applied. Stage 1
implements the generic confirmation dialog behind that seam — a
scrollable target list when there are many, friction by class as
0044 §4.4 pins, no "don't ask again" for `in_place` or `structural`
— with its wording decided by a pure view-model function so the
friction rules are testable without a window, even though no stage 1
entry point opens it. A disabled gate disables a feature's entry
points with a reason naming the setting; it never hides them and
never prompts to enable as a side effect of clicking.

Apply implements 0044 §4.3's pinned sequence whole, because stage 2
must inherit it rather than discover it: apply lock
(`library-writing-apply.lock` in the config directory, exclusive
create, PID, hostname, and start time inside; a second instance
refuses with the holder named; a crashed holder's lock is removed
only by the explicit dialog action of §4.2, after the dangling-intent
check), then revalidation of every precondition — gates, roots,
target identities, destination absence, classification facts the
mount-model provider supplies fresh, and every known refusal
including recycle-backend unavailability for any plan that takes
backups as well as any with recycle operations — then backups taken
and verified, then the audit intent appended and fsynced, then the
first mutation. Each operation and each due plan-work sub-operation
revalidates its target, destination, confinement, classification,
and fresh gate state immediately before it runs; a `gate_generation`
change since apply start latches the plan off at the next such
boundary, off-then-on included; restorative accounting is exempt from
the fresh-gate check and closes the books after a gate stop. The
outcome vocabulary is §4.3's closed set — complete, no-change,
partial, indeterminate, with the never-list-violation flag beside any
of them — decided over operations and plan-work sub-operations alone,
backup accounting reported beside the class in terms, never folded
into it. Apply runs off the UI thread: the shell confirms on the UI
thread, then runs `apply` on a worker with a progress callback passed
to the method (a method argument, not a ninth constructor input), so
the Library writing dialog can open and a toggle commit while a plan
applies; the dialog shows the running plan with its holder while it
does, and acknowledgement and lock-removal actions are disabled with
that reason while a holder is shown to be running. A lock left by a
crash — the unmatched-intent-plus-lock-file combination a crash after
the intent append leaves — must not deadlock its own recovery: the
dialog reads the holder's PID, hostname, and start time, and where
the hostname is this machine and no live process matches that PID
and start time, it offers one confirmed recovery action that
re-checks the lock file's contents are unchanged, removes the lock,
and then offers acknowledgement of the dangling intent, in that
order, so a crash between the two leaves the intent dangling without
a lock and acknowledgement simply offered again. Where the PID is
live, or the hostname is another machine and liveness cannot be
told, removal requires an explicit confirmation naming the holder
and the risk that a plan may still be applying; it is never silent
and never automatic. **Exit during apply refuses**: `_close_app` checks first,
before the course-builder prompt and before any geometry or settings
save, and if a plan is applying it names the plan and leaves the app
exactly as it was. The alternative 0044 allows — request a stop at
the next boundary and complete the exit after the outcome record —
is rejected for stage 1: it couples the exit path to the worker's
lifetime for a convenience the kill switch already provides (flip the
master off, the plan stops at its next operation, then exit), and a
refusal cannot abandon a partial write without a recorded outcome.
Stage 2, the first apply, may revisit it with a real plan in hand if
the refusal proves annoying; the pin it must not break is §4.3's —
no third outcome.

Confinement is 0044 §4.5's, enforced by the write layer: realpath
containment under the operation's root (the root itself may resolve
through a junction; its realpath is the boundary), a target that is
itself a link refused, and any link or reparse point in a component
below the root refused — decided by realpath comparison of each
component, following `_validated_target`, because [CODE] `is_symlink`
does not report Windows junctions. The time-of-check residual against
a hostile concurrent swap is §4.8's accepted bound, narrowed by
per-operation revalidation, not claimed away. File identity is
SHA-256 of current bytes. **Folder identity is deferred to stage 5**,
the first stage that builds a folder plan: §4.8 leaves the digest
construction (entry ordering, link and unreadable entries, hashing
cost on a large pack) to the stage that needs it, and pinning it now
would force a hashing-cost decision for packs that may hold gigabytes
of audio before any feature prices it. Stage 1's plan types carry the
identity kind, its revalidation implements file identity and
destination absence, and a plan carrying a folder-identity
precondition refuses whole at preflight as not yet supported — no
stage 1 or stage 2 plan can carry one, so the refusal is a guard
against a future stage assuming the digest exists, and stage 5's
proposal pins the construction and removes the guard. Nested links
inside a recycled folder are likewise stage 6's, the sink's contract
remaining one validated regular file until a stage generalizes it.

Identifiers are `<UTC timestamp>-<suffix>`, generated by a
`library_writing.py` helper the shell supplies as input 7 (tests
supply a fake): the timestamp as
`YYYYMMDDTHHMMSSZ` from the clock input, the suffix **16 lowercase
hex characters** from `secrets.token_hex(8)` — 64 bits, so audit,
backup, and acknowledgement identity collisions are negligible rather
than claimed impossible (0044 §4.5), and a backup-name collision still
refuses the plan outright. Eight hex characters (32 bits) was
considered and rejected: acknowledgement identity is referenced by
hand in a dialog, and a birthday collision across a lifetime of plans
is not negligible at 32 bits. A full UUID was rejected as filename
noise for no safety gain over 64 bits with the collision refusal
behind it.

### 4.5 Backup store, audit log, and the recycle adapter

In plain language: before any later stage replaces a file, the old
bytes are copied somewhere safe and the intention is written down
first, so a crash mid-write is always explainable afterwards. Stage 1
builds and tests that machinery; with no feature applying plans yet,
the store starts empty and stays empty until stage 2.

Layout, all under the config directory and derived from input 1, never
passed separately: `backups/manifest.json` with backup files beside
it as `<plan-id>-<index>.bak`, created exclusively;
`library-writing-audit.jsonl`; `library-writing-apply.lock`;
`settings.lock` (§4.3). Nothing is written under `Cache/` or anywhere
the game cleans, and no `.bak` sidecar ever appears in a song folder.
The manifest is 0044 §4.5's versioned document — `{"version": 1,
"entries": [...]}` — each entry holding plan identifier, original
path in configured spelling, realpath, backup file name, UTC ISO-8601
timestamp, SHA-256 of the backed-up bytes, SHA-256 of the replacement
bytes, original file mode, and disposition (`pending`, then
`applied`, `not-applied`, or `unresolved`). A malformed or
future-version manifest refuses every plan needing a backup and is
preserved untouched. Manifest updates happen only under the apply
lock, by atomic replacement with fsync, and a sub-operation is
confirmed by re-reading the manifest afterwards — intended state
present confirms it, prior state confirms it failed, anything else is
`unconfirmed` with disposition `unknown`, never guessed from the
replacement call alone. The disposition rules, the pending-entry
reading rules (unresolved, stale, or missing according to the plan's
audit state, an unreadable log never read as "no intent"), the
usable-only never-prune-most-recent rule with its two-backup fixture,
and the acknowledged-`unresolved` prune-preview naming are 0044
§4.5's, implemented as written; this proposal does not restate them
because restating is how two versions of a safety rule come to exist.

The audit log is §4.5's append-only JSON-lines file: intent before
the first mutation, outcome after, reconciliation and acknowledgement
records beside them, every append a single newline-terminated write
at end-of-file under the apply lock, fsynced, with the torn-final-line
check before appending and the pinned ambiguous-append protocol —
read back the tail under the same lock hold, a complete readable
record established by read-back authorizing restorative closure only,
a torn fragment terminated and the record re-appended once, anything
else a failed append that authorizes nothing. The sub-operation
result vocabulary is §4.5's closed set (`removed`, `retained`,
`failed`, `unconfirmed`, `not-attempted`), each outcome result
self-contained so the outcome record alone remains auditable with its
intent line torn. The refused-plan boundary is §4.5's: declined, or
refused before any backup and any sub-operation, writes no record;
once backups exist or a sub-operation is due, no cleanup happens
except under a complete readable intent naming it. Dangling intents
surface in the Library writing dialog and at the next apply's
confirmation, naming plan, targets, and sub-operation entries; while
the apply lock is held by a holder shown to be running, an unmatched
intent is shown as the running plan, holder named, with no
acknowledgement or lock removal offered, and a crashed holder's lock
recovers by §4.4's confirmed path instead of deadlocking.
The one backup-store *action* stage 1 builds is acknowledgement of a
dangling intent, because surfacing without a remedy would strand the
user; hash reconciliation and pruning are pinned by §4.5 and built
with stage 2's first applies, which is also when a backup can first
exist to reconcile or prune. The dialog meanwhile shows backup count
and total size (Q1) and audit size with recent activity and export
(Q2), §4.10; the export copies the log under the apply lock, refusing
with the holder named while a plan applies, so an exported file never
ends mid-record, and the recent-activity read tolerates and reports a
torn final line exactly as §4.5's reader does.

The recycle sink is input 4: a callable performing one validated
recycle and returning a `RecycleOutcome` — outcome word plus whether
the target is confirmed present, gone, or untellable — paired with
the availability query. On Windows the shell adapts
`library_recycle_bin.recycle_delete` and `unavailable_reason()`
unchanged; the outcome mapping into plan outcomes is 0044 §4.5's,
pinned per sink outcome. Off Windows, the adapter lives in
`library_course_management.py` beside `delete_course`, reusing its
guarded `send2trash` load, and its accepted evidence is pinned here
so stages 3 and 6 inherit it rather than re-deciding it for bulk and
folder recycles:

| Backend behaviour | Adapter outcome |
|---|---|
| Normal return, target confirmed gone | `recycled` |
| Normal return, target still present | `failed`, exists — never `recycled` on the return alone |
| Normal return, existence untellable | `failed`, existence unknown |
| Exception, target still present | `failed`, exists |
| Exception, target confirmed gone | `no-confirmed-result` |
| Exception, existence untellable | `failed`, existence unknown |
| Backend cannot load | `RecycleUnavailable` raised; the availability query reports the same reason |

Existence is told by `lstat`: `FileNotFoundError` is gone, any other
`OSError` is untellable, success is present — the sink's existing
`_file_exists` rule. Accepting a normal return plus confirmed-gone as
`recycled` is weaker evidence than the Windows sink's veto and
Recycle Bin item, and the proposal says so plainly: off Windows the
app trusts the backend's word that the trash, not permanent deletion,
received the file. That is the platform's ceiling with the available
backend, the app is Windows-first, and the alternative — refusing
every off-Windows recycle as unconfirmed — would disable course
Delete's shipped behaviour on those platforms for a purity the
evidence cannot reach either way. `delete_course` is refactored onto
the adapter, which changes one shipped behaviour for the better: a
normal return with the course file still present today reports
recycled; under the adapter it reports failure with the file named as
still there. Backend unavailability is a preflight precondition for
any plan that takes backups as well as any with recycle operations,
decided by the availability query before any backup is taken, because
restorative cleanup recycles its `.bak` files through the same sink.

### 4.6 The diagnostics scan: inputs, enumeration, cost

In plain language: the scan looks at the actual folders, not at what
the app last loaded, so its verdicts are about the library as it
stands when the button is pressed. It runs only when asked, it can be
cancelled, and it never slows down loading the library.

The shell hands the scan the effective paths exactly as a load
derives them — the configured cache directory or its first-existing
candidate fallback, `Stats.xml`, the install Songs directory and
install root from `find_install_songs_dir` over the saved setting
(the composition `_pack_data_roots` already performs), and the
courses-directory setting — with each path's provenance, so the
report header names what was actually scanned and an install Songs
directory the user set explicitly is told apart from one discovery
found. Provenance must carry the *saved setting itself*, not only
the discovered result: [CODE] `find_install_songs_dir` in
`library_media.py` accepts only an existing directory and falls back
to discovery when the saved path is missing, so passing its result
alone would let an unplugged drive holding the explicitly set Songs
folder vanish from the scan and its caches read as orphans. The scan
therefore receives the raw saved install-Songs setting beside the
discovered pair; a saved setting naming a Songs folder that does not
currently exist (or an exe whose sibling Songs folder does not) is a
configured missing root and refuses under §4.7, whatever discovery
found instead. The scan derives everything else fresh: song roots, root mounts, and Packages directories through
`library_media.py` (so a `Preferences.ini` edit since the last load
is honoured), the courses folder through `resolve_courses_dir`, the
profile directory as the `Stats.xml` parent. Two derivation changes
are needed. First, which roots the user configured and which are
derived defaults decides the missing-root refusal (§4.7), and
`song_roots` does not record it: `library_media.py` gains
`song_root_mounts`, returning each root with its source
(`additional-song-folders`, `additional-folders`, `user-data`,
`install`), whether it is explicitly configured, and — for an
`additional-folders` root — its parent mount, in the same priority
order from the same shared derivation; `song_roots` becomes a
wrapper returning the paths alone, so no existing consumer changes
and the two cannot drift. Second, whether the INI files the roots
come from could be read at all: [CODE] `_read_ini_options` in
`library_media.py` returns `{}` alike for a missing file and for a
read or decode failure, so a temporarily unreadable
`Preferences.ini` or install `Static.ini` would hide every root it
declares before the missing-root rule ever runs. The derivation
gains a read-status beside the options — absent, read, or
present-but-unreadable — and §4.7 refuses presence verdicts on the
third, naming the file. Where the install root is unknown by
provenance but an install Songs directory was found, the Packages
search additionally covers the `Packages` folder beside that Songs
directory as a candidate, named as a candidate in the inventory
rather than claimed as an install root, so a custom installation's
archives are not silently outside the ZIP rule; Revision 1 flags
this candidate rule for the panel, the alternative being to treat
an unknown install root as ZIP-contents-unknown outright.

Enumeration, in order, each step reporting progress and checking for
cancellation between items:

1. **Roots.** Each song root is tested present-and-listable. The
   refusal rules are §4.7's; the inventory itself is always reported.
2. **Present songs.** For each present root, pack folders are its
   immediate subdirectories and song folders theirs. A song folder's
   evidence is recorded: virtual path in the folder's real
   capitalization, physical path, root and priority, whether a
   simfile is present — a regular file directly inside with extension
   `.ssc`, `.sma`, `.sm`, or `.dwi`, case-insensitive, the four
   formats 0044 §2.2 names in priority order — and, for the ghost
   distinction, whether music is present (§4.7). Directory links are
   followed, since a junctioned pack is ordinary in a Windows
   library, with the link recorded as evidence and a descent-chain
   guard — a folder is skipped only when its realpath is already an
   ancestor on the current descent, the rule [CODE]
   `_walk_packages_dir` in `library_archives.py` already uses — so
   two pack junctions with different virtual names pointing at one
   directory are both enumerated under their own names, and the
   second alias's songs are never skipped into looking orphaned. A
   pack or song folder that cannot be listed is recorded unreadable,
   never treated as empty, and copies are kept as a list per
   casefolded virtual path with every spelling retained, never
   merged into one entry that hides a case-only twin. Files
   directly in a root or a pack are not songs and are counted, not
   rowed. Hidden folders are enumerated like any other; the app has
   no engine rule for hiding song folders to borrow, and inventing
   one could hide exactly the folder a cache file names.
3. **Packages archives.** `find_package_archives` over
   `packages_dirs` plus the candidate folder of the paragraph above,
   each surviving archive's index read; an archive whose index
   cannot be read is recorded by name, because it decides the ZIP
   rule (§4.7). The walk's failures are evidence too: [CODE]
   `_walk_packages_dir` in `library_archives.py` silently skips a
   failed `scandir`, a failed metadata read, and a failed resolve,
   including in nested folders, so the scan uses a
   failure-reporting form of the walk that returns every skip with
   its path — a nested archive the walk could not reach makes ZIP
   contents unknown, never absent. A Packages directory confirmed
   absent, by contrast, is searched-and-empty: [CODE] `packages_dirs`
   in `library_media.py` returns derived paths whether or not they
   exist, and an ordinary install without a Packages folder must
   not mark every absent song unknown. Archive contents are listed,
   never extracted.
4. **Cache files.** The flat cache folder, one `scandir`, the game's
   `new.*.new` write-temp names skipped exactly as the loader skips
   them, non-regular entries counted. Each file's identity is read by
   a new public helper in `library_sources.py`,
   `read_cache_identity(path)`, returning the `#SONGFILENAME`,
   `#TITLE`, and `#MUSIC` song-level tags, the explicit-`#HASMUSIC`
   verdict, the damaged flag, and any read error — the cache format's
   knowledge stays in the module that already owns it, reusing
   `tag_map`, `_cache_text_is_damaged`, and the `_has_music_value`
   rules rather than re-deriving them in the diagnostics module. The
   whole file is read and decoded as the loader decodes it
   (UTF-8-SIG, replacement), because `#HASMUSIC` can legitimately sit
   after a chart's `#STEPFILENAME` and a header-only read would miss
   it; chart blocks are not parsed. Identity is never derived from
   the cache filename, in either direction of the argument: the
   filename is displayed as evidence and used for nothing else.
5. **Reference files.** Favorites and playlists re-read fresh from
   the profile directory (§4.8), courses through `scan_courses` and
   `parse_course_document`.

Cost, priced against the owner's scale: enumeration lists each root,
pack, and song folder once; identity reading reads each cache file
once without the chart parse or score join that makes a full Load
take 26–29 s of parsing. The scan therefore costs a fraction of a
cold Load and nothing at all when not run — it is on demand only,
never at startup, never on Load or Sync, and it reads neither the
snapshot nor the manifest, whose reuse would trade exactly the
freshness the report exists for. It runs on a worker thread with a
progress bar (determinate through the cache phase, whose total the
listing establishes; counts and phase named through folder
enumeration, whose total is not known in advance) and a Cancel
button; cancellation discards the partial scan and says so, leaving
any previous completed report in place and marked with its time. A
scan while the game is running is allowed — reading is not writing —
with the report timestamped and a plain note that a running game may
be rewriting cache files underneath it; the write-temp skip is what
keeps a half-written cache out of the verdicts. The implementation PR
measures the scan on a synthetic library at the owner's file count
and reports the number; the owner's real-library timing is a smoke
check owed, not a claim made here.

### 4.7 Classification: the taxonomy and its precedence

In plain language: every cache file, every song folder, and every
reference gets exactly one verdict, the verdicts are ordered so the
safest reading wins, and the rows stage 3 may one day act on are
marked as such and no others are.

**Missing-root refusal, scoped.** A configured root that is missing
or unlistable refuses classification, because an unplugged drive
looks exactly like a deleted library (0044 §2.2). Which roots count
as configured is the decision: a root named in `Preferences.ini`
(additional song folders, additional folders) or the install Songs
directory set in settings — including a saved setting whose folder
discovery could not find, §4.6 — when missing, refuses; a derived
default (the user-data `Songs`, a discovered install `Songs`) when
*confirmed absent* is reported in the inventory and does not refuse,
since a portable install legitimately has no user-data `Songs` and
refusing forever would make the report useless there — unless
*every* root is missing, which refuses, there being no mount model
to classify against. Confirmed absence is the only exemption: a
derived root that is present but unlistable — a permission or I/O
error — refuses like a configured one, because unreadability does
not establish the absence the portable-install exemption rests on.
An `additional-folders` root is judged at its parent mount: the
parent missing or unlistable refuses, since the user configured it;
the parent present and listable with its `Songs` child confirmed
absent is a themes-or-Packages-only mount, reported and not
refusing, lest such a mount block every verdict indefinitely; the
child present but unlistable refuses. Revision 1 flags this
parent-judged rule for the panel beside Q2. A present-but-unreadable
`Preferences.ini` or `Static.ini` (§4.6) refuses presence verdicts
outright, naming the file: the roots it declares are unknown, which
is a missing mount model, not an empty one. The
cache directory itself missing or unlistable refuses the whole scan
with the reason named, since root derivation hangs off it. Refusal
withholds every presence-dependent verdict — orphan, ghost,
duplicate, broken reference — and still reports what needs no mount
model: the root inventory with the missing root named, cache-file
counts, and the identity-independent cache rows (unreadable, damaged,
missing or unrecognized identity). A partial scan that classified
around the hole was considered and rejected: a song absent from the
present roots may live on the missing one, so every orphan and broken
verdict would carry an asterisk, and an asterisked orphan row is a
deletion waiting for a reader who skips asterisks. The profile and
courses sections refuse independently and more narrowly: no usable
`Stats.xml` path means favorites and playlists are reported not
scanned, with the reason; no resolved courses folder, or an explicit
courses setting naming a missing folder, likewise for courses. The
rest of the report stands.

**The ZIP rule.** While issue #348's mount modelling is incomplete, a
song inside a Packages ZIP is present for classification purposes if
the archive listing shows it, and unclassifiable if the listing
cannot be trusted. Concretely: a `Pack/Song` with no simfile-bearing copy on any
filesystem root — absent entirely, or present only as a ghost folder
without a simfile, which must not hide a playable ZIP copy — is
looked up in the surviving archives' listings (`Songs/Pack/Song`,
case-insensitive per component, as `PackageArchives.listing` already
answers), and a song with a filesystem copy is looked up too, so the
filesystem-plus-ZIP duplicate below is actually found. Found, with a
simfile name inside, the song is *present in ZIP*, a verdict row in
the cache table below naming the archive and whether the match is
exact-case or case-only: its cache file is not an orphan and not a
ghost, references to it are not broken, and a ghost folder standing
beside it is named as evidence. Not found, and every surviving
archive's index read successfully, every Packages directory either
listed successfully or confirmed absent, and the archive walk
reported no skipped folder or entry, the absence is established and
classification proceeds. Any archive index unreadable, a Packages
directory present but unlistable, or a walk skip anywhere under one,
and every identity not established present is *unclassified — ZIP
contents unknown*, naming what could not be read. The asymmetry is the
point: a false "present" merely suppresses an orphan row, while a
false "absent" manufactures one, so listing failures fall toward
present-or-unknown, never toward orphan. The simpler alternative —
refuse all orphan verdicts while any Packages archive exists — was
considered and rejected: it makes the report, and later stage 3,
useless to exactly the users with packaged libraries, and pressure to
bypass a useless safety rule is its own hazard. Ghost and duplicate
verdicts inside archives are not attempted: two archives carrying
one song is a named bound, since the overlay rules for which copy
the game reads are #348's to settle, and a ZIP song folder listed
without a simfile makes its cache file and references unclassified
with that reason — the folder exists, so absence is not established,
and there is no folder for the user to fix. A song present both
on the filesystem and in a ZIP is a duplicate row (§4.7 below), the
filesystem copy named as the one the app can see.

**Cache-file verdicts**, exactly one per file, first match wins in
this precedence order, secondary facts carried as evidence on the
row:

1. *Unreadable cache* — the file cannot be read, vanished mid-scan,
   or is not a regular file. Identity unknown; never an orphan.
2. *Damaged cache* — `_cache_text_is_damaged` evidence: empty, no
   complete tag, or an unterminated final tag. The identity, if one
   was read before the damage, is shown as evidence, and whether its
   song is present is stated, but the verdict is damaged and the row
   is not stage-3-seedable: a truncated file's identity is a claim,
   not a fact. Stage 3's proposal may revisit seedability for a
   damaged file whose identity is intact; stage 1 does not presume
   it.
3. *Missing `#SONGFILENAME`* — the tag absent, empty, or whitespace.
   The app today shows such a file's charts under an empty Course
   path; the report names the file so the user can see why.
4. *Unrecognized identity* — `#SONGFILENAME` present but not of the
   shape `Pack/Song/file` after `split_path` normalization: wrong
   depth, an empty component, or a `.`/`..` component. Shown
   verbatim; never an orphan, since what it names cannot be
   established.
5. *Unclassified* — identity well-formed, but classification is
   refused: a configured root missing, a root present but
   unlistable, an INI file present but unreadable, ZIP contents
   unknown, or the named pack or song folder present but unlistable.
   The reason is the row.
5a. *Duplicate cache files* — a second cache file claims the same
   identity, exact-case or casefolded. Each file of the pair carries
   this verdict and is rowed, cross-referencing the other, so two
   healthy files claiming one absent song each have a verdict
   instead of falling through the table; neither is seedable while
   the other stands, since which file the game reads is not
   established by anything the scan can see.
5b. *Shared cache filename* — the identity's song is absent, but a
   present song's virtual path mangles to the same cache filename
   under the engine's rule (the deleted `Songs/A_B/C` whose shared
   `Songs_A_B_C` file still carries its identity while
   `Songs/A/B_C` stands and uses that file). The file may be the
   present song's live cache under a stale identity, so it is never
   seedable; the row names both paths. The mangle is computed from
   virtual paths to detect the sharing, never derived from the
   filename.
5c. *Present in ZIP* — no simfile-bearing filesystem copy, but an
   archive listing shows the song with a simfile inside (§4.7's ZIP
   rule). Rowed, naming the archive, exact-case or case-only match,
   and any ghost folder standing beside it; never an orphan, never
   seedable. A case-only ZIP match is this verdict with the spelling
   difference named, not the case-variant verdict below, which is
   about a folder the user can rename.
6. *Ghost* — the named song folder is present in some root but holds
   no simfile, and no archive shows it with one. The cache describes a song the folder no longer
   contains; evidence states whether music remains (the cache's
   `#MUSIC` file present in the folder, or failing that an audio file
   by extension) because 0044 §2.2's terrain splits there — music
   without a chart can remain as a blank song after Reload, neither
   chart nor music is ignored — and whether the folder is in the
   highest-priority root claiming that virtual path. A ghost is
   report-only; its cache file is never stage-3-seedable while the
   folder stands, because the folder is the user's to restore or
   remove and the cache is what makes the song visible meanwhile.
7. *Case-variant* — the song is present with a simfile, matched
   casefolded, but the cache identity's capitals differ from the
   folder's real capitals, in the pack component, the song
   component, or both, each named. Not an orphan and never seedable.
   Evidence states the consequence plainly: score identity is
   exact-case virtual path (0044 §2.2), so scores recorded under one
   spelling do not match the other, and renaming the folder to match
   is stage 5's operation, not a cache cleanup.
8. *Present, no music* — folder and simfile present, exact-case
   match, but explicit `#HASMUSIC` zero: the game wrote this cache
   and omits the song from the wheel (issue #401). Report-only; the
   fix is in the song folder, not the cache.
9. *Orphan* — identity well-formed, song absent from every root and
   every readable archive, all configured roots present and every
   root listable, the INI files read, the archive walk complete, no
   second cache file claiming the same identity, and no present
   song sharing its mangled cache filename. This row, and only this row, is marked
   stage-3-seedable, carrying the cache
   path, the identity in its exact capitals, the title if read, file
   size and modification time, and the scan's root inventory, so a
   stage 3 plan rebuilt in the same sitting revalidates against facts
   the report already showed. Plans are never stored (0044 §4.3); the
   row is input to a fresh build, not a saved plan.
10. *Present* — exact-case match, simfile present, no adverse fact.
    Counted in the summary, not rowed; a report that lists every
    healthy song buries the rows that matter.

Stage 3 must refuse a duplicate-cache pair or design for it
explicitly; the verdict above is what keeps either file out of its
seed set meanwhile.

Copies of one virtual folder across roots merge for presence, as
the mount model merges them: a simfile in any copy makes the song
present, a ghost verdict requires no copy to hold a simfile, and an
unlistable copy makes the song unclassified only when no other copy
establishes presence — the duplicate row still lists every copy, so
the shadowing stays visible. **Song-folder verdicts** cover what has
no cache file: a folder with
no simfile and no cache naming it is a *ghost* row keyed by virtual
path, evidence as above with cache absent stated; a folder with a
simfile and no cache naming it is counted, not rowed — the game
builds its cache on next load, and rowing every uncached song after
a cache clear would flood the report with health. A folder whose
virtual path a higher-priority root also claims is a duplicate row,
below.

**Duplicates**, structural only (§3): *duplicate virtual path* — the
same casefolded `Pack/Song` folder claimed by two or more copies,
whether in two or more roots or as case-only twins under one root on
a case-sensitive filesystem (`Songs/Pack/Song` beside
`Songs/Pack/song`), every copy listed in priority order with its
spelling and simfile evidence, the highest-priority copy named as
the one whose files the mount model favours [INFERRED from
`song_roots`' ordering contract in `library_media.py`, which is
itself the app's reading of the engine's mount order]; copies
differing only in capitals are the same row with the spellings
shown, since score identity treats them as two songs. A song present
both on the filesystem and in a ZIP is the same row with the archive
named as a copy, the filesystem copy named as the one the app can
see. *Duplicate cache files* — two or more cache files claiming one
identity, verdict 5a above. *Cache collision* — two present songs
whose virtual paths mangle to one cache filename under the engine's
rule (separators to underscores, 0044 §2.2's `Songs/A_B/C` versus
`Songs/A/B_C`): the row names both songs and which one's identity
the shared cache file carries, or that no cache file carries
either. The mangle is computed from the present songs' paths to
*detect* the pair; no path is ever derived from a cache filename,
and the shared file's own verdict comes from its identity alone —
present for the song it names, with the other song's missing cache
explained by the row rather than reported as damage; where the song
it names is the deleted one, verdict 5b governs instead. All
duplicate rows are report-only.

**Consumers of the report** are named exhaustively: the diagnostics
dialog, the text export, and — in a later stage, in the same sitting
— stage 3's plan builder reading orphan rows. Nothing else consumes
it: it is not persisted, not fed to the table or filters, not a theme
6 input, and closing the dialog discards it.

### 4.8 Broken references: matching rules per source

In plain language: a reference is broken when the song it names is
not in the library, judged by the same matching the app and game
already apply to that file — and a reference to a ghost folder or in
different capitals is reported as what it is, not as broken.

The present set references match against is the scan's own: songs
with folder and simfile on the filesystem, plus present-in-ZIP songs,
keyed casefolded with exact spellings kept. Ghost folders form a
second set, and a song whose cache carries explicit `#HASMUSIC` zero
forms a third, which takes precedence over the present set: such a
song is in both — folder, simfile, and a cache saying no music — and
a reference to it, exact spelling included, is rowed as naming a
song the game omits, not as healthy and not as broken, since the
folder stands and the fix is in it. Otherwise a reference matching
the present set exactly is healthy and unrowed; matching casefolded
only is a *case-variant reference* row (it works — favorites and
playlist matching are case-insensitive — with the favorites caveat
that the theme's own toggle is case-sensitive, 0044 §2.3, so
un-favoriting in game may leave the star); matching only a ghost is
a *reference to ghost* row; matching nothing is *broken* — but only
where absence is established. Where it is not — classification
refused under §4.7, ZIP contents unknown, an unlistable pack or root
that could hide the song, an unreadable INI — an unmatched reference
is *unclassified*, naming the uncertainty, for favorites, playlists,
and course entries alike, bare selectors and wildcards included: a
song with no cache record sitting in an unreadable archive matches
no set, and that lack of a match does not establish absence.
Matched verdicts still issue under uncertainty, since a found song
is found; only the absence-claiming verdicts wait. Every row names its source file, the line or entry as
written, its section or course context, and how many times it occurs;
duplicates of one broken line are one row with a count, since the fix
is one edit. Scores in `Stats.xml` naming absent songs are
deliberately out of scope: 0044 §4.7 names favorites, playlists, and
course entries, score identity is exact-case with its own repair
story at stage 5, and folding scores in here would double the report
for a verdict no stage 1 consumer acts on.

**Favorites** are re-read preserving order, sections, and duplicates —
the loader's set discards all three — with the loader's line rules:
stripped, blanks and `---` headers skipped as entries, the current
section carried as context. Matching is the app's rule [CODE]
`apply_favorite_flags` in `library_sources.py`: the stripped line
casefolded against the present set, no separator normalization. Two
near-miss shapes get their reason named rather than a bare "broken":
a line that would match with backslashes normalized (`Pack\Song`) is
broken with the evidence that the app and game match the
forward-slash spelling; a `Pack/*` line is a *divergent wildcard*
row, not simply broken — Proposal 0034 §2 records that the game's
Favorites sort expands it through `SetPreferredSongs` while its
wheel marker and the Librarian star find nothing for it, so the row
states both halves and judges the pack by the sort's rule: pack
present exact-case, the line works in the sort and marks nothing;
pack absent, broken as a wildcard naming no pack; pack present only
in different capitals, broken naming the real capitals. Revision 1
flags this verdict for the panel, since calling a working sort line
broken and calling it healthy are both half-wrong. A title-only or
folder-only line is broken as written. An unreadable or badly encoded favorites file is a row
saying so, distinct from an empty one, which the loader's
reads-as-empty rule cannot express; a missing file is reported in the
section summary as no favorites file, not as breakage.

**Playlists** are read from the profile's `Playlists` folder as the
loader reads it — each `.txt` file, suffix casefolded, an unreadable
file mapped to `None`, a missing folder summarized as no playlists, an
unlistable folder rowed as not scanned — through
`parse_playlist_text` in `library_sources.py`, records in file
order, so the verdicts inherit Proposal 0034's grammar exactly: a
song record's derived key (backslash-normalized, empty parts
dropped, casefolded, surrounding spaces kept) against the present
set, so a space-padded line is broken with the padding visible in
the raw line as evidence, as it matches nothing in the game either
[CODE] `parse_playlist_text` in `library_sources.py`, Proposal 0034
§2. The case-variant check cannot use that derived key, which is
already casefolded and has lost the spelling: the scan derives the
record's written spelling from its raw line by the same
normalization without the casefold — backslashes to slashes, empty
parts dropped, spaces kept — and compares that against the present
set's exact spellings, so a correctly spelled `Pack/Song` is healthy
and only a genuinely differently-capitalized line is a case-variant
row. A wildcard
record matches its pack exact-case against present packs, as
`playlist_membership` does: a pack present only in different capitals
is a *broken wildcard* row naming the real capitals; a pack present
with no songs is an *empty wildcard* information row, not breakage;
a pack absent entirely is broken. Section records are context, never
rows. An unreadable playlist file (`None` from the reader) is its
own row. Duplicate entries are counted in evidence, as with
favorites.

**Course entries** are read from the resolved courses folder through
`scan_courses` — root plus one group level, the game's listing — and
each readable file parsed with `parse_course_document`. Verdicts are
at song level, which is what 0044 §4.7 asks for ("course entries
naming absent songs"): a fixed selector (`Pack/Song`) matching the
present set casefolded is healthy, case-variant and ghost rules as
above; a bare selector matching exactly one present song is
healthy, matching several is an *ambiguous bare entry* information
row naming the packs, matching none is broken — where matching is
the builder's: [CODE] `course_library_index` in `library_course.py`
indexes a bare selector against both the song folder name and the
song's `Title`, so a title-only entry the builder resolves is
healthy here too, not broken. The scan's titles come from the cache
identities it already reads (`#TITLE`, §4.6); a present song with no
cache naming it has no known title, so a bare selector matching no
folder and no known title is unclassified rather than broken while
any present song's title is unknown, and the course section states
that bound. Revision 1 flags this title source for the panel, the
alternative — reading each simfile's title — costing a parse §4.6
declined; a
selector naming a present song whose difficulty or meter range
matches no chart is **not** flagged — that is chart-level verdict,
the builder's validation preview already owns it for an open course,
and claiming it here would need the full chart parse §4.6 declined
to pay for; the bound is stated in the report's course section so
the absence of a row is not read as a chart-level all-clear. Random
picks (`*`, `Pack/*` and kin, exact-case ranked prefixes) and
`#SONGSELECT` criteria entries are exempt and counted, not rowed —
they name no fixed song; a criteria `GROUP=` naming an absent pack
is likewise not rowed in stage 1, stage 5's reference-impact preview
being where criteria breakage is designed, and the exemption is
named here so stage 5 inherits the decision rather than discovering
the gap. Malformed entries — invalid-entry and invalid-criteria in
the builder's classification — are *malformed reference* rows,
distinct from broken, because the game drops them before any lookup
and the fix is the entry's shape, not the library. To keep one
classification, `library_course.py` gains a public
`classify_course_selector` extracted from `resolve_course_entries` —
selector kind (fixed, bare, random pick, criteria, invalid-entry,
invalid-criteria) and normalized path — which both the builder's
resolution and the scan consume, so the two cannot drift on what a
random pick is. Unreadable, not-a-course, and not-utf8 course files
are rows carrying `scan_courses`' status, and the scan's own
failures are rows too: [CODE] `scan_courses` in
`library_course_management.py` reports a root it cannot list in
`CourseScan.reason` and each group folder it cannot open in
`skipped_groups`, so a root failure rows the course section as not
scanned with that reason, and each skipped group is an unreadable
row naming the group — a course scan that could not open a folder
never presents as a clean bill with no broken entries. Courses in other folders
the game may load are out of scope, as they are for Manage courses;
the report names the one folder it scanned.

### 4.9 The report dialog and export

In plain language: one dialog, opened from the File menu, that runs
the scan when told, shows the verdicts grouped with their evidence,
and exports exactly what it shows. **File → Library diagnostics…**
sits beside Library writing; no gate is required and the entry is
never disabled by the toggle — reading is not writing, and the report
must be runnable by a user who never enables anything (0044 §4.2).
The dialog is modeless over the main window under the Proposal 0016
placement rule, so the table stays usable beside it; opening it does
not run a scan, because enumeration of a large library is the user's
explicit act, and a previous report in the same sitting is shown with
its scan time until re-run. Run scan and Cancel sit with a progress
bar and a status line naming the current phase (roots, folders,
archives, cache, references); while a scan runs, Run and Export are
disabled with the reason in the status line, and closing the dialog
cancels the scan. Results are a summary header — scan time, roots
with presence, counts per verdict, refusals named first — above a
grouped table (verdict, item, evidence in one line) with the selected
row's full evidence in a text pane beneath; sections with no rows
collapse to their count line, and the present/healthy counts are
summary numbers, not rows. If the configured paths, profile, or
library reload change while a report is shown — the shell notifies
the dialog on each, as it already re-derives favorites and playlists
on those events — the report is marked stale in its header — kept readable, never presented as current, and
not stage-3-seedable in that state, the same-sitting rule made
visible. The same guard covers a change *during* a scan: each run
captures a generation token with the paths and profile it started
on, every such change increments the generation, and a result
arriving under an older generation is shown only as stale with its
scan time, never as the current profile's report — switching from
profile A to B mid-scan cannot present A's finished report as B's. There are no action buttons on rows in stage 1: no delete,
no fix, no open-folder; the report is evidence, and the first action
any row enables is stage 3's, under its own proposal.

Export is **plain text**, through a save dialog defaulting to
`library-diagnostics-YYYYMMDD-HHMMSS.txt`: the summary header, then
each section's rows with full evidence, refusals included, UTF-8,
written only to the path the user chooses and subject to §4.5's
live-data destination guard, so the report cannot be saved over a
playlist, `favorites.txt`, or any other live file. No log file is written
into the library (0044 §4.7 stage 3), and nothing is exported
automatically. CSV was considered and rejected — evidence is
multi-line prose and the export's purpose is a human reading or
pasting it, for example into an issue; JSON was rejected as a format
no stage 1 consumer reads, and inventing a persisted report format
would invite exactly the stored-plan reading 0044 forbids. The export
dialog and the report header both state that the file contains
library paths, as the audit export does.

### 4.10 Disposition of 0044's questions and bounds

**Q1, backup retention:** adopted as recommended. Every backup is
kept until the user prunes through a plan; no automatic expiry; the
Library writing dialog shows backup count and total size from stage
1, before any backup exists, so the surface is familiar when stage 2
fills it. Pruning itself is built with stage 2 (§4.5).

**Q2, audit retention and visibility:** adopted as recommended, with
the growth quantified as 0044 asked. The log is kept indefinitely,
exportable from the dialog as a file copy, never editable or
deletable in-app short of deleting the config directory; rotation is
not implemented and would need the amendment 0044 §7 describes. What
the UI exposes is a recent-activity list — time, plan identifier,
outcome — plus dangling intents in full; raw records are the export's
business, and the export warns that records contain paths. Both exports — audit
here, diagnostics in §4.9 — refuse a destination that is live data:
the chosen path, compared by realpath (case-insensitively where the
filesystem is), must not be or sit inside the profile directory, a
song root, the cache directory, the courses folder, or the config
directory's own live files and backup store (`settings.json`, the
audit log, `backups/`), so saving a report over `favorites.txt`, a
playlist, or the audit log itself is refused with the reason named
even with library writing off; an ordinary existing file elsewhere
keeps the save dialog's overwrite confirmation. This guard is a
design choice Revision 1 flags for the panel: refusing whole
directories is broader than refusing known filenames, and the
alternative — a filename allowlist — is rejected because a playlist
or course file can carry any name its folder gives it. Growth
[INFERRED from the §4.5 schema]: an intent-plus-outcome pair for a
one-operation plan is on the order of one to two kilobytes, dominated
by target paths; a bulk plan's pair grows linearly with its target
count, so a thousand-file stage 3 removal writes a few hundred
kilobytes once. Against a config directory already holding a library
snapshot, that is acceptable without a cap, and the dialog's size
display keeps it visible rather than surprising.

**Q3, where diagnostics live:** adopted as recommended — the
dedicated dialog of §4.9, rows kept out of the song table, orphan
rows seeding only a freshly built stage 3 plan in the same sitting.

**Q4, running-game detection:** deferred to stage 2 as recommended.
Input 8 is none in stage 1, confirmations state the closed-game
requirement plainly, and no check is claimed that is not made
(0044 §4.6). Diagnostics, being read-only, need no detection and
claim none (§4.6).

**§4.8 bounds**, each assigned: a real cache file's exact serialized
form (N1) — not needed; the scan reads `#SONGFILENAME` through the
same `tag_map` the loader trusts, tolerates its absence as a verdict,
and assumes no line endings or tag order beyond song-level placement;
ghost and collision behaviour in game — source-derived, not observed,
and the classification needs only folder and simfile presence, so the
bound rides along as a named unverified, with the owner's in-game
check owed (§6); per-song cache deletion while running — stage 3
verifies before any exception; ZIP mount modelling — the §4.7 ZIP
rule, #348 stays open; confinement time-of-check residual — accepted,
narrowed by revalidation (§4.4); instances with different config
directories — outside the lock guarantee, named; whole-file settings
race on keys other than the toggle record — named bound, the record
itself serialized (§4.3); settings-lock platform and bound — pinned
in §4.3; the `Packages/*.zip` running-game observation — stage 2 and
later, diagnostics unaffected; folder-digest construction — deferred
to stage 5 with the preflight guard (§4.4); nested links in a
recycled folder — stage 6; playlist filename validation — stage 2;
reference-entry normalization spelling on rewrite — stage 5, stage 1
matching only; refresh-failure handling after an apply — stage 2,
the first apply, under 0044 §4.4's refresh-or-say-reload rule, stage
1 having no apply consumer to refresh for. The simfile extension set
(§4.6) is this proposal's own bound: `.ssc`/`.sma`/`.sm`/`.dwi` from
0044 §2.2's priority list, any further engine-recognized extension
reading as a ghost until named — the safe direction for a report,
and stage 3 seedability is unaffected either way, ghosts never being
seedable.

## Alternatives Considered

**One stage 1 PR.** Rejected in §3: the settings lock's blast radius
deserves isolation, and the combined review surface — lock, write
layer, two dialogs, classifier — is where findings go to be missed.

**Diagnostics first, infrastructure second.** Rejected in §3: the
mount-model provider would be built twice or built once in the wrong
module, and 0044's point in landing infrastructure with stage 1 is
that stage 2 inherits it working.

**Binary orphan verdicts with prose warnings.** Rejected in §3: the
uncertainty is the information, and stage 3 acts on rows, not prose.

**Refuse all orphan verdicts while any Packages archive exists.**
Rejected in §4.7: safe, simple, and useless to packaged libraries,
with bypass pressure as the cost. The listing-based rule with
unknown-on-failure keeps the safety direction without the uselessness.

**Reuse the manifest and snapshot to speed the scan.** Rejected in
§4.6: the manifest's `song_dir` is last-load truth, and a diagnostics
report built on stale identity is worse than a slower fresh one; the
scan is on demand and priced accordingly.

**A `filelock` dependency for the settings lock.** Rejected in §3:
standard-library `msvcrt`/`fcntl` with pinned semantics, no new
Windows install requirement.

**Stop-and-exit during apply.** Rejected for stage 1 in §4.4 in
favour of refusing the exit with the plan named; revisitable at
stage 2 under the same no-third-outcome pin.

**Title-based duplicate detection.** Rejected in §3: same title in
two packs is ordinary, and a diagnostic that cries wolf trains the
user to ignore the rows that matter.

## 5. What Does Not Change

- Library writing itself: nothing in this stage writes to the song
  library, the profile, `Preferences.ini`, or the cache. The toggle
  defaults off, no entry point builds a plan, and cache removal
  remains unauthorized until stage 3's proposal.
- Course writing: ungated and unchanged, including Proposal 0043's
  scanner and backstop; `classify_course_selector` is an extraction
  from `resolve_course_entries` with its classification preserved,
  and the one behaviour change in course management is off-Windows
  Delete reporting a still-present file as failure instead of success
  (§4.5).
- Reading: every existing read path, the snapshot schema (9), the
  manifest format (2), favorites and playlist reading behaviour, and
  pack/series derivation. `song_roots` keeps its contract as a
  wrapper; `read_cache_identity` is additive in `library_sources.py`.
- Settings keys other than the new `library_writing` record, and the
  settings file's location. The save contract changes only as §4.3
  names: lock, re-read, record merge, changed-key merge for other
  keys, refusal on an unreadable file, forced verified writes for
  toggle transactions.
- The Proposal 0040 recycle sink's Windows contract and outcome
  vocabulary; the off-Windows adapter is pinned beside it, and bulk
  or folder recycling remains for stages 3 and 6 to design.
- Theme 6's inputs: the scan report is not persisted and is not a
  score or library signal; nothing here changes what a later
  recommendation theme reads. Restore-from-backup is not foreclosed —
  the manifest carries what it would need — and no export bundle is
  designed or blocked.
- Issues #348, #433, #436, and #438 stay open and untouched; this
  proposal closes nothing.

## 6. Test Plan (for the implementation PRs)

This proposal is docs-only. The pins below bind the two implementation
PRs of §3, carrying Proposal 0044 §6's infrastructure pins to their
owning PR; pins 0044 assigns to stage 2's first applies and the first
prune plan are listed as inherited, not claimed here. Each PR reports
its mutations by name with the failing test, per house practice, and
states Windows/Tk, Recycle Bin, and in-game behaviour as unverified
where the sandbox cannot reach it.

**PR 1 — infrastructure.**

- **Toggle record:** absence reads all-closed; master off preserves
  class choices across a round trip and an unrelated save; class
  switches and enable-all editable under master-off, leaving the
  master off; enable-all sets every known class and no flag;
  first-enable explanation once across enable → disable → restart →
  enable, and still shown for a configured-but-never-enabled record;
  future-version record preserved verbatim through unrelated saves,
  gates closed, only the explicit reset overwriting it; unknown
  top-level and class keys survive a rewrite; malformed shapes —
  bool/float/string/zero/negative/missing version, non-bool
  `enabled`, missing or non-integer `gate_generation`, non-dict
  `classes`, non-bool class values — read malformed, all-closed, and
  reported; every committed gate change increments `gate_generation`
  exactly once, no unrelated or no-op save does. Mutations: emitting
  the record only when it changes, carrying a stale in-memory record
  into an unrelated save, not incrementing the generation, and
  treating a future record as malformed-resettable-by-save must each
  fail.
- **Settings lock and transactional saves:** an unrelated save in a
  second instance does not restore a stale `enabled: true`, forced at
  the lock's acquisition boundaries in both orders; a toggle change
  against a record changed since the dialog opened refuses and
  reloads; the reset against a malformed `gate_generation: false`
  record actually rewrites the file, asserted by a fresh reader, not
  the reset's own report; a save whose re-read fails refuses with the
  file's bytes unchanged, for an unrelated save, a toggle change, and
  the reset alike; a save that cannot acquire the lock within 5 s
  fails reported with gate state unchanged (exercised with a shortened
  bound through the lock's test seam, the shipped value asserted
  separately); nested saves in one instance do not deadlock; a toggle
  commit writes only the record, leaving another instance's other-key
  change standing; an unchanged window's save writes nothing and
  leaves another window's newer path and filter standing, and a
  window changing one key leaves the other's newer value for a
  second key standing. Mutations: writing settings without the lock,
  resetting through the equality dedup unforced, merging an empty
  dict after a failed re-read, comparing the dedup only against
  the in-memory baseline, and merging the caller's whole dict over
  disk must each fail.
- **Write-layer boundary:** the service constructed with exactly
  §4.9's eight inputs, exercised with fakes for each — gate state only
  from the fresh-gate reader (a generation change mid-apply stops the
  next operation, off-then-on included, through the real dialog
  commit path under the settings lock while a synthetic plan applies
  on its worker), confirmation only through the seam, recycling only
  through the sink, preflight availability decided by the query alone
  (a backup-taking plan with no recycle operation refusing before any
  backup where the query reports unavailable), revalidation facts
  only from the mount-model provider, detector absent stating the
  closed-game requirement. Mutations: reading a settings snapshot
  instead of the reader, deleting by another route, deciding
  availability by attempting a recycle, and revalidating against
  build-time mount facts must each fail.
- **Gates and confinement:** every (operation kind, target kind)
  pair's class, root, and allowlist match 0044 §4.2's table exactly —
  playlist create/replace `profile_text` against playlist recycle
  `in_place`, banner create `additive` against banner replace/recycle
  `in_place`, simfile create/replace/recycle `structural`, a pair
  with no table row invalid at build; required-class set equals the union
  plus the containing gate for a sub-operation-only plan, no more;
  target-shape negative fixtures per §4.2 (non-playlist profile file,
  `Editable.ini`/`Type.ini`/`LastGood/`, nested or non-regular
  `Cache/Songs` target, below a song folder's direct children,
  `manifest.json` as a recycle target, wrong-depth pack directory,
  root or nested folder recycle, course-entry replace outside `*.crs`
  directly in a courses folder); confinement escape, link target,
  link or junction in a component below the root each refuse, a root
  itself through a junction accepted; a folder-identity precondition
  refuses whole at preflight (§4.4's guard). Mutations: checking only
  the master, an extra or missing class, omitting the containing
  gate, and enforcing root without shape must each fail.
- **Plan/apply, synthetic plans in temporary directories:** building
  and declining write nothing; a precondition changed between build
  and apply refuses whole; outcome vocabulary at each boundary —
  first operation refused with target unchanged is no-change,
  unconfirmed first failure indeterminate, unconfirmed after
  confirmed mutations indeterminate not partial; the kill switch
  stops a due plan-work sub-operation as 0044 §6 pins (master-off
  during a missing-backup-entry-only prune's intent flush: no-change,
  `not-attempted`, entry retained; master-off between a `.bak`
  recycle and its entry removal: partial, missing-backup entry left;
  restorative accounting closing in both); a second instance's apply
  refuses under the apply lock with the holder named, and the explicit
  removal path unblocks after the dangling check; a crashed holder's
  lock plus unmatched intent recovers through the dialog — dead PID
  on this host offering lock removal then acknowledgement, a live
  PID refusing, a crash between removal and acknowledgement leaving
  acknowledgement offered again; creating
  `Playlists/` and a first playlist inside it applies as one plan;
  exiting during an apply refuses with the plan named, asserted with
  a worker held between operations and no geometry or settings save
  performed. Mutations: applying without revalidation, continuing
  past a mid-apply failure, comparing switch values without the
  generation, gating restorative accounting, and checking gates only
  before operations must each fail.
- **Backup/audit:** 0044 §6's backup/audit and sub-operation-audit
  pins, exercised end-to-end here against synthetic plans rather than
  waiting for stage 2 where the machinery allows it — unwritable
  backup store refusing before the target is touched; backup bytes
  and manifest hash asserted for a representative replace in each
  applicable class; concurrent manifest updates losing no entry, an
  interrupted update leaving readable JSON; missing-backup,
  orphan-backup, and pending-entry reading rules including the
  unreadable-log case; unresolved retention and hash reconciliation
  each way; the usable-only most-recent fixture (applied A, newer
  stale B: B prunable, A refused) and protecting-backup revalidation;
  acknowledged-`unresolved` named in a prune preview as possibly the
  only copy; restorative-cleanup sink mapping for every outcome,
  first-cleanup failure stopping the rest as `not-attempted`;
  intent/outcome pairing, torn-line tolerance, the ambiguous-append
  protocol including readable-but-not-durable authorizing cleanup
  only and blocking a due plan-work sub-operation as `not-attempted`;
  no record for a declined or pre-backup-refused plan, intent and
  outcome for a post-backup refusal; outcome results self-contained
  with the intent line corrupted; dangling intent surfaced, shown
  in-flight while the lock is held, cleared by acknowledgement;
  reconciliation as an intent/outcome pair with its dangling form;
  no `.bak` in any song folder. The prune and reconcile *dialog
  actions* are stage 2's; the plan machinery they will drive is
  pinned here. Mutations: 0044 §6's list for this area — backing up
  after the replace, non-atomic manifest update, appending without
  the torn-line check, intent before backups verified, omitting the
  outcome on a post-intent refusal, deleting an indeterminate
  replace's backup, pruning an unacknowledged `unresolved`, counting
  a stale/missing/hash-mismatched entry as most recent, reading a
  pending entry stale on an unreadable log, unlinking a `.bak`
  instead of recycling it, cleanup under a torn intent,
  `not-attempted` where no intent named the sub-operation, plan work
  under a non-durable intent, folding `unconfirmed` into `failed` or
  `removed`, and asserting a reconciled disposition in one record —
  must each fail.
- **Recycle adapter and never-list:** every row of §4.5's evidence
  table against a fake backend, normal-return-still-present never
  `recycled`; `delete_course` reporting that shape as failure; the
  plan-outcome mapping for every sink outcome, sole operation and
  after a confirmed mutation, `permanently-deleted` as
  complete-with-violation, never success; no operation kind
  constructing a permanent delete, a cache-content write, an
  `index.cache` target, or an audit rotation. Mutations: counting a
  normal return as recycled without the existence check, and mapping
  `no-confirmed-result` to no-change or partial, must each fail.

**PR 2 — diagnostics.**

- **Classification fixtures**, each a synthetic tree: orphan versus
  ghost (music present, music absent, cache present, cache absent)
  versus present versus present-no-music; unreadable, damaged (with
  and without a readable identity), missing-`#SONGFILENAME`, and
  unrecognized-identity cache files, none seedable; the `A_B/C`
  versus `A/B_C` collision pair classified by `#SONGFILENAME`, never
  by filename, the shared file present for the song it names, and
  the deleted-half shape — identity naming the gone song while its
  mangle twin stands — rowed shared-filename, never seedable;
  case-variant cache identity in pack, song, and both components;
  duplicate virtual path across roots in priority order, case-only
  folder pairs across roots and under one root, duplicate cache
  files each carrying the duplicate verdict and neither seedable,
  including two healthy files claiming one absent song; missing
  configured root refusing presence verdicts while still reporting
  inventory and identity-independent rows, an explicitly saved
  install Songs folder missing while discovery finds another still
  refusing, missing derived root not refusing, a derived root
  present but unlistable refusing, a themes-only AdditionalFolders
  mount not refusing while its missing parent does, all roots
  missing refusing, missing cache directory refusing whole, a
  present-but-unreadable `Preferences.ini` and `Static.ini` each
  refusing; two pack junctions aliasing one directory both
  enumerated; ZIP-present song rowed present-in-ZIP exact-case and
  case-only, not orphaned and not broken, a ghost folder not hiding
  a ZIP copy, filesystem-plus-ZIP duplicate rowed, unreadable
  archive and a nested archive-walk skip each making absent
  identities unclassified, a confirmed-absent Packages folder and
  no archives leaving absence established, a custom install's
  sibling Packages candidate searched; unlistable pack folder making
  its songs unclassified, never orphaned; write-temp cache names
  skipped; a song folder with simfile and no cache counted, not
  rowed. Mutations: deriving a path from the cache filename (fails on
  the collision fixture), classifying through a missing root,
  treating an unreadable archive as absence, folding damaged into
  orphan, matching identity exact-case only (case-variant read as
  orphan), a root-wide visited set skipping the second alias, and
  treating a confirmed-absent Packages folder as unknown must each
  fail.
- **Broken references:** favorites exact, case-variant, ghost,
  no-music exact reference rowed omitted not healthy, backslash
  near-miss, `Pack/*` divergent-wildcard with pack present, absent,
  and case-variant, title-only, duplicated line counted once,
  section context carried, unreadable file rowed, missing file
  summarized; playlists normalized-key match, correctly spelled
  line healthy and only a differently-capitalized line case-variant,
  space-padded line broken with raw evidence, wildcard exact-case,
  case-variant pack broken naming real capitals, empty wildcard
  informational, unreadable playlist rowed; courses fixed,
  bare-unique by folder and by title, bare-ambiguous, bare-absent,
  bare unmatched with a title-unknown present song unclassified,
  random and criteria exempt and counted, invalid-entry and
  invalid-criteria malformed not broken,
  present-song-absent-difficulty not flagged with the bound stated,
  unreadable course files rowed by status, a skipped course group
  and an unlistable courses root each rowed; uncertainty —
  refused classification, unknown ZIP contents, an unlistable pack —
  making unmatched references of every source unclassified while
  matched verdicts still issue. `classify_course_selector` extraction pinned by
  the builder's existing classification tests passing unchanged.
  Mutations: one shared matcher for favorites and playlists,
  wildcard matched casefolded, criteria rowed as broken, and
  difficulty-level flagging must each fail.
- **Dialog, export, cost:** scan on demand only, never on Load;
  cancel discarding the partial scan and keeping the previous report
  with its time; stale marking on path/profile/reload change, and a
  scan finishing after a mid-scan profile switch shown stale, never
  as the new profile's current report; export text carrying summary,
  refusals, and full evidence, written only to the chosen path, with
  a destination inside the profile, a song root, the cache, the
  courses folder, or the config live files refused for both the
  diagnostics and audit exports; diagnostics runnable with every gate off
  and the toggle entry never disabling it; scan timing measured on a
  synthetic library at the owner's cache-file count and reported in
  the PR. Mutations: scanning at startup or on Load, exporting
  without refusals, and presenting a stale report as current must
  each fail.

**Docs, each PR:** user guide and architecture map state the toggle,
classes, diagnostics verdicts, and bounds truthfully as each half
lands, without claiming a later stage's behaviour; changelog per PR;
proposals index naming each implementation PR when it lands, not
before; the roadmap's theme 5 paragraph updated in this proposal's PR
and again when stage 1 completes. Windows/Tk behaviour, Recycle Bin
outcomes on real volumes, junction handling on a real Windows
library, scan timing on the owner's library, and the ghost/collision
in-game observations remain unverified by this proposal and are owed
checks for the owner, stated as such in each implementation PR.

## 7. Open Questions for Reviewers

- **Q1.** The ZIP rule (§4.7): listing-based presence with
  unknown-on-failure, or refuse all orphan verdicts while any
  Packages archive exists? Recommendation: listing-based, for the
  asymmetry and usefulness reasons given; this is the closest call in
  the proposal, and a reviewer who judges `PackageArchives` listing
  fidelity insufficient for a deletion-seeding verdict should say so
  here rather than at stage 3.
- **Q2.** The missing-root scope (§4.7): configured roots refuse,
  derived defaults only report, all-missing refuses. Recommendation
  as written; the alternative — any root in the derived list refusing
  — is simpler and strands portable installs.
- **Q3.** Two implementation PRs, infrastructure first (§3), with
  prune/reconcile dialog actions deferred to stage 2 and only
  dangling-intent acknowledgement built in stage 1 (§4.5).
  Recommendation as written; the alternative builds the full
  backup-store UI against an empty store.
- **Q4.** Folder-identity digest deferred to stage 5 behind a
  preflight refusal (§4.4), rather than pinned now. Recommendation:
  defer, since §4.8 assigns it to the stage that needs it and the
  hashing cost wants a real feature to price against.
- **Q5.** Exit during apply refuses with the plan named (§4.4),
  rather than stop-at-boundary-then-exit. Recommendation: refuse in
  stage 1, revisit at stage 2 with a real plan.
- **Q6.** Course broken references at song level only, difficulty
  absence unflagged and the bound stated (§4.8). Recommendation as
  written; chart-level verdicts would need the full cache parse the
  scan declines to pay for.
- **Q7.** Revision 1's flagged choices, each with its rejected
  alternative in place: the export live-data guard refusing whole
  directories (§4.5); the favorites `Pack/*` divergent-wildcard
  verdict (§4.8); the themes-only `AdditionalFolders` parent-judged
  root rule (§4.7, beside Q2); a confirmed-absent Packages folder
  counting as searched-and-empty (§4.6); the sibling-`Packages`
  candidate when the install root is unknown (§4.6); and bare course
  selectors matching cache-known titles, unclassified while a
  present song's title is unknown (§4.8). Recommendation as written
  in each place; these are the choices Greptile's Revision 0 review
  forced, and the panel is asked to judge them rather than
  re-derive the holes.

---

*Written by Muse (Muse Spark 1.3). Owner decisions of 2026-12-30
recorded in Proposal 0044 (B-form staging, toggle scope, default, and
granularity, scan as stage 1) govern this stage; the classification,
lock, adapter, and sequencing decisions above are recommendations for
the panel and owner, not settled calls. Engine claims rest on
Proposal 0044's terrain and its committed scouting reports on the
ITGmania v1.3.0 basis (`8a3bf8884a`); code claims were read on the
stage 2 checkout named in §2. Nothing here was run in the game, and no
suite was run for this docs-only proposal.*
