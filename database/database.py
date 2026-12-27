# python
import json
import os
from datetime import date, datetime, time
from typing import List

import pymysql
from sqlalchemy import BigInteger, Boolean, Date, DateTime, ForeignKey, Index, Integer, LargeBinary, String, Text, Time, UniqueConstraint, VARCHAR, \
	create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Mapped, close_all_sessions, mapped_column, relationship, sessionmaker
from sqlalchemy.pool import NullPool
from sqlalchemy.sql import false as sa_false, func
from sqlalchemy_utils import create_database, database_exists

from data.env.loader import env, load_environment

load_environment()

pymysql.install_as_MySQLdb()

engine = create_engine(
	f"{env('DB_TYPE', 'mysql')}://{env('DB_USER', 'username')}:{env('DB_PASSWORD', 'password')}@{env('DB_HOST', '127.0.0.1')}:{env('DB_PORT', '3306')}/{env('DB_NAME', 'template')}",
	poolclass=NullPool,
	hide_parameters=True)  # an error is logged and sent to Sentry, and the values can be what members wrote


@event.listens_for(engine, "handle_error")
def _shorten_error(context) -> None :
	"""Keeps only the first line of the database's own message. The lines after it quote the row or the query, and so
	what members wrote."""
	for error in (context.original_exception, context.sqlalchemy_exception) :
		if error is not None and error.args :
			error.args = (str(error.args[0]).split("\n")[0], *error.args[1 :])


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
if not database_exists(engine.url) :
	create_database(engine.url)

conn = engine.connect()


class Base(DeclarativeBase) :
	pass


class Config(Base) :
	__tablename__ = "config"
	id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
	guild: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	key: Mapped[str] = mapped_column(String(512))
	value: Mapped[str] = mapped_column(String(1980))


class Servers(Base) :
	__tablename__ = "servers"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	owner: Mapped[str] = mapped_column(String(1024))
	name: Mapped[str] = mapped_column(String(1024))
	member_count: Mapped[int] = mapped_column(BigInteger)
	hidden: Mapped[bool] = mapped_column(Boolean, default=False)
	invite: Mapped[str] = mapped_column(String(256), default="")
	updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=None, nullable=True)
	active: Mapped[bool] = mapped_column(Boolean, default=True)
	premium: Mapped[DateTime] = mapped_column(DateTime(timezone=True), nullable=True, default=None)
	owner_id: Mapped[int] = mapped_column(BigInteger, nullable=True)
	forums: Mapped[List["Forums"]] = relationship("Forums", back_populates="server", cascade="all, delete-orphan")

	def __int__(self) :
		return self.id


class Forums(Base) :
	__tablename__ = "forums"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	name: Mapped[str] = mapped_column(String(1024))
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
	server: Mapped["Servers"] = relationship("Servers", back_populates="forums")
	minimum_characters: Mapped[int] = mapped_column(BigInteger, default=0)
	duplicates: Mapped[bool] = mapped_column(Boolean, default=True)
	reminder: Mapped[str] = mapped_column(String(2000), nullable=True)
	# Solved workflow (section 02): the tag solved posts get, and whether they are locked when they close.
	solved_tag_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	lock_on_solve: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
	# Nudge ladder (section 02): the days before each step, counted from the step before it.
	stale_tag_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	nudge_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=sa_false())
	nudge_ask_days: Mapped[int] = mapped_column(BigInteger, default=3, server_default="3")
	nudge_stale_days: Mapped[int] = mapped_column(BigInteger, default=4, server_default="4")
	nudge_close_days: Mapped[int] = mapped_column(BigInteger, default=7, server_default="7")
	# Reply-time alerts (section 02, premium): hours until a post without a staff reply is late (None: off), and
	# since when; older posts don't count.
	sla_hours: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	sla_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	patterns: Mapped[List["ForumPatterns"]] = relationship("ForumPatterns", back_populates="forum",
	                                                       cascade="all, delete-orphan")
	cleanup: Mapped[List["ForumCleanup"]] = relationship("ForumCleanup", back_populates="forum",
	                                                       cascade="all, delete-orphan", lazy="joined")


class ForumPatterns(Base) :
	__tablename__ = "forum_patterns"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	name: Mapped[str] = mapped_column(String(256))
	forum_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("forums.id", ondelete="CASCADE"))
	action: Mapped[str] = mapped_column(String(100))
	pattern: Mapped[str] = mapped_column(String(1000))
	forum: Mapped["Forums"] = relationship("Forums", back_populates="patterns")


class ForumCleanup(Base) :
	__tablename__ = "forum_cleanup"

	# Add primary_key=True here
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

	forum_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("forums.id", ondelete="CASCADE"), unique=False)
	key: Mapped[str] = mapped_column(String(100), unique=False)
	days: Mapped[int] = mapped_column(BigInteger, nullable=True, default=0)
	extra: Mapped[str] = mapped_column(Text, nullable=True)

	forum: Mapped["Forums"] = relationship("Forums", back_populates="cleanup")

	__table_args__ = (
		UniqueConstraint("forum_id", "key", name="forum_cleanup_forum_id_key_unique"),
	)


