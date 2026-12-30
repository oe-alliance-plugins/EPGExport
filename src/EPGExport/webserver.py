from datetime import datetime
from re import compile as reCompile
from twisted.internet.error import CannotListenError
from twisted.internet.reactor import listenTCP
from twisted.internet.threads import deferToThread
from twisted.web.resource import Resource
from twisted.web.server import NOT_DONE_YET, Site
from twisted.web.static import File

from Components.config import config
from Components.Network import iNetwork
from Components.Renderer.Picon import getPiconName

from . import _
from .exporter import epgExporter


class ExportNow(Resource):
	"""Answers a request as soon as the export is done, enigma2 is not blocked in the meantime."""

	isLeaf = True

	def __init__(self):
		Resource.__init__(self)
		self.requests = set()  # Clients that are still waiting.

	def render_GET(self, request):
		self.requests.add(request)
		request.notifyFinish().addErrback(lambda x: self.requests.discard(request))  # The client is gone.
		self.answer(request)
		return NOT_DONE_YET

	def answer(self, request):
		epgExporter.run(lambda error, channels, events: self.send(request, f"{channels} channels, {events} events\n".encode(), error=error))

	def send(self, request, data, contentType="text/plain; charset=utf-8", error=""):
		if request in self.requests:
			self.requests.discard(request)
			if error:
				request.setResponseCode(500)
				data = error.encode()
			request.setHeader("Content-Type", contentType)
			request.setHeader("Content-Length", str(len(data)))
			request.write(data)
			request.finish()


class ExportFile(ExportNow):
	CONTENT_TYPES = {"none": "application/xml; charset=utf-8", "gz": "application/gzip", "xz": "application/x-xz"}

	def __init__(self, name, compression):
		ExportNow.__init__(self)
		self.name = name
		self.compression = compression

	def answer(self, request):
		if epgExporter.isFresh():
			self.sendFile(request)
		else:
			epgExporter.run(lambda error, channels, events: self.send(request, b"", error=error) if error else self.sendFile(request))

	def sendFile(self, request):
		path, stored = epgExporter.getStoredFile(self.name)
		contentType = self.CONTENT_TYPES[self.compression]
		if path is None:
			self.send(request, b"", error="File not found")
		elif stored != self.compression:
			deferToThread(epgExporter.convertFile, path, stored, self.compression).addCallbacks(lambda x: self.send(request, x, contentType), lambda x: self.send(request, b"", error=x.getErrorMessage()))
		elif request in self.requests:  # Sent in pieces and not read into the memory.
			self.requests.discard(request)
			file = File(path)
			file.type, file.encoding = contentType, None
			if file.render_GET(request) is not NOT_DONE_YET:  # The client already has this file.
				request.finish()


class LastUpdate(Resource):
	isLeaf = True

	def render_GET(self, request):  # Always today: the export is made when it is needed.
		request.setHeader("Content-Type", "text/plain; charset=utf-8")
		return f"{datetime.now():%Y-%m-%d}".encode()


class Sources(Resource):
	isLeaf = True

	def render_GET(self, request):  # With the address that the client itself has used.
		request.setHeader("Content-Type", "application/xml; charset=utf-8")
		return epgExporter.getSources(request.getHeader("host") or epgExporter.getAddress()).encode()


class Picons(Resource):
	isLeaf = True

	def __init__(self):
		Resource.__init__(self)
		self.piconName = reCompile(r"([0-9A-Fa-f]+(?:_[0-9A-Fa-f]+){9})\.png")

	def render_GET(self, request):
		match = self.piconName.fullmatch(b"/".join(request.postpath).decode("ascii", "ignore"))
		path = getPiconName(f"{match.group(1).replace('_', ':')}:") if match else ""
		try:
			with open(path, "rb") as file:
				data = file.read()
		except OSError:
			request.setResponseCode(404)
			return b""
		request.setHeader("Content-Type", "image/svg+xml" if path.endswith(".svg") else "image/png")
		return data


class Overview(Resource):
	isLeaf = True

	def __init__(self, names):
		Resource.__init__(self)
		self.names = names

	def render_GET(self, request):
		request.setHeader("Content-Type", "text/html; charset=utf-8")
		links = "".join(f'<li><a href="/{x}">{x}</a></li>' for x in self.names)
		return f"<!DOCTYPE html><html><head><title>EPG Export</title></head><body><h1>EPG Export</h1><ul>{links}</ul></body></html>".encode()


class WebServer:
	def __init__(self):
		self.listener = None
		self.portNumber = None
		self.error = ""

	def getSite(self):
		root = Resource()
		names = []
		for name in (epgExporter.CHANNELS, epgExporter.PROGRAMS):
			for compression, suffix in epgExporter.SUFFIXES.items():
				names.append(f"{name}{suffix}")
				root.putChild(names[-1].encode(), ExportFile(name, compression))
		for compression in ("gz", "xz"):  # Addresses of version 1.5
			root.putChild(f"epgexport.{compression}".encode(), ExportFile(epgExporter.PROGRAMS, compression))
		for name, resource in ((epgExporter.SOURCES, Sources()), (epgExporter.LAST_UPDATE, LastUpdate()), ("export", ExportNow())):
			names.append(name)
			root.putChild(name.encode(), resource)
		root.putChild(b"picon", Picons())
		root.putChild(b"", Overview(names))
		return Site(root)

	def update(self):
		portNumber = config.plugins.epgexport.port.value if config.plugins.epgexport.webinterface.value else None
		if portNumber != self.portNumber:
			if self.listener:
				self.listener.stopListening()
			self.listener = None
			self.portNumber = None
			self.error = ""
			if portNumber:
				try:
					self.listener = listenTCP(portNumber, self.getSite())
					self.portNumber = portNumber
				except CannotListenError as error:
					self.error = _("The web interface cannot be started on port %d.") % portNumber
					print(f"[EPGExport] Error: {error}")

	def getLocalIP(self):
		addresses = [iNetwork.getAdapterAttribute(x, "ip") for x in iNetwork.getConfiguredAdapters()]
		return next((list(x) for x in addresses if x and len(x) == 4 and any(x)), None)


webServer = WebServer()
