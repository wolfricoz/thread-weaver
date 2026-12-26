"""The private form behind /embed create and /embed edit: buttons that open the forms, with a live preview.

Nothing is stored until Save. What someone typed is never thrown away: a part that isn't right yet stays in the
draft, the message says what is wrong with it, and the preview shows the last version that was right.
"""
import copy
from collections.abc import Callable

import discord

from classes.automation import Embeds
from classes.automation.Embeds import LIMITS, BadEmbed
from classes.automation.common import Refused
from classes.automation.context import MESSAGE_PLACEHOLDERS, member_context
from classes.kernel.StaffScopes import MANAGE_EMBEDS, has_scope
from classes.templating import fit

LINK_ROOM = LIMITS["url"]
PLACEHOLDERS = ", ".join(f"`{{{name}}}`" for name in MESSAGE_PLACEHOLDERS)


def _input(label: str, value: str | None, limit: int, *, long=False, help_text: str | None = None) -> discord.ui.Label :
	return discord.ui.Label(text=label, description=help_text, component=discord.ui.TextInput(
		style=discord.TextStyle.paragraph if long else discord.TextStyle.short, required=False, max_length=limit,
		default=value or None))


class PartsModal(discord.ui.Modal) :
	"""A form for some parts of the embed; hands what was typed to submitted()."""

	def __init__(self, title: str, inputs: dict[str, discord.ui.Label], submitted) :
		super().__init__(title=title)
		self.inputs = inputs
		self.submitted = submitted
		for item in inputs.values() :
			self.add_item(item)

	def typed(self, part: str) -> str :
		component = self.inputs[part].component
		if isinstance(component, discord.ui.Select) :
			return component.values[0] if component.values else ""
		return component.value.strip()

	async def on_submit(self, interaction: discord.Interaction) :
		await self.submitted(interaction, {part : self.typed(part) for part in self.inputs})


