"""Matches on the server over time, which passes only when a test says so."""

import contextlib
import random
from dataclasses import dataclass, field

import pytest
from server_client import choose_command, run_async
from table import ANY_DECK, BY_NAME, CARDS, ME, OPPONENT, Table, engaged

from clash.cards.decks import in_order, load_testing_decks
from clash.protocol import messages as m
from clash.protocol import pacing
from clash.rules import CardMoved, DecisionKind, Match, Phase, TurnStarted, view_for
from clash.rules.position import parse_position
from clash.server import accounts, deck_storage
from clash.server.app import run_server
from clash.server.clock import TimeLimits
from clash.server.database import open_database
from clash.server.game_server import GameServer, Session
from clash.server.rate_limit import RateLimits

# dealing the cards and saying who begins
DEALING = 10 * 0.14 + 2.2


@dataclass(eq=False)
class Timer:
    at: float
    action: object
    arguments: tuple
    cancelled: bool = False

    def cancel(self):
        self.cancelled = True


class FakeTime:
    """Takes the place of the event loop."""

    def __init__(self):
        self.now = 50_000.0
        self.timers = []

    def time(self):
        return self.now

    def call_at(self, at, action, *arguments):
        self.timers.append(Timer(at, action, arguments))
        return self.timers[-1]

    def waiting(self):
        return [timer for timer in self.timers if not timer.cancelled]

    def advance(self, seconds):
        until = self.now + seconds
        for _ in range(10_000):
            self.timers = self.waiting()
            due = [timer for timer in self.timers if timer.at <= until]
            if not due:
                self.now = until
                return
            timer = min(due, key=lambda timer: timer.at)
            self.timers.remove(timer)
            self.now = max(self.now, timer.at)
            timer.action(*timer.arguments)
        raise AssertionError("the timers never stop")


@dataclass
class Player:
    user: accounts.User
    token: str
    deck: int
    inbox: list = field(default_factory=list)
    session: Session | None = None

    def got(self, kind):
        return [update for update in self.inbox if isinstance(update, kind)]

    def last(self, kind):
        return self.got(kind)[-1]


class Server:
    def __init__(self, db, seed, limits, scenario=None, position=None, rates=RateLimits.unlimited()):
        self.time = FakeTime()
        self.db = db
        self.game = GameServer(db, CARDS, random.Random(seed), self.time, limits, scenario, position, rates)
        self.players = []
        for name in ("alice", "bobby"):
            user = accounts.create_user(db, name, name, f"{name}@example.com", "hash")
            deck = deck_storage.create_deck(db, user.id, "Deck")
            deck_storage.save_deck(db, user.id, deck, ANY_DECK, CARDS)
            self.players.append(Player(user, accounts.remember_login(db, user.id), deck))

    async def connect(self, player):
        player.inbox.clear()
        player.session = Session(send=player.inbox.append, close=lambda: None)
        await self.game.handle(player.session, m.LoginRemembered(player.token))

    async def start(self, table=None):
        alice, bobby = self.players
        for player in self.players:
            await self.connect(player)
        await self.ask(alice, m.CreateRoom())
        await self.ask(bobby, m.JoinRoom(1))
        for player in self.players:
            await self.ask(player, m.ChooseDeck(player.deck))
            await self.ask(player, m.SetReady(True))
        self.first = alice.last(m.MatchState).view.active_player
        self.match = alice.session.match.match
        if table:
            # ME is whoever begins
            order = (ME, OPPONENT) if self.first == 0 else (OPPONENT, ME)
            self.match.phase = table.match.phase
            for number, side in enumerate(order):
                for zone, cards in table.match.zones[side].items():
                    for card in cards:
                        card.owner = number
                    self.match.zones[number][zone][:] = cards
        self.time.advance(DEALING)

    @property
    def active(self):
        return self.players[self.first]

    @property
    def waiting(self):
        return self.players[1 - self.first]

    async def ask(self, player, request):
        await self.game.handle(player.session, request)

    async def refused(self, player, request):
        before = len(player.got(m.Rejected))
        await self.ask(player, request)
        assert len(player.got(m.Rejected)) == before + 1
        return player.last(m.Rejected).reason

    def leave(self, player):
        self.game.disconnected(player.session)

    async def rejoin(self, player):
        await self.connect(player)
        await self.ask(player, m.Rejoin())
        return player.last(m.MatchState)

    def record(self, player):
        profile = accounts.load_profile(self.db, player.user.id)
        return profile.games_won, profile.games_lost


