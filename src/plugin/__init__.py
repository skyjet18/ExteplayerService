SERVICE_TYPE = 5002


def makeServiceReference(*args, **kwargs):
	from .api import makeServiceReference as make_reference
	return make_reference(*args, **kwargs)


def makeRequestUrl(*args, **kwargs):
	from .api import makeRequestUrl as make_url
	return make_url(*args, **kwargs)


def getController(*args, **kwargs):
	from .api import getController as get_controller
	return get_controller(*args, **kwargs)


def getControllerBySpace(*args, **kwargs):
	from .api import getControllerBySpace as get_controller
	return get_controller(*args, **kwargs)


def releaseControllerBySpace(*args, **kwargs):
	from .api import releaseControllerBySpace as release_controller
	return release_controller(*args, **kwargs)


__all__ = ("SERVICE_TYPE", "makeServiceReference", "makeRequestUrl", "getController",
	"getControllerBySpace", "releaseControllerBySpace")