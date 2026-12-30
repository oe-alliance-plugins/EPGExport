from contextlib import suppress
from datetime import datetime
from gzip import open as gzipOpen
from io import BytesIO
from lzma import open as lzmaOpen
from os import makedirs, readlink, remove, replace, rmdir, symlink
from os.path import basename, exists, getmtime, isdir, islink, join, realpath
from re import compile as reCompile
from shutil import copyfile, copyfileobj
from time import gmtime, localtime, mktime, monotonic, strftime, time
from traceback import print_exc
from xml.etree.ElementTree import ParseError, parse
from xml.sax.saxutils import escape, quoteattr
from twisted.internet.threads import deferToThread

from enigma import eEPGCache, eServiceCenter, eServiceReference, eTimer

from ServiceReference import ServiceReference
from Components.config import config, configfile
from Components.Renderer.Picon import getPiconName
from Tools.Alternatives import getAlternativeChannels
from Tools.Directories import SCOPE_CONFIG, SCOPE_SYSETC, resolveFilename

from . import _, __version__


class EPGExporter:
	"""Collects the EPG in small steps in the main thread (the GUI stays usable) and writes the files in a thread."""

	BOUQUET_ROOT = '1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "bouquets.tv" ORDER BY bouquet'
	CHANNELS = "epgexport.channels.xml"
	PROGRAMS = "epgexport.xml"
	LAST_UPDATE = "LastUpdate.txt"
	CUSTOM = "custom.channels.xml"
	SUFFIXES = {"none": "", "gz": ".gz", "xz": ".xz"}
	FOLDERS = {"volatile": "/tmp", "data": "/data", "hdd": "/media/hdd", "usb": "/media/usb", "sdcard": "/media/sdcard"}
	LINK = join(resolveFilename(SCOPE_SYSETC), "epgexport")  # /etc/epgexport, link to the chosen folder
	CUSTOM_FILE = join(resolveFilename(SCOPE_CONFIG), "epgexport.custom.channels.xml")  # Survives a change of the folder and a restart.
	IMPORT_FOLDER = join(resolveFilename(SCOPE_SYSETC), "epgimport")  # EPGImport only reads its sources from here.
	SOURCES = "epgexport.sources.xml"
	CHUNK_SIZE = 262144  # Bytes that are collected before they are written.
	STEP_TIME = 0.03  # Seconds of work until the GUI gets its turn again.
	MIN_AGE = 60  # A client loads channels and programs one after the other: one export is enough for both.

	def __init__(self):
		self.invalidChars = reCompile("[^\t\n\r\x20-\x7e\xa0-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")  # Not allowed in XML, or control characters of DVB.
		self.unwantedInId = reCompile(r"[ ().+_/-]")
		self.timer = eTimer()
		self.timer.callback.append(self.work)
		self.running = False
		self.steps = None
		self.callbacks = []
		self.progress = None
		self.outdated = False

	# Folders and files

	def isAvailable(self, target):
		if target in ("etc", "volatile"):
			return True
		folder = realpath(self.FOLDERS[target])
		with open("/proc/mounts", encoding="utf-8", errors="ignore") as file:  # The device number does not help: with multiboot the image can be on the same device.
			mounts = [x.split()[1] for x in file if len(x.split()) > 1]
		return isdir(folder) and any(f"{folder}/".startswith(f"{x}/") for x in mounts if x not in ("/", "/media"))

	def getFolder(self):
		target = config.plugins.epgexport.epgexport.value
		return self.LINK if target == "etc" else join(self.FOLDERS[target], "epgexport")

	def prepareFolder(self):
		target = config.plugins.epgexport.epgexport.value
		folder = self.getFolder()
		if not self.isAvailable(target):
			raise OSError(_("The storage device is not mounted"))
		if target == "etc":
			if islink(self.LINK):
				remove(self.LINK)
			makedirs(self.LINK, exist_ok=True)
		else:
			makedirs(folder, exist_ok=True)
			if islink(self.LINK):
				if readlink(self.LINK) != folder:
					remove(self.LINK)
			elif isdir(self.LINK):
				self.clearFolder(self.LINK)
			if not exists(self.LINK) and not islink(self.LINK):
				symlink(folder, self.LINK)
		return folder

	def clearFolder(self, folder):
		# Only the files of the plugin. With files of somebody else in it the folder stays as it is.
		custom = join(folder, self.CUSTOM)
		if exists(custom) and not exists(self.CUSTOM_FILE):
			copyfile(custom, self.CUSTOM_FILE)
		names = [f"{x}{y}" for x in (self.CHANNELS, self.PROGRAMS) for y in self.SUFFIXES.values()]
		for name in (self.CUSTOM, self.LAST_UPDATE, join("epgimport", self.SOURCES), join("epgload", self.SOURCES), *names):
			if exists(join(folder, name)):
				remove(join(folder, name))
		for name in (join(folder, "epgimport"), join(folder, "epgload"), folder):
			with suppress(OSError):  # Not there or not empty.
				rmdir(name)

	def getCustomFile(self):
		return next((x for x in (join(self.getFolder(), self.CUSTOM), self.CUSTOM_FILE) if exists(x)), None)

	def openFile(self, file, compression, mode):
		if compression == "xz":  # The highest levels need more memory than small boxes have.
			return lzmaOpen(file, mode, preset=1) if "w" in mode else lzmaOpen(file, mode)
		return gzipOpen(file, mode) if compression == "gz" else open(file, mode)

	def getStoredFile(self, name):
		# There is only one of the formats. Not necessarily that of the settings, they can have been changed since then.
		folder = self.getFolder()
		return next(((join(folder, f"{name}{y}"), x) for x, y in self.SUFFIXES.items() if exists(join(folder, f"{name}{y}"))), (None, None))

	def isFresh(self):
		path = self.getStoredFile(self.PROGRAMS)[0]
		maxAge = max(self.MIN_AGE, int(config.plugins.epgexport.reload.value) * 3600)
		return not self.running and not self.outdated and bool(path) and 0 <= time() - getmtime(path) <= maxAge

	def convertFile(self, path, stored, compression):
		# Called in a thread, for clients that ask for another format than the stored one.
		with self.openFile(path, stored, "rb") as source:
			if compression == "none":
				data = source.read()
			else:
				target = BytesIO()
				with self.openFile(target, compression, "wb") as file:
					copyfileobj(source, file)
				data = target.getvalue()
		return data

	# Bouquets and services

	def listServices(self, ref):
		services = eServiceCenter.getInstance().list(ref)
		while services:
			service = services.getNext()
			if not service.valid():
				break
			yield service

	def getBouquetFile(self, ref):
		parts = ref.getPath().split('"')
		return parts[1] if len(parts) > 1 else ""

	def getBouquets(self):
		return [(self.getBouquetFile(x), ServiceReference(x).getServiceName().replace(" (TV)", "").strip(), x) for x in self.listServices(eServiceReference(self.BOUQUET_ROOT)) if x.flags & eServiceReference.isDirectory and not x.flags & eServiceReference.isInvisible]

	def getSelection(self, bouquets):
		names = [x[0] for x in bouquets]
		selected = {x for x in config.plugins.epgexport.selection.value.split("|") if x in names}
		if not selected and names:  # Nothing chosen: the favourites, without them the first bouquet.
			selected = {"userbouquet.favourites.tv" if "userbouquet.favourites.tv" in names else names[0]}
		return selected

	def takeOverSelection(self):
		stored = config.plugins.epgexport.bouquets.stored_values.values()
		names = {x.get("name", "").lower() for x in stored if x.get("export", "").lower() == "true"}
		config.plugins.epgexport.selection.value = "|".join(x[0] for x in self.getBouquets() if x[1].lower() in names)
		config.plugins.epgexport.selection.save()
		config.plugins.epgexport.bouquets.stored_values = {}
		configfile.save()

	def getServices(self):
		bouquets = self.getBouquets()
		selected = self.getSelection(bouquets)
		pending = [x[2] for x in reversed(bouquets) if x[0] in selected]
		visited = set()
		references = set()  # A service can be in several bouquets.
		while pending:
			bouquet = pending.pop()
			name = self.getBouquetFile(bouquet)
			if name in visited:
				continue
			visited.add(name)
			subBouquets = []
			for service in self.listServices(bouquet):
				if service.flags & eServiceReference.isDirectory:
					subBouquets.append(service)
				elif not service.flags & eServiceReference.isMarker:
					entry = self.getService(service)
					if entry and entry[0] not in references:
						references.add(entry[0])
						yield entry
			pending.extend(reversed(subBouquets))

	def getService(self, service):
		reference = service.toString()
		if reference.startswith("1:134:"):  # A group of alternatives has no EPG of its own.
			alternatives = getAlternativeChannels(reference)
			reference = alternatives[0] if alternatives else ""
		fields = reference.split(":")
		if len(fields) < 10 or fields[3:7] == ["0"] * 4:  # Without IDs there is no EPG.
			return None
		isStream = "%3a//" in reference.lower()
		isRelay = isStream and ("//127.0.0.1" in reference or "%3a17999/" in reference.lower())  # Satellite channel over the stream relay.
		if isStream and not isRelay and not config.plugins.epgexport.iptv.value:
			return None
		name = self.clean(ServiceReference(service).getServiceName())
		return (f"{':'.join(fields[:10])}:", name, service) if name else None

	# Contents

	def clean(self, text):
		return self.invalidChars.sub("", (text or "").replace("\x8a", "\n")).strip()

	def loadCustomIds(self):
		ids = {}
		path = self.getCustomFile() if config.plugins.epgexport.channelid.value == "xml" else None
		if path:
			for element in parse(path).getroot().iter("channel"):
				reference = (element.text or "").strip()
				if reference and element.get("id"):
					ids.setdefault(f"{':'.join(reference.split(':')[:10])}:".upper(), element.get("id"))
		return ids

	def getChannelId(self, reference, name, service, language, customIds):
		mode = config.plugins.epgexport.channelid.value
		name = name.encode("ascii", "ignore").decode().strip()
		shortName = self.unwantedInId.sub("", name)
		number = service.getChannelNum() if mode == "number" else 0
		channelId = {
			"names": shortName,
			"nameslow": shortName.lower(),
			"nameslang": f"{shortName}.{language}" if shortName else "",
			"nameslowlang": f"{shortName.lower()}.{language}" if shortName else "",
			"number": str(number) if number else name,
			"xml": customIds.get(reference.upper()) or (f"{shortName}.{language}" if shortName else "")
		}.get(mode, name)
		return channelId or reference.rstrip(":").replace(":", "_")  # Names without a single Latin letter.

	def getHost(self):
		return "%d.%d.%d.%d" % tuple(config.plugins.epgexport.ip.value) if config.plugins.epgexport.server.value == "ip" else config.plugins.epgexport.hostname.value

	def getPiconUrl(self, reference):
		if config.plugins.epgexport.server.value == "none":
			return ""
		picon = getPiconName(reference)
		if not picon:
			return ""
		if config.plugins.epgexport.webinterface.value:
			return f"http://{self.getAddress()}/picon/{reference.rstrip(':').replace(':', '_')}.png"
		return f"http://{self.getHost()}/picon/{basename(picon)}"  # OpenWebif

	def getAddress(self):
		return f"{self.getHost()}:{config.plugins.epgexport.port.value}"

	def getSources(self, address):
		suffix = self.SUFFIXES[config.plugins.epgexport.compression.value]
		channels = f"{self.CHANNELS}{suffix}"
		return f"""<?xml version="1.0" encoding="utf-8"?>
<sources>
	<mappings>
		<channel name="{channels}">
			<url>{escape(f"http://{address}/{channels}")}</url>
		</channel>
	</mappings>
	<sourcecat sourcecatname="EPG Export XMLTV">
		<source type="gen_xmltv" nocheck="1" channels="{channels}">
			<description>EPG Export {escape(address)}</description>
			<url>{escape(f"http://{address}/{self.PROGRAMS}{suffix}")}</url>
		</source>
	</sourcecat>
</sources>
"""

	def updateSources(self):
		path = join(self.IMPORT_FOLDER, self.SOURCES)
		if config.plugins.epgexport.server.value == "none":
			if exists(path):
				remove(path)
		elif isdir(self.IMPORT_FOLDER):  # Only there with EPGImport.
			with open(path, "w", encoding="utf-8") as file:
				file.write(self.getSources(self.getAddress()))

	def getEventXml(self, event, channelId, language):
		start, duration, title, shortText, longText = event
		if not start or not duration:
			return ""
		title, shortText, longText = [self.clean(x) for x in (title, shortText, longText)]
		# UTC is right on every day of the year and for every program, EPGImport only reads the hours of an offset.
		lines = [f'<programme start="{strftime("%Y%m%d%H%M%S", gmtime(start))} +0000" stop="{strftime("%Y%m%d%H%M%S", gmtime(start + duration))} +0000" channel={quoteattr(channelId)}>']
		for tag, text in (("title", title or "-"), ("sub-title", shortText), ("desc", longText)):
			if text:
				lines.append(f'<{tag} lang="{language}">{escape(text)}</{tag}>')
		lines.append("</programme>\n")
		return "\n".join(lines)

	# Sequence

	def run(self, callback=None, progress=None):
		"""callback(error, channels, events) at the end, progress(done, total) in between."""
		if callback:
			self.callbacks.append(callback)
		if progress:
			self.progress = progress
		if not self.running:
			self.running = True
			self.outdated = False
			self.steps = self.collect()
			self.timer.start(0, True)

	def forget(self, callback):
		if callback in self.callbacks:
			self.callbacks.remove(callback)
		self.progress = None

	def work(self):
		end = monotonic() + self.STEP_TIME
		try:
			job = None
			while job is None and monotonic() < end:
				job = next(self.steps)
			if job:
				deferToThread(*job).addCallbacks(lambda x: self.timer.start(0, True), lambda x: self.finish(x.getErrorMessage()))
			else:
				self.timer.start(10, True)
		except StopIteration as result:
			self.finish("", *result.value)
		except (OSError, ParseError) as error:
			self.finish(str(error))
		except Exception as error:  # One faulty entry must not end in a crash of enigma2.
			print_exc()
			self.finish(f"{error.__class__.__name__}: {error}")

	def collect(self):
		"""Every yield gives the GUI its turn. With a function and its arguments they are first called in a thread."""
		folder = self.prepareFolder()
		compression = config.plugins.epgexport.compression.value
		language = config.osd.language.value.split("_")[0].lower()
		files = {}
		try:
			for name in (self.CHANNELS, self.PROGRAMS):
				files[name] = self.openFile(join(folder, f"{name}.tmp"), compression, "wb")
			channels = yield from self.collectChannels(files, language)
			eventCount = yield from self.collectPrograms(files[self.PROGRAMS], channels, language)
			yield self.completeFiles, folder, files, compression
		finally:
			self.discardFiles(folder, files)
		return len({x[1] for x in channels}), eventCount

	def collectChannels(self, files, language):
		customIds = self.loadCustomIds()
		header = '<?xml version="1.0" encoding="UTF-8"?>\n'
		mappings = [header, "<channels>\n"]
		names = [header, f'<tv generator-info-name="EPGExport {__version__}" generator-info-url="https://github.com/oe-alliance-plugins/EPGExport">\n']
		knownIds = set()
		channels = []
		for reference, name, service in self.getServices():
			channelId = self.getChannelId(reference, name, service, language, customIds)
			channels.append((reference, channelId))
			mappings.append(f"<channel id={quoteattr(channelId)}>{escape(reference)}</channel>\n")
			if channelId not in knownIds:
				knownIds.add(channelId)
				picon = self.getPiconUrl(reference)
				icon = f"<icon src={quoteattr(picon)} />\n" if picon else ""
				names.append(f'<channel id={quoteattr(channelId)}>\n<display-name lang="{language}">{escape(name)}</display-name>\n{icon}</channel>\n')
			yield
		if not channels:
			raise OSError(_("No channels found in the selected bouquets"))
		mappings.append("</channels>\n")
		yield files[self.CHANNELS].write, "".join(mappings).encode()
		yield files[self.PROGRAMS].write, "".join(names).encode()
		return channels

	def collectPrograms(self, file, channels, language):
		epgCache = eEPGCache.getInstance()
		outdatedDays = int(config.plugins.epgexport.outdated.value)
		start = int(time()) - outdatedDays * 86400
		minutes = (outdatedDays + int(config.plugins.epgexport.days.value)) * 1440
		idsWithEvents = set()
		eventCount = 0
		data = bytearray()
		for index, (reference, channelId) in enumerate(channels, 1):
			if channelId not in idsWithEvents:  # Several services with the same ID: one of them is enough.
				events = [self.getEventXml(x, channelId, language) for x in epgCache.lookupEvent(["BDTSE", (reference, 0, start, minutes)]) or []]
				events = [x for x in events if x]
				if events:
					idsWithEvents.add(channelId)
					eventCount += len(events)
					data += "".join(events).encode()
			if self.progress:
				self.progress(index, len(channels))
			if len(data) >= self.CHUNK_SIZE:  # Never hold the whole EPG in the memory.
				yield file.write, data
				data = bytearray()
			else:
				yield
		yield file.write, data + b"</tv>\n"
		return eventCount

	def completeFiles(self, folder, files, compression):
		for name, file in files.items():
			file.close()
			replace(join(folder, f"{name}.tmp"), join(folder, f"{name}{self.SUFFIXES[compression]}"))  # A client never gets half a file.
			for path in [join(folder, f"{name}{y}") for x, y in self.SUFFIXES.items() if x != compression]:
				if exists(path):
					remove(path)
		with open(join(folder, self.LAST_UPDATE), "w", encoding="utf-8") as file:
			file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}\n")

	def discardFiles(self, folder, files):
		# After an error. When all went well the files are already closed and renamed.
		for name, file in files.items():
			with suppress(OSError):  # A full storage device also fails here.
				file.close()
			with suppress(OSError):
				remove(join(folder, f"{name}.tmp"))

	def finish(self, error, channels=0, events=0):
		print(f"[EPGExport] {f'Error: {error}' if error else f'{channels} channels, {events} events exported to {self.getFolder()}'}")
		self.steps.close()  # Removes unfinished files.
		self.steps = None
		self.running = False
		if error:
			self.outdated = True  # An older file does not become the current one by this.
		self.progress = None
		callbacks, self.callbacks = self.callbacks, []
		for callback in callbacks:
			callback(error, channels, events)


