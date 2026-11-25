AC_INIT([exteplayerservice], [0.1.0])
AM_INIT_AUTOMAKE([foreign no-define subdir-objects])
AC_CONFIG_SRCDIR([src/native/service.cpp])
AC_CONFIG_HEADERS([config.h])
AC_CONFIG_MACRO_DIR([m4])
LT_INIT

AC_PROG_CXX
AC_LANG([C++])
AM_PATH_PYTHON([3])
AC_ARG_VAR([PYTHON_CONFIG], [path to the target Python configuration helper])
AC_PATH_PROGS([PYTHON_CONFIG], [python3-config python-config], [no])
AS_IF([test "x$PYTHON_CONFIG" = "xno"], [AC_MSG_ERROR([python3-config or python-config is required])])
PYTHON_CPPFLAGS=`$PYTHON_CONFIG --includes`
PYTHON_LIBS=`$PYTHON_CONFIG --embed --ldflags 2>/dev/null || $PYTHON_CONFIG --ldflags`
AC_SUBST([PYTHON_CPPFLAGS])
AC_SUBST([PYTHON_LIBS])

AC_ARG_VAR([PKG_CONFIG], [path to the target pkg-config tool])
AC_PATH_TOOL([PKG_CONFIG], [pkg-config], [no])
AS_IF([test "x$PKG_CONFIG" = "xno"], [AC_MSG_ERROR([pkg-config is required])])
AC_MSG_CHECKING([for Enigma2 compiler flags])
ENIGMA2_CFLAGS=`$PKG_CONFIG --cflags enigma2 2>/dev/null`
AS_IF([test $? -ne 0], [AC_MSG_ERROR([enigma2.pc was not found])])
ENIGMA2_LIBS=`$PKG_CONFIG --libs enigma2 2>/dev/null`
AS_IF([test $? -ne 0], [AC_MSG_ERROR([unable to read Enigma2 linker flags])])
AC_MSG_RESULT([$ENIGMA2_CFLAGS])
AC_SUBST([ENIGMA2_CFLAGS])
AC_SUBST([ENIGMA2_LIBS])

AC_CHECK_HEADER([enigma2/lib/dvb/lowlevel/mhw.h],
	[AC_DEFINE([HAVE_EPG], [1], [Build EPG support])], [])

save_CXXFLAGS="$CXXFLAGS"
CXXFLAGS="$PYTHON_CPPFLAGS $ENIGMA2_CFLAGS $CXXFLAGS"
AC_MSG_CHECKING([whether iPlayableService::setTarget accepts noaudio])
AC_COMPILE_IFELSE([
	AC_LANG_PROGRAM([[#include <enigma2/lib/service/iservice.h>]], [[
		RESULT (iPlayableService::*method)(int, bool) = &iPlayableService::setTarget;
		(void)method;
	]])
], [
	AC_MSG_RESULT([yes])
	AC_DEFINE([OPENPLI_ISERVICE_VERSION], [2], [iPlayableService interface version])
], [
	AC_MSG_RESULT([no])
	AC_DEFINE([OPENPLI_ISERVICE_VERSION], [1], [iPlayableService interface version])
])
CXXFLAGS="$save_CXXFLAGS"

AC_CONFIG_FILES([
	Makefile
	src/Makefile
])
AC_OUTPUT