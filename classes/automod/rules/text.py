"""Reading members' text the way they mean it to be read: without invisible characters and look-alike letters, and with
the real domain of a link."""
import re
import unicodedata
from collections.abc import Collection
from urllib.parse import unquote

from classes.automation.common import Refused

# Characters that show nothing: zero-width ones, blank "letters", direction marks and tags.
_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180e\u200b-\u200f\u202a-\u202e"
                        "\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\U000e0000-\U000e007f]")
# \\ and any number of slashes: browsers read https:/\evil.example as a link too.
_LINK = re.compile(r"https?:[/\\]{2,}([^\s<>\"|]+)", re.IGNORECASE)
_DOMAIN = re.compile(r"(?=.{3,253}$)[a-z0-9_-]{1,63}(\.[a-z0-9_-]{1,63})+")


def clean(text: str) -> str :
	"""Without invisible characters, and with styled letters (𝓯𝓻𝓮𝓮, ｆｒｅｅ) as plain ones."""
	return unicodedata.normalize("NFKC", _INVISIBLE.sub("", text))


def host(address: str) -> str :
	"""The domain of an address without its https://, the way a browser finds it, in lower case and in its xn-- form."""
	name = re.split(r"[/?#\\]", address, maxsplit=1)[0].rpartition("@")[2]
	name = re.sub(r":\d*$", "", unquote(name)).strip(".,;:!?'*_~()[]{}").lower()
	try :
		return name.encode("idna").decode()
	except UnicodeError :  # not a real domain
		return name


def link_hosts(text: str) -> list[str] :
	"""The domains of the links in a cleaned text."""
	found = []
	for match in _LINK.finditer(text) :
		# [words](https://evil.example)more: Discord ends the link at the bracket.
		found += [host(match[1]), *([host(match[1].partition(")")[0])] if ")" in match[1] else [])]
	return [name for name in dict.fromkeys(found) if name]


def all_hosts(text: str) -> list[str] :
	"""link_hosts(), and domains written without https://."""
	bare = (host(word) for word in re.split(r"[^\w.\-]+", text) if "." in word.strip("."))
	return [*link_hosts(text), *bare]


def listed(name: str, domains: Collection[str]) -> str | None :
	"""The entry in a set of domains that covers this one: itself, or a domain it is under."""
	while name :
		if name in domains :
			return name
		name = name.partition(".")[2]
	return None


def as_domain(text: str) -> str | None :
	"""The domain in what someone typed or a list holds (evil.example, *.evil.example, https://evil.example/x), or None."""
	name = host(re.sub(r"^https?://", "", text.strip(), flags=re.IGNORECASE).removeprefix("*."))
	return name if _DOMAIN.fullmatch(name) else None


def domain_line(line: str) -> str :
	"""For a list of domains in a rule's settings."""
	name = as_domain(line)
	if name is None :
		raise Refused(f"`{line[:80].replace('`', '')}` isn't a domain. Use something like `example.com`.")
	return name
