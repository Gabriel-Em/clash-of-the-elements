"""User accounts: registration rules, passwords, remembered logins and results."""

import hashlib
import hmac
import re
import secrets
import sqlite3
from dataclasses import dataclass

from clash.protocol.messages import Profile

# cost recommended by OWASP for scrypt with 32 MB of memory
SCRYPT = {"n": 2**15, "r": 8, "p": 3, "maxmem": 64 * 1024 * 1024}

NAME_PATTERN = re.compile(r"[A-Za-z0-9_]{5,30}")
EMAIL_PATTERN = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")


# for each user; the oldest ones are forgotten first
MAX_REMEMBERED_LOGINS = 10


class InvalidRegistration(ValueError):
    """The message can be shown to the player. It has one line for every problem."""


@dataclass(frozen=True)
class User:
    id: int
    username: str
    nickname: str


def validate_registration(username: str, nickname: str, password: str, email: str) -> None:
    problems = []
    for field, name in (("Username", username), ("Nickname", nickname)):
        if not NAME_PATTERN.fullmatch(name):
            problems.append(f"{field} must have 5 to 30 characters: letters, digits and '_'.")
    if not 8 <= len(password) <= 30:
        problems.append("Password must have 8 to 30 characters.")
    if len(email) > 100 or not EMAIL_PATTERN.fullmatch(email):
        problems.append("Email is not valid.")
    if problems:
        raise InvalidRegistration("\n".join(problems))


def hash_password(password: str) -> str:
    """Takes a noticeable fraction of a second, on purpose."""
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **SCRYPT).hex()}"


def password_matches(password: str, password_hash: str) -> bool:
    salt, expected = (bytes.fromhex(part) for part in password_hash.split("$"))
    return hmac.compare_digest(hashlib.scrypt(password.encode(), salt=salt, **SCRYPT), expected)


def create_user(db: sqlite3.Connection, username: str, nickname: str, email: str, password_hash: str) -> User:
    """The values must have passed validate_registration."""
    with db:
        used = db.execute(
            "SELECT max(username = :username COLLATE NOCASE), max(nickname = :nickname COLLATE NOCASE),"
            " max(email = :email COLLATE NOCASE) FROM users",
            {"username": username, "nickname": nickname, "email": email},
        ).fetchone()
        problems = [
            f"{field} is already in use." for field, is_used in zip(("Username", "Nickname", "Email"), used) if is_used
        ]
        if problems:
            raise InvalidRegistration("\n".join(problems))

        user_id = db.execute(
            "INSERT INTO users (username, nickname, email, password_hash) VALUES (?, ?, ?, ?)",
            (username, nickname, email, password_hash),
        ).lastrowid
    return User(user_id, username, nickname)


def find_user(db: sqlite3.Connection, username: str) -> tuple[User, str] | None:
    """Returns the user and their password hash."""
    row = db.execute(
        "SELECT id, username, nickname, password_hash FROM users WHERE username = ?", (username,)
    ).fetchone()
    return (User(row["id"], row["username"], row["nickname"]), row["password_hash"]) if row else None


def remember_login(db: sqlite3.Connection, user_id: int) -> str:
    """Returns a token that identifies the user from now on."""
    token = secrets.token_urlsafe(32)
    with db:
        db.execute("INSERT INTO remembered_logins (user_id, token_hash) VALUES (?, ?)", (user_id, _hash_token(token)))
        db.execute(
            "DELETE FROM remembered_logins WHERE user_id = :user_id AND id NOT IN"
            " (SELECT id FROM remembered_logins WHERE user_id = :user_id ORDER BY id DESC LIMIT :kept)",
            {"user_id": user_id, "kept": MAX_REMEMBERED_LOGINS},
        )
    return token


def find_remembered_user(db: sqlite3.Connection, token: str) -> User | None:
    row = db.execute(
        "SELECT users.id, username, nickname FROM remembered_logins JOIN users ON users.id = user_id"
        " WHERE token_hash = ?",
        (_hash_token(token),),
    ).fetchone()
    return User(*row) if row else None


def forget_login(db: sqlite3.Connection, token: str) -> None:
    with db:
        db.execute("DELETE FROM remembered_logins WHERE token_hash = ?", (_hash_token(token),))


def _hash_token(token: str) -> str:
    # a random token can't be guessed, so unlike a password it doesn't need a slow hash
    return hashlib.sha256(token.encode()).hexdigest()


def load_profile(db: sqlite3.Connection, user_id: int) -> Profile:
    row = db.execute(
        "SELECT username, nickname, email, games_won, games_lost FROM users WHERE id = ?", (user_id,)
    ).fetchone()
    return Profile(*row)


def record_result(db: sqlite3.Connection, winner_id: int, loser_id: int) -> None:
    with db:
        db.execute("UPDATE users SET games_won = games_won + 1 WHERE id = ?", (winner_id,))
        db.execute("UPDATE users SET games_lost = games_lost + 1 WHERE id = ?", (loser_id,))
