"""Too many mentions in one message, and trying to mention everyone."""
import re

from classes.automod.rules import Hit, Number, Rule, rule_type

_CODE = re.compile(r"```.*?```|`[^`]*`", re.DOTALL)
_EVERYONE = re.compile(r"@(?:everyone|here)\b")


@rule_type
class Mentions(Rule) :
	"""Mass mentions."""
	kind = "mentions"
	label = "Mass mentions"
	help = "Messages that mention many members or roles, or try @everyone or @here without the permission for it."
	says = "Mentioned too many people"
	fields = (Number("most", "Mentions allowed", "How many different members and roles one message may mention.", 5, 1, 50),)

	def check(self, seen) -> Hit | None :
		message = seen.message
		mentioned = len({*message.raw_mentions, *message.raw_role_mentions})
		if mentioned > self.settings["most"] :
			return Hit(f"{mentioned} mentions")
		# mention_everyone: Discord let it through, so they have the permission.
		if not message.mention_everyone and "@" in message.content and _EVERYONE.search(_CODE.sub("", message.content)) :
			return Hit("@everyone or @here without permission")
		return None
