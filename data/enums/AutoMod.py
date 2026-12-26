"""What an automod rule can do with a message that breaks it, as stored in automod_rules and automod_infractions."""
from enum import StrEnum


class Action(StrEnum) :
	"""What automod does about a hit, from mild to severe. There is no ban: bans belong to Banwatch."""
	LOG = "log"
	DELETE = "delete"
	WARN = "warn"
	TIMEOUT = "timeout"
	KICK = "kick"


# From mild to severe: the strongest rule a message breaks decides what happens.
SEVERITY = {action : place for place, action in enumerate(Action)}
ACTION_LABELS = {
	Action.LOG     : "only log it",
	Action.DELETE  : "delete the message",
	Action.WARN    : "delete the message and warn",
	Action.TIMEOUT : "delete the message and time out",
	Action.KICK    : "delete the message and kick",
}
# In a list of what someone did.
DONE_LABELS = {
	Action.LOG     : "logged",
	Action.DELETE  : "message deleted",
	Action.WARN    : "warned",
	Action.TIMEOUT : "timed out",
	Action.KICK    : "kicked",
}
