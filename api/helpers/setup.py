"""What the routes that set up a module share (runbook item 11-3); api/__init__.py lists those routes.

Who is asking. The dashboard has one token for all servers, so the token doesn't say who clicked. Every one of these
routes therefore needs `user_id` in the query: the Discord ID of the member who is logged in on the dashboard. The bot
looks that member up itself and applies the checks of the commands to them: Discord permissions, staff groups, their
highest role and who owns the server. Without user_id nothing is read or changed (422), and for someone who isn't on
the server or isn't allowed to, neither (403). The dashboard must take the ID from its own login session, never from
something the browser sent.

A route starts with `by: discord.Member = asks(MODULE, scope=..., permission=... or owner=True)`. That checks the token, the
server, the member, the module (changes need it on, as the commands do; reading doesn't) and the permission. A staff
group that is limited to channels gets through if it has the scope somewhere, just as those members can use the command
somewhere; the channel a change is about is then checked by the route or the function it calls.

IDs from a request are only ever looked up in `by.guild` (channel_of, role_of) or together with its ID in the database,
so a record of another server doesn't exist here (404). IDs may be sent as text, and should be: JavaScript rounds them.

Answers follow api/embeds.py: 201 for something new, 404 for what isn't there, and 422 with the reason when the bot
refuses. Those texts are the ones the commands use, with names instead of Discord's mentions.
"""
import logging
import re
from collections.abc import Callable
from typing import Annotated

import discord
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError

from api.auth.auth import Auth
from api.helpers.dashboard import find_guild, require_guild_data
from classes.automation.common import Refused, log_change_by
from classes.kernel import Modules
from classes.kernel.StaffScopes import StaffGroupError, has_scope_somewhere
from classes.moderation.Cases import CaseError
from classes.roles.RolePanels import PanelError
from classes.safety.AntiNuke import AntiNukeError
from classes.staffmode.Settings import StaffModeError

# The largest number a BIGINT column holds. Discord's IDs stay below it.
MAX_ID = 2 ** 63 - 1
Id = Annotated[int, Field(gt=0, le=MAX_ID)]

# What the shared functions raise when they refuse. The text is written for whoever asked.
REFUSALS = (Refused, PanelError, StaffGroupError, CaseError, AntiNukeError, StaffModeError)
_MENTION = re.compile(r"<(#|@&)(\d+)>")


class Body(BaseModel) :
	"""A request body. A field that doesn't exist is refused, so a typing mistake isn't ignored."""
	model_config = ConfigDict(extra="forbid")

	def given(self) -> dict :
		"""Only the fields that were sent, so leaving one out differs from sending null."""
		return {name : getattr(self, name) for name in self.model_fields_set}


# == Answers ==

def readable(guild: discord.Guild | None, text: str) -> str :
	"""A text written for Discord, with names for its mentions and without bold."""

	def name(match: re.Match) -> str :
		sign, number = match.groups()
		found = guild and (guild.get_channel(int(number)) if sign == "#" else guild.get_role(int(number)))
		return f"{'#' if sign == '#' else '@'}{found.name if found else number}"

	return _MENTION.sub(name, text.replace("**", "").replace("\\", ""))


class SetupRoute(APIRoute) :
	"""Turns refusals into answers, and keeps the details of an error out of them."""

	def get_route_handler(self) -> Callable :
		handler = super().get_route_handler()

		async def answer(request: Request) :
			try :
				return await handler(request)
			except REFUSALS as refused :
				guild = find_guild(request, int(request.path_params["guildid"]))
				raise HTTPException(status_code=422, detail=readable(guild, str(refused))) from None
			except discord.HTTPException as e :
				logging.warning(f"Website request {request.method} {self.path}: Discord answered {e.status}")
				raise HTTPException(status_code=502, detail="Discord refused this or didn't answer. Check the bot's "
				                                            "permissions and try again") from None
			except SQLAlchemyError as e :
				# Without the text: it can quote what was being saved.
				logging.error(f"Website request {request.method} {self.path} failed: {type(e).__name__}")
				raise HTTPException(status_code=500, detail="This could not be read or saved") from None

		return answer


def setup_router() -> APIRouter :
	return APIRouter(route_class=SetupRoute)


def not_found(what: str) -> HTTPException :
	return HTTPException(status_code=404, detail=f"{what} not found")


