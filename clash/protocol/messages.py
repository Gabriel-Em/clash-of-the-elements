"""Every message. Requests go from the client to the server, updates from the server to the client."""

from dataclasses import dataclass
from enum import StrEnum

from clash.rules import (
    AttackDeclared,
    BattleFought,
    Blocked,
    BlockingPrevented,
    CardDeparted,
    CardMoved,
    CardsEngaged,
    CardsReadied,
    DecisionNeeded,
    EffectTargeted,
    EndReason,
    EngagedByEffect,
    GameOver,
    LookedAt,
    ManaOnDestroyGranted,
    MatchView,
    PhaseChanged,
    PowerChanged,
    ReadiedByEffect,
    Revealed,
    Shuffled,
    StatesChanged,
    TurnEffectsEnded,
    TurnStarted,
)

MatchEvent = (
    AttackDeclared
    | BattleFought
    | Blocked
    | BlockingPrevented
    | CardDeparted
    | CardMoved
    | CardsEngaged
    | CardsReadied
    | DecisionNeeded
    | EffectTargeted
    | EngagedByEffect
    | GameOver
    | LookedAt
    | ManaOnDestroyGranted
    | PhaseChanged
    | PowerChanged
    | ReadiedByEffect
    | Revealed
    | Shuffled
    | StatesChanged
    | TurnEffectsEnded
    | TurnStarted
)

# the backgrounds that a match can be played in, named as the client's assets are
ARENAS = ("match_arena_1", "match_arena_2")

# the longest chat message that the server takes, and the lines of chat that are kept
MAX_CHAT_LENGTH = 150
CHAT_HISTORY = 100

# parts of updates


class UserStatus(StrEnum):
    LOBBY = "lobby"
    ROOM = "room"
    MATCH = "match"


@dataclass(frozen=True)
class OnlineUser:
    nickname: str
    status: UserStatus


@dataclass(frozen=True)
class RoomInfo:
    id: int
    owner: str
    guest: str | None
    in_progress: bool


@dataclass(frozen=True)
class Profile:
    username: str
    nickname: str
    email: str
    games_won: int
    games_lost: int


@dataclass(frozen=True)
class DeckInfo:
    id: int
    name: str
    # card id -> copies
    cards: dict[int, int]


@dataclass(frozen=True)
class ChatLine:
    sender: str
    text: str


@dataclass(frozen=True)
class MatchToRejoin:
    opponent: str
    # of the pause; at 0 the match goes on without the player
    seconds_left: int


class Outcome(StrEnum):
    VICTORY = "victory"
    DEFEAT = "defeat"
    DRAW = "draw"
    # both players left, or the server had an error; nothing is recorded
    ABANDONED = "abandoned"


# requests


@dataclass(frozen=True)
class Register:
    username: str
    nickname: str
    password: str
    email: str


@dataclass(frozen=True)
class Login:
    username: str
    password: str
    # log out whoever is using the account
    take_over: bool = False
    # ask for a token that replaces the password next time
    remember: bool = False


@dataclass(frozen=True)
class LoginRemembered:
    token: str
    take_over: bool = False
    # if not, the token is no longer valid after this login
    remember: bool = True


@dataclass(frozen=True)
class Rejoin:
    """Go back to the match that was in progress when logging in."""


@dataclass(frozen=True)
class SendChat:
    """To the lobby, or to the other player while in a room or a match."""

    text: str


@dataclass(frozen=True)
class CreateDeck:
    name: str


@dataclass(frozen=True)
class SaveDeck:
    deck_id: int
    cards: dict[int, int]


@dataclass(frozen=True)
class DeleteDeck:
    deck_id: int


@dataclass(frozen=True)
class CreateRoom:
    pass


@dataclass(frozen=True)
class JoinRoom:
    room_id: int


@dataclass(frozen=True)
class LeaveRoom:
    """The room closes if its owner leaves."""


@dataclass(frozen=True)
class ChooseDeck:
    deck_id: int


@dataclass(frozen=True)
class SetReady:
    ready: bool


@dataclass(frozen=True)
class PlayMana:
    uid: int


@dataclass(frozen=True)
class NextPhase:
    pass


@dataclass(frozen=True)
class EndTurn:
    pass


@dataclass(frozen=True)
class PlayCard:
    uid: int
    mana: tuple[int, ...]
    # also from the mana phase, which is then skipped
    advance: bool = False


@dataclass(frozen=True)
class AttackCreature:
    attacker: int
    target: int
    # also from the phases before the attack phase, which are then skipped
    advance: bool = False


