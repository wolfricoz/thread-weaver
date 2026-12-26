"""/ticket: staff set up ticket panels and types, and everyone can close or reopen a ticket (section 07).

The rules are in classes/tickets/Panels.py and classes/tickets/Tickets.py.
"""
from contextlib import asynccontextmanager

import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog

from classes.automation.Embeds import EmbedTransactions
from classes.automation.common import Refused, name_choices, pages
from classes.kernel.Modules import TICKETS, ModuleCog
from classes.kernel.StaffScopes import MANAGE_TICKETS, has_scope, require_scope
from classes.permissions.Roles import safe_name
from classes.roles.RolePicks import say
from classes.support.Transformers import TextChannelOption, ThreadParentOption
from classes.tickets import Panels, Tickets, TranscriptDeletion, TranscriptMarks, TranscriptRetention, TranscriptSettings, TranscriptTerms
from classes.tickets import Transcripts  # noqa: F401  (makes them when a ticket closes)
from database.database import TicketPanels, Tickets as Ticket, TicketTranscripts, TicketTypes
from database.transactions.TicketTransactions import TicketTransactions
from views.tickets import ErasureReview
from views.tickets.TicketControls import MAX_REASON
from views.tickets.TranscriptTermsView import AcceptTerms
from views.tickets.TypeModals import OpeningModal, QuestionsModal

Text = app_commands.Range[str, 1, 2000]
Name = app_commands.Range[str, 1, Panels.MAX_NAME]
Emoji = app_commands.Range[str, 1, 100]
Number = app_commands.Range[int, 1]
Reason = app_commands.Range[str, 1, TranscriptMarks.MAX_REASON]


@asynccontextmanager
async def refusals(interaction: discord.Interaction) :
	"""Answers a refused change with its reason."""
	try :
		yield
	except Refused as refused :
		await say(interaction, str(refused))


def _panel(interaction: discord.Interaction, value: str) -> TicketPanels :
	"""The panel picked from the list. A staff group limited to channels can only change the panels in them."""
	panel = TicketTransactions().panel(int(value)) if value.isascii() and value.isdecimal() and len(value) < 19 else None
	if panel is None or panel.server_id != interaction.guild.id :
		raise Refused("Pick a panel from the list.")
	Panels.check_channel(interaction.user, panel.channel_id)
	return panel


def _type(interaction: discord.Interaction, name: str) -> TicketTypes :
	"""The type picked from the list. A staff group limited to channels can only change types with tickets in them."""
	kind = TicketTransactions().type_by_name(interaction.guild.id, " ".join(name.split()))
	if kind is None :
		raise Refused("Pick a ticket type from the list.")
	Panels.check_channel(interaction.user, kind.parent_id, "change ticket types")
	return kind


def _here(interaction: discord.Interaction) -> Ticket :
	"""The ticket whose thread the command is used in."""
	ticket = TicketTransactions().by_thread(interaction.channel_id)
	if ticket is None or ticket.server_id != interaction.guild.id :
		raise Refused("Use this in a ticket.")
	return ticket


def _may_ask(interaction: discord.Interaction) -> bool :
	"""Discord also asks for suggestions for members who may not use the command."""
	return interaction.guild is not None and has_scope(interaction.user, MANAGE_TICKETS, interaction.channel)


async def _transcripts(interaction: discord.Interaction, current: str, *which) -> list[Choice[int]] :
	"""The numbers of the transcripts that this member may read, newest first."""
	if interaction.guild is None or not TranscriptSettings.available() or not TranscriptRetention.may_read_some(interaction.user) :
		return []
	rows, _ = TranscriptRetention.readable_by(interaction.user, 0, 25, *which, starts=current)
	return [Choice(name=f"#{row.ticket_number} {row.type_name}"[:100], value=row.ticket_number) for row in rows]


async def _stored(interaction: discord.Interaction, current: str) -> list[Choice[int]] :
	"""Autocomplete: every transcript."""
	return await _transcripts(interaction, current)


async def _marked(interaction: discord.Interaction, current: str) -> list[Choice[int]] :
	"""Autocomplete: only what is marked."""
	return await _transcripts(interaction, current, TicketTranscripts.marked_days.is_not(None))


