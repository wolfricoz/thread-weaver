"""What /setup asks for each module (runbook item 11-4). The dashboard's automatic setup asks the same.

A module has one line here, or a few if something has to be asked:

	step(Modules.FEEDS, "Follow a website with `/feed add`.")                             # nothing to ask
	step(Modules.ANALYTICS, "See the numbers now with `/digest preview`.", (
		Question("channel", "Weekly digest", "Every Monday ...", CHANNEL, save=..., current=..., scope=...),))

A test fails for a module without a step. `/setup` then still switches the module on, without asking anything.

- `save(by, picked)` gets the member who asks, and the channels or roles they picked (for CHOICE the values, for SWITCH
  True or False). It must be the write path that the module's command uses, with the command's checks in it. It raises
  Refused, and may return something the member should know. It only gets what isn't set already.
- `scope` is the staff scope that the command needs; without one it's Manage Server. `owner`: only the server owner.
  Both are checked before the question is shown, and again when it's saved.
- `help` says what happens once it's saved, before that: also when a message is posted at once. Nothing may be made on
  the server that it doesn't mention.
- `starts` says what the module goes on with as soon as it's on, because it was set up before. It is shown before the
  module is switched on. Every module that does something to members or their messages needs it.
"""
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import discord

from classes.analytics import Digest
from classes.automation.common import Refused, log_change_by
from classes.automod import Rules
from classes.automod.rules import TYPES
from classes.boosts import Perks, ReadyRoles, ThankYou
from classes.discordcontrollers.forum import ForumSettings
from classes.engagement import Setup as Engagement, Starboard, Suggestions
from classes.kernel import Modules, StaffScopes
from classes.kernel.ConfigData import ConfigData
from classes.logging import Setup as Logs
from classes.logging.LogRouter import LogRouter
from classes.networks import Announcements, Networks
from classes.permissions.Roles import safe_name
from classes.safety import AntiNuke, RaidDetection, Settings, Setup as Safety
from classes.support import Durations
from classes.tickets import Panels, TranscriptSettings
from data.enums.AutoMod import ACTION_LABELS, Action
from database.transactions.AutoModRuleTransactions import AutoModRuleTransactions
from database.transactions.AutoresponderTransactions import AutoresponderTransactions
from database.transactions.CountingTransactions import CountingTransactions, RESET
from database.transactions.EscalationTransactions import EscalationTransactions
from database.transactions.FeedTransactions import FeedTransactions
from database.transactions.ForumTransactions import ForumTransactions
from database.transactions.LockScheduleTransactions import LockScheduleTransactions
from database.transactions.RoleSyncTransactions import RoleSyncTransactions
from database.transactions.TicketTransactions import TicketTransactions
from resources.configs.ConfigMapping import ConfigMapping

# The kinds of question. PLACE is any channel, or a category for the channels in it.
CHANNEL, FORUM, PLACE, ROLE, CHOICE, SWITCH = "channel", "forum", "place", "role", "choice", "switch"
CHANNEL_KINDS = {
	CHANNEL : (discord.TextChannel,),
	FORUM   : (discord.ForumChannel,),
	PLACE   : (discord.TextChannel, discord.ForumChannel, discord.VoiceChannel, discord.StageChannel, discord.CategoryChannel),
}
MAX_PICKS = 25  # what fits in one of Discord's menus
SHOWN = 5

Said = str | None
Save = Callable[[discord.Member, list | bool], Said | Awaitable[Said]]


