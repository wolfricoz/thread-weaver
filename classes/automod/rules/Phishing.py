"""Links to domains known for phishing and scams (classes/automod/PhishingFeed.py)."""
from datetime import timedelta

from classes.automod import PhishingFeed
from classes.automod.rules import Hit, Lines, Rule, rule_type
from classes.automod.rules.text import all_hosts, domain_line, listed
from data.enums.AutoMod import Action


@rule_type
class Phishing(Rule) :
	"""Links to known phishing sites."""
	kind = "phishing"
	label = "Phishing links"
	help = "Messages with a link to a site known for phishing or scams. The list is refreshed every hour."
	says = "Posted a phishing link"
	refusal = "It has a link in it to a site known for phishing."
	checks_text = True
	action = Action.TIMEOUT
	duration = timedelta(days=1)
	fields = (Lines("allowed", "Domains you allow", "One per line, for a site that is on the list by mistake.",
	                clean=domain_line),)

	def __init__(self, settings: dict) :
		super().__init__(settings)
		self.allowed = frozenset(self.settings["allowed"])

	def check(self, seen) -> Hit | None :
		for name in all_hosts(seen.clean) :
			found = PhishingFeed.match(name)
			if found and not listed(name, self.allowed) :
				return Hit(found)
		return None

	@classmethod
	def warning(cls) -> str :
		if PhishingFeed.size() :
			return ""
		return "The bot has no list of phishing sites right now, so this rule doesn't catch anything yet."
