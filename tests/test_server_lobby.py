import asyncio
import contextlib
import random
import threading

import pytest
from server_client import run_async, server_with_users, start_match
from table import ANY_DECK, CARDS
from websockets.exceptions import ConnectionClosed

from clash.protocol import messages as m
from clash.server import accounts, deck_storage
from clash.server import create_test_accounts as test_accounts
from clash.server.database import open_database
from clash.server.game_server import GameServer, Session
from clash.server.rate_limit import RateLimits


def rooms(lobby):
    return [(room.owner, room.guest, room.in_progress) for room in lobby.rooms]


def statuses(lobby):
    return {user.nickname: str(user.status) for user in lobby.users}


# accounts


@run_async
async def test_register_and_log_in(tmp_path):
    async with server_with_users(tmp_path) as server, server.client() as client:
        await client.ask(m.Register("new_user", "Newbie", "password", "new@example.com"), m.Registered)
        reply = await client.ask(m.Login("NEW_user", "password"), m.LoggedIn)

        assert reply.profile == m.Profile("new_user", "Newbie", "new@example.com", 0, 0)
        assert (reply.decks, reply.match) == ((), None)


@run_async
async def test_refused_registrations(tmp_path):
    async with server_with_users(tmp_path, "alice") as server, server.client() as client:
        assert "Password" in await client.refused(m.Register("new_user", "Newbie", "short", "new@example.com"))
        assert "Username" in await client.refused(m.Register("ALICE", "Newbie", "password", "new@example.com"))
        await client.ask(m.Register("new_user", "Newbie", "password", "new@example.com"), m.Registered)


@run_async
async def test_same_account_registered_twice_at_the_same_moment(tmp_path):
    async with server_with_users(tmp_path) as server, server.client() as first, server.client() as second:
        for client in (first, second):
            await client.send(m.Register("new_user", "Newbie", "password", "new@example.com"))

        replies = [type(await client.receive()) for client in (first, second)]

    assert sorted(reply.__name__ for reply in replies) == ["Registered", "Rejected"]


@run_async
async def test_wrong_username_and_wrong_password_get_the_same_answer(tmp_path):
    async with server_with_users(tmp_path, "alice") as server, server.client() as client:
        wrong_password = await client.refused(m.Login("alice", "Password"))
        assert await client.refused(m.Login("nobody", "password")) == wrong_password


@run_async
async def test_nothing_works_before_logging_in(tmp_path):
    async with server_with_users(tmp_path, "alice") as server, server.client() as client:
        for request in (m.SendChat("hi"), m.CreateDeck("Deck"), m.CreateRoom(), m.EndTurn(), m.Surrender(), m.Rejoin()):
            assert "not logged in" in await client.refused(request)