@contextlib.asynccontextmanager
async def new_server(seed=1, limits=TimeLimits(), scenario=None, position=None, rates=RateLimits.unlimited()):
    with contextlib.closing(open_database(":memory:", CARDS)) as db:
        yield Server(db, seed, limits, scenario, position, rates)


# turns


@run_async
async def test_turn_ends_by_itself_after_90_seconds():
    async with new_server() as server:
        await server.start()

        server.time.advance(89.9)
        assert not server.active.got(m.MatchUpdate)
        server.time.advance(0.1)

        update = server.waiting.last(m.MatchUpdate)
        assert TurnStarted(1 - server.first, 2) in update.events
        assert (update.view.active_player, update.view.phase) == (1 - server.first, Phase.MANA)
        assert not server.match.zones[server.first]["mana"]


@run_async
async def test_animations_come_before_the_time_of_a_turn():
    async with new_server() as server:
        await server.start()
        await server.ask(server.active, m.PlayMana(server.match.actions(server.first).play_as_mana[0]))

        # one card condenses into its mana card and moves for half a second, and the turn had 90 seconds left
        server.time.advance(90 + pacing.MOVE_TIME + pacing.MANA_PLAY_TIME - 0.05)
        assert server.match.turn == 1
        server.time.advance(0.1)

        assert server.match.turn == 2


@run_async
async def test_both_players_see_whose_time_runs():
    async with new_server() as server:
        await server.start()

        for player in server.players:
            first = player.got(m.ClockChanged)[0]
            assert (first.player, first.milliseconds, first.running) == (server.first, 90_000, True)
            assert first.starts_in == pytest.approx(DEALING * 1000, abs=1)

        server.time.advance(90)
        second = server.active.last(m.ClockChanged)
        assert (second.player, second.milliseconds) == (1 - server.first, 90_000)


@run_async
async def test_many_timeouts_in_a_row_do_not_lose():
    async with new_server() as server:
        await server.start()

        # both decks are only empty from turn 61 on
        server.time.advance(60 * 90)

        assert server.match.result is None
        assert server.match.turn > 40


@run_async
async def test_idle_match_ends_in_a_draw_and_leaves_no_timer():
    async with new_server() as server:
        await server.start()

        server.time.advance(100 * 95)

        assert server.active.last(m.MatchEnded).outcome is m.Outcome.DRAW
        assert server.time.waiting() == []


@run_async
async def test_request_that_comes_too_late_is_refused():
    async with new_server() as server:
        await server.start()
        # the timer itself hasn't had its turn yet
        server.time.now += 90

        assert await server.refused(server.active, m.NextPhase()) == "Your time ran out."

        assert (server.match.turn, server.match.phase) == (2, Phase.MANA)


# decisions


def blocking():
    return Table(Phase.ATTACK, {"battle": ["Zrul"]}, {"battle": ["Hulor"]})


async def attack_first_safeguard(server, table, attacker="Zrul"):
    target = table.safeguards(1)
    await server.ask(server.active, m.AttackSafeguards(table.mine(attacker, "battle"), tuple(target)))


@run_async
async def test_player_who_is_asked_to_block_has_20_seconds_and_then_does_not_block():
    async with new_server() as server:
        table = blocking()
        await server.start(table)
        server.time.advance(30)
        await attack_first_safeguard(server, table)
        shown = server.waiting.last(m.ClockChanged)
        assert (shown.player, shown.milliseconds) == (1 - server.first, 20_000)

        # rotating the attacker and the arrow, then the decision
        server.time.advance(1.25 + 20)

        decision = server.match.decision
        assert decision.kind is DecisionKind.REVEAL_SAFEGUARD
        assert table.names(OPPONENT, "battle") == ["Hulor"]
        assert not table.find(OPPONENT, "Hulor", "battle").engaged


