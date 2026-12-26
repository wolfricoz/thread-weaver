"""What a server agrees to before the bot stores its ticket transcripts, and which server accepted what.

Whoever switches transcripts on reads TEXT first and accepts it, in Discord or on the dashboard. Who that was, when and
which version is stored (transcript_servers). Changed what it means? Raise VERSION. Until a server accepts the new version,
it gets no new transcripts; what it has stays. ask_again() tells it so once.

THE TEXT IS A DRAFT: the bot's owner reads it before transcripts are approved (classes/gdpr/Pending.py).
"""
import logging

import discord

from classes.kernel.Queue import Queue
from classes.logging import entries
from classes.logging.LogRouter import LogCategory, LogRouter
from database.transactions.TranscriptTransactions import TranscriptTransactions
from project.data import BOT_NAME

VERSION = 1

TEXT = f"""**Storing ticket transcripts: what your server agrees to**
1. **Your server decides.** You pick why tickets are kept and for how long. Pick no longer than you need. Your staff answer members who ask about their tickets.
2. **{BOT_NAME} stores them for you**, encrypted, and does nothing else with them. They are deleted when their time is over. Files that I post in your own channel are yours to look after. A transcript can get lost, so download what you can't do without.
3. **I help with requests.** Members can see what is stored with `/gdpr data` and ask for deletion with `/gdpr removal`. I tell you first. You can keep what you really need, with a reason that the member can read.
4. **Read only what you need**, for the ticket itself, a dispute or safety. Give access only to staff who need it.
5. **Sensitive details**, such as someone's health, religion or sexuality, are never a reason to keep a ticket or to search for one. Do your staff want to remember something outside the ticket? Then they ask the member first, and write down what helps, not a diagnosis.
6. **If I leave your server**, everything I stored for it is deleted 30 days later. Add me again before that and it stays. Download what you need before you remove me."""


def accepted(guild_id: int) -> bool :
	"""Whether the server accepted the terms as they are now."""
	row = TranscriptTransactions().server(guild_id)
	return row is not None and row.terms_version == VERSION


def accept(by: discord.Member) -> None :
	TranscriptTransactions().accept(by.guild.id, VERSION, by.id)
	logging.info(f"The terms for transcripts, version {VERSION}, were accepted for {by.guild.id} by {by.id}")


def ask_again(guild: discord.Guild) -> bool :
	"""Tells a server once that it has to accept a new version. The caller knows that transcripts are switched on."""
	from classes.tickets.TranscriptRetention import tell_owner
	row = TranscriptTransactions().server(guild.id)
	if row is None or row.terms_version == VERSION or row.asked_version == VERSION :
		return False
	TranscriptTransactions().asked(guild.id, VERSION)
	text = ("📄 The terms for storing ticket transcripts changed. Until someone with Manage Server accepts them with `/ticket "
	        "transcripts on`, closed tickets get no transcript. The ones you have stay as they are.")
	LogRouter.post(guild, LogCategory.MODERATION, entries.ticket_setting(text))
	Queue().add(tell_owner(guild, text), priority=0)
	return True
