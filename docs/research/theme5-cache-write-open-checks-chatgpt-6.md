> **Provenance:** scouting book report by ChatGPT-6, 2026-12-30, delivered as a file by Ian; body below is verbatim as delivered, only this header added. Commissioned for Proposal 0044 (`docs/proposals/0044-library-writing.md` §2.3), which records which claims it relies on and their audit status.

# ITGmania v1.3.0 — Cache and Write-Side Open Checks
## Theme 5 scouting report: N1–N9 and W1–W5

**Prepared for:** Ian  
**Date:** 2026-12-30  
**Engine:** ITGmania v1.3.0 stable  
**Commit:** `8a3bf8884a`  
**Reviewer:** ChatGPT-6

---

## 1. Plain-language findings

The game maintains two quite different kinds of information:

1. **Song and course caches** are derived information used to avoid repeatedly parsing the original files. They are disposable, but the game does not always check whether they are still accurate.
2. **Profiles, preferences and other persistent settings** are held in memory while the game runs. When the game saves them, it generally writes the entire file from its in-memory copy, rather than merging changes made by another program.

This distinction matters considerably for a library-writing application.

### Practical conclusions

| Operation | Finding |
|---|---|
| Delete one song cache file | Safe; game rebuilds it from source |
| Delete one cache file while game runs | Safe, subject to reload and stale directory listings |
| Delete all `Cache/Songs/` | Safe; songs are reparsed |
| Delete `Cache/index.cache` | Triggers broader cache wipe |
| Edit an existing song cache | Unsupported; edits can survive Reload |
| Delete a song's simfile but retain its folder | Cache can keep the song visible |
| Delete an orphaned song folder | Its cache can remain indefinitely |
| Create a new `.crs` while game runs | Safe; explicit reload needed to load it |
| Overwrite an existing `.crs` | Cache can hide the change until Reload |
| Edit Stats.xml while game runs | Unsafe; subsequent save can overwrite the edit |
| Edit Preferences.ini while game runs | Unsafe; subsequent save can overwrite the edit |
| Edit signed Stats.xml externally | Requires regenerating its signatures |

**Most important design restriction:** An external writer should treat ITGmania's cache as read-only derived data. It should modify the original song/course files where appropriate and let the game rebuild its caches.

---

## 2. Method and evidence

Read in the required project order:

1. `itgmania-notes/INDEX.md` — revision `2026-12-29-a`.
2. `itgmania-notes/AGENTS.md`.
3. `ITGmania-notes/ARCHITECTURE.md` — particularly sections 4, 5 and 8.
4. `notes/itgmania_cache_format_spec.txt` — sections 7–12.
5. `notes/itgmania_write_side_reference.txt` — sections 1–7.
6. `notes/itgmania_course_format_reference.txt` — sections 11 and 20.6.
7. The relevant v1.3.0 engine source files.
8. Simply Love at the pinned commit `dd06138`, for the theme-specific part of W5.

The viewer's `AGENTS.md` and README were also read.

### What was executed

**Nothing was executed for this report.**

I did not build ITGmania, run the game, run a compiled harness, or execute Python tests.

There is an existing `[RAN]` result in `cache:7`: a previous source-derived C++ harness compiled the actual `SongCacheIndex::GetCacheFilePath` function with g++ 13.3.0 on Linux, with a Python 3.13.18 harness. That is prior evidence, not a test I performed during this report.

No claim below is presented as an in-game observation.

Evidence tags:

- `[CODE]` — directly established by source.
- `[INFERRED]` — consequence reasoned from source, not executed.
- `[UNVERIFIED]` — source or inspection does not settle the question.
- `[RAN]` — previously executed harness, identified explicitly.

---

# 3. Cache checks N1–N9

## N1 — Inspect one real per-song cache file

**Prediction:** A real cache file should contain:

- `#SONGFILENAME`, probably beginning with `/`.
- The `// cache tags:` block.
- `#HASMUSIC`.
- Particular line endings.
- `#STEPFILENAME` as the last tag in each chart's step-cache block.

**Verdict: OPEN as an empirical check; expected structure confirmed by source.**

