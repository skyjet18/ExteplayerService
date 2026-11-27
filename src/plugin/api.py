import base64
import json
import re
import traceback
import weakref
from dataclasses import dataclass, replace
from threading import RLock
from typing import Optional
from uuid import uuid4

from enigma import eServiceReference

from . import SERVICE_TYPE

_REQUEST_SCHEME = "exteplayerservice://"
_HTTP_REQUEST_SCHEME = "http://exteplayerservice/"
_request_lock = RLock()
_requests = {}
_controllers = weakref.WeakValueDictionary()
_space_controllers = {}
_space_engines = {}
_debug = False


class PlayerController:
	def __init__(self):
		self._engine = None
		self._closed = False
		self._subscriptions = {}

	def sendCommand(self, command):
		command = _validate_text(command, "command")
		if not command:
			raise ValueError("command must not be empty")
		engine = self._engine() if self._engine is not None else None
		if self._closed or engine is None or engine.stopping:
			return -1
		if not command.endswith("\n"):
			command += "\n"
		return engine._write(command)

	def subscribe(self, key, callback):
		if not isinstance(key, str):
			raise TypeError("key must be a string")
		if not callable(callback):
			raise TypeError("callback must be callable")
		if self._closed:
			raise RuntimeError("player controller is closed")
		callbacks = self._subscriptions.setdefault(key, [])
		if callback not in callbacks:
			callbacks.append(callback)

	def unsubscribe(self, key, callback):
		callbacks = self._subscriptions.get(key, [])
		if callback in callbacks:
			callbacks.remove(callback)
		if not callbacks:
			self._subscriptions.pop(key, None)

	def _attach(self, engine):
		if self._closed or self._engine is not None:
			raise RuntimeError("player controller is already attached or closed")
		self._engine = weakref.ref(engine)

	def _detach(self):
		self._closed = True
		self._engine = None
		self._subscriptions.clear()

	def _notify(self, key, value):
		for callback in tuple(self._subscriptions.get(key, ())):
			if self._closed:
				break
			if callback not in self._subscriptions.get(key, ()):
				continue
			try:
				callback(key, value)
			except Exception:
				traceback.print_exc()


class _SpaceController(PlayerController):
	def __init__(self):
		super().__init__()
		self._engines = weakref.WeakSet()

	def sendCommand(self, command):
		command = _validate_text(command, "command")
		if not command:
			raise ValueError("command must not be empty")
		if not command.endswith("\n"):
			command += "\n"
		result = -1
		for engine in tuple(self._engines):
			if self._closed:
				break
			if engine in self._engines and not engine.stopping and engine._write(command) == 0:
				result = 0
		return result

	def _attach(self, engine):
		if self._closed:
			raise RuntimeError("player controller is closed")
		self._engines.add(engine)

	def _detach(self, engine):
		self._engines.discard(engine)

	def _release(self):
		self._engines.clear()
		super()._detach()


@dataclass(frozen=True)
class PlaybackRequest:
	url: str
	argv: tuple
	debug: bool
	controller: Optional[PlayerController] = None
	space: Optional[str] = None


def setDebug(enabled):
	global _debug
	_debug = bool(enabled)


def _validate_text(value, name):
	if not isinstance(value, str):
		raise TypeError("%s must be a string" % name)
	if "\0" in value:
		raise ValueError("%s must not contain NUL" % name)
	return value


def _validate_space(space):
	space = _validate_text(space, "space")
	if not re.fullmatch(r"[A-Za-z0-9_-]+", space):
		raise ValueError("space must contain only letters, digits, underscore or hyphen")
	return space


def makeServiceReference(url, argv=(), base_ref=None, name=None):
	url = _validate_text(url, "url")
	if isinstance(argv, str):
		raise TypeError("argv must be an iterable of strings, not a string")
	argv = tuple(_validate_text(value, "argv item") for value in argv)
	if name is not None:
		name = _validate_text(name, "name")

	token = uuid4().hex
	path = _REQUEST_SCHEME + token
	flags = base_ref.flags if base_ref is not None else 0
	ref = eServiceReference(SERVICE_TYPE, flags, path)
	if base_ref is not None:
		for index in range(8):
			ref.setData(index, base_ref.getData(index))
		if name is None:
			name = base_ref.getName()
	if name:
		ref.setName(name)

	controller = PlayerController()
	with _request_lock:
		_requests[token] = PlaybackRequest(url, argv, _debug, controller)
		_controllers[token] = controller
	return ref


