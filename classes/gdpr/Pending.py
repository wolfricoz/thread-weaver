"""Features that are built but wait for the owner's approval of their GDPR review.

While a feature is in PENDING it does nothing: nothing is collected, calculated, sent, stored or shown, and its commands
and routes answer that it isn't available yet. No setting or environment variable can switch it on. Approving one is a
commit that removes its name here.

- standing_banwatch: member standing asking Banwatch for a number of bans. Approved, but Banwatch's own privacy policy has to
  name Community Weaver first. Then also remove "This isn't available yet." from `/standing banwatch` in modules/Standing.py, from
  STANDING_BANWATCH in resources/configs/ConfigMapping.py and from docs/changelog.md, and run docsGenerator.py. A test in
  test_standing_display.py fails until they agree. Member standing itself was approved on 2026-12-25.
- transcripts: also remove "This isn't available yet." from modules/Tickets.py, resources/configs/ConfigMapping.py and
  docs/changelog.md, and run docsGenerator.py. A test in test_transcripts.py fails until they agree. Tickets that were open
  before the approval never get a transcript: their members were told that nothing is stored. First: the owner reads the
  terms in classes/tickets/TranscriptTerms.py, and TRANSCRIPT_KEY is set in .env. Also mention transcripts in
  docs/modules.md, and in docs/dashboard.md that they can be read there.
"""

PENDING: frozenset[str] = frozenset({
	"standing_banwatch",
	"transcripts",
})


def is_pending(name: str) -> bool :
	return name in PENDING
