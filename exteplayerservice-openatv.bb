SUMMARY = "ExteplayerService Enigma2 system plugin"
DESCRIPTION = "Enigma2 service type 5003 backed by exteplayer3"
LICENSE = "GPL-2.0-only"
LIC_FILES_CHKSUM = "file://COPYING;md5=b234ee4d69f5fce4486a80fdaf4a4263"

PN = "exteplayerservice"
PV = "1.0+git${SRCPV}"

SRC_URI = "git://github.com/skyjet18/ExteplayerService.git;protocol=https;branch=main"
SRCREV = "${AUTOREV}"
S = "${WORKDIR}/git"

DEPENDS = "enigma2 python3"
RDEPENDS:${PN} = "enigma2"
PACKAGE_ARCH = "${MACHINE_ARCH}"

inherit autotools pkgconfig python3targetconfig

FILES:${PN} = "${libdir}/enigma2/python/Plugins/SystemPlugins/ExteplayerService"
