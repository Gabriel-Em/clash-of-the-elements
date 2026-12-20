"""A server on a free port, and a client without a window, for testing over a real connection."""

import asyncio
import contextlib
import functools
import random

from table import ANY_DECK, CARDS
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from clash.protocol import PROTOCOL_VERSION, VERSION_HEADER, decode_update, encode
from clash.protocol import messages as m
from clash.server import accounts, deck_storage
from clash.server.app import run_server
from clash.server.clock import TimeLimits
from clash.server.database import open_database
from clash.server.rate_limit import RateLimits

PATIENCE = 10

# hashing is slow on purpose, so all the test users share one hash
password_hash = functools.cache(lambda: accounts.hash_password("password"))


def run_async(test):
    @functools.wraps(test)
    def run(*args, **kwargs):
        asyncio.run(test(*args, **kwargs))

    return run


class Client:
    def __init__(self, connection):
        self.connection = connection
        self.passed_over = []

    async def send(self, request):
        await self.connection.send(encode(request))

    async def receive(self):
        return decode_update(await asyncio.wait_for(self.connection.recv(), PATIENCE))

    async def expect(self, kind, where=lambda update: True):
        """The next update of this kind. Other updates before it are kept in `passed_over`."""
        self.passed_over = []
        while True:
            update = await self.receive()
            if isinstance(update, kind) and where(update):
                return update
            self.passed_over.append(update)

    async def ask(self, request, kind):
        """Sends a request that must be accepted."""
        await self.send(request)
        update = await self.expect(kind | m.Rejected)
        assert isinstance(update, kind), update
        return update

    async def refused(self, request):
        """Sends a request that must be refused, and returns the reason."""
        await self.send(request)
        update = await self.expect(m.Rejected)
        assert update.request == type(request).__name__
        return update.reason

    async def login(self, username, take_over=False):
        return await self.ask(m.Login(username, "password", take_over), m.LoggedIn)

    async def wait_until_closed(self):
        with contextlib.suppress(ConnectionClosed):
            while True:
                await self.receive()


class RunningServer:
    def __init__(self, port, database):
        self.port = port
        self.database = database

    @contextlib.asynccontextmanager
    async def client(self, username=None):
        """Without a username, the client is not logged in."""
        headers = {VERSION_HEADER: str(PROTOCOL_VERSION)}
        async with connect(f"ws://127.0.0.1:{self.port}", additional_headers=headers) as connection:
            client = Client(connection)
            if username:
                client.login_reply = await client.login(username)
            yield client

    def results(self):
        with contextlib.closing(open_database(self.database, CARDS)) as db:
            return {row["nickname"]: (row["games_won"], row["games_lost"]) for row in db.execute("SELECT * FROM users")}


@contextlib.asynccontextmanager
async def server_with_users(
    tmp_path, *nicknames, seed=1, limits=TimeLimits(), position=None, rates=RateLimits.unlimited()
):
    """Every user has the password "password", and one playable deck with the same number as the user."""
    database = tmp_path / "test.sqlite3"
    with contextlib.closing(open_database(database, CARDS)) as db:
        for nickname in nicknames:
            user = accounts.create_user(db, nickname, nickname, f"{nickname}@example.com", password_hash())
            deck_id = deck_storage.create_deck(db, user.id, "Deck")
            deck_storage.save_deck(db, user.id, deck_id, ANY_DECK, CARDS)

    async with run_server(
        "127.0.0.1", 0, database, random.Random(seed), limits, position=position, rates=rates
    ) as server:
        yield RunningServer(server.sockets[0].getsockname()[1], database)


async def start_match(owner, guest):
    """Takes two logged in clients through a room into a match. Returns the first state each of them got."""
    for client in (owner, guest):
        client.deck_id = client.login_reply.decks[0].id
    room = await owner.ask(m.CreateRoom(), m.RoomState)
    await guest.ask(m.JoinRoom(room.id), m.RoomState)
    for client in (owner, guest):
        await client.ask(m.ChooseDeck(client.deck_id), m.RoomState)
        await client.send(m.SetReady(True))
    return [await client.expect(m.MatchState) for client in (owner, guest)]


def choose_command(view, rng):
    """A legal command for the player this view belongs to, or None if it is the other player's move."""
    if view.decision:
        if view.decision.player != view.player:
            return None
        amount = rng.randint(view.decision.minimum, view.decision.maximum)
        return m.Answer(tuple(rng.sample(view.decision.options, amount)), view.decision.number)

    actions = view.actions
    if actions.play_as_mana:
        return m.PlayMana(rng.choice(actions.play_as_mana))
    if actions.play:
        uid = rng.choice(actions.play)
        card = CARDS[next(card.card for card in view.own.hand if card.uid == uid)]
        elements = {mana.uid: CARDS[mana.card].element for mana in view.own.mana}
        ready = sorted(actions.ready_mana, key=lambda mana: elements[mana] != card.element)
        return m.PlayCard(uid, tuple(ready[: card.cost]))
    if actions.attacks:
        attack = actions.attacks[0]
        if attack.player:
            return m.AttackPlayer(attack.attacker)
        if attack.safeguards:
            safeguards = [card.uid for card in view.opponent.safeguards]
            return m.AttackSafeguards(attack.attacker, tuple(safeguards[: attack.safeguards]))
        return m.AttackCreature(attack.attacker, attack.creatures[0])
    if actions.next_phase:
        return m.NextPhase()
    return m.EndTurn() if actions.end_turn else None


async def play(clients, views, rng, until=lambda views: False):
    """Plays until the match ends or the condition holds. Returns the latest views."""
    views = list(views)
    while not views[0].result and not until(views):
        commands = [choose_command(view, rng) for view in views]
        assert sum(command is not None for command in commands) == 1
        mover = 0 if commands[0] else 1
        await clients[mover].send(commands[mover])
        views = [(await client.expect(m.MatchUpdate)).view for client in clients]
        assert not any(isinstance(update, m.Rejected) for client in clients for update in client.passed_over)
    return views
