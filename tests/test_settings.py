import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

from test_api import FakeServiceReference
from plugin.playerconfig import PlayerConfig


class FakeElement:
	def __init__(self, default, **kwargs):
		self.value = default
		self.saved = default

	def save(self):
		self.saved = self.value

	def cancel(self):
		self.value = self.saved


class FakeYesNo(FakeElement):
	pass


class FakeInteger(FakeElement):
	pass


class FakeSelection(FakeElement):
	def __init__(self, default, choices):
		super().__init__(default)
		self.choices = choices


class FakeText(FakeElement):
	pass


class FakeScreen(dict):
	def __init__(self, session):
		super().__init__()
		self.session = session
		self.onLayoutFinish = []
		self.closed = False

	def close(self):
		self.closed = True


class FakeConfigList:
	def __init__(self, entries):
		self.list = entries
		self.index = 0
		self.onSelectionChanged = []

	def getCurrent(self):
		return self.list[self.index]


class FakeConfigListScreen:
	def __init__(self, entries, session=None):
		self["config"] = FakeConfigList(entries)


class FakeLabel:
	def __init__(self, text):
		self.text = text

	def setText(self, text):
		self.text = text


class SettingsTest(unittest.TestCase):
	def setUp(self):
		config = types.SimpleNamespace(plugins=types.SimpleNamespace())
		modules = {
			"Components.ActionMap": types.SimpleNamespace(ActionMap=mock.Mock()),
			"Components.ConfigList": types.SimpleNamespace(ConfigListScreen=FakeConfigListScreen),
			"Components.Console": types.SimpleNamespace(Console=mock.Mock()),
			"Components.Label": types.SimpleNamespace(Label=FakeLabel),
			"Components.config": types.SimpleNamespace(
				ConfigInteger=FakeInteger, ConfigSelection=FakeSelection, ConfigText=FakeText,
				ConfigSubsection=types.SimpleNamespace, ConfigYesNo=FakeYesNo,
				config=config, getConfigListEntry=lambda *args: args),
			"Plugins.Plugin": types.SimpleNamespace(PluginDescriptor=mock.Mock()),
			"Screens.InfoBar": types.SimpleNamespace(InfoBar=types.SimpleNamespace(instance=None), MoviePlayer=FakeScreen),
			"Screens.MessageBox": types.SimpleNamespace(MessageBox=types.SimpleNamespace(TYPE_ERROR=1)),
			"Screens.Screen": types.SimpleNamespace(Screen=FakeScreen),
			"enigma": types.SimpleNamespace(eEnv=mock.Mock(), eConsoleAppContainer=mock.Mock(),
				eServiceReference=FakeServiceReference),
			"plugin._native": types.SimpleNamespace(SERVICE_TYPE=7239),
		}
		for package in ("Components", "Plugins", "Screens"):
			modules[package] = types.ModuleType(package)
			modules[package].__path__ = []
		module_patch = mock.patch.dict(sys.modules, modules)
		module_patch.start()
		self.addCleanup(module_patch.stop)
		path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "src", "plugin", "plugin.py")
		spec = importlib.util.spec_from_file_location("plugin._settings_test", path)
		self.plugin = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(self.plugin)
		self.session = mock.Mock()
		self.read_config = self.plugin.PlayerConfig.load
		self.write_config = self.plugin.saveConfig
		self.load = self.startPatch(mock.patch.object(self.plugin.PlayerConfig, "load"))
		self.load.return_value = PlayerConfig()
		self.save = self.startPatch(mock.patch.object(self.plugin, "saveConfig"))
		self.report = self.startPatch(mock.patch.object(self.plugin.traceback, "print_exc"))
		self.debug = self.plugin.config.plugins.exteplayerservice.debug
		self.set_debug = self.startPatch(mock.patch.object(self.plugin, "setDebug"))

	def startPatch(self, patcher):
		value = patcher.start()
		self.addCleanup(patcher.stop)
		return value

	def screen(self, text=""):
		self.load.return_value = PlayerConfig(text)
		return self.plugin.ExteplayerServiceSettings(self.session)

	def test_load_edit_save_and_description(self):
		screen = self.screen("-b 4\n-a 2\n-e\n-M 1920x1080\n-T 5000\n")
		self.assertEqual(screen.options["-b"].value, 4)
		self.assertEqual(screen.options["-a"].value, "2")
		self.assertTrue(screen.options["-e"].value)
		screen["config"].index = 1
		screen.selectionChanged()
		self.assertIn("Linux DVB output buffer", screen["description"].text)
		screen.options["-b"].value = 0
		screen.options["-a"].value = "0"
		screen.options["-e"].value = False
		screen.options["-M"].value = "2560x1440"
		self.debug.value = True
		screen.save()
		values = self.save.call_args.args[0]
		self.assertEqual((values["-b"], values["-a"], values["-e"]), ("0", "0", "0"))
		self.assertEqual(values["-M"], "2560x1440")
		self.assertEqual(values["-T"], "5000")
		self.assertTrue(screen.closed)
		self.assertTrue(self.debug.saved)
		self.set_debug.assert_called_once_with(True)

	def test_invalid_options_are_visible_and_preserved_until_replaced(self):
		screen = self.screen("-M 3840x2160\n-a 99\n-e 1\n-b bad\n")
		self.assertIn("invalid", screen["config"].list[6][0])
		screen["config"].index = 6
		screen.selectionChanged()
		self.assertIn("3840x2160", screen["description"].text)
		screen.save()
		values = self.save.call_args.args[0]
		for name in ("-M", "-a", "-e", "-b"):
			self.assertNotIn(name, values)
		screen = self.screen("-M 3840x2160\n-a 99\n-e 1\n-b bad\n")
		screen.options["-M"].value = "0x0"
		screen.options["-a"].value = "1"
		screen.options["-e"].value = "0"
		screen.options["-b"].value = "0"
		screen.save()
		values = self.save.call_args.args[0]
		self.assertEqual({name: values[name] for name in ("-M", "-a", "-e", "-b")},
			{"-M": "0x0", "-a": "1", "-e": "0", "-b": "0"})

	def test_cancel_does_not_save_and_restores_debug(self):
		screen = self.screen()
		screen.options["-j"].value = 0
		self.debug.value = True
		screen.cancel()
		self.save.assert_not_called()
		self.assertFalse(self.debug.value)
		self.set_debug.assert_not_called()
		self.assertTrue(screen.closed)

	def test_save_failure_is_visible_and_does_not_commit_debug_or_close(self):
		for error in (PermissionError("denied"), UnicodeError("decode failed")):
			with self.subTest(error=error):
				screen = self.screen()
				self.debug.value = True
				self.save.side_effect = error
				screen.save()
				self.assertFalse(screen.closed)
				self.assertFalse(self.debug.saved)
				self.set_debug.assert_not_called()
				self.assertIn("Cannot save", self.session.open.call_args.args[1])
		self.assertEqual(self.report.call_count, 2)

	def test_failed_initial_read_blocks_saving(self):
		self.load.side_effect = PermissionError("denied")
		screen = self.screen()
		screen.save()
		self.save.assert_not_called()
		self.assertFalse(screen.closed)
		self.assertIn("Cannot read", self.session.open.call_args.args[1])
		self.report.assert_called_once_with()

	def test_invalid_numeric_edit_is_reported_without_saving(self):
		screen = self.screen("-b bad\n")
		screen.options["-b"].value = "-1"
		screen.save()
		self.save.assert_not_called()
		self.assertFalse(screen.closed)
		self.assertIn("non-negative integer", self.session.open.call_args.args[1])

	def test_transcoding_toggles_remain_independent(self):
		screen = self.screen()
		screen.options["--dts-ac3"].value = True
		screen.options["--dts-eac3"].value = True
		screen.save()
		values = self.save.call_args.args[0]
		self.assertEqual((values["--dts-ac3"], values["--dts-eac3"], values["-d"]), ("1", "1", "0"))

	def test_screen_save_writes_real_file_and_preserves_external_content(self):
		with tempfile.TemporaryDirectory() as directory:
			path = Path(directory) / "exteplayer3.conf"
			path.write_text("-a 1\n-j 200\n-M custom\n-u old\n")
			self.load.side_effect = lambda file_path=path: self.read_config(file_path)
			self.save.side_effect = lambda values: self.write_config(values, path)
			screen = self.plugin.ExteplayerServiceSettings(self.session)
			path.write_text("-a 1\n-j 200\n-M custom\n# external\n-u new\n")
			screen.options["-a"].value = "0"
			screen.options["-e"].value = True
			screen.save()
			self.assertTrue(screen.closed)
			self.assertEqual(path.read_text(), "-M custom\n# external\n-u new\n-e\n")

	def test_detection_uses_configured_player_and_environment(self):
		with tempfile.TemporaryDirectory() as directory:
			player = Path(directory) / "exteplayer3"
			player.write_text("test")
			player.chmod(0o755)
			screen = self.screen("[dirs]\n%s\n[env]\nNAME value\n" % directory)
			console = mock.Mock()
			console.dataAvail = []
			console.appClosed = []
			console.execute.return_value = 0
			self.plugin.eConsoleAppContainer.return_value = console
			screen.detectPlayer()
			console.execute.assert_called_once_with(
				"/usr/bin/env", "/usr/bin/env", "NAME=value", str(player))
			console.dataAvail[0](b'{"EPLAYER3_EXTENDED":{"version":"1"}}\n')
			console.appClosed[0](0)
			self.assertIn("version 1", screen["status"].text)
			self.assertIsNone(screen.console)

	def test_invalid_section_prevents_settings_save(self):
		screen = self.screen("[unknown]\n-e\n")
		screen.save()
		self.save.assert_not_called()
		self.assertFalse(screen.closed)
		self.assertIn("invalid section", self.session.open.call_args.args[1])


if __name__ == "__main__":
	unittest.main()
