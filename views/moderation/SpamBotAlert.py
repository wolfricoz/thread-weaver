"""The buttons under a spam-bot alert (classes/automod/rules/SpamBot.py): remove the timeout, kick, or mark it as a
false alarm, which also deletes the case and with it the automod infraction.

They keep working after a restart: the custom id names the action, the member and the case.
"""
import logging
from datetime import timedelta

import discord

from classes.kernel.EmbedReplies import text_of
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import has_scope
from classes.moderation import Cases
from classes.moderation.Cases import CaseError, CaseRefused
from data.enums.Cases import CaseType

REMOVE, KICK, FALSE_ALARM = "untimeout", "kick", "false"
LOOKS = {
	REMOVE      : ("Remove timeout", discord.ButtonStyle.secondary, "cases.timeout"),
	KICK        : ("Kick", discord.ButtonStyle.danger, "cases.kick"),
	FALSE_ALARM : ("Mark as false alarm", discord.ButtonStyle.success, "cases.delete"),
}


class SpamBotButton(discord.ui.DynamicItem[discord.ui.Button],
                    template=r"spambot:(?P<action>untimeout|kick|false):(?P<member>\d+):(?P<case>\d+)") :
	"""A button under a spam-bot alert. Case 0 means there is none."""

	def __init__(self, action: str, member_id: int, case_number: int) :
		label, style, self.scope = LOOKS[action]
		super().__init__(discord.ui.Button(label=label, style=style, custom_id=f"spambot:{action}:{member_id}:{case_number}"))
		self.action = action
		self.member_id = member_id
		self.case_number = case_number

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(match["action"], int(match["member"]), int(match["case"]))

	async def callback(self, interaction: discord.Interaction) :
		if not has_scope(interaction.user, self.scope, interaction.channel) :
			await interaction.response.send_message(f"You don't have the staff permission `{self.scope}`.", ephemeral=True)
			return
		if interaction.user.id == self.member_id :
			await interaction.response.send_message("This is about yourself, so someone else has to decide.", ephemeral=True)
			return
		await interaction.response.defer()
		try :
			if self.action == KICK :
				done = await self._kick(interaction)
			else :
				# In the queue's high lane, as everything that changes a member.
				Queue().add(self._lift(interaction), priority=2)
				return
		except CaseError as e :
			await interaction.followup.send(f"❌ {e}", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
			return
		await self._answer(interaction, done)

	async def _kick(self, interaction: discord.Interaction) -> str :
		member = await _member(interaction.guild, self.member_id)
		if member is None :
			raise CaseRefused("They are no longer in the server.")
		result = await Cases.queue_case(interaction.guild, CaseType.KICK, member, "Spam bot or hacked account",
		                                moderator=interaction.user)
		return f"Kicked by {interaction.user.mention} (case #{result.case.number})"

	async def _lift(self, interaction: discord.Interaction) -> None :
		"""Runs in the queue: ends the timeout, and for a false alarm deletes the case."""
		try :
			false_alarm = self.action == FALSE_ALARM
			lifted = await self._end_timeout(interaction, only_this_one=false_alarm)
			if false_alarm :
				Cases.delete_case(interaction.user, self.case_number)
			done = f"Marked as a false alarm by {interaction.user.mention}: case #{self.case_number} is deleted" if false_alarm \
				else f"Timeout removed by {interaction.user.mention}"
			await self._answer(interaction, done if lifted or not false_alarm else f"{done}, their timeout was already over")
		except CaseError as e :
			await interaction.followup.send(f"❌ {e}", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())

	async def _end_timeout(self, interaction: discord.Interaction, only_this_one: bool) -> bool :
		"""True if there was one to end. A false alarm leaves a timeout that staff gave them since."""
		member = await _member(interaction.guild, self.member_id)
		until = member.timed_out_until if member else None
		if until is None or until <= discord.utils.utcnow() :
			if only_this_one :
				return False
			raise CaseRefused("They aren't timed out any more.")
		case = Cases.find_case(interaction.guild.id, self.case_number)
		if only_this_one and case and until > case.created_at + timedelta(seconds=case.duration or 0, minutes=1) :
			return False
		try :
			await member.edit(timed_out_until=None, reason=f"Spam-bot alert, by {interaction.user} ({interaction.user.id})")
		except discord.HTTPException as e :
			logging.warning(f"A timeout of {self.member_id} in {interaction.guild.id} could not be removed: {e.status}")
			raise CaseRefused("Discord didn't let me remove the timeout. Check that I have the **Timeout Members** permission "
			                  "and that my role is above theirs.") from None
		return True

	async def _answer(self, interaction: discord.Interaction, done: str) -> None :
		"""Adds what was done to the alert, and takes away the buttons that make no sense any more."""
		gone = {REMOVE : {REMOVE}, KICK : {KICK, REMOVE}, FALSE_ALARM : set(LOOKS)}[self.action]
		view = discord.ui.View(timeout=None)
		for item in discord.ui.View.from_message(interaction.message).children :
			action = (getattr(item, "custom_id", None) or "").split(":")[1 : 2]
			if action and action[0] in LOOKS and action[0] not in gone :
				view.add_item(SpamBotButton(action[0], self.member_id, self.case_number))
		await interaction.edit_original_response(content=f"{text_of(interaction.message)}\n✅ {done}"[:2000], view=view,
		                                         allowed_mentions=discord.AllowedMentions.none())


async def _member(guild: discord.Guild, member_id: int) -> discord.Member | None :
	member = guild.get_member(member_id)
	if member is not None :
		return member
	try :
		return await guild.fetch_member(member_id)
	except discord.HTTPException :
		return None


def buttons(member_id: int, case) -> discord.ui.View :
	"""The buttons that make sense for what automod did: a mod_cases row, or None if it only deleted or logged."""
	kind = case.type if case else None
	view = discord.ui.View(timeout=None)
	for action, wanted in ((REMOVE, kind == CaseType.TIMEOUT), (KICK, kind != CaseType.KICK), (FALSE_ALARM, case is not None)) :
		if wanted :
			view.add_item(SpamBotButton(action, member_id, case.number if case else 0))
	return view