def must_be_saved(result) :
	"""The result of a write, or 500: DatabaseTransactions.commit() only logs a failure."""
	if not result :
		raise HTTPException(status_code=500, detail="This could not be saved")
	return result


# == Who is asking ==

def asks(module: str | None = None, *, scope: str | None = None, permission: str | None = None, owner: bool = False,
         allows: Callable[[discord.Member], bool] | None = None) :
	"""The member who is asking, once they may: with this scope, with this Discord permission, only the server owner, or
	whoever `allows` says.
	`module` None is for what every server has, such as its settings."""

	async def member(request: Request, guildid: int, user_id: str | None = None) -> discord.Member :
		if not await Auth(request).verify() :
			# the error is usually raised in the verify function, but this is just a final catch.
			raise HTTPException(status_code=403)

		guild = find_guild(request, guildid)
		if not guild :
			raise not_found("Guild")
		require_guild_data(guild)
		by = await member_who_asks(guild, user_id)
		if owner and by.id != guild.owner_id :
			raise HTTPException(status_code=403, detail="Only the server owner is allowed to do this")
		if allows :
			allowed = allows(by)
		else :
			allowed = owner or (has_scope_somewhere(by, scope) if scope else getattr(by.guild_permissions, permission))
		if not allowed :
			raise HTTPException(status_code=403, detail="This member isn't allowed to do this on this server")
		if module and request.method != "GET" and not Modules.is_enabled(guildid, module) :
			raise HTTPException(status_code=409, detail=f"The {Modules.get(module).label} module is off on this server. "
			                                            f"Switch it on first")
		return by

	return Depends(member)


async def member_who_asks(guild: discord.Guild, user_id: str | None) -> discord.Member :
	if user_id is None or not (user_id.isascii() and user_id.isdecimal() and 0 < int(user_id[:20]) <= MAX_ID) :
		raise HTTPException(status_code=422, detail="Send user_id: the Discord ID of the member who is asking")
	found = guild.get_member(int(user_id))
	if found is None :
		try :
			found = await guild.fetch_member(int(user_id))
		except discord.NotFound :
			raise HTTPException(status_code=403, detail="This user isn't a member of this server") from None
	return found


# == Looking things up in the server ==

TEXT = (discord.TextChannel,)
FORUM = (discord.ForumChannel,)
# Where members write.
MESSAGES = (discord.TextChannel, discord.ForumChannel, discord.VoiceChannel, discord.StageChannel)
ANY_CHANNEL = (*MESSAGES, discord.CategoryChannel)


def channel_of(guild: discord.Guild, channel_id: int | None, types: tuple[type, ...] = TEXT) :
	"""The server's channel of one of these types; None for no ID."""
	if channel_id is None :
		return None
	channel = guild.get_channel(channel_id)
	if not isinstance(channel, types) :
		raise not_found(f"Channel {channel_id}")
	return channel


async def thread_or_channel_of(guild: discord.Guild, target_id: int, types: tuple[type, ...]) :
	"""Also finds an archived thread, which isn't in the bot's memory."""
	found = guild.get_channel_or_thread(target_id)
	if found is None and target_id <= MAX_ID :
		try :
			found = await guild.fetch_channel(target_id)
		except (discord.NotFound, discord.Forbidden, discord.InvalidData) :  # InvalidData: it's in another server
			pass
	if not isinstance(found, types) :
		raise not_found(f"Channel {target_id}")
	return found


def role_of(guild: discord.Guild, role_id: int | None) -> discord.Role | None :
	if role_id is None :
		return None
	role = guild.get_role(role_id)
	if role is None :
		raise not_found(f"Role {role_id}")
	return role


async def member_of(guild: discord.Guild, member_id: int) -> discord.Member :
	found = guild.get_member(member_id)
	if found is None :
		try :
			found = await guild.fetch_member(member_id)
		except discord.NotFound :
			raise not_found("Member") from None
	return found


def text_id(number: int | None) -> str | None :
	"""An ID the way every answer has it."""
	return None if number is None else str(number)


def text_ids(numbers) -> list[str] :
	return [str(number) for number in numbers]


def log(by: discord.Member, what: str, change: str | None) -> None :
	"""Posts the change in the log of setting changes, with the member who made it; None shows as removed."""
	log_change_by(by.guild, by, what.replace("`", "'"), change)
