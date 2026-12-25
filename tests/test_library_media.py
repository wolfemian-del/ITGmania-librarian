"""Tests for the song-media helpers (Proposal 0011, stage 2)."""

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from itgmania_library import library_media as media

SONG_DIR = "Pack/Song"


def _row(**overrides):
    row = {
        "Course path": SONG_DIR,
        "Type": "dance-single",
        "Difficulty": "Beginner",
        "Music": "song.ogg",
        "SongMusic": "song.ogg",
        "Banner": "banner.png",
        "Background": "bg.png",
        "Jacket": "jacket.png",
        "CDTitle": "cdtitle.png",
        "SampleStart": 64.58,
        "SampleLength": 15.0,
        "Time": 93.988,
    }
    row.update(overrides)
    return row


class SongRootsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.user_data = self.base / "userdata"
        self.cache_dir = self.user_data / "Cache" / "Songs"
        self.cache_dir.mkdir(parents=True)
        self.save_dir = self.user_data / "Save"
        self.save_dir.mkdir(parents=True)

    def _write_prefs(self, text, encoding="utf-8"):
        (self.save_dir / "Preferences.ini").write_text(
            "[Options]\n" + text, encoding=encoding)

    def test_roots_from_preferences_ini(self):
        extra1 = self.base / "extra1"
        extra2 = self.base / "extra2"
        readonly = self.base / "readonly"
        folders1 = self.base / "folders1"
        folders2 = self.base / "folders2"
        self._write_prefs(
            "AdditionalSongFoldersWritable="
            f"{extra1},{extra2}\n"
            f"AdditionalSongFoldersReadOnly={readonly}\n"
            f"AdditionalFoldersWritable={folders1}\n"
            f"AdditionalFoldersReadOnly={folders2}\n"
        )
        # Within one list the later entries outrank the earlier ones.
        self.assertEqual(media.song_roots(self.cache_dir), [
            extra2, extra1, readonly,
            folders1 / "Songs", folders2 / "Songs",
            self.user_data / "Songs",
        ])

    def test_deprecated_song_folders_win_when_nonempty(self):
        deprecated = self.base / "deprecated"
        writable = self.base / "writable"
        self._write_prefs(
            f"AdditionalSongFolders={deprecated}\n"
            f"AdditionalSongFoldersWritable={writable}\n"
        )
        roots = media.song_roots(self.cache_dir)
        self.assertEqual(roots[0], deprecated)
        self.assertNotIn(writable, roots)

    def test_empty_deprecated_falls_back_to_writable(self):
        writable = self.base / "writable"
        self._write_prefs(
            "AdditionalSongFolders=\n"
            f"AdditionalSongFoldersWritable={writable}\n"
        )
        self.assertEqual(media.song_roots(self.cache_dir)[0], writable)

    def test_deprecated_additional_folders_win_when_nonempty(self):
        deprecated = self.base / "deprecated"
        writable = self.base / "writable"
        self._write_prefs(
            f"AdditionalFolders={deprecated}\n"
            f"AdditionalFoldersWritable={writable}\n"
        )
        roots = media.song_roots(self.cache_dir)
        self.assertEqual(roots[0], deprecated / "Songs")
        self.assertNotIn(writable / "Songs", roots)

    def test_missing_preferences_ini(self):
        self.assertEqual(media.song_roots(self.cache_dir),
                         [self.user_data / "Songs"])

    def test_non_utf8_preferences_ini(self):
        (self.save_dir / "Preferences.ini").write_bytes(b"\xff\xfe\x00bad")
        self.assertEqual(media.song_roots(self.cache_dir),
                         [self.user_data / "Songs"])

    def test_bom_preferences_ini(self):
        extra = self.base / "extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={extra}\n",
            encoding="utf-8-sig",
        )
        self.assertEqual(media.song_roots(self.cache_dir),
                         [extra, self.user_data / "Songs"])

    def test_roots_dedupe(self):
        extra = self.base / "extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={extra}\n"
            f"AdditionalSongFoldersReadOnly={extra}\n"
        )
        self.assertEqual(media.song_roots(self.cache_dir),
                         [extra, self.user_data / "Songs"])

    def test_none_cache_dir(self):
        self.assertEqual(media.song_roots(None), [])


class IniExactnessTests(unittest.TestCase):
    """Issue #400: Preferences.ini read exactly as the game reads it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.user_data = self.base / "userdata"
        self.cache_dir = self.user_data / "Cache" / "Songs"
        self.cache_dir.mkdir(parents=True)
        self.save_dir = self.user_data / "Save"
        self.save_dir.mkdir(parents=True)
        self.install = self.base / "install"
        (self.install / "Data").mkdir(parents=True)

    def _write_raw_prefs(self, text):
        (self.save_dir / "Preferences.ini").write_text(text)

    def test_trailing_backslash_glues_the_next_line(self):
        # A drive root ends in a backslash, which the engine reads
        # as a line continuation: the next key never exists.
        self._write_raw_prefs(
            "[Options]\n"
            "AdditionalSongFoldersWritable=D:\\\n"
            "AdditionalSongFoldersReadOnly=E:\\C\n")
        self.assertEqual(media.song_roots(self.cache_dir), [
            Path("D:AdditionalSongFoldersReadOnly=E:\\C"),
            self.user_data / "Songs",
        ])

    def test_continuation_open_at_eof_discards_the_line(self):
        self._write_raw_prefs(
            "[Options]\n"
            "AdditionalSongFoldersWritable=D:\\\n")
        self.assertEqual(media.song_roots(self.cache_dir),
                         [self.user_data / "Songs"])

    def test_values_and_list_entries_are_not_trimmed(self):
        extra1 = self.base / "extra1"
        extra2 = self.base / "extra2"
        self._write_raw_prefs(
            "[Options]\n"
            f"AdditionalSongFoldersWritable= {extra1}, {extra2} \n")
        self.assertEqual(media.song_roots(self.cache_dir), [
            Path(f" {extra2} "), Path(f" {extra1}"),
            self.user_data / "Songs",
        ])

    def test_only_the_options_section_counts(self):
        before = self.base / "before"
        game = self.base / "game"
        options = self.base / "options"
        other = self.base / "other"
        again = self.base / "again"
        self._write_raw_prefs(
            f"AdditionalSongFoldersWritable={before}\n"
            "[Game-dance]\n"
            f"AdditionalSongFoldersWritable={game}\n"
            "[Options]\n"
            f"AdditionalSongFoldersWritable={options}\n"
            "[Other]\n"
            f"AdditionalSongFoldersWritable={other}\n"
            "[Options]\n"
            f"AdditionalSongFoldersReadOnly={again}\n")
        self.assertEqual(media.song_roots(self.cache_dir), [
            options, again, self.user_data / "Songs"])

    def test_section_header_must_match_exactly(self):
        extra = self.base / "extra"
        for header in ("[Options] ", " [Options]", "[ Options ]"):
            with self.subTest(header=header):
                self._write_raw_prefs(
                    f"{header}\n"
                    f"AdditionalSongFoldersWritable={extra}\n")
                self.assertEqual(media.song_roots(self.cache_dir),
                                 [self.user_data / "Songs"])

    def test_key_is_trimmed_and_comments_need_first_column(self):
        extra = self.base / "extra"
        commented = self.base / "commented"
        self._write_raw_prefs(
            "[Options]\n"
            f";AdditionalSongFoldersWritable={commented}\n"
            f"//AdditionalSongFoldersWritable={commented}\n"
            f"--AdditionalSongFoldersWritable={commented}\n"
            f" \tAdditionalSongFoldersWritable\t={extra}\n")
        self.assertEqual(media.song_roots(self.cache_dir),
                         [extra, self.user_data / "Songs"])

    def test_nonempty_deprecated_value_wins_even_without_entries(self):
        writable = self.base / "writable"
        self._write_raw_prefs(
            "[Options]\n"
            "AdditionalSongFolders=,\n"
            f"AdditionalSongFoldersWritable={writable}\n")
        self.assertEqual(media.song_roots(self.cache_dir),
                         [self.user_data / "Songs"])
        self._write_raw_prefs(
            "[Options]\n"
            "AdditionalSongFolders= \n"
            f"AdditionalSongFoldersWritable={writable}\n")
        self.assertEqual(media.song_roots(self.cache_dir),
                         [Path(" "), self.user_data / "Songs"])

    def test_static_ini_uses_the_same_exact_rules(self):
        prefs_extra = self.base / "prefs-extra"
        self._write_raw_prefs(
            "[Options]\n"
            f"AdditionalSongFoldersWritable={prefs_extra}\n")
        (self.install / "Data" / "Static.ini").write_text(
            "[Options]\n"
            "AdditionalSongFoldersWritable=D:\\\n"
            "AdditionalSongFoldersReadOnly=E:\\C\n")
        self.assertEqual(
            media.song_roots(self.cache_dir, install_root=self.install),
            [Path("D:AdditionalSongFoldersReadOnly=E:\\C"),
             self.user_data / "Songs"])


class RootMountDirsTests(unittest.TestCase):
    """The virtual-root mount dirs (issue #334, Revision 2)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.user_data = self.base / "userdata"
        self.cache_dir = self.user_data / "Cache" / "Songs"
        self.cache_dir.mkdir(parents=True)
        self.save_dir = self.user_data / "Save"
        self.save_dir.mkdir(parents=True)

    def _write_prefs(self, text, encoding="utf-8"):
        (self.save_dir / "Preferences.ini").write_text(
            "[Options]\n" + text, encoding=encoding)

    def test_mount_dirs_from_preferences_ini(self):
        extra1 = self.base / "extra1"
        extra2 = self.base / "extra2"
        readonly = self.base / "readonly"
        folders1 = self.base / "folders1"
        folders2 = self.base / "folders2"
        install = self.base / "install"
        self._write_prefs(
            "AdditionalSongFoldersWritable="
            f"{extra1},{extra2}\n"
            f"AdditionalSongFoldersReadOnly={readonly}\n"
            f"AdditionalFoldersWritable={folders1}\n"
            f"AdditionalFoldersReadOnly={folders2}\n"
        )
        # Only the AdditionalFolders entries and the install root
        # are mounted at `/` — the song folders and the user-data
        # folder contribute nothing.
        self.assertEqual(
            media.root_mount_dirs(self.cache_dir, install_root=install),
            [folders1, folders2, install])

    def test_song_folders_and_user_data_contribute_nothing(self):
        extra = self.base / "extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={extra}\n"
        )
        self.assertEqual(media.root_mount_dirs(self.cache_dir), [])

    def test_install_root_is_last(self):
        folders = self.base / "folders"
        install = self.base / "install"
        self._write_prefs(
            f"AdditionalFoldersWritable={folders}\n"
        )
        self.assertEqual(
            media.root_mount_dirs(self.cache_dir, install_root=install),
            [folders, install])

    def test_deprecated_additional_folders_win_when_nonempty(self):
        deprecated = self.base / "deprecated"
        writable = self.base / "writable"
        self._write_prefs(
            f"AdditionalFolders={deprecated}\n"
            f"AdditionalFoldersWritable={writable}\n"
        )
        mounts = media.root_mount_dirs(self.cache_dir)
        self.assertEqual(mounts, [deprecated])
        self.assertNotIn(writable, mounts)

    def test_none_cache_dir(self):
        self.assertEqual(media.root_mount_dirs(None), [])


