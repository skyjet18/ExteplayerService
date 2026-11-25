SERVICE_TYPE = 5002


def makeServiceReference(*args, **kwargs):
	from .api import makeServiceReference as make_reference
	return make_reference(*args, **kwargs)

__all__ = ("SERVICE_TYPE", "makeServiceReference")