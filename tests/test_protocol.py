import json
import random

import pytest
from table import ANY_DECK, CARDS, ME, OPPONENT, Table

from clash.protocol import ProtocolError, decode_request, decode_update, encode
from clash.protocol import messages as m
from clash.rules import Match, Phase, view_for

DECKS = (m.DeckInfo(3, "Deck 1", {1: 4, 26: 2}), m.DeckInfo(4, "Empty", {}))


@pytest.mark.parametrize(
    "request_",
    [
        m.Register("first_user", "nick", "password", "a@example.com"),
        m.Login("first_user", "password", take_over=True),
        m.LoginRemembered("token", take_over=True, remember=False),
        m.SendChat("héllo, \"world\" \\ 🂡"),
        m.SaveDeck(3, {1: 4, 26: 2}),
        m.SaveDeck(3, {}),
        m.SetReady(False),
        m.PlayCard(5, (1, 2, 3)),
        m.AttackSafeguards(5, ()),
        m.EndTurn(),
    ],
    ids=lambda request: type(request).__name__,
)
def test_requests_survive_the_trip(request_):
    assert decode_request(encode(request_)) == request_


def test_updates_survive_the_trip():
    updates = [
        m.LoggedIn(m.Profile("first_user", "nick", "a@example.com", 1, 2), DECKS, m.MatchToRejoin("other", 170)),
        m.LoggedIn(m.Profile("first_user", "nick", "a@example.com", 1, 2), (), None),
        m.LoggedIn(m.Profile("first_user", "nick", "a@example.com", 1, 2), (), None, "token"),
        m.LobbyState((m.OnlineUser("nick", m.UserStatus.LOBBY),), (m.RoomInfo(1, "nick", None, False),)),
    ]
    for update in updates:
        assert decode_update(encode(update)) == update


def test_match_updates_survive_the_trip():
    table = Table(Phase.ATTACK, {"battle": ["Baraq"]}, {"battle": ["Volta"], "safeguards": ["Decadence of Life"]})
    commands = [
        lambda: table.attack_safeguards("Baraq", 1),
        lambda: table.choose(table.theirs("Volta")),
        lambda: table.choose(*table.match.decision.options),
        lambda: table.choose(*table.match.decision.options),
        lambda: table.match.end_turn(ME),
        lambda: table.match.surrender(ME),
    ]
    for command in commands:
        events = command()
        for player in (ME, OPPONENT):
            update = m.MatchUpdate(tuple(event.seen_by(player) for event in events), view_for(table.match, player))
            assert decode_update(encode(update)) == update


def test_requests_and_updates_are_kept_apart():
    with pytest.raises(ProtocolError):
        decode_request(encode(m.LobbyState((), ())))
    with pytest.raises(ProtocolError):
        decode_update(encode(m.EndTurn()))


@pytest.mark.parametrize(
    "text",
    [
        "",
        "not json",
        "[]",
        "null",
        "5",
        "{}",
        '{"type": "Nonsense"}',
        '{"type": 5}',
        '{"type": ["EndTurn"]}',
        '{"type": "EndTurn", "extra": 1}',
        '{"type": "PlayMana"}',
        '{"type": "PlayMana", "uid": "1"}',
        '{"type": "PlayMana", "uid": 1.0}',
        '{"type": "PlayMana", "uid": true}',
        '{"type": "PlayMana", "uid": null}',
        '{"type": "PlayMana", "uid": 1e400}',
        '{"type": "PlayMana", "uid": 9223372036854775808}',
        '{"type": "PlayMana", "uid": -9223372036854775809}',
        '{"type": "PlayMana", "uid": ' + "9" * 5000 + "}",
        '{"type": "SetReady", "ready": 1}',
        '{"type": "PlayCard", "uid": 1, "mana": 2}',
        '{"type": "PlayCard", "uid": 1, "mana": [[2]]}',
        '{"type": "PlayCard", "uid": 1, "mana": {"1": 2}}',
        '{"type": "SaveDeck", "deck_id": 1, "cards": [1, 2]}',
        '{"type": "SaveDeck", "deck_id": 1, "cards": {"one": 1}}',
        '{"type": "SaveDeck", "deck_id": 1, "cards": {"01": 1, "1": 1}}',
        '{"type": "SaveDeck", "deck_id": 1, "cards": {"1": "4"}}',
        '{"type": "SendChat", "text": "\\ud800"}',
        "[" * 100_000,
    ],
    ids=lambda text: text[:60],
)
def test_malformed_requests_are_rejected(text):
    with pytest.raises(ProtocolError):
        decode_request(text)


def test_messages_are_json_objects_with_a_type():
    assert json.loads(encode(m.PlayCard(5, (1, 2)))) == {"type": "PlayCard", "uid": 5, "mana": [1, 2]}


def test_view_of_a_new_match_stays_small():
    match = Match((ANY_DECK, ANY_DECK), CARDS, random.Random(1))

    assert len(encode(m.MatchUpdate((), view_for(match, ME)))) < 10_000
