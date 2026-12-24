"""Plays one animation of a match over and over, on the game's own match screen: python -m tools.animations

Left and Right choose the animation, Enter starts it again, Space pauses and then "." goes on by one frame, V shows
the other player's screen, S plays at a quarter of the speed and F switches fast animations, one in place of the other,
R switches reduced motion, Tab hides the lists and Escape quits. The keys are also listed on the screen.

With --frame-check, the busiest board is drawn with a full supply of particles at 1440p instead, and the time that the
frames take is reported.
"""

import argparse
import random
import statistics
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pygame

from clash.cards import Zone, load_cards
from clash.cards.decks import load_testing_decks
from clash.client import layout, look, style
from clash.client.app import App
from clash.client.connection import Connection
from clash.client.display import Display, initialize
from clash.client.hidden_notices import HiddenNotices
from clash.client.match_controls import CommittedArrow
from clash.client.particles import Particles
from clash.client.preferences import Preferences, Speed
from clash.client.remembered_login import LoginStore
from clash.client.render_check import BUDGET_MS
from clash.client.screens.match import MatchScreen
from clash.client.style import Typeface
from clash.protocol import messages as m
from clash.rules import AttackDeclared, AttackTarget, Blocked, Event, Match, view_for
from clash.rules.position import load_position, parse_position

CARDS = load_cards()
NAMES = {card.name: card.id for card in CARDS.values()}
CROWDED = Path(__file__).parent / "positions" / "crowded_board.json"
FRAME = 1 / 60
# in seconds, how long the board is seen before the animation begins, and after it has ended
LEAD, REST = 0.6, 1.2
# how much slower the slow pace is
SLOW = 0.25
PARTICLES = 500
# one plain creature of each element
EVERY_ELEMENT = ["Zrul", "Orkallion", "Jugguro, The Protector", "Flux", "Araneidae"]
# what each key of the viewer does, as listed on the screen
KEYS = (
    ("Left, Right", "previous, next"),
    ("Enter", "start again"),
    ("Space", "pause, go on"),
    ("Period", "next frame, paused"),
    ("V", "other player's view"),
    ("S", "quarter speed"),
    ("F", "fast animations"),
    ("R", "reduced motion"),
    ("Tab", "hide the lists"),
    ("Escape", "quit"),
)
MANA = ["Zrul"] * 3 + ["June"] * 3 + ["Terrane"] * 3 + ["Ejzif"] * 3 + ["Volta"] * 3


class Play:
    """A match of the viewer, played by the names of its cards. Player 0 is the one whose turn it is."""

    def __init__(self, match: Match):
        self.match = match

    def card(self, player: int, zone: Zone, name: str) -> int:
        return next(card.uid for card in self.match.zones[player][zone] if card.card.name == name)

    def summon(self, name: str) -> list[Event]:
        uid = self.card(0, Zone.HAND, name)
        payment = next(payment for payment in self.match.actions(0).payments if payment.uid == uid)
        return self.match.play_card(0, uid, list(payment.mana))

    def attack(self, attacker: str, target: str, advance: bool = False) -> list[Event]:
        mine, theirs = self.card(0, Zone.BATTLE, attacker), self.card(1, Zone.BATTLE, target)
        return self.match.attack_creature(0, mine, theirs, advance)

    def strike(self, attacker: str, *numbers: int) -> list[Event]:
        """An attack on the safeguards with these numbers."""
        safeguards = self.match.zones[1][Zone.SAFEGUARDS]
        chosen = [card.uid for card in safeguards if card.safeguard_number in numbers]
        return self.match.attack_safeguards(0, self.card(0, Zone.BATTLE, attacker), chosen)

    def take_one_of_each(self) -> list[Event]:
        """Answers a search for cards of several kinds."""
        decision = self.match.decision
        assert decision is not None, "there is a search"
        return self.match.answer(decision.player, [group[0] for group in decision.groups])

    def choose(self, count: int | None = None) -> list[Event]:
        """Answers the decision with its first options."""
        decision = self.match.decision
        assert decision is not None, "there is something to choose"
        count = decision.minimum if count is None else count
        return self.match.answer(decision.player, list(decision.options[:count]))


@dataclass(frozen=True)
class Scenario:
    name: str
    # the two sides as in a position file; none for a match that is dealt
    sides: tuple[Mapping, Mapping] | None = None
    phase: str = "summon"
    # played before the board is shown
    setup: Callable[[Play], object] = lambda play: None
    # what is watched; nothing for what is not a matter of the match
    act: Callable[[Play], Sequence[Event]] | None = None
    # whose screen is shown
    viewer: int = 0
    particles: bool = False
    # what is watched moves by itself on the board, with nothing happening in the match
    idle: bool = False


