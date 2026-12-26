"""Encrypts what is stored of ticket transcripts, with a key that isn't in the database (AES-256-GCM, from `cryptography`).

	sealed = pack(html, server_id, number)              # compressed, then encrypted
	html = unpack(sealed, server_id, number)            # raises Unreadable
	text = seal_text("why", server_id, number, MARK)    # for a text column: what somebody wrote
	unseal_text(text, server_id, number, MARK)

- The key is TRANSCRIPT_KEY in .env: 64 characters, 0-9 and a-f. `python -c "import secrets; print(secrets.token_hex(32))"`
  makes one. Losing it means losing every transcript. problem() says what is wrong with it.
- To replace it, put the old key in TRANSCRIPT_OLD_KEYS (more than one: with commas) and the new one in TRANSCRIPT_KEY.
  What is stored keeps its old key; everything new gets the new one.
- What is stored starts with the name of its key and 12 random bytes that are never used twice. The name comes from a hash
  of the key and says nothing about it.
- It only opens in the place it was made for: this server, this ticket and this column. A value that was changed, or put
  in another row, is Unreadable.

A key never goes in a message, a log or an error. Everything happens in memory, so there is no readable copy on the disk.
"""
import base64
import binascii
import hashlib
import logging
import os
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from classes.automation.common import Refused
from data.env.loader import env

# For messages. env() gets the names written out: the check of .env.example looks for them.
KEY, OLD_KEYS = "TRANSCRIPT_KEY", "TRANSCRIPT_OLD_KEYS"
# Which column a value is for.
HTML, MARK, DECISION, DELETION = "html", "mark", "decision", "deletion"

KEY_BYTES, NAME_BYTES, NONCE_BYTES = 32, 8, 12

NO_KEY = "I have no valid key to encrypt transcripts with. Whoever runs me has to set it."


class Unreadable(Refused) :
	"""Something that is stored can't be decrypted. The text says why."""


# == Keys ==

def _parse(text: str) -> bytes | None :
	try :
		key = bytes.fromhex(text)
	except ValueError :
		return None
	return key if len(key) == KEY_BYTES else None


def _key() -> bytes | None :
	return _parse((env("TRANSCRIPT_KEY") or "").strip())


def _name(key: bytes) -> bytes :
	return hashlib.sha256(b"transcript key name:" + key).digest()[:NAME_BYTES]


def _all_keys() -> dict[bytes, bytes] :
	"""Name -> key, of every key that can be read with."""
	found = [_key(), *(_parse(part.strip()) for part in (env("TRANSCRIPT_OLD_KEYS") or "").split(","))]
	return {_name(key) : key for key in found if key}


def problem() -> str | None :
	"""What is wrong with TRANSCRIPT_KEY, for the log, or None."""
	if _key() :
		return None
	return f"{KEY} in .env isn't a key: it has to be 64 characters, 0-9 and a-f" if (env("TRANSCRIPT_KEY") or "").strip() \
		else f"{KEY} isn't set in .env"


def can_read(key_id: str) -> bool :
	"""Whether the key with this name is still here."""
	return key_id in {name.hex() for name in _all_keys()}


def key_id_of(sealed: bytes) -> str :
	return sealed[:NAME_BYTES].hex()


def report(stored: dict[str, int]) -> None :
	"""Says in the log, when the bot starts, whether transcripts work. `stored`: how many there are per key name."""
	if why := problem() :
		logging.warning(f"Ticket transcripts are off, nothing is stored: {why}. See .env.example.")
	if wrong := sum(1 for part in (env("TRANSCRIPT_OLD_KEYS") or "").split(",") if part.strip() and not _parse(part.strip())) :
		logging.warning(f"{wrong} of the keys in {OLD_KEYS} can't be used: each has to be 64 characters, 0-9 and a-f.")
	if lost := sum(number for key_id, number in stored.items() if not can_read(key_id)) :
		logging.warning(f"{lost} stored transcripts can't be read: the key they were made with is in neither {KEY} nor {OLD_KEYS}.")


# == Encrypting ==

def _place(name: bytes, server_id: int, number: int, what: str) -> bytes :
	return name + f"|transcript|{int(server_id)}|{int(number)}|{what}".encode()


def seal(data: bytes, server_id: int, number: int, what: str) -> bytes :
	key = _key()
	if key is None :
		raise Refused(NO_KEY)
	name, nonce = _name(key), os.urandom(NONCE_BYTES)
	return name + nonce + AESGCM(key).encrypt(nonce, data, _place(name, server_id, number, what))


def unseal(sealed: bytes, server_id: int, number: int, what: str) -> bytes :
	name, nonce = sealed[:NAME_BYTES], sealed[NAME_BYTES :NAME_BYTES + NONCE_BYTES]
	key = _all_keys().get(name)
	if key is None :
		raise Unreadable("This can't be read: I don't have the key that it was encrypted with. It can still be deleted.")
	try :
		return AESGCM(key).decrypt(nonce, sealed[NAME_BYTES + NONCE_BYTES :], _place(name, server_id, number, what))
	except (InvalidTag, ValueError) :
		raise Unreadable("This can't be read: what is stored was damaged or changed. It can still be deleted.") from None


def pack(html: bytes, server_id: int, number: int) -> bytes :
	"""A transcript as it's stored. Compressed first: what is encrypted can't be made smaller."""
	return seal(zlib.compress(html), server_id, number, HTML)


def unpack(sealed: bytes, server_id: int, number: int) -> bytes :
	return zlib.decompress(unseal(sealed, server_id, number, HTML))


def seal_text(text: str, server_id: int, number: int, what: str) -> str :
	return base64.b64encode(seal(text.encode(), server_id, number, what)).decode()


def unseal_text(sealed: str, server_id: int, number: int, what: str) -> str :
	try :
		data = base64.b64decode(sealed, validate=True)
	except (binascii.Error, ValueError) :
		data = b""
	return unseal(data, server_id, number, what).decode()


def text_or_none(sealed: str | None, server_id: int, number: int, what: str) -> str | None :
	"""The text, or None if there is none or it can't be read."""
	try :
		return unseal_text(sealed, server_id, number, what) if sealed else None
	except Unreadable :
		return None
