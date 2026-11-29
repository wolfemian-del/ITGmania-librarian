> **Provenance:** research survey by Gemini 4 Hydrogen, 2026-11-28. Delivered as a file by Ian; body below is verbatim as delivered, only this header added. This is the Songs-folder discovery factual base for Proposal 0025 (`docs/proposals/0025-pack-series-view.md` §2 and decision D6), which records which of its load-bearing claims were checked against the v1.3.0 engine source and the installer script.

# Survey: Finding the ITGmania Install's `Songs` Folder on Windows

**Date:** 2026-11-28 · **Type:** research survey only (no app code, branch, or PR created).

**Sources consulted (in order, per `AGENTS.md`):**

| Source | Version / Commit | Notes |
|---|---|---|
| `itgmania-notes` (`C:\dev\itgmania-notes\itgmania-notes`) | `INDEX.md` rev `2026-11-22-b`; `notes/itgmania_course_builder_findings.txt` (§11); `notes/itgmania_load_memory_findings.txt` (§7t) | Read first. |
| ITGmania engine source (`C:\dev\itgmania\itgmania`) | **v1.3.0** (`CMake/CPackSetup.cmake`, `CMake/Modules/NSIS.template.in`, `src/arch/ArchHooks/ArchHooks_Win32Static.cpp`, `src/RageFileManager.cpp`, `src/StepMania.cpp`, `src/PrefsManager.cpp`, `src/RageFileDriverDirect.cpp`, `src/RageFileDriverDirectHelpers.h/.cpp`, `src/archutils/Win32/SpecialDirs.cpp`, `src/ProductInfo.h`) | Verified directly. |
| `ITGmania-library-viewer` (`c:\dev\ITGmania-library-viewer`) | `main` (`README.md`, `docs/research/pack_series_view_research.md`, `itgmania_library/library_sources.py`, `library_media.py`, `library_stores.py`, `data_paths_dialog.py`) | Existing discovery and settings patterns. |
| Web search | 2026-11-28 | Checked Steam presence and how other StepMania/ITGmania tools locate installs. |

**Evidence tags:** `[CODE]` (verified in source, with file and symbol/line), `[INFERRED]` (reasoned from code, not executed), `[UNVERIFIED]` (could not be confirmed from source or execution).

---

## Plain-Language Summary