[CODE] `NotesWriterSSC::WriteGlobalTags`, `NotesWriterSSC::Write`, and `Song::SaveToSSCFile` establish the cache serialization structure.

The cache is SSC-style text. It contains global metadata, cache-specific global tags, and one block per chart. The chart block includes its step-cache metadata and `#STEPFILENAME`.

[CODE] `Song::SaveToSSCFile` obtains the song directory and writes the cached song filename. The cache writer is not simply copying the original simfile.

[INFERRED] The leading slash in `#SONGFILENAME` follows from the virtual song-directory representation, but the exact serialized value has not been checked against a real cache file.

[UNVERIFIED] Actual line endings and the precise contents of a real-world cache remain unverified.

**Safe reliance for an external writer:**

- Treat cache files as SSC-like text, not as original simfiles.
- Read `#SONGFILENAME` as the song identity.
- Do not assume every cache file has identical contents or that its exact output can be reconstructed from the original simfile.
- Do not write cache files.

Source: `src/NotesWriterSSC.cpp` (`WriteGlobalTags`, `Write`); `src/Song.cpp` (`SaveToSSCFile`).

Notes: `cache:1–4, 10–11`.

## N2 — Inspect `Cache/index.cache`

**Prediction:** The file contains a `[Cache]` section, `CacheVersion=232`, and per-song directory-hash entries.

**Verdict: CONFIRMED.**

[CODE] `SongCacheIndex::AddCacheIndex` writes:

- Section `[Cache]`.
- `CacheVersion`, set to `FILE_CACHE_VERSION`.
- One entry per song path, containing the directory hash.

[CODE] `FILE_CACHE_VERSION` is 232 in `src/Song.cpp`.

[CODE] `SongCacheIndex::MangleName` removes `=` from the virtual path before using it as an INI key.

[CODE] The cache filename and index key are different identities:

- Cache filename: song directory with separators replaced by underscores.
- Index key: complete virtual song path, with `=` removed.

The index therefore preserves more path information than the cache filename for ordinary paths, but its own transformation is not perfectly reversible either.

**Safe reliance for an external writer:**

- Never assume the index key is a cache filename.
- Do not use the cache filename to reconstruct the song path.
- Do not delete or edit `index.cache` independently.
- Treat the index as game-owned derived data.

Source: `src/SongCacheIndex.cpp` (`AddCacheIndex`, `MangleName`, `GetCacheHash`); `src/Song.cpp` (`FILE_CACHE_VERSION`).

Notes: `cache:1, 7–9`.

## N3 — Ghost behaviour: folder retained, simfile deleted

**Prediction:** A song whose folder remains but whose simfile is deleted can continue appearing because its cache still exists. Reload should remove it.

**Verdict: PARTIALLY CONFIRMED; the prediction needs an important qualification.**

[CODE] `Song::LoadFromSongDir` checks for an existing cache before parsing the original song files.

With FastLoad enabled, it can load that cache without checking whether the original simfile still exists.

Consequently:

- On an ordinary restart with FastLoad enabled, the cached song can remain visible.
- Its chart metadata comes from the cache.
- The chart's actual note data is not stored in the cache; gameplay still needs the referenced original chart file.

[INFERRED] Selecting or playing a chart whose referenced simfile has disappeared will therefore fail when the engine attempts to obtain the missing note data.

**The Reload qualification:**

[CODE] `SongManager::Reload(false)` disables FastLoad for the duration of the reload. `Song::LoadFromSongDir` consequently takes the source-parsing path when the song-directory hash has changed.

However, deleting only the simfile does not guarantee that the song disappears.

If music remains in the folder but there is no chart file, the loader has a special path that creates a blank song for editing.

If neither a chart file nor music remains, the directory is ignored.

Therefore:

| Folder contents after deletion | Reload result |
|---|---|
| Music and other required assets remain, no chart file | Can remain as a blank song |
| No chart file and no music | Ignored |
| Original chart file remains under another supported filename | Depends on the loader's source-file discovery |

**Safe reliance for an external writer:**

A missing simfile is not equivalent to an absent song folder.

Distinguish:

