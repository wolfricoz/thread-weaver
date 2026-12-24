"""Links: every link, every link except to some domains, or only links to some domains."""
import re

from classes.automod.rules import Hit, Lines, Rule, rule_type
from classes.automod.rules.text import all_hosts, domain_line, link_hosts, listed


@rule_type
class Links(Rule) :
	"""Links, with lists of allowed and blocked domains."""
	kind = "links"
	label = "Links"
	help = ("Messages with a link. With blocked domains: only links to those. With allowed domains: links to anything else. "
	        "With neither: every link. Links to messages in this server are always fine.")
	says = "Posted a link that isn't allowed"
	refusal = "It has a link in it that isn't allowed on this server."
	checks_text = True
	fields = (Lines("blocked", "Blocked domains", "One per line, such as example.com. Also covers its subdomains.",
	                clean=domain_line),
	          Lines("allowed", "Allowed domains", "One per line. Fill this in to stop links to every other domain.",
	                clean=domain_line))

	def __init__(self, settings: dict) :
		super().__init__(settings)
		self.blocked = frozenset(self.settings["blocked"])
		self.allowed = frozenset(self.settings["allowed"])

	def check(self, seen) -> Hit | None :
		if self.blocked :
			for name in all_hosts(seen.clean) :
				if found := listed(name, self.blocked) :
					return Hit(found)
			if not self.allowed :
				return None
		if not seen.links :
			return None
		# Links to a message or channel here lead nowhere else.
		own = rf"https?://(?:ptb\.|canary\.)?discord(?:app)?\.com/channels/{getattr(seen.guild, 'id', 0)}(?:/\d+)*(?!\S*@)"
		for name in link_hosts(re.sub(own, " ", seen.clean, flags=re.IGNORECASE)) :
			if not listed(name, self.allowed) :
				return Hit("a domain that isn't on the list" if self.allowed else "")
		return None