@run_async
async def test_turn_waits_while_the_other_player_decides():
    async with new_server() as server:
        table = blocking()
        await server.start(table)
        server.time.advance(30)
        await attack_first_safeguard(server, table)
        server.time.advance(5)

        decision = server.match.decision
        await server.ask(server.waiting, m.Answer((table.theirs("Hulor", "battle"),), decision.number))

        assert server.active.last(m.ClockChanged).milliseconds == pytest.approx(60_000, abs=2)


@run_async
async def test_own_decisions_are_made_at_once_when_the_turn_runs_out():
    async with new_server() as server:
        table = Table(mine={"hand": ["Cataclysm"]}, theirs={"battle": ["Zrul", "Flux"], "mana": ["June", "Terrane"]})
        await server.start(table)
        await server.ask(server.active, m.PlayCard(table.mine("Cataclysm", "hand"), tuple(table.payment("Cataclysm"))))
        assert server.match.decision

        # six mana turn, the spell is cast, and the turn runs out
        server.time.advance(6 * 0.16 + 0.5 + pacing.CAST_TIME + 90)

        assert (server.match.turn, server.match.decision) == (2, None)
        # the first two effects each returned a card, and the new turn drew one
        assert len(server.match.zones[1 - server.first]["hand"]) == 3


@run_async
async def test_turn_that_ran_out_ends_after_the_other_players_decision():
    async with new_server() as server:
        table = Table(Phase.ATTACK, {"battle": ["Baraq"]}, {"battle": ["Zrul", "Jugguro, The Protector"]})
        await server.start(table)
        await attack_first_safeguard(server, table, "Baraq")
        assert server.match.decision.kind is DecisionKind.CHOOSE_CARDS

        server.time.advance(1.25 + 90)
        assert (server.match.turn, server.match.decision.kind) == (1, DecisionKind.BLOCK)
        await server.ask(server.waiting, m.Answer(server.match.decision.options, server.match.decision.number))

        assert server.match.turn == 2


@run_async
async def test_answer_to_a_decision_that_is_over_is_not_taken_for_the_next_one():
    async with new_server() as server:
        table = Table(Phase.ATTACK, {"battle": ["Rockoz"]}, {"safeguards": ["Decadence of Life"] * 3})
        await server.start(table)
        attack = m.AttackSafeguards(table.mine("Rockoz", "battle"), tuple(table.safeguards(2, 1)))
        await server.ask(server.active, attack)
        order = server.match.decision
        await server.ask(server.waiting, m.Answer(order.options, order.number))
        first = server.match.decision
        # the shield of the first breaks before it is asked about
        server.time.advance(1.25 + pacing.BREAK_TIME + 20)
        second = server.match.decision
        assert (second.kind, second.source) == (DecisionKind.REVEAL_SAFEGUARD, order.options[1])

        assert await server.refused(server.waiting, m.Answer((), first.number)) == "That choice is over."

        assert server.match.decision is second


# disconnecting


@run_async
async def test_match_pauses_for_60_seconds_and_then_goes_on():
    async with new_server() as server:
        await server.start()
        stayed = server.active
        server.time.advance(20)

        server.leave(server.waiting)

        assert stayed.last(m.OpponentDisconnected).seconds_left == 60
        assert not stayed.last(m.ClockChanged).running
        assert "paused" in await server.refused(stayed, m.NextPhase())
        server.time.advance(60)
        assert stayed.last(m.OpponentDisconnected).seconds_left == 0
        clock = stayed.last(m.ClockChanged)
        assert (clock.running, clock.milliseconds) == (True, pytest.approx(70_000, abs=2))
        await server.ask(stayed, m.NextPhase())
        assert server.match.phase is Phase.SUMMON
        assert not stayed.got(m.MatchEnded)