- Cached ghost.
- Folder containing music but no chart.
- Folder that the engine will actually ignore.

Do not classify a folder as an orphan merely because its original simfile is missing.

Source: `src/Song.cpp` (`LoadFromSongDir`, `TidyUpData`); `src/SongManager.cpp` (`Reload`, `LoadSongDir`).

Notes: `cache:8–9`; `arch:5`.

## N4 — Change a meter in a copied simfile

**Prediction:** An ordinary restart may show the old meter; Reload should show the new meter.

**Verdict: CONFIRMED, with hash and reload-mode qualifications.**

[CODE] FastLoad is enabled by default. When enabled, `Song::LoadFromSongDir` uses an existing cache without checking the song-directory hash.

That means a changed meter in the original `.ssc` or `.sm` can remain invisible after an ordinary restart.

[CODE] With FastLoad disabled, the loader compares `GetHashForDirectory` with the stored index hash. If they differ, it reparses the source files and writes a new cache.

[CODE] `SongManager::Reload(false)` temporarily disables FastLoad and reloads songs and courses.

[CODE] The fallback theme's `OnlyLoadAdditions` default is false. Simply Love does not override it in the inspected pinned theme.

**Important limitation:**

The directory hash is not a cryptographic content hash.

It is constructed from directory and file metadata, including modification time and size. It is not a guarantee that every possible content change will be detected.

[INFERRED] If a modification leaves the metadata used by the hash unchanged, the engine may retain the old cache.

**Safe reliance for an external writer:**

- A normal restart is not a dependable refresh operation.
- Reload Songs/Courses is the appropriate refresh mechanism.
- Do not assume that every change is detected solely because a file was edited.
- Do not edit the cache to force a refresh.

Source: `src/Song.cpp` (`LoadFromSongDir`); `src/RageFileManager.cpp` (`GetHashForDirectory`); `src/SongManager.cpp` (`Reload`).

Notes: `cache:8`; `arch:5`.

## N5 — Cache filename collision

**Prediction:** These paths collide:

- `Songs/A_B/C/`
- `Songs/A/B_C/`

Both produce `Songs_A_B_C`.

**Verdict: CONFIRMED.**

[CODE] `SongCacheIndex::GetCacheFilePath` removes the leading and trailing slash and replaces every `/` with `_`.

It does not encode the original separator positions.

Both paths therefore map to the same per-song cache filename.

[CODE] Their index keys are different because `MangleName` retains the separators and only removes `=`.

[INFERRED] Both songs can consequently pass their own directory-hash checks while referring to the same cache file. The file's contents can describe one song while being consumed as the cache for the other.

There is an additional concurrency concern: song loading uses worker threads, and both songs can attempt to write the same cache target. The exact surviving contents and race outcome should not be treated as deterministic.

**Is there a safe inverse mapping?**

No, not from the cache filename.

`Songs_A_B_C` does not contain enough information to determine where the original separators were.

The index key is a separate source of path identity, but its `=` removal also means it is not universally reversible.

`#SONGFILENAME` is the appropriate identity field inside a readable cache file.

**Safe reliance for an external writer:**

Never reconstruct a song path from a cache filename.

Use:

1. `#SONGFILENAME`, where available.
2. The index key, where its transformation is understood and the original path is otherwise established.

Do not build a writer whose correctness depends on unique cache filenames.

Source: `src/SongCacheIndex.cpp` (`GetCacheFilePath`, `MangleName`); `src/Song.cpp` (`GetCacheFilePath`, `SaveToCacheFile`).

Notes: `cache:7–8`.

## N6 — Delete only `Cache/index.cache`

**Prediction:** Startup logs:

`Cache format is out of date. Deleting all cache files.`

The song cache is emptied.

**Verdict: CONFIRMED.**

[CODE] `SongCacheIndex::ReadCacheIndex` initializes the version to `-1`.

If the index cannot be read, or if it does not contain the expected version 232, the engine treats the cache format as outdated.

It calls `EmptyDir` on:

1. The top-level `Cache/` directory.
2. `Cache/Songs/`.
3. `Cache/Courses/`.
4. Every image-cache directory listed in `CommonMetrics::IMAGES_TO_CACHE`.

