"""Automod's rule types. A server's rules (automod_rules) are each one of these, with its own settings.

Adding a type: a file here with a class like the others, and its name in the import at the end of this file.

	@rule_type
	class Shouting(Rule) :
		kind, label, help = "shouting", "Shouting", "Messages in capitals"
		says = "Posted a message in capitals"             # to the member, followed by "in #channel"; stored with the case
		fields = (Number("percent", "Capitals, in percent", "...", 70, 1, 100),)

		def check(self, seen) :                           # runs for every message, so no waiting and no database
			return Hit() if ... else None

- The object is made once per rule and kept until the rule changes, so it can hold counters. Prepare in __init__.
- A check that needs Discord returns a Hit from check() and decides in confirm(), which runs only then.
- Hit.detail goes in the log and the case: the rule's own text (the word staff put in), never the message's.
- A type that counts messages sets `burst`: how many seconds the hits after the first belong to the same offence. The
  messages go, but the member is punished once. It must skip messages that don't count (seen.counts).
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from functools import cached_property

import discord

from classes.automation.common import Refused
from classes.automod.rules import text as texts
from data.enums.AutoMod import Action


# == Settings ==

@dataclass(frozen=True)
class Field :
	"""One setting of a rule type, as asked for in the form (views/automod/RuleForm.py)."""
	key: str
	label: str
	help: str
	default: object = None
	long = False

	def read(self, typed: str) -> object :
		"""The value for what was typed. Raises Refused."""
		raise NotImplementedError

	def show(self, value) -> str :
		return str(value)


@dataclass(frozen=True)
class Number(Field) :
	"""A whole number between two limits."""
	low: int = 1
	high: int = 100

	def read(self, typed: str) -> int :
		typed = typed.strip()
		if not typed :
			return self.default
		if not (typed.isascii() and typed.isdecimal() and self.low <= int(typed[:9]) <= self.high) :
			raise Refused(f"**{self.label}** must be a number from {self.low} to {self.high}.")
		return int(typed)


@dataclass(frozen=True)
class Lines(Field) :
	"""A list, one item per line. `clean` turns a line into what is stored, or raises Refused."""
	default: object = ()
	clean: Callable[[str], str] = str
	most: int = 200
	long = True

	def read(self, typed: str) -> list[str] :
		found = list(dict.fromkeys(self.clean(line.strip()) for line in typed.splitlines() if line.strip()))
		if len(found) > self.most :
			raise Refused(f"**{self.label}** can have at most {self.most} lines.")
		return found

	def show(self, value) -> str :
		return "\n".join(value)


# == What a rule looks at ==

class Seen :
	"""A message, or only a text, with what rules need to know. Each part is worked out at most once."""

	def __init__(self, text: str, message: discord.Message | None = None, counts: bool = False,
	             guild: discord.Guild | None = None) :
		self.text = text
		self.guild = guild or getattr(message, "guild", None)
		self.message = message
		# Whether it counts for floods and repeats: an edited message has been counted already.
		self.counts = counts

	@classmethod
	def of(cls, message: discord.Message) -> "Seen" :
		"""With what it forwards, and the words of a poll: those are ways around a filter otherwise."""
		parts = [message.content, *(snapshot.content for snapshot in message.message_snapshots)]
		if message.poll is not None :
			parts += [message.poll.question, *(answer.text for answer in message.poll.answers)]
		return cls("\n".join(part for part in parts if part), message, counts=message.edited_at is None)

	@cached_property
	def attachments(self) -> list[discord.Attachment] :
		if self.message is None :
			return []
		return [*self.message.attachments, *(a for s in self.message.message_snapshots for a in s.attachments)]

	@cached_property
	def clean(self) -> str :
		return texts.clean(self.text)

	@cached_property
	def flat(self) -> str :
		"""In lower case, on one line, with single spaces."""
		return " ".join(self.clean.casefold().split())

	@cached_property
	def links(self) -> list[str] :
		"""The domains of the links in the text."""
		return texts.link_hosts(self.clean)

	@property
	def author_id(self) -> int :
		return self.message.author.id


@dataclass(frozen=True)
class Hit :
	"""A rule that was broken."""
	detail: str = ""
	# Earlier messages that belong to it and go too: channel ID, message ID.
	others: tuple[tuple[int, int], ...] = ()
	# Whatever the rule wants to give from confirm() to entry().
	data: object = field(default=None, repr=False)


@dataclass
class Done :
	"""What happened about a hit, for its log entry."""
	action: Action
	deleted: bool = False
	case: object = None  # a CaseResult (classes/moderation/Cases.py)
	problem: str = ""
	repeat: bool = False  # part of an offence the member was just punished for


class Rule :
	"""One rule of a server. See the top of this file."""
	kind = ""
	label = ""
	help = ""
	says = ""
	fields: tuple[Field, ...] = ()
	# What a new rule does unless staff choose something else.
	action = Action.DELETE
	duration: timedelta | None = None
	burst = 0
	# Also checks texts that aren't messages, such as an AFK message. Then `refusal` is what the member is told.
	checks_text = False
	refusal = ""
	# The rule is about chosen channels (settings["channels"]) instead of everywhere but the exempt ones.
	for_channels = False

	def __init__(self, settings: dict) :
		self.settings = {f.key : f.default for f in self.fields} | settings

	def check(self, seen: Seen) -> Hit | None :
		raise NotImplementedError

	async def confirm(self, seen: Seen, hit: Hit) -> Hit | None :
		return hit

	def entry(self, seen: Seen, hit: Hit, done: Done) :
		"""A LogEntry of the rule's own, or None for the usual one."""
		return None

	@classmethod
	def warning(cls) -> str :
		"""Something staff should know when they make this rule."""
		return ""


TYPES: dict[str, type[Rule]] = {}


def rule_type(cls: type[Rule]) -> type[Rule] :
	TYPES[cls.kind] = cls
	return cls


from classes.automod.rules import Attachments, Caps, ChannelMode, Emoji, Flood, Forum, Invites, Links, Mentions, \
	Phishing, Repeats, SpamBot, Words, Zalgo  # noqa: E402, F401
