"""Thread promotion (section 02, roadmap item 12, premium; runbook item 02-10).

Staff show a good forum post elsewhere, with /promote or the "Promote post" right-click menu:

    to a channel   a summary with a link to the post
    to a forum     a new post with the same title and tags (by name), linking back

The original gets a note saying where it went. Whoever promotes it must be able to post in the target themselves,
so the bot can't be used to write somewhere they can't.

The post's text goes in an embed, where mentions don't ping. The new forum post belongs to the bot, so the forum
features (automod, companion message, tag rules, nudges) leave it alone; see ThreadAutoMod and track_existing.
"""
from dataclasses import dataclass

import discord

from classes.discordcontrollers.forum import Solved
from classes.discordcontrollers.forum.PostThreads import close_post
from classes.kernel.AccessControl import AccessControl
from classes.support.PermissionNotice import humanize_permission

SUMMARY = 1000  # characters of the first message in a channel
FULL = 4000  # and in a new forum post; an embed can hold 4096
Target = discord.TextChannel | discord.ForumChannel


@dataclass(frozen=True)
class Result :
	"""What happened, for the reply to whoever promoted the post."""
	ok: bool
	message: str


def refusal(thread: discord.abc.Messageable, by: discord.Member) -> str | None :
	"""Why this member can't promote this, or None when they can."""
	if not isinstance(thread, discord.Thread) or not isinstance(thread.parent, discord.ForumChannel) :
		return "Use this inside a forum post."
	if not Solved.is_staff(by, thread) :
		return "Only staff can promote posts."
	if not AccessControl().is_premium(thread.guild.id) :
		return "Promoting posts is a premium feature."
	return None


def _missing(target: Target, who: discord.Member) -> list[str] :
	"""The permissions this member lacks to post in the target."""
	# In a forum, Discord uses Send Messages as Create Posts.
	needed = ["view_channel", "send_messages", "embed_links"]
	permissions = target.permissions_for(who)
	return [name for name in needed if not getattr(permissions, name)]


async def _first_message(thread: discord.Thread) -> discord.Message | None :
	if thread.starter_message :
		return thread.starter_message
	try :
		return await thread.fetch_message(thread.id)
	except discord.NotFound :
		return None


def _embed(thread: discord.Thread, message: discord.Message | None, limit: int) -> discord.Embed :
	text = message.content if message else ""
	if len(text) > limit :
		text = text[:limit].rstrip() + "…"
	embed = discord.Embed(title=thread.name[:256], url=thread.jump_url, description=text or None)
	if message :
		embed.set_author(name=message.author.display_name, icon_url=message.author.display_avatar.url)
		if message.attachments :
			embed.set_footer(text=f"{len(message.attachments)} attachment(s) in the original post")
	return embed


async def promote(thread: discord.Thread, target: Target, by: discord.Member, comment: str | None = None) -> Result :
	if why := refusal(thread, by) :
		return Result(False, why)
	if target.id == thread.parent_id :
		return Result(False, "The post is already in that forum.")
	if thread.parent.nsfw and not target.nsfw :
		return Result(False, f"This post is in an age-restricted forum and {target.mention} isn't age-restricted.")
	if _missing(target, by) :
		return Result(False, f"You can't post in {target.mention} yourself, so you can't promote to it.")
	if missing := _missing(target, thread.guild.me) :
		names = ", ".join(humanize_permission(name) for name in missing)
		return Result(False, f"I can't post in {target.mention}. I'm missing: {names}.")

	message = await _first_message(thread)
	intro = f"📣 Promoted from {thread.parent.mention} by {by.mention}."
	if comment :
		intro += f"\n{comment}"  # sent without pings, see allowed_mentions below
	view = discord.ui.View()
	view.add_item(discord.ui.Button(label="Open the original post", url=thread.jump_url))
	if isinstance(target, discord.ForumChannel) :
		names = {tag.name.strip().lower() for tag in thread.applied_tags}
		tags = [tag for tag in target.available_tags if tag.name.strip().lower() in names][:Solved.MAX_TAGS]
		if target.flags.require_tag and not tags :
			return Result(False, f"{target.mention} requires a tag, and it has none of this post's tags.")
		created = await target.create_thread(name=thread.name, content=intro, embed=_embed(thread, message, FULL),
		                                     view=view, applied_tags=tags, reason=f"Promoted by {by}",
		                                     allowed_mentions=discord.AllowedMentions.none())
		link = created.thread.mention
	else :
		sent = await target.send(intro, embed=_embed(thread, message, SUMMARY), view=view,
		                         allowed_mentions=discord.AllowedMentions.none())
		link = sent.jump_url

	try :
		await _note(thread, f"📣 This post was promoted to {target.mention}: {link}")
	except discord.HTTPException :
		return Result(True, f"Promoted: {link}\nI couldn't leave a note in the original post.")
	return Result(True, f"Promoted: {link}")


async def _note(thread: discord.Thread, text: str) -> None :
	"""Leaves the note. A closed post has to be opened for that, and is closed again."""
	closed = thread.archived
	if closed :
		await thread.edit(archived=False, reason="Promoted: leaving a note")
	await thread.send(text)
	if closed :
		await close_post(thread, "Promoted: closed again after the note")
