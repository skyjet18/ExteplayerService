SERVICE_TYPE = 5002


def makeServiceReference(*args, **kwargs):
	from .api import makeServiceReference as make_reference
	return make_reference(*args, **kwargs)


def makeRequestUrl(*args, **kwargs):
	from .api import makeRequestUrl as make_url
	return make_url(*args, **kwargs)


__all__ = ("SERVICE_TYPE", "makeServiceReference", "makeRequestUrl")