"""What Community Weaver lets Sentry see (sentry-sdk 3.x). Used by main.py's sentry_sdk.init().

Based on AgeVerifier's scrubber, configured like Banwatch's (both run the same three layers; Banwatch is on 3.x,
which has the data_collection option for layer 1). Community Weaver reads forum posts and
messages for automod, and its log lines and exceptions quote thread titles, usernames and post content. None of
that belongs in Sentry, which is for stack traces. Three layers keep it out:

1. DATA_COLLECTION turns off what the SDK collects on its own: user identity and IP, HTTP bodies, cookies and IP
   headers. Stack-frame variables are allowlisted: every variable name is kept, but only names that mark an
   id, count or status keep their value (in the SDK, and again in scrub_event as a backstop). A denylist is not enough: a discord.Message or a thread
   title in a variable called `entry` or `text` carries content under any name.
2. main.py sends only WARNING+ log records as breadcrumbs, so the routine INFO stream (which names users and
   servers and quotes command arguments) never leaves the machine.
3. scrub_text is the backstop for strings that still reach an event (exception messages, log lines): anything
   the bot quotes in `backticks` (its convention for thread titles, matched words and other user content) is
   replaced, and so is everything after a "reason", "note", "content" or "title" marker, and anything shaped
   like a date (as in the sister bots). The user is reduced to their id. Over-filtering a debugging string is
   fine; leaking a member's post is not.

redact_arguments() is for the command context attached to the bot's own events (modules/logs.py).
"""
import re
from typing import Any

FILTERED = "[Filtered]"

# Matched case-insensitively against the variable name. Careful with short terms: "id" would also match
# "valid" and "idle", so ids are matched as "_id", "uid", "gid" or (in scrub_event) a name that is exactly "id".
_SAFE_VARIABLE_TERMS = ("_id", "uid", "gid", "count", "status", "index", "priority", "attempt", "total",
                        "page", "limit", "maximum", "level", "retries", "days")
_SAFE_VARIABLE_NAMES = {"id"}
_IP_TERMS = ["forwarded", "-ip", "remote-", "via", "-user"]

# sentry-sdk 3.x collects user info, IPs and unscrubbed local variables by default; this turns that off.
DATA_COLLECTION = {
	"user_info"             : False,
	"http_bodies"           : [],
	"http_headers"          : {"request" : {"mode" : "denylist", "terms" : _IP_TERMS}},
	"cookies"               : {"mode" : "denylist", "terms" : _IP_TERMS},
	"url_query_params"      : {"mode" : "denylist", "terms" : _IP_TERMS},
	"queues"                : False,
	"gen_ai"                : {"inputs" : False, "outputs" : False},
	"mcp"                   : {"inputs" : False, "outputs" : False},
	"stack_frame_variables" : {"mode" : "allowlist", "terms" : list(_SAFE_VARIABLE_TERMS)},
}

# 01/31/2000, 1-31-00, 2000-01-31, 31.01.2000.
_DATE = re.compile(r"\b(\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4})\b")
# "reason: x", "reason x", "reason=x", "with reason:\nx", same for the other markers. Everything after the
# marker goes, newlines included, because the free text is usually the last and longest part of the line.
_MARKER = re.compile(r"(\b(?:reason|notes?|content|title)\b\s*[:=]?\s*)\S.*", re.IGNORECASE | re.DOTALL)
# `thread title`, `blacklisted word`: the bot's own messages quote user content in backticks.
_QUOTED = re.compile(r"`[^`]+`")
# The address of a ban count (classes/banwatch.py), which Sentry's aiohttp integration remembers, ends in who it is about.
_BAN_COUNT = re.compile(r"(/bans/count/)\w+")

# Slash-command options whose text value is kept in the command context: fixed choices and ids. Every other
# text option (names, words, patterns, messages) is free text a member or moderator typed, so it is redacted.
SAFE_TEXT_OPTIONS = {"action", "operation", "option", "key", "role", "type", "mode", "server_id"}
_TEXT_OPTION_TYPE = 3