class ForumThreads(Base) :
	"""One row per forum post the bot tracks: its owner, state and companion message (section 02)."""
	__tablename__ = "forum_threads"
	thread_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	# Cascades with the server, so the 30-day server purge also removes its posts.
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	forum_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# The member who owns the post now: the author, or whoever it was handed over to.
	owner_id: Mapped[int] = mapped_column(BigInteger)
	companion_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	solved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	solved_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	nudge_stage: Mapped[int] = mapped_column(BigInteger, default=0)
	nudged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	form_filled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
	staff_locked: Mapped[bool] = mapped_column(Boolean, default=False)
	# Closed on purpose (solved, by its owner, by a rule), so the hourly restore of archived posts leaves it alone.
	closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	first_staff_reply_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	sla_alerted: Mapped[bool] = mapped_column(Boolean, default=False)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	# When the post was deleted on Discord, or when the bot found out; the row goes 180 days later. And when the bot last
	# asked Discord whether it still exists (classes/discordcontrollers/forum/DeletedPosts.py).
	deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ForumSolveCredits(Base) :
	"""Who helped solve a forum post, as picked by whoever marked it solved (section 02)."""
	__tablename__ = "forum_solve_credits"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	thread_id: Mapped[int] = mapped_column(BigInteger, index=True)
	helper_id: Mapped[int] = mapped_column(BigInteger, index=True)
	credited_by: Mapped[int] = mapped_column(BigInteger)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ForumTagRules(Base) :
	"""A forum's tag rule: require, forbid, autotag or alert (section 02)."""
	__tablename__ = "forum_tag_rules"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	forum_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("forums.id", ondelete="CASCADE"), index=True)
	rule_type: Mapped[str] = mapped_column(String(20))
	# Comma-separated tag ids: the combination (forbid), or the one tag (autotag, alert). Empty for require.
	tags: Mapped[str] = mapped_column(String(200), default="")
	minimum: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	pattern: Mapped[str | None] = mapped_column(String(1000), nullable=True)
	alert_role: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	alert_channel: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# Minutes between two alerts of this rule.
	cooldown: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	last_alert_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ForumTemplates(Base) :
	"""One question of a forum's form (section 02, post templates)."""
	__tablename__ = "forum_templates"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	forum_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("forums.id", ondelete="CASCADE"), index=True)
	position: Mapped[int] = mapped_column(BigInteger)
	question: Mapped[str] = mapped_column(String(100))
	required: Mapped[bool] = mapped_column(Boolean, default=True)


class KeepAlive(Base) :
	"""A thread, or a channel with all its threads, that the bot keeps open (section 02)."""
	__tablename__ = "keep_alive"
	target_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	is_channel: Mapped[bool] = mapped_column(Boolean, default=False)
	added_by: Mapped[int] = mapped_column(BigInteger)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StaffGroups(Base) :
	"""A role and its staff group: what it may do with the bot, and where (section 03)."""
	__tablename__ = "staff_groups"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# moderator, senior or admin (classes/kernel/StaffScopes.py). Roles in one group share the next two columns.
	group_name: Mapped[str] = mapped_column(String(32))
	role_id: Mapped[int] = mapped_column(BigInteger)
	# Comma-separated scope names the group may use.
	commands: Mapped[str] = mapped_column(Text, default="")
	# Comma-separated channel and category ids. NULL means everywhere; an empty value means nowhere.
	channels: Mapped[str | None] = mapped_column(Text, nullable=True)

	__table_args__ = (UniqueConstraint("server_id", "role_id", name="staff_groups_server_id_role_id_unique"),)


class ModCaseCounters(Base) :
	"""The last case number a server used, so numbers are unique and never used twice (section 03)."""
	__tablename__ = "mod_case_counters"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True,
	                                       autoincrement=False)
	last_number: Mapped[int] = mapped_column(BigInteger)


class ModCases(Base) :
	"""A warning, timeout, kick or note about a member (classes/moderation/Cases.py, section 03)."""
	__tablename__ = "mod_cases"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	# The number staff see: #1, #2 ... per server.
	number: Mapped[int] = mapped_column(BigInteger)
	# CaseType and CaseSource (data/enums/Cases.py).
	type: Mapped[str] = mapped_column(String(20))
	source: Mapped[str] = mapped_column(String(20))
	member_id: Mapped[int] = mapped_column(BigInteger)
	# None for an automatic case.
	moderator_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	reason: Mapped[str | None] = mapped_column(Text, nullable=True)
	# Links, names of files in the moderation log, or a ticket number; one per line.
	evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
	# Seconds, for a timeout.
	duration: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

	__table_args__ = (UniqueConstraint("server_id", "number", name="mod_cases_server_id_number_unique"),
	                  Index("ix_mod_cases_member_id_server_id", "member_id", "server_id"))

	@property
	def automatic(self) -> bool :
		return self.moderator_id is None


class ModCaseEdits(Base) :
	"""A reason a case had before someone changed it (section 03)."""
	__tablename__ = "mod_case_edits"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	case_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("mod_cases.id", ondelete="CASCADE"), index=True)
	editor_id: Mapped[int] = mapped_column(BigInteger)
	old_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
	edited_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EscalationSteps(Base) :
	"""What happens to a member at a number of points (classes/moderation/Escalation.py, section 03)."""
	__tablename__ = "escalation_steps"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	points: Mapped[int] = mapped_column(BigInteger)
	# timeout or kick (CaseType), and the timeout's length in seconds.
	action: Mapped[str] = mapped_column(String(20))
	duration: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

	__table_args__ = (UniqueConstraint("server_id", "points", name="escalation_steps_server_id_points_unique"),)


