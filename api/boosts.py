"""What boosters get, for the dashboard (runbook item 11-3): what `/boost setup` changes, through classes/boosts.

A member can only pick roles below their own highest role, for the extra roles and as the role that boosters' own roles go
under. Who boosts, and which roles they made, has no route.
"""
from typing import Annotated

import discord
from pydantic import Field

from api.embeds import require_embed
from api.helpers.setup import Body, Id, TEXT, asks, channel_of, log, readable, role_of, setup_router, text_id
from classes.automation.common import Refused
from classes.automation.context import MESSAGE_PLACEHOLDERS
from classes.boosts import CustomRoles, Perks, ThankYou
from classes.kernel.Modules import BOOSTS
from classes.kernel.StaffScopes import MANAGE_BOOSTS
from classes.permissions.Roles import automatic_role_problem
from resources.configs.ConfigMapping import ConfigMapping

router = setup_router()


class PerkRoles(Body) :
	"""All extra roles for boosters. A role that isn't in the list any more is taken from them."""
	role_ids: Annotated[list[Id], Field(max_length=Perks.MAX_ROLES)]


class ThankYouText(Body) :
	"""The message: a text, a saved embed, or both. Neither: the default text."""
	text: Annotated[str, Field(max_length=ThankYou.MAX_TEXT)] | None = None
	embed_id: Id | None = None


class ThankYouSettings(Body) :
	"""What to change; anything left out stays. A channel of null: no thank-you message."""
	channel_id: Id | None = None
	message: ThankYouText | None = None


class Anchor(Body) :
	"""The role that boosters' own roles go just below; null: they can't make one."""
	role_id: Id | None


def as_data(guild: discord.Guild) -> dict :
	perks, thanks, anchor = Perks.roles(guild), ThankYou.channel_id(guild.id), CustomRoles.anchor_id(guild.id)
	return {
		"roles"     : [{"role_id" : str(role.id), "problem" : readable(guild, automatic_role_problem(role) or "") or None}
		               for role in perks],
		"thank_you" : {"channel_id" : text_id(thanks), "missing" : thanks is not None and guild.get_channel(thanks) is None,
		               "message"    : {"text" : ThankYou.text(guild.id), "embed_id" : text_id(ThankYou.embed_id(guild.id))},
		               "default"    : ThankYou.DEFAULT_TEXT},
		"own_roles" : {"role_id"  : text_id(anchor),
		               "problems" : [readable(guild, problem) for problem in CustomRoles.anchor_problems(guild)]},
	}


@router.get("/boosts/{guildid}")
async def get_boosts(guildid: int, by: discord.Member = asks(BOOSTS, scope=MANAGE_BOOSTS)) :
	"""The extra roles, the thank-you message, and the role that boosters' own roles go under."""
	return as_data(by.guild) | {
		"placeholders" : {**MESSAGE_PLACEHOLDERS, **ThankYou.PLACEHOLDERS},
		"limits"       : {"roles" : Perks.MAX_ROLES, "text" : ThankYou.MAX_TEXT},
	}


@router.put("/boosts/{guildid}/roles")
async def set_perk_roles(guildid: int, change: PerkRoles, by: discord.Member = asks(BOOSTS, scope=MANAGE_BOOSTS)) :
	"""Replaces the list of extra roles, and gives and takes them for everyone who boosts now."""
	Perks.set_roles(by, list({role_id : role_of(by.guild, role_id) for role_id in change.role_ids}.values()))
	return as_data(by.guild)


@router.put("/boosts/{guildid}/thank-you")
async def set_thank_you(guildid: int, changes: ThankYouSettings, by: discord.Member = asks(BOOSTS, scope=MANAGE_BOOSTS)) :
	"""Changes where new boosters are thanked, and with what."""
	guild, given = by.guild, changes.given()
	if not given :
		raise Refused("Pick something to change.")
	channel, message = channel_of(guild, changes.channel_id, TEXT), changes.message or ThankYouText()
	embed = "" if message.embed_id is None else require_embed(guildid, message.embed_id).name
	if channel is not None :
		ThankYou.check_channel(by, channel)
	if "channel_id" in given :  # first: it can refuse, and then the message must stay too
		ThankYou.set_channel(guild, channel)
		log(by, "boost thank-you channel", channel.mention if channel else None)
	if "message" in given :
		ThankYou.set_message(guild, message.text or "", embed)
		log(by, "boost thank-you message", "changed")
	return as_data(guild)


@router.put("/boosts/{guildid}/own-roles")
async def set_anchor(guildid: int, change: Anchor, by: discord.Member = asks(BOOSTS, scope=MANAGE_BOOSTS)) :
	"""Picks the role that boosters' own roles go just below."""
	role = role_of(by.guild, change.role_id)
	CustomRoles.set_anchor(by, role)
	log(by, ConfigMapping.BOOST_ROLE_ANCHOR, role.mention if role else None)
	return as_data(by.guild)