@dataclass(frozen=True)
class Question :
	"""One thing that's asked. See the top of this file."""
	key: str
	label: str
	help: str | Callable[[discord.Guild], str]
	kind: str
	save: Save | None = None  # None: the step saves its answers together
	# What is set now: IDs, the chosen values, or whether it's on.
	current: Callable[[discord.Guild], list | bool] = lambda guild : []
	most: int = 1
	scope: str | None = None
	owner: bool = False
	# For CHOICE: value, label, description.
	options: tuple[tuple[str, str, str], ...] = ()

	def text(self, guild: discord.Guild) -> str :
		return self.help if isinstance(self.help, str) else self.help(guild)

	def refusal(self, by: discord.Member) -> str | None :
		"""Why this member can't answer it, or None."""
		if self.owner and by.id != by.guild.owner_id :
			return "Only the server owner can set this."
		if self.scope and not StaffScopes.has_scope_somewhere(by, self.scope) :
			return f"You need to be allowed to {StaffScopes.get(self.scope).label}."
		if not self.scope and not self.owner and not by.guild_permissions.manage_guild :
			return "You need Manage Server."
		return None


@dataclass(frozen=True)
class Step :
	"""What is asked for one module."""
	module: str
	next: str | Callable[[discord.Guild], str]  # what they can do after this, with its command
	questions: tuple[Question, ...] = ()
	starts: Callable[[discord.Guild], Said] = lambda guild : None
	# Why nothing has to be asked on this server any more, or None.
	done: Callable[[discord.Guild], Said] = lambda guild : None
	# For answers that belong together: gets the picked channels and roles by question.
	together: Callable[[discord.Member, dict[str, list | bool]], Awaitable[Said]] | None = None

	def after(self, guild: discord.Guild) -> str :
		"""What to do next: what is set up already, or what they can do now."""
		return self.done(guild) or (self.next(guild) if callable(self.next) else self.next)


STEPS: dict[str, Step] = {}


def step(module: str, next: str | Callable[[discord.Guild], str], questions: tuple[Question, ...] = (), **more) -> None :
	Modules.get(module)  # a typo fails when the bot starts
	if len({question.key for question in questions}) != len(questions) :
		raise ValueError(f"{module} asks two questions with the same key")
	STEPS[module] = Step(module, next, questions, **more)


def of(module: str) -> Step :
	"""The module's step. One that was forgotten asks nothing, so /setup keeps working."""
	return STEPS.get(module) or Step(module, "See its commands in `/help`.")


def _some(number: int, one: str, more: str) -> str :
	return f"{number} {one if number == 1 else more}"


def _stored(key: str) -> Callable[[discord.Guild], list[int]] :
	"""The channel that a setting has now."""
	def current(guild: discord.Guild) -> list[int] :
		found = LogRouter.channel_id(guild.id, key)
		return [found] if found else []
	return current


# == Forums ==

def _forum_ids(guild: discord.Guild) -> list[int] :
	return [row.id for row in ForumTransactions().get_all(guild.id)]


def _add_forums(by: discord.Member, forums: list[discord.ForumChannel]) -> None :
	for forum in forums :
		ForumSettings.add(by.guild.id, forum)
		log_change_by(by.guild, by, f"forum {forum.name}", "added")
	ForumSettings.forget()


def _forums_start(guild: discord.Guild) -> Said :
	forums = len(_forum_ids(guild))
	return f"what you set earlier for {_some(forums, 'forum', 'forums')}, such as checks, reminders, forms and clean-up, which " \
	       f"can close or delete posts" if forums else None


step(Modules.FORUMS, "Solved posts, forms, tag rules and more are off until you set them, per forum: `/forum`.", (
	Question("forums", "Your forums", "New posts in these forums get a message with buttons for their author: mark it solved, "
	                                  "close it, rename it. Nothing is closed or deleted unless you set that up later.",
	         FORUM, _add_forums, _forum_ids, most=MAX_PICKS),), starts=_forums_start)


# == Logs ==

def _log_to(key: str) -> Save :
	return lambda by, picked : Logs.set_channel(by.guild, by, key, picked[0])


# Moderation and Automod share it. /setup asks a question that two modules share only once.
MODERATION_LOG = Question("log", "Moderation log", "Cases and automod hits are posted here. Pick a channel only staff can see. "
                                                   "Without one, they go to the log channel of the Logging module.",
                          CHANNEL, _log_to(ConfigMapping.AUTOMOD_LOG), _stored(ConfigMapping.AUTOMOD_LOG))

