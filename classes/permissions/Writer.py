"""The permission writer: the one way this bot changes channel permissions (section 14, runbook item 14-1).

	changes = [change(channel, role, Override().merge(deny=bits("send_messages")))]
	writer = PermissionWriter(guild, changes, SET, interaction.user.id, "Made 3 channels read-only")
	if problems := writer.problems() :
		return await report_problems(guild, problems, interaction)
	... show writer.preview().text and let them confirm ...
	job = writer.start(progress=lambda text : interaction.edit_original_response(content=text))
	outcome = await job.wait()

- Checked first: the bot must be able to edit each channel, hold every permission it changes (Discord's rule), and
  still be able to edit the channel afterwards, or it could never undo the change. start() checks again and raises
  ChangeRefused before anything happens. Panic mode passes skip_blocked=True, to do the channels it can.
- Saved first: the affected channels go into the snapshot store and the change into permission_changes before the first
  write; if either can't be saved, nothing is changed. The row says "not finished" until the end, so a change that
  stops halfway (an error, a restart) is always on record, with the state to go back to.
- One call per channel, so a channel is never half-changed. A channel that fails is reported and the others go on.
- Categories go last: Discord passes a category's change on to its synced channels, which would overwrite theirs.
- Lanes: high for a small change, normal for a big one (one channel per turn, so other work gets its share). Emergencies
  (panic mode, staff mode) pass urgent=True for the fastlane, which leaves room there for anti-nuke's own responses.
- Don't wait() for a job inside a queued task: the queue does one thing at a time, so it would wait for itself.
  start() alone is fine there.
"""
import asyncio
import logging
import weakref
from collections import deque
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field

import discord

from classes.kernel.Queue import Queue
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.logging.entries import LogEntry
from classes.permissions import Overrides
from classes.permissions.Dangerous import dangerous_in
from classes.permissions.Overrides import ChannelOverrides, Override, ROLE, Target
from classes.permissions.Roles import safe_name
from classes.safety import Snapshots
from classes.support.PermissionNotice import PermissionNotice, humanize_permission
from database.transactions.PermissionChangeTransactions import PermissionChangeTransactions
from project.data import BOT_NAME

# What kind of change it is (permission_changes.kind, at most 20 characters).
COPY, SET, TEMPLATE, UNDO, LOCK, PANIC = "copy", "set", "template", "undo", "lock", "panic"
TEMPORARY = "temporary"

# From this many channels a change is big: normal lane, with progress messages.
BIG_CHANGE = 10
PROGRESS_EVERY = 10
# Urgent changes: channels written at the same time (one of the fastlane's three places stays free), and how many
# channels one fastlane task does before it lets other urgent work go first.
URGENT_AT_ONCE = 2
URGENT_TURN = 10
PREVIEW_EXAMPLES = 5

Progress = Callable[[str], Awaitable]

# One write per channel at a time: each one sends the channel's whole list of overrides.
_locks: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()
# Ids of the changes being made right now. In memory: after a restart nothing is running.
_running: set[int] = set()
# The changes themselves, for queue_emptied().
_jobs: "set[Job]" = set()


@dataclass(frozen=True)
class Change :
	"""One planned override change: a role or member in a channel, before and after."""
	channel: discord.abc.GuildChannel
	target: Target
	before: Override
	after: Override


@dataclass(frozen=True)
class Problem :
	"""Why a channel can't be changed: permissions the bot is missing there, or another reason."""
	channel: discord.abc.GuildChannel
	reason: str
	missing: tuple[str, ...] = ()


class ChangeRefused(Exception) :
	"""The change was refused before anything happened. `problems` says why."""

	def __init__(self, problems: list[Problem]) :
		self.problems = problems
		super().__init__("; ".join(f"#{p.channel.name}: {p.reason}" for p in problems))


@dataclass(frozen=True)
class Preview :
	"""What a change would do, for the dry run."""
	channels: int
	overrides: int
	followers: int
	examples: list[str]
	dangerous: list[str]

	@property
	def text(self) -> str :
		"""For a message. Names in it can't ping."""
		if not self.channels :
			return "Nothing would change: the channels already have these permissions."
		lines = [f"This changes **{_count(self.overrides, 'override')}** in **{_count(self.channels, 'channel')}**."]
		if self.followers :
			lines.append(f"{_count(self.followers, 'more channel')} synced to a category in this change will follow it.")
		lines += [f"- {example}" for example in self.examples]
		if self.overrides > len(self.examples) :
			lines.append(f"- … and {self.overrides - len(self.examples)} more")
		if self.dangerous :
			lines.append("⚠️ This gives out powerful permissions: "
			             + ", ".join(humanize_permission(name) for name in self.dangerous) + ".")
		return "\n".join(lines)


