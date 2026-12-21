"""What lies around the board of a match: the players, the inspected card, the turn with its clock, and the chat."""

import math
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

import pygame
from pygame_gui import UI_TEXT_ENTRY_FINISHED, UIManager
from pygame_gui.core.utility import clipboard_copy

from clash.cards import Card, Element
from clash.client import layout, skin, style, typesetting
from clash.client.card_faces import Face
from clash.client.countdown import Countdown
from clash.client.keywords import Shown, keywords_of, named_by_auras
from clash.client.painter import Painter
from clash.client.style import Typeface
from clash.client.widgets import SentChat, TextField, add_button
from clash.protocol.messages import MAX_CHAT_LENGTH, ChatLine
from clash.rules import MatchView, Phase, SideView

AVATARS = (
    "avatar_air_courier",
    "avatar_air_sage",
    "avatar_arcane_automaton",
    "avatar_arcane_monk",
    "avatar_earth_druid",
    "avatar_earth_golem",
    "avatar_ether_oracle",
    "avatar_ether_wraith",
    "avatar_fire_duelist",
    "avatar_fire_smith",
    "avatar_water_captain",
    "avatar_water_scholar",
)
# in the row of the mana of each element: the icon, from it to its number, the number, and at most this much to the next
ELEMENT_ICON, ELEMENT_INNER_GAP, ELEMENT_DIGITS, ELEMENT_GAP = 16, 1, 15, 14
# the row lies between the ring of the portrait, which ends at 101 of the plate, and the art of its corner from 309 on
ELEMENTS_LEFT, ELEMENTS_RIGHT = 108, 300
PHASE_ICONS = {Phase.MANA: "icon_mana", Phase.SUMMON: "icon_summon", Phase.ATTACK: "icon_attack"}
COUNTERS = (
    ("icon_hand", "Cards in hand"),
    ("icon_mana", "Mana"),
    ("icon_discard", "Cards in the graveyard"),
    ("icon_deck", "Cards in the deck"),
)
# how far the light of the player whose turn it is reaches beyond the edge of their panel, wide and tight
TURN_LIGHT, TURN_EDGE_LIGHT = 20, 7

# the light at the heart of the middle line
LINE_CORE = "#bff0ff"
# in milliseconds, how long the glint takes from one end of the middle line to the other, and how long it is
GLINT_PERIOD = 9000
GLINT_LENGTH = 220


def mana_by_element(side: SideView, cards: Mapping[int, Card]) -> dict[Element, int]:
    """Every element, also those of which there is none, in the order of the mana zone."""
    counts = dict.fromkeys(Element, 0)
    for mana in side.mana:
        counts[cards[mana.card].element] += 1
    return counts


def avatars_for(first: str, second: str) -> tuple[str, str]:
    """Follows from the nicknames, so both players see the same two, and they always differ."""
    # not Python's hash, which differs from program to program
    one, two = (zlib.crc32(name.lower().encode()) % len(AVATARS) for name in (first, second))
    if one == two:
        if first.lower() > second.lower():
            one = (one + 1) % len(AVATARS)
        else:
            two = (two + 1) % len(AVATARS)
    return AVATARS[one], AVATARS[two]


