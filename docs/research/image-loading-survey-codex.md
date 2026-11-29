> **Provenance:** research survey by Codex, 2026-11-28. Delivered as a file by Ian; body below is verbatim as delivered, only this header added. This is the image-loading factual base for Proposal 0025 (`docs/proposals/0025-pack-series-view.md` §2 and decision D5), which records which of its load-bearing claims were checked against the v1.3.0 engine source.

# Image loading and display survey — ITGmania Librarian

**Date:** 2026-11-28  
**Application:** `wolfemian-del/ITGmania-librarian`, current `main` as read for this survey  
**Engine basis:** ITGmania v1.3.0 stable, commit `8a3bf8884a`  
**Python target:** application supports Python 3.10+; owner runs Python 3.14 on Windows 11  
**Scope:** pack banners, series banners, and song-page banner/background/jacket/CD-title images

## Executive recommendation

**Use Pillow as the single image-decoding and resizing layer for the whole app, with Tkinter `PhotoImage`/`ImageTk.PhotoImage` as the display objects.** This handles every image format that ITGmania v1.3.0 accepts for banners (`PNG`, `JPEG`, `GIF`, `BMP`), gives predictable aspect-preserving resizing, and avoids maintaining separate PNG-only and JPEG-only code paths. Pin the dependency so the app's stated Python 3.10 minimum remains supported: Pillow 12.x supports Python 3.10; Pillow 13.x supports Python 3.11–3.15, including 3.14. A constraint such as `Pillow>=12,<14` allows pip to select a compatible release for each Python version.

Load images lazily as rows/cards become visible, resize them to their display dimensions before handing them to Tk, and retain a bounded LRU cache of the resulting small display images. Do not decode every library image at startup. Keep the cache separate from the parsed song/chart data and clear or invalidate entries when the source file changes.

This is a recommendation, not an implementation change. The existing song page remains PNG-only today.

---

## 1. ITGmania banner formats and resolution (v1.3.0)

### 1.1 Supported formats

[CODE] `src/RageSurface_Load.cpp`, `TryOpenFile`, dispatches image decoding to these handlers:

- PNG — `RageSurface_Load_PNG`
- GIF — `RageSurface_Load_GIF`
- JPG and JPEG — `RageSurface_Load_JPEG`
- BMP — `RageSurface_Load_BMP`

The app's current `IMAGE_EXTENSIONS` set in `itgmania_library/library_media.py` matches this list: `.png`, `.jpg`, `.jpeg`, `.gif`, `.bmp`.

[CODE] These are the image formats relevant to the banner resolver. The engine's decoder is not restricted to PNG and can display JPEG files; the current app's PNG-only song-page loader is an app limitation, not an ITGmania limitation.

### 1.2 Ordinary pack banner: filename and precedence

[CODE] `src/Group.cpp`, `Group::Group`, reads the `[Group]` `Banner` value from the pack's root `Pack.ini`, provided that the file has a non-empty `Version=` value. The path is interpreted relative to the pack folder by `SongManager::AddGroup`.

[CODE] `src/SongManager.cpp`, `SongManager::AddGroup`, resolves a pack banner in this order:

1. The explicit `[Group] Banner=` path from `Pack.ini`, if non-empty and it matches an entry.
2. Files in the pack folder matching `*.png`.
3. Files in the pack folder matching `*.jpg`.
4. Files in the pack folder matching `*.jpeg`.
5. Files in the pack folder matching `*.gif`.
6. Files in the pack folder matching `*.bmp`.
7. Only if no in-pack candidate was found, files beside the pack folder named `<pack-folder>.png`, then `.jpg`, `.jpeg`, `.gif`, `.bmp`.

The first entry in the accumulated listing is selected. The explicit `Banner=` match is added before the automatic extension searches, so it takes precedence when it resolves. The extension search order is therefore PNG, JPG, JPEG, GIF, BMP. The resolver uses `GetDirListing`; it is not a search for a single hard-coded filename such as `banner.png`.

[CODE] `src/RageSurface_Load.cpp`, `TryOpenFile`, confirms the same five formats can be decoded. [INFERRED] A matching filename is not proof that its contents are a valid image; the texture loader must still decode it.