@dataclass
class Outcome :
	"""How a change went: the channels changed, and those that weren't with the reason."""
	summary: str
	total: int
	change_id: int | None = None
	changed: list[int] = field(default_factory=list)
	failed: list[tuple[discord.abc.GuildChannel, str]] = field(default_factory=list)

	@property
	def text(self) -> str :
		"""For the person who ran it and permission_changes. Names in it can't ping."""
		if not self.total :
			return f"{self.summary}: nothing had to change."
		text = f"{self.summary}: {len(self.changed)} of {_count(self.total, 'channel')} changed."
		if self.failed :
			shown = ", ".join(f"#{safe_name(channel.name)} ({reason})" for channel, reason in self.failed[:5])
			more = len(self.failed) - 5
			text += f" Not changed: {shown}" + (f" and {more} more." if more > 0 else ".")
		return text


def _count(number: int, thing: str) -> str :
	return f"{number} {thing}" + ("" if number == 1 else "s")


def change(channel: discord.abc.GuildChannel, target, after: Override) -> Change :
	"""A change of one override. `target` is a role, a member or a Target; Override() removes the override."""
	target = Target.of(target)
	return Change(channel, target, Overrides.read(channel).get(target, Override()), after)


def changes_to_match(channel: discord.abc.GuildChannel, wanted: ChannelOverrides) -> list[Change] :
	"""The changes that make a channel's overrides exactly these: for replace, undo and lifting a lock.

	Overrides of roles that no longer exist are left out: Discord refuses them.
	"""
	current = Overrides.read(channel)
	wanted = {target : override for target, override in wanted.items()
	          if target.kind != ROLE or channel.guild.get_role(target.id)}
	return [Change(channel, target, current.get(target, Override()), wanted.get(target, Override()))
	        for target in current | wanted if current.get(target, Override()) != wanted.get(target, Override())]


def is_running(change_id: int) -> bool :
	"""True while a recorded change is still being made. Undo waits for it."""
	return change_id in _running


def queue_emptied() -> int :
	"""Ends the changes whose next turn was just thrown out of the queue (/restart_queue): it will never come, so they
	would be "still being made" until a restart. What they did so far stands, is recorded and can be undone.
	Returns how many there were."""
	stopped = [job for job in _jobs if job.waiting]
	for job in stopped :
		job.stop("the queue was emptied before its turn")
	return len(stopped)


def is_own_change(entry: discord.AuditLogEntry) -> bool :
	"""True if this bot made the change in an audit log entry: anti-nuke (03-8) skips those."""
	me = entry.guild.me
	return me is not None and entry.user_id == me.id


def log_permission_change(guild: discord.Guild, run_by: int | None, text: str) -> None :
	"""Posts a permission change to the moderation log, with who ran it. Names in the text must be escaped."""
	who = f"<@{run_by}>" if run_by else BOT_NAME
	LogRouter.post(guild, LogCategory.MODERATION, LogEntry(f"🔐 {who} changed channel permissions. {text}"))


async def report_problems(guild: discord.Guild, problems: list[Problem],
                          interaction: discord.Interaction | None = None) -> None :
	"""Tells staff why a change was refused: missing permissions with the permission notice, the rest as a list.

	With an interaction the person who ran the command gets a private answer; without one, only the notice is sent.
	"""
	lacking = [problem for problem in problems if problem.missing]
	if lacking :
		missing = sorted({name for problem in lacking for name in problem.missing})
		channel = lacking[0].channel if len({problem.channel.id for problem in lacking}) == 1 else None
		purpose = "change channel permissions"
		if interaction is None :
			await PermissionNotice.notify(guild, channel=channel, missing=missing, purpose=purpose)
		else :
			await PermissionNotice.respond(interaction, missing=missing, channel=channel, purpose=purpose)
	others = [problem for problem in problems if not problem.missing]
	if not others :
		return
	lines = [f"- {problem.channel.mention}: {problem.reason}" for problem in others[:10]]
	if len(others) > 10 :
		lines.append(f"- … and {len(others) - 10} more")
	text = "Nothing was changed, because of these channels:\n" + "\n".join(lines)
	if interaction is None :
		logging.warning(f"Permission change refused in {guild.id}: {text}")
	elif interaction.response.is_done() :
		await interaction.followup.send(text, ephemeral=True)
	else :
		await interaction.response.send_message(text, ephemeral=True)


