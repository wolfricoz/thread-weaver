"""What embeds, autoresponders and tags share: names, refusals and the setting-change log (section 06)."""
import unicodedata

import discord
from discord.app_commands import Choice

from classes.kernel.Queue import Queue
from classes.kernel.config.utils import ConfigUtils

MAX_NAME = 50


class Refused(ValueError) :
	"""Something that can't be saved or done. The text says why, for whoever asked."""


def clean_name(name: str) -> str :
	"""The name as it's stored: lower case, single spaces. Without backticks, so `name` in a message stays harmless."""
	name = " ".join(name.split()).lower()
	if not name :
		raise Refused("The name can't be empty.")
	if len(name) > MAX_NAME :
		raise Refused(f"A name can be at most {MAX_NAME} characters long; this is {len(name)}.")
	if "`" in name or any(unicodedata.category(character) in ("Cc", "Cs") for character in name) :
		raise Refused("A name can't contain a backtick (`) or control characters.")
	return name


def name_choices(names: list[str], current: str) -> list[Choice[str]] :
	"""Autocomplete: the names that contain what was typed so far. Discord shows at most 25."""
	typed = " ".join(current.split()).lower()
	return [Choice(name=name, value=name) for name in names if typed in name][:25]


def log_change(interaction: discord.Interaction, what: str, change: str | None) -> None :
	"""Posts "`what`: change" in the log of setting changes; None shows as removed. Names only: this also reaches the
	bot's own log, which never gets the texts staff write."""
	log_change_by(interaction.guild, interaction.user, what, change)


def log_change_by(guild: discord.Guild, user: discord.abc.User, what: str, change: str | None) -> None :
	"""log_change() for a change that didn't come from a command, such as one made on the dashboard."""
	log_changes_by(guild, user, {what : change}, priority=0)


def log_changes_by(guild: discord.Guild, user: discord.abc.User, changes: dict, priority: int = 1) -> None :
	"""The same for settings, with their new values: {key: value}."""
	Queue().add(ConfigUtils.log_change(guild, changes, user_name=user.mention), priority=priority)


def pages(lines: list[str], size: int = 1900) -> list[str] :
	"""Joins lines into texts that each fit in one message."""
	joined = [""]
	for line in lines :
		if joined[-1] and len(joined[-1]) + len(line) + 1 > size :
			joined.append("")
		joined[-1] += f"{line}\n"
	return joined


async def send_pages(interaction: discord.Interaction, lines: list[str]) -> None :
	"""Answers a command privately with these lines, in as many messages as it takes."""
	first, *rest = pages(lines)
	await interaction.response.send_message(first, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
	for page in rest :
		await interaction.followup.send(page, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
