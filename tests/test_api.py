import importlib
import os
import sys
import types
import unittest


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
		cls.api = importlib.import_module("plugin.api")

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


if __name__ == "__main__":
	unittest.main()