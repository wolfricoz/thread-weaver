"""Modmail: a member sends the bot a DM and talks to a server's staff in a private thread (section 07, item 07-8).

A conversation is a ticket like any other (classes/tickets/Tickets.py) of the server's one type with `contact`, which
/modmail setup makes. The difference is that the member isn't in the thread: the bot passes messages on.

- From the member: on_dm() gets every DM. It goes to the conversation the member replies to, else to their only open one,
  else to the only server they share that takes modmail. With more to choose from, they pick from a list. The list only
  has servers they are in.
- From staff: only what goes through reply_by(), so `/reply` and the Reply button. Anything else written in the thread is
  an internal note. Nothing else in this file reads the thread's messages.
- What a member writes is always in an embed that starts with "Member:", so it can't pass for a message of staff. Nobody
  is pinged, either way.
- Blocked members (modmail_blocks) can't open a conversation, and what they write in an open one isn't passed on.
- Message text is passed on, and never stored or logged. Keep it out of the arguments of queued tasks: the queue logs
  those when one fails.
"""
import logging

import discord

from classes.automation.common import Refused
from classes.automation.context import member_context
from classes.kernel import Modules
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions.Roles import safe_name
from classes.templating import fit, render
from classes.tickets import Panels, Tickets, TranscriptSettings
from classes.tickets.common import ThreadGone, Window, find_thread, is_bots_private_thread
from database.database import TicketPanels, Tickets as Ticket, TicketTypes
from database.transactions.ModmailTransactions import ModmailTransactions
from database.transactions.TicketTransactions import TicketTransactions
from resources.configs.ConfigMapping import ConfigMapping
from views.tickets import ModmailControls, TicketControls
from views.tickets.ModmailControls import ReplyModal, conversation_of, server_picker, ticket_button

DEFAULT_NAME = "Contact staff"
DEFAULT_OPENING = "Hi {user_name}, you're now talking to the staff of **{server}**. They answer here."
HOW_IT_WORKS = ("Everything you write to me here goes to them, until the conversation ends. If you edit or delete a message, "
                "their copy doesn't change.")
NO_PINGS = Tickets.NO_PINGS
# What the bot uploads again per message; bigger files are passed on as a link. Discord's own limit for bots is 10 MB.
MAX_FILES = 8 * 1024 * 1024
MAX_EMBED = 4096
FROM_MEMBER, FROM_STAFF = discord.Colour.orange(), discord.Colour.green()

# Messages one member can send.
_messages = Window(10, 60)
# Answers that would repeat with every message.
_told = Window(1, 60)
# A DM that was passed on from the list isn't passed on again.
_picked = Window(1, 86400)


def reset() -> None :
	"""Forgets who wrote what recently. For tests."""
	for window in (_messages, _told, _picked) :
		window.reset()


# == Setting up ==

def contact_type(guild_id: int) -> TicketTypes | None :
	return TicketTransactions().contact_type(guild_id)


def is_anonymous(guild_id: int) -> bool :
	return ConfigData().get_toggle(guild_id, ConfigMapping.MODMAIL_ANONYMOUS)


def set_up(by: discord.Member, role: discord.Role | None, channel: discord.TextChannel | None,
           anonymous: bool | None) -> TicketTypes :
	"""Switches modmail on, or changes what is given."""
	kind = contact_type(by.guild.id)
	if kind is None :
		if role is None or channel is None :
			raise Refused("Pick a staff role and a channel for the conversations.")
		kind = Panels.add_type(by, None, DEFAULT_NAME, role, channel, contact=True)
	elif role is not None or channel is not None :
		kind = Panels.edit_type(by, kind, role=role, parent=channel)
	elif anonymous is None :
		raise Refused("Modmail is on. Pick something to change, or use `/modmail off`.")
	if anonymous is not None :
		ConfigData().add_key(by.guild.id, ConfigMapping.MODMAIL_ANONYMOUS, "ENABLED" if anonymous else "DISABLED",
		                     overwrite=True)
		LogRouter.post(by.guild, LogCategory.BOT_SETTINGS, entries.ticket_setting(
			f"📨 {by.mention} switched anonymous modmail replies {'on' if anonymous else 'off'}."))
	return kind