class PackagesDirsTests(unittest.TestCase):
    """The Packages folders (Proposal 0033, issue #343)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.user_data = self.base / "userdata"
        self.cache_dir = self.user_data / "Cache" / "Songs"
        self.cache_dir.mkdir(parents=True)
        self.save_dir = self.user_data / "Save"
        self.save_dir.mkdir(parents=True)
        self.install = self.base / "install"

    def _write_prefs(self, text):
        (self.save_dir / "Preferences.ini").write_text("[Options]\n" + text)

    def test_order_additional_user_data_install(self):
        folders1 = self.base / "folders1"
        folders2 = self.base / "folders2"
        readonly = self.base / "readonly"
        self._write_prefs(
            f"AdditionalFoldersWritable={folders1},{folders2}\n"
            f"AdditionalFoldersReadOnly={readonly}\n")
        self.assertEqual(
            media.packages_dirs(self.cache_dir,
                                install_root=self.install),
            [folders2 / "Packages", folders1 / "Packages",
             readonly / "Packages", self.user_data / "Packages",
             self.install / "Packages"])

    def test_the_two_fixtures_root_mount_dirs_cannot_distinguish(self):
        # AdditionalFolders [other] and [inst, other] both give
        # root_mount_dirs [other, inst], but packages_dirs differ:
        # the user-data folder slots between AdditionalFolders and
        # install only in the first.
        other = self.base / "other"
        self._write_prefs(f"AdditionalFoldersWritable={other}\n")
        self.assertEqual(
            media.packages_dirs(self.cache_dir,
                                install_root=self.install),
            [other / "Packages", self.user_data / "Packages",
             self.install / "Packages"])
        self._write_prefs(
            f"AdditionalFoldersWritable={self.install},{other}\n")
        self.assertEqual(
            media.packages_dirs(self.cache_dir,
                                install_root=self.install),
            [other / "Packages", self.install / "Packages",
             self.user_data / "Packages"])

    def test_portable_install_lists_packages_once(self):
        self.assertEqual(
            media.packages_dirs(self.cache_dir,
                                install_root=self.user_data),
            [self.user_data / "Packages"])

    def test_missing_preferences_and_none_cache_dir(self):
        self.assertEqual(
            media.packages_dirs(self.cache_dir,
                                install_root=self.install),
            [self.user_data / "Packages",
             self.install / "Packages"])
        self.assertEqual(media.packages_dirs(None), [])

    def test_static_ini_override_is_honored(self):
        prefs_extra = self.base / "prefs-extra"
        static_extra = self.base / "static-extra"
        self._write_prefs(
            f"AdditionalFoldersWritable={prefs_extra}\n")
        (self.install / "Data").mkdir(parents=True)
        (self.install / "Data" / "Static.ini").write_text(
            "[Options]\n"
            f"AdditionalFoldersWritable={static_extra}\n")
        dirs = media.packages_dirs(self.cache_dir,
                                   install_root=self.install)
        self.assertEqual(dirs[0], static_extra / "Packages")
        self.assertNotIn(prefs_extra / "Packages", dirs)

class FindInstallSongsDirTests(unittest.TestCase):
    """The install Songs folder discovery (Proposal 0025, D6).

    Order: the saved setting first, then the Windows registry, then
    the .smzip association, then common install paths. Every candidate
    is accepted only if its Songs folder exists on disk. The registry
    and .smzip steps are Windows-only and return None here; the
    orchestration is pinned by patching them.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        # A real install on the machine answers through the registry
        # and the .smzip association (issue #319): pin winreg off so
        # both sources return None here, as they do where winreg is
        # absent. The tests that exercise the registry patch winreg
        # and _registry_value themselves, which overrides this.
        patcher = mock.patch.object(media, "winreg", None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _install(self, name):
        root = self.base / name
        (root / "Songs").mkdir(parents=True)
        return root

    def test_saved_setting_wins_when_its_songs_folder_exists(self):
        root = self._install("install")
        self.assertEqual(
            media.find_install_songs_dir(str(root / "Songs")),
            (root / "Songs", None))

    def test_saved_setting_ignored_when_it_does_not_exist(self):
        self.assertEqual(
            media.find_install_songs_dir(str(self.base / "nope" / "Songs"),
                                         common_roots=[]),
            (None, None))

    def test_saved_setting_ignored_when_it_is_a_file(self):
        songs_file = self.base / "Songs"
        songs_file.write_text("not a dir")
        self.assertEqual(
            media.find_install_songs_dir(str(songs_file), common_roots=[]),
            (None, None))

    def test_common_paths_tried_in_order(self):
        first = self._install("first")
        second = self._install("second")
        self.assertEqual(
            media.find_install_songs_dir(
                None, common_roots=[first, second]),
            (first / "Songs", first))

    def test_common_path_skipped_when_it_has_no_songs_folder(self):
        bare = self.base / "bare"
        bare.mkdir()
        with_songs = self._install("with-songs")
        self.assertEqual(
            media.find_install_songs_dir(
                None, common_roots=[bare, with_songs]),
            (with_songs / "Songs", with_songs))

    def test_registry_root_tried_before_common_paths(self):
        root = self._install("registry-install")
        other = self._install("common-install")
        with mock.patch.object(
                media, "_install_root_from_registry",
                return_value=root):
            self.assertEqual(
                media.find_install_songs_dir(
                    None, common_roots=[other]),
                (root / "Songs", root))

    def test_registry_root_skipped_when_it_has_no_songs_folder(self):
        bare = self.base / "bare"
        bare.mkdir()
        other = self._install("common-install")
        with mock.patch.object(
                media, "_install_root_from_registry",
                return_value=bare):
            self.assertEqual(
                media.find_install_songs_dir(
                    None, common_roots=[other]),
                (other / "Songs", other))

    def test_stale_hklm_key_does_not_shadow_valid_hkcu_key(self):
        stale = self.base / "stale-install"
        stale.mkdir()
        valid = self._install("valid-install")
        fake_winreg = SimpleNamespace(
            HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, HKEY_CLASSES_ROOT=3)
        values = {
            (1, media._INSTALL_REGISTRY_KEY, ""): str(stale),
            (2, media._INSTALL_REGISTRY_KEY, ""): str(valid),
        }

        def _fake_registry(hive, key_path, value_name):
            return values.get((hive, key_path, value_name))

        with mock.patch.object(media, "winreg", fake_winreg), \
                mock.patch.object(media, "_registry_value",
                                  side_effect=_fake_registry):
            self.assertEqual(
                media.find_install_songs_dir(None, common_roots=[]),
                (valid / "Songs", valid))

    def test_stale_hklm_uninstall_entry_does_not_shadow_valid_hkcu_uninstall_entry(self):
        stale = self.base / "stale-install"
        stale.mkdir()
        valid = self._install("valid-install")
        fake_winreg = SimpleNamespace(
            HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, HKEY_CLASSES_ROOT=3)
        values = {
            (1, media._UNINSTALL_REGISTRY_KEY, "DisplayIcon"):
                str(stale / "uninstall.exe"),
            (2, media._UNINSTALL_REGISTRY_KEY, "DisplayIcon"):
                str(valid / "uninstall.exe"),
        }

        def _fake_registry(hive, key_path, value_name):
            return values.get((hive, key_path, value_name))

        with mock.patch.object(media, "winreg", fake_winreg), \
                mock.patch.object(media, "_registry_value",
                                  side_effect=_fake_registry):
            self.assertEqual(
                media.find_install_songs_dir(None, common_roots=[]),
                (valid / "Songs", valid))

    def test_hklm_vendor_key_wins_over_hkcu(self):
        first = self._install("hklm-install")
        second = self._install("hkcu-install")
        fake_winreg = SimpleNamespace(
            HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, HKEY_CLASSES_ROOT=3)
        values = {
            (1, media._INSTALL_REGISTRY_KEY, ""): str(first),
            (2, media._INSTALL_REGISTRY_KEY, ""): str(second),
        }

        def _fake_registry(hive, key_path, value_name):
            return values.get((hive, key_path, value_name))

        with mock.patch.object(media, "winreg", fake_winreg), \
                mock.patch.object(media, "_registry_value",
                                  side_effect=_fake_registry):
            self.assertEqual(
                media.find_install_songs_dir(None, common_roots=[]),
                (first / "Songs", first))

    def test_uninstall_entry_found_by_display_icon_alone(self):
        valid = self._install("valid-install")
        fake_winreg = SimpleNamespace(
            HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, HKEY_CLASSES_ROOT=3)
        values = {
            (1, media._UNINSTALL_REGISTRY_KEY, "DisplayIcon"):
                str(valid / "uninstall.exe"),
        }

        def _fake_registry(hive, key_path, value_name):
            return values.get((hive, key_path, value_name))

        with mock.patch.object(media, "winreg", fake_winreg), \
                mock.patch.object(media, "_registry_value",
                                  side_effect=_fake_registry):
            self.assertEqual(
                media.find_install_songs_dir(None, common_roots=[]),
                (valid / "Songs", valid))

    def test_uninstall_entry_found_by_uninstall_string_alone(self):
        valid = self._install("valid-install")
        fake_winreg = SimpleNamespace(
            HKEY_LOCAL_MACHINE=1, HKEY_CURRENT_USER=2, HKEY_CLASSES_ROOT=3)
        values = {
            (1, media._UNINSTALL_REGISTRY_KEY, "UninstallString"):
                str(valid / "uninstall.exe"),
        }

        def _fake_registry(hive, key_path, value_name):
            return values.get((hive, key_path, value_name))

        with mock.patch.object(media, "winreg", fake_winreg), \
                mock.patch.object(media, "_registry_value",
                                  side_effect=_fake_registry):
            self.assertEqual(
                media.find_install_songs_dir(None, common_roots=[]),
                (valid / "Songs", valid))

    def test_saved_setting_exe_path_gives_its_songs_folder(self):
        root = self._install("install")
        exe = root / "Program" / "ITGmania.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("fake exe")
        self.assertEqual(
            media.find_install_songs_dir(str(exe), common_roots=[]),
            (root / "Songs", root))

    def test_saved_setting_exe_at_the_install_root_gives_its_songs_folder(self):
        # Proposal 0026, D3: an exe at the install root, not under
        # Program/, still pairs its Songs folder with the root.
        root = self._install("install")
        exe = root / "ITGmania.exe"
        exe.write_text("fake exe")
        self.assertEqual(
            media.find_install_songs_dir(str(exe), common_roots=[]),
            (root / "Songs", root))

    def test_saved_setting_exe_without_a_songs_folder_falls_through(self):
        root = self.base / "bare-install"
        exe = root / "Program" / "ITGmania.exe"
        exe.parent.mkdir(parents=True)
        exe.write_text("fake exe")
        self.assertEqual(
            media.find_install_songs_dir(str(exe), common_roots=[]),
            (None, None))

    def test_exe_under_inaccessible_parent_returns_none(self):
        # Pre-3.14 is_dir() raises PermissionError on an
        # inaccessible parent; that is not a usable install,
        # not a crash (Claude, Revision 2/3).
        exe = self.base / "locked" / "Program" / "ITGmania.exe"
        with mock.patch.object(
                Path, "is_dir", side_effect=PermissionError):
            self.assertIsNone(
                media.install_songs_dir_for_exe(str(exe)))

    def test_saved_setting_non_exe_file_does_not_derive_a_songs_folder(self):
        songs = self.base / "Songs"
        songs.mkdir()
        other = self.base / "notes.txt"
        other.write_text("not an exe")
        self.assertEqual(
            media.find_install_songs_dir(str(other), common_roots=[]),
            (None, None))

    def test_smzip_root_tried_after_registry(self):
        root = self._install("smzip-install")
        with mock.patch.object(
                media, "_install_root_from_registry", return_value=None), \
                mock.patch.object(
                    media, "_install_root_from_smzip", return_value=root):
            self.assertEqual(
                media.find_install_songs_dir(None, common_roots=[]),
                (root / "Songs", root))

    def test_registry_root_wins_over_smzip_root(self):
        registry_root = self._install("registry-install")
        smzip_root = self._install("smzip-install")
        with mock.patch.object(
                media, "_install_root_from_registry",
                return_value=registry_root), \
                mock.patch.object(
                    media, "_install_root_from_smzip",
                    return_value=smzip_root):
            self.assertEqual(
                media.find_install_songs_dir(None, common_roots=[]),
                (registry_root / "Songs", registry_root))

    def test_nothing_found_returns_an_empty_pair(self):
        self.assertEqual(
            media.find_install_songs_dir(None, common_roots=[]),
            (None, None))

    def test_saved_songs_folder_matching_a_common_root_yields_its_root(self):
        # Proposal 0026, D4: a saved Songs folder that a fresh
        # discovery run identifies yields that install's root.
        root = self._install("install")
        self.assertEqual(
            media.find_install_songs_dir(
                str(root / "Songs"), common_roots=[root]),
            (root / "Songs", root))

    def test_saved_songs_folder_matching_no_discovery_yields_no_root(self):
        # Proposal 0026, D4: a saved Songs folder no discovery
        # source identifies yields no root.
        root = self._install("install")
        other = self._install("other")
        self.assertEqual(
            media.find_install_songs_dir(
                str(root / "Songs"), common_roots=[other]),
            (root / "Songs", None))

    def test_saved_songs_folder_matching_the_registry_root_yields_it(self):
        # Proposal 0026, D4: the registry source is re-run for the
        # match too, not just the common paths.
        root = self._install("registry-install")
        with mock.patch.object(
                media, "_install_root_from_registry",
                return_value=root):
            self.assertEqual(
                media.find_install_songs_dir(
                    str(root / "Songs"), common_roots=[]),
                (root / "Songs", root))

    def test_saved_songs_folder_matching_the_smzip_root_yields_it(self):
        # Proposal 0026, D4: the .smzip source is re-run for the
        # match too, not just the registry.
        root = self._install("smzip-install")
        with mock.patch.object(
                media, "_install_root_from_registry",
                return_value=None), \
                mock.patch.object(
                    media, "_install_root_from_smzip",
                    return_value=root):
            self.assertEqual(
                media.find_install_songs_dir(
                    str(root / "Songs"), common_roots=[]),
                (root / "Songs", root))

    def test_saved_songs_folder_matching_a_common_root_past_a_registry_root(self):
        # Proposal 0026, D4: the match does not stop at a
        # non-matching registry root; it keeps checking the common
        # paths.
        registry_root = self._install("registry-install")
        common_root = self._install("common-install")
        with mock.patch.object(
                media, "_install_root_from_registry",
                return_value=registry_root):
            self.assertEqual(
                media.find_install_songs_dir(
                    str(common_root / "Songs"),
                    common_roots=[common_root]),
                (common_root / "Songs", common_root))

    def test_saved_songs_folder_with_a_trailing_slash_still_matches(self):
        # Proposal 0026, D4: Path strips the trailing slash before
        # the comparison, so a saved path spelled with one still
        # matches its install.
        root = self._install("install")
        saved = str(root / "Songs") + "/"
        self.assertEqual(
            media.find_install_songs_dir(saved, common_roots=[root]),
            (root / "Songs", root))

    @unittest.skipIf(os.name != "nt",
                     "normcase lower-cases only on Windows")
    def test_saved_songs_folder_match_is_case_insensitive(self):
        # Proposal 0026, D4: the match compares after
        # os.path.normcase, so a saved path spelled with different
        # case still matches its install.
        root = self._install("install")
        saved = str(root / "Songs").swapcase()
        self.assertEqual(
            media.find_install_songs_dir(saved, common_roots=[root]),
            (root / "Songs", root))

    @unittest.skipIf(os.name == "nt", "the registry step is Windows-only")
    def test_registry_step_is_skipped_off_windows(self):
        self.assertIsNone(media._install_root_from_registry())
        self.assertIsNone(media._install_root_from_smzip())
        self.assertEqual(media._common_install_roots(), [])


class _FakeRegistryKey:
    """A fake winreg key handle: the values OpenKey returned."""

    def __init__(self, values):
        self.values = values


class _FakeWinregViews:
    """A fake winreg whose keys live in one registry view only.

    OpenKey dispatches on the view flags in the access mask, the way
    the real registry does: a key written by the 32-bit installer is
    visible only with KEY_WOW64_32KEY, not with KEY_WOW64_64KEY.
    """

    HKEY_LOCAL_MACHINE = 1
    HKEY_CURRENT_USER = 2
    HKEY_CLASSES_ROOT = 3
    KEY_READ = 0x20019
    KEY_WOW64_64KEY = 0x0100
    KEY_WOW64_32KEY = 0x0200

    def __init__(self, values):
        # values: {(key_path, view): {value_name: value}}
        self._values = values

    def OpenKey(self, hive, key_path, reserved=0, access=0):
        view = access & (self.KEY_WOW64_64KEY | self.KEY_WOW64_32KEY)
        entry = self._values.get((key_path, view))
        if entry is None:
            raise OSError("no such key")
        return _FakeRegistryKey(entry)

    def QueryValueEx(self, key, value_name):
        if value_name not in key.values:
            raise OSError("no such value")
        return key.values[value_name], 1

    def CloseKey(self, key):
        return None


class RegistryValueTests(unittest.TestCase):
    """_registry_value tries both registry views (PR #296, Rev 2).

    The installer is a 32-bit NSIS build with no SetRegView, so on a
    clean machine the vendor key lands only in WOW6432Node; a reader
    that checks only the 64-bit view misses it.
    """

    def test_value_only_in_32bit_view_is_found(self):
        fake = _FakeWinregViews({
            (media._INSTALL_REGISTRY_KEY,
             _FakeWinregViews.KEY_WOW64_32KEY):
                {"": r"C:\Games\ITGmania"},
        })
        with mock.patch.object(media, "winreg", fake):
            self.assertEqual(
                media._registry_value(
                    _FakeWinregViews.HKEY_LOCAL_MACHINE,
                    media._INSTALL_REGISTRY_KEY, ""),
                r"C:\Games\ITGmania")

    def test_64bit_view_wins_when_both_have_a_value(self):
        fake = _FakeWinregViews({
            (media._INSTALL_REGISTRY_KEY,
             _FakeWinregViews.KEY_WOW64_64KEY):
                {"": r"C:\Games\ITGmania64"},
            (media._INSTALL_REGISTRY_KEY,
             _FakeWinregViews.KEY_WOW64_32KEY):
                {"": r"C:\Games\ITGmania32"},
        })
        with mock.patch.object(media, "winreg", fake):
            self.assertEqual(
                media._registry_value(
                    _FakeWinregViews.HKEY_LOCAL_MACHINE,
                    media._INSTALL_REGISTRY_KEY, ""),
                r"C:\Games\ITGmania64")

    def test_missing_key_returns_none(self):
        with mock.patch.object(media, "winreg", _FakeWinregViews({})):
            self.assertIsNone(
                media._registry_value(
                    _FakeWinregViews.HKEY_LOCAL_MACHINE,
                    media._INSTALL_REGISTRY_KEY, ""))


class InstallSongsDirForExeTests(unittest.TestCase):
    """install_songs_dir_for_exe (Proposal 0025, D6)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def test_exe_under_program_gives_sibling_songs(self):
        root = self.base / "install"
        (root / "Songs").mkdir(parents=True)
        exe = root / "Program" / "ITGmania.exe"
        exe.parent.mkdir(parents=True)
        self.assertEqual(
            media.install_songs_dir_for_exe(str(exe)), root / "Songs")

    def test_exe_under_lowercase_program_gives_sibling_songs(self):
        # Windows folder names are case-insensitive, so a lowercase
        # "program" folder is the same install layout (Greptile P2
        # on PR #296, re-run).
        root = self.base / "install"
        (root / "Songs").mkdir(parents=True)
        exe = root / "program" / "ITGmania.exe"
        exe.parent.mkdir(parents=True)
        self.assertEqual(
            media.install_songs_dir_for_exe(str(exe)), root / "Songs")

    def test_exe_without_a_songs_folder_returns_none(self):
        root = self.base / "bare-install"
        exe = root / "Program" / "ITGmania.exe"
        exe.parent.mkdir(parents=True)
        self.assertIsNone(media.install_songs_dir_for_exe(str(exe)))

    def test_unparseable_exe_returns_none(self):
        self.assertIsNone(media.install_songs_dir_for_exe(""))
        self.assertIsNone(media.install_songs_dir_for_exe(None))


class ExePathTests(unittest.TestCase):
    """The exe-path parsing behind the registry discovery (D6)."""

    def test_quoted_exe_with_arguments(self):
        self.assertEqual(
            media._install_root_from_exe_path(
                r'"C:\Games\ITGmania\Program\ITGmania.exe" "%1"'),
            Path("C:/Games/ITGmania"))

    def test_display_icon_with_icon_index(self):
        self.assertEqual(
            media._install_root_from_exe_path(
                r"C:\Games\ITGmania\Program\ITGmania.exe,0"),
            Path("C:/Games/ITGmania"))

    def test_uninstaller_at_the_install_root(self):
        self.assertEqual(
            media._install_root_from_exe_path(
                r"C:\Games\ITGmania\uninstall.exe"),
            Path("C:/Games/ITGmania"))

    def test_empty_and_non_string(self):
        self.assertIsNone(media._install_root_from_exe_path(""))
        self.assertIsNone(media._install_root_from_exe_path(None))
        self.assertIsNone(media._install_root_from_exe_path(42))


class StaticIniTests(unittest.TestCase):
    """The Data/Static.ini override (Proposal 0025, D7).

    Static.ini is read only from the install folder, only from its
    [Options] section, and it overrides Preferences.ini.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.user_data = self.base / "userdata"
        self.cache_dir = self.user_data / "Cache" / "Songs"
        self.cache_dir.mkdir(parents=True)
        self.save_dir = self.user_data / "Save"
        self.save_dir.mkdir(parents=True)
        self.install = self.base / "install"
        (self.install / "Data").mkdir(parents=True)

    def _write_prefs(self, text):
        (self.save_dir / "Preferences.ini").write_text("[Options]\n" + text)

    def _write_static(self, text, where=None):
        (where or self.install / "Data" / "Static.ini").write_text(text)

    def test_static_ini_overrides_preferences_ini(self):
        prefs_extra = self.base / "prefs-extra"
        static_extra = self.base / "static-extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={prefs_extra}\n")
        self._write_static(
            "[Options]\n"
            f"AdditionalSongFoldersWritable={static_extra}\n")
        roots = media.song_roots(self.cache_dir,
                                 install_root=self.install)
        self.assertEqual(roots[0], static_extra)
        self.assertNotIn(prefs_extra, roots)

    def test_static_ini_overrides_preferences_ini_for_root_mount_dirs(self):
        # Revision 3 (ChatGPT-6): the Static.ini override applies
        # to the mount dirs too, not only to the song roots.
        prefs_extra = self.base / "prefs-extra"
        static_extra = self.base / "static-extra"
        self._write_prefs(
            f"AdditionalFoldersWritable={prefs_extra}\n")
        self._write_static(
            "[Options]\n"
            f"AdditionalFoldersWritable={static_extra}\n")
        mounts = media.root_mount_dirs(self.cache_dir,
                                       install_root=self.install)
        self.assertEqual(mounts[0], static_extra)
        self.assertNotIn(prefs_extra, mounts)
        self.assertEqual(mounts[-1], self.install)

    def test_static_ini_only_reads_the_options_section(self):
        prefs_extra = self.base / "prefs-extra"
        static_extra = self.base / "static-extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={prefs_extra}\n")
        self._write_static(
            "[Other]\n"
            f"AdditionalSongFoldersWritable={static_extra}\n")
        roots = media.song_roots(self.cache_dir,
                                 install_root=self.install)
        self.assertEqual(roots[0], prefs_extra)
        self.assertNotIn(static_extra, roots)

    def test_static_ini_section_name_is_not_trimmed(self):
        # The engine reads the section name untrimmed (IniFile.cpp),
        # so "[ Options ]" is a different section from "[Options]".
        prefs_extra = self.base / "prefs-extra"
        static_extra = self.base / "static-extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={prefs_extra}\n")
        self._write_static(
            "[ Options ]\n"
            f"AdditionalSongFoldersWritable={static_extra}\n")
        roots = media.song_roots(self.cache_dir,
                                 install_root=self.install)
        self.assertEqual(roots[0], prefs_extra)
        self.assertNotIn(static_extra, roots)

    def test_static_ini_under_user_data_is_not_read(self):
        prefs_extra = self.base / "prefs-extra"
        static_extra = self.base / "static-extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={prefs_extra}\n")
        # Static.ini in the user-data folder, not the install folder.
        (self.user_data / "Data").mkdir(parents=True)
        self._write_static(
            "[Options]\n"
            f"AdditionalSongFoldersWritable={static_extra}\n",
            where=self.user_data / "Data" / "Static.ini")
        roots = media.song_roots(self.cache_dir,
                                 install_root=self.install)
        self.assertEqual(roots[0], prefs_extra)
        self.assertNotIn(static_extra, roots)

    def test_missing_static_ini_means_no_override(self):
        prefs_extra = self.base / "prefs-extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={prefs_extra}\n")
        roots = media.song_roots(self.cache_dir,
                                 install_root=self.install)
        self.assertEqual(roots[0], prefs_extra)

    def test_install_songs_root_is_appended_last(self):
        self.assertEqual(
            media.song_roots(
                self.cache_dir, install_root=self.install,
                install_songs_dir=self.install / "Songs")[-1],
            self.install / "Songs")

    def test_install_songs_root_dedupes_with_user_data_songs(self):
        # Portable mode: the install root IS the user-data root, so
        # <install>/Songs is <user-data>/Songs and appears once.
        self.assertEqual(
            media.song_roots(
                self.cache_dir, install_root=self.user_data,
                install_songs_dir=self.user_data / "Songs"),
            [self.user_data / "Songs"])

    def test_bare_songs_folder_parent_static_ini_is_not_read(self):
        # Proposal 0026, issue #305: a bare Songs folder (picked
        # directly, not under an install root) must not read
        # Static.ini from its parent — while the bare folder itself
        # is still appended last.
        bare = self.base / "bare"
        (bare / "Songs").mkdir(parents=True)
        prefs_extra = self.base / "prefs-extra"
        static_extra = self.base / "static-extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={prefs_extra}\n")
        (bare / "Data").mkdir(parents=True)
        self._write_static(
            "[Options]\n"
            f"AdditionalSongFoldersWritable={static_extra}\n",
            where=bare / "Data" / "Static.ini")
        roots = media.song_roots(
            self.cache_dir, install_root=None,
            install_songs_dir=bare / "Songs")
        self.assertEqual(roots[0], prefs_extra)
        self.assertNotIn(static_extra, roots)
        self.assertEqual(roots[-1], bare / "Songs")

    def test_install_root_none_leaves_roots_unchanged(self):
        prefs_extra = self.base / "prefs-extra"
        self._write_prefs(
            f"AdditionalSongFoldersWritable={prefs_extra}\n")
        self.assertEqual(
            media.song_roots(self.cache_dir, None),
            media.song_roots(self.cache_dir))


class ResolveMediaFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root1 = self.base / "root1"
        self.root2 = self.base / "root2"
        self.song1 = self.root1 / SONG_DIR
        self.song2 = self.root2 / SONG_DIR
        self.song1.mkdir(parents=True)
        self.song2.mkdir(parents=True)
        self.roots = [self.root1, self.root2]

    def _write(self, folder, name):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def test_file_in_one_root(self):
        wanted = self._write(self.song2, "banner.png")
        self.assertEqual(
            media.resolve_media_file(SONG_DIR, "banner.png", self.roots,
                                     "image"),
            wanted)

    def test_first_root_wins(self):
        # song_roots already reverses each list, so the first root is
        # the winning mount.
        self._write(self.song2, "banner.png")
        wanted = self._write(self.song1, "banner.png")
        self.assertEqual(
            media.resolve_media_file(SONG_DIR, "banner.png", self.roots,
                                     "image"),
            wanted)

    def test_missing_file(self):
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "banner.png", self.roots,
                                     "image"))

    def test_bare_filename(self):
        wanted = self._write(self.song1, "banner.png")
        self.assertEqual(
            media.resolve_media_file(SONG_DIR, "banner.png", self.roots,
                                     "image"),
            wanted)

    def test_subdirectory(self):
        wanted = self._write(self.song1, "images/banner.png")
        self.assertEqual(
            media.resolve_media_file(SONG_DIR, "images/banner.png",
                                     self.roots, "image"),
            wanted)

    def test_dotdot_inside_pack(self):
        wanted = self._write(self.root1 / "Pack", "sibling.png")
        self.assertEqual(
            media.resolve_media_file(SONG_DIR, "../sibling.png", self.roots,
                                     "image"),
            wanted)

    def test_absolute_value(self):
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "/etc/banner.png", self.roots,
                                     "image"))

    def test_drive_letter_value(self):
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "C:\\Games\\banner.png",
                                     self.roots, "image"))
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "C:/Games/banner.png",
                                     self.roots, "image"))

    def test_vfs_top_relative_value(self):
        # The file exists under the song folder itself, so only the
        # prefix check makes this "not found": without it the value
        # would resolve as a subfolder of the song folder.
        self._write(self.song1 / "Songs" / SONG_DIR, "banner.png")
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "Songs/Pack/Song/banner.png",
                                     self.roots, "image"))

    def test_escaping_dotdot(self):
        # The file exists outside the pack folder, but the form refuses
        # to leave it.
        self._write(self.root1, "escape.png")
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "../../escape.png",
                                     self.roots, "image"))
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "../../../etc/passwd",
                                     self.roots, "image"))

    def test_extension_outside_allowlist(self):
        self._write(self.song1, "banner.mp4")
        self._write(self.song1, "music.txt")
        self._write(self.song1, "music.ogg")
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "banner.mp4", self.roots,
                                     "image"))
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "music.txt", self.roots,
                                     "audio"))
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "music.ogg", self.roots,
                                     "image"))
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "banner.png", self.roots,
                                     "audio"))

    def test_uppercase_extension(self):
        wanted = self._write(self.song1, "BANNER.PNG")
        self.assertEqual(
            media.resolve_media_file(SONG_DIR, "BANNER.PNG", self.roots,
                                     "image"),
            wanted)

    def test_non_string_filename(self):
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, 12, self.roots, "image"))
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, None, self.roots, "image"))

    def test_empty_filename(self):
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "", self.roots, "image"))

    def test_unknown_kind(self):
        with self.assertRaises(ValueError):
            media.resolve_media_file(SONG_DIR, "banner.png", self.roots,
                                     "video")

    def test_filename_with_drive_letter_component(self):
        # A "C:" component anywhere in the value drops the root on
        # Windows, so it is refused even though the file exists.
        self._write(self.song1 / "sub" / "C:", "banner.png")
        self.assertIsNone(
            media.resolve_media_file(SONG_DIR, "sub/C:/banner.png",
                                     self.roots, "image"))

    def test_song_dir_with_drive_letter(self):
        self.assertIsNone(
            media.resolve_media_file("C:/Windows", "banner.png",
                                     self.roots, "image"))

    def test_empty_song_dir(self):
        self.assertIsNone(
            media.resolve_media_file("", "banner.png", self.roots, "image"))

    def test_song_dir_with_dotdot(self):
        self.assertIsNone(
            media.resolve_media_file("../Pack/Song", "banner.png",
                                     self.roots, "image"))


