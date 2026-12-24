"""Messages full of emoji."""
import re

from classes.automod.rules import Hit, Number, Rule, rule_type

_PICTURE = "[\u231a-\u23ff\u25aa-\u27bf\u2934\u2935\u2b00-\u2bff\u3030\u303d\u3297\u3299\U0001f000-\U0001f1e5\U0001f200-\U0001faff]"
# One emoji as people see it: a flag, a digit in a box, or a picture with its skin colour and what it is joined with.
_EMOJI = re.compile(rf"<a?:\w+:\d+>|[\U0001f1e6-\U0001f1ff]{{2}}|[0-9#*]\ufe0f?\u20e3|"
                    rf"{_PICTURE}[\ufe0f\U0001f3fb-\U0001f3ff]*(?:\u200d{_PICTURE}[\ufe0f\U0001f3fb-\U0001f3ff]*)*")


@rule_type
class Emoji(Rule) :
	"""Many emoji in one message."""
	kind = "emoji"
	label = "Emoji"
	help = "Messages with many emoji, the server's own included."
	says = "Posted too many emoji"
	fields = (Number("most", "Emoji allowed", "How many emoji one message may have.", 10, 1, 200),)

	def check(self, seen) -> Hit | None :
		number = len(_EMOJI.findall(seen.text))
		return Hit(f"{number} emoji") if number > self.settings["most"] else None