class ScheduledActions(Base) :
	"""An action due at a time (classes/kernel/Scheduler.py). Survives restarts; removed once it has run."""
	__tablename__ = "scheduled_actions"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	# Cascades with the server, so the 30-day server purge also removes its pending actions.
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	kind: Mapped[str] = mapped_column(String(100))
	target_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
	# JSON, written and read by the Scheduler.
	details: Mapped[str | None] = mapped_column(Text, nullable=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChannelSnapshots(Base) :
	"""Channels as they were at a moment, with overrides and forum tags (classes/safety/Snapshots.py)."""
	__tablename__ = "channel_snapshots"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	taken_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
	reason: Mapped[str] = mapped_column(String(32))
	# Compressed JSON, written and read by Snapshots.py. Overrides can name single members.
	data: Mapped[bytes] = mapped_column(LargeBinary)


class PermissionChanges(Base) :
	"""A permission change the bot made, saved before it starts (classes/permissions/Writer.py)."""
	__tablename__ = "permission_changes"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# The staff member who ran it; None when the bot did it by itself (panic mode after a raid).
	run_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	kind: Mapped[str] = mapped_column(String(20))
	summary: Mapped[str] = mapped_column(Text)
	# The channels as they were before the change.
	snapshot_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("channel_snapshots.id", ondelete="SET NULL"),
	                                                nullable=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
	undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PermissionTemplates(Base) :
	"""A server's own permission template. The built-in ones are in classes/permissions/Templates.py."""
	__tablename__ = "permission_templates"
	__table_args__ = (UniqueConstraint("server_id", "name"),)
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	name: Mapped[str] = mapped_column(String(32))
	# JSON, written and read by Templates.py: per everyone / the staff roles / a role, the allow and deny numbers.
	overwrites: Mapped[str] = mapped_column(Text)
	created_by: Mapped[int] = mapped_column(BigInteger)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AfkStatus(Base) :
	"""A member who is away (classes/utility/Afk.py). Deleted when they're back or leave the server."""
	__tablename__ = "afk_status"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True)
	user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	message: Mapped[str] = mapped_column(String(200), default="")
	since: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	# JSON: [channel id, message id] of the messages that mentioned them, at most 20.
	missed: Mapped[str] = mapped_column(Text, default="[]")
	# Whether the bot put [AFK] in front of their nickname, or was about to.
	nickname_changed: Mapped[bool] = mapped_column(Boolean, default=False)


class RolePanels(Base) :
	"""A role panel: a message with buttons or a dropdown where members pick roles (section 05)."""
	__tablename__ = "role_panels"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# Where it's posted, or will be. The message is empty until it's posted.
	channel_id: Mapped[int] = mapped_column(BigInteger)
	message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	title: Mapped[str] = mapped_column(String(200))
	description: Mapped[str] = mapped_column(Text, default="")
	# The values are in classes/roles/RolePicks.py.
	style: Mapped[str] = mapped_column(String(20))
	mode: Mapped[str] = mapped_column(String(20))
	# Only in the mode "max".
	max_roles: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# Members need this role to use the panel, in any mode.
	required_role_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# The staff member who made it, who hears about it when a role on it no longer works.
	created_by: Mapped[int] = mapped_column(BigInteger)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RolePanelOptions(Base) :
	"""One role on a role panel, and what its button or menu line looks like (section 05)."""
	__tablename__ = "role_panel_options"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	panel_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("role_panels.id", ondelete="CASCADE"), index=True)
	role_id: Mapped[int] = mapped_column(BigInteger, index=True)
	label: Mapped[str] = mapped_column(String(80))
	emoji: Mapped[str | None] = mapped_column(String(100), nullable=True)
	description: Mapped[str | None] = mapped_column(String(100), nullable=True)
	# From 1, without gaps.
	position: Mapped[int] = mapped_column(BigInteger)

	__table_args__ = (UniqueConstraint("panel_id", "role_id", name="role_panel_options_panel_id_role_id_unique"),)


class SavedEmbeds(Base) :
	"""An embed staff saved by name, to post or to use in other features (section 06)."""
	__tablename__ = "saved_embeds"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	name: Mapped[str] = mapped_column(String(50))
	# JSON in Discord's shape, checked by classes/automation/Embeds.py.
	embed: Mapped[str] = mapped_column(Text)
	# The staff member; None from the dashboard, or after their data was removed.
	created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

	__table_args__ = (UniqueConstraint("server_id", "name", name="saved_embeds_server_id_name_unique"),)

	@property
	def data(self) -> dict :
		return json.loads(self.embed)