def _needed(channel: discord.abc.GuildChannel) -> int :
	"""What the bot needs in a channel to edit its overrides."""
	voice = ("connect",) if isinstance(channel, (discord.VoiceChannel, discord.StageChannel)) else ()
	return Overrides.bits("view_channel", "manage_channels", "manage_roles", *voice)


def may_set(channel: discord.abc.GuildChannel) -> int :
	"""The permissions the bot can allow or deny in this channel. Discord: a bot can only change permissions it holds in
	the server or the category, unless an override in the channel gives it Manage Permissions."""
	me = channel.guild.me
	if me.guild_permissions.administrator \
			or Overrides.allowed_by_override(me, Overrides.read(channel), Overrides.bits("manage_roles")) :
		return ~0
	held = me.guild_permissions.value
	if channel.category :
		held |= Overrides.held_with(me, Overrides.read(channel.category))
	return held


class PermissionWriter :
	"""One planned permission change: check it, preview it, then start it."""

	def __init__(self, guild: discord.Guild, changes: Iterable[Change], kind: str, run_by: int | None, summary: str) :
		"""`run_by` is the staff member's id, or None if the bot does it by itself. `summary` is one short line."""
		self.guild = guild
		self.kind = kind
		self.run_by = run_by
		self.summary = summary
		# Per channel and target, so a target planned twice counts once (the last one wins).
		self.plan: dict[int, dict[Target, Change]] = {}
		for item in changes :
			self.plan.setdefault(item.channel.id, {})[item.target] = item
		for channel_id, items in list(self.plan.items()) :
			self.plan[channel_id] = {target : item for target, item in items.items() if item.before != item.after}
			if not self.plan[channel_id] :
				del self.plan[channel_id]

	@property
	def changes(self) -> list[Change] :
		return [item for items in self.plan.values() for item in items.values()]

	@property
	def channels(self) -> list[discord.abc.GuildChannel] :
		return [next(iter(items.values())).channel for items in self.plan.values()]

	def followers(self) -> list[discord.abc.GuildChannel] :
		"""Channels that aren't in the change but will follow a category that is."""
		return [channel for category in self.channels if isinstance(category, discord.CategoryChannel)
		        for channel in Overrides.followers(category) if channel.id not in self.plan]

	def problems(self) -> list[Problem] :
		"""Why the bot can't make this change (empty: it can)."""
		found = []
		for channel in self.channels :
			problem = self._problem(channel, list(self.plan[channel.id].values()))
			if problem :
				found.append(problem)
		return found

	def _problem(self, channel: discord.abc.GuildChannel, items: list[Change]) -> Problem | None :
		if self.guild.get_channel(channel.id) is None :
			return Problem(channel, "the channel no longer exists")
		me, current, needed = self.guild.me, Overrides.read(channel), _needed(channel)
		if me.guild_permissions.administrator :
			return None
		lacking = needed & ~Overrides.held_with(me, current)
		held = may_set(channel)
		for item in items :
			lacking |= item.before.changed(item.after) & ~held
		if lacking :
			missing = tuple(Overrides.names_of(lacking))
			names = ", ".join(humanize_permission(name) for name in missing)
			return Problem(channel, f"{BOT_NAME} is missing {names}", missing)
		after = current | {item.target : item.after for item in items}
		if needed & ~Overrides.held_with(me, after) :
			return Problem(channel, f"this would lock {BOT_NAME} out, so it couldn't be undone. Allow {BOT_NAME}'s own "
			                        f"role in the channel first")
		return None

	def preview(self) -> Preview :
		"""The dry run: exactly what start() will change."""
		changes = self.changes
		given = 0
		for item in changes :
			given |= item.after.allow & ~item.before.allow
		return Preview(len(self.plan), len(changes), len(self.followers()),
		               [self._describe(item) for item in changes[:PREVIEW_EXAMPLES]],
		               dangerous_in(discord.Permissions(given)))

	def _describe(self, item: Change) -> str :
		"""One change in words: "#rules, @Members: deny Send Messages"."""
		changed = item.before.changed(item.after)
		parts = [f"{verb} {', '.join(humanize_permission(name) for name in Overrides.names_of(value))}"
		         for verb, value in (("allow", changed & item.after.allow), ("deny", changed & item.after.deny),
		                             ("neutral", changed & ~(item.after.allow | item.after.deny))) if value]
		return f"{item.channel.mention}, {self._target_name(item.target)}: {'; '.join(parts)}"

	def _target_name(self, target: Target) -> str :
		if target.id == self.guild.id :
			return "everyone"
		found = self.guild.get_role(target.id) if target.kind == ROLE else self.guild.get_member(target.id)
		return safe_name(getattr(found, "display_name", None) or found.name) if found else f"unknown ({target.id})"

	def start(self, *, urgent: bool = False, skip_blocked: bool = False, progress: Progress | None = None) -> "Job" :
		"""Saves the state before, records the change and queues it. Returns at once; `await job.wait()` for the outcome.

		urgent: through the fastlane. skip_blocked: leave out the channels the bot can't change instead of refusing.
		progress: called with a line of text now and then during a big change, and at the end.
		Raises ChangeRefused (nothing happened) or CommitError (it couldn't be recorded, so nothing was changed).
		"""
		asyncio.get_running_loop()  # fails here, before anything is recorded, when not called from the bot's loop
		blocked = {problem.channel.id : problem for problem in self.problems()}
		if not urgent :
			blocked |= {problem.channel.id : problem for problem in self._outdated() if problem.channel.id not in blocked}
		if blocked and (not skip_blocked or len(blocked) == len(self.plan)) :
			raise ChangeRefused(list(blocked.values()))
		outcome = Outcome(self.summary, len(self.plan),
		                  failed=[(problem.channel, problem.reason) for problem in blocked.values()])
		todo = {channel_id : items for channel_id, items in self.plan.items() if channel_id not in blocked}
		if todo :
			snapshot_id = Snapshots.take(self.guild, self.channels_to_save(), Snapshots.PERMISSION_CHANGE)
			outcome.change_id = PermissionChangeTransactions().add(
				self.guild.id, self.run_by, self.kind,
				f"{self.summary}: started on {_count(len(todo), 'channel')}, not finished.", snapshot_id)
			_running.add(outcome.change_id)
		job = Job(self, todo, outcome, urgent, progress)
		job.begin()
		return job

	def channels_to_save(self) -> list[discord.abc.GuildChannel] :
		"""The channels that still exist, and those that follow a category."""
		return [channel for channel in map(self.guild.get_channel, self.plan) if channel] + self.followers()

	def _outdated(self) -> list[Problem] :
		"""Channels changed by someone else since this change was planned: the preview is no longer right."""
		return [Problem(channel, "its permissions changed since the preview, so run it again") for channel in self.channels
		        if any(Overrides.read(channel).get(item.target, Override()) != item.before
		               for item in self.plan[channel.id].values())]


