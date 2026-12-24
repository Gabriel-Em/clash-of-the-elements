"""Sessions, lobby, rooms and matches, independent of how messages are transported.

Everything runs in one thread. Only checking and hashing passwords leaves it, so no other request can interfere while a
request is being handled, except during those two. Timers run in that thread too, so they can't either.
"""

import asyncio
import logging
import math
import random
import sqlite3
from collections import defaultdict, deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from clash.cards import Card
from clash.cards.decks import InvalidDeck
from clash.protocol import messages as m
from clash.protocol import pacing
from clash.protocol.messages import CHAT_HISTORY, MAX_CHAT_LENGTH
from clash.rules import DecisionNeeded, EndReason, Event, IllegalMove, Match, TurnStarted, view_for
from clash.rules.position import Position
from clash.rules.replay import CommandFailed, RecordedMatch
from clash.server import accounts, deck_storage
from clash.server.accounts import InvalidRegistration, User
from clash.server.clock import MatchClock, TimeLimits
from clash.server.rate_limit import RateLimits, SlidingWindow

# the bits of a match's seed
SEED_BITS = 64
UNDONE = "Something went wrong on the server, so that move was undone. Please try again."
TOO_FAST = "You are sending requests too fast. Wait a moment."

logger = logging.getLogger(__name__)


class RequestRefused(Exception):
    """The message can be shown to the player."""


class RefusedForNow(RequestRefused):
    """The same request can succeed later."""


@dataclass(eq=False)
class Session:
    """One connection. `send` queues a message, `close` ends the connection after the queued messages."""

    send: Callable[[m.Update], None]
    close: Callable[[], None]
    connected: bool = True
    user: User | None = None
    room: Room | None = None
    match: OngoingMatch | None = None
    # requests of the last second: all of them, and those that were within the limit
    received: SlidingWindow = field(default_factory=SlidingWindow)
    admitted: SlidingWindow = field(default_factory=SlidingWindow)


@dataclass(eq=False)
class Seat:
    session: Session
    deck_id: int | None = None
    # the cards at the moment the deck was chosen; later changes to the deck don't matter
    deck: dict[int, int] | None = None
    ready: bool = False


@dataclass(eq=False)
class Room:
    id: int
    owner: Seat
    guest: Seat | None = None
    match: OngoingMatch | None = None
    chat: deque[m.ChatLine] = field(default_factory=lambda: deque(maxlen=CHAT_HISTORY))

    def seats(self) -> list[Seat]:
        return [self.owner, self.guest] if self.guest else [self.owner]


@dataclass(eq=False)
class Player:
    """A player of a match, who may be disconnected."""

    user: User
    # None while disconnected, and until a player who logged in again has rejoined
    session: Session | None


@dataclass(eq=False)
class OngoingMatch:
    room: Room
    recorded: RecordedMatch
    players: tuple[Player, Player]
    clock: MatchClock
    # where both players see it played
    arena: str
    # whether the players were last told that the match is paused
    paused: bool = False
    timer: asyncio.TimerHandle | None = None
    ended: bool = False

    @property
    def match(self) -> Match:
        return self.recorded.match

    def number_of(self, user: User) -> int:
        return 0 if self.players[0].user.id == user.id else 1


