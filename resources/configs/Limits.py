# This document defines the limits for free users with global variables to easily change them as needed without having to search through the code for them. These limits are used in various parts of the code to restrict access to certain features for free users.


# This is the maximum amount of words a free user can add to the blacklist
FREE_BLACKLIST_WORD_LIMIT = 15


# Controls the max size of a regex.
REGEX_MAX_LIMIT = 100
REGEX_MIN_LIMIT = 5

# The most characters Discord allows in one message from a bot.
DISCORD_MESSAGE_LIMIT = 2000

# The largest compiled size (re2's programsize) of a trigger's regex. Length alone doesn't keep a pattern fast:
# (.{1,30}){1,30}x is 16 characters and takes 30 ms on a long message. Below this size the slowest take a few ms,
# ordinary ones microseconds.
REGEX_MAX_PROGRAM_SIZE = 1500
