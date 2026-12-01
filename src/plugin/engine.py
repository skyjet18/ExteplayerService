import os
import signal
import traceback

from enigma import eConsoleAppContainer, eEnv, eTimer

from . import protocol
from .api import _registerSpaceEngine, _unregisterSpaceEngine
from .playerconfig import playerCommand, playerExecutable


# Native service destruction must not release the console before child reaping.
_closing_engines = set()


class PlayerEngine:
	POLL_INTERVAL_MS = 100
	STOP_TIMEOUT_MS = 3000

	def __init__(self, bridge, request, debug=False, console_factory=None, timer_factory=None):
		self.bridge = bridge
		self.request = request
		self.debug = bool(getattr(request, "debug", debug))
		self.console_factory = console_factory or eConsoleAppContainer
		self.timer_factory = timer_factory or eTimer
		self.console = None
		self.decoder = protocol.JsonLineDecoder()
		self.poll_timer = self.timer_factory()
		self.poll_timer.callback.append(self._poll)
		self.stop_timer = self.timer_factory()
		self.stop_timer.callback.append(self._forceStop)
		self.started = False
		self.paused = False
		self.stopping = False
		self.position_ms = None
		self.length_ms = None
		self.can_wind = False
		self.video = None
		self.audio_tracks = []
		self.current_audio_id = None
		self.subtitle_tracks = []
		self.current_subtitle_id = None
		self.cut_list = []
		self.subtitles_enabled = False
		self.subtitle_messages = []
		self.visible_subtitle = None
		self._closed = False
		self.controller = getattr(request, "controller", None)
		self.space = getattr(request, "space", None)
		if self.space is not None:
			_registerSpaceEngine(self.space, self)
		elif self.controller is not None:
			self.controller._attach(self)

	def start(self):
		if self._closed or self.console is not None:
			return -1
		executable = playerExecutable(getattr(self.request, "directories", ()),
			eEnv.resolve("$bindir/exteplayer3"))
		try:
			command = playerCommand(executable, getattr(self.request, "environment", ()),
				(self.request.url, *self.request.argv))
		except OSError:
			traceback.print_exc()
			self.bridge.emit("error")
			return -1
		self.console = self.console_factory()
		self.console.stderrAvail.append(self._stderrAvail)
		self.console.appClosed.append(self._appClosed)
		result = self.console.execute(*command)

		if result:
			self._detachConsole()
			self.bridge.emit("error")
			return -1
		return 0

	def stop(self):
		if self.console is None or self.stopping:
			return 0
		self.stopping = True
		self.poll_timer.stop()
		self._write(protocol.COMMAND_STOP)
		self.stop_timer.start(self.STOP_TIMEOUT_MS, True)
		return 0

	def close(self):
		self._detachController()
		self.poll_timer.stop()
		self.bridge = None
		if self.console is None:
			self.stop_timer.stop()
			return
		_closing_engines.add(self)
		self.stop()

	def pause(self):
		return self._write(protocol.COMMAND_PAUSE)

	def resume(self):
		return self._write(protocol.COMMAND_RESUME)

	def seekTo(self, seconds):
		self._resetSubtitleState()
		return self._write(protocol.seekAbsolute(seconds))

	def seekRelative(self, seconds):
		self._resetSubtitleState()
		return self._write(protocol.seekRelative(seconds))

	def fastForward(self, speed):
		if not self.can_wind:
			return -1
		return self._write(protocol.fastForward(speed))

	def selectAudioTrack(self, index):
		if index < 0 or index >= len(self.audio_tracks):
			return -1
		return self._write(protocol.audioSelect(self.audio_tracks[index]["id"]))

	def selectSubtitleTrack(self, index):
		if index < 0 or index >= len(self.subtitle_tracks):
			return -1
		self.subtitles_enabled = True
		self._resetSubtitleState()
		return self._write(protocol.subtitleSelect(self.subtitle_tracks[index]["id"]))

	def disableSubtitles(self):
		self.subtitles_enabled = False
		self._resetSubtitleState()
		return 0

	def _write(self, command):
		if self.console is None or not self.console.running():
			return -1
		self.console.write(command)
		return 0

	def _poll(self):
		if self._closed or self.stopping:
			return
		if self.started and not self.paused:
			self._write(protocol.COMMAND_POSITION)
		self._updateSubtitle()

	def _stderrAvail(self, data):
		for message in self.decoder.feed(data):
			self._handleMessage(message)

	def _handleMessage(self, message):
		for key, value in message.items():
			if self._closed or self.bridge is None:
				break
			try:
				self._handleValue(key, value)
			except (AttributeError, TypeError, ValueError, OverflowError):
				traceback.print_exc()
			if self.controller is not None:
				self.controller._notify(key, value)

	def _handleValue(self, key, value):
		if key == "PLAYBACK_PLAY" and self._success(value):
			if self.stopping:
				return
			self.started = True
			self.bridge.emit("start")
			if self._closed or self.stopping:
				return
			for command in (protocol.COMMAND_LENGTH, protocol.COMMAND_AUDIO_LIST,
					protocol.COMMAND_AUDIO_CURRENT, protocol.COMMAND_SUBTITLE_LIST,
					protocol.COMMAND_SUBTITLE_CURRENT, protocol.COMMAND_CHAPTER_LIST):
				self._write(command)
			self.poll_timer.start(self.POLL_INTERVAL_MS)
		elif key == "PLAYBACK_PAUSE" and self._success(value):
			self.paused = True
			self.bridge.emit("pause")
		elif key == "PLAYBACK_CONTINUE" and self._success(value):
			self.paused = False
			self.bridge.emit("resume")
		elif key == "PLAYBACK_LENGTH" and self._success(value):
			length_ms = int(float(value.get("length", 0)) * 1000)
			if length_ms != self.length_ms:
				need_update = True
			else:
				need_update = False
			self.length_ms = length_ms
			if need_update:
				self.bridge.emit("updated_info")
		elif key == "J":
			self.position_ms = int(value.get("ms", 0))
			self._updateSubtitle()
		elif key == "EPLAYER3_EXTENDED":
			self.can_wind = bool(value.get("trick"))
		elif key == "v_c":
			self.video = self._track(value)
			self.video.update(width=int(value.get("w", -1)), height=int(value.get("h", -1)),
				framerate=int(value.get("f", -1)), progressive=int(value.get("p", -1)))
			self.bridge.setVideo(self.video)
		elif key == "a_l" and isinstance(value, list):
			self.audio_tracks = [self._track(track) for track in value]
			self.bridge.emit("audio_tracks")
		elif key == "a_c":
			self.current_audio_id = value.get("id")
		elif key == "a_s" and self._success(value):
			self.current_audio_id = value.get("id")
		elif key == "s_l" and isinstance(value, list):
			self.subtitle_tracks = [self._track(track) for track in value]
			self.bridge.emit("subtitle_tracks")
		elif key == "c_l":
			if not isinstance(value, list):
				raise ValueError("Invalid chapter list: expected a list")
			starts = set()
			for chapter in value:
				if not isinstance(chapter, dict):
					raise ValueError("Invalid chapter: expected an object")
				start = chapter.get("s")
				if type(start) is not int or not 0 <= start <= ((1 << 63) - 1) // 90:
					raise ValueError("Invalid chapter start: expected non-negative integer milliseconds within PTS range")
				if start:
					starts.add(start)
			cut_list = [(start * 90, 2) for start in sorted(starts)]
			if cut_list != self.cut_list:
				self.cut_list = cut_list
				self.bridge.emit("cue_sheet")
		elif key == "s_c":
			self.current_subtitle_id = value.get("id")
		elif key == "s_s" and self._success(value):
			self.current_subtitle_id = value.get("id")
		elif key == "s_a" and isinstance(value, dict):
			self.subtitle_messages.append((int(value.get("s", 0)), int(value.get("e", 0)), str(value.get("t", ""))))
			self.subtitle_messages.sort(key=lambda item: item[0])
			self._updateSubtitle()
		elif key == "PLAYBACK_TRICK_END":
			self.bridge.emit("wind_end_backward" if int(value.get("dir", 0)) < 0 else "wind_end_forward")

	@staticmethod
	def _success(value):
		return isinstance(value, dict) and int(value.get("sts", -1)) == 0

	@staticmethod
	def _track(value):
		return {
			"id": int(value.get("id", -1)),
			"description": str(value.get("e", "")),
			"language": str(value.get("n", "")),
		}

	def _updateSubtitle(self):
		if not self.subtitles_enabled or self.position_ms is None or self.bridge is None:
			return
		delay_ms = self._subtitleDelayMs()
		position_ms = self.position_ms - delay_ms
		while self.subtitle_messages and self.subtitle_messages[0][1] < position_ms:
			self.subtitle_messages.pop(0)
		if not self.subtitle_messages:
			if self.visible_subtitle is not None:
				self.bridge.clearSubtitle()
				self.visible_subtitle = None
			return
		start_ms, end_ms, text = self.subtitle_messages[0]
		if start_ms <= position_ms <= end_ms and self.visible_subtitle != (start_ms, end_ms, text):
			self.visible_subtitle = (start_ms, end_ms, text)
			self.bridge.showSubtitle(text, max(1, end_ms - position_ms))

	def _subtitleDelayMs(self):
		try:
			from Components.config import config
			return int(config.subtitles.pango_subtitles_delay.value) // 90
		except (AttributeError, ImportError, TypeError, ValueError):
			return 0

	def _resetSubtitleState(self):
		self.subtitle_messages = []
		self.visible_subtitle = None
		if self.bridge is not None:
			self.bridge.clearSubtitle()

	def _forceStop(self):
		if self.console is not None and self.console.running():
			try:
				pid = self.console.getPID()
				if pid <= 0:
					raise ValueError("Cannot terminate player: invalid process ID %s" % pid)
				# Container.kill() closes the watchers before their waitpid() runs.
				os.killpg(pid, signal.SIGKILL)
			except (OSError, ValueError):
				traceback.print_exc()

	def _appClosed(self, retval):
		self.poll_timer.stop()
		self.stop_timer.stop()
		self.started = False
		self._detachConsole()
		if self.bridge is not None:
			self.bridge.emit("stop" if self.stopping or retval == 0 else "error")

	def _detachController(self):
		if self._closed:
			return
		self._closed = True
		if self.space is not None:
			_unregisterSpaceEngine(self.space, self)
		elif self.controller is not None:
			self.controller._detach()

	def _detachConsole(self):
		self._detachController()
		_closing_engines.discard(self)
		if self.console is None:
			return
		if self._stderrAvail in self.console.stderrAvail:
			self.console.stderrAvail.remove(self._stderrAvail)
		if self._appClosed in self.console.appClosed:
			self.console.appClosed.remove(self._appClosed)
		self.console = None