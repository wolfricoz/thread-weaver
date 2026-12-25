"""Bringing deleted channels back from a snapshot (runbook item 11-5): /snapshot restore, the button under an anti-nuke
alert, and staff mode (section 17).

	result = await restore(guild, snapshot, run_by)        # raises RestoreError if nothing could be done; result.text

Only deleted channels are made again, with their name, place, settings, overrides and forum tags. A channel that exists is
never touched. Messages, posts and webhooks can't come back, and to Discord it's a new channel with a new ID.

- Nothing comes back twice: each channel is claimed in restored_channels before it's made. If the bot stopped in between,
  the next try first looks for what the last one made. A server has one restore at a time.
- Overrides of roles that no longer exist are left out: Discord doesn't take them. An allow for something the bot can't do
  itself is left out too. A channel with such a deny isn't made, because it would come back more open than it was.
- What this server or Discord has no room for, or no longer allows, is reported; the rest goes on.
- While panic mode is on, the new channels are locked like the others.
- Anti-nuke and the server log skip what the bot does here: it has its own log entry.

Never await restore() in a queued task. Every call to Discord goes through the fastlane, one at a time.
"""
import asyncio
import logging
import weakref
from dataclasses import dataclass, field
from datetime import timedelta

import discord
from sqlalchemy.exc import SQLAlchemyError

from classes.logging import entries
from classes.logging.AuditLogs import RESTORED
from classes.logging.LogRouter import LogCategory, LogRouter
from classes.permissions import Overrides, Temporary
from classes.permissions.Overrides import MEMBER, ROLE, Override
from classes.permissions.Roles import safe_name
from classes.safety import Panic, ServerSnapshots
from classes.safety.Background import urgent
from classes.safety.Lockdown import ENDING, LockdownError
from classes.safety.Snapshots import Snapshot
from classes.staffmode import Settings as StaffMode
from classes.support.PermissionNotice import humanize_permission
from database.transactions.RestoredChannelTransactions import RestoredChannelTransactions

Kind = discord.ChannelType
CREATABLE = {kind.value for kind in (Kind.text, Kind.voice, Kind.category, Kind.news, Kind.stage_voice, Kind.forum,
                                     Kind.media)}
NEEDED = ("manage_channels", "manage_roles")
MAX_CHANNELS, MAX_IN_CATEGORY = 500, 50
FULL_SERVER = 30013  # Discord's error for too many channels
REQUIRE_TAG = 1 << 4
# How far this computer's clock can be ahead of Discord's.
CLOCKS = timedelta(minutes=1)
# Seconds to wait until Discord told about the new channels.
SETTLE = 5
SHOWN = 15

_turns: weakref.WeakValueDictionary[int, asyncio.Lock] = weakref.WeakValueDictionary()


class RestoreError(Exception) :
	"""Why nothing was restored. The message is for staff."""


@dataclass
class Restored :
	"""How a restore went."""
	made: list[int] = field(default_factory=list)
	# Name, and why it isn't back.
	failed: list[tuple[str, str]] = field(default_factory=list)
	# Channels that came back without something, and what else staff should know.
	notes: list[str] = field(default_factory=list)

	@property
	def text(self) -> str :
		lines = [f"Restored {_count(len(self.made))}" + (f": {_some([f'<#{i}>' for i in self.made])}." if self.made else ".")]
		if self.failed :
			lines.append(f"❗ {_count(len(self.failed))} couldn't be restored:")
			lines += _some([f"- **{safe_name(name)}**: {why}" for name, why in self.failed], None)
		lines += _some([f"- {note}" for note in self.notes], None)
		if self.made :
			lines.append("Their messages are gone, and settings that used the old channels have to be set again: "
			             "`/config permissioncheck` shows which.")
		return "\n".join(lines)


def _count(number: int) -> str :
	return f"{number} channel{'' if number == 1 else 's'}"


def _some(items: list[str], between: str | None = ", ") -> str | list[str] :
	shown = items[:SHOWN] + ([f"… and {len(items) - SHOWN} more"] if len(items) > SHOWN else [])
	return shown if between is None else between.join(shown)


def refusal(guild: discord.Guild) -> str | None :
	"""Why nothing can be restored now, or None."""
	if guild.unavailable or guild.me is None :
		return "Discord isn't giving me this server's channels right now. Try again in a few minutes."
	if missing := [name for name in NEEDED if not getattr(guild.me.guild_permissions, name)] :
		return f"I need {' and '.join(f'**{humanize_permission(name)}**' for name in missing)} on the server to restore channels."
	return None


