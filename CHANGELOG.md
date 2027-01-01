# Changelog

## Unreleased

### Courses

- Hand-edited courses with a missing `;` are now read the way the game recovers from them (Proposal 0043; issues #411 and #431): a song, time bonus, or timed-mods directive hidden after a colon, or after a line break within an already-open directive's value, is seen instead of swallowed, and a directive written without its colon at all (a bare `#SONGSELECT`, `#LIVES`, or `#COURSE` on its own line, say) is read as the game reads it, a doubled `#SONG:#SONG:…` tag counts its empty first entry as malformed while the song after it loads, and an empty selector counts as a malformed entry the game drops. Editing, deleting, or reordering around such a directive inserts the missing `;` on save where the following song would otherwise disappear -- after the trailing line break where a course ends inside an unterminated directive, so adding, duplicating, or appending after a last line with no `;` keeps exactly what the game read instead of refusing or switching a dropped entry on -- and a save or append that would still change what the game reads — an inert trailing directive a reorder or an append would switch on, for example, or appending after a last line ending inside a `//` comment, where recovery would trim a difficulty like `Hard ` into the Hard chart the game was not selecting — asks first, naming the change, with declining writing nothing, any unconfirmed difference refused with the remedy named, and the saved file re-read into the queue after a confirmed save so a switched-on entry is visible there; appending stops if the target changed during confirmation. A course title or details value starting with `#` (for example `#1 Hits`) is now refused, since the game reads it as a new directive and loses it. Text outside a directive's value (`\#SONG:…`, `#SONG#SONG:…`) remains a named bound, tracked separately.

- The course builder now refuses to save or append a chart the game would misread (issue #424): a pack name starting with `#` (the game drops the line), a pack name starting with a ranked-pick word — `BEST`, `WORST`, `GRADEBEST`, or `GRADEWORST` (the game reads a ranked pick) — or a path ending with `*` (the game reads a random pick) blocks the save with the reason named, in the preview and at save time alike; created special entries are exempt, since their selectors take those shapes on purpose. Opening a hand-written course containing a `#…` selector now counts it as a malformed entry the game drops instead of showing it as a matched song, with its text preserved exactly as written and any time bonus or timed mods passing through it to the next song, as they do in the game.

- The course builder now remembers a fresh queue across restarts (Proposal 0042): entries, title, course details, and per-entry settings are saved as you build, so closing the builder or quitting the app no longer discards the queue, and reopening restores it. A chart missing from the library keeps its place as a placeholder and heals when the chart returns; opening or saving a course consumes the saved queue; and a table selection added on open is only saved once the queue is first changed.

- The course builder can now create the game's special entries: **Add special ▾** offers **Random song…**, **Random from pack…**, **Most played…**, **Least played…**, **Best grades…**, and **Worst grades…**, each opening one dialog for the pack or rank it needs plus a difficulty (a name, or for the random kinds a meter or meter range; ranked picks take Beginner to Challenge only in this version, because meter/Edit ranked picks can make the game read past its song list). Created entries queue, validate, take Entry settings, duplicate, undo, save, and append like other entries, and reopen as the random picks they are. The dialog names the secret defaults (random hidden, and possibly hidden again after a restart; ranked shown), that ranked picks read the machine profile, and that consecutive ranked picks shift outside Endless courses; a rank past the loaded library's song count gets a hint rather than a refusal, a pack name that would be misread is refused with the reason, and the preview notes a created pack random whose pack left the library. The builder's minimum width rises from 700 to 720 to fit the new button, with a saved narrower geometry clamped up rather than discarded. (Proposal 0041.)
- The course builder now knows where your courses live: **Course ▾ → Manage courses…** lists the `.crs` files in your Courses folder and its group folders — title, group, filename, and entry count, with unreadable or malformed files shown and labelled rather than hidden — and **Open** loads the selected course into the builder; **Refresh** re-reads the folder. The folder comes from the new **Courses** row in **File → Data paths…** when you set one; left blank, it is derived from your Cache / Songs path (the user-data `Courses` folder beside it), then from the ITGmania install folder, whose bundled courses are listed for opening only, with renaming, duplicating, and deleting off until that folder is set explicitly. **Rename…** changes a course's filename (never replacing an existing course, and refusing names Windows or the game would reject or hide), **Duplicate** copies its exact bytes to the first free `name (copy).crs` beside it, and **Delete…** sends it to the Recycle Bin through the new `pywin32` requirement (`send2trash[nativelib]` on other platforms) — where Windows cannot recycle a file Delete refuses and the file stays, a permanent deletion by Windows is reported as itself and never as Recycle Bin success, and if the platform package cannot load, Delete is disabled with the reason shown. Rename and delete confirmations state what happens to the course's high scores, which the game files under the file's path (including the suffix-match hand-over to a similarly named course, and the carry-over when the new name ends with the old one; a case-only rename warns about nothing). The course open in the builder follows a rename, cannot be deleted until closed, and duplicating it copies the saved file, not unsaved edits. Linked or junctioned group folders and linked files are listed and openable but refused for all three operations. (Proposal 0040, stage 2.) The dialog manages that one folder only; the game may load courses from other folders it does not show. **Open…**, **Append to .CRS…**, and saving a new course now start in the Courses folder when one is found; **Save as…** with a course open still starts in the open file's folder. (Proposal 0040, stages 1–2.)
- Entry settings now edit timed attacks too: the dialog's **Timed attacks** list adds, updates, and removes attacks (start and length in seconds into the song, plus comma-separated mods), for fresh and opened courses alike. Edited attacks write as one canonical `#MODS` directive in their existing order; untouched attacks stay byte-identical, and attacks the builder cannot safely rewrite (for example a `#MODS` whose mods contain `=`, such as `MODS=wave=foo`) are shown preserved and make that entry's list read-only rather than being normalized into different gameplay; a colon-form `#MODS` the game ignores carries no attacks, so it is noted as preserved without blocking editing. Appending and saving now write timed attacks instead of asking first. (Proposal 0038, stage 2.)
- The course builder can now edit per-entry settings: double-click or right-click a queue entry (or **Course ▾ → Entry settings…** with one entry selected) to set whether its name is shown or hidden on the contents list, lock its difficulty against the course-difficulty shift, award lives, whole-song mods, and a time bonus from that song onward, for fresh and opened courses alike. A new **Settings** column summarizes each entry (timed attacks are counted and preserved on an opened course; editing them comes in a later step, and appending or saving asks first rather than dropping them silently), and all seven queue columns now fit the dialog's smallest size, where Meter and Time were previously clipped. Saving rewrites only what changed — comments and untouched spelling stay byte-identical — appending writes the settings, and deliberately applying settings does not trigger the effect warning about your own edit. The first entry's time bonus stays in Course details; an override moved to the top disables that field with the reason named. `#SONGSELECT` criteria entries open disabled with their preserved settings summarized, never rewritten. (Proposal 0038, stage 1.)
- The course builder can now edit a course's details: **Course ▾ → Course details…** opens a dialog for translit, scripter, description, banner, background, lives, endless repeat, the Regular custom meter, and the time bonus that makes a course Survival, for a fresh or an opened course. It shows the values as the game reads them (the last copy of a directive counts, wherever it sits in the file) and saving rewrites only what changed, so everything else stays byte-identical. Clearing a field clears every copy; clearing the custom meter removes its directives (blank is no custom meter, an explicit `0` is a real one). Banner/background **Browse…** writes a path relative to the course file's folder once a file is open or saved, **Save as…** into a different folder asks before a relative banner would point elsewhere, and appending asks before leaving set details unwritten. Setting lives or the time bonus on purpose does not trigger the effect warning. (Proposal 0037.)
- The course builder can now open an existing `.CRS` course and edit it: **Course ▾ → Open…** loads its entries into the queue in file order — including entries that match nothing in the library, random picks (labelled as such), and `#SONGSELECT` criteria entries — and **Save** writes it back over the same file, atomically, asking first if the file changed on disk since it was opened. Comments, banners, timed `#MODS`, and directives the builder does not understand are preserved exactly as written, so opening a file and saving it unchanged produces a byte-identical file. When a reorder changes a song's effective time bonus or timed mods, or changes the course type (for example, it is no longer Survival), the preview names the change and saving asks first. **New course** detaches from the open file, **Clear** with a course open closes it too, saving an emptied course is blocked, and closing asks only when something actually changed. Appending refuses opened entries and appending into the open file. (Proposal 0036.)
- The course builder can now build a queue from your lists, not just the table selection: **Add filtered** queues everything the current filter shows in table order, and **Add playlist…** queues a playlist's songs in the playlist file's order, picking charts by your Type and Difficulty filter picks (asking once, single choice or Any, when either is unset — the search box, Scored only, and Favorites only do not narrow a playlist add). Duplicates are kept, **Add filtered** and **Add playlist…** ask first when adding over 100 charts, and every playlist add reports "Added N charts" on the dialog's status line with any entries that matched nothing listed. **Duplicate**, **Move to ▾** (top/bottom), and **Clear** join the queue controls, and a live validation preview under the queue shows mixed types, ambiguous entries, duplicates, and entries changed or no longer in the library as you build, instead of only at save time; the ambiguous-entries save dialog now lists at most 20 plus "and N more". The dialog's controls also stay reachable at its smallest size, where they could previously be squeezed out. (Proposal 0035.)

### Fixed

- The Data paths dialog no longer fights a profile switch or app exit over your saved paths. If you open **File → Data paths…** while a profile switch is still finishing, the dialog's Player Stats.xml row follows the switch to the new profile, and **Cancel** keeps that new path (discarding a typed Cache edit the switch's save may have captured, and keeping optional-row edits) instead of restoring the old profile over it or leaving the box and the settings file disagreeing. Closing the app with the dialog open now dismisses it exactly as **Cancel** does — required-row edits discarded, optional-row edits kept — before any window-geometry save, so an unfinished Cache or Stats.xml edit can no longer be captured into settings on the way out. **Cancel** also saves again whenever it restored a required row that had a saved value, so a mistyped path another window's geometry save captured while the dialog was open cannot survive in the settings file either. (Issues #416 and #417.)
- Reloading the library while a course is open no longer forgives an edit whose effect was hidden by a missing song: if you remove or reorder entries while a song is missing from the library and the song appears on reload, the effect warning now compares your queue against the saved queue read under the reloaded library, so a change that turns the course Survival (or stops it being Survival) is named in the preview and saving asks, exactly as if the song had been there all along. A reload by itself still earns no warning, an edit the reloaded library makes genuinely neutral stops warning, and deliberately applying course details or entry settings still warns about nothing, including after a reload. (Proposal 0039, stage 2; issue #407.)
- A malformed `#SONGSELECT` criteria entry the game drops (for example an empty `GROUP=,` list, a reversed `METER=12-8` range, or an unknown `SORT=` name) is now labelled as such in the preview instead of counting as a loaded entry, so it no longer decides the course type or takes timed mods meant for the next song; its text is still preserved exactly as written. Random-pick labelling also covers the remaining selector shapes the game loads, such as `Pack/foo/bar*`. Checks that need the installed library stay unmodelled: a `SORT=` index past the song count (range-checked by the game only for the `MostPlays`/`FewestPlays` families, including old-style `best`/`worst`; `TopGrades`/`LowestGrades`/`Randomize` indexes are never a parser-drop reason), a `BEST99`/`WORST99` selector index past the song count, a random pick naming a pack that does not exist, and a valid criteria entry with fewer matching songs than its sort position needs still read as loaded here; selector whitespace is tidied before labelling, which the game does not do. An entry on the last line with no closing `;` whose reading would change once the `;` is added keeps its opened reading until the file is reopened: `GROUP=,` followed by a line break keeps reading as loaded, and `SORT=BEST,1,` followed by a line break keeps reading as malformed although the game loads it once saved; a duplicate of either gets the new reading at once. (Proposal 0039, stage 1; issues #406 and #408.)
- Two course effect-warning defects are fixed. Reloading the library while a course is open no longer clears a warning your queue edits already earned (for example, a reorder that changed the course from Nonstop to Survival): the comparison baseline now moves only by what re-resolving entries against the reloaded library changed, so a song appearing or disappearing still earns no warning by itself, and saving still asks. And a course whose first entry is a `#SONGSELECT` criteria entry with a positive `GAINSECONDS=` now reads as Survival, as the game reads it, instead of Nonstop; the criteria entry's own gain is read the game's way (whole seconds, so `30.9` is 30 and `0.5` is 0), while a time bonus before it still applies only to the songs after it. The residual random-pick spellings the game loads are also labelled as random picks now: a bare exact-case `BEST`/`WORST`/`GRADEBEST`/`GRADEWORST` or one with a non-digit suffix such as `BESTfoo`, and the shape written `Pack\/foo*`. (Issues #395 and #397.)
- The library no longer lists songs the game dropped for having no music, and a leftover game write-temp file in `Cache/Songs` (`new.<name>.new`) no longer appears as a duplicate song. The load summary now counts no-music omissions and structurally damaged cache files (empty, tagless, or ending in an unterminated tag; legacy-encoded title text is not damage) separately; a cache cut exactly at a tag boundary still cannot be told from a shorter valid cache, and a cache with no `#HASMUSIC` tag at all is kept even though the game drops such a song (game-written caches always carry the tag). The saved library rebuilds once on first launch: the snapshot format bumps from version 8 to 9 and the refresh manifest from version 1 to 2, so rows parsed before this fix are discarded and the table starts empty until you choose Load / refresh. (Issues #401 and #402, cheap slice; loader-filter enumeration and `DisabledSongs` remain open in #401, filename collisions and Windows locking in #402.)
- The additional song folders from `Preferences.ini` (and the install folder's `Data/Static.ini` override) are now read exactly as the game reads them: only the `[Options]` section counts, a line ending in a backslash continues onto the next line (so a drive root such as `D:\` glues the following line into its value, as it does in game), and spaces in values and after commas are kept rather than trimmed. A folder list the game mounts differently from how it looks can therefore no longer make Librarian look in folders the game does not, or miss the ones it does. (Issue #400.)
- At the smallest window size, some buttons were cut off or missing entirely: the search row asked for more width than the 900-pixel minimum window has, so **Export CSV**, **Build course…**, and the Distribution toggle could be unreachable. The filter controls now sit together on a second row under the search and action buttons, and a long pick name on a filter button is shortened sooner (hovering still shows the full picks), so every control stays reachable at the minimum size. (Issue #386.)

### Documentation

- The README is now a short overview with install instructions; the full user documentation moved to `docs/USER_GUIDE.md` and the development notes to `docs/DEVELOPMENT.md`. (Issue #353.)

### Multi-select filters

- The Pack, Type, and Difficulty filters now let you pick several values at once: each opens a checkbox popup (the **All …** row clears it), the button reads the first pick plus how many more ("Hard +1"), and the picks are remembered across restarts. A Difficulty bar in the distribution panel adds or removes just that tier instead of replacing the set, the banner names every picked difficulty, and several bars highlight at once. The saved settings for those three filters are now lists; a settings file from an older build keeps its single pick. (Proposal 0032.)

### Favorites

- The table now shows your Simply Love favorites: a Favorite column with a ★ on every chart of a favorited song, and a **Favorites only** checkbox beside **Scored only** that filters the table and the Pack/Series tree to favorites. Favorites are read from `favorites.txt` beside the loaded profile's `Stats.xml`, follow the profile when you switch, and a favorite added in game appears after **File → Sync scores from Stats.xml**. The saved library rebuilds once on first launch: the snapshot format bumps from version 7 to 8, so a snapshot written by 1.5.0 is discarded and the table starts empty until you choose Load / refresh. (Issue #258, Proposal 0030.)

### Playlists

- New: filter the library by your Simply Love playlists. An **All playlists** button on a second filter row lists the loaded profile's playlists — the `.txt` files in the `Playlists` folder beside `Stats.xml`, one `Pack/SongFolder` line per song — and you can pick several at once; the table, the Pack/Series tree, the chart count, and the distribution panel all follow, the panel's banner names the picked playlists, and its **Clear** clears them. A line that is exactly `Pack/*` matches the whole pack, with the pack name matched exactly, letter case included. Entries that match nothing here are counted on the count line while a playlist is picked ("3 playlist entries not matched"), and a playlist file that cannot be read is reported as such instead of counting as empty. The song page names the playlists its song belongs to. Playlists follow the profile when you switch, picks are remembered across restarts, and a playlist created or edited while the app is open appears after **File → Sync scores from Stats.xml**. Librarian only reads playlist files — creating one is still done by hand. (Proposal 0034.)

### Pack/Series tree

- A pack banner whose `Banner=` line points up and out of the pack folder (`../../…`) now counts files inside Packages ZIP archives, matching the game's listing in the supported cases, so a match that exists only inside an archive no longer lets the pack's own banner file show instead of the game's fallback. Packs installed as ZIP files still group under "Series unknown". (Issue #343, Proposal 0033.)
- Changing the **Install Songs** path in **File → Data paths…** now re-reads the pack banners and series for the Pack/Series tree straight away, instead of leaving the tree stale until the next Load or view switch. Changing the cache folder still needs **Load / refresh**. (Issue #349.)
- In the Pack/Series view, **View → Columns** and **Clear sort** are now greyed out — the tree’s columns and order are fixed — and the footer hint describes expanding packs and opening songs instead of sorting the table. (Issue #351.)
- Switching into the Pack/Series view now focuses its first row when no row is focused, and a rebuild that drops the focused row re-seeds focus the same way, so Enter and the arrow keys work immediately instead of doing nothing until you click. (Issue #352.)
- The tree view's banner strip is now a fixed-height header above the tree: the banner is contained to 80 pixels tall with the selected series or pack's title, folder and song count beside it, and the tree keeps its full width no matter how wide the selected banner is. The header uses the theme's table background and text colors instead of the white panel. (Proposal 0029.)

### Song page

- Previous and Next now walk the pack/series tree order while that view is active, instead of staying disabled; in the flat table they keep walking the table order. (Issue #361.)
- The song page's chart list is now a grid: type, difficulty, meter, BPM, and the Grade and Best % for the loaded profile and for the machine, with a header row and numbers right-aligned. Charts sort by type (Single, Double, Couple, Solo, Three-panel, then Routine, then other types alphabetically), then by difficulty, then by meter, then by chart name, and the opened chart sits in its sorted place, bold, instead of jumping to the front. The raw Score is gone from the page. Previous and Next buttons move to the neighbouring song, one song at a time however many charts it has; they disable at the first and last songs. (Issues #259 and #263.)

### Profile switching

- A Profile dropdown sits in the top row, between the title and the status messages: picking another profile switches the scores to that profile without a full reload. Profiles are listed by the name in their `Editable.ini`, with the folder name alongside when two profiles share a name. Switching to a profile with no scores shows blank scores. If a switch cannot save — the snapshot, the refresh manifest, or the settings — the status line says which part failed and what happens next: a failed settings save means the saved snapshot will not restore on the next start, so a Load / refresh is needed, which loads the previous profile. (Proposal 0027.)

### Load

- If saving `settings.json` fails while a library is loading, the status line now says so in the final message instead of losing the warning under the loading message. (Issue #359.)

## 1.5.0 - 2026-12-05

### Upgrading from 1.4.0

- Run `pip install -r requirements.txt` before starting the app: Pillow is now required — the pack/series tree's banner strip and the song page load images through it — and without it the app does not start. Version 1.4.0 did not need Pillow, so an environment set up for it does not have it yet.
- The saved library rebuilds once on first launch: the snapshot format bumps from version 6 to 7, so a snapshot written by 1.4.0 is discarded and the table starts empty until you choose Load / refresh. Nothing is lost; the rebuild re-reads your cache and scores.

### Fonts

- The app now uses Barlow Condensed for body and UI text and Wendy for its four title labels, in the Simply Love style: the fonts travel with the app and load into the running process only, so nothing is installed on your machine. If a font fails to load, that text falls back to Segoe UI at the old sizes. (Proposal 0017.)

### Faster refresh

- Refreshing after changing a few songs now re-reads only the files that changed, instead of the whole library. The reading step of a warm refresh drops from about 29 seconds to about 1 second when little changed. (Proposal 0018, PR #269.)
- The table no longer throws away every row and puts them all back on each refresh. It now changes only the rows that actually changed. Together with Proposal 0022 below, narrowing to one difficulty takes 0.62 seconds (was 10.01) on a 42,375-row library. (Proposal 0019, PR #271; Proposal 0022, PR #277.)
- Clicking a column title to re-sort is faster: the table rebuilds the display text only for rows the loader says changed, so a title click now takes about 0.7 seconds end to end. (Proposal 0022, PR #277.)
- When a lot of files changed and the app has to read them all again, it now spreads the reading across your processor's cores instead of reading one file at a time, so a full re-read is faster on a multi-core machine. (Proposal 0020, PR #281.)
- Narrowing a filter and widening it back is faster still: the table now hides rows it is not showing instead of deleting them, so widening back takes 2.24 seconds (was 12.30) on a 42,375-row library. (Proposal 0021, PR #283.)
- Starting the app now builds the chart table in about half the time — about 12 seconds to about 6 on a 42,375-row library. (PR #313.)

### Main window

- The main window now remembers where you left it: its size, position and maximized state are saved when you close the app and restored on the next open. The first time you open it, it starts centered in your work area instead of below the taskbar. (Proposal 0023.)

### Pack and series view

- The Data paths dialog has a new Install Songs row: point it at your ITGmania install folder (or a Songs folder, or `Program\ITGmania.exe`) and the song page finds banners and art in install-folder packs. Leave it blank and the app discovers the install folder itself, then remembers what it found. The game's `Data/Static.ini` folder overrides are read too. (Proposal 0025, PR #296; PR #318.)
- New: the library has a Pack/Series view (View menu): packs group under their series, each with its banner, and a banner strip beside the tree. The song page now shows JPEG, BMP and GIF art too, not just PNG. (Proposal 0025, PRs #298, #299.)
- New: pack and series banners are chosen by the same rules as the game (v1.3.0): an explicit `Banner=` in Pack.ini, a banner file beside the pack folder, and the merged listing across song folders, including a series banner shared across a series' packs. (PRs #333, #336, #338, #341, #342.)
- The tree keeps your expanded packs, focus and selection when the list rebuilds, so a filter change or a score sync keeps your place. (PR #320.)
- Opening the view, or loading a library, reads the pack files off the UI thread, so the window stays responsive while a slow or network Songs folder is read. (PR #322.)
- At the smallest window width the banner strip gives up its width first, so the tree's columns stay readable. (PR #321.)
- Switching views moves the keyboard focus to the view you can see, so Enter opens the song page for the song in front of you. (PR #329.)
- Known limit: packs installed as ZIP files appear under "Series unknown" with no banner. (Issue #348.)

### Machine scores

- The table can now show the machine's best for each chart: Machine Grade and Machine Best % are new columns under View → Columns (hidden by default), and the song page shows the machine's Grade and Best % alongside your own, read from Save\MachineProfile\Stats.xml. (Issue #262, PR #327.)

### Library table

- The View menu has a new Clear sort item that returns the table to load order, with no sort marker on any column. 'Reset column layout' moved into the Columns submenu, out of the way of Clear sort. In the Pack/Series view, Clear sort leaves the tree's footer as it is. (Proposal 0024, PRs #291, #295, #311.)

### Fixed

- A Load that interrupts a score sync and then fails no longer leaves old scores on screen: the app now redraws the table from the current scores when the Load fails, without needing another sync. (PR #277.)
- A row you selected while the table was still redrawing no longer keeps its white selected text after it is hidden and shown again. (PR #283.)
- A chart you played but never scored no longer shows Best % 0.0 and Score 0: the player score fields stay blank until the chart has a real score, the way the machine fields already did. (Issue #328, PR #330.)
- A scores sync can no longer get stuck "already in progress" after a Load supersedes it: every later sync was refused until restart. (PR #325.)
- A row clicked while the table was still redrawing no longer keeps its white selected text after it is deselected. (PR #326.)

## 1.4.0 - 2026-11-20

### New name
- The app is now called ITGmania Librarian instead of ITGmania Library Visualizer: the window title, the About dialog and the settings folder all use the new name, and on first launch your settings folder moves to the new name, bringing your settings and saved library with it. Nothing else changes.

### Song page
- Double-click a chart (or press Enter on it) to open the song page: the song's banner, background, jacket and CD title, its music file with its length and preview window, and all of its charts with meter, BPM and scores. A file that is missing or is not a PNG shows a placeholder, and a song whose folder is not under any known song folder says so with the folder button disabled. Play preview plays the song's sample window in the app (pygame-ce, optional — without it Play is disabled); Stop ends it early, and closing the page or opening another song stops it too. Playback of a chart with its own `#MUSIC` plays that file from the start for 12 seconds, since it has no sample window of its own. The page now opens at the height its song needs instead of a fixed height, and the chart list scrolls inside the window when a song has more charts than fit on the screen; a resize in the session is still remembered for the next open. The buttons at the bottom of the page now stay visible even when the window was resized short — before, a short saved height could push them off the window entirely.
- The song page's preview window now comes from the song's own music file, stored on every chart row, instead of being guessed from the charts: a song whose charts all share one `#MUSIC` override no longer plays the song's sample window against that other track, and a chart with its own `#MUSIC` no longer keeps a window it should not have. The snapshot schema bumps to 6, so an old snapshot rebuilds once.

### Windows
- The rule that decides whether Build a course and Advanced Search reopen where you left them now lives in one place instead of two identical copies (issue #103), with direct tests of each threshold. Nothing changes visibly: the windows reopen exactly as before. (Proposal 0016, step 1 of 4.)
- Build a course, Advanced Search, the song page, the Data paths dialog and About now open centered over the library window, instead of in the top-left corner of the screen. A window that would reach past the screen edge or under the taskbar is shifted back onto the screen, and a window taller than the usable screen is shortened to fit (the song page's tall chart list scrolls, as before). If the library window is minimized, they open centered on the screen. A place you moved Build a course or Advanced Search to is still remembered and restored exactly as before. (Proposal 0016, step 2 of 4.)
- Build a course, Advanced Search and the song page no longer remember a place they were never moved from: a window you open and close without moving or resizing it reopens centered over the library window next time, instead of pinning wherever it first appeared. A move or resize is still remembered. The song page now remembers a move or resize for the rest of the session only, the same way it did before, and opens at the height its song needs when you have not resized it. (Proposal 0016, step 3 of 4.)
- The song page now remembers where you moved or resized it, including after you restart the app. If you only move it, it remembers the position and still opens at the height each song needs, shifted up if a taller song would otherwise run under the taskbar; once you resize it, it remembers that size too. A page you never moved or resized still opens centered over the library window. (Proposal 0016, step 4 of 4.)
- On a very small screen, a secondary window no longer opens smaller than its own minimum size: the opening rule now floors the size at the minimum (issue #244), so the window opens at that minimum with its left and top edges on screen instead of opening smaller and being enlarged past the edge by the window manager.

### Library table
- A chart with an absurd Time value no longer renders as a hundreds-of-characters duration in the Time column; anything longer than 99 hours, 59 minutes reads as blank, the way a missing Time already does.
- A numeric search value with an underscore in it (for example `meter:1_000`) no longer reads as a number; it matches nothing, the way an unreadable value already does, and the count line says so.

### Startup and loading
- Loading the library no longer fails outright when one cache file cannot be parsed; that file is skipped and counted in the load summary, the way an unreadable file already is.
- Loading the library (and syncing scores) no longer re-scans the whole Stats file for every Edit chart without a description; the Edit entries are indexed once per load instead, so a library with many undescribed Edits loads faster. The scores themselves are unchanged.

### Other
- The launch command is now `python launch.py` instead of `python library_visualizer.py`. The app itself is unchanged: the nineteen modules now live in the `itgmania_library` package, and `launch.py` at the repository root starts it.
- A filter subscriber that raises an error no longer stops the remaining subscribers from being told about the change; the first failure is still reported after all of them have run. Today there is only one subscriber, so nothing changes visibly — this keeps a second one from being silently skipped.
- A batch of filter changes started inside another batch no longer refreshes the table when the inner block ends; the refresh waits for the outermost block, so nested batches refresh once. Nothing nests batches today, so nothing changes visibly.

## 1.3.0 - 2026-11-15

### Scores sync
- New File → Sync scores from Stats.xml: after a play session, refresh just the score columns from Stats.xml without re-parsing the cache (about 4–5 seconds instead of about 20 at 35k charts). It only updates scores for songs already in the library — new songs still need Load / refresh. When Stats.xml is newer than the saved library, the status line says so at startup.
- Edit charts that have both a `#DESCRIPTION` and a different `#CHARTNAME` now keep the right score across syncs (before, the sync could blank the score or show a sibling Edit's score). The snapshot format bumps from version 3 to 4, so snapshots written before this fix are discarded and rebuilt with the correction — no saved library keeps the old wrong behaviour.
- The sync now refuses with a clear message, changing nothing, when the selected Stats.xml contains no scores at all (a fresh profile, or the wrong file) or holds scores for other songs (a profile from another install) — instead of blanking every score and reporting success. If Stats.xml changes while a sync is running, the snapshot is not saved, so the startup hint fires and you re-sync for the latest scores. One bad row in a hand-edited snapshot no longer fails the whole sync.

### Library table
- The distribution panel's bars now show the rows they say they show: clicking a "nan" meter bar shows the NaN-meter charts instead of emptying the table, clicking a Difficulty bar shows all the rows it counts even when a difficulty name differs only by capitalisation or surrounding spaces, and clicking a high-precision meter bar (like 11.123456789) shows its chart instead of no rows.

### Other
- The app's internals were reorganised in two steps: the main window's loading, filtering and table code now live in their own components, and the data helpers were split into nine focused modules. These moves were not intended to change behavior.

## 1.2.1 - 2026-11-12

### Library table
- A song with a non-finite tempo (`#BPMS` of `inf`, `#DISPLAYBPM` of `nan`/`inf`) no longer fails the whole library load; its BPM cell is blank instead. A snapshot row with a non-finite `Time` (`"nan"`/`"1e999"`) no longer crashes the table build; its Time cell is blank.
- The distribution panel no longer prints `Mean: inf` or `Mean: nan` for a corrupt cache; summary stats use finite values only, and all NaN meters form a single bar with the true count.

### Startup and loading
- The cache path field now fills in with the usual ITGmania cache location for your platform when it exists, instead of always guessing a Windows-shaped path; on a fresh install with no cache folder yet, the field starts empty.
- When `settings.json` exists but can't be read, the status line says so and that defaults are being used, instead of silently discarding the file.
- When a restored snapshot's saved cache folder or Stats.xml no longer exists, the status line says so and points at File → Data paths…, instead of failing silently on the next refresh.
- The Data paths dialog is now a single modal window titled 'Where is your library?'; it opens once per session at startup when no snapshot was restored and the paths are not both usable, and Load / refresh opens it when the paths are invalid.
- Load / refresh now shows a determinate progress bar with a files-done count and an ETA, and a 'Saving snapshot…' phase at the end.

### Other
- The app is now DPI-aware on Windows, so it renders at the right physical size on 125% and 150% displays; stored window geometry and column widths are in canonical 100% units.
- A failed settings save no longer leaves a `settings.tmp` file behind.
- The snapshot and settings persistence now live in their own components in `library_data.py` (`SnapshotStore` and `SettingsStore`); these moves were not intended to change behavior.

## 1.2.0 - 2026-11-11

### Library table
- New Subtitle column: shows each song's subtitle, searchable by free text, hidden by default (turn it on under View → Columns).
- BPM now uses real tempos for filtering, sorting and the distribution chart; the BPM column shows `#DISPLAYBPM`, and a chart's own `#BPMS`/`#DISPLAYBPM` win over the song's when present. Tempos of zero or below are ignored.
- Ctrl+A selects all rows in the results table.
- The Pack, Type and Difficulty filter dropdowns are remembered across restarts, and fall back to "All …" when a saved value no longer exists.
- The count line now says when a search filter value cannot be read (for example `meter:abc`), and reports cache chart blocks skipped for missing metadata.

### Startup and loading
- The window paints before the saved library loads, and large libraries insert rows in time-boxed batches, so startup feels faster.
- Cache parsing is faster (about 11% of the parse loop).
- A mis-encoded or BOM-saved `settings.json` no longer crashes startup or silently loses settings, and deeply nested or oversized-number JSON no longer crashes the readers.

### Other
- Challenge difficulty tint lightened to meet contrast (`#c084fc`).
- First-run welcome text names the Load button.
- The distribution panel now lives in its own component; this move was not intended to change behavior.
- Proposal, PR and issue templates added for contributors.

## 1.1.0 - 2026-11-09

### Search
- Filter by a chart's radar note counts: directives such as `jumps:>10`, `mines:0` and `hands:0`, with comparisons (`>=`, `>`, `<=`, `<`) and ranges (`jumps:10-20`, `mines:1..5`). `taps:` counts taps and hold notes together, matching the Taps/Holds column.

### Courses
- Ctrl+Z undoes the last removal from the course queue (one step).
- Quitting the app asks before discarding a course queue you have not saved, and the dialog's close button asks the same as Escape does.
- Reloading the library with a queue in progress asks what to do with the queue instead of discarding it silently.
- Saving warns before writing when a queued entry matches more than one chart in the library.
- Queue rows use the same difficulty tints as the main table, selected rows keep white text, and Delete/Backspace removes the selected rows.
- The Course Builder window remembers its size and position, including across restarts, and recovers if it was left partly off-screen. Its default size is wider, so the controls row fits.

### Windows
- The Advanced Search window remembers its size and position too, with the same off-screen recovery.

### Under the hood
- The Course Builder and the Advanced Search dialog now live in their own modules (`course_builder.py`, `advanced_search.py`) and share the row-tint rule from `row_tints.py`; layout sizes are centralized in `theme.py`. These moves were not intended to change behavior.
- README corrections: score matching also keys on an Edit chart's description, and the layout constants live in `theme.py`.

## 1.0.0 - 2026-11-07

First release. Written against ITGmania v1.3.0 stable. Needs Python 3.10 or newer.

### Library table
- Reads ITGmania's song cache and a player's `Stats.xml` (read-only) into one table with chart details, best scores, grades, play counts and tech counts.
- Saves a snapshot of the parsed library, so later launches start from it until you choose Load / refresh.
- Sort by any column; drag headings to reorder and dividers to resize; show or hide columns by group.
- Rows are tinted by difficulty.
- Export the full library to CSV.

### Search and filters
- Free-text search plus field filters: meter, BPM, length, title, artist, pack, difficulty, grade, score, percent, NPS and tech counts.
- Advanced search window that fills from the search bar and keeps any filter it has no box for.
- Filter by pack, steps type, difficulty, and scored charts only.

### Distribution panel
- Optional side panel (needs `matplotlib`) charting Meter, Difficulty and BPM for the current view; clicking a bar filters the table.

### Courses
- Course builder: queue charts, reorder them, then save a new `.CRS` file or append to an existing one without changing its existing contents. It warns when trailing `#MODS` or `#GAINSECONDS` directives could affect the appended entries.

### Other
- Help → About shows the version and license.
- Every color and font is defined in `theme.py`.
- Released under the MIT License.
