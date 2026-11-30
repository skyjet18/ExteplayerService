import base64
import gc
import importlib
import json
import os
import sys
import types
import unittest
import weakref
from unittest import mock


ROOT = os.path.dirname(os.path.dirname(__file__))
PLUGIN_SOURCE = os.path.join(ROOT, "src")
if PLUGIN_SOURCE not in sys.path:
	sys.path.insert(0, PLUGIN_SOURCE)


class FakeServiceReference:
	def __init__(self, service_type, flags, path):
		self.type = service_type
		self.flags = flags
		self.path = path
		self.data = [0] * 8
		self.name = ""

	def getData(self, index):
		return self.data[index]

	def setData(self, index, value):
		self.data[index] = value

	def getName(self):
		return self.name

	def setName(self, value):
		self.name = value

	def getPath(self):
		return self.path


class RequestApiTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		sys.modules["enigma"] = types.SimpleNamespace(eServiceReference=FakeServiceReference)
		sys.modules["plugin._native"] = types.SimpleNamespace(SERVICE_TYPE=7239)
		cls.api = importlib.import_module("plugin.api")

	def setUp(self):
		config_open = mock.patch("plugin.api.open", create=True, side_effect=FileNotFoundError)
		self.config_open = config_open.start()
		self.addCleanup(config_open.stop)

	def test_global_config_parsing_and_literal_values(self):
		self.config_open.side_effect = None
		self.config_open.return_value = mock.mock_open(read_data=(
			"\n  # comment\n  -u\tGlobal  Agent  \n-v\n"
			"-x $(touch /tmp/no); # literal\n-a 1\n-a 2\n")).return_value
		request = self.api.consumeRequest("/media/movie.ts")
		self.config_open.assert_called_once_with("/etc/exteplayer3.conf", encoding="utf-8")
		self.assertEqual(request.argv, (
			"-u", "Global  Agent", "-v", "-x", "$(touch /tmp/no); # literal",
			"-a", "1", "-a", "2"))

	def test_global_config_merges_all_request_forms_and_preserves_metadata(self):
		self.addCleanup(self.api.releaseControllerBySpace, "config-test")
		argv = ("-u", "", "-a", "3", "-v")
		ref = self.api.makeServiceReference("url", argv)
		controller = self.api.getController(ref)
		paths = (
			ref.getPath(), self.api.makeRequestUrl("url", argv),
			self.api.makeRequestUrl("url", argv, space="config-test"), "url")
		with mock.patch("plugin.api.open", mock.mock_open(
				read_data="-u Default\n-a 1\n-a 2\n-v\n-x value\n")):
			for path in paths:
				with self.subTest(path=path):
					request = self.api.consumeRequest(path)
					self.assertEqual(request.url, "url")
					expected = ("-u", "Default", "-a", "1", "-a", "2", "-v", "-x", "value")
					self.assertEqual(request.argv, expected if path == "url" else ("-x", "value") + argv)
					if path == ref.getPath():
						self.assertIs(request.controller, controller)
					elif request.space is not None:
						self.assertEqual(request.space, "config-test")
						self.assertIs(request.controller, self.api.getControllerBySpace("config-test"))
			self.assertIsNone(self.api.consumeRequest(ref.getPath()))

	def test_global_config_matches_exact_names_only(self):
		with mock.patch("plugin.api.open", mock.mock_open(read_data="-a 1\n-u Default\n")):
			argv = ("-abc", "-uAttached")
			request = self.api.consumeRequest(self.api.makeRequestUrl("url", argv))
			self.assertEqual(request.argv, ("-a", "1", "-u", "Default") + argv)

	def test_global_config_is_reloaded_at_consumption(self):
		ref = self.api.makeServiceReference("url")
		http_path = self.api.makeRequestUrl("url")
		self.api.setDebug(True)
		self.addCleanup(self.api.setDebug, False)
		for value, path in (("first", ref.getPath()), ("second", http_path), ("third", http_path)):
			with mock.patch("plugin.api.open", mock.mock_open(read_data="-u " + value)):
				request = self.api.consumeRequest(path)
				self.assertEqual(request.argv, ("-u", value))
				self.assertEqual(request.debug, path != ref.getPath())

	def test_sectioned_config_is_snapshotted_with_request(self):
		path = self.api.makeRequestUrl("url", ("-u", "Caller"))
		with mock.patch("plugin.api.open", mock.mock_open(read_data=(
				"-u Default\n[dirs]\n/first\n/second\n[env]\nNAME value with spaces\nEMPTY\n"
				"[parameters]\n-v\n"))):
			request = self.api.consumeRequest(path)
		self.assertEqual(request.argv, ("-v", "-u", "Caller"))
		self.assertEqual(request.directories, ("/first", "/second"))
		self.assertEqual(request.environment, (("NAME", "value with spaces"), ("EMPTY", "")))

	def test_invalid_section_discards_all_config(self):
		path = self.api.makeRequestUrl("url", ("-u", "Caller"))
		for content in ("-v\n[unknown]\n", "[env]\nBAD=NAME value\n", "[dirs]\n/path\0bad\n"):
			with self.subTest(content=content), mock.patch(
					"plugin.api.open", mock.mock_open(read_data=content)), mock.patch.object(
					self.api.traceback, "print_exc") as report:
				request = self.api.consumeRequest(path)
				self.assertEqual((request.argv, request.directories, request.environment),
					(("-u", "Caller"), (), ()))
				report.assert_called_once_with()

	def test_global_config_missing_file_is_silent(self):
		with mock.patch.object(self.api.traceback, "print_exc") as report:
			path = self.api.makeRequestUrl("url", ("-u", "Caller"))
			self.assertEqual(self.api.consumeRequest(path).argv, ("-u", "Caller"))
			report.assert_not_called()

	def test_global_config_errors_report_and_discard_partial_defaults(self):
		path = self.api.makeRequestUrl("url", ("-u", "Caller"))
		for content in ("-a 1\ninvalid value\n", "-a 1\n-x bad\0value\n", "-a 1\n--\n"):
			with self.subTest(content=content), mock.patch(
					"plugin.api.open", mock.mock_open(read_data=content)), mock.patch.object(
					self.api.traceback, "print_exc") as report:
				self.assertEqual(self.api.consumeRequest(path).argv, ("-u", "Caller"))
				report.assert_called_once_with()
		for error in (PermissionError("denied"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid")):
			with self.subTest(error=error), mock.patch(
					"plugin.api.open", side_effect=error), mock.patch.object(
					self.api.traceback, "print_exc") as report:
				self.assertEqual(self.api.consumeRequest(path).argv, ("-u", "Caller"))
				report.assert_called_once_with()
		with mock.patch("plugin.api.open", mock.mock_open()) as config_open, mock.patch.object(
				self.api.traceback, "print_exc") as report:
			config_open.return_value.__iter__.side_effect = OSError("read failed")
			self.assertEqual(self.api.consumeRequest(path).argv, ("-u", "Caller"))
			report.assert_called_once_with()

	def test_service_type_comes_from_native_module(self):
		package = importlib.import_module("plugin")
		ref = self.api.makeServiceReference("https://example.test/video")
		self.assertEqual(package.SERVICE_TYPE, 7239)
		self.assertEqual(ref.type, package.SERVICE_TYPE)
		self.api.consumeRequest(ref.getPath())

	def test_request_is_consumed_once(self):
		ref = self.api.makeServiceReference("https://example.test/video", ["-u", "Test Agent"])
		request = self.api.consumeRequest(ref.getPath())
		self.assertEqual(request.url, "https://example.test/video")
		self.assertEqual(request.argv, ("-u", "Test Agent"))
		self.assertFalse(request.debug)
		self.assertIsNone(self.api.consumeRequest(ref.getPath()))

	def test_debug_is_captured_per_request(self):
		self.api.setDebug(True)
		ref = self.api.makeServiceReference("https://example.test/debug")
		self.api.setDebug(False)
		self.assertTrue(self.api.consumeRequest(ref.getPath()).debug)

	def test_base_reference_identity_is_preserved(self):
		base_ref = FakeServiceReference(4097, 7, "original")
		base_ref.data = list(range(10, 18))
		base_ref.name = "Channel name"
		ref = self.api.makeServiceReference("https://example.test/live", base_ref=base_ref)
		self.assertEqual(ref.type, self.api.SERVICE_TYPE)
		self.assertEqual(ref.flags, 7)
		self.assertEqual(ref.data, list(range(10, 18)))
		self.assertEqual(ref.name, "Channel name")

	def test_arguments_are_validated(self):
		with self.assertRaises(TypeError):
			self.api.makeServiceReference("url", "-x value")
		with self.assertRaises(TypeError):
			self.api.makeServiceReference("url", [1])
		with self.assertRaises(ValueError):
			self.api.makeServiceReference("url", ["bad\0argument"])

	def test_direct_paths_are_preserved(self):
		paths = (
			"https://example.test/live?token=a%3Ab&name=some value",
			"http://example.test/live",
			"/media/hdd/movie with spaces.ts",
			"file:///media/hdd/movie.ts",
			"relative/movie.ts",
			"http://exteplayerservice.example/live",
			"http://exteplayerservice:80/live",
		)
		for path in paths:
			with self.subTest(path=path):
				request = self.api.consumeRequest(path)
				self.assertEqual(request.url, path)
				self.assertEqual(request.argv, ())

	def test_http_request_is_self_contained_and_reusable(self):
		url = "https://example.test/video?token=a%3Ab&title=\u017elu\u0165ou\u010dk\u00fd movie"
		argv = ["-u", "Agent; $(touch /tmp/no)", "", "\u010desky"]
		path = self.api.makeRequestUrl(url, iter(argv))
		self.assertTrue(path.startswith("http://exteplayerservice/"))
		encoded = path.split("http://exteplayerservice/", 1)[1]
		self.assertRegex(encoded, r"^[A-Za-z0-9_-]+$")
		payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
		self.assertEqual(json.loads(payload), {"url": url, "argv": argv})
		for unused in range(2):
			request = self.api.consumeRequest(path)
			self.assertEqual(request.url, url)
			self.assertEqual(request.argv, tuple(argv))

	def test_public_http_helper_defaults_to_no_arguments(self):
		package = importlib.import_module("plugin")
		self.assertIn("makeRequestUrl", package.__all__)
		request = self.api.consumeRequest(package.makeRequestUrl("/media/movie.ts"))
		self.assertEqual(request.url, "/media/movie.ts")
		self.assertEqual(request.argv, ())

	def test_http_request_with_space_round_trips(self):
		self.addCleanup(self.api.releaseControllerBySpace, "Living_room-2")
		path = self.api.makeRequestUrl("https://example.test/a%3Ab", ["-u", "Agent"], space="Living_room-2")
		self.assertTrue(path.startswith("http://exteplayerservice/Living_room-2/"))
		request = self.api.consumeRequest(path)
		self.assertEqual((request.url, request.argv, request.space),
			("https://example.test/a%3Ab", ("-u", "Agent"), "Living_room-2"))
		self.assertIs(request.controller, self.api.getControllerBySpace("Living_room-2"))
		self.assertEqual(self.api.makeRequestUrl("url", space=""), self.api.makeRequestUrl("url"))
		for space in ("invalid space", "path/part", "a%2fb", "\u010d"):
			with self.subTest(space=space), self.assertRaises(ValueError):
				self.api.makeRequestUrl("url", space=space)
		for path in ("http://exteplayerservice//abc", "http://exteplayerservice/a/b/c",
				"http://exteplayerservice/a/", "http://exteplayerservice/a%2fb/abc"):
			with self.subTest(path=path):
				self.assertIsNone(self.api.consumeRequest(path))

	def test_named_controller_public_api_and_retention(self):
		package = importlib.import_module("plugin")
		self.assertIn("getControllerBySpace", package.__all__)
		self.assertIn("releaseControllerBySpace", package.__all__)
		controller = package.getControllerBySpace("Living")
		self.addCleanup(package.releaseControllerBySpace, "Living")
		self.addCleanup(package.releaseControllerBySpace, "living")
		self.assertIs(package.getControllerBySpace("Living"), controller)
		self.assertIsNot(package.getControllerBySpace("living"), controller)
		self.assertEqual(controller.sendCommand("j"), -1)
		weak_controller = weakref.ref(controller)
		del controller
		gc.collect()
		self.assertIsNotNone(weak_controller())
		self.assertTrue(package.releaseControllerBySpace("Living"))
		self.assertFalse(package.releaseControllerBySpace("Living"))
		gc.collect()
		self.assertIsNone(weak_controller())

	def test_invalid_spaces_do_not_create_controllers(self):
		for space, error in ((None, TypeError), (1, TypeError), ("", ValueError),
				("bad/name", ValueError), ("bad space", ValueError), ("bad\0name", ValueError)):
			for function in (self.api.getControllerBySpace, self.api.releaseControllerBySpace):
				with self.subTest(space=space, function=function.__name__), self.assertRaises(error):
					function(space)
		self.assertIsNone(self.api.consumeRequest("http://exteplayerservice/Malformed/e30"))
		self.assertNotIn("Malformed", self.api._space_controllers)

	def test_stateless_requests_use_current_debug_setting(self):
		encoded = self.api.makeRequestUrl("https://example.test/live")
		try:
			for enabled in (True, False):
				self.api.setDebug(enabled)
				for path in (encoded, "/media/movie.ts"):
					self.assertEqual(self.api.consumeRequest(path).debug, enabled)
		finally:
			self.api.setDebug(False)

	def test_http_helper_validates_inputs(self):
		for url, argv, error in (
			("", (), ValueError),
			(None, (), TypeError),
			("bad\0url", (), ValueError),
			("url", "-x value", TypeError),
			("url", [1], TypeError),
			("url", ["bad\0argument"], ValueError),
		):
			with self.subTest(url=url, argv=argv):
				with self.assertRaises(error):
					self.api.makeRequestUrl(url, argv)

	def test_malformed_http_payloads_are_rejected(self):
		prefix = "http://exteplayerservice/"
		for encoded in ("", "!", "A", "e30=", "e30?query", "e30/extra", "e30#fragment", "+/8"):
			with self.subTest(encoded=encoded):
				self.assertIsNone(self.api.consumeRequest(prefix + encoded))
		payloads = [b"\xff", b"not json"]
		for data in (
			None, [], {}, {"url": "url"}, {"url": "url", "argv": [], "debug": True},
			{"url": "", "argv": []}, {"url": 1, "argv": []},
			{"url": "bad\0url", "argv": []}, {"url": "url", "argv": "-x value"},
			{"url": "url", "argv": None}, {"url": "url", "argv": [1]},
			{"url": "url", "argv": ["bad\0argument"]},
		):
			payloads.append(json.dumps(data).encode("utf-8"))
		for payload in payloads:
			with self.subTest(payload=payload):
				encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
				self.assertIsNone(self.api.consumeRequest(prefix + encoded))

	def test_invalid_paths_and_unknown_tokens_are_rejected(self):
		for path in (None, 1, "", "bad\0path", "exteplayerservice://", "exteplayerservice://unknown"):
			with self.subTest(path=path):
				self.assertIsNone(self.api.consumeRequest(path))
		self.config_open.assert_not_called()


	def test_controller_lookup_survives_request_consumption(self):
		package = importlib.import_module("plugin")
		self.assertIn("getController", package.__all__)
		ref = self.api.makeServiceReference("https://example.test/live")
		controller = package.getController(ref)
		request = self.api.consumeRequest(ref.getPath())
		self.assertIs(request.controller, controller)
		self.assertIs(self.api.getController(ref), controller)
		self.assertEqual(controller.sendCommand("j"), -1)
		self.assertIsNone(self.api.consumeRequest(ref.getPath()))

	def test_controllers_are_per_request_and_weakly_registered(self):
		first = self.api.makeServiceReference("url")
		second = self.api.makeServiceReference("url")
		controller = self.api.getController(first)
		self.assertIsNot(controller, self.api.getController(second))
		weak_controller = weakref.ref(controller)
		request = self.api.consumeRequest(first.getPath())
		del request, controller
		gc.collect()
		self.assertIsNone(weak_controller())
		self.assertIsNone(self.api.getController(first))
		self.api.consumeRequest(second.getPath())

	def test_non_token_requests_have_no_controller(self):
		for path in ("url", self.api.makeRequestUrl("url"), "exteplayerservice://unknown"):
			ref = FakeServiceReference(self.api.SERVICE_TYPE, 0, path)
			self.assertIsNone(self.api.getController(ref))
		self.assertIsNone(self.api.PlaybackRequest("url", (), False).controller)


	def test_controller_subscription_validation_and_duplicates(self):
		controller = self.api.PlayerController()
		feedback = []
		def callback(key, value):
			feedback.append((key, value))
		controller.subscribe("", callback)
		controller.subscribe("", callback)
		controller._notify("", {"answer": 42})
		self.assertEqual(feedback, [("", {"answer": 42})])
		controller.unsubscribe("", callback)
		controller.unsubscribe("", callback)
		controller._notify("", None)
		self.assertEqual(len(feedback), 1)
		with self.assertRaises(TypeError):
			controller.subscribe(1, callback)
		with self.assertRaises(TypeError):
			controller.subscribe("key", None)
		controller._detach()
		with self.assertRaises(RuntimeError):
			controller.subscribe("key", callback)
		self.assertEqual(controller.sendCommand("j"), -1)

	def test_controller_command_validation(self):
		controller = self.api.PlayerController()
		for command, error in ((None, TypeError), (b"j", TypeError), ("", ValueError), ("j\0", ValueError)):
			with self.subTest(command=command):
				with self.assertRaises(error):
					controller.sendCommand(command)


if __name__ == "__main__":
	unittest.main()