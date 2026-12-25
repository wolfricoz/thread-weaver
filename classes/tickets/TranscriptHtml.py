"""Makes a transcript: one HTML file that opens offline (section 07, item 07-5).

classes/tickets/Transcripts.py collects what was said as a Page, and render() turns it into a file. Everything in it was
written by members, so nothing of it may work as HTML, and opening the file may not tell anyone:

- Every piece of text goes through _text(), which escapes it. Addresses are plain text, not links.
- There are no scripts, and nothing in the file points to something outside it. The Content-Security-Policy forbids both,
  so a mistake here still wouldn't load or run anything.
- Images are inside the file. They are always decoded and saved again (shrink), so only pixels are left: no location of a
  photo, and nothing hidden in the file. An animation keeps its original file.

render(), without_images() and shrink() take a while and don't touch Discord: run them outside the event loop.
"""
import base64
import hashlib
import io
import logging
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import escape

from classes.support.ThreadArchive import MAX_IMAGE_DIM, PILLOW, WEBP_QUALITY

if PILLOW :
	from PIL import Image, ImageOps

# An image with more pixels takes too much memory to open.
MAX_PIXELS = 40_000_000
FORMATS = ("PNG", "JPEG", "GIF", "WEBP")
# What a line about an image that isn't included can take.
NOTE_ROOM = 400

STYLE = """
:root { color-scheme: light dark; --line: #8884; --soft: #8882; --dim: #777; }
body { font: 15px/1.45 system-ui, sans-serif; max-width: 60rem; margin: 0 auto; padding: 1rem; }
h1 { font-size: 1.4rem; overflow-wrap: anywhere; }
dl { display: grid; grid-template-columns: max-content 1fr; gap: .2rem 1rem; }
dt, time, .size, .left-out { color: var(--dim); }
dd { margin: 0; overflow-wrap: anywhere; }
article { border-top: 1px solid var(--line); padding: .6rem 0; }
article.note { background: var(--soft); border-left: 4px solid #c80; padding-left: .6rem; }
header { display: flex; flex-wrap: wrap; gap: .5rem; align-items: baseline; }
.label { font-size: .8rem; border: 1px solid var(--line); border-radius: .3rem; padding: 0 .3rem; }
.text { white-space: pre-wrap; overflow-wrap: anywhere; }
.mention { background: var(--soft); border-radius: .2rem; }
.block { border-left: 4px solid var(--line); padding-left: .6rem; margin: .4rem 0; }
.block h2, .block h3 { font-size: 1rem; margin: .3rem 0 0; }
img { display: block; max-width: 100%; max-height: 40rem; margin: .4rem 0; }
"""
_STYLE_HASH = base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
# Also sent as a header by the dashboard route (api/transcripts.py).
POLICY = f"default-src 'none'; img-src data:; style-src 'sha256-{_STYLE_HASH}'; base-uri 'none'; form-action 'none'"

# What Discord shows as something else: mentions, emoji, times and commands.
TOKEN = re.compile(r"<(?:(?P<sign>@!|@&|@|#)(?P<id>\d{1,20})|a?:(?P<emoji>\w{1,32}):\d{1,20}|t:(?P<time>-?\d{1,13})(?::[a-zA-Z])?"
                   r"|/(?P<command>[^<>:]{1,100}):\d{1,20})>")
_UNSEEN = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")


@dataclass(frozen=True)
class Picture :
	"""An image that can go in the file."""
	kind: str  # such as image/webp
	data: bytes = field(repr=False)


@dataclass
class File :
	"""A file someone sent. Only images are included; of others, the transcript has the name."""
	name: str = field(repr=False)
	size: int
	url: str = field(default="", repr=False)
	is_image: bool = False
	picture: Picture | None = None
	# Why an image isn't included.
	problem: str = "it couldn't be read"


@dataclass(frozen=True)
class Block :
	"""An embed, a forwarded message, or the like."""
	title: str = ""
	author: str = ""
	text: str = ""
	fields: tuple[tuple[str, str], ...] = ()
	footer: str = ""


@dataclass(frozen=True)
class Entry :
	"""One message."""
	at: datetime
	author: str
	text: str = field(default="", repr=False)
	blocks: tuple[Block, ...] = field(default=(), repr=False)
	files: tuple[File, ...] = ()
	label: str = ""
	# For staff only: it stands out.
	note: bool = False

	def texts(self) -> Iterator[str] :
		"""Everything that can have mentions in it."""
		yield self.text
		for block in self.blocks :
			yield from (block.title, block.author, block.text, block.footer)
			for name, value in block.fields :
				yield from (name, value)


@dataclass(frozen=True)
class Page :
	"""A transcript, before it's a file."""
	# None of this is shown in an error: the reason why a ticket was closed is in `facts`.
	title: str = field(repr=False)
	facts: tuple[tuple[str, str], ...] = field(repr=False)
	entries: tuple[Entry, ...] = field(repr=False)
	# (sign, ID) -> what a mention shows; the sign is "@", "@&" or "#".
	names: Mapping[tuple[str, int], str] = field(default_factory=dict, repr=False)


# == Text ==

def when(moment: datetime) -> str :
	return f"{moment.astimezone(timezone.utc):%Y-%m-%d %H:%M} UTC"


def _plain(text: str) -> str :
	return escape(_UNSEEN.sub("", text), quote=True)


def _token(match: re.Match, names: Mapping[tuple[str, int], str]) -> str :
	if match["sign"] :
		sign = match["sign"].replace("!", "")
		return f"{sign[0]}{names.get((sign, int(match['id'])), 'unknown')}"
	if match["emoji"] :
		return f":{match['emoji']}:"
	if match["command"] :
		return f"/{match['command']}"
	try :
		return when(datetime.fromtimestamp(int(match["time"]), timezone.utc))
	except (ValueError, OverflowError, OSError) :
		return match[0]