class ChartsForSongTests(unittest.TestCase):
    def test_filters_by_course_path(self):
        rows = [_row(), _row(**{"Course path": "Other/Song"}),
                _row(Difficulty="Challenge")]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual([row["Difficulty"] for row in got],
                         ["Beginner", "Challenge"])

    def test_orders_by_type_then_difficulty(self):
        rows = [
            _row(Type="dance-single", Difficulty="Challenge"),
            _row(Type="dance-double", Difficulty="Hard"),
            _row(Type="dance-single", Difficulty="Beginner"),
            _row(Type="pump-single", Difficulty="Easy"),
        ]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual(
            [(row["Type"], row["Difficulty"]) for row in got],
            [("dance-single", "Beginner"), ("dance-single", "Challenge"),
             ("dance-double", "Hard"), ("pump-single", "Easy")])

    def test_routine_sorts_after_three_panel(self):
        rows = [
            _row(Type="dance-routine", Difficulty="Beginner"),
            _row(Type="dance-threepanel", Difficulty="Beginner"),
            _row(Type="dance-single", Difficulty="Beginner"),
        ]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual(
            [row["Type"] for row in got],
            ["dance-single", "dance-threepanel", "dance-routine"])

    def test_non_dance_types_sort_after_dance_alphabetically(self):
        rows = [
            _row(Type="techno-single8", Difficulty="Beginner"),
            _row(Type="dance-single", Difficulty="Beginner"),
            _row(Type="pump-double", Difficulty="Beginner"),
            _row(Type="dance-routine", Difficulty="Beginner"),
        ]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual(
            [row["Type"] for row in got],
            ["dance-single", "dance-routine", "pump-double",
             "techno-single8"])

    def test_edits_tiebreak_by_meter_then_description(self):
        rows = [
            _row(Type="dance-single", Difficulty="Edit", Meter=13.0,
                 Chart="Alpha"),
            _row(Type="dance-single", Difficulty="Edit", Meter=10.0,
                 Chart="Zulu"),
            _row(Type="dance-single", Difficulty="Edit", Meter=10.0,
                 Chart="Alpha"),
        ]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual(
            [(row["Meter"], row["Chart"]) for row in got],
            [(10.0, "Alpha"), (10.0, "Zulu"), (13.0, "Alpha")])

    def test_oversized_integer_meter_sorts_last(self):
        # PR #360 review: a damaged snapshot can hold a Meter too big
        # for float(); the sort key treats it as missing instead of
        # raising while the song page opens.
        rows = [
            _row(Type="dance-single", Difficulty="Edit", Meter=10**400,
                 Chart="Zulu"),
            _row(Type="dance-single", Difficulty="Edit", Meter=5.0,
                 Chart="Alpha"),
        ]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual([row["Meter"] for row in got], [5.0, 10**400])

    def test_non_finite_meter_sorts_last(self):
        # PR #360 review: #METER:nan; puts a NaN float in a row; the
        # guard sorts it last. Removing the guard survives without this.
        rows = [
            _row(Type="dance-single", Difficulty="Edit",
                 Meter=float("nan"), Chart="Zulu"),
            _row(Type="dance-single", Difficulty="Edit", Meter=5.0,
                 Chart="Alpha"),
        ]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual([row["Chart"] for row in got], ["Alpha", "Zulu"])

    def test_non_finite_string_meter_sorts_last(self):
        # PR #360 Revision 1 re-review: a damaged snapshot can hold
        # "nan" or "-inf" as a string Meter; the guard sorts it last
        # like a non-finite number. Removing the check puts the
        # "nan" chart first instead of last. The "abc" row pins the
        # ValueError catch: without it, float() raises out of
        # charts_for_song instead of sorting the chart last.
        rows = [
            _row(Type="dance-single", Difficulty="Edit",
                 Meter="nan", Chart="Zulu"),
            _row(Type="dance-single", Difficulty="Edit",
                 Meter="-inf", Chart="Yankee"),
            _row(Type="dance-single", Difficulty="Edit",
                 Meter="abc", Chart="Xray"),
            _row(Type="dance-single", Difficulty="Edit", Meter=5.0,
                 Chart="Alpha"),
            _row(Type="dance-single", Difficulty="Edit", Meter=3.0,
                 Chart="Bravo"),
        ]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual([row["Chart"] for row in got],
                         ["Bravo", "Alpha", "Xray", "Yankee", "Zulu"])

    def test_unknown_difficulty_sorts_last(self):
        rows = [_row(Difficulty="Impossible"), _row(Difficulty="Beginner")]
        got = media.charts_for_song(rows, SONG_DIR)
        self.assertEqual([row["Difficulty"] for row in got],
                         ["Beginner", "Impossible"])

    def test_no_charts_for_unknown_path(self):
        self.assertEqual(media.charts_for_song([_row()], "Other/Song"), [])


class BuildSongMediaTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.root1 = self.base / "root1"
        self.root2 = self.base / "root2"
        self.song1 = self.root1 / SONG_DIR
        self.song2 = self.root2 / SONG_DIR
        self.song1.mkdir(parents=True)
        self.song2.mkdir(parents=True)
        self.roots = [self.root1, self.root2]

    def _write(self, folder, name):
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def _write_full_set(self, folder):
        for name in ("banner.png", "bg.png", "jacket.png", "cdtitle.png",
                     "song.ogg"):
            self._write(folder, name)

    def test_full_record(self):
        self._write_full_set(self.song1)
        rows = [_row(), _row(Difficulty="Challenge")]
        record = media.build_song_media(SONG_DIR, self.roots, rows)
        self.assertEqual(record.banner, self.song1 / "banner.png")
        self.assertEqual(record.background, self.song1 / "bg.png")
        self.assertEqual(record.jacket, self.song1 / "jacket.png")
        self.assertEqual(record.cd_title, self.song1 / "cdtitle.png")
        self.assertEqual(record.music, self.song1 / "song.ogg")
        self.assertEqual(record.music_length, 93.988)
        self.assertEqual(record.sample_start, 64.58)
        self.assertEqual(record.sample_length, 15.0)
        self.assertEqual(record.folder, self.song1)

    def test_missing_files_and_folder(self):
        rows = [_row(**{"Course path": "Pack/Empty"})]
        record = media.build_song_media("Pack/Empty", self.roots, rows)
        self.assertIsNone(record.banner)
        self.assertIsNone(record.background)
        self.assertIsNone(record.jacket)
        self.assertIsNone(record.cd_title)
        self.assertIsNone(record.music)
        self.assertIsNone(record.folder)
        # The length and sample window are cache facts about the song's
        # music, so they survive even when the file is not on disk; only
        # a chart-level #MUSIC override suppresses them.
        self.assertEqual(record.music_length, 93.988)
        self.assertEqual(record.sample_start, 64.58)
        self.assertEqual(record.sample_length, 15.0)

    def test_song_under_no_root(self):
        self._write_full_set(self.song1)
        rows = [_row(), _row(Difficulty="Challenge")]
        record = media.build_song_media(SONG_DIR, [], rows)
        self.assertIsNone(record.banner)
        self.assertIsNone(record.background)
        self.assertIsNone(record.jacket)
        self.assertIsNone(record.cd_title)
        self.assertIsNone(record.music)
        self.assertIsNone(record.folder)
        # As in test_missing_files_and_folder: the length and sample
        # window are cache facts, not filesystem facts.
        self.assertEqual(record.music_length, 93.988)
        self.assertEqual(record.sample_start, 64.58)
        self.assertEqual(record.sample_length, 15.0)

    def test_split_pack(self):
        # Banner from one root, music from another: resolution is per
        # file, not per folder.
        self._write(self.song1, "banner.png")
        self._write(self.song2, "song.ogg")
        record = media.build_song_media(SONG_DIR, self.roots, [_row()])
        self.assertEqual(record.banner, self.song1 / "banner.png")
        self.assertEqual(record.music, self.song2 / "song.ogg")

    def test_opened_chart_with_own_music(self):
        self._write(self.song1, "alt.ogg")
        self._write_full_set(self.song1)
        rows = [_row(Music="alt.ogg"), _row(Difficulty="Challenge")]
        record = media.build_song_media(SONG_DIR, self.roots, rows)
        self.assertEqual(record.music, self.song1 / "alt.ogg")
        self.assertIsNone(record.music_length)
        self.assertIsNone(record.sample_start)
        self.assertIsNone(record.sample_length)
        # The other media still resolve from the opened row.
        self.assertEqual(record.banner, self.song1 / "banner.png")

    def test_opened_chart_is_song_music_other_chart_overrides(self):
        # Issue #193: the opened chart carries the song's music and
        # another chart overrides. The stored SongMusic says the opened
        # chart's file IS the song's, so the window is kept — the other
        # chart's override is irrelevant to this chart's preview. (The
        # old inference dropped it here, since the charts disagreed.)
        self._write(self.song1, "alt.ogg")
        self._write_full_set(self.song1)
        rows = [_row(), _row(Difficulty="Challenge", Music="alt.ogg")]
        record = media.build_song_media(SONG_DIR, self.roots, rows)
        self.assertEqual(record.music, self.song1 / "song.ogg")
        self.assertEqual(record.music_length, 93.988)
        self.assertEqual(record.sample_start, 64.58)
        self.assertEqual(record.sample_length, 15.0)

    def test_opened_chart_is_song_music_two_others_override(self):
        # As above, with two overriding charts: the window is kept.
        self._write(self.song1, "alt.ogg")
        self._write_full_set(self.song1)
        rows = [_row(), _row(Difficulty="Challenge", Music="alt.ogg"),
                _row(Difficulty="Medium", Music="alt.ogg")]
        record = media.build_song_media(SONG_DIR, self.roots, rows)
        self.assertEqual(record.music, self.song1 / "song.ogg")
        self.assertEqual(record.music_length, 93.988)
        self.assertEqual(record.sample_start, 64.58)
        self.assertEqual(record.sample_length, 15.0)

    def test_opened_chart_override_two_others_differ(self):
        # Two different overrides in one song: the window is dropped
        # rather than applied to the wrong file.
        self._write(self.song1, "alt.ogg")
        self._write(self.song1, "other.ogg")
        self._write_full_set(self.song1)
        rows = [_row(Music="alt.ogg"), _row(Difficulty="Challenge"),
                _row(Difficulty="Medium", Music="other.ogg")]
        record = media.build_song_media(SONG_DIR, self.roots, rows)
        self.assertEqual(record.music, self.song1 / "alt.ogg")
        self.assertIsNone(record.music_length)
        self.assertIsNone(record.sample_start)
        self.assertIsNone(record.sample_length)

    def test_all_charts_same_override_drops_window(self):
        # Issue #193: every chart carries the same override file, so
        # the old inference could not tell it from the song's own music
        # and kept the window. The stored SongMusic says the song's file
        # is song.ogg, not alt.ogg, so the window is dropped.
        self._write(self.song1, "alt.ogg")
        self._write_full_set(self.song1)
        rows = [_row(Music="alt.ogg"),
                _row(Difficulty="Challenge", Music="alt.ogg")]
        record = media.build_song_media(SONG_DIR, self.roots, rows)
        self.assertEqual(record.music, self.song1 / "alt.ogg")
        self.assertIsNone(record.music_length)
        self.assertIsNone(record.sample_start)
        self.assertIsNone(record.sample_length)

    def test_single_chart_with_override_drops_window(self):
        # Issue #193: a single chart with its own #MUSIC. The old code
        # kept the window (nothing to disagree with), which played the
        # song's sample window against a different track. The stored
        # SongMusic says the chart's file is not the song's, so the
        # window is dropped.
        self._write(self.song1, "alt.ogg")
        self._write_full_set(self.song1)
        record = media.build_song_media(
            SONG_DIR, self.roots, [_row(Music="alt.ogg")])
        self.assertEqual(record.music, self.song1 / "alt.ogg")
        self.assertIsNone(record.music_length)
        self.assertIsNone(record.sample_start)
        self.assertIsNone(record.sample_length)

    def test_song_dir_with_drive_letter(self):
        self._write_full_set(self.song1)
        record = media.build_song_media("C:/Windows", self.roots, [_row()])
        self.assertIsNone(record.banner)
        self.assertIsNone(record.background)
        self.assertIsNone(record.jacket)
        self.assertIsNone(record.cd_title)
        self.assertIsNone(record.music)
        self.assertIsNone(record.folder)
        # The length and sample window are cache facts, so they survive
        # even when the song dir itself is unusable.
        self.assertEqual(record.music_length, 93.988)
        self.assertEqual(record.sample_start, 64.58)

    def test_single_chart_song(self):
        self._write_full_set(self.song1)
        record = media.build_song_media(SONG_DIR, self.roots, [_row()])
        self.assertEqual(record.music, self.song1 / "song.ogg")
        self.assertEqual(record.music_length, 93.988)
        self.assertEqual(record.sample_start, 64.58)

    def test_non_string_media_values(self):
        # F1 carry-over from the stage-1 review: a hand-edited snapshot
        # can hold any type, and none of them may fail the page open.
        self._write_full_set(self.song1)
        rows = [_row(Banner=12, Music=None, Jacket=["x"],
                     SampleStart="abc", SampleLength=float("nan"))]
        record = media.build_song_media(SONG_DIR, self.roots, rows)
        self.assertIsNone(record.banner)
        self.assertIsNone(record.music)
        self.assertIsNone(record.jacket)
        self.assertIsNone(record.sample_start)
        self.assertIsNone(record.sample_length)
        self.assertEqual(record.background, self.song1 / "bg.png")

    def test_non_finite_music_length(self):
        self._write_full_set(self.song1)
        record = media.build_song_media(
            SONG_DIR, self.roots, [_row(Time=float("inf"))])
        self.assertEqual(record.music, self.song1 / "song.ogg")
        self.assertIsNone(record.music_length)

    def test_numeric_string_sample_values(self):
        self._write_full_set(self.song1)
        record = media.build_song_media(
            SONG_DIR, self.roots, [_row(SampleStart="64.58")])
        self.assertEqual(record.sample_start, 64.58)

    def test_boolean_sample_value(self):
        self._write_full_set(self.song1)
        record = media.build_song_media(
            SONG_DIR, self.roots, [_row(SampleStart=True)])
        self.assertIsNone(record.sample_start)

    def test_empty_rows(self):
        self.assertEqual(media.build_song_media(SONG_DIR, self.roots, []),
                         media.SongMedia())

    def test_folder_is_highest_priority_root(self):
        record = media.build_song_media(SONG_DIR, self.roots, [_row()])
        self.assertEqual(record.folder, self.song1)


class OpenSongFolderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "Song"
        self.folder.mkdir()

    def test_none_returns_false(self):
        self.assertFalse(media.open_song_folder(None))

    def test_missing_folder_returns_false(self):
        self.assertFalse(
            media.open_song_folder(Path(self.tmp.name) / "gone"))

    def test_file_not_folder_returns_false(self):
        path = Path(self.tmp.name) / "file.txt"
        path.write_text("x")
        self.assertFalse(media.open_song_folder(path))

    def test_no_startfile_returns_false(self):
        # os.startfile exists only on Windows; stub the module's os
        # reference with one that has no startfile at all.
        with mock.patch.object(media, "os", SimpleNamespace()):
            self.assertFalse(media.open_song_folder(self.folder))

    def test_startfile_called(self):
        with mock.patch.object(os, "startfile", create=True) as fake:
            self.assertTrue(media.open_song_folder(self.folder))
        fake.assert_called_once_with(str(self.folder))

    def test_startfile_error_returns_false(self):
        def raising(path):
            raise OSError("nope")

        with mock.patch.object(os, "startfile", raising, create=True):
            self.assertFalse(media.open_song_folder(self.folder))


class NormalizeSampleWindowTests(unittest.TestCase):
    def test_valid_window_passes_through(self):
        self.assertEqual(
            media.normalize_sample_window(64.58, 15.0, 93.988),
            (64.58, 15.0))

    def test_window_ending_exactly_at_the_end_passes_through(self):
        self.assertEqual(
            media.normalize_sample_window(78.988, 15.0, 93.988),
            (78.988, 15.0))

    def test_blank_length_plays_twelve_seconds(self):
        self.assertEqual(
            media.normalize_sample_window(10.0, None, 93.988),
            (10.0, 12.0))

    def test_zero_length_plays_twelve_seconds(self):
        self.assertEqual(
            media.normalize_sample_window(10.0, 0, 93.988),
            (10.0, 12.0))

    def test_negative_length_plays_twelve_seconds(self):
        # Stage-2 F5: a negative value is unusable, not a window.
        self.assertEqual(
            media.normalize_sample_window(10.0, -3.0, 93.988),
            (10.0, 12.0))

    def test_start_of_minus_one_starts_at_zero_for_twelve(self):
        self.assertEqual(
            media.normalize_sample_window(-1.0, 15.0, 93.988),
            (0.0, 12.0))

    def test_blank_start_starts_at_zero_for_twelve(self):
        self.assertEqual(
            media.normalize_sample_window(None, 15.0, 93.988),
            (0.0, 12.0))

    def test_overrunning_window_starts_at_zero_for_twelve(self):
        self.assertEqual(
            media.normalize_sample_window(90.0, 15.0, 93.988),
            (0.0, 12.0))

    def test_overrunning_a_short_song_plays_to_its_end(self):
        self.assertEqual(
            media.normalize_sample_window(90.0, 15.0, 8.0),
            (0.0, 8.0))

    def test_unknown_music_length_caps_nothing(self):
        self.assertEqual(
            media.normalize_sample_window(10.0, 15.0, None),
            (10.0, 15.0))

    def test_blank_window_plays_twelve_from_zero(self):
        # A chart with its own #MUSIC has no window at all.
        self.assertEqual(
            media.normalize_sample_window(None, None, None),
            (0.0, 12.0))

    def test_non_finite_and_non_numeric_values_read_as_missing(self):
        self.assertEqual(
            media.normalize_sample_window("abc", "nan", "inf"),
            (0.0, 12.0))

    def test_zero_or_negative_music_length_is_unknown(self):
        self.assertEqual(
            media.normalize_sample_window(10.0, 15.0, 0),
            (10.0, 15.0))
        self.assertEqual(
            media.normalize_sample_window(10.0, 15.0, -5.0),
            (10.0, 15.0))

    def test_huge_ints_read_as_missing(self):
        # A huge int from a hand-edited snapshot's JSON number must
        # not raise OverflowError into the Play action.
        self.assertEqual(
            media.normalize_sample_window(10 ** 10000, 15.0, 93.988),
            (0.0, 12.0))
        self.assertEqual(
            media.normalize_sample_window(64.58, 10 ** 10000, 93.988),
            (64.58, 12.0))
        self.assertEqual(
            media.normalize_sample_window(64.58, 15.0, 10 ** 10000),
            (64.58, 15.0))


