"""Post content, thread titles, usernames and moderators' free text must not reach Sentry (classes/sentry_privacy.py).

Based on AgeVerifier's test, with Banwatch's sentry-sdk 3.x options. The unit tests cover the scrubbers on hand-built payloads. The
end-to-end test runs the real sentry-sdk client with the same options as main.py and a transport that keeps
envelopes in memory, so it also catches an SDK upgrade that renames or ignores an option.
"""
import json
import logging
import unittest
from types import SimpleNamespace

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

from classes.sentry_privacy import DATA_COLLECTION, FILTERED, redact_arguments, scrub_breadcrumb, scrub_event, \
	scrub_text
from modules.logs import Logging

# Built at runtime so the values never appear in this file: sentry-sdk sends source context lines, and a
# literal here would show up in the payload and fail the end-to-end assertions for the wrong reason.
POST = "-".join(["q7x", "selling", "k2"]) + " my old keyboard, DM me"
POST_MARKER = POST.split(" ")[0]
TITLE = "-".join(["z9w", "thread", "p4"])
USERNAME = "".join(["sample", "member", "42"])
DATE = "/".join(["03", "14", "1999"])


class ScrubText(unittest.TestCase) :

	def test_quoted_text_is_filtered(self) :
		for text in (f"`{TITLE}` has been automatically removed because it exceeded the 30-day age limit.",
		             f"Your message contains a blacklisted word: `{POST_MARKER}`") :
			with self.subTest(text=text) :
				scrubbed = scrub_text(text)
				self.assertNotIn(TITLE, scrubbed)
				self.assertNotIn(POST_MARKER, scrubbed)
				self.assertIn(FILTERED, scrubbed)

	def test_everything_after_a_marker_is_filtered(self) :
		for text in (f"blocked with reason: {POST}", f"note={POST}", f"content:\n{POST}", f"title {TITLE} too long") :
			with self.subTest(text=text) :
				scrubbed = scrub_text(text)
				self.assertNotIn(POST_MARKER, scrubbed)
				self.assertNotIn(TITLE, scrubbed)

	def test_dates_are_filtered(self) :
		self.assertNotIn(DATE, scrub_text(f"posted on {DATE} by 1"))

	def test_text_without_personal_data_is_untouched(self) :
		self.assertEqual(scrub_text("Could not reach guild 123: Forbidden"), "Could not reach guild 123: Forbidden")
		self.assertEqual(scrub_text("a reasonable timeout"), "a reasonable timeout")

	def test_non_strings_pass_through(self) :
		self.assertEqual(scrub_text(42), 42)
		self.assertIsNone(scrub_text(None))


class ScrubEvent(unittest.TestCase) :

	def test_user_is_reduced_to_the_id(self) :
		event = scrub_event({"user" : {"id" : 1, "username" : USERNAME, "ip_address" : "203.0.113.7"}}, {})
		self.assertEqual(event["user"], {"id" : 1})

	def test_request_body_cookies_and_query_are_dropped(self) :
		event = scrub_event({"request" : {"url" : "https://x/premium", "data" : {"post" : POST}, "cookies" : "s=1",
		                                  "query_string" : f"q={POST_MARKER}"}}, {})
		self.assertEqual(event["request"], {"url" : "https://x/premium"})

	def test_frame_variables_keep_names_but_only_safe_values(self) :
		event = {"exception" : {"values" : [{"stacktrace" : {"frames" : [{"vars" : {
			"user_id" : "1", "guild_id" : "2", "count" : "3", "id" : "4", "days" : "30",
			"message" : f"<Message content='{POST}'>", "thread" : f"<Thread name='{TITLE}'>",
			"author" : USERNAME, "valid" : "x"}}]}}]}}
		frame_vars = scrub_event(event, {})["exception"]["values"][0]["stacktrace"]["frames"][0]["vars"]
		self.assertEqual({k : frame_vars[k] for k in ("user_id", "guild_id", "count", "id", "days")},
		                 {"user_id" : "1", "guild_id" : "2", "count" : "3", "id" : "4", "days" : "30"})
		for name in ("message", "thread", "author", "valid") :
			self.assertEqual(frame_vars[name], FILTERED)

	def test_messages_exceptions_breadcrumbs_and_contexts_are_scrubbed(self) :
		event = {
			"message"     : f"failed on `{TITLE}`",
			"logentry"    : {"message" : f"reason: {POST}", "formatted" : f"reason: {POST}", "params" : [f"`{TITLE}`"]},
			"exception"   : {"values" : [{"value" : f"Could not archive `{TITLE}`"}]},
			"breadcrumbs" : {"values" : [{"message" : f"blocked, content: {POST}"}]},
			"contexts"    : {"command" : {"arguments" : f"user: 1, note: {POST}"}},
			"extra"       : {"x" : f"title={TITLE}"},
		}
		payload = json.dumps(scrub_event(event, {}))
		self.assertNotIn(POST_MARKER, payload)
		self.assertNotIn(TITLE, payload)

	def test_an_event_without_those_parts_is_returned_as_is(self) :
		event = {"level" : "error", "platform" : "python"}
		self.assertEqual(scrub_event(dict(event), {}), event)

	def test_breadcrumb_data_is_scrubbed(self) :
		crumb = scrub_breadcrumb({"message" : "ok", "data" : {"arguments" : f"reason: {POST}"}}, {})
		self.assertNotIn(POST_MARKER, json.dumps(crumb))