async def set_up_with_panel(by: discord.Member, role: discord.Role | None, channel: discord.TextChannel | None,
                            anonymous: bool | None, panel: TicketPanels | None) -> tuple[TicketTypes, str] :
	"""set_up(), and puts the button on this panel. Also returns how updating the posted panel went, for staff."""
	old = contact_type(by.guild.id)
	if old is not None and panel is not None and role is None and channel is None and anonymous is None :
		kind = old
	else :
		kind = set_up(by, role, channel, anonymous)
	if panel is not None and panel.id != kind.panel_id :
		kind = Panels.edit_type(by, kind, panel=panel)
		if old is not None :
			await Panels.refresh(by.guild, old.panel_id)
	return kind, await Panels.refresh(by.guild, kind.panel_id)


async def switch_off(by: discord.Member) -> str :
	"""Members can no longer open a conversation. Returns how updating the posted panel went, for staff."""
	kind = contact_type(by.guild.id)
	if kind is None :
		raise Refused("Modmail is already off.")
	Panels.remove_type(by, kind)
	return await Panels.refresh(by.guild, kind.panel_id)


# == Blocks ==

def check_blocked(guild: discord.Guild, user_id: int) -> None :
	if ModmailTransactions().is_blocked(guild.id, user_id) :
		raise Refused(f"You can't send messages to the staff of **{safe_name(guild.name)}**.")


def block(by: discord.Member, user: discord.abc.User, reason: str) -> None :
	"""The member isn't told. They find out when they write again."""
	if user.bot or user.id == by.id :
		raise Refused("Pick a member other than yourself.")
	if not ModmailTransactions().block(by.guild.id, user.id, reason.strip(), by.id) :
		raise Refused(f"{user.mention} is already blocked.")
	LogRouter.post(by.guild, LogCategory.MODERATION, entries.modmail_block(user, by, True))


def unblock(by: discord.Member, user: discord.abc.User) -> None :
	if not ModmailTransactions().unblock(by.guild.id, user.id) :
		raise Refused(f"{user.mention} isn't blocked.")
	LogRouter.post(by.guild, LogCategory.MODERATION, entries.modmail_block(user, by, False))


# == From the member ==

def on_dm(bot: discord.Client, message: discord.Message) -> None :
	"""Every message in the bot's DMs."""
	user = message.author
	if user.bot or message.is_system() :
		return
	if _messages.allows(user.id) :
		Queue().add(_handle(bot, message), priority=2)
	elif _told.allows((user.id, "fast")) :
		Queue().add(_tell(user, "You're sending messages too fast, so I'm not passing them on. Wait a minute, then send again "
		                        "what has no ✅."))


async def _handle(bot: discord.Client, message: discord.Message) -> None :
	try :
		await _route(bot, message)
	except Refused as refused :
		await _tell(message.author, f"❌ Your message wasn't delivered. {refused}")
	except Exception as e :
		logging.error(f"A modmail message couldn't be passed on: {type(e).__name__}", exc_info=True)
		await _tell(message.author, "❌ Something went wrong, so your message wasn't delivered. Try again later.")