`EmptyDir` removes files, not directories themselves.

The engine then clears its in-memory index and flushes the filesystem directory cache.

**What is lost:**

- Per-song cache files.
- Course cache files.
- Cached images in the configured image-cache directories.
- Other regular files directly inside `Cache/`.

It does not delete the original song folders, simfiles, course source files, or player Stats data.

The engine regenerates caches during subsequent content loading.

[CODE] An arbitrary custom subdirectory under `Cache/` is not recursively erased merely because it exists; the explicitly listed directories are what receive the additional cleanup.

**Safe reliance for an external writer:**

Never store application data in `Cache/`, including in its top-level directory.

Do not delete `index.cache` as a shortcut for rebuilding individual caches.

Deleting the whole `Cache/Songs/` directory's contents while preserving the index is a different and substantially safer operation.

Source: `src/SongCacheIndex.cpp` (`ReadCacheIndex`, `EmptyDir`); `src/Song.cpp` (`FILE_CACHE_VERSION`).

Notes: `cache:9`.

## N7 — Hand-edit `#TITLE` in a cache file

**Prediction:** The edited title survives restart and Reload.

**Verdict: CONFIRMED.**

[CODE] The cache-validity check does not hash the cache file.

With FastLoad enabled, an existing cache is accepted without checking the original song directory.

With FastLoad disabled, the engine checks the original song directory's hash against `index.cache`, not the cache file's contents.

[CODE] Reload therefore does not automatically repair a manually edited cache file when the source directory hash remains unchanged.

[INFERRED] A manually changed `#TITLE` can remain visible across both restart and Reload.

This is not supported as a writing interface.

Other cache fields can have more serious consequences: changing chart identity fields or `#STEPFILENAME` can break score matching or note loading.

**Safe reliance for an external writer:**

Do not edit cache files to update song metadata.

Update the source simfile and allow the engine to rebuild the cache.

Source: `src/Song.cpp` (`LoadFromSongDir`, `SaveToCacheFile`); `src/SongCacheIndex.cpp` (`GetCacheHash`).

Notes: `cache:8–9`.

## N8 — Overwrite an existing course file

**Prediction:** An overwritten `.crs` may remain old after restart but update after Reload.

**Verdict: CONFIRMED.**

[CODE] `CourseLoaderCRS::LoadFromCRSFile` uses an existing `Cache/Courses/` copy when FastLoad is enabled.

When FastLoad is disabled, it compares the source `.crs` file hash with the stored cache-index hash.

[CODE] `SongManager::Reload(false)` disables FastLoad during the reload.

Therefore:

- Normal restart: an existing course cache can still be used.
- Reload Songs/Courses: changed source `.crs` files are reparsed when their hashes differ.
- Changed course contents are then cached again.

[CODE] A damaged course cache that exists but cannot be read does not have the same straightforward source-file fallback as the song cache.

**Safe reliance for an external writer:**

Overwriting a `.crs` does not guarantee that the game will immediately use the new contents.

For an existing course, expect an explicit Reload to be necessary.

Avoid writing directly into the course cache.

Source: `src/CourseLoaderCRS.cpp` (`LoadFromCRSFile`); `src/SongManager.cpp` (`Reload`).

Notes: `cref:11.1, 20.6`; `cache:8–9`.

## N9 — Delete a song folder and reload

**Prediction:** The cache file and index entry remain after the song folder is deleted and Reload is performed.

**Verdict: CONFIRMED.**

[CODE] `SongManager::LoadSongDir` enumerates the currently available song folders.

[CODE] There is no corresponding general cache-pruning pass that removes entries for folders no longer enumerated.

`SongCacheIndex` retains its existing index entries unless they are explicitly replaced or the whole index is cleared.

Consequently, deleting a song folder does not automatically delete its cache file or index entry.

[INFERRED] If a folder is later restored at the same virtual path, FastLoad can reuse its old cache.

This is particularly important for any future orphan-cleanup feature.

**Safe reliance for an external writer:**

An absent song folder is not proof that its cache file has been cleaned up.

