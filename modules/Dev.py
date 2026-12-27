import os

import discord
from discord import app_commands
from discord.app_commands import Choice
from discord.ext.commands import GroupCog, Bot
from discord_py_utilities.messages import send_response

from classes.kernel.AccessControl import AccessControl, is_beta_bot
from classes.templating import fit
from data.env.loader import env, load_environment
from database.transactions.BetaTransactions import BetaTransactions
from database.transactions.StaffTransactions import StaffTransactions
from database.transactions.StandingTransactions import StandingTransactions
from project.data import BOT_NAME


NO_BETA_BOT = "This isn't the beta bot (`BETA_BOT` in its .env), so the beta changes nothing here."


class Dev(GroupCog) :

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="reload", description="reloads the current environment")
	@AccessControl().check_access("owner")
	async def reload_env(self, interaction: discord.Interaction):
		"""
		Reloads the environment variables from the .env file.

		**Permissions:**
		- `Bot Owner`
		"""
		# reloads the env file.
		load_environment(override=True)
		await interaction.response.send_message(f"Your environment file has been reloaded! Your test variable is now: {env('TEST')}", ephemeral=True)



	@app_commands.command(name="add_staff", description=f"[DEV] Adds a user to the {BOT_NAME} staff team.")
	@app_commands.choices(role=[Choice(name=x, value=x.lower()) for x in ["Dev", "Rep"]])
	async def add_staff(self, interaction: discord.Interaction, user: discord.User, role: Choice[str]) :
		"""
		[DEV] Adds a user to the bot's staff team with a specified role.

		**Permissions:**
		- `Bot Owner`
		"""
		if interaction.user.id != int(env("OWNER", 0)) :
			return await send_response(interaction, "You do not have permission to add staff members")
		StaffTransactions().add(user.id, role.value)
		await send_response(interaction, f"Staff member {user.mention} successfully added as a `{role.name}`!")
		AccessControl().reload()

	@app_commands.command(name="stop", description="[DEV] Shuts down the bot. Only the bot owner can use this.")
	async def quit(self, interaction: discord.Interaction) :
		"""
		[DEV] Shuts down the bot.

		**Permissions:**
		- `Bot Owner`
		"""
		if interaction.user.id != int(os.getenv("OWNER")) :
			return await send_response(interaction, "You do not have permission to add staff members")
		await send_response(interaction, "Shutting down", ephemeral=True)
		await self.bot.close()
		quit(0)

	@app_commands.command(name="remove_staff", description=f"[DEV] Removes a staff member from the {BOT_NAME} team.")
	@AccessControl().check_access("dev")
	async def remove_staff(self, interaction: discord.Interaction, user: discord.User) :
		"""
		[DEV] Removes a user from the bot's staff team.

		**Permissions:**
		- `Developer`
		"""
		StaffTransactions().delete(user.id)
		await send_response(interaction, f"Staff member {user.mention} successfully removed!")
		AccessControl().reload()


	@app_commands.command(name="leave_server", description="[DEV] Leave a server")
	@AccessControl().check_access("dev")
	async def leave_server(self, interaction: discord.Interaction, guildid: int) :
		guild = self.bot.get_guild(guildid)
		await guild.leave()
		await send_response(interaction,f"Left {guild}")

	beta = app_commands.Group(name="beta", description="[DEV] The servers in the beta")

	@beta.command(name="add", description="[DEV] Lets a server use the beta bot")
	@app_commands.describe(server="The server's ID")
	@AccessControl().check_access("dev")
	async def beta_add(self, interaction: discord.Interaction, server: str) :
		"""
		[DEV] Adds a server to the beta, so its modules work on the beta bot. The server has to add the beta bot first. On any other bot this command only says that it isn't the beta bot.

		**Permissions:**
		- `Developer`
		"""
		if not is_beta_bot() :
			return await send_response(interaction, NO_BETA_BOT, ephemeral=True)
		guild = self.bot.get_guild(int(server)) if server.strip().isdecimal() else None
		if guild is None :
			return await send_response(interaction, "❌ I'm not in a server with that ID.", ephemeral=True)
		if not BetaTransactions().add(guild.id) :
			return await send_response(interaction, "❌ I don't know this server yet: I update my list of servers every hour. Try again later.", ephemeral=True)
		AccessControl().reload_beta()
		return await send_response(interaction, f"**{discord.utils.escape_markdown(guild.name)}** is in the beta. Its staff can switch modules on with `/modules switch`.", ephemeral=True)

	@beta.command(name="remove", description="[DEV] Takes a server out of the beta")
	@app_commands.describe(server="The server's ID")
	@AccessControl().check_access("dev")
	async def beta_remove(self, interaction: discord.Interaction, server: str) :
		"""
		[DEV] Takes a server out of the beta: its modules stop working on the beta bot at once. Its settings stay.

		**Permissions:**
		- `Developer`
		"""
		if not is_beta_bot() :
			return await send_response(interaction, NO_BETA_BOT, ephemeral=True)
		removed = server.strip().isdecimal() and BetaTransactions().remove(int(server))
		AccessControl().reload_beta()
		return await send_response(interaction, "The server is out of the beta." if removed else "❌ That server isn't in the beta.", ephemeral=True)

	@beta.command(name="list", description="[DEV] Shows the servers in the beta")
	@AccessControl().check_access("dev")
	async def beta_list(self, interaction: discord.Interaction) :
		"""
		[DEV] Shows which servers are in the beta.

		**Permissions:**
		- `Developer`
		"""
		if not is_beta_bot() :
			return await send_response(interaction, NO_BETA_BOT, ephemeral=True)
		lines = [f"- {discord.utils.escape_markdown(guild.name) if (guild := self.bot.get_guild(server_id)) else 'A server I left'} (`{server_id}`)"
		         for server_id in BetaTransactions().ids()]
		return await send_response(interaction, fit("\n".join(["Servers in the beta:", *lines]) if lines else "No server is in the beta."), ephemeral=True)

	standing = app_commands.Group(name="standing", description="[DEV] Who has no member standing, because they objected")

	@standing.command(name="off", description="[DEV] Turns member standing off for someone, on every server")
	@app_commands.describe(user="Who objected; an ID works too")
	@AccessControl().check_access("owner")
	async def standing_off(self, interaction: discord.Interaction, user: discord.User) :
		"""
		[DEV] Turns member standing off for someone who objected to it, on every server. Staff who look them up see that it is off because they objected, instead of a level. Warnings and other cases stay as they are.

		**Permissions:**
		- `Bot Owner`
		"""
		changed = StandingTransactions().switch_off(user.id)
		return await send_response(interaction, f"Member standing is {'now' if changed else 'already'} off for {user.mention} (`{user.id}`), on every server.", ephemeral=True)

	@standing.command(name="on", description="[DEV] Turns member standing back on for someone")
	@app_commands.describe(user="Whose; an ID works too")
	@AccessControl().check_access("owner")
	async def standing_on(self, interaction: discord.Interaction, user: discord.User) :
		"""
		[DEV] Turns member standing back on for someone, and forgets that they objected.

		**Permissions:**
		- `Bot Owner`
		"""
		changed = StandingTransactions().switch_on(user.id)
		return await send_response(interaction, f"Member standing is back on for {user.mention} (`{user.id}`)." if changed else f"❌ Member standing isn't off for {user.mention} (`{user.id}`).", ephemeral=True)

	@standing.command(name="list", description="[DEV] Shows for whom member standing is off")
	@AccessControl().check_access("owner")
	async def standing_list(self, interaction: discord.Interaction) :
		"""
		[DEV] Shows for whom member standing is off, and since when.

		**Permissions:**
		- `Bot Owner`
		"""
		lines = [f"- <@{row.user_id}> (`{row.user_id}`), since {discord.utils.format_dt(row.since, 'd')}" for row in StandingTransactions().all()]
		return await send_response(interaction, fit("\n".join(["Member standing is off for:", *lines]) if lines else "Member standing isn't off for anyone."), ephemeral=True)




async def setup(bot: Bot) :
	await bot.add_cog(
		Dev(bot),
	)