async def _route(bot: discord.Client, message: discord.Message) -> None :
	user, open_ = message.author, _conversations(bot, message.author.id)
	replied = message.reference.resolved if message.reference else None
	if isinstance(replied, discord.Message) and replied.author.id == bot.user.id :
		chosen = conversation_of(replied)
		if chosen is not None and chosen not in open_ :
			raise Refused("The conversation you replied to has ended. Send a new message, not a reply, to start another one.")
		open_ = {chosen : open_[chosen]} if chosen is not None else open_
	if len(open_) == 1 :
		await _relay(*next(iter(open_.values())), message)
		return
	guilds = [guild for guild, _ in open_.values()] if open_ else await _servers(bot, user.id)
	if len(guilds) == 1 :
		await _to_server(guilds[0], message)
	elif guilds :
		text = "Which conversation is this message for?" if open_ else "Which server's staff do you want to send this message to?"
		if len(guilds) > ModmailControls.MAX_SERVERS :
			text += f" These are the first {ModmailControls.MAX_SERVERS}."
		await _tell(user, text, server_picker(message.id, guilds))
	elif _told.allows((user.id, "none")) :
		await _tell(user, "None of the servers we share takes messages from you here, so I didn't pass this on.")


def _conversations(bot: discord.Client, user_id: int) -> dict[int, tuple[discord.Guild, Ticket]] :
	"""The member's open conversations, by ticket id."""
	found = {}
	for ticket in TicketTransactions().open_contacts(user_id) :
		guild = bot.get_guild(ticket.server_id)
		if guild is not None and Modules.is_enabled(guild.id, Modules.TICKETS) :
			found[ticket.id] = (guild, ticket)
	return found


async def _servers(bot: discord.Client, user_id: int) -> list[discord.Guild] :
	"""The servers this member is in that take modmail from them."""
	found = []
	for kind in TicketTransactions().contact_types() :
		guild = bot.get_guild(kind.server_id)
		if guild is not None and Modules.is_enabled(guild.id, Modules.TICKETS) \
				and not ModmailTransactions().is_blocked(guild.id, user_id) and await _member(guild, user_id) is not None :
			found.append(guild)
	return sorted(found, key=lambda guild : guild.name.lower())


async def _member(guild: discord.Guild, user_id: int) -> discord.Member | None :
	member = guild.get_member(user_id)
	if member is not None or guild.chunked :
		return member
	try :
		return await guild.fetch_member(user_id)
	except discord.HTTPException :
		return None


async def _to_server(guild: discord.Guild, message: discord.Message) -> None :
	"""Passes the message on to this server, in the member's open conversation there or in a new one."""
	member, kind = await _member(guild, message.author.id), contact_type(guild.id)
	if member is None or kind is None :
		raise Refused("That server doesn't take messages from you here.")
	ticket = TicketTransactions().open_of(member.id, kind.id)
	if ticket is None or ticket.thread_id is None :
		thread = await Tickets.open_ticket(member, kind.id)
		ticket = TicketTransactions().by_thread(thread.id)
	await _relay(guild, ticket, message)


async def pick(interaction: discord.Interaction, message_id: int, guild_id: int) -> None :
	"""The member picked a server for a DM they sent before."""
	bot, user = interaction.client, interaction.user
	guild = bot.get_guild(guild_id)
	if guild is None or not _picked.allows(message_id) :
		raise Refused("Send your message again.")
	await interaction.response.edit_message(content=f"📨 For **{safe_name(guild.name)}**.", view=None,
	                                        allowed_mentions=NO_PINGS)

	async def deliver() -> None :
		try :
			# Read again, because a message isn't kept while the member makes up their mind.
			message = await (user.dm_channel or await user.create_dm()).fetch_message(message_id)
		except discord.HTTPException :
			await _tell(user, "❌ I can't find that message any more. Send it again.")
			return
		try :
			if message.author.id != user.id or not Modules.is_enabled(guild.id, Modules.TICKETS) :
				raise Refused("That server doesn't take messages from you here.")
			await _to_server(guild, message)
		except Refused as refused :
			await _tell(user, f"❌ Your message wasn't delivered. {refused}")

	Queue().add(deliver(), priority=2)


