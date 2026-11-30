import io
import os
import re
import stat
import tempfile
from typing import NamedTuple


CONFIG_PATH = "/etc/exteplayer3.conf"
_ON_OFF = (("0", "Disabled"), ("1", "Enabled"))


class PlayerOption(NamedTuple):
	name: str
	label: str
	description: str
	default: str = "0"
	kind: str = "flag"
	choices: tuple = _ON_OFF

	def normalize(self, value):
		if self.kind == "integer":
			if not re.fullmatch(r"[0-9]+", value):
				raise ValueError("%s must be a non-negative integer" % self.label)
			return str(int(value))
		if value not in dict(self.choices):
			raise ValueError("Invalid value for %s" % self.label)
		return value

	def read(self, parts):
		if self.kind == "flag":
			if len(parts) != 1:
				raise ValueError("%s takes no value" % self.name)
			return "1"
		if len(parts) != 2:
			raise ValueError("%s requires a value" % self.name)
		return self.normalize(parts[1])


OPTIONS = (
	PlayerOption("-b", "DVB output buffer (MB)", "Linux DVB output buffer size in MB.",
		kind="integer"),
	PlayerOption("-a", "AAC software decoding",
		"Select software decoding for AAC, AAC LATM, both, or neither.",
		kind="selection", choices=(("0", "None"), ("1", "AAC"), ("2", "AAC LATM"), ("3", "Both"))),
	PlayerOption("-j", "AAC/DTS PTS dejitter (ms)",
		"AAC/DTS PTS dejitter threshold in milliseconds. 0 disables dejitter.",
		default="200", kind="integer"),
	PlayerOption("-Q", "HLS/DASH quality", "Select automatic, lowest, or highest HLS/DASH quality.",
		kind="selection", choices=(("0", "Auto"), ("1", "Lowest"), ("2", "Highest"))),
	PlayerOption("-D", "Default HLS audio only", "Keep only default HLS audio renditions.",
		kind="selection"),
	PlayerOption("-M", "H.264 resolution limit", "Automatic H.264 resolution limit. 0x0 disables the limit.",
		default="0x0", kind="selection", choices=(("0x0", "Disabled"), ("1280x720", "720p"),
			("1920x1080", "1080p"), ("2560x1440", "1440p"))),
	PlayerOption("-e", "EAC3 software decoding", "Decode EAC3 audio in software."),
	PlayerOption("-3", "AC3 software decoding", "Decode AC3 audio in software."),
	PlayerOption("-d", "DTS software decoding", "Decode DTS audio in software."),
	PlayerOption("-m", "MP3 software decoding", "Decode MP3 audio in software."),
	PlayerOption("-A", "AMR software decoding", "Decode AMR audio in software.", kind="selection"),
	PlayerOption("-V", "VORBIS software decoding", "Decode VORBIS audio in software.", kind="selection"),
	PlayerOption("-U", "OPUS software decoding", "Decode OPUS audio in software.", kind="selection"),
	PlayerOption("-w", "WMA software decoding", "Decode WMA2 and WMA/PRO audio in software."),
	PlayerOption("-l", "LPCM injection", "Use LPCM for software-decoder injection instead of WAV PCM."),
	PlayerOption("-s", "Stereo downmix", "Downmix software-decoded audio to stereo."),
	PlayerOption("-r", "Direct PCM injection",
		"Send PCM tracks directly to the PCM writer without software decoding or resampling."),
	PlayerOption("--dts-ac3", "DTS to AC3 5.1", "Transcode DTS to AC3 5.1. Also usable with -d."),
	PlayerOption("--truehd-ac3", "TrueHD/MLP to AC3 5.1", "Transcode TrueHD/MLP to AC3 5.1."),
	PlayerOption("--dts-eac3", "DTS to E-AC-3 5.1", "Transcode DTS to E-AC-3 5.1."),
	PlayerOption("--truehd-eac3", "TrueHD/MLP to E-AC-3 5.1", "Transcode TrueHD/MLP to E-AC-3 5.1."),
	PlayerOption("--heaac-aaclc", "HE-AAC to AAC-LC",
		"Transcode HE-AAC to AAC-LC. Does not apply to AAC decoded in software."),
	PlayerOption("-4", "FLV-to-MPEG4 converter", "Enable the FLV-to-MPEG4 converter.", kind="selection"),
	PlayerOption("-T", "HTTP timeout (ms)", "HTTP timeout in milliseconds.",
		default="10000", kind="integer"),
	PlayerOption("-n", "RTMP implementation", "Force the RTMP protocol implementation.",
		kind="selection", choices=(("0", "Auto"), ("1", "Native/FFmpeg"), ("2", "librtmp"))),
)
_OPTIONS_BY_NAME = {option.name: option for option in OPTIONS}
_SECTIONS = frozenset(("parameters", "dirs", "env"))


