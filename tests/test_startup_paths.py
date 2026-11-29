"""Tests for -c/--configFile and --data-dir handling (#934, #935)."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fpdb_3_legacy.ConfigInitializer import ConfigInitializer
from fpdb_3_legacy.startup_paths import DATA_DIR_ENV, apply_data_dir, parse_startup_paths

REPO_ROOT = Path(__file__).resolve().parents[1]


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

    def test_apply_data_dir_sets_environment(self):
        with patch.dict(os.environ, {}, clear=False):
            apply_data_dir("/tmp/fpdb-test")
            self.assertEqual(os.environ[DATA_DIR_ENV], "/tmp/fpdb-test")

    def test_apply_data_dir_none_leaves_environment(self):
        with patch.dict(os.environ, {}, clear=True):
            apply_data_dir(None)
            self.assertNotIn(DATA_DIR_ENV, os.environ)


class TestDataDirOverride(unittest.TestCase):
    def test_env_var_relocates_config_path(self):
        """Configuration reads FPDB_DATA_DIR at import, so check in a fresh process."""
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp, "fpdb-data")
            env = dict(os.environ, **{DATA_DIR_ENV: str(target)})
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "from fpdb_3_legacy import Configuration as C; print(C.CONFIG_PATH)",
                ],
                cwd=REPO_ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            printed = result.stdout.strip().splitlines()[-1]
            self.assertEqual(Path(printed).resolve(), target.resolve())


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
            config_cls.assert_called_once_with(file=str(config_file))
            self.assertEqual(ConfigInitializer._config_file, str(config_file))


if __name__ == "__main__":
    unittest.main()