class CommandArguments(unittest.TestCase) :
	"""The command log and Sentry's command context both come from redact_arguments."""

	def test_free_text_is_redacted_but_ids_and_choices_stay(self) :
		options = [{"type" : 2, "name" : "patterns", "options" : [{"type" : 1, "name" : "add", "options" : [
			{"type" : 7, "name" : "forum", "value" : "555"},
			{"type" : 3, "name" : "action", "value" : "BLOCK"},
			{"type" : 3, "name" : "name", "value" : TITLE},
			{"type" : 3, "name" : "word", "value" : POST},
			{"type" : 4, "name" : "days", "value" : 30},
		]}]}]
		arguments = redact_arguments(options)
		for kept in ("forum: 555", "action: BLOCK", "days: 30") :
			self.assertIn(kept, arguments)
		self.assertNotIn(TITLE, arguments)
		self.assertNotIn(POST_MARKER, arguments)

	def test_no_options(self) :
		self.assertEqual(redact_arguments(None), "No data")
		self.assertEqual(redact_arguments([]), "No data")

	def test_logging_cog_uses_it(self) :
		interaction = SimpleNamespace(data={"options" : [{"type" : 3, "name" : "message", "value" : POST}]})
		self.assertEqual(Logging._format_options(interaction), "message: [redacted]")
		self.assertEqual(Logging._format_options(SimpleNamespace(data=None)), "No data")


class MemoryTransport(Transport) :

	def __init__(self, options=None) :
		super().__init__(options)
		self.envelopes = []

	def capture_envelope(self, envelope) :
		self.envelopes.append(envelope.serialize().decode("utf-8", errors="replace"))

	def flush(self, timeout=None, callback=None) :
		return None


class EndToEnd(unittest.TestCase) :
	"""Same options as main.py, through the real client."""

	def setUp(self) :
		self.transport = MemoryTransport()
		sentry_sdk.init(
			dsn="https://public@o0.ingest.de.sentry.io/0",
			transport=self.transport,
			data_collection=DATA_COLLECTION,
			before_send=scrub_event,
			before_breadcrumb=scrub_breadcrumb,
			default_integrations=False,
			integrations=[LoggingIntegration(breadcrumb_level=logging.WARNING, level=None, event_level=logging.ERROR)],
		)
		self.logger = logging.getLogger("sentry_privacy_test")

	def tearDown(self) :
		sentry_sdk.get_client().close()
		sentry_sdk.init()

	def _payload(self) -> str :
		sentry_sdk.flush()
		return "\n".join(self.transport.envelopes)

	def _raise_with_personal_data_in_locals(self) :
		user_id = 987654321
		message = SimpleNamespace(content=POST, author=USERNAME)
		thread_name = TITLE
		raise ValueError(f"could not check post {user_id}")

	def test_no_personal_data_in_an_error_event(self) :
		self.logger.info(f"{USERNAME} posted {POST}")                    # INFO: no breadcrumb at all
		self.logger.warning(f"Automod blocked `{TITLE}`, reason: {POST}")  # WARNING: scrubbed breadcrumb
		try :
			self._raise_with_personal_data_in_locals()
		except ValueError as error :
			with sentry_sdk.new_scope() as scope :
				scope.set_user({"id" : 1, "username" : USERNAME})
				scope.set_context("command", {"arguments" : redact_arguments(
					[{"type" : 3, "name" : "message", "value" : POST}])})
				sentry_sdk.capture_exception(error)

		payload = self._payload()
		self.assertIn("ValueError", payload, "the event itself must still arrive")
		self.assertIn("987654321", payload, "ids stay, so the event can still be traced")
		for value in (POST_MARKER, TITLE, USERNAME) :
			self.assertNotIn(value, payload)


if __name__ == "__main__" :
	unittest.main()
