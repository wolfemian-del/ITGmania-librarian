# Implementation Proposal: Library writing — the theme 5 safety architecture

| | |
|---|---|
| **Status** | Draft — for review |
| **Author** | Muse (Muse Spark 1.3) |
| **Date** | 2026-12-30 |
| **Base** | main `ab94f82` (Proposal 0043 accepted and merged as PR #432; its stage 1 implementation, PR #434, is in flight and does not overlap this document) |
| **Related** | Roadmap theme 5 "Library writing" (staged 2026-11-22, expanded to the B form by the owner 2026-12-30); Proposal 0018 (manifest walk); Proposal 0034 (playlist reading, whose parser preserves order, sections, and duplicates for this theme); Proposal 0040 (course management, whose Delete design is the house pattern for destructive operations); Proposal 0042 (settings-record carry-through precedent); issue #348 (ZIP packs, whose mount modelling bounds orphan detection). Scouting: Simply Love favorites/playlists write-safety report (Grok, 2026-12-30, Simply Love v5.9.0 pin `dd06138`) and cache/write open-checks report N1–N9, W1–W5 (ChatGPT-6, 2026-12-30, ITGmania v1.3.0 `8a3bf8884a`); both are book reports to be audited, not facts this proposal may cite unexamined (§2.3). |

---

Theme 5 lets the app write to the user's ITGmania library — playlists
and favorites first, then cache cleanup, then, in ascending order of
irreversibility, metadata and banner edits, rename/move, and delete.
This proposal is the umbrella: it decides once the safety architecture
every one of those features will consume — a default-off master toggle
with risk-class gates beneath it, every write expressed as a previewed
plan that is revalidated before it applies, backups before in-place
edits, deletions only to the Recycle Bin, and an append-only audit
log — so that no later stage designs its own version of any of those.
The one real decision is that the infrastructure comes first and the
features arrive behind it in stages, rather than each feature carrying
its own safety design. Nothing in this proposal authorizes a write by
itself: each stage still lands in its own PR, and the stages with
their own format or engine-fidelity questions get their own proposals.

## 1. Background and Goal

Theme 5 was staged narrowly on 2026-11-22: cache cleanup's removal
step and playlist creation, behind a fully disableable settings toggle
and destructive-action confirmations, proposal first. The read-only
cache scan that was to precede removal inside the read-only themes
never landed. A deep reconnaissance on 2026-12-29 scouted the terrain
(§2) and put three scopes to the owner: **A**, theme 5 as staged;
**B**, safety infrastructure first with features in ascending
irreversibility; **C**, one proposal per operation with no umbrella.
The owner chose **B** on 2026-12-30, with A's discipline about
staging: playlist creation, favorites writing, and cache cleanup are
the committed contents; the broader stages enter the roadmap as staged
work, each still gated on its own proposal or issue-as-spec when its
turn comes. The owner also settled, the same day: the toggle governs
library writing only, not the already-shipped course writing; it
defaults off; below the master switch there are granular risk-class
options with an "enable all" above them; the read-only scan is theme
5's stage 1 inside the umbrella, not a separable earlier step; and
favorites writing is included explicitly alongside playlist creation,
because Simply Love and this app both already treat favorites as a
distinct surface even though the file format is shared.

The stage ladder the owner staged, in order:

1. **Read-only diagnostics** — orphan/ghost/duplicate/broken scans
   whose output is a report and a plan with the apply step withheld.
2. **Playlist and favorites editing** — creating and editing
   `Playlists/*.txt` and `favorites.txt` in the profile directory.
3. **Cache orphan removal** — per-song cache files only, consuming
   stage 1's plans, with a proportion circuit-breaker.
4. **Single-song metadata/banner edits** — with mandatory backups in a
   central store, never `.bak` sidecars in song folders.
5. **Rename/move** — with reference-impact preview and optional
   reference updating.
6. **Delete** — song/pack deletion to the Recycle Bin through the
   existing Proposal 0040 sink.

Restore-from-backup as a user-facing feature, dedicab sync, and
automated chart repair are not staged: sync is a mirror-delete
transport feature for an audience already judged a poor fit for this
app, and an export bundle covers most of its value if it is ever
wanted.

The modularity question, stated up front: this creates a new
component boundary. A write layer — plan construction, gate checking,
revalidation, apply, backup, audit — lives behind one boundary that
feature stages consume; no stage writes to the library except through
it. That boundary, the new persisted formats (the toggle record, the
backup manifest, the audit log), and the several defensible designs
for each are why this needs a proposal on all three triggers.

Done, for this umbrella, means: the toggle, plan model, confirmation
rules, backup/audit formats, and never-list below are decided and
pinned well enough that stage 1 can be implemented against them
without re-deciding any of them, and each later stage's proposal can
cite this one for its safety story instead of restating it.

## 2. Current State

### 2.1 What the app writes today (measured on main `ab94f82`)

[CODE] The app writes in exactly four places: its config directory
(settings, snapshot, manifest), `.crs` course files, a user-chosen
CSV export, and temp files. It never touches the cache, `Stats.xml`,
`favorites.txt`, `Playlists/`, song folders, or `Preferences.ini`.
There is no writing toggle and no backup mechanism anywhere; safety is
per-operation. The primitives a write layer needs mostly exist:

- `write_course_bytes_atomically` in `library_course.py` — temp file
  in the target directory, flush, fsync, original's permission bits
  preserved, `os.replace` over the realpath; a failure leaves the
  original untouched and removes the temp file. The strongest write
  primitive in the app, and the template for every in-place edit.
- Course management's `_validated_target` in
  `library_course_management.py` — containment decided by realpath and
  revalidated immediately before mutation, while listed and confirmed
  paths keep their configured spelling. The template for confining a
  plan's targets.
- The Proposal 0040 Delete design in `library_recycle_bin.py` — the
  app's own pywin32 `IFileOperation` call, a sink that records and
  vetoes when recycling is not possible, an evidence-based outcome
  classification, Delete disabled-with-reason when the backend cannot
  load, and never a permanent fallback. The house pattern for
  destructive operations; stage 6 and stage 3 consume it, they do not
  reinvent it.
- Disabled-with-reason gating precedents, and the settings machinery:
  [CODE] `LibraryApp._save_settings` in `library_librarian.py`
  rebuilds the settings dict from known keys on every save, so a new
  key must be emitted by the shell on every save or an unrelated save
  (a filter pick, a profile switch) drops it. Proposal 0042's
  `course_queue` is the carry-through precedent, including verbatim
  preservation of a record this version does not understand.

Ground was deliberately cleared for this theme twice: Proposal 0018's
manifest walk enumerates `Cache/Songs` files and is one input to the
orphan scan, which additionally needs song-root enumeration and
mount modelling; the mount consumers that exist today
(`song_roots`/`root_mount_dirs`/`packages_dirs` in `library_media.py`,
Proposal 0033 archive listings) are stage 1's starting boundary, and
`Preferences.ini` is already read for root derivation. Proposal
0034's playlist parser preserves order, sections, and duplicates for
writing to serialize back through, with the losses §4.7 names. Favorites and
playlists are already read from beside the configured Player
`Stats.xml` (`library_loader.py`), so stage 2 needs no new path
setting.

### 2.2 The terrain: what writing can break

The governing engine fact, from the v1.3.0 source as the scouting
reports read it [CODE, reported; nothing executed]: **the game reads a
file once, holds it in memory, and rewrites it whole at save points —
no merge, no re-read.** Every external-write verdict follows from
that:

- **Safe while running:** a new `.crs` (already shipped; an explicit
  Reload is still needed to load it). Per-song cache-file deletion is
  safe even running, subject to reload and stale directory listings;
  the game reparses and rebuilds on its next load of that song.
- **Never while running:** profiles (`Stats.xml`/`Stats.xml.gz`,
  `Editable.ini`, `Type.ini`), `Preferences.ini` (rewritten fresh
  from registered preferences; unknown keys and comments are dropped),
  favorites (theme-owned, §2.3), and `Packages/*.zip` in place (the
  zip index never expires; a replacement takes effect next launch
  only, and Reload never re-runs the zip walk).
- **Never write at all:** cache file contents (believed, and a hand
  edit survives Reload while the source directory hash is unchanged
  — an edited cache is a lie the game trusts),
  regenerated cache files (derived fields would be invented),
  `index.cache` as a targeted operation (deleting it alone empties
  `Cache/`, `Cache/Songs/`, `Cache/Courses/`, and the image-cache
  directories at startup — a total rebuild, never presentable as
  targeted), and tool state anywhere under `Cache/` (the top level and the
  named cache directories are emptied on version change; a custom
  subdirectory may survive, which is not a foundation to build on).
- **Score identity is exact-case virtual path** [INFERRED from the
  reconnaissance; stage 5 verifies against the source before
  designing reference updates]. Renaming or moving a
  pack/song folder — case included — orphans scores under the old
  path. They are retained, so restoring the path restores them, but a
  rename that does not also update `Stats.xml` (closed-game only;
  plain `Stats.xml` wins over `.gz` on load regardless of timestamps,
  and signing, when enabled, is a two-link chain an external edit
  invalidates), favorites, playlists, and course entries silently
  loses user data. Rename/move is therefore the highest-blast-radius
  operation in the domain, well above deletion, which is why it sits
  at stage 5 and not earlier.
- **Orphan detection is the dangerous part, not deletion.** A song
  path must never be derived from a cache filename
  (`Songs/A_B/C` and `Songs/A/B_C` collide on `Songs_A_B_C`, and the
  index key's `=` removal is not reversible either; `#SONGFILENAME`
  inside a readable cache file is the identity). The scan must test
  the full mount model — user tree, additional song folders,
  `Packages` ZIPs — or every ZIP song reads as an orphan, which ties
  #348's mount modelling in as a dependency or an explicit refusal
  case. It must refuse when a configured root is missing: an unplugged
  drive looks empty, and mass "orphans" almost certainly mean a
  missing mount, not a cleanup opportunity. A folder kept with its
  simfile deleted is a *ghost*, a separate category from orphan, and
  Reload does not always remove one: music without a chart file can
  remain as a blank song.
- **Pack.ini is the safest metadata surface** [INFERRED from the
  reconnaissance; not established by either scouting report] —
  believed never cached, taking effect at next load even with a valid
  cache; stage 4 verifies before relying on it. Simfile metadata is
  the opposite [INFERRED, same status]: SSC/SMA/SM/DWI priority means
  editing the wrong file changes nothing, and FastLoad means even the
  right edit is invisible until Reload or cache deletion.
- **Write-placement ceiling:** writing by OS path into a lower-ranked
  mount produces a file shadowed on read. Any write decision is wrong
  without mount-model fidelity, so a plan must state which physical
  copy it writes and refuse when it cannot establish that the game
  will read that copy.

### 2.3 The scouting reports, and what they do and do not establish

Two book reports were commissioned before drafting, deliberately given
to models with fewer usage constraints, with audit by Claude and/or
Muse to follow. Their load-bearing claims, as this proposal uses
them:

- **Favorites are theme-owned and rewritten whole** (Grok, Simply Love
  v5.9.0 pin). The theme rewrites `favorites.txt` immediately on every
  add/remove favorite, and again — normalized, with a `---` header
  ensured and **songs re-sorted by display title within each
  section** — whenever the music-wheel favorites generator runs, on
  Select Music entry and on profile set. There is no profile-save
  hook batching favorites; an earlier reconnaissance statement that
  Simply Love rewrites favorites "at every profile save" is corrected
  by the pinned source read and this proposal cites the corrected
  timing. Consequences: external favorites writing is closed-game
  only; section order we write is durable (with degenerate exceptions: a
  headerless file gains a synthesized default section, section names
  containing `---` are mangled on rewrite, an empty file gets no
  header), intra-section song order is not; paths naming missing songs are preserved verbatim on
  rewrite (sorting last); add/remove matching is case-sensitive; no
  signing, hashes, or sidecars.
- **Playlists are never written by the theme** (Grok; ChatGPT-6's W5
  did not establish a playlist handler, and Grok's SortMenu
  inspection supersedes that non-finding). Simply Love
  lists `Playlists/*.txt` (profile) and `Other/Playlists/*.txt`
  (theme) and hands a path to the engine's Preferred-songs loader.
  Playlist creation is therefore the lowest-risk write surface in the
  theme: external creation is the intended model. The engine's
  Preferred parser grammar itself was not inspected in either report
  and remains [UNVERIFIED] beyond what Proposal 0034's reader already
  establishes.
- **Cache and write checks N1–N9, W1–W5** (ChatGPT-6, v1.3.0 source,
  nothing executed). Confirmed by source: per-song cache deletion
  safety, the `index.cache` wipe scope, hand-edited caches surviving
  Reload, the filename collision, orphaned caches persisting
  indefinitely, Stats pairing and signing, `Preferences.ini`
  whole-file rewrite, new-`.crs` safety with Reload required, and
  read-only-mount write refusal without fall-through. Qualified:
  ghost behaviour on Reload (above) and the 30-second directory
  listing expiry (visibility to a listing is not a course-list
  refresh). Still open as empirical checks: inspecting a real cache
  file's exact serialized form, and every in-game observation. This
  proposal treats source-confirmed claims as design inputs and the
  open empirical checks as named bounds (§4.8), not as facts.

## 3. The Decision: one safety architecture, staged features

**The umbrella decides the shared contracts once.** Toggle scope and
default, risk classes, the plan model, confirmation friction, backup
and audit formats, and the never-list are settled here. A stage that
merely consumes that infrastructure goes straight to implementation
with its issue as spec; a stage bringing its own format or
engine-fidelity question — playlist/favorites serialization (stage 2),
cache-removal rules (stage 3), rename reference-updating (stage 5) —
gets its own proposal citing this one. The rejected alternative,
designing safety per feature (scope C), guarantees four inconsistent
versions of the toggle, plan model, backup store, and audit log.

**The toggle is library-writing-only and defaults off** (owner,
2026-12-30). Course writing is not gated: it is shipped, it has its
own safety story (atomic writes, confirmations, Proposal 0043's
re-read backstop, in flight as PR #434 on this base), and a default-off switch over an existing feature
reads as a regression. Default off is the strongest form of the
2026-11-22 promise — the app remains read-only toward the
library — Courses excepted, as today — until the user opts in, and the first enable is a deliberate
moment where the risk classes can be explained. The cost, one
settings visit before playlist creation works, is accepted.

**Below the master switch, risk-class gates, with "enable all" as an
action** (owner, 2026-12-30). A user who wants playlists does not
thereby arm deletion. "Enable all" flips the class switches; it is
not a standing state, so a risk class added by a later stage arrives
disabled rather than armed unseen. Master off overrides every class
without erasing the class choices beneath it, so the master is a true
kill switch that can be flipped before handing the machine to someone
and flipped back without losing configuration.

**Every write is a plan.** Exact paths, counts, reference breakage,
and the engine-visible consequence, previewed before confirmation and
revalidated at apply time. One confirmation per plan, friction
scaling with risk class. This is the contract that makes stage 1's
read-only scan the same object as stage 3's removal with the apply
step withheld, so the false-positive rate is exercised in the wild
before anything can delete.

## 4. Recommended Design in Detail

### 4.1 The toggle record

One settings key, `library_writing`, holding a versioned record:

```json
{
  "version": 1,
  "enabled": false,
  "classes": {
    "profile_text": false,
    "additive": false,
    "profile_data": false,
    "in_place": false,
    "structural": false
  }
}
```

The key is absent until the user first touches the setting, so a
settings file predating the feature stays without it and absence
means master off, all classes off. The shell emits the record on
every settings save once held, following Proposal 0042's carry-through
pattern, including verbatim preservation of a future-version record:
a record this version cannot read is preserved untouched and every
gate reads closed, never silently reset to defaults a later save
would then write over the user's real configuration. A malformed
record reads as all-closed and is reported, not repaired in place.
Class keys this version does not know are preserved on rewrite, so
downgrading and re-upgrading does not lose a class choice; a class
this version knows but the record omits reads closed. "Enable all"
writes every known class true in one settings save; it sets no flag
of its own. Turning the master off writes `enabled: false` and leaves
`classes` exactly as they were.

Degenerate forms are decided, following Proposal 0042's decoder
precedent: a version that is a non-bool integer greater than 1 is a
future record (preserved verbatim, gates closed, UI shows it as
unreadable-by-this-version with an explicit reset action that is the
only way to overwrite it); bool, float, string, zero, negative, or
missing version, non-bool `enabled` or class values, or a non-dict
`classes` is malformed (gates closed, reported, resettable the same
way). Unknown top-level keys are preserved on rewrite exactly as
unknown class keys are. Enable-all and the class switches are live
while the master is off — configuring classes before enabling is the
point of the kill-switch design — and every toggle change is saved
transactionally: a failed settings save leaves the gate state
unchanged and says so, never a UI showing enabled while the record
says otherwise. Already-open dialogs re-read gate state when they
next build a plan, which §4.3's fresh-gate revalidation enforces.

The settings UI is a dedicated Library writing dialog from the File
menu — there is no general settings dialog today, and Data paths'
Cancel semantics must not be inherited by a safety switch. It
presents the master switch first, the class gates
beneath it (disabled-with-reason while the master is off, showing
their preserved state), and "enable all" above the class list; the first-enable explanation
shows once per master off-to-on transition from a never-enabled
record, not on every re-enable. The
first master enable explains, in plain language, that the app will be
able to write to the library and that each class can be left off.

### 4.2 Risk classes

Five classes, by what a mistake costs, not by which button was
pressed:

| Class | Covers | Stages |
|---|---|---|
| `profile_text` | Creating/editing playlist and favorites text files in the profile directory | 2 |
| `additive` | Creating new files in the song library that overwrite nothing (new banner image under a fresh name, new Pack.ini); profile text files are `profile_text` only, never also additive | 4 |
| `profile_data` | Modifying profile data files: `Stats.xml` reference updates at stage 5; no stage writes `Preferences.ini` | 5 |
| `in_place` | Modifying or removing derived or existing content in place: cache orphan removal, metadata/banner edits, deleting a playlist or banner file, backup pruning | 2-4 |
| `structural` | Moving, renaming, or deleting song/pack folders — anything that changes virtual paths or removes source content | 5, 6 |

A plan declares every class it touches and requires each of them
(and the master) enabled; there is no class ordering and no
"highest" shortcut. Reference updates are gated by the file touched:
favorites/playlists `profile_text`, `Stats.xml` `profile_data`, and
course-entry updates `structural` — course writing alone stays
ungated (§3), but rewriting course entries as part of a rename is
part of the structural operation and is gated with it.
Stage 1 diagnostics require no gate: reading is not writing, and the
scan must be runnable by a user who never enables anything, which is
also what makes its reports trustworthy evidence before stage 3
exists. A disabled gate disables the feature's entry points
with a reason naming the setting, following the existing
disabled-with-reason precedent; it never hides them silently and
never prompts to enable as a side effect of clicking.

### 4.3 The plan model

A plan is a pure, inspectable value built before anything is written:

- **Operations**, each one of: create directory, create file (path, exact bytes, created exclusively — an existing destination is a refusal, never an overwrite),
  replace file (path, exact new bytes, expected current identity),
  recycle path, move path (source, destination). No operation kind
  exists for permanent deletion or for writing under `Cache/` except
  stage 3's per-song cache recycle, which is a recycle operation
  whose target confinement is stated in §4.7.
- **Targets in configured spelling** for display and confirmation,
  with containment and identity decided by realpath at revalidation,
  following `_validated_target`.
- **Counts and consequences** in user terms: files created/replaced/
  recycled/moved, references that will break or be updated (scores,
  favorites, playlists, course entries), and the engine-visible
  consequence ("the game will reparse these songs on next load",
  "favorites order within sections will be re-sorted by the theme").
- **Preconditions**: the gate state required, the mount-model facts
  relied on (which roots were present, which physical copy is
  written), and the expected identity of every existing target
  (SHA-256 of current bytes for files; size, modification time, and
  entry list for folders — size-and-mtime alone admits a same-size
  replacement).

Building a plan writes nothing. Applying a plan revalidates every
precondition immediately before the first mutation and revalidates
each operation's target, destination, confinement, and a freshly
read gate state immediately before that operation; a master or class
flipped off mid-apply stops the plan at the next operation as a
partial outcome. All backups for the whole plan are taken and
verified before the first mutation, so a backup failure is a
refusal, never a partial apply — gates still
enabled, roots still present, targets still the files the plan
described, destinations still absent where the plan requires absence
— and refuses whole, writing nothing, if any check fails. There is
no partial-apply-then-report for a failed precondition; a failure
*during* apply (a locked file, a full disk) stops at the failed
operation, reports exactly which operations completed, and the audit
log (§4.5) records the partial outcome as such. Plans are not
persisted across restarts in this umbrella: a plan is built, shown,
confirmed, and applied or discarded in one sitting. Persisting a
pending plan is a later design if a stage ever needs it, and it would
need its own proposal, because a stored plan revalidated days later is
a different safety object.

### 4.4 Confirmation friction

One confirmation per plan, showing the plan's counts, targets (or a
scrollable list when there are many), reference breakage, and
engine-visible consequence. Friction scales with class:

- `profile_text` and `additive`: a plain confirm naming what will be
  created or changed. Creating a brand-new playlist file that
  overwrites nothing may fold its confirmation into the creating
  dialog's own commit action, since the dialog already shows the
  name and contents; replacing an existing file may not.
- `in_place`: a confirm that names the count and the backup or
  recycle destination ("12 cache files will be moved to the Recycle
  Bin; the game will rebuild any it still needs").
- `structural`: a confirm that names the virtual-path consequence
  explicitly ("scores recorded under the old path will no longer
  match unless references are updated") and, for delete, the exact
  folder. A proportion circuit-breaker applies to bulk structural and
  cache-removal plans: a plan touching more than a stage-set fraction
  of the library refuses with an explanation rather than confirming,
  because mass effect almost certainly means a missing mount or a
  wrong root. The fraction itself is set by the stage proposal that
  first needs it (stage 3), not here.

Declining a confirmation writes nothing and discards the plan; a
declined, refused, or partially applied plan is never reusable —
retrying means building a fresh plan. A profile switch, path-setting
change, or library reload while a confirmation is open discards the
plan. Overlapping operations (parent and child targets, destination
inside source, source equal to destination, destination parent
absent) are invalid at plan build; a case-only rename and a
cross-volume move must be handled explicitly by stage 5's proposal
or refused. In a rename-with-reference-updates plan the move applies
before reference updates, so a partial outcome never leaves
references pointing at a path that was never created. After a
successful apply the shell refreshes the affected loaded state
(rows, favorites/playlist records, snapshot, manifest) or states
plainly that a reload is required; stale state is never presented as
current. No
confirmation is ever pre-answered by a previous one, and there is no
"don't ask again" for `in_place` or `structural`.

### 4.5 Backups and audit

**Backups before in-place edits.** Every `replace file` operation on
existing library content first copies the current bytes into a
central backup store under the app's config directory — never a
`.bak` sidecar in a song folder, where the game or a pack author
would trip over it — recorded in a versioned backup manifest: one JSON document
`backups/manifest.json` in the config directory, `{"version": 1,
"entries": [...]}` where each entry holds plan identifier, original
path in configured spelling, realpath, backup file name, UTC
ISO-8601 timestamp, SHA-256 of the backed-up bytes, SHA-256 of the
replacement bytes, and original file mode. Backup files are named
`<plan-id>-<index>.bak` inside `backups/`, created exclusively; a
name collision refuses the plan. Plan identifiers are
`<UTC timestamp>-<random suffix>` generated at plan build, unique
across restarts by construction. A malformed or future-version
manifest refuses every plan needing a backup and is preserved
untouched, never reset. The backup is written and verified before the replace
applies; if the backup cannot be written, the plan refuses. Recycle
operations need no backup copy: the Recycle Bin is the backup, which
is why deletion is recycle-only. Backup retention (how many, how old,
when pruned) is Q1 in §7; the umbrella pins only that pruning is
itself a plan under the `in_place` gate, never silent, never
automatic under any retention cap, and never prunes the most recent
backup of a file.

**Audit log.** Every plan that reaches apply appends JSON-lines records to
`library-writing-audit.jsonl` in the config directory: an intent
record before the first mutation (UTC timestamp, plan identifier,
classes, operations with targets, backup locations) and an outcome
record after (per-operation outcome, partial or complete). If the
intent record cannot be written, the plan refuses before mutating.
Concurrent instances append whole lines only; a torn final line is
tolerated on read and reported, never rewritten. The log is not separately
disableable — a user who enables library writing gets the record of
what it did — and it is never written under `Cache/` or anywhere the
game cleans. A plan that fails revalidation or is declined writes no
audit record, since nothing happened; the refusal is shown to the
user at the time. Audit records are the app's own state, in the same
category as settings: writing them is not library writing and is not
gated.

#Confinement is enforced by the write layer, not by feature goodwill:
every operation carries a confinement root supplied by the stage
(profile directory for stage 2, `Cache/Songs` for stage 3, the song
roots for stages 4-6), and the write layer refuses any target whose
realpath escapes its root, any target that is itself a link, and any
recycle not performed through the Proposal 0040 sink with its outcome
vocabulary (`recycled`, `refused`, `permanently-deleted`,
`no-confirmed-result`) mapped into the plan outcome — a
`permanently-deleted` result is a never-list violation reported as
such, never a success. Off Windows, where the sink's evidence is
weaker, stages 3 and 6 must state what outcome evidence they accept
before relying on it. The sink's existing contract is one validated
regular file; bulk cache recycle and folder delete generalize it
only as their stage proposals design and pin.

## 4.6 The never-list

Not offered at any friction level, in any stage, without a new
proposal amending this section:

- Permanent deletion of anything. Deletion is recycle-only, through
  the Proposal 0040 sink, disabled-with-reason when recycling cannot
  be evidenced.
- Deleting or editing `index.cache`, editing any cache file's
  contents, or regenerating a cache file.
- Writing tool state under `Cache/`.
- Writing to a profile, `Preferences.ini`, favorites, playlists, or
  song/pack folders — stages 2, 4, 5, and 6 alike — while the game
  is running, insofar as the app can detect it; where detection is
  impossible, the confirmation states the closed-game requirement
  plainly instead of pretending to enforce it. Per-song cache
  deletion (stage 3) is the one running-safe write, subject to
  reload and stale directory listings. How running-game detection
  works, if at all, is investigated at stage 2 and inherited by
  later stages; the umbrella pins only that the app must not claim a
  check it does not make.
- Editing signed `Stats.xml` without regenerating both signature
  links; in practice this means reference updating at stage 5 refuses
  a signed profile unless its proposal designs the re-signing.
- Writing into a `Packages/*.zip` in place.
- A write whose physical target the mount model cannot establish as
  the copy the game reads.

### 4.7 The stages, against this architecture

**Stage 1 — read-only diagnostics.** Orphan cache files, ghosts,
duplicate songs, broken references (favorites/playlists/course
entries naming absent songs), each as report rows with the evidence
for the classification. The scan tests the full mount model, refuses
to classify when a configured root is missing (reporting the missing
root instead), distinguishes ghost from orphan, and never derives a
path from a cache filename. Its orphan rows are the input from which a stage 3 plan is rebuilt
in the same sitting; plans are never stored (§4.3), and ghost,
duplicate, and broken-reference rows are report-only. No gate required.
Its classification states (unreadable cache, missing
`#SONGFILENAME`, the collision pair sharing one cache file,
case-variant paths, duplicate meaning, broken-reference matching
rules) need decisions of their own, so stage 1 gets a short proposal.
The infrastructure lands with stage 1's implementation PR — toggle
record and UI, write-layer module, plan types, backup store, audit
log — even though diagnostics themselves are ungated, so §6's
infrastructure pins have an owning PR and stage 2 is the first apply.

**Stage 2 — playlist and favorites editing.** `profile_text` only,
including a brand-new file and creating `Playlists/` when absent;
deleting a playlist file is `in_place`. Machine playlists
(`Other/Playlists/` in the theme) are out of scope. Stage 2 needs a
new order/section-preserving favorites parser — today's reader strips
lines into a set — and must decide what Proposal 0034's playlist
parser drops (blank lines, BOM, line-ending distinctions) rather than
inherit the loss silently. It must also verify the configured
`Stats.xml` really identifies a player profile before writing beside
it. Its own proposal decides
serialization through Proposal 0034's parser, section handling,
duplicate policy, and the favorites contract from §2.3: closed-game
only, section order durable, intra-section order re-sorted by the
theme, missing-song paths preserved, case-sensitive matching. The
engine Preferred parser's exact grammar must be verified there, not
assumed from the reader.

**Stage 3 — cache orphan removal.** This narrows the roadmap's
staged cache cleanup, which scans Song and Course folders: course
cache removal is excluded unless separately justified, and stage 1's
report replaces the staged scan-and-log (the report is exportable;
no log file is written into the library). The roadmap is amended in
this proposal's PR to say so. `in_place`. Rebuilds plans from a fresh stage 1 scan in the same sitting; per-song cache files only, recycled, never `index.cache`,
never course cache files unless its proposal separately justifies
them. Its proposal sets the proportion circuit-breaker, the
missing-root refusal, and the ZIP-mount rule (refuse to classify ZIP
songs as orphans while #348's mount modelling is incomplete, or
complete the modelling there).

**Stage 4 — metadata/banner edits.** `additive` for a new banner
under a fresh name, `in_place` for editing existing files, backups
mandatory. Pack.ini first (safest surface); simfile metadata only
with the priority-file and FastLoad-invisibility consequences stated
in the plan ("this change will not be visible until Reload").

**Stage 5 — rename/move.** `structural`. Reference-impact preview is
the feature: scores, favorites, playlists, and course entries under
the old exact-case path, with optional reference updating as separate
operations in the same plan, each gated by its own class. Reference updating states its search scope (which profiles,
machine profile included or not, which courses folders) in the
preview, handles `Stats.xml`/`Stats.xml.gz` pairing and `LastGood/`
explicitly, and signed profiles refuse per §4.6 unless designed.
ZIP-resident songs refuse stages 4-6 outright: no shadow copy is
written and the zip itself is never a delete target.

**Stage 6 — delete.** `structural`. Song/pack folders to the Recycle
Bin through the existing sink, with the reference breakage named in
the confirmation. Cache files left behind become stage 1 orphans,
which is correct and stated, not silently cleaned in the same plan
unless the user includes them.

### 4.8 Bounds and open empirical checks

Named, not hidden: a real cache file's exact serialized form has not
been inspected (N1); ghost and collision behaviour are source-derived,
not observed in game; the engine Preferred parser grammar is
unverified; running-game detection is undesigned; mount modelling for
ZIP packs is incomplete while #348 is open, and every stage that
classifies or writes must state its ZIP rule rather than inherit an
assumption. A stage proposal that needs one of these settled settles
it there, by execution or inspection, before building on it.

### 4.9 Component boundary

One new module owns the write layer: plan types and construction
helpers, gate checking against the toggle record, revalidation,
apply, backup store, and audit log. It is Tk-free below the
confirmation seam: features build plans and hand them to a shell-owned
confirm-and-apply service, mirroring how the builder reports through
constructor seams today. The one-sentence description: *given a plan
and the current gate state, it decides whether the plan may apply,
shows what it will do, and applies it exactly as shown or not at
all.* Feature stages own their domain logic (what an orphan is, how a
playlist serializes) and must not reach past the write layer to touch
the library directly; the write layer must not learn domain rules.
Settings ownership stays with the shell, which carries the toggle
record through every save (§4.1) and hands the write layer a gate
snapshot, not the settings dict.

Ground-clearing: theme 6 ("what should I play next") reads scores and
library state; nothing here changes what it reads, and the audit log
is not a score source. Proposal 0043's course writing is untouched
and ungated. Nothing here forecloses a later restore-from-backup
feature — the manifest is designed to make it possible — or a later
export bundle.

## 5. Alternatives Considered

**A. Narrow theme 5 as staged** (playlist creation and cache removal
only). Rejected by the owner in favour of B: it leaves rename, delete,
and metadata — the operations users most plausibly want from a
librarian — for a later theme that does not exist, and each would
then re-open the safety design anyway.

**C. One proposal per operation, no umbrella.** Rejected: the toggle,
plan model, backup store, and audit log are shared infrastructure,
and designing them four times guarantees four inconsistent versions.

**A single toggle with no classes.** Simpler settings surface, and
per-plan confirmations scaled by risk get most of the safety. Rejected
by the owner in favour of master plus classes with enable-all: the
user who wants playlists should not have to arm deletion to get them.

**Default on.** Playlist creation would just work. Rejected: the
"ensure the app isn't a threat to my library" guarantee would exist
only for users who go looking for the toggle, in the most dangerous
domain the app has.

**Gating course writing too.** One switch for "the app writes".
Rejected by the owner: course writing is shipped with its own safety
story, and retroactively switching it off reads as a regression.

**Persisted plans / a pending-operations queue.** Rejected for the
umbrella (§4.3): a stored plan revalidated days later is a different
safety object and needs its own design if ever wanted.

## 6. Test Plan

This proposal is docs-only; the pins below bind the stage
implementations. Each stage PR reports its mutations by name with the
failing test, per house practice.

- **Toggle record:** absence reads all-closed; master off preserves
  class choices across a settings round trip and an unrelated save;
  enable-all sets every known class and no flag; a future-version
  record is preserved verbatim through unrelated saves with gates
  closed; unknown class keys survive a rewrite; a malformed record
  reads all-closed and is reported. Mutation: emitting the record
  only when it changes (dropped by an unrelated save) must fail.
- **Gates:** each class's entry points disabled-with-reason naming
  the setting when master or class is off; stage 1 diagnostics run
  with everything off; a plan spanning classes requires each.
  Mutation: checking only the master must fail.
- **Plan/apply:** building a plan writes nothing (asserted against a
  temp tree); declining writes nothing; a precondition changed
  between build and apply (target modified, destination created, root
  removed, gate disabled) refuses whole with nothing written; a
  mid-apply failure reports completed operations exactly and audits
  the partial outcome. Mutations: applying without revalidation, and
  continuing past a mid-apply failure, must each fail.
- **Backup/audit:** a replace with an unwritable backup store refuses
  before touching the target; backup bytes equal pre-replace bytes
  and the manifest hash matches; audit records exist for applied and
  partial plans and for no declined or refused plan; no `.bak` file
  appears in any song folder. Mutation: backing up after the replace
  must fail.
- **Never-list:** no operation kind constructs a permanent delete, a
  cache-content write, or an `index.cache` target; stage 3 plans
  contain only per-song cache recycle targets under confinement.
- **Stage 1 classification:** orphan versus ghost versus
  missing-root refusal versus ZIP-song fixtures, including the
  `A_B/C` versus `A/B_C` collision pair classified by
  `#SONGFILENAME`, never by filename. Mutation: deriving the path
  from the cache filename must fail on the collision fixture.
- **Compound and degenerate pins:** a rename-with-reference-updates
  plan requires `structural` + `profile_text` + `profile_data` and
  refuses missing any one; bool/float/string/missing-version records
  and non-bool class values read malformed, a future record survives
  unrelated saves and only the explicit reset overwrites it;
  enable-all under master-off configures classes without enabling;
  create-file onto a destination created after build refuses;
  confinement escape, link target, and a recycle reporting
  `permanently-deleted` each refuse or report as violation, never
  success; the circuit-breaker refuses over its stage-set fraction
  of classified cache files and splitting the plan does not evade it
  within one sitting; signed-`Stats.xml` and ZIP-resident targets
  refuse; a torn audit final line is tolerated and reported.
- **Docs:** user guide and architecture map state the toggle, the
  classes, and each stage's scope truthfully as stages land, without
  claiming a later stage's behaviour; changelog per stage; proposals
  index names each implementation PR when it lands, not before; the
  roadmap theme 5 paragraph is amended in this PR (B ladder, scan as
  stage 1, course-cache narrowing) per its own "How this changes"
  rule.

Windows/Tk behaviour, Recycle Bin outcomes on real volumes, and
in-game consequences are unverified by this proposal and must be
stated as such in each stage PR, following the Proposal 0040
precedent.

## 7. Open Questions

- **Q1 — Backup retention.** Recommendation: keep every backup until
  the user prunes through a plan (§4.5), with the settings UI showing
  total backup size; no automatic expiry in the umbrella. Alternative:
  a count or age cap with the same never-prune-most-recent rule.
- **Q2 — Audit log retention and visibility.** Recommendation: keep
  indefinitely (records are small), viewable from settings, exportable
  as a file; no in-app editing or deletion short of deleting the
  config directory. Alternative: cap by size with oldest-first
  rotation, stated in the log itself and gated as an `in_place` plan.
- **Q3 — Where stage 1 diagnostics live in the UI.** Recommendation:
  a dedicated dialog from the main window, since its rows are plans
  in waiting and do not belong in the song table. This can also be
  settled in stage 1's short proposal without holding the umbrella.
- **Q4 — Running-game detection.** Recommendation: stage 2's proposal
  investigates detection (process name, lock files) and either
  implements a check it can stand behind or states the closed-game
  requirement in the confirmation; the umbrella pins only the honesty
  rule (§4.6).

---

*Written by Muse (Muse Spark 1.3). Owner decisions of 2026-12-30
(B-form scope, toggle scope/default/granularity, scan placement,
favorites inclusion, scouting first) are recorded in §§1 and 3.
Scouting claims are cited to the Grok and ChatGPT-6 book reports of
2026-12-30 and remain subject to audit; engine claims are from the
ITGmania v1.3.0 source (`8a3bf8884a`) and Simply Love v5.9.0
(`dd06138`) as those reports read them. Nothing here was run in the
game.*
