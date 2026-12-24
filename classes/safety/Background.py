"""Work for an emergency: beside the queue, and never waited for by the queue itself.

	await urgent(member.edit(roles=[]))       # through the fastlane; returns the result, raises what went wrong
	spawn(Panic.on(guild), "panic mode")      # on its own, for listeners and queued tasks that must not wait

Never await urgent() inside a queued or fastlane task: those have a few places, and it would hold one while it waits
for another.
"""
import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

from classes.kernel.Queue import Queue

# The loop only keeps weak references to tasks.
_tasks: set[asyncio.Task] = set()


async def urgent(work: Coroutine) -> Any :
	"""Runs this in the fastlane, and returns or raises what it does. Raises TimeoutError if the queue gave up on it."""
	result, error = None, None

	async def run() :
		nonlocal result, error
		try :
			result = await work
		except asyncio.CancelledError :
			error = TimeoutError("It took too long")
			raise
		except Exception as e :
			error = e

	await Queue().fastlane(run())
	if error is not None :
		raise error
	return result


def spawn(work: Coroutine, what: str) -> asyncio.Task :
	"""Starts this now, on its own. A failure is logged by its kind only: the text can quote someone's data."""

	async def run() :
		try :
			return await work
		except Exception as e :
			logging.error(f"Safety: {what} failed: {type(e).__name__}", exc_info=True)

	task = asyncio.get_running_loop().create_task(run())
	_tasks.add(task)
	task.add_done_callback(_tasks.discard)
	return task
