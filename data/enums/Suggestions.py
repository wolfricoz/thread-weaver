from enum import StrEnum


class SuggestionStatus(StrEnum) :
	"""Where a suggestion stands. The value is what gets stored."""
	PENDING = "pending"
	APPROVED = "approved"
	DENIED = "denied"
	IMPLEMENTED = "implemented"

	@property
	def label(self) -> str :
		"""Also the name of the forum tag."""
		return self.value.capitalize()

	@property
	def emoji(self) -> str :
		return {"pending" : "⏳", "approved" : "✅", "denied" : "❌", "implemented" : "🎉"}[self.value]