class Autoresponders(Base) :
	"""A message the bot answers by itself: what to look for, where, and the answer (section 06)."""
	__tablename__ = "autoresponders"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	name: Mapped[str] = mapped_column(String(50))
	match_type: Mapped[str] = mapped_column(String(20))
	pattern: Mapped[str] = mapped_column(String(1000))
	# Comma-separated ids it's limited to. Empty: everywhere, everyone.
	channels: Mapped[str] = mapped_column(Text, default="")
	roles: Mapped[str] = mapped_column(Text, default="")
	reply: Mapped[str | None] = mapped_column(Text, nullable=True)
	embed_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("saved_embeds.id", ondelete="SET NULL"),
	                                             nullable=True)
	# Seconds between two answers.
	cooldown: Mapped[int] = mapped_column(BigInteger, default=30)
	enabled: Mapped[bool] = mapped_column(Boolean, default=True)

	__table_args__ = (UniqueConstraint("server_id", "name", name="autoresponders_server_id_name_unique"),)

	@property
	def channel_ids(self) -> list[int] :
		return [int(i) for i in self.channels.split(",") if i]

	@property
	def role_ids(self) -> list[int] :
		return [int(i) for i in self.roles.split(",") if i]


class Tags(Base) :
	"""A text or embed members post with /tag (section 06)."""
	__tablename__ = "tags"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	name: Mapped[str] = mapped_column(String(50))
	text: Mapped[str | None] = mapped_column(Text, nullable=True)
	embed_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("saved_embeds.id", ondelete="SET NULL"),
	                                             nullable=True)
	# The staff member; None after their data was removed.
	created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

	__table_args__ = (UniqueConstraint("server_id", "name", name="tags_server_id_name_unique"),)


class DailyCounters(Base) :
	"""How often something happened on a server on one day (classes/analytics/Counters.py). No member IDs."""
	__tablename__ = "daily_counters"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	# In UTC.
	day: Mapped[date] = mapped_column(Date)
	metric: Mapped[str] = mapped_column(String(32))
	# What the number is split by: a channel ID or an hour of the week. Empty if it isn't split.
	dimension: Mapped[str] = mapped_column(String(32), default="")
	value: Mapped[int] = mapped_column(BigInteger, default=0)

	__table_args__ = (UniqueConstraint("server_id", "day", "metric", "dimension", name="daily_counters_unique"),)


class Boosts(Base) :
	"""A member's boost of a server (classes/boosts/Tracking.py). Kept for 90 days after it ended."""
	__tablename__ = "boosts"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	member_id: Mapped[int] = mapped_column(BigInteger, index=True)
	started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
	# Empty while the member boosts.
	ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	# Filled in when it ended because the member left the server.
	left_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

	# One open boost per member.
	__table_args__ = (Index("boosts_open_unique", "server_id", "member_id", unique=True,
	                        postgresql_where=text("ended_at IS NULL")),)


class CountingChannels(Base) :
	"""A channel where members count together (section 08)."""
	__tablename__ = "counting_channels"
	channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# The last number that counted, who sent it and in which message. Nobody and none after a reset.
	current: Mapped[int] = mapped_column(BigInteger, default=0)
	last_counter_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	last_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	high_score: Mapped[int] = mapped_column(BigInteger, default=0)
	high_score_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	# What a wrong number does: the values are in classes/engagement/Counting.py.
	mode: Mapped[str] = mapped_column(String(20))
	# Given for 24 hours to whoever ruins the count.
	ruined_role_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class Suggestions(Base) :
	"""A post in the suggestions forum (section 08)."""
	__tablename__ = "suggestions"
	thread_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	forum_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# Who made the post; 0 after their data was removed.
	author_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# The values are in data/enums/Suggestions.py.
	status: Mapped[str] = mapped_column(String(20), default="pending")
	decided_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# What staff wrote with the decision; it's also in the post.
	reason: Mapped[str | None] = mapped_column(Text, nullable=True)
	decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	# The bot's message with the voting buttons.
	vote_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class SuggestionVotes(Base) :
	"""One member's vote on a suggestion (section 08)."""
	__tablename__ = "suggestion_votes"
	thread_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("suggestions.thread_id", ondelete="CASCADE"),
	                                       primary_key=True, autoincrement=False)
	user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False, index=True)
	up: Mapped[bool] = mapped_column(Boolean)


class StarboardEntries(Base) :
	"""A message that was copied to the starboard (section 08). Ids only: the content is on Discord."""
	__tablename__ = "starboard_entries"
	message_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# Where the message is, and for one in a thread or forum post also the channel that is in.
	channel_id: Mapped[int] = mapped_column(BigInteger, index=True)
	parent_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
	# Who wrote it; 0 after their data was removed, until the copy is gone too.
	author_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# The copy. Its channel is kept, because the server can pick another starboard.
	starboard_channel_id: Mapped[int] = mapped_column(BigInteger, index=True)
	starboard_message_id: Mapped[int] = mapped_column(BigInteger)
	stars: Mapped[int] = mapped_column(BigInteger)


class AutomodRules(Base) :
	"""One automod rule of a server (classes/automod/Rules.py, section 03)."""
	__tablename__ = "automod_rules"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# A kind from classes/automod/rules, and its settings as JSON.
	rule_type: Mapped[str] = mapped_column(String(30))
	settings: Mapped[str] = mapped_column(Text, default="{}")
	# Action (data/enums/AutoMod.py), and a timeout's length in seconds.
	action: Mapped[str] = mapped_column(String(20))
	duration: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# Comma-separated ids the rule skips.
	exempt_roles: Mapped[str] = mapped_column(Text, default="")
	exempt_channels: Mapped[str] = mapped_column(Text, default="")
	enabled: Mapped[bool] = mapped_column(Boolean, default=True)

	@property
	def role_ids(self) -> list[int] :
		return [int(i) for i in self.exempt_roles.split(",") if i]

	@property
	def channel_ids(self) -> list[int] :
		return [int(i) for i in self.exempt_channels.split(",") if i]