An orphan detector must consider all mounted song roots, not just the main physical `Songs/` folder.

Do not delete cache files based only on a missing source path without accounting for additional mounts and ZIP packages.

Source: `src/SongManager.cpp` (`LoadSongDir`, `Reload`); `src/SongCacheIndex.cpp` (`ReadCacheIndex`, `GetCacheHash`).

Notes: `cache:8–9`; `enum:1, 4–5`.

---

# 4. Write-side checks W1–W5

## W1 — Stats.xml and Stats.xml.gz pairing and signing

**Prediction:** When both files exist, saving chooses one representation and removes the other. Signing and LastGood introduce additional pairing requirements.

**Verdict: CONFIRMED, with an important loader-precedence detail.**

### Which file is loaded?

[CODE] `Profile::LoadStatsFromDir` checks for `Stats.xml` first.

Only if that file does not exist does it check `Stats.xml.gz`.

Therefore, if both exist, **plain `Stats.xml` wins**, irrespective of whether the gzip file is newer.

The loader does not compare timestamps or choose the larger file.

### Which file is saved?

[CODE] `Profile::SaveStatsXmlToDir` uses the `ProfileDataCompress` setting:

- Compression enabled: writes `Stats.xml.gz`.
- Compression disabled: writes `Stats.xml`.

After successfully writing the selected representation, it removes the other Stats payload.

Thus the game maintains one canonical Stats payload after a successful save.

### Signing

[CODE] When `SignProfileData` is enabled, the save operation creates a signature chain:

For plain XML:

- `Stats.xml`
- `Stats.xml.sig`
- `DontShare.sig`

For compressed XML:

- `Stats.xml.gz`
- `Stats.xml.gz.sig`
- `DontShare.sig`

The first signature authenticates the Stats payload.

The second signature authenticates the first signature file.

[CODE] `Profile::LoadStatsFromDir` verifies both links when signature verification is required.

The signing preference is off by default.

**An external edit to signed Stats data must therefore do more than preserve existing signature files.**

Changing the payload invalidates its existing signature. The writer must regenerate:

1. The signature of the exact selected Stats payload.
2. The `DontShare.sig` signature of that newly generated signature.

The relevant private key is used by `CryptManager::SignFileToFile`; simply copying old `.sig` files will not work.

### LastGood

[CODE] `ProfileManager::SaveProfile` moves validated previous data into `LastGood/` before its first subsequent save.

[CODE] `Profile::MoveBackupToDir` moves Stats payloads only when the matching signature file exists.

This means signing-off profiles do not receive the same Stats backup treatment through this path.

There is also a source-level oddity: the gzip backup branch moves `Stats.xml.gz` to `LastGood/Stats.xml`. The loader's ordinary XML-first path treats `Stats.xml` as uncompressed.

[INFERRED] This deserves separate investigation before relying on compressed LastGood recovery.

### Safe reliance for an external writer

- Do not leave competing Stats payloads in place.
- Preserve the correct compression representation.
- If signing is enabled, regenerate both signature links.
- Do not edit a loaded profile while the game is running.
- Treat `Stats.xml` as the principal profile-data file, not as an independently mergeable database.

Source: `src/Profile.cpp` (`LoadStatsFromDir`, `SaveStatsXmlToDir`, `MoveBackupToDir`); `src/ProfileManager.cpp` (`LoadProfile`, `SaveProfile`); `src/CryptManager.cpp` (`SignFileToFile`, `Sign`, `VerifyFileWithFile`).

Notes: `write:4–6`; `arch:8`.

## W2 — Edit Preferences.ini while the game is running

**Prediction:** The external edit disappears when the game exits.

**Verdict: CONFIRMED, with a runtime re-read exception.**

[CODE] `PrefsManager::ReadPrefsFromDisk` reads preferences into the in-memory preference objects.

[CODE] `PrefsManager::SavePrefsToDisk` creates a fresh `IniFile`, serializes the in-memory preferences, and writes the complete file.

It does not read the existing file and merge the new values into it.

[CODE] Save points include:

- Normal application exit.
- Option-screen changes that request preference saving.
- Other explicit preference-save operations.