@run_async
async def test_absent_players_turns_last_10_seconds():
    async with new_server() as server:
        await server.start()
        stayed = server.waiting
        server.leave(server.active)
        server.time.advance(60)
        assert stayed.last(m.ClockChanged).milliseconds == 10_000

        server.time.advance(9.9)
        assert server.match.turn == 1
        server.time.advance(0.1)

        assert server.match.turn == 2
        assert stayed.last(m.ClockChanged).milliseconds == 90_000


@run_async
async def test_paused_clock_shows_the_time_that_is_really_left():
    async with new_server() as server:
        await server.start()
        stayed = server.waiting
        server.time.advance(10)

        server.leave(server.active)

        paused = stayed.last(m.ClockChanged)
        assert (paused.running, paused.milliseconds) == (False, pytest.approx(80_000, abs=2))
        server.time.advance(60)
        short = stayed.last(m.ClockChanged)
        assert (short.running, short.milliseconds) == (True, pytest.approx(10_000, abs=2))


@run_async
async def test_player_who_leaves_again_without_pause_gets_10_seconds_and_not_the_rest_of_the_last_10():
    async with new_server() as server:
        await server.start()
        leaver, stayed = server.active, server.waiting
        server.leave(leaver)
        server.time.advance(60 + 9.5)
        await server.rejoin(leaver)
        assert leaver.last(m.ClockChanged).milliseconds == pytest.approx(80_500, abs=2)

        server.leave(leaver)

        assert stayed.last(m.ClockChanged).milliseconds == pytest.approx(10_000, abs=2)
        server.time.advance(9.9)
        assert server.match.turn == 1
        server.time.advance(0.1)
        assert server.match.turn == 2


@run_async
async def test_6_seconds_stay_6_seconds_when_the_pause_is_used_up():
    async with new_server() as server:
        await server.start()
        server.time.advance(84)
        server.leave(server.active)

        server.time.advance(60 + 5.9)
        assert server.match.turn == 1
        server.time.advance(0.1)

        assert server.match.turn == 2


@run_async
async def test_absent_players_decisions_last_3_seconds():
    async with new_server() as server:
        table = blocking()
        await server.start(table)
        server.leave(server.waiting)
        server.time.advance(60)

        await attack_first_safeguard(server, table)

        assert server.active.last(m.ClockChanged).milliseconds == 3000
        server.time.advance(1.25 + 3)
        assert server.match.decision.kind is DecisionKind.REVEAL_SAFEGUARD


@run_async
async def test_pool_is_not_refilled_by_reconnecting():
    async with new_server() as server:
        await server.start()
        leaver = server.waiting
        for left in (60, 40, 20):
            server.leave(leaver)
            assert server.active.last(m.OpponentDisconnected).seconds_left == left
            server.time.advance(20)
            await server.rejoin(leaver)

        server.leave(leaver)

        assert server.active.last(m.OpponentDisconnected).seconds_left == 0
        await server.ask(server.active, m.NextPhase())
        assert server.match.phase is Phase.SUMMON


@run_async
async def test_logging_in_without_rejoining_still_counts_as_gone():
    async with new_server() as server:
        await server.start()
        leaver = server.active
        server.leave(leaver)
        server.time.advance(25)

        await server.connect(leaver)

        assert leaver.last(m.LoggedIn).match.seconds_left == 35
        server.time.advance(35 + 10)
        assert server.match.turn == 2


@run_async
async def test_player_comes_back_into_the_match_as_it_is_by_then():
    async with new_server() as server:
        await server.start()
        leaver = server.active
        server.leave(leaver)
        server.time.advance(60 + 10)
        # the cards move, then a whole turn of the other player
        server.time.advance(2 + 90)
        assert server.match.turn == 3

        state = await server.rejoin(leaver)

        assert (state.view.turn, state.view.active_player) == (3, server.first)
        assert leaver.last(m.ClockChanged).milliseconds > 60_000
        assert server.waiting.last(m.OpponentReconnected)