class AutomodInfractions(Base) :
	"""A member broke an automod rule. Never what they wrote (classes/automod/Infractions.py, section 03)."""
	__tablename__ = "automod_infractions"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	member_id: Mapped[int] = mapped_column(BigInteger)
	# None for a forum's own checks, and once the rule is gone. The type stays.
	rule_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("automod_rules.id", ondelete="SET NULL"),
	                                            nullable=True, index=True)
	rule_type: Mapped[str] = mapped_column(String(30))
	# What was really done: Action (data/enums/AutoMod.py).
	action: Mapped[str] = mapped_column(String(20))
	channel_id: Mapped[int] = mapped_column(BigInteger)
	# Kept for as long as the case, and gone with it.
	case_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("mod_cases.id", ondelete="CASCADE"),
	                                            nullable=True, index=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

	__table_args__ = (Index("ix_automod_infractions_member_id_server_id", "member_id", "server_id"),
	                  Index("ix_automod_infractions_server_id_created_at", "server_id", "created_at"))


class Lockdowns(Base) :
	"""Panic mode or raid protection that is on for a server (classes/safety/Lockdown.py)."""
	__tablename__ = "lockdowns"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True)
	reason: Mapped[str] = mapped_column(String(20), primary_key=True)
	# What switched it on: staff, anti-nuke or raid detection. Never who.
	cause: Mapped[str] = mapped_column(String(20))
	# starting, on or ending: what to finish after a restart.
	state: Mapped[str] = mapped_column(String(10))
	# Whether the bot paused the invites for this, so it resumes only what it paused.
	invites_paused: Mapped[bool] = mapped_column(Boolean, default=False)
	started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class LockdownSnapshots(Base) :
	"""A locked channel's overrides from before the lock, until it's restored (classes/safety/Lockdown.py)."""
	__tablename__ = "lockdown_snapshots"
	__table_args__ = (UniqueConstraint("server_id", "channel_id", "reason", name="lockdown_snapshots_channel_unique"),)
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	channel_id: Mapped[int] = mapped_column(BigInteger)
	# panic, raid, lock or schedule. A channel locked for two reasons has two rows with the same overrides.
	reason: Mapped[str] = mapped_column(String(20))
	state: Mapped[str] = mapped_column(String(10))
	# JSON, as Discord takes them. Overrides can name single members.
	overwrites: Mapped[str] = mapped_column(Text)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AntiNukeTrusted(Base) :
	"""A member or bot that anti-nuke ignores (classes/safety/AntiNuke.py). Only the owner adds them."""
	__tablename__ = "antinuke_trusted"
	__table_args__ = (UniqueConstraint("server_id", "user_id", name="antinuke_trusted_user_unique"),)
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	user_id: Mapped[int] = mapped_column(BigInteger, index=True)
	added_by: Mapped[int] = mapped_column(BigInteger)
	added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AntiNukeQuarantine(Base) :
	"""The roles anti-nuke took from someone, until staff give them back."""
	__tablename__ = "antinuke_quarantine"
	__table_args__ = (UniqueConstraint("server_id", "member_id", name="antinuke_quarantine_member_unique"),)
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	member_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# Role ids, with commas between them.
	roles: Mapped[str] = mapped_column(Text)
	# The threat, such as channel_delete.
	reason: Mapped[str] = mapped_column(String(30))
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TicketPanels(Base) :
	"""A message with a button for each kind of ticket (section 07)."""
	__tablename__ = "ticket_panels"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# Where it's posted, or will be. The message is empty until it's posted.
	channel_id: Mapped[int] = mapped_column(BigInteger)
	message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	text: Mapped[str | None] = mapped_column(Text, nullable=True)
	embed_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("saved_embeds.id", ondelete="SET NULL"),
	                                             nullable=True)


class TicketTypes(Base) :
	"""A kind of ticket: its button, who handles it and where its threads go (section 07)."""
	__tablename__ = "ticket_types"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# Only modmail can do without a panel: members open it with a DM.
	panel_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ticket_panels.id", ondelete="SET NULL"),
	                                             nullable=True, index=True)
	name: Mapped[str] = mapped_column(String(40))
	emoji: Mapped[str | None] = mapped_column(String(100), nullable=True)
	staff_role_id: Mapped[int] = mapped_column(BigInteger)
	# "thread" (private) or "forum" (classes/tickets/Panels.py); it follows from the channel.
	mode: Mapped[str] = mapped_column(String(20))
	parent_id: Mapped[int] = mapped_column(BigInteger)
	# JSON: up to 5 of {"question": ..., "required": ...}.
	form: Mapped[str] = mapped_column(Text, default="[]")
	opening_message: Mapped[str | None] = mapped_column(Text, nullable=True)
	# Modmail: the member is reached by DM and never sees the thread.
	contact: Mapped[bool] = mapped_column(Boolean, default=False)

	__table_args__ = (UniqueConstraint("server_id", "name", name="ticket_types_server_id_name_unique"),
	                  # One modmail per server, or a DM wouldn't know where to go.
	                  Index("ticket_types_contact_unique", "server_id", unique=True, postgresql_where=text("contact")))

	@property
	def questions(self) -> list[tuple[str, bool]] :
		"""The form's questions, and whether each must be answered."""
		return [(item["question"], item["required"]) for item in json.loads(self.form)]


