"""Embeds saved by name, for every feature that posts one (section 06, runbook item 06-4).

Using one. saved_embed() loads it and fills in the placeholders:

	embed = saved_embed(guild.id, row.embed_id, member_context(member, guild))
	if embed is None :  # deleted since; post without it

Pass its ID (int), which is what a feature stores, or its name (str). The filled-in embed is cut to fit Discord's
limits, because a value can be longer than its placeholder.

A feature that stores an embed's ID also calls register_use(), so that embed can't be deleted while it's in use. Make
the column a foreign key to saved_embeds.id with ondelete="SET NULL", and refuse an embed of another server: look it
up with by_name() or saved_embed(), never by the ID alone.

Changing one. create(), change() and delete() are the only write path, for /embed and for api/embeds.py. They raise
Refused, whose text says why. check() is the validator for both: an embed is a dict in Discord's own shape, with
the parts in PARTS and nothing else.

	{"title" : "Rules", "description" : "...", "color" : 5793266, "author" : {"name" : "..."}, "footer" : {"text" : "..."},
	 "image" : {"url" : "https://..."}, "thumbnail" : {"url" : "https://..."},
	 "fields" : [{"name" : "...", "value" : "...", "inline" : False}]}
"""
import re
from collections.abc import Callable, Mapping
from urllib.parse import urlsplit

import discord

from classes.automation.common import Refused, clean_name
from classes.templating import fit, render
from database.database import SavedEmbeds
from database.transactions.EmbedTransactions import EmbedTransactions

# Discord's limits. The description is 4000 instead of 4096: that's the most a form in Discord can hold, and every
# embed must stay editable there.
LIMITS = {
	"title"       : 256,
	"description" : 4000,
	"author"      : 256,
	"footer"      : 2048,
	"field_name"  : 256,
	"field_value" : 1024,
	"fields"      : 25,
	"total"       : 6000,
	"url"         : 2048,
}
PARTS = ("title", "description", "color", "author", "footer", "image", "thumbnail", "fields")
_COLOUR = re.compile(r"#?([0-9a-fA-F]{6})")


class BadEmbed(Refused) :
	"""An embed Discord wouldn't take. `problems` has one sentence per mistake."""

	def __init__(self, problems: list[str]) :
		self.problems = problems
		super().__init__(" ".join(problems))


class NameTaken(Refused) :
	"""There already is an embed with this name."""


class InUse(Refused) :
	"""The embed can't be deleted while a feature still posts it."""

	def __init__(self, uses: list[str]) :
		super().__init__(fit(f"This embed is still used by {'; '.join(uses)}. Change or remove those first.", 1500))


class Gone(Refused) :
	"""The embed doesn't exist (any more)."""


# == Using ==

def by_name(guild_id: int, name: str) -> SavedEmbeds | None :
	try :
		return EmbedTransactions().by_name(guild_id, clean_name(name))
	except Refused :  # a name that can't exist
		return None


def saved_embed(guild_id: int, embed: int | str, context: Mapping | None = None) -> discord.Embed | None :
	"""A server's saved embed by ID or name, with the placeholders filled in. None if there's no such embed."""
	row = EmbedTransactions().get(guild_id, embed) if isinstance(embed, int) else by_name(guild_id, embed)
	return None if row is None else build(row.data, context)


def build(data: Mapping, context: Mapping | None = None) -> discord.Embed :
	"""The Discord embed for data that check() accepted. Links are used as they are, without placeholders."""
	context = context or {}
	room = LIMITS["total"]

	def fill(text: str | None, limit: int) -> str | None :
		nonlocal room
		filled = fit(render(text, context), min(limit, room)).strip()
		room -= len(filled)
		return filled or None

	embed = discord.Embed(title=fill(data.get("title"), LIMITS["title"]), colour=data.get("color"))
	if author := fill((data.get("author") or {}).get("name"), LIMITS["author"]) :
		embed.set_author(name=author)
	if footer := fill((data.get("footer") or {}).get("text"), LIMITS["footer"]) :
		embed.set_footer(text=footer)
	embed.description = fill(data.get("description"), LIMITS["description"])
	for field in data.get("fields") or [] :
		if room < 2 :  # not even one character for the name and one for the text
			break
		name = fill(field["name"], min(LIMITS["field_name"], room - 1))
		embed.add_field(name=name or "\u200b", value=fill(field["value"], LIMITS["field_value"]) or "\u200b",
		                inline=field["inline"])
	if image := data.get("image") :
		embed.set_image(url=image["url"])
	if thumbnail := data.get("thumbnail") :
		embed.set_thumbnail(url=thumbnail["url"])
	return embed


# == Which features use an embed ==

_uses: dict[str, Callable[[int, int], list[str]]] = {}


def register_use(what: str, names: Callable[[int, int], list[str]]) -> None :
	"""Registers a feature that stores embed IDs. `what` is a plural ("tags"); names(guild_id, embed_id) returns the
	names of the ones that use the embed. Registering again replaces it."""
	_uses[what] = names


def used_by(guild_id: int, embed_id: int) -> list[str] :
	"""Where the embed is used, as texts such as "tags: `rules`, `faq`"."""
	found = {what : names(guild_id, embed_id) for what, names in _uses.items()}
	return [f"{what}: {', '.join(f'`{name}`' for name in names)}" for what, names in found.items() if names]


# == Changing ==

def create(guild_id: int, name: str, data: object, created_by: int | None) -> SavedEmbeds :
	name, data = clean_name(name), check(data)
	if EmbedTransactions().by_name(guild_id, name) is not None :
		raise NameTaken(f"There already is an embed called `{name}`.")
	row = EmbedTransactions().add(guild_id, name, data, created_by)
	return _stored(row, data)