step(Modules.LOGGING, "Give a kind of log its own channel with `/logging channel`, or leave channels out with `/logging ignore`.", (
	Question("channel", "Log channel", "Everything that happens on the server is logged here: messages that are edited or "
	                                   "deleted, members, roles, channels and voice. Pick a channel only staff can see.",
	         CHANNEL, _log_to(ConfigMapping.LOG_CHANNEL), _stored(ConfigMapping.LOG_CHANNEL)),))


# == Moderation ==

def _staff(group: str) -> dict :
	"""Saving and reading the roles of a staff group."""
	def save(by: discord.Member, roles: list[discord.Role]) -> str :
		return "\n".join(StaffScopes.set_role(by, group, role) for role in roles)

	return {"save" : save, "current" : lambda guild : [g.role_id for g in StaffScopes.groups(guild.id) if g.name == group]}


STAFF_HELP = ("⚠️ With the first staff role you pick, only you and members with a staff role are staff for me: Administrator or "
              "Manage Server alone no longer counts. Without any, Discord's permissions decide.")

step(Modules.MODERATION, "Use `/warn`, `/timeout`, `/kick` and `/history`. Automatic punishments are off until you make them "
                         "with `/escalation`.", (
	MODERATION_LOG,
	Question("admins", "Admin roles", f"They can set up almost everything. {STAFF_HELP}", ROLE, most=MAX_PICKS, owner=True,
	         **_staff(StaffScopes.ADMIN)),
	Question("moderators", "Moderator roles", "They can warn, time out, handle tickets and look after forums. Change what they "
	                                          "may do with `/staff group`.", ROLE, most=MAX_PICKS, owner=True,
	         **_staff(StaffScopes.MODERATOR))),
     starts=lambda guild : f"{_some(steps, 'automatic punishment', 'automatic punishments')} from `/escalation`"
     if (steps := len(EscalationTransactions().for_server(guild.id))) else None)


# == Automod ==

# Rules that suit nearly every server with their own settings.
STARTER_RULES = ("phishing", "spam_bot", "mentions", "flood", "repeats", "invites")


def _does(action: str, duration) -> str :
	return ACTION_LABELS[Action(action)] + (f" for {Durations.describe(int(duration.total_seconds()))}" if duration else "")


def _add_rules(by: discord.Member, kinds: list[str]) -> str :
	made = []
	for kind in kinds :
		row = Rules.add(by.guild.id, kind, Rules.read_settings(kind, {}))
		log_change_by(by.guild, by, f"automod rule {Rules.title(row)}", "added")
		made.append(Rules.title(row))
	return f"These automod rules are on now: {', '.join(made)}."


def _rule_kinds(guild: discord.Guild) -> list[str] :
	return sorted({row.rule_type for row in AutoModRuleTransactions().for_server(guild.id)})


def _automod_starts(guild: discord.Guild) -> Said :
	rules = [f"{Rules.title(row)} ({Rules.action_text(row)})" for row in AutoModRuleTransactions().for_server(guild.id)
	         if row.enabled and row.action in set(Action)]
	parts = [f"your automod rules: {', '.join(rules[:SHOWN])}" + (f" and {len(rules) - SHOWN} more" if rules[SHOWN :] else "")] \
		if rules else []
	if forums := len(_forum_ids(guild)) :
		parts.append(f"the checks you set with `/forum` for {_some(forums, 'forum', 'forums')}, if the Forums module is on")
	return "; ".join(parts) or None


step(Modules.AUTOMOD, "Change a rule, make more, or let roles and channels past one with `/automod`.", (
	Question("rules", "Rules to start with", "A rule works as soon as you save it, for every new message. Staff are skipped.\n"
	         + "\n".join(f"- **{TYPES[kind].label}**: {_does(TYPES[kind].action, TYPES[kind].duration)}" for kind in STARTER_RULES),
	         CHOICE, _add_rules, _rule_kinds, most=len(STARTER_RULES), scope=StaffScopes.MANAGE_AUTOMOD,
	         options=tuple((kind, TYPES[kind].label, TYPES[kind].help) for kind in STARTER_RULES)),
	MODERATION_LOG), starts=_automod_starts)