class PlayerAvailableTests(unittest.TestCase):
    def test_installed_pygame_is_available(self):
        with mock.patch.object(media.importlib.util, "find_spec",
                               return_value=object()):
            self.assertTrue(media.player_available())

    def test_missing_pygame_is_not_available(self):
        with mock.patch.object(media.importlib.util, "find_spec",
                               return_value=None):
            self.assertFalse(media.player_available())

    def test_broken_lookup_reads_as_no_player(self):
        with mock.patch.object(media.importlib.util, "find_spec",
                               side_effect=ImportError("broken")):
            self.assertFalse(media.player_available())


class _FakeMusic:
    """A recording stand-in for pygame.mixer.music."""

    def __init__(self):
        self.load_calls = []
        self.play_calls = []
        self.stop_calls = 0
        self.load_error = None
        self.stop_error = None
        self.play_error = None
        self.raise_on_nonzero_start = False

    def load(self, path):
        if self.load_error is not None:
            raise self.load_error
        self.load_calls.append(path)

    def play(self, loops=0, start=0.0, fade_ms=0):
        self.play_calls.append((loops, start))
        if self.play_error is not None:
            raise self.play_error
        if self.raise_on_nonzero_start and start != 0.0:
            raise NotImplementedError("position not implemented")

    def stop(self):
        self.stop_calls += 1
        if self.stop_error is not None:
            raise self.stop_error


