"""The background data engine: loads the library, syncs scores, reports progress.

LibraryLoader (proposal 0009 Step 4) owns the scan/sync workers, the result
queue, the polling, the progress and status reporting, and the load results
(rows, loaded_source_paths, last_refreshed_at, the snapshot-summary counters).
It never touches the table or the filter variables directly; everything the
UI needs arrives through the callbacks in its constructor (on_library_changed,
on_nothing_loaded), and the DataPathsDialog component it is given.

Tests: tests/test_library_loader.py.
"""

from __future__ import annotations

import multiprocessing
import os
import queue
import threading
import time
try:
    import tkinter as tk
    from tkinter import messagebox
except ImportError:
    tk = None
    messagebox = None
import xml.etree.ElementTree as ET
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime
from pathlib import Path

from itgmania_library.library_format import format_refresh_time
from itgmania_library.library_sources import (
    PlaylistRecord,
    PoolParseError,
    _has_best,
    _init_pool_worker,
    _normalized_source_path,
    any_scores_match,
    apply_favorite_flags,
    edit_fallback_index,
    invalid_paths_note,
    looks_like_song_tree,
    machine_stats_index,
    merge_machine_scores,
    merge_scores,
    parse_cache_file_detailed,
    parse_cache_file_task,
    parse_playlist_text,
    profile_display_for,
    rows_hold_player_scores,
    stats_index,
)


# The process-pool parse (proposal 0020, §4.4): module constants, set
# from the pass-4 measurement in tools/time_refresh_parse.py. Neither
# is a settings key or a constructor input, so the loader's constructor
# is untouched. The worker count is capped at 8, the physical core
# count: warm pass 4 on the owner's machine (Ryzen 9 4900HS, 8 cores /
# 16 threads, 2026-11-25) favoured 4 workers — 11.45 s at 4, 11.79 s
# at 8, 14.61 s at 16 on the repeat, against a 24.55 s serial parse —
# but cold pass 4 the same day reversed it: 37.32 s at 4, 23.63 s at
# 8 and 25.33 s at 16, against a 124.93 s cold serial parse. Cold is
# disk-bound, so more workers hide read latency; 8 wins cold by ~14 s
# and costs ~0.3 s warm, so 8 is the cap. Sixteen is worst in both
# regimes and crosses the ~1 GB aggregate RSS line when warm.
# os.cpu_count() reports 16 logical CPUs there, and the workload is
# CPU-bound pure Python, so hyperthreading adds little (Lane D).
# POOL_MIN_FILES stays 300: the warm break-even is ~210 files and
# the cold break-even is ~60, so 300 stays a conservative threshold
# in both regimes.
# There is no chunksize constant: D3's submit-plus-as_completed
# submits one future per file, so the 32-file chunks §4.2 sketches
# have no role — per-file submission gives finer balance and per-file
# progress (see _parse_files_pool).
POOL_WORKERS = min(os.cpu_count() or 1, 8)
POOL_MIN_FILES = 300


def _manifest_covers_snapshot(entries, rows):
    """Whether the manifest's song directories exactly cover the snapshot's row groups.

    Proposal 0018, D2: validity by coverage, not timestamps. The check
    survives the scores sync because the sync never adds or removes rows
    (and never changes Course paths), so the song-directory sets still
    match even though refreshed_at moved. An entry with no rows claims
    nothing, so a file that produced no charts can neither cover nor
    break a song directory.
    """
    snapshot_dirs = {row["Course path"] for row in rows}
    claimed_dirs = {entry["song_dir"] for entry in entries.values() if entry["rows"] > 0}
    return snapshot_dirs == claimed_dirs


