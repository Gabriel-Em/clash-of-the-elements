"""Shows every card of the card list at every size, and boards in every state, for judging how the game looks.

The arrow keys turn the pages and Escape quits. With --save, every page becomes an image instead, in three window sizes.
"""

import argparse
import re
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

import pygame

from clash.cards import Card, CardType, Element, load_cards
from clash.client import layout, look, style
from clash.client.app import App
from clash.client.card_faces import Face
from clash.client.display import Display, initialize
from clash.client.hidden_notices import HiddenNotices
from clash.client.painter import Painter
from clash.client.preferences import Preferences
from clash.client.screens.match import MatchScreen
from clash.client.style import Typeface
from clash.protocol import messages as m
from clash.rules import Actions, AttackTarget, CardView, Decision, DecisionKind, MatchView, Phase, SideView

CARD_LIST = Path(__file__).parent.parent / "docs" / "cards.md"
SIZES = ((1280, 720), (1920, 1080), (2560, 1440))
ROW = re.compile(r"^\| `(\w+)` \| ([^|]+) \| (\w+) \| ([^|]+) \| (\d+) / ([^|]+) \| (.+) \|$", re.MULTILINE)

type Page = tuple[str, Callable[[], None]]


def listed_cards() -> list[Card]:
    cards = []
    rows = ROW.findall(CARD_LIST.read_text(encoding="utf-8"))
    for number, (slug, name, element, kind, cost, power, text) in enumerate(rows, start=1):
        race = re.fullmatch(r"Creature \((.+)\)", kind.strip())
        cards.append(
            Card(
                id=number,
                slug=slug,
                name=name.strip(),
                type=CardType.CREATURE if race else CardType.SPELL,
                element=Element(element),
                cost=int(cost),
                power=int(power) if race else None,
                race=race[1] if race else None,
                text=text,
            )
        )
    return cards


# boards


class Cards:
    """Makes the views of cards by name."""

    def __init__(self):
        self._by_name = {card.name: card.id for card in load_cards().values()}
        self._uid = 0

    def views(self, names: Iterable[str], hidden: bool = False, numbered: bool = False) -> tuple[CardView, ...]:
        """A "~" before a name means engaged, a "*" summoned this turn."""
        views = []
        for index, name in enumerate(names, start=1):
            self._uid += 1
            card = None if hidden else self._by_name[name.lstrip("~*")]
            number = index if numbered else None
            views.append(CardView(self._uid, card, name.startswith("~"), name.startswith("*"), False, number))
        return tuple(views)

    def side(
        self,
        hand: Iterable[str] | int,
        mana: Iterable[str] = (),
        battle: Iterable[str] = (),
        safeguards: int = 5,
        graveyard: Iterable[str] = (),
        deck: int = 24,
    ) -> SideView:
        """The hand is a number for the opponent."""
        shown = () if isinstance(hand, int) else self.views(hand)
        return SideView(
            deck_count=deck,
            hand_count=hand if isinstance(hand, int) else len(shown),
            hand=shown,
            mana=self.views(mana),
            battle=self.views(battle),
            safeguards=self.views(["?"] * safeguards, hidden=True, numbered=True),
            graveyard=self.views(graveyard),
        )