- **Where Windows users install ITGmania:** The official Windows installer defaults to `C:\Games\ITGmania` (not `Program Files`), writes an install-path entry to the Windows Registry (`Software\ITGmania Developers\ITGmania`), and places `ITGmania.exe` inside `Program\` with `Songs\` as its sibling at the install root. ITGmania is not on Steam. Portable or manually copied installs have no registry entry.
- **How the engine finds `Songs`:** At startup, ITGmania asks Windows for the running `ITGmania.exe` path, steps up one folder (the install root), and mounts `<install_root>\Songs` read-only. Unless `Portable.ini` exists at that root, it then mounts `%APPDATA%\ITGmania\Songs` on top, followed by any `AdditionalFolders*` and `AdditionalSongFolders*` from `Preferences.ini` (and `Data/Static.ini`).
- **Why the Librarian app misses the install `Songs` folder today:** The app's `library_media.song_roots(cache_dir)` derives `%APPDATA%\ITGmania` from `Cache\Songs` and already reads `Preferences.ini` for `AdditionalSongFolders*` and `AdditionalFolders*`. That works for portable installs (where `Cache\Songs` is inside the install root), but for standard installs `Cache\Songs` lives in `%APPDATA%\ITGmania`, so the install root (`C:\Games\ITGmania`) cannot be inferred from `cache_dir`.
- **Recommended discovery order:** (1) saved setting in `settings.json`, (2) portable-install check via `cache_dir`, (3) Windows Registry (`ITGmania Developers\ITGmania`, then Uninstall / `.smzip` fallback), (4) common paths starting with `C:\Games\ITGmania`, (5) file-dialog fallback accepting either `ITGmania.exe` (under `Program\`) or a `Songs` folder directly.
- **When no `Songs` folder is found:** Do not block startup and do not silently label unlocated packs as having "no series". Warn in the Pack/Series view with a link to **File → Data paths…**, and distinguish "no `Pack.ini` / no `Series=`" from "pack folder not found in any known `Songs` root".

---

## 1. Where Windows Users Install ITGmania

1. **Official Windows installer default (`C:\Games\ITGmania`):**
   - The Windows release package is built with CPack's NSIS generator (`CPACK_GENERATOR NSIS`) `[CODE: CMake/CPackSetup.cmake:17; .github/workflows/release.yml:63-64]`.
   - `CPACK_NSIS_INSTALL_ROOT` is `"C:\\Games"` and `CPACK_PACKAGE_INSTALL_DIRECTORY` is `"ITGmania"`, producing the NSIS `InstallDir` default `C:\Games\ITGmania` `[CODE: CMake/CPackSetup.cmake:24,27; CMake/Modules/NSIS.template.in:28]`.
   - Executables are placed under `Program\` (`CPACK_NSIS_EXECUTABLES_DIRECTORY "Program"`), so the default executable path is `C:\Games\ITGmania\Program\ITGmania.exe` and its sibling `Songs` folder is `C:\Games\ITGmania\Songs` `[CODE: StepmaniaCore.cmake:13,23; CMake/CPackSetup.cmake:26]`.
   - It does **not** default to `Program Files` `[CODE: CMake/CPackSetup.cmake:27]`.

2. **Windows Registry records written by the installer:**
   - **Primary install-dir key:** `WriteRegStr SHCTX "Software\@CPACK_PACKAGE_VENDOR@\@CPACK_PACKAGE_INSTALL_REGISTRY_KEY@" "" $INSTDIR`, which evaluates to `Software\ITGmania Developers\ITGmania` (default value `""` = `$INSTDIR`) `[CODE: CMake/CPackSetup.cmake:2,25; CMake/Modules/NSIS.template.in:674]`. `SHCTX` resolves to `HKLM` (all users) or `HKCU` (current user) depending on the NSIS shell context `[CODE: CMake/Modules/NSIS.template.in:789,793]`.
   - **Uninstall entry:** `SHCTX\Software\Microsoft\Windows\CurrentVersion\Uninstall\ITGmania`, storing `UninstallString` (`"$INSTDIR\Uninstall.exe"`) and `DisplayIcon` `[CODE: CMake/CPackSetup.cmake:25; CMake/Modules/NSIS.template.in:500,677-718]`.
   - **`.smzip` file association:** `HKLM\SOFTWARE\Classes\smzipfile\shell\open\command` = `'"$INSTDIR\Program\ITGmania.exe" "%1"'` `[CODE: CMake/Modules/NSIS.template.in:722]`.
   - Note: `DeleteRegKey SHCTX` removes the install and uninstall keys on uninstall `[CODE: CMake/Modules/NSIS.template.in:872,878]`.

3. **Steam:**
   - ITGmania is **not** distributed via Steam; releases are distributed as the NSIS installer (and macOS/Linux archives) `[CODE: CMake/CPackSetup.cmake:16-80; .github/workflows/release.yml:18-68]`. (Web search confirms no Steam distribution.)

4. **Portable and manually copied installs:**
   - An install folder can be copied anywhere (e.g. `D:\Games\ITGmania`, `Desktop`, external drive). If a file named `Portable.ini` exists at the install root, the engine treats it as a portable install and keeps `Cache/`, `Save/`, and `Songs/` inside that folder `[CODE: ArchHooks_Win32Static.cpp:95-97; StepMania.cpp:795-798]`.
   - Portable or zip-extracted installs leave **no** registry entries `[INFERRED from NSIS-only registry writes]`.
   - Other custom locations users choose during installation or manual placement (e.g. `C:\ITGmania`, `D:\Games\ITGmania`, `%LOCALAPPDATA%\Programs\ITGmania`, `%ProgramFiles%\ITGmania`) have no special engine support beyond being valid `$INSTDIR` targets `[UNVERIFIED as to real-world frequency]`.

---

## 2. How the Engine Locates Its `Songs` Folder (v1.3.0)

1. **Executable path (`GetModuleFileName`):**
   - `RageFileManager::RageFileManager` calls `ChangeToDirOfExecutable(argv[0])` → `GetDirOfExecutable` `[CODE: src/RageFileManager.cpp:336-400,428]`.
   - On `_WIN32`, `GetDirOfExecutable` ignores `argv[0]` and calls `GetModuleFileName(nullptr, szBuf, sizeof(szBuf))`, strips the executable filename, and stores the directory in `RageFileManagerUtil::sDirOfExecutable` `[CODE: src/RageFileManager.cpp:340-361,400]`. It also `_chdir`s to `sDirOfExecutable + "/.."` `[CODE: src/RageFileManager.cpp:406]`.

2. **Install root (`/` and `<install_root>\Songs`):**
   - `StepMania.cpp:793` calls `FILEMAN->MountInitialFilesystems()` → `HOOKS->MountInitialFilesystems(sDirOfExecutable)` `[CODE: src/RageFileManager.cpp:452-454]`.
   - `GetMountDir(sDirOfExecutable)` splits `sDirOfExecutable` on `/` and drops the last segment (`join("/", asParts.begin(), asParts.end() - 1)`), i.e., **one level above the executable's directory** `[CODE: src/arch/ArchHooks/ArchHooks_Win32Static.cpp:53-64]`. Note that it does not check that the parent folder is literally named `Program`; any folder one level below the install root works `[CODE]`.
   - That parent directory is mounted read-only (`dirro`) at `/` `[CODE: ArchHooks_Win32Static.cpp:92-93]`, making `<install_root>\Songs` available at `/Songs`.

3. **Portable vs. `%APPDATA%\ITGmania`:**
   - `StepMania.cpp:795-798` checks `DoesFileExist("/Portable.ini")` (also checked in `ArchHooks_Win32Static.cpp:95`).
   - **Portable (`Portable.ini` present):** `MountDirectories(sDir)` mounts the 17 standard folders (`/Songs`, `/Cache`, `/Save`, `/Courses`, etc.) read-write (`dir`) at `<install_root>\...`, and `MountUserFilesystems()` is **not** called `[CODE: ArchHooks_Win32Static.cpp:66-89,95-97; StepMania.cpp:795-798]`.
   - **Standard (no `Portable.ini`):** `MountUserFilesystems()` mounts `SpecialDirs::GetAppDataDir() + PRODUCT_ID` with the same 17 subdirectories `[CODE: ArchHooks_Win32Static.cpp:100-103]`. `SpecialDirs::GetAppDataDir()` calls `SHGetFolderPath(..., CSIDL_APPDATA, ...)` (`%APPDATA%`) `[CODE: src/archutils/Win32/SpecialDirs.cpp:9-22]`, and `PRODUCT_ID` is `"ITGmania"` `[CODE: src/ProductInfo.h:16,23]`.

4. **Additional song folders (`Preferences.ini` & `Data/Static.ini`) and mount precedence:**
   - `PrefsManager` reads `Preferences.ini`, `Data/Static.ini` (which overrides `Preferences.ini`), and translates non-empty deprecated `AdditionalFolders` / `AdditionalSongFolders` over `AdditionalFoldersWritable` / `AdditionalSongFoldersWritable` `[CODE: src/PrefsManager.cpp:433-444,547-557]`.
   - `StepMania.cpp:826-835` calls `MountFolders` to mount `AdditionalFoldersReadOnly` and `AdditionalFoldersWritable` at `/`, and `AdditionalSongFoldersReadOnly` and `AdditionalSongFoldersWritable` at `/Songs` `[CODE: src/StepMania.cpp:715-725,826-835]`.
   - `AddFilesystemDriver` inserts each newly mounted driver at index `0` of `g_pDrivers` `[CODE: src/RageFileManager.cpp:701-706]`. Therefore, later mounts outrank earlier ones (and within a comma-separated list, the last entry wins) `[CODE]`.
   - Finally, `MountTreeOfZips(SpecialFiles::PACKAGES_DIR)` mounts `.zip` and `.smzip` files under `/Packages` at `/` `[CODE: src/StepMania.cpp:686-713,837]`.

---

## 3. How Other StepMania / ITGmania Tools Locate the Install

- **Chart editors / standalone tools (ArrowVortex, SMEditor):** Web search indicates these tools do not use Windows Registry discovery for ITGmania/StepMania installs; they operate as standalone/portable apps where users open files or configure paths manually `[UNVERIFIED at source level; web search summary]`.
- **`ITGmania-librarian` (this repo):**
  - `cache_dir_candidates()` guesses `%APPDATA%\ITGmania\Cache\Songs` on Windows `[CODE: itgmania_library/library_sources.py:463-480]`.
  - `song_roots(cache_dir)` derives `<user-data>/Songs` and `AdditionalSongFolders*` / `AdditionalFolders*` from `<user-data>/Save/Preferences.ini` (`user_data_root = cache_dir.parent.parent`) and explicitly notes that the install `Songs` root cannot be derived from `cache_dir` `[CODE: itgmania_library/library_media.py:94-139]`.
- **`itgmania-notes` course builder (`make_course_gui.py`):** Uses a `;`-separated multi-root field with a `Detect` button that probes `cache_dir.parent`, `cache_dir.parent.parent`, and `Courses` parent `[CODE in notes: itgmania_course_builder_findings.txt §11.3]`.

---

## 4. Edge Cases

| Edge case | Engine behaviour (v1.3.0) | Impact on Librarian discovery |
|---|---|---|
| **Multiple installs** (e.g. v1.3.0 + beta or portable copy) | All non-portable installs share `%APPDATA%\ITGmania` because `PRODUCT_ID` is `"ITGmania"` `[CODE: ProductInfo.h:16,23]`. NSIS registry keys record only the last installer run `[CODE: NSIS.template.in:674]`. | A portable or second install has no registry key (or overwrote the single key). Saved user preference must take priority over registry/common-path guesses. |
| **Exe moved after install** | `GetMountDir` mounts the parent of the exe's *current* folder as `/`; moving the exe directly to a drive root (`C:\ITGmania.exe`, `asParts.size() == 1`) triggers `ASSERT_M(asParts.size() > 1, ...)` `[CODE: ArchHooks_Win32Static.cpp:59-61]`. | If the user picks `ITGmania.exe` in a file dialog, verify `(exe.parent.parent / "Songs").is_dir()` (and ideally `exe.parent.name.casefold() == "program"`). Do not blindly trust a stale registry `$INSTDIR` without checking `Songs/` exists on disk. |
| **Songs on a different drive** | Supported via `AdditionalSongFolders*` / `AdditionalFolders*` in `Preferences.ini` or `Data/Static.ini` `[CODE: StepMania.cpp:826-835]`, or via NTFS junctions/symlinks. | `library_media.song_roots(cache_dir)` already reads `AdditionalSongFolders*` / `AdditionalFolders*` from `Preferences.ini` `[CODE: library_media.py:115-132]`. A user who overrides them only in `Data/Static.ini` needs a manual `Songs` folder fallback. |
| **Network path (`\\server\share\...` or mapped `Z:\`)** | Mapped drives (`Z:\`) behave like local paths. Raw UNC paths (`\\server\share`) are rewritten by `FixSlashesInPlace` to `//server/share` `[CODE: RageFileManager.cpp:714]`, and `CreateDirectories` in `RageFileDriverDirectHelpers.cpp:91-102` has an unresolved `// XXX: handle "//foo/bar" paths in Windows` comment and strips leading slashes `[CODE]`. | Python `pathlib.Path` can read `Pack.ini` over UNC paths and mapped drives, though each open has network latency `[INFERRED]`. |
| **Non-ASCII paths** | Engine v1.3.0 on Windows uses narrow/ANSI Win32 APIs (`GetModuleFileName` into `char[]`, `SHGetFolderPath` with `TCHAR`/`""`, `FindFirstFile`, `_open`) `[CODE: RageFileManager.cpp:342; SpecialDirs.cpp:11; RageFileDriverDirectHelpers.h:12,16]`. Characters outside the system ANSI code page fail in the engine `[INFERRED]`. | Python 3.10+ uses wide (`W`) Win32 APIs in `os`, `pathlib`, and `winreg`, so the Librarian handles arbitrary Unicode paths cleanly `[INFERRED]`. |
| **User with a second library** | Can be configured via `AdditionalSongFolders*` (merged into one VFS), a separate portable install (`Cache/Songs` is inside it), or swapped `Songs` folders. | Portable second library is already covered by `cache_dir.parent.parent / "Songs"`. A standalone/swapped `Songs` folder is covered if the file-dialog fallback allows selecting a `Songs` folder directly (not only `ITGmania.exe`). |

