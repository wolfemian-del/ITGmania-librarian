# ITGmania Librarian

A small Windows-friendly desktop app for browsing ITGmania cached charts alongside a player's `Stats.xml` — in the flat chart table or the Pack/Series view, which groups songs by series and pack. Double-click any chart to open its song page, and select charts to build a course file. It runs on Python's standard library (including Tkinter) plus Pillow and `pywin32` (for Recycle Bin course deletion; `send2trash` on other platforms), so install the requirements first (`pip install -r requirements.txt`). Two optional packages add features (see the [user guide](docs/USER_GUIDE.md#run)): `matplotlib` adds the distribution charts, and `pygame-ce` adds the song page's Play preview.

![The library window, showing the song table with scores and grades](docs/images/main-window.png)

The screenshot above is a Linux render of the main window with a small synthetic library. The table shows the chart list with scores; the search bar and filters are at the top, and the Distribution button at the top right opens the collapsible side panel.

## Features

- Browse every cached chart in a flat, sortable table, or grouped by series and pack in the Pack/Series view.
- Search with free text and structured directives (`meter:11`, `bpm:200-300`, `grade:>=S`, …), and filter by pack, steps type, difficulty, and playlist — several picks at once.
- See your scores, grades, favorites, and the machine's best beside each chart, and switch profiles without re-parsing the cache.
- Click distribution-chart bars (Meter, Difficulty, BPM) to filter the table.
- Open a song page with its artwork, music preview, and every chart's scores.
- Queue charts and build a `.CRS` course file, open an existing course to edit it, append to one, or manage the courses in your Courses folder — open, rename, duplicate, or send one to the Recycle Bin.
- Export the full library to CSV.

## Run

Install Python 3.10 or newer with Tcl/Tk, then install the requirements — one command, which installs Pillow, the Recycle Bin package for your platform (`pywin32` on Windows, `send2trash` elsewhere), and the two optional packages:

```powershell
pip install -r requirements.txt
```

Then run:

```powershell
python launch.py
```

The app starts with the usual ITGmania cache location for your platform filled in when it exists. Choose the flat `Cache/Songs` folder and the player's `Stats.xml` in **File → Data paths…**, then choose **Load / refresh**. After the first refresh, a local snapshot restores the library on later launches; use **Load / refresh** to reread the cache and scores, or **File → Sync scores from Stats.xml** when only the scores changed. The [user guide](docs/USER_GUIDE.md) covers the optional packages, profiles, snapshots, and syncing in detail.

## Limits

- The app reads ITGmania's cache (`Cache/Songs`), not the `Songs/Pack/Song` folder tree, and it never edits the cache or `Stats.xml`.
- A pack installed as a ZIP file cannot be found in a song folder, so it groups under "Series unknown" with no banner.
- The saved snapshot does not update itself when the cache or scores change; Load / refresh or Sync scores picks the changes up.
- Without `matplotlib` there are no distribution charts, and without `pygame-ce` the song page's Play preview is disabled; everything else works.

## Documentation

- [User guide](docs/USER_GUIDE.md) — searching, filtering, the Pack/Series view, the song page, courses, and data paths.
- [Development](docs/DEVELOPMENT.md) — changing the look, running the tests and linter, packaging, and releasing.
- [Architecture](docs/ARCHITECTURE.md) — the map of the code.
- [Changelog](CHANGELOG.md) — what changed in each version.

## License

Released under the MIT License; see `LICENSE`. **Help → About** shows the version and license.