@run_async
async def test_returning_in_the_short_turn_gives_back_the_rest_of_the_long_one():
    async with new_server() as server:
        await server.start()
        leaver = server.active
        server.leave(leaver)
        server.time.advance(60 + 8)

        await server.rejoin(leaver)

        assert leaver.last(m.ClockChanged).milliseconds == pytest.approx(82_000, abs=2)


@run_async
@pytest.mark.parametrize("seed", range(6))
async def test_player_who_stays_can_play_until_they_win(seed):
    async with new_server(seed) as server:
        await server.start()
        stayed, gone, number = server.players[0], server.players[1], 0
        server.leave(gone)
        server.time.advance(60)
        rng = random.Random(seed)

        for _ in range(2000):
            if stayed.got(m.MatchEnded):
                break
            updates = stayed.got(m.MatchUpdate)
            view = updates[-1].view if updates else stayed.last(m.MatchState).view
            acting = view.decision.player if view.decision else view.active_player
            if acting == number:
                await server.ask(stayed, choose_command(view, rng))
            else:
                server.time.advance(20)
            assert not stayed.got(m.Rejected)

        assert stayed.last(m.MatchEnded).outcome is m.Outcome.VICTORY
        assert (server.record(stayed), server.record(gone)) == ((1, 0), (0, 1))
        assert server.time.waiting() == []


@run_async
async def test_match_ends_without_a_result_when_both_pools_are_used_up():
    async with new_server() as server:
        await server.start()
        alice, bobby = server.players
        server.leave(alice)
        server.time.advance(30)
        server.leave(bobby)

        server.time.advance(59.9)
        assert server.game.matches
        server.time.advance(0.1)

        assert not server.game.matches
        assert (server.record(alice), server.record(bobby)) == ((0, 0), (0, 0))
        assert server.time.waiting() == []


@run_async
async def test_both_gone_after_both_pools_were_used_up_ends_at_once():
    async with new_server(limits=TimeLimits(pause=0)) as server:
        await server.start()

        for player in server.players:
            server.leave(player)

        assert not server.game.matches


@run_async
async def test_surrendering_works_during_a_pause():
    async with new_server() as server:
        await server.start()
        server.leave(server.waiting)

        await server.ask(server.active, m.Surrender())

        assert server.active.last(m.MatchEnded).outcome is m.Outcome.DEFEAT
        assert server.time.waiting() == []


@run_async
async def test_timeouts_show_nothing_that_the_other_player_must_not_see():
    async with new_server() as server:
        await server.start()

        server.time.advance(3 * 92)

        for number, player in enumerate(server.players):
            for update in player.got(m.MatchUpdate):
                assert update.view.opponent.hand == ()
                for event in update.events:
                    if isinstance(event, CardMoved) and event.source == "deck" and event.owner != number:
                        assert (event.card, event.uid, event.new_uid) == (None, None, None)


@run_async
async def test_closing_the_server_stops_every_timer():
    async with new_server() as server:
        await server.start()

        server.game.close()

        assert server.time.waiting() == []


# moves that advance


@run_async
@pytest.mark.parametrize("move", ["play", "creature", "safeguards", "player"])
async def test_server_passes_the_phases_on_the_way_to_a_move(move):
    theirs = {"battle": [engaged("Volta")]} | ({"safeguards": []} if move == "player" else {})
    table = Table(Phase.MANA, {"hand": ["Jollish"], "battle": ["Zrul"]}, theirs)
    async with new_server() as server:
        await server.start(table)
        zrul = table.mine("Zrul", "battle")
        request = {
            "play": lambda: m.PlayCard(table.mine("Jollish", "hand"), tuple(table.payment("Jollish")), advance=True),
            "creature": lambda: m.AttackCreature(zrul, table.theirs("Volta", "battle"), advance=True),
            "safeguards": lambda: m.AttackSafeguards(zrul, tuple(table.safeguards(1)), advance=True),
            "player": lambda: m.AttackPlayer(zrul, advance=True),
        }[move]()

        await server.ask(server.active, request)

        assert not server.active.got(m.Rejected)
        assert server.active.last(m.MatchUpdate).view.phase is (Phase.SUMMON if move == "play" else Phase.ATTACK)