Therefore, an external change made while the game is running can be overwritten by the next save.

**Exception:**

[CODE] The debug overlay has an action that calls `PREFSMAN->ReadPrefsFromDisk()`.

An external edit can therefore be deliberately re-read during a running session.

That does not turn the file into a safe shared-editing surface: the game can still save its own in-memory state afterward.

**Another consequence:**

Because the save begins with an empty INI file, unknown keys and comments are not preserved.

**Safe reliance for an external writer:**

- Treat Preferences.ini as unsafe for concurrent modification.
- Prefer modifying it with the game closed.
- Do not assume that unknown application-specific keys will survive an ITGmania save.

Source: `src/PrefsManager.cpp` (`ReadPrefsFromDisk`, `SavePrefsToDisk`, `SavePrefsToIni`); `src/StepMania.cpp` (shutdown); `src/ScreenOptionsMaster.cpp` (option-screen save); `src/ScreenDebugOverlay.cpp` (runtime reread).

Notes: `write:4`; `arch:8`.

## W3 — Create a new .crs while the game runs

**Prediction:** A new course becomes visible after the directory listing expires or Reload is performed.

**Verdict: PARTIALLY CONFIRMED; the 30-second rule needs clarification.**

[CODE] The direct filesystem directory database has an expiry of 30 seconds.

An externally created file can become visible to a subsequent directory-listing operation after the cached listing expires.

[CODE] `SongManager::Reload` explicitly flushes the Courses directory cache and reloads courses.

However, directory-listing expiry is not the same as automatic course-list refresh.

The game maintains its loaded course objects in memory. Merely waiting 30 seconds does not itself force `SongManager` to enumerate the Courses folder again.

**Expected behaviour:**

- Creating a new course file while the game is running is safe in the ordinary writable-course-directory case.
- The new file is not automatically added to the loaded course collection.
- An explicit Reload is the dependable way to load it.
- An overwritten existing course may still have a stale course-cache copy until Reload.

**Safe reliance for an external writer:**

Creating a new `.crs` file while the game is open is a supported practical operation, provided the writer avoids conflicting paths and handles filesystem errors.

Do not promise that waiting 30 seconds alone makes the course appear in the game.

Source: `src/RageFileDriverDirectHelpers.cpp` (`DirectFilenameDB`); `src/RageUtil_FileDB.cpp` (`FilenameDB::GetFileSet`); `src/SongManager.cpp` (`Reload`, `InitCoursesFromDisk`); `src/CourseLoaderCRS.cpp` (`LoadFromCRSFile`).

Notes: `write:3–4`.

## W4 — Overwrite a course in an AdditionalCourseFoldersReadOnly mount

**Prediction:** An in-game editor save fails rather than falling through to the writable user-data directory.

**Verdict: CONFIRMED, subject to mount priority.**

[CODE] `RageFileManager::OpenForWriting` evaluates all mounted drivers and ranks them by the number of path components that need to be created.

If a file already exists in a driver, that driver establishes a ceiling: drivers mounted after it are excluded from the write attempt.

A read-only driver refuses the write.

If the existing file is in a higher-priority read-only mount, the engine cannot simply create another copy in a lower-priority writable tree.

[CODE] The result can be a failed write, even though a writable Courses directory exists elsewhere.

**Qualification:**

This conclusion depends on the actual driver ordering and whether another eligible higher-priority writable driver also contains the file.

It is not a universal statement that every file in an additional read-only directory is impossible to overwrite through every mount configuration.

**Safe reliance for an external writer:**

- Do not assume the game's editor can overwrite courses in read-only mounts.
- Do not assume that a writable AppData Courses folder guarantees a successful fallback.
- Resolve the actual VFS priority before designing a write operation.
- Report write failures rather than silently saving to a different physical copy.

Source: `src/RageFileManager.cpp` (`OpenForWriting`); `src/RageFileDriver.cpp` (`GetPathValue`); `src/RageFileDriverZip.cpp` (read-only ZIP behaviour).

Notes: `write:1–2, 4`.

## W5 — Favorites and playlists

**Prediction:** Read the pinned Simply Love source before declaring filenames and formats.

