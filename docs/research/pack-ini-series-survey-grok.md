> **Provenance:** research survey by Grok, 2026-11-28. Delivered as a file by Ian; body below is verbatim as delivered, only this header added. This is the Pack.ini + Series factual base for Proposal 0025 (`docs/proposals/0025-pack-series-view.md` §2), which records which of its load-bearing claims were checked against the v1.3.0 engine source.

# ITGmania v1.3.0 — Pack.ini and Series survey
**For:** wolfemian-del/ITGmania-librarian theme 2 (pack / series view)  
**Basis:** notes repo `wolfemian-del/itgmania-notes` (`INDEX.md`, `notes/itgmania_series_notes.txt` rev 2026-11-22-a), then engine source at tag **v1.3.0** (`8a3bf8884a`).  
**Method:** every load-bearing claim below is tagged `[CODE]` with file and function (or line range on that tag), or `[UNVERIFIED]` / `[INFERRED]` where the source does not settle it. Nothing was run in-game.

---

## 1. Pack.ini parsing

### Fields the engine reads
From `Group::Group` in `src/Group.cpp` (v1.3.0):

| Key | Stored in | Notes |
|-----|-----------|--------|
| `Version` | `m_iVersion` | **Gate:** if missing or empty after trim, the rest of the file is ignored. Any non-empty string is accepted; the numeric value is stored but no other code branches on it. Default constant `INI_VERSION = 2`. |
| `DisplayTitle` | `m_sDisplayTitle` | Empty → falls back to folder basename. |
| `SortTitle` | `m_sSortTitle` | Empty → folder basename. |
| `TranslitTitle` | `m_sTranslitTitle` | Empty → current DisplayTitle. |
| `Series` | `m_sSeries` | Free text; empty or absent = no series. |
| `Banner` | `m_sBannerPath` | Relative path/pattern for the **pack** banner. |
| `SeriesBanner` | `m_sSeriesBannerPath` | Relative path/pattern for the **series** banner (see §3). |
| `SyncOffset` | `m_fSyncOffset` | Only `"NULL"` or `"ITG"` accepted; else warn and keep default. |
| `Year` | `m_iYearReleased` | Stored; no sort/use found in the series path. |

Lua exposes: `GetGroupName`, `GetSortTitle`, `GetDisplayTitle`, `GetTranslitTitle`, `GetSeries`, `GetSyncOffset`, `HasPackIni`, `GetBannerPath`, `GetYearReleased`. There is **no** `GetSeriesBanner` on Group; themes use `SONGMAN:GetSeriesBannerPath(sSeries)`. [CODE: Group.cpp LunaGroup]

Filename looked for: literal `"Pack.ini"` (`const std::string INI_FILE = "Pack.ini"`). Case sensitivity is the host filesystem’s. [CODE: Group.cpp] Platform behaviour [UNVERIFIED].

### What counts as a valid Pack.ini
The file is ignored (Series included) unless the section named exactly `[Group]` has a non-empty `Version` after trim. [CODE: Group.cpp ~lines that call `ini.GetValue("Group", "Version", sVersion); Trim(sVersion); if (!sVersion.empty()) { ... }`]

- Missing file → defaults only (no Pack.ini, Series empty, banner search falls back to `*.png` etc.). [CODE]
- Read failure → warn and return early with defaults. [CODE]
- Empty or whitespace-only Version → entire file ignored; warning logged. [CODE]
- Any non-empty Version (including `"1"`, `"2"`, `"foo"`) → all other keys are read. The release notes’ “version 2 for SeriesBanner” is documentation only; the parser does not enforce it. [CODE]

### Parsing rules (IniFile + Group)
[CODE: `src/IniFile.cpp` `IniFile::ReadFile`, `src/XmlFile.cpp` / `XmlFile.h` attribute map, `Group.cpp` field loop]

