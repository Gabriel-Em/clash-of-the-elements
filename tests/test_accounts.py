import pytest
from table import CARDS

from clash.server import accounts
from clash.server.accounts import InvalidRegistration
from clash.server.database import open_database

VALID = {"username": "first_user", "nickname": "First_1", "password": "password", "email": "first@example.com"}


@pytest.fixture
def db():
    connection = open_database(":memory:", CARDS)
    yield connection
    connection.close()


@pytest.fixture(scope="module")
def password_hash():
    return accounts.hash_password("password")


def create(db, password_hash, **changes):
    values = VALID | changes
    return accounts.create_user(db, values["username"], values["nickname"], values["email"], password_hash)


def test_password_hash_matches_only_its_password(password_hash):
    assert "password" not in password_hash
    assert accounts.password_matches("password", password_hash)
    for wrong in ("Password", "password ", ""):
        assert not accounts.password_matches(wrong, password_hash)


def test_equal_passwords_have_different_hashes(password_hash):
    assert accounts.hash_password("password") != password_hash


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"username": "a" * 5, "nickname": "Z" * 30},
        {"username": "a" * 30, "nickname": "_____"},
        {"password": "p" * 8},
        {"password": "ț" * 30},
        {"email": "a.b+c@mail.example.org"},
    ],
)
def test_valid_registration(changes):
    accounts.validate_registration(**VALID | changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"username": "a" * 4},
        {"username": "a" * 31},
        {"username": "with space"},
        {"username": "first_user\n"},
        {"username": "țțțțț"},
        {"nickname": "a" * 4},
        {"nickname": "a" * 31},
        {"nickname": "dash-ed"},
        {"password": "p" * 7},
        {"password": "p" * 31},
        {"email": ""},
        {"email": "no-at-sign"},
        {"email": "a@b"},
        {"email": "a b@example.com"},
        {"email": "a" * 90 + "@example.com"},
    ],
)
def test_invalid_registration(changes):
    with pytest.raises(InvalidRegistration):
        accounts.validate_registration(**VALID | changes)


def test_every_problem_is_reported_at_once():
    with pytest.raises(InvalidRegistration) as error:
        accounts.validate_registration("a", "b", "c", "d")

    for field in ("Username", "Nickname", "Password", "Email"):
        assert field in str(error.value)


@pytest.mark.parametrize(
    ("field", "value"), [("username", "FIRST_user"), ("nickname", "FIRST_1"), ("email", "First@Example.com")]
)
def test_used_name_or_email_is_reported(db, password_hash, field, value):
    create(db, password_hash)
    others = {"username": "other_user", "nickname": "Other", "email": "other@example.com"}

    with pytest.raises(InvalidRegistration) as error:
        create(db, password_hash, **others | {field: value})

    assert field.capitalize() in str(error.value)
    assert sum(name in str(error.value) for name in ("Username", "Nickname", "Email")) == 1
    assert db.execute("SELECT count(*) FROM users").fetchone()[0] == 1


def test_user_is_found_whatever_the_case_of_the_username(db, password_hash):
    user = create(db, password_hash)

    found, stored_hash = accounts.find_user(db, "First_USER")

    assert (found, stored_hash) == (user, password_hash)
    assert (found.username, found.nickname) == ("first_user", "First_1")
    assert accounts.find_user(db, "nobody") is None


def test_only_the_newest_remembered_logins_of_a_user_are_kept(db, password_hash):
    alice = accounts.create_user(db, "alice", "Alice", "alice@example.com", password_hash)
    bobby = accounts.create_user(db, "bobby", "Bobby", "bobby@example.com", password_hash)
    of_bobby = accounts.remember_login(db, bobby.id)

    tokens = [accounts.remember_login(db, alice.id) for _ in range(11)]

    assert len(set(tokens)) == 11
    assert [accounts.find_remembered_user(db, token) for token in tokens] == [None] + [alice] * 10
    assert accounts.find_remembered_user(db, of_bobby) == bobby


def test_database_does_not_contain_the_token_itself(db, password_hash):
    alice = accounts.create_user(db, "alice", "Alice", "alice@example.com", password_hash)

    token = accounts.remember_login(db, alice.id)

    assert token not in "\n".join(db.iterdump())


def test_result_is_recorded_for_both_players(db, password_hash):
    winner = create(db, password_hash)
    loser = create(db, password_hash, username="other_user", nickname="Other", email="other@example.com")

    accounts.record_result(db, winner.id, loser.id)
    accounts.record_result(db, winner.id, loser.id)
    accounts.record_result(db, loser.id, winner.id)

    profile = accounts.load_profile(db, winner.id)
    assert (profile.games_won, profile.games_lost) == (2, 1)
    assert (profile.username, profile.nickname, profile.email) == ("first_user", "First_1", "first@example.com")
    profile = accounts.load_profile(db, loser.id)
    assert (profile.games_won, profile.games_lost) == (1, 2)