class EmbedBuilder(discord.ui.View) :
	"""The buttons under the preview, for the one person who builds the embed."""

	def __init__(self, member: discord.Member, name: str, save: Callable[[dict], None], data: dict | None = None) :
		"""save(data) stores the embed, and raises Refused if it can't."""
		super().__init__(timeout=3600)
		self.member = member
		self.name = name
		self.save = save
		self.draft: dict = copy.deepcopy(data) if data else {}
		self.shown: discord.Embed | None = None
		self._update()

	# == Showing ==

	async def start(self, interaction: discord.Interaction) -> None :
		extra = {"embed" : self.shown} if self.shown else {}
		await interaction.response.send_message(self.text(), view=self, ephemeral=True, **extra)

	def _update(self) -> None :
		"""Checks the draft, and renews the preview if it's right."""
		self.problems: list[str] = []
		try :
			self.shown = Embeds.build(Embeds.check(self.draft), member_context(self.member, self.member.guild))
		except BadEmbed as e :
			if any(self.draft.values()) :
				self.problems = e.problems
			else :
				self.shown = None
		fields = self.draft.get("fields") or []
		self.save_button.disabled = bool(self.problems) or self.shown is None
		self.add_field.disabled = len(fields) >= LIMITS["fields"]
		self.remove_item(self.pick_field)
		if fields :
			self.pick_field.options = [discord.SelectOption(label=f"{number}. {field['name'] or '(no name)'}"[:100],
			                                                value=str(number - 1))
			                           for number, field in enumerate(fields, start=1)]
			self.add_item(self.pick_field)

	def text(self) -> str :
		lines = [f"**Embed `{self.name}`**, only visible to you until you post it. Press **Save** when it's done."]
		if self.problems :
			lines += ["⚠️ Not right yet, so the preview is still the previous version:",
			          *(f"- {problem}" for problem in self.problems)]
		elif self.shown is None :
			lines.append("Nothing to show yet. Start with **Texts**.")
		return fit("\n".join([*lines, f"-# You can use {PLACEHOLDERS}. The preview fills in your own name."]))

	async def _show(self, interaction: discord.Interaction) -> None :
		before = self.shown
		self._update()
		try :
			await interaction.response.edit_message(content=self.text(), embed=self.shown, view=self)
		except discord.HTTPException as e :
			if e.status != 400 :
				raise
			# Discord refuses something check() lets through, such as an address it can't use.
			self.shown = before
			self.problems = ["Discord doesn't accept this embed. Check the links."]
			self.save_button.disabled = True
			await interaction.response.edit_message(content=self.text(), embed=self.shown, view=self)

	async def interaction_check(self, interaction: discord.Interaction) -> bool :
		if interaction.user.id != self.member.id :
			return False
		if has_scope(interaction.user, MANAGE_EMBEDS, interaction.channel) :
			return True
		await interaction.response.send_message("You're no longer allowed to make embeds here.", ephemeral=True)
		return False

	# == The forms ==

	def _put(self, part: str, value: object) -> None :
		if value :
			self.draft[part] = value
		else :
			self.draft.pop(part, None)

	@discord.ui.button(label="Texts", style=discord.ButtonStyle.blurple)
	async def texts(self, interaction: discord.Interaction, button: discord.ui.Button) :
		colour = self.draft.get("color")
		await interaction.response.send_modal(PartsModal("Texts and colour", {
			"title"       : _input("Title", self.draft.get("title"), LIMITS["title"]),
			"description" : _input("Text", self.draft.get("description"), LIMITS["description"], long=True),
			"color"       : _input("Colour", f"#{colour:06X}" if isinstance(colour, int) else colour, 20,
			                       help_text="Like #5865F2"),
			"author"      : _input("Author", (self.draft.get("author") or {}).get("name"), LIMITS["author"],
			                       help_text="A small line above the title"),
			"footer"      : _input("Footer", (self.draft.get("footer") or {}).get("text"), LIMITS["footer"],
			                       help_text="A small line at the bottom"),
		}, self._set_texts))

	async def _set_texts(self, interaction: discord.Interaction, typed: dict[str, str]) -> None :
		for part in ("title", "description", "color") :
			self._put(part, typed[part])
		self._put("author", {"name" : typed["author"]} if typed["author"] else None)
		self._put("footer", {"text" : typed["footer"]} if typed["footer"] else None)
		await self._show(interaction)

	@discord.ui.button(label="Images", style=discord.ButtonStyle.blurple)
	async def images(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await interaction.response.send_modal(PartsModal("Images", {
			part : _input(label, (self.draft.get(part) or {}).get("url"), LINK_ROOM, help_text="A link: https://...")
			for part, label in (("image", "Large image"), ("thumbnail", "Small image, top right"))
		}, self._set_images))

	async def _set_images(self, interaction: discord.Interaction, typed: dict[str, str]) -> None :
		for part, link in typed.items() :
			self._put(part, {"url" : link} if link else None)
		await self._show(interaction)

	@discord.ui.button(label="Add a field", style=discord.ButtonStyle.blurple)
	async def add_field(self, interaction: discord.Interaction, button: discord.ui.Button) :
		await interaction.response.send_modal(self._field_form(None))

	@discord.ui.select(placeholder="Change or remove a field", row=1)
	async def pick_field(self, interaction: discord.Interaction, select: discord.ui.Select) :
		await interaction.response.send_modal(self._field_form(int(select.values[0])))

	def _field_form(self, index: int | None) -> PartsModal :
		field = {} if index is None else self.draft["fields"][index]

		async def submitted(interaction: discord.Interaction, typed: dict[str, str]) -> None :
			fields = self.draft.setdefault("fields", [])
			new = {"name" : typed["name"], "value" : typed["value"], "inline" : typed["inline"] == "yes"}
			if index is None :
				if new["name"] or new["value"] :
					fields.append(new)
			elif new["name"] or new["value"] :
				fields[index] = new
			else :
				del fields[index]
			self._put("fields", fields)
			await self._show(interaction)

		return PartsModal("Add a field" if index is None else f"Field {index + 1}", {
			"name"   : _input("Name", field.get("name"), LIMITS["field_name"],
			                  help_text=None if index is None else "Empty both to remove the field"),
			"value"  : _input("Text", field.get("value"), LIMITS["field_value"], long=True),
			"inline" : discord.ui.Label(text="Next to other fields?", component=discord.ui.Select(options=[
				discord.SelectOption(label="No, across the whole width", value="no", default=not field.get("inline")),
				discord.SelectOption(label="Yes, side by side", value="yes", default=bool(field.get("inline"))),
			])),
		}, submitted)

	@discord.ui.button(label="Save", style=discord.ButtonStyle.green)
	async def save_button(self, interaction: discord.Interaction, button: discord.ui.Button) :
		try :
			self.save(self.draft)
		except Refused as refused :
			await interaction.response.edit_message(content=fit(f"❌ {refused}\n{self.text()}"), embed=self.shown, view=self)
			return
		self.stop()
		await interaction.response.edit_message(
			content=f"Saved as `{self.name}`. Post it with `/embed post`.", embed=self.shown, view=None)
