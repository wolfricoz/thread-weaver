"""Counting what members do in the last few seconds, for rules about too much of something. In memory only."""
from collections import deque
from dataclasses import dataclass, field
from time import monotonic

# How often the ones nobody added to are cleared out, in additions.
SWEEP_EVERY = 500


@dataclass
class Counted :
	"""One message that was counted. `taken`: it already belongs to an earlier hit, which deletes it."""
	when: float
	channel_id: int
	message_id: int
	taken: bool = False
	# What the rule wants to remember about it.
	data: object = field(default=None, repr=False)


class Window :
	"""The messages of the last `seconds`, per key."""

	def __init__(self, seconds: float) :
		self.seconds = seconds
		self._kept: dict[object, deque[Counted]] = {}
		self._added = 0

	def add(self, key: object, message, data: object = None) -> list[Counted] :
		"""Counts a message and returns every one of this key that is still in the window, this one last."""
		now = monotonic()
		self._added += 1
		if self._added % SWEEP_EVERY == 0 :
			self._sweep(now)
		kept = self._kept.setdefault(key, deque())
		kept.append(Counted(now, message.channel.id, message.id, data=data))
		while now - kept[0].when > self.seconds :
			kept.popleft()
		return list(kept)

	def _sweep(self, now: float) -> None :
		for key in [key for key, kept in self._kept.items() if now - kept[-1].when > self.seconds] :
			del self._kept[key]

	def __len__(self) -> int :
		return len(self._kept)


def take_others(counted: list[Counted]) -> tuple[tuple[int, int], ...] :
	"""The earlier messages of a hit that no hit took yet, for Hit.others."""
	others = tuple((one.channel_id, one.message_id) for one in counted[:-1] if not one.taken)
	for one in counted :
		one.taken = True
	return others
