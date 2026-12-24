"""Files that members attach, by their extension."""
import re

from classes.automation.common import Refused
from classes.automod.rules import Hit, Lines, Rule, rule_type

# Files that run something when they're opened, on Windows, macOS or Android.
PROGRAMS = ("exe", "scr", "com", "pif", "msi", "msix", "bat", "cmd", "ps1", "vbs", "vbe", "js", "jse", "wsf", "hta", "jar",
            "lnk", "reg", "dll", "iso", "img", "apk", "app", "dmg", "pkg")


def _extension(line: str) -> str :
	name = line.lower().lstrip("*.")
	if not re.fullmatch(r"[a-z0-9]{1,12}", name) :
		raise Refused(f"`{line[:80].replace('`', '')}` isn't a file type. Use something like `exe`.")
	return name


def _of(filename: str) -> str :
	"""The extension that decides how a file opens."""
	return filename.lower().rstrip(". ").rpartition(".")[2] if "." in filename.rstrip(". ") else ""


@rule_type
class Attachments(Rule) :
	"""Attached files."""
	kind = "attachments"
	label = "Attachments"
	help = ("Messages with a file. With blocked types: only those. With allowed types: every other type. With neither: every "
	        "file.")
	says = "Attached a file that isn't allowed"
	fields = (Lines("blocked", "Blocked file types", "One per line. It starts with files that can run something.", PROGRAMS,
	                clean=_extension),
	          Lines("allowed", "Allowed file types", "One per line, such as png. Fill this in to stop every other type.",
	                clean=_extension))

	def __init__(self, settings: dict) :
		super().__init__(settings)
		self.blocked = frozenset(self.settings["blocked"])
		self.allowed = frozenset(self.settings["allowed"])

	def check(self, seen) -> Hit | None :
		for attachment in seen.attachments :
			extension = _of(attachment.filename)
			if extension in self.blocked :
				return Hit(f".{extension}")
			if self.allowed and extension not in self.allowed :
				return Hit("a file type that isn't on the list")
			if not self.blocked and not self.allowed :
				return Hit()
		return None
