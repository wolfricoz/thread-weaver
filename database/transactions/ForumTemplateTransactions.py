from sqlalchemy import delete, select, update

from database.database import ForumTemplates
from database.transactions.DatabaseTransactions import DatabaseTransactions


class ForumTemplateTransactions(DatabaseTransactions) :
	"""Rows of forum_templates: the questions of a forum's form, numbered from 1."""

	def questions(self, forum_id: int) -> list[ForumTemplates] :
		with self.createsession() as session :
			return list(session.scalars(select(ForumTemplates).where(ForumTemplates.forum_id == forum_id).order_by(
				ForumTemplates.position, ForumTemplates.id)))

	def add(self, forum_id: int, question: str, required: bool) -> int :
		"""Adds a question at the end. Returns its number."""
		position = len(self.questions(forum_id)) + 1
		with self.createsession() as session :
			session.add(ForumTemplates(forum_id=forum_id, position=position, question=question, required=required))
			self.commit(session)
		return position

	def remove(self, forum_id: int, position: int) -> bool :
		"""Removes a question and moves the ones after it up."""
		with self.createsession() as session :
			result = session.execute(delete(ForumTemplates).where(ForumTemplates.forum_id == forum_id,
			                                                      ForumTemplates.position == position))
			if result.rowcount :
				session.execute(update(ForumTemplates).where(ForumTemplates.forum_id == forum_id,
				                                             ForumTemplates.position > position).values(
					position=ForumTemplates.position - 1))
			self.commit(session)
			return result.rowcount > 0
