import logging
import re2 as re

import discord

from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import Bot, GroupCog
from discord_py_utilities.messages import send_message, send_response

from classes.discordcontrollers.forum.AutoMod import AutoMod, AutoModActions
from classes.discordcontrollers.forum.ForumController import ForumController
from classes.discordcontrollers.forum.ForumPatternController import ForumPatternController
from classes.discordcontrollers.forum.ForumTaskActions import ForumTask
from classes.discordcontrollers.forum import Nudge, Sla, Solved, TagRules, Templates
from classes.kernel.AccessControl import AccessControl
from classes.kernel.ConfigData import ConfigData
from classes.kernel.Queue import Queue
from classes.support.ThreadArchive import ThreadArchive
from classes.support.Transformers import ForumOption, TextChannelOption
from classes.support.regex import verify_regex_length, verify_regex_pattern
from data.enums.PatternTypes import ForumPatterns
from database.transactions.ForumTagRuleTransactions import ForumTagRuleTransactions
from database.transactions.ForumTemplateTransactions import ForumTemplateTransactions
from database.transactions.ForumTransactions import ForumTransactions
from resources.configs.ConfigMapping import ConfigMapping
from resources.configs.Limits import REGEX_MAX_LIMIT, REGEX_MIN_LIMIT
from views.buttons.ConfirmButtons import ConfirmButtons
from views.inputmodal import InputModal, get_input
from project.data import BOT_NAME
from classes.kernel.Modules import FORUMS, ModuleCog

OPERATION_CHOICES = [
	Choice(name="Add", value="add"),
	Choice(name="Remove", value="remove"),
	Choice(name="List", value="list"),
]