### 1.3 Series banner: a different rule

[CODE] `src/Group.cpp`, `Group::Group`, reads `[Group] SeriesBanner=` from the pack's root `Pack.ini` (again, only when `Version=` is non-empty).

[CODE] `src/SongManager.cpp`, `SongManager::AddGroup`, checks the explicit `SeriesBanner` path relative to that pack folder. It uses `GetDirListing` on the supplied path/pattern. It does **not** automatically try `*.png`, `*.jpg`, etc. If the value is empty or matches nothing, that pack contributes no series banner.

[CODE] The first pack visited whose `SeriesBanner` matches an entry supplies the series banner. Packs are visited in case-sensitive byte order of their folder names because the final registration loop iterates a `std::map`. A matching folder also counts as a resolution; the listing does not validate that the match is an image.

[CODE] `src/SongManager.cpp`, `SongManager::GetSeriesBannerPath`, returns the chosen explicit series banner if one was recorded. Otherwise it falls back to the ordinary banner of the alphabetically first pack in that series. It does not skip a bannerless first pack to find a later pack with a banner.

[CODE] `src/Banner.cpp`, `Banner::LoadFromCachedBanner`, loads the theme fallback when the path is empty, or when the path is not a registered texture and `IsAFile` says it is not a file. [INFERRED] A `SeriesBanner` value that resolves to a folder can therefore block a later pack's banner and then display as the fallback. The exact outcome for every kind of corrupt/non-image file was not tested in-game.

**Practical consequence for the viewer:** mirror the engine's *metadata selection* rules if the aim is to show the same image the game chooses. Do not silently invent an automatic extension fallback for `SeriesBanner`. It is useful to distinguish “no configured series banner” from “configured path exists but cannot be decoded”; both may ultimately display a placeholder, but they have different causes.

**Notes provenance:** `wolfemian-del/itgmania-notes`, `INDEX.md` read first; `notes/itgmania_series_notes.txt`, sections 2, 3 and 13b; `notes/itgmania_engine_notes_v3.txt`, sections 3 and 3a. These notes were checked against the v1.3.0 source paths above.

---

## 2. Tkinter image support on Python 3.10+ / 3.14

[CODE: Python 3.14 documentation] `tkinter.PhotoImage` supports PGM, PPM, GIF and PNG. PNG support requires Tk 8.6 or later. The official CPython Windows binary bundles Tcl/Tk 8.6, according to the Python 3.14 `tkinter` documentation. Tkinter does not list JPEG as a built-in `PhotoImage` format.

[CODE: Python 3.14 documentation] The same documentation explicitly says Pillow adds support for formats including BMP, JPEG, TIFF and WebP. Thus, for the app's built-in Tk image path:

| Format | Tk `PhotoImage` | Pillow |
|---|---:|---:|
| PNG | Yes (Tk 8.6+) | Yes |
| GIF | Yes | Yes |
| PGM / PPM | Yes | Yes |
| JPEG (`.jpg`, `.jpeg`) | No | Yes |
| BMP | No | Yes |

The app requires Python 3.10+ and its owner uses Python 3.14 on Windows 11 (`AGENTS.md`, “Running and checking”). [CODE] `song_page.py` calls `tk.PhotoImage` directly. [OBSERVED, as recorded in accepted Proposal 0011] A generated PNG loaded through Tk `PhotoImage` without Pillow, while a JPEG load was rejected. That experiment was recorded in Proposal 0011; it was not rerun for this survey.

**Version caveat:** “Python 3.14” alone does not define all image support: Tk's bundled version matters. The standard CPython Windows distribution bundles Tk 8.6, which supplies PNG but not JPEG through `PhotoImage`. A user-installed alternate Tcl/Tk build could differ; no such alternate build is assumed here.

