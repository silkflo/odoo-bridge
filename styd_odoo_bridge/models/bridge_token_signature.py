"""Token path, per_member read mode: the request signature (docs/TOKEN_READ_MODES_0_12.md).

Pure Python: no Odoo import, no I/O, no logging, no clock (callers pass ``now_ms``).
It reuses the outbound channel's primitives (bridge_channel_protocol): the HMAC,
the constant-time compare, the timestamp window and the nonce shape.

    signature   hex HMAC-SHA256(member signing key,
                    "v1|<timestamp>|<nonce>|<METHOD>|<path>|<member_uid>|<sha256 hex of the raw body>")

The member signing key is ``secrets.token_urlsafe(32)``: 43 base64url characters.
As on the channel, the HMAC key is the 32 bytes the text decodes to. The UTF-8
bytes of the text itself are accepted too (the same secret either way), so a
client that keys its HMAC with the text as typed is not refused.
"""

import re

from . import bridge_channel_protocol as proto

SIG_VERSION = "v1"

HEADER_MEMBER_UID = "X-STYD-Member-Uid"
HEADER_TIMESTAMP = "X-STYD-Timestamp"
HEADER_NONCE = "X-STYD-Nonce"
HEADER_SIGNATURE = "X-STYD-Signature"

# A positive Odoo user id, as decimal text with no sign, padding or spaces.
MEMBER_UID_RE = re.compile(r"^[1-9][0-9]{0,9}$")
# Unix seconds, decimal text.
TIMESTAMP_RE = re.compile(r"^[0-9]{1,12}$")
# The channel's nonce shape: 16 to 64 characters of A-Z a-z 0-9 _ -.
NONCE_RE = proto.NONCE_RE
# The timestamp window, both ways (the channel's: 120 s).
TS_WINDOW_MS = proto.TS_WINDOW_MS
# How long a nonce is remembered: the channel's replay TTL (300 s), longer than
# the two windows together, so a nonce cannot come back while its timestamp is valid.
REPLAY_TTL_MS = proto.REPLAY_TTL_MS
# Prefix of a token nonce in the channel's seen-id table (channel ids are UUIDs).
SEEN_PREFIX = "tok:"


class SignatureError(Exception):
    """Why a member signature was refused: missing, malformed, bad, expired or replayed."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def sig_base(timestamp, nonce, method, path, member_uid, body):
    """The signed string. ``body``: the raw request body (bytes or text)."""
    if body is None:
        body = b""
    return "|".join((SIG_VERSION, timestamp, nonce, (method or "").upper(), path or "", member_uid,
                     proto.sha256hex(body)))


def _keys(key_text):
    keys = []
    decoded = proto.secret_key(key_text)
    if decoded is not None:
        keys.append(decoded)
    if isinstance(key_text, str) and key_text:
        keys.append(key_text.encode("utf-8"))
    return keys


def sign(key_text, timestamp, nonce, method, path, member_uid, body):
    """The canonical signature (the decoded key), as STYD computes it."""
    key = proto.secret_key(key_text)
    if key is None:
        raise ValueError("bad key")
    return proto._hmac_hex(key, sig_base(timestamp, nonce, method, path, member_uid, body))


def check_shape(member_uid, timestamp, nonce, signature):
    """Raise SignatureError("missing" / "malformed") unless the four headers are usable."""
    if not timestamp or not nonce or not signature:
        raise SignatureError("missing")
    if not isinstance(member_uid, str) or not MEMBER_UID_RE.match(member_uid):
        raise SignatureError("malformed")
    if not TIMESTAMP_RE.match(timestamp) or not NONCE_RE.match(nonce):
        raise SignatureError("malformed")
    if not isinstance(signature, str) or len(signature) != 64:
        raise SignatureError("malformed")


def verify(key_text, member_uid, timestamp, nonce, signature, method, path, body, now_ms):
    """Check the signature, then the timestamp window. Raises SignatureError; the
    caller records the nonce (replay) only after this passed, so a forged request
    cannot fill the nonce store."""
    check_shape(member_uid, timestamp, nonce, signature)
    keys = _keys(key_text)
    if not keys:
        raise SignatureError("no_key")
    base = sig_base(timestamp, nonce, method, path, member_uid, body)
    given = signature.lower()
    if not any(proto.sig_equal(given, proto._hmac_hex(key, base)) for key in keys):
        raise SignatureError("bad_signature")
    if abs(int(now_ms) - int(timestamp) * 1000) > TS_WINDOW_MS:
        raise SignatureError("expired")
    return int(member_uid)
