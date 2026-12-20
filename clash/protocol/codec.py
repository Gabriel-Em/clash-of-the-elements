"""Turns dataclasses into JSON text and back, checking every value against the type hints.

A dataclass becomes an object with its class name as "type". Supported field types: int, str, bool, enums, other
dataclasses, None and unions of these, tuple[X, ...] and dict[int, X].
"""

import functools
import json
from collections.abc import Mapping
from dataclasses import MISSING, fields, is_dataclass
from enum import Enum
from types import NoneType
from typing import Any, Union, cast, get_args, get_origin, get_type_hints

# the range that SQLite can store
MIN_INT, MAX_INT = -(2**63), 2**63 - 1


class ProtocolError(Exception):
    pass


def encode(message: Any) -> str:
    return json.dumps(_to_data(message), separators=(",", ":"), ensure_ascii=False)


def decode(text: str, expected: Any) -> Any:
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as error:
        raise ProtocolError("the message is not valid JSON") from error
    return _from_data(data, expected)


def _to_data(value: Any) -> Any:
    if is_dataclass(value):
        return {"type": type(value).__name__} | {f.name: _to_data(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, tuple):
        return [_to_data(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _to_data(item) for key, item in value.items()}
    return value


def _from_data(data: Any, expected: Any) -> Any:
    if get_origin(expected) is Union:
        return _from_data(data, _choose_option(data, expected))
    if is_dataclass(expected):
        return _to_dataclass(data, cast(type, expected))
    if get_origin(expected) is tuple:
        if type(data) is not list:
            raise ProtocolError("expected a list")
        item_type = get_args(expected)[0]
        return tuple(_from_data(item, item_type) for item in data)
    if get_origin(expected) is dict:
        if type(data) is not dict:
            raise ProtocolError("expected an object")
        value_type = get_args(expected)[1]
        return {_to_key(key): _from_data(value, value_type) for key, value in data.items()}
    if isinstance(expected, type) and issubclass(expected, Enum):
        try:
            return expected(data)
        except ValueError as error:
            raise ProtocolError(f"not a valid {expected.__name__}") from error

    # compared exactly, because in Python True is an int
    if type(data) is not expected:
        raise ProtocolError(f"expected a value of type {expected.__name__}")
    if expected is int and not MIN_INT <= data <= MAX_INT:
        raise ProtocolError("the number is too large")
    if expected is str and not _is_valid_text(data):
        raise ProtocolError("the text is not valid Unicode")
    return data


def _is_valid_text(text: str) -> bool:
    # JSON can contain halves of surrogate pairs, which can be neither stored nor sent
    return not any("\ud800" <= character <= "\udfff" for character in text)


def _to_key(key: str) -> int:
    # "01" and "1" must not become the same key
    if not key.isascii() or not key.isdigit() or len(key) > 18 or str(int(key)) != key:
        raise ProtocolError("expected a number as key")
    return int(key)


def _choose_option(data: Any, union: Any) -> Any:
    by_name, other = _union_options(union)
    if data is None and NoneType in other:
        return NoneType
    if type(data) is dict and type(data.get("type")) is str and data["type"] in by_name:
        return by_name[data["type"]]
    remaining = [option for option in other if option is not NoneType]
    if len(remaining) != 1:
        raise ProtocolError("unknown message type")
    return remaining[0]


@functools.cache
def _union_options(union: Any) -> tuple[dict[str, type], list[Any]]:
    options = get_args(union)
    by_name = {cast(type, option).__name__: cast(type, option) for option in options if is_dataclass(option)}
    return by_name, [option for option in options if not is_dataclass(option)]


def _to_dataclass(data: Any, expected: type) -> Any:
    if type(data) is not dict or data.get("type") != expected.__name__:
        raise ProtocolError(f"expected an object of type {expected.__name__}")

    types, required = _dataclass_fields(expected)
    names = data.keys() - {"type"}
    if not required <= names or not names <= types.keys():
        raise ProtocolError(f"wrong fields for {expected.__name__}")
    values = {name: _from_data(data[name], types[name]) for name in names}
    try:
        return expected(**values)
    except ValueError as error:
        raise ProtocolError(f"invalid {expected.__name__}") from error


@functools.cache
def _dataclass_fields(cls: type) -> tuple[dict[str, Any], set[str]]:
    hints = get_type_hints(cls)
    types = {field.name: hints[field.name] for field in fields(cls)}
    return types, {field.name for field in fields(cls) if field.default is MISSING}