# failures inside the engine


@run_async
async def test_move_that_fails_inside_the_engine_is_undone_and_the_match_goes_on(caplog):
    async with new_server() as server:
        await server.start()
        match = server.match
        await server.ask(server.active, m.NextPhase())
        await server.ask(server.active, m.NextPhase())
        before = server.active.last(m.MatchUpdate).view

        def broken(player):
            raise RuntimeError("a bug in the engine")

        match._draw = broken
        reason = await server.refused(server.active, m.EndTurn())

        assert "undone" in reason
        recorded = server.active.session.match.recorded
        assert f"Seed {recorded.seed}" in caplog.text and "RuntimeError" in caplog.text
        assert server.active.session.match.match is not match
        assert view_for(server.active.session.match.match, server.first) == before
        await server.ask(server.active, m.EndTurn())
        assert server.active.session.match.match.active_player == 1 - server.first


def break_time_out(monkeypatch):
    tried = []

    def broken(match, player):
        tried.append(player)
        raise RuntimeError("a bug in the engine")

    monkeypatch.setattr(Match, "time_out", broken)
    return tried


@run_async
async def test_time_out_that_fails_inside_the_engine_ends_the_match_without_a_result(caplog, monkeypatch):
    async with new_server() as server:
        await server.start()
        tried = break_time_out(monkeypatch)

        server.time.advance(90)

        assert len(tried) == 1
        for player in server.players:
            assert player.got(m.MatchEnded) == [m.MatchEnded(m.Outcome.ABANDONED, None)]
            assert server.record(player) == (0, 0)
            assert player.session.match is None
        assert server.time.waiting() == []
        assert caplog.text.count("A match command failed") == 1 and "RuntimeError" in caplog.text
        await server.ask(server.active, m.CreateRoom())
        assert server.active.got(m.RoomState)


@run_async
async def test_move_that_comes_as_a_time_out_fails_finds_the_match_over(monkeypatch):
    async with new_server() as server:
        await server.start()
        tried = break_time_out(monkeypatch)
        # the timer is late, so the move is the first to notice
        server.time.now += 90

        reason = await server.refused(server.active, m.NextPhase())

        assert reason == "The match is over."
        assert len(tried) == 1
        assert server.time.waiting() == []


@run_async
async def test_player_who_is_gone_when_a_time_out_fails_has_no_match_to_rejoin(monkeypatch):
    async with new_server() as server:
        await server.start()
        server.leave(server.active)
        tried = break_time_out(monkeypatch)

        # the pause, and then the short turn of a player who is gone
        server.time.advance(60 + 10)

        assert len(tried) == 1
        assert server.waiting.got(m.MatchEnded) == [m.MatchEnded(m.Outcome.ABANDONED, None)]
        await server.connect(server.active)
        assert server.active.last(m.LoggedIn).match is None


@run_async
async def test_scenario_starts_every_match_with_its_decks_in_their_order():
    decks = load_testing_decks(CARDS)
    scenario = in_order(decks["Deaths"], CARDS), in_order(decks["Blocking"], CARDS)
    async with new_server(scenario=scenario) as server:
        await server.start()

        assert server.first == 0
        for number, order in enumerate(scenario):
            dealt = [
                card.card.id for zone in ("safeguards", "hand", "deck") for card in server.match.zones[number][zone]
            ]
            assert dealt == order


# matches that start from a position

POSITION = parse_position(
    {
        "active_player": 1,
        "turn": 6,
        "phase": "summon",
        "players": [
            {"hand": ["Jollish"], "graveyard": ["Zrul", "Flux"], "safeguards": ["Flux", "June"]},
            {"hand": ["Baraq"], "mana": ["Volta"] * 3, "battle": ["Qroax"]},
        ],
    },
    CARDS,
)