@run_async
async def test_second_login_on_one_connection_is_refused(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server, server.client("alice") as client:
        await client.refused(m.Login("bobby", "password"))


@run_async
async def test_session_is_taken_over_only_when_asked_and_with_the_password(tmp_path):
    async with server_with_users(tmp_path, "alice") as server:
        async with server.client("alice") as old, server.client() as new:
            await new.ask(m.Login("alice", "password"), m.AlreadyLoggedIn)
            await new.refused(m.Login("alice", "wrong password", take_over=True))
            await old.ask(m.SendChat("still here"), m.LobbyChat)

            await new.login("alice", take_over=True)

            await old.expect(m.SessionTakenOver)
            await old.wait_until_closed()
            await new.ask(m.SendChat("me now"), m.LobbyChat)


async def remembered_token(server, username):
    async with server.client() as client:
        return (await client.ask(m.Login(username, "password", remember=True), m.LoggedIn)).remember_token


@run_async
async def test_remembered_login_works_without_the_password_as_often_as_needed(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        token = await remembered_token(server, "alice")
        await remembered_token(server, "bobby")

        for _ in range(2):
            async with server.client() as client:
                reply = await client.ask(m.LoginRemembered(token), m.LoggedIn)
                assert (reply.profile.username, reply.remember_token) == ("alice", token)


@run_async
async def test_login_is_only_remembered_when_asked(tmp_path):
    async with server_with_users(tmp_path, "alice") as server, server.client("alice") as client:
        assert client.login_reply.remember_token is None


@run_async
async def test_unknown_remembered_logins_are_refused(tmp_path):
    async with server_with_users(tmp_path, "alice") as server, server.client() as client:
        token = await remembered_token(server, "alice")
        for wrong in ("", "alice", token[:-1], token + "x"):
            assert "no longer valid" in await client.refused(m.LoginRemembered(wrong))


@run_async
async def test_remembered_login_can_be_forgotten(tmp_path):
    async with server_with_users(tmp_path, "alice") as server:
        token, other = await remembered_token(server, "alice"), await remembered_token(server, "alice")
        async with server.client() as client:
            reply = await client.ask(m.LoginRemembered(token, remember=False), m.LoggedIn)
            assert reply.remember_token is None

        async with server.client() as client:
            await client.refused(m.LoginRemembered(token))
            await client.ask(m.LoginRemembered(other), m.LoggedIn)


@run_async
async def test_remembered_login_takes_over_a_session_only_when_asked(tmp_path):
    async with server_with_users(tmp_path, "alice") as server:
        token = await remembered_token(server, "alice")
        async with server.client("alice") as old, server.client() as new:
            await new.ask(m.LoginRemembered(token, remember=False), m.AlreadyLoggedIn)

            # nothing was forgotten, because the login did not happen
            await new.ask(m.LoginRemembered(token, take_over=True), m.LoggedIn)
            await old.expect(m.SessionTakenOver)


@run_async
async def test_malformed_messages_do_not_end_the_connection(tmp_path):
    async with server_with_users(tmp_path, "alice") as server, server.client("alice") as client:
        for message in ("nonsense", '{"type": "PlayMana", "uid": "x"}', b"\x00\x01"):
            await client.connection.send(message)
            assert (await client.expect(m.Rejected)).request == ""

        await client.ask(m.SendChat("fine"), m.LobbyChat)


# lobby


@run_async
async def test_lobby_shows_who_is_online(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server, server.client("bobby") as bobby:
        async with server.client("alice"):
            lobby = await bobby.expect(m.LobbyState, lambda lobby: len(lobby.users) == 2)
            assert statuses(lobby) == {"alice": "lobby", "bobby": "lobby"}

        lobby = await bobby.expect(m.LobbyState)
        assert statuses(lobby) == {"bobby": "lobby"}


@run_async
async def test_lobby_chat_reaches_everyone_in_the_lobby(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            await alice.send(m.SendChat("  hello \n there "))

            for client in (alice, bobby):
                assert (await client.expect(m.LobbyChat)).line == m.ChatLine("alice", "hello there")


@run_async
async def test_empty_and_too_long_chat_messages_are_refused(tmp_path):
    async with server_with_users(tmp_path, "alice") as server, server.client("alice") as alice:
        for text in ("", " \n ", "x" * 151):
            await alice.refused(m.SendChat(text))
        await alice.ask(m.SendChat("x" * 150), m.LobbyChat)


@run_async
async def test_chat_messages_with_characters_that_cannot_be_shown_are_refused(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            for text in ("\x00", "a\x00b", "bell\x07", "delete\x7f", "zero\u200bwidth", "right\u202eto left"):
                assert "can't be shown" in await alice.refused(m.SendChat(text))

            await alice.send(m.SendChat("\u00fc \u00e9 \u65e5\u672c!"))

            received = await bobby.expect(m.LobbyChat)
            assert received.line.text == "\u00fc \u00e9 \u65e5\u672c!"
            assert not any(isinstance(update, m.LobbyChat) for update in bobby.passed_over)


@run_async
async def test_refused_chat_message_is_not_kept_for_rejoining(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice:
            async with server.client("bobby") as bobby:
                await start_match(alice, bobby)
                await alice.refused(m.SendChat("\x00"))
                await alice.ask(m.SendChat("hello"), m.RoomChat)
            async with server.client("bobby") as returned:
                state = await returned.ask(m.Rejoin(), m.MatchState)

    assert state.chat == (m.ChatLine("alice", "hello"),)


@pytest.mark.parametrize("flooded", ["chat", "ready", "deck", "join", "rooms"])
@run_async
async def test_flooding_client_is_cut_off_and_nobody_else(tmp_path, flooded):
    async with server_with_users(tmp_path, "alice", "bobby", rates=RateLimits()) as server:
        async with server.client("alice") as attacker, server.client("bobby") as victim:
            deck = attacker.login_reply.decks[0].id
            room = None
            if flooded in ("ready", "deck", "join"):
                room = (await victim.ask(m.CreateRoom(), m.RoomState)).id
            if flooded in ("ready", "deck"):
                await attacker.ask(m.JoinRoom(room), m.RoomState)
                await attacker.ask(m.ChooseDeck(deck), m.RoomState)
            requests = {
                "chat": (m.SendChat("x"), m.SendChat("y")),
                "ready": (m.SetReady(True), m.SetReady(False)),
                "deck": (m.ChooseDeck(deck), m.ChooseDeck(deck)),
                "join": (m.JoinRoom(room), m.LeaveRoom()),
                "rooms": (m.CreateRoom(), m.LeaveRoom()),
            }[flooded]

            with contextlib.suppress(ConnectionClosed):
                for number in range(2000):
                    await attacker.send(requests[number % 2])

            await attacker.wait_until_closed()
            await victim.send(m.SendChat("still here"))
            await victim.expect(m.LobbyChat | m.RoomChat, lambda update: update.line.text == "still here")
            # of the 2000 requests, only the few within the limit reached the victim
            assert len(victim.passed_over) <= 100


# decks


@run_async
async def test_deck_is_created_saved_and_deleted(tmp_path):
    async with server_with_users(tmp_path, "alice") as server:
        async with server.client("alice") as alice:
            created = await alice.ask(m.CreateDeck("Second"), m.DecksChanged)
            saved = await alice.ask(m.SaveDeck(created.created, {5: 3}), m.DecksChanged)
            assert saved.decks[1] == m.DeckInfo(created.created, "Second", {5: 3})
            await alice.ask(m.DeleteDeck(saved.decks[0].id), m.DecksChanged)

        async with server.client("alice") as alice:
            assert alice.login_reply.decks == (m.DeckInfo(created.created, "Second", {5: 3}),)


@run_async
async def test_decks_of_other_users_are_out_of_reach(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            deck_id = alice.login_reply.decks[0].id
            await bobby.refused(m.SaveDeck(deck_id, {}))
            await bobby.refused(m.DeleteDeck(deck_id))
            await bobby.ask(m.CreateRoom(), m.RoomState)
            await bobby.refused(m.ChooseDeck(deck_id))

        async with server.client("alice") as alice:
            assert alice.login_reply.decks[0].cards == ANY_DECK


# rooms


@run_async
async def test_room_is_created_joined_and_left(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby", "carol") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby, server.client("carol") as carol:
            room = await alice.ask(m.CreateRoom(), m.RoomState)
            assert (room.owner, room.guest, room.deck_id) == ("alice", None, None)
            lobby = await carol.expect(m.LobbyState, lambda lobby: lobby.rooms)
            assert (rooms(lobby), statuses(lobby)["alice"]) == ([("alice", None, False)], "room")

            await bobby.ask(m.JoinRoom(room.id), m.RoomState)
            assert (await alice.expect(m.RoomState)).guest == "bobby"
            assert rooms(await carol.expect(m.LobbyState)) == [("alice", "bobby", False)]
            assert "full" in await carol.refused(m.JoinRoom(room.id))

            assert not (await bobby.ask(m.LeaveRoom(), m.RoomLeft)).closed
            assert (await alice.expect(m.RoomState)).guest is None
            assert rooms(await bobby.expect(m.LobbyState)) == [("alice", None, False)]


@run_async
async def test_room_closes_when_its_owner_leaves(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            room = await alice.ask(m.CreateRoom(), m.RoomState)
            await bobby.ask(m.JoinRoom(room.id), m.RoomState)

            await alice.ask(m.LeaveRoom(), m.RoomLeft)

            assert (await bobby.expect(m.RoomLeft)).closed
            assert rooms(await bobby.expect(m.LobbyState)) == []
            await bobby.refused(m.JoinRoom(room.id))
            await bobby.ask(m.CreateRoom(), m.RoomState)


@run_async
@pytest.mark.parametrize("leaver", ["alice", "bobby"])
async def test_disconnecting_leaves_the_room(tmp_path, leaver):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            room = await alice.ask(m.CreateRoom(), m.RoomState)
            await bobby.ask(m.JoinRoom(room.id), m.RoomState)
            await alice.expect(m.RoomState)

            if leaver == "alice":
                await alice.connection.close()
                assert (await bobby.expect(m.RoomLeft)).closed
            else:
                await bobby.connection.close()
                assert (await alice.expect(m.RoomState)).guest is None


@run_async
async def test_room_needs_a_playable_deck(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            room = await alice.ask(m.CreateRoom(), m.RoomState)
            full = bobby.login_reply.decks[0].id
            await bobby.ask(m.SaveDeck(full, {1: 4}), m.DecksChanged)
            await bobby.ask(m.CreateDeck("Empty"), m.DecksChanged)
            for request in (m.CreateRoom(), m.JoinRoom(room.id)):
                assert "complete deck" in await bobby.refused(request)

            # the empty deck does not get in the way of the complete one
            await bobby.ask(m.SaveDeck(full, ANY_DECK), m.DecksChanged)
            await bobby.ask(m.JoinRoom(room.id), m.RoomState)


@run_async
async def test_user_can_only_be_in_one_room(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            room = await bobby.ask(m.CreateRoom(), m.RoomState)
            await alice.ask(m.CreateRoom(), m.RoomState)

            for request in (m.CreateRoom(), m.JoinRoom(room.id)):
                assert "already in one" in await alice.refused(request)


@run_async
async def test_room_chat_stays_in_the_room(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby", "carol") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby, server.client("carol") as carol:
            room = await alice.ask(m.CreateRoom(), m.RoomState)
            await bobby.ask(m.JoinRoom(room.id), m.RoomState)

            await bobby.send(m.SendChat("secret"))
            for client in (alice, bobby):
                assert (await client.expect(m.RoomChat)).line == m.ChatLine("bobby", "secret")

            await carol.ask(m.SendChat("anyone?"), m.LobbyChat)
            assert not any(isinstance(update, m.RoomChat) for update in carol.passed_over)
            await alice.ask(m.SendChat("only us"), m.RoomChat)
            assert not any(isinstance(update, m.LobbyChat) for update in alice.passed_over)


@run_async
async def test_becoming_ready(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            deck = m.ChooseDeck(alice.login_reply.decks[0].id)
            for request in (deck, m.SetReady(True), m.LeaveRoom()):
                assert "not in a room" in await alice.refused(request)
            room = await alice.ask(m.CreateRoom(), m.RoomState)
            assert (await alice.ask(deck, m.RoomState)).deck_id == deck.deck_id
            assert "another player" in await alice.refused(m.SetReady(True))

            joined = await bobby.ask(m.JoinRoom(room.id), m.RoomState)
            assert joined.deck_id is None  # the owner's deck is nobody else's business
            assert "Choose a deck" in await bobby.refused(m.SetReady(True))
            await alice.expect(m.RoomState)

            assert (await alice.ask(m.SetReady(True), m.RoomState)).owner_ready
            assert not (await alice.ask(m.SetReady(False), m.RoomState)).owner_ready
            assert (await alice.ask(m.SetReady(True), m.RoomState)).owner_ready
            # choosing a deck again needs a new confirmation
            assert not (await alice.ask(deck, m.RoomState)).owner_ready


@run_async
async def test_owner_is_not_ready_any_more_when_the_guest_leaves(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            room = await alice.ask(m.CreateRoom(), m.RoomState)
            await bobby.ask(m.JoinRoom(room.id), m.RoomState)
            await alice.expect(m.RoomState)
            await alice.ask(m.ChooseDeck(alice.login_reply.decks[0].id), m.RoomState)
            await alice.ask(m.SetReady(True), m.RoomState)

            await bobby.send(m.LeaveRoom())

            assert not (await alice.expect(m.RoomState)).owner_ready


# test accounts


def test_test_accounts_have_the_premade_decks_and_are_created_once():
    with contextlib.closing(open_database(":memory:", CARDS)) as db:
        names = ["Blitz", "Fire and Water", "Fortress"]
        assert test_accounts.create_test_accounts(db, CARDS) == {"player_one": names, "player_two": names}
        assert test_accounts.create_test_accounts(db, CARDS) == {"player_one": [], "player_two": []}

        for user_id in (1, 2):
            decks = deck_storage.load_decks(db, user_id)
            assert [deck.name for deck in decks] == names
            assert [sum(deck.cards.values()) for deck in decks] == [40] * 3


def test_existing_test_accounts_only_get_the_decks_they_are_missing():
    with contextlib.closing(open_database(":memory:", CARDS)) as db:
        test_accounts.create_test_accounts(db, CARDS)
        first, *_, last = deck_storage.load_decks(db, 1)
        deck_storage.save_deck(db, 1, first.id, {1: 1}, CARDS)
        deck_storage.delete_deck(db, 1, last.id)

        assert test_accounts.create_test_accounts(db, CARDS) == {"player_one": [last.name], "player_two": []}

        assert deck_storage.load_decks(db, 1)[0].cards == {1: 1}


@run_async
async def test_both_test_accounts_can_be_logged_in_at_once(tmp_path):
    async with server_with_users(tmp_path) as server:
        with contextlib.closing(open_database(server.database, CARDS)) as db:
            test_accounts.create_test_accounts(db, CARDS)

        async with server.client("player_one") as one, server.client("player_two") as two:
            assert (one.login_reply.profile.nickname, two.login_reply.profile.nickname) == ("PlayerOne", "PlayerTwo")
            await one.ask(m.CreateRoom(), m.RoomState)


@run_async
async def test_wrong_passwords_do_not_use_up_the_logins_of_an_account(tmp_path):
    async with server_with_users(tmp_path, "alice", rates=RateLimits(logins=1)) as server:
        async with server.client() as stranger:
            for _ in range(3):
                await stranger.refused(m.Login("alice", "wrong password"))
        async with server.client("alice"):
            pass


class HeldPasswordCheck:
    """Stands in for the slow work on a password: every check waits until all are let go."""

    def __init__(self):
        self.running = self.most = 0
        self.lock = threading.Condition()
        self.released = False

    def __call__(self, *arguments):
        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
            self.lock.notify_all()
            assert self.lock.wait_for(lambda: self.released, 10)
            self.running -= 1
        return True

    def wait_for_running(self, count, seconds):
        with self.lock:
            return self.lock.wait_for(lambda: self.running >= count, seconds)

    def release(self):
        with self.lock:
            self.released = True
            self.lock.notify_all()


@pytest.mark.parametrize("kind", ["login", "register"])
@run_async
async def test_only_4_passwords_are_worked_on_at_a_time(tmp_path, monkeypatch, kind):
    held = HeldPasswordCheck()
    if kind == "login":
        monkeypatch.setattr(accounts, "password_matches", held)
    else:
        monkeypatch.setattr(accounts, "hash_password", lambda password: str(held(password)))
    with contextlib.closing(open_database(":memory:", CARDS)) as db:
        for number in range(6):
            accounts.create_user(db, f"user_{number}", f"nick_{number}", f"{number}@example.com", "hash")
        game = GameServer(db, CARDS, random.Random(1), asyncio.get_running_loop())
        inboxes = [[] for _ in range(6)]
        requests = [
            m.Login(f"user_{number}", "password")
            if kind == "login"
            else m.Register(f"new_user_{number}", f"new_nick_{number}", "password", f"new_{number}@example.com")
            for number in range(6)
        ]
        tasks = [
            asyncio.create_task(game.handle(Session(send=inbox.append, close=lambda: None), request))
            for inbox, request in zip(inboxes, requests)
        ]
        try:
            # without blocking the loop, which has to start the checks
            assert await asyncio.to_thread(held.wait_for_running, 4, 5)
            assert not await asyncio.to_thread(held.wait_for_running, 5, 0.3)
        finally:
            held.release()
        await asyncio.gather(*tasks)

        assert held.most == 4
        answer = m.LoggedIn if kind == "login" else m.Registered
        assert all(isinstance(inbox[0], answer) for inbox in inboxes)