---

## 5. Recommended Discovery Order & Missing-Folder Behaviour

### Recommended discovery order (for the install `Songs` root on Windows)

`library_media.song_roots(cache_dir)` already finds `AdditionalSongFolders*`, `AdditionalFolders*`, and `<user-data>/Songs` (which **is** `<install_root>/Songs` for portable installs). To supply the missing **install `Songs` root** for standard installs:

1. **Saved setting in `settings.json`** (e.g. `install_songs_dir`): Use it if non-empty and `.is_dir()`. If saved but missing on disk, treat as dead (fall through or prompt in **Data paths…**, matching `DataPathsDialog` behavior for dead cache/stats paths).
2. **Portable-install check via `cache_dir`:** If `cache_dir` is set and `(cache_dir.parent.parent / "Portable.ini").is_file()` (or `(cache_dir.parent.parent / "Songs").is_dir()` when `cache_dir.parent.parent` is not `%APPDATA%\ITGmania`), `cache_dir.parent.parent / "Songs"` is already the install `Songs` folder and is already included by `song_roots(cache_dir)`.
3. **Windows Registry (`winreg`, Windows only):**
   - Check `HKLM\Software\ITGmania Developers\ITGmania` (default value `""`), then `HKCU\Software\ITGmania Developers\ITGmania` (default value `""`), checking both native and `KEY_WOW64_32KEY` views if needed.
   - Fallback keys: `HKLM`/`HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\ITGmania` (`UninstallString` parent), then `HKLM\SOFTWARE\Classes\smzipfile\shell\open\command` (parent of `Program\ITGmania.exe`).
   - Accept a candidate `$INSTDIR` only if `(Path(instdir) / "Songs").is_dir()` (and prefer candidates where `(Path(instdir) / "Program" / "ITGmania.exe").is_file()`).