Source: [Python 3.14 `tkinter` documentation](https://docs.python.org/3.14/library/tkinter.html), Images / `PhotoImage` sections.

---

## 3. Pillow: capability, installation, size, licence, and the stdlib alternative

### 3.1 What Pillow adds

[CODE: Pillow 13.0.0 documentation] Pillow reads JPEG and supports many other formats beyond Tk's native set. Its `Image` API can resize images, preserve their proportions, convert image modes/formats, and create thumbnails. `ImageTk.PhotoImage` bridges a Pillow image to a Tk widget.

For this application, the practical additions are:

- JPEG and BMP decoding, so song-page backgrounds and banners do not disappear merely because they are not PNG.
- Smooth, arbitrary-ratio resizing rather than Tk `PhotoImage.subsample()`'s integer-only shrink factors.
- A common decode-and-resize path for pack banners, series banners and song-page media.
- Optional conversion to a consistent RGB/RGBA display image before passing it to Tk.

Pillow is not needed for audio playback; the existing `pygame-ce` dependency is separate.

### 3.2 Windows installation and Python compatibility

[CODE: Pillow installation documentation] Pillow documents the ordinary Windows installation command:

```powershell
python -m pip install --upgrade Pillow
```

It publishes prebuilt Windows wheels for supported Python versions and architectures, so a normal CPython installation on Windows does not require the user to install a C compiler or build Pillow from source.

[CODE: Pillow Python support table, current stable documentation] Pillow 12 supports Python 3.10, 3.11, 3.12, 3.13 and 3.14. Pillow 13 supports Python 3.11–3.15, but no longer supports Python 3.10. Therefore, because this app's documented minimum remains Python 3.10, use a range that lets pip select Pillow 12 for Python 3.10 and Pillow 13 for Python 3.11+ (for example `Pillow>=12,<14`). If the app later raises its minimum to Python 3.11, the lower bound can move to 13.

[CODE: PyPI release metadata] The Pillow 13.0.0 CPython 3.14 Windows x86-64 wheel is listed at 7.3 MB compressed. That is a useful order-of-magnitude for the download, not the installed disk footprint; the installed package and native extension occupy more space than the compressed wheel. This is a modest dependency, but not zero-cost.

### 3.3 Licensing

[CODE: Pillow documentation / PyPI metadata] Pillow is licensed under the MIT-CMU License. This is a permissive open-source licence and is compatible with ordinary use in this project; include the licence notice as required when redistributing the package or bundled binary. The project should list Pillow in `requirements.txt` and `README.md`, as required by its `AGENTS.md` dependency rule.

### 3.4 Is there a standard-library-only JPEG option?

There is **no general-purpose JPEG decoder in Python's standard library**. A small stdlib-only parser can inspect JPEG marker segments and read width/height from a Start Of Frame (SOF) marker without decoding the pixel data.

That header-only technique can answer “what are this JPEG's dimensions?” It cannot render the image, resize it, or turn it into pixels for Tk. It also requires careful handling of marker scanning, malformed/truncated files, progressive JPEG marker variants, and unusual files. It is useful for metadata inspection or deciding whether a huge image should be loaded, but it does not solve the display requirement.

A Windows-only alternative would be calling Windows imaging APIs (for example WIC/GDI+) through `ctypes`; that is not a portable stdlib image solution and would create platform-specific native interop code. It is not recommended for this app.

Sources:
- [Pillow basic installation](https://pillow.readthedocs.io/en/stable/installation/basic-installation.html)
- [Pillow Python support](https://pillow.readthedocs.io/en/stable/installation/python-support.html)
- [Pillow image formats — JPEG](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html)
- [Pillow Image API](https://pillow.readthedocs.io/en/stable/reference/Image.html)
- [Pillow licence](https://pillow.readthedocs.io/en/stable/about.html)
- [Pillow 13.0.0 on PyPI](https://pypi.org/project/pillow/)

---

## 4. Banner dimensions, aspect ratios, and display scaling

### 4.1 What the engine enforces

[CODE] The v1.3.0 pack and series banner selection code selects a path; it does not impose a required pixel width, height, or aspect ratio. `SongManager::AddGroup` does not inspect image dimensions before selecting a pack banner. `SeriesBanner` selection likewise checks whether a directory-listing entry exists, not its dimensions.

[CODE] `Banner::LoadFromCachedBanner` passes the selected path to the texture system. The relevant resolution code does not establish a required banner aspect ratio.

**[UNVERIFIED] Actual pack/series banner size distribution in this 7,499-file library.** No full image corpus was available in this survey, and neither the engine notes nor the current pack/series research report provides a measured histogram of pack-banner or series-banner pixel dimensions. It would be misleading to claim a universal “ITGmania banner size” from the engine source. Pack and series banners are user-supplied image files; dimensions can vary.

A common StepMania/ITG-style banner shape may be wide and shallow, but that is not a v1.3.0 source-enforced rule. Treat the actual source image dimensions as authoritative.

### 4.2 Recommended display behaviour

Use a consistent **maximum display box**, not a forced image aspect ratio. Initial UI values to prototype:

- Pack/series list thumbnail: approximately **300 × 100 px**.
- Larger selected-pack or selected-series preview: approximately **480 × 160 px**.
- Song-page banner: retain the existing **700 px maximum width** (`song_page.py`, `_BANNER_MAX_WIDTH`).

These are proposed UI dimensions, not measured engine standards. Adjust them after the owner sees the pack/series view mock-up.

**Recommended scaling: contain / fit, preserving the complete image.** Calculate one scale factor as the smaller of `box_width / image_width` and `box_height / image_height`. Resize to that size and centre it in the box. This produces letterboxing when the image is unusually tall or wide, but never cuts off artwork or distorts it.

- **Do not stretch** to fill the box: that distorts artwork.
- **Do not crop by default**: pack banners often contain logos/text near their edges, and cropping could remove identifying content.
- **Optional future crop mode** could be offered only if the owner prefers a uniform wall of thumbnails and accepts clipped artwork.

Pillow's `Image.thumbnail()` or `ImageOps.contain()` are suitable aspect-preserving operations. Use `ImageOps.fit()` only for an intentional crop-to-fill design.

---

## 5. Library scale, image counts, and caching

### 5.1 How many images might be involved?

The library has **7,499 cache files and 42,375 chart rows** (survey scope). Those are not counts of images or packs.

- A song page can display up to four image assets for one song: banner, background, jacket and CD title. These are loaded only when that song page is opened.
- A pack/series view needs at most one chosen pack banner per pack row and one chosen series banner per series row. The number of pack folders and distinct series is not established by the 7,499/42,375 figures.
- Since every pack represented in the cache must contain at least one song/cache file, **7,499 is a loose upper bound on pack count**, not an estimate. The number of series cannot exceed the number of packs. The theoretical upper bound of 14,998 pack-plus-series banner slots is deliberately conservative and not a prediction.
- Chart rows are not separate image assets. A pack with 200 charts does not need 200 copies of its banner.

[INFERRED] The actual number of pack/series banners is likely far smaller than the number of song rows, but it should be measured from the real library before selecting a cache limit.

### 5.2 Loading strategy

**Lazy-load.** Do not decode every pack or series banner when the library loads. Resolve image paths as part of pack/series metadata preparation, but decode and resize only when a card/row is about to be displayed. On scrolling, load the visible range plus a small prefetch margin (for example, one viewport ahead).

**Cache display-sized images, not original full-resolution bitmaps.** Use an LRU cache (least-recently-used: when full, discard the least recently used entry) keyed by:

- canonical image path,
- file modification time and file size (so changed files invalidate old pixels),
- requested target box size / scaling mode.

Store the already-resized `PhotoImage`/`ImageTk.PhotoImage` objects or their compact resized pixel data. Keep a strong Python reference for as long as a Tk widget uses the image; Tk does not keep the Python object alive on its own.

**Bound the cache by memory, not just item count.** A 300 × 100 RGBA thumbnail is about 120,000 bytes (roughly 117 KiB) of raw pixels. Sixty such images are about 7 MB before Python/Tk object overhead. A 700 × 160 RGBA banner is about 448,000 bytes (roughly 438 KiB); 50 of those are about 22 MB before overhead. JPEG/PNG file size on disk is not the decoded-memory cost.

A sensible starting policy is a **40–60 MB decoded-thumbnail budget**, plus a cap on the number of entries. Measure after implementation; do not treat the estimate as a benchmark.

**Threading:** Pillow file reading and resizing can be done off the Tk event thread if profiling shows it is needed. Creating/updating Tk image objects and widgets should remain on the Tk/UI thread. Start with lazy loads and a bounded cache; add background decoding only if scrolling visibly stalls.

**Invalidation:** clear or re-key the image cache when the source path changes, when a library refresh detects changed source files, and when the view is closed if the cache is view-local. Avoid writing converted images back into the user's song folders. An on-disk thumbnail cache is optional later; it adds cleanup, stale-file and privacy/path-management questions and is not needed for the first implementation.

---

## 6. What the app already does: Proposal 0011 / PR #185 song-page media

### 6.1 Existing implementation

[CODE] `docs/proposals/0011-song-page-media-previews.md` was accepted, and PR #185 merged. The implementation separates the work:

- `library_sources.py`, `parse_cache_file`: media metadata is carried from the song cache into hidden row fields, including `Banner`, `Background`, `Jacket`, `CDTitle`, `Music`, `SongMusic`, `SampleStart`, and `SampleLength`.
- `library_media.py`, `song_roots`, `resolve_media_file`, `build_song_media`: derives known song roots, applies the engine-style root precedence for filesystem folders, validates media extensions, resolves paths and creates a `SongMedia` record. `IMAGE_EXTENSIONS` is the engine-matching five-format set.
- `song_page.py`, `SongPage._fill`: loads the banner and the smaller background/jacket/CD-title images, stores references in `self._images`, and sets placeholder labels when an image is unavailable.
- `song_page.py`, `SongPage._load_image`: **only loads `.png` files**, using `tk.PhotoImage`. Non-PNG paths return `None` without attempting a decode. A corrupt PNG is caught as `tk.TclError` and also becomes a placeholder.
- `song_page.py`, `SongPage._fit_image`: shrinks images only when wider than the maximum width, using integer-factor `PhotoImage.subsample()`. It does not set a maximum height or resample smoothly.

[CODE] The current song-page layout uses `_BANNER_MAX_WIDTH = 700` and `_SMALL_IMAGE_MAX_WIDTH = 220`. The banner is placed across the page; background, jacket and CD title share a row.

### 6.2 What works and what remains

Already in place:

- Media metadata is carried in the library rows; page opening does not need to re-read the song cache.
- Files are resolved against known song roots and constrained to the app's image extension allowlist.
- PNG assets display, with placeholders for missing/unavailable images.
- The page retains image object references so Tk does not discard them.
- Banner and small-image display widths are bounded, though only with coarse integer subsampling.

Gaps:

- JPEG (`.jpg`, `.jpeg`) and BMP/GIF are allowed by the media resolver but not displayed by `SongPage._load_image`; they become placeholders.
- Resizing is integer-step only and width-only. There is no arbitrary smooth scaling or fixed-height contain/crop behaviour.
- There is no shared image cache for the future pack/series view. The song page retains images for its own open window only.
- No image corpus survey has yet established the actual format mix or pixel-size distribution for the current library.

[CODE] `requirements.txt` currently lists `matplotlib` and `pygame-ce>=2.5.8`; it does **not** list Pillow. Its comment says the app runs on the standard library alone, with optional packages adding distribution charts and song-page preview playback. The accepted Proposal 0011 explicitly deferred Pillow until format counts justified it; this survey recommends making that call now for one shared image system.

---

## 7. Options and trade-offs

| Approach | Advantages | Disadvantages | Assessment |
|---|---|---|---|
| Tk `PhotoImage` only | No new dependency; PNG/GIF/PGM/PPM; simple | No JPEG or BMP; integer-only subsampling; format-specific gaps remain | Good only if PNG-only display is an intentional product limit |
| Pillow everywhere | JPEG/BMP/GIF/PNG; smooth resizing; one common pipeline; easy aspect-preserving contain | Adds a compiled package (~7.3 MB CPython 3.14 Windows x64 wheel; installed footprint larger); must list and maintain dependency | **Recommended** |
| Stdlib JPEG-header parser + Tk | Can read JPEG dimensions without decoding; no dependency | Cannot render JPEG; custom parser maintenance and malformed-file edge cases | Does not solve the feature |
| Windows WIC/GDI+ via `ctypes` | Could use Windows' native image codecs without Pillow | Windows-specific interop, more complex failure handling, not portable | Reject |

### Recommendation details

1. Add `Pillow>=12,<14` to `requirements.txt` and document it in `README.md`. This preserves the stated Python 3.10 minimum while allowing current Pillow 13 on Python 3.11+ and Python 3.14.
2. Centralize decoding and scaling in a Tk-free helper module (for example `library_images.py` for file loading/resizing policy). Keep the Tk-specific `ImageTk.PhotoImage` construction in the UI layer.
3. Accept exactly the five ITGmania banner formats: PNG, JPG, JPEG, GIF and BMP. Use the image content/decoder result rather than trusting the extension alone. Preserve graceful placeholders on missing, unsupported or corrupt files.
4. Use contain/letterbox by default. Do not crop or stretch banners.
5. Use lazy visible-row loading and a bounded LRU cache of display-sized images. Begin with a 40–60 MB decoded-pixel budget and tune from measurements.
6. Reuse the same loader/cache for the song page and pack/series view. This closes the JPEG gap without creating two image systems.

---

## 8. Evidence inventory and limits

### Repository and source files read

**Notes repository (read first, per its AGENTS.md):**
- `AGENTS.md`
- `INDEX.md` (revision `2026-11-22-b`)
- `notes/itgmania_series_notes.txt` (revision `2026-11-22-a`)
- `notes/itgmania_engine_notes_v3.txt`

**ITGmania v1.3.0 source:**
- `src/Group.cpp` — `Group::Group`
- `src/SongManager.cpp` — `SongManager::AddGroup`, `SongManager::GetSeriesBannerPath`
- `src/RageSurface_Load.cpp` — `TryOpenFile`
- `src/Banner.cpp` — `Banner::LoadFromCachedBanner`
- `src/Song.cpp` — `Song::GetSongAssetPath`

**Application repository:**
- `AGENTS.md`
- `docs/proposals/0011-song-page-media-previews.md`
- `docs/research/pack_series_view_research.md`
- `itgmania_library/library_media.py`
- `itgmania_library/song_page.py`
- `requirements.txt`
- `README.md`

**External documentation:**
- Python 3.14 `tkinter` documentation
- Pillow 13.0.0 installation, Python support, image format, Image API and licence documentation
- PyPI Pillow 13.0.0 release metadata

### What was not done

- No game run; no claim here is `[TESTED]` or `[OBSERVED]` in-game.
- No Python script or test suite was run for this survey; there is no `[RAN]` claim.
- No scan of the user's full 7,499-file image corpus was available. Actual pack/series banner counts, JPEG prevalence, file dimensions and aspect-ratio distributions remain `[UNVERIFIED]`.
- No UI mock-up or implementation was produced. The suggested thumbnail dimensions and cache budget are starting recommendations, not measurements.

### Key source links

- [Notes index](https://github.com/wolfemian-del/itgmania-notes/blob/main/INDEX.md)
- [Series notes](https://github.com/wolfemian-del/itgmania-notes/blob/main/notes/itgmania_series_notes.txt)
- [ITGmania v1.3.0 Group.cpp](https://github.com/itgmania/itgmania/blob/v1.3.0/src/Group.cpp)
- [ITGmania v1.3.0 SongManager.cpp](https://github.com/itgmania/itgmania/blob/v1.3.0/src/SongManager.cpp)
- [ITGmania v1.3.0 RageSurface_Load.cpp](https://github.com/itgmania/itgmania/blob/v1.3.0/src/RageSurface_Load.cpp)
- [ITGmania v1.3.0 Banner.cpp](https://github.com/itgmania/itgmania/blob/v1.3.0/src/Banner.cpp)
- [Proposal 0011](https://github.com/wolfemian-del/ITGmania-librarian/blob/main/docs/proposals/0011-song-page-media-previews.md)
- [Song page](https://github.com/wolfemian-del/ITGmania-librarian/blob/main/itgmania_library/song_page.py)
- [Media resolver](https://github.com/wolfemian-del/ITGmania-librarian/blob/main/itgmania_library/library_media.py)
