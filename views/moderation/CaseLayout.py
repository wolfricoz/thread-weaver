"""Shows a case or a member's history (classes/moderation/Cases.py writes the lines), in pages where needed."""
import discord

# Discord allows 4000 characters of text in one message; the buttons' labels don't count.
PAGE = 3500


def split_pages(lines: list[str]) -> list[str] :
	"""Divides the lines over pages. A line that is too long by itself is cut."""
	pages = [""]
	for line in lines :
		line = line[:PAGE]
		if pages[-1] and len(pages[-1]) + len(line) + 1 > PAGE :
			pages.append(line)
		else :
			pages[-1] += f"\n{line}" if pages[-1] else line
	return pages


class CaseLayout(discord.ui.LayoutView) :
	"""Lines of text with buttons to turn the page. Send it only to the person who asked."""

	def __init__(self, lines: list[str]) :
		super().__init__(timeout=900)
		self.pages = split_pages(lines)
		self.page = 0
		self.text = discord.ui.TextDisplay("")
		self.add_item(discord.ui.Container(self.text, accent_colour=discord.Colour.orange()))
		self.previous = discord.ui.Button(label="◀ Previous")
		self.next = discord.ui.Button(label="Next ▶")
		self.previous.callback, self.next.callback = self._previous, self._next
		if len(self.pages) > 1 :
			self.add_item(discord.ui.ActionRow(self.previous, self.next))
		self._show()

	def _show(self) -> None :
		number = f"\n-# Page {self.page + 1} of {len(self.pages)}" if len(self.pages) > 1 else ""
		self.text.content = self.pages[self.page] + number
		self.previous.disabled = self.page == 0
		self.next.disabled = self.page == len(self.pages) - 1

	async def _turn(self, interaction: discord.Interaction, to: int) -> None :
		self.page = min(max(to, 0), len(self.pages) - 1)
		self._show()
		await interaction.response.edit_message(view=self, allowed_mentions=discord.AllowedMentions.none())

	async def _previous(self, interaction: discord.Interaction) -> None :
		await self._turn(interaction, self.page - 1)

	async def _next(self, interaction: discord.Interaction) -> None :
		await self._turn(interaction, self.page + 1)
