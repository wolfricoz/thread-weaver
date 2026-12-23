"""The forum checks as automod rules: minimum length, blacklist, patterns, required patterns and duplicates.

They keep their settings per forum (/forum, tables forums and forum_patterns) and their own actions, in
classes/discordcontrollers/forum/AutoMod.py. This only fits them into the engine, so they aren't rows in automod_rules.
"""
import discord

from classes.discordcontrollers.forum.AutoMod import AutoMod, AutoModActions
from data.enums.AutoMod import Action

KINDS = {
	AutoModActions.SHORT     : ("forum_length", Action.DELETE),
	AutoModActions.BLOCK     : ("forum_blocked", Action.DELETE),
	AutoModActions.REQUIRED  : ("forum_required", Action.DELETE),
	AutoModActions.DUPLICATE : ("forum_duplicate", Action.DELETE),
	AutoModActions.WARN      : ("forum_warning", Action.LOG),
}
LABELS = {
	"forum_length"    : "Forum: too short",
	"forum_blocked"   : "Forum: blocked words",
	"forum_required"  : "Forum: something missing",
	"forum_duplicate" : "Forum: duplicate post",
	"forum_warning"   : "Forum: content warning",
}


def applies(channel) -> bool :
	"""Whether the channel is a post in a registered forum."""
	return bool(AutoMod().is_enabled(channel))


async def check(message: discord.Message) -> tuple[bool | None, tuple[str, Action] | None] :
	"""Runs the forum's checks and carries out what they decide. Returns AutoMod.run()'s answer (False: removed, None: a
	warning that no log wanted) and the kind of hit with its action, if there was one."""
	taken = []
	result = await AutoMod().run(message, taken.append)
	return result, KINDS.get(taken[0]) if taken else None