def board_states() -> list[tuple[str, MatchView]]:
    cards = Cards()
    own = cards.side(
        ["Jollish", "Tsunami", "Terrane", "Murriephan, The Puny", "Eliondrox", "Ejzif"],
        mana=["June", "~Zrul", "Flux", "Terrane", "~Ejzif", "Zrul"],
        battle=["Qroax", "Orkallion", "*Rockoz", "~Zrul"],
        graveyard=["Black Plague"],
    )
    opponent = cards.side(
        5,
        mana=["June", "Zrul", "~Baraq"],
        battle=["Araneidae", "Hulor", "~Gulgurd"],
        graveyard=["Volta", "Ejzif"],
        deck=22,
    )
    middle = MatchView(0, 7, 0, Phase.ATTACK, own, opponent, None, Actions(end_turn=True), None)

    playable = tuple(card.uid for card in own.hand[:3])
    summon = replace(middle, phase=Phase.SUMMON, actions=Actions(play=playable, next_phase=True))

    attacker, blocker = own.battle[0].uid, opponent.battle[1].uid
    waiting = Decision(
        1,
        DecisionKind.BLOCK,
        (blocker,),
        0,
        1,
        attacker,
        attack_target=AttackTarget.SAFEGUARDS,
        attacked=(opponent.safeguards[2].uid,),
    )

    threat, defender = opponent.battle[0].uid, own.battle[2].uid
    blocking = Decision(
        0,
        DecisionKind.BLOCK,
        (defender,),
        0,
        1,
        threat,
        attack_target=AttackTarget.SAFEGUARDS,
        attacked=(own.safeguards[2].uid,),
    )

    broken = own.safeguards[0]
    revealed = Decision(
        0,
        DecisionKind.REVEAL_SAFEGUARD,
        (broken.uid,),
        0,
        1,
        broken.uid,
        revealed_card=load_cards()[6].id,
    )

    battle = ["~Zrul", "Baraq", "June", "~Flux"] * 3
    mana = ["~June", "Zrul", "Flux", "Terrane", "~Ejzif"] * 5
    crowded = MatchView(
        0,
        31,
        0,
        Phase.SUMMON,
        cards.side(["Flux", "June", "Zrul", "Baraq"] * 5, mana, battle, 9, ["Volta"] * 40, 9),
        cards.side(20, mana, battle, 9, ["Volta"] * 40, 9),
        None,
        Actions(next_phase=True),
        None,
    )

    empty = MatchView(
        0,
        2,
        1,
        Phase.MANA,
        cards.side(["Jollish", "Flux", "Hulor", "Zrul", "June"], deck=30),
        cards.side(6, deck=29),
        None,
        Actions(),
        None,
    )
    return [
        ("The opponent's first turn", empty),
        ("Summon phase", summon),
        ("Attack phase", middle),
        ("The opponent decides about blocking", replace(middle, decision=waiting, actions=Actions())),
        ("Blocking", replace(middle, active_player=1, decision=blocking, actions=Actions())),
        ("A broken safeguard", replace(middle, active_player=1, decision=revealed, actions=Actions())),
        ("The fullest board", crowded),
    ]


# pages


class Offline:
    """Takes the place of the connection and of the remembered logins."""

    def poll(self) -> list:
        return []

    def send(self, request: m.Request) -> None:
        pass

    def close(self) -> None:
        pass

    def load(self) -> None:
        return None


def card_pages(painter: Painter) -> list[Page]:
    cards = listed_cards()

    def grid(shown: list[Card], face: Face, width: int, columns: int) -> Callable[[], None]:
        def draw() -> None:
            painter.begin()
            painter.background(m.ARENAS[0])
            gap = (1920 - columns * width) / (columns + 1)
            for index, card in enumerate(shown):
                size = layout.card_size(width)
                x = gap + width / 2 + index % columns * (width + gap)
                y = 70 + size[1] / 2 + index // columns * (size[1] + 12)
                painter.card(card, face, (x, y), size)

        return draw

    def small() -> None:
        painter.begin()
        painter.background(m.ARENAS[0])
        for index, card in enumerate(cards):
            x, y = 50 + index % 20 * 96, 120 + index // 20 * 124
            painter.card(card, Face.MANA, (x, y), layout.card_size(layout.MANA_WIDTH))
            if index < 40:
                at = 50 + index * 46.5, 800
                painter.card(card, Face.MANA, at, layout.card_size(layout.MANA_SMALL_WIDTH))
        for number in range(1, 13):
            size = layout.card_size(layout.BACK_ROW_WIDTH)
            painter.safeguard(number, (100 + (number - 1) * 130, 960), size)
        painter.card(None, Face.COMPACT, (1700, 960), layout.card_size(layout.BACK_ROW_WIDTH))

    pages: list[Page] = []
    for element in Element:
        group = [card for card in cards if card.element is element]
        for start in (0, 10):
            title = f"{element}, as in the inspector, {1 + start // 10} of 2"
            pages.append((title, grid(group[start : start + 10], Face.FULL, 320, 5)))
        pages.append((f"{element}, as in the battle zone", grid(group, Face.COMPACT, layout.BATTLE_WIDTH, 10)))
        pages.append((f"{element}, as in the hand", grid(group, Face.FULL, layout.HAND_WIDTH, 8)))
    pages.append(("Mana, safeguards and backs", small))
    return pages