class _FakeMixer:
    """A recording stand-in for pygame.mixer."""

    def __init__(self):
        self.music = _FakeMusic()
        self.init_calls = 0
        self.init_error = None

    def init(self):
        self.init_calls += 1
        if self.init_error is not None:
            raise self.init_error


class SongPreviewPlayerTests(unittest.TestCase):
    def setUp(self):
        self.mixer = _FakeMixer()
        self.player = media.SongPreviewPlayer(mixer=self.mixer)
        self.path = Path("Pack") / "Song" / "song.ogg"

    def test_play_returns_the_effective_length(self):
        self.assertEqual(
            self.player.play(self.path, 64.58, 15.0, 93.988), 15.0)
        self.assertEqual(self.mixer.init_calls, 1)
        self.assertEqual(self.mixer.music.load_calls, [str(self.path)])
        self.assertEqual(self.mixer.music.play_calls, [(0, 64.58)])

    def test_second_play_does_not_init_again(self):
        self.player.play(self.path, 64.58, 15.0, 93.988)
        self.player.play(self.path, 10.0, 12.0, 93.988)
        self.assertEqual(self.mixer.init_calls, 1)
        self.assertEqual(self.mixer.music.play_calls,
                         [(0, 64.58), (0, 10.0)])

    def test_play_normalizes_the_window_first(self):
        self.assertEqual(
            self.player.play(self.path, -1.0, 15.0, 93.988), 12.0)
        self.assertEqual(self.mixer.music.play_calls, [(0, 0.0)])

    def test_init_failure_returns_none_and_retries(self):
        self.mixer.init_error = RuntimeError("no device")
        self.assertIsNone(self.player.play(self.path, 64.58, 15.0, 93.988))
        self.mixer.init_error = None
        self.assertEqual(
            self.player.play(self.path, 64.58, 15.0, 93.988), 15.0)
        self.assertEqual(self.mixer.init_calls, 2)

    def test_load_failure_returns_none(self):
        self.mixer.music.load_error = RuntimeError("unreadable")
        self.assertIsNone(self.player.play(self.path, 64.58, 15.0, 93.988))
        self.assertEqual(self.mixer.music.play_calls, [])

    def test_play_falls_back_to_the_start_when_the_mixer_cannot_seek(self):
        # A mixer that cannot set the position for the file's format
        # (WAV seeking is undocumented): the preview still plays,
        # from the start for the window length.
        self.mixer.music.raise_on_nonzero_start = True
        self.assertEqual(
            self.player.play(self.path, 64.58, 15.0, 93.988), 15.0)
        self.assertEqual(self.mixer.music.play_calls,
                         [(0, 64.58), (0, 0.0)])

    def test_play_returns_none_when_even_the_fallback_fails(self):
        self.mixer.music.play_error = RuntimeError("no device")
        self.assertIsNone(self.player.play(self.path, 64.58, 15.0, 93.988))

    def test_failed_lazy_import_returns_none(self):
        player = media.SongPreviewPlayer()
        with mock.patch.object(media, "_import_mixer",
                               side_effect=ImportError("no pygame")):
            self.assertIsNone(
                player.play(self.path, 64.58, 15.0, 93.988))

    def test_stop_stops_the_music(self):
        self.player.play(self.path, 64.58, 15.0, 93.988)
        self.player.stop()
        self.assertEqual(self.mixer.music.stop_calls, 1)

    def test_stop_before_play_is_a_no_op(self):
        self.player.stop()
        self.assertEqual(self.mixer.music.stop_calls, 0)

    def test_stop_never_raises(self):
        self.player.play(self.path, 64.58, 15.0, 93.988)
        self.mixer.music.stop_error = RuntimeError("gone")
        self.player.stop()


if __name__ == "__main__":
    unittest.main()