# == Safety ==

def _antinuke_help(guild: discord.Guild) -> str :
	"""What it will do, with the limits of this server, and who it could hit by mistake."""
	lines = [f"Stops a staff account or bot that takes the server apart. Counted per person, over {AntiNuke.WINDOW // 60} minutes:"]
	for threat, (_, label, _) in AntiNuke.WATCHED.items() :
		if limit := AntiNuke.limit_of(guild.id, threat) :
			lines.append(f"- {label}, {limit} or more: {AntiNuke.RESPONSES[AntiNuke.response_to(guild.id, threat)]}")
	lines.append("It ignores you, me, and who you trust with `/antinuke trust`.")
	if bots := AntiNuke.untrusted_bots(guild) :
		names = ", ".join(safe_name(bot.name) for bot in bots[:SHOWN]) + (f" and {len(bots) - SHOWN} more" if bots[SHOWN :] else "")
		lines.append(f"⚠️ These bots have staff permissions and aren't trusted: {names}. Trust the ones that kick or ban first.")
	return "\n".join(lines)


def _raid_help(guild: discord.Guild) -> str :
	minutes = RaidDetection.number(guild.id, ConfigMapping.RAID_TIMEOUT_MINUTES)
	joins, seconds = (RaidDetection.number(guild.id, key) for key in (ConfigMapping.RAID_JOINS, ConfigMapping.RAID_JOIN_SECONDS))
	return (f"When many members join at once (now: {joins} within {seconds} seconds) or the chat floods, I lock the channels above "
	        f"and pause the invites until it's quiet" + (f", and time out new members who write for {minutes} minutes" if minutes else "")
	        + ". I never ban.")


def _switch(change: Callable[[discord.Member, bool], None]) -> Save :
	return lambda by, on : change(by, on)


def _raid_channels(by: discord.Member, places: list) -> None :
	for place in places :
		Safety.add_raid_channel(by, place)


def _safety_starts(guild: discord.Guild) -> Said :
	parts = [name for name, key in (("anti-nuke", ConfigMapping.ANTINUKE_ENABLED), ("raid detection", ConfigMapping.RAID_ENABLED),
	                                 ("staff mode", ConfigMapping.STAFFMODE_ENABLED))
	         if Settings.switched_on(guild.id, key)]
	return f"{', '.join(parts)}, which you had on before" if parts else None


step(Modules.SAFETY, "In an emergency, `/panic on` locks every channel at once. `/safety status` shows what is on. With "
                       "`/staffmode setup`, staff ask for strong permissions when they need them.", (
	Question("alerts", "Safety alerts", "Alerts are posted here, and always sent to the server owner's DMs. Pick a channel only "
	                                    "staff can see.", CHANNEL, lambda by, picked : Safety.set_alert_channel(by, picked[0]),
	         _stored(ConfigMapping.SAFETY_ALERT_CHANNEL), owner=True),
	Question("antinuke", "Anti-nuke", _antinuke_help, SWITCH, _switch(Safety.switch_antinuke),
	         lambda guild : Settings.switched_on(guild.id, ConfigMapping.ANTINUKE_ENABLED), owner=True),
	Question("raid_channels", "Channels to lock in a raid", "The channels where new members can write. They get their own "
	                                                        "permissions back afterwards.", PLACE, _raid_channels,
	         lambda guild : sorted(ConfigData().get_id_list(guild.id, ConfigMapping.RAID_CHANNELS)), most=MAX_PICKS,
	         scope=StaffScopes.PANIC_MODE),
	Question("raid", "Raid detection", _raid_help, SWITCH, _switch(Safety.switch_raid),
	         lambda guild : Settings.switched_on(guild.id, ConfigMapping.RAID_ENABLED), scope=StaffScopes.PANIC_MODE)),
     starts=_safety_starts)


# == Engagement ==

