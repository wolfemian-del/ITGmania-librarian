> **Provenance:** scouting book report by Grok, 2026-12-30, delivered as a file by Ian; body below is verbatim as delivered, only this header added. Commissioned for Proposal 0044 (`docs/proposals/0044-library-writing.md` §2.3), which records which claims it relies on and their audit status.
>
> **Erratum (2026-12-30, Claude's Revision 5 lane on PR #435):** the duplicate-lines row below says add/remove uses "`gsub` of first match pattern". That is wrong: `addOrRemoveFavorite`'s unanchored `string.gsub` replaces every occurrence, so toggling `Pack/Song` with only `OtherPack/Song` favorited deletes that favorite and mangles the following line — verified by executing the unmodified handler under Lua 5.1 with stand-ins. Proposal 0044 §2.3 states the corrected behaviour; the body below is left verbatim as delivered.

# Simply Love favorites / playlists write-safety

**Audience:** Ian  
**Scope:** Theme 5 scouting (library writing) — book report, not a PR review  
**Pin verified:** Simply Love **v5.9.0**, Git tag `5.9.0` → commit `dd06138b15492f4136796dfe4b6708ced0f7b9eb`  
**Method:** Source read only (tag tree + raw files). Game was not run. Claims tagged `[CODE]` / `[RAN]` / `[INFERRED]` / `[UNVERIFIED]` with file and function.

---

## Plain language (read this first)

**Where the files live**

- **Favorites:** one file per profile: `{ProfileDir}/favorites.txt`.
- **Playlists:**  
  - personal: `{ProfileDir}/Playlists/*.txt`  
  - machine (theme): `{Theme}/Other/Playlists/*.txt`

**On-disk shape (favorites)**

- Song lines look like `PackFolder/SongFolder` (group + song directory names from the song path, not display titles).
- Optional section headers are lines that start with `---` (e.g. `---Cringle's Super Cool Stamina Playlist`).
- Theme writes with `\n` line endings via `RageFile:Write`. Encoding is whatever Lua / RageFile emit (no explicit UTF-8/BOM handling in this script).

**When the theme touches them**

- **Favorites are theme-owned.** The theme both reads and **rewrites the whole file**:
  1. On every **add/remove favorite**, it reads the whole file into a string, mutates that string, writes the whole string back, then regenerates in-memory lists.
  2. On **Select Music entry** and **profile set**, `generateFavoritesForMusicWheel()` re-reads the file, normalizes structure (adds a `---` header if missing), **re-sorts songs by title within each section**, and **writes the whole file back** if there was content.
- **Playlists are not written by the theme.** The theme only lists `.txt` files and hands an absolute path to the engine (`SONGMAN:SetPreferredSongs(..., true)`). There is no playlist rewrite path in the Lua we inspected.

**External edit while the game is running**

- Favorites: **not safe.** Any later theme write (add/remove, or regenerating the music-wheel list on Select Music / profile change) overwrites the file from what the theme last read or from its normalized in-memory structure. There is **no merge**.
- Playlists: theme does not rewrite them. Concurrent engine use of Preferred sort is out of scope of theme Lua; the on-disk playlist file itself is not rewritten by Simply Love.

**Missing packs/songs**

- Favorites **paths are kept** on rewrite even when `SONGMAN:FindSong` fails. Missing songs sort to the end of a section (nil title) and are written back as the same path string. Matching for add/remove is **case-sensitive** exact path + newline.

**Favorites vs playlists**

- Different paths. Favorites: full theme read/write lifecycle. Playlists: theme discover + engine load only; save timing for playlists is “never, by the theme.”

**Closed-game external writer**

- No signing, hashes, or companion sidecars for these files in the theme code reviewed.
- Favorites: order of songs **inside a section is not stable** across a Select Music visit — the theme re-sorts by display title. Section order is preserved as parsed. Duplicates are not explicitly deduped on regenerate.
- Playlists: as long as the theme is not involved in writing, an external writer with the game closed is the intended model (shareable text files).

---

## Detail

### Pin confirmation

| Item | Value | Tag |
|------|--------|-----|
| Release | Simply Love for ITGmania v5.9.0 | `[CODE]` tag `5.9.0` |
| Commit | `dd06138b15492f4136796dfe4b6708ced0f7b9eb` | `[CODE]` GitHub refs/tags/5.9.0 |
| Primary files | `Scripts/SL-FavoritesHandler.lua`, `BGAnimations/ScreenSelectMusic overlay/SortMenu/default.lua`, `…/SortMenu/SortMenu_InputHandler.lua`, `…/overlay/default.lua` | `[CODE]` |

Repo notes that pin v5.9.0 match this tag. `[CODE]`

---

### 1. Location and on-disk format

#### Favorites path

```lua
getFavoritesPath = function(player)
    local path = PROFILEMAN:GetProfileDir(
                     ProfileSlot[PlayerNumber:Reverse()[player] + 1]) ..
                     "favorites.txt";
    return path;
end
```

`[CODE]` `Scripts/SL-FavoritesHandler.lua` — `getFavoritesPath`

So the file is **inside the StepMania/ITGmania profile directory**, named exactly `favorites.txt` (not under a subfolder).

#### Playlist paths

- Machine: `THEME:GetCurrentThemeDirectory().."Other/Playlists/"` listing `*.txt`  
  `[CODE]` `SortMenu/default.lua` — `AddPlaylists`
- Personal: `PROFILEMAN:GetProfileDir(...) .."/Playlists/"` listing `*.txt`  
  `[CODE]` same function
- On select:  
  - personal → `profileDir .. "Playlists/" .. name .. ".txt"` with `SONGMAN:SetPreferredSongs(..., true)`  
  - machine → `THEME:GetPathO("", "Playlists/" .. name .. ".txt")`  
  `[CODE]` `SortMenu_InputHandler.lua`

#### Line grammar (favorites)

| Element | Grammar | Source |
|---------|---------|--------|
| Song line | `{group}/{song}` where those are path components from `GetSongDir()` (`arr[3].."/"..arr[4]` after `split("/", songDir)`) | `[CODE]` `addOrRemoveFavorite` |
| Section header | Line matching `^---` ; name is the rest after stripping `---` | `[CODE]` `generateFavoritesForMusicWheel` |
| Legacy / first favorite | If file does **not** start with `---`, a default section `{ProfileName}'s Favorites` is synthesized in memory before parse continues | `[CODE]` `generateFavoritesForMusicWheel` |
| Separators | Split on `[^\r\n]+` (handles `\n` and `\r\n` on **read**) | `[CODE]` `generateFavoritesForMusicWheel` |
| Write endings | Concatenation uses `"\n"` only | `[CODE]` both write sites |
| Trailing newline | Song append uses `path .. "\n"`; regenerate writes `---%s\n` and `%s\n` per song — last line ends with `\n` if any content written | `[CODE]` |
| Encoding / BOM | Not specified in this script | `[UNVERIFIED]` engine `lua.ReadFile` / `RageFile` defaults |

Example conceptual file after a regenerate:

```text
---Alice's Favorites
Some Pack/Some Song
Other Pack/Other Song
---Custom Section
Yet Another Pack/Song
```

Note: header `Name` is stored after `gsub("---", "")` (all `---` substrings removed, not only a prefix). `[CODE]` line handling in `generateFavoritesForMusicWheel`.

Playlists use the same Preferred-songs text idea (engine `SetPreferredSongs` on a `.txt`); the theme does not re-encode them. Exact playlist line grammar beyond “text file the engine accepts for Preferred” is **engine-defined**, not reimplemented in Simply Love. `[INFERRED]` from `SetPreferredSongs` usage; `[UNVERIFIED]` engine parser details.

---

### 2. When the theme reads vs rewrites

#### Reads

| Event | What | Tag |
|-------|------|-----|
| `addOrRemoveFavorite` | Full file → string via `lua.ReadFile` | `[CODE]` |
| `generateFavoritesForMusicWheel` | Full file → string; parse lines into sections/songs; fill `SL[pn].Favorites` | `[CODE]` |
| Select Music `InitCommand` | Calls `generateFavoritesForMusicWheel()` | `[CODE]` `ScreenSelectMusic overlay/default.lua` |
| `PlayerProfileSetMessageCommand` | Calls `generateFavoritesForMusicWheel()` | `[CODE]` same |
| Sort menu “Preferred” / playlist pick | Does **not** re-parse in Lua; passes path to `SONGMAN:SetPreferredSongs` | `[CODE]` `SortMenu_InputHandler.lua` |

#### Writes (favorites only)

| Event | Behavior | Tag |
|-------|----------|-----|
| `addOrRemoveFavorite` | After string mutate: `RageFile` open mode `2`, `Write(favoritesString)`, close. Then `generateFavoritesForMusicWheel()`. | `[CODE]` |
| `generateFavoritesForMusicWheel` | If `strToWrite ~= ""`, **overwrite** same path with normalized `---sections` + sorted song paths. | `[CODE]` |
| Guest / non-persistent profile | `addOrRemoveFavorite` forces `favoritesString = ""` and still attempts write path logic only when current song exists; favorites list not meaningful for guests the same way | `[CODE]` |

There is **no** profile-save hook in `SL-FavoritesHandler.lua` that batches favorites only on `ScreenProfileSave`. Writes are **immediate** on add/remove and **opportunistic full normalize-write** whenever the music-wheel favorites generator runs. `[CODE]`

#### External edit while game is running

1. Theme holds no long-lived file lock in Lua; each op is read → work → write. `[CODE]`
2. **Add/remove** starts from a **fresh disk read** of the whole file, then writes the whole result. An external change that landed *before* that read is incorporated into the string edit; one that lands *during* write loses the race. `[INFERRED]` from single-threaded read/write pattern; no merge algorithm present. `[CODE]` absence of merge.
3. **`generateFavoritesForMusicWheel`** rebuilds from disk, then **reorders songs by title** and writes that back. External order inside a section is **clobbered** on the next Select Music init / profile set / post-favorite regenerate. `[CODE]`
4. Therefore: external edits **do not merge** with in-session theme state; they either win until the next theme rewrite or are **overwritten** wholesale.

Playlists: theme never calls `RageFile` write on playlist paths in the files reviewed. `[CODE]` search of favorites handler + SortMenu path. Engine behavior if Preferred list is loaded is separate. `[UNVERIFIED]`

---

### 3. Missing packs/songs; case sensitivity

**Preserve path on rewrite**

```lua
listofavorites[...].Songs[...] = {
    Path = line,
    Title = SONGMAN:FindSong(line) and SONGMAN:FindSong(line):GetDisplayMainTitle() or nil
}
SL[...].Favorites[...] = SONGMAN:FindSong(line)  -- may be nil
```

Then write uses `song.Path` always. Sort treats `Title == nil` as after titled songs. `[CODE]` `generateFavoritesForMusicWheel`

So orphaned **path strings are preserved** on theme rewrite; they are not dropped or rewritten to a canonical existing song. Display/Preferred wheel may omit songs the engine cannot resolve — that is engine-side when building Preferred. `[INFERRED]`

**Case sensitivity**

Add/remove match:

```lua
string.match(favoritesString, strPlainText(arr[3] .. "/" .. arr[4]) .. "\n")
```

`strPlainText` only escapes pattern metacharacters; it does **not** fold case. Matching is **case-sensitive**. `[CODE]` `strPlainText`, `addOrRemoveFavorite`

`SONGMAN:FindSong(line)` case rules are engine-defined. `[UNVERIFIED]`

---

### 4. Same code path or different? Save timing differences

| Concern | Favorites | Playlists |
|---------|-----------|-----------|
| Discovery | `getFavoritesPath` / existence checks | Dir listing under profile `Playlists/` or theme `Other/Playlists/` |
| Mutation UI | Sort menu “AddFavorite”, pad codes `Favorite1`/`Favorite2` | No theme “edit playlist” writer found |
| Persist | Theme writes `favorites.txt` immediately | User/external creates `.txt`; theme only loads |
| Preferred sort | `SetPreferredSongs(getFavoritesPath(pn), true)` | `SetPreferredSongs(playlistPath, true)` |
| Normalize/sort on load | Yes — regenerate rewrites sorted | No theme rewrite |

`[CODE]` FavoritesHandler + SortMenu + InputHandler + SelectMusic overlay.

Favorites are **not** deferred to profile save in this theme layer; they are written when the player favorites or when the wheel favorites generator runs. Playlists have **no theme save**.

---

### 5. External writer safety with the game closed

From theme source only:

| Risk | Favorites | Playlists | Tag |
|------|-----------|-----------|-----|
| Cryptographic signing / checksum companion | None in handler | None in SortMenu | `[CODE]` absence |
| Required sidecar files | None | None | `[CODE]` |
| Ordering significance | **Yes for humans**; **theme re-sorts by title within section** on regenerate, so manual song order is not durable across Select Music | Ordering is whatever the engine’s Preferred parser does; theme does not reorder files | `[CODE]` / `[UNVERIFIED]` engine |
| Duplicate lines | No explicit dedupe on regenerate; add/remove looks for one `path\n` occurrence via `gsub` of first match pattern | N/A for theme writer | `[CODE]` |
| Partial write / atomicity | Single `Write` of full string; no temp-file swap in Lua | N/A | `[CODE]`; `[UNVERIFIED]` OS-level atomicity |
| Header normalization | File without leading `---` gets a default section name injected on regenerate | N/A | `[CODE]` |

**Practical guidance for a librarian external writer**

- Prefer writing **favorites.txt** only when ITGmania is **not** running, and expect the **next** Select Music session to re-sort songs within sections and ensure `---` headers.
- Preserve `PackFolder/SongFolder` path form; do not use display titles.
- Playlists under `Playlists/*.txt` are the lower-risk shareable surface: theme does not rewrite them.
- Do not rely on duplicate suppression or stable intra-section order for favorites under current theme behavior.

---

## What was read vs run

| Activity | Done? |
|----------|--------|
| Confirm tag `5.9.0` → `dd06138…` | Yes (GitHub API) |
| Read `Scripts/SL-FavoritesHandler.lua` (full, 165 lines) | Yes |
| Read SortMenu `default.lua` playlist/favorites sections | Yes |
| Read `SortMenu_InputHandler.lua` Preferred/playlist branches | Yes |
| Read SelectMusic overlay `default.lua` init/profile hooks | Yes |
| Read `Graphics/MusicWheelItem Song NormalPart/Favorites.lua` indicator | Yes |
| Search tree for other `Playlists` / `SongManager` writers | Yes (listing only; no other theme writers found) |
| Run ITGmania / play a profile | **No** |
| Inspect engine `SONGMAN:SetPreferredSongs` C++ | **No** (`[UNVERIFIED]`) |

---

## Source index (v5.9.0)

- `Scripts/SL-FavoritesHandler.lua` — `getFavoritesPath`, `addOrRemoveFavorite`, `generateFavoritesForMusicWheel`, `strPlainText`
- `BGAnimations/ScreenSelectMusic overlay/default.lua` — `InitCommand`, `PlayerProfileSetMessageCommand`, `CodeMessageCommand`
- `BGAnimations/ScreenSelectMusic overlay/SortMenu/default.lua` — `AddFavorites`, `AddPlaylists`
- `BGAnimations/ScreenSelectMusic overlay/SortMenu/SortMenu_InputHandler.lua` — Preferred / PersonalPlaylist / MachinePlaylist / AddFavorite
- `Graphics/MusicWheelItem Song NormalPart/Favorites.lua` — wheel icon vs `SL[pn].Favorites`

---

*Report prepared for Ian · Simply Love favorites/playlists write-safety · pin v5.9.0 · source-only.*
