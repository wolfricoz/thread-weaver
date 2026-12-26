"""Everything the bot says is shown in an embed. install() is called once, in main.py, before the bot starts.

The bot sends text from hundreds of places, through nine methods of discord.py. install() wraps those nine, so the code
that sends something keeps passing plain text, and text that is added later is in an embed too. What stays as it is:

- Layouts (discord.ui.LayoutView): they are cards already, and Discord allows no embeds with them.
- Text that is nothing but a link, and Preview("..."): Discord only shows a preview of a link outside an embed.
- Text for a channel where the bot misses Embed Links: Discord would refuse the embed, and the text has to arrive.

A mention in an embed pings nobody, and doesn't add anyone to a private thread. So the mentions that may ping, according to
`allowed_mentions`, are also put above the embed. That is only for new messages: an edit never pings. A first line with
nothing but those mentions is left out of the embed.

An edit with `content` replaces the text, so it also replaces the message's embeds, unless it says what those become. An
edit that has to keep an embed must pass it along.

Code that reads the bot's own messages back uses text_of() or split(), not `message.content`.
"""
import functools
import re

import discord
from discord.ext import commands
from discord.utils import MISSING

DEFAULT = discord.Colour.blurple()
ERROR = discord.Colour.red()
WARNING = discord.Colour.gold()
SUCCESS = discord.Colour.green()
# The emoji a text starts with -> the colour of its embed.
_COLOURS = {"❌" : ERROR, "🚨" : ERROR, "❗" : ERROR, "⛔" : ERROR, "⚠" : WARNING, "✅" : SUCCESS, "🔓" : SUCCESS}
_OURS = {colour.value for colour in (DEFAULT, ERROR, WARNING, SUCCESS)}

# Discord's limits for the embeds of one message.
MAX_EMBEDS = 10
MAX_TEXT = 6000  # of all embeds together
MAX_DESCRIPTION = 4096

_CODE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
_MENTION = re.compile(r"<@!?(?P<user>\d+)>|<@&(?P<role>\d+)>|@(?:everyone|here)\b")
_ONLY_A_LINK = re.compile(r"\s*https?://\S+\s*")
_CANT_EMBED = (50006, 50013)  # an empty message (the embed was dropped), missing permissions
_installed = False


class Preview(str) :
	"""Text that stays outside an embed, because Discord has to show the preview of a link in it."""


# == Text to embed ==

def embed_of(text: str) -> discord.Embed :
	return discord.Embed(description=text, colour=_COLOURS.get(text.lstrip()[:1], DEFAULT))


def pings(text: str, allowed: discord.AllowedMentions | None) -> str :
	"""The mentions in this text that ping someone, each once. Without `allowed`, Discord lets all of them ping."""
	found = []
	for mention in _MENTION.finditer(_CODE.sub(" ", text)) :
		if mention["user"] :
			may = _allows(allowed and allowed.users, mention["user"])
		elif mention["role"] :
			may = _allows(allowed and allowed.roles, mention["role"])
		else :
			may = not allowed or bool(allowed.everyone)
		if may :
			found.append(mention.group())
	return " ".join(dict.fromkeys(found))


def _allows(who, mentioned: str) -> bool :
	"""`who` is what AllowedMentions has for users or roles: True, False or a list. None if there are no rules."""
	if isinstance(who, (list, tuple, set)) :
		return any(one.id == int(mentioned) for one in who)
	return who is None or bool(who)


def _stays(text: str) -> bool :
	"""Text that has to stay outside an embed, or that is nothing but mentions."""
	return isinstance(text, Preview) or len(text) > MAX_DESCRIPTION or _ONLY_A_LINK.fullmatch(text) is not None \
		or not _MENTION.sub("", text).strip()


def convert(content, options: dict, *, can_embed: bool = True, new: bool = True, private: bool = False) -> tuple :
	"""The content and options to send instead. `new`: it isn't an edit. `private`: only one person sees it, so there is
	nobody to ping."""
	if content is MISSING or (new and content is None) or isinstance(options.get("view"), discord.ui.LayoutView) :
		return content, options
	text = content if isinstance(content, str) else "" if content is None else str(content)
	given = [name for name in ("embed", "embeds") if options.get(name, MISSING) is not MISSING]
	others = [embed for name in given for embed in _listed(options[name])]
	if not can_embed or not text.strip() or _stays(text) or len(others) >= MAX_EMBEDS \
			or len(text) + sum(map(len, others)) > MAX_TEXT :
		# The message can have its old text in an embed.
		return content, options if new or given else {**options, "embeds" : []}
	options = {name : value for name, value in options.items() if name not in ("embed", "embeds", "suppress_embeds")}
	above = pings(text, options.get("allowed_mentions") or None) if new and not private else ""
	options["embeds"] = [embed_of(_without_pings(text, above)), *others]
	return above or None, options


def _without_pings(text: str, above: str) -> str :
	"""The text without a first line that is nothing but the mentions above the embed: they'd be there twice."""
	first, _, rest = text.lstrip().partition("\n")
	mentions = [mention.group() for mention in _MENTION.finditer(first)]
	repeated = mentions and not _MENTION.sub("", first).strip() and set(mentions) <= set(above.split())
	return rest.lstrip("\n") if repeated and rest.strip() else text


