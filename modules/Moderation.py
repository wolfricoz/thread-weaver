"""/warn, /timeout, /kick, /note, /history, /case and /escalation. The work is done in classes/moderation/Cases.py and
Escalation.py."""
import functools
import logging
from datetime import timedelta

import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot
from sqlalchemy.exc import SQLAlchemyError

from classes.kernel.ConfigData import ConfigData
from classes.kernel.Modules import MODERATION, ModuleCog
from classes.kernel.Queue import Queue
from classes.kernel.StaffScopes import require_scope
from classes.kernel.config.utils import ConfigUtils
from classes.logging.LogRouter import MAX_FILE_BYTES
from classes.moderation import Cases, Escalation, PunishmentDMs
from classes.moderation.Cases import CaseError, CaseRefused, CaseResult, MAX_EVIDENCE, MAX_REASON
from classes.moderation.PunishmentDMs import DmStatus
from classes.safety import AntiNuke
from classes.support import Durations
from classes.support.PermissionNotice import humanize_permission
from data.enums.Cases import CaseType
from database.transactions.EscalationTransactions import EscalationTransactions
from resources.configs.ConfigMapping import ConfigMapping
from views.buttons.ConfirmButtons import ConfirmButtons
from views.moderation.CaseLayout import CaseLayout
from views.moderation.MessageModal import MessageModal

Reason = app_commands.Range[str, 1, MAX_REASON]
Evidence = app_commands.Range[str, 1, MAX_EVIDENCE]
CaseNumber = app_commands.Range[int, 1]
ON_OFF = [Choice(name="on", value="ENABLED"), Choice(name="off", value="DISABLED")]
DONE = {CaseType.WARN : "Warned", CaseType.TIMEOUT : "Timed out", CaseType.KICK : "Kicked",
        CaseType.NOTE : "Saved a note about"}
MAX_TOTAL = 1000  # the most points a step can be at
NO_PINGS = discord.AllowedMentions.none()


async def _say(interaction: discord.Interaction, text: str) -> None :
	"""Answers privately, before or after a defer. Not send_response(): that posts in the channel when it fails."""
	if interaction.response.is_done() :
		await interaction.followup.send(text, ephemeral=True, allowed_mentions=NO_PINGS)
	else :
		await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NO_PINGS)


def _explained(command) :
	"""For a command's method: tells whoever ran it, privately, why something was refused. A database error is only
	logged by name, because its text quotes what was being saved."""

	@functools.wraps(command)
	async def run(self, interaction: discord.Interaction, *args, **options) :
		try :
			await command(self, interaction, *args, **options)
		except CaseError as refused :
			await _say(interaction, f"❌ {refused}")
		except SQLAlchemyError as e :
			logging.error(f"/{interaction.command.qualified_name} in {interaction.guild.id}: {type(e).__name__}")
			await _say(interaction, "❌ I can't reach my database right now. Try again later.")

	return run


async def _read(file: discord.Attachment | None) -> tuple[str, bytes] | None :
	"""The name and content of an attached file."""
	if file is None :
		return None
	if file.size > MAX_FILE_BYTES :
		raise CaseRefused(f"That file is too big. The limit is {MAX_FILE_BYTES // 1_000_000} MB; use a link in "
		                  f"`evidence` instead.")
	try :
		return file.filename, await file.read()
	except PunishmentDMs.DISCORD_ERRORS :
		raise CaseRefused("I couldn't read the file. Try again.") from None


def _step_text(step) -> str :
	return f"timeout of {Durations.describe(step.duration)}" if step.duration else "kick"


async def _steps(interaction: discord.Interaction, current: str) -> list[Choice[int]] :
	"""Autocomplete: the server's escalation steps."""
	return [Choice(name=f"{step.points} points: {_step_text(step)}", value=step.points)
	        for step in EscalationTransactions().for_server(interaction.guild.id) if str(step.points).startswith(str(current))]


