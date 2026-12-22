"""The kinds of case and where a case came from, as stored in mod_cases (section 03)."""
from enum import StrEnum


class CaseType(StrEnum) :
	"""What a case is about. There is no ban: bans belong to Banwatch."""
	WARN = "warn"
	TIMEOUT = "timeout"
	KICK = "kick"
	NOTE = "note"


class CaseSource(StrEnum) :
	"""Who or what opened a case. Everything but STAFF is automatic and has no moderator."""
	STAFF = "staff"
	AUTOMOD = "automod"
	ESCALATION = "escalation"
	SAFETY = "safety"


CASE_LABELS = {
	CaseType.WARN    : "⚠️ Warning",
	CaseType.TIMEOUT : "🔇 Timeout",
	CaseType.KICK    : "👢 Kick",
	CaseType.NOTE    : "📝 Note",
}
SOURCE_LABELS = {
	CaseSource.AUTOMOD    : "Automod",
	CaseSource.ESCALATION : "Escalation",
	CaseSource.SAFETY     : "Server protection",
}
