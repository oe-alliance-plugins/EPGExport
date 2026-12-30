# EPGExport: exports the EPG of the box as XMLTV files, (c) gutemine 2019, GPLv3
# Loaded at the start of enigma2: only the settings and the entries for menu and start. The rest is in the other modules.
from time import mktime

from Components.config import ConfigClock, ConfigInteger, ConfigIP, ConfigSelection, ConfigSubList, ConfigSubsection, ConfigText, ConfigYesNo, config
from Plugins.Plugin import PluginDescriptor

from . import _

config.plugins.epgexport = ConfigSubsection()
config.plugins.epgexport.compression = ConfigSelection(default="xz", choices=[("none", "xml"), ("xz", "xml.xz"), ("gz", "xml.gz")])
config.plugins.epgexport.epgexport = ConfigSelection(default="volatile", choices=[
	("etc", "/etc/epgexport"),
	("volatile", "/tmp/epgexport"),
	("data", "/data/epgexport"),
	("hdd", "/media/hdd/epgexport"),
	("usb", "/media/usb/epgexport"),
	("sdcard", "/media/sdcard/epgexport")
])
config.plugins.epgexport.channelid = ConfigSelection(default="name", choices=[  # Examples say more than names.
	("name", "Das Erste HD"),
	("names", "DasErsteHD"),
	("nameslow", "daserstehd"),
	("nameslang", "DasErsteHD.de"),
	("nameslowlang", "daserstehd.de"),
	("number", "%s %s" % (_("Channel"), _("Number"))),
	("xml", _("Custom (%s)") % "custom.channels.xml")
])
config.plugins.epgexport.iptv = ConfigYesNo(default=False)
config.plugins.epgexport.server = ConfigSelection(default="none", choices=[("none", _("disabled")), ("ip", _("IP Address")), ("name", _("Hostname"))])
config.plugins.epgexport.ip = ConfigIP(default=[192, 168, 0, 100])
config.plugins.epgexport.hostname = ConfigText(default="localhost", fixed_size=False)
config.plugins.epgexport.webinterface = ConfigYesNo(default=False)
config.plugins.epgexport.port = ConfigInteger(default=4444, limits=(4000, 4999))
config.plugins.epgexport.days = ConfigSelection(default="5", choices=[(str(x), str(x)) for x in range(1, 31)])
config.plugins.epgexport.reload = ConfigSelection(default="0", choices=[("0", _("always"))] + [(str(x), str(x)) for x in range(1, 25)])
config.plugins.epgexport.hours = ConfigSelection(default="0", choices=[("0", _("disabled")), ("1", _("every hour")), ("2", _("every 2 hours")), ("6", _("every 6 hours")), ("12", _("every 12 hours")), ("24", _("daily"))])
config.plugins.epgexport.wakeup = ConfigClock(default=mktime((2000, 1, 1, 6, 45, 0, 0, 0, -1)))
config.plugins.epgexport.outdated = ConfigSelection(default="0", choices=[("0", _("none"))] + [(str(x), str(x)) for x in range(1, 8)])
config.plugins.epgexport.selection = ConfigText(default="", fixed_size=False)  # File names of the bouquets, separated by "|".
config.plugins.epgexport.bouquets = ConfigSubList()  # Up to version 1.5: choice by list position, only read once to take it over.


def applySettings():
	# The modules are only loaded when a function is in use.
	if config.plugins.epgexport.bouquets.stored_values and not config.plugins.epgexport.selection.value:
		from .exporter import epgExporter
		epgExporter.takeOverSelection()
	if config.plugins.epgexport.hours.value != "0":
		from .exporter import epgExportTimer
		epgExportTimer.update()
	if config.plugins.epgexport.webinterface.value:
		from .webserver import webServer
		webServer.update()


def sessionstart(reason, session=None, **kwargs):
	if reason == 0 and session is not None:
		applySettings()


def main(session, **kwargs):
	from .ui import EPGExportSetup  # Only loaded when the plugin is opened, not at the start of enigma2.

	session.open(EPGExportSetup)


def Plugins(**kwargs):
	return [
		PluginDescriptor(name="EPG Export", description=_("Export EPG as XML"), where=PluginDescriptor.WHERE_PLUGINMENU, icon="plugin.png", fnc=main),
		PluginDescriptor(where=PluginDescriptor.WHERE_SESSIONSTART, fnc=sessionstart)
	]
