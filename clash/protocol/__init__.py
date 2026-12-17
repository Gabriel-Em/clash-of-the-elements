"""Messages exchanged by the client and the server, sent as JSON text."""

from clash.protocol import messages
from clash.protocol.codec import ProtocolError, decode, encode

DEFAULT_PORT = 8765
# Increased whenever a client and a server from before and after a change can't play together: other messages, cards or
# rules. Both sides tell theirs while connecting, in a header, so that this works whatever the messages look like.
PROTOCOL_VERSION = 4
VERSION_HEADER = "Clash-Protocol"


def decode_request(text: str) -> messages.Request:
    """Reads a message from a client. Nothing about the text is trusted: anything unexpected raises ProtocolError."""
    return decode(text, messages.Request)


def decode_update(text: str) -> messages.Update:
    """Reads a message from the server."""
    return decode(text, messages.Update)


__all__ = [
    "DEFAULT_PORT",
    "PROTOCOL_VERSION",
    "VERSION_HEADER",
    "ProtocolError",
    "decode_request",
    "decode_update",
    "encode",
    "messages",
]
