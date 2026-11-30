import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(__file__))
PLUGIN_SOURCE = os.path.join(ROOT, "src")
if PLUGIN_SOURCE not in sys.path:
	sys.path.insert(0, PLUGIN_SOURCE)

from plugin.playerconfig import OPTIONS, InvalidValue, PlayerConfig, parseConfig, playerCommand, playerExecutable, saveConfig


class PlayerConfigTest(unittest.TestCase):
	def setUp(self):
		directory = tempfile.TemporaryDirectory()
		self.addCleanup(directory.cleanup)
		self.directory = Path(directory.name)
		self.path = self.directory / "exteplayer3.conf"

	def test_round_trip_all_supported_options_and_default_omission(self):
		text = (
			"-b 4\n-a 3\n-j 0\n-Q 2\n-D 1\n-M 2560x1440\n"
			"-e\n-3\n-d\n-m\n-A 1\n-V 1\n-U 1\n-w\n-l\n-s\n-r\n"
			"--dts-ac3\n--truehd-ac3\n--dts-eac3\n--truehd-eac3\n--heaac-aaclc\n"
			"-4 1\n-T 5000\n-n 2\n")
		self.path.write_text(text)
		values = PlayerConfig.load(self.path).values()
		saveConfig(values, self.path)
		self.assertEqual(self.path.read_text(), text)
		saveConfig({option.name: option.default for option in OPTIONS}, self.path)
		self.assertEqual(self.path.read_text(), "")

	def test_unknown_content_and_invalid_values_are_preserved_verbatim(self):
		text = "# header\r\n\r\n-u Agent  with spaces\r\n-a 2\r\n-a 99\r\n-M 3840x2160\r\n-b nope\r\n"
		self.path.write_bytes(text.encode())
		values = PlayerConfig.load(self.path).values()
		self.assertEqual(values["-a"], InvalidValue("99"))
		self.assertEqual(values["-M"], InvalidValue("3840x2160"))
		self.assertEqual(values["-b"], InvalidValue("nope"))
		edits = {name: value for name, value in values.items() if not isinstance(value, InvalidValue)}
		edits["-e"] = "1"
		saveConfig(edits, self.path)
		self.assertEqual(self.path.read_bytes(), (text + "-e\r\n").encode())

	def test_last_known_value_wins_and_replacement_removes_duplicates(self):
		self.path.write_text("-a 1\n-a 2\n-M invalid\n-M 1920x1080\n-e value\n")
		values = PlayerConfig.load(self.path).values()
		self.assertEqual(values["-a"], "2")
		self.assertEqual(values["-M"], "1920x1080")
		self.assertEqual(values["-e"], InvalidValue("value"))
		saveConfig({"-a": "3", "-M": "0x0", "-e": "0"}, self.path)
		self.assertEqual(self.path.read_text(), "-a 3\n")

	def test_invalid_known_values_can_be_explicitly_replaced(self):
		for line, name, replacement, expected in (
			("-b -1\n", "-b", "0", ""),
			("-j\n", "-j", "0012", "-j 12\n"),
			("-T 1.5\n", "-T", "10000", ""),
			("-a 9\n", "-a", "1", "-a 1\n"),
			("-e 1\n", "-e", "1", "-e\n"),
			("-M 3840x2160\n", "-M", "1280x720", "-M 1280x720\n"),
			("-a bad\0value\n", "-a", "0", ""),
		):
			with self.subTest(line=line):
				self.path.write_text(line)
				self.assertIsInstance(PlayerConfig.load(self.path).values()[name], InvalidValue)
				saveConfig({name: replacement}, self.path)
				self.assertEqual(self.path.read_text(), expected)

	def test_save_rereads_external_unknown_content_and_keeps_malformed_lines(self):
		self.path.write_text("-u old\n-Q 1\n")
		values = PlayerConfig.load(self.path).values()
		self.path.write_text("# external\n-u new\nunrecognized line\n--future-flag\n-Q 2\n")
		saveConfig(values, self.path)
		self.assertEqual(self.path.read_text(),
			"# external\n-u new\nunrecognized line\n--future-flag\n-Q 1\n")

	def test_non_newline_whitespace_does_not_create_spurious_known_options(self):
		text = "-u Agent\u2028-a 3\n"
		self.path.write_text(text)
		values = PlayerConfig.load(self.path).values()
		self.assertEqual(values["-a"], "0")
		saveConfig(values, self.path)
		self.assertEqual(self.path.read_text(), text)

	def test_missing_file_defaults_do_not_create_empty_file(self):
		values = PlayerConfig.load(self.path).values()
		saveConfig(values, self.path)
		self.assertFalse(self.path.exists())
		values["-D"] = "1"
		saveConfig(values, self.path)
		self.assertEqual(self.path.read_text(), "-D 1\n")

	def test_missing_final_newline_is_only_separated_when_appending(self):
		self.path.write_text("-u Agent")
		saveConfig({"-a": "0"}, self.path)
		self.assertEqual(self.path.read_text(), "-u Agent")
		saveConfig({"-a": "1"}, self.path)
		self.assertEqual(self.path.read_text(), "-u Agent\n-a 1\n")

	def test_numeric_validation_does_not_overwrite_file(self):
		self.path.write_text("-u original\n")
		for name in ("-b", "-j", "-T"):
			for value in ("-1", "1.5", "", "abc"):
				with self.subTest(name=name, value=value), self.assertRaises(ValueError):
					saveConfig({name: value}, self.path)
		self.assertEqual(self.path.read_text(), "-u original\n")

	def test_resolution_presets_round_trip(self):
		for value in ("0x0", "1280x720", "1920x1080", "2560x1440"):
			with self.subTest(value=value):
				saveConfig({"-M": value}, self.path)
				self.assertEqual(PlayerConfig.load(self.path).values()["-M"], value)

	def test_decode_and_read_failures_are_not_treated_as_missing(self):
		self.path.write_bytes(b"\xff")
		with self.assertRaises(UnicodeDecodeError):
			saveConfig({"-e": "1"}, self.path)
		self.assertEqual(self.path.read_bytes(), b"\xff")
		with mock.patch("plugin.playerconfig.open", side_effect=PermissionError("denied")), self.assertRaises(PermissionError):
			PlayerConfig.load(self.path)

	def test_atomic_save_failures_leave_original_and_clean_temporary_file(self):
		self.path.write_text("-u original\n")
		for operation in ("os.replace", "os.fsync"):
			with self.subTest(operation=operation), mock.patch(
					"plugin.playerconfig." + operation, side_effect=OSError("write failed")):
				with self.assertRaises(OSError):
					saveConfig({"-e": "1"}, self.path)
				self.assertEqual(self.path.read_text(), "-u original\n")
				self.assertEqual(list(self.directory.iterdir()), [self.path])

	def test_atomic_save_preserves_permissions_and_symlinks(self):
		target = self.directory / "real.conf"
		target.write_text("-u Agent\n")
		target.chmod(0o640)
		self.path.symlink_to(target)
		saveConfig({"-e": "1"}, self.path)
		self.assertTrue(self.path.is_symlink())
		self.assertEqual(target.read_text(), "-u Agent\n-e\n")
		self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

	def test_sections_parse_and_preserve_literal_values(self):
		config = PlayerConfig(
			"-u First\n[dirs]\n /path with spaces \n# comment\n"
			"[env]\n NAME  hello  world  \nEMPTY\nNAME last value\n"
			"[parameters]\n-v\n[dirs]\n/second\n")
		self.assertEqual(parseConfig(config.lines), (
			(("-u", "First"), ("-v",)), ("/path with spaces", "/second"),
			(("NAME", "last value"), ("EMPTY", ""))))

	def test_invalid_sections_and_environment_are_rejected(self):
		for text in ("[unknown]\n", " [env]\n", "[env] trailing\n", "[env\n",
				"[env]\n1BAD value\n", "[env]\nBAD=NAME value\n",
				"[dirs]\n/bad\0path\n"):
			with self.subTest(text=text), self.assertRaises(ValueError):
				parseConfig(PlayerConfig(text).lines)

	def test_settings_only_edit_parameter_sections(self):
		text = ("-a 1\r\n[dirs]\r\n-a 9\r\n/path\r\n"
			"[env]\r\n-a keep\r\n[parameters]\r\n-e\r\n[env]\r\nNAME value")
		config = PlayerConfig(text)
		self.assertEqual(config.values()["-a"], "1")
		self.assertEqual(config.values()["-e"], "1")
		self.assertEqual(config.merge({"-a": "2", "-e": "0"}),
			"[dirs]\r\n-a 9\r\n/path\r\n[env]\r\n-a keep\r\n"
			"[parameters]\r\n[env]\r\nNAME value\r\n[parameters]\r\n-a 2\r\n")

	def test_directory_search_requires_executable_regular_file(self):
		first = self.directory / "first"
		second = self.directory / "second"
		first.mkdir()
		second.mkdir()
		(first / "exteplayer3").write_text("not executable")
		player = second / "exteplayer3"
		player.write_text("executable")
		player.chmod(0o755)
		self.assertEqual(playerExecutable((str(first), str(second)), "/fallback"), str(player))
		player.chmod(0o644)
		self.assertEqual(playerExecutable((str(first), str(second)), "/fallback"), "/fallback")

	def test_child_environment_is_literal_and_does_not_change_parent(self):
		name = "EXTEPLAYERSERVICE_TEST_VARIABLE"
		with mock.patch.dict(os.environ, {name: "parent"}):
			command = playerCommand(sys.executable, ((name, "literal $(x); value"), ("EMPTY", "")),
				("-c", "import os; print(os.environ[%r]); print(repr(os.environ['EMPTY']))" % name))
			output = subprocess.check_output((command[0], *command[2:]), text=True)
			self.assertEqual(output, "literal $(x); value\n''\n")
			self.assertEqual(os.environ[name], "parent")

	def test_missing_env_binary_is_an_explicit_error(self):
		with mock.patch("plugin.playerconfig.os.path.isfile", return_value=False):
			with self.assertRaises(OSError):
				playerCommand("/player", (("NAME", "value"),))

	def test_environment_launcher_rejects_ambiguous_executable_path(self):
		with self.assertRaisesRegex(OSError, "path cannot contain"):
			playerCommand("/path=part/exteplayer3", (("NAME", "value"),))


if __name__ == "__main__":
	unittest.main()
