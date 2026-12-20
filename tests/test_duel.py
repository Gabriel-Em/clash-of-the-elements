"""The two windows that the duel opens take their players into the match by themselves."""

import pytest

from clash.client.connection import Connected
from clash.protocol import messages as m
from tools.duel import Seat

PROFILE = m.Profile("player_one", "PlayerOne", "player_one@example.com", 0, 0)
DECKS = (m.DeckInfo(7, "Blitz", {}), m.DeckInfo(8, "Fortress", {}))


def logged_in(seat):
    seat.follow(Connected())
    return seat.follow(m.LoggedIn(PROFILE, DECKS, None))


def room(owner_ready=False, guest_ready=False, guest="PlayerTwo", deck_id=None):
    return m.RoomState(1, "PlayerOne", guest, owner_ready, guest_ready, deck_id)


@pytest.mark.parametrize(("owner", "username"), [(True, "player_one"), (False, "player_two")])
def test_each_seat_logs_in_with_its_test_account(owner, username):
    assert Seat(owner).follow(Connected()) == [m.Login(username, "password")]


def test_owner_opens_a_room_once_logged_in():
    assert logged_in(Seat(True)) == [m.CreateRoom()]


def test_guest_waits_for_the_owners_room_and_joins_it():
    guest = Seat(False)
    assert logged_in(guest) == []
    assert guest.follow(m.LobbyState((), (m.RoomInfo(4, "Someone", None, False),))) == []

    joined = guest.follow(
        m.LobbyState((), (m.RoomInfo(4, "Someone", None, False), m.RoomInfo(5, "PlayerOne", None, False)))
    )

    assert joined == [m.JoinRoom(5)]
    # once
    assert guest.follow(m.LobbyState((), (m.RoomInfo(5, "PlayerOne", None, False),))) == []


@pytest.mark.parametrize("owner", [True, False])
def test_in_the_room_each_chooses_its_first_deck_and_then_is_ready(owner):
    seat = Seat(owner)
    logged_in(seat)

    assert seat.follow(room()) == [m.ChooseDeck(7)]
    assert seat.follow(room(deck_id=7)) == [m.SetReady(True)]
    ready = room(deck_id=7, owner_ready=owner, guest_ready=not owner)
    assert seat.follow(ready) == []


def test_nothing_more_is_done_once_the_match_has_started():
    seat = Seat(True)
    logged_in(seat)
    seat.follow(m.MatchState("PlayerTwo", None, (), None, "match_arena_1"))

    assert seat.follow(room()) == []
    assert seat.follow(m.LoggedIn(PROFILE, DECKS, None)) == []


@pytest.mark.parametrize("owner", [True, False])
def test_deck_and_ready_are_sent_once_however_often_the_room_changes_before_the_server_has_them(owner):
    seat = Seat(owner)
    logged_in(seat)

    sent = [request for _ in range(3) for request in seat.follow(room())]
    sent += [request for _ in range(3) for request in seat.follow(room(deck_id=7))]

    assert sent == [m.ChooseDeck(7), m.SetReady(True)]
