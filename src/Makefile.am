plugindir = $(libdir)/enigma2/python/Plugins/SystemPlugins/ExteplayerService

plugin_LTLIBRARIES = _native.la
_native_la_SOURCES = native/service.cpp
_native_la_CPPFLAGS = $(PYTHON_CPPFLAGS) $(ENIGMA2_CFLAGS) -I$(top_builddir)
_native_la_CXXFLAGS = -Wall -Wextra -std=c++11
_native_la_LDFLAGS = $(PYTHON_LIBS) $(ENIGMA2_LIBS) -avoid-version -module -shared

plugin_PYTHON = \
	plugin/__init__.py \
	plugin/api.py \
	plugin/playerconfig.py \
	plugin/engine.py \
	plugin/protocol.py \
	plugin/plugin.py

check-local:
	PYTHONPATH=$(top_srcdir)/src $(PYTHON) -m unittest discover -s $(top_srcdir)/tests -v