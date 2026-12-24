"""Zalgo (t͚̙̯̳e̝̲x̬̤t with stacks of marks that run over other messages) and invisible characters."""
import re

from classes.automod.rules import Hit, Rule, rule_type
from classes.automod.rules.text import clean

# Marks that go with any letter. The ones that belong to a language, as in Thai, Hindi or Arabic, are in other blocks.
_STACK = re.compile("[\u0300-\u036f\u1ab0-\u1aff\u1dc0-\u1dff\u20d0-\u20ff\ufe20-\ufe2f]{4,}")
# Not the characters that emoji, Persian or text from right to left need.
_HIDDEN = re.compile("[\u00ad\u034f\u115f\u1160\u180e\u200b\u2060-\u2064\u3164\ufeff\uffa0]")
_FLAG = re.compile("\U0001f3f4[\U000e0020-\U000e007f]+")
_TAG = re.compile("[\U000e0000-\U000e007f]")
MAX_HIDDEN = 10


@rule_type
class Zalgo(Rule) :
	"""Zalgo and invisible characters."""
	kind = "zalgo"
	label = "Zalgo and invisible text"
	help = "Messages with stacks of marks that run over other messages, or with invisible characters to look empty or get around filters."
	says = "Posted zalgo or invisible text"

	def check(self, seen) -> Hit | None :
		text = seen.text
		if text.isascii() :
			return None
		if _STACK.search(text) :
			return Hit("zalgo")
		if len(_HIDDEN.findall(text)) + len(_TAG.findall(_FLAG.sub("", text))) > MAX_HIDDEN :
			return Hit("many invisible characters")
		if not clean(text).strip() and not seen.attachments and not seen.message.stickers :
			return Hit("nothing visible")
		return None
