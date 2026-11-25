import os
import sys
import unittest


ROOT = os.path.dirname(os.path.dirname(__file__))
PLUGIN_SOURCE = os.path.join(ROOT, "src")
if PLUGIN_SOURCE not in sys.path:
	sys.path.insert(0, PLUGIN_SOURCE)

from plugin.protocol import JsonLineDecoder, fastForward


class ProtocolTest(unittest.TestCase):
	def test_fragmented_and_multiple_messages(self):
		decoder = JsonLineDecoder()
		self.assertEqual(decoder.feed(b'{"J":{"ms":12'), [])
		self.assertEqual(decoder.feed(b'34}}\ninvalid\n{"a_l":[]}\n'), [
			{"J": {"ms": 1234}},
			{"a_l": []},
		])

	def test_fast_forward_commands(self):
		self.assertEqual(fastForward(4), "f4\n")
		self.assertEqual(fastForward(-8), "b8\n")


if __name__ == "__main__":
	unittest.main()