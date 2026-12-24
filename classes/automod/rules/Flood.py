"""Too many messages in a short time, over all channels together."""
from classes.automod.rules import Hit, Number, Rule, rule_type
from classes.automod.rules.counters import take_others, Window


@rule_type
class Flood(Rule) :
	"""Many messages in a few seconds."""
	kind = "flood"
	label = "Flood"
	help = "Members who post many messages in a few seconds, in one channel or several. Those messages go as well."
	says = "Posted too many messages in a short time"
	fields = (Number("messages", "Messages", "This many messages...", 6, 3, 50),
	          Number("seconds", "Seconds", "...within this many seconds is a flood.", 5, 2, 120))

	def __init__(self, settings: dict) :
		super().__init__(settings)
		self.burst = self.settings["seconds"] + 5
		self.window = Window(self.settings["seconds"])

	def check(self, seen) -> Hit | None :
		if not seen.counts :
			return None
		counted = self.window.add(seen.author_id, seen.message)
		if len(counted) < self.settings["messages"] :
			return None
		return Hit(f"{self.settings['messages']} messages in {self.settings['seconds']} seconds", take_others(counted))
