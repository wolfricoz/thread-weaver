"""Regexes that staff write. They are checked with the engine they run on: re2, which can't be made to hang.

Python's `re` accepts more than re2 does (look-arounds, back-references). A pattern saved while it was checked with
`re` can still be in the database, so first_match() leaves out the ones that don't work instead of failing on all.
"""
import functools
import logging
from collections.abc import Iterable

import re2

from resources.configs.Limits import REGEX_MAX_LIMIT, REGEX_MIN_LIMIT


def verify_regex_length(pattern):
	"""True when the pattern is between REGEX_MIN_LIMIT and REGEX_MAX_LIMIT characters long (inclusive)."""
	return REGEX_MIN_LIMIT <= len(pattern) <= REGEX_MAX_LIMIT


def _compile(pattern: str) :
	options = re2.Options()
	options.case_sensitive = False
	options.log_errors = False
	return re2.compile(pattern, options=options)


def verify_regex_pattern(pattern: str):
	"""The compiled pattern, or False if re2 can't use it."""
	try :
		return _compile(pattern)
	except (re2.error, UnicodeError) :
		return False


@functools.lru_cache(maxsize=2048)
def stored_pattern(pattern: str) :
	"""A stored pattern, compiled; None if it can't be used. Remembered, so a bad one is logged once and not for every
	message."""
	try :
		return _compile(pattern)
	except (re2.error, UnicodeError) as e :
		logging.warning(f"Skipping the stored regex {pattern!r}: {e}")
		return None


def first_match(patterns: Iterable[str], text: str) :
	"""The first place in the text where one of the stored patterns matches, or None. Bad patterns are skipped."""
	usable = [pattern for pattern in patterns if stored_pattern(pattern)]
	if not usable :
		return None
	together = verify_regex_pattern("|".join(usable))
	if together :
		return together.search(text)
	# Each works alone, but together they are too much for re2.
	found = [match for pattern in usable if (match := stored_pattern(pattern).search(text))]
	return min(found, key=lambda match : match.start(), default=None)
