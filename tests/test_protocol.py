import enum
import hashlib
import json
import random
from dataclasses import fields, is_dataclass
from typing import get_args, get_origin, get_type_hints

import pytest
from table import ANY_DECK, CARDS, ME, OPPONENT, Table

from clash.cards import Action, CardType, Condition, Effect, Side, Trigger, Zone
from clash.cards.model import CARDS_FILE
from clash.protocol import PROTOCOL_VERSION, ProtocolError, decode_request, decode_update, encode
from clash.protocol import messages as m
from clash.rules import (
    BlockingPrevented,
    Decision,
    DecisionKind,
    DecisionNeeded,
    LookedAt,
    Match,
    Phase,
    PowerChanged,
    ReadiedByEffect,
    Revealed,
    Shuffled,
    TurnEffectsEnded,
    view_for,
)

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
        m.PlayCard(5, (1, 2), advance=True),
        m.AttackCreature(5, 6, advance=True),
        m.AttackSafeguards(5, (1,), advance=True),
        m.AttackPlayer(5, advance=True),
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


SEARCH = Effect(Trigger.PLAY, Action.SEARCH, count=1, side=Side.OWN, zone=Zone.DECK, card_type=CardType.SPELL)
CONDITIONED = Effect(
    Trigger.ATTACK, Action.MODIFY_POWER, count=1, itself=True, amount=2000, condition=Condition.MANA, minimum_mana=6
)


@pytest.mark.parametrize(
    "event",
    [
        ReadiedByEffect((1, 2)),
        PowerChanged((3,), -1000, (2000,)),
        BlockingPrevented((4,)),
        TurnEffectsEnded((3, 4)),
        Revealed(ME, 26),
        Shuffled(OPPONENT),
        LookedAt(ME, (5, 6), (1, 2)),
        LookedAt(OPPONENT, (5,), ()),
        DecisionNeeded(Decision(ME, DecisionKind.SEARCH, (7, 8), 0, 1, 9, SEARCH, cards=(2, 26), number=4)),
        DecisionNeeded(Decision(ME, DecisionKind.CHOOSE_CARDS, (7,), 1, 1, 9, CONDITIONED, number=5)),
    ],
    ids=lambda event: type(event).__name__,
)
def test_every_kind_of_match_event_survives_the_trip(event):
    update = m.MatchUpdate((event,), view_for(Table().match, ME))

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
    assert json.loads(encode(m.PlayCard(5, (1, 2)))) == {"type": "PlayCard", "uid": 5, "mana": [1, 2], "advance": False}


def test_view_of_a_new_match_stays_small():
    match = Match((ANY_DECK, ANY_DECK), CARDS, random.Random(1))

    assert len(encode(m.MatchUpdate((), view_for(match, ME)))) < 10_000


def describe(kind, done):
    """A text that changes when anything about the type changes that matters for messages."""
    if get_origin(kind):
        return f"{get_origin(kind).__name__}[{','.join(describe(part, done) for part in get_args(kind))}]"
    if kind is ...:
        return "..."
    if kind.__name__ not in done:
        if is_dataclass(kind):
            done[kind.__name__] = ""
            hints = get_type_hints(kind)
            done[kind.__name__] = ",".join(f"{f.name}:{describe(hints[f.name], done)}" for f in fields(kind))
        elif issubclass(kind, enum.Enum):
            done[kind.__name__] = ",".join(str(member.value) for member in kind)
    return kind.__name__


def test_version_changes_with_the_messages_and_the_cards():
    done = {}
    roots = [describe(m.Request, done), describe(m.Update, done)]
    described = json.dumps([roots, done, json.loads(CARDS_FILE.read_text(encoding="utf-8"))], sort_keys=True)

    current = PROTOCOL_VERSION, hashlib.sha256(described.encode()).hexdigest()[:16]

    # if this fails, increase PROTOCOL_VERSION, then put both values here
    assert current == (13, "077d8b1883eb22d0")


def test_no_message_can_ask_for_a_position():
    done = {}
    describe(m.Request, done)
    describe(m.Update, done)

    # a position is only ever given to a server by whoever starts it, never by a client
    assert not [name for name in done if "Position" in name or "position" in done[name].lower()]
