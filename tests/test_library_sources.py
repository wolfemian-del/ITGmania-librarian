import os
import pickle
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from itgmania_library import library_sources as data
from itgmania_library.library_constants import HEADERS


class _CountingDict(dict):
    """A dict that counts how many times its items are iterated.

    The Edit fallback used to scan the whole scores dict per undescribed
    Edit chart; the once-per-run index iterates it once. Counting items()
    calls is how the tests below tell the two apart (issue #203).
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.items_calls = 0

    def items(self):
        self.items_calls += 1
        return super().items()


class ParsingTests(unittest.TestCase):
    def test_cache_chart_matches_stats_by_normalized_key(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Example;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#MUSICLENGTH:123;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            scores = {
                ("pack/song", "dance-single", "hard"): {
                    "Score": "987654", "Grade": "Tier05", "PercentDP": "0.98", "plays": "4",
                }
            }
            rows, _ = data.parse_cache_file(cache_file, scores)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Course path"], "Pack/Song")
        self.assertEqual(rows[0]["Score"], 987654)
        self.assertEqual(rows[0]["Best %"], 98.0)
        self.assertEqual(rows[0]["Plays"], 4)

    def test_subtitle_parsed_with_and_without(self):
        # Issue #49: #SUBTITLE rides along as a row key; a song without
        # one gets an empty string, not a missing key.
        fixture = Path(__file__).parent / "fixtures" / "routine_subtitle.cache"
        rows, _skipped = data.parse_cache_file(fixture, {})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Title"], "Neon Skyline")
        self.assertEqual(rows[0]["Subtitle"], "(Sunset Mix)")
        plain = Path(__file__).parent / "fixtures" / "plain_tune.cache"
        plain_rows, _ = data.parse_cache_file(plain, {})
        self.assertTrue(plain_rows)
        for row in plain_rows:
            self.assertEqual(row["Subtitle"], "")

    def test_cache_file_reports_blocks_skipped_for_missing_metadata(self):
        # Issue #18: a chart block without #STEPSTYPE or #DIFFICULTY is
        # dropped; the parse returns the count alongside the rows so the
        # load summary can report it.
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#METER:12;\n"
                "#NOTEDATA:;\n"
                "#DIFFICULTY:Challenge;\n"
                "#METER:13;\n",
                encoding="utf-8",
            )
            rows, skipped_blocks = data.parse_cache_file(cache_file, {})

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Meter"], 10)
        self.assertEqual(skipped_blocks, 2)

    def test_cache_file_with_no_chart_blocks_skips_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#TITLE:No Charts;\n",
                encoding="utf-8",
            )
            rows, skipped_blocks = data.parse_cache_file(cache_file, {})

        self.assertEqual(rows, [])
        self.assertEqual(skipped_blocks, 0)

    def test_explicit_no_music_cache_is_omitted(self):
        # Issue #401: the game writes the cache, records #HASMUSIC:0,
        # then drops the song. Values read through StringToInt, so an
        # invalid or out-of-range value is also zero; the last copy
        # wins. An absent tag (the named bound) and a chart-level copy
        # before #STEPFILENAME do not omit the song; a copy after
        # #STEPFILENAME is song-level again and does. Non-ASCII digits
        # and whitespace are not std::stoi input, so they read as zero.
        # Backslash escapes are removed before the conversion, as the
        # MSD reader does, so an escaped digit still counts.
        base = ("#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "{has_music}"
                "#NOTEDATA:;\n#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n{chart_has_music}")
        cases = [
            ("#HASMUSIC:0;\n", "", True),
            ("#HASMUSIC: 0junk;\n", "", True),
            ("#HASMUSIC:nope;\n", "", True),
            ("#HASMUSIC:2147483648;\n", "", True),
            ("#HASMUSIC:" + "9" * 5000 + ";\n", "", True),
            ("#HASMUSIC:1;\n#HASMUSIC:0;\n", "", True),
            ("#HASMUSIC:0;\n#HASMUSIC:-2;\n", "", False),
            ("#HASMUSIC:1junk;\n", "", False),
            ("", "", False),
            ("#HASMUSIC:1;\n", "#HASMUSIC:0;\n", False),
            ("#HASMUSIC:\u00a01;\n", "", True),
            ("#HASMUSIC:\uff11;\n", "", True),
            ("#HASMUSIC:1;\n",
             "#STEPFILENAME:chart.sm;\n#HASMUSIC:0;\n", True),
            ("#hasmusic:0;\n", "", True),
            ("#HASMUSIC:\\1;\n", "", False),
            ("#HASMUSIC:0\\1;\n", "", False),
            ("#HASMUSIC: \\1;\n", "", False),
            ("#HASMUSIC:\\ 1;\n", "", False),
            ("#HASMUSIC:\\0;\n", "", True),
            ("#HASMUSIC:\\\\1;\n", "", True),
        ]
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            for has_music, chart_has_music, omitted in cases:
                with self.subTest(has_music=has_music,
                                  chart_has_music=chart_has_music):
                    cache_file.write_text(
                        base.format(has_music=has_music,
                                    chart_has_music=chart_has_music),
                        encoding="utf-8")
                    result = data.parse_cache_file_detailed(cache_file, {})
                    self.assertEqual(result.no_music, omitted)
                    self.assertEqual(len(result.rows), 0 if omitted else 1)
                    self.assertFalse(result.damaged)
            # A truncated no-music file is both facts at once.
            cache_file.write_text(
                base.format(has_music="#HASMUSIC:0;\n",
                            chart_has_music="") + "#METER:10",
                encoding="utf-8")
            result = data.parse_cache_file_detailed(cache_file, {})
            self.assertTrue(result.no_music)
            self.assertTrue(result.damaged)
            self.assertEqual(result.rows, [])

    def test_structurally_damaged_cache_files_are_reported(self):
        # Issue #402: empty, tagless, and unterminated-tag files carry
        # structural evidence of damage, including a cut inside a tag
        # name. A complete file does not, and neither does a
        # song-metadata-only file (counted as no charts) or a file
        # with legacy-encoded title bytes: the game copies those in
        # unchanged, so invalid UTF-8 alone is not damage.
        valid = ("#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                 "#NOTEDATA:;\n#STEPSTYPE:dance-single;\n"
                 "#DIFFICULTY:Hard;\n")
        cases = [
            (b"", True, 0),
            (b" \r\n\t", True, 0),
            (b"not a cache file\n", True, 0),
            (valid.encode() + b"#METER:10", True, 1),
            (valid.encode() + b"#HAS", True, 1),
            (valid.encode() + b"#TITLE:caf\xe9;\n", False, 1),
            (valid.encode(), False, 1),
            (b"#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n#TITLE:B;\n",
             False, 0),
        ]
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            for content, damaged, row_count in cases:
                with self.subTest(content=content[:30]):
                    cache_file.write_bytes(content)
                    result = data.parse_cache_file_detailed(cache_file, {})
                    self.assertEqual(result.damaged, damaged)
                    self.assertEqual(len(result.rows), row_count)

    def test_cache_radar_and_tech_counts_use_their_named_positions(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            radar = list(range(len(data.RADAR_FIELDS))) * 2
            tech = list(range(len(data.TECH_FIELDS))) * 2
            cache_file.write_text(
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Challenge;\n"
                f"#RADARVALUES:{','.join(map(str, radar))};\n"
                f"#TECHCOUNTS:{','.join(map(str, tech))};\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]

        self.assertEqual(row["Taps/Holds"], 6)
        self.assertEqual(row["Jumps"], 7)
        self.assertEqual(row["Holds"], 8)
        self.assertEqual(row["Mines"], 9)
        self.assertEqual(row["Hands"], 10)
        self.assertEqual(row["Rolls"], 11)
        self.assertEqual(row["Lifts"], 12)
        for index, field in enumerate(data.TECH_FIELDS):
            self.assertEqual(row[field], index)

    def test_cache_short_radar_and_tech_lists_leave_missing_values_blank(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "short.cache"
            cache_file.write_text(
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Challenge;\n"
                "#RADARVALUES:0,1,2,3,4,5,6,7,8,9,10;\n"
                "#TECHCOUNTS:1,2;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]

        self.assertEqual(row["Mines"], 9)
        self.assertEqual(row["Hands"], 10)
        self.assertEqual(row["Rolls"], "")
        self.assertEqual(row["Lifts"], "")
        self.assertEqual(row["Crossovers"], 1)
        self.assertEqual(row["HalfCrossovers"], 2)
        self.assertEqual(row["FullCrossovers"], "")
        self.assertEqual(row["Peak NPS"], "")

    def test_cache_peak_nps_is_parsed_when_present(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "peak.cache"
            # One value: what ITGmania writes for ordinary charts such as dance-single
            cache_file.write_text(
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#PEAKNPS:12.5;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row["Peak NPS"], 12.5)

            # Two values, one per player: written only for couples and routine charts
            cache_file.write_text(
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-couple;\n"
                "#DIFFICULTY:Hard;\n"
                "#PEAKNPS:14.250|14.250;\n",
                encoding="utf-8",
            )
            row_piped = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row_piped["Peak NPS"], 14.25)

            # Different values per player: the first player's value is used
            cache_file.write_text(
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-couple;\n"
                "#DIFFICULTY:Hard;\n"
                "#PEAKNPS:16.8|10.5;\n",
                encoding="utf-8",
            )
            row_asym = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row_asym["Peak NPS"], 16.8)

    def test_cache_file_handles_escaped_delimiters_in_title_and_path(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "escaped.cache"
            cache_file.write_text(
                "#TITLE:Song Title \\; Subtitle;\n"
                "#ARTIST:Artist \\; Feat;\n"
                "#SONGFILENAME:Songs/Pack/Special \\; Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:9;\n",
                encoding="utf-8",
            )
            scores = {
                ("pack/special ; song", "dance-single", "hard"): {
                    "Score": "950000", "Grade": "Tier06", "PercentDP": "0.95", "plays": "3",
                }
            }
            rows, _ = data.parse_cache_file(cache_file, scores)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["Title"], "Song Title ; Subtitle")
            self.assertEqual(rows[0]["Artist"], "Artist ; Feat")
            self.assertEqual(rows[0]["Course path"], "Pack/Special ; Song")
            self.assertEqual(rows[0]["Score"], 950000)

    def test_stats_index_matches_additionalsongs_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='AdditionalSongs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "<HighScore><PercentDP>0.96</PercentDP><Score>456</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "</SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)

        self.assertEqual(scores[("pack/song", "dance-single", "hard")]["Score"], "456")
        self.assertEqual(scores[("pack/song", "dance-single", "hard")]["plays"], "3")

    def test_additionalsongs_score_attaches_to_cached_chart(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='AdditionalSongs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "<HighScore><PercentDP>0.96</PercentDP><Score>456</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "</SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, data.stats_index(stats_file))

        self.assertEqual(rows[0]["Score"], 456)
        self.assertEqual(rows[0]["Plays"], 3)

    def test_stats_index_merges_legacy_additionalsongs_and_songs_entries(self):
        legacy = (
            "<Song Dir='AdditionalSongs/Pack/Song'>"
            "<Steps StepsType='dance-single' Difficulty='Hard'>"
            "<HighScoreList><NumTimesPlayed>9</NumTimesPlayed>"
            "<HighScore><PercentDP>0.90</PercentDP><Score>100</Score></HighScore>"
            "</HighScoreList></Steps></Song>"
        )
        current = (
            "<Song Dir='Songs/Pack/Song'>"
            "<Steps StepsType='dance-single' Difficulty='Hard'>"
            "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
            "<HighScore><PercentDP>0.95</PercentDP><Score>200</Score></HighScore>"
            "</HighScoreList></Steps></Song>"
        )
        # The legacy entry has more plays, the current one the better score; the merged
        # result must keep both, whichever entry comes first in the file.
        for label, entries in (("legacy first", legacy + current), ("current first", current + legacy)):
            with self.subTest(label), tempfile.TemporaryDirectory() as directory:
                stats_file = Path(directory) / "Stats.xml"
                stats_file.write_text(
                    f"<Stats><SongScores>{entries}</SongScores></Stats>", encoding="utf-8")
                entry = data.stats_index(stats_file)[("pack/song", "dance-single", "hard")]
            self.assertEqual(entry["Score"], "200")
            self.assertEqual(entry["plays"], "9")

    def test_cache_file_normalizes_crlf_in_multiline_values(self):
        # parse_cache_file reads in text mode, whose universal-newline
        # handling turns CRLF into \n before tag_map sees the text, so a
        # multiline value reaches the row with \n endings. (A byte read
        # would skip that translation and change the row.)
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "crlf.cache"
            cache_file.write_bytes(
                b"#TITLE:Song;\r\n"
                b"#ARTIST:First\r\nSecond;\r\n"
                b"#SONGFILENAME:Songs/Pack/Song/audio.ogg;\r\n"
                b"#NOTEDATA:;\r\n"
                b"#STEPSTYPE:dance-single;\r\n"
                b"#DIFFICULTY:Hard;\r\n"
                b"#METER:9;\r\n"
            )
            rows, _ = data.parse_cache_file(cache_file, {})

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Artist"], "First\nSecond")

    def test_cache_file_parses_multiline_bpms_correctly(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "tempo.cache"
            cache_file.write_text(
                "#TITLE:Tempo Change;\n"
                "#SONGFILENAME:Songs/Pack/Tempo/audio.ogg;\n"
                "#BPMS:0.000=100.000,\n"
                "16.000=150.000,\n"
                "32.000=200.000;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, {})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["BPM"], "100–200")
        self.assertEqual(rows[0]["bpm_min"], 100.0)
        self.assertEqual(rows[0]["bpm_max"], 200.0)

    def test_edit_charts_match_scores_by_description(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList>"
                "<NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)

            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Alpha Edit;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Beta Edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, scores)

        self.assertEqual(len(rows), 2)
        alpha_row = next(r for r in rows if r["Chart"] == "Alpha Edit")
        beta_row = next(r for r in rows if r["Chart"] == "Beta Edit")

        self.assertEqual(alpha_row["Score"], 950000)
        self.assertEqual(alpha_row["Best %"], 95.0)
        self.assertEqual(alpha_row["Plays"], 7)

        self.assertEqual(beta_row["Score"], "")
        self.assertEqual(beta_row["Best %"], "")
        self.assertEqual(beta_row["Plays"], 0)

    def test_edit_charts_with_the_same_description_share_a_score(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Alpha Edit;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Alpha Edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, data.stats_index(stats_file))

        self.assertEqual([row["Score"] for row in rows], [950000, 950000])
        self.assertEqual([row["Plays"] for row in rows], [7, 7])

    def test_edit_charts_match_with_whitespace_and_case_differences(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='  MY EDIT  '>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "<HighScore><PercentDP>0.98</PercentDP><Score>980000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)

            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#CHARTNAME:my edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, scores)

        self.assertEqual(rows[0]["Score"], 980000)

    def test_edit_charts_prefer_description_over_chart_name_for_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#CHARTNAME:Pretty Name;\n"
                "#DESCRIPTION:Alpha Edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, data.stats_index(stats_file))

        self.assertEqual(rows[0]["Chart"], "Pretty Name")
        self.assertEqual(rows[0]["Score"], 950000)

    def test_edit_charts_fall_back_to_shared_score_when_description_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            # Stats.xml has no Description attribute on Edit steps
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<HighScore><PercentDP>0.92</PercentDP><Score>920000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)

            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#CHARTNAME:Custom Chart;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, scores)

        self.assertEqual(rows[0]["Score"], 920000)

    def test_edit_chart_without_description_uses_described_stats_score(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, data.stats_index(stats_file))

        self.assertEqual(rows[0]["Score"], 950000)
        self.assertEqual(rows[0]["Plays"], 7)

    def test_edit_chart_without_description_merges_described_stats_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>9</NumTimesPlayed><LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Beta Edit'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.99</PercentDP><Score>990000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, data.stats_index(stats_file))

        # With no description on the cache side the app cannot tell the two
        # Edits apart, so it keeps the pre-isolation merged result: best score,
        # highest play count and latest last-played date across both entries.
        self.assertEqual(rows[0]["Score"], 990000)
        self.assertEqual(rows[0]["Plays"], 9)
        self.assertEqual(rows[0]["Last played"], "2026-02-01")

    def test_undescribed_edit_charts_share_one_fallback_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>9</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Beta Edit'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.99</PercentDP><Score>990000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = _CountingDict(data.stats_index(stats_file))

            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, scores)

        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(row["Score"], 990000)
            self.assertEqual(row["Plays"], 9)
            self.assertEqual(row["Last played"], "2026-02-01")
        # One scan built the index for all three charts; the old code
        # scanned the whole dict once per undescribed Edit chart.
        self.assertEqual(scores.items_calls, 1)

    def test_parse_with_a_given_edit_index_does_not_scan_the_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>9</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Beta Edit'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.99</PercentDP><Score>990000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = _CountingDict(data.stats_index(stats_file))
            index = data.edit_fallback_index(scores)
            scores.items_calls = 0

            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, scores, index)

        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertEqual(row["Score"], 990000)
        # The parse used the given index; it never scanned the dict.
        # This is the path the loader's scan takes (issue #203).
        self.assertEqual(scores.items_calls, 0)

    def test_stats_index_reads_score_and_ignores_case_in_matching_key(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'><HighScoreList><NumTimesPlayed>2</NumTimesPlayed>"
                "<HighScore><PercentDP>0.97</PercentDP><Score>123</Score></HighScore>"
                "</HighScoreList></Steps></Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)

        self.assertEqual(scores[("pack/song", "dance-single", "hard")]["Score"], "123")
        self.assertEqual(scores[("pack/song", "dance-single", "hard")]["plays"], "2")

    def test_stats_index_keeps_best_score_across_duplicate_normalized_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='/home/player/ITGmania/Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed><LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.99</PercentDP><Score>999</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "</SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)

        entry = scores[("pack/song", "dance-single", "hard")]
        self.assertEqual(entry["Score"], "999")
        self.assertEqual(entry["PercentDP"], "0.99")
        # The duplicate entries disagree on plays and last-played, so the merged
        # entry must keep the highest play count and the latest date.
        self.assertEqual(entry["plays"], "8")
        self.assertEqual(entry["last_played"], "2026-02-01")

    def test_stats_index_prefers_a_real_zero_over_an_empty_percentdp_in_one_list(self):
        # Issue #331: in one HighScoreList an empty PercentDP record
        # ties with a real 0.0 under number(), so max() kept whichever
        # came first. A record with a PercentDP wins the tie.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><Grade>Tier01</Grade><Score>111000</Score></HighScore>"
                "<HighScore><PercentDP>0.0</PercentDP><Score>222000</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "</SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)

        entry = scores[("pack/song", "dance-single", "hard")]
        self.assertEqual(entry["PercentDP"], "0.0")
        self.assertEqual(entry["Score"], "222000")

    def test_stats_index_real_zero_beats_empty_record_across_duplicates(self):
        # Issue #331: the same tie across duplicate Song entries
        # normalizing to one key — the first entry's empty record
        # kept the later real 0.0 out. A record with a PercentDP
        # wins the merge.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><Grade>Tier01</Grade><Score>111000</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.0</PercentDP><Score>222000</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "</SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)

        entry = scores[("pack/song", "dance-single", "hard")]
        self.assertEqual(entry["PercentDP"], "0.0")
        self.assertEqual(entry["Score"], "222000")

    def test_stats_index_drops_stale_tap_counts_when_a_real_zero_wins_the_merge(self):
        # Issue #331, Claude's review: the merge replaces the entry
        # wholesale, but update() never removes keys, so tap counts
        # from the old record survived beside the new record's score.
        # The first entry is Grade-only with a W1 tap count; the
        # second is a real 0.0 with no TapNoteScores. The merged
        # entry must carry the real score and no tap counts.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><Grade>Tier01</Grade><Score>111000</Score>"
                "<TapNoteScores><W1>1</W1></TapNoteScores></HighScore>"
                "</HighScoreList></Steps></Song>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.0</PercentDP><Score>222000</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "</SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
        self.assertEqual(rows[0]["Best %"], 0.0)
        self.assertEqual(rows[0]["Score"], 222000)
        self.assertEqual(rows[0]["W1"], 0)

    def test_stats_index_losing_record_keeps_the_winners_tap_counts(self):
        # Issue #331, Claude's Rev 2 review: the tap clearing must
        # run only when the incoming record wins the merge. A later
        # record with a lower score loses, so the winner's tap counts
        # stay. (Moving the clear above the merge condition would
        # wipe them, and the suite would still pass without this test.)
        # The winner carries TapNoteScores here, so this also covers
        # the winner-with-taps case.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.9</PercentDP><Score>900000</Score>"
                "<TapNoteScores><W1>3</W1><W2>2</W2></TapNoteScores></HighScore>"
                "</HighScoreList></Steps></Song>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.5</PercentDP><Score>500000</Score></HighScore>"
                "</HighScoreList></Steps></Song>"
                "</SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
        self.assertEqual(rows[0]["Best %"], 90.0)
        self.assertEqual(rows[0]["Score"], 900000)
        self.assertEqual(rows[0]["W1"], 3)
        self.assertEqual(rows[0]["W2"], 2)

    def test_stats_index_accepts_profile_with_no_song_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text("<Stats />", encoding="utf-8")
            self.assertEqual(data.stats_index(stats_file), {})


class MediaParsingTests(unittest.TestCase):
    # Proposal 0011, stage 1: the seven media tags land as hidden row keys.
    # Issue #193 adds an eighth: SongMusic, the song's own #MUSIC, carried
    # on every chart row so the media record need not infer it.
    MEDIA_KEYS = ("Music", "SongMusic", "Banner", "Background", "Jacket",
                  "CDTitle", "SampleStart", "SampleLength")

    @staticmethod
    def _write_cache(directory, song_tags, charts):
        cache_file = Path(directory) / "song.cache"
        cache_file.write_text(song_tags + "".join(charts), encoding="utf-8")
        return cache_file

    def test_media_tags_land_as_hidden_row_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(
                directory,
                "#TITLE:Example;\n"
                "#SONGFILENAME:Songs/Pack/Song/song.sm;\n"
                "#MUSIC:song.ogg;\n"
                "#BANNER:banner.png;\n"
                "#BACKGROUND:bg.jpg;\n"
                "#JACKET:jacket.png;\n"
                "#CDTITLE:cdtitle.png;\n"
                "#SAMPLESTART:64.58;\n"
                "#SAMPLELENGTH:15;\n"
                "#MUSICLENGTH:93.9;\n",
                ["#NOTEDATA:;\n"
                 "#STEPSTYPE:dance-single;\n"
                 "#DIFFICULTY:Hard;\n"
                 "#METER:10;\n"],
            )
            rows, _ = data.parse_cache_file(cache_file, {})

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["Music"], "song.ogg")
        self.assertEqual(row["SongMusic"], "song.ogg")
        self.assertEqual(row["Banner"], "banner.png")
        self.assertEqual(row["Background"], "bg.jpg")
        self.assertEqual(row["Jacket"], "jacket.png")
        self.assertEqual(row["CDTitle"], "cdtitle.png")
        self.assertEqual(row["SampleStart"], 64.58)
        self.assertEqual(row["SampleLength"], 15.0)
        for key in self.MEDIA_KEYS:
            self.assertNotIn(key, HEADERS)

    def test_cache_without_media_tags_yields_empty_media_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(
                directory,
                "#TITLE:Plain;\n"
                "#SONGFILENAME:Songs/Pack/Song/song.sm;\n"
                "#MUSICLENGTH:60;\n",
                ["#NOTEDATA:;\n"
                 "#STEPSTYPE:dance-single;\n"
                 "#DIFFICULTY:Hard;\n"
                 "#METER:10;\n"],
            )
            rows, _ = data.parse_cache_file(cache_file, {})

        self.assertEqual(len(rows), 1)
        for key in self.MEDIA_KEYS:
            self.assertEqual(rows[0][key], "")

    def test_chart_level_music_override_wins_over_the_song_music(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(
                directory,
                "#TITLE:Example;\n"
                "#SONGFILENAME:Songs/Pack/Song/song.sm;\n"
                "#MUSIC:song.ogg;\n",
                ["#NOTEDATA:;\n"
                 "#STEPSTYPE:dance-single;\n"
                 "#DIFFICULTY:Hard;\n"
                 "#METER:10;\n"
                 "#MUSIC:chart.ogg;\n",
                 "#NOTEDATA:;\n"
                 "#STEPSTYPE:dance-single;\n"
                 "#DIFFICULTY:Challenge;\n"
                 "#METER:12;\n"],
            )
            rows, _ = data.parse_cache_file(cache_file, {})

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["Music"], "chart.ogg")
        self.assertEqual(rows[1]["Music"], "song.ogg")
        # Both rows carry the song's own #MUSIC (issue #193), even the
        # chart that overrides it.
        self.assertEqual(rows[0]["SongMusic"], "song.ogg")
        self.assertEqual(rows[1]["SongMusic"], "song.ogg")

    def test_chart_level_tags_other_than_music_do_not_override(self):
        # Only #MUSIC has a chart-level override (NotesLoaderSSC.cpp
        # :678-711); a chart carrying the other six tags still takes the
        # song's values.
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(
                directory,
                "#TITLE:Example;\n"
                "#SONGFILENAME:Songs/Pack/Song/song.sm;\n"
                "#BANNER:song-banner.png;\n"
                "#BACKGROUND:song-bg.png;\n"
                "#JACKET:song-jacket.png;\n"
                "#CDTITLE:song-cd.png;\n"
                "#SAMPLESTART:10;\n"
                "#SAMPLELENGTH:12;\n",
                ["#NOTEDATA:;\n"
                 "#STEPSTYPE:dance-single;\n"
                 "#DIFFICULTY:Hard;\n"
                 "#METER:10;\n"
                 "#BANNER:chart-banner.png;\n"
                 "#BACKGROUND:chart-bg.png;\n"
                 "#JACKET:chart-jacket.png;\n"
                 "#CDTITLE:chart-cd.png;\n"
                 "#SAMPLESTART:99;\n"
                 "#SAMPLELENGTH:99;\n"],
            )
            rows, _ = data.parse_cache_file(cache_file, {})

        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["Banner"], "song-banner.png")
        self.assertEqual(row["Background"], "song-bg.png")
        self.assertEqual(row["Jacket"], "song-jacket.png")
        self.assertEqual(row["CDTitle"], "song-cd.png")
        self.assertEqual(row["SampleStart"], 10.0)
        self.assertEqual(row["SampleLength"], 12.0)

    def test_image_extension_counts_count_each_song_once(self):
        rows = [
            {"Course path": "Pack/A", "Banner": "a.png",
             "Background": "a.jpg", "Jacket": ""},
            {"Course path": "Pack/A", "Banner": "a.png",
             "Background": "a.jpg", "Jacket": ""},
            {"Course path": "Pack/B", "Banner": "b.JPG",
             "Background": "", "Jacket": "b.gif"},
            {"Course path": "Pack/C", "Banner": "",
             "Background": "c.bmp", "Jacket": 12},
        ]
        counts = data.image_extension_counts(rows)

        self.assertEqual(counts["Banner"], {".png": 1, ".jpg": 1, "": 1})
        self.assertEqual(counts["Background"],
                         {".jpg": 1, "": 1, ".bmp": 1})
        self.assertEqual(counts["Jacket"], {"": 2, ".gif": 1})


class MergeScoresTests(unittest.TestCase):
    def _write_cache(self, directory):
        cache_file = Path(directory) / "song.cache"
        cache_file.write_text(
            "#TITLE:Song;\n"
            "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
            "#NOTEDATA:;\n"
            "#STEPSTYPE:dance-single;\n"
            "#DIFFICULTY:Hard;\n"
            "#METER:10;\n"
            "#NOTEDATA:;\n"
            "#STEPSTYPE:dance-single;\n"
            "#DIFFICULTY:Challenge;\n"
            "#METER:13;\n"
            "#NOTEDATA:;\n"
            "#STEPSTYPE:dance-single;\n"
            "#DIFFICULTY:Edit;\n"
            "#DESCRIPTION:Alpha Edit;\n",
            encoding="utf-8",
        )
        return cache_file

    def test_merge_scores_matches_a_direct_reparse_with_fresh_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            stats_a = Path(directory) / "StatsA.xml"
            stats_a.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade><MaxCombo>100</MaxCombo></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed><LastPlayed>2026-01-15</LastPlayed>"
                "<HighScore><PercentDP>0.90</PercentDP><Score>950000</Score><Grade>Tier02</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            stats_b = Path(directory) / "StatsB.xml"
            stats_b.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed><LastPlayed>2026-02-02</LastPlayed>"
                "<HighScore><PercentDP>0.975</PercentDP><Score>975000</Score><Grade>Tier02</Grade><MaxCombo>150</MaxCombo></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Challenge'>"
                "<HighScoreList><NumTimesPlayed>1</NumTimesPlayed><LastPlayed>2026-02-02</LastPlayed>"
                "<HighScore><PercentDP>0.80</PercentDP><Score>800000</Score><Grade>Tier05</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed><LastPlayed>2026-01-15</LastPlayed>"
                "<HighScore><PercentDP>0.90</PercentDP><Score>950000</Score><Grade>Tier02</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            rows_a, _ = data.parse_cache_file(cache_file, data.stats_index(stats_a))
            rows_b, _ = data.parse_cache_file(cache_file, data.stats_index(stats_b))
            changed, _ = data.merge_scores(rows_a, data.stats_index(stats_b))

        # The merge must be exactly a re-parse with the fresh scores: the
        # Hard score bumped, the Challenge gained its first score, and the
        # Edit is untouched. Every field, not just the score fields.
        self.assertEqual(rows_a, rows_b)
        self.assertEqual(changed, 2)

    def test_merge_scores_with_unchanged_scores_reports_no_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            before = [dict(row) for row in rows]
            changed, _ = data.merge_scores(rows, scores)

        self.assertEqual(changed, 0)
        self.assertEqual(rows, before)

    def test_merge_scores_for_a_both_tags_edit_uses_the_described_score(self):
        # An Edit chart carrying both #DESCRIPTION and #CHARTNAME with
        # different values: the parse keys its score on the description,
        # and the row now carries that description, so the merge looks up
        # the same entry instead of falling back to the shared-key score.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Real Desc'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit'>"
                "<HighScoreList><NumTimesPlayed>1</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.50</PercentDP><Score>500000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "both.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Real Desc;\n"
                "#CHARTNAME:Other Name;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)

        # The parse keys on the description, so the row starts with the
        # described score -- and its Chart field carries the chart name.
        self.assertEqual(rows[0]["Chart"], "Other Name")
        self.assertEqual(rows[0]["Score"], 950000)
        self.assertEqual(rows[0]["Score description"], "Real Desc")
        changed, _ = data.merge_scores(rows, scores)

        # The merge reads the carried description and keeps the described
        # score, even though an undescribed sibling entry exists.
        self.assertEqual(changed, 0)
        self.assertEqual(rows[0]["Score"], 950000)
        self.assertEqual(rows[0]["Plays"], 5)

    def test_merge_scores_for_undescribed_edits_shares_one_fallback_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores>"
                "<Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Alpha Edit'>"
                "<HighScoreList><NumTimesPlayed>9</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Beta Edit'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.99</PercentDP><Score>990000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = _CountingDict(data.stats_index(stats_file))

            cache_file = Path(directory) / "edits.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, {})

        self.assertEqual(len(rows), 3)
        changed, _ = data.merge_scores(rows, scores)

        self.assertEqual(changed, 3)
        for row in rows:
            self.assertEqual(row["Score"], 990000)
            self.assertEqual(row["Plays"], 9)
            self.assertEqual(row["Last played"], "2026-02-01")
        # One scan built the index for all three rows; the old code
        # scanned the whole dict once per undescribed Edit row.
        self.assertEqual(scores.items_calls, 1)

    def test_merge_scores_blanks_fields_when_the_score_is_gone(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, data.stats_index(stats_file))
            changed, _ = data.merge_scores(rows, {})

        hard_row = next(r for r in rows if r["Difficulty"] == "Hard")
        self.assertEqual(changed, 1)
        self.assertEqual(hard_row["Score"], "")
        self.assertEqual(hard_row["Best %"], "")
        self.assertEqual(hard_row["Grade"], "")
        self.assertEqual(hard_row["Plays"], 0)
        self.assertEqual(hard_row["Last played"], "")

    def test_merge_scores_replay_without_improving_counts_the_chart(self):
        # Replaying a song without beating the best changes only Plays and
        # Last played, so the "N charts updated" count must include them:
        # otherwise the sync reports "already up to date" for a real change.
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            stats_a = Path(directory) / "StatsA.xml"
            stats_a.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade><MaxCombo>100</MaxCombo></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            stats_b = Path(directory) / "StatsB.xml"
            stats_b.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed><LastPlayed>2026-02-02</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade><MaxCombo>100</MaxCombo></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, data.stats_index(stats_a))
            changed, _ = data.merge_scores(rows, data.stats_index(stats_b))

        hard_row = next(r for r in rows if r["Difficulty"] == "Hard")
        self.assertEqual(changed, 1)
        self.assertEqual(hard_row["Score"], 900000)
        self.assertEqual(hard_row["Plays"], 8)
        self.assertEqual(hard_row["Last played"], "2026-02-02")

    def test_merge_scores_applies_tap_judgments_and_counts_them(self):
        # No merge fixture had TapNoteScores, so a change to the taps alone
        # (or Max combo) must still count as an update.
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            stats_a = Path(directory) / "StatsA.xml"
            stats_a.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade><MaxCombo>100</MaxCombo>"
                "<TapNoteScores><W1>100</W1><W2>5</W2><W3>2</W3><W4>0</W4><W5>0</W5><Miss>1</Miss></TapNoteScores>"
                "</HighScore></HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            stats_b = Path(directory) / "StatsB.xml"
            stats_b.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade><MaxCombo>120</MaxCombo>"
                "<TapNoteScores><W1>110</W1><W2>5</W2><W3>2</W3><W4>0</W4><W5>0</W5><Miss>0</Miss></TapNoteScores>"
                "</HighScore></HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            rows, _ = data.parse_cache_file(cache_file, data.stats_index(stats_a))
            changed, _ = data.merge_scores(rows, data.stats_index(stats_b))

        hard_row = next(r for r in rows if r["Difficulty"] == "Hard")
        self.assertEqual(changed, 1)
        self.assertEqual(hard_row["W1"], 110)
        self.assertEqual(hard_row["Miss"], 0)
        self.assertEqual(hard_row["Max combo"], 120)

    def test_merge_scores_matches_a_mixed_case_type(self):
        # The row keeps the cache's STEPSTYPE spelling ("Dance-Single")
        # while the Stats.xml key is casefolded, so the merge must casefold
        # the Type when it re-derives the base key.
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:Dance-Single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed><LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score><Grade>Tier01</Grade></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            self.assertEqual(rows[0]["Type"], "Dance-Single")
            self.assertEqual(rows[0]["Score"], 900000)
            changed, _ = data.merge_scores(rows, scores)

        self.assertEqual(changed, 0)
        self.assertEqual(rows[0]["Score"], 900000)

    def test_merge_scores_for_a_both_tags_edit_with_only_its_own_entry_keeps_the_score(self):
        # The both-tags edge, fixed: the chart's own described entry is the
        # only one, and the row carries that description, so the merge keeps
        # the score instead of blanking it.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Real Desc'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "both.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Real Desc;\n"
                "#CHARTNAME:Other Name;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            self.assertEqual(rows[0]["Score"], 950000)
            changed, _ = data.merge_scores(rows, scores)

        self.assertEqual(changed, 0)
        self.assertEqual(rows[0]["Score"], 950000)
        self.assertEqual(rows[0]["Plays"], 5)

    def test_merge_scores_for_a_both_tags_edit_ignores_a_sibling_edit_score(self):
        # The both-tags edge, fixed: a sibling Edit's description equals
        # this chart's CHARTNAME, but the row carries this chart's own
        # description, so the merge keeps its own score.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Real Desc'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Other Name'>"
                "<HighScoreList><NumTimesPlayed>8</NumTimesPlayed>"
                "<LastPlayed>2026-02-03</LastPlayed>"
                "<HighScore><PercentDP>0.90</PercentDP><Score>900000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "both.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Real Desc;\n"
                "#CHARTNAME:Other Name;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            self.assertEqual(rows[0]["Score"], 950000)
            changed, _ = data.merge_scores(rows, scores)

        self.assertEqual(changed, 0)
        self.assertEqual(rows[0]["Score"], 950000)
        self.assertEqual(rows[0]["Plays"], 5)

    def test_merge_scores_for_a_row_without_a_score_description_falls_back_to_the_chart_field(self):
        # A row that somehow lacks the carried description falls back to
        # the Chart field (defensive: the schema bump to 6 discards
        # snapshots written before the field existed).
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Real Desc'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit'>"
                "<HighScoreList><NumTimesPlayed>1</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.50</PercentDP><Score>500000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "both.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Real Desc;\n"
                "#CHARTNAME:Other Name;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            # Simulate a row without the field: drop the carried description.
            del rows[0]["Score description"]
            self.assertEqual(rows[0]["Score"], 950000)
            changed, _ = data.merge_scores(rows, scores)

        # Without the field the merge keys on the Chart field and falls
        # back to the shared-key score, as in v1.
        self.assertEqual(changed, 1)
        self.assertEqual(rows[0]["Score"], 500000)

    def test_merge_scores_with_a_non_string_score_description_falls_back_to_the_chart_field(self):
        # A hand-edited snapshot can carry a non-string "Score description"
        # (the snapshot read only checks key presence). The merge must
        # treat it as absent and fall back to the Chart field, instead of
        # failing the whole sync on one bad row.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Real Desc'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit'>"
                "<HighScoreList><NumTimesPlayed>1</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.50</PercentDP><Score>500000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "both.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Real Desc;\n"
                "#CHARTNAME:Other Name;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            # Simulate a hand-edited snapshot row: a non-string value.
            rows[0]["Score description"] = 5
            self.assertEqual(rows[0]["Score"], 950000)
            changed, _ = data.merge_scores(rows, scores)

        # The bad field is treated as absent, so the merge keys on the
        # Chart field and falls back to the shared-key score, as in v1.
        self.assertEqual(changed, 1)
        self.assertEqual(rows[0]["Score"], 500000)

    def test_merge_scores_with_a_non_string_score_description_selects_the_chart_keyed_score(self):
        # The fallback keys on the Chart field, so when a Stats.xml entry
        # is described by that Chart value, its score wins — not the
        # shared-key score. This pins the Chart-keyed behaviour the
        # fallback test above does not (it has no Chart-keyed entry).
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Real Desc'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Other Name'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "<LastPlayed>2026-02-02</LastPlayed>"
                "<HighScore><PercentDP>0.70</PercentDP><Score>700000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit'>"
                "<HighScoreList><NumTimesPlayed>1</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.50</PercentDP><Score>500000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "both.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Real Desc;\n"
                "#CHARTNAME:Other Name;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            # Simulate a hand-edited snapshot row: a non-string value.
            rows[0]["Score description"] = 5
            self.assertEqual(rows[0]["Score"], 950000)
            changed, _ = data.merge_scores(rows, scores)

        # The bad field is treated as absent, so the merge keys on the
        # Chart field ("Other Name") and selects that entry's score.
        self.assertEqual(changed, 1)
        self.assertEqual(rows[0]["Score"], 700000)

    def test_merge_scores_with_a_non_string_chart_falls_back_to_the_merged_edit_score(self):
        # Issue #204: a hand-edited snapshot can carry a non-string Chart.
        # The merge must treat it as absent and fall back to the merged
        # Edit score, instead of failing the whole sync on one bad row —
        # the same normalization the Score description already gets.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='Real Desc'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit'>"
                "<HighScoreList><NumTimesPlayed>1</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "<HighScore><PercentDP>0.50</PercentDP><Score>500000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "both.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n"
                "#DESCRIPTION:Real Desc;\n"
                "#CHARTNAME:Other Name;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            # Simulate a hand-edited snapshot row: no carried description
            # and a non-string Chart.
            del rows[0]["Score description"]
            rows[0]["Chart"] = 5
            self.assertEqual(rows[0]["Score"], 950000)
            changed, _ = data.merge_scores(rows, scores)

        # The bad Chart is treated as absent, so the merge keys on no
        # description and falls back to the merged Edit score (the best
        # across the song's Edit entries) — the row keeps its score.
        self.assertEqual(changed, 0)
        self.assertEqual(rows[0]["Score"], 950000)

    def test_merged_edit_fallback_prefers_a_real_zero_over_an_empty_percentdp(self):
        # Issue #331: in the Edit fallback an empty PercentDP record
        # listed first ties with a real 0.0 under max(), which keeps
        # the first — so the empty record could win over a real score.
        # Only entries with a real score compete now. The two Edits
        # are described, so they are separate entries that group to
        # the same base key; the cache chart is undescribed, so it
        # takes the fallback.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='A'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><Grade>Tier01</Grade><Score>111000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "<Steps StepsType='dance-single' Difficulty='Edit' Description='B'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-02</LastPlayed>"
                "<HighScore><PercentDP>0.0</PercentDP><Score>222000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Edit;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            self.assertEqual(rows[0]["Score"], 222000)
            self.assertEqual(rows[0]["Best %"], 0.0)

    def test_merge_scores_with_a_non_string_chart_still_syncs_a_non_edit_row(self):
        # Issue #204: the Chart normalization is not Edit-only — a
        # non-string Chart must not fail the sync for an ordinary chart
        # either; the row keeps its base score.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            # Simulate a hand-edited snapshot row: a non-string Chart.
            rows[0]["Chart"] = 5
            self.assertEqual(rows[0]["Score"], 900000)
            changed, _ = data.merge_scores(rows, scores)

        # The sync completes and the row keeps its base score.
        self.assertEqual(changed, 0)
        self.assertEqual(rows[0]["Score"], 900000)

    def test_any_scores_match_true_when_a_row_finds_a_score(self):
        # The Stats.xml holds a real score for a song in the library.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>900000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
            self.assertTrue(data.any_scores_match(rows, scores))

    def test_any_scores_match_false_when_scores_belong_to_another_install(self):
        # The Stats.xml holds a real score, but for a song that is not
        # in the library: no row finds it.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/OtherPack/OtherSong'>"
                "<Steps StepsType='dance-single' Difficulty='Challenge'>"
                "<HighScoreList><NumTimesPlayed>5</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><PercentDP>0.95</PercentDP><Score>950000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, {})
            self.assertFalse(data.any_scores_match(rows, scores))

    def test_any_scores_match_false_when_the_only_entry_has_no_score(self):
        # A row whose only Stats.xml entry is an empty HighScoreList
        # (plays/last_played, no PercentDP) does not count as matching.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>0</NumTimesPlayed>"
                "<LastPlayed>2026-01-01</LastPlayed>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            rows, _ = data.parse_cache_file(cache_file, {})
            self.assertFalse(data.any_scores_match(rows, scores))

    def test_any_scores_match_false_for_a_grade_only_entry(self):
        # Issue #331: a HighScore with a Grade but no PercentDP tag
        # still carries the key (stats_index fills a missing tag with
        # ""), so key presence alone counted it as a score. Only a
        # non-empty PercentDP record counts.
        with tempfile.TemporaryDirectory() as directory:
            stats_file = Path(directory) / "Stats.xml"
            stats_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>7</NumTimesPlayed>"
                "<LastPlayed>2026-02-01</LastPlayed>"
                "<HighScore><Grade>Tier01</Grade><Score>900000</Score></HighScore>"
                "</HighScoreList></Steps>"
                "</Song></SongScores></Stats>",
                encoding="utf-8",
            )
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Song;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            scores = data.stats_index(stats_file)
            # The setup pins the #331 shape: the entry carries the
            # key with an empty value, not no key at all.
            entry = next(iter(scores.values()))
            self.assertEqual(entry["PercentDP"], "")
            rows, _ = data.parse_cache_file(cache_file, scores)
            self.assertFalse(data.any_scores_match(rows, scores))
            # And the merge still blanks the row (the #328 behaviour).
            self.assertEqual(rows[0]["Score"], "")
            self.assertEqual(rows[0]["Best %"], "")


class MachineScoresTests(unittest.TestCase):
    """The machine high scores (issue #262): path, read, parse, merge.

    The fixture is one song with three charts: Hard has a machine best
    better than the player's, Challenge has only a player score, and
    the Edit has neither.
    """

    def _write_cache(self, directory):
        cache_file = Path(directory) / "song.cache"
        cache_file.write_text(
            "#TITLE:Song;\n"
            "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
            "#NOTEDATA:;\n"
            "#STEPSTYPE:dance-single;\n"
            "#DIFFICULTY:Hard;\n"
            "#METER:10;\n"
            "#NOTEDATA:;\n"
            "#STEPSTYPE:dance-single;\n"
            "#DIFFICULTY:Challenge;\n"
            "#METER:13;\n"
            "#NOTEDATA:;\n"
            "#STEPSTYPE:dance-single;\n"
            "#DIFFICULTY:Edit;\n"
            "#DESCRIPTION:Alpha Edit;\n",
            encoding="utf-8",
        )
        return cache_file

    @staticmethod
    def _write_stats(directory, name, entries):
        """Write a Stats.xml for the fixture song; return its path."""
        path = Path(directory) / name
        path.write_text(
            MachineScoresTests._stats_text(entries), encoding="utf-8")
        return path

    @staticmethod
    def _stats_text(entries):
        """A Stats.xml for the fixture song.

        Entries are (difficulty, percent, grade, description).
        """
        steps = ""
        for difficulty, percent, grade, description in entries:
            desc = f" Description='{description}'" if description else ""
            steps += (
                f"<Steps StepsType='dance-single' Difficulty='{difficulty}'{desc}>"
                "<HighScoreList>"
                f"<HighScore><PercentDP>{percent}</PercentDP><Score>900000</Score>"
                f"<Grade>{grade}</Grade></HighScore>"
                "</HighScoreList></Steps>"
            )
        return (f"<Stats><SongScores><Song Dir='Songs/Pack/Song'>{steps}"
                "</Song></SongScores></Stats>")

    def test_machine_path_walks_up_to_save_by_name(self):
        player = Path("/Games/ITGmania/Save/LocalProfiles/Ian_Pad/Stats.xml")
        self.assertEqual(
            data.machine_stats_path(player),
            Path("/Games/ITGmania/Save/MachineProfile/Stats.xml"))
        # The singular LocalProfile folder names the same Save.
        singular = Path("/Games/ITGmania/Save/LocalProfile/Ian_Pad/Stats.xml")
        self.assertEqual(
            data.machine_stats_path(singular),
            Path("/Games/ITGmania/Save/MachineProfile/Stats.xml"))

    def test_machine_path_returns_none_without_a_save_folder(self):
        self.assertIsNone(data.machine_stats_path(Path("/tmp/Stats.xml")))
        self.assertIsNone(data.machine_stats_path(Path("Stats.xml")))

    def test_machine_index_is_empty_without_a_machine_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save = root / "Save" / "LocalProfiles" / "Ian_Pad"
            save.mkdir(parents=True)
            player = save / "Stats.xml"
            player.write_text("<Stats/>", encoding="utf-8")
            self.assertEqual(data.machine_stats_index(player), {})

    def test_machine_index_is_empty_for_a_malformed_machine_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            machine = root / "Save" / "MachineProfile"
            machine.mkdir(parents=True)
            (machine / "Stats.xml").write_text("<Stats><SongScores>", encoding="utf-8")
            player = root / "Save" / "LocalProfiles" / "Ian_Pad" / "Stats.xml"
            player.parent.mkdir(parents=True)
            player.write_text("<Stats/>", encoding="utf-8")
            self.assertEqual(data.machine_stats_index(player), {})

    def test_machine_index_is_empty_for_an_unsupported_encoding(self):
        # Revision 3 (Greptile P1): an XML declaration naming an
        # encoding Python does not know raises LookupError, which the
        # machine read must treat as no machine scores — not fail the
        # load or kill the sync whose player scores are fine.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            machine = root / "Save" / "MachineProfile"
            machine.mkdir(parents=True)
            (machine / "Stats.xml").write_bytes(
                b'<?xml version="1.0" encoding="unsupported-encoding"?>'
                b"<Stats><SongScores/></Stats>")
            player = root / "Save" / "LocalProfiles" / "Ian_Pad" / "Stats.xml"
            player.parent.mkdir(parents=True)
            player.write_text("<Stats/>", encoding="utf-8")
            self.assertEqual(data.machine_stats_index(player), {})

    def test_machine_index_parses_the_same_shape_as_the_player_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            machine = root / "Save" / "MachineProfile"
            machine.mkdir(parents=True)
            (machine / "Stats.xml").write_text(
                self._stats_text([("Hard", "0.99", "Tier01", "")]),
                encoding="utf-8")
            player = root / "Save" / "LocalProfiles" / "Ian_Pad" / "Stats.xml"
            player.parent.mkdir(parents=True)
            player.write_text("<Stats/>", encoding="utf-8")
            index = data.machine_stats_index(player)
        self.assertEqual(index[("pack/song", "dance-single", "hard")]["PercentDP"], "0.99")
        self.assertEqual(index[("pack/song", "dance-single", "hard")]["Grade"], "Tier01")

    def test_parse_applies_the_machine_best_beside_the_player_score(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            player_scores = data.stats_index(self._write_stats(
                directory, "player.xml",
                [("Hard", "0.95", "Tier02", ""),
                 ("Challenge", "0.80", "Tier05", "")]))
            machine_scores = data.stats_index(self._write_stats(
                directory, "machine.xml",
                [("Hard", "0.99", "Tier01", "")]))
            rows, _ = data.parse_cache_file(cache_file, player_scores,
                                            machine_scores=machine_scores)
        hard, challenge, edit = rows
        # Hard: the machine best beats the player's, and both are kept.
        self.assertEqual(hard["Best %"], 95.0)
        self.assertEqual(hard["Grade"], "★★★")
        self.assertEqual(hard["Machine Best %"], 99.0)
        self.assertEqual(hard["Machine Grade"], "★★★★")
        # Challenge: only a player score, so the machine fields are blank.
        self.assertEqual(challenge["Best %"], 80.0)
        self.assertEqual(challenge["Machine Best %"], "")
        self.assertEqual(challenge["Machine Grade"], "")
        # Edit: neither, so every score field is blank.
        self.assertEqual(edit["Best %"], "")
        self.assertEqual(edit["Machine Best %"], "")
        self.assertEqual(edit["Machine Grade"], "")

    def test_parse_blanks_the_machine_fields_without_machine_scores(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            scores = data.stats_index(self._write_stats(
                directory, "player.xml",
                [("Hard", "0.95", "Tier02", "")]))
            rows, _ = data.parse_cache_file(cache_file, scores)
        self.assertEqual(rows[0]["Machine Best %"], "")
        self.assertEqual(rows[0]["Machine Grade"], "")

    def test_parse_blanks_the_machine_fields_for_an_empty_machine_high_score_list(self):
        # Revision 3 (Greptile P2): an empty HighScoreList still
        # produces an entry (plays, no PercentDP); the machine fields
        # must stay blank, not read as a 0.0 best the song page would
        # show as "Machine 0%".
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            scores = data.stats_index(self._write_stats(
                directory, "player.xml",
                [("Hard", "0.95", "Tier02", "")]))
            machine_file = Path(directory) / "machine.xml"
            machine_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "</HighScoreList></Steps></Song></SongScores></Stats>",
                encoding="utf-8")
            machine_scores = data.stats_index(machine_file)
            rows, _ = data.parse_cache_file(cache_file, scores,
                                            machine_scores=machine_scores)
        self.assertEqual(rows[0]["Machine Best %"], "")
        self.assertEqual(rows[0]["Machine Grade"], "")

    def test_parse_blanks_the_machine_fields_for_a_grade_only_high_score(self):
        # Issue #331: a machine HighScore with a Grade but no
        # PercentDP tag still carries the key (stats_index fills a
        # missing tag with ""), so the machine fields must stay
        # blank, not read as a 0.0 best the song page would show as
        # "Machine 0%".
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            scores = data.stats_index(self._write_stats(
                directory, "player.xml",
                [("Hard", "0.95", "Tier02", "")]))
            machine_file = Path(directory) / "machine.xml"
            machine_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "<HighScore><Grade>Tier01</Grade><Score>900000</Score></HighScore>"
                "</HighScoreList></Steps></Song></SongScores></Stats>",
                encoding="utf-8")
            machine_scores = data.stats_index(machine_file)
            rows, _ = data.parse_cache_file(cache_file, scores,
                                            machine_scores=machine_scores)
        self.assertEqual(rows[0]["Machine Best %"], "")
        self.assertEqual(rows[0]["Machine Grade"], "")

    def test_parse_blanks_the_player_fields_for_an_empty_high_score_list(self):
        # Issue #328: an empty HighScoreList still produces an entry
        # (plays, no PercentDP); the player fields must stay blank,
        # not read as a 0.0 best the table and song page would show as
        # a played-and-failed chart. Plays is play data, so it stays.
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            player_file = Path(directory) / "player.xml"
            player_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "</HighScoreList></Steps></Song></SongScores></Stats>",
                encoding="utf-8")
            scores = data.stats_index(player_file)
            rows, _ = data.parse_cache_file(cache_file, scores)
        self.assertEqual(rows[0]["Best %"], "")
        self.assertEqual(rows[0]["Score"], "")
        self.assertEqual(rows[0]["Grade"], "")
        self.assertEqual(rows[0]["Plays"], 3.0)
        for name in data.TAP_FIELDS:
            self.assertEqual(rows[0][name], "")
        self.assertEqual(rows[0]["Max combo"], "")

    def test_merge_scores_blanks_the_player_fields_when_the_score_is_gone(self):
        # Issue #328, merge path: a chart that had a score and then
        # only plays (a new profile, or the score cleared) must go
        # blank on sync, and count as changed.
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            player_scores = data.stats_index(self._write_stats(
                directory, "player.xml",
                [("Hard", "0.95", "Tier02", "")]))
            player_file = Path(directory) / "player_empty.xml"
            player_file.write_text(
                "<Stats><SongScores><Song Dir='Songs/Pack/Song'>"
                "<Steps StepsType='dance-single' Difficulty='Hard'>"
                "<HighScoreList><NumTimesPlayed>3</NumTimesPlayed>"
                "</HighScoreList></Steps></Song></SongScores></Stats>",
                encoding="utf-8")
            empty_scores = data.stats_index(player_file)
            rows, _ = data.parse_cache_file(cache_file, player_scores)
            changed, _ = data.merge_scores(rows, empty_scores)
        self.assertEqual(changed, 1)
        self.assertEqual(rows[0]["Best %"], "")
        self.assertEqual(rows[0]["Score"], "")
        self.assertEqual(rows[0]["Grade"], "")
        self.assertEqual(rows[0]["Plays"], 3.0)
        self.assertEqual(rows[0]["Max combo"], "")

    def test_merge_machine_scores_updates_only_the_machine_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            player_scores = data.stats_index(self._write_stats(
                directory, "player.xml",
                [("Hard", "0.95", "Tier02", "")]))
            machine_a = data.stats_index(self._write_stats(
                directory, "machine_a.xml",
                [("Hard", "0.96", "Tier02", "")]))
            machine_b = data.stats_index(self._write_stats(
                directory, "machine_b.xml",
                [("Hard", "0.99", "Tier01", ""),
                 ("Challenge", "0.85", "Tier05", "")]))
            rows, _ = data.parse_cache_file(cache_file, player_scores,
                                            machine_scores=machine_a)
            changed, changed_keys = data.merge_machine_scores(rows, machine_b)
        # Both charts gained a machine best (Hard improved, Challenge is new).
        self.assertEqual(changed, 2)
        self.assertEqual(len(changed_keys), 2)
        self.assertEqual(rows[0]["Machine Best %"], 99.0)
        self.assertEqual(rows[1]["Machine Best %"], 85.0)
        # The player fields are untouched by the machine merge.
        self.assertEqual(rows[0]["Best %"], 95.0)
        self.assertEqual(rows[1]["Best %"], "")

    def test_merge_machine_scores_blanks_fields_when_the_machine_score_is_gone(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            player_scores = data.stats_index(self._write_stats(
                directory, "player.xml",
                [("Hard", "0.95", "Tier02", "")]))
            machine_scores = data.stats_index(self._write_stats(
                directory, "machine.xml",
                [("Hard", "0.99", "Tier01", "")]))
            rows, _ = data.parse_cache_file(cache_file, player_scores,
                                            machine_scores=machine_scores)
            changed, _ = data.merge_machine_scores(rows, {})
        self.assertEqual(changed, 1)
        self.assertEqual(rows[0]["Machine Best %"], "")
        self.assertEqual(rows[0]["Machine Grade"], "")

    def test_merge_scores_with_machine_counts_a_row_changed_in_both_once(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = self._write_cache(directory)
            player_a = data.stats_index(self._write_stats(
                directory, "player_a.xml",
                [("Hard", "0.95", "Tier02", "")]))
            player_b = data.stats_index(self._write_stats(
                directory, "player_b.xml",
                [("Hard", "0.96", "Tier02", "")]))
            machine_a = data.stats_index(self._write_stats(
                directory, "machine_a.xml",
                [("Hard", "0.98", "Tier01", "")]))
            machine_b = data.stats_index(self._write_stats(
                directory, "machine_b.xml",
                [("Hard", "0.99", "Tier01", "")]))
            rows, _ = data.parse_cache_file(cache_file, player_a,
                                            machine_scores=machine_a)
            # Hard's player and machine scores both improved: one chart
            # updated, not two.
            changed, changed_keys = data.merge_scores(
                rows, player_b, machine_scores=machine_b)
        self.assertEqual(changed, 1)
        self.assertEqual(len(changed_keys), 1)
        self.assertEqual(rows[0]["Best %"], 96.0)
        self.assertEqual(rows[0]["Machine Best %"], 99.0)

    def test_pool_task_applies_the_machine_scores_from_the_initializer(self):
        fixture = Path(__file__).parent / "fixtures" / "plain_tune.cache"
        saved = (data._worker_scores, data._worker_edit_index,
                 data._worker_machine_scores, data._worker_machine_edit_index)
        self.addCleanup(lambda: setattr(data, "_worker_scores", saved[0]))
        self.addCleanup(lambda: setattr(data, "_worker_edit_index", saved[1]))
        self.addCleanup(lambda: setattr(data, "_worker_machine_scores", saved[2]))
        self.addCleanup(lambda: setattr(data, "_worker_machine_edit_index", saved[3]))
        scores = {
            ("fixture pack/plain tune", "dance-single", "beginner"): {
                "Score": "123456", "Grade": "Tier05", "PercentDP": "0.98", "plays": "2",
            }
        }
        machine_scores = {
            ("fixture pack/plain tune", "dance-single", "beginner"): {
                "Score": "999999", "Grade": "Tier01", "PercentDP": "0.99", "plays": "9",
            }
        }
        data._init_pool_worker(scores, machine_scores)
        _index, rows, _blocks, _damaged, _no_music = data.parse_cache_file_task(3, str(fixture))
        expected_rows, _ = data.parse_cache_file(fixture, scores,
                                                 machine_scores=machine_scores)
        self.assertEqual(rows, expected_rows)
        beginner = [row for row in rows if row["Difficulty"] == "Beginner"][0]
        self.assertEqual(beginner["Machine Best %"], 99.0)
        self.assertEqual(beginner["Machine Grade"], "★★★★")


class FavoriteFlagTests(unittest.TestCase):
    """Proposal 0030: the stored Favorite flag, re-derived from the
    favorite song set at every delivery."""

    def test_parse_blanks_the_favorite_flag(self):
        fixture = Path(__file__).parent / "fixtures" / "plain_tune.cache"
        rows, _ = data.parse_cache_file(fixture, {})
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["Favorite"], "")

    def test_apply_flags_every_chart_of_a_favorite_song_casefolded(self):
        rows = [
            {"Course path": "Pack/Song", "Favorite": ""},
            {"Course path": "Pack/Song", "Favorite": "★"},
            {"Course path": "Pack/Other", "Favorite": "★"},
            {"Course path": "Pack/Third"},
        ]
        changed = data.apply_favorite_flags(rows, {"PACK/SONG"})
        self.assertEqual([row["Favorite"] for row in rows],
                         ["★", "★", "", ""])
        self.assertEqual(changed, 3)
        # Re-applying the same set changes nothing.
        self.assertEqual(data.apply_favorite_flags(rows, {"PACK/SONG"}), 0)

    def test_apply_tolerates_a_missing_or_non_text_course_path(self):
        rows = [{"Favorite": "★"}, {"Course path": 42, "Favorite": "★"}]
        changed = data.apply_favorite_flags(rows, {"Pack/Song"})
        self.assertEqual([row["Favorite"] for row in rows], ["", ""])
        self.assertEqual(changed, 2)


class PlaylistParseTests(unittest.TestCase):
    """Proposal 0034: the playlist parser preserves ordered records
    — raw line beside derived value — so theme 4's queue and
    theme 5's writing lose nothing the read could keep."""

    def test_records_keep_order_duplicates_and_raw_lines(self):
        records = data.parse_playlist_text(
            "---Warmup\n"
            "Pack/Song\n"
            "\n"
            "   \n"
            "Pack/*\n"
            "Pack/Song\n"
            "---  Stamina  \n"
            "Other/Thing\n")
        self.assertEqual(
            [(record.kind, record.raw, record.derived)
             for record in records],
            [("section", "---Warmup", "Warmup"),
             ("song", "Pack/Song", "pack/song"),
             ("wildcard", "Pack/*", "Pack"),
             ("song", "Pack/Song", "pack/song"),
             ("section", "---  Stamina  ", "Stamina"),
             ("song", "Other/Thing", "other/thing")])
        # Parse-and-re-emit preserves the raw lines, section order,
        # entry order and repeats; only the blank lines are gone.
        self.assertEqual(
            "\n".join(record.raw for record in records),
            "---Warmup\nPack/Song\nPack/*\nPack/Song\n"
            "---  Stamina  \nOther/Thing")

    def test_section_name_is_the_trimmed_remainder(self):
        records = data.parse_playlist_text(
            "---Warmup\n---  Warmup  \n---   \n---\n----\n")
        self.assertEqual([record.derived for record in records],
                         ["Warmup", "Warmup", "", "", "-"])
        self.assertTrue(all(record.kind == "section"
                            for record in records))

    def test_wildcard_is_recognized_on_the_raw_line_only(self):
        records = data.parse_playlist_text(
            "Pack/*\n"
            "pack/*\n"
            "Pack\\*\n"
            "/Pack/*\n"
            "Pack//*\n"
            "Pack/*/\n"
            "Pack/* \n"
            "Pack\\/*\n"
            "/*\n")
        self.assertEqual(
            [(record.kind, record.derived) for record in records],
            [("wildcard", "Pack"),
             # Exact-case pack: a wrong-case wildcard is still a
             # wildcard record, it just matches no pack.
             ("wildcard", "pack"),
             ("song", "pack/*"),
             ("song", "pack/*"),
             ("song", "pack/*"),
             ("song", "pack/*"),
             ("song", "pack/* "),
             ("song", "pack/*"),
             ("song", "*")])

    def test_song_key_normalizes_but_never_strips(self):
        records = data.parse_playlist_text(
            "PACK\\Song\n"
            "/Pack//Song/\n"
            " Pack/Song\n"
            "Pack/Song \n"
            "Pack/Song Title\n"
            "Song\n")
        self.assertEqual(
            [record.derived for record in records],
            ["pack/song", "pack/song", " pack/song", "pack/song ",
             "pack/song title", "song"])
        # The raw lines keep the spaces the keys keep.
        self.assertEqual(records[2].raw, " Pack/Song")
        self.assertEqual(records[3].raw, "Pack/Song ")

    def test_bom_and_line_endings(self):
        records = data.parse_playlist_text(
            "\ufeffPack/Song\r\n---Warmup\rOther/Thing\r\n")
        self.assertEqual(
            [(record.kind, record.raw) for record in records],
            [("song", "Pack/Song"),
             ("section", "---Warmup"),
             ("song", "Other/Thing")])

    def test_empty_and_blank_text_parse_to_no_records(self):
        self.assertEqual(data.parse_playlist_text(""), ())
        self.assertEqual(data.parse_playlist_text("\n  \n\t\n"), ())


class ProfileDiscoveryTests(unittest.TestCase):
    """Profile discovery (proposal 0027, D2): the profiles beside a
    Stats.xml, derived from the Save folder, with DisplayName labels."""

    @staticmethod
    def _write_profile(local, folder, display=None, stats=True):
        """One profile folder under LocalProfiles; returns its Stats.xml path."""
        profile = local / folder
        profile.mkdir(parents=True)
        if stats:
            (profile / "Stats.xml").write_text("<Stats/>", encoding="utf-8")
        if display is not None:
            (profile / "Editable.ini").write_text(
                f"[Editable]\nDisplayName={display}\n", encoding="utf-8")
        return profile / "Stats.xml"

    def test_walk_finds_save_several_levels_deep_and_case_insensitively(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Games" / "ITGmania" / "save" / "LocalProfiles"
            player = self._write_profile(local, "Ian_Pad")
            self.assertEqual(
                data.discover_profiles(player), [("Ian_Pad", "Ian_Pad")])

    def test_listing_returns_sorted_pairs_and_skips_a_folder_without_stats(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Save" / "LocalProfiles"
            self._write_profile(local, "Zed", display="Zed")
            self._write_profile(local, "Amy", display="Amy")
            self._write_profile(local, "NoStats", stats=False)
            player = self._write_profile(local, "Ian_Pad")
            self.assertEqual(
                data.discover_profiles(player),
                [("Amy", "Amy"), ("Ian_Pad", "Ian_Pad"), ("Zed", "Zed")])

    def test_display_name_comes_from_editable_ini_with_folder_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Save" / "LocalProfiles"
            self._write_profile(local, "Ian_Pad", display="Ian")
            self._write_profile(local, "Bare")
            empty = local / "Empty"
            empty.mkdir(parents=True)
            (empty / "Stats.xml").write_text("<Stats/>", encoding="utf-8")
            (empty / "Editable.ini").write_text(
                "[Editable]\nDisplayName=\n", encoding="utf-8")
            player = local / "Ian_Pad" / "Stats.xml"
            self.assertEqual(
                data.discover_profiles(player),
                [("Bare", "Bare"), ("Empty", "Empty"), ("Ian_Pad", "Ian")])

    def test_a_bad_editable_ini_falls_back_to_the_folder_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Save" / "LocalProfiles"
            profile = local / "Ian_Pad"
            profile.mkdir(parents=True)
            (profile / "Stats.xml").write_text("<Stats/>", encoding="utf-8")
            (profile / "Editable.ini").write_bytes(
                b"[Editable]\nDisplayName=\xff\xfe\n")
            self.assertEqual(
                data.discover_profiles(profile / "Stats.xml"),
                [("Ian_Pad", "Ian_Pad")])

    def test_shared_display_names_show_the_folder_name_alongside(self):
        self.assertEqual(
            data.profile_display_values(
                [("Ian_Pad", "Ian"), ("Ian_Pad_2", "Ian"),
                 ("Amy", "Amy")]),
            [("Ian (Ian_Pad)", "Ian_Pad"), ("Ian (Ian_Pad_2)", "Ian_Pad_2"),
             ("Amy", "Amy")])

    def test_a_generated_label_clashing_with_a_literal_name_stays_unique(self):
        # Two profiles named "Sam" plus a profile literally named
        # "Sam (A)": the first pass generates "Sam (A)" for the first
        # Sam, which is also the third profile's literal name. The
        # final labels must still be distinct, and the label-to-folder
        # dict the selector builds from them must map each label to
        # its own profile — picking the first Sam must not switch to
        # the profile literally named "Sam (A)".
        pairs = data.profile_display_values(
            [("A", "Sam"), ("B", "Sam"), ("C", "Sam (A)")])
        shown = [label for label, _folder in pairs]
        self.assertEqual(len(set(shown)), 3)
        self.assertEqual(dict(pairs),
                         {"Sam (A)": "A", "Sam (B)": "B",
                          "Sam (A) (2)": "C"})

    def test_no_save_folder_above_the_file_returns_an_empty_list(self):
        self.assertEqual(
            data.discover_profiles(Path("/tmp/Stats.xml")), [])
        self.assertEqual(
            data.discover_profiles(Path("Stats.xml")), [])

    def test_a_missing_local_profiles_folder_returns_an_empty_list(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            save = root / "Save"
            save.mkdir()
            player = save / "Stats.xml"
            player.write_text("<Stats/>", encoding="utf-8")
            self.assertEqual(data.discover_profiles(player), [])

    def test_resolving_a_folder_builds_its_path_under_the_same_save_tree(self):
        player = Path("/Games/ITGmania/Save/LocalProfiles/Ian_Pad/Stats.xml")
        self.assertEqual(
            data.profile_stats_path(player, "Amy"),
            Path("/Games/ITGmania/Save/LocalProfiles/Amy/Stats.xml"))
        self.assertIsNone(
            data.profile_stats_path(Path("/tmp/Stats.xml"), "Amy"))

    def test_display_for_a_stats_path_reads_its_own_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            local = root / "Save" / "LocalProfiles"
            player = self._write_profile(local, "Ian_Pad", display="Ian")
            self.assertEqual(
                data.profile_display_for(player), ("Ian_Pad", "Ian"))
            # Outside a Save tree the label still comes from the
            # profile's own folder, not from a discovered list.
            outside = root / "Elsewhere" / "Solo"
            outside.mkdir(parents=True)
            stats = outside / "Stats.xml"
            stats.write_text("<Stats/>", encoding="utf-8")
            (outside / "Editable.ini").write_text(
                "[Editable]\nDisplayName=Solo Player\n", encoding="utf-8")
            self.assertEqual(
                data.profile_display_for(stats), ("Solo", "Solo Player"))
            # A bare filename has no parent folder name: the stem is
            # the folder.
            self.assertEqual(
                data.profile_display_for(Path("Stats.xml")),
                ("Stats", "Stats"))

    def test_rows_hold_player_scores_uses_best_percent_not_truthiness(self):
        scored = {"Best %": 95.0, "Plays": 7, "Last played": "2026-02-01"}
        zero = {"Best %": 0.0, "Plays": 1, "Last played": "2026-02-01"}
        unscored = {"Best %": "", "Plays": 0, "Last played": ""}
        plays_only = {"Best %": "", "Plays": 7, "Last played": "2026-02-01"}
        no_field = {"Plays": 7}
        self.assertTrue(data.rows_hold_player_scores([unscored, scored]))
        self.assertTrue(data.rows_hold_player_scores([zero]))
        self.assertFalse(data.rows_hold_player_scores([unscored]))
        # Plays / Last played are written whenever the entry exists
        # even without a score, so they do not count as a score.
        self.assertFalse(data.rows_hold_player_scores([plays_only]))
        self.assertFalse(data.rows_hold_player_scores([no_field]))
        self.assertFalse(data.rows_hold_player_scores([]))


class BpmTests(unittest.TestCase):
    def test_cache_exposes_bpm_range(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            cache_file.write_text(
                "#TITLE:Example;\n"
                "#SONGFILENAME:Songs/Pack/Song/audio.ogg;\n"
                "#BPMS:0.000=100.000,32.000=300.000;\n"
                "#DISPLAYBPM:100:300;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Hard;\n"
                "#METER:10;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
        self.assertEqual(row["BPM"], "100–300")
        self.assertEqual(row["bpm_min"], 100.0)
        self.assertEqual(row["bpm_max"], 300.0)

    def test_split_timing_fixture_overrides_and_falls_back(self):
        fixture = Path(__file__).parent / "fixtures" / "split_timing.fixture"
        rows, _skipped = data.parse_cache_file(fixture, {})
        self.assertEqual(len(rows), 2)
        easy = next(r for r in rows if r["Difficulty"] == "Easy")
        hard = next(r for r in rows if r["Difficulty"] == "Hard")
        # Easy chart has no chart timing: falls back to song-level timing
        self.assertEqual(easy["bpm_min"], 140.0)
        self.assertEqual(easy["bpm_max"], 140.0)
        self.assertEqual(easy["BPM"], "140")
        # Hard chart has split timing: overrides with chart-level timing
        self.assertEqual(hard["bpm_min"], 180.0)
        self.assertEqual(hard["bpm_max"], 200.0)
        self.assertEqual(hard["BPM"], "180–200")

    def test_chart_timing_composition_pins(self):
        with tempfile.TemporaryDirectory() as directory:
            cache_file = Path(directory) / "song.cache"
            # Pin 1: Chart warp-only + song normal => song bounds
            cache_file.write_text(
                "#TITLE:Test;\n"
                "#SONGFILENAME:Songs/P/S/a.ogg;\n"
                "#BPMS:0.000=140.000;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Easy;\n"
                "#BPMS:0.000=-150.000;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row["bpm_min"], 140.0)
            self.assertEqual(row["bpm_max"], 140.0)
            self.assertEqual(row["BPM"], "140")

            # Pin 2: Bounds None without #DISPLAYBPM => cell is blank
            cache_file.write_text(
                "#TITLE:Test;\n"
                "#SONGFILENAME:Songs/P/S/a.ogg;\n"
                "#BPMS:0.000=-140.000;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Easy;\n"
                "#BPMS:0.000=-150.000;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row["bpm_min"], "")
            self.assertEqual(row["bpm_max"], "")
            self.assertEqual(row["BPM"], "")

            # Pin 3: Bounds None with #DISPLAYBPM => cell shows display text
            cache_file.write_text(
                "#TITLE:Test;\n"
                "#SONGFILENAME:Songs/P/S/a.ogg;\n"
                "#BPMS:0.000=-140.000;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Easy;\n"
                "#BPMS:0.000=-150.000;\n"
                "#DISPLAYBPM:150;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row["bpm_min"], "")
            self.assertEqual(row["bpm_max"], "")
            self.assertEqual(row["BPM"], "150")

            # Pin 4: Bounds None with #DISPLAYBPM:* => cell shows *
            cache_file.write_text(
                "#TITLE:Test;\n"
                "#SONGFILENAME:Songs/P/S/a.ogg;\n"
                "#BPMS:0.000=-140.000;\n"
                "#DISPLAYBPM:*;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Easy;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row["bpm_min"], "")
            self.assertEqual(row["bpm_max"], "")
            self.assertEqual(row["BPM"], "*")

            # Pin 5: Chart normal + song warp-only => chart bounds override
            cache_file.write_text(
                "#TITLE:Test;\n"
                "#SONGFILENAME:Songs/P/S/a.ogg;\n"
                "#BPMS:0.000=-140.000;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Easy;\n"
                "#BPMS:0.000=180.000;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row["bpm_min"], 180.0)
            self.assertEqual(row["bpm_max"], 180.0)
            self.assertEqual(row["BPM"], "180")

            # Pin 6: Chart has its own #BPMS but no #DISPLAYBPM, song has
            # #DISPLAYBPM:140 => the cell shows the song's display text
            # while the bounds are the chart's own (per-tag independence).
            cache_file.write_text(
                "#TITLE:Test;\n"
                "#SONGFILENAME:Songs/P/S/a.ogg;\n"
                "#BPMS:0.000=140.000;\n"
                "#DISPLAYBPM:140;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Easy;\n"
                "#BPMS:0.000=180.000;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row["bpm_min"], 180.0)
            self.assertEqual(row["bpm_max"], 180.0)
            self.assertEqual(row["BPM"], "140")

            # Pin 7: Chart has #DISPLAYBPM only (90:95), song has
            # #BPMS:0=140 and no #DISPLAYBPM => the cell shows the
            # chart's display text while the bounds are the song's.
            cache_file.write_text(
                "#TITLE:Test;\n"
                "#SONGFILENAME:Songs/P/S/a.ogg;\n"
                "#BPMS:0.000=140.000;\n"
                "#NOTEDATA:;\n"
                "#STEPSTYPE:dance-single;\n"
                "#DIFFICULTY:Easy;\n"
                "#DISPLAYBPM:90:95;\n",
                encoding="utf-8",
            )
            row = data.parse_cache_file(cache_file, {})[0][0]
            self.assertEqual(row["bpm_min"], 140.0)
            self.assertEqual(row["bpm_max"], 140.0)
            # A lo:hi display range renders with an en dash, as elsewhere.
            self.assertEqual(row["BPM"], "90–95")


class CacheDirCandidatesTests(unittest.TestCase):
    """Issue #21: the cache guess is per-platform and existence-gated."""

    def test_first_existing_directory_returns_the_first_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "Cache" / "Songs"
            existing.mkdir(parents=True)
            missing = root / "Nope"
            self.assertEqual(data.first_existing_directory([missing, existing]), existing)
            self.assertIsNone(data.first_existing_directory([missing, root / "AlsoNope"]))

    def test_first_existing_directory_skips_a_candidate_that_is_a_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            file_candidate = root / "Cache"
            file_candidate.write_text("not a directory", encoding="utf-8")
            real = root / "Real"
            real.mkdir()
            self.assertEqual(data.first_existing_directory([file_candidate, real]), real)

    def test_candidates_on_linux(self):
        with patch.object(sys, "platform", "linux"):
            self.assertEqual(data.cache_dir_candidates(),
                             [Path.home() / ".itgmania" / "Cache" / "Songs"])

    def test_candidates_on_macos(self):
        with patch.object(sys, "platform", "darwin"):
            self.assertEqual(data.cache_dir_candidates(),
                             [Path.home() / "Library" / "Application Support"
                              / "ITGmania" / "Cache" / "Songs"])

    def test_candidates_on_windows_use_appdata(self):
        with tempfile.TemporaryDirectory() as directory:
            appdata = Path(directory)
            with patch.object(sys, "platform", "win32"), patch.dict(os.environ, {"APPDATA": str(appdata)}):
                self.assertEqual(data.cache_dir_candidates(),
                                 [appdata / "ITGmania" / "Cache" / "Songs"])

    def test_candidates_on_windows_without_appdata_fall_back_to_home(self):
        env = {key: value for key, value in os.environ.items() if key != "APPDATA"}
        with patch.object(sys, "platform", "win32"), patch.dict(os.environ, env, clear=True):
            self.assertEqual(data.cache_dir_candidates(),
                             [Path.home() / "AppData" / "Roaming"
                              / "ITGmania" / "Cache" / "Songs"])


class NonFiniteFormatTests(unittest.TestCase):
    """Issues #123 and #137: a non-finite value reads as missing (blank),
    not a crash out of the format helpers."""

    def test_cache_with_non_finite_bpms_parses_with_a_blank_bpm_cell(self):
        # Issue #137: a song with #BPMS inf and no #DISPLAYBPM used to raise
        # OverflowError out of parse_cache_file (zero rows); now the row
        # parses and its BPM cell is blank. Same for a nan #DISPLAYBPM.
        cases = {
            "inf_bpms": "#BPMS:0.000=inf;\n",
            "nan_display": "#BPMS:0.000=120.000;\n#DISPLAYBPM:nan;\n",
        }
        for name, timing in cases.items():
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory() as directory:
                    cache_file = Path(directory) / "song.cache"
                    cache_file.write_text(
                        "#TITLE:Bad Song;\n"
                        "#ARTIST:Tempo Crew;\n"
                        "#SONGFILENAME:Songs/Pack/Bad Song/bad.ogg;\n"
                        "#MUSICLENGTH:100.000;\n"
                        + timing +
                        "#NOTEDATA:;\n"
                        "#STEPSTYPE:dance-single;\n"
                        "#DIFFICULTY:Easy;\n"
                        "#METER:5;\n"
                        "#RADARVALUES:0.100,0.100,0.050,0.010,0.020,100,105,10,5,0,1,0,5,0;\n",
                        encoding="utf-8",
                    )
                    rows, _skipped = data.parse_cache_file(cache_file, {})
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["BPM"], "")


class InvalidPathsNoteTests(unittest.TestCase):
    """The Data paths note naming whichever path cannot be used."""

    def test_both_usable_is_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            cache_dir.mkdir(parents=True)
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>")
            self.assertEqual(data.invalid_paths_note(cache_dir, stats_file), "")

    def test_cache_only_names_the_cache(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stats_file = root / "Stats.xml"
            stats_file.write_text("<Stats/>")
            note = data.invalid_paths_note(root / "Cache" / "Songs", stats_file)
            self.assertIn("cache folder", note)
            self.assertNotIn("Stats.xml", note)

    def test_stats_only_names_stats(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            cache_dir = root / "Cache" / "Songs"
            cache_dir.mkdir(parents=True)
            note = data.invalid_paths_note(cache_dir, root / "Stats.xml")
            self.assertIn("Stats.xml", note)
            self.assertNotIn("cache folder", note)

    def test_both_missing_names_both(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            note = data.invalid_paths_note(root / "Cache" / "Songs", root / "Stats.xml")
            self.assertIn("cache folder", note)
            self.assertIn("Stats.xml", note)


class PoolTaskTests(unittest.TestCase):
    """The pool task function and initializer (proposal 0020, §4.1).

    The task is the only function that runs in a worker process, so
    these tests pin its contract directly: it parses one file with the
    scores the initializer handed its worker, returns the file's index
    with the rows, and propagates a parse failure instead of swallowing
    it. The initializer's globals are worker-process-only state, so
    each test restores them afterwards.
    """

    def setUp(self):
        self._saved_scores = data._worker_scores
        self._saved_index = data._worker_edit_index
        self.addCleanup(self._restore_globals)

    def _restore_globals(self):
        data._worker_scores = self._saved_scores
        data._worker_edit_index = self._saved_index

    def test_task_parses_one_file_with_initializer_scores(self):
        fixture = Path(__file__).parent / "fixtures" / "plain_tune.cache"
        scores = {
            ("fixture pack/plain tune", "dance-single", "beginner"): {
                "Score": "123456", "Grade": "Tier05", "PercentDP": "0.98",
                "plays": "2",
            }
        }
        data._init_pool_worker(scores)
        index, rows, blocks, damaged, no_music = data.parse_cache_file_task(3, str(fixture))
        expected_rows, expected_blocks = data.parse_cache_file(fixture, scores)
        self.assertEqual(index, 3)
        self.assertEqual(rows, expected_rows)
        self.assertEqual(blocks, expected_blocks)
        beginner = [row for row in rows if row["Difficulty"] == "Beginner"][0]
        self.assertEqual(beginner["Score"], 123456)
        self.assertEqual(beginner["Best %"], 98.0)

    def test_initializer_builds_the_edit_index(self):
        scores = {("pack/song", "dance-single", "edit", "mine"): {"plays": "1"}}
        data._init_pool_worker(scores)
        self.assertIs(data._worker_scores, scores)
        self.assertEqual(data._worker_edit_index,
                         data.edit_fallback_index(scores))

    def test_task_raises_without_initializer(self):
        data._worker_scores = None
        data._worker_edit_index = None
        fixture = Path(__file__).parent / "fixtures" / "plain_tune.cache"
        with self.assertRaises(RuntimeError):
            data.parse_cache_file_task(1, str(fixture))

    def test_task_wraps_a_parse_failure(self):
        # A malformed file raises PoolParseError, not the raw parse
        # error, so the parent can tell a bad file apart from a
        # future that failed for an infrastructure reason (Lane D
        # P1, Revision 1). The wrapped error is picklable: a worker
        # raises it and the pool carries it back to the parent.
        data._init_pool_worker({})
        with self.assertRaises(data.PoolParseError):
            data.parse_cache_file_task(1, "no\0such\0file")
        err = data.PoolParseError("x.cache")
        self.assertEqual(pickle.loads(pickle.dumps(err)).args, ("x.cache",))
        self.assertIn("PoolParseError", data.__all__)


SCORE_FIELDS = ("Score", "Grade", "Best %", *data.TAP_FIELDS, "Max combo")


def _row():
    row = {field: "sentinel" for field in SCORE_FIELDS}
    row["Plays"] = "sentinel"
    row["Last played"] = "sentinel"
    return row


class ApplyScoreFieldsTests(unittest.TestCase):
    """Direct _apply_score_fields tests: the guard's edge cases.

    A real 0.0 PercentDP is a score and stays 0.0; an empty or missing
    PercentDP — even with a Grade — is not, and reads blank (issue #328).
    """

    def test_real_zero_percent_stays_zero(self):
        row = _row()
        data._apply_score_fields(row, {
            "PercentDP": "0.0", "Score": "0", "Grade": "Tier02",
            "plays": "1", "last_played": "2026-01-01",
            "tap_W1": "0", "tap_W2": "0", "tap_W3": "0",
            "tap_W4": "0", "tap_W5": "0", "tap_Miss": "10",
            "MaxCombo": "0"})
        self.assertEqual(row["Best %"], 0.0)
        self.assertEqual(row["Score"], 0.0)
        self.assertEqual(
            row["Grade"], data.GRADE_NAMES.get("Tier02", "Tier02"))
        self.assertEqual(row["Plays"], 1.0)
        self.assertEqual(row["Last played"], "2026-01-01")
        self.assertEqual(row["Max combo"], 0.0)

    def test_empty_string_percentdp_reads_blank(self):
        row = _row()
        data._apply_score_fields(row, {
            "PercentDP": "", "Score": "5", "Grade": "Tier02",
            "plays": "3", "last_played": "2026-12-01",
            "tap_W1": "7", "MaxCombo": "9"})
        for field in SCORE_FIELDS:
            self.assertEqual(row[field], "", field)
        self.assertEqual(row["Plays"], 3.0)
        self.assertEqual(row["Last played"], "2026-12-01")

    def test_grade_without_percentdp_reads_blank(self):
        row = _row()
        data._apply_score_fields(row, {
            "Grade": "Tier02", "Score": "123", "plays": "2",
            "last_played": "2026-11-30"})
        for field in SCORE_FIELDS:
            self.assertEqual(row[field], "", field)
        self.assertEqual(row["Plays"], 2.0)
        self.assertEqual(row["Last played"], "2026-11-30")

    def test_plays_only_entry_reads_blank_but_keeps_play_data(self):
        row = _row()
        data._apply_score_fields(row, {"plays": "3",
                                       "last_played": "2026-12-01"})
        for field in SCORE_FIELDS:
            self.assertEqual(row[field], "", field)
        self.assertEqual(row["Plays"], 3.0)
        self.assertEqual(row["Last played"], "2026-12-01")
