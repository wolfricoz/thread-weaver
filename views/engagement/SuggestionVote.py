"""The message with the voting buttons in a suggestion (section 08, runbook item 08-2).

The buttons are discord.py dynamic items with the custom id `fm:suggest:<up|down>:<thread id>`, registered once in
main.py, so they keep working after a restart. Everything is read from the database, never from the message.
"""
import asyncio
import logging
import weakref

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel import Modules
from classes.roles.RolePicks import say
from data.enums.Suggestions import SuggestionStatus
from database.database import Suggestions
from database.transactions.SuggestionTransactions import SuggestionTransactions, VotingClosed

TEMPLATE = r"fm:suggest:(?P<vote>up|down):(?P<thread>[0-9]{1,20})"
EMOJI = {"up" : "✅", "down" : "❌"}

# Per suggestion, so that of two votes at once the message ends up with the last count.
_locks: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()


class SuggestionVote(discord.ui.DynamicItem[discord.ui.Button], template=TEMPLATE) :
	"""A vote for or against a suggestion."""

	def __init__(self, vote: str, thread_id: int, count: int = 0, disabled: bool = False) :
		super().__init__(discord.ui.Button(label=str(count), emoji=EMOJI[vote], disabled=disabled,
		                                   custom_id=f"fm:suggest:{vote}:{thread_id}"))
		self.vote = vote
		self.thread_id = thread_id

	@classmethod
	async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match) :
		return cls(match["vote"], int(match["thread"]))

	async def callback(self, interaction: discord.Interaction) :
		if interaction.guild is None or not Modules.is_enabled(interaction.guild.id, Modules.ENGAGEMENT) :
			await say(interaction, str(Modules.ModuleDisabled(Modules.get(Modules.ENGAGEMENT))))
			return
		rows = SuggestionTransactions()
		try :
			async with _locks.setdefault(self.thread_id, asyncio.Lock()) :
				mine = rows.vote(self.thread_id, interaction.user.id, self.vote == "up")
				content, view = render(rows.get(self.thread_id), *rows.votes(self.thread_id))
				await interaction.response.edit_message(content=content, view=view)
			await say(interaction, "Your vote was taken back." if mine is None else
			f"You voted {EMOJI[self.vote]}. Press the other button to change it, or the same one to take it back.")
		except VotingClosed :
			await say(interaction, "You can no longer vote on this suggestion.")
		except SQLAlchemyError as e :
			logging.error(f"A vote on suggestion {self.thread_id} wasn't saved: {type(e).__name__}")
			await say(interaction, "I can't reach my database right now. Try again later.")
		except discord.HTTPException as e :  # the vote counts; the message shows it from the next vote on
			logging.warning(f"The votes on suggestion {self.thread_id} weren't shown: {e.status}")


def render(row: Suggestions, up: int, down: int) -> tuple[str, discord.ui.View] :
	"""The message's text and buttons."""
	status = SuggestionStatus(row.status)
	pending = status == SuggestionStatus.PENDING
	view = discord.ui.View(timeout=None)
	view.add_item(SuggestionVote("up", row.thread_id, up, disabled=not pending))
	view.add_item(SuggestionVote("down", row.thread_id, down, disabled=not pending))
	return (f"### Suggestion\nStatus: {status.emoji} **{status.label}**\n"
	        f"-# {'What do you think? You can change your vote.' if pending else 'Voting is closed.'}"), view
