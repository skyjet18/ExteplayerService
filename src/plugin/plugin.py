import json
import traceback
from os.path import isfile

from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.Label import Label
from Components.config import ConfigInteger, ConfigSelection, ConfigSubsection, ConfigText, ConfigYesNo, config, getConfigListEntry
from Plugins.Plugin import PluginDescriptor
from Screens.InfoBar import InfoBar, MoviePlayer
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from enigma import eConsoleAppContainer, eEnv

from . import _native  # noqa: F401 - loading the module registers the service
from .api import makeServiceReference, setDebug
from .playerconfig import CONFIG_PATH, OPTIONS, InvalidValue, PlayerConfig, parseConfig, playerCommand, playerExecutable, saveConfig


if not hasattr(config.plugins, "exteplayerservice"):
	config.plugins.exteplayerservice = ConfigSubsection()
config.plugins.exteplayerservice.debug = ConfigYesNo(default=False)
setDebug(config.plugins.exteplayerservice.debug.value)


class ExteplayerServiceSettings(Screen, ConfigListScreen):
	skin = """
		<screen name="ExteplayerServiceSettings" position="center,center" size="900,620" title="ExteplayerService">
			<widget name="status" position="20,15" size="860,55" font="Regular;24" valign="center" />
			<widget name="config" position="20,85" size="860,360" scrollbarMode="showOnDemand" />
			<widget name="description" position="20,460" size="860,95" font="Regular;20" />
			<widget name="help" position="20,570" size="860,35" font="Regular;20" />
		</screen>
	"""

	def __init__(self, session):
		Screen.__init__(self, session)
		self.read_error = None
		try:
			self.player_config = PlayerConfig.load()
			values = self.player_config.values()
		except (OSError, UnicodeError, ValueError) as error:
			traceback.print_exc()
			self.read_error = "Cannot read %s: %s" % (CONFIG_PATH, error)
			self.player_config = PlayerConfig()
			values = self.player_config.values()
		self.options = {}
		self.invalid_options = {}
		entries = [getConfigListEntry("Debug logging", config.plugins.exteplayerservice.debug,
			"Enable debug logging for subsequent playback requests.")]
		for option in OPTIONS:
			value = values[option.name]
			description = option.description
			if isinstance(value, InvalidValue):
				description += " Existing invalid/unsupported value: %r. Leave unchanged to preserve it." % value.text
				if option.kind == "integer":
					element = ConfigText(default=value.text, fixed_size=False)
				else:
					element = ConfigSelection(default="__keep__", choices=[
						("__keep__", "Keep existing invalid value")] + list(option.choices))
				self.invalid_options[option.name] = element.value
			elif option.kind == "integer":
				element = ConfigInteger(default=int(option.default),
					limits=(0, max(9999999999, int(value))))
				element.value = int(value)
			elif option.kind == "flag":
				element = ConfigYesNo(default=False)
				element.value = value == "1"
			else:
				element = ConfigSelection(default=option.default, choices=list(option.choices))
				element.value = value
			self.options[option.name] = element
			label = option.label + " (" + option.name + ")"
			if isinstance(value, InvalidValue):
				label += " [invalid]"
			entries.append(getConfigListEntry(label, element, description))
		ConfigListScreen.__init__(self, entries, session=session)
		self["status"] = Label("Checking exteplayer3...")
		self["description"] = Label("")
		self["help"] = Label("Green: save    Red: cancel")
		self["actions"] = ActionMap(["SetupActions", "ColorActions"], {
			"green": self.save,
			"save": self.save,
			"red": self.cancel,
			"cancel": self.cancel,
		}, -2)
		self.console = None
		self["config"].onSelectionChanged.append(self.selectionChanged)
		self.selectionChanged()
		self.onLayoutFinish.append(self.detectPlayer)
		if self.read_error is not None:
			self.onLayoutFinish.append(self.showReadError)

	def selectionChanged(self):
		entry = self["config"].getCurrent()
		self["description"].setText(entry[2] if entry and len(entry) > 2 else "")

	def showReadError(self):
		self.session.open(MessageBox, self.read_error, type=MessageBox.TYPE_ERROR)

	def detectPlayer(self):
		try:
			_, directories, environment = parseConfig(self.player_config.lines)
		except ValueError:
			traceback.print_exc()
			directories, environment = (), ()
		executable = playerExecutable(directories, eEnv.resolve("$bindir/exteplayer3"))
		if not isfile(executable):
			self["status"].setText("exteplayer3 is not installed")
			return
		try:
			command = playerCommand(executable, environment)
		except OSError as error:
			traceback.print_exc()
			self["status"].setText("Cannot start exteplayer3: %s" % error)
			return
		self.player_output = []
		self.console = eConsoleAppContainer()
		self.console.dataAvail.append(self.player_output.append)
		self.console.appClosed.append(self._playerDetectionClosed)
		result = self.console.execute(*command)
		if result:
			self._playerDetectionClosed(result)

	def _playerDetectionClosed(self, retval):
		self.console.dataAvail.remove(self.player_output.append)
		self.console.appClosed.remove(self._playerDetectionClosed)
		self.console = None
		self.playerDetected(b"".join(self.player_output).decode("utf-8", errors="replace"), retval, None)

	def playerDetected(self, output, retval, extra_args):
		version = None
		for line in output.splitlines():
			try:
				message = json.loads(line)
			except ValueError:
				continue
			value = message.get("EPLAYER3_EXTENDED", {})
			if "version" in value:
				version = value["version"]
				break
		text = "exteplayer3 is available"
		if version is not None:
			text += " (version %s)" % version
		elif retval:
			text += " (version unavailable)"
		self["status"].setText(text)

	def save(self):
		if self.read_error is not None:
			self.showReadError()
			return
		try:
			values = {}
			for option in OPTIONS:
				element = self.options[option.name]
				if option.name in self.invalid_options and element.value == self.invalid_options[option.name]:
					continue
				value = ("1" if element.value else "0") if option.kind == "flag" and isinstance(
					element, ConfigYesNo) else str(element.value)
				values[option.name] = option.normalize(value)
			saveConfig(values)
		except (OSError, ValueError) as error:
			traceback.print_exc()
			self.session.open(MessageBox, "Cannot save %s: %s" % (CONFIG_PATH, error),
				type=MessageBox.TYPE_ERROR)
			return
		config.plugins.exteplayerservice.debug.save()
		setDebug(config.plugins.exteplayerservice.debug.value)
		self.close()

	def cancel(self):
		config.plugins.exteplayerservice.debug.cancel()
		self.close()


class ExteplayerMoviePlayer(MoviePlayer):
	def __init__(self, session, service):
		MoviePlayer.__init__(self, session, service)
		self.skinName = ["ServiceAppPlayer", "MoviePlayer"]
		self.servicelist = InfoBar.instance and InfoBar.instance.servicelist


def openSettings(session, **kwargs):
	session.open(ExteplayerServiceSettings)


def playWithExteplayer(session, service, **kwargs):
	ref = makeServiceReference(service.getPath(), base_ref=service)
	session.open(ExteplayerMoviePlayer, service=ref)


def Plugins(**kwargs):
	return [
		PluginDescriptor(
			name="ExteplayerService",
			description="External exteplayer3 service",
			where=PluginDescriptor.WHERE_PLUGINMENU,
			fnc=openSettings,
		),
		PluginDescriptor(
			name="Play with ExteplayerService",
			description="Play the selected item with exteplayer3",
			where=PluginDescriptor.WHERE_MOVIELIST,
			fnc=playWithExteplayer,
		),
	]