def sides(mine: Mapping, theirs: Mapping | None = None) -> tuple[Mapping, Mapping]:
    return {"mana": MANA} | dict(mine), {"mana": MANA} | dict(theirs or {})


def engaged(name: str) -> Mapping:
    return {"card": name, "engaged": True}


SCENARIOS = (
    Scenario("Opening deal", act=lambda play: []),
    Scenario(
        "Turn banner",
        sides({"battle": ["Zrul"]}),
        "attack",
        act=lambda play: play.match.end_turn(0),
    ),
    Scenario(
        "Card into mana",
        sides({"hand": ["Flux", "Zrul"]}),
        "mana",
        act=lambda play: play.match.play_mana(0, play.card(0, Zone.HAND, "Flux")),
    ),
    Scenario("Summon a creature", sides({"hand": ["Zrul"], "battle": ["Hulor"]}), act=lambda play: play.summon("Zrul")),
    Scenario(
        "Cast a spell",
        sides({"hand": ["Tsunami"]}, {"battle": ["Zrul", "Flux", "Qroax"]}),
        act=lambda play: play.summon("Tsunami"),
    ),
    Scenario(
        "Return several",
        sides({"hand": ["June"], "battle": ["Zrul"]}, {"battle": ["Qroax", "Spark Skitterer", "Hulor", "Flux"]}),
        act=lambda play: play.summon("June"),
    ),
    Scenario(
        "Opponent summons",
        sides({"hand": ["Zrul"], "battle": ["Hulor"]}),
        act=lambda play: play.summon("Zrul"),
        viewer=1,
    ),
    Scenario(
        "Summons of every element",
        sides({"hand": EVERY_ELEMENT, "mana": MANA * 2}),
        act=lambda play: [event for name in EVERY_ELEMENT for event in play.summon(name)],
    ),
    Scenario(
        "Revive",
        sides({"hand": ["Soul Reclamation"], "graveyard": ["Qroax"]}),
        setup=lambda play: play.summon("Soul Reclamation"),
        act=lambda play: play.choose(),
    ),
    Scenario(
        "Mana from the deck",
        sides({"hand": ["Runestone Conduit"], "deck": ["Zrul", "Flux"]}),
        act=lambda play: play.summon("Runestone Conduit"),
    ),
    Scenario(
        "Put into mana",
        sides({"hand": ["Decadence of Life"]}, {"battle": ["Zrul", "Flux"]}),
        setup=lambda play: play.summon("Decadence of Life"),
        act=lambda play: play.choose(),
    ),
    Scenario(
        "Cast a spell with a choice",
        sides({"hand": ["Flare Trap"]}, {"battle": ["Qroax", "Zrul"]}),
        act=lambda play: play.summon("Flare Trap"),
    ),
    Scenario(
        "Safeguard Active creature",
        sides({"battle": ["Zrul"]}, {"safeguards": ["Sonar Seeker", "Hulor"]}),
        "attack",
        setup=lambda play: play.strike("Zrul", 1),
        act=lambda play: play.choose(1),
        viewer=1,
    ),
    Scenario(
        "Safeguard Active spell",
        sides({"battle": ["Zrul"]}, {"safeguards": ["Decadence of Life", "Hulor"]}),
        "attack",
        setup=lambda play: play.strike("Zrul", 1),
        act=lambda play: play.choose(1),
        viewer=1,
    ),
    Scenario(
        "Mana back to a hand",
        sides({"hand": ["Trade-Wind Toll"]}),
        setup=lambda play: play.summon("Trade-Wind Toll"),
        act=lambda play: play.choose(2),
    ),
    Scenario("Draw cards", sides({"hand": ["Deep Scan"]}), act=lambda play: play.summon("Deep Scan")),
    Scenario(
        "Engage creatures",
        sides({"hand": ["Belfry Squall"]}, {"battle": ["Zrul", "Qroax", "Hulor"]}),
        act=lambda play: play.summon("Belfry Squall"),
    ),
    Scenario(
        "Power for a turn",
        sides({"hand": ["Overdrive Pulse"], "battle": ["Zrul", "Qroax", "Hulor"]}),
        act=lambda play: play.summon("Overdrive Pulse"),
    ),
    Scenario("Attack on a safeguard", sides({"battle": ["Zrul"]}), "attack", act=lambda play: play.strike("Zrul", 1)),
    Scenario(
        "Broken safeguard",
        sides({"battle": ["Zrul"]}),
        "attack",
        act=lambda play: play.strike("Zrul", 1),
        viewer=1,
    ),
    Scenario(
        "Battle",
        sides({"battle": ["Zrul"]}, {"battle": [engaged("Qroax")]}),
        "attack",
        act=lambda play: play.attack("Zrul", "Qroax"),
    ),
    Scenario(
        "Block",
        sides({"battle": ["Zrul"]}, {"battle": ["Hulor"]}),
        "attack",
        setup=lambda play: play.strike("Zrul", 1),
        act=lambda play: play.choose(1),
    ),
    Scenario(
        "Direct attack",
        sides({"battle": ["Zrul"]}, {"safeguards": []}),
        "attack",
        act=lambda play: play.match.attack_player(0, play.card(0, Zone.BATTLE, "Zrul")),
    ),
    Scenario(
        "Destroyed with an effect",
        sides({"battle": ["Reliquary Gargoyle"]}, {"battle": [engaged("Jugguro, The Protector"), "Zrul"]}),
        "attack",
        setup=lambda play: play.attack("Reliquary Gargoyle", "Jugguro, The Protector"),
        act=lambda play: play.choose(),
    ),
    Scenario(
        "Cards from the deck",
        sides({"hand": ["Grave Hound"], "deck": ["Zrul", "Flux", "Hulor"]}),
        act=lambda play: play.summon("Grave Hound"),
    ),
    Scenario(
        "Discard at random",
        sides({"hand": ["Hollow Whisper"]}, {"hand": ["Qroax", "Flux"]}),
        act=lambda play: play.summon("Hollow Whisper"),
    ),
    Scenario(
        "Look at safeguards",
        sides({"hand": ["Sonar Seeker"]}),
        setup=lambda play: play.summon("Sonar Seeker"),
        act=lambda play: play.choose(),
    ),
    Scenario(
        "Found in a search",
        sides({"hand": ["Archive Uplink"], "deck": ["Zrul", "Tsunami", "Hulor"]}),
        setup=lambda play: play.summon("Archive Uplink"),
        act=lambda play: play.take_one_of_each(),
    ),
    Scenario(
        "Shuffle after a search",
        sides({"hand": ["Overgrowth Call"], "deck": ["Zrul", "Flux", "Hulor", "Qroax"] * 3}),
        setup=lambda play: play.summon("Overgrowth Call"),
        act=lambda play: play.choose(),
    ),
    # nothing happens: it rocks for as long as it is watched
    Scenario("Reckless creature", sides({"battle": ["Cinder Charger", "Zrul"]}), "attack", idle=True),
    Scenario(
        "Circuit relay arrives",
        sides({"hand": ["Monolith Relay"], "battle": ["Ember Node", "Zrul"]}),
        act=lambda play: play.summon("Monolith Relay"),
    ),
    Scenario("Particles", sides({}), particles=True),
)