class GameServer:
    def __init__(
        self,
        db: sqlite3.Connection,
        cards: Mapping[int, Card],
        rng: random.Random,
        loop: asyncio.AbstractEventLoop,
        limits: TimeLimits = TimeLimits(),
        scenario: tuple[Sequence[int], Sequence[int]] | None = None,
        position: Position | None = None,
        rates: RateLimits = RateLimits(),
    ):
        """The loop tells the time and calls back when some has passed. A scenario replaces the decks of every match
        with two lists of cards, dealt as they are, and the owner of the room begins: for trying out how cards meet.

        A position starts every match in the middle of play, for trying out cards without the turns that lead to them.
        Nobody plays such a match for real, so it has no time limits and counts for nobody's record."""
        self.db = db
        self.cards = cards
        self.rng = rng
        self.loop = loop
        self.limits = TimeLimits.unlimited() if position else limits
        self.scenario = scenario
        self.position = position
        self.rates = rates
        self._password_checks = asyncio.Semaphore(rates.password_checks)
        self._closed = False
        self.sessions: dict[int, Session] = {}
        self.rooms: dict[int, Room] = {}
        self.matches: dict[int, OngoingMatch] = {}
        self._last_room_id = 0
        # by user id, so that connecting again doesn't start afresh
        self._chatted: defaultdict[int, SlidingWindow] = defaultdict(SlidingWindow)
        self._logged_in: defaultdict[int, SlidingWindow] = defaultdict(SlidingWindow)

    def close(self) -> None:
        """Nothing happens by itself any more."""
        self._closed = True
        for ongoing in set(self.matches.values()):
            if ongoing.timer:
                ongoing.timer.cancel()

    # requests

    def reject_unreadable(self, session: Session, problem: str) -> None:
        if self._admit(session, ""):
            session.send(m.Rejected("", f"The server did not understand the request: {problem}."))

    async def handle(self, session: Session, request: m.Request) -> None:
        if not self._admit(session, type(request).__name__):
            return
        try:
            if isinstance(request, m.Register | m.Login | m.LoginRemembered):
                if session.user:
                    raise RequestRefused("You are already logged in.")
                if isinstance(request, m.Register):
                    await self._register(session, request)
                elif isinstance(request, m.LoginRemembered):
                    self._login_remembered(session, request)
                else:
                    await self._login(session, request)
            elif not session.user:
                raise RequestRefused("You are not logged in.")
            elif isinstance(request, m.Rejoin):
                self._rejoin(session)
            elif session.user.id in self.matches and not session.match:
                raise RequestRefused("You have a match in progress. Rejoin it first.")
            else:
                self._handle_logged_in(session, request)
        except (RequestRefused, InvalidRegistration, InvalidDeck, IllegalMove) as refusal:
            temporary = isinstance(refusal, RefusedForNow)
            session.send(m.Rejected(type(request).__name__, str(refusal), temporary))
        except CommandFailed:
            _log_failure(session.match)
            session.send(m.Rejected(type(request).__name__, UNDONE))

    def _admit(self, session: Session, request_name: str) -> bool:
        """Whether a request of this connection is to be handled. One that floods is closed."""
        # requests can still arrive on a connection that the server has given up on
        if not session.connected:
            return False
        now = self.loop.time()
        if not session.received.admit(now, self.rates.flood, 1):
            logger.warning("Closing a connection that floods: %s", session.user)
            session.send(m.Rejected(request_name, TOO_FAST, temporary=True))
            self.disconnected(session)
            session.close()
            return False
        if not session.admitted.admit(now, self.rates.requests, 1):
            session.send(m.Rejected(request_name, TOO_FAST, temporary=True))
            return False
        return True

    def _handle_logged_in(self, session: Session, request: m.Request) -> None:
        match request:
            case m.SendChat(text=text):
                self._chat(session, text)
            case m.CreateDeck(name=name):
                self._send_decks(session, created=deck_storage.create_deck(self.db, session.user.id, name))
            case m.SaveDeck(deck_id=deck_id, cards=cards):
                deck_storage.save_deck(self.db, session.user.id, deck_id, cards, self.cards)
                self._send_decks(session)
            case m.DeleteDeck(deck_id=deck_id):
                deck_storage.delete_deck(self.db, session.user.id, deck_id)
                self._send_decks(session)
            case m.CreateRoom():
                self._create_room(session)
            case m.JoinRoom(room_id=room_id):
                self._join_room(session, room_id)
            case m.LeaveRoom():
                self._waiting_room(session)
                self._leave_room(session)
                self._broadcast_lobby()
            case m.ChooseDeck(deck_id=deck_id):
                self._choose_deck(session, deck_id)
            case m.SetReady(ready=ready):
                self._set_ready(session, ready)
            case _:
                self._match_command(session, request)

    def disconnected(self, session: Session) -> None:
        """The connection is gone. Can be called more than once."""
        if not session.connected:
            return
        session.connected = False
        if not session.user:
            return

        del self.sessions[session.user.id]
        if session.match:
            self._player_left_match(session)
        elif session.room:
            self._leave_room(session)
        self._broadcast_lobby()

    # accounts

    async def _register(self, session: Session, request: m.Register) -> None:
        accounts.validate_registration(request.username, request.nickname, request.password, request.email)
        async with self._password_checks:
            password_hash = await asyncio.to_thread(accounts.hash_password, request.password)
        accounts.create_user(self.db, request.username, request.nickname, request.email, password_hash)
        session.send(m.Registered())

    async def _login(self, session: Session, request: m.Login) -> None:
        found = accounts.find_user(self.db, request.username)
        matches = False
        if found:
            async with self._password_checks:
                matches = await asyncio.to_thread(accounts.password_matches, request.password, found[1])
        if not matches:
            raise RequestRefused("The username or password is wrong.")
        if not session.connected:
            return
        user, _ = found
        if self._claim_account(session, user, request.take_over):
            self._welcome(session, accounts.remember_login(self.db, user.id) if request.remember else None)

    def _login_remembered(self, session: Session, request: m.LoginRemembered) -> None:
        user = accounts.find_remembered_user(self.db, request.token)
        if not user:
            raise RequestRefused("This login is no longer valid. Enter your password.")
        if self._claim_account(session, user, request.take_over):
            if not request.remember:
                accounts.forget_login(self.db, request.token)
            self._welcome(session, request.token if request.remember else None)

    def _claim_account(self, session: Session, user: User, take_over: bool) -> bool:
        """Returns whether the session now belongs to the user, which needs `take_over` if another one does."""
        other = self.sessions.get(user.id)
        if other and not take_over:
            session.send(m.AlreadyLoggedIn())
            return False
        # each login is told to everyone in the lobby and, during a match, to the opponent
        if not self._logged_in[user.id].admit(self.loop.time(), self.rates.logins, self.rates.login_seconds):
            raise RefusedForNow("This account has logged in too often. Wait a minute.")
        if other:
            other.send(m.SessionTakenOver())
            self.disconnected(other)
            other.close()

        session.user = user
        self.sessions[user.id] = session
        return True

    def _welcome(self, session: Session, remember_token: str | None) -> None:
        user = session.user
        session.send(
            m.LoggedIn(
                accounts.load_profile(self.db, user.id),
                deck_storage.load_decks(self.db, user.id),
                self._match_to_rejoin(user),
                remember_token,
            )
        )
        self._broadcast_lobby()

    def _match_to_rejoin(self, user: User) -> m.MatchToRejoin | None:
        ongoing = self.matches.get(user.id)
        if not ongoing:
            return None
        number = ongoing.number_of(user)
        opponent = ongoing.players[1 - number].user.nickname
        # only counting: whatever is due must not happen before the player has been welcomed
        ongoing.clock.advance(self.loop.time())
        return m.MatchToRejoin(opponent, _pause_seconds(ongoing, number))

    # lobby and chat

    def _broadcast_lobby(self) -> None:
        users = [m.OnlineUser(session.user.nickname, _status(session)) for session in self.sessions.values()]
        state = m.LobbyState(
            tuple(sorted(users, key=lambda user: user.nickname.lower())),
            tuple(
                m.RoomInfo(
                    room.id,
                    _nickname(room, 0),
                    _nickname(room, 1),
                    room.match is not None,
                )
                for room in self.rooms.values()
            ),
        )
        for session in self._sessions_in_lobby():
            session.send(state)

    def _sessions_in_lobby(self) -> list[Session]:
        return [session for session in self.sessions.values() if self._is_in_lobby(session)]

    def _is_in_lobby(self, session: Session) -> bool:
        return not session.room and not session.match and session.user.id not in self.matches

    def _chat(self, session: Session, text: str) -> None:
        text = " ".join(text.split())
        if not text:
            raise RequestRefused("The message can't be empty.")
        # a null character, for one, crashes the client that draws it
        if not text.isprintable():
            raise RequestRefused("The message contains characters that can't be shown.")
        if len(text) > MAX_CHAT_LENGTH:
            raise RequestRefused(f"The message can't be longer than {MAX_CHAT_LENGTH} characters.")
        count, seconds = self.rates.chat, self.rates.chat_seconds
        if not self._chatted[session.user.id].admit(self.loop.time(), count, seconds):
            raise RefusedForNow(f"You can send {count} messages every {seconds:g} seconds. Wait a moment.")
        line = m.ChatLine(session.user.nickname, text)

        room = session.match.room if session.match else session.room
        if not room:
            for other in self._sessions_in_lobby():
                other.send(m.LobbyChat(line))
            return

        room.chat.append(line)
        members = session.match.players if session.match else room.seats()
        for member in members:
            if member.session:
                member.session.send(m.RoomChat(line))

    def _send_decks(self, session: Session, created: int | None = None) -> None:
        session.send(m.DecksChanged(deck_storage.load_decks(self.db, session.user.id), created))

    # rooms

    def _create_room(self, session: Session) -> None:
        self._check_can_enter_room(session)
        self._last_room_id += 1
        session.room = Room(self._last_room_id, Seat(session))
        self.rooms[session.room.id] = session.room
        self._send_room(session.room)
        self._broadcast_lobby()

    def _join_room(self, session: Session, room_id: int) -> None:
        self._check_can_enter_room(session)
        room = self.rooms.get(room_id)
        if not room:
            raise RequestRefused("This room does not exist any more.")
        if room.guest or room.match:
            raise RequestRefused("This room is full.")

        room.guest = Seat(session)
        session.room = room
        self._send_room(room)
        self._broadcast_lobby()

    def _check_can_enter_room(self, session: Session) -> None:
        if session.room or session.match:
            raise RequestRefused("You can't create or join a room while you are already in one.")
        if not deck_storage.has_playable_deck(self.db, session.user.id):
            raise RequestRefused("You need a complete deck before you can create or join a room.")

    def _leave_room(self, session: Session) -> None:
        room = session.room
        session.room = None
        session.send(m.RoomLeft(closed=False))

        if session is room.owner.session:
            del self.rooms[room.id]
            if room.guest:
                room.guest.session.room = None
                room.guest.session.send(m.RoomLeft(closed=True))
        else:
            room.guest = None
            room.owner.ready = False
            # the next guest must not read this conversation
            room.chat.clear()
            self._send_room(room)

    def _waiting_room(self, session: Session) -> tuple[Room, Seat]:
        """The room of a player whose match has not started."""
        if not session.room:
            raise RequestRefused("You are not in a room.")
        room = session.room
        return room, room.owner if session is room.owner.session else room.guest

    def _choose_deck(self, session: Session, deck_id: int) -> None:
        room, seat = self._waiting_room(session)
        seat.deck = deck_storage.load_playable_deck(self.db, session.user.id, deck_id)
        seat.deck_id = deck_id
        seat.ready = False
        self._send_room(room)

    def _set_ready(self, session: Session, ready: bool) -> None:
        room, seat = self._waiting_room(session)
        if ready and not room.guest:
            raise RequestRefused("Wait for another player to join.")
        if ready and not seat.deck:
            raise RequestRefused("Choose a deck first.")

        seat.ready = ready
        self._send_room(room)
        if all(seat.ready for seat in room.seats()):
            self._start_match(room)

    def _send_room(self, room: Room) -> None:
        for seat in room.seats():
            seat.session.send(
                m.RoomState(
                    room.id,
                    _nickname(room, 0),
                    _nickname(room, 1),
                    room.owner.ready,
                    room.guest is not None and room.guest.ready,
                    seat.deck_id,
                )
            )

    # matches

    def _start_match(self, room: Room) -> None:
        seats = room.owner, room.guest
        seed = self.rng.getrandbits(SEED_BITS)
        if self.position:
            recorded = RecordedMatch.from_position(self.position, self.cards, seed)
        else:
            decks, first_player = (self.scenario, 0) if self.scenario else ([seat.deck for seat in seats], None)
            recorded = RecordedMatch(decks, self.cards, seed, first_player)
        match = recorded.match
        ongoing = OngoingMatch(
            room,
            recorded,
            tuple(Player(seat.session.user, seat.session) for seat in seats),
            MatchClock(self.limits, self.loop.time(), match.active_player, held=pacing.deal_seconds()),
            self.rng.choice(m.ARENAS),
        )
        room.match = ongoing
        for player in ongoing.players:
            self.matches[player.user.id] = ongoing
            player.session.room = None
            player.session.match = ongoing
        for number in (0, 1):
            self._send_match_state(ongoing, number)
        self._send_clock(ongoing)
        self._schedule(ongoing)
        self._broadcast_lobby()

    def _send_match_state(self, ongoing: OngoingMatch, number: int) -> None:
        opponent = ongoing.players[1 - number]
        # cards stay with their owner, so these are those of the deck wherever they are by now
        deck = {instance.card.id for zone in ongoing.match.zones[number].values() for instance in zone}
        ongoing.players[number].session.send(
            m.MatchState(
                opponent.user.nickname,
                view_for(ongoing.match, number),
                tuple(ongoing.room.chat),
                None if opponent.session else _pause_seconds(ongoing, 1 - number),
                ongoing.arena,
                tuple(sorted(deck)),
            )
        )

    def _match_command(self, session: Session, request: m.Request) -> None:
        ongoing = session.match
        if not ongoing:
            raise RequestRefused("You are not in a match.")
        number = ongoing.number_of(session.user)
        timed_out = self._catch_up(ongoing)
        if ongoing.ended:
            raise RequestRefused("The match is over.")
        if not isinstance(request, m.Surrender):
            if ongoing.clock.is_paused:
                raise RequestRefused("The match is paused until your opponent comes back.")
            if number in timed_out:
                raise RequestRefused("Your time ran out.")

        run, match = ongoing.recorded.run, ongoing.match
        match request:
            case m.PlayMana(uid=uid):
                events = run("play_mana", number, uid)
            case m.NextPhase():
                events = run("next_phase", number)
            case m.EndTurn():
                events = run("end_turn", number)
            case m.PlayCard(uid=uid, mana=mana, advance=advance):
                events = run("play_card", number, uid, mana, advance)
            case m.AttackCreature(attacker=attacker, target=target, advance=advance):
                events = run("attack_creature", number, attacker, target, advance)
            case m.AttackSafeguards(attacker=attacker, safeguards=safeguards, advance=advance):
                events = run("attack_safeguards", number, attacker, safeguards, advance)
            case m.AttackPlayer(attacker=attacker, advance=advance):
                events = run("attack_player", number, attacker, advance)
            case m.Answer(chosen=chosen, decision=decision):
                if match.decision and match.decision.player == number and match.decision.number != decision:
                    raise RequestRefused("That choice is over.")
                events = run("answer", number, chosen)
            case m.Surrender():
                events = run("surrender", number)
            case _:
                raise TypeError(f"no handler for {request!r}")
        self._match_changed(ongoing, events)
        if not ongoing.ended:
            # the turn can have run out while the other player had to decide
            self._catch_up(ongoing)
            self._schedule(ongoing)

    def _match_changed(self, ongoing: OngoingMatch, events: list[Event]) -> None:
        for number, player in enumerate(ongoing.players):
            if player.session:
                visible = tuple(event.seen_by(number) for event in events)
                player.session.send(m.MatchUpdate(visible, view_for(ongoing.match, number)))
        if ongoing.match.result:
            self._end_match(ongoing)
            return

        for event in events:
            if isinstance(event, TurnStarted):
                ongoing.clock.start_turn(event.player)
            elif isinstance(event, DecisionNeeded):
                ongoing.clock.ask(event.decision.player)
        if not ongoing.match.decision:
            ongoing.clock.ask(None)
        ongoing.clock.hold(pacing.animation_seconds(events, self.cards))
        self._send_clock(ongoing)

    def _end_match(self, ongoing: OngoingMatch) -> None:
        """Without a result, the match was abandoned by both players or could not go on after an error."""
        result = ongoing.match.result
        if result and result.winner is not None and not self.position:
            winner, loser = ongoing.players[result.winner], ongoing.players[1 - result.winner]
            accounts.record_result(self.db, winner.user.id, loser.user.id)

        ongoing.ended = True
        if ongoing.timer:
            ongoing.timer.cancel()
        del self.rooms[ongoing.room.id]
        for number, player in enumerate(ongoing.players):
            del self.matches[player.user.id]
            # also reaches a player who logged in again but has not rejoined
            session = self.sessions.get(player.user.id)
            if session:
                session.match = None
                session.send(m.MatchEnded(_outcome(ongoing.match, number), result.reason if result else None))
                session.send(m.ProfileChanged(accounts.load_profile(self.db, player.user.id)))
        self._broadcast_lobby()

    # time

    def _catch_up(self, ongoing: OngoingMatch) -> set[int]:
        """Does everything that was due by now. Returns whose time ran out."""
        clock = ongoing.clock
        clock.advance(self.loop.time())
        if clock.everyone_is_gone:
            self._end_match(ongoing)
            return set()
        if ongoing.paused and not clock.is_paused:
            ongoing.paused = False
            for number, player in enumerate(ongoing.players):
                if player.session and not ongoing.players[1 - number].session:
                    player.session.send(m.OpponentDisconnected(0))
            self._send_clock(ongoing)

        timed_out = set()
        while not ongoing.ended and clock.is_out_of_time:
            timed_out.add(clock.acting)
            try:
                events = ongoing.recorded.run("time_out", clock.acting)
            except CommandFailed:
                _log_failure(ongoing)
                # trying again would fail the same way, and without it the match can't go on
                self._end_match(ongoing)
                break
            self._match_changed(ongoing, events)
        return timed_out

    def _time_has_come(self, ongoing: OngoingMatch) -> None:
        ongoing.timer = None
        self._catch_up(ongoing)
        self._schedule(ongoing)

    def _schedule(self, ongoing: OngoingMatch) -> None:
        if ongoing.timer:
            ongoing.timer.cancel()
            ongoing.timer = None
        if not ongoing.ended and not self._closed:
            ongoing.timer = self.loop.call_at(ongoing.clock.next_change, self._time_has_come, ongoing)

    def _send_clock(self, ongoing: OngoingMatch) -> None:
        clock = ongoing.clock
        changed = m.ClockChanged(
            clock.acting, math.ceil(clock.time_left * 1000), math.ceil(clock.starts_in * 1000), not clock.is_paused
        )
        for player in ongoing.players:
            if player.session:
                player.session.send(changed)

    # disconnecting from a match and coming back

    def _player_left_match(self, session: Session) -> None:
        ongoing = session.match
        self._catch_up(ongoing)
        if ongoing.ended:
            return

        number = ongoing.number_of(session.user)
        ongoing.players[number].session = None
        ongoing.clock.set_present(number, False)
        ongoing.paused = ongoing.clock.is_paused
        opponent = ongoing.players[1 - number]
        if opponent.session:
            opponent.session.send(m.OpponentDisconnected(_pause_seconds(ongoing, number)))
        self._send_clock(ongoing)
        self._catch_up(ongoing)
        self._schedule(ongoing)

    def _rejoin(self, session: Session) -> None:
        ongoing = self.matches.get(session.user.id)
        if not ongoing or session.match:
            raise RequestRefused("There is no match to rejoin.")
        self._catch_up(ongoing)
        if ongoing.ended:
            raise RequestRefused("There is no match to rejoin.")

        number = ongoing.number_of(session.user)
        ongoing.players[number].session = session
        session.match = ongoing
        ongoing.clock.set_present(number, True)
        ongoing.paused = ongoing.clock.is_paused
        self._send_match_state(ongoing, number)
        opponent = ongoing.players[1 - number]
        if opponent.session:
            opponent.session.send(m.OpponentReconnected())
        self._send_clock(ongoing)
        self._schedule(ongoing)
        self._broadcast_lobby()