def _text(text: str, names: Mapping[tuple[str, int], str]) -> str :
	"""What someone wrote, as harmless HTML."""
	parts, end = [], 0
	for match in TOKEN.finditer(text) :
		parts += [_plain(text[end :match.start()]), f"<span class=\"mention\">{_plain(_token(match, names))}</span>"]
		end = match.end()
	return "".join([*parts, _plain(text[end :])])


def _block(block: Block, names: Mapping[tuple[str, int], str]) -> str :
	rows = [f"<h3><bdi>{_text(block.author, names)}</bdi></h3>" if block.author else "",
	        f"<h2>{_text(block.title, names)}</h2>" if block.title else "",
	        f"<div class=\"text\" dir=\"auto\">{_text(block.text, names)}</div>" if block.text else ""]
	rows += [f"<h3>{_text(name, names)}</h3><div class=\"text\" dir=\"auto\">{_text(value, names)}</div>"
	         for name, value in block.fields]
	rows.append(f"<div class=\"size\">{_text(block.footer, names)}</div>" if block.footer else "")
	return f"<div class=\"block\">{''.join(rows)}</div>"


# == The file ==

def _size(size: int) -> str :
	return f"{size / 1024 ** 2:.1f} MB" if size >= 1024 ** 2 else f"{max(size, 1) / 1024:.1f} KB"


def _file(file: File, problem: str = "") -> str :
	"""The name of a file, and why it isn't in here."""
	why = f" <span class=\"left-out\">(image not included: {_plain(problem)})</span>" if problem else ""
	return f"<div>📎 <bdi>{_plain(file.name[:200])}</bdi> <span class=\"size\">{_size(file.size)}</span>{why}</div>"


def _image(file: File) -> str :
	data = base64.b64encode(file.picture.data).decode()
	return f"<img alt=\"{_plain(file.name[:200])}\" src=\"data:{file.picture.kind};base64,{data}\">"


def _parts(page: Page) -> Iterator[str | File] :
	"""The file in pieces. An image that can go in is still a File."""
	title = _plain(page.title)
	yield ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
	       f"<meta http-equiv=\"Content-Security-Policy\" content=\"{escape(POLICY, quote=True)}\">"
	       "<meta name=\"referrer\" content=\"no-referrer\"><meta name=\"viewport\" content=\"width=device-width\">"
	       f"<title>{title}</title><style>{STYLE}</style></head><body><h1>{title}</h1><dl>")
	for name, value in page.facts :
		yield f"<dt>{_plain(name)}</dt><dd>{_text(value, page.names)}</dd>"
	yield "</dl><main>"
	for entry in page.entries :
		label = f"<span class=\"label\">{_plain(entry.label)}</span>" if entry.label else ""
		yield (f"<article{' class=\"note\"' if entry.note else ''}><header><strong><bdi>{_plain(entry.author)}</bdi></strong>{label}"
		       f"<time>{when(entry.at)}</time></header>")
		if entry.text :
			yield f"<div class=\"text\" dir=\"auto\">{_text(entry.text, page.names)}</div>"
		for block in entry.blocks :
			yield _block(block, page.names)
		for file in entry.files :
			yield file if file.picture else _file(file, file.problem if file.is_image else "")
		yield "</article>"
	yield "</main></body></html>\n"


def render(page: Page, limit: int) -> bytes :
	"""The transcript, with as many images as fit in `limit` bytes. The first ones win; the others leave a note. Only the
	text can make it bigger than that."""
	parts = list(_parts(page))
	room = limit - sum(NOTE_ROOM + len(_file(part)) if isinstance(part, File) else len(part.encode("utf-8", "replace"))
	                   for part in parts)
	made = io.BytesIO()
	for part in parts :
		if isinstance(part, File) :
			image = _image(part)
			if len(image) <= room :
				room -= len(image)
				part = image
			else :
				part = _file(part, "this file would get too big")
		made.write(part.encode("utf-8", "replace"))
	return made.getvalue()


# == Images ==

# How _image() writes one. Text of members can't look like this: it's escaped.
_IMAGE = re.compile(rb'<img alt="[^"]*" src="data:[^"]*">')
NO_IMAGE = b"<div class=\"left-out\">\xf0\x9f\x96\xbc\xef\xb8\x8f An image was here. The server's staff deleted it.</div>"


def without_images(html: bytes) -> tuple[bytes, int] :
	"""A transcript that render() made, without its images and their names, and how many there were."""
	return _IMAGE.subn(NO_IMAGE, html)


def shrink(data: bytes) -> Picture | None :
	"""The image at a sensible size, without what else was in its file. None if it isn't an image we can show."""
	if not PILLOW :
		return None
	try :
		with Image.open(io.BytesIO(data), formats=FORMATS) as image :
			if image.width * image.height > MAX_PIXELS :
				return None
			if getattr(image, "is_animated", False) :
				return Picture(Image.MIME[image.format], data)
			shown = ImageOps.exif_transpose(image)
			shown = shown.convert("RGBA" if shown.has_transparency_data else "RGB")
			shown.thumbnail((MAX_IMAGE_DIM, MAX_IMAGE_DIM), Image.LANCZOS)
			made = io.BytesIO()
			shown.save(made, format="WEBP", quality=WEBP_QUALITY)
			return Picture("image/webp", made.getvalue())
	except Exception as e :  # a broken or hostile file can raise nearly anything
		logging.info(f"An image for a transcript could not be opened: {type(e).__name__}")
		return None