def zone_names(match, number, zone):
    return [card.card.name for card in match.zones[number][zone]]


@run_async
async def test_position_starts_every_match_as_described():
    async with new_server(position=POSITION) as server:
        await server.start()

        match = server.match
        assert (match.active_player, match.turn, match.phase.value) == (1, 6, "summon")
        assert zone_names(match, 0, "safeguards") == ["Flux", "June"]
        assert zone_names(match, 0, "graveyard") == ["Zrul", "Flux"]
        assert zone_names(match, 1, "battle") == ["Qroax"] and zone_names(match, 1, "hand") == ["Baraq"]
        # the room's owner is player 0, and the clock starts with whoever the position says
        assert server.players[0].last(m.MatchState).view.own.hand[0].card == BY_NAME["Jollish"].id
        assert server.players[1].last(m.MatchState).view.active_player == 1


@run_async
async def test_a_match_from_a_position_never_runs_out_of_time():
    async with new_server(position=POSITION) as server:
        await server.start()
        before = len(server.players[1].inbox)

        server.time.advance(3 * 24 * 3600)

        assert server.match.active_player == 1 and server.match.turn == 6
        assert not server.players[0].got(m.MatchEnded)
        assert len(server.players[1].inbox) == before


@run_async
async def test_a_match_from_a_position_does_not_change_anyones_record():
    async with new_server(position=POSITION) as server:
        await server.start()

        await server.ask(server.players[0], m.Surrender())

        assert server.players[1].got(m.MatchEnded)[0].outcome is m.Outcome.VICTORY
        assert [server.record(player) for player in server.players] == [(0, 0), (0, 0)]


@run_async
async def test_a_position_is_only_played_on_this_computer():
    for host in ("0.0.0.0", "192.168.1.5", "example.com", ""):
        with pytest.raises(ValueError, match="this computer"):
            async with run_server(host, 0, ":memory:", position=POSITION):
                pass


# how often clients may ask


async def in_lobby(server):
    """Both players, logged in, a second after the requests that it took."""
    for player in server.players:
        await server.connect(player)
    server.time.advance(1)
    for player in server.players:
        player.inbox.clear()
    return server.players


@run_async
async def test_account_can_send_5_chat_messages_in_5_seconds():
    async with new_server(rates=RateLimits()) as server:
        alice, bobby = await in_lobby(server)
        for number in range(5):
            await server.ask(alice, m.SendChat(str(number)))
        assert [update.line.text for update in bobby.got(m.LobbyChat)] == ["0", "1", "2", "3", "4"]

        assert "5 messages" in await server.refused(alice, m.SendChat("5"))
        server.time.advance(4.999)
        await server.refused(alice, m.SendChat("too soon"))
        server.time.advance(0.001)
        await server.ask(alice, m.SendChat("again"))

        assert bobby.last(m.LobbyChat).line.text == "again"
        assert len(bobby.got(m.LobbyChat)) == 6


@run_async
async def test_chat_limit_is_not_reset_by_connecting_again_and_is_each_accounts_own():
    async with new_server(rates=RateLimits()) as server:
        alice, bobby = await in_lobby(server)
        for number in range(5):
            await server.ask(alice, m.SendChat(str(number)))

        server.leave(alice)
        await server.connect(alice)

        await server.refused(alice, m.SendChat("5"))
        await server.ask(bobby, m.SendChat("mine"))
        assert alice.last(m.LobbyChat).line == m.ChatLine("bobby", "mine")


@run_async
async def test_refused_chat_messages_do_not_count():
    async with new_server(rates=RateLimits()) as server:
        alice, bobby = await in_lobby(server)
        for text in ("", "x" * 151, "\x00"):
            await server.refused(alice, m.SendChat(text))

        for number in range(5):
            await server.ask(alice, m.SendChat(str(number)))

        assert len(bobby.got(m.LobbyChat)) == 5