class Plate:
    """A player: avatar, name, counts, and the mana of each element."""

    def __init__(self, rect: pygame.Rect):
        self.rect = rect
        left = rect.left + 120
        self.counters = [pygame.Rect(left + 46 * index, rect.top + 50, 45, 30) for index in range(len(COUNTERS))]
        self.elements = self._element_places(dict.fromkeys(Element, 0))

    def _element_places(self, counts: Mapping[Element, int]) -> list[tuple[Element, pygame.Rect]]:
        """Each as wide as its number. The gaps shrink as numbers grow, so that the last stays clear of the corner."""
        font = style.font(Typeface.DISPLAY, ELEMENT_DIGITS)
        widths = [ELEMENT_ICON + ELEMENT_INNER_GAP + font.size(str(counts[element]))[0] for element in Element]
        room = ELEMENTS_RIGHT - ELEMENTS_LEFT
        gap = min(ELEMENT_GAP, (room - sum(widths)) / (len(widths) - 1))
        places = []
        left = float(self.rect.left + ELEMENTS_LEFT)
        for element, width in zip(Element, widths):
            places.append((element, pygame.Rect(int(left), self.rect.top + 84, width, 30)))
            left += width + gap
        return places

    def draw(
        self,
        painter: Painter,
        nickname: str,
        avatar: str,
        side: SideView,
        cards: Mapping[int, Card],
        acts: bool,
        pulse: float,
    ) -> None:
        painter.panel(self.rect)
        portrait = layout.avatar(self.rect)
        if acts:
            # a wide light and a tight one along the edge, as around a card, that leave the panel itself as it is
            strength = 0.45 + 0.25 * pulse
            for reach in (TURN_LIGHT, TURN_EDGE_LIGHT):
                painter.halo(self.rect.center, self.rect.size, style.GOLD, reach, strength=strength, hollow=True)
        painter.portrait(avatar, portrait.inflate(-14, -14))
        painter.avatar_frame(portrait)
        name_at = self.rect.left + 124, self.rect.top + 28
        color = style.GOLD if acts else style.TEXT
        painter.text(nickname, name_at, style.HEADING, color, Typeface.DISPLAY, max_width=self.rect.width - 140)

        # a destroyed card counts once it is seen to have left the battle zone
        values = side.hand_count, len(side.mana), len(layout.pile_of(side)), side.deck_count
        for (icon, _), area, value in zip(COUNTERS, self.counters, values):
            picture = pygame.Rect(area.left, area.centery - 9, 18, 18)
            painter.image(f"icons/{icon}.png", picture, color=style.SOFT_TEXT)
            at = picture.right + 3, area.centery
            painter.text(str(value), at, style.SMALL - 2, style.TEXT, Typeface.DISPLAY)

        counts = mana_by_element(side, cards)
        self.elements = self._element_places(counts)
        for element, area in self.elements:
            # an element without mana steps back, so that the others keep their order
            opacity = 1.0 if counts[element] else 0.35
            picture = pygame.Rect(area.left, area.centery - ELEMENT_ICON // 2, ELEMENT_ICON, ELEMENT_ICON)
            painter.image(f"icons/element_{element.lower()}_color.png", picture, opacity=opacity)
            at = picture.right + ELEMENT_INNER_GAP, area.centery
            painter.text(str(counts[element]), at, ELEMENT_DIGITS, style.TEXT, Typeface.DISPLAY, opacity=opacity)

    def tooltip_at(self, position: tuple[int, int]) -> str | None:
        for (_, name), area in zip(COUNTERS, self.counters):
            if area.collidepoint(position):
                return name
        for element, area in self.elements:
            if area.collidepoint(position):
                return f"{element} mana"
        return None


# the icon of the title of the effects that last, which are listed under it
AURA_ICON = "icon_aura"
# what a Defender is shown with while it can't block
CANCELLED_ICON = "icon_cannot_block"


@dataclass(frozen=True)
class Aura:
    """One effect that lasts on a creature: green when it helps the creature, red when it harms it."""

    text: str
    good: bool


class Inspector:
    """One card, large enough to read, with what its keywords mean and the state it is in."""

    def __init__(self):
        self.card: Card | None = None
        self._notes: Sequence[str] = ()
        self.power: int | None = None
        self._auras: Sequence[Aura] = ()
        self._keywords: Sequence[Shown] | None = None
        self._cost: int | None = None

    def show(
        self,
        card: Card,
        notes: Sequence[str] = (),
        power: int | None = None,
        auras: Sequence[Aura] = (),
        keywords: Sequence[Shown] | None = None,
        cost: int | None = None,
    ) -> None:
        """The notes are shown below the card, and the effects that last under the title Aura. A creature with other
        power or other keywords than are printed shows what it has now."""
        self.card, self._notes, self.power, self._auras, self._keywords = card, notes, power, auras, keywords
        self._cost = cost

    def draw(self, painter: Painter) -> None:
        if not self.card:
            return
        area = layout.INSPECTED_CARD
        painter.halo(area.center, area.size, style.ELEMENTS[self.card.element], 16, strength=0.45)
        painter.card(self.card, Face.FULL, area.center, area.size, power=self.power, cost=self._cost)

        keywords = self._keywords
        if keywords is None:
            keywords = [Shown(keyword) for keyword in keywords_of(self.card)]
        had = {shown.keyword.name for shown in keywords}
        keywords = [*keywords, *(Shown(keyword) for keyword in named_by_auras(self.card) if keyword.name not in had)]
        if not keywords and not self._notes and not self._auras:
            return
        panel = pygame.Rect(layout.INSPECTOR_NOTES)
        left, width = panel.left + 16, panel.width - 30
        # each note takes the rows that it needs, and the effects of an aura follow each other closely
        title_row, gap, indent = 26, 8, 30
        notes = [painter.paragraph_height(note, width, style.SMALL) + gap for note in self._notes]
        lines = [painter.paragraph_height(aura.text, width - indent, style.SMALL - 1) + 2 for aura in self._auras]
        aura = 26 + sum(lines) + gap if self._auras else 0
        # every keyword has its name, and what it means where there is room for it, the first ones first
        room = panel.height - 22 - sum(notes) - aura - title_row * len(keywords)
        meanings = []
        for shown in keywords:
            height = math.ceil(painter.paragraph_height(shown.keyword.definition, width - indent, style.SMALL - 1)) + 2
            meanings.append(height if height <= room else 0)
            room -= meanings[-1]
        content = title_row * len(keywords) + sum(meanings) + sum(notes) + aura
        panel.height = min(panel.height, 22 + content)
        painter.nine_slice("tooltip_9slice", panel, 14, opacity=0.95)
        # what doesn't fit shrinks evenly
        squeeze = min(1.0, (panel.height - 22) / content)
        top = panel.top + 11
        for note, height in zip(self._notes, notes):
            area = pygame.Rect(left, top, width, round(height * squeeze))
            painter.paragraph(note, area, style.SMALL, style.GOOD, centered=False)
            top = area.bottom
        if self._auras:
            painter.image(f"icons/{AURA_ICON}.png", pygame.Rect(left, top + 2, 22, 22), color=style.KEYWORD)
            painter.text("Aura", (left + indent, top + 13), style.SMALL + 1, style.KEYWORD, Typeface.BODY_BOLD)
            top += round(26 * squeeze)
            for aura, height in zip(self._auras, lines):
                area = pygame.Rect(left + indent, top, width - indent, round(height * squeeze))
                painter.paragraph(
                    aura.text, area, style.SMALL - 1, style.GOOD if aura.good else style.DANGER, smallest=12
                )
                top = area.bottom
            top += round(gap * squeeze)
        for shown, meaning in zip(keywords, meanings):
            keyword = shown.keyword
            icon = CANCELLED_ICON if shown.cancelled and keyword.name == "Defender" else keyword.icon
            color = style.GOOD if shown.granted else style.KEYWORD
            if shown.cancelled:
                color = style.DANGER if icon == CANCELLED_ICON else style.FAINT_TEXT
            painter.image(f"icons/{icon}.png", pygame.Rect(left, top + 2, 22, 22), color=color)
            if shown.granted:
                painter.text("+", (left + 24, top + 4), style.SMALL, style.GOOD, Typeface.DISPLAY, "center")
            title = left + 30, top + 12
            painter.text(keyword.name, title, style.SMALL + 1, color, Typeface.BODY_BOLD, max_width=width - 30)
            if shown.cancelled:
                # struck through
                length = style.font(Typeface.BODY_BOLD, style.SMALL + 1).size(keyword.name)[0]
                painter.fill(pygame.Rect(title[0], title[1] + 1, min(length, width - 30), 2), style.DANGER)
            if meaning:
                area = pygame.Rect(left + indent, top + title_row - 1, width - indent, meaning)
                color = style.FAINT_TEXT if shown.cancelled else style.SOFT_TEXT
                painter.paragraph(keyword.definition, area, style.SMALL - 1, color, smallest=12)
            top += round((title_row + meaning) * squeeze)


def draw_turn(painter: Painter, view: MatchView, clock: Countdown | None, clock_text: str) -> None:
    rect = layout.TURN_PANEL
    painter.panel(rect)
    own = view.active_player == view.player
    title, color = ("Your turn", style.GOLD) if own else ("Opponent's turn", style.TEXT)
    painter.text(title, (rect.centerx, rect.top + 38), style.TITLE - 4, color, Typeface.DISPLAY, "center", 280)
    painter.text(f"Turn {view.turn}", (rect.left + 24, rect.top + 86), style.SMALL, style.SOFT_TEXT)
    if clock:
        urgent = clock.seconds_left <= style.URGENT_TIME
        at = rect.right - 24, rect.top + 86
        shown = style.DANGER if urgent else style.TEXT
        painter.text(clock_text, at, style.BODY, shown, Typeface.DISPLAY, "midright")

    phases = list(Phase)
    current = phases.index(view.phase)
    centers = [(rect.left + 60 + index * 95, rect.top + 138) for index in range(len(phases))]
    for index, (here, there) in enumerate(zip(centers, centers[1:])):
        line = pygame.Rect(here[0], here[1] - 2, there[0] - here[0], 4)
        painter.fill(line, style.CYAN if index < current else style.FAINT_TEXT, 0.85 if index < current else 0.35)
    for index, (phase, center) in enumerate(zip(phases, centers)):
        is_current = index == current
        if is_current:
            painter.light("glow", center, (100, 100), color=style.CYAN)
        dot = pygame.Rect(0, 0, 40, 40)
        dot.center = center
        painter.image(f"ui/icon_button{'_hover' if is_current else '_disabled' if index > current else ''}.png", dot)
        shown = style.CYAN if is_current else style.SOFT_TEXT if index < current else style.FAINT_TEXT
        painter.image(f"icons/{PHASE_ICONS[phase]}.png", dot.inflate(-18, -18), color=shown)
        label = center[0], center[1] + 40
        painter.text(phase.capitalize(), label, style.SMALL, shown, Typeface.DISPLAY, "center")


def draw_middle_line(painter: Painter, milliseconds: int) -> None:
    """The line that divides the two sides of the board, whatever the arena: always of one color, with a faint glint
    that drifts along it."""
    area = layout.MIDDLE_LINE
    # darkens what lies behind, so that the line shows on any arena
    painter.streak(area.center, (area.width, 46), "black", 0.45, additive=False)
    painter.streak(area.center, (area.width, 18), style.CYAN, 0.35)
    painter.streak(area.center, (area.width, 4), LINE_CORE, 0.75)
    way = (milliseconds % GLINT_PERIOD) / GLINT_PERIOD
    at = area.left + area.width * way, area.centery
    # fades out before it reaches an end, so that it never jumps back
    painter.streak(at, (GLINT_LENGTH, 8), LINE_CORE, 0.5 * math.sin(math.pi * way) ** 2)


def draw_rope(painter: Painter, clock: Countdown | None) -> None:
    """The last seconds burn down along the middle of the board."""
    if not clock or clock.seconds_left > style.ROPE_TIME:
        return
    rope = pygame.Rect(layout.ROPE)
    rope.width = round(rope.width * clock.seconds_left / style.ROPE_TIME)
    if not rope.width:
        return
    color = style.DANGER if clock.seconds_left <= style.URGENT_TIME else style.WARNING
    painter.fill(rope, color)
    painter.light("glow", (rope.right, rope.centery), (90, 90), color=color)


def draw_tooltip(painter: Painter, text: str, position: tuple[int, int]) -> None:
    rect = pygame.Rect(0, 0, 250, 46)
    rect.topleft = position[0] + 16, position[1] + 18
    rect.clamp_ip(layout.SCREEN)
    painter.nine_slice("tooltip_9slice", rect, 12)
    painter.text(text, rect.center, style.SMALL, style.TEXT, Typeface.BODY, "center", rect.width - 20)


class MatchChat:
    """The chat in the corner, which can be folded up into its title."""

    HEADER = 54
    FOOTER = 62
    LINE_SIZE = 19
    # between two messages
    MESSAGE_GAP = 4
    # for each notch of the mouse wheel
    SCROLL_ROWS = 2
    # in milliseconds, how long the title says that a message was copied
    COPIED_TIME = 1500

    def __init__(self, ui: UIManager, lines: Iterable[ChatLine], send, own_name: str):
        self._send = send
        # whose lines are the player's own, which have a color of their own
        self._own_name = own_name
        self._sent = SentChat()
        # without a sender, a note that only this player sees
        self._lines: list[ChatLine] = list(lines)
        # rows scrolled back from the newest, and as many as the oldest allows, which drawing finds out
        self._back = 0
        self._most_back = 0
        # where each row was drawn, with the number of its message, for copying a message by clicking it
        self._rows: list[tuple[pygame.Rect, int]] = []
        self._copied_at: int | None = None
        self._unread = 0
        self.is_open = True
        area = layout.CHAT
        self.field = TextField(pygame.Rect(area.left + 14, area.bottom - 56, 206, 42), ui)
        self.field.set_text_length_limit(MAX_CHAT_LENGTH)
        self.send_button = add_button(ui, (area.right - 86, area.bottom - 56, 72, 42), "Send", self.submit)
        self.fold_button = add_button(ui, (area.right - 54, area.top + 9, 38, 38), "", self.fold)

    @property
    def rect(self) -> pygame.Rect:
        area = pygame.Rect(layout.CHAT)
        if not self.is_open:
            area.top, area.height = area.bottom - self.HEADER, self.HEADER
        return area

    def fold(self) -> None:
        self.is_open = not self.is_open
        self._unread = 0
        self.fold_button.set_relative_position((self.rect.right - 54, self.rect.top + 9))
        for widget in (self.field, self.send_button):
            if self.is_open:
                widget.show()
            else:
                widget.unfocus()
                widget.hide()

    def add(self, line: ChatLine) -> None:
        if line.sender == self._own_name:
            self._sent.answered()
        self._append(line)

    def refused(self, reason: str) -> None:
        self._sent.give_back(self.field)
        self._append(ChatLine("", reason))

    def _append(self, line: ChatLine) -> None:
        self._lines.append(line)
        self._back = 0
        if not self.is_open:
            self._unread += 1

    def submit(self) -> None:
        text = self.field.get_text().strip()
        if text:
            self._sent.sent(text)
            self._send(text)
            self.field.set_text("")

    def handle_event(self, event: pygame.Event, mouse: tuple[int, int] | None) -> None:
        if event.type == UI_TEXT_ENTRY_FINISHED and event.ui_element is self.field:
            self.submit()
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == pygame.BUTTON_LEFT and self.is_open and mouse:
            number = next((number for rect, number in self._rows if rect.collidepoint(mouse)), None)
            if number is not None:
                clipboard_copy(self._lines[number].text)
                self._copied_at = pygame.time.get_ticks()
        elif event.type == pygame.MOUSEWHEEL and self.is_open and mouse and self.rect.collidepoint(mouse):
            self._back = max(0, min(self._most_back, self._back + event.y * self.SCROLL_ROWS))

    def draw(self, painter: Painter) -> None:
        area = self.rect
        painter.panel(area)
        title_at = area.left + 56, area.top + 28
        picture = pygame.Rect(area.left + 20, area.top + 15, 26, 26)
        painter.image("icons/icon_chat.png", picture, color=style.SOFT_TEXT)
        copied = self._copied_at is not None and pygame.time.get_ticks() - self._copied_at < self.COPIED_TIME
        title = "Chat: Copied" if copied else f"Chat ({self._unread})" if self._unread else "Chat"
        color = style.GOLD if self._unread else style.TEXT
        painter.text(title, title_at, style.BODY, color, Typeface.DISPLAY)
        skin.draw_icon_button(painter, self.fold_button, "icon_minimize" if self.is_open else "icon_chat")
        if not self.is_open:
            return
        self._draw_lines(painter, pygame.Rect(area.left, area.top, area.width, area.height - self.FOOTER))
        skin.draw_field(painter, self.field, "Say something")
        skin.draw_button(painter, self.send_button, skin.Kind.SECONDARY)

    def _draw_lines(self, painter: Painter, area: pygame.Rect) -> None:
        """Row by row, the newest at the bottom: a message that doesn't fit any more loses its top rows first."""
        font = style.font(Typeface.BODY, painter.pixels(self.LINE_SIZE))
        width = painter.pixels(area.width - 34)
        top, bottom = area.top + self.HEADER, area.bottom - 4
        rows: list[tuple[typesetting.Line, float, tuple[str, str], int]] = []
        for number, line in enumerate(self._lines):
            # the sender as a keyword, so that it keeps a color of its own wherever the line breaks
            spans = [typesetting.Span(line.text)]
            if line.sender:
                spans = [
                    typesetting.Span(f"{line.sender}:", typesetting.Style.KEYWORD),
                    typesetting.Span(f" {line.text}"),
                ]
            wrapped = typesetting.wrap(spans, lambda _: font, lambda at, height: width, break_words=True)
            sender = style.CYAN if line.sender == self._own_name else style.GOLD
            body = style.SOFT_TEXT if line.sender else style.DANGER
            row_height = wrapped.line_height / painter.scale
            for index, row in enumerate(wrapped.lines):
                last = index == len(wrapped.lines) - 1
                rows.append((row, row_height + (self.MESSAGE_GAP if last else 0), (sender, body), number))
        # how far back there is still a row to show at the top
        heights = [height for _, height, _, _ in rows]
        shown = 0
        while shown < len(heights) and sum(heights[len(heights) - shown - 1 :]) <= bottom - top:
            shown += 1
        self._most_back = len(rows) - shown
        self._back = min(self._back, self._most_back)

        visible = []
        for row in reversed(rows[: len(rows) - self._back]):
            if bottom - row[1] < top:
                break
            bottom -= row[1]
            visible.append((bottom, row))
        written = set()
        self._rows = []
        for at_top, (row, height, (sender, body), number) in reversed(visible):
            self._rows.append((pygame.Rect(area.left + 18, round(at_top), area.width - 34, round(height)), number))
            if number not in written:
                line = self._lines[number]
                painter.texts.append(f"{line.sender}: {line.text}" if line.sender else line.text)
                written.add(number)
            # each piece once, in its own color, where the wrapped text puts it
            for piece in row.pieces:
                at = area.left + 18 + piece.x / painter.scale, at_top
                color = sender if piece.style is typesetting.Style.KEYWORD else body
                painter.text(piece.text, at, self.LINE_SIZE, color, Typeface.BODY, "topleft")