class TicketCounters(Base) :
	"""The last ticket number a server used, so numbers are unique and never used twice (section 07)."""
	__tablename__ = "ticket_counters"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True,
	                                       autoincrement=False)
	last_number: Mapped[int] = mapped_column(BigInteger)


class Tickets(Base) :
	"""A ticket's record, deleted 90 days after it closed. Not what was said in it (section 07)."""
	__tablename__ = "tickets"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	# The number people see: #1, #2 ... per server.
	number: Mapped[int] = mapped_column(BigInteger)
	# None once the type was removed; that can't be done while it has open tickets.
	type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ticket_types.id", ondelete="SET NULL"), nullable=True)
	opener_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# None for the moment between saving the ticket and making its thread.
	thread_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
	# The message with the ticket's buttons.
	controls_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# "panel" or "modmail" (classes/tickets/Tickets.py).
	source: Mapped[str] = mapped_column(String(20))
	claimed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	# Empty while it's open. closed_by is None when it closed by itself.
	closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	closed_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	close_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
	# For the nudge ladder (classes/discordcontrollers/forum/Nudge.py).
	last_activity_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	nudge_stage: Mapped[int] = mapped_column(BigInteger, default=0)
	nudged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

	__table_args__ = (UniqueConstraint("server_id", "number", name="tickets_server_id_number_unique"),
	                  # One open ticket per member per type, also with two clicks at once.
	                  Index("tickets_open_unique", "type_id", "opener_id", unique=True,
	                        postgresql_where=text("closed_at IS NULL")))


class ModmailBlocks(Base) :
	"""Members who can't message a server's staff through the bot, until staff unblock them (section 07)."""
	__tablename__ = "modmail_blocks"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	user_id: Mapped[int] = mapped_column(BigInteger, index=True)
	reason: Mapped[str] = mapped_column(Text)
	# None once the staff member had their own data deleted.
	blocked_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

	__table_args__ = (UniqueConstraint("server_id", "user_id", name="modmail_blocks_server_id_user_id_unique"),)


class Feeds(Base) :
	"""A feed whose new items are posted in a channel (section 10)."""
	__tablename__ = "feeds"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	channel_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# The source's name in classes/feeds/sources, how staff see the feed, and what the bot reads. The address of a
	# private feed can hold a key, so it's never logged.
	source: Mapped[str] = mapped_column(String(20))
	name: Mapped[str] = mapped_column(String(100))
	address: Mapped[str] = mapped_column(Text)
	role_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	message: Mapped[str | None] = mapped_column(Text, nullable=True)
	# The last items seen, newest first, as a JSON list of hashes. None until the first check.
	recent_items: Mapped[str | None] = mapped_column(Text, nullable=True)
	etag: Mapped[str | None] = mapped_column(Text, nullable=True)
	last_modified: Mapped[str | None] = mapped_column(Text, nullable=True)
	checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	# Failed checks in a row.
	failures: Mapped[int] = mapped_column(Integer, default=0)
	# Why it's paused: a value from data/enums/Feeds.py. None while it runs.
	paused: Mapped[str | None] = mapped_column(String(20), nullable=True)
	# The staff member; None after their data was removed.
	created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class StickyMessages(Base) :
	"""A message that stays at the bottom of a channel (classes/utility/Sticky.py). One per channel."""
	__tablename__ = "sticky_messages"
	channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	text: Mapped[str] = mapped_column(Text, default="")
	embed_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("saved_embeds.id", ondelete="SET NULL"),
	                                             nullable=True)
	# Premium. JSON: [label, link] per button.
	buttons: Mapped[str | None] = mapped_column(Text, nullable=True)
	# The copy in the channel. Empty while there is none, or while a new one is on its way.
	last_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	posting_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	# The oldest ones keep working without premium.
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class LockSchedules(Base) :
	"""Hours at which a channel or category is locked (classes/utility/LockSchedules.py)."""
	__tablename__ = "lock_schedules"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	channel_id: Mapped[int] = mapped_column(BigInteger)
	# On the server's clock. An unlock time that isn't after the lock time is on the next day.
	lock_time: Mapped[time] = mapped_column(Time)
	unlock_time: Mapped[time] = mapped_column(Time)
	# The days it locks on, such as 0,1,4. 0 is Monday.
	days: Mapped[str] = mapped_column(String(20))
	lock_message: Mapped[str] = mapped_column(Text, default="")
	unlock_message: Mapped[str] = mapped_column(Text, default="")
	enabled: Mapped[bool] = mapped_column(Boolean, default=True)
	# The day whose hours are being kept, and the channels that staff opened during them (a JSON list).
	window_day: Mapped[date | None] = mapped_column(Date, nullable=True)
	opened: Mapped[str] = mapped_column(Text, default="[]")
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class BoosterRoles(Base) :
	"""The role a booster made for themselves (classes/boosts/CustomRoles.py). Goes with the role."""
	__tablename__ = "booster_roles"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True)
	member_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False, index=True)
	role_id: Mapped[int] = mapped_column(BigInteger, unique=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RestoredChannels(Base) :
	"""What a deleted channel was restored as, so it never comes back twice (safety/ChannelRestore.py)."""
	__tablename__ = "restored_channels"
	old_channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	# Empty while it's being made.
	new_channel_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class StaffModeState(Base) :
	"""What staff mode keeps per server that isn't a setting (classes/staffmode/Settings.py)."""
	__tablename__ = "staff_mode_state"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True,
	                                       autoincrement=False)
	# The Staff mode role, made by the bot. Not a setting: whoever could change it could have any role handed out.
	role_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# The longest waiting period for approvers that was ever set. It can't go below this.
	waiting_hours: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
	# The owner said that requests need no approval. The setting alone isn't enough for that.
	approval_off: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class StaffModeSessions(Base) :
	"""A request for staff mode and the session that came from it (classes/staffmode/Sessions.py)."""
	__tablename__ = "staff_mode_sessions"
	__table_args__ = (Index("staff_mode_sessions_open_unique", "server_id", "member_id", unique=True,
	                        postgresql_where=text("extends_id IS NULL AND status IN ('pending', 'active')")),
	                  Index("staff_mode_sessions_extension_unique", "extends_id", unique=True,
	                        postgresql_where=text("status = 'pending'")))
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	member_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# For a request to extend: the session it's about. Its own row never becomes active.
	extends_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	reason: Mapped[str] = mapped_column(String(300))
	minutes: Mapped[int] = mapped_column(Integer)
	status: Mapped[str] = mapped_column(String(10))
	requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
	approved_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	# Who ended or denied it; empty if the bot did.
	ended_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	end_reason: Mapped[str | None] = mapped_column(String(100), nullable=True)
	snapshot_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# JSON: how often they did what, and the IDs of the channels they deleted. Never names, members or messages.
	actions: Mapped[str] = mapped_column(Text, default="{}", server_default=text("'{}'"))
	# JSON: where the question was posted, as [channel, message]. Emptied once it's answered.
	messages: Mapped[str] = mapped_column(Text, default="[]", server_default=text("'[]'"))