def fitted(guild: discord.Guild, snapshot: Snapshot, channel_id: int) -> tuple[Overrides.ChannelOverrides, list[str]] :
	"""The channel's overrides that can be set now, and the permissions it denies that the bot can't deny. Discord: only
	what a bot may do itself, and Manage Permissions only with Administrator.

	The Staff mode role is left out of that: a protected channel (17-6) denies it Manage Permissions, and would otherwise
	never come back. The channel is made without that part, and Protected.sweep() adds it within a minute."""
	mine = guild.me.guild_permissions
	held = ~0 if mine.administrator else mine.value & ~Overrides.bits("manage_roles")
	found, lacking = {}, 0
	saved = Temporary.without_ended(guild.id, channel_id, snapshot.overrides(channel_id), snapshot.taken_at)
	for target, override in saved.items() :
		if target.kind != MEMBER and guild.get_role(target.id) is None :
			continue
		if target.id == StaffMode.role_id(guild.id) :
			override = Override(override.allow, override.deny & held)
		lacking |= override.deny & ~held
		if fitting := Override(override.allow & held, override.deny) :
			found[target] = fitting
	return found, Overrides.names_of(lacking)


async def restore(guild: discord.Guild, snapshot: Snapshot, run_by: int | None = None) -> Restored :
	"""Makes the channels again that were in this snapshot and are gone. `run_by` is a staff member's ID, or None if the bot
	does it by itself. Whoever asks for it needs the scope `safety.channels`. Raises RestoreError."""
	turn = _turns.setdefault(guild.id, asyncio.Lock())
	if turn.locked() :
		raise RestoreError("Channels are being restored already. Wait until that is done.")
	async with turn :
		if why := refusal(guild) :
			raise RestoreError(why)
		try :
			work = _Work(guild, snapshot, run_by)
			await work.run()
		except SQLAlchemyError as e :
			logging.error(f"Snapshots: a restore in {guild.id} stopped: {type(e).__name__}")
			raise RestoreError("I couldn't read or save which channels are back, so I stopped. Try again in a moment; what is "
			                   "back already won't come twice.") from None
		if work.result.made :
			await _lock_again(guild, work.result, run_by)
		if work.result.made or work.result.failed :
			LogRouter.post(guild, LogCategory.MODERATION, entries.channels_restored(
				run_by, work.result.made, len(work.result.failed)))
		return work.result


async def _lock_again(guild: discord.Guild, result: Restored, run_by: int | None) -> None :
	"""Panic mode locks every channel, so also the ones that are back."""
	row = Panic.state(guild.id)
	if row is None or row.state == ENDING :
		return
	for _ in range(SETTLE * 10) :
		if all(guild.get_channel(channel_id) for channel_id in result.made) :
			break
		await asyncio.sleep(0.1)
	try :
		await Panic.on(guild, run_by)
		result.notes.append("Panic mode is on, so I locked them too. `/panic off` opens them.")
	except LockdownError :
		result.notes.append("❗ Panic mode is on, but I couldn't lock them. Run `/panic on` again.")


