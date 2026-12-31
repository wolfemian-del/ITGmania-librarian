# Implementation Proposal: Library writing — the theme 5 safety architecture

| | |
|---|---|
| **Status** | Accepted 2026-12-31 |
| **Author** | Muse (Muse Spark 1.3) |
| **Date** | 2026-12-30 |
| **Base** | main `ab94f82` (Proposal 0043 accepted and merged as PR #432; its stage 1 implementation, PR #434, is in flight and does not overlap this document) |
| **Related** | Roadmap theme 5 "Library writing" (staged 2026-11-22, expanded to the B form by the owner 2026-12-30); Proposal 0018 (manifest walk); Proposal 0034 (playlist reading, whose parser preserves order, sections, and duplicates for this theme); Proposal 0040 (course management, whose Delete design is the house pattern for destructive operations); Proposal 0042 (settings-record carry-through precedent); issue #348 (ZIP packs, whose mount modelling bounds orphan detection). Scouting: Simply Love favorites/playlists write-safety report (Grok, 2026-12-30, Simply Love v5.9.0 pin `dd06138`; `docs/research/simply-love-favorites-playlists-write-safety-grok.md`) and cache/write open-checks report N1–N9, W1–W5 (ChatGPT-6, 2026-12-30, ITGmania v1.3.0 `8a3bf8884a`; `docs/research/theme5-cache-write-open-checks-chatgpt-6.md`); both are book reports to be audited, not facts this proposal may cite unexamined (§2.3). Both reports are committed in this PR so every reviewer reads the same text this proposal cites. |

---

## Revision 6 (2026-12-30, from Claude's Revision 5 lane and ChatGPT-6)

Revision 6 folds Claude's engine-fidelity lane on Revision 5
— the first lane to audit the terrain claims against the
v1.3.0 and Simply Love sources, including executing the
unmodified favorites handler — and ChatGPT-6's two Revision 5
P2s, which Claude endorsed. No Greptile re-trigger was spent.
Pruning's never-prune-most-recent rule now ranges over usable
backups only (`applied`, `.bak` present, hash verified), so a
stale, missing, or not-applied entry neither receives nor
confers that protection and cannot shield itself while the
older real backup is pruned (§§4.5, 6, 7). The theme favorite
toggle's damage is stated at its executed strength: its
unanchored `string.gsub` replaces every occurrence, so
toggling `Pack/Song` with only `OtherPack/Song` favorited
deletes that favorite and mangles the following line, and
stage 2 must warn whenever a favorited line ends with a
different installed song's `Pack/SongFolder` — only one of
the pair need be in the file (§§2.3, 4.7; the Grok report's
"first match only" line is corrected by an erratum in its
provenance header). Favorites and playlists are written
UTF-8 without a byte-order mark in stages 2 and 5, an
existing BOM is removed with the preview naming it, because
neither the theme nor the engine's Preferred reader strips
one (§§2.3, 4.7, 6). §4.9's recycle input gains the
availability query §4.3's preflight needs, and stage 1 pins
the off-Windows recycle adapter's accepted evidence, since
stage 2's playlist delete and the first backup prune recycle
before stages 3 and 6 (§§4.5, 4.7, 4.9, 6). A `pending`
entry whose plan's audit state cannot be established — log
unreadable, or a corrupt line with no outcome for that plan
— reads `unresolved`, never stale: absence means confirmed
absence (§4.5). Favorites matching is corrected: only the
theme toggle is case-sensitive, while the game and the app
match case-insensitively, so stage 2 finds lines as Proposal
0034 resolves them, removes every line naming the song with
them shown in the preview, and writes the folder's real
capitalization (§§2.3, 4.7). Terrain text is corrected
without design change: CRLF is converted by the wheel
generator before the toggle sees it, so preserving CRLF does
not survive the next Select Music visit; favorites are
closed-game because of the write race and stale in-game
list, not because the theme overwrites from memory (it
re-reads before every write); per-song cache deletion rests
on more than [INFERRED], with stage 3's in-game concurrency
check still owed; score identity's exact-case rule and
retained missing-song scores are [CODE]; the engine
Preferred grammar is no longer [UNVERIFIED]; W4's refusal
needs the read-only copy to outrank the writable trees; and
the `Packages/*.zip` claim is cited to its source rather
than to neither report (§§2.2, 2.3, 4.6, 4.8). ChatGPT-6's
P2s: a readable-but-not-durable intent's blocked plan-work
sub-operation records `not-attempted` explicitly, and
restorative `.bak` cleanup goes through the Proposal 0040
recycle sink like every other deletion, with its sink
outcomes mapped and a refused or unavailable recycle
defined (§§4.3, 4.5, 6). Every finding was checked against
the Revision 5 text and base code before folding; all
reproduced. The pre-push audit then closed the seams the
folds opened: stage 5 favorites matching is case-insensitive
like stage 2's, not exact-case like scores; restorative
cleanup's result vocabulary covers entry-removal failure
after a landed recycle, a cleanup failure stopping the
remaining cleanups as `not-attempted`, and `unconfirmed`
naming the `.bak` fate unknown beside an entry known to
remain; the off-Windows adapter pin includes a normal
return with the target still present; the favorites warning
is assessed on the post-edit file; pruning revalidates the
protecting backup at apply; and the terrain residue (W4's
condition in §2.3, the zip claim's source, executed-evidence
wording) is corrected.

## Revision 5 (2026-12-30, from ChatGPT-6 and Greptile on Revision 4)

Revision 5 folds ChatGPT-6's Revision 4 review (two P2s) and
Greptile's fresh trigger on Revision 4 (eight P2s; one duplicates
ChatGPT-6's gate-test P2), before Claude's lane. Outcome
precedence now states its exception in the precedence rule
itself: an unconfirmed operation or plan-work sub-operation
makes a plan indeterminate, while backup disposition/cleanup
for backups the plan itself took is restorative accounting,
reported per sub-operation beside the outcome and never moving
a library-unchanged plan out of no-change or a completed plan
out of complete on its own — and a confirmed backup-store
recycle is a confirmed operation mutation, so a prune whose
recycle lands but whose manifest-entry removal fails is partial
under the general rule, not only by example (§4.3).
`not-attempted` no longer includes the impossible case of a
sub-operation no intent record named; it is reserved for
intent-named sub-operations whose condition was not reached or
whose attempt a gate stop pre-empted, and the result vocabulary
gains `unconfirmed`, with resulting disposition `unknown`, for
a manifest write whose follow-up read also fails (§4.5). No
sub-operation proceeds on a torn or otherwise unreadable
intent: an ambiguous audit append is read back, a torn fragment
is terminated and the record re-appended once, and cleanup
proceeds only under a complete readable intent naming it,
with outcome results carrying the entry identity, condition,
and gate themselves so the outcome alone is auditable (§4.5).
Settings-UI hash reconciliation is an intent/outcome pair, not
a standalone record asserting a disposition before the manifest
replacement lands, and a dangling reconciliation intent
surfaces like a dangling plan intent (§4.5). The final fresh
gate and generation check runs before every due plan-work
sub-operation as well as before every operation, so a
missing-backup-entry-only prune cannot slip past a master-off
committed while its intent flushed, while restorative
accounting still closes after a gate stop (§4.3). A `pending`
entry whose plan has closed is read by that plan's outcome —
unresolved where the disposition update did not land for an
applied or unconfirmed replace, stale where the replace is
confirmed not applied — never left pending and prunable
(§4.5). §6's gate assertion includes the sub-operation-only
exception, §4.9 enumerates the write layer's constructor
inputs, and §6 pins each of these with stage labels and named
mutations. Every finding was checked against the Revision 4
text before folding; all reproduced.

## Revision 4 (2026-12-30, from ChatGPT-6 on Revision 3)

Revision 4 folds the single P2 in ChatGPT-6's Revision 3 review,
before Claude's lane: the manifest-reconciliation sub-operation
Revision 3 placed outside the plan operation list now has an
explicit place in the audit contract. The intent record lists a
plan's app-state sub-operations beside its operations — each
naming the backup/manifest entry it will act on, the condition
under which it runs, and the containing gate that authorizes it,
without becoming a library operation or acquiring a class of its
own — and the outcome record carries a result for every one of
them, so a missing-backup-entry-only prune with an empty
operation list still leaves an auditable record of which entry
it removed and whether that succeeded (§§4.2, 4.3, 4.5). The
boundary with the refused-plan rule is pinned explicitly: a plan
declined, or refused before any backup is taken and before any
sub-operation is performed, writes no audit record, while backup
cleanup or manifest reconciliation performed for a stopped or
refused plan runs only under an intent record naming it and is
closed by the outcome record — and if no such record can be
appended and is known not to have landed, the entry is left in
place and reported stale or missing for a later audited prune,
never removed unaudited to tidy a refusal (§4.5). The plan outcome vocabulary and the
confirmation counts are stated over sub-operations as well as
operations, so a failed entry removal cannot read as complete
by vacuity (§§4.3, 4.4), and §6 pins the empty-operation prune,
the stopped/refused cleanup, and the audit-append-failure
boundary with stage labels and named mutations. The finding was
checked against the Revision 3 text before folding; it
reproduced — §4.5's schemas named only operations with targets
and per-operation outcomes.

## Revision 3 (2026-12-30, from ChatGPT-6 and Greptile on Revision 2)

Revision 3 folds ChatGPT-6's Revision 2 review and Greptile's
re-trigger on Revision 2, before Claude's lane. Backup disposition
for an indeterminate replace is pinned: the backup and manifest
entry are retained and marked unresolved, never pruned until
reconciliation, while backups for never-attempted later replaces
are removed (§4.5). The operation table no longer mixes plan
operations with app-state sub-operations: recycling a `.bak` is
the `in_place` plan operation, and manifest reconciliation is a
sub-operation authorized by the containing plan's gate but
outside its operation list (§4.2). The Q2 audit-rotation
alternative is removed from the normative table; choosing
rotation would require an amendment defining its operation
against the append-only contract (§§4.2, 7). Per-song cache
deletion while the game runs is labelled [INFERRED], and stage
3's proposal must verify the concurrency assumptions before
§4.6's running-safe exception is unconditional (§§2.2, 2.3, 4.6,
4.7). Greptile's items fold in the same pass: the explicit reset
forces its write past the settings store's equality dedup
(`false` equals `0` in Python) and verifies it by fresh re-read,
and a failed settings re-read refuses the save rather than
merging an empty dict over an unreadable file (§4.1); an intent
record belonging to a still-running apply is in-flight, not
dangling (§4.5); reference repair refuses a new path that does
not resolve in the current mount model (§4.7); the Preferences
paragraph names the debug-overlay re-read exception (W2) without
treating it as a safe shared-editing surface (§§2.2, 2.3); the
theme favorites toggle's unanchored, LF-only matching — a suffix
path can match another song's line and a CRLF line does not
match at all — is named in the favorites contract stage 2 must
design around (§§2.3, 4.7); exiting during an apply stops the
plan at an operation boundary and records its outcome before
the window is destroyed (§4.3); an intent append whose result
is ambiguous is closed by an outcome record attempt, so a
refused plan does not surface as interrupted (§4.5); and the
recycle outcome mapping is completed, including
`no-confirmed-result` as indeterminate with a possible
never-list violation (§§4.3, 4.5). The pre-push audit then
pinned outcome precedence, the manifest entry's unresolved
state and its reconciliation, and the gate for a
missing-backup-entry-only prune plan, which has no library
operation to carry it. Every finding was checked against the
Revision 2 text and the base code before folding; all
reproduced.

## Revision 2 (2026-12-30, from ChatGPT-6 and Greptile's re-trigger)

Revision 2 folds ChatGPT-6's Revision 1 review and Greptile's
re-trigger on Revision 1, before Claude's lane. The two scouting
reports are now committed under `docs/research/` and cited by path
(§2.3). The substantive fixes: the mid-apply kill switch is made
achievable — toggle changes commit under a short settings lock, never
the apply lock, and a gate generation in the toggle record makes an
off-then-on flip observable to the apply loop (§§4.1, 4.3); that same
settings lock serializes every settings write carrying the record,
closing the unrelated-save race for the record itself rather than
narrowing it (§4.1); existing course files join the closed-game
restriction for stage 5 reference rewrites (§§2.2, 4.6); backup
coverage is stated target-based for every replace of an existing
user/game file, profile and course targets included (§4.5), and a
manifest entry whose backup file is missing is reconciled as
missing, never relied on (§4.5); an intent record is always closed
by an outcome record once written, so a plan refused at its first
operation leaves no dangling-intent crash warning (§§4.3, 4.5), and a
first-operation refusal with the target confirmed unchanged is
reported as no-change, not partial (§4.5); replacing a simfile or
audio file in place is `in_place`, recycling one is `structural`
(§4.2); a plan may create a pack directory and move a song into it
(§4.4); rename recovery is a reference-repair preview seeded by the
old-to-new path pair, not a re-run of the original move plan (§§4.3,
4.7); the regenerated-cache claim no longer cites N7, which does not
establish it, and per-song cache deletion is cited to the report's
conclusions separately from N9's orphan persistence (§§2.2, 2.3); Q3's
rationale no longer calls diagnostic rows plans in waiting (§7); and
§6 pins the allowlist boundaries, the forced settings interleaving,
the real kill-switch interaction, and the audit/backup failure paths.
ChatGPT-6's two copy-edit items were checked against the Revision 1
text and do not reproduce — the containment phrase occurs once, and
the §4.5 fragment is the end of the preceding sentence — so no text
changed for them. The pre-push audit then scoped the closed-game
course rule to stage 5 (the shipped builder is unchanged), pinned
apply responsiveness and the fresh-gate reader's disk re-read,
defined backup disposition on partial outcomes, completed the
outcome vocabulary, completed §4.2's table, pinned decoder
precedence, and corrected the remaining citation scopes.

## Revision 1 (2026-12-30, from ChatGPT-6 and Greptile)