class StaffModeApproverGrants(Base) :
	"""Since when someone is an approver of staff mode (classes/staffmode/ApproverGuards.py)."""
	__tablename__ = "staff_mode_approver_grants"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True,
	                                       autoincrement=False)
	member_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False, index=True)
	# The approver role they have it from; 0 for who is named in the settings.
	role_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	# Empty: the owner chose them, so they don't have to wait.
	got_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class StaffModePendingDeletes(Base) :
	"""A channel hidden in strict mode, deleted for real a day later (classes/staffmode/StrictMode.py)."""
	__tablename__ = "staff_mode_pending_deletes"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	channel_id: Mapped[int] = mapped_column(BigInteger, unique=True)
	hidden_by: Mapped[int] = mapped_column(BigInteger, index=True)
	hidden_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
	delete_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
	# The channel's overrides before it was hidden, as JSON. They can name single members.
	overrides: Mapped[str] = mapped_column(Text)
	# waiting, restoring or deleting: only one of the two can happen.
	state: Mapped[str] = mapped_column(String(10))


class ServerNetworks(Base) :
	"""Servers of one owner that are linked, with their home server (classes/networks/Networks.py)."""
	__tablename__ = "server_networks"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	name: Mapped[str] = mapped_column(String(100))
	owner_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# The network goes with its home server's data, so the other servers aren't stuck in it.
	home_server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), unique=True)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ServerNetworkMembers(Base) :
	"""A server in a network, the home server too. A server is in one network at most."""
	__tablename__ = "server_network_members"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	network_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("server_networks.id", ondelete="CASCADE"), index=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), unique=True)
	added_by: Mapped[int] = mapped_column(BigInteger)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RoleSyncPairs(Base) :
	"""A role in a network's home server that gives a role in another one (classes/networks/RoleSync.py)."""
	__tablename__ = "role_sync_pairs"
	__table_args__ = (UniqueConstraint("home_role_id", "target_role_id"),)
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	network_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("server_networks.id", ondelete="CASCADE"), index=True)
	home_role_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# Not to servers.id: when a server is taken out of the network, its pairs go too.
	target_server_id: Mapped[int] = mapped_column(
		BigInteger, ForeignKey("server_network_members.server_id", ondelete="CASCADE"), index=True)
	target_role_id: Mapped[int] = mapped_column(BigInteger, index=True)
	created_by: Mapped[int] = mapped_column(BigInteger)
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TicketTranscriptTerms(Base) :
	"""What a member was told about the transcript when their ticket opened (section 07)."""
	__tablename__ = "ticket_transcript_terms"
	# A ticket without this row never gets a transcript: its member was told that nothing is stored.
	ticket_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("tickets.id", ondelete="CASCADE"), primary_key=True,
	                                       autoincrement=False)
	# How long the transcript is stored at most, and whether they get a copy by DM.
	days: Mapped[int] = mapped_column(BigInteger)
	dm_copy: Mapped[bool] = mapped_column(Boolean)
	# When the last transcript was made. Empty, or before the ticket closed: it still has to be made.
	made_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class TicketTranscripts(Base) :
	"""What was said in a closed ticket (classes/tickets/Transcripts.py, section 07)."""
	__tablename__ = "ticket_transcripts"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"))
	# Copied from the ticket, whose own record goes after 90 days.
	ticket_number: Mapped[int] = mapped_column(BigInteger)
	source: Mapped[str] = mapped_column(String(20))
	type_name: Mapped[str] = mapped_column(String(40))
	# Its staff role may read the transcript. None once the type was removed: then only Manage Server.
	type_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("ticket_types.id", ondelete="SET NULL"), nullable=True)
	opener_id: Mapped[int] = mapped_column(BigInteger, index=True)
	# Compressed and then encrypted (classes/tickets/TranscriptCrypto.py), up to 8 MB. Only read when it's asked for: lists
	# don't need it.
	html: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
	# The name of the key it was encrypted with, which says nothing about the key.
	key_id: Mapped[str] = mapped_column(String(16))
	size: Mapped[int] = mapped_column(BigInteger)
	# Staff deleted the images. If the ticket closes again, its new transcript gets none either.
	without_images: Mapped[bool] = mapped_column(Boolean, server_default=sa_false())
	# When the ticket closed: every period counts from then.
	created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
	# The member was told that it's stored for this many days at most, so a longer period never applies to it.
	days: Mapped[int] = mapped_column(BigInteger)
	expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
	# What staff decided about it after an erasure request (classes/tickets/TranscriptErasure.py): why it's kept, or
	# "release". Empty: nothing.
	decision: Mapped[str | None] = mapped_column(String(20), nullable=True)
	# Encrypted.
	decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
	decided_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	# While an erasure request runs: when it's deleted unless staff keep it, when they were warned, and which reminder the
	# owner got last (7 or 1: so many days before).
	erasure_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	warned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	reminded_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
	# Staff marked it to be kept for this many days (classes/tickets/TranscriptMarks.py), and why, encrypted. Only counts
	# while the server has premium.
	marked_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
	mark_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
	marked_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
	marked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	# The end date that was on the owner's list of what expires (classes/tickets/TranscriptExpiry.py).
	listed_expiry: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

	__table_args__ = (UniqueConstraint("server_id", "ticket_number", name="ticket_transcripts_server_id_number_unique"),)