async def _panels(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the server's panels."""
	if not _may_ask(interaction) :
		return []
	found = []
	for panel in TicketTransactions().panels(interaction.guild.id) :
		channel = interaction.guild.get_channel(panel.channel_id)
		types = ", ".join(kind.name for kind in TicketTransactions().types(panel.server_id, panel.id))
		found.append(Choice(name=f"#{panel.id} in {channel or 'a deleted channel'}: {types or 'no types yet'}"[:100],
		                    value=str(panel.id)))
	return [choice for choice in found if current.lower() in choice.name.lower()][:25]


async def _types(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the server's ticket types."""
	if not _may_ask(interaction) :
		return []
	names = [kind.name for kind in TicketTransactions().types(interaction.guild.id)]
	return [Choice(name=name, value=name) for name in names if current.lower() in name.lower()][:25]


async def _embeds(interaction: discord.Interaction, current: str) -> list[Choice[str]] :
	"""Autocomplete: the server's saved embeds."""
	return name_choices(EmbedTransactions().names(interaction.guild.id), current) if _may_ask(interaction) else []


@app_commands.guild_only()
class TicketCommands(ModuleCog, GroupCog, name="ticket", description="Tickets: members ask your staff for help") :
	"""Tickets: members press a button and get a thread with your staff."""
	module = TICKETS

	panel = app_commands.Group(name="panel", description="The messages with buttons that open tickets")
	type = app_commands.Group(name="type", description="The kinds of ticket: who handles them and where they go")
	transcripts = app_commands.Group(name="transcripts", description="Copies of what was said in closed tickets")

	def __init__(self, bot: Bot) :
		self.bot = bot

	# == Tickets ==

	@app_commands.command(name="close", description="Close this ticket")
	@app_commands.describe(reason="Why; the member and everyone in the ticket see it")
	async def close(self, interaction: discord.Interaction, reason: app_commands.Range[str, 1, MAX_REASON] | None = None) :
		"""
		Closes the ticket you use it in, like its Close button. The thread is locked and archived, and stays on Discord. A
		ticket where nobody writes for 3 days closes by itself.

		Permissions:
		- The member who opened the ticket
		- The staff role of the ticket's type, Manage Messages, Manage Threads, or a staff group that can handle tickets
		"""
		async with refusals(interaction) :
			ticket = _here(interaction)
			await Tickets.answer(interaction, lambda : Tickets.close_by(ticket.id, interaction.guild, interaction.user, reason))

	@app_commands.command(name="claim", description="Say that you're handling this ticket")
	async def claim(self, interaction: discord.Interaction) :
		"""
		Marks you as the one handling the ticket you use it in, like its Claim button. The ticket and the log show it, and
		others can still help.

		Permissions:
		- The staff role of the ticket's type, Manage Messages, Manage Threads, or a staff group that can handle tickets
		"""
		async with refusals(interaction) :
			await Tickets.press_claim(interaction, _here(interaction))

	@app_commands.command(name="unclaim", description="Release this ticket, so someone else can claim it")
	async def unclaim(self, interaction: discord.Interaction) :
		"""
		Releases the ticket you use it in, like its Unclaim button.

		Permissions:
		- Whoever claimed the ticket
		- For someone else's ticket: Manage Server, or a staff group that can release tickets
		"""
		async with refusals(interaction) :
			await Tickets.press_unclaim(interaction, _here(interaction))

	@app_commands.command(name="reopen", description="Reopen a closed ticket")
	@app_commands.describe(number="The ticket's number (default: the ticket you're in)")
	async def reopen(self, interaction: discord.Interaction, number: app_commands.Range[int, 1] | None = None) :
		"""
		Opens a closed ticket again, like its Reopen button. That works until 90 days after it closed, and not while the
		member has another open ticket of the same kind.

		Permissions:
		- The member who opened the ticket
		- The staff role of the ticket's type, Manage Messages, Manage Threads, or a staff group that can handle tickets
		"""
		async with refusals(interaction) :
			ticket = _here(interaction) if number is None else TicketTransactions().by_number(interaction.guild.id, number)
			if ticket is None :
				raise Refused(f"I have no record of ticket #{number}.")
			await Tickets.answer(interaction, lambda : Tickets.reopen_by(ticket.id, interaction.guild, interaction.user))

	# == Panels ==

	@panel.command(name="create", description="Make a message with buttons that open tickets")
	@app_commands.describe(text="The text above the buttons; type \\n for a new line", embed="A saved embed to show",
	                       channel="Where it will be posted (default: here)")
	@app_commands.autocomplete(embed=_embeds)
	@require_scope(MANAGE_TICKETS)
	async def panel_create(self, interaction: discord.Interaction, text: Text | None = None, embed: str | None = None,
	                       channel: TextChannelOption | None = None) :
		"""
		Makes a panel. Add ticket types to it with `/ticket type add`: each one is a button. Then post it with
		`/ticket panel post`.

		Give it a text, a saved embed (`/embed create`), or both. You can use the placeholders `{server}` and
		`{member_count}`.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		async with refusals(interaction) :
			channel = channel or interaction.channel
			if not isinstance(channel, discord.TextChannel) :
				raise Refused("Pick a text channel with `channel`.")
			panel = Panels.create_panel(interaction.user, channel, text, embed)
			await say(interaction, f"Made panel #{panel.id}. Add ticket types with `/ticket type add`, then post it in "
			                       f"{channel.mention} with `/ticket panel post`.")

	@panel.command(name="edit", description="Replace the text and embed of a ticket panel")
	@app_commands.describe(panel="The panel", text="The new text; type \\n for a new line", embed="A saved embed to show")
	@app_commands.autocomplete(panel=_panels, embed=_embeds)
	@require_scope(MANAGE_TICKETS)
	async def panel_edit(self, interaction: discord.Interaction, panel: str, text: Text | None = None,
	                     embed: str | None = None) :
		"""
		Replaces both: leave the text or the embed out and it goes. The posted panel is updated.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			found = _panel(interaction, panel)
			Panels.edit_panel(interaction.user, found, text, embed)
			await say(interaction, f"Changed the panel. {await Panels.refresh(interaction.guild, found.id)}")

	@panel.command(name="post", description="Post a ticket panel, or move it to another channel")
	@app_commands.describe(panel="The panel", channel="Where to post it (default: the channel it was made for)")
	@app_commands.autocomplete(panel=_panels)
	@require_scope(MANAGE_TICKETS)
	async def panel_post(self, interaction: discord.Interaction, panel: str, channel: TextChannelOption | None = None) :
		"""
		Posts the panel. If it was posted before, the old message is removed. You need to be able to post in the channel
		yourself.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			await say(interaction, await Panels.post(interaction.user, _panel(interaction, panel), channel))

	@panel.command(name="delete", description="Delete a ticket panel, its message and its ticket types")
	@app_commands.describe(panel="The panel")
	@app_commands.autocomplete(panel=_panels)
	@require_scope(MANAGE_TICKETS)
	async def panel_delete(self, interaction: discord.Interaction, panel: str) :
		"""
		Deletes the panel, its posted message and its ticket types. Close its open tickets first.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			await say(interaction, await Panels.delete_panel(interaction.user, _panel(interaction, panel)))

	# == Types ==

	@type.command(name="add", description="Add a kind of ticket to a panel")
	@app_commands.describe(panel="The panel to put its button on", name="What the button says, such as Report a member",
	                       staff_role="The role that handles these tickets",
	                       channel="A text channel for private threads, or a forum for posts others can read",
	                       emoji="A standard emoji, or one of this server's",
	                       public="Set to True if everyone on the server may read these tickets (only for a forum)")
	@app_commands.autocomplete(panel=_panels)
	@require_scope(MANAGE_TICKETS)
	async def type_add(self, interaction: discord.Interaction, panel: str, name: Name, staff_role: discord.Role,
	                   channel: ThreadParentOption, emoji: Emoji | None = None, public: bool = False) :
		"""
		Adds a ticket type, up to 25 per panel. Its button appears on the posted panel.

		- With a text channel, each ticket is a private thread for the member and the staff role.
		- With a forum, each ticket is a post that everyone who can see the forum can read. If everyone on the server can
		  see it, you have to confirm that with `public`.

		The staff role must be able to see the channel, and the bot must be able to mention the role: that is how staff get
		into a ticket. On Discord, members with Manage Threads in the channel can also open every private thread. The reply
		tells you who that is.

		A member can have one open ticket of each type. Add questions with `/ticket type form`, and change the first message
		with `/ticket type message`.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			found = _panel(interaction, panel)
			kind = Panels.add_type(interaction.user, found, name, staff_role, channel, emoji, public)
			await say(interaction, f"Added {Panels.name_of(kind)}. {await Panels.refresh(interaction.guild, found.id)}"
			                       f"{Panels.notes(channel, staff_role)}")

	@type.command(name="edit", description="Change a kind of ticket")
	@app_commands.describe(type="The ticket type", name="What the button says", staff_role="The role that handles these tickets",
	                       channel="Where new tickets go: a text channel or a forum",
	                       emoji="A standard emoji, or one of this server's; type none for no emoji",
	                       panel="Move its button to this panel",
	                       public="Set to True if everyone on the server may read these tickets (only for a forum)")
	@app_commands.autocomplete(type=_types, panel=_panels)
	@require_scope(MANAGE_TICKETS)
	async def type_edit(self, interaction: discord.Interaction, type: str, name: Name | None = None,
	                    staff_role: discord.Role | None = None, channel: ThreadParentOption | None = None,
	                    emoji: Emoji | None = None, panel: str | None = None, public: bool = False) :
		"""
		Changes what you fill in and keeps the rest. The posted panel is updated. Tickets that are already open stay where
		they are, and a new staff role isn't added to their threads.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			before = _type(interaction, type)
			kind = Panels.edit_type(interaction.user, before, name, staff_role, channel, emoji,
			                        panel and _panel(interaction, panel), public)
			if before.panel_id != kind.panel_id :
				await Panels.refresh(interaction.guild, before.panel_id)
			text = f"Changed {Panels.name_of(kind)}. {await Panels.refresh(interaction.guild, kind.panel_id)}"
			if staff_role or channel :
				text += Panels.notes(interaction.guild.get_channel(kind.parent_id), interaction.guild.get_role(kind.staff_role_id))
			await say(interaction, text)

	@type.command(name="form", description="Ask members up to 5 questions when they open this ticket")
	@app_commands.describe(type="The ticket type")
	@app_commands.autocomplete(type=_types)
	@require_scope(MANAGE_TICKETS)
	async def type_form(self, interaction: discord.Interaction, type: str) :
		"""
		Opens a form with room for five questions. Members answer them before the ticket opens, and the answers are posted in
		it. End a question with *(optional)* if they can skip it. Empty all fields for no form.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		async with refusals(interaction) :
			kind = _type(interaction, type)

			async def save(submitted: discord.Interaction, questions: list[str]) -> None :
				count = Panels.set_form(submitted.user, kind, questions)
				await say(submitted, f"{Panels.name_of(kind)} now asks {count} question(s)." if count
				else f"{Panels.name_of(kind)} no longer has a form.")

			await interaction.response.send_modal(QuestionsModal(kind, save))

	@type.command(name="message", description="Change what this ticket opens with")
	@app_commands.describe(type="The ticket type")
	@app_commands.autocomplete(type=_types)
	@require_scope(MANAGE_TICKETS)
	async def type_message(self, interaction: discord.Interaction, type: str) :
		"""
		Opens a form for the first message in the ticket. Leave it empty for the default text. You can use the
		[placeholders](../placeholders.md) and `{ticket}`, the ticket's number. Below your text, the bot always tells the
		member who can read the ticket and what is kept of it.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		async with refusals(interaction) :
			kind = _type(interaction, type)

			async def save(submitted: discord.Interaction, text: str) -> None :
				Panels.set_opening(submitted.user, kind, text)
				await say(submitted, f"Changed the message that {Panels.name_of(kind)} opens with." if text.strip()
				else f"{Panels.name_of(kind)} opens with the default message again.")

			await interaction.response.send_modal(OpeningModal(kind, save))

	@type.command(name="remove", description="Remove a kind of ticket")
	@app_commands.describe(type="The ticket type")
	@app_commands.autocomplete(type=_types)
	@require_scope(MANAGE_TICKETS)
	async def type_remove(self, interaction: discord.Interaction, type: str) :
		"""
		Takes its button off the panel. Close its open tickets first. Closed tickets stay on Discord, but can't be reopened.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			kind = _type(interaction, type)
			Panels.remove_type(interaction.user, kind)
			await say(interaction, f"Removed {Panels.name_of(kind)}. {await Panels.refresh(interaction.guild, kind.panel_id)}")

	@app_commands.command(name="setup", description="Show the ticket panels and types, and what's wrong with them")
	@require_scope(MANAGE_TICKETS)
	async def overview(self, interaction: discord.Interaction) :
		"""
		Lists every panel with its ticket types, where their tickets go and who handles them. If a type can't be opened, it
		says why.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		guild = interaction.guild
		lines = []
		for panel in TicketTransactions().panels(guild.id) :
			lines.append(f"**Panel #{panel.id}**: {Panels.link(panel) if panel.message_id else 'not posted yet'}")
			lines += [self._line(guild, kind) for kind in TicketTransactions().types(guild.id, panel.id)] or ["- No ticket types yet."]
		loose = [kind for kind in TicketTransactions().types(guild.id) if kind.panel_id is None]
		lines += ["**Without a panel**", *(self._line(guild, kind) for kind in loose)] if loose else []
		for page in pages(lines or ["This server has no ticket panels. Make one with `/ticket panel create`."]) :
			await say(interaction, page)

	# == Transcripts ==

	@transcripts.command(name="on", description="Make a transcript of every ticket that closes, after you accept the terms")
	@app_commands.describe(stored="How long I store them, counted from when the ticket closes")
	@app_commands.choices(stored=[Choice(name=TranscriptSettings.describe(period) + (
		" (suggested)" if period == TranscriptSettings.SUGGESTED_DAYS else ""), value=period) for period in TranscriptSettings.PERIODS])
	async def transcripts_on(self, interaction: discord.Interaction, stored: int) :
		"""
		This isn't available yet.

		When a ticket closes, I make a transcript: one file with everything that was said and the images, that opens in a
		browser. It is stored encrypted for the period you pick, posted in a channel if you want, and sent to the member. In
		modmail, the member's copy never has your internal notes.

		You first read what your server agrees to, and accept that with a button. If those terms change, you are asked again,
		and there are no new transcripts until then. Only tickets that are opened after this get a transcript, because members
		are told about it when they open one.

		Permissions:
		- Manage Server
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			TranscriptSettings.check_switch_on(interaction.user, stored)
			await interaction.followup.send(TranscriptTerms.TEXT, view=AcceptTerms(stored, TranscriptTerms.VERSION), ephemeral=True,
			                                allowed_mentions=discord.AllowedMentions.none())

	@transcripts.command(name="off", description="Stop making transcripts of tickets")
	async def transcripts_off(self, interaction: discord.Interaction) :
		"""
		This isn't available yet.

		Tickets that close from now on get no transcript, also if they are open now. The transcripts you have stay until their
		time is over. Delete one sooner with `/ticket transcripts delete`.

		Permissions:
		- Manage Server
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			TranscriptSettings.switch_off(interaction.user)
			await say(interaction, "Transcripts are off. The ones you have stay until their time is over.")

	@transcripts.command(name="settings", description="Pick where transcripts go and how long they're stored")
	@app_commands.describe(channel="Where to post them; only staff may be able to see it", stored="How long I store them",
	                       dm="Whether the member gets a copy by DM", no_channel="Set to True to stop posting them in a channel")
	@app_commands.choices(stored=[Choice(name=TranscriptSettings.describe(period), value=period) for period in TranscriptSettings.PERIODS])
	@require_scope(MANAGE_TICKETS)
	async def transcripts_settings(self, interaction: discord.Interaction, channel: TextChannelOption | None = None,
	                               stored: int | None = None, dm: bool | None = None, no_channel: bool = False) :
		"""
		This isn't available yet.

		Changes what happens with transcripts, once they are switched on with `/ticket transcripts on`. Use it without options
		to see the settings.

		Transcripts are stored for 5 years at most. Members are told how long when they open a ticket, so a longer period only
		counts for new tickets. A shorter one also counts for the transcripts you have, but none of those is deleted in the
		first 30 days. To keep single tickets longer, use `/ticket transcripts mark`.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			TranscriptSettings.need_available()
			warning = ""
			if channel or stored or dm is not None or no_channel :
				warning = TranscriptSettings.change(interaction.user, channel, stored, dm, no_channel)
			await say(interaction, TranscriptSettings.show(interaction.guild) + (f"\n\n⚠️ {warning}" if warning else ""))

	@transcripts.command(name="delete", description="Delete a stored transcript, or only its images")
	@app_commands.describe(ticket="The number of the ticket", reason="Why; don't write what was in the ticket",
	                       images_only="Set to True to keep the text and delete the images")
	@app_commands.autocomplete(ticket=_stored)
	async def transcripts_delete(self, interaction: discord.Interaction, ticket: Number, reason: Reason, images_only: bool = False) :
		"""
		This isn't available yet.

		Deletes it at once, and also its file in your transcript channel. This can't be undone, and the ticket never gets a new
		transcript. With `images_only`, the text stays and the images are gone, also from the file in your channel. A copy that
		the member got by DM is theirs and stays, and so does the ticket's thread.

		Who did it, when and why is kept for a year. Members with Manage Server can read that on the dashboard.

		Permissions:
		- Manage Server, or the staff role of that kind of ticket. Not for your own tickets, unless you own the server.
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			await say(interaction, await TranscriptDeletion.delete(interaction.user, ticket, reason, images_only))

	@transcripts.command(name="mark", description="Keep the transcript of a ticket, or all of a member's, for longer (premium)")
	@app_commands.describe(keep="How long to keep it, counted from when the ticket closed", reason="Why you need it; the member can read this",
	                       ticket="The number of the ticket", member="Instead of a ticket: all stored tickets of this member")
	@app_commands.choices(keep=[Choice(name=TranscriptSettings.describe(period), value=period) for period in TranscriptMarks.PERIODS])
	@app_commands.autocomplete(ticket=_stored)
	async def transcripts_mark(self, interaction: discord.Interaction, keep: int, reason: Reason, ticket: Number | None = None,
	                           member: discord.User | None = None) :
		"""
		This isn't available yet.

		Keeps a transcript for longer than your server's period, up to 10 years after the ticket closed. Only do this for
		tickets you really need, such as for a dispute that goes on. After 5 years, only members with Manage Server can read it.

		The member can read your reason with `/gdpr data`. If they ask for their data to be deleted, a mark isn't enough to keep
		the transcript: you are told, and decide again. When premium ends, your server's own period counts again, and nothing is
		deleted in the first 30 days.

		Permissions:
		- Manage Server, or the staff role of that kind of ticket. Not for your own tickets, unless you own the server.
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			await say(interaction, TranscriptMarks.mark(interaction.user, keep, reason, ticket, member.id if member else None))

	@transcripts.command(name="unmark", description="Stop keeping a transcript for longer than your server's period")
	@app_commands.describe(ticket="The number of the ticket", member="Instead of a ticket: all stored tickets of this member")
	@app_commands.autocomplete(ticket=_marked)
	async def transcripts_unmark(self, interaction: discord.Interaction, ticket: Number | None = None, member: discord.User | None = None) :
		"""
		This isn't available yet.

		Your server's own period counts again. If that is over already, the transcript is deleted after 30 days. To delete it
		now, use `/ticket transcripts delete`.

		Permissions:
		- Manage Server, or the staff role of that kind of ticket. Not for your own tickets, unless you own the server.
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			await say(interaction, TranscriptMarks.unmark(interaction.user, ticket, member.id if member else None))

	@transcripts.command(name="review", description="Keep transcripts of members who asked for their data to be deleted")
	async def transcripts_review(self, interaction: discord.Interaction) :
		"""
		This isn't available yet.

		When a member uses `/gdpr removal`, the transcripts of their tickets are deleted too, within a month. You are told in
		your moderation log and the server's owner by DM. Here you can mark the ones you need, with the reason: evidence for
		moderation, a dispute or legal claim, or another reason that you write down. The member is told what you keep and why.

		A transcript of a ticket that the evidence of a moderation case names, such as `ticket #12`, is kept by itself. You can
		let it go here. What you keep is still deleted when the time that you store transcripts is over.

		Permissions:
		- Manage Server, or the staff role of that kind of ticket. Not for your own tickets, unless you own the server.
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			TranscriptSettings.need_available()
			await ErasureReview.start(interaction, interaction.user)

	@staticmethod
	def _line(guild: discord.Guild, kind: TicketTypes) -> str :
		where = "posts" if kind.mode == Panels.FORUM else "private threads"
		why = Panels.problem_of(guild, kind)
		form = f", {len(kind.questions)} question(s)" if kind.questions else ""
		return (f"- {kind.emoji or ''} **{safe_name(kind.name)}**: {where} in <#{kind.parent_id}>, handled by "
		        f"<@&{kind.staff_role_id}>{form}" + (f"\n  ⚠️ Can't be opened: {why}" if why else ""))


async def setup(bot: Bot) :
	await bot.add_cog(TicketCommands(bot))