def _start_counting(by: discord.Member, picked: list[discord.TextChannel]) -> None :
	Engagement.start_counting(by, picked[0], RESET)


def _set_suggestions(by: discord.Member, picked: list[discord.ForumChannel]) -> Said :
	Engagement.set_suggestions(by, picked[0])
	missing = Suggestions.missing_tags(picked[0])
	return (f"{picked[0].mention} has no tags for the state of a suggestion yet. `/suggestion setup` can make them."
	        if missing else None)


def _counting_ids(guild: discord.Guild) -> list[int] :
	return [row.channel_id for row in CountingTransactions().for_server(guild.id)]


def _starboard(guild: discord.Guild) -> list[int] :
	now = Starboard.stored(guild.id)
	return [now.channel_id] if now else []


def _suggestions(guild: discord.Guild) -> list[int] :
	now = Suggestions.forum_id(guild.id)
	return [now] if now else []


step(Modules.ENGAGEMENT, "Change these with `/counting`, `/suggestion` and `/starboard`.", (
	Question("counting", "Counting channel", "Members count up here in turns. A wrong number starts the count again at 1, and two in "
	                                         "a row by the same member are deleted. I post a message here now to explain it.", CHANNEL, _start_counting, _counting_ids,
	         scope=StaffScopes.MANAGE_ENGAGEMENT),
	Question("suggestions", "Suggestions forum", "New posts here get buttons to vote, and staff decide on them.", FORUM,
	         _set_suggestions, _suggestions, scope=StaffScopes.MANAGE_ENGAGEMENT),
	Question("starboard", "Starboard", "Messages that get enough ⭐ are copied to this channel.", CHANNEL,
	         lambda by, picked : Engagement.set_starboard(by, picked[0]), _starboard, scope=StaffScopes.MANAGE_ENGAGEMENT)),
     starts=lambda guild : f"counting in {_some(channels, 'channel', 'channels')}"
     if (channels := len(_counting_ids(guild))) else None)


# == Boosts and the digest ==

def _thank_boosters(by: discord.Member, picked: list[discord.TextChannel]) -> None :
	ThankYou.check_channel(by, picked[0])
	ThankYou.set_channel(by.guild, picked[0])
	log_change_by(by.guild, by, "boost thank-you channel", picked[0].mention)


step(Modules.BOOSTS, "Give boosters extra roles, or let them make a role of their own, with `/boost setup`.", (
	Question("ready", "Roles for boosters to pick", "Each booster can pick one of these roles with `/boostrole choose`. They lose it "
	                                                "3 days after their boost ends.", ROLE,
	         lambda by, picked : ReadyRoles.set_roles(by, picked), lambda guild : [role.id for role in ReadyRoles.roles(guild)],
	         most=Perks.MAX_ROLES, scope=StaffScopes.MANAGE_BOOSTS),
	Question("thanks", "Thank-you messages", "I thank every new booster in this channel, by name.", CHANNEL, _thank_boosters,
	         _stored(ConfigMapping.BOOST_THANKS_CHANNEL), scope=StaffScopes.MANAGE_BOOSTS),),
     starts=lambda guild : f"giving boosters {_some(roles, 'extra role', 'extra roles')}"
     if (roles := len(Perks.roles(guild))) else None)


def _set_digest(by: discord.Member, picked: list[discord.TextChannel]) -> Said :
	Digest.check_channel(by, picked[0])
	Digest.set_channel(by.guild.id, picked[0])
	log_change_by(by.guild, by, ConfigMapping.DIGEST_CHANNEL, picked[0].mention)
	return f"Everyone can see {picked[0].mention}, and so the weekly digest." if Digest.is_public(picked[0]) else None


step(Modules.ANALYTICS, "See the numbers now with `/digest preview`.", (
	Question("digest", "Weekly digest", "Every Monday at 09:00, last week's numbers. Totals only, no names.", CHANNEL,
	         _set_digest, _stored(ConfigMapping.DIGEST_CHANNEL), scope=StaffScopes.MANAGE_ANALYTICS),))


