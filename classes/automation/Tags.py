"""Saving tags (runbook items 06-6 and 11-3): the write path of `/tags` and the dashboard. `/tag` posts them.

Whoever calls these checks the "tags.manage" scope. A refusal is raised with its reason.
"""
import discord

from classes.automation import Actions, Embeds
from classes.automation.Actions import Reply
from classes.automation.common import Refused, clean_name, log_change_by
from database.transactions.TagTransactions import TagTransactions

Embeds.register_use("tags", lambda guild_id, embed_id : TagTransactions().names_with_embed(guild_id, embed_id))


def check_new(guild_id: int, name: str) -> str :
	"""The name as it's stored. Raises Refused if a new tag can't have it."""
	name = clean_name(name)
	if TagTransactions().by_name(guild_id, name) is not None :
		raise Refused(_taken(name))
	return name


def _taken(name: str) -> str :
	return f"There already is a tag called `{name}`. Change it with `/tags edit`."


def create(by: discord.Member, name: str, answer: Reply) -> str :
	"""Saves a new tag and returns its name as it's stored."""
	name = clean_name(name)
	Actions.check(by.guild, answer)
	if not TagTransactions().add(by.guild.id, name, answer.text, answer.embed_id, by.id) :
		raise Refused(_taken(name))
	log_change_by(by.guild, by, f"tag {name}", "added")
	return name


def change(by: discord.Member, name: str, answer: Reply) -> None :
	Actions.check(by.guild, answer)
	if not TagTransactions().update(by.guild.id, name, answer.text, answer.embed_id) :
		raise Refused("This tag was deleted. Make it again with `/tags create`.")
	log_change_by(by.guild, by, f"tag {name}", "changed")


def remove(by: discord.Member, name: str) -> None :
	TagTransactions().remove(by.guild.id, name)
	log_change_by(by.guild, by, f"tag {name}", None)