def change(guild_id: int, embed_id: int, data: object) -> SavedEmbeds :
	data = check(data)
	if not EmbedTransactions().update(guild_id, embed_id, data) :
		raise Gone("This embed was deleted.")
	return _stored(EmbedTransactions().get(guild_id, embed_id), data)


def delete(guild_id: int, embed_id: int) -> None :
	if uses := used_by(guild_id, embed_id) :
		raise InUse(uses)
	if not EmbedTransactions().remove(guild_id, embed_id) :
		raise Gone("This embed was already deleted.")


def _stored(row: SavedEmbeds | None, data: dict) -> SavedEmbeds :
	"""A failed write is only logged by DatabaseTransactions.commit(), so compare with what was really stored."""
	if row is None or row.data != data :
		raise Refused("The embed couldn't be saved. Please try again.")
	return row


# == Checking ==

def check(data: object) -> dict :
	"""The embed as it's stored: spaces around texts and empty parts left out. Raises BadEmbed with every problem."""
	if not isinstance(data, dict) :
		raise BadEmbed(["That isn't an embed."])
	problems: list[str] = []
	if unknown := sorted(str(key) for key in data if key not in PARTS) :
		problems.append(f"Unknown parts: {', '.join(unknown)}.")
	clean = {
		"title"       : _text(data.get("title"), "The title", LIMITS["title"], problems),
		"description" : _text(data.get("description"), "The description", LIMITS["description"], problems),
		"color"       : _colour(data.get("color"), problems),
	}
	for part, key in (("author", "name"), ("footer", "text")) :
		text = _text(_inner(data, part, key, problems), f"The {part}", LIMITS[part], problems)
		clean[part] = {key : text} if text else None
	for part in ("image", "thumbnail") :
		link = _link(_inner(data, part, "url", problems), part, problems)
		clean[part] = {"url" : link} if link else None
	clean["fields"] = _fields(data.get("fields"), problems)
	clean = {part : value for part, value in clean.items() if value is not None and value != [] and value != ""}

	total = sum(len(text) for text in _texts(clean))
	if total > LIMITS["total"] :
		problems.append(f"All texts together can be at most {LIMITS['total']} characters; this is {total}.")
	if not problems and not set(clean) - {"color"} :
		problems.append("An embed needs at least a title, a text, a field or an image.")
	if problems :
		raise BadEmbed(problems)
	return clean


def _texts(clean: dict) -> list[str] :
	"""Every text that counts for Discord's total."""
	texts = [clean.get("title", ""), clean.get("description", ""), clean.get("author", {}).get("name", ""),
	         clean.get("footer", {}).get("text", "")]
	return texts + [text for field in clean.get("fields", []) for text in (field["name"], field["value"])]


def _text(value: object, label: str, limit: int, problems: list[str]) -> str :
	if value is None :
		return ""
	if not isinstance(value, str) :
		problems.append(f"{label} must be text.")
		return ""
	value = value.strip()
	if any("\ud800" <= character <= "\udfff" for character in value) :  # half an emoji; can't be sent
		problems.append(f"{label} has a character in it that can't be used.")
	if len(value) > limit :
		problems.append(f"{label} can be at most {limit} characters; this is {len(value)}.")
	return value


def _inner(data: dict, part: str, key: str, problems: list[str]) -> object :
	"""The one value inside a part such as {"footer" : {"text" : ...}}."""
	value = data.get(part)
	if value is None :
		return None
	if not isinstance(value, dict) or set(value) - {key} :
		problems.append(f"The {part} can only have a `{key}`.")
		return None
	return value.get(key)


def _colour(value: object, problems: list[str]) -> int | None :
	"""A number, or text such as #5865F2."""
	if value is None or value == "" :
		return None
	if isinstance(value, str) and (match := _COLOUR.fullmatch(value.strip())) :
		return int(match.group(1), 16)
	if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFFFFFF :
		return value
	problems.append("The colour must look like `#5865F2`.")
	return None


def _link(value: object, part: str, problems: list[str]) -> str :
	link = _text(value, f"The {part} link", LIMITS["url"], problems)
	if link and not _is_https(link) :
		problems.append(f"The {part} must be a link that starts with https://.")
	return link


def _is_https(link: str) -> bool :
	if any(character.isspace() or not character.isprintable() for character in link) :
		return False
	try :
		parts = urlsplit(link)
		parts.port  # raises if it isn't a number
		return parts.scheme == "https" and "." in (parts.hostname or "").strip(".")
	except ValueError :  # a broken address or port
		return False


def _fields(value: object, problems: list[str]) -> list[dict] :
	if value is None :
		return []
	if not isinstance(value, list) :
		problems.append("The fields must be a list.")
		return []
	if len(value) > LIMITS["fields"] :
		problems.append(f"An embed can have at most {LIMITS['fields']} fields; this has {len(value)}.")
		return []
	fields = []
	for number, field in enumerate(value, start=1) :
		if not isinstance(field, dict) or set(field) - {"name", "value", "inline"} :
			problems.append(f"Field {number} can only have a `name`, a `value` and `inline`.")
			continue
		name = _text(field.get("name"), f"The name of field {number}", LIMITS["field_name"], problems)
		text = _text(field.get("value"), f"The text of field {number}", LIMITS["field_value"], problems)
		inline = field.get("inline", False)
		if not name or not text :
			problems.append(f"Field {number} needs a name and a text.")
		if not isinstance(inline, bool) :
			problems.append(f"`inline` of field {number} must be true or false.")
		fields.append({"name" : name, "value" : text, "inline" : inline})
	return fields