async def _relay(guild: discord.Guild, ticket: Ticket, message: discord.Message) -> None :
	"""Posts the member's message in the thread. Raises Refused with a reason for the member."""
	check_blocked(guild, ticket.opener_id)
	if await _member(guild, ticket.opener_id) is None :
		raise Refused(f"You're no longer on **{safe_name(guild.name)}**.")
	text, files = await _content(message)
	if not text and not files :
		raise Refused("I can only pass on text, files and stickers.")
	embed = discord.Embed(description=text[:MAX_EMBED] or None, colour=FROM_MEMBER)
	embed.set_author(name=f"Member: {message.author.name}")
	try :
		thread = await find_thread(guild, ticket.thread_id)
		if thread is None :
			raise Refused("The staff have to check my permissions first. Try again later.")
		await thread.send(embed=embed, files=files, allowed_mentions=NO_PINGS)
	except (ThreadGone, discord.NotFound) :
		Tickets.forget(guild, ticket)
		raise Refused("The staff removed this conversation. Send your message again to start a new one.") from None
	except discord.HTTPException as e :
		logging.warning(f"Could not pass on a message to ticket {ticket.id} in {guild.id}: {type(e).__name__} {e.status} {e.code}")
		raise Refused("Discord didn't let me pass it on. Try again later.") from None
	TicketTransactions().touch(ticket.thread_id, message.created_at)
	try :
		await message.add_reaction("✅")
	except discord.HTTPException :
		pass


async def _content(message: discord.Message) -> tuple[str, list[discord.File]] :
	"""What a member sent, as text and files. Links can't hide behind other words."""
	lines, files, room = [plain_links(message.content)], [], MAX_FILES
	for attachment in message.attachments :
		if attachment.size <= room :
			try :
				files.append(await attachment.to_file(spoiler=attachment.is_spoiler()))
				room -= attachment.size
				continue
			except discord.HTTPException :
				pass
		lines.append(f"📎 {discord.utils.escape_markdown(attachment.filename)}, too big to pass on. Discord's link to it "
		             f"works for about a day: {attachment.url}")
	lines += [f"*Sticker: {discord.utils.escape_markdown(sticker.name)}*" for sticker in message.stickers]
	return "\n".join(line for line in lines if line), files


def plain_links(text: str) -> str :
	"""[text](link) shows as it was typed, so a link can't look like another one."""
	return text.replace("](", "]\u200b(")


async def _tell(user: discord.abc.User, text: str, view: discord.ui.View | None = None) -> bool :
	"""Sends the member a DM from the bot itself. False if they can't get any."""
	try :
		await user.send(text, allowed_mentions=NO_PINGS, **({"view" : view} if view else {}))
	except discord.HTTPException as e :
		logging.info(f"A modmail answer couldn't be sent: {type(e).__name__}")
		return False
	return True


# == From staff ==

def check_reply(ticket: Ticket, by: discord.Member, thread: discord.Thread | None) -> None :
	if ticket.source != Tickets.MODMAIL :
		raise Refused("This is only for modmail. The member is in this ticket and can read what you write.")
	Tickets.check_open(ticket)
	Tickets.check_staff(ticket, by, thread)


async def press_reply(interaction: discord.Interaction, ticket: Ticket) -> None :
	check_reply(ticket, interaction.user, interaction.channel)
	note = "Sent to the member as Staff, without your name." if is_anonymous(ticket.server_id) \
		else "Sent to the member with your name and top role."

	async def submitted(inter: discord.Interaction, text: str) -> None :
		await Tickets.answer(inter, lambda : reply_by(ticket.id, inter.guild, inter.user, text))

	await interaction.response.send_modal(ReplyModal(ticket.number, note, submitted))


def sender(guild: discord.Guild, by: discord.Member) -> str :
	"""Who the member sees as the writer of a reply."""
	if is_anonymous(guild.id) :
		return f"Staff of {guild.name}"
	return by.display_name if by.top_role.is_default() else f"{by.display_name} · {by.top_role.name}"


