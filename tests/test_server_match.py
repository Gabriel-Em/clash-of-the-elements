import asyncio
import contextlib
import random

from server_client import play, run_async, server_with_users, start_match
from table import ANY_DECK, CARDS

from clash.cards import Zone
from clash.protocol import messages as m
from clash.rules import CardMoved, EndReason
from clash.rules.position import parse_position
from clash.server import accounts, deck_storage
from clash.server.clock import TimeLimits
from clash.server.database import open_database
from clash.server.game_server import GameServer, Session


def mover(views):
    return 0 if views[0].active_player == views[0].player else 1


def someone_must_choose(views):
    return views[0].decision is not None


@run_async
async def test_two_new_users_meet_and_play_a_whole_match(tmp_path):
    async with server_with_users(tmp_path) as server, server.client() as alice, server.client() as bobby:
        for client, name in ((alice, "alice"), (bobby, "bobby")):
            await client.ask(m.Register(name, name, "password", f"{name}@example.com"), m.Registered)
            await client.login(name)
            deck = await client.ask(m.CreateDeck("My deck"), m.DecksChanged)
            client.login_reply = await client.ask(m.SaveDeck(deck.created, ANY_DECK), m.DecksChanged)

        first = await start_match(alice, bobby)
        assert [state.opponent for state in first] == ["bobby", "alice"]
        assert [len(state.view.own.hand) for state in first] == [5, 5]
        await play([alice, bobby], [state.view for state in first], random.Random(1))

        ends = [await client.expect(m.MatchEnded) for client in (alice, bobby)]
        assert sorted(end.outcome for end in ends) == [m.Outcome.DEFEAT, m.Outcome.VICTORY]
        assert {end.reason for end in ends} == {EndReason.ATTACK}
        profiles = [(await client.expect(m.ProfileChanged)).profile for client in (alice, bobby)]
        assert sorted((p.games_won, p.games_lost) for p in profiles) == [(0, 1), (1, 0)]
        assert (await alice.expect(m.LobbyState, lambda lobby: not lobby.rooms)).users

        # both can play again
        client = alice
        client.login_reply = await client.ask(m.CreateDeck("Another"), m.DecksChanged)
        await start_match(alice, bobby)


@run_async
async def test_both_players_are_shown_the_arena_that_the_server_chose_for_the_match(tmp_path):
    chosen = set()
    for seed in range(8):
        folder = tmp_path / str(seed)
        folder.mkdir()
        async with server_with_users(folder, "alice", "bobby", seed=seed) as server:
            async with server.client("alice") as alice, server.client("bobby") as bobby:
                first, second = await start_match(alice, bobby)
                assert first.arena == second.arena
                chosen.add(first.arena)

    assert chosen == set(m.ARENAS)


