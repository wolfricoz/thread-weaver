import re

from resources.configs.Limits import REGEX_MAX_LIMIT, REGEX_MIN_LIMIT


def verify_regex_length(pattern):
	"""True when the pattern is between REGEX_MIN_LIMIT and REGEX_MAX_LIMIT characters long (inclusive)."""
	return REGEX_MIN_LIMIT <= len(pattern) <= REGEX_MAX_LIMIT


def verify_regex_pattern(pattern: str):
	try :
		return re.compile(pattern)

	except re.error :
		return False
