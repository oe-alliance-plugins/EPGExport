from socket import gethostname

from Components.ActionMap import HelpableActionMap
from Components.config import ConfigYesNo, NoSave, config, configfile, getConfigListEntry
from Components.Sources.StaticText import StaticText
from Screens.MessageBox import MessageBox
from Screens.Setup import Setup
from Tools.Notifications import AddPopup

from . import PluginLanguageDomain, _
from .exporter import epgExporter, epgExportTimer
from .webserver import webServer


class EPGExportSetup(Setup):
	def __init__(self, session):
		self.lastServer = config.plugins.epgexport.server.value
		Setup.__init__(self, session, "EPGExport", "Extensions/EPGExport", PluginLanguageDomain)
		self["key_yellow"] = StaticText(_("Export"))
		self["key_blue"] = StaticText(_("Bouquets"))
		self["key_info"] = StaticText(_("INFO"))
		self["exportActions"] = HelpableActionMap(self, ["ColorActions", "InfoActions"], {
			"yellow": (self.export, _("Export the EPG now")),
			"blue": (self.selectBouquets, _("Select the bouquets to export")),
			"info": (self.showAbout, _("Version, authors and addresses"))
		}, prio=0, description="EPG Export")
		self.onClose.append(self.applySettings)

	def changedEntry(self):
		server = config.plugins.epgexport.server.value
		if server != self.lastServer:  # A useful start value instead of the defaults.
			self.lastServer = server
			address = webServer.getLocalIP() if server == "ip" and config.plugins.epgexport.ip.value == config.plugins.epgexport.ip.default else None
			if address:
				config.plugins.epgexport.ip.value = address
			if server == "name" and config.plugins.epgexport.hostname.value == config.plugins.epgexport.hostname.default:
				config.plugins.epgexport.hostname.value = gethostname()
		Setup.changedEntry(self)

	def getProblem(self):
		if not epgExporter.isAvailable(config.plugins.epgexport.epgexport.value):
			return _("The storage device is not mounted")
		if config.plugins.epgexport.channelid.value == "xml" and not epgExporter.getCustomFile():
			return "%s: %s" % (epgExporter.CUSTOM_FILE, _("not found"))
		return ""

	def keySave(self):
		problem = self.getProblem()
		if problem:
			self.session.open(MessageBox, problem, MessageBox.TYPE_ERROR)
		else:
			Setup.keySave(self)

	def applySettings(self):
		epgExporter.forget(self.exported)
		for item in config.plugins.epgexport.dict().values():  # Changed, but no longer in the list when the screen was closed.
			if hasattr(item, "cancel"):
				item.cancel()
		epgExporter.outdated = True
		epgExportTimer.update()
		webServer.update()
		try:
			epgExporter.updateSources()
		except OSError as error:
			print(f"[EPGExport] Error: {error}")
		if webServer.error:  # No screen can be opened from here while this one is being closed.
			AddPopup(webServer.error, MessageBox.TYPE_ERROR, 10, "EPGExportWebServer")

	def export(self):
		problem = self.getProblem()
		if problem:
			self.session.open(MessageBox, problem, MessageBox.TYPE_ERROR)
		else:
			self["key_yellow"].setText("...")
			epgExporter.forget(self.exported)  # Pressed twice: still only one message.
			epgExporter.run(self.exported, self.showProgress)

	def showProgress(self, done, total):
		self["key_yellow"].setText(f"{done * 100 // total} %")

	def exported(self, error, channels, events):
		self["key_yellow"].setText(_("Export"))
		if error:
			self.session.open(MessageBox, error, MessageBox.TYPE_ERROR)
		else:
			text = _("%d channels with %d programs were exported.") % (channels, events)
			self.session.open(MessageBox, f"{text}\n\n{epgExporter.getFolder()}", MessageBox.TYPE_INFO, timeout=10)

	def selectBouquets(self):
		self.session.open(EPGExportBouquets)

	def showAbout(self):
		from .about import EPGExportAbout  # Rarely opened.
		self.session.open(EPGExportAbout)


class EPGExportBouquets(Setup):
	def __init__(self, session):
		bouquets = epgExporter.getBouquets()
		selected = epgExporter.getSelection(bouquets)
		self.entries = [(x[0], getConfigListEntry(x[1] or x[0], NoSave(ConfigYesNo(default=x[0] in selected)), _("Export the EPG of the channels in this bouquet."))) for x in bouquets]
		Setup.__init__(self, session, None)
		self.setImage("EPGExport", "setup")  # Setup only does this with a setup.xml.
		self["key_yellow"] = StaticText(_("All/None"))
		self["selectionActions"] = HelpableActionMap(self, ["ColorActions"], {
			"yellow": (self.toggleAll, _("Select all bouquets or none"))
		}, prio=0, description="EPG Export")

	def createSetup(self, appendItems=None, prependItems=None):
		self.setTitle("%s %s" % (_("EPG Selection"), _("Bouquets")))
		self.list = [x[1] for x in self.entries]
		self["config"].list = self.list

	def toggleAll(self):
		value = not all(x[1][1].value for x in self.entries)
		for entry in self.entries:
			entry[1][1].value = value
		self.createSetup()

	def keySave(self):
		selected = [x[0] for x in self.entries if x[1][1].value]
		if selected:
			config.plugins.epgexport.selection.value = "|".join(selected)
			config.plugins.epgexport.selection.save()
			configfile.save()
			epgExporter.outdated = True
			self.close()
		else:
			self.session.open(MessageBox, _("Select at least one bouquet."), MessageBox.TYPE_INFO)
