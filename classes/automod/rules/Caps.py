"""Messages in capitals."""
import re

from classes.automod.rules import Hit, Number, Rule, rule_type

# Not typed in capitals: links, and the names of custom emoji.
_SKIP = re.compile(r"https?://\S+|<a?:\w+:\d+>")


@rule_type
class Caps(Rule) :
	"""Capitals."""
	kind = "caps"
	label = "Capitals"
	help = "Messages that are mostly in capitals."
	says = "Posted a message in capitals"
	fields = (Number("percent", "Percent", "How much of the letters must be capitals.", 70, 1, 100),
	          Number("letters", "Letters", "Messages with fewer letters than this are left alone.", 10, 1, 1000))

	def check(self, seen) -> Hit | None :
		text = _SKIP.sub("", seen.text)
		upper = sum(map(str.isupper, text))
		# Letters without capitals, as in Chinese or Arabic, don't count.
		letters = upper + sum(map(str.islower, text))
		if letters < self.settings["letters"] or upper * 100 < letters * self.settings["percent"] :
			return None
		return Hit(f"{upper * 100 // letters}%")