class _Work :
	"""One restore: its channels, one after the other."""

	def __init__(self, guild: discord.Guild, snapshot: Snapshot, run_by: int | None) :
		self.guild, self.snapshot = guild, snapshot
		self.store = RestoredChannelTransactions()
		self.result = Restored()
		who = f"asked by {run_by}" if run_by else "automatic"
		self.reason = f"{RESTORED} of {snapshot.taken_at:%Y-%m-%d %H:%M} UTC, {who}"
		self.count = len(guild.channels)
		self.inside: dict[int, int] = {}
		for channel in guild.channels :
			if channel.category_id :
				self.inside[channel.category_id] = self.inside.get(channel.category_id, 0) + 1

	async def run(self) -> None :
		self._finish_last_time()
		for saved in ServerSnapshots.deleted(self.guild, self.snapshot) :
			if self.count >= MAX_CHANNELS :
				self.result.failed.append((saved["name"], f"the server has {MAX_CHANNELS} channels, the most Discord allows"))
				continue
			try :
				why = await self._bring_back(saved)
			except SQLAlchemyError :
				raise
			except Exception as e :
				logging.error(f"Snapshots: channel {saved['id']} in {self.guild.id} failed: {type(e).__name__}", exc_info=True)
				why = "something went wrong. Run it again to try once more"
			if why :
				self.result.failed.append((saved["name"], why))

	def _finish_last_time(self) -> None :
		"""Claims without a channel: the bot stopped, or Discord didn't answer, while one was made. If it's there, it counts."""
		claims = self.store.unfinished(self.guild.id)
		known = set(self.store.for_server(self.guild.id).values())
		for claim in claims :
			saved = self.snapshot.channels.get(claim.old_channel_id)
			if saved is None :
				continue
			found = next((channel for channel in self.guild.channels if channel.id not in known
			              and channel.name == saved["name"] and channel.created_at >= claim.started_at - CLOCKS
			              and channel.type.value in (saved["type"], self._type(saved))), None)
			if found :
				known.add(found.id)
				self.store.finish(claim.old_channel_id, found.id)

	def _type(self, saved: dict) -> int :
		"""Only a Community server can have announcement channels. As a text channel it has everything else."""
		if saved["type"] == Kind.news.value and "COMMUNITY" not in self.guild.features :
			return Kind.text.value
		return saved["type"]

	async def _bring_back(self, saved: dict) -> str | None :
		"""Makes one channel. Returns why not, or None."""
		if saved["type"] not in CREATABLE :
			return "I can't make this kind of channel"
		overrides, lacking = fitted(self.guild, self.snapshot, saved["id"])
		if lacking :
			return (f"it denies something I can't set: {', '.join(humanize_permission(name) for name in lacking)}. Give me that "
			        f"permission, or it would come back more open than it was")
		parent = self._parent(saved)
		self.store.claim(self.guild.id, saved["id"])
		try :
			new_id = await self._make_or_basic(saved, parent, overrides)
		except discord.HTTPException as e :
			return self._refused(saved, e)
		except TimeoutError :
			return "Discord took too long. Run it again in a minute: if it was made after all, I'll see that"
		self.store.finish(saved["id"], new_id)
		self.result.made.append(new_id)
		self.count += 1
		if parent :
			self.inside[parent] = self.inside.get(parent, 0) + 1
		await self._afterwards(saved, new_id, parent)
		return None

	async def _make_or_basic(self, saved: dict, parent: int | None, overrides: Overrides.ChannelOverrides) -> int :
		"""One setting that Discord no longer takes shouldn't cost the whole channel, so then it's made with the least."""
		full = self._options(saved, parent, overrides)
		try :
			return await self._make(saved, full)
		except discord.HTTPException as e :
			if e.status != 400 or e.code == FULL_SERVER :
				raise
		basic = {key : full[key] for key in ("name", "parent_id", "position", "nsfw") if key in full}
		here = {target : override for target, override in overrides.items()
		        if target.kind == ROLE or self.guild.get_member(target.id)}
		new_id = await self._make(saved, basic | {"permission_overwrites" : Overrides.payload(here)})
		self.result.notes.append(f"<#{new_id}> came back without some of its settings: Discord didn't accept them.")
		return new_id

	async def _make(self, saved: dict, options: dict) -> int :
		data = await urgent(self.guild._state.http.create_channel(self.guild.id, self._type(saved), reason=self.reason, **options))
		ServerSnapshots.made(int(data["id"]))
		return int(data["id"])

	def _refused(self, saved: dict, error: discord.HTTPException) -> str :
		"""Discord said no. After an error on its side the channel can exist after all, so then the claim stays."""
		if error.status < 500 :
			self.store.release(saved["id"])
		logging.warning(f"Snapshots: channel {saved['id']} in {self.guild.id} was refused: {error.status}, {error.code}")
		if error.code == FULL_SERVER :
			self.count = MAX_CHANNELS  # no need to try the others
			return f"the server has {MAX_CHANNELS} channels, the most Discord allows"
		if isinstance(error, discord.Forbidden) :
			return "Discord doesn't let me make it. Check my permissions"
		if saved["type"] in (Kind.forum.value, Kind.media.value, Kind.stage_voice.value) and error.status == 400 :
			return "Discord refused it. This kind of channel may need **Community** switched on in the server's settings"
		return f"Discord gave an error ({error.status})"

	def _parent(self, saved: dict) -> int | None :
		"""Its category, or what that was restored as."""
		if not saved["category"] :
			return None
		parent = ServerSnapshots.now_at(self.guild, saved["category"], self.store.for_server(self.guild.id))
		return parent if parent and self.inside.get(parent, 0) < MAX_IN_CATEGORY else None

	def _options(self, saved: dict, parent: int | None, overrides: Overrides.ChannelOverrides) -> dict :
		options = {"name" : saved["name"], "parent_id" : parent, "position" : saved["position"],
		           "permission_overwrites" : Overrides.payload(overrides), **saved.get("settings", {})}
		if "bitrate" in options :
			options["bitrate"] = min(options["bitrate"], int(self.guild.bitrate_limit))
		if saved.get("tags") :
			options["available_tags"] = [self._emoji({key : value for key, value in tag.items() if key != "id"})
			                             for tag in saved["tags"]]
		if "default_reaction_emoji" in options :
			reaction = self._emoji(options.pop("default_reaction_emoji"))
			if reaction["emoji_id"] or reaction["emoji_name"] :
				options["default_reaction_emoji"] = reaction
		return options

	def _emoji(self, holder: dict) -> dict :
		"""Without the server's own emoji if that is gone."""
		emoji_id = holder.get("emoji_id")
		if emoji_id and self.guild.get_emoji(int(emoji_id)) is None :
			return holder | {"emoji_id" : None, "emoji_name" : None}
		return holder

	async def _afterwards(self, saved: dict, new_id: int, parent: int | None) -> None :
		"""What can't be set while making it, and what staff should know."""
		if saved["category"] and parent is None :
			self.result.notes.append(f"<#{new_id}> isn't in its category: that isn't there, or it's full.")
		if self._type(saved) != saved["type"] :
			self.result.notes.append(f"<#{new_id}> is now a text channel: announcement channels need **Community**.")
		if saved.get("require_tag") :
			try :
				await urgent(self.guild._state.http.edit_channel(new_id, flags=REQUIRE_TAG, reason=self.reason))
			except (discord.HTTPException, TimeoutError) :
				self.result.notes.append(f"<#{new_id}> no longer asks for a tag on every post.")