async def reply_by(ticket_id: int, guild: discord.Guild, by: discord.Member, text: str,
                   attachment: discord.Attachment | None = None) -> str :
	"""Sends a reply of staff to the member and shows it in the thread; returns the answer for whoever sent it. If the member
	can't get it, raises Refused with the text, so it isn't lost."""
	ticket = TicketTransactions().get(ticket_id)
	Tickets.check_open(ticket)
	thread = await Tickets.open_thread(guild, ticket)
	check_reply(ticket, by, thread)
	if attachment is not None and attachment.size > MAX_FILES :
		raise Refused(f"That file is too big: {MAX_FILES // 1024 ** 2} MB at most. Nothing was sent.")
	reply = discord.Embed(description=text, colour=FROM_STAFF)
	reply.set_author(name=sender(guild, by)[:256])
	reply.set_footer(text=f"Staff of {guild.name}")
	member = await _member(guild, ticket.opener_id)
	if member is None :
		raise Refused(f"❌ The member left the server, so your reply wasn't sent. This was your text:\n{text}")
	try :
		files = [await attachment.to_file()] if attachment else []
		await member.send(embed=reply, files=files, view=ticket_button("end", ticket.id), allowed_mentions=NO_PINGS)
	except discord.HTTPException as e :
		logging.info(f"A reply in ticket {ticket.id} in {guild.id} couldn't be sent: {type(e).__name__} {e.status} {e.code}")
		await _note(thread, f"❌ A reply by {by.mention} didn't reach the member. They may have DMs switched off or have "
		                    f"blocked me.")
		raise Refused(f"❌ Your reply wasn't delivered. This was your text:\n{text}") from None
	TicketTransactions().touch(thread.id, discord.utils.utcnow())
	shown = discord.Embed(description=text, colour=FROM_STAFF)
	shown.set_author(name=f"Sent to the member by {by.display_name}"[:256])
	if TranscriptSettings.available() :  # the member's copy of the transcript has to show the same name
		shown.set_footer(text=f"{TranscriptSettings.SEEN_AS}{reply.author.name}")
	if attachment is not None :
		shown.add_field(name="File", value=discord.utils.escape_markdown(attachment.filename)[:1024])
	if not await _note(thread, None, embed=shown) :
		return "Your reply was sent, but I couldn't show it in this thread."
	return "Your reply was sent."


async def _note(thread: discord.Thread, text: str | None, **options) -> bool :
	"""The bot writes something in the thread, for staff only."""
	try :
		await thread.send(text, allowed_mentions=NO_PINGS, **options)
	except discord.HTTPException as e :
		logging.warning(f"Could not write in ticket thread {thread.id}: {type(e).__name__}")
		return False
	return True


# == What Tickets.py leaves to modmail ==

async def _make_thread(ticket: Ticket, kind: TicketTypes, member: discord.Member,
                       form: discord.Embed | None) -> discord.Thread :
	"""The member gets the notice before staff see anything: if that DM fails, answers wouldn't arrive either."""
	guild = member.guild
	thread = await Tickets.create_private_thread(guild, ticket, kind, member)
	try :
		if not await _tell(member, _opening(ticket, kind, member), ticket_button("end", ticket.id)) :
			raise Refused("I can't send you direct messages. Allow them in this server's privacy settings and try again.")
		message = await thread.send(_header(ticket, kind, member), view=TicketControls.controls(ticket),
		                            allowed_mentions=discord.AllowedMentions(
			                            everyone=False, users=False, roles=[discord.Object(kind.staff_role_id)], replied_user=False),
		                            **({"embed" : form} if form else {}))
	except (Refused, discord.HTTPException) :
		await Tickets.drop_thread(thread)
		raise
	TicketTransactions().update(ticket.id, thread_id=thread.id, controls_id=message.id)
	return thread