- Section header must begin with `[` and end with `]`; the name between is taken as-is (untrimmed). Leading/trailing spaces on the line make a different section name, so `"  [Group]"` is not `[Group]`. [CODE: IniFile.cpp case `'['`]
- Key names are exact and case-sensitive (`std::map`). `series=` does not match `Series`. [CODE]
- Values are trimmed of `\r`, `\n`, `\t`, space only (`Trim`). No case-folding, no Unicode normalisation. [CODE: Group.cpp after each `GetValue`; RageUtil Trim]
- Comments: lines starting with `;`, `#`, or `//` / `--` are skipped. [CODE: IniFile.cpp]
- Duplicate keys in the same section: last wins (`AppendAttr` returns the existing node; `SetValue` overwrites). [CODE: XmlFile.cpp `AppendAttr` / `AppendAttrFrom` with default overwrite]
- Repeated `[Group]` headers re-open the same child; later keys merge into it. [CODE: IniFile.cpp `GetChild` then `AppendChild` only if null]
- Encoding: lines go through `utf8_remove_bom`; otherwise treated as the filesystem/RageFile encoding. Non-UTF8 / wrong encoding is not specially handled beyond that. [CODE] Behaviour with invalid UTF-8 [UNVERIFIED]
- Whitespace around `=` is trimmed on the key side; value is the rest of the line after the first `=`, then Trim’d. [CODE]

Series is **not** written into the song cache. The librarian must read Pack.ini itself. [CODE: series notes 13a; grep of GetSeries usage]

---

## 2. Series grouping

### How packs join a series
On `AddGroup`, if `group->GetSeries()` is non-empty after trim:

```text
Series& series = m_mapNameToSeries[group->GetSeries()];
series.sName = group->GetSeries();  // once
series.groups.insert(group);
```

[CODE: SongManager.cpp `AddGroup`]

- Key is the **exact** trimmed string. `std::map<std::string, Series>` and later `!=` comparisons are byte-exact / case-sensitive. [CODE]
- Empty `Series=` or missing key → pack has no series (`m_sSeries` stays `""`). [CODE: Group.cpp]
- Duplicate series names that differ only by case are **different** series. [CODE + INFERRED for wheel presentation]
- Multiple packs with the identical Series string share one `Series` object; their Group* pointers are stored in an unordered_set. [CODE]

### Wheel parent rows (v1.3.0)
In `MusicWheel` SORT_SERIES path, songs are first sorted by `(series, pack SortTitle)` then walked in order. A new `WheelItemDataType_ParentSection` is emitted whenever the series string changes and is non-empty. There is **no** “at least two packs” check in v1.3.0. [CODE: MusicWheel.cpp ~925–947]

Consequently: a series used by a single pack still gets a parent row in v1.3.0. [CODE]

Sort key used before that walk [CODE: SongUtil.cpp `SortSongPointerArrayByParentSectionName`]:

```text
"1" + MakeSortString(Series) + '\x01' + MakeSortString(SortTitle)
```

or, for packs with no series, `"1" + MakeSortString(SortTitle)`.  
`MakeSortString` uppercases and pushes names starting with non-alphanumeric to the end. Stable sort; no pack-identity tie-breaker. Packs with the same Series and SortTitle may interleave arbitrarily. [CODE + INFERRED]

Standalone packs (no Series) sit in the same list, ordered by their SortTitle among the series names. [CODE]

---

## 3. SeriesBanner resolution and fallback

### Resolution while loading
Inside `AddGroup`, for each pack that has a Series:

- If the series already has a non-empty `sBannerPath`, skip.
- Else if this pack’s `SeriesBanner` is non-empty, call  
  `GetDirListing(sDir + sGroupDirName + "/" + SeriesBanner, …, false, true)`.
- If the listing returns **at least one** entry (file **or** directory), set `series.sBannerPath` to that first entry (full path). Later packs cannot override. [CODE: SongManager.cpp AddGroup]

“Resolves” therefore means: the FileDB listing for that pattern is non-empty. There is no image-type or extension check at this stage. [CODE]

### Wildcard / match rules
`GetDirListing` → `FilenameDB::GetFilesSimpleMatch` [CODE: RageUtil_FileDB.cpp]:

- 0 `*`: exact name match (case-insensitive via the File set’s lowercased key).
- 1 `*`: `beginning*ending`.
- 2 `*`: `beginning*containing*ending`.
- More than two `*` or other wildcards: not specially supported; `?` is literal.
- Match is case-insensitive. A directory name that matches counts as a hit.