@dataclass(frozen=True)
class AttackSafeguards:
    attacker: int
    safeguards: tuple[int, ...]
    advance: bool = False


@dataclass(frozen=True)
class AttackPlayer:
    attacker: int
    advance: bool = False


@dataclass(frozen=True)
class Answer:
    """Answers the pending decision of the match."""

    chosen: tuple[int, ...]
    # the number of the decision
    decision: int


@dataclass(frozen=True)
class Surrender:
    pass


# updates


@dataclass(frozen=True)
class Rejected:
    """A request was refused. Nothing changed."""

    # class name of the request, or "" if it could not be read
    request: str
    reason: str
    # the same request can succeed later, so nothing that it was made with is to be given up
    temporary: bool = False


@dataclass(frozen=True)
class Registered:
    pass


@dataclass(frozen=True)
class AlreadyLoggedIn:
    """The password was right, but the account is in use. Log in with take_over to continue."""


@dataclass(frozen=True)
class LoggedIn:
    profile: Profile
    decks: tuple[DeckInfo, ...]
    # if set, the only thing the player can do is to rejoin
    match: MatchToRejoin | None
    # for LoginRemembered; None if the login is not remembered
    remember_token: str | None = None


@dataclass(frozen=True)
class SessionTakenOver:
    """The account was logged in somewhere else. The server closes this connection."""


@dataclass(frozen=True)
class ProfileChanged:
    profile: Profile


@dataclass(frozen=True)
class DecksChanged:
    decks: tuple[DeckInfo, ...]
    # the deck that was created, if any
    created: int | None = None


@dataclass(frozen=True)
class LobbyState:
    """Sent to everyone in the lobby whenever it changes."""

    users: tuple[OnlineUser, ...]
    rooms: tuple[RoomInfo, ...]


@dataclass(frozen=True)
class LobbyChat:
    line: ChatLine


@dataclass(frozen=True)
class RoomState:
    """Sent to both players of a room whenever it changes."""

    id: int
    owner: str
    guest: str | None
    owner_ready: bool
    guest_ready: bool
    # the deck this player has chosen
    deck_id: int | None


@dataclass(frozen=True)
class RoomChat:
    """Also used during the match."""

    line: ChatLine


@dataclass(frozen=True)
class RoomLeft:
    """The player is back in the lobby."""

    # whether the owner closed the room
    closed: bool


@dataclass(frozen=True)
class MatchState:
    """The whole match, when it starts and when rejoining."""

    opponent: str
    view: MatchView
    chat: tuple[ChatLine, ...]
    # set while the opponent is disconnected: what is left of their pause
    opponent_seconds_left: int | None
    # one of ARENAS, the same for both players
    arena: str
    # the ids of the cards that the player's own deck holds, for making their images in advance
    deck: tuple[int, ...] = ()


@dataclass(frozen=True)
class MatchUpdate:
    """What just happened, and the match after it."""

    events: tuple[MatchEvent, ...]
    view: MatchView


@dataclass(frozen=True)
class OpponentDisconnected:
    """Sent again when the pause is over.

    While seconds are left, the match is paused: only chat and surrender are possible. At 0 it goes on.
    """

    seconds_left: int


@dataclass(frozen=True)
class OpponentReconnected:
    pass


@dataclass(frozen=True)
class ClockChanged:
    """Follows whatever changes whose time runs, or how."""

    # whose time it is
    player: int
    milliseconds: int
    # when that time begins to run, which is after the animations
    starts_in: int
    # not during a pause
    running: bool


@dataclass(frozen=True)
class MatchEnded:
    """The player is back in the lobby."""

    outcome: Outcome
    # None if the match was abandoned
    reason: EndReason | None


Request = (
    Register
    | Login
    | LoginRemembered
    | Rejoin
    | SendChat
    | CreateDeck
    | SaveDeck
    | DeleteDeck
    | CreateRoom
    | JoinRoom
    | LeaveRoom
    | ChooseDeck
    | SetReady
    | PlayMana
    | NextPhase
    | EndTurn
    | PlayCard
    | AttackCreature
    | AttackSafeguards
    | AttackPlayer
    | Answer
    | Surrender
)

Update = (
    Rejected
    | Registered
    | AlreadyLoggedIn
    | LoggedIn
    | SessionTakenOver
    | ProfileChanged
    | DecksChanged
    | LobbyState
    | LobbyChat
    | RoomState
    | RoomChat
    | RoomLeft
    | MatchState
    | MatchUpdate
    | OpponentDisconnected
    | OpponentReconnected
    | ClockChanged
    | MatchEnded
)
