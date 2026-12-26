"""Staff look at the transcripts of a member who asked for erasure, and say which ones they need (item 07-7).

The button under the warning is a discord.py dynamic item, so it works after a restart, in the log channel and in the
owner's DMs; main.py registers it at boot. Its custom id, fm:erasure:<server>:<member>, names the server and the member. It
opens a private message with the list, as /ticket transcripts review does, with the reason if staff marked one. Who may decide is checked on every click, in
classes/tickets/TranscriptErasure.py.
"""
import logging

import discord

from classes.automation.common import Refused
from classes.roles.RolePicks import say
from classes.templating import fit

PER_PAGE = 25  # Discord's limit for a list
MAX_TEXT = 1950
NOTHING = "There are no transcripts here that you can decide about."


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button], template=r"fm:erasure:(?P<server>[0-9]{1,20}):(?P<user>[0-9]{1,20})") :
	"""Opens the transcripts of one member. Its custom id names the server and the member."""

	def __init__(self, button: discord.ui.Button, server_id: int, user_id: int) :
		super().__init__(button)
		self.server_id, self.user_id = server_id, user_id

	@classmethod
	def make(cls, server_id: int, user_id: int) :
		return cls(discord.ui.Button(label="Review", style=discord.ButtonStyle.primary, custom_id=f"fm:erasure:{server_id}:{user_id}"),
		           server_id, user_id)

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(item, int(match["server"]), int(match["user"]))

	async def callback(self, interaction: discord.Interaction) :
		await interaction.response.defer(ephemeral=True, thinking=True)
		guild = interaction.client.get_guild(self.server_id)
		try :
			by = guild and (guild.get_member(interaction.user.id) or await guild.fetch_member(interaction.user.id))
		except discord.HTTPException :
			by = None
		await start(interaction, by, self.user_id)


def _mark(row) -> str :
	from classes.tickets import TranscriptMarks
	return discord.utils.escape_markdown(TranscriptMarks.reason_of(row))


def review_button(server_id: int, user_id: int) -> discord.ui.View :
	view = discord.ui.View(timeout=None)
	view.add_item(ReviewButton.make(server_id, user_id))
	return view


async def start(interaction: discord.Interaction, by: discord.Member | None, user_id: int | None = None) -> None :
	"""Shows the list, to a member of the server; without a member ID, everyone's. The interaction is deferred already."""
	view = Review(by, user_id) if by is not None else None
	if view is None or not view.rows :
		await say(interaction, NOTHING)
		return
	await interaction.followup.send(view.text(), view=view, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


class Review(discord.ui.View) :
	"""The list, a page at a time, with what to pick and why."""

	def __init__(self, by: discord.Member, user_id: int | None) :
		super().__init__(timeout=840)  # Discord lets a private message be changed for 15 minutes
		self.by, self.user_id, self.page, self.answer = by, user_id, 0, ""
		self.picked: set[int] = set()
		self.load()

	def load(self) -> None :
		from classes.tickets import TranscriptErasure
		self.rows = TranscriptErasure.under_review(self.by, self.user_id)
		self.reasons = TranscriptErasure.reasons(self.rows)
		self.page = min(self.page, max(len(self.rows) - 1, 0) // PER_PAGE)
		self.clear_items()
		if not self.rows :
			return
		shown = self.shown()
		self.tickets.options = [discord.SelectOption(label=f"#{row.ticket_number} {row.type_name}"[:100], value=str(row.ticket_number),
		                                             default=row.ticket_number in self.picked) for row in shown]
		self.tickets.max_values = len(shown)
		self.add_item(self.tickets)
		self.add_item(self.reason)
		if len(self.rows) > PER_PAGE :
			self.back.disabled, self.next.disabled = self.page == 0, (self.page + 1) * PER_PAGE >= len(self.rows)
			self.add_item(self.back)
			self.add_item(self.next)

	def shown(self) -> list :
		return self.rows[self.page * PER_PAGE :(self.page + 1) * PER_PAGE]

	def text(self) -> str :
		if not self.rows :
			return f"{self.answer}\n{NOTHING}".strip()
		lines = [self.answer, "**Transcripts of members who asked for deletion**", "Pick tickets, then why you need them. The rest is deleted."]
		marks = {}
		for row in self.shown() :
			stays = {"case" : "kept, for a case", "evidence" : "kept, evidence", "dispute" : "kept, dispute",
			         "other" : "kept, other reason"}.get(self.reasons[row.id])
			lines.append(f"- #{row.ticket_number}: {stays or 'goes ' + discord.utils.format_dt(row.erasure_until, 'd')}")
			if not stays and row.marked_days is not None :
				marks[len(lines) - 1] = row
		if marks :  # a mark alone keeps nothing, so staff see why it's there
			room = (MAX_TEXT - sum(len(line) + 1 for line in lines)) // len(marks)
			for place, row in marks.items() :
				lines[place] += fit(f". Marked to keep it longer: {_mark(row)}", room)
		return "\n".join(line for line in lines if line)

	async def redraw(self, interaction: discord.Interaction) -> None :
		self.load()
		await interaction.response.edit_message(content=self.text(), view=self, allowed_mentions=discord.AllowedMentions.none())

	async def decide(self, interaction: discord.Interaction, reason: str, note: str | None = None) -> None :
		from classes.tickets import TranscriptErasure
		try :
			self.answer = TranscriptErasure.decide(self.by, self.picked, reason, note)
			self.picked = set()
		except Refused as refused :
			self.answer = f"❌ {refused}"
		await self.redraw(interaction)

	@discord.ui.select(placeholder="Tickets", min_values=0)
	async def tickets(self, interaction: discord.Interaction, select: discord.ui.Select) :
		self.picked = {int(value) for value in select.values}
		self.answer = ""
		await self.redraw(interaction)

	@discord.ui.select(placeholder="Why do you need them?", options=[
		discord.SelectOption(label="Evidence for moderation", value="evidence"),
		discord.SelectOption(label="A dispute or legal claim", value="dispute"),
		discord.SelectOption(label="Another reason", value="other", description="You write it down; the member can read it"),
		discord.SelectOption(label="We don't need them", value="release", description="They're deleted, also if a case names them")])
	async def reason(self, interaction: discord.Interaction, select: discord.ui.Select) :
		if not self.picked :
			self.answer = "Pick the tickets first."
			await self.redraw(interaction)
		elif select.values[0] == "other" :
			await interaction.response.send_modal(NoteModal(self))
		else :
			await self.decide(interaction, select.values[0])

	@discord.ui.button(label="Previous", row=2)
	async def back(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await self._turn(interaction, -1)

	@discord.ui.button(label="Next", row=2)
	async def next(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await self._turn(interaction, 1)

	async def _turn(self, interaction: discord.Interaction, step: int) -> None :
		self.page, self.picked, self.answer = max(self.page + step, 0), set(), ""
		await self.redraw(interaction)

	async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None :
		logging.error(f"Reviewing transcripts failed: {type(error).__name__}", exc_info=error)
		await say(interaction, "Something went wrong; the error has been logged.")


class NoteModal(discord.ui.Modal, title="Why do you need them?") :
	"""Staff write their own reason."""

	def __init__(self, review: Review) :
		super().__init__()
		self.review = review
		self.note = discord.ui.TextInput(max_length=200)
		self.add_item(discord.ui.Label(text="Your reason", description="The member gets to read this.", component=self.note))

	async def on_submit(self, interaction: discord.Interaction) :
		await self.review.decide(interaction, "other", self.note.value)