### Order of “first”
Packs are registered from `mapGroupSongDirs`, a `std::map<std::string, …>` keyed by pack folder name. Iteration is **byte-order, case-sensitive** (`"Zeta"` before `"alpha"`). `SortRStringArray` (case-insensitive) is used earlier for the directory listing, but the map’s ordering is what drives `AddGroup`. [CODE: SongManager.cpp LoadSongDir / AddGroup]

So the first pack **in byte-order of folder name** whose SeriesBanner resolves wins.

### Fallback when no SeriesBanner resolved
`SongManager::GetSeriesBannerPath(sSeriesName)` [CODE: SongManager.cpp]:

1. If the series has a stored `sBannerPath`, return it.
2. Else pick the Group* in `series.groups` with the **smallest** `GetGroupName()` under `std::string::operator<` (again byte-order, case-sensitive).
3. Return that pack’s ordinary group banner via `GetSongGroupBannerPath` (which itself may be empty).
4. Empty string → theme’s fallback banner at display time. [CODE Banner path usage; notes 13b]

The fallback does **not** skip packs whose own banner is empty; the alphabetically-first pack’s banner is used even if blank. [CODE]

### Pack banner vs series banner
Pack banner resolution (separate path in `AddGroup`): prefers Pack.ini `Banner=` via GetDirListing, then `*.png` / `*.jpg` / `*.jpeg` / `*.gif` / `*.bmp` in the pack folder, then the same extensions next to the pack folder. [CODE: SongManager.cpp AddGroup] SeriesBanner has none of those automatic extension searches.

---

## 4. One-pack series

**v1.3.0:** yes — a series with a single pack still produces a parent row. [CODE: MusicWheel.cpp 925–947; no size check]

**Beta (post-v1.3.0):** commit `05507f6b40` (“Only display series that have more than 1 group”) makes `GetGroupsInSeries(series).size() <= 1` treat the pack as having no series for the wheel, so no parent row. Sort position still uses the Series= string. Present on beta head as of the notes’ spot-check (9778a4e36a). [CODE on beta; not in v1.3.0]

---

## 5. Other pack-folder data the view may need

| Item | Source | Notes |
|------|--------|--------|
| Pack display name | Pack.ini `DisplayTitle` or folder basename | Shown on pack rows (via ShortenGroupName). |
| Pack sort key | Pack.ini `SortTitle` or folder basename | Controls order inside a series and among standalone packs. |
| Pack identity | Folder basename (`GetGroupName`) | Stable identity; not the display title. |
| Pack banner | Pack.ini `Banner` + extension search | See §3. |
| Series label | Exact `Series=` string, then `ShortenSeriesName` (Translations.xml `<Series>`) | Shortening affects display only, not grouping. |
| Series banner | See §3 | |
| HasPackIni | `Group::HasPackIni()` | True only when Version was non-empty. |
| SyncOffset / Year | Pack.ini | Not required for the pack/series view layout. |
| Song list / counts | Cache + filters | Series row count = songs (after style filter), not packs. [CODE: MusicWheel] |

Nothing else under the pack root is required for Series membership; the engine does not read a separate series.ini or similar.

---

## 6. v1.3.0 vs beta differences the app would depend on

| Behaviour | v1.3.0 | Beta (as of notes) |
|-----------|--------|---------------------|
| One-pack series parent row | Yes | No (`GetGroupsInSeries().size() > 1`) |
| SeriesBanner resolution / fallback | As above | Unchanged (spot-checked) |
| Pack.ini keys / Version gate / trim | As above | Unchanged (Group.cpp byte-identical) |
| SORT_SERIES remembered as preferred sort / profile | No (`IsSongSort` false for SORT_SERIES) | Yes (`200c304220`) |
| Enum order of SortOrder | v1.3.0 layout | Reordered (several commits); saved profile values may need care |

For a librarian that only **displays** packs/series from Pack.ini + cache, the critical fork is the one-pack parent-row rule. Targeting v1.3.0 stable means always showing a parent for any non-empty Series; a future “match beta” mode would suppress single-pack parents.

