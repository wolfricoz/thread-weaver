"""Guided setup (runbook item 11-4): what /setup and the dashboard's automatic setup do. steps.py has the questions.

	Setup.starts(guild, modules)            # what goes on by itself once they are on; shown first
	Setup.switch_on(by, modules)            # switches the modules on
	for page in Setup.pages(by, modules) :  # the questions this member may answer, per module
		await Setup.save(by, page.step.module, {"channel" : [text_channel]})
	Setup.set_zone(by, "Amsterdam")

The checks are in here and in the write paths of the features, so both ways in have the same. Setup only switches modules
on, never off, and it makes no channels or roles.
"""
import inspect
import logging
from dataclasses import dataclass, field

import discord

from classes.automation.common import Refused, log_changes_by
from classes.kernel import Modules, ServerTime
from classes.kernel.StaffScopes import StaffGroupError
from classes.safety.AntiNuke import AntiNukeError
from classes.setup import steps
from classes.setup.steps import Question, SWITCH, Step
from resources.configs.ConfigMapping import ConfigMapping

# What the write paths raise when they refuse.
REFUSALS = (Refused, StaffGroupError, AntiNukeError)


# == Presets ==

@dataclass(frozen=True)
class Preset :
	"""A set of modules that suits a kind of server."""
	name: str
	label: str
	description: str
	chosen: tuple[str, ...] | None = None  # None: every module there is

	@property
	def modules(self) -> tuple[str, ...] :
		return self.chosen or tuple(module.name for module in Modules.switchable())


PRESETS = {preset.name : preset for preset in (
	Preset("forum_community", "Forum community", "for help and discussion forums",
	       (Modules.FORUMS, Modules.AUTOMOD, Modules.LOGGING)),
	Preset("safety", "Safety", "to protect the server and its members",
	       (Modules.MODERATION, Modules.AUTOMOD, Modules.SAFETY, Modules.LOGGING)),
	Preset("everything", "Everything", "every module"),
)}


# == Switching on ==

def in_order(modules) -> list[str] :
	"""The modules in the order of the registry, without the core. Raises Refused for one that doesn't exist."""
	wanted, known = {str(name).upper() for name in modules}, [module.name for module in Modules.switchable()]
	if unknown := sorted(wanted - set(known)) :
		raise Refused(f"These modules don't exist or can't be switched: {', '.join(unknown)}.")
	return [name for name in known if name in wanted]


def starts(guild: discord.Guild, modules) -> list[str] :
	"""A line per module that is off now and goes on with something as soon as it's on."""
	return [f"**{Modules.get(name).label}**: {what}" for name in in_order(modules)
	        if not Modules.is_enabled(guild.id, name) and (what := steps.of(name).starts(guild))]


def switch_on(by: discord.Member, modules) -> list[str] :
	"""Switches these on, as `/modules switch` does. Returns those that were off."""
	_may(by)
	guild = by.guild
	off = [name for name in in_order(modules) if not Modules.is_enabled(guild.id, name)]
	for name in off :
		Modules.set_enabled(guild.id, name, True)
	# A failed write is only logged, so look at what was really stored.
	saved = [name for name in off if Modules.is_enabled(guild.id, name)]
	if saved :
		log_changes_by(guild, by, {Modules.get(name).key : "ON" for name in saved})
	if failed := [Modules.get(name).label for name in off if name not in saved] :
		logging.error(f"Setup couldn't switch modules on in {guild.id}: {', '.join(failed)}")
		raise Refused(f"These modules could not be switched on: {', '.join(failed)}. Try again in a minute.")
	return saved


def _may(by: discord.Member) -> None :
	if not by.guild_permissions.manage_guild :
		raise Refused("You need Manage Server to set me up.")
	if Modules.outside_beta(by.guild.id) :
		raise Refused(Modules.NOT_IN_BETA)


# == Asking ==

@dataclass(frozen=True)
class Page :
	"""The questions of one module that this member may answer, and why not the others."""
	step: Step
	questions: tuple[Question, ...]
	not_yours: tuple[str, ...] = ()


def pages(by: discord.Member, modules) -> list[Page] :
	"""One for every module that has something to ask here. A question that modules share is only on the first."""
	found, seen = [], set()
	for name in in_order(modules) :
		step = steps.of(name)
		if step.done(by.guild) :
			continue
		mine, others = [], []
		for question in step.questions :
			if question in seen :
				continue
			seen.add(question)
			if why := question.refusal(by) :
				others.append(f"**{question.label}**: {why}")
			else :
				mine.append(question)
		if mine or others :
			found.append(Page(step, tuple(mine), tuple(others)))
	return found


def next_steps(guild: discord.Guild, modules) -> list[str] :
	"""What to do after setup, per module."""
	return [f"**{Modules.get(name).label}**: {steps.of(name).done(guild) or steps.of(name).next}" for name in in_order(modules)]


# == Saving ==

@dataclass
class Saved :
	"""How saving went: why something was refused, per question, and what the member should know."""
	refused: dict[str, str] = field(default_factory=dict)
	notes: list[str] = field(default_factory=list)


async def save(by: discord.Member, module: str, answers: dict[str, list | bool]) -> Saved :
	"""Saves the answers for one module: channels and roles as objects, choices as values. What is set already is left
	alone, and so is what isn't in `answers` or is empty. One refused answer doesn't stop the others."""
	step, result = steps.of(module), Saved()
	new = {}
	for question in step.questions :
		if question.key not in answers :
			continue
		if why := question.refusal(by) :
			result.refused[question.key] = why
		elif not Modules.is_enabled(by.guild.id, module) :
			result.refused[question.key] = str(Modules.ModuleDisabled(Modules.get(module)))
		elif (value := _changed(by.guild, question, answers[question.key])) is not None :
			new[question] = value
	if step.together :
		if new and not result.refused :
			await _try(result, next(iter(new)).key, step.together, by, {question.key : value for question, value in new.items()})
		return result
	for question, value in new.items() :
		await _try(result, question.key, question.save, by, value)
	return result


def _changed(guild: discord.Guild, question: Question, value: list | bool) -> list | bool | None :
	"""The part of an answer that isn't set yet; None if that's nothing."""
	now = question.current(guild)
	if question.kind == SWITCH :
		return value if value != now else None
	return [picked for picked in value[:question.most] if getattr(picked, "id", picked) not in now] or None


async def _try(result: Saved, key: str, function, *args) -> None :
	try :
		note = function(*args)
		if inspect.isawaitable(note) :
			note = await note
	except REFUSALS as refused :
		result.refused[key] = str(refused)
	else :
		if note :
			result.notes.append(note)


# == Time zone ==

def set_zone(by: discord.Member, text: str) -> str :
	"""What `/config timezone` does. Returns the zone's name."""
	_may(by)
	name = ServerTime.set_zone(by.guild.id, text)
	if name is None :
		close = ServerTime.search(text, limit=5) if text.strip() else []
		raise Refused("I don't know that time zone. " + (f"Did you mean {', '.join(f'`{zone}`' for zone in close)}?" if close else
		                                                 "Type a city near you, such as `Amsterdam`."))
	log_changes_by(by.guild, by, {ConfigMapping.TIMEZONE : name})
	return name