class Forums(ModuleCog, GroupCog, name="forum", description="Forum management commands") :
	module = FORUMS

	"""
	Forum management commands

	"""

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="add", description="Adds the forums to the bots database")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def add(self, interaction: discord.Interaction) :
		"""
		Adds the chosen forum channel for the bot, enabling the features the bot provides for forum channels.

		Permissions:
		- Manage guild
		"""
		forums, new_interaction = await ForumController.select_forums(interaction, "Select the forum channel(s) to add")
		for forum in forums :
			ForumTransactions().add(
				channel_id=forum.id,
				server_id=interaction.guild.id,
				name=forum.name,
			)
		AutoMod().clear_cache()
		await interaction.followup.send(f"Added {len(forums)} forum channel(s) to the database.", ephemeral=True)

	@app_commands.command(name="remove", description="Removes the chosen forum channel for the bot")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def remove(self, interaction: discord.Interaction) :
		"""
		Removes the chosen forum channel from the bot's database, disabling the features the bot provides for forum channels.

		Permissions:
		- Manage guild
		"""

		forums, new_interaction = await ForumController.select_forums(interaction, "Select the forum channel(s) to remove")
		for forum in forums :
			ForumTransactions().delete(forum.id)
		AutoMod().clear_cache()
		await send_response(interaction, f"Removed {len(forums)} forum channel(s) from the database.", ephemeral=True)

	@app_commands.command(name="patterns", description="Adds/removes/lists patterns for forum threads (regex)")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.choices(
		operation=OPERATION_CHOICES,
		action=[
			Choice(name="Delete", value=ForumPatterns.block),
			Choice(name="Warn", value=ForumPatterns.warn),
			Choice(name="Required", value=ForumPatterns.required),
		],
	)
	@AccessControl().check_premium()
	async def add_pattern(self, interaction: discord.Interaction, operation: Choice[str], name: str = None,
	                      pattern: str = None, action: Choice[str] = None) :
		"""
		Add / Remove / List patterns for forum threads.

		Permissions:
		- Manage guild
		- Premium access
		"""
		success = 0
		controller: ForumPatternController = ForumPatternController(interaction.guild.id)
		forums, new_interaction = await ForumController.select_forums(interaction,
		                                             "Please select the forum channel(s) you want to manage patterns for:")
		match operation.value.lower() :
			case "add" :
				if not name or not pattern or not action :
					await send_response(interaction,
					                    "To add a pattern you must provide `name`, `pattern` and `action`.",
					                    ephemeral=True)
					return

				valid_length = verify_regex_length(pattern)
				if not valid_length :
					await send_response(interaction,
					                    f"The provided pattern is too long ({REGEX_MAX_LIMIT}) or too short ({REGEX_MIN_LIMIT})",
					                    ephemeral=True)
					return
				pattern = f"({pattern})"
				valid_pattern = verify_regex_pattern(pattern)
				if not valid_pattern :
					await send_response(interaction,
					                    "The provided pattern is not a valid regex pattern. Please check your pattern and try again.",
					                    ephemeral=True)
					return

				for forum in forums :
					result = await controller.add_pattern(interaction, forum, name, pattern, action.value.upper())
					if result is not None :
						continue
					success += 1

				await send_response(interaction, f"Added pattern to {success} forum channel(s).", ephemeral=True)

			case "remove" :
				if not name :
					await send_response(interaction,
					                    "To remove a pattern you must provide the `pattern` to remove.",
					                    ephemeral=True)

					return

				for forum in forums :
					# Expecting a removal method on ForumTransactions; adjust if your API differs.
					result = await controller.remove_pattern(interaction, forum, name)
					if result is not None :
						continue
					success += 1

				await send_response(interaction, f"Removed pattern from {success} forum channel(s).", ephemeral=True)

			case "list" :
				for forum in forums :
					patterns = ForumTransactions().get_all_patterns(forum.id)
					if not patterns :
						await send_response(interaction, f"No patterns configured for {forum.name}.", ephemeral=True)
						continue
					formatted = "\n".join([f"{p.name}: `{p.pattern}` (Action: {p.action})" for p in patterns])
					await send_response(interaction, f"Patterns for {forum.name}:\n{formatted}", ephemeral=True)
				return
	# === FREE ===
	@app_commands.command(name="blacklist_word", description="Adds/Removes a word to the forum blacklist [simple]")
	@app_commands.choices(operation=OPERATION_CHOICES)
	@app_commands.checks.has_permissions(manage_guild=True)
	async def blacklist_word(self, interaction: discord.Interaction, operation: Choice[str], word: str) :
		"""
		Adds/Removes a word to the forum blacklist [simple]

		Permissions:
		- Manage guild
		"""
		forums, new_interaction = await ForumController.select_forums(interaction,
		                                             f"Select the forum channel(s) to {operation.value} the word `{word}` to the blacklist!")
		blacklist = ForumPatternController(interaction.guild.id)
		success = 0
		for forum in forums :
			match operation.value.lower() :

				case "add" :
					result = await blacklist.add_pattern(interaction, forum, word, word, action=ForumPatterns.blacklist)
					if result is not None :
						continue
					success += 1

				case "remove" :
					result = await blacklist.remove_pattern(interaction, forum, word)
					if result is not None :
						continue
					success += 1
				case "list" :
					words = ForumTransactions().get_all_patterns(forum.id)
					await send_response(interaction, f"Blacklisted words for {forum.name}:\n" + "\n".join(
						[f"{pattern.name}: `{pattern.pattern}` (Action: {pattern.action})" for pattern in words]), ephemeral=True)

		if operation.value.lower() == "list" :
			return
		await send_response(interaction,
		                    f"{operation.name}ed the word `{word}` {'to' if operation.value == 'add' else 'from'} the blacklist for {len(forums)} forum channel(s).",
		                    ephemeral=True)

	@app_commands.command(name="reminder", description="Sets a reminder for the selected forums")
	@app_commands.choices(operation=OPERATION_CHOICES)
	@app_commands.checks.has_permissions(manage_guild=True)
	async def reminder(self, interaction: discord.Interaction, operation: Choice[str]) :
		"""
		Sets a reminder for the selected forums, up to 2000 characters. Everytime a thread is opened, this reminder is posted.

		Permissions:
		- Manage guild
		"""
		forums, fm_interaction = await ForumController.select_forums(interaction,
		                                             f"Select the forum channel(s) to {operation.value} the reminder!", keep_interaction=True)
		controller = ForumTransactions()
		success = 0
		text = ""
		if operation.value.lower() == "add" :
			text = await get_input(
				fm_interaction,
				"Forum Reminder",
				"What is your reminder?",
				"Please enter a reminder for this forum.",
				1999

			)

		for forum in forums :
			match operation.value.lower() :

				case "add" :
					result = controller.update(forum.id, reminder=text)
					if result is not None :
						continue
					success += 1

				case "remove" :
					result = controller.remove_reminder(forum.id)
					if result is not None :
						continue
					success += 1
				case "list" :
					fm = controller.get(forum.id)
					await send_message(interaction.channel, f"Reminder for {forum.name}:\n" + fm.reminder)

		if operation.value.lower() == "list" :
			return
		await send_response(
			interaction,
			f"Action successful: **{operation.name}** reminder {'to' if operation.value == 'add' else 'from'} the forum for {len(forums)} channel(s).",
			ephemeral=True
		)

	@app_commands.command(name="minimum_characters",
	                      description="Sets the minimum character requirement for threads in the selected forums")
	@app_commands.choices(operation=OPERATION_CHOICES)
	@app_commands.checks.has_permissions(manage_guild=True)
	async def character_count(self, interaction: discord.Interaction, operation: Choice[str], character_count: int) :
		"""
		Adds/Removes a minimum character requirement for threads in the selected forums.

		Permissions:
		- Manage guild
		"""
		forums, new_interaction = await ForumController.select_forums(interaction,
		                                             f"Select the forum channel(s) to {operation.value} a minimum character requirement of `{character_count}`!")
		blacklist = ForumPatternController(interaction.guild.id)
		success = 0

		for forum in forums :
			match operation.value.lower() :

				case "add" :
					result = blacklist.check_forum_in_config(forum.id)
					if not result :
						continue
					ForumTransactions().update(forum.id, minimum_characters=character_count)

					success += 1

				case "remove" :
					result = blacklist.check_forum_in_config(forum.id)
					if result is not None :
						continue
					ForumTransactions().update(forum.id, minimum_characters=0)
					success += 1
				case "list" :
					forum_conf = ForumTransactions().get(forum.id)
					await send_response(interaction, f"Minimum character count for {forum.name}: {forum_conf.minimum_characters}",
					                    ephemeral=True)

		if operation.value.lower() == "list" :
			return
		await send_response(interaction,
		                    f"{operation.name}ed a minimum character requirement of `{character_count}` {'to' if operation.value == 'add' else 'removed from'} the selected forums for {len(forums)} forum channel(s).",
		                    ephemeral=True)

	# === PAID ===
	@app_commands.command(name="duplicates",
	                      description="Sets the minimum character requirement for threads in the selected forums")
	@app_commands.checks.has_permissions(manage_guild=True)
	@AccessControl().check_premium()
	async def duplicates(self, interaction: discord.Interaction, allow:bool = True) :
		"""
		Allow or disallow duplicate threads in the selected forums. Duplicate threads are threads with the same starter message content. This is determined on a user basis, so different users can create threads with the same content without being considered duplicates.

		Permissions:
		- Manage guild
		- Premium access
		"""
		forums, new_interaction = await ForumController.select_forums(interaction,
		                                             f"Select the forum channel(s) to {'allow' if allow else 'disallow'} duplicate threads!")
		blacklist = ForumPatternController(interaction.guild.id)
		success = 0

		for forum in forums :
			result = blacklist.check_forum_in_config(forum.id)
			if not result :
				continue
			ForumTransactions().update(forum.id, duplicates=allow)

			success += 1

		await send_response(interaction,
		                    f"{'Allowed' if allow else 'Disallowed'} duplicate threads in the selected forums for {len(forums)} forum channel(s).",
		                    ephemeral=True)

	@app_commands.command(name='stats')
	@app_commands.checks.has_permissions(manage_channels=True)
	async def stats(self, interaction: discord.Interaction, forum: ForumOption) :
		"""Get stats for a forum"""
		await send_response(interaction, f"Getting stats for {forum.name}", ephemeral=True)
		embed = discord.Embed(title=f"Stats for {forum.name}")
		data = {
			"Threads"      : len(forum.threads),
			"archived"     : len([thread for thread in forum.threads if thread.archived]),
			"tags"         : ", ".join([tag.name for tag in forum.available_tags]),
			"layout"       : forum.default_layout,
			"sort mode"    : forum.default_sort_order,
			"slowmode"     : forum.default_thread_slowmode_delay,
			"auto archive" : forum.default_auto_archive_duration,
			"reaction"     : forum.default_reaction_emoji
		}
		for key, value in data.items() :
			embed.add_field(name=key, value=value, inline=False)
		await send_message(interaction.channel, embed=embed)

	# === Utility (free/paid ) ===
	@app_commands.command(name="recover", description="Recover archived posts")
	@app_commands.checks.has_permissions(manage_channels=True)
	async def recover(self, interaction: discord.Interaction, forum: ForumOption) :
		"""Recover archived posts"""
		await send_response(interaction, f"Recovering archived posts for {forum.name}, this may take some time.",
		                    ephemeral=True)
		archived_thread: discord.Thread
		channel: discord.ForumChannel
		regex = re.compile(f"(?i)search")
		channels = [
			channel
			for channel in interaction.guild.channels
			if channel.type == discord.ChannelType.forum and regex.search(channel.name)
		]
		for channel in channels :
			logging.debug(f"[{BOT_NAME}] Checking {channel.name}")
			config = ForumTransactions().get(channel.id)
			if not config :
				continue
			forum = ForumTask(channel, config, self.bot)
			Queue().add(forum.start())

	# TODO: Also copy over configurations like patterns, minimum character count, etc.
	@app_commands.command(name="copy", description="Copy a forum with all settings!")
	@app_commands.checks.has_permissions(manage_channels=True)
	async def copy(self, interaction: discord.Interaction, forum: ForumOption, name: str = None) :
		"""Copy a forum with all settings!"""
		await send_response(interaction, "Copying a forum with all settings!", ephemeral=True)
		f = await forum.clone(name=f"{name if name else forum.name}-Copy", category=forum.category)
		[await f.create_tag(name=tag.name, moderated=tag.moderated, emoji=tag.emoji,
		                    reason=f"Forum copied through {BOT_NAME}") for tag in forum.available_tags if
		 tag.name not in f.available_tags]
		Queue().add(f.edit(default_thread_slowmode_delay=forum.default_thread_slowmode_delay,
		                   default_auto_archive_duration=forum.default_auto_archive_duration,
		                   default_layout=forum.default_layout,
		                   default_sort_order=forum.default_sort_order,
		                   default_reaction_emoji=forum.default_reaction_emoji), priority=2)
		await send_message(interaction.channel, f"Forum {forum.mention} copied to {f.mention}")


	@app_commands.command(name="copytags", description="Copy the tags from a forum")
	@app_commands.checks.has_permissions(manage_channels=True)
	async def copytags(self, interaction: discord.Interaction, original_forum: ForumOption, new_forum: ForumOption, name: str = None) :
		"""Copy a forum with all settings!"""
		await send_response(interaction, "Copying a forum with all settings!", ephemeral=True)

		[await new_forum.create_tag(name=tag.name, moderated=tag.moderated, emoji=tag.emoji,
		                    reason=f"Forum copied through {BOT_NAME}") for tag in original_forum.available_tags if
		 tag.name not in new_forum.available_tags]
		await send_message(interaction.channel, f"Forum tags from {original_forum.mention} copied to {new_forum.mention}")

	@app_commands.command(name="solved", description="Sets up the Solved tag, and whether solved posts are locked")
	@app_commands.describe(lock="Lock solved posts when they close an hour after being marked solved")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def solved_settings(self, interaction: discord.Interaction, lock: bool | None = None) :
		"""
		Sets up the solved workflow for the selected forums: finds (or offers to create) a Solved tag, and sets
		whether solved posts are locked when they close.

		Permissions:
		- Manage guild
		"""
		forums, new_interaction = await ForumController.select_forums(interaction, "Select the forum channel(s) to set up")
		# The picker returns partial channels without tags; get the real ones, and only those set up with the bot.
		forums = [interaction.guild.get_channel(forum.id) for forum in forums if ForumTransactions().get(forum.id)]
		forums = [forum for forum in forums if forum is not None]
		if not forums :
			await interaction.followup.send("None of those forums are set up with the bot yet: use `/forum add` first.",
			                                ephemeral=True)
			return
		missing = [forum for forum in forums if Solved.solved_tag(forum) is None]
		create = False
		if missing :
			# Not send_confirmation(): after the first reply, send_response() posts in the channel for everyone.
			buttons = ConfirmButtons()
			await interaction.followup.send(f"{len(missing)} forum(s) have no Solved tag: "
			                                f"{', '.join(f.mention for f in missing)}. Create one in each?",
			                                view=buttons, ephemeral=True)
			await buttons.wait()
			create = buttons.result
		lines = []
		for forum in forums :
			tag = Solved.solved_tag(forum)
			if tag is None and create :
				try :
					tag = await forum.create_tag(name=Solved.SOLVED_TAG_NAME, emoji="✅", moderated=True,
					                             reason=f"Solved tag, set up by {interaction.user}")
				except discord.Forbidden :
					lines.append(f"{forum.mention}: I need Manage Channels to create the tag.")
				except discord.HTTPException as e :
					lines.append(f"{forum.mention}: Discord refused the tag ({e.text}).")
			settings = {"solved_tag_id" : tag.id if tag else None}
			if lock is not None :
				settings["lock_on_solve"] = lock
			ForumTransactions().set_settings(forum.id, **settings)
			current = ForumTransactions().get(forum.id)
			lines.append(f"{forum.mention}: {f'tag **{tag.name}**' if tag else 'no Solved tag'}, solved posts "
			             f"{'are' if current.lock_on_solve else 'are not'} locked when they close.")
		await interaction.followup.send("\n".join(lines), ephemeral=True)

	# === Tag rules (classes/discordcontrollers/forum/TagRules.py) ===
	tagrule = app_commands.Group(name="tagrule", description="Rules for the tags on forum posts")

	async def _tag_autocomplete(self, interaction: discord.Interaction, current: str) -> list[Choice[str]] :
		picked = interaction.namespace.forum
		forum = interaction.guild.get_channel(picked.id) if picked else None
		if not isinstance(forum, discord.ForumChannel) :
			return []
		return [Choice(name=tag.name, value=str(tag.id)) for tag in forum.available_tags
		        if current.lower() in tag.name.lower()][:25]

	async def _rule_autocomplete(self, interaction: discord.Interaction, current: str) -> list[Choice[int]] :
		picked = interaction.namespace.forum
		forum = interaction.guild.get_channel(picked.id) if picked else None
		if not isinstance(forum, discord.ForumChannel) :
			return []
		names = [(f"{rule.id}: {TagRules.describe(rule, forum).replace('**', '')}", rule.id)
		         for rule in ForumTagRuleTransactions().for_forum(forum.id)]
		return [Choice(name=name[:100], value=value) for name, value in names if current.lower() in name.lower()][:25]

	@staticmethod
	def _find_tag(forum: discord.ForumChannel, value: str) -> discord.ForumTag | None :
		"""By id (what the suggestions send) or by name (typed by hand)."""
		return discord.utils.find(lambda tag : str(tag.id) == value or tag.name.lower() == value.strip().lower(),
		                          forum.available_tags)

	async def _set_up(self, interaction: discord.Interaction, forum: discord.ForumChannel) -> bool :
		if ForumTransactions().get(forum.id) :
			return True
		await send_response(interaction, f"{forum.mention} isn't set up with the bot yet: use `/forum add` first.",
		                    ephemeral=True)
		return False

	@tagrule.command(name="require", description="Require a minimum number of tags on every post")
	@app_commands.describe(minimum="How many tags a post needs at least")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def tagrule_require(self, interaction: discord.Interaction, forum: ForumOption,
	                          minimum: app_commands.Range[int, 1, Solved.MAX_TAGS]) :
		"""
		Requires at least this many tags. A forum has one such rule; setting it again replaces it.

		Permissions:
		- Manage guild
		"""
		if not await self._set_up(interaction, forum) :
			return
		ForumTagRuleTransactions().delete_type(forum.id, TagRules.RuleType.REQUIRE)
		ForumTagRuleTransactions().add(forum.id, TagRules.RuleType.REQUIRE, [], minimum=minimum)
		await send_response(interaction, f"Posts in {forum.mention} now need at least {minimum} tag(s).", ephemeral=True)

	@tagrule.command(name="forbid", description="Forbid using certain tags together")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.autocomplete(tag1=_tag_autocomplete, tag2=_tag_autocomplete, tag3=_tag_autocomplete)
	async def tagrule_forbid(self, interaction: discord.Interaction, forum: ForumOption, tag1: str, tag2: str,
	                         tag3: str | None = None) :
		"""
		Forbids a combination of two or three tags; a post breaks the rule when it has all of them.

		Permissions:
		- Manage guild
		"""
		if not await self._set_up(interaction, forum) :
			return
		tags = [self._find_tag(forum, value) for value in (tag1, tag2, tag3) if value]
		if None in tags or len({tag.id for tag in tags}) != len(tags) :
			await send_response(interaction, f"Pick two or three different tags of {forum.mention}.", ephemeral=True)
			return
		ForumTagRuleTransactions().add(forum.id, TagRules.RuleType.FORBID, [tag.id for tag in tags])
		await send_response(interaction, f"{' + '.join(tag.name for tag in tags)} can no longer be used together in "
		                                 f"{forum.mention}.", ephemeral=True)

	@tagrule.command(name="autotag", description="Add a tag to new posts that match a pattern (regex)")
	@app_commands.describe(pattern="Checked against the title and the first message; not case-sensitive")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.autocomplete(tag=_tag_autocomplete)
	async def tagrule_autotag(self, interaction: discord.Interaction, forum: ForumOption, tag: str, pattern: str) :
		"""
		Adds a tag to new posts whose title or first message matches the pattern, within Discord's 5-tag limit.

		Permissions:
		- Manage guild
		"""
		if not await self._set_up(interaction, forum) :
			return
		found = self._find_tag(forum, tag)
		if found is None :
			await send_response(interaction, f"{forum.mention} has no such tag.", ephemeral=True)
			return
		if not verify_regex_length(pattern) :
			await send_response(interaction, f"A pattern needs {REGEX_MIN_LIMIT} to {REGEX_MAX_LIMIT} characters.",
			                    ephemeral=True)
			return
		try :
			TagRules.compile_pattern(pattern)
		except re.error :
			await send_response(interaction, "That pattern isn't valid. Look-arounds and backreferences aren't supported.",
			                    ephemeral=True)
			return
		ForumTagRuleTransactions().add(forum.id, TagRules.RuleType.AUTOTAG, [found.id], pattern=pattern)
		await send_response(interaction, f"New posts in {forum.mention} that match `{pattern}` now get **{found.name}**.",
		                    ephemeral=True)

	@tagrule.command(name="alert", description="Alert a role or a staff channel when a post gets a tag")
	@app_commands.describe(role="The role to ping", channel="Where to post the alert (default: in the post itself)",
	                       cooldown="Minutes between two alerts for this tag")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.autocomplete(tag=_tag_autocomplete)
	async def tagrule_alert(self, interaction: discord.Interaction, forum: ForumOption, tag: str,
	                        role: discord.Role | None = None, channel: discord.TextChannel | None = None,
	                        cooldown: app_commands.Range[int, 1, 1440] = 10) :
		"""
		Pings a role and/or posts in a staff channel when a post gets this tag, at most once per cooldown.

		Permissions:
		- Manage guild
		"""
		if not await self._set_up(interaction, forum) :
			return
		found = self._find_tag(forum, tag)
		if found is None :
			await send_response(interaction, f"{forum.mention} has no such tag.", ephemeral=True)
			return
		if role is None and channel is None :
			await send_response(interaction, "Pick a role to ping, a channel to post in, or both.", ephemeral=True)
			return
		ForumTagRuleTransactions().add(forum.id, TagRules.RuleType.ALERT, [found.id], cooldown=cooldown,
		                               alert_role=role.id if role else None, alert_channel=channel.id if channel else None)
		await send_response(interaction, f"Posts tagged **{found.name}** in {forum.mention} now alert "
		                                 f"{' in '.join(t.mention for t in (role, channel) if t)}.", ephemeral=True)

	@tagrule.command(name="remove", description="Remove a tag rule")
	@app_commands.checks.has_permissions(manage_guild=True)
	@app_commands.autocomplete(rule=_rule_autocomplete)
	async def tagrule_remove(self, interaction: discord.Interaction, forum: ForumOption, rule: int) :
		"""
		Removes one tag rule; its number is in the suggestions and in `/forum tagrule list`.

		Permissions:
		- Manage guild
		"""
		removed = ForumTagRuleTransactions().delete(forum.id, rule)
		await send_response(interaction, f"Removed rule {rule}." if removed else f"{forum.mention} has no rule {rule}.",
		                    ephemeral=True)

	@tagrule.command(name="list", description="List a forum's tag rules")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def tagrule_list(self, interaction: discord.Interaction, forum: ForumOption) :
		"""
		Lists the forum's tag rules with their numbers.

		Permissions:
		- Manage guild
		"""
		rules = ForumTagRuleTransactions().for_forum(forum.id)
		pages = [f"Tag rules in {forum.mention}:" if rules else f"No tag rules in {forum.mention}."]
		for rule in rules :
			line = f"`{rule.id}` {TagRules.describe(rule, forum)}"
			if len(pages[-1]) + len(line) > 1900 :
				pages.append(line)
			else :
				pages[-1] += f"\n{line}"
		await send_response(interaction, pages[0], ephemeral=True)
		for page in pages[1 :] :
			# Not send_response(): once answered, it would post in the channel for everyone.
			await interaction.followup.send(page, ephemeral=True)

	@app_commands.command(name="nudge", description="Ask about quiet posts, then tag and close them")
	@app_commands.describe(enabled="Turn it on or off for this forum",
	                       ask_days="Quiet days before the author is asked (3)",
	                       stale_days="Days after that before the Stale tag (4)",
	                       close_days="Days after that before the post is closed (7)")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def nudge(self, interaction: discord.Interaction, forum: ForumOption, enabled: bool,
	                ask_days: app_commands.Range[int, 1, 90] | None = None,
	                stale_days: app_commands.Range[int, 1, 90] | None = None,
	                close_days: app_commands.Range[int, 1, 90] | None = None) :
		"""
		Turns the nudge ladder on or off for a forum. The author of a quiet post is asked whether they still need help;
		without an answer the post gets the Stale tag, and later it's closed (not deleted). Any reply starts over. Solved,
		pinned and locked posts are left alone. Turning it on creates a Stale tag if the forum has none.

		Permissions:
		- Manage guild
		"""
		if not await self._set_up(interaction, forum) :
			return
		await interaction.response.defer(ephemeral=True)
		days = {"nudge_ask_days" : ask_days, "nudge_stale_days" : stale_days, "nudge_close_days" : close_days}
		settings = {"nudge_enabled" : enabled, **{name : value for name, value in days.items() if value is not None}}
		note = ""
		tag = Nudge.stale_tag(forum)
		if enabled and tag is None :
			try :
				tag = await forum.create_tag(name=Nudge.STALE_TAG_NAME, emoji="💤", moderated=True,
				                             reason=f"Nudge ladder, set up by {interaction.user}")
			except discord.Forbidden :
				note = "\n⚠️ There is no Stale tag, and I need Manage Channels to create it. That step is skipped until there is one."
			except discord.HTTPException as e :
				note = f"\n⚠️ Discord refused the Stale tag ({e.text}). That step is skipped until there is one."
		if tag :
			settings["stale_tag_id"] = tag.id
		ForumTransactions().set_settings(forum.id, **settings)
		current = ForumTransactions().get(forum.id)
		if not enabled :
			await interaction.followup.send(f"Quiet posts in {forum.mention} are no longer nudged.", ephemeral=True)
			return
		await interaction.followup.send(
			f"Quiet posts in {forum.mention}: the author is asked after {current.nudge_ask_days} days, the Stale tag follows "
			f"{current.nudge_stale_days} days later, and the post closes {current.nudge_close_days} days after that. "
			f"Any reply starts over.{note}", ephemeral=True)

	@app_commands.command(name="sla", description="Premium: alert staff about posts without a staff reply")
	@app_commands.describe(enabled="Turn it on or off for this forum",
	                       hours="Hours a post may wait for its first staff reply (24)",
	                       channel="Where alerts and the daily list go, for the whole server")
	@app_commands.checks.has_permissions(manage_guild=True)
	@AccessControl().check_premium()
	async def sla(self, interaction: discord.Interaction, forum: ForumOption, enabled: bool,
	              hours: app_commands.Range[int, 1, 720] | None = None, channel: TextChannelOption | None = None) :
		"""
		Alerts staff when a post in this forum waits too long for its first staff reply: one alert per post, and a daily
		list of the posts still waiting. Only posts made after it's turned on count. Posts by staff and solved posts are
		left alone. This is a premium feature.

		Permissions:
		- Manage guild
		"""
		if not await self._set_up(interaction, forum) :
			return
		if not enabled :
			ForumTransactions().set_settings(forum.id, sla_hours=None, sla_since=None)
			await send_response(interaction, f"Reply-time alerts are off for {forum.mention}.", ephemeral=True)
			return
		if channel is not None :
			ConfigData().add_key(interaction.guild.id, ConfigMapping.FORUM_SLA_CHANNEL, channel.id, overwrite=True)
		target = ConfigData().get_key(interaction.guild.id, ConfigMapping.FORUM_SLA_CHANNEL, None)
		if not target :
			await send_response(interaction, "Pick a `channel` for the alerts first.", ephemeral=True)
			return
		current = ForumTransactions().get(forum.id)
		hours = hours or current.sla_hours or Sla.DEFAULT_HOURS
		since = current.sla_since or discord.utils.utcnow()
		ForumTransactions().set_settings(forum.id, sla_hours=hours, sla_since=since)
		await send_response(interaction, f"Posts in {forum.mention} without a staff reply after {hours} hours are reported "
		                                 f"in <#{target}>, with a daily list of the ones still waiting.", ephemeral=True)

	# === Post templates (classes/discordcontrollers/forum/Templates.py) ===
	template = app_commands.Group(name="template", description="A form for the authors of new forum posts")

	@template.command(name="add", description="Add a question to a forum's form")
	@app_commands.describe(question="Up to 100 characters", required="Whether it must be answered")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def template_add(self, interaction: discord.Interaction, forum: ForumOption,
	                       question: app_commands.Range[str, 1, Templates.MAX_QUESTION], required: bool = True) :
		"""
		Adds a question (up to 5). Once a forum has questions, authors of new posts must fill in the form: they get a
		reminder after 10 minutes, and the post closes after 30. Staff are exempt.

		Permissions:
		- Manage guild
		"""
		if not await self._set_up(interaction, forum) :
			return
		if len(ForumTemplateTransactions().questions(forum.id)) >= Templates.MAX_QUESTIONS :
			await send_response(interaction, f"A form can have {Templates.MAX_QUESTIONS} questions at most.", ephemeral=True)
			return
		number = ForumTemplateTransactions().add(forum.id, question, required)
		await send_response(interaction, f"Added question {number} to the form for new posts in {forum.mention}.",
		                    ephemeral=True)

	@template.command(name="remove", description="Remove a question from a forum's form")
	@app_commands.describe(number="The question's number in /forum template list")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def template_remove(self, interaction: discord.Interaction, forum: ForumOption,
	                          number: app_commands.Range[int, 1, Templates.MAX_QUESTIONS]) :
		"""
		Removes a question. A forum without questions has no form.

		Permissions:
		- Manage guild
		"""
		removed = ForumTemplateTransactions().remove(forum.id, number)
		await send_response(interaction, f"Removed question {number}." if removed else
		f"{forum.mention} has no question {number}.", ephemeral=True)

	@template.command(name="list", description="List the questions of a forum's form")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def template_list(self, interaction: discord.Interaction, forum: ForumOption) :
		"""
		Lists the form's questions with their numbers.

		Permissions:
		- Manage guild
		"""
		questions = ForumTemplateTransactions().questions(forum.id)
		lines = [f"{q.position}. {discord.utils.escape_markdown(q.question)}{'' if q.required else ' (optional)'}"
		         for q in questions]
		await send_response(interaction, "\n".join([f"Form for new posts in {forum.mention}:", *lines]) if lines else
		f"{forum.mention} has no form.", ephemeral=True)

	@app_commands.command(name="add_all", description="Adds all forums to the bot.")
	@app_commands.checks.has_permissions(manage_channels=True)
	async def add_all(self, interaction: discord.Interaction) :
		forums = [forum for forum in interaction.guild.channels if forum.type == discord.ChannelType.forum]
		for forum in forums :
			ForumTransactions().add(forum.id, interaction.guild.id, forum.name)
		AutoMod().clear_cache()
		await send_response(interaction, f"Successfully added all forums to the config in {interaction.guild.name}!")

	# TODO: upgrade this command to work with archived threads.
	@app_commands.command(name="purge")
	@app_commands.checks.has_permissions(manage_guild=True)
	async def purge(self, interaction: discord.Interaction, forum: ForumOption, notify_user: bool = True,
	                archive: bool = False) :
		"""
		Purge all threads in a forum, notify_user returns the contents of the thread to the user that started it.

		Permissions:
		- Manage guild
		"""
		buttons = ConfirmButtons()
		result = await buttons.send_confirmation(interaction,
		                                         f"Are you sure you want to purge all threads in `{forum.name}`? This action cannot be undone.")
		if not result :
			logging.info(f"{interaction.user} cancelled the purge of {forum.name}")
			return
		log = await ConfigData().get_channel(interaction.guild, ConfigMapping.AUTOMOD_LOG)
		if archive and not AccessControl().is_premium(interaction.guild.id) :
			await send_response(interaction,
			                    "Archiving threads is a premium feature. Please upgrade to use this feature. Cancelling purge!",
			                    ephemeral=True)
			return

		await send_response(interaction, f"Purge all threads in {forum.name}", ephemeral=True)
		for thread in forum.threads :
			if notify_user :
				try :
					starter_msg = await thread.fetch_message(thread.id)
				except discord.NotFound :
					logging.error(
						f"Could not fetch message for thread {thread.name} in {forum.name}, it might have been deleted.")
					starter_msg = None
				if not starter_msg :
					logging.error(f"Could not fetch message for thread {thread.name} in {forum.name}")
					Queue().add(thread.delete())
					continue
				Queue().add(send_message(thread.owner,
				                         f"Your thread {thread.name} in {forum.name} is being purged, here are the contents:"
				                         f"\ntitle: {thread.name}\ncontent: {starter_msg.content}"), priority=2)
			if archive:
				archive_name = f"{interaction.guild.name}_{thread.name}"
				archiver = ThreadArchive(archive_name, thread)
				await archiver.run()
				await send_message(log, f"[Purge] Thread `{thread.name}` in {forum.name} has been purged, the archive is attached to this message.", files=[discord.File(archiver.zip_path)])
				await archiver.clean_up()


			Queue().add(thread.delete())
		else :
			Queue().add(send_message(interaction.channel, f"Purge complete for {forum.name}"), 0)
		Queue().add(send_message(interaction.channel, f"Queueing purge of {len(forum.threads)} threads in {forum.name}."),
		            priority=2)





async def setup(bot: Bot) :
	await bot.add_cog(
		Forums(bot),
	)