---

## 7. Edge cases the design must handle

1. **Missing Pack.ini** — pack has no Series, default titles, banner from extension search.
2. **Pack.ini without non-empty Version** — treated as missing; Series ignored; warn in engine log only.
3. **Empty `Series=`** after trim — no series.
4. **Case variants** of the same intended series (`"ITL Online"` vs `"ITL online"`) — separate series, possibly adjacent parent rows. [CODE grouping; INFERRED wheel]
5. **Duplicate `Series=` lines** in one file — last wins.
6. **SeriesBanner that is a directory or non-image** — “resolves”; display may fall back later. [CODE resolve; INFERRED display]
7. **SeriesBanner with 0/1/2 `*`** — works; more exotic patterns limited. Case-insensitive match.
8. **No pack supplies a resolving SeriesBanner** — alphabetically first pack’s banner (may be empty).
9. **Single-pack series** — parent row in v1.3.0; not on beta.
10. **Pack with zero loaded songs** — removed before AddGroup; cannot contribute Series or banner. [CODE notes 3]
11. **Same folder name under two song roots** with different Pack.ini — which Pack.ini wins is load-order / VFS dependent. [UNVERIFIED; open check G6 in notes]
12. **Filename case** `Pack.ini` vs `pack.ini` — OS-dependent. [UNVERIFIED per platform]
13. **Wrong encoding / BOM** — BOM stripped; other encoding issues [UNVERIFIED].
14. **Comments and whitespace** — supported as above; do not treat as data.
15. **SortTitle collisions** inside one series — stable_sort, no secondary pack-id key; order not guaranteed. [CODE]

---

## 8. Constraints on later themes (ground-clearing)

- Series membership and banner data live **only** in Pack.ini (plus runtime banner resolution). Do not assume the song cache will ever carry Series; the extra read is permanent for this feature.
- Identity of a pack is the **folder name**, not DisplayTitle. Later themes that rename or merge packs must key on folder path/name.
- Series name is an opaque exact string. Do not case-fold, trim beyond what the engine does, or invent a “series sort title” — the engine has none.
- Banner paths are relative to the pack folder and may be patterns. A view that pre-resolves banners should mirror GetDirListing rules (or show the raw SeriesBanner string and let the UI layer resolve).
- One-pack series behaviour is version-sensitive. Prefer a data model that can represent “series with N packs” and let the UI decide whether to show a parent for N=1, rather than hard-coding v1.3.0’s always-show rule into storage.
- Do not bake in Simply Love’s default-sort or “Hide Inactive Series” metrics; those are theme choices. The engine metrics (`OnlyShowActiveParentSection`, etc.) are wheel-only and do not affect what the librarian should store.
- Avoid assuming SeriesBanner is unique or that the first pack in load order “owns” it; ownership is pure byte-order of folder names at load time.

---

## Sources

1. `wolfemian-del/itgmania-notes` — `INDEX.md` (topic “Series feature”), `notes/itgmania_series_notes.txt` (sections 1–13, rev 2026-11-22-a).
2. Engine tag **v1.3.0** (`8a3bf8884a`):
   - `src/Group.cpp` — Pack.ini parse, fields, Version gate
   - `src/IniFile.cpp`, `src/XmlFile.cpp` / `XmlFile.h` — INI section/key rules, last-wins
   - `src/SongManager.cpp` — `AddGroup` series registration & SeriesBanner resolve; `GetSeriesBannerPath` fallback
   - `src/MusicWheel.cpp` — SORT_SERIES parent-row construction (no min-size check)
   - `src/SongUtil.cpp` — `SortSongPointerArrayByParentSectionName`, `MakeSortString`
   - `src/RageUtil_FileDB.cpp` — wildcard match (0/1/2 `*`), case-insensitive listing
3. Beta differences only as documented in series notes §12 / §13d (not re-diffed beyond the notes’ spot-check claims).

No claim above rests on memory alone; where the notes and source agree, both are cited implicitly via the CODE tags pointing at the engine.