# == Server networks ==

def _networks_start(guild: discord.Guild) -> Said :
	network = Networks.network_of(guild)
	if network is None :
		return None
	here = network.home_server_id == guild.id
	pairs = RoleSyncTransactions().for_network(network.id) if here else RoleSyncTransactions().for_target(network.id, guild.id)
	return (f"{_some(len(pairs), 'synced role', 'synced roles')} from this server to others in your network" if here else
	        f"giving members {_some(len(pairs), 'synced role', 'synced roles')} of your network") if pairs else None


step(Modules.NETWORKS, "Link the servers you own with `/network create` (premium). A server that was linked already needs nothing "
                       "more.", (
	Question("channel", "Announcements from your network", "What is posted for every server in your network with `/network "
	                                                       "announce` goes here. Without a channel, this server gets none.",
	         CHANNEL, lambda by, picked : Announcements.set_channel(by, picked[0]),
	         _stored(ConfigMapping.NETWORK_ANNOUNCE_CHANNEL), scope=StaffScopes.ANNOUNCE),),
     starts=_networks_start)


# == Tickets ==

TICKET_TYPE = "Support"


async def _open_tickets(by: discord.Member, picked: dict[str, list | bool]) -> str :
	"""A panel with one type of ticket, posted. If one part is refused, the parts before it are taken back."""
	if len(picked) < 2 :
		raise Refused("Pick both a channel and a staff role for tickets.")
	channel, role = picked["channel"][0], picked["role"][0]
	if why := Panels.problem(channel, role, TICKET_TYPE) :
		raise Refused(why)
	panel = Panels.create_panel(by, channel, None, None)
	try :
		Panels.add_type(by, panel, TICKET_TYPE, role, channel)
		posted = await Panels.post(by, panel)
	except Refused :
		await Panels.delete_panel(by, panel)
		raise
	return f"The ticket panel: {posted}{Panels.notes(channel, role)}"


def _transcripts(guild: discord.Guild) -> str :
	"""Not a question: whoever switches them on has to accept terms first."""
	return " To store a copy of closed tickets, use `/ticket transcripts on`." \
		if TranscriptSettings.available() and not TranscriptSettings.switched_on(guild.id) else ""


step(Modules.TICKETS, lambda guild : "Add kinds of tickets with `/ticket type add`, and let members DM your staff with `/modmail`."
                                     + _transcripts(guild), (
	Question("channel", "Where members open tickets", f"I post a message with a **{TICKET_TYPE}** button here now. Each ticket is a "
	                                                  f"private thread in this channel.", CHANNEL,
	         scope=StaffScopes.MANAGE_TICKETS),
	Question("role", "Who handles tickets", "This role is added to every ticket.", ROLE, scope=StaffScopes.MANAGE_TICKETS)),
     done=lambda guild : "You have a ticket panel already. Change it with `/ticket`." + _transcripts(guild)
     if TicketTransactions().panels(guild.id) else None, together=_open_tickets)


# == Nothing to ask ==

step(Modules.ROLES, "Make a panel where members pick their own roles with `/rolepanel create`.")
step(Modules.FEEDS, "Follow a website, Bluesky or Twitch with `/feed add`.",
     starts=lambda guild : f"{_some(feeds, 'feed', 'feeds')} that post in your channels"
     if (feeds := len(FeedTransactions().for_server(guild.id))) else None)
step(Modules.AUTOMATION, "Make automatic answers with `/autoresponder add`, and saved ones with `/tags create`.",
     starts=lambda guild : _some(answers, "autoresponder", "autoresponders")
     if (answers := sum(bool(row.enabled) for row in AutoresponderTransactions().for_server(guild.id))) else None)
step(Modules.UTILITY, "Try `/lock`, `/sticky`, `/afk` and `/userinfo`.",
     starts=lambda guild : f"{_some(times, 'schedule', 'schedules')} for locking channels"
     if (times := sum(bool(row.enabled) for row in LockScheduleTransactions().for_server(guild.id))) else None)