# ============================================================
def scrub_text(text: Any) -> Any :
	"""Replaces quoted text, whatever follows a marker, and dates. Non-strings are returned unchanged."""
	if not isinstance(text, str) :
		return text
	text = _BAN_COUNT.sub(rf"\1{FILTERED}", text)
	text = _QUOTED.sub(f"`{FILTERED}`", text)
	text = _MARKER.sub(lambda match : match.group(1) + FILTERED, text)
	return _DATE.sub(FILTERED, text)


# ============================================================
def redact_arguments(options: list[dict] | None) -> str :
	"""Renders slash-command options for logs and Sentry, with free-text values redacted.

	Subcommands (type 1) and groups (type 2) carry the real options one level down. Ids, numbers, booleans
	and the text options in SAFE_TEXT_OPTIONS keep their value.
	"""

	def leaf_options(items) :
		for option in items or [] :
			if option.get("type") in (1, 2) :
				yield from leaf_options(option.get("options"))
			elif "value" not in option :
				continue
			elif option.get("type") == _TEXT_OPTION_TYPE and option.get("name") not in SAFE_TEXT_OPTIONS :
				yield f"{option.get('name')}: [redacted]"
			else :
				yield f"{option.get('name')}: {option['value']}"

	try :
		data = list(leaf_options(options))
	except (TypeError, AttributeError) :
		return "No data"
	return ", ".join(data) if data else "No data"


# ============================================================
def _scrub(value: Any) -> Any :
	"""scrub_text applied to every string in a nested dict/list, as found in contexts and breadcrumb data."""
	if isinstance(value, str) :
		return scrub_text(value)
	if isinstance(value, dict) :
		return {key : _scrub(item) for key, item in value.items()}
	if isinstance(value, list) :
		return [_scrub(item) for item in value]
	return value


# ============================================================
def _is_safe_variable(name: str) -> bool :
	lowered = name.lower()
	return lowered in _SAFE_VARIABLE_NAMES or any(term in lowered for term in _SAFE_VARIABLE_TERMS)


def _filter_frame_vars(variables: dict) -> dict :
	"""Keeps every name, but only the values of names that mark an id, count or status."""
	return {name : (value if _is_safe_variable(name) else FILTERED) for name, value in variables.items()}


def _scrub_frames(stacktrace: dict | None) -> None :
	for frame in (stacktrace or {}).get("frames") or [] :
		if isinstance(frame.get("vars"), dict) :
			frame["vars"] = _filter_frame_vars(frame["vars"])


# ============================================================
def scrub_breadcrumb(crumb: dict, hint: dict) -> dict :
	"""before_breadcrumb hook."""
	if "message" in crumb :
		crumb["message"] = scrub_text(crumb["message"])
	if "data" in crumb :
		crumb["data"] = _scrub(crumb["data"])
	return crumb


# ============================================================
def scrub_event(event: dict, hint: dict) -> dict :
	"""before_send hook: scrubs the user, request, messages, exceptions, frames, breadcrumbs and contexts."""
	user = event.get("user")
	if isinstance(user, dict) :
		# The id is what ties an error to a support ticket; the name, email and IP add nothing to that.
		event["user"] = {"id" : user["id"]} if "id" in user else {}

	request = event.get("request")
	if isinstance(request, dict) :
		for key in ("data", "cookies", "query_string", "env") :
			request.pop(key, None)

	if "message" in event :
		event["message"] = scrub_text(event["message"])
	logentry = event.get("logentry")
	if isinstance(logentry, dict) :
		for key in ("message", "formatted") :
			if key in logentry :
				logentry[key] = scrub_text(logentry[key])
		if "params" in logentry :
			logentry["params"] = _scrub(logentry["params"])

	for exception in (event.get("exception") or {}).get("values") or [] :
		if "value" in exception :
			exception["value"] = scrub_text(exception["value"])
		_scrub_frames(exception.get("stacktrace"))

	for thread in (event.get("threads") or {}).get("values") or [] :
		_scrub_frames(thread.get("stacktrace"))

	breadcrumbs = event.get("breadcrumbs")
	if isinstance(breadcrumbs, dict) and "values" in breadcrumbs :
		breadcrumbs["values"] = [scrub_breadcrumb(crumb, {}) for crumb in breadcrumbs["values"]]

	for key in ("contexts", "extra") :
		if key in event :
			event[key] = _scrub(event[key])
	return event
