from dataclasses import dataclass
from threading import RLock
from uuid import uuid4

from enigma import eServiceReference


SERVICE_TYPE = 5002
_REQUEST_SCHEME = "exteplayerservice://"
_request_lock = RLock()
_requests = {}
_debug = False


@dataclass(frozen=True)
class PlaybackRequest:
	url: str
	argv: tuple
	debug: bool


def setDebug(enabled):
	global _debug
	_debug = bool(enabled)


def _validate_text(value, name):
	if not isinstance(value, str):
		raise TypeError("%s must be a string" % name)
	if "\0" in value:
		raise ValueError("%s must not contain NUL" % name)
	return value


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

	with _request_lock:
		_requests[token] = PlaybackRequest(url, argv, _debug)
	return ref


def consumeRequest(path):
	if not isinstance(path, str) or not path.startswith(_REQUEST_SCHEME):
		return None
	token = path[len(_REQUEST_SCHEME):]
	with _request_lock:
		return _requests.pop(token, None)