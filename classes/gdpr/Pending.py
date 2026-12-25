"""Features that are built but wait for the owner's approval of their GDPR review.

While a feature is in PENDING it does nothing: nothing is collected, calculated, sent, stored or shown, and its commands
and routes answer that it isn't available yet. No setting or environment variable can switch it on. Approving one is a
commit that removes its name here.

- standing: also remove "This isn't available yet." from modules/Standing.py, resources/configs/ConfigMapping.py and
  docs/changelog.md, and run docsGenerator.py. A test in test_standing_display.py fails until they agree.
"""

PENDING: frozenset[str] = frozenset({
	"standing",
})


def is_pending(name: str) -> bool :
	return name in PENDING
