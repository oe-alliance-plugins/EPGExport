from os.path import join

from Components.ActionMap import HelpableActionMap
from Components.Label import Label
from Components.Sources.StaticText import StaticText
from Screens.HelpMenu import HelpableScreen
from Screens.Screen import Screen

from . import PLUGINPATH, _, __version__
from .exporter import epgExporter
from .webserver import webServer


class EPGExportAbout(Screen, HelpableScreen):
	"""Version, license, authors and addresses. For skinners: title, names and values are labels, key_red is a source."""

	skin = f"""
	<screen name="EPGExportAbout" position="center,center" size="760,426" resolution="1280,720" flags="wfNoBorder" backgroundColor="#00101a26">
		<eLabel position="20,76" size="720,288" backgroundColor="#001c2a3a" cornerRadius="8" zPosition="0" />
		<ePixmap pixmap="{join(PLUGINPATH, "plugin.png")}" position="24,19" size="100,40" alphatest="blend" scale="1" zPosition="2" />
		<widget name="title" position="140,16" size="596,46" font="Regular;30" foregroundColor="#00ffffff" backgroundColor="#00101a26" valign="center" noWrap="1" transparent="1" zPosition="2" />
		<widget name="names" position="40,90" size="216,260" font="Regular;21" foregroundColor="#0090a4b8" backgroundColor="#001c2a3a" noWrap="1" transparent="1" zPosition="2" />
		<widget name="values" position="264,90" size="460,260" font="Regular;21" foregroundColor="#00ffffff" backgroundColor="#001c2a3a" noWrap="1" transparent="1" zPosition="2" />
		<eLabel position="24,382" size="5,26" backgroundColor="#00d02020" zPosition="1" />
		<widget source="key_red" render="Label" position="35,382" size="246,26" font="Regular;18" foregroundColor="#00ffffff" backgroundColor="#00101a26" valign="center" noWrap="1" transparent="1" zPosition="2" />
	</screen>"""

	def __init__(self, session):
		Screen.__init__(self, session)
		HelpableScreen.__init__(self)
		title = _("About EPG Export")
		self.setTitle(title)
		address = webServer.getLocalIP() if webServer.portNumber else None
		lines = (
			(_("Version"), __version__),
			(_("License"), "GPLv3"),
			(_("Author"), "gutemine"),
			(_("Further development"), "leaskovski, s3n0, Mr.Servo"),
			("", "OE-Alliance"),
			(_("Thanks to"), "Rytec (XMLTV)"),
			(_("Destination directory"), epgExporter.getFolder()),
			(_("Web interface"), f"http://{'.'.join(str(x) for x in address)}:{webServer.portNumber}/" if address else _("disabled")),
			(_("Source code"), "github.com/oe-alliance-plugins/EPGExport")
		)
		self["title"] = Label(title)
		self["names"] = Label("\n".join(x[0] for x in lines))
		self["values"] = Label("\n".join(x[1] for x in lines))
		self["key_red"] = StaticText(_("Close"))
		self["actions"] = HelpableActionMap(self, ["OkCancelActions", "ColorActions"], {
			"ok": (self.close, _("Close")),
			"cancel": (self.close, _("Close")),
			"red": (self.close, _("Close"))
		}, prio=-1, description=title)