def _pause_seconds(ongoing: OngoingMatch, number: int) -> int:
    left = ongoing.clock.pause_left(number)
    # rounded first, so that 60 that became 60.0000001 isn't shown as 61
    return math.ceil(round(left, 3))


def _status(session: Session) -> m.UserStatus:
    if session.match:
        return m.UserStatus.MATCH
    return m.UserStatus.ROOM if session.room else m.UserStatus.LOBBY


def _nickname(room: Room, number: int) -> str | None:
    if room.match:
        return room.match.players[number].user.nickname
    seats = room.seats()
    return seats[number].session.user.nickname if number < len(seats) else None


def _outcome(match: Match, number: int) -> m.Outcome:
    if not match.result:
        return m.Outcome.ABANDONED
    if match.result.reason is EndReason.DRAW:
        return m.Outcome.DRAW
    return m.Outcome.VICTORY if match.result.winner == number else m.Outcome.DEFEAT


def _log_failure(ongoing: OngoingMatch | None) -> None:
    """With what it takes to play the match again up to the failure."""
    recorded = ongoing.recorded if ongoing else None
    logger.exception(
        "A match command failed and was undone. Seed %s, decks %s, first player %s, commands %s",
        recorded and recorded.seed, recorded and recorded.decks, recorded and recorded.first_player,
        recorded and recorded.commands,
    )