def _listed(value) -> list[discord.Embed] :
	return [] if value is None else [value] if isinstance(value, discord.Embed) else list(value)


# == Embed to text ==

def split(message: discord.Message) -> tuple[str, list[discord.Embed]] :
	"""A message's text and its other embeds, as the code that sent it passed them."""
	embeds = list(message.embeds)
	if getattr(message.author, "bot", False) is True and embeds and _is_text(embeds[0]) :
		return embeds[0].description, embeds[1 :]
	return message.content, embeds


def text_of(message: discord.Message) -> str :
	return split(message)[0]


def _is_text(embed) -> bool :
	"""Whether embed_of() made it: a text in one of its colours, and nothing else."""
	return isinstance(embed, discord.Embed) and bool(embed.description) and embed.colour is not None \
		and embed.colour.value in _OURS \
		and not (embed.title or embed.url or embed.fields or embed.timestamp or embed.author.name or embed.footer.text
		         or embed.image.url or embed.thumbnail.url)


# == The nine methods ==

def _place_allows(place) -> bool :
	"""Whether the bot may post embeds here: a channel, a thread, a person or a command's context."""
	place = getattr(place, "channel", place) if isinstance(place, commands.Context) else place
	if not isinstance(place, (discord.abc.GuildChannel, discord.Thread)) :
		return True
	try :
		return place.permissions_for(place.guild.me).embed_links
	except (discord.ClientException, AttributeError) :
		return False  # a thread whose channel isn't known: plain text always arrives


def _interaction_allows(interaction: discord.Interaction) -> bool :
	return interaction.guild_id is None or interaction.app_permissions.embed_links


def _wrapped_send(send) :
	@functools.wraps(send)
	async def wrapper(self, content=None, **options) :
		content, options = convert(content, options, can_embed=_place_allows(self))
		return await send(self, content, **options)

	return wrapper


def _wrapped_create_thread(create) :
	@functools.wraps(create)
	async def wrapper(self, *, content=None, **options) :
		content, options = convert(content, options, can_embed=_place_allows(self))
		return await create(self, content=content, **options)

	return wrapper


def _wrapped_message_edit(edit) :
	@functools.wraps(edit)
	async def wrapper(self, *, content=MISSING, **options) :
		content, options = convert(content, options, can_embed=_place_allows(self.channel), new=False)
		return await edit(self, content=content, **options)

	return wrapper


def _wrapped_response(send) :
	@functools.wraps(send)
	async def wrapper(self, content=None, **options) :
		content, options = convert(content, options, can_embed=_interaction_allows(self._parent),
		                           private=bool(options.get("ephemeral")))
		return await send(self, content, **options)

	return wrapper


def _wrapped_response_edit(edit) :
	@functools.wraps(edit)
	async def wrapper(self, *, content=MISSING, **options) :
		content, options = convert(content, options, can_embed=_interaction_allows(self._parent), new=False)
		return await edit(self, content=content, **options)

	return wrapper


def _wrapped_original_edit(edit) :
	@functools.wraps(edit)
	async def wrapper(self, *, content=MISSING, **options) :
		content, options = convert(content, options, can_embed=_interaction_allows(self), new=False)
		return await edit(self, content=content, **options)

	return wrapper


def _wrapped_followup(send) :
	"""A followup doesn't know its interaction, so it can't look at the permissions first."""

	@functools.wraps(send)
	async def wrapper(self, content=MISSING, **options) :
		shown, changed = convert(content, options, private=bool(options.get("ephemeral")))
		try :
			return await send(self, shown, **changed)
		except discord.HTTPException as e :
			# A file can't be sent twice: it's closed by now.
			if changed is options or e.code not in _CANT_EMBED or options.get("file") or options.get("files") :
				raise
			return await send(self, content, **options)

	return wrapper


def _wrapped_followup_edit(edit) :
	@functools.wraps(edit)
	async def wrapper(self, message_id, *, content=MISSING, **options) :
		content, options = convert(content, options, new=False)
		return await edit(self, message_id, content=content, **options)

	return wrapper


# InteractionMessage.edit() and WebhookMessage.edit() end up in one of these.
METHODS = (
	(discord.abc.Messageable, "send", _wrapped_send),
	(discord.ForumChannel, "create_thread", _wrapped_create_thread),
	(discord.Message, "edit", _wrapped_message_edit),
	(discord.PartialMessage, "edit", _wrapped_message_edit),
	(discord.InteractionResponse, "send_message", _wrapped_response),
	(discord.InteractionResponse, "edit_message", _wrapped_response_edit),
	(discord.Interaction, "edit_original_response", _wrapped_original_edit),
	(discord.Webhook, "send", _wrapped_followup),
	(discord.Webhook, "edit_message", _wrapped_followup_edit),
)


def install() -> None :
	"""Puts everything the bot sends from now on in embeds. A second call does nothing."""
	global _installed
	if _installed :
		return
	_installed = True
	for owner, name, wrap in METHODS :
		setattr(owner, name, wrap(getattr(owner, name)))
