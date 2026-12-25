"""Automatic setup for the dashboard (runbook item 11-4): the same steps as `/setup`, through classes/setup/.

GET tells what can be asked, with what is set now; POST does it all at once. The dashboard shows two things before it
sends a POST, as /setup does: each question's `help`, and what goes on by itself once a module is on (`starts`). If there is
any of the latter, POST answers 409 until `confirmed` is true.

	{"preset": "safety", "answers": {"LOGGING": {"channel": ["123"]}, "SAFETY": {"antinuke": true}}, "timezone": "Europe/Amsterdam"}

An answer is a list of IDs or values, or true or false for a switch. Everything is looked up and checked before anything is
changed. After that, an answer that the bot refuses is in `refused` with the reason, and the others are saved.
"""
from typing import Annotated

import discord
from fastapi import HTTPException
from pydantic import Field, StrictBool

from api.helpers.setup import Body, MAX_ID, asks, channel_of, readable, role_of, setup_router
from classes import configsetup
from classes.automation.common import Refused
from classes.kernel import Modules, ServerTime
from classes.setup import Setup, steps
from classes.setup.steps import CHANNEL_KINDS, CHOICE, Question, ROLE, SWITCH

router = setup_router()

Answer = StrictBool | Annotated[list[str | int], Field(max_length=steps.MAX_PICKS)]


class AutoSetup(Body) :
	"""What to set up: a preset or a list of modules, and the answers by module and question."""
	preset: str | None = None
	modules: Annotated[list[str], Field(max_length=100)] | None = None
	answers: dict[str, dict[str, Answer]] = {}
	timezone: Annotated[str, Field(max_length=100)] | None = None
	confirmed: StrictBool = False


# == Reading ==

def question_data(by: discord.Member, question: Question) -> dict :
	now, why = question.current(by.guild), question.refusal(by)
	return {"key"     : question.key, "label" : question.label, "help" : readable(by.guild, question.text(by.guild)),
	        "kind"    : question.kind, "most" : question.most,
	        "options" : [{"value" : value, "label" : label, "description" : text} for value, label, text in question.options],
	        "value"   : now if isinstance(now, bool) else [str(value) for value in now],
	        # Why this member can't answer it; null if they can.
	        "refused" : why}


def module_data(by: discord.Member, module: Modules.Module) -> dict :
	step, guild = steps.of(module.name), by.guild
	done, starts = step.done(guild), Setup.starts(guild, [module.name])
	return {"name"      : module.name, "label" : module.label, "description" : module.description,
	        "enabled"   : Modules.is_enabled(guild.id, module.name),
	        "starts"    : readable(guild, starts[0]) if starts else None,
	        "questions" : [] if done else [question_data(by, question) for question in step.questions],
	        "next"      : readable(guild, done or step.next)}


@router.get("/config/{guildid}/autosetup")
async def get_auto_setup(guildid: int, by: discord.Member = asks(permission="manage_guild")) :
	"""The presets, and per module what is asked, what is set now and whether this member may answer it."""
	return {"presets"  : [{"name" : preset.name, "label" : preset.label, "description" : preset.description,
	                       "modules" : list(preset.modules)} for preset in Setup.PRESETS.values()],
	        "modules"  : [module_data(by, module) for module in Modules.switchable()],
	        "timezone" : ServerTime.zone_name(guildid)}


# == Setting up ==

def chosen_modules(wanted: AutoSetup) -> list[str] :
	if (wanted.preset is None) == (wanted.modules is None) :
		raise Refused("Send a preset or a list of modules, one of the two.")
	if wanted.preset is None :
		modules = Setup.in_order(wanted.modules)
	elif wanted.preset in Setup.PRESETS :
		modules = list(Setup.PRESETS[wanted.preset].modules)
	else :
		raise Refused(f"There is no preset {wanted.preset}. Pick one of {', '.join(Setup.PRESETS)}.")
	if not modules :
		raise Refused("Pick at least one module.")
	return modules


def read_answers(by: discord.Member, wanted: AutoSetup, modules: list[str]) -> dict[str, dict] :
	"""The answers by module, looked up in the server. Raises before anything is changed."""
	found = {}
	for name, answers in wanted.answers.items() :
		if name not in modules :
			raise Refused(f"There are answers for {name}, but that module isn't being set up.")
		step = steps.of(name)
		if answers and (why := step.done(by.guild)) :
			raise Refused(why)
		questions = {question.key : question for question in step.questions}
		if unknown := sorted(set(answers) - set(questions)) :
			raise Refused(f"{name} doesn't ask {', '.join(unknown)}.")
		for key in answers :
			if why := questions[key].refusal(by) :
				raise HTTPException(status_code=403, detail=f"{questions[key].label}: {why}")
		found[name] = {key : read_answer(by.guild, questions[key], answer) for key, answer in answers.items()}
	return found


def read_answer(guild: discord.Guild, question: Question, answer: bool | list) -> bool | list :
	if isinstance(answer, bool) != (question.kind == SWITCH) :
		raise Refused(f"{question.label}: send {'true or false' if question.kind == SWITCH else 'a list'}.")
	if question.kind == SWITCH :
		return answer
	values = list(dict.fromkeys(str(value) for value in answer))
	if len(values) > question.most :
		raise Refused(f"{question.label}: pick at most {question.most}.")
	if question.kind == CHOICE :
		if unknown := sorted(set(values) - {value for value, _, _ in question.options}) :
			raise Refused(f"{question.label}: there is no {', '.join(unknown)}.")
		return values
	if not all(value.isascii() and value.isdecimal() and 0 < int(value[:20]) <= MAX_ID for value in values) :
		raise Refused(f"{question.label}: send IDs.")
	if question.kind == ROLE :
		return [role_of(guild, int(value)) for value in values]
	return [channel_of(guild, int(value), CHANNEL_KINDS[question.kind]) for value in values]


@router.post("/config/{guildid}/autosetup")
async def auto_setup(guildid: int, wanted: AutoSetup, by: discord.Member = asks(permission="manage_guild")) :
	"""Switches the modules on, saves the answers and the time zone, and returns the permission check."""
	guild, modules = by.guild, chosen_modules(wanted)
	answers = read_answers(by, wanted, modules)
	if (starts := Setup.starts(guild, modules)) and not wanted.confirmed :
		raise HTTPException(status_code=409, detail="These were set up before and go on as soon as the module is on. Send "
		                                            "confirmed: true once the member has seen this. "
		                                            + readable(guild, " ".join(f"{line}." for line in starts)))
	if wanted.timezone is not None :
		Setup.set_zone(by, wanted.timezone)  # first: it refuses a zone that doesn't exist, and then nothing else has changed
	switched, refused, notes = Setup.switch_on(by, modules), [], []
	for name in modules :
		if name in answers :
			saved = await Setup.save(by, name, answers[name])
			refused += [{"module" : name, "question" : key, "reason" : readable(guild, why)} for key, why in saved.refused.items()]
			notes += [readable(guild, note) for note in saved.notes]
	return {"message"     : f"{guild.name} is set up" + (", except for what was refused" if refused else ""),
	        "switched_on" : switched, "refused" : refused, "notes" : notes,
	        "next"        : [readable(guild, line) for line in Setup.next_steps(guild, modules)],
	        "check"       : configsetup.audit_permissions(guild, by.id)}