class LibraryLoader:
    """Load the library (scan or snapshot), sync scores, report progress/status.

    Every input is keyword-only (proposal 0014), in five groups:

    Data:
      snapshot_store:       the snapshot store, passed in (already standalone).
      manifest_store:       the manifest store, passed in (proposal 0018).
      cache_var, stats_var: the path variables, read.
    The window the loader drives:
      status:               the status StringVar, for progress/status reporting.
      progress:             the progress-bar widget.
      load_button:          the Load button widget, disabled during a load.
      set_sync_menu_state:  callable, enabling/disabling File -> Sync scores.
    What the loader tells the shell:
      on_library_changed:   callback (rows, preserve_selection,
                            changed_keys=None), delivered when a load
                            or a sync finishes, for the table/filter/
                            Course Builder part only (Q2). A sync
                            passes the set merge_scores reports; a load
                            passes nothing, so the table rebuilds all.
      on_nothing_loaded:    callback, delivered when load_cached_data finds no
                            snapshot, so the shell repaints the empty table.
      on_switch_succeeded:  callback (target_stats_file), delivered when a
                            profile switch succeeds, so the shell can set
                            the selector to the new profile (proposal 0027).
      on_switch_failed:     callback (target_stats_file), delivered when a
                            profile switch fails, so the shell can revert
                            the selector to the loaded profile.
      report_discarded_settings: callback, for the discarded-settings note the
                            shell reports (the settings store stays in the
                            shell, so _report_discarded_settings stays app-side
                            and the loader calls it through this callback).
      save_settings:        callable, saving the shell's settings;
                            returns "" when the settings saved (or there
                            was nothing to save), or the save error text
                            when the write failed — the switch delivery
                            appends a failure to its final message.
    The dialog it talks to:
      dialog:               the DataPathsDialog component, for open(),
                            set_note(), and maybe_show_first_run().
      had_saved_paths:      whether saved settings contained path keys, for the
                            dialog's first-run check (the loader never sees the
                            settings file).
    Scheduling:
      root:                 for after() scheduling of the result polling.

    The shell calls start() once, after construction (proposal 0014).
    """

    def __init__(self, *, snapshot_store, manifest_store, cache_var, stats_var,
                 status, progress, load_button, set_sync_menu_state,
                 on_library_changed, on_nothing_loaded,
                 on_switch_succeeded, on_switch_failed,
                 report_discarded_settings, save_settings,
                 dialog, had_saved_paths, root):
        self.snapshot_store = snapshot_store
        self.manifest_store = manifest_store
        self.cache_var = cache_var
        self.stats_var = stats_var
        self.status = status
        self.progress = progress
        self.load_button = load_button
        self.set_sync_menu_state = set_sync_menu_state
        self.on_library_changed = on_library_changed
        self.on_nothing_loaded = on_nothing_loaded
        self.on_switch_succeeded = on_switch_succeeded
        self.on_switch_failed = on_switch_failed
        self.dialog = dialog
        self.save_settings = save_settings
        self.root = root
        self.report_discarded_settings = report_discarded_settings
        self.had_saved_paths = had_saved_paths
        # Load results and worker state (the engine's own state, §2).
        self.rows: list[dict] = []
        self.loaded_source_paths = None
        self.last_refreshed_at = ""
        self._load_generation = 0  # counts Load / refresh requests; a scan from an older request is dropped
        self._scan_in_flight = False  # a scan is running; the scores sync refuses to start while one is (issue #147)
        self._sync_in_flight = False  # a scores sync is running; a second sync refuses to start while one is (issue #147)
        self._switch_in_flight = False  # a switch is running; Load refuses (proposal 0027)
        # The profile's sibling files (proposal 0027, D4): the favorite
        # songs and the playlists, re-read on every load, restore
        # and sync. The favorite set is the source of truth; each
        # row's Favorite value is its cache, re-derived at delivery
        # (Proposal 0030, snapshot schema 8). playlists maps each
        # playlist name to its ordered records, or None when the
        # file could not be read (Proposal 0034); playlist_names is
        # derived from it, in sorted order.
        self.favorite_songs: set = set()
        self.playlists: dict[str, tuple[PlaylistRecord, ...] | None] = {}
        self.playlist_names: list = []
        self._snapshot_lock = threading.Lock()  # one scan at a time may check its generation and write the snapshot
        self._load_results = queue.Queue()  # finished scans wait here; only the main thread delivers them (_poll_load_results)
        self._load_started_at = None
        # The settings save the current Load made, as (generation,
        # error text): the delivery appends a failure to its final
        # message (issue #359), since the loading message overwrites
        # the status _save_settings set. Keyed by generation so a
        # superseded scan's delivery cannot spend a newer scan's
        # error, or lose it.
        self._load_settings_error = (None, "")
        # The pool of the scan now parsing, if any, and its futures:
        # cancel_scan() (Revision 1, Claude option A) cancels them
        # when the app closes, so the process does not outlive the
        # window waiting for queued pool work. Set by _parse_files_pool
        # and cleared by its finally when they still name that scan's
        # pool (Revision 4); cancel_scan() reads them with getattr,
        # because bare test instances skip __init__.
        self._live_pool = None
        self._live_futures = None
        # The snapshot summary _loaded records for the scores sync to write
        # back (proposal 0014 declares them here; the reads keep their
        # getattr defaults for bare test instances).
        self._snapshot_files = 0
        self._snapshot_skipped_files = 0
        self._snapshot_files_without_charts = 0
        self._snapshot_nested_song_tree = False
        self._snapshot_skipped_blocks = 0
        self._snapshot_damaged_files = 0
        self._snapshot_no_music_files = 0

    def start(self):
        """Begin the loader's startup, once, after the shell has built it.

        Watches the two path variables, starts the result polling, and
        schedules the saved-snapshot load for after the window has painted.
        The shell calls _report_discarded_settings() just before this.
        """
        for var in (self.cache_var, self.stats_var):
            var.trace_add("write", lambda *_: self._source_paths_changed())
        self.root.after(75, self._poll_load_results)
        # The saved snapshot is loaded once the window has painted, not here:
        # reading and rendering it can take a moment at library scale, and doing
        # it before the event loop starts would leave the user watching the
        # console (or an unpainted window) with no explanation.
        if self.snapshot_store.snapshot_path.is_file():
            self.status.set("Loading saved library…")
            self.progress.start(12)
        self.root.after(50, self._load_initial_snapshot)

    def _load_initial_snapshot(self):
        """Load the saved snapshot (scheduled by start() so the window paints first)."""
        if self._load_generation:
            # A Load / refresh pressed inside the deferral window supersedes
            # the startup restore: the scan owns the progress bar, the Load
            # button, and the status line until it delivers, and its result
            # replaces whatever the restore would have shown.
            return
        try:
            self.load_cached_data()
        finally:
            self.progress.stop()
            # The snapshot load rewrites the status line, so a discarded
            # settings file reported at build time would be erased here;
            # appending it again keeps the notice visible after startup.
            self.report_discarded_settings()
        # Last startup step: if no snapshot restored and the paths are not
        # both usable, ask where the library is before leaving an empty table.
        # The dialog's first-run check takes its two facts as arguments
        # (Step 3): whether a snapshot is loaded, and whether saved
        # settings contained path keys (had_saved_paths, a constructor
        # input, since the loader never sees the settings file).
        snapshot_loaded = self.loaded_source_paths is not None
        self.dialog.maybe_show_first_run(snapshot_loaded, self.had_saved_paths)

    def load_cached_data(self):
        # The store reads and validates; this method only maps the result
        # onto the status line and delivers the rows (proposal 0008).
        result = self.snapshot_store.read(self.cache_var.get(), self.stats_var.get())
        if result.loaded:
            self._loaded(
                result.rows, result.files, result.skipped_files,
                result.files_without_charts, result.skipped_blocks,
                result.nested_song_tree,
                damaged_files=result.damaged_files,
                no_music_files=result.no_music_files,
                refreshed_at=result.refreshed_at,
                from_cache=True,
                source_paths=result.source_paths,
            )
            self._report_moved_source_paths(*result.source_paths)
            self._report_newer_stats_file()
            return
        if result.reason == "missing":
            self.status.set("No saved library yet. Choose File → Data paths…, then Load / refresh.")
        elif result.reason == "unreadable":
            self.status.set(f"Saved library snapshot could not be read ({result.detail}). Click Load / refresh to rebuild it.")
        elif result.reason == "invalid":
            self.status.set("Saved library snapshot is invalid or outdated. Click Load / refresh to rebuild it.")
        else:  # paths_mismatch
            self.status.set("Saved library snapshot is for different data paths. Click Load / refresh to rebuild it.")
        # No snapshot restored: no refresh follows, so the table stays
        # empty and the status line tells the user to Load / refresh.
        # [CODE] on_nothing_loaded covers the path load_cached_data used
        # to refresh directly.
        self.on_nothing_loaded()

    def _source_paths_changed(self):
        if not self.loaded_source_paths:
            return
        if self.paths_match_loaded():
            stamp = format_refresh_time(self.last_refreshed_at)
            self.status.set(
                f"Showing saved library snapshot · {len(self.rows):,} charts"
                f" · last refreshed {stamp}.")
        else:
            self.status.set(
                "Displayed library uses different data paths."
                " Click Load / refresh to show the selected sources.")
        # While the Data paths dialog is open, the same news shows inside it
        # (the conditional note), not only on the status line behind the modal.
        # At first run there is no snapshot loaded, so the early return above
        # leaves the dialog's first-run note alone.
        self.dialog.set_note(self.dialog.paths_changed())

    def paths_match_loaded(self):
        """Whether the current paths match the loaded snapshot's sources.

        True when no snapshot is loaded: there is nothing to differ from.
        Bare test instances without path state report True the same way.
        """
        loaded = getattr(self, "loaded_source_paths", None)
        if not loaded:
            return True
        cache_var = getattr(self, "cache_var", None)
        stats_var = getattr(self, "stats_var", None)
        if cache_var is None or stats_var is None:
            return True
        current = (cache_var.get(), stats_var.get())
        return all(
            _normalized_source_path(saved) == _normalized_source_path(selected)
            for saved, selected in zip(loaded, current))

    def _report_moved_source_paths(self, cache_dir: str, stats_file: str) -> None:
        """Append a note when a restored snapshot's saved paths no longer exist.

        The snapshot restores on a string match only, so a moved ITGmania
        folder is invisible until the next refresh fails. The note names the
        missing side and points at File → Data paths…, where replacements
        are picked.
        """
        missing = []
        if cache_dir and not Path(cache_dir).is_dir():
            missing.append("cache folder")
        if stats_file and not Path(stats_file).is_file():
            missing.append("Stats.xml")
        if not missing:
            return
        if len(missing) == 2:
            message = ("The saved cache folder and Stats.xml no longer exist. "
                       "Choose File → Data paths…, then Load / refresh.")
        elif missing[0] == "cache folder":
            message = ("The saved cache folder no longer exists. "
                       "Choose File → Data paths…, then Load / refresh.")
        else:
            message = ("The saved Stats.xml no longer exists. "
                       "Choose File → Data paths…, then Load / refresh.")
        # A bare instance built for a snapshot test may carry a Mock status
        # whose get() is not a string; that is "no status line", not an error.
        current = self.status.get()
        if not isinstance(current, str):
            current = ""
        if message in current:
            return
        self.status.set(f"{current} {message}" if current else message)

    def _report_newer_stats_file(self):
        """Append a hint when Stats.xml is newer than the restored snapshot (issue #147).

        A play session changes Stats.xml without touching the cache, so the
        saved scores can go stale while the snapshot still restores fine.
        The hint compares the *selected* Stats.xml path against the
        snapshot's refreshed_at -- that is the file a sync would read. One
        benign wrinkle: a Stats.xml change during a scan reads as newer
        than the snapshot just written, so the hint can fire for a sync
        that changes nothing.
        """
        refreshed_at = getattr(self, "last_refreshed_at", "")
        if not refreshed_at:
            return
        stats = Path(self.stats_var.get())
        if not stats.is_file():
            return
        try:
            mtime = stats.stat().st_mtime
            stamp = datetime.fromisoformat(refreshed_at).timestamp()
        except (OSError, ValueError, TypeError):
            return
        if mtime <= stamp:
            return
        message = ("Stats.xml is newer than the saved library. "
                   "Choose File → Sync scores from Stats.xml to refresh scores.")
        # A bare instance built for a snapshot test may carry a Mock status
        # whose get() is not a string; that is "no status line", not an error.
        current = self.status.get()
        if not isinstance(current, str):
            current = ""
        if message in current:
            return
        self.status.set(f"{current} {message}" if current else message)

    def load_data(self):
        if getattr(self, "_switch_in_flight", False):
            # A profile switch is in flight (proposal 0027, D1): the
            # merge rewrites the live rows in place before the
            # generation check, so a Load that starts mid-switch and
            # then fails would strand the new profile's scores under
            # the old profile's name. The block is switch-only — an
            # ordinary Load during an ordinary sync still supersedes
            # by generation, as today.
            self.status.set("A profile switch is in progress. "
                            "Wait for it to finish, then load again.")
            return
        cache, stats = Path(self.cache_var.get()), Path(self.stats_var.get())
        if not cache.is_dir() or not stats.is_file():
            # Invalid paths open the Data paths dialog instead of an error box:
            # the fix is in the dialog, so that is where the user should be.
            self.dialog.open(note=invalid_paths_note(cache, stats))
            return
        settings_error = self.save_settings()
        self.progress.start(12)
        self.status.set("Reading chart cache and player scores…")
        # Disabled until the scan's result is delivered, so a second click cannot
        # pile up scans; the File menu entry still starts a newer scan, which
        # supersedes this one by generation and owns re-enabling the button.
        self.load_button.configure(state="disabled")
        self._load_generation += 1
        generation = self._load_generation
        # The delivery appends a settings failure to its final message
        # (issue #359): the status _save_settings set above is already
        # overwritten by the loading message.
        self._load_settings_error = (generation, settings_error)
        # A scan is in flight until its result is delivered; the scores sync
        # refuses to start while one is, and its menu entry is disabled.
        self._scan_in_flight = True
        self.set_sync_menu_state("disabled")
        # The scan's clock for its time-remaining estimate (see _show_load_progress).
        self._load_started_at = time.monotonic()
        threading.Thread(target=self._load_worker, args=(cache, stats, generation), daemon=True).start()

    def _cancel_live_pool(self):
        """Cancel the live pool's futures and shut it down, not waiting.

        The shared cancellation routine for cancel_scan() (Revision 1,
        Claude option A). The futures are cancelled explicitly,
        because whether queued work runs depends on whether the
        executor is still referenced when shutdown is called — the
        old code released it on return, so the pool drained (Claude
        follow-up, Revision 4). executor.shutdown is idempotent, so
        the owning scan's finally closing the same pool again is
        harmless. Clearing the references first makes a second call
        a no-op. A no-op when no pool is live. Only cancel_scan()
        uses this: a scan's own finally cancels its local pool
        instead, so a stale scan can never kill a newer scan's work
        through these shared refs (Greptile re-run P1, Revision 4).
        """
        executor = getattr(self, "_live_pool", None)
        futures = getattr(self, "_live_futures", None) or []
        self._live_pool = None
        self._live_futures = None
        for future in futures:
            future.cancel()
        if executor is not None:
            executor.shutdown(wait=False)

    def cancel_scan(self):
        """Stop the scan now parsing, if any (Revision 1, Claude A).

        Called from the main thread when the app closes: bumps the
        generation so the worker thread notices at its next check,
        and cancels the live pool's futures so the workers stop
        instead of draining the whole queued list while the process
        waits to exit. Safe to call when no scan is running (the
        generation bump is harmless then) and safe to call twice:
        the second call finds no live pool. The loader thread's
        finally also shuts the pool down, so the pool is closed
        however the two calls interleave (shutdown is idempotent,
        so the finally closing a pool cancel_scan already closed
        is harmless).
        """
        self._load_generation += 1
        self._cancel_live_pool()

    def _load_is_stale(self, generation):
        return self._load_generation != generation

    def _load_worker(self, cache: Path, stats_file: Path, generation: int):
        # A scan whose generation is no longer the latest stops quietly. The newer scan keeps the
        # progress bar running, and _loaded / _load_failed ignore anything from an older generation.
        try:
            # The stat is taken before the read: the manifest records the
            # stat of the file the scores were read from. Taken after, a
            # Stats.xml replaced in the gap would be recorded with the new
            # stat and old scores, and later refreshes would skip the
            # merge. Taken before, a change in the other direction only
            # costs a re-merge next time (the safe direction).
            stats_stat = stats_file.stat()
            scores = stats_index(stats_file)
            # One scandir walk (proposal 0018, §4.2): the entry stat
            # results are the manifest comparison, so no second stat call.
            # A file whose stat fails is skipped, the way is_file() used
            # to skip it — it is not in the scan at all. The game's own
            # write-temp names (new.<cache name>.new, MakeTempFilename in
            # v1.3.0 RageFileDriverDirect.cpp) are not cache files: one
            # left by a crash, or seen mid-write, would otherwise parse
            # as a duplicate song (issue #402).
            scanned = []
            with os.scandir(cache) as entries:
                for entry in entries:
                    lowered = entry.name.casefold()
                    if (lowered.startswith("new.")
                            and lowered.endswith(".new")
                            and len(lowered) > len("new..new")):
                        continue
                    if not entry.is_file():
                        continue
                    try:
                        scanned.append((entry.name, entry.stat()))
                    except OSError:
                        continue
            total = len(scanned)
            if self._load_is_stale(generation):
                # Superseded before the first file: queue nothing, not even
                # the progress report below.
                return
            # The total is known before any file is parsed: report it at once
            # so the bar can go determinate, then report as the loop goes.
            self._load_results.put(("progress", 0, total, generation))
            # The Edit fallback index is built once for the whole scan and
            # shared by every file's parse, so the fallback never rescans
            # the scores dict per undescribed Edit chart (issue #203).
            edit_index = edit_fallback_index(scores)
            # The machine scores (issue #262): read from
            # Save/MachineProfile/Stats.xml alongside the player scores,
            # or {} when there is no machine file. They travel with the
            # player scores into the parse, so newly parsed rows carry
            # their machine Best % and Grade inline.
            machine_scores = machine_stats_index(stats_file)
            machine_edit_index = edit_fallback_index(machine_scores)
            # The incremental path (proposal 0018): the manifest is read
            # first, and the snapshot only when the manifest loaded — the
            # snapshot read is the expensive one, and a missing manifest
            # already means a full parse. A bare test instance without a
            # manifest store scans the same way (getattr, like the
            # _snapshot_* reads below).
            manifest_store = getattr(self, "manifest_store", None)
            manifest_result = (manifest_store.read(cache, stats_file)
                               if manifest_store is not None else None)
            snapshot_result = None
            incremental = False
            if manifest_result is not None and manifest_result.loaded:
                snapshot_result = self.snapshot_store.read(cache, stats_file)
                incremental = (snapshot_result.loaded
                               and _manifest_covers_snapshot(
                                   manifest_result.entries,
                                   snapshot_result.rows))
            # Bound on every path, not only the incremental one below:
            # the phase-1 reuse test reads both names under an
            # `entry is not None` guard, which only holds when
            # incremental is true — but the analyzer cannot see that,
            # so the empty values are set here (pylint E0606).
            groups = {}
            duplicate_dirs = set()
            if incremental:
                # Group the snapshot's rows by song directory, in snapshot
                # order, and find the song directories two files claim:
                # both of those files are always re-parsed, so no rows are
                # lost to a duplicated cache file (proposal 0018, §4.2).
                for row in snapshot_result.rows:
                    groups.setdefault(row["Course path"], []).append(row)
                claimed = {}
                for name, entry in manifest_result.entries.items():
                    if entry["rows"] > 0:
                        claimed.setdefault(entry["song_dir"], []).append(name)
                duplicate_dirs = {song_dir for song_dir, names in claimed.items()
                                  if len(names) > 1}
            rows = []
            skipped_files = 0
            files_without_charts = 0
            skipped_blocks = 0
            damaged_files = 0
            no_music_files = 0
            reparsed_files = 0
            reused_files = 0
            new_entries = {}
            # Phase 1 — decide (proposal 0020, §4.2): the reuse-or-parse
            # decision for every scanned file, in walk order. Reused
            # files hand their snapshot rows over at once; the rest
            # join the parse list with their scan index, which is what
            # the pool results are sorted back into. The parse itself
            # moves to phase 2, so the pool path never interleaves
            # parsing with deciding.
            reused_rows = {}
            to_parse = []
            for index, (name, stat) in enumerate(scanned, start=1):
                if self._load_is_stale(generation):
                    return
                entry = (manifest_result.entries.get(name)
                         if incremental else None)
                if (entry is not None
                        and entry["mtime_ns"] == stat.st_mtime_ns
                        and entry["size"] == stat.st_size
                        and entry["song_dir"] not in duplicate_dirs
                        and (entry["rows"] == 0
                             or len(groups.get(entry["song_dir"], ()))
                             == entry["rows"])):
                    # Unchanged file, uniquely claimed, and the snapshot
                    # group for its song holds exactly the rows the
                    # manifest recorded for this file — those are the rows
                    # reused. The group can hold more: a newer file for the
                    # same song can land in the snapshot while the manifest
                    # write fails, and the stale manifest still claims the
                    # old file alone — the coverage check compares
                    # song-directory sets, not which files claim them, so
                    # it cannot see that. The zero-row exemption matters:
                    # a zero-row record's "" group can legitimately be
                    # non-empty (another file's rows with no
                    # #SONGFILENAME), which the guard below handles.
                    # A zero-row record claims nothing, so it extends no
                    # rows — its recorded directory is "" and another
                    # file's rows can carry that same directory (a cache
                    # file with no #SONGFILENAME), which reusing here
                    # would duplicate.
                    if entry["rows"] > 0:
                        reused_rows[index] = groups.get(entry["song_dir"], [])
                    damaged_files += entry["damaged"]
                    no_music_files += entry["no_music"]
                    if (entry["rows"] == 0 and not entry["damaged"]
                            and not entry["no_music"]):
                        files_without_charts += 1
                    skipped_blocks += entry["skipped_blocks"]
                    reused_files += 1
                    new_entries[name] = entry
                else:
                    to_parse.append((index, name, stat))
            # Phase 2 — parse the list, serially or through the pool
            # (proposal 0020, §4.2). A superseded scan returns here
            # without delivering, the way the old loop returned
            # mid-loop. reparsed_files counts every file the parse was
            # attempted on, failed or not, as the old loop did.
            parsed = self._parse_files(to_parse, cache, scores, edit_index,
                                       machine_scores, machine_edit_index,
                                       generation, reused_files, total)
            if parsed is None:
                return
            if not to_parse and total:
                # Nothing to parse: no parse report ever covers total,
                # so the bar would sit at the initial zero until the
                # snapshot phase (Greptile finding 5 / Claude
                # finding 3). Report the final total here.
                self._report_parse_progress(total, total, generation)
            parsed_rows, skipped_files = parsed
            reparsed_files = len(to_parse)
            # Phase 3 — assemble in walk order (proposal 0020, D3): the
            # pool's results arrive unordered, so the merge reads them
            # back by scan index — reused rows and parsed rows
            # interleave exactly as the old single loop extended them.
            for index, (name, stat) in enumerate(scanned, start=1):
                if index in reused_rows:
                    rows.extend(reused_rows[index])
                elif index in parsed_rows:
                    chart_rows, blocks, damaged, no_music = parsed_rows[index]
                    skipped_blocks += blocks
                    damaged_files += damaged
                    no_music_files += no_music
                    if not chart_rows and not damaged and not no_music:
                        files_without_charts += 1
                    rows.extend(chart_rows)
                    # The song directory the file's rows carry, or ""
                    # when the file produced no rows (proposal 0018,
                    # §4.1): a zero-row record claims nothing.
                    song_dir = chart_rows[0]["Course path"] if chart_rows else ""
                    new_entries[name] = {
                        "name": name, "mtime_ns": stat.st_mtime_ns,
                        "size": stat.st_size, "song_dir": song_dir,
                        "rows": len(chart_rows), "skipped_blocks": blocks,
                        "damaged": int(damaged), "no_music": int(no_music),
                    }

            # The player scores are re-derived over all rows on every
            # incremental load, not only when Stats.xml changed
            # (proposal 0018, D3, said reused rows keep their scores
            # when Stats.xml is unchanged — issue #328 departs from it):
            # a snapshot written before the empty-HighScoreList guard
            # holds stale 0.0s, and only this merge blanks them; a
            # re-parse here would make the manifest useless in practice,
            # since Stats.xml changes on every play session. The merge
            # costs about 0.3 s over a 42,375-row library (measured).
            # Fresh rows were already scored inline by the parse, so
            # merging them again is a no-op.
            if incremental:
                merge_scores(rows, scores, edit_index)
            # The machine scores are re-derived over all rows on every
            # load (issue #262): the manifest tracks only the player
            # Stats.xml, so a machine file that changed since the snapshot
            # was written has no cheaper signal — and the merge is one
            # dict lookup per row, the same pass the player merge already
            # makes when Stats.xml changes. Reused snapshot rows pick up
            # a new machine best here; fresh rows were already scored
            # inline by the parse, so merging them again is a no-op. The
            # merge runs even when there is no machine file: a machine
            # file deleted (or emptied) after a load must blank the
            # fields on the reused rows, not leave the old best standing.
            merge_machine_scores(rows, machine_scores, machine_edit_index)
            nested_song_tree = looks_like_song_tree(cache) if not scanned else False
            cache_error = ""
            manifest_error = ""
            # The generation check and the snapshot write happen under one lock. Without it, an older
            # scan that passed the check could still be writing after a newer scan had written its
            # own snapshot, leaving the older data on disk.
            with self._snapshot_lock:
                if self._load_is_stale(generation):
                    return
                # The bar is already full here; name the phase so the tail
                # of the load does not look like a stall.
                self._load_results.put(("phase", "Saving snapshot…", generation))
                try:
                    refreshed_at = self.snapshot_store.write(
                        cache, stats_file, rows, len(scanned), skipped_files,
                        files_without_charts, nested_song_tree, skipped_blocks,
                        damaged_files=damaged_files,
                        no_music_files=no_music_files)
                except (OSError, TypeError, ValueError) as exc:
                    refreshed_at = ""
                    cache_error = str(exc)
                else:
                    # The manifest is written only if the snapshot write
                    # succeeded, under the same lock (proposal 0018,
                    # §4.2). A failed manifest write leaves the previous
                    # manifest in place and the next refresh reuses it
                    # (Revision 1); the failure is reported through
                    # manifest_error, naming the file that failed — the
                    # snapshot was saved, so it must not be reported
                    # through cache_error.
                    if manifest_store is not None:
                        try:
                            manifest_store.write(
                                cache, stats_file, stats_stat.st_mtime_ns,
                                stats_stat.st_size, new_entries)
                        except (OSError, TypeError, ValueError) as exc:
                            manifest_error = f"library_cache_manifest.json: {exc}"

            # Hand the result to the main thread through the queue. Calling Tk
            # (root.after) from this worker thread is not guaranteed safe.
            delivery = {
                "skipped_files": skipped_files,
                "files_without_charts": files_without_charts,
                "skipped_blocks": skipped_blocks,
                "damaged_files": damaged_files,
                "no_music_files": no_music_files,
                "nested_song_tree": nested_song_tree,
                "refreshed_at": refreshed_at,
                "cache_error": cache_error,
                "manifest_error": manifest_error,
                "source_paths": (str(cache), str(stats_file)),
                "generation": generation,
            }
            if incremental and reused_files:
                # The manifest was used and at least one file was reused:
                # _loaded names the re-parsed count (proposal 0018,
                # Revision 2). A full parse — or a refresh that reused
                # nothing — carries no count, so the old text stands.
                delivery["reparsed_files"] = reparsed_files
            self._load_results.put(("loaded", (rows, len(scanned)), delivery))
        except ET.ParseError as exc:
            self._load_results.put(("failed",
                                    f"Stats.xml is malformed or incomplete and could not be parsed.\n\n{exc}",
                                    generation))
        except OSError as exc:
            self._load_results.put(("failed",
                                    f"Could not read the selected cache folder or Stats.xml.\n\n{exc}",
                                    generation))
        except Exception as exc:
            self._load_results.put(("failed", str(exc), generation))

    def _report_parse_progress(self, done, total, generation):
        """Report parse progress on the old loop's cadence.

        Every 25 files, and on the last one: often enough for the bar
        to move smoothly, rarely enough to churn the queue. A scan
        superseded mid-parse stops reporting with it. `done` counts the
        files whose rows are in hand, reused files included.
        """
        if (done % 25 == 0 or done == total) and not self._load_is_stale(generation):
            self._load_results.put(("progress", done, total, generation))

    def _parse_files(self, to_parse, cache, scores, edit_index,
                     machine_scores, machine_edit_index, generation,
                     done_base, total):
        """Parse the files the decision loop marked for parsing.

        Returns (parsed, skipped): parsed maps each file's scan index
        to (rows, skipped_blocks, damaged, no_music); skipped counts
        the files whose parse raised. Returns None when a newer Load
        superseded this scan mid-parse — the caller returns without
        delivering, the way the old loop returned mid-loop.

        The pool engages only when the list reaches POOL_MIN_FILES
        (proposal 0020, D5): below that the serial loop runs exactly
        as before, so a warm refresh that re-parses a handful of files
        never pays the spawn cost. `machine_scores` is the machine
        Stats.xml index (issue #262), carried the same way as `scores`
        so newly parsed rows carry their machine fields inline.
        """
        if len(to_parse) < POOL_MIN_FILES:
            return self._parse_files_serial(to_parse, cache, scores, edit_index,
                                            machine_scores, machine_edit_index,
                                            generation, done_base, total)
        if self._load_is_stale(generation):
            # Superseded during phase 1: do not pay the spawn cost
            # for a scan that will deliver nothing (Revision 1).
            return None
        return self._parse_files_pool(to_parse, cache, scores, edit_index,
                                      machine_scores, machine_edit_index,
                                      generation, done_base, total)

    def _parse_files_serial(self, to_parse, cache, scores, edit_index,
                            machine_scores, machine_edit_index,
                            generation, done_base, total):
        """Parse the list one file at a time, exactly as the old loop did.

        The per-file try/except is the same: any failure parsing one
        file skips that file — a malformed cache must not kill the
        whole load (issue #205). The count reaches the load summary
        the way unreadable files already do. The catch is deliberately
        broad — the parse touches the file, the tag regex and the
        scores index, and no single file's failure mode should sink
        the scan. A failed file is not recorded in the manifest, so it
        is re-parsed on every refresh until it succeeds (proposal
        0018, §4.2). Calls the module-level parse_cache_file_detailed,
        so the counting wrappers in the manifest tests still see
        every parse.
        """
        parsed = {}
        skipped = 0
        for done, (index, name, stat) in enumerate(to_parse, start=1):
            if self._load_is_stale(generation):
                return None
            try:
                result = parse_cache_file_detailed(
                    cache / name, scores, edit_index,
                    machine_scores, machine_edit_index)
                parsed[index] = (result.rows, result.skipped_blocks,
                                 result.damaged, result.no_music)
            except Exception:
                skipped += 1
            self._report_parse_progress(done_base + done, total, generation)
        return parsed, skipped

    def _parse_files_pool(self, to_parse, cache, scores, edit_index,
                          machine_scores, machine_edit_index,
                          generation, done_base, total):
        """Parse the list across a process pool (proposal 0020, §4.2).

        One future per file, collected with as_completed (D3): a slow
        file cannot stall the stream behind it, and the results are
        collected by scan index, so the merge in _load_worker reads
        them back in walk order. The scores travel once per worker
        through the pool initializer (D2). A pool that cannot start,
        or a worker that dies mid-parse, falls back to the serial loop
        for the files still outstanding (D6): a pool problem never
        loses the library or fails the load. The pool is shut down in
        the finally on every exit path (D4). The executor and its
        futures are also kept as the live pool, so cancel_scan() can
        stop them when the app closes instead of waiting for the
        queued work to drain (Revision 1, Claude option A). The
        scan's finally closes its own pool and clears the live refs
        only when they still name it, so a stale scan never cancels
        a newer scan's work (Revision 4).
        """
        parsed = {}
        skipped = 0
        remaining = list(to_parse)
        stale = False
        pool_failed = False
        executor = None
        futures = {}
        live_futures = []
        try:
            executor = ProcessPoolExecutor(
                max_workers=POOL_WORKERS,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_init_pool_worker, initargs=(scores, machine_scores))
            self._live_pool = executor
            # The live list is shared with cancel_scan() before the
            # first submit and grows as futures are submitted, so a
            # close mid-submission cancels what is already queued
            # (Claude finding 3, Revision 4).
            self._live_futures = live_futures
            for index, name, stat in to_parse:
                future = executor.submit(
                    parse_cache_file_task, index, str(cache / name))
                futures[future] = (index, name, stat)
                live_futures.append(future)
            done = 0
            for future in as_completed(futures):
                if self._load_is_stale(generation):
                    stale = True
                    break
                item = futures[future]
                index, _name, _stat = item
                try:
                    _index, rows, blocks, damaged, no_music = future.result()
                except BrokenProcessPool:
                    # A worker died: stop collecting, shut the pool
                    # down, and re-parse the files still outstanding
                    # serially — including this one, whose result is
                    # unknown, not necessarily failed.
                    pool_failed = True
                    break
                except PoolParseError:
                    # A per-file parse failure: counted and skipped,
                    # exactly as the serial loop counts it (issue #205).
                    skipped += 1
                except Exception:
                    # An infrastructure failure, not evidence the file
                    # is bad: leave the item in remaining so the
                    # serial fallback re-parses it (proposal 0020, D6,
                    # Revision 1) instead of dropping its rows.
                    pool_failed = True
                    break
                else:
                    parsed[index] = (rows, blocks, damaged, no_music)
                remaining.remove(item)
                done += 1
                self._report_parse_progress(done_base + done, total, generation)
        except Exception:
            # The pool could not start at all (a spawn error, or a
            # frozen executable without freeze_support), or a submit
            # failed part-way through: the whole outstanding list
            # goes serial, so the load still delivers.
            pool_failed = True
        finally:
            # Revision 4: this scan closes its OWN pool. The stale
            # and failed paths cancel this scan's local futures
            # first, so they never wait for queued work to drain
            # (Claude finding 1); the shared live refs are cleared
            # only when they still name this scan's pool, because a
            # newer scan may already have claimed them (Greptile
            # re-run P1) — clearing them unconditionally would hide
            # the newer scan's pool from cancel_scan, and cancelling
            # through them would kill the newer scan's work.
            if stale or pool_failed:
                for future in futures:
                    future.cancel()
                if executor is not None:
                    executor.shutdown(wait=False)
            elif executor is not None:
                executor.shutdown(wait=True)
            if getattr(self, "_live_pool", None) is executor:
                self._live_pool = None
            if getattr(self, "_live_futures", None) is live_futures:
                self._live_futures = None
        if stale:
            return None
        if pool_failed:
            # The files the pool already resolved count as done, so the
            # fallback's progress continues from where the pool left off.
            resolved = len(parsed) + skipped
            serial = self._parse_files_serial(remaining, cache, scores,
                                              edit_index, machine_scores,
                                              machine_edit_index, generation,
                                              done_base + resolved, total)
            if serial is None:
                return None
            serial_parsed, serial_skipped = serial
            parsed.update(serial_parsed)
            skipped += serial_skipped
        return parsed, skipped

    def sync_scores(self):
        """Re-read Stats.xml and refresh the score fields of the loaded rows (issue #147).

        A manual File -> Sync scores action: the cache is not re-parsed, so
        a sync is ~4-5 s at 35k charts in the sandbox against ~20 s for a
        full Load / refresh. New songs still need a full refresh -- there
        is no row to merge their scores into.
        """
        if getattr(self, "_scan_in_flight", False):
            self.status.set("A library load is in progress. Wait for it to finish, then sync scores.")
            return
        if getattr(self, "_sync_in_flight", False):
            self.status.set("A scores sync is already in progress. Wait for it to finish, then sync again.")
            return
        if not self.rows:
            self.status.set("No library loaded. Load / refresh first, then sync scores.")
            return
        if not self.paths_match_loaded():
            self.status.set(
                "The selected data paths differ from the loaded library."
                " Load / refresh first, then sync scores.")
            return
        cache, stats = Path(self.cache_var.get()), Path(self.stats_var.get())
        if not stats.is_file():
            # Invalid paths open the Data paths dialog instead of an error box:
            # the fix is in the dialog, so that is where the user should be.
            self.dialog.open(note=invalid_paths_note(cache, stats))
            return
        self._start_sync_worker(cache, stats)
        return

    def cache_matches_loaded(self):
        """Whether the selected cache folder matches the loaded library's.

        Proposal 0027, D1: the switch's gate is cache-only — the stats
        path may differ, the cache must not; the shell's Install Songs
        refresh (#349) uses the same gate. True when no snapshot is
        loaded (there is nothing to differ from), like
        paths_match_loaded. The relaxation lives here, in the switch
        entry point, not in paths_match_loaded itself, so the ordinary
        sync's guard is unchanged.
        """
        loaded = getattr(self, "loaded_source_paths", None)
        if not loaded:
            return True
        cache_var = getattr(self, "cache_var", None)
        if cache_var is None:
            return True
        return (_normalized_source_path(cache_var.get())
                == _normalized_source_path(loaded[0]))

    def switch_scores(self, target_stats):
        """Start a profile switch: a scores-only sync against target_stats.

        Proposal 0027, D1: the switch entry point's sync path. Like
        sync_scores, but the stats path may differ — only the cache
        must match the loaded library — and the score guards are
        skipped (enforce_score_guards=False). The Load button is
        disabled for the switch, the same way a scan disables it.
        Returns True when the switch started, False on a synchronous
        refusal: no worker result is enqueued, so no delivery runs,
        and the caller reverts the selector itself.
        """
        if getattr(self, "_scan_in_flight", False):
            self.status.set("A library load is in progress. "
                            "Wait for it to finish, then switch profiles.")
            return False
        if getattr(self, "_sync_in_flight", False):
            self.status.set("A scores sync is already in progress. "
                            "Wait for it to finish, then switch profiles.")
            return False
        if not self.rows:
            self.status.set("No library loaded. Load / refresh first, then switch profiles.")
            return False
        if not self.cache_matches_loaded():
            self.status.set(
                "The selected data paths differ from the loaded library."
                " Load / refresh first, then switch profiles.")
            return False
        target = Path(target_stats)
        if not target.is_file():
            # A target deleted since discovery: the fix is in the
            # dialog, so that is where the user should be.
            cache = Path(self.cache_var.get())
            self.dialog.open(note=invalid_paths_note(cache, target))
            return False
        cache = Path(self.cache_var.get())
        loaded = getattr(self, "loaded_source_paths", None)
        old_stats = Path(loaded[1]) if loaded else None
        self._switch_in_flight = True
        self.load_button.configure(state="disabled")
        self._start_sync_worker(cache, target, enforce_score_guards=False,
                                is_switch=True, old_stats_file=old_stats)
        return True

    def _start_sync_worker(self, cache, stats_file, *, enforce_score_guards=True,
                           is_switch=False, old_stats_file=None):
        """Start the scores sync worker on a thread, with the switch's flags.

        The shared start for sync_scores (an ordinary sync, guards on)
        and switch_scores (a switch, guards off, the manifest rewrite
        on). Sets _sync_in_flight, disables the menu, starts the
        progress bar and the status line, and captures the rows and
        the generation on the main thread: a Load pressed during the
        sync replaces self.rows and bumps the generation, which the
        worker and the delivery both check.
        """
        self._sync_in_flight = True
        self.set_sync_menu_state("disabled")
        self.progress.start(12)
        self.status.set("Syncing scores from Stats.xml…")
        threading.Thread(
            target=self._sync_scores_worker,
            args=(cache, stats_file, self.rows, self._load_generation),
            kwargs={"enforce_score_guards": enforce_score_guards,
                    "is_switch": is_switch,
                    "old_stats_file": old_stats_file},
            daemon=True).start()

    def _sync_scores_worker(self, cache, stats_file, rows, generation,
                            enforce_score_guards=True, is_switch=False,
                            old_stats_file=None):
        # A sync whose generation is no longer the latest stops quietly: a
        # Load pressed during it owns the rows and the snapshot now.
        # The two result kinds: an ordinary sync delivers
        # scores_synced / scores_sync_failed, a switch delivers
        # switch_synced / switch_failed (proposal 0027, D1) — the
        # switch's kinds carry the target, which the scores_synced
        # payload does not. A merge that raises is a partial failure
        # for a switch (some rows are already rewritten in place); for
        # an ordinary sync it is the usual failure.
        def _fail(message, partial=False):
            if is_switch:
                self._load_results.put(("switch_failed", (message,), {
                    "generation": generation, "partial": partial,
                    "target": str(stats_file)}))
            else:
                self._load_results.put(("scores_sync_failed", message, generation))

        def _succeed(changed, changed_keys, refreshed_at, cache_error,
                     manifest_error):
            if is_switch:
                self._load_results.put(("switch_synced", (rows, changed, changed_keys), {
                    "refreshed_at": refreshed_at,
                    "cache_error": cache_error,
                    "manifest_error": manifest_error,
                    "generation": generation,
                    "stats_file": str(stats_file),
                    "source_paths": (str(cache), str(stats_file)),
                }))
            else:
                self._load_results.put(("scores_synced", (rows, changed, changed_keys), {
                    "refreshed_at": refreshed_at,
                    "cache_error": cache_error,
                    "generation": generation,
                    "stats_file": str(stats_file),
                }))

        try:
            # Stats.xml is the worker's input; if the game rewrites it
            # after the read, the merged scores are stale. Capture the
            # stat before the read and check it again before persisting,
            # so a mid-sync change never lands in the snapshot silently.
            # The full stat is kept for a switch: the manifest rewrite
            # records the new file's mtime in nanoseconds and size.
            stats_stat = Path(stats_file).stat()
            stats_mtime = stats_stat.st_mtime
            scores = stats_index(stats_file)
        except ET.ParseError as exc:
            _fail("Stats.xml is malformed or incomplete and "
                  "could not be parsed.\n\n"
                  f"{exc}")
            return
        except OSError as exc:
            _fail(f"Could not read the selected Stats.xml.\n\n{exc}")
            return
        except Exception as exc:
            # Anything else stats_index can raise (for example a LookupError
            # for an unsupported encoding in the XML declaration) must still
            # reach the main thread, or the progress bar spins forever.
            _fail(f"Could not sync scores from Stats.xml.\n\n{exc}")
            return
        # The backstop (proposal 0027, D1): every step after the read
        # must deliver a result, or the progress bar spins forever and
        # the switch flags stay set. The steps above fail through
        # _fail with their own messages; anything else — the machine
        # scores read, the snapshot write raising something other than
        # OSError/TypeError/ValueError — lands here instead.
        merged = False
        try:
            # The two score guards (proposal 0027, Q2): each refuses only
            # when the loaded rows currently hold at least one player score
            # — some row has Best % not equal to "". A scoreless profile
            # has nothing to lose, so an ordinary Sync on it proceeds and
            # either finds scores or confirms empty. A switch skips both
            # guards outright (enforce_score_guards=False): switching from
            # a scored profile to a scoreless one has scores in the
            # current rows, so the condition alone would refuse it.
            rows_hold_scores = rows_hold_player_scores(rows)
            if enforce_score_guards and rows_hold_scores:
                if not any(_has_best(entry) for entry in scores.values()):
                    # A Stats.xml with no actual scores (a fresh profile, the
                    # wrong file, HighScoreLists with no HighScore entries, or
                    # HighScore entries with no PercentDP record, issue #331)
                    # would blank every score and report success. Refuse the
                    # sync instead, so nothing is changed.
                    _fail("The selected Stats.xml contains no scores.\n\n"
                          "Check that you picked the right file — "
                          "no scores were changed.")
                    return
            # The Edit fallback index is built once for this sync and shared
            # by the match check and the merge, so the fallback never rescans
            # the scores dict per undescribed Edit row (issue #203). It sits
            # between the two guards and stays outside the flag: the flag
            # skips only the guards, not the index computation.
            edit_index = edit_fallback_index(scores)
            if enforce_score_guards and rows_hold_scores:
                if not any_scores_match(rows, scores, edit_index):
                    # The Stats.xml has scores, but none for the songs in this
                    # library (for example a profile from another install).
                    # Merging it would blank every score and report success.
                    # Refuse the sync instead, so nothing is changed.
                    _fail("The selected Stats.xml has no scores "
                          "for the songs in this library.\n\n"
                          "Check that you picked the right file — "
                          "no scores were changed.")
                    return
            # The machine scores (issue #262) re-read alongside the player
            # scores, so a new machine best shows up after a sync; a
            # missing machine file reads as no machine scores, not a
            # refusal — the sync is about the player file, and the machine
            # merge blanks the machine fields the same way a player file
            # with no scores for a chart blanks that chart's.
            machine_scores = machine_stats_index(stats_file)
            machine_edit_index = edit_fallback_index(machine_scores)
            try:
                changed, changed_keys = merge_scores(rows, scores, edit_index,
                                                     machine_scores, machine_edit_index)
            except Exception as exc:
                # A row with a non-text Course path / Type / Difficulty
                # would otherwise end the thread silently; deliver the
                # failure. (Chart and Score description are normalized in
                # _score_for_row, so they cannot raise here.) For a switch
                # the failure is partial: the merge rewrites the rows in
                # place, so some rows may already hold the new profile's
                # scores (proposal 0027, Q7).
                _fail(f"Could not sync scores from Stats.xml.\n\n{exc}",
                      partial=is_switch)
                return
            # From here the rows already hold the new profile's scores:
            # an unexpected failure below is the partial state for a
            # switch, not a clean refusal.
            merged = True
            # The generation check and the snapshot write happen under one lock,
            # exactly like the scan worker's: without it, a sync that passed the
            # check could still be writing after a newer scan had written its
            # own snapshot, leaving the older data on disk.
            cache_error = ""
            manifest_error = ""
            refreshed_at = ""
            with self._snapshot_lock:
                if self._load_is_stale(generation):
                    # A Load superseded this sync: the sync is over, but the
                    # flag is only cleared where a sync result is delivered,
                    # so queue the delivery and let the stale branch of
                    # _scores_synced clear it. Returning silently here used
                    # to leave _sync_in_flight set, so every later sync was
                    # refused until the app restarted (issue #279). The merge
                    # already rewrote the rows in place, and the stale branch
                    # refreshes the table from the current rows, so the
                    # payload is ignored there; no snapshot is written.
                    _succeed(changed, changed_keys, "", "", "")
                    return
                try:
                    current_mtime = Path(stats_file).stat().st_mtime
                except OSError:
                    current_mtime = None
                if current_mtime != stats_mtime:
                    # Stats.xml changed between the read and the snapshot
                    # write: the merged scores are stale. Do not persist them;
                    # the snapshot's stamp stays put, so the startup hint fires
                    # and the user re-syncs for the latest scores.
                    cache_error = ("Stats.xml changed during the sync. "
                                   "Sync again for current scores.")
                else:
                    try:
                        refreshed_at = self.snapshot_store.write(
                            cache, stats_file, rows,
                            getattr(self, "_snapshot_files", 0),
                            getattr(self, "_snapshot_skipped_files", 0),
                            getattr(self, "_snapshot_files_without_charts", 0),
                            getattr(self, "_snapshot_nested_song_tree", False),
                            getattr(self, "_snapshot_skipped_blocks", 0),
                            damaged_files=getattr(
                                self, "_snapshot_damaged_files", 0),
                            no_music_files=getattr(
                                self, "_snapshot_no_music_files", 0))
                    except (OSError, TypeError, ValueError) as exc:
                        refreshed_at = ""
                        cache_error = str(exc)
                    else:
                        # A switch rewrites the manifest's stats fields
                        # alongside the snapshot (proposal 0027, D1): only
                        # when the snapshot write succeeded, so the two
                        # stay consistent on the same profile.
                        if is_switch and old_stats_file is not None:
                            manifest_error = self._rewrite_manifest_for_switch(
                                cache, stats_file, old_stats_file, stats_stat)
            _succeed(changed, changed_keys, refreshed_at, cache_error,
                     manifest_error)
        except Exception as exc:
            # A failure after the merge means the rows already hold the
            # new profile's scores, so for a switch this is the partial
            # (incomplete) state, not a clean refusal.
            _fail(f"Could not sync scores from Stats.xml.\n\n{exc}",
                  partial=is_switch and merged)

    def _rewrite_manifest_for_switch(self, cache, new_stats_file,
                                     old_stats_file, new_stats_stat):
        """Rewrite the manifest's stats fields for a switch, or "" on success.

        Proposal 0027, D1/Q5: after the snapshot write succeeded, read
        the manifest with the OLD stats file and rewrite its stats
        fields (stats_file, stats_mtime_ns, stats_size of the new
        file) with the per-file entries untouched, so the next Load
        stays incremental. Only a manifest that loads and matches the
        currently loaded cache and the old Stats.xml is rewritten; no
        manifest, an unreadable/invalid/mismatched one, or a missing
        manifest store means no rewrite and the next Load re-parses.
        Returns the manifest error text when the rewrite fails (the
        switch still completes), or "" when it succeeded or there was
        nothing to rewrite. Never raises: an unexpected exception in
        this step degrades to a manifest error, so the switch's
        delivery still runs and the Load block clears.
        """
        manifest_store = getattr(self, "manifest_store", None)
        if manifest_store is None:
            return ""
        try:
            result = manifest_store.read(cache, old_stats_file)
        except Exception as exc:
            return f"library_cache_manifest.json: {exc}"
        if not result.loaded:
            return ""
        try:
            manifest_store.write(cache, new_stats_file,
                                 new_stats_stat.st_mtime_ns,
                                 new_stats_stat.st_size, result.entries)
        except Exception as exc:
            return f"library_cache_manifest.json: {exc}"
        return ""

    def _scores_synced(self, rows, changed, changed_keys=None, refreshed_at="",
                       cache_error="", generation=None, stats_file=None):
        if generation is not None and self._load_is_stale(generation):
            # A Load superseded this sync: the sync is over, so clear the
            # flag, but the Load owns the progress bar, status line and menu.
            self._sync_in_flight = False
            # The merge already rewrote the rows in place: without this
            # the table would keep showing the old scores, and the next
            # sync would find nothing new to report (Greptile P1 on
            # PR #277, confirmed live by Claude's Lane A). Rebuild
            # everything from the current rows — self.rows, not the
            # passed rows, since a finished Load may have replaced the
            # list already. Only the table refreshes here.
            self.on_library_changed(self.rows, preserve_selection=True,
                                    changed_keys=None)
            return
        self._sync_in_flight = False
        self.set_sync_menu_state("normal")
        self.progress.stop()
        # Back to indeterminate for the next snapshot restore, which has no
        # total to count against.
        self.progress.configure(mode="indeterminate", value=0)
        self.rows = rows
        # The snapshot's stamp only moves when the save succeeded; a failed
        # save leaves the in-memory scores fresh but the snapshot stale.
        if refreshed_at:
            self.last_refreshed_at = refreshed_at
        # The sibling read (proposal 0027, D4): an ordinary Sync
        # re-reads the profile's favorites and playlists, so a favorite
        # added in game shows up without a switch. It runs before
        # on_library_changed, and the Favorite flags are re-derived
        # from the fresh set (Proposal 0030). When the set differs —
        # or any flag actually moved — the delivery passes
        # changed_keys=None, so a favorite-only change rebuilds the
        # affected tuples instead of leaving the Favorite column
        # stale on the very Sync meant to show it. Reading it before
        # the status message lets a favorite-only Sync say so instead
        # of reporting only that the scores were already current.
        if stats_file is None:
            stats_var = getattr(self, "stats_var", None)
            stats_file = stats_var.get() if stats_var is not None else None
        favorites_changed = self._read_profile_siblings(stats_file)
        flags_changed = apply_favorite_flags(
            rows, getattr(self, "favorite_songs", set()))
        favorites_updated = favorites_changed or bool(flags_changed)
        if changed:
            noun = "chart" if changed == 1 else "charts"
            message = f"Scores synced · {changed:,} {noun} updated"
            if favorites_updated:
                message += " · favorites updated"
        elif favorites_updated:
            message = "Favorites updated · scores are already up to date"
        else:
            message = "Scores are already up to date"
        if refreshed_at:
            message += f" · last refreshed {format_refresh_time(refreshed_at)}"
        self.status.set(message + ".")
        if cache_error:
            self.status.set(self.status.get() + f" Local snapshot not saved: {cache_error}")
        effective_changed_keys = (
            None if favorites_updated else changed_keys)
        # Full re-insert for v1 (issue #147): the merge is the fast part,
        # and a targeted cell patch would have to decide what to do about
        # the scored-only filter and the count label. Preserve the
        # selection, which a full reload currently drops.
        # The table refresh (preserving the selection) arrives through
        # the callback. [CODE] Q2: the handlers' engine half moves in.
        # The changed set travels with it (Proposal 0022), so the table
        # rebuilds only the changed tuples.
        self.on_library_changed(rows, preserve_selection=True,
                                changed_keys=effective_changed_keys)

    def _switch_synced(self, rows, changed, changed_keys=None, refreshed_at="",
                       cache_error="", manifest_error="", generation=None,
                       stats_file=None, source_paths=None):
        """Deliver a successful profile switch (proposal 0027, D1).

        The delivery order is pinned: loaded_source_paths first, then
        stats_var — stats_var.set fires the _source_paths_changed
        trace, which would report "different data paths" if the loaded
        paths still said the old profile — then _save_settings, then
        the selector (through on_switch_succeeded), then the Load
        button, and the status line last. A failed settings save is
        appended to the final message, since the status _save_settings
        sets would otherwise be overwritten by it. A switch always rebuilds
        every tuple (changed_keys=None), since a favorite-only change
        is not in the set the merge reports.
        """
        if generation is not None and self._load_is_stale(generation):
            # A Load superseded this switch: the switch is over, so
            # clear both flags, but the Load owns the progress bar,
            # status line and menu. Load is blocked during a switch,
            # so this is defensive — a superseding Load cannot start
            # while a switch is in flight.
            self._sync_in_flight = False
            self._switch_in_flight = False
            self.on_library_changed(self.rows, preserve_selection=True,
                                    changed_keys=None)
            return
        self._sync_in_flight = False
        self._switch_in_flight = False
        self.set_sync_menu_state("normal")
        self.progress.stop()
        self.progress.configure(mode="indeterminate", value=0)
        self.rows = rows
        # The snapshot's stamp only moves when the save succeeded; a failed
        # save leaves the in-memory scores fresh but the snapshot stale.
        if refreshed_at:
            self.last_refreshed_at = refreshed_at
        if source_paths:
            self.loaded_source_paths = source_paths
        if stats_file is not None:
            # The Data paths dialog can be open over this delivery
            # (opened during the switch); rebase its opened Stats
            # baseline before the save below, so its Cancel keeps
            # the new profile instead of restoring the old one
            # over it (#416). A no-op when the dialog is closed.
            self.dialog.note_external_stats(stats_file)
            self.stats_var.set(stats_file)
        settings_error = self.save_settings()
        callback = getattr(self, "on_switch_succeeded", None)
        if callback is not None:
            callback(stats_file)
        self.load_button.configure(state="normal")
        # The sibling read (proposal 0027, D4) runs before
        # on_library_changed, and the Favorite flags are re-derived
        # from the new profile's set (Proposal 0030), so the column
        # never draws the old profile's favorites.
        if stats_file is not None:
            self._read_profile_siblings(stats_file)
            apply_favorite_flags(
                rows, getattr(self, "favorite_songs", set()))
        if changed:
            noun = "chart" if changed == 1 else "charts"
            message = f"Scores synced · {changed:,} {noun} updated"
        else:
            message = "Scores are already up to date"
        if refreshed_at:
            message += f" · last refreshed {format_refresh_time(refreshed_at)}"
        # The appended sentences are joined with ". " and carry no
        # trailing period of their own: the single "." below
        # terminates the whole line, so none of them doubles up —
        # and two failures in one switch stay separated (Claude's
        # re-review of PR #358, Revision 2).
        appended = []
        if cache_error:
            # The snapshot was skipped or failed (case (a)): the switch
            # completed, but the next start needs a full Load.
            appended.append(
                "Sync again, or the next start will need a full Load")
        elif manifest_error:
            # The snapshot saved but the manifest rewrite failed
            # (case (b)): the next start restores fine, only the next
            # Load re-parses.
            appended.append("Switched, but the next Load / refresh will "
                            "re-read the whole cache")
        if isinstance(settings_error, str) and settings_error:
            # A failed settings save (case (c)): the snapshot records
            # the new profile while settings.json still points at the
            # old one, so the next start discards the snapshot as for
            # different data paths and leaves the table empty — a
            # Load / refresh then loads the previous profile, since
            # settings still point at it. The error must stay visible
            # in the final message — the status _save_settings set is
            # overwritten by it below. Only a real error string trips
            # this branch: a bare-Mock test double returns a Mock,
            # not a string.
            appended.append(
                f"Could not save settings: {settings_error}. "
                "The next start will need a Load / refresh, "
                "and will use the previous profile")
        if appended:
            message += " " + ". ".join(appended)
        self.on_library_changed(rows, preserve_selection=True,
                                changed_keys=None)
        # The appended sentences carry no trailing period: this
        # single "." terminates the whole line, so none of them
        # doubles up (Claude's re-review of PR #358).
        self.status.set(message + ".")

    def _switch_failed(self, message, generation=None, partial=False, target=""):
        """Deliver a failed profile switch (proposal 0027, D1/Q7).

        A pre-merge failure reports "Could not sync scores." with the
        reason in a modal, exactly as on a refused ordinary sync. A
        merge that raised partway is the explicit incomplete state:
        the status line and modal say so plainly, with a full Load as
        the reliable repair and reselecting the attempted target as
        the retry — never an ordinary Sync, which is refused when the
        old profile is scoreless and the partial merge left scores in
        the rows. Both deliveries re-enable the Load button and revert
        the selector (through on_switch_failed), so the selector never
        claims a profile whose scores are not on screen.
        """
        if generation is not None and self._load_is_stale(generation):
            # A Load superseded this switch: the switch is over, so
            # clear both flags, but the Load owns the progress bar,
            # status line and menu.
            self._sync_in_flight = False
            self._switch_in_flight = False
            self.on_library_changed(self.rows, preserve_selection=True,
                                    changed_keys=None)
            return
        self._sync_in_flight = False
        self._switch_in_flight = False
        self.set_sync_menu_state("normal")
        self.progress.stop()
        self.progress.configure(mode="indeterminate", value=0)
        self.load_button.configure(state="normal")
        callback = getattr(self, "on_switch_failed", None)
        if callback is not None:
            callback(target)
        if partial:
            self.status.set("Profile switch incomplete — scores may be mixed. "
                            "Load / refresh to repair.")
            # The merge already rewrote some rows in place: rebuild
            # everything from the current rows, so the table shows the
            # mixed scores rather than the old ones.
            self.on_library_changed(self.rows, preserve_selection=True,
                                    changed_keys=None)
            name = profile_display_for(target)[1] if target else ""
            messagebox.showerror(
                "Profile switch incomplete",
                f"The switch to {name} failed partway through, so some "
                f"scores on screen may already be from {name}. "
                f"Load / refresh to re-read the scores, or pick {name} "
                f"again to retry the switch.")
        else:
            self.status.set("Could not sync scores.")
            # Same hazard as the stale branch above: a merge that raised
            # partway may already have rewritten some rows in place.
            self.on_library_changed(self.rows, preserve_selection=True,
                                    changed_keys=None)
            messagebox.showerror("Could not sync scores", message)

    def _scores_sync_failed(self, message, generation=None):
        if generation is not None and self._load_is_stale(generation):
            # A Load superseded this sync: the sync is over, so clear the
            # flag, but the Load owns the progress bar, status line and menu.
            self._sync_in_flight = False
            # A merge that raised partway may already have rewritten some
            # rows in place (Claude's Lane A on PR #277, injected fault):
            # without this the table would keep showing the old scores,
            # and the next sync would find nothing new for those rows.
            # Rebuild everything from the current rows.
            self.on_library_changed(self.rows, preserve_selection=True,
                                    changed_keys=None)
            return
        self._sync_in_flight = False
        self.set_sync_menu_state("normal")
        self.progress.stop()
        self.progress.configure(mode="indeterminate", value=0)
        self.status.set("Could not sync scores.")
        # Same hazard as the stale branch above: a merge that raised
        # partway may already have rewritten some rows in place.
        self.on_library_changed(self.rows, preserve_selection=True,
                                changed_keys=None)
        messagebox.showerror("Could not sync scores", message)

    def _read_profile_siblings(self, stats_file):
        """Re-read the profile's sibling files into the loader's in-memory sets.

        Proposal 0027, D4: favorites.txt beside the stats file (one
        Pack/SongFolder line per song; --- headers and blank lines
        skipped) into self.favorite_songs, and each Playlists/*.txt
        file's ordered records into self.playlists (Proposal 0034),
        with self.playlist_names derived from that mapping (the
        filenames minus .txt, sorted). The set is the source of
        truth for the rows' Favorite cache (Proposal 0030); the
        caller re-derives the flags from it before delivering rows,
        and hands self.playlists to the filter. Returns True when
        the favorite set differs from the previous one (so the sync
        delivery knows to pass changed_keys=None). Never raises: a
        missing favorites file reads as empty, a missing Playlists
        folder as no playlists, and an unreadable playlist file is
        recorded as None rather than empty, so picking it can
        report "could not read" instead of silently matching
        nothing.
        """
        if not stats_file or not isinstance(stats_file, (str, os.PathLike)):
            return False
        profile_dir = Path(stats_file).parent
        favorites = self._read_favorites(profile_dir)
        playlists = self._read_playlists(profile_dir)
        previous = getattr(self, "favorite_songs", None)
        changed = previous is not None and favorites != previous
        self.favorite_songs = favorites
        self.playlists = playlists
        self.playlist_names = sorted(playlists)
        return changed

    @staticmethod
    def _read_favorites(profile_dir):
        """The favorite songs for a profile folder, as a set of Pack/SongFolder lines.

        One line per song; --- section headers and blank lines are
        skipped. Never raises: a missing, unreadable, or badly encoded
        file reads as an empty set.
        """
        try:
            text = (Path(profile_dir) / "favorites.txt").read_text(
                encoding="utf-8-sig")
        except (OSError, UnicodeError):
            return set()
        songs = set()
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("---"):
                continue
            songs.add(stripped)
        return songs

    @staticmethod
    def _read_playlists(profile_dir):
        """The playlists for a profile folder: name to ordered records.

        One read of the Playlists folder (Proposal 0034): each .txt
        file (suffix casefolded) is parsed by parse_playlist_text
        under its filename minus .txt. Never raises: a missing or
        unreadable folder reads as no playlists, and a file that
        cannot be read or decoded (bad encoding, e.g. UTF-16)
        maps to None — unreadable, not empty — while its name
        still lists. An empty file maps to an empty tuple.
        """
        try:
            entries = list((Path(profile_dir) / "Playlists").iterdir())
        except OSError:
            return {}
        playlists = {}
        for entry in sorted(entries, key=lambda path: path.name):
            if not entry.is_file() or entry.suffix.casefold() != ".txt":
                continue
            try:
                text = entry.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError):
                playlists[entry.stem] = None
            else:
                playlists[entry.stem] = parse_playlist_text(text)
        return playlists

    def _poll_load_results(self):
        # Runs on the main thread for the life of the window: deliver whatever
        # finished scans queued, then schedule the next poll. _loaded and
        # _load_failed drop results from superseded generations themselves.
        try:
            while True:
                result = self._load_results.get_nowait()
                if result[0] == "loaded":
                    _, args, kwargs = result
                    self._loaded(*args, **kwargs)
                elif result[0] == "scores_synced":
                    _, args, kwargs = result
                    self._scores_synced(*args, **kwargs)
                elif result[0] == "scores_sync_failed":
                    _, message, generation = result
                    self._scores_sync_failed(message, generation=generation)
                elif result[0] == "switch_synced":
                    _, args, kwargs = result
                    self._switch_synced(*args, **kwargs)
                elif result[0] == "switch_failed":
                    _, args, kwargs = result
                    self._switch_failed(*args, **kwargs)
                elif result[0] == "progress":
                    _, done, total, generation = result
                    self._show_load_progress(done, total, generation)
                elif result[0] == "phase":
                    _, text, generation = result
                    self._show_load_phase(text, generation)
                else:
                    _, message, generation = result
                    self._load_failed(message, generation=generation)
        except queue.Empty:
            pass
        finally:
            try:
                self.root.after(75, self._poll_load_results)
            except tk.TclError:
                pass

    def _show_load_progress(self, done, total, generation):
        """Show a scan's progress on the main thread: determinate bar, files done, ETA.

        The first message of a scan carries the total, which is when the bar
        can go determinate — until then it bounced while Stats.xml parsed.
        The ETA is a straight line from the average rate so far; it only
        appears once 50 files are done, so the first few files cannot make
        it jump around.
        """
        if generation is not None and self._load_is_stale(generation):
            return
        if total > 0:
            # ["mode"] comes back as a Tcl index object, not a str, so the
            # comparison needs str() — a bare == "determinate" never matches.
            if str(self.progress["mode"]) != "determinate":
                self.progress.stop()
                self.progress.configure(mode="determinate", maximum=total, value=0)
            self.progress["value"] = done
        text = f"Reading chart cache… {done:,} / {total:,} files"
        started = self._load_started_at
        if started is not None and done >= 50 and done < total:
            elapsed = time.monotonic() - started
            if elapsed > 0:
                remaining = elapsed * (total - done) / done
                text += f" · about {max(1, round(remaining))} s left"
        self.status.set(text)

    def _show_load_phase(self, text, generation):
        """Name a scan phase on the status line (e.g. the snapshot write)."""
        if generation is not None and self._load_is_stale(generation):
            return
        self.status.set(text)

    def _take_load_settings_error(self, generation):
        """The settings error the Load of `generation` saved, if any.

        Takes the (generation, error) pair load_data stored and clears
        the slot, so a later delivery cannot repeat the warning — and a
        delivery from another generation leaves it for its own. A bare
        test double's non-string return rides along and is filtered
        out by the caller's isinstance check, as in the switch.
        """
        stored_generation, error = getattr(
            self, "_load_settings_error", (None, ""))
        if stored_generation == generation:
            self._load_settings_error = (None, "")
            return error
        return ""

    def _load_failed(self, message, generation=None):
        if generation is not None and self._load_is_stale(generation):
            return
        settings_error = self._take_load_settings_error(generation)
        self.load_button.configure(state="normal")
        self._scan_in_flight = False
        self.set_sync_menu_state("normal")
        self.progress.stop()
        # Back to indeterminate for the next snapshot restore, which has no
        # total to count against.
        self.progress.configure(mode="indeterminate", value=0)
        self.status.set("Could not load library.")
        if isinstance(settings_error, str) and settings_error:
            # Same warning as the success delivery (issue #359): a
            # failed load is also a final message, and the settings
            # failure would otherwise be lost under the loading text.
            self.status.set(self.status.get()
                            + f" Could not save settings: {settings_error}")
        # A Load that started during a sync superseded it: the sync's
        # merge already rewrote the rows in place, and the table never
        # heard (Greptile P1 on PR #277, confirmed live by Claude's
        # Lane A). Rebuild everything from the current rows, so the
        # failed Load cannot strand the merged scores on screen.
        self.on_library_changed(self.rows, preserve_selection=True,
                                changed_keys=None)
        messagebox.showerror("Could not load library", message)

    def _loaded(self, rows, files, skipped_files=0, files_without_charts=0, skipped_blocks=0,
                nested_song_tree=False, refreshed_at="", cache_error="",
                from_cache=False, source_paths=None, generation=None,
                reparsed_files=None, manifest_error="",
                damaged_files=0, no_music_files=0):
        if generation is not None and self._load_is_stale(generation):
            return
        settings_error = self._take_load_settings_error(generation)
        self.load_button.configure(state="normal")
        self._scan_in_flight = False
        self.set_sync_menu_state("normal")
        self.progress.stop()
        # Back to indeterminate for the next snapshot restore, which has no
        # total to count against.
        self.progress.configure(mode="indeterminate", value=0)
        self.rows = rows
        # The scores sync re-saves the snapshot with the merged rows, so it
        # needs the scan's summary values; keep them alongside the rows.
        self._snapshot_files = files
        self._snapshot_skipped_files = skipped_files
        self._snapshot_files_without_charts = files_without_charts
        self._snapshot_nested_song_tree = nested_song_tree
        self._snapshot_skipped_blocks = skipped_blocks
        self._snapshot_damaged_files = damaged_files
        self._snapshot_no_music_files = no_music_files
        if source_paths:
            self.loaded_source_paths = source_paths
        self.last_refreshed_at = refreshed_at
        # The sibling read (proposal 0027, D4): snapshot restore and
        # full Load re-derive the favorite set and playlist names from
        # the loaded profile, before the table hears about the load.
        # The Favorite flags are re-derived from that fresh set
        # (Proposal 0030), so a snapshot's stored flag — only ever a
        # placeholder — is overwritten before anything is drawn.
        if source_paths:
            self._read_profile_siblings(source_paths[1])
            apply_favorite_flags(
                rows, getattr(self, "favorite_songs", set()))
        # The app-side part (reset the dropdowns, tell the Course Builder,
        # set the table's rows) arrives through the callback, in the same
        # position the dropdown reset occupied, so the table still refreshes
        # before the status text below. [CODE] Q2: the handlers' engine half
        # moves into the loader; the app keeps on_library_changed.
        self.on_library_changed(rows, preserve_selection=False)
        if from_cache:
            stamp = format_refresh_time(refreshed_at)
            self.status.set(f"Showing saved library snapshot · {len(rows):,} charts · last refreshed {stamp}.")
        elif files == 0:
            hint = " This looks like a regular Songs tree; select the flat Cache/Songs folder instead." \
                if nested_song_tree else " Select the flat Cache/Songs folder."
            self.status.set("No files found at this folder level." + hint)
        else:
            # A manifest-assisted refresh names the re-parsed count
            # (proposal 0018, Revision 2): "parsed N charts" would claim
            # charts were read that were copied forward from the snapshot,
            # so the word is replaced, not appended to. None means a full
            # parse, and the line stays exactly as it was.
            if reparsed_files is None:
                summary = f"Scanned {files:,} files · parsed {len(rows):,} charts"
            else:
                summary = (f"Scanned {files:,} files · re-parsed {reparsed_files:,} "
                           f"· {len(rows):,} charts in total")
            if skipped_files:
                summary += f" · skipped {skipped_files:,} unreadable"
            if files_without_charts:
                summary += f" · {files_without_charts:,} with no charts"
            if no_music_files:
                summary += f" · {no_music_files:,} with no music omitted"
            if damaged_files:
                noun = "file" if damaged_files == 1 else "files"
                summary += f" · {damaged_files:,} damaged cache {noun}"
            if skipped_blocks:
                summary += f" · {skipped_blocks:,} chart blocks skipped (missing metadata)"
            self.status.set(summary + ".")
        if not from_cache and refreshed_at:
            self.status.set(
                self.status.get()
                + f" Snapshot refreshed {format_refresh_time(refreshed_at)}.")
        if not from_cache and cache_error:
            self.status.set(self.status.get() + f" Local snapshot not saved: {cache_error}")
        if not from_cache and manifest_error:
            # A manifest-only failure must not wear the snapshot's label:
            # the snapshot was saved, and the message says so.
            self.status.set(self.status.get()
                            + f" Local refresh manifest not saved: {manifest_error}")
        if not from_cache and isinstance(settings_error, str) and settings_error:
            # A failed settings save at Load start (issue #359): the
            # status _save_settings set was overwritten by the loading
            # message, so the failure rides the final message instead,
            # in the same suffix style as the snapshot and manifest
            # failures above. The startup restore never saved settings,
            # so the guard keeps it out of that message.
            self.status.set(self.status.get()
                            + f" Could not save settings: {settings_error}")