def board_pages(app: App) -> list[Page]:
    def board(view: MatchView) -> Callable[[], None]:
        shown: list[MatchScreen] = []

        def draw() -> None:
            if not shown or app.screen is not shown[0]:
                app.show(MatchScreen, m.MatchState("PlayerTwo", view, (), None, m.ARENAS[0]))
                shown[:] = [app.screen]
                acting = view.decision.player if view.decision else view.active_player
                app.screen.handle_update(m.ClockChanged(acting, 18_000 if view.decision else 63_000, 0, True))
                app.screen.update(30)
            app.draw()

        return draw

    return [(title, board(view)) for title, view in board_states()]


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tools.gallery", description=__doc__.splitlines()[0])
    parser.add_argument("--save", type=Path, metavar="FOLDER", help="saves every page in three sizes, without a window")
    arguments = parser.parse_args()

    initialize()
    if arguments.save:
        arguments.save.mkdir(parents=True, exist_ok=True)
    for size in SIZES if arguments.save else (None,):
        display = Display("Gallery", look.LOGICAL_SIZE, size, hidden=bool(arguments.save), vsync=not arguments.save)
        offline = Offline()
        preferences = Preferences(None)
        # each board stays in its phase
        preferences.set_auto_advance(False)
        app = App(display, lambda: offline, offline, HiddenNotices(None), preferences)  # noqa: B023 (called at once)
        app.profile = m.Profile("player_one", "PlayerOne", "", 0, 0)
        pages = board_pages(app) + card_pages(app.painter)
        if arguments.save:
            save(display, app, pages, arguments.save, size)
        else:
            browse(display, app, pages)
        display.close()
    pygame.quit()


def save(display: Display, app: App, pages: list[Page], folder: Path, size: tuple[int, int]) -> None:
    for number, (_, draw) in enumerate(pages, start=1):
        pygame.event.clear()
        draw()
        pygame.image.save(display.picture(), folder / f"{size[1]}p_{number:02}.png")
        display.present()
    print(f"{len(pages)} pages at {size[0]}x{size[1]}")


def browse(display: Display, app: App, pages: list[Page]) -> None:
    clock = pygame.time.Clock()
    number = 0
    while app.running:
        title, draw = pages[number]
        seconds = clock.tick(60) / 1000
        on_board = number < len(board_states())
        for event in pygame.event.get():
            if event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE):
                return
            if event.type == pygame.KEYDOWN and event.key in (pygame.K_RIGHT, pygame.K_LEFT):
                number = (number + (1 if event.key == pygame.K_RIGHT else -1)) % len(pages)
            elif on_board:
                # hovering, the chat and the trays work
                app._handle_event(display.on_canvas(event, app.screen.SIZE))
        if on_board:
            app.screen.update(seconds)
            app.ui.update(seconds)
        draw()
        position = layout.SCREEN.centerx, 24
        app.painter.text(
            f"{number + 1}/{len(pages)}  {title}", position, style.BODY, style.GOLD, Typeface.DISPLAY, "center"
        )
        display.present()


if __name__ == "__main__":
    main()
