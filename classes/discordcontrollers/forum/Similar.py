"""Similar-post suggestions (section 02, roadmap item 2; runbook item 02-3).

A new post's companion message lists up to 3 similar posts from the same forum, solved ones first, so members
find an existing answer. It uses the duplicate check's similarity() (AutoMod.py) with a lower bar. Blocking
duplicates stays its own per-forum setting and is unchanged.

To keep it cheap, titles are compared across the forum's open posts and its most recent archived ones; only the
closest few get their starter message fetched and compared too.
"""
import logging
from collections import OrderedDict
from dataclasses import dataclass

import discord
from discord_py_utilities.messages import fetch_message_or_none

from classes.discordcontrollers.forum import Solved
from classes.discordcontrollers.forum.AutoMod import similarity
from database.transactions.ForumThreadTransactions import ForumThreadTransactions
from views.forum import PostCompanion

MAX_SUGGESTIONS = 3
MIN_SIMILARITY = 0.5
ARCHIVED_LIMIT = 100
CONTENT_CHECKS = 5
_CACHE_SIZE = 500


@dataclass(frozen=True)
class Suggestion :
	thread_id: int
	title: str
	url: str
	score: float
	solved: bool


# The companion message is rebuilt when a post's state changes; keep each post's suggestions so a rebuild doesn't
# search the forum again. Lost on restart, when the next rebuild searches once more.
_cache: "OrderedDict[int, list[Suggestion]]" = OrderedDict()


async def starter_content(thread: discord.Thread) -> str :
	message = thread.starter_message or await fetch_message_or_none(thread, thread.id)
	return message.content if message else ""


async def find_similar(thread: discord.Thread) -> list[Suggestion] :
	forum = thread.parent
	if not isinstance(forum, discord.ForumChannel) :
		return []
	candidates: dict[int, discord.Thread] = {t.id : t for t in forum.threads if t.id != thread.id}
	try :
		async for archived in forum.archived_threads(limit=ARCHIVED_LIMIT) :
			if archived.id != thread.id :
				candidates.setdefault(archived.id, archived)
	except discord.Forbidden :
		logging.info(f"Similar posts: can't read archived posts in {forum.id}")
	if not candidates :
		return []

	title = thread.name.lower()
	scored = sorted(((similarity(title, c.name.lower()), c) for c in candidates.values()), key=lambda p : p[0],
	                reverse=True)
	content = (await starter_content(thread)).lower()
	results = []
	for position, (score, candidate) in enumerate(scored) :
		if position < CONTENT_CHECKS and content :
			other = (await starter_content(candidate)).lower()
			if other :
				score = max(score, similarity(content, other))
		if score >= MIN_SIMILARITY :
			results.append((score, candidate))

	tag = Solved.solved_tag(forum)
	solved = ForumThreadTransactions().solved_ids([c.id for _, c in results])
	suggestions = [Suggestion(c.id, c.name, c.jump_url, score,
	                          c.id in solved or bool(tag and any(t.id == tag.id for t in c.applied_tags)))
	               for score, c in results]
	suggestions.sort(key=lambda s : (s.solved, s.score), reverse=True)
	return suggestions[:MAX_SUGGESTIONS]


def render(suggestions: list[Suggestion]) -> str | None :
	if not suggestions :
		return None
	lines = ["**Similar posts:** one of these may already answer it."]
	for s in suggestions :
		# Titles are members' text: without escape_mentions a post named "@everyone" would ping through the bot.
		title = discord.utils.escape_mentions(discord.utils.escape_markdown(s.title)).replace("[", "(").replace("]", ")")
		lines.append(f"{'✅' if s.solved else '•'} [{title}]({s.url}){' (solved)' if s.solved else ''}")
	return "\n".join(lines)


async def section(context: PostCompanion.CompanionContext) -> str | None :
	"""The companion section: computed once per post, then served from the cache."""
	thread_id = context.thread.id
	if thread_id not in _cache :
		_cache[thread_id] = await find_similar(context.thread)
		while len(_cache) > _CACHE_SIZE :
			_cache.popitem(last=False)
	return render(_cache[thread_id])


PostCompanion.add_section("similar", section, order=20)