def summary(result: CaseResult, file_given: bool = False) -> str :
	"""What happened, for the moderator."""
	case = result.case
	length = f" for {Durations.describe(case.duration)}" if case.duration else ""
	lines = [f"{DONE[case.type]} <@{case.member_id}>{length}. This is case #{case.number}."]
	if result.dm == DmStatus.FAILED :
		lines.append("⚠️ I couldn't send them a DM: their DMs are closed or they blocked me. They don't know the reason.")
	if result.escalation :
		lines.append(f"They reached a step in `/escalation`. {summary(result.escalation)}")
	if result.escalation_problem :
		lines.append(f"⚠️ {result.escalation_problem}")
	if file_given and not result.file_kept :
		lines.append("⚠️ The file wasn't kept: it goes to the moderation log, and I can't post there.")
	if not result.logged and not result.escalation :  # the escalation's own text says it already
		lines.append("-# This isn't logged. Switch on the Logging module and pick a channel with `/logging channel`.")
	return "\n".join(lines)


class ModerationCommands(ModuleCog) :
	"""Warn, time out and kick members, write notes, and look up cases."""
	module = MODERATION

	case = app_commands.Group(name="case", description="Look up and change cases", guild_only=True)
	escalation = app_commands.Group(name="escalation", description="Punish automatically at a number of points",
	                                guild_only=True)

	def __init__(self, bot: Bot) :
		self.bot = bot

	async def _open(self, interaction: discord.Interaction, kind: CaseType, user: discord.User | discord.Member,
	                reason: str | None, evidence: str | None, file: discord.Attachment | None,
	                duration: timedelta | None = None) -> None :
		await interaction.response.defer(ephemeral=True, thinking=True)
		content = await _read(file)
		# A note only touches the database; the others talk to Discord, so they wait their turn in the queue.
		opening = Cases.open_case if kind == CaseType.NOTE else Cases.queue_case
		result = await opening(interaction.guild, kind, user, reason, moderator=interaction.user, duration=duration,
		                       evidence=evidence, file=content)
		await _say(interaction, summary(result, file_given=file is not None))

	# The member is asked for as a user: discord.py's error for someone who left is posted in public.

	@app_commands.command(name="warn", description="Warn a member and save it as a case")
	@app_commands.describe(member="Who to warn", reason="Why; the member sees this",
	                       evidence="Links, or a ticket number", file="A screenshot or other file")
	@app_commands.guild_only()
	@require_scope("cases.warn")
	@_explained
	async def warn(self, interaction: discord.Interaction, member: discord.User, reason: Reason | None = None,
	               evidence: Evidence | None = None, file: discord.Attachment | None = None) :
		"""
		Gives a member a warning. It gets a case number, goes to the moderation log, and the member gets a DM with the
		reason (see `/case message`). A file is kept in the moderation log.

		You can't warn yourself, the server owner, or anyone whose highest role isn't below yours.

		Permissions:
		- The staff permission `cases.warn`; without staff groups: Manage Messages or Timeout Members
		"""
		await self._open(interaction, CaseType.WARN, member, reason, evidence, file)

	@app_commands.command(name="timeout", description="Time a member out and save it as a case")
	@app_commands.describe(member="Who to time out", duration="How long, such as 30m, 12h or 7d (at most 28 days)",
	                       reason="Why; the member sees this", evidence="Links, or a ticket number",
	                       file="A screenshot or other file")
	@app_commands.guild_only()
	@require_scope("cases.timeout")
	@_explained
	async def timeout(self, interaction: discord.Interaction, member: discord.User, duration: str,
	                  reason: Reason | None = None, evidence: Evidence | None = None,
	                  file: discord.Attachment | None = None) :
		"""
		Stops a member from writing, reacting and joining voice channels for a while: 1 minute to 28 days, such as `30m`,
		`12h`, `7d` or `1d 12h`. It replaces a timeout they already have. It gets a case number, goes to the moderation
		log, and the member gets a DM.

		Permissions:
		- The staff permission `cases.timeout`; without staff groups: Timeout Members
		- The bot needs Timeout Members, and a role above the member's
		"""
		length = Durations.parse(duration)
		if length is None :
			raise CaseRefused("I don't understand that duration. Use something like `30m`, `12h`, `7d` or `1d 12h`.")
		await self._open(interaction, CaseType.TIMEOUT, member, reason, evidence, file, length)

	@app_commands.command(name="kick", description="Kick a member and save it as a case")
	@app_commands.describe(member="Who to kick", reason="Why; the member sees this",
	                       evidence="Links, or a ticket number", file="A screenshot or other file")
	@app_commands.guild_only()
	@require_scope("cases.kick")
	@_explained
	async def kick(self, interaction: discord.Interaction, member: discord.User, reason: Reason | None = None,
	               evidence: Evidence | None = None, file: discord.Attachment | None = None) :
		"""
		Removes a member from the server. They can join again with an invite. It gets a case number, goes to the
		moderation log, and the member gets a DM just before.

		Permissions:
		- The staff permission `cases.kick`; without staff groups: Kick Members
		- The bot needs Kick Members, and a role above the member's
		"""
		await self._open(interaction, CaseType.KICK, member, reason, evidence, file)
		AntiNuke.kicked_by_command(interaction.guild, interaction.user.id)

	@app_commands.command(name="note", description="Write a note about someone that only staff can see")
	@app_commands.describe(user="Who it is about; they may have left", text="The note",
	                       evidence="Links, or a ticket number", file="A screenshot or other file")
	@app_commands.guild_only()
	@require_scope("cases.note")
	@_explained
	async def note(self, interaction: discord.Interaction, user: discord.User, text: Reason,
	               evidence: Evidence | None = None, file: discord.Attachment | None = None) :
		"""
		Saves a note as a case. It isn't a punishment and the member isn't told. It shows in `/history` and in the
		moderation log.

		Permissions:
		- The staff permission `cases.note`; without staff groups: Manage Messages or Timeout Members
		"""
		await self._open(interaction, CaseType.NOTE, user, text, evidence, file)

	@app_commands.command(name="history", description="Show someone's cases on this server")
	@app_commands.describe(user="Whose; they may have left")
	@app_commands.guild_only()
	@require_scope("cases.view")
	@_explained
	async def history(self, interaction: discord.Interaction, user: discord.User) :
		"""
		Lists every warning, timeout, kick and note about someone, newest first. Only you see the answer. Use `/case view`
		for everything about one case.

		Permissions:
		- The staff permission `cases.view`; without staff groups: Manage Messages or Timeout Members
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await interaction.followup.send(view=CaseLayout(Cases.history_lines(interaction.guild, user)), ephemeral=True,
		                                allowed_mentions=NO_PINGS)

	@case.command(name="view", description="Show everything about a case")
	@app_commands.describe(number="The case number")
	@require_scope("cases.view")
	@_explained
	async def view(self, interaction: discord.Interaction, number: CaseNumber) :
		"""
		Shows a case: the member, the moderator, the reason, the evidence and any earlier reasons. Only you see the answer.

		Permissions:
		- The staff permission `cases.view`; without staff groups: Manage Messages or Timeout Members
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		case = Cases.find_case(interaction.guild.id, number)
		if case is None :
			raise CaseRefused(f"There is no case #{number}.")
		await interaction.followup.send(view=CaseLayout(Cases.case_lines(case)), ephemeral=True, allowed_mentions=NO_PINGS)

	@case.command(name="edit", description="Change a case's reason or add evidence")
	@app_commands.describe(number="The case number", reason="The new reason", evidence="Links or a ticket number to add",
	                       file="A screenshot or other file to add")
	@require_scope("cases.edit")
	@_explained
	async def edit(self, interaction: discord.Interaction, number: CaseNumber, reason: Reason | None = None,
	               evidence: Evidence | None = None, file: discord.Attachment | None = None) :
		"""
		Changes the reason; the old one stays visible in `/case view`. Evidence is added to what is there. The change goes
		to the moderation log, and the member isn't told. You can't change a case about yourself.

		Permissions:
		- The staff permission `cases.edit`; without staff groups: Manage Messages or Timeout Members
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		await _say(interaction, Cases.edit_case(interaction.user, number, reason, evidence, await _read(file)))

	@case.command(name="delete", description="Delete a case for good")
	@app_commands.describe(number="The case number")
	@require_scope("cases.delete")
	@_explained
	async def delete(self, interaction: discord.Interaction, number: CaseNumber) :
		"""
		Deletes a case with its evidence and earlier reasons, after you confirm. That can't be undone. It doesn't lift a
		timeout, and the entry in the moderation log stays. The number isn't used again.

		Permissions:
		- The staff permission `cases.delete`; without staff groups: Manage Server
		"""
		if Cases.find_case(interaction.guild.id, number) is None :
			raise CaseRefused(f"There is no case #{number}.")
		if await ConfirmButtons().send_confirmation(interaction, f"Delete case #{number} for good?", "Deleting the case.") :
			await _say(interaction, Cases.delete_case(interaction.user, number))

	@case.command(name="require_reason", description="Choose whether staff must give a reason for every case")
	@app_commands.describe(required="on: no warning, timeout or kick without a reason")
	@app_commands.choices(required=ON_OFF)
	@require_scope("cases.settings")
	@_explained
	async def require_reason(self, interaction: discord.Interaction, required: Choice[str]) :
		"""
		With this on, `/warn`, `/timeout` and `/kick` refuse to run without a reason. Off by default.

		Permissions:
		- The staff permission `cases.settings`; without staff groups: Manage Server
		"""
		self._set(interaction, ConfigMapping.CASE_REASON_REQUIRED, required.value)
		await _say(interaction, "Every case now needs a reason." if required.value == "ENABLED"
		else "A reason is now optional.")

	@case.command(name="message", description="Change or switch off the DM for a warning, timeout or kick")
	@app_commands.describe(action="Which DM", send="Whether members get it (leave empty to change the text)")
	@app_commands.choices(action=[Choice(name=kind.value, value=kind.value) for kind in PunishmentDMs.SWITCHES], send=ON_OFF)
	@require_scope("cases.settings")
	@_explained
	async def message(self, interaction: discord.Interaction, action: Choice[str], send: Choice[str] | None = None) :
		"""
		Members get a DM when they are warned, timed out or kicked. Use `send` to switch one off or on, or leave it empty to
		change the text in a form. The text can use `{user}`, `{user_name}`, `{user_id}`, `{server}`, `{member_count}` and
		`{reason}`, and for a timeout also `{duration}` and `{until}`. An empty text brings the default back.

		Permissions:
		- The staff permission `cases.settings`; without staff groups: Manage Server
		"""
		kind = CaseType(action.value)
		if send is not None :
			self._set(interaction, PunishmentDMs.SWITCHES[kind], send.value)
			await _say(interaction, f"Members {'now' if send.value == 'ENABLED' else 'no longer'} get a DM for a {kind}.")
			return
		placeholders = ["user_name", "server", "reason", *(("duration", "until") if kind == CaseType.TIMEOUT else ())]
		await interaction.response.send_modal(MessageModal(
			PunishmentDMs.template(interaction.guild.id, kind), placeholders, PunishmentDMs.MAX_TEXT,
			functools.partial(self._save_message, kind)))

	async def _save_message(self, kind: CaseType, interaction: discord.Interaction, text: str) -> None :
		if text == PunishmentDMs.DEFAULT_TEXTS[kind] :
			text = ""
		self._set(interaction, PunishmentDMs.TEXTS[kind], text or None)
		length = timedelta(hours=1)
		example = PunishmentDMs.build(interaction.guild, kind, interaction.user, "an example", length,
		                              discord.utils.utcnow() + length)
		off = "" if PunishmentDMs.is_on(interaction.guild.id, kind) else \
			f"\n⚠️ This DM is off. Switch it on with `/case message action:{kind} send:on`."
		await _say(interaction, f"Saved. Members will get:{off}\n\n{example[:1700]}")

	@escalation.command(name="add", description="Time out or kick a member who reaches a number of points")
	@app_commands.describe(points="How many points", action="What happens then",
	                       duration="For a timeout: how long, such as 1h or 1d (at most 28 days)")
	@app_commands.choices(action=[Choice(name=kind.value, value=kind.value) for kind in Cases.BOT_PERMISSIONS])
	@require_scope("cases.settings")
	@_explained
	async def add(self, interaction: discord.Interaction, points: app_commands.Range[int, 1, MAX_TOTAL],
	              action: Choice[str], duration: str | None = None) :
		"""
		Warnings, timeouts and kicks give a member points for 30 days (see `/escalation points`). When a new case takes them
		to this many points, I time them out or kick them, as a case of its own. For example: a timeout of `1h` at 3 points,
		`1d` at 6, and a kick at 9. A step at the same number of points is replaced.

		Each step happens once when it's reached, and again if the points drop below it and come back. A case that passes
		several steps only does the highest. Members who already have the points are left alone. The automatic case itself
		gives no points.

		Permissions:
		- The staff permission `cases.settings`; without staff groups: Manage Server
		"""
		length = Durations.parse(duration) if duration else None
		if (action.value == CaseType.TIMEOUT) != (duration is not None) :
			raise CaseRefused("A timeout needs a `duration`, and a kick can't have one.")
		if duration and (length is None or not Cases.MIN_TIMEOUT <= length <= Cases.MAX_TIMEOUT) :
			raise CaseRefused("Pick a duration between 1 minute and 28 days, such as `30m`, `12h` or `7d`.")
		steps = EscalationTransactions()
		others = [step for step in steps.for_server(interaction.guild.id) if step.points != points]
		if len(others) >= Escalation.MAX_STEPS :
			raise CaseRefused(f"A server can have {Escalation.MAX_STEPS} steps. Remove one first.")
		steps.set(interaction.guild.id, points, action.value, int(length.total_seconds()) if length else None)
		text = f"timeout of {Durations.describe(length)}" if length else "kick"
		self._log_step(interaction, points, text)
		needed = Cases.BOT_PERMISSIONS[CaseType(action.value)]
		missing = "" if getattr(interaction.guild.me.guild_permissions, needed) else \
			f"\n⚠️ I need the **{humanize_permission(needed)}** permission for that."
		await _say(interaction, f"At {points} points, a member now gets a {text}.{missing}")

	@escalation.command(name="remove", description="Remove an escalation step")
	@app_commands.describe(points="The step's number of points")
	@app_commands.autocomplete(points=_steps)
	@require_scope("cases.settings")
	@_explained
	async def remove(self, interaction: discord.Interaction, points: app_commands.Range[int, 1, MAX_TOTAL]) :
		"""
		Nothing happens at that number of points anymore. Punishments that were already given stay.

		Permissions:
		- The staff permission `cases.settings`; without staff groups: Manage Server
		"""
		if not EscalationTransactions().remove(interaction.guild.id, points) :
			raise CaseRefused(f"There is no step at {points} points.")
		self._log_step(interaction, points, None)
		await _say(interaction, f"Nothing happens at {points} points anymore.")

	@escalation.command(name="points", description="Set how many points a warning, timeout or kick is worth")
	@app_commands.describe(case_type="Which case", points="How many points; 0 doesn't count")
	@app_commands.rename(case_type="type")
	@app_commands.choices(case_type=[Choice(name=kind.value, value=kind.value) for kind in Escalation.POINT_KEYS])
	@require_scope("cases.settings")
	@_explained
	async def points(self, interaction: discord.Interaction, case_type: Choice[str],
	                 points: app_commands.Range[int, 0, Escalation.MAX_POINTS]) :
		"""
		By default a warning is 1 point, a timeout 2 and a kick 3. Set all three to 1 to simply count cases. It also changes
		what the cases of the last 30 days are worth, but nobody is punished until they get a new case.

		Permissions:
		- The staff permission `cases.settings`; without staff groups: Manage Server
		"""
		self._set(interaction, Escalation.POINT_KEYS[CaseType(case_type.value)], str(points))
		await _say(interaction, f"A {case_type.value} is now worth {points} point{'' if points == 1 else 's'}.")

	@escalation.command(name="list", description="Show the escalation steps and what each case is worth")
	@require_scope("cases.view")
	@_explained
	async def list_steps(self, interaction: discord.Interaction) :
		"""
		Shows what happens at how many points, and how many points each kind of case gives.

		Permissions:
		- The staff permission `cases.view`; without staff groups: Manage Messages or Timeout Members
		"""
		worth = ", ".join(f"{kind} {points}" for kind, points in Escalation.points_per_type(interaction.guild.id).items())
		steps = [f"- **{step.points} points:** {_step_text(step)}"
		         for step in EscalationTransactions().for_server(interaction.guild.id)]
		await _say(interaction, "\n".join([
			f"Points per case: {worth}. They count for {Escalation.EXPIRES.days} days.",
			*(steps or ["There are no steps yet, so points don't do anything. Add one with `/escalation add`."])]))

	@staticmethod
	def _log_step(interaction: discord.Interaction, points: int, text: str | None) -> None :
		Queue().add(ConfigUtils.log_change(interaction.guild, {f"Escalation at {points} points" : text},
		                                   user_name=interaction.user.mention))

	@staticmethod
	def _set(interaction: discord.Interaction, key: str, value: str | None) -> None :
		"""Saves a setting, or removes it for None, and logs the change."""
		if value is None :
			ConfigData().remove_key(interaction.guild.id, key)
		else :
			ConfigData().add_key(interaction.guild.id, key, value, overwrite=True)
		Queue().add(ConfigUtils.log_change(interaction.guild, {key : value}, user_name=interaction.user.mention))


async def setup(bot: Bot) :
	await bot.add_cog(ModerationCommands(bot))