class Job :
	"""A permission change being made. Created by PermissionWriter.start()."""

	def __init__(self, writer: PermissionWriter, plan: dict[int, dict[Target, Change]], outcome: Outcome, urgent: bool,
	             progress: Progress | None) :
		self.writer = writer
		self.guild = writer.guild
		self.plan = plan
		self.outcome = outcome
		self.urgent = urgent
		self.progress = progress
		self.big = len(plan) >= BIG_CHANGE
		# Channels first, then the categories (see the module's docstring).
		categories = [i for i in plan if isinstance(self.guild.get_channel(i), discord.CategoryChannel)]
		self._rounds = deque(ids for ids in ([i for i in plan if i not in categories], categories) if ids)
		self._todo: deque[int] = deque()
		self._workers = 0
		self._told = 0
		self._done = asyncio.Event()
		# Its next turn is in the queue. Not for urgent changes: the fastlane is never emptied.
		self.waiting = False
		_jobs.add(self)

	async def wait(self) -> Outcome :
		"""Waits until every channel is done. Never call it from a queued task."""
		await self._done.wait()
		return self.outcome

	def begin(self) -> None :
		"""Starts the next round, or finishes when there is none."""
		if not self._rounds :
			self._finish()
			return
		self._todo = deque(self._rounds.popleft())
		self._workers = min(URGENT_AT_ONCE if self.urgent else 1, len(self._todo))
		for _ in range(self._workers) :
			self._queue_turn()

	def _queue_turn(self) -> None :
		if self.urgent :
			Queue().fastlane(self._turn())
		else :
			self.waiting = True
			Queue().add(self._turn(), 1 if self.big else 2)

	def stop(self, reason: str) -> None :
		"""Gives up on the channels that aren't done yet."""
		self.waiting = False
		left = [*self._todo, *(channel_id for ids in self._rounds for channel_id in ids)]
		self._todo.clear()
		self._rounds.clear()
		self._workers = 0
		self.outcome.failed += [(next(iter(self.plan[channel_id].values())).channel, reason) for channel_id in left]
		self._finish()

	async def _turn(self) -> None :
		"""One queued task: some channels, then the next turn. Goes on after any failure, a timeout included."""
		self.waiting = False
		try :
			for _ in range(URGENT_TURN if self.urgent else 1) :
				if not self._todo :
					break
				await self._write(self._todo.popleft())
			await self._tell()
		finally :
			if self._todo :
				self._queue_turn()
			else :
				self._workers -= 1
				if not self._workers :
					self.begin()

	async def _write(self, channel_id: int) -> None :
		"""Changes one channel and notes how it went, whatever happens."""
		channel = next(iter(self.plan[channel_id].values())).channel
		problem = "an unexpected error, so check it"
		try :
			problem = await self._write_channel(channel_id)
		except asyncio.CancelledError :
			problem = "it took too long, so check it"
			raise
		except discord.NotFound :
			problem = "the channel or role no longer exists"
		except discord.Forbidden :
			problem = f"Discord doesn't allow {BOT_NAME} to change it"
		except discord.HTTPException as e :
			logging.warning(f"Permission change {self.outcome.change_id} failed in channel {channel_id}: {e}")
			problem = f"Discord gave an error ({e.status}), so check it"
		except Exception as e :
			logging.error(f"Permission change {self.outcome.change_id} failed in channel {channel_id}: {e}", exc_info=True)
		finally :
			if problem :
				self.outcome.failed.append((channel, problem))
			else :
				self.outcome.changed.append(channel_id)

	async def _write_channel(self, channel_id: int) -> str | None :
		"""Returns what's wrong, or None once the channel is as planned."""
		async with _locks.setdefault(channel_id, asyncio.Lock()) :
			channel = self.guild.get_channel(channel_id)
			if channel is None :
				return "the channel no longer exists"
			current, items = Overrides.read(channel), self.plan[channel_id]
			now = {target : current.get(target, Override()) for target in items}
			if all(now[target] == item.after for target, item in items.items()) :
				return None
			# In an emergency the plan wins; otherwise someone else's change made meanwhile is left alone.
			if not self.urgent and any(now[target] not in (item.before, item.after) for target, item in items.items()) :
				return "someone else changed it meanwhile"
			wanted = current | {target : item.after for target, item in items.items()}
			who = f"run by {self.writer.run_by}" if self.writer.run_by else "automatic"
			data = await channel._state.http.edit_channel(channel_id, permission_overwrites=Overrides.payload(wanted),
			                                              reason=f"Permission change ({self.writer.kind}), {who}")
			# Discord's gateway sends the same a moment later. Until then the cache would be behind, and the next write
			# to this channel would put the old overrides back.
			channel._fill_overwrites(data)
			return None

	async def _tell(self) -> None :
		"""A progress line during a big change. A failing progress message never stops the change."""
		done = len(self.outcome.changed) + len(self.outcome.failed)
		if not self.big or done >= self.outcome.total or done - self._told < PROGRESS_EVERY :
			return
		self._told = done
		await self._send_progress(f"Changing permissions: {done} of {self.outcome.total} channels done.")

	async def _send_progress(self, text: str) -> None :
		if self.progress is None :
			return
		try :
			await self.progress(text)
		except Exception as e :
			logging.info(f"Couldn't show the progress of permission change {self.outcome.change_id}: {e}")

	def _finish(self) -> None :
		"""Records and logs the outcome. The row was saved at the start, so a failure here loses nothing."""
		try :
			if self.outcome.change_id is not None :
				PermissionChangeTransactions().set_summary(self.outcome.change_id, self.outcome.text)
				log_permission_change(self.guild, self.writer.run_by, self.outcome.text)
		except Exception as e :
			logging.error(f"Couldn't record the end of permission change {self.outcome.change_id}: {e}", exc_info=True)
		finally :
			_running.discard(self.outcome.change_id)
			_jobs.discard(self)
			self._done.set()
			if self.progress is not None :
				Queue().add(self._send_progress(self.outcome.text), 2)
