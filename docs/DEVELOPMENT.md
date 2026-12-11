# Development

Notes for changing the app. For how the code is laid out, see [Architecture](ARCHITECTURE.md); for installing and running it, see the [README](../README.md). File paths below are from the repository root.

## Changing the look

Every color and font the window uses is defined, with a note on what it is for, in `itgmania_library/theme.py`. To restyle the app, edit the values there and restart it; the window code only refers to the names (for example `theme.BG_WINDOW`), and a test fails if a color or font is typed directly into the window code again (the eleven window-source files listed as `WINDOW_SOURCES` in `tests/test_theme.py`, including the Pack/Series tree's banner header). The font constants at the top of the file are the Segoe UI fallback values: at startup the app loads the bundled Barlow Condensed and Wendy fonts from `fonts/` and switches the names to the Barlow/Wendy sets (`_barlow_fonts` and `_wendy_fonts` in the same file), so to change the look, edit the set the app actually uses — the Segoe values only take effect when a bundled font fails to load. `theme.DIFFICULTY_COLORS` controls both the distribution chart bars and the song table row tints. Row heights, panel widths, and window sizes are likewise fixed numbers in `itgmania_library/theme.py`, so a much larger font may also need those adjusted. Those numbers are in 100% units: on Windows the app declares itself DPI-aware, so at 125% or 150% display scaling they are scaled up and the text stays sharp instead of being bitmap-stretched, and the sizes and positions the app remembers are stored in 100% units, so they come back the same at any scale.

## Development checks

Run the test suite with:

```powershell
python -m unittest discover -s tests
```

Ruff is the linter for three agreed checks only — unused imports, the redundant `int()` cast, and `__all__` ordering — configured in `ruff.toml`. It is a development tool, not part of the app, so it is not in `requirements.txt`. Run it with:

```powershell
ruff check .
```

`ruff check --fix` applies the safe fixes (the unused import and the `__all__` ordering — verified: the ordering fix only swaps the inverted pairs within their groups and keeps the constants / classes / functions grouping). The `int()` cast fix is marked unsafe and is not applied by plain `--fix`; fix that one by hand, one line.

`itgmania_library/theme.py` holds the colors and fonts; `tests/test_theme.py` checks the window code uses it.

The code is laid out in [`ARCHITECTURE.md`](ARCHITECTURE.md): a layer diagram, a table of all 27 modules with what each holds and its tests, and how the pieces fit together. `itgmania_library/library_librarian.py` is the entry point; the other files are imported by it.

Packaging note: the library refresh parses cache files in a process pool (standard-library `multiprocessing`). A frozen Windows executable built from this code must call `multiprocessing.freeze_support()` under its `if __name__ == "__main__":` guard; without it the pool cannot start and every refresh silently falls back to the serial parse. The plain `python launch.py` path needs no such call.

## Releasing

The version number is `__version__` in `itgmania_library/library_librarian.py`, and a test checks that it matches the newest heading in `CHANGELOG.md`, so change both together when releasing.
