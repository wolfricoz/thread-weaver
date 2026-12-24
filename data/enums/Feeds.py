from enum import StrEnum


class FeedPause(StrEnum) :
	"""Why a feed isn't checked. The value is what gets stored."""
	STAFF = "staff"
	FAILED = "failed"
	NO_CHANNEL = "no channel"
	NO_PERMISSION = "no permission"

	@property
	def label(self) -> str :
		return {"staff"         : "paused by staff", "failed" : "paused: it couldn't be read",
		        "no channel"    : "paused: its channel was deleted",
		        "no permission" : "paused: I'm missing permissions in its channel"}[self.value]
