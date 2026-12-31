"""The import-surface pin (Proposal 0010, Step 1).

Every name the app consumes from the thirteen modules, grouped by the
module it lives in. The pin was built during the split so no move could
silently drop a name: if a name stops resolving from its home module,
this fails before the suite ever reaches the behaviour tests. With
`library_data.py` deleted at Step 9, every method imports from its new
module.

The list is built from the names consumers actually import, not from
`__all__`: five of them (`_normalized_source_path`, `_settings_file_path`,
`_valid_window_geometry`, `_valid_column_width`, `_quote_for_search`) are
not in `__all__`, and a pin built from `__all__` alone would have let a
move drop them silently. The one exception is `library_media` (issue
#261): its pin covers the module's public surface, all fourteen names
in `__all__`, of which five no app module imports directly — so for
that module the list is the public surface, not just consumer imports.
The stdlib module attributes the namespace-patch tests read (`data.sys`,
`data.ctypes`) are deliberately not in this list — those tests themselves
fail loudly if they go missing, and they are not names this file defines.
"""

import unittest

from itgmania_library import library_archives
from itgmania_library import library_constants
from itgmania_library import library_chart_fonts
from itgmania_library import library_course
from itgmania_library import library_format
from itgmania_library import library_geometry
from itgmania_library import library_dialog_query
from itgmania_library import library_distribution
from itgmania_library import library_fonts
from itgmania_library import library_media
from itgmania_library import library_search
from itgmania_library import library_sources
from itgmania_library import library_stores
from itgmania_library import window_placement


