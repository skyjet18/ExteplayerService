import json


COMMAND_STOP = "q\n"
COMMAND_PAUSE = "p\n"
COMMAND_RESUME = "c\n"
COMMAND_LENGTH = "l\n"
COMMAND_POSITION = "j\n"
COMMAND_AUDIO_LIST = "al\n"
COMMAND_AUDIO_CURRENT = "ac\n"
COMMAND_SUBTITLE_LIST = "sl\n"
COMMAND_SUBTITLE_CURRENT = "sc\n"
COMMAND_CHAPTER_LIST = "cl\n"


def audioSelect(track_id):
	return "a%d\n" % track_id


def subtitleSelect(track_id):
	return "s%d\n" % track_id


def seekAbsolute(seconds):
	return "gc%d\n" % seconds


def seekRelative(seconds):
	return "kc%d\n" % seconds


def fastForward(speed):
	return "%s%d\n" % (("b", -speed) if speed < 0 else ("f", speed))


class JsonLineDecoder:
	def __init__(self):
		self.buffer = b""

	def feed(self, data):
		if isinstance(data, str):
			data = data.encode("utf-8")
		self.buffer += data
		messages = []
		while b"\n" in self.buffer:
			line, self.buffer = self.buffer.split(b"\n", 1)
			line = line.strip()
			if not line:
				continue
			try:
				message = json.loads(line.decode("utf-8", "replace"))
			except (TypeError, ValueError):
				continue
			if isinstance(message, dict) and message:
				messages.append(message)
		return messages