class EPGExportTimer:
	MAX_WAIT = 600  # Seconds. The clock can be wrong at the start of the box, so look again from time to time.
	MAX_DELAY = 900  # Later than that it was a jump of the clock and not the time to export.

	def __init__(self):
		self.timer = eTimer()
		self.timer.callback.append(self.check)
		self.nextRun = 0

	def getNextRun(self, now):
		step = int(config.plugins.epgexport.hours.value) * 3600
		hour, minute = config.plugins.epgexport.wakeup.value
		today = localtime(now)
		first = int(mktime((today.tm_year, today.tm_mon, today.tm_mday, hour, minute, 0, 0, 0, -1)))
		nextRun = first + ((now - first) // step + 1) * step
		corrected = nextRun + localtime(first).tm_gmtoff - localtime(nextRun).tm_gmtoff  # Change of the summer time in between.
		return corrected if corrected > now else nextRun

	def update(self):
		self.timer.stop()
		self.nextRun = 0
		if config.plugins.epgexport.hours.value != "0":
			self.nextRun = self.getNextRun(int(time()))
			self.wait()

	def wait(self):
		self.timer.startLongTimer(max(1, min(self.nextRun - int(time()), self.MAX_WAIT)))

	def check(self):
		delay = int(time()) - self.nextRun
		if delay < 0:
			self.nextRun = min(self.nextRun, self.getNextRun(int(time())))
			self.wait()
		else:
			if delay <= self.MAX_DELAY:
				epgExporter.run()
			self.update()


epgExporter = EPGExporter()
epgExportTimer = EPGExportTimer()