class ImportSurfaceTests(unittest.TestCase):
    def _assert_resolve(self, names, module):
        for name in names:
            with self.subTest(name=name):
                self.assertIsNotNone(getattr(module, name, None))

    def test_constants_names_resolve(self):
        # Re-pointed to library_constants.py at Step 2.
        self._assert_resolve((
            "APP_NAME",
            "CHART_TYPE_DISPLAY",
            "CHART_TYPE_ORDER",
            "COLUMN_GROUPS",
            "DEFAULT_VISIBLE_COLUMNS",
            "DIFFICULTY_ORDER",
            "GRADE_NAMES",
            "GRADE_OPTIONS",
            "HEADERS",
            "NUMERIC_COLUMNS",
            "OLD_APP_NAME",
            "RADAR_FIELDS",
            "TAP_FIELDS",
            "TECH_FIELDS",
        ), module=library_constants)

    def test_format_names_resolve(self):
        # Re-pointed to library_format.py at Step 2.
        self._assert_resolve((
            "bpm_sort_key",
            "chart_type_display",
            "chart_type_sort_key",
            "difficulty_sort_key",
            "format_bpm_display",
            "format_duration",
            "format_refresh_time",
            "grade_sort_key",
            "number",
            "parse_bpms",
            "split_path",
            "tag_map",
        ), module=library_format)

    def test_sources_names_resolve(self):
        # Re-pointed to library_sources.py at Step 3.
        self._assert_resolve((
            "PlaylistRecord",
            "_normalized_source_path",
            "any_scores_match",
            "apply_favorite_flags",
            "cache_dir_candidates",
            "discover_profiles",
            "edit_fallback_index",
            "first_existing_directory",
            "invalid_paths_note",
            "looks_like_song_tree",
            "machine_stats_index",
            "machine_stats_path",
            "merge_machine_scores",
            "merge_scores",
            "CacheFileParse",
            "parse_cache_file",
            "parse_cache_file_detailed",
            "parse_playlist_text",
            "profile_display_for",
            "profile_display_values",
            "profile_stats_path",
            "rows_hold_player_scores",
            "stats_index",
        ), module=library_sources)

    def test_geometry_names_resolve(self):
        # Re-pointed to library_geometry.py at Step 4.
        self._assert_resolve((
            "WINDOW_FRAME",
            "canonical_geometry",
            "decide_main_window_save",
            "declare_dpi_awareness",
            "dpi_scale_factor",
            "format_geometry",
            "opening_geometry",
            "parse_window_geometry",
            "parse_window_position",
            "parse_window_size",
            "saved_geometry_visible",
            "scale_geometry",
            "scale_pixels",
            "work_area_of",
        ), module=library_geometry)

    def test_window_placement_names_resolve(self):
        # Proposal 0016: the helper the five secondary windows hold.
        self._assert_resolve(("WindowPlacement",), module=window_placement)

    def test_library_fonts_names_resolve(self):
        # Proposal 0017: the per-process loader for the bundled fonts.
        self._assert_resolve(
            ("FontLoadResult", "barlow_font_files", "load_fonts"),
            module=library_fonts)

    def test_course_names_resolve(self):
        # Re-pointed to library_course.py at Step 4; the document
        # model names are Proposal 0036.
        self._assert_resolve((
            "AnchoredSegment",
            "AttackDirective",
            "CourseDetails",
            "CourseDocument",
            "CourseEntry",
            "CriteriaPrefix",
            "DetailsOccurrence",
            "EntrySettings",
            "SPECIAL_ENTRY_KINDS",
            "SpecialEntry",
            "GainOccurrence",
            "ThirdFieldToken",
            "TimedAttack",
            "adjust_effect_baseline",
            "adjust_entry_effect_baseline",
            "CourseAppendCandidate",
            "canonical_mods_line",
            "course_append_bytes",
            "course_append_candidate",
            "course_library_index",
            "course_queue_record",
            "course_song_line",
            "course_song_lines",
            "course_trailing_risk",
            "decode_course_queue",
            "document_has_anchored_gain",
            "effect_snapshot",
            "entry_gain_inherited",
            "entry_secret_default",
            "entry_settings_summary",
            "effect_warning",
            "engine_string_to_float",
            "engine_string_to_int",
            "format_course_gain",
            "find_ambiguous_course_entries",
            "first_entry_gain_shadow",
            "format_new_course",
            "heal_queue_placeholders",
            "parse_course_document",
            "parse_course_text",
            "parse_special_rank",
            "relative_course_path",
            "resolve_course_entries",
            "row_entry_settings",
            "row_special_entry",
            "serialize_course_document",
            "special_entry_error",
            "special_entry_report",
            "special_entry_row",
            "special_entry_selector",
            "special_meter_text",
            "special_pack_error",
            "special_pack_names",
            "special_rank_hint",
            "timed_attack_from_input",
            "validate_course_fields",
            "validate_course_title",
            "verify_course_append",
            "verify_course_write",
            "write_course_bytes_atomically",
        ), module=library_course)

    def test_search_names_resolve(self):
        # Re-pointed to library_search.py at Step 5.
        self._assert_resolve((
            "CHART_FILTER_FIELDS",
            "SEARCH_FIELD_ALIASES",
            "_quote_for_search",
            "filter_texts_match",
            "filter_token_text",
            "find_unreadable_directives",
            "get_active_chart_filters",
            "match_chart_query",
            "parse_duration_seconds",
            "parse_numeric_bound",
            "parse_search_query",
            "replace_search_directive",
            "split_search_query",
        ), module=library_search)

    def test_dialog_query_names_resolve(self):
        # Re-pointed to library_dialog_query.py at Step 6.
        self._assert_resolve((
            "build_dialog_query",
            "split_dialog_query",
        ), module=library_dialog_query)

    def test_stores_names_resolve(self):
        # Re-pointed to library_stores.py at Step 7.
        self._assert_resolve((
            "LIBRARY_CACHE_SCHEMA_VERSION",
            "SettingsStore",
            "SnapshotStore",
            "_migrate_config_dir",
            "_settings_file_path",
            "_valid_column_width",
            "_valid_window_geometry",
            "write_file_atomically",
        ), module=library_stores)

    def test_distribution_names_resolve(self):
        # Re-pointed to library_distribution.py at Step 8.
        self._assert_resolve((
            "ChartBar",
            "aggregate_bpm_distribution",
            "aggregate_difficulty_distribution",
            "aggregate_meter_distribution",
            "chart_bar_at",
            "chart_bars",
            "chart_clear_decision",
            "chart_click_decision",
            "distribution_summary_stats",
        ), module=library_distribution)

    def test_chart_fonts_names_resolve(self):
        # Issue #267: the distribution chart's Barlow Condensed
        # registration, called from the panel's lazy matplotlib load.
        self._assert_resolve(("register_chart_fonts",),
                             module=library_chart_fonts)

    def test_archives_names_resolve(self):
        # Proposal 0033: the Packages archive seam's public surface.
        self._assert_resolve((
            "ArchiveEntry",
            "ArchiveName",
            "PackageArchives",
            "find_package_archives",
            "read_archive_index",
        ), module=library_archives)

    def test_media_names_resolve(self):
        # Proposal 0011, stage 2: the song page's media helpers. The
        # issue lists eleven names; `find_install_songs_dir` and
        # `install_songs_dir_for_exe` joined `__all__` later (Proposal
        # 0025 D6, Proposal 0026) and are consumed by the app too, so
        # the pin covers all thirteen. Five of the thirteen are public
        # surface only — `AUDIO_EXTENSIONS`, `IMAGE_EXTENSIONS`,
        # `SongMedia`, `normalize_sample_window`, `resolve_media_file`
        # — no app module imports them directly; they are used inside
        # the module, returned as data, or used by tests.
        self._assert_resolve((
            "AUDIO_EXTENSIONS",
            "IMAGE_EXTENSIONS",
            "SongMedia",
            "SongPreviewPlayer",
            "build_song_media",
            "charts_for_song",
            "find_install_songs_dir",
            "install_songs_dir_for_exe",
            "normalize_sample_window",
            "open_song_folder",
            "packages_dirs",
            "player_available",
            "resolve_media_file",
            "song_roots",
        ), module=library_media)
