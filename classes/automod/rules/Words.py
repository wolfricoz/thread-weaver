"""Words and regexes that aren't allowed. Another place that shows a member's words to others can ask the same rules:
Engine.word_problem() and Engine.text_problem()."""
from classes.automation.common import Refused
from classes.automation.Triggers import BadPattern, MatchType, Trigger
from classes.automod.rules import Hit, Lines, Rule, rule_type
from classes.automod.rules.text import clean

MAX_WORD = 100


def _word(line: str) -> str :
	if len(line) > MAX_WORD :
		raise Refused(f"A word or phrase can be at most {MAX_WORD} characters long.")
	middle = _Word(line).text
	if not middle :
		raise Refused("A `*` needs a word next to it.")
	if "*" in middle :
		raise Refused("A `*` only works at the start or end of a word or phrase.")
	return line


def _regex(line: str) -> str :
	try :
		return Trigger(MatchType.REGEX, line).pattern
	except BadPattern as e :
		raise Refused(str(e)) from e


class _Word :
	"""A word or phrase to find as a whole. A * at an end lets it be part of a longer word there."""

	def __init__(self, line: str) :
		self.line = line
		text = " ".join(clean(line).casefold().split())
		self.text = text.strip("*").strip()
		# A sign at the end, such as in "c++", needs no space after it to be whole.
		self.whole_start = not text.startswith("*") and self.text[:1].isalnum()
		self.whole_end = not text.endswith("*") and self.text[-1:].isalnum()

	def found(self, text: str) -> bool :
		start = text.find(self.text)
		while start != -1 :
			end = start + len(self.text)
			if not (self.whole_start and text[start - 1 : start].isalnum() or self.whole_end and text[end : end + 1].isalnum()) :
				return True
			start = text.find(self.text, start + 1)
		return False


@rule_type
class Words(Rule) :
	"""Words, phrases and regexes."""
	kind = "words"
	label = "Words"
	help = "Messages with a word, phrase or regex from your lists. Capitals, styled letters and hidden characters don't matter."
	says = "Used a word that isn't allowed"
	refusal = "It has a word in it that isn't allowed on this server."
	checks_text = True
	fields = (Lines("words", "Words and phrases", "One per line. word finds only that word, word* also words that start with it.",
	                clean=_word),
	          Lines("regexes", "Regexes", "One per line, for what words can't do. Look-arounds don't work.", clean=_regex))

	def __init__(self, settings: dict) :
		super().__init__(settings)
		self.words = [_Word(line) for line in self.settings["words"]]
		self.regexes = [Trigger(MatchType.REGEX, _regex(line)) for line in self.settings["regexes"]]
		if not self.words and not self.regexes :
			raise Refused("Fill in at least one word or regex.")

	def check(self, seen) -> Hit | None :
		for word in self.words :
			if word.found(seen.flat) :
				return Hit(word.line)
		for regex in self.regexes :
			if regex.matches_text(seen.clean) :
				return Hit(f"regex {regex.pattern}")
		return None