Revision 1 folds the first panel round before Claude's lane, at the
owner's direction, so that lane starts from the corrected draft. The
substantive fixes: class switches and enable-all are live while the
master is off (§4.1, resolving a contradiction with the UI text); the
toggle record gains a persisted first-enable marker and a
concurrent-instance rule so an unrelated settings save cannot restore
a stale enabled state (§4.1); every operation kind has exactly one
risk class and one confinement root in a normative table (§4.2),
including reference updates outside the song roots; plan atomicity is
stated truthfully — precondition refusal before the first mutation
writes nothing, failure after it is a reported partial outcome with
recovery guidance and a refreshed view (§§4.3, 4.4, 4.9); a
cross-process apply lock, per-operation fresh gate reads, recursive
folder identity, and an orphan recheck at apply close the concurrency
and stale-preview gaps (§4.3); backup-manifest and audit-append
crash/concurrency semantics are defined, including dangling intent
records (§4.5); recycle outcomes include `failed` and backend
unavailability (§4.5); a plan may create `Playlists/` and then a file
inside it (§4.4); stage 5 reference preview uses the playlist
matcher's casefolded explicit entries and names `Pack/*` membership
changes (§4.7); stage 6 no longer offers same-plan cache cleanup
(§4.7); §2.2's governing fact is scoped to the verified persistence
domains with check IDs beside claims (§§2.2, 2.3); §5 What Does Not
Change is added per the proposal template; and the roadmap's stale
read-only-scan candidate entries are removed in this PR. The
pre-push audit then defined the apply sequencing (lock, revalidation,
backups, intent record, first library mutation), the lock's crash
remedy, per-row target-shape allowlists, and preflight timing for
known refusals, and scoped several claims the audit found overstated;
items the audit raised that belong to stage proposals (folder-digest
construction details, playlist filename validation, refresh-failure
handling, reference-preview normalization spelling) are named as
stage bounds in §4.8 rather than silently assumed.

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

The governing pattern in the persistence domains the scouting
reports actually inspected [CODE, reported; the reports
themselves executed nothing — Claude's Revision 5 lane later
executed the favorites handler, §2.3]:
**the inspected files are read into memory and rewritten whole at
save points — no merge on save** (`Profile::SaveAllToDir`
and `Profile::SaveStatsXmlToDir`, `PrefsManager::SavePrefsToDisk`;
checks W1, W2, §2.3). The one named re-read exception is
Preferences: the debug overlay can call
`PrefsManager::ReadPrefsFromDisk()` during a running session
(W2), deliberately re-reading an external edit — which does not
make `Preferences.ini` a safe shared-editing surface, since the
game can still save its in-memory state over it afterwards.
That is not a universal engine law: theme
`CustomSaveFunction` hooks can write files no inventory here
enumerates, and favorites are theme-owned with their own timing
(§2.3). The verdicts below are per file, each resting on its own
check:

- **Safe while running:** a new `.crs` (already shipped; an explicit
  Reload is still needed to load it; W3). Per-song cache-file
  deletion while running rests on more than inference
  [CODE, v1.3.0 `Song::LoadFromSongDir`, read in Claude's
  Revision 5 lane and re-read for this revision]: a missing
  cache file sets `use_cache = false` and the song reparses
  from source and rewrites its cache, and a cache load that
  fails because a stale directory listing said the file
  existed falls back to parsing the source simfiles. What
  remains unestablished is the runtime concurrency, not the
  rebuild mechanism: no dedicated check or executed test
  covers deletion racing a simultaneous load or cache write,
  and N9 establishes the distinct orphan-persistence
  mechanism, not runtime deletion safety (§2.3). Stage 3's
  proposal must still verify those concurrency assumptions
  in game before §4.6 treats this as an unconditional safe
  exception; until then the closed-game rule is the default
  it must displace.
- **Never while running:** profiles (`Stats.xml`/`Stats.xml.gz` per W1; `Editable.ini`/`Type.ini` per the report's §5.1 persistence inventory and `Profile::SaveAllToDir` sequence), `Preferences.ini` (W2; rewritten fresh
  from registered preferences; unknown keys and comments are dropped),
  favorites (theme-owned, §2.3 — not because the theme
  overwrites an outside edit from memory: it re-reads the
  file from disk before every write [CODE, reported, Grok's
  pin read], so an edit landing before that read is
  incorporated; the risks are the narrow race against a
  theme write and a stale in-game favorites list, which is
  reason enough to keep the rule), existing course files rewritten by
  stage 5's reference updates — W3 establishes only the new-`.crs`
  case, and whether rewriting an existing course while the game runs
  is safe is unchecked, so stage 5's rewrites are closed-game-only
  until its proposal verifies otherwise; the shipped builder's own
  existing-course editing is unchanged and not governed by this list
  (§§3, 5) — and `Packages/*.zip` in place (the
  zip index never expires; a replacement takes effect next launch
  only, and Reload never re-runs the zip walk) [CODE,
  v1.3.0 `MountTreeOfZips` in `StepMania.cpp`, called once
  from startup mount setup and from no Reload path, read for
  this revision after Claude's Revision 5 lane cited the
  architecture notes' write-side reference for it; neither
  scouting report establishes it, and §4.8 bounds the
  in-game observation].
- **Never write at all:** cache file contents (believed, and a hand
  edit survives Reload while the source directory hash is unchanged
  — an edited cache is a lie the game trusts),
  regenerated cache files (derived fields would be invented [INFERRED]; no N/W check establishes this, and N7 — hand-edited caches surviving Reload — is not evidence for it),
  `index.cache` as a targeted operation (N6; deleting it alone empties
  `Cache/`, `Cache/Songs/`, `Cache/Courses/`, and the image-cache
  directories at startup — a total rebuild, never presentable as
  targeted), and tool state anywhere under `Cache/` (the top level and the
  named cache directories are emptied on version change; a custom
  subdirectory may survive, which is not a foundation to build on).
- **Score identity is exact-case virtual path** [CODE,
  reported in Claude's Revision 5 lane: `SongID::operator<`
  compares the raw path]. Renaming or moving a
  pack/song folder — case included — orphans scores under the old
  path. They are retained [CODE, reported:
  `LoadSongScoresFromNode`], so restoring the path restores them, but a
  rename that does not also update `Stats.xml` (closed-game only;
  plain `Stats.xml` wins over `.gz` on load regardless of timestamps,
  and signing, when enabled, is a two-link chain an external edit
  invalidates), favorites, playlists, and course entries silently
  loses user data. Rename/move is therefore the highest-blast-radius
  operation in the domain, well above deletion, which is why it sits
  at stage 5 and not earlier.
- **Orphan detection is the dangerous part, not deletion.** A song
  path must never be derived from a cache filename (N5;
  `Songs/A_B/C` and `Songs/A/B_C` collide on `Songs_A_B_C`, and the
  index key's `=` removal is not reversible either; `#SONGFILENAME`
  inside a readable cache file is the identity). The scan must test
  the full mount model — user tree, additional song folders,
  `Packages` ZIPs — or every ZIP song reads as an orphan, which ties
  #348's mount modelling in as a dependency or an explicit refusal
  case. It must refuse when a configured root is missing: an unplugged
  drive looks empty, and mass "orphans" almost certainly mean a
  missing mount, not a cleanup opportunity. A folder kept with its
  simfile deleted is a *ghost*, a separate category from orphan, and
  Reload does not always remove one (N3): music without a chart file can
  remain as a blank song.
- **Pack.ini is the safest metadata surface** [INFERRED from the
  reconnaissance; not established by either scouting report] —
  believed never cached, taking effect at next load even with a valid
  cache; stage 4 verifies before relying on it. Simfile metadata is
  the opposite [INFERRED, same status]: SSC/SMA/SM/DWI priority means
  editing the wrong file changes nothing, and FastLoad means even the
  right edit is invisible until Reload or cache deletion.
- **Write-placement ceiling:** writing by OS path into a lower-ranked
  mount produces a file shadowed on read (W4: a read-only mount's
  existing course file refuses the game's own write with no
  fall-through to a writable tree — where the read-only copy
  outranks the writable trees; a writable copy ranked above
  it is a different configuration — and generalizing that
  refusal to every write target is [INFERRED]). Any write decision is wrong
  without mount-model fidelity, so a plan must state which physical
  copy it writes and refuse when it cannot establish that the game
  will read that copy.

### 2.3 The scouting reports, and what they do and do not establish

Two book reports were commissioned before drafting, deliberately given
to models with fewer usage constraints, with audit by Claude and/or
Muse to follow. Both are committed in this PR —
`docs/research/simply-love-favorites-playlists-write-safety-grok.md`
(Grok) and `docs/research/theme5-cache-write-open-checks-chatgpt-6.md`
(ChatGPT-6), verbatim below a provenance header — so the citations
below resolve inside the repo. Their load-bearing claims, as this proposal uses
them:

- **Favorites are theme-owned and rewritten whole** [CODE, reported;
  `Scripts/SL-FavoritesHandler.lua` `addOrRemoveFavorite` and
  `generateFavoritesForMusicWheel`, Grok's Simply Love v5.9.0 pin read]. The theme rewrites `favorites.txt` immediately on every
  add/remove favorite, and again — normalized, with a `---` header
  ensured and **songs re-sorted by display title within each
  section** — whenever the music-wheel favorites generator runs, on
  Select Music entry and on profile set. There is no profile-save
  hook batching favorites; an earlier reconnaissance statement that
  Simply Love rewrites favorites "at every profile save" is corrected
  by the pinned source read and this proposal cites the corrected
  timing. Nor does the theme overwrite an outside edit from
  memory: it re-reads the file from disk before every write,
  so the closed-game rule below rests on the write race and
  the stale in-game list, not on whole-file rewriting from
  memory (§2.2). Consequences: external favorites writing is closed-game
  only; section order we write is durable (with degenerate exceptions: a
  headerless file gains a synthesized default section, section names
  containing `---` are mangled on rewrite, an empty file gets no
  header), intra-section song order is not; paths naming missing songs are preserved verbatim on
  rewrite (sorting last); no
  signing, hashes, or sidecars. Case sensitivity splits three
  ways, and only one of them is the theme's: the toggle's
  add/remove matching is case-sensitive [CODE, reported,
  Grok's pin read], while the game's own song matching is
  not [CODE, reported in Claude's Revision 5 lane:
  `Song::Matches` uses `CompareNoCase`] and neither is the
  app's [CODE, base `ab94f82`: `apply_favorite_flags` in
  `library_sources.py` casefolds] — so a favorite typed with
  different capitals shows its star in game and app alike,
  and an app un-favorite requiring exact capitals would
  leave the star standing (§4.7). The theme's toggle is
  weaker than exact-line matching in a second, destructive
  way [RAN, reported in Claude's Revision 5 lane: the
  unmodified `SL-FavoritesHandler.lua` executed under Lua
  5.1 with stand-ins, not in game]: `addOrRemoveFavorite`
  removes by an unanchored `string.gsub`, which replaces
  every occurrence of `Pack/Song` followed by LF, not the
  first — Grok's report says "first match only", which is
  wrong, and an erratum in that report's provenance header
  records the correction. With only `OtherPack/Song`
  favorited, toggling `Pack/Song` reports "removed", deletes
  the OtherPack favorite, and mangles the line after it
  (`OtherPack/Song` and `Zed/Tune` become `OtherZed/Tune`);
  removing `Pack/Song` with both favorited damages the same
  way. Only one of the pair need be in the file. It is a
  theme bug the app cannot prevent, only warn about (§4.7).
  Its LF expectation is narrower than it first read: a CRLF
  line does not match the toggle's pattern [CODE, reported],
  but the wheel generator runs on Select Music entry first
  and rewrites CRLF to LF, after which the toggle works
  [RAN, reported, same execution] — so CRLF preservation by
  an external writer does not survive the next Select Music
  visit (§4.7). A byte-order mark breaks both files
  [RAN, reported, theme side; CODE, v1.3.0, engine side]:
  the theme reads a BOM-prefixed `---` header as a song,
  synthesizes a default section above it, and writes the
  junk line back; the engine's Preferred reader
  (`SongManager::SetPreferredSongs` through
  `GetFileContents`/`RageFileObj::GetLine`) never strips a
  BOM — `utf8_remove_bom` is called only by the CSV, lyrics,
  and INI readers — so a BOM-prefixed first song line is
  skipped and a first `---` header unrecognized [INFERRED
  from that read path]. The mark does not stay at the start
  of the file: once the theme has synthesized its default
  section above a BOM-prefixed header, the mark sits
  mid-file at the start of the old line, and a headerless
  BOM-prefixed song line ends up the same way [RAN,
  reported, Claude's Revision 6 approval lane, two wheel
  generations]. The app's own readers decode UTF-8-SIG
  [CODE, base `ab94f82`: `library_loader.py`], which strips
  only a leading mark, and `str.strip()` does not remove
  U+FEFF [RAN, reported], so a leading mark is invisible
  to the app while breaking the theme and engine, and a
  mid-file mark stays part of its line, unrecognized as
  header or song in app, theme, and engine alike. Stages 2 and 5 therefore write
  UTF-8 without a BOM and treat a U+FEFF at the start of
  any line — leading, or pushed mid-file as above — like
  the leading mark: removed, with the preview naming the
  removal (§4.7).
- **Playlists are not written by the theme in any inspected path**
  [CODE, reported, scoped to Grok's inspected files plus tree search;
  `SortMenu/default.lua` `AddPlaylists` and
  `SortMenu_InputHandler.lua`, Grok's read; ChatGPT-6's W5 did not
  establish a playlist handler, and Grok's SortMenu inspection
  supersedes that non-finding — W5 is not evidence for this claim]. Simply Love
  lists `Playlists/*.txt` (profile) and `Other/Playlists/*.txt`
  (theme) and hands a path to the engine's Preferred-songs loader.
  Playlist creation is therefore the lowest-risk write surface in the
  theme: external creation is the intended model. The engine's
  Preferred parser grammar was not inspected in either report,
  but it is not [UNVERIFIED]: Proposal 0034 records a v1.3.0
  read of `SetPreferredSongs`, re-read in Claude's Revision 5
  lane, and stage 2 designs against that record — including
  its BOM behaviour above — rather than re-deriving it.
- **Cache and write checks N1–N9, W1–W5** (ChatGPT-6, v1.3.0 source,
  nothing executed). Confirmed by source, by check, except where
  noted: per-song cache deletion safety while running —
  the report's untagged practical-conclusions table asserted
  it on the reparse-on-next-load mechanism with no dedicated
  check behind the runtime claim, and Claude's Revision 5
  lane then established the mechanism itself from
  `Song::LoadFromSongDir` [CODE, §2.2], leaving only the
  simultaneous-load/write concurrency and the in-game
  observation open; cited separately from N9, whose entry
  establishes orphan persistence, not deletion safety;
  stage 3 verifies the remainder, §2.2),
  the `index.cache` wipe scope (N6, `SongCacheIndex::ReadCacheIndex`),
  hand-edited caches surviving Reload (N7), the filename collision
  (N5, `SongCacheIndex::GetCacheFilePath`), orphaned caches
  persisting indefinitely (N9), Stats pairing and signing (W1,
  `Profile::LoadStatsFromDir`/`SaveStatsXmlToDir`), `Preferences.ini`
  whole-file rewrite on save (W2, `PrefsManager::SavePrefsToDisk`;
  the debug overlay's runtime `ReadPrefsFromDisk` re-read is
  W2's named exception, §2.2),
  new-`.crs` safety with Reload required (W3), course-cache
  staleness on overwrite (N8), FastLoad hiding a changed simfile
  until Reload (N4), and read-only-mount write refusal without
  fall-through (W4, `RageFileManager::OpenForWriting`). Qualified:
  ghost behaviour on Reload (N3, above) and the 30-second directory
  listing expiry (W3; visibility to a listing is not a course-list
  refresh). W4's refusal needs the read-only copy to
  outrank the writable trees (§2.2). Still open as empirical checks: inspecting a real cache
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
  "gate_generation": 0,
  "first_enable_explained": false,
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
`gate_generation` is a counter incremented on every committed change
to `enabled` or `classes`; it is what makes a mid-apply kill-switch
flip observable (§4.3), including off-then-on between operations,
which a fresh read of the switch values alone cannot see.
`first_enable_explained` records that the first-enable explanation
has been shown; it is set in the same save that first writes
`enabled: true`, so enable → disable → restart → enable does not
re-show it, and a record configured but never enabled still shows it
on the first enable. Class keys this version does not know are preserved on rewrite, so
downgrading and re-upgrading does not lose a class choice; a class
this version knows but the record omits reads closed. "Enable all"
writes every known class true in one settings save; it sets no flag
of its own. Turning the master off writes `enabled: false` and leaves
`classes` exactly as they were.

Degenerate forms are decided, following Proposal 0042's decoder
precedent, with decoder order pinned: version is judged first, so a
non-bool integer version greater than 1 is a future record
(preserved verbatim whatever its other fields hold, gates closed, UI
shows it as unreadable-by-this-version with an explicit reset action
that is the only way to overwrite it); bool, float, string, zero,
negative, or missing version is malformed. In a version-1 record,
missing or non-bool `enabled` or `first_enable_explained`, a
missing, bool, negative, float, or otherwise non-integer
`gate_generation`, missing or non-dict `classes`, or non-bool class
values is malformed (gates closed, reported, resettable the same
way). The explicit reset writes a fresh all-closed record at
`gate_generation` 0, under the settings lock and only against
the same unreadable record the dialog opened on — if another
instance changed it meanwhile, the reset refuses and reloads
like any toggle change. The reset write is forced past the
settings store's equality dedup and verified by a fresh re-read
before success is reported [CODE, base `ab94f82`:
`SettingsStore.save` in `library_stores.py` skips the write
when the new dict equals its baseline, and Python equality
treats a malformed `gate_generation: false` as equal to the
reset's `0`, so an unforced reset could report success while
the next fresh reader still sees the malformed record]. The
same forced, verified write applies to any committed toggle
save whose record differs from disk only in value types Python
equality conflates (`false`/`0`, `true`/`1`). Each committed toggle save that changes
`enabled` or `classes` increments the generation exactly once;
a save that changes neither does not increment it. Unknown top-level keys are preserved on rewrite exactly as
unknown class keys are. Enable-all and the class switches are live
while the master is off — configuring classes before enabling is the
point of the kill-switch design — and every toggle change is saved
transactionally: a failed settings save leaves the gate state
unchanged and says so, never a UI showing enabled while the record
says otherwise. Already-open dialogs re-read gate state when they
next build a plan, which §4.3's fresh-gate revalidation enforces.
Concurrent instances: every settings write is serialized under a
short cross-process settings lock, held only for the
read-modify-write of `settings.json` and never for an apply. The
lock is an OS advisory lock on a lock-file handle in the config
directory (released by the OS if the holder dies, so it cannot go
stale the way the §4.3 apply lock can), owner-counted in-process so
nested saves in one instance cannot deadlock against themselves, and
acquired with a bounded wait: a save that cannot get it fails and is
reported, leaving gate state unchanged, rather than hanging the UI.
This umbrella pins the lock's semantics; stage 1 chooses and pins
the platform implementation (`msvcrt`/`fcntl`) and the bounded-wait
value, and it lands with the infrastructure (§4.7). Under it, a save that is not itself a toggle
change re-reads the on-disk record and carries that verbatim —
including its absence — so saving a filter in one window can never
silently re-enable writing another window turned off, with no
read/write window left for the record itself: the re-read, the merge,
and the atomic whole-file write happen inside one lock hold.
Absence means confirmed absence only: a re-read that fails —
the file exists but cannot be read or decoded — refuses the
save, reported, with the file left untouched, rather than
merging an empty dict over it [CODE, base `ab94f82`:
`SettingsStore.load` returns `{}` for a missing file and for a
read or decode error alike, distinguished only by
`last_read_error`, so a merge that does not check it would
erase a gate record this version must preserve, future-version
records included]. The same refusal covers a toggle change
and the explicit reset: no settings write proceeds from a
failed re-read. Stage 1 pins how the refusal surfaces for
unrelated saves, whose current behaviour on an unreadable file
is to run on defaults; preserving the file is not optional. A
toggle change likewise compares the on-disk record with the one the
dialog opened on under the lock and refuses, reloading the dialog
state, if another instance changed it meanwhile; a committed change
writes the new record with `gate_generation` incremented. Crucially,
the toggle dialog does **not** write under the §4.3 apply lock: an
apply holds that lock for its whole run, and a kill switch that
cannot commit until the plan finishes is not a kill switch. Toggle
changes commit independently under the settings lock, and the apply
loop observes them through its fresh per-operation gate read (§4.3).
What the settings lock does not close is the pre-existing race on
*other* settings keys between instances, which §4.8 names as a bound
rather than claiming compare-and-swap the settings store does not
have for them.

The settings UI is a dedicated Library writing dialog from the File
menu — there is no general settings dialog today, and Data paths'
Cancel semantics must not be inherited by a safety switch. It
presents the master switch first, the class gates
beneath it — live and editable while the master is off, since
configuring classes before enabling is the kill-switch design; the
master alone decides whether any of them take effect — and "enable
all" above the class list, likewise live under master-off. The
first-enable explanation shows on the first off-to-on transition of
a record whose `first_enable_explained` is false, and not on any
later re-enable. The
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

Every operation carries exactly one class and exactly one
confinement root, assigned by this normative table — not by the
feature that built the plan:

| Operation | Class | Confinement root |
|---|---|---|
| Create `Playlists/` directory; create/replace playlist or favorites file | `profile_text` | profile directory |
| Recycle a playlist file | `in_place` | profile directory |
| Recycle a per-song cache file (stage 3) | `in_place` | `Cache/Songs` |
| Create a new file in a song/pack folder (banner, Pack.ini) | `additive` | song roots |
| Create a simfile | `structural` | song roots |
| Replace an existing song/pack file, simfile and audio included | `in_place` | song roots |
| Recycle a banner or other single file in a song folder, except simfile/audio | `in_place` | song roots |
| Recycle a simfile or audio file | `structural` | song roots |
| Recycle backup-store `.bak` files (pruning) | `in_place` | backup store |
| Create a pack directory to move into | `structural` | song roots |
| Move/rename a song/pack folder; recycle a song/pack folder | `structural` | song roots |
| Replace favorites/playlist references (stage 5) | `profile_text` | profile directory |
| Replace `Stats.xml` or `Stats.xml.gz` references (stage 5; exactly one payload exists after a game save, §2.3 W1, and the plan names which) | `profile_data` | profile directory |
| Replace course-entry references (stage 5) | `structural` | courses folders |

Recycling `favorites.txt` is not offered; stage 2 edits it in place
under `profile_text` and any future removal needs its own staging.
Each row also carries a target-shape allowlist the write layer
enforces: `profile_text` targets are `favorites.txt` or
`Playlists/*.txt` (or the `Playlists` directory itself) and nothing
else in the profile; `profile_data` targets are the Stats payload
only, never `Editable.ini`/`Type.ini`, and `LastGood/` is never a
target (stage 5 states how it treats the backup copy in its
preview); backup pruning targets `<plan-id>-<index>.bak` files only,
never `manifest.json` as a recycle target; stage 3 targets are regular
files directly under `Cache/Songs`; song-root single-file operations
target files directly inside a song or pack folder; a created pack
directory sits directly under a song root; move/recycle folder
sources are a pack folder directly under a root or a song folder
directly under a pack, never a root itself and never nested deeper;
course-entry replaces target `*.crs` files directly in a configured
courses folder. Replacing a simfile or audio
file in place at the same path is `in_place` — a stage 4 title or
artist edit must not demand move permissions — while recycling a
simfile or audio file is `structural`, since it removes the song in
effect; creating a simfile is likewise `structural`. Move destinations must be a pack folder under a song
root or a song folder under a pack, in the same or another root,
with the destination parent checked like any target; creating a new
pack directory to move into is a `structural` create-directory
operation in the same plan under §4.4's ordered exception.
App-state writes (lock, backup store, manifest, audit, snapshot
refresh) are not plan operations (§4.5); the table covers
library targets, which is the claim Revision 1 makes. Manifest
reconciliation is the worked example of the split: recycling a
`.bak` file is the `in_place` plan operation, while removing
its manifest entry — including removing a missing-backup entry
that has no file to recycle — is a non-library app-state
sub-operation performed as part of the prune plan under the
apply lock, authorized by that containing plan's `in_place`
gate while remaining outside the plan's operation list, so the
exact-one-class rule is never stretched over a manifest edit.
The same authorization covers the backup cleanup a refused or
stopped plan performs on its own entries (§4.5): it is part of
that plan, not a separately gated operation. Outside the
operation list is not outside the audit log: every such
sub-operation is named in the containing plan's intent record
and closed with a result in its outcome record (§4.5), which is
what makes a sub-operation-only plan auditable at all. Audit-log
rotation has no row: it is not an operation in §4.3's
vocabulary, and choosing Q2's rotation alternative would
require an amendment defining the operation, its target shape,
its audit-of-audit behaviour, and its recovery semantics
against §4.5's append-only contract (§7).
A plan's required-class set is exactly the union of its operations'
classes — plus, for a plan whose only work is an app-state
sub-operation, the containing gate stated in its preconditions,
so a missing-backup-entry-only prune still requires `in_place`
even though its operation list is empty — and it requires each
of them (and the master) enabled; there is no class ordering
and no "highest" shortcut. Reference updates are gated by the file touched:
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
- **App-state sub-operations**, the backup-manifest work the plan
  will perform as part of applying (§4.2), of two kinds:
  manifest-entry removal (a prune removing an entry whose
  `.bak` it recycled, or a missing-backup entry with no file to
  recycle) and backup disposition/cleanup — one for every
  backup entry the plan takes, deciding the state that entry is
  left in: retained `applied` for a confirmed-applied replace,
  retained `unresolved` for an unconfirmed one, or removed,
  `.bak` file and entry together, for a replace confirmed not
  applied, including never-attempted replaces of a stopped
  plan. Each sub-operation
  names the entry it acts on (the creating plan's identifier,
  the backup file name, and the original path in configured
  spelling), the condition under which it runs (a removal only
  where its corresponding recycle reports `recycled`, or, for
  a missing-backup entry, on revalidation alone; a disposition
  decided by whether its replace is confirmed applied,
  confirmed not applied, or unconfirmed), and the containing
  plan's gate state that authorizes it. The two kinds differ
  in what they are for, and §§4.3, 4.5 use the distinction
  throughout: manifest-entry removal is **plan work** — it is
  what a prune plan exists to do, and its failure or
  unconfirmed result moves the plan's outcome — while backup
  disposition/cleanup is **restorative accounting** for
  backups the plan itself took, closing the books on replaces
  already decided, and is reported beside the outcome without
  moving it. A sub-operation is not an operation: it has no
  class or confinement root of its own, and a plan whose
  operation list is empty may still carry sub-operations.
- **Targets in configured spelling** for display and confirmation,
  with containment and identity decided by realpath at revalidation,
  following `_validated_target`.
- **Counts and consequences** in user terms: files created/replaced/
  recycled/moved, backup-manifest entries that will be removed
  or reconciled — named as sub-operations, separately from the
  operation counts, so a sub-operation-only prune confirms as
  removing a manifest entry and changing no library file —
  references that will break or be updated (scores,
  favorites, playlists, course entries), and the engine-visible
  consequence ("the game will reparse these songs on next load",
  "favorites order within sections will be re-sorted by the theme").
- **Preconditions**: the gate state required, the mount-model facts
  relied on (which roots were present, which physical copy is
  written), and the expected identity of every existing target
  (SHA-256 of current bytes for files; for folders a recursive
  digest over relative paths, entry kinds, sizes, and file SHA-256s —
  a folder's own size and mtime do not change when a simfile inside it
  is edited in place, so anything shallower would let a pack deletion
  recycle edits the preview never showed). A stage 3 plan's
  preconditions additionally include the classification itself: each
  cache file's song is still absent across the current mount model
  at apply, so a song restored while the preview was open keeps its
  cache. A plan carrying sub-operations likewise revalidates the
  entry facts it relies on — the entry still present with the
  disposition the preview showed, its `.bak` still absent for a
  missing-backup-entry removal, an unacknowledged `unresolved`
  entry still not prunable — so a stale preview cannot remove
  an entry whose state has changed under it.

Building a plan writes nothing. Applying one leaves the app
responsive: apply runs off the UI thread or in chunks that return to
the event loop, and the Library writing dialog can be opened and a
toggle committed while a plan applies — the §6 kill-switch pin
exercises exactly that interaction in one instance, so a synchronous
apply that blocks the dialog does not satisfy this contract.
Exiting is part of the same contract [CODE, base `ab94f82`:
`LibraryApp._close_app` in `library_librarian.py` is the single
exit path and today cancels only the loader before destroying
the root]: an exit requested while a plan applies does not
destroy the window under a worker that may still mutate. It
either refuses with the running plan named, leaving the app
exactly as it was — before any exit-time geometry or settings
save — or requests a stop at the next operation
or plan-work sub-operation boundary and completes the exit only after the outcome record
is appended and the apply lock released; an operation already
in flight is never interrupted mid-mutation to hurry an exit.
Stage 1's infrastructure PR pins which of the two its shell
implements; a partial write abandoned without a recorded
outcome, or a worker writing after the window is gone, is not
an acceptable third outcome. A plan
is **not transactional**, and
the user-facing contract says so: what is guaranteed is that a
precondition failure found before the first mutation refuses whole
and writes nothing, while a failure after mutations have begun stops
the plan and reports a partial outcome exactly. Applying a plan
first takes a cross-process apply lock in the config directory
(`library-writing-apply.lock`, exclusive create, containing PID,
hostname, and start time; a second instance's apply refuses with
the holder named rather than interleaving) and holds it for the
whole apply, so two instances sharing a config directory cannot
both pass a target's identity check and then overwrite each other —
instances with different config directories pointed at one library
are outside this guarantee and §4.8 names that bound. A lock left
by a crashed apply is reported with its holder details and removed
only by an explicit user action in the settings UI after the
dangling-intent check (§4.5), never silently stolen and never
blocking forever without a remedy. The apply sequence is pinned:
lock, then revalidation of every precondition — gates still
enabled, roots still present, targets still the files the plan
described, destinations still absent where the plan requires
absence, stage 3 classifications still orphaned, and every known
refusal (signed Stats payload, ZIP-resident target, circuit-breaker
excess, recycle backend unavailable — for a plan that takes
backups as well as a plan with recycle operations, since
restorative cleanup recycles its `.bak` files through the
same sink, §4.5) decided here, before any
mutation, never discovered after a rename's move has landed — then
backups taken and verified, then the audit intent record appended
and fsynced, then the first library mutation. A failure before the
first library mutation refuses whole and writes nothing *to the
library*; backup files taken for a refused plan are removed with
their manifest entries under the same lock, as backup-cleanup
sub-operations named in the plan's intent record and closed in
its outcome record (§4.5), so no backup claims a replacement
that never happened — and where no complete readable intent
record naming the cleanup can be established in the log
(§4.5's append protocol), the entries are left and reported
stale rather than removed unaudited. Once the intent record is written,
an outcome record always closes it (§4.5) — including a refusal at
the first operation's final revalidation — so a refused plan never
surfaces at the next launch as a dangling intent; only a process
or machine stop between intent and outcome, or an outcome
append that cannot be established (§4.5's append protocol),
leaves one dangling, and the failed append is reported at
the time as well. It then revalidates
each operation's target, destination, confinement, classification
(stage 3 orphan status rechecked per operation, including roots
still present, so a song restored or a root unplugged mid-bulk
stops its cache file being recycled), and gate state read fresh
from the settings record on disk (never a snapshot taken at plan
build) immediately before that operation — and likewise
immediately before each due plan-work sub-operation, whose
entry facts (§4.3's preconditions) are revalidated at the same
point. The sub-operation check is not redundant with the
operation check: a missing-backup-entry-only prune has an
empty operation list, so a master-off committed while its
intent record was flushing would otherwise never be observed
before the entry removal, and an ordinary prune's entry
removals follow its recycles, so a switch flipped between a
recycle and its entry removal stops the removal and leaves a
missing-backup entry for a later prune. Restorative backup
disposition/cleanup is exempt from the fresh-gate check and
proceeds after a gate stop: the kill switch stops new plan
work, it does not strand the accounting for replaces already
decided or the removal of backups the plan itself took, which
only returns the backup store toward its pre-plan state. The apply records the
`gate_generation` it started under, and any later read whose
generation differs stops the plan at the next operation or due
plan-work sub-operation: a master or
class flipped off mid-apply — including off and back on between
operations, which the generation makes visible — latches the plan
off for its lifetime, and so does any other committed gate change,
which is the safe direction for a switch flipped while a plan runs.
The toggle change itself commits under the §4.1 settings lock,
independent of the apply lock this plan holds, so the user can
actually flip it mid-apply. A target changed under the plan, or a filesystem
failure (a locked file, a full disk) stops the plan at that
operation. The outcome vocabulary is closed, and it is stated over
operations and plan-work sub-operations, so an empty operation
list cannot make a plan complete by vacuity. A **confirmed
mutation** is any operation confirmed applied — a library,
profile, cache, or backup-store change alike, so recycling a
`.bak` in a prune counts exactly as recycling a cache file
does — or a plan-work sub-operation confirmed done. The
outcomes: **complete** (every operation confirmed applied and
every due plan-work sub-operation confirmed done),
**no-change** (stopped before any confirmed mutation),
**partial** (stopped with at least one confirmed mutation and
operations or due plan-work sub-operations remaining or
failed), and **indeterminate** (stopped with an operation's
or a due plan-work sub-operation's result unconfirmed).
Backup disposition/cleanup is restorative accounting, not
plan work, and the precedence rule states the exception
itself rather than leaving it to a later carve-out: any
unconfirmed operation or due plan-work sub-operation makes
the outcome indeterminate however many confirmed mutations
preceded it; partial requires at least one confirmed mutation
and no unconfirmed operation or plan-work sub-operation;
complete and no-change are decided by operations and
plan-work sub-operations alone. A backup-disposition or
cleanup sub-operation that fails or cannot be confirmed is
named per sub-operation in the outcome report and record,
beside the outcome class, and leaves its entry to §4.5's
unresolved/stale/missing reporting, without by itself making
a library-unchanged plan partial or indeterminate or a
completed plan partial — the outcome class describes the
library and the plan's due work, the sub-operation results
describe the manifest, exactly, beside it, and a report whose
backup accounting failed must say so in terms, never presenting
complete as though the accounting had succeeded. The
distinction that carries the weight is which manifest work
is the plan's purpose: a prune's manifest-entry removal is
plan work, so a missing-backup-entry-only prune whose entry
removal fails with the entry confirmed still present is
no-change, not complete, its removal unconfirmed is
indeterminate, and a prune whose `.bak` recycles land but
whose manifest-entry removal fails is partial under the
general rule — the confirmed recycle is a confirmed mutation
and due plan work remains — leaving the missing-backup
entries for reconciliation (§4.5); cleanup of backups a
refused or stopped plan itself took is restorative, so its
success does not move that plan out of no-change and its
failure does not move it into partial. A never-list-violation
flag — confirmed, or possible where a permanent deletion
cannot be ruled out (§4.5's recycle mapping) — can accompany
any outcome: a sole-operation `permanently-deleted` is
complete-with-violation, not success. The
outcome report and the audit log (§4.5) carry that outcome and name exactly
which operations and sub-operations completed, which did not, and the recovery guidance
for the resulting state — for a rename whose reference updates did
not all land, which references still name the old path and that the
stage 5 reference-repair preview — seeded by the old-to-new path
pair from the intent and outcome records (§4.5 pins what they carry),
not by re-running the original move plan, whose source no longer
exists — will find them (§4.7). A partial or indeterminate outcome
is never reported as "nothing changed" and never as success. Plans are not
persisted across restarts in this umbrella: a plan is built, shown,
confirmed, and applied or discarded in one sitting. Persisting a
pending plan is a later design if a stage ever needs it, and it would
need its own proposal, because a stored plan revalidated days later is
a different safety object.

### 4.4 Confirmation friction

One confirmation per plan, showing the plan's counts, targets (or a
scrollable list when there are many), reference breakage, and
engine-visible consequence; a plan carrying sub-operations
names them in the confirmation in their own terms — manifest
entries to be removed or reconciled — and a sub-operation-only
prune confirms as exactly that, with no library change implied
by an empty operation list. Friction scales with class:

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
  of its classified population — for stage 3, the classified cache
  files; the stage proposal names its denominator — refuses with an
  explanation rather than confirming, because mass effect almost
  certainly means a missing mount or a wrong root. The fraction, the
  denominator, and whether splitting a plan within one sitting can
  evade the breaker (and what sitting-scoped counting that would
  need, given plans are not persisted) are set by the stage proposal
  that first needs it (stage 3), not here.

Declining a confirmation writes nothing and discards the plan; a
declined, refused, or partially applied plan is never reusable —
retrying means building a fresh plan. A profile switch, path-setting
change, or library reload while a confirmation is open discards the
plan. Overlapping operations (parent and child targets, destination
inside source, source equal to destination, destination parent
absent) are invalid at plan build, with one ordered exception: a
create-directory operation may be the parent of a later
create-file operation or of a later move destination in the same
plan — creating `Playlists/` and then the first playlist inside it
is stage 2's first-use case, and creating a new pack directory and
moving a song into it is stage 5's; the directory's confinement and
class come from §4.2's table like any other operation (the pack
directory creation is `structural`, §4.2); a case-only rename and a
cross-volume move must be handled explicitly by stage 5's proposal
or refused. In a rename-with-reference-updates plan the move applies
before reference updates, so a partial outcome never leaves
references pointing at a path that was never created. After any apply that mutated or may have mutated anything,
library or manifest — complete, partial, or indeterminate,
and a no-change plan whose backup cleanup changed the
manifest — the shell refreshes the affected loaded state (rows, favorites/playlist
records, snapshot, manifest) or states plainly that a reload is
required; stale state is never presented as current, including
after a rename that landed while its reference updates did not. No
confirmation is ever pre-answered by a previous one, and there is no
"don't ask again" for `in_place` or `structural`.

### 4.5 Backups and audit

**Backups before in-place edits.** Every `replace file` operation on
an existing user/game file — song-library files, profile text
(`favorites.txt`, playlists), profile data (`Stats.xml`), and course
files alike; the rule is target-based, not limited to song content —
first copies the current bytes into a
central backup store under the app's config directory — never a
`.bak` sidecar in a song folder, where the game or a pack author
would trip over it — recorded in a versioned backup manifest: one JSON document
`backups/manifest.json` in the config directory, `{"version": 1,
"entries": [...]}` where each entry holds plan identifier, original
path in configured spelling, realpath, backup file name, UTC
ISO-8601 timestamp, SHA-256 of the backed-up bytes, SHA-256 of the
replacement bytes, original file mode, and a disposition —
`pending` when taken, then `applied`, `not-applied`, or
`unresolved` as the plan's outcome decides it below; the
disposition is what makes an indeterminate replace's backup
visibly different from an ordinary retained one. Backup files are named
`<plan-id>-<index>.bak` inside `backups/`, created exclusively; a
name collision refuses the plan. Plan identifiers are
`<UTC timestamp>-<random suffix>` generated at plan build
through the write layer's identifier generator (§4.9); a
collision with an existing backup name refuses the plan (above), and
stage 1 pins the suffix length so audit and acknowledgement identity
collisions are negligible rather than claimed impossible. A malformed or future-version
manifest refuses every plan needing a backup and is preserved
untouched, never reset. Manifest updates happen only under the
§4.3 apply lock and by atomic replacement (temp file in the store,
fsync, `os.replace`), so concurrent instances cannot lose each
other's entries and an interrupted update leaves either the old or
the new manifest, never unreadable JSON. A manifest
sub-operation is confirmed by re-reading the manifest after
the replacement: the intended state present (entry gone, or
entry carrying the intended disposition) confirms it, the
prior state still present confirms it failed, and a re-read
that fails, or a state that is neither, leaves it
`unconfirmed` with resulting disposition `unknown` (§4.5's
audit schema) — never guessed from the replacement call's
own success or failure alone, since `os.replace` can land and
then report, or fail after landing, exactly as an audit
append can. A backup file whose
manifest entry never landed is reported as an orphan backup, not
adopted silently. The mirror case is reconciled the same way: a
manifest entry whose `.bak` file is absent — a prune recycled the
file and the process stopped before the manifest replacement landed,
so atomic replacement left the old manifest intact — is reported as
a missing backup, is never relied on (existence and hash are
verified before any backup is used or counted), and its entry is
removable by a prune plan that finds nothing to recycle. The backup is written and verified before the replace
applies; if the backup cannot be written, the plan refuses. Backups
are taken for every replace before the first mutation (§4.3), so
their disposition is decided for every outcome, per replace and
not just per plan. A replace confirmed applied keeps its backup
and entry, disposition `applied`. A replace confirmed not
applied — refused at its final revalidation, failed with the
target confirmed unchanged, or never attempted because the plan
stopped earlier — has its `.bak` file and manifest entry removed
under the apply lock as a backup-cleanup sub-operation, named
with its result in the outcome record (§4.5's audit schema),
rather than stranded under the never-prune-most-recent rule
claiming a replacement that never happened. Restorative
cleanup deletes by the same route as every other deletion
in this architecture: the `.bak` file goes through the
Proposal 0040 recycle sink (§4.6's never-list admits no
internal-backup exception), before the entry, mirroring the
prune order below, so a failure between the two leaves a
missing-backup entry for reconciliation rather than an
orphan backup. The sink's outcomes map onto the
sub-operation result. `recycled` with the entry then
removed is `removed`. `recycled` with the entry removal
then failing, entry confirmed still present, is `failed`
with the entry retained — now a missing-backup entry,
since its `.bak` is confirmed gone — and with the removal
unconfirmed it is `unconfirmed` as below; either way a
later audited prune reconciles it. `refused`, `failed`
with the `.bak` confirmed present, or backend
unavailability is `failed` with the entry retained at its
disposition, reported stale or missing as its state reads,
retried by a later audited prune, never an unlink
fallback. A cleanup that `failed` or is `unconfirmed`
stops the remaining backup cleanups of that plan: each
not-yet-attempted cleanup records `not-attempted` (§4.5's
audit schema) with its entry retained and read thereafter
under the pending-entry rules — stale or missing where its
replace is confirmed not applied, exactly as a cleanup
that itself failed reads — so no entry is stranded by an
earlier cleanup's failure and none is removed after the
accounting has already reported a problem.
`no-confirmed-result`, `failed` with existence
unconfirmed, or `permanently-deleted` is `unconfirmed`:
the entry is known to remain — it is not removed on an
unconfirmed `.bak` fate — and what is unknown is the
`.bak` file's fate, recorded beside the entry's retained
disposition in the outcome record, with the possible- or
confirmed-never-list-violation flag the same outcome
carries for an operation (§4.5's recycle mapping below);
`unknown` there describes the file, is never written into
the manifest as a disposition, and the entry reads
thereafter under the pending-entry rules, stale or missing
as a re-read establishes. Because cleanup recycles, even a replace-only plan
depends on the Recycle Bin for its accounting: recycle
backend availability is therefore a preflight precondition
for any plan that takes backups, not only for plans with
recycle operations (§§4.3, 4.9), so unavailability refuses
before the first mutation rather than stranding cleanup
mid-plan; a refusal or failure that nevertheless occurs at
cleanup time is the `failed` case above, reported beside
the outcome, never silently permanent. This covers the later,
never-attempted replaces of a partial or indeterminate plan
exactly as it covers a no-change plan's. A replace whose result
is unconfirmed — the indeterminate case — keeps its backup and
entry with disposition `unresolved`: deleting it could destroy
the only known pre-replace copy of a file that may already have
been replaced. An unresolved entry is never prunable and never
counted as an ordinary retained backup until reconciliation
establishes it is no longer needed: the settings UI compares
the target's current SHA-256 against the backed-up and
replacement hashes the entry already carries — matching the
replacement means the replace landed and the entry becomes
`applied`; matching the backed-up bytes means it did not and
the backup is removable as not-applied; matching neither (a
third party has since changed the file, or the target is gone)
leaves it unresolved until the user explicitly acknowledges
the state, recorded in the audit log like a dangling-intent
acknowledgement, and it is prunable under the usual rules
only once that acknowledgement record is established in the
log. A hash-match reconciliation that changes an entry's
disposition outside a plan is an intent/outcome pair under
the apply lock, with its own record identifier, exactly
because a single record written before the manifest
replacement would assert a change that a failed replacement
or a process stop could then falsify, with nothing in the
log to flag it: the intent record names the entry, which
hash matched, and the disposition it proposes to move to —
proposed, not asserted — the manifest replacement follows,
confirmed by re-read as above, and the outcome record names
the result (`retained` with the resulting disposition,
`failed` with the disposition unchanged, or `unconfirmed`
with disposition `unknown`). No manifest change proceeds
unless a complete readable reconciliation intent is
established in the log (§4.5's append protocol); if it
cannot be, the disposition is left unchanged and reported,
never changed unaudited. A reconciliation intent with no
outcome and no apply running is dangling like a plan intent:
it surfaces in the settings UI naming the entry and the
proposed disposition, the entry is read as unresolved and
never prunable while it dangles, and it clears only by an
acknowledgement referencing the reconciliation identifier or
by a fresh reconciliation of the same entry, whose intent
names the dangling identifier it supersedes and whose
outcome, once appended, closes both. The outcome record names, per sub-operation, the
retained unresolved entries alongside the removed
never-attempted ones and the entries left `applied`, each with
its resulting disposition, so no backup entry a plan took is
left unaccounted for by its outcome. `pending` is a state with a lifetime, not a resting place:
an entry is legitimately `pending` only while its plan is in
flight. How a still-`pending` entry is read afterwards is
decided by its plan's audit state, so a disposition update
that failed or could not be confirmed cannot strand an entry
as pending forever, prunable by neither rule nor visible as
unresolved. Where the plan's outcome record exists, the
outcome's per-sub-operation result governs: an entry whose
replace is confirmed applied or unconfirmed, and whose
disposition sub-operation result is `failed` or
`unconfirmed` — the replacement landed, the manifest update
did not, or neither could be confirmed — is read as
unresolved, never prunable and never counted as an ordinary
retained backup, and is reconciled by target hash as above
(matching the replacement hash settles it `applied`, which
is exactly the state the failed update meant to record);
an entry whose replace is confirmed not applied and whose
cleanup `failed` or is `unconfirmed` is stale, or missing
where its `.bak` is gone, removable by a later audited
prune. Where the plan has a dangling intent, a crash after
the intent record may have applied any of its replaces, so
its still-`pending` entries are read as unresolved, none of
them stale-removable, each reconciled as above once the
intent is acknowledged. By contrast, a crash between a
manifest entry landing and the intent record leaves an entry
whose plan has no intent and therefore, by §4.3's sequence,
no library mutation: that entry is stale — reported on read
and removable by a prune plan, never silently adopted or
relied on. "No intent" there means confirmed absence, by
§4.1's own rule: where the audit log cannot be read, or
contains a corrupt line and no outcome record for that
plan, the entry's audit state is unestablished — a locked,
unreadable, or corrupted log looks exactly like a plan that
never started, after its replace may already have landed —
and the entry reads unresolved, never stale-removable,
until the log can be read or the state is acknowledged and
reconciled by target hash as above. An unreadable log must
not be read as "no intent". Recycle
operations need no backup copy: the Recycle Bin is the backup, which
is why deletion is recycle-only. Backup retention (how many, how old,
when pruned) is Q1 in §7; the umbrella pins only that pruning is
itself a plan under the `in_place` gate, never silent, never
automatic under any retention cap, never prunes the most recent
usable backup of a file, identity by realpath, and never prunes an
unacknowledged `unresolved` entry (above). "Most recent" ranges over usable
backups only — disposition `applied`, `.bak` present, hash
verified against the manifest: a stale, missing, or
not-applied entry neither receives that protection nor
confers it, so it cannot count as the newest backup and
thereby make the older real one prunable. The fixture that
pins it: plan 1 replaces a file, backup A holding version 1
as `applied`; plan 2 takes backup B holding version 2, the
current bytes, and stops before its intent record, leaving
B stale. B is removable by a prune plan and A is not,
although B is newer — B protects nothing and is protected
by nothing. An `applied` entry whose `.bak` is unreadable
or whose bytes no longer match its manifest hash is
likewise not usable and neither receives nor confers
protection. A prune plan revalidates the protecting
backup itself at apply — still present, still
hash-verified, still the most recent usable for its
realpath — not only the entries it removes, so a protecting
backup lost or corrupted after preview refuses the prune
rather than letting it remove the next-oldest usable copy
on stale facts. The never-prune-most-recent rule
does not substitute for reconciliation, since an unresolved
backup may not be the most recent usable one for its file.
An acknowledged `unresolved` entry is not usable, so it
carries no most-recent protection either, and once its
acknowledgement is established it is prunable even where it
is the only copy of the pre-replace contents — plausible
for favorites, which the theme rewrites on a Select Music
visit, so the target hash may match neither side through
no fault of the replace. The protection rule is not widened
for it; instead a prune plan's preview names every such
entry it would remove as acknowledged-unresolved and
possibly the only copy of the contents it holds, so the
confirmation that authorizes the prune shows that fact
rather than listing it as an ordinary retained backup.
A prune plan recycles the `.bak` files first and removes their manifest entries only for
recycles that report `recycled`, under the apply lock with the
atomic manifest replacement above; a partial prune leaves
confirmed entries for exactly the backups confirmed to
remain, any entry whose removal is `unconfirmed` named as
such in its outcome, and a crash between a recycle
and the manifest replacement leaves a missing-backup entry for the
reconciliation above, never a manifest claiming a usable backup
that is not there. Each entry removal is a sub-operation in the
prune plan's intent and outcome records (below), including the
missing-backup-entry-only prune, whose operation list is empty
and whose intent record therefore carries the removal as its
sole work, under the `in_place` gate its preconditions state
(§4.2).

**Audit log.** Every plan that reaches apply appends JSON-lines records to
`library-writing-audit.jsonl` in the config directory: an intent
record before the first mutation — library or sub-operation —
(UTC timestamp, plan identifier, classes, operations with
targets, backup locations, and the plan's app-state
sub-operations, each naming its kind, the backup/manifest entry
it acts on by creating plan identifier, backup file name, and
original path in configured spelling, the entry's disposition
when the intent is written — `pending` for a backup the plan
itself took, the previewed disposition for a prune entry —
the condition under which it runs, and the containing plan's
gate state authorizing it) and an outcome record after
(the §4.3 outcome — complete, no-change, partial, or
indeterminate, plus any never-list-violation flag —
per-operation outcomes, a result for every sub-operation the
intent named — each result self-contained, repeating the
sub-operation's kind, entry identity, condition, containing
gate, and intended disposition beside the result itself, so
the outcome record alone remains auditable even if its intent
line is later found torn or unreadable — and, for a move, its source and destination and
which references remain un-updated, so the intent and outcome
pair seeds reference repair, §4.7). The sub-operation result
vocabulary is closed: `removed` (the entry, and for backup
cleanup its `.bak` file, are confirmed gone), `retained`
(the entry remains, with its resulting disposition named —
`applied` or `unresolved` for a backup the plan took,
unchanged where a removal's condition was not met, as when a
recycle did not report `recycled`), `failed` (the
sub-operation was attempted and the entry is confirmed still
present, with its resulting disposition named), `unconfirmed`
(the sub-operation was attempted and its result could not
be established — for a manifest change, neither the
entry's presence nor its resulting disposition, the
manifest replacement and the confirming re-read both
having failed or the state found being neither the prior
nor the intended one, recorded with resulting disposition
`unknown`; for restorative cleanup, the `.bak` file's fate,
the entry known to remain at its named disposition and
`unknown` describing the file only, never written to the
manifest — never guessed either way), and `not-attempted` (a
sub-operation the intent named whose condition was not
reached — a removal whose recycle was never attempted —
whose attempt a fresh-gate or generation stop pre-empted
(§4.3), a backup cleanup a prior cleanup's `failed` or
`unconfirmed` result stopped (§4.5 above), or whose attempt
the intent's own durability pre-empted: a complete readable intent established by
read-back after an `fsync` failure authorizes restorative
closure only, so a due plan-work sub-operation it names —
the manifest-entry removal of a missing-backup-entry-only
prune is the case with no library operation beside it — is
blocked, not attempted, and records `not-attempted` with
the entry unchanged, the plan refusing no-change beside
its restorative results; in every case the entry's
unchanged disposition is named).
`not-attempted` has no other case: a sub-operation no intent
record named has no outcome record to carry a result, so
where no readable intent naming a cleanup can be established
the cleanup does not happen and the refusal is reported to
the user at the time, not recorded as a result. Every result
but `removed` names the entry's resulting disposition or,
for a manifest-change `unconfirmed`, `unknown`; a
restorative-cleanup `unconfirmed` names the retained
disposition and records the `.bak` fate as the unknown. A due
plan-work sub-operation whose result is `unconfirmed` makes
the plan indeterminate (§4.3), never folded into `removed`
or `failed`; an `unconfirmed` backup-disposition or cleanup
result is reported as such beside the outcome class, its
entry read thereafter under §4.5's pending-entry rules —
unresolved, stale, or missing as the outcome governs — never
assumed removed or retained. This schema
is what covers the degenerate plans: a
missing-backup-entry-only prune has an empty operation list,
and its intent and outcome records carry the entry removal as
the plan's sole named work and its result; a stopped or
refused plan's backup cleanup and manifest reconciliation are
sub-operations of that plan, named in its intent under their
conditions and closed with results in its outcome, not tidying
that happens off the record. If the
intent record cannot be established in the log, the plan
refuses before mutating, and no sub-operation — backup
cleanup included — proceeds on the strength of an intent
that merely may have landed: a short write can leave a torn
intent line that the reader rejects, and cleanup performed
under it would delete the backup and its entry with no
readable record naming either. The append protocol below
decides the ambiguous cases — a complete readable record
that landed before `fsync` raised is established by
read-back, but established is not durable: it authorizes
only the restorative closure of work already begun, never a
new library or plan-work mutation, so the plan refuses
before its first mutation with its cleanup performed under
that intent and closed by a no-change outcome naming the
actual results, and does not surface at the next launch as
an interrupted one; a torn fragment is terminated and the
record re-appended once, and a re-appended intent whose
`fsync` succeeds is durable and authorizes the plan
normally, while one established by read-back alone
authorizes cleanup only, as above; where no readable intent
can be established, no cleanup proceeds unaudited, the
entries are left stale, and the failure is reported at the
time. The same durability line governs a hash-reconciliation
intent: a manifest change requires a durable intent, and a
readable-but-not-durable one is closed by an outcome naming
`failed` with the disposition unchanged. Appends happen only under the §4.3 apply lock, as a single write of
one newline-terminated record at end-of-file, fsynced, so concurrent
instances cannot interleave records. Before appending, the writer
checks the file's final byte: a torn final line (an interrupted
earlier append, no trailing newline) is terminated with a newline
first, so the new record starts clean and the torn bytes remain a
separately reported corrupt line rather than poisoning the next
record. A torn line is tolerated on read and reported, never
rewritten. Every record carries its kind and identifier (plan
identifier, reconciliation identifier, or, for an
acknowledgement, the identifier it acknowledges), and the
append protocol for an append whose result is ambiguous —
the write or the `fsync` raised after some or all of the
record may have landed — is pinned: read back the log's tail
under the same lock hold; a complete readable record of that
kind and identifier establishes the append; a torn fragment
is terminated and the same record re-appended once, itself
subject to the same read-back; anything else — known not
landed, or still unreadable after the one re-append — is a
failed append, reported at the time, and whatever the record
was to authorize does not proceed on it; and an authorizing
record — a plan intent before a library or plan-work
mutation, a reconciliation intent before a manifest change —
authorizes that mutation only where its append and `fsync`
both succeeded, a record established by read-back after an
`fsync` failure authorizing restorative closure only, as
above. The protocol is the
same for intent, outcome, reconciliation, and acknowledgement
records: an outcome append that cannot be established leaves
its intent dangling for the reporting below, a reconciliation
intent that cannot be established leaves the disposition
unchanged, and an acknowledgement that cannot be established
leaves the dangling intent surfacing. An intent record — plan or hash-reconciliation —
with no outcome record is dangling
only when no apply is running: while the apply lock is held,
an unmatched intent is the normal in-flight state of the plan
holding it — opening the Library writing settings mid-apply
shows that plan as running, holder named, and offers no
acknowledgement or lock removal for it. With the lock free, an
unmatched intent means the process or machine stopped
mid-apply, and it is surfaced in the settings UI and at the
next apply's confirmation, naming the plan, its targets, and
its sub-operations' entries — a dangling sub-operation-only
prune names the manifest entry whose removal is unconfirmed,
exactly as a dangling move names its paths, and a dangling
reconciliation intent names its entry and proposed
disposition (§4.5 above) — so
the user can check the library and manifest state it may have left; it is
never silently treated as either success or failure. A lock
file present with no outcome is the ambiguous middle case —
holder possibly still running, possibly crashed — and is
reported as such with its holder details (§4.3), never
presented as a confirmed interruption while its holder may be
alive. The intent record is
fsynced before the first mutation (§4.3's sequence), so a crash
cannot keep the mutations and lose the intent. Once the user has
checked the named targets, the settings UI records an
acknowledgement record referencing the plan or reconciliation
identifier — or, for an unresolved entry acknowledged under
§4.5's hash-reconciliation rules, its creating plan
identifier and entry identity — appended
under the apply lock like every audit append — so acknowledging
while another plan applies waits or refuses with the holder named,
never interleaves; an
acknowledged dangling intent stops surfacing, and the log itself is
never edited to clear it. Once an intent record is written, the
outcome record is appended on every path that reaches a decision —
complete, partial, indeterminate, or refused at an operation's
final revalidation with nothing mutated — so dangling means the
process stopped or the outcome append itself failed, not that
a plan was refused. The log is not separately
disableable — a user who enables library writing gets the record of
what it did — and it is never written under `Cache/` or anywhere the
game cleans. The refused-plan boundary is explicit. A plan
that is declined, or that fails revalidation before any backup
is taken and before any sub-operation is performed, writes no
audit record, since nothing happened; the refusal is shown to
the user at the time. Once backups have been taken or a
sub-operation is due — backup cleanup for a plan refused after
its backups, manifest reconciliation for a stopped plan, the
entry removal of a sub-operation-only prune — the plan is
auditable work: no manifest entry is removed and no backup
cleanup is performed except under a complete readable intent
record, established in the log for the containing plan, that
names that sub-operation, and its result is named in the
outcome record closing that intent. A refusal that happens after backups are
taken but before the intent record — a later backup unwritable,
for instance — therefore appends its intent record naming the
cleanup sub-operations before performing them, and closes it
with a no-change outcome naming their results; no library
mutation follows, and a crash in between leaves a dangling
intent whose backups read `unresolved` until acknowledged and
reconciled, the safe direction. If no complete readable
intent record naming the cleanup can be established at all,
the cleanup does not happen and no outcome record is written
for sub-operations no intent named: the backup files and entries are left in place,
reported at the time and thereafter as the stale entries above,
removable by a later audited prune plan — never removed
unaudited to tidy a refusal, and never silently adopted. Audit records are the app's own state, in the same
category as settings: writing them is not library writing and is not
gated.

Confinement is enforced by the write layer, not by feature goodwill:
every operation's confinement root comes from §4.2's table (profile
directory, `Cache/Songs`, song roots, courses folders, backup
store), and the write layer refuses any target whose realpath
escapes its root, any target that is itself a link, and any target
with a link or reparse point in a component below the root — the
root itself may resolve through a junction, since a configured root
on a redirected drive is ordinary, and its realpath is then the
confinement boundary. Revalidation immediately before each
operation narrows but does not close the time-of-check gap against
a hostile concurrent filesystem change; the threat model excludes
an adversary swapping directories mid-apply, and §4.8 names that
residual rather than claiming it away. Any recycle not performed
through the Proposal 0040 sink is refused, and the sink's full
outcome vocabulary (`recycled`, `refused`, `failed`,
`permanently-deleted`, `no-confirmed-result`, and backend
unavailability raised as `RecycleUnavailable`) maps into the plan
outcome, per operation, so a bulk recycle that fails partway reports
what was recycled and what remains — a `permanently-deleted` result
is a never-list violation reported as such, never a success, and
every outcome other than `recycled` (`refused`, `failed`,
`no-confirmed-result`, `permanently-deleted`, backend unavailable)
stops the plan. Whether the stopped plan is reported partial depends
on what actually changed, and the mapping is pinned per sink
outcome [CODE, base `ab94f82`: `classify_outcome` in
`library_recycle_bin.py` returns `no-confirmed-result` whenever
the target is confirmed gone without recycle evidence — vetoed
or not — and `failed` only when the target is confirmed present
or its existence could not be told]. `refused`, or `failed`
with the target confirmed still present, is a confirmed
non-mutation for that operation: the plan is no-change if no
confirmed mutation (§4.3) preceded it, partial if one did.
`no-confirmed-result` — target gone, no evidence it reached
the Recycle Bin, a permanent deletion not ruled out — is
indeterminate with a possible never-list violation, never
no-change and never partial, however much of the plan preceded
it. `failed` with existence unconfirmed is likewise
indeterminate, with the same possible-violation flag.
`permanently-deleted` is a confirmed mutation and a confirmed
never-list violation. Backend unavailability mid-plan is a
confirmed non-mutation for that operation, reported by what
preceded it like `refused`. A confirmed recycle of a
backup-store `.bak` is a confirmed mutation like any other
operation's (§4.3), so a prune stopped after it — by a failed
or gate-stopped entry removal, say — is partial, never
no-change.
Backend availability is also a
preflight precondition (§4.3) — for any plan that takes
backups as well as any plan with recycle operations, since
restorative cleanup recycles too (above) — so unavailability is normally a
refusal before any mutation, not a mid-plan surprise. Off Windows the evidence is
weaker and the adapter is pinned at stage 1, not left to
stages 3 and 6: the first recycles this architecture
performs are stage 2's playlist delete and the first backup
prune (restorative cleanup earlier still), and the base
app's off-Windows backend, the top-level `send2trash`
function [CODE, base `ab94f82`: `delete_course` in
`library_course_management.py`], returns no outcome
vocabulary of its own — a normal return counts as recycled
there today, without checking the target actually went.
Stage 1's infrastructure proposal states what
outcome evidence the off-Windows adapter accepts for each
vocabulary row above (normal return with the target
confirmed gone, normal return with the target still
present — never `recycled` on the return alone — exception
with target present, exception with existence
unconfirmed, target gone without evidence) before any
stage relies on it; stages 3
and 6 then inherit that adapter rather than re-deciding it
for bulk and folder recycles. The sink's existing contract is one validated
regular file; bulk cache recycle and folder delete generalize it
only as their stage proposals design and pin.

### 4.6 The never-list

Not offered at any friction level, in any stage, without a new
proposal amending this section:

- Permanent deletion of anything. Deletion is recycle-only, through
  the Proposal 0040 sink, disabled-with-reason when recycling cannot
  be evidenced. Restorative backup cleanup is not an
  exception: its `.bak` files recycle through the same sink
  (§4.5).
- Deleting or editing `index.cache`, editing any cache file's
  contents, or regenerating a cache file.
- Writing tool state under `Cache/`.
- Writing to a profile, `Preferences.ini`, favorites, playlists,
  song/pack folders, or existing course files by a library-writing
  stage (stage 5's course-entry reference rewrites) — stages 2, 4, 5,
  and 6 alike — while the game is running, insofar as the app can
  detect it. The shipped course builder, new and existing files
  alike, is not governed by this list (§§3, 5). Where detection is
  impossible, the confirmation states the closed-game requirement
  plainly instead of pretending to enforce it. Per-song cache
  deletion (stage 3) is the one candidate running-safe write
  [rebuild mechanism CODE, §2.2; runtime concurrency
  unestablished], subject to reload and stale directory
  listings — and the exception is conditional: stage 3's
  proposal must verify the concurrency assumptions (a
  simultaneous load or cache write above all) before the
  exception is unconditional, and until it does, stage 3 plans
  carry the same closed-game requirement as every other stage.
  How running-game detection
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
rules) need decisions of their own, so stage 1 gets a short
proposal, which also owns the infrastructure landing with it —
settings-lock primitive, backup store, audit log — and pins their
platform details (§§4.1, 4.5).
The infrastructure lands with stage 1's implementation PR — toggle
record and UI, write-layer module, plan types, backup store, audit
log — even though diagnostics themselves are ungated, so §6's
infrastructure pins have an owning PR and stage 2 is the first apply.
Stage 1's proposal also pins the off-Windows recycle
adapter's accepted outcome evidence (§4.5), because stage
2's playlist delete, the first backup prune, and restorative
cleanup all recycle before stages 3 and 6.

**Stage 2 — playlist and favorites editing.** `profile_text` for
creating and editing, including a brand-new file and creating
`Playlists/` when absent (§4.4's ordered exception); deleting a
playlist file is `in_place` (§4.2's table is normative). Machine playlists
(`Other/Playlists/` in the theme) are out of scope. Stage 2 needs a
new order/section-preserving favorites parser — today's reader strips
lines into a set — and must decide what Proposal 0034's playlist
parser drops (blank lines, line-ending distinctions) rather than
inherit the loss silently; a byte-order mark is not its to
preserve (§2.3). It must also verify the configured
`Stats.xml` really identifies a player profile before writing beside
it. Its own proposal decides
serialization through Proposal 0034's parser, section handling,
duplicate policy, and the favorites contract from §2.3: closed-game
only, section order durable, intra-section order re-sorted by the
theme, missing-song paths preserved. Matching follows the
game and the app, not the theme toggle: only the toggle is
case-sensitive (§2.3), so stage 2 finds a song's lines the
way Proposal 0034 resolves them, removes every line naming
that song — duplicates and differently-capitalized spellings
alike — with each shown in the preview, and writes the
folder's real capitalization, so an un-favorite cannot leave
a star the game and app still show. The
app's own matching is whole-line, never the theme
toggle's unanchored pattern (§2.3): a suffix-colliding pair
(`Pack/Song` beside `OtherPack/Song`) must not let an edit hit
the wrong line. The warning stage 2 pins is wider than the
pair and is assessed on the post-edit file: whenever a
line the edit leaves favorited ends with a different
installed song's `Pack/SongFolder`, the preview warns that
the theme's own toggle can afterwards delete that favorite
and mangle the following line — only one of the pair need
be in the file, an edit removing that very line warns
about nothing, and the app cannot prevent it, only warn
(§2.3). Serialization is UTF-8 without a byte-order mark,
for playlists as for favorites, and a U+FEFF at the start
of any line is removed with the preview naming the
removal — not only a leading mark, since the theme's
synthesized header can have pushed one mid-file (§2.3) —
as no reader, theme, engine, or the app's, strips a
mid-file mark, and the app's reader hides a leading one
the other two choke on (§2.3); matching and missing-path
preservation are assessed on the line with any
line-initial U+FEFF removed, so un-favoriting removes
such a line as the song's own rather than preserving it
cleaned, and a missing path is preserved without its
mark, the removal preview-named as above. Stage 5's
reference rewrites of these files follow the same rule.
Line endings are likewise pinned there, with LF the default;
an existing CRLF favorites file is normalized to LF with
the change named in the preview — preserving CRLF is not
offered, since the wheel generator converts it on the next
Select Music visit regardless (§2.3), and a preserved form
would only misdescribe what the theme will do. The
engine Preferred parser's grammar is taken from Proposal
0034's v1.3.0 record (§2.3), not re-derived or assumed from
the reader.

**Stage 3 — cache orphan removal.** Its proposal first verifies
the running-game concurrency claim for per-song cache deletion
[rebuild mechanism CODE, concurrency unestablished, §§2.2,
4.6] — interaction with a simultaneous load
or cache write, and stale directory listings — and only a
verified claim earns §4.6's unconditional running-safe
exception; unverified, stage 3 is closed-game like the rest.
This narrows the roadmap's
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
the feature: scores under the old exact-case path (score
identity alone is exact-case, §2.2), favorites lines naming
the old path under the case-insensitive matching stage 2
uses (§4.7 stage 2 — every differently-capitalized line
found, shown, and rewritten to the new real capitalization,
never only the exact-case spelling), playlist explicit
entries under the playlist matcher's own rules
(casefolded, normalized — Proposal 0034's reader, not the score
identity rule), course entries, and `Pack/*` wildcard membership
changes when a song moves between packs, which are previewed as
consequences rather than rewritten, since the wildcard line itself
does not change; a pack rename, by contrast, changes `Pack/*` lines
themselves and they are reference operations like explicit entries.
Theme `Other/Playlists/` files and course `#SONGSELECT` GROUP
criteria are previewed as breakage even though stage 2 does not
write machine playlists. If reference updating is declined or a
needed class is off, the rename may still proceed only with the
un-updated breakage named in the confirmation; it never proceeds
silently. Optional reference updating is separate operations
in the same plan, each gated by its own class per §4.2. Reference updating states its search scope (which profiles,
machine profile included or not, which courses folders) in the
preview, handles `Stats.xml`/`Stats.xml.gz` pairing and `LastGood/`
explicitly, and signed profiles refuse per §4.6 unless designed.
Reference rewrites of favorites and playlist files write
UTF-8 without a byte-order mark and remove a U+FEFF at
the start of any line, leading or mid-file, with the
preview naming it, as stage 2 does (§§2.3, 4.7 stage 2).
ZIP-resident songs refuse stages 4-6 outright: no shadow
copy is
written and the zip itself is never a delete target. Reference
repair after a partial rename is its own preview, seeded by an
explicit old-to-new path pair (from the audit intent and outcome
records or entered by the user) and building a fresh reference-updates-only
plan; it does not require the old folder to exist and never re-runs
the move. It does require the new path to resolve: the repair
plan's preconditions include the new exact-case virtual path
naming a song present in the current mount model, revalidated
at apply like every other precondition, so a stale audit pair
or a mistyped manual pair cannot report success while pointing
references at a path the song has already moved away from — a
new path that does not resolve refuses the repair and names
the unresolved path, however well the reference files' hashes
still match. If the old path also still resolves, the preview
names that too, since the references are then ambiguous
between two present songs and updating them is a choice the
confirmation must show, not an assumption.

**Stage 6 — delete.** `structural`. Song/pack folders to the Recycle
Bin through the existing sink, with the reference breakage named in
the confirmation. Cache files left behind become stage 1 orphans,
which is correct and stated; they are never cleaned in the same
plan — at preflight they are not yet orphans, and folding them in
would bypass stage 3's `in_place` gate, orphan recheck, and
proportion circuit-breaker. Stage 3 cleans them afterwards, from a
fresh scan.

### 4.8 Bounds and open empirical checks

Named, not hidden: a real cache file's exact serialized form has not
been inspected (N1); ghost and collision behaviour are source-derived,
not observed in game; running-game detection is undesigned; per-song cache deletion
while running has its rebuild mechanism established [CODE,
§2.2] and its simultaneous-load/write concurrency
unestablished, and stage 3 verifies that remainder in game
before §4.6's exception is
unconditional; mount modelling for
ZIP packs is incomplete while #348 is open, and every stage that
classifies or writes must state its ZIP rule rather than inherit an
assumption; the confinement time-of-check residual against hostile
concurrent filesystem change (§4.5) is accepted, not solved;
instances with different config directories, the whole-file
settings race on keys other than the toggle record (§4.1; the
record itself is serialized under the settings lock), the settings
lock's platform implementation and bounded-wait value (stage 1 pins
them), the `Packages/*.zip` running-game claim's in-game
observation (§2.2, [CODE, reported]),
folder-digest construction details (entry
ordering, link and unreadable entries, hashing cost on a large
pack), nested links inside a recycled folder, playlist filename
validation, reference-entry normalization spelling on rewrite, and
refresh-failure handling are stage-proposal decisions named here so
no stage inherits them as assumptions. A stage proposal that needs one of these settled settles
it there, by execution or inspection, before building on it.

### 4.9 Component boundary

One new module owns the write layer: plan types and construction
helpers, gate checking against the toggle record, revalidation,
apply, backup store, and audit log. It is Tk-free below the
confirmation seam: features build plans and hand them to a shell-owned
confirm-and-apply service, mirroring how the builder reports through
constructor seams today. The one-sentence description: *given
a plan and the constructor inputs below, it decides whether
the plan may apply, shows what it will do, refuses whole if
any precondition fails before the first mutation, and
otherwise applies operations and their sub-operations in
order, stopping and reporting exactly where it stopped if one
fails.* It is not transactional and does not claim to be
(§4.3). The constructor contract is enumerated here, so stage
1 implements against it rather than inventing it: the
confirm-and-apply service is constructed with exactly these
inputs, and no others without an amendment to this section —

1. **Config directory** — the path under which the apply lock,
   backup store, and audit log live (§§4.3, 4.5); their file
   names are derived from it, not passed separately.
2. **Fresh-gate reader** — a callable that re-reads
   `settings.json` from disk on each call (briefly under the
   settings lock, or an atomic snapshot the stage 1 proposal
   pins) and returns the current toggle record,
   `gate_generation` included; not a snapshot and not the
   settings dict. Settings ownership stays with the shell,
   which carries the record through every save (§4.1).
3. **Confirmation seam** — a shell-owned callable that shows
   a plan's counts, targets, sub-operations, reference
   breakage, and engine-visible consequence (§4.4) and
   returns confirmed or declined, told the running-game
   state input 8 establishes so the confirmation can state
   the closed-game requirement honestly (§4.6); the write
   layer below it is Tk-free and never builds a dialog.
4. **Recycle sink and its availability query** — a callable
   performing one validated recycle through the Proposal
   0040 sink and returning its outcome vocabulary (§4.5),
   raising backend unavailability as that sink does, paired
   with a query reporting why recycling is unavailable, or
   that it can run, without performing one. The query is
   what §4.3's preflight decides backend unavailability on
   before the first mutation — a sink that can only raise
   when called cannot meet that contract — and the base app
   already has the seam [CODE, base `ab94f82`:
   `trash_unavailable_reason` in
   `library_course_management.py`, beside `delete_course`].
   The write layer never deletes by any other route,
   restorative backup cleanup included (§4.5).
5. **Mount-model provider** — a callable returning the
   current mount-model facts a plan's preconditions name
   (song roots and their presence, profile directory, courses
   folders, `Cache/Songs`, which physical copy a target
   resolves to, and, for a stage 3 plan, whether the songs
   its cache files name are present in the current model),
   fresh on each call, so revalidation and the
   stage 3 orphan recheck test the model as it stands at
   apply, not as it stood at plan build; the provider
   supplies facts, the write layer applies §4.2's table and
   §4.5's confinement to them, and neither learns the other's
   domain rules.
6. **Clock** — a callable returning the current UTC time, for
   audit timestamps, backup timestamps, and lock holder
   details.
7. **Identifier generator** — a callable returning a fresh
   plan or record identifier (§4.5's timestamp-and-suffix
   form, its suffix length pinned at stage 1), so audit,
   backup, and acknowledgement identity have one source.
8. **Running-game detector** (optional, default none) — a
   callable reporting whether the game is running, or none
   where detection is impossible or not yet designed (§4.6);
   with none, confirmations state the closed-game requirement
   plainly, and stage 2 supplying a detector fills this input
   rather than changing the constructor.

The apply outcome is returned to the shell, which owns
refreshing loaded state (§4.4); refresh is not a constructor
input, and neither is any feature's domain logic. Feature stages own their domain logic (what an orphan is, how a
playlist serializes) and must not reach past the write layer to touch
the library directly; the write layer must not learn domain rules.
An unreadable or malformed record, a generation mismatch, or
any required gate closed stops the plan before its next
operation or due plan-work sub-operation, so a switch flipped
mid-apply stops the plan (§4.3).

Ground-clearing: theme 6 ("what should I play next") reads scores and
library state; nothing here changes what it reads, and the audit log
is not a score source. Proposal 0043's course writing is untouched
and ungated. Nothing here forecloses a later restore-from-backup
feature — the manifest is designed to make it possible — or a later
export bundle.

## Alternatives Considered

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

## 5. What Does Not Change

- Course writing: ungated and unchanged as a feature, including
  Proposal 0043's scanner and backstop work in flight on this base;
  the one exception is stage 5 rewriting course entries as part of a
  rename, gated `structural` (§4.2).
- Reading: every existing read path, the snapshot and manifest
  formats, and stage 1 diagnostics with all gates off.
- Settings keys other than the new `library_writing` record and the
  settings file's location; the atomic-write machinery gains the
  §4.1 settings lock around its read-modify-write, which changes no
  key's meaning.
- The Proposal 0040 recycle sink's contract; stages consume it, and
  any generalization (bulk, folders) is designed in the stage
  proposal, not assumed here.
- Proposal 0034's playlist reading behaviour; stage 2 adds writing
  beside it and names any parser loss it cannot preserve.
- Theme 6's inputs: the read mechanism is unchanged and the audit
  log is not a score source; rename/delete deliberately change what
  score paths match, which is their stated consequence, not a
  side effect.
- Nothing is written to the library by this proposal itself; each
  stage lands separately, and removal of cache files remains
  unauthorized until stage 3's proposal.

## 6. Test Plan

This proposal is docs-only; the pins below bind the stage
implementations. Each stage PR reports its mutations by name with the
failing test, per house practice.

- **Toggle record:** absence reads all-closed; master off preserves
  class choices across a settings round trip and an unrelated save;
  class switches and enable-all are editable under master-off and
  leave the master off; enable-all sets every known class and no
  flag; the first-enable explanation shows once across
  enable → disable → restart → enable and still shows for a
  configured-but-never-enabled record; a future-version record is
  preserved verbatim through unrelated saves with gates closed;
  unknown class keys survive a rewrite; a malformed record reads
  all-closed and is reported, including a missing or non-integer
  `gate_generation`; every committed gate change increments
  `gate_generation` and no unrelated save does, and a no-op toggle
  save does not; an unrelated save in a second instance does not
  restore a stale `enabled: true`, forced at the settings lock's
  acquisition boundaries in both orders — toggle-off commits first,
  then the unrelated save; unrelated save commits first, then the
  toggle-off — with the off state surviving either way; a toggle
  change against a record changed since the dialog opened refuses
  and reloads; the explicit reset against a malformed
  `gate_generation: false` record actually rewrites the file —
  asserted by a fresh reader seeing the all-closed record, not
  by the reset's own report — and a save whose re-read fails
  (file present but undecodable) refuses with the file's bytes
  unchanged, for an unrelated save, a toggle change, and the
  reset alike; a settings save that cannot acquire the settings lock
  within its bound fails reported with gate state unchanged, and
  nested saves in one instance do not deadlock. Mutations: emitting
  the record only when it changes (dropped by an unrelated save),
  carrying a stale in-memory record into an unrelated save, writing
  settings without the settings lock, not incrementing
  `gate_generation`, resetting through the equality dedup
  unforced, and merging an empty dict after a failed re-read
  must each fail.
- **Gates:** each class's entry points disabled-with-reason naming
  the setting when master or class is off; stage 1 diagnostics run
  with everything off; every operation kind's class and confinement
  root match §4.2's table exactly, and a plan's required-class set
  equals the union of its operations' classes — no missing, no
  extra — plus, for a plan whose only work is an app-state
  sub-operation, exactly the containing gate §4.2 states, so
  the empty-operation missing-backup-entry-only prune requires
  `in_place` and an ordinary plan gains no class from its
  sub-operations; replacing a simfile in place requires `in_place` and not
  `structural`, recycling one requires `structural`. Target-shape
  allowlists are pinned by negative fixtures, each an
  otherwise-contained but disallowed target: `profile_text` reaching
  a non-playlist profile file, `profile_data` reaching
  `Editable.ini`/`Type.ini` or anything under `LastGood/`, stage 3
  reaching a nested or non-regular `Cache/Songs` target, a song-root
  single-file operation reaching below a song/pack folder's direct
  children, backup pruning reaching `manifest.json` as a recycle
  target, a missing-backup-entry-only prune refused with
  `in_place` off despite its empty operation list, a created
  pack directory at the wrong depth, recycling a
  root itself or a nested folder, and a course-entry replace
  outside `*.crs` directly in a courses folder.
  Mutations: checking only the master, assigning any operation an
  extra class, omitting the containing gate for a
  sub-operation-only plan, adding a class to an ordinary plan
  for its sub-operations, and enforcing confinement root
  without target shape must each fail.
- **Plan/apply:** building a plan writes nothing (asserted against a
  temp tree); declining writes nothing; a precondition changed
  between build and apply (target modified, destination created, root
  removed, gate disabled, stage 3 song restored) refuses whole with
  nothing written; a failure at each boundary of a
  rename-with-reference-updates plan reports the exact partial state
  and recovery guidance, refreshes or demands reload, and never
  reports "nothing changed" for a plan that mutated; a first
  operation refused with its target confirmed unchanged reports
  no-change, not partial, while an unconfirmed first-operation
  failure reports indeterminate, and an unconfirmed failure
  after confirmed mutations reports indeterminate, not partial;
  the kill switch is exercised
  through the real interaction — a plan applying while the toggle
  dialog commits master-off under the settings lock, not the apply
  lock — and stops the next operation, including off-then-on between
  operations via the generation change; the same kill switch
  stops a due plan-work sub-operation (first prune plan):
  master-off committed
  while a missing-backup-entry-only prune's intent record is
  flushing stops its entry removal (outcome no-change, result
  `not-attempted`, entry retained), master-off committed
  between a prune's `.bak` recycle and its entry removal
  reports partial and leaves the missing-backup entry, and in
  both cases restorative backup disposition/cleanup still
  closes the plan's accounting rather than stranding a
  `pending` entry; a second instance's apply refuses under the apply
  lock, and two instances replacing one file cannot both succeed; a
  simfile edited in place inside a pack folder changes the folder
  digest and refuses a stale delete plan; creating `Playlists/` and
  a first playlist inside it applies as one plan, as does creating a
  new pack directory and moving a song into it; reference repair
  after a partial rename builds from the old-to-new pair with the
  old folder absent, and refuses when the new path does not
  resolve in the current mount model even though every
  reference file still matches its expected hash; exiting
  during an apply either refuses with the plan named or stops
  it at an operation or plan-work sub-operation boundary with its outcome recorded and
  the lock released before the window is destroyed, asserted
  with a worker held between operations. Mutations:
  applying without revalidation, continuing past a mid-apply failure,
  reading gates from a build-time snapshot, comparing switch values
  without the generation, checking gates only before
  operations and not before due plan-work sub-operations,
  gating restorative accounting so a gate stop strands a
  `pending` entry, and folder identity by
  size-and-mtime must each fail.
- **Backup/audit:** a replace with an unwritable backup store refuses
  before touching the target; backup bytes equal pre-replace bytes
  and the manifest hash matches, asserted for a representative
  existing-file replace in each applicable class — playlist/
  favorites (`profile_text`), `Stats.xml` (`profile_data`), a course
  file (`structural` reference update), and a song file
  (`in_place`); concurrent manifest updates lose no
  entry and an interrupted update leaves readable JSON; a manifest
  entry whose `.bak` is missing is reported missing, never relied
  on, and removable by a prune plan; a replace whose result is
  forced unconfirmed after the write may have occurred — the
  replacement lands, then confirmation of it fails — retains
  its backup and manifest entry marked `unresolved`, a prune
  plan refuses that entry, and reconciliation by target hash
  resolves it each way (replacement hash, backed-up hash,
  neither with acknowledgement); in the same plan, backups for
  later replaces that were never attempted are removed and
  named in the outcome record, while confirmed-applied backups
  stay; a dangling intent's backups are likewise unresolved
  until acknowledged and reconciled, not stale-removable; audit records
  exist for applied and partial plans, an intent record is closed by
  an outcome record when the first operation then refuses — leaving
  no dangling intent at next launch — and no audit record exists for
  a declined plan or one refused before any backup is taken and
  before any sub-operation is performed, while a plan refused
  after its backups are taken appends an intent naming its
  cleanup sub-operations and an outcome naming their results;
  an audit-intent
  append or fsync failure refuses before the first library mutation,
  including the ambiguous case where the intent line landed
  complete and readable before `fsync` raised, which is closed
  by an outcome record naming the cleanup results and leaves no
  dangling intent — and, for a missing-backup-entry-only
  prune under that same readable-but-not-durable intent, its
  due entry removal blocked and recorded `not-attempted`
  with the entry unchanged and the outcome no-change, never
  performed on a non-durable intent and never left without
  a valid result — and
  backups and manifest entries taken for a pre-mutation refusal
  are cleaned up under that record; a short write leaving a
  torn intent line authorizes no cleanup until the fragment
  is terminated and a complete readable intent re-appended,
  and where that re-append also fails the backups and entries
  are left in place and reported stale, never removed
  unaudited and never recorded `not-attempted` in an outcome
  no intent named them in; an outcome record's sub-operation
  results name entry identity, condition, and gate
  themselves, asserted by reading the outcome alone with its
  intent line corrupted; opening the settings UI during a running
  apply shows its unmatched intent as in-flight with the holder
  named, not as a dangling interruption, and offers no
  acknowledgement for it; an append after a torn final line produces a readable new
  record and a reported corrupt line; a dangling intent record is
  surfaced at the next confirmation; a disposition update
  forced to fail after a confirmed-applied replace (stage 1
  infrastructure, exercised by stage 2's first applies and
  the first prune plan) — manifest
  replacement fails with the entry confirmed still `pending`,
  and separately replacement and confirming re-read both fail
  — closes the intent with the sub-operation result `failed`,
  respectively `unconfirmed` with disposition `unknown`,
  beside a complete outcome that names the failed accounting,
  and after a restart the entry is read as unresolved, never
  prunable and never pending-and-ordinary, until hash
  reconciliation settles it `applied`; a still-`pending`
  entry whose closed outcome confirms its replace not applied
  is read stale and prune-removable; a still-`pending` entry
  whose audit state cannot be established — the log
  unreadable, and separately a corrupt line with no outcome
  for its plan — is read unresolved and a prune plan refuses
  it, never stale-removable on an unread log; the pruning
  protection ranges over usable backups only, pinned by the
  two-backup fixture (§4.5): an `applied` backup A holding
  version 1 and a newer stale backup B holding the current
  bytes, where a prune plan may remove B and must refuse A,
  and likewise a missing-backup, a not-applied, and an
  `applied`-but-hash-mismatched or unreadable entry neither
  receive nor confer most-recent protection; an
  acknowledged `unresolved` entry, prunable once its
  acknowledgement is established and carrying no
  most-recent protection, is named in the prune preview as
  acknowledged-unresolved and possibly the only copy of
  the contents it holds, never listed as an ordinary
  retained backup; a prune whose
  protecting most-recent usable backup is removed or
  corrupted between preview and apply refuses at
  revalidation with nothing recycled;
  restorative cleanup recycles its `.bak` through the sink —
  asserted against a fake sink for every mapping: `refused`,
  `failed` with the `.bak` present, and backend-unavailable
  to `failed` with the entry retained and no unlink
  fallback; `no-confirmed-result` and existence-unconfirmed
  `failed` to `unconfirmed` with the possible-violation
  flag, the entry retained and `unknown` describing the
  file, never written to the manifest;
  `permanently-deleted` likewise with the confirmed flag; a
  landed recycle whose entry removal then fails to `failed`
  leaving a missing-backup entry, and whose removal is
  unconfirmed to `unconfirmed`; and a first cleanup
  `failed`, and separately `unconfirmed`, stopping the
  remaining cleanups as `not-attempted` with their entries
  retained and read stale or missing — and a plan taking backups
  refuses at preflight when the availability query reports
  recycling unavailable, before any backup is taken; a
  settings-UI hash
  reconciliation is an intent/outcome pair: intent naming the
  proposed disposition before the manifest replacement,
  outcome naming the confirmed result after, a forced
  manifest-replacement failure leaving the disposition
  unchanged with outcome `failed` and no record asserting the
  change, a stop between intent and outcome surfacing as a
  dangling reconciliation intent with the entry unresolved
  until acknowledged or superseded by a fresh reconciliation,
  and an unwritable audit log leaving the disposition
  unchanged; no `.bak` file appears in any
  song folder. Mutations: backing up after the replace, updating the
  manifest non-atomically, appending without the torn-line check,
  writing the intent before backups are verified, omitting the
  outcome record on a post-intent refusal, deleting an
  indeterminate replace's backup with the never-attempted ones,
  pruning an unacknowledged `unresolved` entry, listing
  an acknowledged one as ordinary in the prune preview,
  counting a stale, missing, not-applied, or
  hash-mismatched entry as the most recent
  backup, pruning without revalidating the protecting
  backup, reading a
  `pending` entry stale where its audit log is unreadable,
  cleaning up a `.bak` by unlinking instead of through the
  sink, proceeding with cleanup on a
  torn intent line, recording a sub-operation `not-attempted`
  where no intent named it, performing a due plan-work
  sub-operation under a readable-but-not-durable intent,
  folding an `unconfirmed` result
  into `failed` or `removed`, leaving a closed plan's
  `pending` entry read as ordinary or stale-removable where
  its replace applied, and asserting a reconciled disposition
  in a single record before the manifest replacement must
  each fail.
- **Sub-operation audit (stage 1 infrastructure — backup store
  and audit log land there, §4.7 — exercised end-to-end by
  stage 2's first applies and the first prune plan):** a
  missing-backup-entry-only prune, operation list empty,
  confirms as removing that manifest entry and changing no
  library file, requires `in_place`, and leaves an intent
  record naming the entry (creating plan identifier, backup
  file name, original path, disposition, containing gate) and
  an outcome record naming its result — `removed` with outcome
  complete when the entry goes, `failed` with outcome
  no-change, never complete, when the manifest replacement
  fails with the entry confirmed still present, and
  `unconfirmed` with disposition `unknown` and outcome
  indeterminate when the replacement and the confirming
  re-read both fail; a prune whose recycles land but whose
  entry removal fails reports partial under the general
  outcome rule — the confirmed `.bak` recycle is a confirmed
  mutation — and leaves exactly the missing-backup
  entries its outcome names `failed`, an `unconfirmed` removal
  named as such beside an indeterminate outcome; a stopped or refused
  plan's outcome carries a result for every sub-operation its
  intent named — later never-attempted replaces' backups
  `removed`, confirmed-applied entries `retained` as
  `applied`, an unconfirmed replace's entry `retained` as
  `unresolved`, a removal whose recycle did not report
  `recycled` `retained` with disposition unchanged, and any
  sub-operation the plan stopped before, or a gate stop
  pre-empted, `not-attempted` with disposition unchanged —
  with backup disposition/cleanup alone, failed or
  `unconfirmed` included, never moving a library-unchanged
  plan out of no-change or a completed plan out of complete,
  and the outcome report naming the failed accounting in
  terms; a sub-operation-only prune whose entry
  facts changed since preview (entry gone, `.bak` present
  again, entry since marked `unresolved` and unacknowledged)
  refuses at
  revalidation with no audit record and no entry removed; a
  dangling sub-operation-only intent surfaces naming the
  entry, not as an empty plan. Mutations: omitting
  sub-operations from the intent record, omitting a
  sub-operation result from the outcome record, recording an
  empty-operation prune complete when its entry removal
  failed, removing a manifest entry before a complete
  readable intent record naming it is established, cleaning
  up a refused plan's backups under a torn intent line,
  giving a sub-operation a class or operation-list entry of
  its own, and reporting a prune whose recycle landed and
  whose entry removal failed as no-change must each fail.
- **Write-layer boundary (stage 1 infrastructure):** the
  confirm-and-apply service is constructed with exactly
  §4.9's enumerated inputs — config directory, fresh-gate
  reader, confirmation seam, recycle sink and its
  availability query, mount-model
  provider, clock, identifier generator, and the optional
  running-game detector — exercised with fakes for each: gate
  state comes only from the reader, confirmation only through
  the seam, recycling only through the sink, recycle
  preflight decided by the availability query alone (a plan
  taking backups, with no recycle operation, refuses before
  any backup where the query reports unavailable),
  revalidation
  facts only from the provider, and with the detector absent
  the confirmation states the closed-game requirement rather
  than claiming a check; the off-Windows adapter's outcome
  evidence is pinned at stage 1 for each vocabulary row —
  normal return with target confirmed gone, normal return
  with target still present (never `recycled` on the return
  alone), exception with target present, exception
  with existence unconfirmed, target gone without evidence —
  before stage 2's first delete relies on it. Mutations: reading a settings
  snapshot instead of the fresh-gate reader, deleting by a
  route other than the sink, deciding recycle availability
  by attempting a recycle, and revalidating against
  build-time mount facts must each fail.
- **Never-list:** no operation kind constructs a permanent delete, a
  cache-content write, or an `index.cache` target — audit-log
  rotation included, which has no operation kind at all (§4.2);
  stage 3 plans contain only per-song cache recycle targets
  under confinement, and stage 3's running-game exception is
  pinned only once its proposal's concurrency verification
  exists, closed-game until then. The recycle outcome mapping
  is pinned for every sink outcome: `refused` and
  `failed`-with-target-present as confirmed non-mutation,
  `no-confirmed-result` and `failed`-with-existence-unconfirmed
  as indeterminate with a possible never-list violation, and
  `permanently-deleted` as a confirmed violation, each as sole
  operation and after a confirmed mutation.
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
  confinement escape, link target, link in a parent component below
  the root, and a recycle reporting `permanently-deleted` each
  refuse or report as violation, never success; a recycle reporting
  `failed` or raising backend unavailability mid-bulk reports what
  was recycled and what remains; stage 5 preview finds casefolded
  playlist entries, case-variant favorites lines naming the
  old path, and names `Pack/*` membership changes; a stage 6
  plan contains no cache-file operations; signed/ZIP/backend
  refusals land before a rename's move, asserted by the folder
  still being at the old path; a stale apply lock blocks with its
  holder named and the explicit removal path unblocks; a dangling
  intent surfaces once and stops after acknowledgement;
  favorites editing matches whole lines on a
  suffix-colliding pair (`Pack/Song` beside `OtherPack/Song`)
  without touching the wrong line, warns where a line the
  edit leaves favorited ends with a different installed
  song's `Pack/SongFolder` even where only that line is in
  the file — and does not warn where the edit removes that
  line — removes every line naming a song across duplicates
  and capitalizations with each shown in the preview and
  writes the folder's real capitalization, writes UTF-8
  without a BOM for favorites and playlists alike and
  removes a U+FEFF at the start of any line with the
  preview naming it — pinned on the two-generation shape,
  a BOM-prefixed header the theme has pushed below its
  synthesized default section and a headerless
  BOM-prefixed song line likewise, not only a leading
  mark (stage 5 reference rewrites likewise) — and
  normalizes an
  existing CRLF favorites file to LF with the change named,
  never by the theme toggle's unanchored pattern;
  the circuit-breaker refuses over its stage-set fraction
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
  a count or age cap with the same never-prune-most-recent-usable
  rule (§4.5).
- **Q2 — Audit log retention and visibility.** Recommendation: keep
  indefinitely, viewable from settings, exportable as a file; no
  in-app editing or deletion short of deleting the config directory.
  Records are small per operation but a bulk plan's record grows with
  its target count and paths may be sensitive, so the stage 1
  implementation quantifies growth and states what the UI exposes
  before this is settled. Alternative: cap by size with oldest-first
  rotation — which is not an operation in §4.3's vocabulary and
  has no row in §4.2's table, so choosing it requires an
  amendment to this proposal defining the rotation operation,
  its target shape, how the rotation itself is audited, and its
  recovery semantics against §4.5's append-only contract,
  including what happens to a dangling intent in a rotated-away
  segment. It is not implementable under the plan model as
  written, and no stage may invent it locally.
- **Q3 — Where stage 1 diagnostics live in the UI.** Recommendation:
  a dedicated dialog from the main window, since its rows are
  diagnostic report rows — only orphan rows can seed a freshly built
  stage 3 plan, and plans are never persisted (§§4.3, 4.7) — and do
  not belong in the song table. This can also be
  settled in stage 1's short proposal without holding the umbrella.
- **Q4 — Running-game detection.** Recommendation: stage 2's proposal
  investigates detection (process name, lock files) and either
  implements a check it can stand behind or states the closed-game
  requirement in the confirmation; the umbrella pins only the honesty
  rule (§4.6).

Accepted 2026-12-31 after Revision 6, with Claude approving
and ChatGPT-6 approving with no findings; no further panel
was run on the acceptance fold, at the owner's call. The
fold closes Claude's two small Revision 6 gaps: stages 2
and 5 treat a U+FEFF at the start of any line like the
leading byte-order mark — removed, preview-named, pinned
on the two-generation shape where the theme's synthesized
header has pushed the mark mid-file — since "remove the
existing BOM" read as covering only the start of the file
(§§2.3, 4.7, 6); and a prune preview names an acknowledged
`unresolved` entry it would remove as
acknowledged-unresolved and possibly the only copy of the
contents it holds, the usable-only protection rule
deliberately not widened for it (§§4.5, 6). Q1–Q4 above
stand as recommendations for the stage proposals that own
them, Q3 expressly settleable in stage 1's. Implementation
follows in stages, each under its own proposal against
this architecture.

---

*Written by Muse (Muse Spark 1.3). Owner decisions of 2026-12-30
(B-form scope, toggle scope/default/granularity, scan placement,
favorites inclusion, scouting first) are recorded in §§1 and 3.
Scouting claims are cited to the Grok and ChatGPT-6 book reports of
2026-12-30, committed at
`docs/research/simply-love-favorites-playlists-write-safety-grok.md`
and `docs/research/theme5-cache-write-open-checks-chatgpt-6.md`, and
remain subject to audit; engine claims are from the
ITGmania v1.3.0 source (`8a3bf8884a`) and Simply Love v5.9.0
(`dd06138`) as those reports read them, corrected where
Claude's Revision 5 lane re-read the sources and executed
the favorites handler under Lua 5.1 with stand-ins, and
again across two wheel generations in the Revision 6
approval lane (§2.3).
Nothing here was run in the game.*
