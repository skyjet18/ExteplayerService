import gc
import importlib
import json
import os
import signal
import subprocess
import sys
import types
import unittest
import weakref
from unittest import mock

from test_api import FakeServiceReference


ROOT = os.path.dirname(os.path.dirname(__file__))
PLUGIN_SOURCE = os.path.join(ROOT, "src")
if PLUGIN_SOURCE not in sys.path:
	sys.path.insert(0, PLUGIN_SOURCE)


class FakeTimer:
	def __init__(self):
		self.callback = []
		self.started = None

	def start(self, delay, single_shot=False):
		self.started = (delay, single_shot)

	def stop(self):
		self.started = None


class FakeConsole:
	def __init__(self):
		self.stderrAvail = []
		self.appClosed = []
		self.executed = None
		self.writes = []
		self.active = True
		self.pid = 12345
		self.kill_calls = 0

	def execute(self, *argv):
		self.executed = argv
		return 0

	def running(self):
		return self.active

	def write(self, value):
		self.writes.append(value)

	def kill(self):
		self.kill_calls += 1
		self.active = False

	def getPID(self):
		return self.pid

	def finish(self, retval=0):
		self.active = False
		for callback in tuple(self.appClosed):
			callback(retval)


class ProcessConsole(FakeConsole):
	def __init__(self, program):
		super().__init__()
		self.program = program
		self.process = None

	def execute(self, *argv):
		self.executed = argv
		self.process = subprocess.Popen(
			[sys.executable, "-c", self.program], stdin=subprocess.PIPE,
			stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
		self.pid = self.process.pid
		return 0

	def write(self, value):
		super().write(value)
		self.process.stdin.write(value.encode())
		self.process.stdin.flush()

	def finish(self, retval=0):
		# Model the container's hangup path: reap before invoking appClosed.
		retval = self.process.wait(timeout=5)
		self.closePipes()
		super().finish(retval)

	def closePipes(self):
		self.active = False
		for stream in (self.process.stdin, self.process.stdout, self.process.stderr):
			stream.close()

	def cleanup(self):
		if self.process is not None:
			if self.process.poll() is None:
				self.process.kill()
			self.process.wait(timeout=5)
			self.closePipes()


class FakeBridge:
	def __init__(self):
		self.events = []
		self.video = None
		self.subtitles = []

	def emit(self, event):
		self.events.append(event)

	def setVideo(self, video):
		self.video = video

	def showSubtitle(self, text, timeout):
		self.subtitles.append((text, timeout))

	def clearSubtitle(self):
		self.subtitles.append(None)


class EngineTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		fake_enigma = types.SimpleNamespace(
			eConsoleAppContainer=FakeConsole,
			eEnv=types.SimpleNamespace(resolve=lambda value: "/usr/bin/exteplayer3"),
			eTimer=FakeTimer,
			eServiceReference=FakeServiceReference,
		)
		sys.modules["enigma"] = fake_enigma
		sys.modules["plugin._native"] = types.SimpleNamespace(SERVICE_TYPE=7239)
		cls.engine_module = importlib.import_module("plugin.engine")

	def setUp(self):
		self.addCleanup(self.finishClosingEngines)
		config_open = mock.patch("plugin.api.open", create=True, side_effect=FileNotFoundError)
		config_open.start()
		self.addCleanup(config_open.stop)

	def finishClosingEngines(self):
		for engine in tuple(self.engine_module._closing_engines):
			engine.console.finish()

	def test_global_config_reaches_player_as_literal_argument_vector(self):
		api = importlib.import_module("plugin.api")
		path = api.makeRequestUrl("url", ("-u", "Caller"))
		with mock.patch("plugin.api.open", mock.mock_open(read_data="-u Default\n-x $(literal); value\n-v\n")):
			request = api.consumeRequest(path)
		engine = self.engine_module.PlayerEngine(
			FakeBridge(), request, console_factory=FakeConsole, timer_factory=FakeTimer)
		self.addCleanup(engine.close)
		self.assertEqual(engine.start(), 0)
		self.assertEqual(engine.console.executed, (
			"/usr/bin/exteplayer3", "/usr/bin/exteplayer3", "url", "-x", "$(literal); value", "-v", "-u", "Caller"))

	def test_sectioned_config_launches_selected_player_with_child_environment(self):
		api = importlib.import_module("plugin.api")
		path = api.makeRequestUrl("url", ("-u", "Caller"))
		with mock.patch("plugin.api.open", mock.mock_open(read_data=(
				"[dirs]\n/opt/player\n[env]\nFOO literal value\nEMPTY\n[parameters]\n-v\n"))):
			request = api.consumeRequest(path)
		with mock.patch.object(self.engine_module, "playerExecutable", return_value="/opt/player/exteplayer3") as select:
			engine = self.engine_module.PlayerEngine(
				FakeBridge(), request, console_factory=FakeConsole, timer_factory=FakeTimer)
			self.addCleanup(engine.close)
			self.assertEqual(engine.start(), 0)
		select.assert_called_once_with(("/opt/player",), "/usr/bin/exteplayer3")
		self.assertEqual(engine.console.executed, (
			"/usr/bin/env", "/usr/bin/env", "FOO=literal value", "EMPTY=",
			"/opt/player/exteplayer3", "url", "-v", "-u", "Caller"))

	def test_environment_launcher_error_is_reported(self):
		request = types.SimpleNamespace(url="url", argv=(), environment=(("NAME", "value"),))
		bridge = FakeBridge()
		engine = self.engine_module.PlayerEngine(
			bridge, request, console_factory=FakeConsole, timer_factory=FakeTimer)
		with mock.patch.object(self.engine_module, "playerCommand", side_effect=OSError("missing env")), \
				mock.patch.object(self.engine_module.traceback, "print_exc") as report:
			self.assertEqual(engine.start(), -1)
		report.assert_called_once_with()
		self.assertEqual(bridge.events, ["error"])
		self.assertIsNone(engine.console)

	def makeEngine(self, argv=("-u", "Agent; $(touch /tmp/no)")):
		bridge = FakeBridge()
		request = types.SimpleNamespace(url="https://example.test/live", argv=argv)
		engine = self.engine_module.PlayerEngine(bridge, request, console_factory=FakeConsole, timer_factory=FakeTimer)
		return engine, bridge

	def makeControlledEngine(self, subscriptions=()):
		api = importlib.import_module("plugin.api")
		ref = api.makeServiceReference("https://example.test/live")
		controller = api.getController(ref)
		for key, callback in subscriptions:
			controller.subscribe(key, callback)
		request = api.consumeRequest(ref.getPath())
		engine = self.engine_module.PlayerEngine(
			FakeBridge(), request, console_factory=FakeConsole, timer_factory=FakeTimer)
		self.addCleanup(engine.close)
		self.assertIs(api.getController(ref), controller)
		return engine, controller

	def makeSpaceEngine(self, space="test-space"):
		api = importlib.import_module("plugin.api")
		self.addCleanup(api.releaseControllerBySpace, space)
		path = api.makeRequestUrl("https://example.test/live", ["-u", "Agent"], space=space)
		request = api.consumeRequest(path)
		engine = self.engine_module.PlayerEngine(
			FakeBridge(), request, console_factory=FakeConsole, timer_factory=FakeTimer)
		self.addCleanup(engine.close)
		return engine

	def test_space_broadcast_and_sequential_feedback(self):
		api = importlib.import_module("plugin.api")
		controller = api.getControllerBySpace("test-space")
		feedback = []
		controller.subscribe("CUSTOM", lambda key, value: feedback.append(value))
		first = self.makeSpaceEngine()
		second = self.makeSpaceEngine()
		other = self.makeSpaceEngine("other-space")
		self.assertEqual(controller.sendCommand("j"), -1)
		first.start()
		second.start()
		other.start()
		self.assertEqual(controller.sendCommand("custom"), 0)
		self.assertEqual(first.console.writes, ["custom\n"])
		self.assertEqual(second.console.writes, ["custom\n"])
		self.assertEqual(other.console.writes, [])
		first._stderrAvail(b'{"CUSTOM":1}\n')
		second._stderrAvail(b'{"CUSTOM":2}\n')
		other._stderrAvail(b'{"CUSTOM":3}\n')
		self.assertEqual(feedback, [1, 2])
		first.stop()
		self.assertEqual(controller.sendCommand("next\n"), 0)
		self.assertNotIn("next\n", first.console.writes)
		self.assertIn("next\n", second.console.writes)
		first._stderrAvail(b'{"CUSTOM":4}\n')
		first._appClosed(0)
		second._appClosed(0)
		self.assertEqual(controller.sendCommand("j"), -1)
		third = self.makeSpaceEngine()
		third.start()
		third._stderrAvail(b'{"CUSTOM":5}\n')
		self.assertEqual(feedback, [1, 2, 4, 5])
		self.assertEqual(controller.sendCommand("j"), 0)
		self.assertEqual(third.console.writes, ["j\n"])

	def test_space_release_reconnects_running_players(self):
		api = importlib.import_module("plugin.api")
		first = self.makeSpaceEngine()
		second = self.makeSpaceEngine()
		first.start()
		second.start()
		old = api.getControllerBySpace("test-space")
		old_feedback = []
		old.subscribe("CUSTOM", lambda key, value: old_feedback.append(value))
		self.assertTrue(api.releaseControllerBySpace("test-space"))
		self.assertEqual(old.sendCommand("j"), -1)
		with self.assertRaises(RuntimeError):
			old.subscribe("CUSTOM", lambda key, value: None)
		first._stderrAvail(b'{"CUSTOM":1}\n')
		self.assertEqual(old_feedback, [])
		self.assertTrue(first.console.running())
		self.assertTrue(second.console.running())
		new = api.getControllerBySpace("test-space")
		self.assertIsNot(old, new)
		new_feedback = []
		new.subscribe("CUSTOM", lambda key, value: new_feedback.append(value))
		self.assertEqual(new.sendCommand("reconnected"), 0)
		self.assertIn("reconnected\n", first.console.writes)
		self.assertIn("reconnected\n", second.console.writes)
		first.close()
		first.close()
		second._stderrAvail(b'{"CUSTOM":2}\n')
		self.assertEqual(new_feedback, [2])
		self.assertEqual(new.sendCommand("j"), 0)

	def test_space_release_inside_callback_rebinds_future_messages(self):
		api = importlib.import_module("plugin.api")
		engine = self.makeSpaceEngine()
		old = api.getControllerBySpace("test-space")
		feedback = []
		def replace(key, value):
			feedback.append(("old", value))
			api.releaseControllerBySpace("test-space")
			new = api.getControllerBySpace("test-space")
			new.subscribe("CUSTOM", lambda key, value: feedback.append(("new", value)))
		old.subscribe("CUSTOM", replace)
		old.subscribe("CUSTOM", lambda key, value: feedback.append(("stale", value)))
		engine.start()
		engine._stderrAvail(b'{"CUSTOM":1}\n{"CUSTOM":2}\n')
		self.assertEqual(feedback, [("old", 1), ("new", 2)])
		self.assertEqual(old.sendCommand("j"), -1)
		self.assertEqual(api.getControllerBySpace("test-space").sendCommand("j"), 0)

	def test_space_release_between_request_and_engine_creation(self):
		api = importlib.import_module("plugin.api")
		self.addCleanup(api.releaseControllerBySpace, "pending")
		request = api.consumeRequest(api.makeRequestUrl("url", space="pending"))
		old = request.controller
		self.assertTrue(api.releaseControllerBySpace("pending"))
		new = api.getControllerBySpace("pending")
		engine = self.engine_module.PlayerEngine(
			FakeBridge(), request, console_factory=FakeConsole, timer_factory=FakeTimer)
		self.addCleanup(engine.close)
		self.assertIs(engine.controller, new)
		engine.start()
		self.assertEqual(old.sendCommand("j"), -1)
		self.assertEqual(new.sendCommand("j"), 0)

	def test_space_launch_failure_does_not_detach_other_players(self):
		api = importlib.import_module("plugin.api")
		active = self.makeSpaceEngine()
		active.start()
		failed = self.makeSpaceEngine()
		controller = api.getControllerBySpace("test-space")
		with mock.patch.object(FakeConsole, "execute", return_value=1):
			self.assertEqual(failed.start(), -1)
		self.assertEqual(controller.sendCommand("j"), 0)
		self.assertEqual(active.console.writes, ["j\n"])
		failed.close()
		self.assertEqual(controller.sendCommand("j"), 0)

	def test_custom_commands_follow_player_lifecycle(self):
		feedback = []
		engine, controller = self.makeControlledEngine((("FINAL", lambda key, value: feedback.append(value)),))
		self.assertEqual(controller.sendCommand("j"), -1)
		self.assertEqual(engine.start(), 0)
		for command in ("j", "custom\n", "one\ntwo"):
			self.assertEqual(controller.sendCommand(command), 0)
		self.assertEqual(engine.console.writes, ["j\n", "custom\n", "one\ntwo\n"])
		engine.console.active = False
		self.assertEqual(controller.sendCommand("j"), -1)
		engine.console.active = True
		engine.stop()
		self.assertEqual(controller.sendCommand("j"), -1)
		engine._stderrAvail(b'{"FINAL":42}\n')
		self.assertEqual(feedback, [42])
		engine._appClosed(0)
		self.assertEqual(controller.sendCommand("j"), -1)
		engine._stderrAvail(b'{"FINAL":43}\n')
		self.assertEqual(feedback, [42])
		with self.assertRaises(RuntimeError):
			controller.subscribe("FINAL", lambda key, value: None)

	def test_close_keeps_console_until_child_is_reaped(self):
		engine, bridge = self.makeEngine()
		engine.start()
		console = engine.console
		engine.stop()
		engine.close()
		self.assertIs(engine.console, console)
		self.assertEqual(console.kill_calls, 0)
		self.assertIn(engine._appClosed, console.appClosed)
		self.assertIsNone(engine.bridge)
		console.finish()
		self.assertIsNone(engine.console)
		self.assertEqual(console.appClosed, [])
		self.assertEqual(bridge.events, [])

	def test_close_starts_graceful_stop_once_and_disables_polling(self):
		engine, bridge = self.makeEngine()
		engine.start()
		engine.started = True
		console = engine.console
		engine.close()
		engine.close()
		engine.stop()
		engine._poll()
		self.assertEqual(console.writes, ["q\n"])
		self.assertEqual(engine.stop_timer.started, (engine.STOP_TIMEOUT_MS, True))
		self.assertIn(engine, self.engine_module._closing_engines)
		console.finish()
		self.assertNotIn(engine, self.engine_module._closing_engines)
		self.assertIsNone(engine.stop_timer.started)

	def test_closed_engine_is_retained_until_reaping_even_after_garbage_collection(self):
		engine, bridge = self.makeEngine()
		engine.start()
		engine.close()
		reference = weakref.ref(engine)
		del engine
		gc.collect()
		self.assertIsNotNone(reference())
		reference().console.finish()
		gc.collect()
		self.assertIsNone(reference())

	def test_stop_timeout_signals_group_without_disabling_reaping(self):
		engine, bridge = self.makeEngine()
		engine.start()
		engine.stop()
		console = engine.console
		with mock.patch("plugin.engine.os.killpg") as kill_group:
			engine._forceStop()
		kill_group.assert_called_once_with(console.pid, signal.SIGKILL)
		self.assertEqual(console.kill_calls, 0)
		self.assertIs(engine.console, console)
		self.assertIn(engine._appClosed, console.appClosed)
		console.finish(-signal.SIGKILL)
		self.assertEqual(bridge.events, ["stop"])

	def test_timeout_signal_error_is_reported_and_keeps_exit_callback(self):
		engine, bridge = self.makeEngine()
		engine.start()
		engine.close()
		console = engine.console
		with mock.patch("plugin.engine.os.killpg", side_effect=ProcessLookupError("already exited")), mock.patch(
				"plugin.engine.traceback.print_exc") as report:
			engine._forceStop()
		report.assert_called_once_with()
		self.assertIn(engine._appClosed, console.appClosed)
		console.finish()
		self.assertNotIn(engine, self.engine_module._closing_engines)

	def test_close_during_start_event_does_not_restart_polling(self):
		engine, bridge = self.makeEngine()
		engine.start()
		console = engine.console
		with mock.patch.object(bridge, "emit", side_effect=lambda event: engine.close()):
			engine._stderrAvail(b'{"PLAYBACK_PLAY":{"sts":0}}\n')
		self.assertIsNone(engine.poll_timer.started)
		self.assertEqual(console.writes, ["q\n"])
		console.finish()

	def test_late_playback_start_does_not_undo_stop(self):
		engine, bridge = self.makeEngine()
		engine.start()
		engine.stop()
		engine._stderrAvail(b'{"PLAYBACK_PLAY":{"sts":0}}\n')
		self.assertFalse(engine.started)
		self.assertIsNone(engine.poll_timer.started)
		self.assertEqual(bridge.events, [])
		self.assertEqual(engine.console.writes, ["q\n"])

	def test_real_children_are_reaped_after_close_and_timeout(self):
		programs = (
			"import sys; sys.exit(0 if sys.stdin.readline() == 'q\\n' else 1)",
			"import time; time.sleep(30)",
		)
		for force, program in enumerate(programs):
			with self.subTest(force=force):
				console = ProcessConsole(program)
				engine = self.engine_module.PlayerEngine(
					FakeBridge(), types.SimpleNamespace(url="url", argv=()),
					console_factory=lambda: console, timer_factory=FakeTimer)
				self.addCleanup(engine.close)
				self.addCleanup(console.cleanup)
				engine.start()
				pid = console.getPID()
				engine.stop()
				engine.close()
				self.assertEqual(console.kill_calls, 0)
				if force:
					engine._forceStop()
				console.finish()
				self.assertEqual(console.process.returncode, -signal.SIGKILL if force else 0)
				with self.assertRaises(ChildProcessError):
					os.waitpid(pid, os.WNOHANG)
				self.assertIsNone(engine.console)
				self.assertNotIn(engine, self.engine_module._closing_engines)

	def test_real_early_failure_is_reaped_before_service_close(self):
		console = ProcessConsole("import sys; sys.exit(1)")
		engine = self.engine_module.PlayerEngine(
			FakeBridge(), types.SimpleNamespace(url="url", argv=()),
			console_factory=lambda: console, timer_factory=FakeTimer)
		self.addCleanup(engine.close)
		self.addCleanup(console.cleanup)
		engine.start()
		pid = console.getPID()
		console.finish()
		self.assertEqual(engine.bridge.events, ["error"])
		engine.close()
		with self.assertRaises(ChildProcessError):
			os.waitpid(pid, os.WNOHANG)
		self.assertNotIn(engine, self.engine_module._closing_engines)

	def test_failed_launch_and_natural_exit_detach_controllers(self):
		engine, controller = self.makeControlledEngine()
		with mock.patch.object(FakeConsole, "execute", return_value=1):
			self.assertEqual(engine.start(), -1)
		self.assertEqual(controller.sendCommand("j"), -1)
		self.assertIn("error", engine.bridge.events)
		self.assertEqual(engine.start(), -1)
		for retval in (0, 1):
			with self.subTest(retval=retval):
				engine, controller = self.makeControlledEngine()
				engine.start()
				engine._appClosed(retval)
				self.assertEqual(controller.sendCommand("j"), -1)
				with self.assertRaises(RuntimeError):
					controller.subscribe("J", lambda key, value: None)

	def test_start_uses_exact_argument_vector(self):
		engine, bridge = self.makeEngine()
		self.assertEqual(engine.start(), 0)
		self.assertEqual(engine.console.executed, (
			"/usr/bin/exteplayer3", "/usr/bin/exteplayer3", "https://example.test/live", "-u", "Agent; $(touch /tmp/no)"))

	def test_feedback_includes_known_unknown_and_multiple_keys(self):
		feedback = []
		def callback(key, value):
			feedback.append((key, value))
		keys = ("PLAYBACK_PLAY", "J", "CUSTOM", "LIST", "EMPTY")
		engine, controller = self.makeControlledEngine(tuple((key, callback) for key in keys))
		engine.start()
		engine._stderrAvail(b'{"PLAYBACK_PLAY":{"sts":0},"J":{"ms":1200},"CUSTOM":"answer","LIST":[1,2],"EMPTY":null}\n')
		self.assertTrue(engine.started)
		self.assertEqual(engine.position_ms, 1200)
		self.assertIn("start", engine.bridge.events)
		self.assertEqual(feedback, [
			("PLAYBACK_PLAY", {"sts": 0}), ("J", {"ms": 1200}),
			("CUSTOM", "answer"), ("LIST", [1, 2]), ("EMPTY", None)])
		controller.unsubscribe("CUSTOM", callback)
		engine._stderrAvail(b'{"CUSTOM":"ignored"}\n')
		self.assertEqual(len(feedback), 5)

	def test_callbacks_can_send_commands_after_builtin_updates(self):
		engine, controller = self.makeControlledEngine()
		results = []
		def callback(key, value):
			results.append((engine.started, controller.sendCommand("custom")))
		controller.subscribe("PLAYBACK_PLAY", callback)
		engine.start()
		engine._stderrAvail(b'{"PLAYBACK_PLAY":{"sts":0}}\n')
		self.assertEqual(results, [(True, 0)])
		self.assertEqual(engine.console.writes[-1], "custom\n")

	def test_callback_errors_are_isolated_and_values_are_shared(self):
		engine, controller = self.makeControlledEngine()
		feedback = []
		def failing(key, value):
			raise RuntimeError("subscriber failed")
		def mutating(key, value):
			feedback.append(value)
			value["ms"] = -1
		controller.subscribe("J", failing)
		controller.subscribe("J", mutating)
		controller.subscribe("J", lambda key, value: feedback.append(value))
		engine.start()
		with mock.patch("plugin.api.traceback.print_exc") as reported:
			engine._stderrAvail(b'{"J":{"ms":1200}}\n')
			reported.assert_called_once()
		self.assertEqual(engine.position_ms, 1200)
		self.assertEqual(feedback, [{"ms": -1}, {"ms": -1}])
		self.assertIs(feedback[0], feedback[1])

	def test_malformed_known_value_still_delivers_feedback(self):
		feedback = []
		engine, controller = self.makeControlledEngine()
		for key in ("J", "CUSTOM"):
			controller.subscribe(key, lambda key, value: feedback.append((key, value)))
		engine.start()
		with mock.patch("plugin.engine.traceback.print_exc") as reported:
			engine._stderrAvail(b'{"J":null,"CUSTOM":true}\n')
			reported.assert_called_once()
		self.assertEqual(feedback, [("J", None), ("CUSTOM", True)])

	def test_unsubscribe_during_dispatch_is_safe(self):
		engine, controller = self.makeControlledEngine()
		feedback = []
		def first(key, value):
			feedback.append("first")
			controller.unsubscribe(key, first)
			controller.unsubscribe(key, second)
		def second(key, value):
			feedback.append("second")
		controller.subscribe("CUSTOM", first)
		controller.subscribe("CUSTOM", second)
		controller.subscribe("CUSTOM", lambda key, value: feedback.append("last"))
		engine.start()
		engine._stderrAvail(b'{"CUSTOM":1}\n{"CUSTOM":2}\n')
		self.assertEqual(feedback, ["first", "last", "last"])

	def test_close_during_callback_stops_remaining_feedback(self):
		engine, controller = self.makeControlledEngine()
		feedback = []
		controller.subscribe("J", lambda key, value: engine.close())
		controller.subscribe("J", lambda key, value: feedback.append(value))
		controller.subscribe("CUSTOM", lambda key, value: feedback.append(value))
		engine.start()
		console = engine.console
		engine._stderrAvail(b'{"J":{"ms":1200},"PLAYBACK_PAUSE":{"sts":0},"CUSTOM":1}\n{"CUSTOM":2}\n')
		self.assertEqual(feedback, [])
		self.assertFalse(engine.paused)
		self.assertIs(engine.console, console)
		self.assertIn(engine._appClosed, console.appClosed)
		console.finish()
		self.assertIsNone(engine.console)
		self.assertEqual(console.stderrAvail, [])
		self.assertEqual(console.appClosed, [])
		self.assertEqual(controller.sendCommand("j"), -1)
		with self.assertRaises(RuntimeError):
			controller.subscribe("J", lambda key, value: None)

	def test_multiple_players_have_independent_control_and_feedback(self):
		first, first_controller = self.makeControlledEngine()
		second, second_controller = self.makeControlledEngine()
		first_feedback = []
		second_feedback = []
		first_controller.subscribe("CUSTOM", lambda key, value: first_feedback.append(value))
		second_controller.subscribe("CUSTOM", lambda key, value: second_feedback.append(value))
		first.start()
		second.start()
		first_controller.sendCommand("first")
		second_controller.sendCommand("second")
		self.assertEqual(first.console.writes, ["first\n"])
		self.assertEqual(second.console.writes, ["second\n"])
		first._stderrAvail(b'{"CUSTOM":1}\n')
		second._stderrAvail(b'{"CUSTOM":2}\n')
		first.close()
		self.assertEqual(first_controller.sendCommand("first"), -1)
		self.assertEqual(second_controller.sendCommand("second"), 0)
		self.assertEqual(first_feedback, [1])
		self.assertEqual(second_feedback, [2])

	def test_http_request_forwards_decoded_argument_vector(self):
		api = importlib.import_module("plugin.api")
		url = "https://example.test/live?token=a%3Ab&name=some value"
		argv = ("-u", "Agent; $(touch /tmp/no)", "")
		path = api.makeRequestUrl(url, argv)
		for unused in range(2):
			request = api.consumeRequest(path)
			engine = self.engine_module.PlayerEngine(
				FakeBridge(), request, console_factory=FakeConsole, timer_factory=FakeTimer)
			self.assertEqual(engine.start(), 0)
			self.assertEqual(engine.console.executed, ("/usr/bin/exteplayer3", "/usr/bin/exteplayer3", url, *argv))
			engine.close()

	def test_state_and_subtitle_messages_are_forwarded(self):
		engine, bridge = self.makeEngine(())
		engine.start()
		engine._stderrAvail(b'{"PLAYBACK_PLAY":{"sts":0}}\n{"s_l":[{"id":4,"e":"S_TEXT/UTF8","n":"eng"}]}\n')
		self.assertIn("start", bridge.events)
		self.assertEqual(engine.subtitle_tracks[0]["id"], 4)
		self.assertEqual(engine.selectSubtitleTrack(0), 0)
		engine._stderrAvail(b'{"s_a":{"s":1000,"e":2200,"t":"Hello"}}\n{"J":{"ms":1200}}\n')
		self.assertEqual(bridge.subtitles[-1], ("Hello", 1000))

	def test_chapter_discovery_requests_list_once_without_polling_it(self):
		engine, bridge = self.makeEngine(())
		engine.start()
		self.assertEqual(engine.cut_list, [])
		engine._stderrAvail(b'{"PLAYBACK_PLAY":{"sts":0}}\n')
		self.assertEqual(engine.console.writes.count("cl\n"), 1)
		engine._poll()
		engine._poll()
		self.assertEqual(engine.console.writes.count("cl\n"), 1)

	def test_unsolicited_chapters_are_converted_to_cue_marks(self):
		engine, bridge = self.makeEngine(())
		starts = [
			0, 121121, 237070, 498248, 759842, 916916, 1093050, 1222721,
			1583624, 1684683, 1894142, 2216339, 2391723, 2750998, 2973679,
			3279985, 3495575, 3758755, 3878082, 3982312, 4156527, 4315061,
			4436390, 4750871, 5175212, 5408236, 5610021, 5882251, 6021891,
			6273767, 6494071, 7037113, 7154147, 7419996, 7527561, 7722131,
		]
		chapters = [
			{"id": index, "s": start, "e": end, "t": "Chapter %d" % index}
			for index, (start, end) in enumerate(zip(starts, starts[1:] + [8301515]))
		]
		message = (json.dumps({"c_l": chapters}) + "\n").encode()
		engine._stderrAvail(message[:100])
		self.assertEqual(bridge.events, [])
		engine._stderrAvail(message[100:])
		self.assertEqual(engine.cut_list, [(start * 90, 2) for start in starts[1:]])
		self.assertEqual(engine.cut_list[0], (10900890, 2))
		self.assertEqual(len(engine.cut_list), 35)
		self.assertEqual(bridge.events, ["cue_sheet"])
		self.assertFalse(engine.started)

	def test_chapter_updates_normalize_replace_and_clear_marks(self):
		engine, bridge = self.makeEngine(())
		observed = []
		with mock.patch.object(bridge, "emit", side_effect=lambda event: observed.append(
				(event, list(engine.cut_list)))):
			engine._stderrAvail(b'{"c_l":[{"s":2000},{"s":0},{"s":1000},{"s":2000}]}\n')
			engine._stderrAvail(b'{"c_l":[{"s":1000},{"s":2000}]}\n')
			engine._stderrAvail(b'{"c_l":[{"s":30000000}]}\n')
			engine._stderrAvail(b'{"c_l":[]}\n')
			engine._stderrAvail(b'{"c_l":[]}\n')
		self.assertEqual(observed, [
			("cue_sheet", [(90000, 2), (180000, 2)]),
			("cue_sheet", [(2700000000, 2)]),
			("cue_sheet", []),
		])
		self.assertEqual(engine.cut_list, [])

	def test_malformed_chapters_are_logged_without_replacing_marks(self):
		engine, bridge = self.makeEngine(())
		engine._stderrAvail(b'{"c_l":[{"s":121121}]}\n')
		max_start = ((1 << 63) - 1) // 90
		invalid = (
			None, {}, "chapters", [None], [1], [{}],
			[{"s": -1}], [{"s": 1.5}], [{"s": "1000"}], [{"s": True}],
			[{"s": max_start + 1}], [{"s": 2000}, {"s": -1}],
		)
		for chapters in invalid:
			with self.subTest(chapters=chapters), mock.patch.object(
					self.engine_module.traceback, "print_exc") as report:
				engine._stderrAvail((json.dumps({"c_l": chapters}) + "\n").encode())
				report.assert_called_once_with()
				self.assertEqual(engine.cut_list, [(10900890, 2)])
				self.assertEqual(bridge.events, ["cue_sheet"])
		engine._stderrAvail((json.dumps({"c_l": [{"s": max_start}]}) + "\n").encode())
		self.assertEqual(engine.cut_list, [(max_start * 90, 2)])

	def test_chapter_feedback_remains_available_to_controllers(self):
		feedback = []
		engine, controller = self.makeControlledEngine((
			("c_l", lambda key, value: feedback.append((key, value))),
		))
		engine.start()
		self.assertEqual(controller.sendCommand("cl"), 0)
		self.assertEqual(engine.console.writes, ["cl\n"])
		chapters = [{"id": 0, "s": 0, "e": 1000, "t": "Start"},
			{"id": 1, "s": 1000, "e": 2000, "t": "Next"}]
		engine._stderrAvail((json.dumps({"c_l": chapters}) + "\n").encode())
		self.assertEqual(engine.cut_list, [(90000, 2)])
		self.assertEqual(feedback, [("c_l", chapters)])

	def test_cached_media_state_and_controls(self):
		engine, bridge = self.makeEngine(())
		engine.start()
		engine._stderrAvail(
			b'{"PLAYBACK_PLAY":{"sts":0}}\n'
			b'{"PLAYBACK_LENGTH":{"sts":0,"length":42.5}}\n'
			b'{"EPLAYER3_EXTENDED":{"trick":1}}\n'
			b'{"a_l":[{"id":7,"e":"A_AC3","n":"deu"}]}\n'
			b'{"a_c":{"id":7,"e":"A_AC3","n":"deu"}}\n'
			b'{"v_c":{"id":0,"e":"V_MPEG4/ISO/AVC","n":"","w":1920,"h":1080,"f":25,"p":1}}\n'
		)
		self.assertEqual(engine.length_ms, 42500)
		self.assertTrue(engine.can_wind)
		self.assertEqual(engine.current_audio_id, 7)
		self.assertEqual(engine.audio_tracks[0]["language"], "deu")
		self.assertEqual(bridge.video["width"], 1920)
		self.assertEqual(engine.selectAudioTrack(0), 0)
		self.assertEqual(engine.fastForward(-4), 0)
		self.assertEqual(engine.seekTo(13), 0)
		self.assertIn("a7\n", engine.console.writes)
		self.assertIn("b4\n", engine.console.writes)
		self.assertIn("gc13\n", engine.console.writes)

	def test_subtitles_are_only_player_messages(self):
		engine, bridge = self.makeEngine(())
		engine.start()
		self.assertFalse(hasattr(engine, "subtitle_path"))
		self.assertFalse(hasattr(engine, "discoverSubtitles"))
		engine._stderrAvail(b'{"s_a":{"s":0,"e":500,"t":"Ignored until enabled"}}\n{"J":{"ms":100}}\n')
		self.assertEqual(bridge.subtitles, [])


if __name__ == "__main__":
	unittest.main()