def getController(ref):
	path = ref.getPath()
	if not isinstance(path, str) or not path.startswith(_REQUEST_SCHEME):
		return None
	with _request_lock:
		return _controllers.get(path[len(_REQUEST_SCHEME):])


def getControllerBySpace(space):
	space = _validate_space(space)
	with _request_lock:
		controller = _space_controllers.get(space)
		if controller is None:
			controller = _SpaceController()
			_space_controllers[space] = controller
			for engine in tuple(_space_engines.get(space, ())):
				controller._attach(engine)
				engine.controller = controller
		return controller


def releaseControllerBySpace(space):
	space = _validate_space(space)
	with _request_lock:
		controller = _space_controllers.pop(space, None)
		if controller is None:
			return False
		for engine in tuple(_space_engines.get(space, ())):
			if engine.controller is controller:
				engine.controller = None
		controller._release()
		return True


def _registerSpaceEngine(space, engine):
	with _request_lock:
		engines = _space_engines.setdefault(space, weakref.WeakSet())
		engines.add(engine)
		controller = getControllerBySpace(space)
		controller._attach(engine)
		engine.controller = controller


def _unregisterSpaceEngine(space, engine):
	with _request_lock:
		engines = _space_engines.get(space)
		if engines is not None:
			engines.discard(engine)
			if not engines:
				_space_engines.pop(space, None)
		if engine.controller is not None:
			engine.controller._detach(engine)
			engine.controller = None


def makeRequestUrl(url, argv=(), space=None):
	space = _validate_text(space, "space") if space is not None else None
	if space:
		_validate_space(space)
	url = _validate_text(url, "url")
	if not url:
		raise ValueError("url must not be empty")
	if isinstance(argv, str):
		raise TypeError("argv must be an iterable of strings, not a string")
	argv = [_validate_text(value, "argv item") for value in argv]
	payload = json.dumps({"url": url, "argv": argv}, ensure_ascii=False, separators=(",", ":"))
	encoded = base64.urlsafe_b64encode(payload.encode("utf-8")).decode("ascii").rstrip("=")
	return _HTTP_REQUEST_SCHEME + (space + "/" if space else "") + encoded


def _withGlobalConfig(request):
	if request is None:
		return None
	argv = []
	try:
		with open("/etc/exteplayer3.conf", encoding="utf-8") as config:
			for line_number, line in enumerate(config, 1):
				line = line.strip()
				if not line or line.startswith("#"):
					continue
				parts = _validate_text(line, "config line %s" % line_number).split(None, 1)
				name = parts[0]
				if not name.startswith("-") or name in ("-", "--"):
					raise ValueError("invalid option name on config line %s" % line_number)
				if name not in request.argv:
					argv.extend(parts)
	except FileNotFoundError:
		return request
	except (OSError, ValueError):
		traceback.print_exc()
		return request
	return replace(request, argv=tuple(argv) + request.argv)


def consumeRequest(path):
	if not isinstance(path, str) or not path or "\0" in path:
		return None
	if path.startswith(_REQUEST_SCHEME):
		token = path[len(_REQUEST_SCHEME):]
		with _request_lock:
			request = _requests.pop(token, None)
		return _withGlobalConfig(request)
	if path.startswith(_HTTP_REQUEST_SCHEME):
		encoded = path[len(_HTTP_REQUEST_SCHEME):]
		space = None
		if "/" in encoded:
			space, encoded = encoded.split("/", 1)
			try:
				_validate_space(space)
			except (TypeError, ValueError):
				return None
		if not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
			return None
		try:
			payload = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
			data = json.loads(payload.decode("utf-8"))
			if not isinstance(data, dict) or set(data) != {"url", "argv"}:
				return None
			url = _validate_text(data["url"], "url")
			if not url or not isinstance(data["argv"], list):
				return None
			argv = tuple(_validate_text(value, "argv item") for value in data["argv"])
		except (TypeError, ValueError):
			return None
		controller = getControllerBySpace(space) if space is not None else None
		return _withGlobalConfig(PlaybackRequest(url, argv, _debug, controller, space))
	return _withGlobalConfig(PlaybackRequest(path, (), _debug))