def sectionLines(lines):
	section = "parameters"
	for line_number, line in enumerate(lines, 1):
		text = line.rstrip("\r\n")
		if text.startswith("[") or text.lstrip().startswith("["):
			match = re.fullmatch(r"\[([^\[\]]+)\]", text)
			if match is None or match.group(1) not in _SECTIONS:
				raise ValueError("invalid section on config line %s" % line_number)
			section = match.group(1)
			yield section, line_number, line, True
		else:
			yield section, line_number, line, False


def parseConfigLine(line, line_number):
	line = line.strip()
	if not line or line.startswith("#"):
		return ()
	if "\0" in line:
		raise ValueError("config line %s must not contain NUL" % line_number)
	parts = tuple(line.split(None, 1))
	if not parts[0].startswith("-") or parts[0] in ("-", "--"):
		raise ValueError("invalid option name on config line %s" % line_number)
	return parts


def parseConfig(lines):
	parameters = []
	directories = []
	environment = {}
	for section, line_number, line, header in sectionLines(lines):
		if header:
			continue
		text = line.strip()
		if not text or text.startswith("#"):
			continue
		if "\0" in text:
			raise ValueError("config line %s must not contain NUL" % line_number)
		if section == "parameters":
			parameters.append(parseConfigLine(line, line_number))
		elif section == "dirs":
			directories.append(text)
		else:
			parts = text.split(None, 1)
			if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", parts[0]):
				raise ValueError("invalid environment name on config line %s" % line_number)
			environment[parts[0]] = parts[1] if len(parts) == 2 else ""
	return tuple(parameters), tuple(directories), tuple(environment.items())


def playerExecutable(directories, fallback):
	for directory in directories:
		path = os.path.abspath(os.path.join(directory, "exteplayer3"))
		if os.path.isfile(path) and os.access(path, os.X_OK):
			return path
	return fallback


def playerCommand(executable, environment, arguments=()):
	if environment:
		env = "/usr/bin/env"
		if not os.path.isfile(env) or not os.access(env, os.X_OK):
			raise OSError("%s is required for exteplayer3 environment overrides" % env)
		if "=" in executable:
			raise OSError("exteplayer3 path cannot contain '=' when environment overrides are set")
		return (env, env, *(name + "=" + value for name, value in environment), executable, *arguments)
	return (executable, executable, *arguments)


class InvalidValue(NamedTuple):
	text: str


class PlayerConfig:
	def __init__(self, text=""):
		self.text = text
		self.lines = list(io.StringIO(text, newline=""))

	@classmethod
	def load(cls, path=CONFIG_PATH):
		try:
			with open(path, encoding="utf-8", newline="") as config:
				return cls(config.read())
		except FileNotFoundError:
			return cls()

	def values(self):
		values = {option.name: option.default for option in OPTIONS}
		for section, line_number, line, header in sectionLines(self.lines):
			if header or section != "parameters":
				continue
			parts = line.strip().split(None, 1)
			if not parts or parts[0] not in _OPTIONS_BY_NAME:
				continue
			option = _OPTIONS_BY_NAME[parts[0]]
			try:
				values[option.name] = option.read(parseConfigLine(line, line_number))
			except ValueError:
				values[option.name] = InvalidValue(parts[1] if len(parts) == 2 else "")
		return values

	def merge(self, values):
		values = {name: _OPTIONS_BY_NAME[name].normalize(value) for name, value in values.items()}
		lines = []
		section = "parameters"
		for section, _, line, header in sectionLines(self.lines):
			parts = line.strip().split(None, 1)
			if header or section != "parameters" or not parts or parts[0] not in values:
				lines.append(line)
		newline = "\r\n" if self.text.split("\n", 1)[0].endswith("\r") else "\n"
		additions = []
		for option in OPTIONS:
			value = values.get(option.name, option.default)
			if value == option.default:
				continue
			additions.append(option.name + ("" if option.kind == "flag" else " " + value) + newline)
		if additions:
			if lines and not lines[-1].endswith(("\r", "\n")):
				lines.append(newline)
			if section != "parameters":
				lines.append("[parameters]" + newline)
			lines.extend(additions)
		return "".join(lines)


def saveConfig(values, path=CONFIG_PATH):
	# Resolve symlinks so atomic replacement updates the target, not the link.
	path = os.path.realpath(path)
	current = PlayerConfig.load(path)
	text = current.merge(values)
	if text == current.text:
		return
	try:
		mode = stat.S_IMODE(os.stat(path).st_mode)
	except FileNotFoundError:
		mode = 0o644
	temporary = None
	try:
		with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="",
				dir=os.path.dirname(path), prefix=".exteplayer3.conf.", delete=False) as config:
			temporary = config.name
			os.fchmod(config.fileno(), mode)
			config.write(text)
			config.flush()
			os.fsync(config.fileno())
		os.replace(temporary, path)
		temporary = None
	finally:
		if temporary is not None:
			os.unlink(temporary)
