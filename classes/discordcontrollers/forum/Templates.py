"""Post templates: a form the owner of a new post has to fill in (section 02, roadmap item 7; runbook item 02-6).

Optional per forum, up to 5 questions. A new post's companion message asks its owner to fill in the form; the
answers are posted in the post and pinned. After 10 minutes the owner gets one reminder; after 30 the post is
closed (not deleted). Both are timed actions, so they survive a restart. Staff are exempt.

The post's state is forum_threads.form_filled: None when it needs no form, False while waiting, True once done.
The owner can still fill in the form of a post that was closed for it, which opens the post again.
"""
from datetime import datetime, timedelta, timezone

import discord
from discord_py_utilities.messages import send_message, send_response

from classes.automation.common import Refused
from classes.discordcontrollers.forum import Solved
from classes.discordcontrollers.forum.PostThreads import close_post, fetch_thread
from classes.kernel import Modules, Scheduler
from database.database import ForumThreads
from database.transactions.ForumTemplateTransactions import ForumTemplateTransactions
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from views.forum import PostCompanion
from views.forum.TemplateModal import TemplateModal

MAX_QUESTIONS = 5  # Discord's limit for a form
MAX_QUESTION = 100  # what fits next to a form field
REMIND_AFTER = timedelta(minutes=10)
CLOSE_AFTER = timedelta(minutes=30)
REMIND_KIND = "form_reminder"
CLOSE_KIND = "form_close"


def add_question(forum: discord.ForumChannel, question: str, required: bool) -> int :
	"""Adds a question to the forum's form and returns its number. Raises Refused when the form is full."""
	if len(ForumTemplateTransactions().questions(forum.id)) >= MAX_QUESTIONS :
		raise Refused(f"A form can have {MAX_QUESTIONS} questions at most.")
	return ForumTemplateTransactions().add(forum.id, question, required)


def register(bot: discord.Client) -> None :
	"""Registers the timers' handlers; called by the ThreadAutoMod cog."""
	Scheduler.register(REMIND_KIND, lambda action : remind(bot, action))
	Scheduler.register(CLOSE_KIND, lambda action : close_unfilled(bot, action))


def begin(thread: discord.Thread, author: discord.Member) -> bool :
	"""Marks a new post as waiting for its form and starts the timers. Call before the companion message is posted,
	so the message has the button. Returns whether the post needs the form."""
	if not ForumTemplateTransactions().questions(thread.parent_id) or Solved.is_staff(author, thread) :
		return False
	post = ForumThreadTransactions().add(thread.id, thread.guild.id, thread.parent_id, author.id)
	if post.form_filled is not None :
		return False
	ForumThreadTransactions().update(thread.id, form_filled=False)
	now = datetime.now(timezone.utc)
	Scheduler.schedule(thread.guild.id, REMIND_KIND, now + REMIND_AFTER, target_id=thread.id)
	Scheduler.schedule(thread.guild.id, CLOSE_KIND, now + CLOSE_AFTER, target_id=thread.id)
	return True


def _stop_timers(guild_id: int, thread_id: int) -> None :
	Scheduler.cancel(guild_id, REMIND_KIND, target_id=thread_id)
	Scheduler.cancel(guild_id, CLOSE_KIND, target_id=thread_id)


async def open_form(interaction: discord.Interaction, post: ForumThreads) -> None :
	"""The Fill in the form button."""
	if interaction.user.id != post.owner_id :
		await send_response(interaction, "Only the post's owner can fill in the form.", ephemeral=True)
		return
	if post.form_filled is not False :
		await send_response(interaction, "This form is already filled in.", ephemeral=True)
		return
	questions = [(q.question, q.required) for q in ForumTemplateTransactions().questions(post.forum_id)]
	if not questions :
		# The form was removed after this post was made.
		await interaction.response.defer(ephemeral=True, thinking=True)
		await _done(interaction.channel, filled=None)
		await interaction.followup.send("This forum no longer has a form, so there's nothing to fill in.", ephemeral=True)
		return

	async def submitted(inter: discord.Interaction, answers: list[str]) -> None :
		await submit(inter, [question for question, _ in questions], answers)

	await interaction.response.send_modal(TemplateModal(questions, submitted))


async def submit(interaction: discord.Interaction, questions: list[str], answers: list[str]) -> None :
	await interaction.response.defer(ephemeral=True, thinking=True)
	thread = interaction.channel
	post = ForumThreadTransactions().get(thread.id)
	if post is None or post.form_filled is not False :
		await interaction.followup.send("This form is already filled in.", ephemeral=True)
		return
	embed = discord.Embed(title="Form answers", description=f"Filled in by {interaction.user.mention}")
	for question, answer in zip(questions, answers) :
		embed.add_field(name=question, value=answer or "*No answer*", inline=False)
	# Sending to a closed post opens it again, unless it's locked.
	message = await send_message(thread, embed=embed)
	await _done(thread, filled=True)
	note = ""
	try :
		await message.pin(reason="Form answers")
	except discord.Forbidden :
		note = " I couldn't pin your answers: I need the Pin Messages permission."
		await Solved.PermissionNotice.notify(thread.guild, channel=thread.parent, missing=["pin_messages"],
		                                     purpose="pin the answers to a post's form")
	except discord.HTTPException :
		note = " I couldn't pin your answers; the post may have too many pins."
	await interaction.followup.send(f"Thanks, your answers are in the post.{note}", ephemeral=True)


async def _done(thread: discord.Thread, filled: bool | None) -> None :
	ForumThreadTransactions().update(thread.id, form_filled=filled)
	_stop_timers(thread.guild.id, thread.id)
	await PostCompanion.refresh(thread)


async def _waiting(bot: discord.Client, action: Scheduler.Action) -> tuple[discord.Thread, ForumThreads] | None :
	"""The post, if it's open and still waiting for its form; None when there's nothing left to do."""
	if not Modules.is_enabled(action.guild_id, Modules.FORUMS) :
		return None
	post = ForumThreadTransactions().get(action.target_id)
	if post is None or post.form_filled is not False or post.solved_at is not None :
		return None
	if not ForumTemplateTransactions().questions(post.forum_id) :
		return None
	thread = await fetch_thread(bot, action.target_id)
	return None if thread is None or thread.archived else (thread, post)


async def remind(bot: discord.Client, action: Scheduler.Action) -> None :
	if found := await _waiting(bot, action) :
		thread, post = found
		await send_message(thread, f"⏰ <@{post.owner_id}>, please press **Fill in the form** on my first message in this "
		                           f"post. Without it, the post closes in 20 minutes.")


async def close_unfilled(bot: discord.Client, action: Scheduler.Action) -> None :
	found = await _waiting(bot, action)
	if not found :
		return
	thread, _ = found
	await send_message(thread, "🔒 Closed: the form wasn't filled in. Its author can still press **Fill in the form** "
	                           "on my first message to open the post again.")
	try :
		await close_post(thread, "Form not filled in within 30 minutes")
	except discord.Forbidden :
		await Solved.PermissionNotice.notify(thread.guild, channel=thread.parent, missing=["manage_threads"],
		                                     purpose="close posts whose form isn't filled in")


async def section(context: PostCompanion.CompanionContext) -> str | None :
	if context.post.form_filled is not False :
		return None
	return (f"📝 <@{context.post.owner_id}>, this forum asks for some details. Please press **Fill in the form** within "
	        f"30 minutes, or the post closes.")


PostCompanion.add_section("form", section, order=10)
PostCompanion.add_button("form", "Fill in the form", open_form, style=discord.ButtonStyle.primary, emoji="📝", order=5,
                         show=lambda context : context.post.form_filled is False)