**Verdict: FAVORITES CONFIRMED; PLAYLISTS NOT ESTABLISHED BY THIS INSPECTION.**

The engine itself does not define a favorites or playlist file format.

[CODE] `Profile::SaveAllToDir` calls the theme's `CustomSaveFunction`.

This is how a theme can persist additional profile-specific files.

### Simply Love favorites

[CODE] In the pinned Simply Love `dd06138`:

`Scripts/SL-FavoritesHandler.lua` constructs the favorites path as:

`<profile directory>/favorites.txt`

The file contains song paths in the form:

`Pack/Song`

Lines beginning with `---` identify favorite sections.

For example, the general structure is:

```text
---My Favorites
Pack A/Song One
Pack B/Song Two
---Another Section
Pack C/Song Three
```

[CODE] The handler reads these lines, separates section headers from song paths, and writes a normalized representation.

The favorite-toggle operation writes the file directly through the RageFile interface.

This is a theme convention, not an ITGmania engine format.

### Playlists

[UNVERIFIED] I did not establish a playlist file handler or a concrete `Playlists/*.txt` format from the pinned theme files inspected for this report.

The architecture note describes playlist files as a Simply Love convention, but that statement should not be promoted into a theme-5 compatibility guarantee without a more complete theme-source check.

**Safe reliance for an external writer:**

- `favorites.txt` is a valid pinned-Simply-Love integration target.
- Treat its section-header convention and song-path representation as theme-specific.
- Do not assume that another theme supports it.
- Do not assume a playlist directory or format without verifying the specific theme implementation.

Sources:

- Simply Love `dd06138`, `Scripts/SL-FavoritesHandler.lua` (`getFavoritesPath`, `addOrRemoveFavorite`, `generateFavoritesForMusicWheel`).
- Simply Love `dd06138`, `Scripts/SL-PlayerProfiles.lua` (`SaveProfileCustom`).
- ITGmania `src/Profile.cpp` (`SaveAllToDir`).

Notes: `arch:8`; `write:4`.

---

# 5. Whole-file rewrites and persistence inventory

This is the most important write-side architecture finding.

The engine's principal in-memory persistence domains are identifiable. The source supports a complete inventory for these specific domains, but not for arbitrary theme Lua code or every editor operation.

## 5.1 Engine-owned in-memory persistence

| File | Owner | Save behaviour |
|---|---|---|
| `Stats.xml` or `Stats.xml.gz` | Profile | Entire profile statistics document rewritten |
| `Type.ini` | Profile | Fresh INI generated from profile metadata |
| `Editable.ini` | Profile | Fresh INI generated from editable profile fields |
| Profile statistics web page | Profile | Generated from in-memory profile state |
| `Preferences.ini` | PrefsManager | Fresh INI generated from registered preferences |
| `Keymaps.ini` | InputMapper | Saved from in-memory input mappings |
| `Coins.xml` | Bookkeeper | Entire bookkeeping XML generated from memory |
| `Coin.ini` | Bookkeeper | Fresh INI generated with the coin count |

[CODE] `Profile::SaveAllToDir` executes the profile saves in sequence:

1. `SaveTypeToDir`
2. `SaveEditableDataToDir`
3. `SaveStatsXmlToDir`
4. `SaveStatsWebPageToDir`
5. Theme `CustomSaveFunction`

[CODE] `PrefsManager::SavePrefsToDisk` creates a new INI file before writing.

[CODE] `InputMapper::SaveMappingsToDisk` writes the in-memory mapping collection.

[CODE] `Bookkeeper::WriteToDisk` serializes the in-memory bookkeeping structure. `WriteCoinsFile` separately creates and writes `Coin.ini`.

These operations do not merge arbitrary external edits into their in-memory state.

## 5.2 Derived cache writes

These are additional whole-file writes, but belong to a separate category.

| File | Owner | Behaviour |
|---|---|---|
| `Cache/index.cache` | SongCacheIndex | Entire current index serialized |
| `Cache/Songs/<song>` | Song | Cache regenerated after source parsing |
| `Cache/Courses/<course>` | CourseLoaderCRS | Course cache generated after uncached loading |
| Image-cache files | ImageCache | Engine-managed image caching |