@run_async
async def test_connection_can_make_20_requests_a_second():
    async with new_server(rates=RateLimits()) as server:
        alice, bobby = await in_lobby(server)
        for number in range(20):
            await server.ask(alice, m.CreateDeck(f"Deck {number}"))
        assert len(alice.got(m.DecksChanged)) == 20

        assert "too fast" in await server.refused(alice, m.CreateDeck("One more"))
        await server.ask(bobby, m.CreateDeck("Unaffected"))
        assert len(bobby.got(m.DecksChanged)) == 1
        server.time.advance(1)
        await server.ask(alice, m.CreateDeck("Later"))

        assert len(alice.got(m.DecksChanged)) == 21
        assert alice.session.connected


@run_async
async def test_connection_that_floods_is_closed_and_ignored():
    async with new_server(rates=RateLimits()) as server:
        alice, bobby = await in_lobby(server)
        closed = []
        alice.session.close = lambda: closed.append(True)
        for _ in range(100):
            await server.ask(alice, m.LeaveRoom())
        assert not closed and alice.session.connected

        await server.ask(alice, m.LeaveRoom())

        assert closed == [True]
        assert not alice.session.connected
        assert [user.nickname for user in bobby.last(m.LobbyState).users] == ["bobby"]
        answered = len(alice.inbox)
        await server.ask(alice, m.SendChat("still here"))
        assert len(alice.inbox) == answered
        assert not bobby.got(m.LobbyChat)


@run_async
async def test_unreadable_messages_count_as_requests():
    async with new_server(rates=RateLimits()) as server:
        alice, _ = await in_lobby(server)
        for _ in range(20):
            server.game.reject_unreadable(alice.session, "unreadable")

        assert "too fast" in await server.refused(alice, m.CreateDeck("Deck"))


async def log_in_again(server, player, **options):
    """On a new connection, which takes over from the one before it. Returns the answer."""
    inbox = []
    session = Session(send=inbox.append, close=lambda: None)
    await server.game.handle(session, m.LoginRemembered(player.token, take_over=True, **options))
    return session, inbox[0]


@run_async
async def test_account_can_log_in_10_times_a_minute():
    async with new_server(rates=RateLimits()) as server:
        alice, bobby = server.players
        await server.connect(bobby)
        for _ in range(10):
            current, reply = await log_in_again(server, alice)
            assert isinstance(reply, m.LoggedIn)
        bobby.inbox.clear()

        refused, reply = await log_in_again(server, alice)

        assert (reply.request, reply.temporary) == ("LoginRemembered", True)
        assert "Wait" in reply.reason
        # whoever is logged in stays, and nobody else hears of it
        assert current.connected and not refused.user
        assert not bobby.inbox
        assert isinstance((await log_in_again(server, bobby))[1], m.LoggedIn)

        server.time.advance(59.999)
        assert isinstance((await log_in_again(server, alice))[1], m.Rejected)
        server.time.advance(0.001)
        assert isinstance((await log_in_again(server, alice))[1], m.LoggedIn)


@run_async
async def test_login_that_is_refused_for_now_keeps_its_token():
    async with new_server(rates=RateLimits()) as server:
        alice, _ = server.players
        for _ in range(10):
            await log_in_again(server, alice)

        await log_in_again(server, alice, remember=False)

        server.time.advance(60)
        assert isinstance((await log_in_again(server, alice))[1], m.LoggedIn)


@run_async
async def test_only_refusals_that_pass_with_time_are_temporary():
    async with new_server(rates=RateLimits()) as server:
        alice, _ = await in_lobby(server)
        await server.refused(alice, m.SendChat(""))
        assert not alice.last(m.Rejected).temporary
        for number in range(5):
            await server.ask(alice, m.SendChat(str(number)))

        await server.refused(alice, m.SendChat("5"))
        assert alice.last(m.Rejected).temporary

        for _ in range(20):
            server.game.reject_unreadable(alice.session, "unreadable")
        assert alice.last(m.Rejected).temporary
