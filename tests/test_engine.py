import importlib
import os
import sys
import types
import unittest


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

	def execute(self, *argv):
		self.executed = argv
		return 0

	def running(self):
		return self.active

	def write(self, value):
		self.writes.append(value)

	def kill(self):
		self.active = False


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
			eServiceReference=object,
		)
		sys.modules["enigma"] = fake_enigma
		cls.engine_module = importlib.import_module("plugin.engine")

	def makeEngine(self, argv=("-u", "Agent; $(touch /tmp/no)")):
		bridge = FakeBridge()
		request = types.SimpleNamespace(url="https://example.test/live", argv=argv)
		engine = self.engine_module.PlayerEngine(bridge, request, console_factory=FakeConsole, timer_factory=FakeTimer)
		return engine, bridge

	def test_start_uses_exact_argument_vector(self):
		engine, bridge = self.makeEngine()
		self.assertEqual(engine.start(), 0)
		self.assertEqual(engine.console.executed, (
			"/usr/bin/exteplayer3", "https://example.test/live", "-u", "Agent; $(touch /tmp/no)"))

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
			self.assertEqual(engine.console.executed, ("/usr/bin/exteplayer3", url, *argv))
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