[CODE] `SongManager::InitSongsFromDisk` delays index writes while songs load and then calls `SaveCacheIndex`.

[CODE] `Song::SaveToCacheFile` generates individual song caches.

[CODE] `CourseLoaderCRS::LoadFromCRSFile` writes course caches after uncached loading when radar-cache data exists.

These are not safe external writer targets.

## 5.3 Editor and theme-specific writes

[CODE] The in-game course editor writes `.crs` files through `CourseWriterCRS::Write`.

[CODE] Song editing writes simfiles through the corresponding NotesWriter implementation.

[CODE] Profile saves invoke the theme's `CustomSaveFunction`, which can write additional files not known to the engine's core persistence code.

In the pinned Simply Love source, `Scripts/SL-PlayerProfiles.lua` demonstrates this extension point by saving theme-specific user preferences and invoking its GrooveStats and ITL persistence functions.

Favorites are also managed through the separate favorites handler.

Consequently, the table above is the complete source-supported inventory of the principal engine-owned in-memory persistence domains, not an exhaustive enumeration of every possible file written by every theme.

## 5.4 Atomicity

[CODE] Ordinary non-streamed direct-file writes use a temporary `new.<name>.new` file and rename it over the target when the file object closes.

This protects an individual file from being left half-written under ordinary successful operation.

It does not make a group of files atomic.

A profile save can therefore leave a partially updated collection if one file succeeds and a later operation fails.

**Design consequence:** An external writer should not assume that observing one updated profile file means every related profile file has already been updated.

Source: `src/RageFileDriverDirect.cpp` (`RageFileObjDirect` destructor); `src/Profile.cpp` (`SaveAllToDir`).

Notes: `write:5–6`; `arch:8`.

---

# 6. Recommendations for theme 5

1. **Do not write into `Cache/`.** Use original source files and let ITGmania regenerate derived data.

2. **Treat Stats.xml as a separately managed persistence format.** Respect the XML/gzip choice, signing configuration, signature chain and profile identity.

3. **Do not write to profile or preference files while ITGmania is running.** The game can overwrite external edits from memory.

4. **Course creation is the useful exception.** New `.crs` files can be created while the game runs, but the loaded course collection needs an explicit reload.

5. **Do not use cache filenames as identifiers.** Use song paths and explicit cache metadata.

6. **Distinguish ghosts from orphans.** A folder can still be enumerated even if its simfile is missing; an absent folder can leave an orphaned cache indefinitely.

7. **Keep theme-specific formats behind separate adapters.** Favorites and playlists are not engine contracts.

8. **Treat all file writes as fallible.** A writable directory elsewhere does not guarantee that the VFS will permit the write or that it will land in the copy the game reads.

---

## 7. Evidence limitations and remaining checks

The following remain empirical checks rather than source-settled facts:

- N1: Inspect a real cache file to confirm exact serialized output and line endings.
- N3: Confirm the visible behaviour of the music-only blank-song case in the game.
- N4: Confirm the practical meter-change scenario in the pinned Windows build.
- N5: Observe the collision in-game, including concurrent cache-write behaviour.
- W1: Confirm actual profile save behaviour for both compression settings and signing enabled.
- W3: Confirm the visible course-list refresh after creating a course and performing Reload.
- W5: Complete the pinned Simply Love playlist-source investigation before specifying a playlist format.

These checks do not invalidate the source-derived conclusions above. They distinguish what the engine code establishes from what has not been observed in the running game.

**Final assessment:** The cache checks provide a sufficiently strong basis for theme-5 design if the application treats cache files as disposable, non-invertible, potentially stale derived data. The write-side checks establish that concurrent modification of the principal in-memory persistence files is unsafe. New course-file creation is the notable exception, provided the VFS destination and subsequent reload are handled correctly.

---

**Signed,**

**ChatGPT-6**  
Source review — ITGmania v1.3.0 (`8a3bf8884a`)  
2026-12-30

*Signature denotes authorship and review attribution; it is not a cryptographic signature.*