class _Feed:
    """Takes the place of the connection and of the remembered logins, and hands the client what the viewer says."""

    def __init__(self) -> None:
        self.inbox: list[m.Update] = []

    def poll(self) -> list[m.Update]:
        arrived, self.inbox = self.inbox, []
        return arrived

    def send(self, request: m.Request) -> None:
        pass

    def close(self) -> None:
        pass

    def load(self) -> None:
        return None


class Viewer:
    def __init__(self, display: Display):
        self._feed = _Feed()
        preferences = Preferences(None)
        preferences.set_auto_advance(False)
        # it stands in for both
        connection, logins = cast(Connection, self._feed), cast(LoginStore, self._feed)
        self.app = App(display, lambda: connection, logins, HiddenNotices(None), preferences)
        self.app.profile, self.app.connected = m.Profile("player_one", "PlayerOne", "", 0, 0), True
        self.particles = Particles(PARTICLES, random.Random(1))
        self.running, self.paused, self.lists, self.pace = True, False, True, 1.0
        # whether the screen of the other player than the animation's own is shown
        self.other_side = False
        self.index = 0
        self.cues: list[str] = []
        # the latest cue, which stays to be read
        self._cue = ""
        self.choose(0)

    @property
    def is_playing(self) -> bool:
        screen = self.app.screen
        return isinstance(screen, MatchScreen) and screen.stage.is_busy

    def choose(self, index: int) -> None:
        """Starts the animation from the board before it."""
        self.index = index % len(SCENARIOS)
        scenario = SCENARIOS[self.index]
        if scenario.sides is None:
            decks = list(load_testing_decks(CARDS).values())
            match = Match((decks[0], decks[1]), CARDS, random.Random(1), first_player=0)
        else:
            position = parse_position({"phase": scenario.phase, "players": list(scenario.sides)}, CARDS)
            match = Match.from_position(position, CARDS, random.Random(1))
        self._play = Play(match)
        scenario.setup(self._play)
        self.elapsed, self._rested, self._acted, self._burst = 0.0, 0.0, False, 0.0
        self.particles.clear()
        view = view_for(match, self.viewer)
        self._feed.inbox.append(m.MatchState("Bobby", view, (), None, m.ARENAS[0], tuple(NAMES.values())))

    @property
    def viewer(self) -> int:
        """The player whose screen is shown."""
        return SCENARIOS[self.index].viewer ^ self.other_side

    def step(self, seconds: float) -> None:
        seconds *= 0.0 if self.paused else self.pace
        self._advance(seconds)

    def _advance(self, seconds: float) -> None:
        scenario = SCENARIOS[self.index]
        self.elapsed += seconds
        if scenario.act and not self._acted and self.elapsed >= LEAD:
            self._acted = True
            events = scenario.act(self._play)
            view = view_for(self._play.match, self.viewer)
            if events:
                seen = tuple(cast(m.MatchEvent, event.seen_by(self.viewer)) for event in events)
                screen = self.app.screen
                assert isinstance(screen, MatchScreen)
                # as if the player had just let go of the arrows that are theirs
                screen.controls.committed_arrows = self._own_arrows(seen, view.active_player == self.viewer)
                self._feed.inbox.append(m.MatchUpdate(seen, view))
        self.app.step(seconds)
        screen = self.app.screen
        assert isinstance(screen, MatchScreen)
        # the script chooses, so nothing is to follow the mouse
        screen.mouse_position = lambda: None  # type: ignore[method-assign]
        self.cues = screen.stage.take_cues()
        self._cue = self.cues[-1] if self.cues else self._cue
        self.particles.update(seconds)
        if scenario.particles:
            self._burst -= seconds
            if self._burst <= 0:
                self._burst = 0.9
                for color in style.ELEMENTS.values():
                    self.particles.burst(layout.RIBBON.center, PARTICLES // 10, color, speed=520)
        elif self._acted and not screen.stage.is_busy:
            self._rested += seconds
            if self._rested >= REST:
                self.choose(self.index)

    @staticmethod
    def _own_arrows(events: Sequence[Event], own_turn: bool) -> tuple[CommittedArrow, ...]:
        """The attacks of the player whose turn it is, and the blocks of the other, are arrows that they drew."""
        arrows: list[CommittedArrow] = []
        for event in events:
            match event:
                case AttackDeclared(attacker=attacker, target=target, uids=uids) if own_turn:
                    arrows.append((attacker, () if target is AttackTarget.PLAYER else tuple(uids), True))
                case Blocked(attacker=attacker, blocker=blocker) if not own_turn:
                    arrows.append((blocker, (attacker,), False))
        return tuple(arrows)

    def handle(self, event: pygame.Event) -> None:
        if event.type == pygame.QUIT:
            self.running = False
        if event.type != pygame.KEYDOWN:
            return
        preferences = self.app.preferences
        match event.key:
            case pygame.K_ESCAPE:
                self.running = False
            case pygame.K_RIGHT:
                self.choose(self.index + 1)
            case pygame.K_LEFT:
                self.choose(self.index - 1)
            case pygame.K_RETURN:
                self.choose(self.index)
            case pygame.K_SPACE:
                self.paused = not self.paused
            case pygame.K_PERIOD if self.paused:
                self._advance(FRAME * 2)
            case pygame.K_TAB:
                self.lists = not self.lists
            case pygame.K_s:
                self.pace = SLOW if self.pace == 1.0 else 1.0
                preferences.set_animation_speed(Speed.NORMAL)
            case pygame.K_f:
                fast = preferences.animation_speed is Speed.FAST
                preferences.set_animation_speed(Speed.NORMAL if fast else Speed.FAST)
                self.pace = 1.0
            case pygame.K_v:
                self.other_side = not self.other_side
                self.choose(self.index)
            case pygame.K_r:
                preferences.set_reduced_motion(not preferences.reduced_motion)

    def draw(self) -> None:
        self.app.draw()
        painter = self.app.painter
        self.particles.draw(painter)
        preferences = self.app.preferences
        ways = [
            "opponent's screen" if self.viewer else "",
            "paused" if self.paused else "",
            "slow" if self.pace != 1.0 else "",
            "fast" if preferences.animation_speed is Speed.FAST else "",
            "reduced motion" if preferences.reduced_motion else "",
        ]
        caption = " · ".join([SCENARIOS[self.index].name, *filter(None, ways), self._cue])
        box = pygame.Rect(0, 0, 760, 34)
        box.midtop = layout.RIBBON.centerx, 2
        painter.nine_slice("tooltip_9slice", box, 14, opacity=0.95)
        painter.text(caption, box.center, style.BODY, style.GOLD, Typeface.DISPLAY, "center", 740)
        if not self.lists:
            return
        # as many as fit between the plates
        row = min(30, (layout.OWN_PLATE.top - 170 - 24) // len(SCENARIOS))
        area = pygame.Rect(layout.INSPECTED_CARD.left, 160, layout.INSPECTED_CARD.width, 24 + row * len(SCENARIOS))
        painter.nine_slice("tooltip_9slice", area, 14, opacity=0.95)
        for number, scenario in enumerate(SCENARIOS):
            color = style.GOLD if number == self.index else style.TEXT
            size = style.SMALL + 1 if row >= 30 else style.SMALL
            painter.text(scenario.name, (area.left + 18, area.top + 12 + row // 2 + row * number), size, color)
        keys = pygame.Rect(layout.SCREEN.right - 320, 250, 300, 24 + 30 * len(KEYS))
        painter.nine_slice("tooltip_9slice", keys, 14, opacity=0.95)
        for number, (key, meaning) in enumerate(KEYS):
            row = keys.top + 26 + 30 * number
            painter.text(key, (keys.left + 18, row), style.SMALL, style.GOLD, Typeface.DISPLAY)
            painter.text(meaning, (keys.left + 118, row), style.SMALL, style.TEXT, max_width=keys.width - 132)


def check_frames(frames: int = 300) -> bool:
    """Whether the busiest board with every particle in the air is drawn fast enough."""
    size = 2560, 1440
    display = Display("Frame check", look.LOGICAL_SIZE, size=size, hidden=True, vsync=False)
    try:
        viewer = Viewer(display)
        match = Match.from_position(load_position(CROWDED, CARDS), CARDS, random.Random(1))
        viewer._feed.inbox.append(m.MatchState("Bobby", view_for(match, 0), (), None, m.ARENAS[0], tuple(CARDS)))
        times = []
        for number in range(frames + 60):
            viewer.app.step(FRAME)
            if len(viewer.particles) < PARTICLES:
                viewer.particles.burst(layout.RIBBON.center, PARTICLES, "#ffd080", seconds=3, speed=520)
            viewer.particles.update(FRAME)
            started = time.perf_counter()
            viewer.app.draw()
            viewer.particles.draw(viewer.app.painter)
            # reading a pixel waits until the graphics card is done
            display.pixel((0, 0))
            display.present()
            # the first frames make the textures
            if number >= 60:
                times.append((time.perf_counter() - started) * 1000)
    finally:
        display.close()
    times.sort()
    slow = times[len(times) * 95 // 100]
    print(f"{size[0]}x{size[1]}: median {statistics.median(times):.1f} ms, 95% of frames within {slow:.1f} ms")
    return slow <= BUDGET_MS


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m tools.animations", description=__doc__.splitlines()[0])
    parser.add_argument("--frame-check", action="store_true", help="measures the frames instead of showing animations")
    arguments = parser.parse_args()

    initialize()
    try:
        if arguments.frame_check:
            raise SystemExit(0 if check_frames() else 1)
        display = Display("Animations", look.LOGICAL_SIZE)
        viewer = Viewer(display)
        clock = pygame.time.Clock()
        while viewer.running:
            seconds = clock.tick(60) / 1000
            # the keys of the viewer are its own; the screen gets everything else
            for event in pygame.event.get([pygame.KEYDOWN, pygame.QUIT]):
                viewer.handle(event)
            viewer.step(seconds)
            viewer.draw()
            display.present()
        display.close()
    finally:
        pygame.quit()


if __name__ == "__main__":
    main()
