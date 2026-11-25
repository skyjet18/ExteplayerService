import json
from os.path import isfile

from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.Console import Console
from Components.Label import Label
from Components.config import ConfigSubsection, ConfigYesNo, config, getConfigListEntry
from Plugins.Plugin import PluginDescriptor
from Screens.InfoBar import InfoBar, MoviePlayer
from Screens.Screen import Screen
from enigma import eEnv

from . import _native  # noqa: F401 - loading the module registers service type 5002
from .api import makeServiceReference, setDebug


if not hasattr(config.plugins, "exteplayerservice"):
	config.plugins.exteplayerservice = ConfigSubsection()
config.plugins.exteplayerservice.debug = ConfigYesNo(default=False)
setDebug(config.plugins.exteplayerservice.debug.value)


class ExteplayerServiceSettings(Screen, ConfigListScreen):
	skin = """
		<screen name="ExteplayerServiceSettings" position="center,center" size="760,300" title="ExteplayerService">
			<widget name="status" position="20,20" size="720,80" font="Regular;24" valign="center" />
			<widget name="config" position="20,115" size="720,100" scrollbarMode="showOnDemand" />
			<widget name="help" position="20,235" size="720,45" font="Regular;20" />
		</screen>
	"""

	def __init__(self, session):
		Screen.__init__(self, session)
		ConfigListScreen.__init__(self, [getConfigListEntry("Debug logging", config.plugins.exteplayerservice.debug)])
		self["status"] = Label("Checking exteplayer3...")
		self["help"] = Label("Green: save    Red: cancel")
		self["actions"] = ActionMap(["SetupActions", "ColorActions"], {
			"green": self.save,
			"save": self.save,
			"red": self.cancel,
			"cancel": self.cancel,
		}, -2)
		self.console = None
		self.onLayoutFinish.append(self.detectPlayer)

	def detectPlayer(self):
		executable = eEnv.resolve("$bindir/exteplayer3")
		if not isfile(executable):
			self["status"].setText("exteplayer3 is not installed")
			return
		self.console = Console()
		self.console.ePopen([executable], self.playerDetected)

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
		config.plugins.exteplayerservice.debug.save()
		setDebug(config.plugins.exteplayerservice.debug.value)
		self.close()

	def cancel(self):
		config.plugins.exteplayerservice.debug.cancel()
		self.close()


class ExteplayerMoviePlayer(MoviePlayer):
	def __init__(self, session, service):
		MoviePlayer.__init__(self, session, service)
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