class TranscriptPosts(Base) :
	"""A message in a server's transcript channel that has the file of a stored transcript."""
	__tablename__ = "transcript_posts"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	transcript_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("ticket_transcripts.id", ondelete="CASCADE"), index=True)
	channel_id: Mapped[int] = mapped_column(BigInteger)
	message_id: Mapped[int] = mapped_column(BigInteger)


class TranscriptDeletions(Base) :
	"""Who deleted a transcript or its images, when and why (classes/tickets/TranscriptDeletion.py)."""
	__tablename__ = "transcript_deletions"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), index=True)
	ticket_number: Mapped[int] = mapped_column(BigInteger)
	images_only: Mapped[bool] = mapped_column(Boolean)
	deleted_by: Mapped[int] = mapped_column(BigInteger, index=True)
	# Encrypted. Empty if there was no key.
	reason: Mapped[str | None] = mapped_column(Text, nullable=True)
	deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TranscriptServers(Base) :
	"""Who accepted the terms for storing transcripts on a server (classes/tickets/TranscriptTerms.py)."""
	__tablename__ = "transcript_servers"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True,
	                                       autoincrement=False)
	terms_version: Mapped[int] = mapped_column(Integer)
	accepted_by: Mapped[int] = mapped_column(BigInteger)
	accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
	# The newer version that the server was told about.
	asked_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
	# When the owner last got the list of transcripts that expire.
	listed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BetaServers(Base) :
	"""The servers in the beta. Only the beta bot reads it (classes/kernel/AccessControl.py)."""
	__tablename__ = "beta_servers"
	server_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True,
	                                       autoincrement=False)
	added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Staff(Base) :
	__tablename__ = "staff"
	id: Mapped[int] = mapped_column(primary_key=True)
	uid: Mapped[int] = mapped_column(BigInteger)
	role: Mapped[str] = mapped_column(String(128))

	def __int__(self) :
		return self.id


class StandingObjections(Base) :
	"""A member who objected to member standing: it isn't worked out for them on any server."""
	__tablename__ = "standing_objections"
	user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
	since: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class GdprRemovals(Base) :
	"""A member's request to have their data erased (/gdpr removal, section 04)."""
	__tablename__ = "gdpr_removals"
	id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
	user_id: Mapped[int] = mapped_column(BigInteger, index=True)
	requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
	# The day the member was promised; the daily task erases on or shortly after it.
	purge_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
	cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
	done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class database :
	@staticmethod
	def create() :
		Base.metadata.create_all(engine)
		print("Database built")


def create_bot_database() :
	Base.metadata.create_all(engine)


def drop_bot_database() :
	"""Drops every table. Only for tests: refuses unless tests/run_tests.py set TESTING and DB_NAME names a test
	database, so a stray call can never wipe the real one."""
	if not os.getenv('TESTING') or 'test' not in os.getenv('DB_NAME', '').lower() :
		raise Exception("Refusing to drop the database: only allowed in a test run against a test database")
	close_all_sessions()  # Session.close_all() is gone in SQLAlchemy 2.1
	Base.metadata.drop_all(engine)