@run_async
async def test_opponents_hidden_cards_are_never_sent(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            for state in await start_match(alice, bobby):
                view = state.view
                assert (view.opponent.hand, view.opponent.hand_count) == ((), 5)
                hidden = view.opponent.safeguards + view.own.safeguards
                assert [card.card for card in hidden] == [None] * 10
                assert all(card.card for card in view.own.hand)


@run_async
async def test_only_the_owner_is_told_which_card_was_drawn(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            views = [state.view for state in await start_match(alice, bobby)]
            active = mover(views)
            clients = [alice, bobby]
            for request in (m.NextPhase(), m.NextPhase(), m.EndTurn()):
                await clients[active].send(request)
                updates = [await client.expect(m.MatchUpdate) for client in clients]

            drawn = [[e.card for e in update.events if isinstance(e, CardMoved)] for update in updates]
            assert drawn[active] == [None]
            assert drawn[1 - active] == [updates[1 - active].view.own.hand[-1].card]
            assert drawn[1 - active] != [None]


@run_async
async def test_match_is_shown_in_the_lobby_and_cannot_be_joined(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby", "carol") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby, server.client("carol") as carol:
            await start_match(alice, bobby)

            lobby = await carol.expect(m.LobbyState, lambda lobby: lobby.rooms and lobby.rooms[0].in_progress)
            assert (lobby.rooms[0].owner, lobby.rooms[0].guest) == ("alice", "bobby")
            assert {user.nickname: str(user.status) for user in lobby.users}["alice"] == "match"
            assert "full" in await carol.refused(m.JoinRoom(lobby.rooms[0].id))


@run_async
async def test_illegal_moves_are_refused_and_change_nothing(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby", "carol") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby, server.client("carol") as carol:
            views = [state.view for state in await start_match(alice, bobby)]
            clients = [alice, bobby]
            active, waiting = clients[mover(views)], clients[1 - mover(views)]

            assert "not your turn" in await waiting.refused(m.NextPhase())
            await active.refused(m.EndTurn())
            await active.refused(m.PlayMana(views[1 - mover(views)].own.hand[0].uid))
            for request in (m.CreateRoom(), m.LeaveRoom(), m.SetReady(True), m.Rejoin()):
                await active.refused(request)
            assert "not in a match" in await carol.refused(m.NextPhase())

            update = await active.ask(m.NextPhase(), m.MatchUpdate)
            assert (update.view.turn, len(update.view.own.hand)) == (1, 5)


@run_async
async def test_surrender_ends_the_senders_own_match(tmp_path):
    names = ["alice", "bobby", "carol", "david"]
    async with server_with_users(tmp_path, *names) as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            async with server.client("carol") as carol, server.client("david") as david:
                first = await start_match(alice, bobby)
                await start_match(carol, david)

                await david.send(m.Surrender())

                assert await david.expect(m.MatchEnded) == m.MatchEnded(m.Outcome.DEFEAT, EndReason.SURRENDER)
                assert await carol.expect(m.MatchEnded) == m.MatchEnded(m.Outcome.VICTORY, EndReason.SURRENDER)
                active = [alice, bobby][mover([state.view for state in first])]
                await active.ask(m.NextPhase(), m.MatchUpdate)
        assert server.results() == {"alice": (0, 0), "bobby": (0, 0), "carol": (1, 0), "david": (0, 1)}


@run_async
async def test_room_chat_continues_in_the_match(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            await start_match(alice, bobby)

            await alice.send(m.SendChat("good luck"))

            for client in (alice, bobby):
                assert (await client.expect(m.RoomChat)).line == m.ChatLine("alice", "good luck")


# disconnecting


@run_async
async def test_player_cut_off_during_a_choice_rejoins_and_the_match_is_finished(tmp_path):
    rng = random.Random(3)
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            clients, names = [alice, bobby], ["alice", "bobby"]
            first = await start_match(alice, bobby)
            await alice.ask(m.SendChat("hello"), m.RoomChat)
            views = await play(clients, [state.view for state in first], rng, until=someone_must_choose)
            chooser = views[0].decision.player
            other = 1 - chooser

            # cut without saying goodbye
            clients[chooser].connection.transport.abort()
            assert 0 < (await clients[other].expect(m.OpponentDisconnected)).seconds_left <= 60

            # the match waits
            assert "paused" in await clients[other].refused(m.NextPhase())
            await clients[other].ask(m.SendChat("are you there?"), m.RoomChat)

            async with server.client(names[chooser]) as returned:
                assert returned.login_reply.match.opponent == names[other]
                assert 0 < returned.login_reply.match.seconds_left <= 60
                assert "Rejoin" in await returned.refused(m.CreateRoom())
                assert "Rejoin" in await returned.refused(m.Surrender())

                state = await returned.ask(m.Rejoin(), m.MatchState)
                assert state.view == views[chooser]
                assert state.view.decision.options == views[chooser].decision.options
                assert [line.text for line in state.chat] == ["hello", "are you there?"]
                assert (state.opponent, state.opponent_seconds_left) == (names[other], None)
                assert state.arena == first[chooser].arena
                await clients[other].expect(m.OpponentReconnected)

                clients[chooser] = returned
                await play(clients, views, rng)
                ends = [await client.expect(m.MatchEnded) for client in clients]
                assert {end.reason for end in ends} == {EndReason.ATTACK}


@run_async
async def test_match_goes_on_when_the_pause_is_used_up(tmp_path):
    limits = TimeLimits(pause=0.1, absent_turn=0.1)
    async with server_with_users(tmp_path, "alice", "bobby", limits=limits) as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            first = await start_match(alice, bobby)
            active = mover([state.view for state in first])
            clients, names = [alice, bobby], ["alice", "bobby"]
            stayed = clients[1 - active]

            await clients[active].connection.close()

            await stayed.expect(m.OpponentDisconnected, lambda update: update.seconds_left == 0)
            # the absent player's turn has ended by itself
            assert (await stayed.expect(m.MatchUpdate)).view.turn == 2
            await stayed.ask(m.NextPhase(), m.MatchUpdate)
            async with server.client(names[active]) as returned:
                assert returned.login_reply.match.seconds_left == 0
                assert (await returned.ask(m.Rejoin(), m.MatchState)).view.turn == 2
                await stayed.expect(m.OpponentReconnected)
        assert server.results() == {"alice": (0, 0), "bobby": (0, 0)}


@run_async
async def test_waiting_player_can_surrender(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            await start_match(alice, bobby)
            await bobby.connection.close()
            await alice.expect(m.OpponentDisconnected)

            await alice.send(m.Surrender())

            assert (await alice.expect(m.MatchEnded)).outcome is m.Outcome.DEFEAT
            async with server.client("bobby") as returned:
                assert returned.login_reply.match is None
        assert server.results() == {"alice": (0, 1), "bobby": (1, 0)}


@run_async
async def test_match_left_by_both_players_ends_without_a_result(tmp_path):
    names = ("alice", "bobby", "carol")
    async with server_with_users(tmp_path, *names, limits=TimeLimits(pause=0.3)) as server:
        async with server.client("carol") as carol:
            async with server.client("alice") as alice, server.client("bobby") as bobby:
                await start_match(alice, bobby)
                await carol.expect(m.LobbyState, lambda lobby: lobby.rooms and lobby.rooms[0].in_progress)

            await carol.expect(m.LobbyState, lambda lobby: not lobby.rooms)
        assert server.results() == {"alice": (0, 0), "bobby": (0, 0), "carol": (0, 0)}


@run_async
async def test_player_who_returns_first_waits_for_the_other(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            await start_match(alice, bobby)

        async with server.client("alice") as alice:
            state = await alice.ask(m.Rejoin(), m.MatchState)
            assert 0 < state.opponent_seconds_left <= 60
            assert "paused" in await alice.refused(m.NextPhase())

            async with server.client("bobby") as bobby:
                state = await bobby.ask(m.Rejoin(), m.MatchState)
                assert state.opponent_seconds_left is None
                await alice.expect(m.OpponentReconnected)


@run_async
async def test_taking_over_a_session_during_a_match_goes_through_rejoining(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby, server.client() as new:
            first = await start_match(alice, bobby)

            reply = await new.login("bobby", take_over=True)

            assert reply.match.opponent == "alice"
            await bobby.expect(m.SessionTakenOver)
            await bobby.wait_until_closed()
            await alice.expect(m.OpponentDisconnected)
            assert (await new.ask(m.Rejoin(), m.MatchState)).view == first[1].view
            await alice.expect(m.OpponentReconnected)
            assert not any(isinstance(update, m.OpponentDisconnected) for update in alice.passed_over)


@run_async
async def test_player_can_disconnect_repeatedly(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            first = await start_match(alice, bobby)
            await bobby.connection.close()
            for _ in range(3):
                await alice.expect(m.OpponentDisconnected)
                async with server.client("bobby") as returned:
                    assert (await returned.ask(m.Rejoin(), m.MatchState)).view == first[1].view
                    await alice.expect(m.OpponentReconnected)


@run_async
async def test_draw_is_reported_and_not_recorded():
    # a draw needs a long match, so this one is changed from the inside: both decks are empty from the start
    with contextlib.closing(open_database(":memory:", CARDS)) as db:
        game = GameServer(db, CARDS, random.Random(1), asyncio.get_running_loop())
        inboxes, sessions = ([], []), []
        for name, inbox in zip(("alice", "bobby"), inboxes):
            user = accounts.create_user(db, name, name, f"{name}@example.com", "hash")
            user_deck = deck_storage.create_deck(db, user.id, "Deck")
            deck_storage.save_deck(db, user.id, user_deck, ANY_DECK, CARDS)
            sessions.append(Session(send=inbox.append, close=lambda: None, user=user))
            game.sessions[user.id] = sessions[-1]
        alice, bobby = sessions
        await game.handle(alice, m.CreateRoom())
        await game.handle(bobby, m.JoinRoom(1))
        for deck_id, session in enumerate(sessions, start=1):
            await game.handle(session, m.ChooseDeck(deck_id))
            await game.handle(session, m.SetReady(True))
        match = alice.match.match
        for zones in match.zones:
            zones[Zone.DECK].clear()

        for _ in range(10):
            assert not match.result
            player = sessions[match.active_player]
            for request in (m.NextPhase(), m.NextPhase(), m.EndTurn()):
                await game.handle(player, request)

        for number, inbox in enumerate(inboxes):
            assert m.MatchEnded(m.Outcome.DRAW, EndReason.DRAW) in inbox
            profile = accounts.load_profile(db, sessions[number].user.id)
            assert (profile.games_won, profile.games_lost) == (0, 0)
        await game.handle(alice, m.CreateRoom())
        assert alice.room


@run_async
async def test_a_match_from_a_position_is_played_over_the_network_without_a_clock_or_a_record(tmp_path):
    position = parse_position(
        {
            "active_player": 1,
            "phase": "summon",
            "players": [{"hand": ["Jollish"]}, {"hand": ["Flux"], "mana": ["Volta", "Volta"]}],
        },
        CARDS,
    )
    async with server_with_users(tmp_path, "alice", "bobby", position=position) as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            first, second = await start_match(alice, bobby)

            assert [state.view.active_player for state in (first, second)] == [1, 1]
            assert [CARDS[card.card].name for card in first.view.own.hand] == ["Jollish"]
            assert [CARDS[card.card].name for card in second.view.own.hand] == ["Flux"]
            clock = await alice.expect(m.ClockChanged)
            assert clock.milliseconds > 24 * 3600 * 1000

            await alice.send(m.Surrender())
            assert (await bobby.expect(m.MatchEnded)).outcome is m.Outcome.VICTORY
        assert server.results() == {"alice": (0, 0), "bobby": (0, 0)}


@run_async
async def test_each_player_is_told_the_cards_of_their_own_deck(tmp_path):
    async with server_with_users(tmp_path, "alice", "bobby") as server:
        async with server.client("alice") as alice, server.client("bobby") as bobby:
            own = {card_id for card_id in range(11, 21)}
            deck = bobby.login_reply.decks[0].id
            await bobby.ask(m.SaveDeck(deck, dict.fromkeys(own, 4)), m.DecksChanged)

            first, second = await start_match(alice, bobby)
            await bobby.connection.close()
            async with server.client("bobby") as returned:
                again = await returned.ask(m.Rejoin(), m.MatchState)

    # alice plays the deck of the cards 1 to 10
    assert first.deck == tuple(range(1, 11))
    assert second.deck == again.deck == tuple(range(11, 21))