def _opening(ticket: Ticket, kind: TicketTypes, member: discord.Member) -> str :
	guild = member.guild
	bottom = f"\n\n{HOW_IT_WORKS}\n{Tickets.notice(guild, kind, ticket)}"
	context = {**member_context(member, guild), "ticket" : ticket.number}
	return fit(render(kind.opening_message or DEFAULT_OPENING, context), Tickets.MAX_MESSAGE - len(bottom)) + bottom


def _header(ticket: Ticket, kind: TicketTypes, member: discord.Member) -> str :
	"""Without a mention of the member: staff who copy it would add them to the thread."""
	return (f"<@&{kind.staff_role_id}> 📨 **{safe_name(member.name)}** (ID `{member.id}`) is talking to you by DM.\n"
	        f"- Answer with `/reply` or the **Reply** button.\n"
	        f"- Everything else you write here is an internal note. The member isn't in this thread and never gets it.\n"
	        f"- Don't mention the member with @: Discord would add them to this thread.")


async def _tell_opener(guild: discord.Guild, ticket: Ticket, text: str, keep: bool = False) -> None :
	"""Tells the member something about their conversation. If that fails, staff see it in the thread."""
	member = await _member(guild, ticket.opener_id)
	view = ticket_button("keep", ticket.id) if keep else None
	if member is not None and await _tell(member, text, view) :
		return
	try :
		thread = await find_thread(guild, ticket.thread_id)
	except ThreadGone :
		return
	# Writing in an archived thread would open it again.
	if thread is not None and not thread.archived :
		await _note(thread, "⚠️ I couldn't reach the member by DM.")


async def end(interaction: discord.Interaction, ticket_id: int) -> None :
	"""The member's End conversation button."""
	guild, ticket = _own(interaction, ticket_id)

	async def work() -> str :
		try :
			thread = await find_thread(guild, ticket.thread_id)
		except ThreadGone :
			Tickets.forget(guild, ticket)
			return "You ended this conversation."
		if thread is None :
			raise Refused("I can't end this conversation now. Try again later.")
		await Tickets.close(ticket, thread, interaction.user, None)
		return "You ended this conversation."

	await Tickets.answer(interaction, work)


async def keep(interaction: discord.Interaction, ticket_id: int) -> None :
	_, ticket = _own(interaction, ticket_id)
	TicketTransactions().touch(ticket.thread_id, discord.utils.utcnow())
	await interaction.response.edit_message(content="💬 This conversation stays open.", view=None, allowed_mentions=NO_PINGS)


def _own(interaction: discord.Interaction, ticket_id: int) -> tuple[discord.Guild, Ticket] :
	ticket = TicketTransactions().get(ticket_id)
	guild = interaction.client.get_guild(ticket.server_id) if ticket else None
	if guild is None or ticket.opener_id != interaction.user.id or ticket.closed_at is not None :
		raise Refused("This conversation has ended.")
	return guild, ticket


async def on_thread_join(thread: discord.Thread, user_id: int) -> None :
	"""Someone was added to a thread. The member of a conversation has to stay out: the internal notes are there."""
	if not is_bots_private_thread(thread) :
		return
	ticket = TicketTransactions().by_thread(thread.id)
	if ticket is None or ticket.source != Tickets.MODMAIL or ticket.opener_id != user_id :
		return
	try :
		await thread.remove_user(discord.Object(user_id))
		text = "⚠️ The member was added to this thread, probably by a mention. I removed them, but they may have read your notes."
	except discord.HTTPException as e :
		logging.warning(f"Could not remove the member from modmail thread {thread.id}: {type(e).__name__}")
		text = "⚠️ The member was added to this thread and I can't remove them. They can read your notes: remove them now."
	await _note(thread, text)


Tickets.contact = Tickets.Contact(check=check_blocked, make=_make_thread, tell=_tell_opener)
TicketControls.add_action("reply", press_reply)
ModmailControls.add_action("end", end)
ModmailControls.add_action("keep", keep)
ModmailControls.add_action("pick", pick)