4. **Common Windows locations:** Probe in order:
   - `C:\Games\ITGmania\Songs` (NSIS installer default)
   - `C:\ITGmania\Songs`
   - `%LOCALAPPDATA%\Programs\ITGmania\Songs`
   - `%ProgramFiles%\ITGmania\Songs` and `%ProgramFiles(x86)%\ITGmania\Songs`
   - Require `.is_dir()` (and prefer when `Program\ITGmania.exe` is present alongside it).
5. **File-dialog fallback (user selection in Data paths… / Pack-Series prompt):**
   - Let the user browse to **either** `ITGmania.exe` (accepting `exe.parent.parent / "Songs"` when it is a directory, and warning if the exe has no sibling `Songs` folder) **or** a `Songs` folder directly (for custom/second-library layouts).
   - Persist the resolved `Songs` folder path in `settings.json`.

### What the app should do when it cannot find a `Songs` folder at all

- **Do not block app startup:** The main table, search, distribution panel, and course builder run from `Cache/Songs` and `Stats.xml` alone, and many users keep all packs in `%APPDATA%\ITGmania\Songs` or `AdditionalSongFolders` (which `song_roots(cache_dir)` already finds).
- **Do not silently report "no series":** If a pack's folder is not found in any known `Songs` root (and no install `Songs` folder is configured/detected), distinguish **"Series unknown (pack folder not found)"** from **"No series"** (`Pack.ini` absent, or present without `Series=` / `Version=`).
- **Surface an actionable banner in the Pack/Series view:** Tell the user that the ITGmania install `Songs` folder was not found (so packs installed in the game folder may show unknown series) and offer a direct button to open **File → Data paths…** to locate `ITGmania.exe` or `Songs/`.
