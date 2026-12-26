"""/modmail and /reply: members message a server's staff by DM (section 07). The rules are in classes/tickets/Modmail.py."""
import discord
from discord import app_commands
from discord.ext.commands import Bot, Cog

from classes.automation.common import Refused, pages
from classes.kernel.Modules import TICKETS, ModuleCog
from classes.kernel.StaffScopes import MANAGE_TICKETS, require_scope
from classes.logging.entries import one_line
from classes.roles.RolePicks import say
from classes.support.Transformers import TextChannelOption
from classes.tickets import Modmail, Panels, Tickets
from database.transactions.ModmailTransactions import ModmailTransactions
from modules.Tickets import _here, _panel, _panels, refusals
from views.tickets.ModmailControls import MAX_REPLY


def _check_staff(interaction: discord.Interaction) -> None :
	"""For blocks: whoever may answer modmail."""
	if not Tickets.is_staff(interaction.user, Modmail.contact_type(interaction.guild.id), interaction.channel) :
		raise Refused("Only staff who handle modmail can do that.")


class ModmailCommands(ModuleCog, Cog) :
	"""Members message your staff by DM; staff answer from a thread."""
	module = TICKETS

	modmail = app_commands.Group(name="modmail", description="Let members message your staff by DM", guild_only=True)

	def __init__(self, bot: Bot) :
		self.bot = bot

	@app_commands.command(name="reply", description="Answer the member of this modmail ticket")
	@app_commands.describe(message="What the member gets", file="A file to send along, up to 8 MB")
	@app_commands.guild_only()
	async def reply(self, interaction: discord.Interaction, message: app_commands.Range[str, 1, MAX_REPLY],
	                file: discord.Attachment | None = None) :
		"""
		Sends your message to the member by DM, from a modmail thread, like its Reply button. Anything else you write in the
		thread is an internal note that the member never gets.

		The member sees your name and top role, or only *Staff of* the server if anonymous replies are on. If they can't get
		your message, the bot tells you and gives your text back.

		Permissions:
		- The staff role of the ticket's type, Manage Messages, Manage Threads, or a staff group that can handle tickets
		"""
		async with refusals(interaction) :
			ticket = _here(interaction)
			Modmail.check_reply(ticket, interaction.user, interaction.channel)
			await Tickets.answer(interaction, lambda : Modmail.reply_by(
				ticket.id, interaction.guild, interaction.user, message, file))

	@modmail.command(name="setup", description="Switch modmail on, or change it")
	@app_commands.describe(staff_role="The role that answers members", channel="Where the private threads go",
	                       anonymous="Set to True to hide the names of staff from members",
	                       panel="Also put a Contact staff button on this ticket panel")
	@app_commands.autocomplete(panel=_panels)
	@require_scope(MANAGE_TICKETS)
	async def setup_(self, interaction: discord.Interaction, staff_role: discord.Role | None = None,
	                 channel: TextChannelOption | None = None, anonymous: bool | None = None, panel: str | None = None) :
		"""
		Members send the bot a DM, and it opens a private thread for your staff role. A member who shares more than one server
		with modmail picks one from a list. What the member writes is passed on to the thread, and staff answer with `/reply`
		or the Reply button.

		Modmail is a ticket type called *Contact staff*. Change its name, button, first message or form with
		`/ticket type`.

		A member can send 10 messages a minute. Files up to 8 MB per message are passed on, bigger ones as a link.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			found = _panel(interaction, panel) if panel else None
			old = Modmail.contact_type(interaction.guild.id)
			if old is not None and found is not None and staff_role is None and channel is None and anonymous is None :
				kind = old
			else :
				kind = Modmail.set_up(interaction.user, staff_role, channel, anonymous)
			text = "Modmail is on: members can send me a DM to reach your staff. "
			if found is not None and found.id != kind.panel_id :
				kind = Panels.edit_type(interaction.user, kind, panel=found)
				if old is not None :
					await Panels.refresh(interaction.guild, old.panel_id)
			text += await Panels.refresh(interaction.guild, kind.panel_id)
			names = "only \"Staff of\" this server" if Modmail.is_anonymous(interaction.guild.id) else "the name and top role of staff"
			parent, role = interaction.guild.get_channel(kind.parent_id), interaction.guild.get_role(kind.staff_role_id)
			why = Panels.problem_of(interaction.guild, kind)
			await say(interaction, f"{text}\nMembers see {names} with a reply.\n"
			                       + (f"⚠️ It doesn't work yet: {why}" if why else Panels.notes(parent, role).strip()))

	@modmail.command(name="off", description="Switch modmail off")
	@require_scope(MANAGE_TICKETS)
	async def off(self, interaction: discord.Interaction) :
		"""
		Members can no longer reach your staff by DM. Close the open conversations first. Blocks are kept.

		Permissions:
		- Manage Server, or a staff group that can set up tickets
		"""
		await interaction.response.defer(ephemeral=True, thinking=True)
		async with refusals(interaction) :
			kind = Modmail.contact_type(interaction.guild.id)
			if kind is None :
				raise Refused("Modmail is already off.")
			Panels.remove_type(interaction.user, kind)
			await say(interaction, f"Modmail is off. {await Panels.refresh(interaction.guild, kind.panel_id)}")

	@modmail.command(name="block", description="Stop someone from messaging your staff through the bot")
	@app_commands.describe(user="Who to block", reason="Why; for staff, but the member can see it with /gdpr data")
	async def block(self, interaction: discord.Interaction, user: discord.User, reason: app_commands.Range[str, 1, 500]) :
		"""
		The member can't start modmail conversations with this server, and what they write in an open one isn't passed on.
		They aren't told that you blocked them; when they write, the bot says that it can't deliver their message. A block
		stays until you lift it, and doesn't stop them from opening other tickets.

		Permissions:
		- The staff role for modmail, Manage Messages, Manage Threads, or a staff group that can handle tickets
		"""
		async with refusals(interaction) :
			_check_staff(interaction)
			Modmail.block(interaction.user, user, reason)
			await say(interaction, f"Blocked {user.mention} from modmail.")

	@modmail.command(name="unblock", description="Let someone message your staff again")
	@app_commands.describe(user="Who to unblock")
	async def unblock(self, interaction: discord.Interaction, user: discord.User) :
		"""
		Lifts a block and deletes it.

		Permissions:
		- The staff role for modmail, Manage Messages, Manage Threads, or a staff group that can handle tickets
		"""
		async with refusals(interaction) :
			_check_staff(interaction)
			Modmail.unblock(interaction.user, user)
			await say(interaction, f"{user.mention} can use modmail again.")

	@modmail.command(name="blocks", description="Show who is blocked from modmail, and why")
	async def blocks(self, interaction: discord.Interaction) :
		"""
		Lists who is blocked, since when, by whom and why.

		Permissions:
		- The staff role for modmail, Manage Messages, Manage Threads, or a staff group that can handle tickets
		"""
		async with refusals(interaction) :
			_check_staff(interaction)
			lines = [f"- <@{row.user_id}> (`{row.user_id}`), {discord.utils.format_dt(row.created_at, 'd')}"
			         f"{f' by <@{row.blocked_by}>' if row.blocked_by else ''}: {one_line(row.reason)}"
			         for row in ModmailTransactions().blocks(interaction.guild.id)]
			for page in pages(lines or ["Nobody is blocked from modmail."]) :
				await say(interaction, page)


async def setup(bot: Bot) :
	await bot.add_cog(ModmailCommands(bot))
