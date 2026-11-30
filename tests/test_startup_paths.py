"""Tests for -c/--configFile and --data-dir handling (#934, #935)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpdb_3_legacy.ConfigInitializer import ConfigInitializer
from fpdb_3_legacy.startup_paths import (
    DATA_DIR_ENV,
    absolutize_path_args,
    apply_data_dir,
    config_dir_override,
    parse_startup_paths,
)


class TestParseStartupPaths(unittest.TestCase):
    def test_no_flags(self):
        self.assertEqual(parse_startup_paths(["-v"]), (None, None))

    def test_short_config_flag_is_resolved_to_absolute(self):
        config, data_dir = parse_startup_paths(["-c", "my.xml"])
        self.assertEqual(config, os.path.abspath("my.xml"))
        self.assertIsNone(data_dir)

    def test_long_config_flag_with_equals(self):
        config, _ = parse_startup_paths(["--configFile=/some/where/HUD_config.xml"])
        self.assertEqual(config, os.path.abspath("/some/where/HUD_config.xml"))

    def test_data_dir_space_and_equals_forms(self):
        _, data_dir = parse_startup_paths(["--data-dir", "/tmp/fpdb-test"])
        self.assertEqual(data_dir, os.path.abspath("/tmp/fpdb-test"))
        _, data_dir = parse_startup_paths(["--data-dir=/tmp/fpdb-test"])
        self.assertEqual(data_dir, os.path.abspath("/tmp/fpdb-test"))

    def test_flag_without_value_is_ignored(self):
        self.assertEqual(parse_startup_paths(["-c"]), (None, None))

    def test_abbreviations_the_option_parser_accepts(self):
        for flag in ("--data-d", "--data-di"):
            _, data_dir = parse_startup_paths([f"{flag}=/tmp/fpdb-test"])
            self.assertEqual(data_dir, os.path.abspath("/tmp/fpdb-test"), flag)
        for flag in ("--c", "--config"):
            config, _ = parse_startup_paths([flag, "my.xml"])
            self.assertEqual(config, os.path.abspath("my.xml"), flag)

    def test_ambiguous_or_unrelated_long_options_are_ignored(self):
        self.assertEqual(parse_startup_paths(["--data", "x", "--databaseName", "y"]), (None, None))

    def test_attached_short_config_value(self):
        config, _ = parse_startup_paths(["-cmy.xml"])
        self.assertEqual(config, os.path.abspath("my.xml"))

    def test_absolutize_path_args_resolves_from_the_given_base(self):
        """The console launcher changes cwd, so relative paths are anchored first (#935)."""
        base = os.path.abspath("/tmp/caller")
        result = absolutize_path_args(["-x", "-c", "my.xml", "--data-dir=data", "-d", "name"], base)
        self.assertEqual(
            result,
            ["-x", "-c", os.path.join(base, "my.xml"), f"--data-dir={os.path.join(base, 'data')}", "-d", "name"],
        )

    def test_apply_data_dir_sets_environment(self):
        with patch.dict(os.environ, {}, clear=False):
            apply_data_dir("/tmp/fpdb-test")
            self.assertEqual(os.environ[DATA_DIR_ENV], "/tmp/fpdb-test")

    def test_apply_data_dir_none_leaves_environment(self):
        with patch.dict(os.environ, {}, clear=True):
            apply_data_dir(None)
            self.assertNotIn(DATA_DIR_ENV, os.environ)


class TestGuiOptionParser(unittest.TestCase):
    def test_fpdb_options_accepts_data_dir(self):
        """fpdb.pyw uses fpdb_options(), so the flag must be registered there too."""
        from fpdb_3_legacy.Options import fpdb_options

        with patch("sys.argv", ["fpdb.pyw", "--data-dir", "/tmp/fpdb-data"]):
            options, _ = fpdb_options()
        self.assertEqual(options.data_dir, "/tmp/fpdb-data")


class TestDataDirOverride(unittest.TestCase):
    def test_env_var_gives_the_config_folder(self):
        self.assertEqual(config_dir_override({DATA_DIR_ENV: "/tmp/fpdb-data"}), os.path.abspath("/tmp/fpdb-data"))

    def test_unset_or_blank_env_var_means_no_override(self):
        self.assertIsNone(config_dir_override({}))
        self.assertIsNone(config_dir_override({DATA_DIR_ENV: "   "}))


class TestConfigInitializerUsesGivenFile(unittest.TestCase):
    def setUp(self):
        ConfigInitializer._initialized = False
        ConfigInitializer._config = None
        ConfigInitializer._config_file = None

    def tearDown(self):
        ConfigInitializer._initialized = False
        ConfigInitializer._config = None
        ConfigInitializer._config_file = None

    def test_absolute_config_file_is_the_one_loaded(self):
        """-c (#934): the file given on the command line must be the one parsed."""
        with tempfile.TemporaryDirectory() as tmp:
            config_file = Path(tmp, "HUD_config.xml")
            config_file.write_text("<FPDBConfig/>", encoding="utf-8")
            with patch("fpdb_3_legacy.Configuration.Config") as config_cls:
                ConfigInitializer.initialize(str(config_file))
            # get_config() rewrites backslashes, so compare as paths, not strings.
            config_cls.assert_called_once()
            self.assertEqual(Path(config_cls.call_args.kwargs["file"]), config_file)
            self.assertEqual(Path(ConfigInitializer._config_file), config_file)


if __name__ == "__main__":
    unittest.main()
