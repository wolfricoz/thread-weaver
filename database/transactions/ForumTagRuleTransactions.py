from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select, update

from database.database import ForumTagRules
from database.transactions.DatabaseTransactions import DatabaseTransactions


class ForumTagRuleTransactions(DatabaseTransactions) :
	"""Rows of forum_tag_rules: a forum's tag rules (classes/discordcontrollers/forum/TagRules.py)."""

	def add(self, forum_id: int, rule_type: str, tag_ids: list[int], *, minimum: int | None = None,
	        pattern: str | None = None, alert_role: int | None = None, alert_channel: int | None = None,
	        cooldown: int | None = None) -> int :
		with self.createsession() as session :
			rule = ForumTagRules(forum_id=forum_id, rule_type=rule_type, tags=",".join(str(t) for t in tag_ids),
			                     minimum=minimum, pattern=pattern, alert_role=alert_role, alert_channel=alert_channel,
			                     cooldown=cooldown)
			session.add(rule)
			self.commit(session)
			return rule.id

	def for_forum(self, forum_id: int, rule_type: str | None = None) -> list[ForumTagRules] :
		with self.createsession() as session :
			query = select(ForumTagRules).where(ForumTagRules.forum_id == forum_id)
			if rule_type is not None :
				query = query.where(ForumTagRules.rule_type == rule_type)
			return list(session.scalars(query.order_by(ForumTagRules.id)))

	def delete(self, forum_id: int, rule_id: int) -> bool :
		"""Only deletes the rule if it belongs to this forum, so an id from another server does nothing."""
		with self.createsession() as session :
			result = session.execute(
				delete(ForumTagRules).where(ForumTagRules.id == rule_id, ForumTagRules.forum_id == forum_id))
			self.commit(session)
			return result.rowcount > 0

	def delete_type(self, forum_id: int, rule_type: str) -> int :
		with self.createsession() as session :
			result = session.execute(
				delete(ForumTagRules).where(ForumTagRules.forum_id == forum_id, ForumTagRules.rule_type == rule_type))
			self.commit(session)
			return result.rowcount

	def claim_alert(self, rule_id: int, now: datetime, cooldown: timedelta) -> bool :
		"""True if the alert may be sent now, and starts its cooldown; False while it's still cooling down."""
		with self.createsession() as session :
			result = session.execute(update(ForumTagRules).where(
				ForumTagRules.id == rule_id,
				or_(ForumTagRules.last_alert_at.is_(None), ForumTagRules.last_alert_at <= now - cooldown),
			).values(last_alert_at=now))
			self.commit(session)
			return result.rowcount > 0
