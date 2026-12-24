"""The same message again and again, over all channels together."""
from classes.automod.rules import Hit, Number, Rule, rule_type
from classes.automod.rules.counters import take_others, Window


@rule_type
class Repeats(Rule) :
	"""The same message several times."""
	kind = "repeats"
	label = "Repeated messages"
	help = "Members who post the same message several times, in one channel or several. The copies go as well."
	says = "Posted the same message several times"
	fields = (Number("times", "Times", "This many times the same message...", 4, 2, 50),
	          Number("seconds", "Seconds", "...within this many seconds is too often.", 60, 5, 3600))

	def __init__(self, settings: dict) :
		super().__init__(settings)
		self.burst = self.settings["seconds"]
		self.window = Window(self.settings["seconds"])

	def check(self, seen) -> Hit | None :
		if not seen.counts :
			return None
		message = seen.message
		what = (seen.flat, *(sticker.id for sticker in message.stickers), *((a.filename, a.size) for a in seen.attachments))
		if what == ("",) :
			return None
		# Only a hash is kept of what they wrote.
		counted = self.window.add((seen.author_id, hash(what)), message)
		if len(counted) < self.settings["times"] :
			return None
		return Hit(f"{self.settings['times']} times in {self.settings['seconds']} seconds", take_others(counted))
