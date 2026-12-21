"""Cards that are drawn from their artwork, frame and data."""

import json
import re
from dataclasses import replace
from pathlib import Path

import pygame
import pytest
from table import BY_NAME, CARDS

from clash.cards import Ability, Card, CardType, Element
from clash.client import assets, card_faces, keywords, typesetting
from clash.client.card_faces import Face
from tools import focal_points as focus_tool

ROWS = re.findall(
    r"^\| `(\w+)` \| ([^|]+) \| (\w+) \| ([^|]+) \| (\d+) / ([^|]+) \| (.+) \|$",
    (Path(__file__).parent.parent / "docs" / "cards.md").read_text(encoding="utf-8"),
    re.MULTILINE,
)
# the width of the inspector at 1920x1080, where the rules have to be readable
INSPECTOR = 320
READABLE = 14


def listed_card(row):
    slug, name, element, kind, cost, power, text = row
    race = re.fullmatch(r"Creature \((.+)\)", kind.strip())
    return Card(
        id=1,
        slug=slug,
        name=name.strip(),
        type=CardType.CREATURE if race else CardType.SPELL,
        element=Element(element),
        cost=int(cost),
        power=int(power) if race else None,
        race=race[1] if race else None,
        text=text,
    )


LISTED = [listed_card(row) for row in ROWS]


def test_the_whole_list_is_covered():
    assert len(LISTED) == 100


# rich text


@pytest.mark.parametrize(
    ("text", "spans"),
    [
        ("Draw a card.", [("Draw a card.", "plain")]),
        ("**Rush**", [("Rush", "keyword")]),
        ("**Bane** *(Destroy both.)*", [("Bane", "keyword"), (" ", "plain"), ("(Destroy both.)", "reminder")]),
        ("**Circuit**: Draw.", [("Circuit", "keyword"), (": Draw.", "plain")]),
        (
            "[Defender] (can block). Draw.",
            [("Defender", "keyword"), (" ", "plain"), ("(can block)", "reminder"), (". Draw.", "plain")],
        ),
        ('give: "Go to mana."', [('give: "Go to mana."', "plain")]),
        ("", []),
    ],
)
def test_marks_become_styles(text, spans):
    assert [(span.text, span.style) for span in typesetting.parse(text)] == spans


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        (
            "[Defender] (whenever it is attacked). This creature cannot attack.",
            "Defender. This creature cannot attack.",
        ),
        ("**Bane** *(When this creature battles, destroy both.)*", "Bane"),
        ("**Circuit** *(Active while you control another Circuit creature)*: Draw a card.", "Circuit: Draw a card."),
        ("**Rush** *(It can attack at once.)* Draw a card.", "Rush Draw a card."),
        ("Draw a card.", "Draw a card."),
        ("*(Only a reminder.)*", ""),
        ("", ""),
    ],
)
def test_explanations_of_keywords_are_left_out(text, shown):
    spans = typesetting.without_reminders(typesetting.parse(text))

    assert "".join(span.text for span in spans) == shown
    assert all(span.style is not typesetting.Style.REMINDER for span in spans)


@pytest.mark.parametrize("card", [*LISTED, *CARDS.values()], ids=lambda card: card.slug)
def test_cards_show_no_explanations_of_keywords(card):
    laid_out = card_faces.lay_out_rules(card, INSPECTOR)

    assert all(piece.style is not typesetting.Style.REMINDER for line in laid_out.lines for piece in line.pieces)


def monospace(style):
    class Font:
        def size(self, text):
            return 10 * len(text), 20

        def get_linesize(self):
            return 20

    return Font()


def lines(text, width):
    paragraph = typesetting.wrap(typesetting.parse(text), monospace, lambda top, height: width)
    return ["".join(piece.text for piece in line.pieces) for line in paragraph.lines]


def test_words_are_wrapped_at_spaces():
    assert lines("one two three four", 130) == ["one two three", "four"]


def test_line_that_fits_exactly_is_not_wrapped():
    assert lines("one two", 70) == ["one two"]


def test_mark_stays_attached_to_the_word_before_it():
    assert lines("has **Circuit**: draw", 90) == ["has", "Circuit:", "draw"]


def test_word_that_is_too_long_gets_a_line_of_its_own():
    assert lines("a extraordinary b", 50) == ["a", "extraordinary", "b"]


def text_of(line):
    return "".join(piece.text for piece in line.pieces)


def broken(text, width):
    spans = [typesetting.Span("Bo:", typesetting.Style.KEYWORD), typesetting.Span(f" {text}")]
    return typesetting.wrap(spans, monospace, lambda top, height: width, break_words=True)


def test_word_that_fits_on_no_line_is_broken_between_letters_where_breaking_is_asked_for():
    # ten pixels a letter: four letters a line
    paragraph = broken("abcdefghij", 40)

    assert [text_of(line) for line in paragraph.lines] == ["Bo: ", "abcd", "efgh", "ij"]
    assert paragraph.fits_width
    assert all(line.width <= 40 for line in paragraph.lines)


def test_broken_word_begins_where_its_line_has_room_left():
    paragraph = broken("abcdefghijklmnop", 80)

    assert [text_of(line) for line in paragraph.lines] == ["Bo: abcd", "efghijkl", "mnop"]


def test_word_that_fits_on_a_line_of_its_own_is_moved_there_whole_and_not_broken():
    paragraph = broken("abcdef", 80)

    assert [text_of(line) for line in paragraph.lines] == ["Bo:", "abcdef"]


def test_broken_words_keep_their_styles():
    spans = [typesetting.Span("Bobbybobbybob:", typesetting.Style.KEYWORD), typesetting.Span(" hi")]
    paragraph = typesetting.wrap(spans, monospace, lambda top, height: 50, break_words=True)

    assert [[(piece.text, piece.style) for piece in line.pieces] for line in paragraph.lines] == [
        [("Bobby", typesetting.Style.KEYWORD)],
        [("bobby", typesetting.Style.KEYWORD)],
        [("bob:", typesetting.Style.KEYWORD)],
        [("hi", typesetting.Style.PLAIN)],
    ]


def test_lines_can_be_closer_than_the_font_puts_them():
    paragraph = typesetting.wrap(typesetting.parse("one two three"), monospace, lambda top, height: 30, line_height=15)

    assert [line.top for line in paragraph.lines] == [0, 15, 30]
    assert paragraph.height == 45


def test_line_is_as_wide_as_there_is_room_at_its_height():
    widths = {0: 200, 20: 70}

    paragraph = typesetting.wrap(
        typesetting.parse("one two three four five six"), monospace, lambda top, _: widths.get(top, 70)
    )

    assert ["".join(piece.text for piece in line.pieces) for line in paragraph.lines] == [
        "one two three four",
        "five",
        "six",
    ]
    assert paragraph.height == 60


# artwork


@pytest.mark.parametrize("card", CARDS.values(), ids=lambda card: card.name)
def test_every_card_of_the_game_has_artwork_of_its_element(card):
    assert assets.card_art(card.slug).parent.name == card.element.lower()


def test_cards_are_the_ones_of_the_list():
    assert {card.slug for card in CARDS.values()} <= {card.slug for card in LISTED}


def test_focal_points_belong_to_artworks_and_lie_inside():
    assert set(card_faces.focal_points()) <= {card.slug for card in LISTED}
    for x, y in card_faces.focal_points().values():
        assert 0 <= x <= 1 and 0 <= y <= 1


@pytest.mark.parametrize(
    ("window", "focus", "expected"),
    [
        ((100, 100), (0.5, 0.5), (0, 0, 1000, 1000)),
        ((100, 50), (0.5, 0.5), (0, 250, 1000, 500)),
        ((50, 100), (0.5, 0.5), (250, 0, 500, 1000)),
        ((100, 50), (0.5, 0.0), (0, 0, 1000, 500)),
        ((100, 50), (0.5, 1.0), (0, 500, 1000, 500)),
        ((50, 100), (0.6, 0.5), (350, 0, 500, 1000)),
    ],
)
def test_crop_follows_the_focal_point_and_stays_inside(window, focus, expected):
    assert tuple(card_faces.crop((1000, 1000), window, focus)) == expected


def test_face_follows_the_focal_point_it_is_given():
    zrul = BY_NAME["Zrul"]

    top, bottom = (pixels(card_faces.render(zrul, Face.FULL, 320, focus=(0.5, y))) for y in (0.0, 1.0))

    assert top != bottom
    assert pixels(card_faces.render(zrul, Face.FULL, 320, focus=card_faces.focal_points()["fire_zrul"])) == pixels(
        card_faces.render(zrul, Face.FULL, 320)
    )


@pytest.mark.parametrize(
    ("point", "step", "expected"),
    [
        ((0.5, 0.5), (0.01, 0), (0.51, 0.5)),
        ((0.3, 0.3), (-0.01, 0.01), (0.29, 0.31)),
        ((0.98, 0.02), (0.05, -0.05), (1.0, 0.0)),
    ],
)
def test_focal_point_is_nudged_and_stays_on_the_artwork(point, step, expected):
    assert focus_tool.nudge(point, *step) == expected


def test_focal_point_follows_a_click_on_the_artwork():
    area = pygame.Rect(100, 50, 600, 600)

    assert focus_tool.point_at((400, 350), area) == (0.5, 0.5)
    assert focus_tool.point_at((100, 50), area) == (0.0, 0.0)
    assert focus_tool.point_at((900, 10), area) == (1.0, 0.0)


def test_saved_focal_points_are_sorted_and_leave_out_the_middle():
    saved = focus_tool.to_json({"fire_qroax": (0.5, 0.4), "air_baraq": (0.5, 0.5), "air_flux": (0.56, 0.38)})

    assert saved == '{\n  "air_flux": [0.56, 0.38],\n  "fire_qroax": [0.5, 0.4]\n}\n'


def test_editor_saves_the_point_that_was_nudged(tmp_path, monkeypatch):
    file = tmp_path / "focal_points.json"
    monkeypatch.setattr(card_faces, "FOCAL_POINTS_FILE", file)
    editor = focus_tool.Editor()
    first = editor.cards[0]
    before = editor.point

    for key in (pygame.K_RIGHT, pygame.K_DOWN, pygame.K_PAGEDOWN, pygame.K_s):
        editor.draw(pygame.Surface(focus_tool.WINDOW))
        assert editor.handle(pygame.Event(pygame.KEYDOWN, key=key, mod=0))

    saved = json.loads(file.read_text(encoding="utf-8"))
    assert saved[first.slug] == [round(before[0] + 0.01, 2), round(before[1] + 0.01, 2)]
    assert editor.index == 1 and not editor.unsaved


def test_editor_asks_before_quitting_with_unsaved_points():
    editor = focus_tool.Editor()
    editor.handle(pygame.Event(pygame.KEYDOWN, key=pygame.K_UP, mod=pygame.KMOD_SHIFT))

    assert editor.handle(pygame.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0))
    assert not editor.handle(pygame.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0))


def test_saving_the_focal_points_unchanged_changes_nothing():
    assert focus_tool.to_json(card_faces.focal_points()) == card_faces.FOCAL_POINTS_FILE.read_text(encoding="utf-8")


# faces


@pytest.mark.parametrize("face", list(Face))
@pytest.mark.parametrize("width", [40, 67, 160, 427])
def test_face_has_the_size_that_was_asked_for(face, width):
    image = card_faces.render(BY_NAME["Zrul"], face, width)

    assert image.get_size() == (width, round(width * 1.4))


@pytest.mark.slow
@pytest.mark.parametrize(
    "card",
    [*LISTED, *CARDS.values()],
    ids=[f"listed-{card.slug}" for card in LISTED] + [f"playable-{card.slug}" for card in CARDS.values()],
)
def test_every_card_can_be_drawn_however_small(card):
    # at tiny sizes a space can be narrower than a pixel
    for width in range(1, 101):
        assert card_faces.render(card, Face.FULL, width).get_width() == width


@pytest.mark.parametrize("card", LISTED, ids=lambda card: card.slug)
def test_rules_of_every_card_are_readable_and_avoid_the_power(card):
    laid_out = card_faces.lay_out_rules(card, INSPECTOR)

    assert laid_out.size >= READABLE
    assert laid_out.lines
    plate = card_faces.power_plate(INSPECTOR) if card.power else None
    box = card_faces.rules_box(INSPECTOR)
    for rect in laid_out.line_rects():
        assert box.contains(rect), rect
        assert not plate or not rect.colliderect(plate), rect


@pytest.mark.parametrize("card", LISTED, ids=lambda card: card.slug)
def test_every_name_fits_in_its_place(card):
    font, text = card_faces.fit_name(card.name, INSPECTOR)

    assert text == card.name
    assert font.size(text)[0] <= card_faces.name_box(INSPECTOR).width


@pytest.mark.parametrize("card", [*LISTED, *CARDS.values()], ids=lambda card: card.slug)
def test_every_name_fits_in_its_place_as_it_is_drawn(card):
    font, text = card_faces.fit_name(card.name, INSPECTOR)

    assert card_faces.draw_name(font, text).get_width() <= card_faces.name_box(INSPECTOR).width


def test_words_of_a_name_lie_a_third_of_the_size_apart():
    font, text = card_faces.fit_name("Tidegrid Archivist", 750)
    words = font.size("Tidegrid")[0] + font.size("Archivist")[0]
    gap = card_faces.draw_name(font, text).get_width() - words

    # the font's own space is a fifth of its size, which reads as no space between some letters
    assert font.size(" ")[0] < gap
    assert abs(gap - font.get_height() * 0.28) <= 1


def test_rules_keep_away_from_the_edges_of_their_panel():
    box = card_faces.rules_box(750)

    # measured on the frames: the dark panel behind the rules spans x 84 to 664 and y 682 to 967
    assert 84 + 20 <= box.left < box.right <= 664 - 20
    assert 682 + 16 <= box.top < box.bottom <= 967 - 16


@pytest.mark.parametrize(
    "card", [card for card in [*LISTED, *CARDS.values()] if card.power], ids=lambda card: card.slug
)
def test_rules_keep_away_from_the_power_plate(card):
    # measured on the frames: the bevel around the power plate starts at y 906, and its left edge is never left of x 444
    for rect in card_faces.lay_out_rules(card, 750).line_rects():
        assert rect.bottom <= 906 - 16 or rect.right <= 444 - 20, rect


def test_name_stays_between_the_cost_and_the_element():
    box = card_faces.name_box(750)

    # measured on the frames: the tip of the cost's ring, and that of the emblem
    assert 226 <= box.left < box.right <= 576
    assert abs(box.centerx - 401) <= 4


@pytest.mark.parametrize("card", CARDS.values(), ids=lambda card: card.slug)
def test_every_name_of_the_game_fits_in_its_place(card):
    assert card_faces.fit_name(card.name, INSPECTOR)[1] == card.name


def test_absurdly_long_name_is_cut_instead_of_overflowing():
    font, text = card_faces.fit_name("Siorvys " * 12, INSPECTOR)

    assert text.endswith("…")
    assert font.size(text)[0] <= card_faces.name_box(INSPECTOR).width


def pixels(image):
    return pygame.image.tobytes(image, "RGBA")


@pytest.mark.parametrize(
    "change", [{"cost": 8}, {"power": 4500}, {"name": "Other"}, {"text": "Draw a card."}, {"slug": "fire_qroax"}]
)
def test_face_shows_the_data_of_its_card(change):
    zrul = BY_NAME["Zrul"]

    assert pixels(card_faces.render(replace(zrul, **change), Face.FULL, 320)) != pixels(
        card_faces.render(zrul, Face.FULL, 320)
    )


def power_ink(printed, face, width):
    """Where the power is printed, faint edges and all, in the units of a card 750 wide: the pixels that change with
    the power, since every digit is as high as the others."""
    first, second = card_faces.render(printed, face, width), card_faces.render(replace(printed, power=1), face, width)
    changed = [
        (x, y)
        for y in range(width, first.get_height())
        for x in range(width)
        if first.get_at((x, y)) != second.get_at((x, y))
    ]
    xs, ys = [x for x, _ in changed], [y for _, y in changed]
    scale = 750 / width
    return (min(xs) * scale, min(ys) * scale, (max(xs) + 1) * scale, (max(ys) + 1) * scale)


# the sizes of the battle zone, the hand, the raised card of the hand and the inspector
@pytest.mark.parametrize(
    ("face", "width"),
    [
        (Face.COMPACT, 100),
        (Face.COMPACT, 140),
        (Face.COMPACT, 750),
        (Face.FULL, 156),
        (Face.FULL, 264),
        (Face.FULL, 320),
        (Face.FULL, 750),
    ],
)
@pytest.mark.parametrize("power", [8000, 500])
def test_power_lies_in_the_middle_of_its_plate_at_every_size(face, width, power):
    left, top, right, bottom = power_ink(replace(BY_NAME["Zrul"], power=power), face, width)

    # one pixel of the card, for rounding
    pixel = 750 / width
    # measured on the frames: the bright borders of the plate end at y 925 and begin again at y 1005
    assert 925 < top and bottom < 1005
    # on full cards the eye goes by the dark inside of the plate, whose bevel is thicker at the top
    middle = 968 if face is Face.FULL else 965
    assert abs((top + bottom) / 2 - middle) <= pixel / 2 + 0.5
    if face is Face.COMPACT:
        # measured on the compact frames: the plate spans x 211 to 539
        assert 211 < left and right < 539
        assert abs((left + right) / 2 - 375) <= pixel + 1


# the inspector in windows from 720 to 1440 pixels high, an enlarged card in those from 1080 up, and the whole frame;
# judged by eye, the type looks centered a little higher on the large ones
@pytest.mark.parametrize(
    ("width", "expected"),
    [
        (213, 639),
        (267, 639),
        (299, 639),
        (320, 639),
        (356, 639),
        (374, 639),
        (427, 639),
        (540, 636),
        (720, 636),
        (750, 636),
    ],
)
@pytest.mark.parametrize("name", ["Zrul", "Murriephan, The Puny"])
def test_type_lies_a_little_below_the_middle_of_its_band(name, width, expected):
    creature = BY_NAME[name]
    short, long = (card_faces.render(replace(creature, race=race), Face.FULL, width) for race in ("H", "HHHHHH"))
    band = range(round(595 * width / 750), round(680 * width / 750))
    changed = [(x, y) for y in band for x in range(width) if short.get_at((x, y)) != long.get_at((x, y))]
    # only the last capital, beyond where the shorter line ends
    right = max(x for x, _ in changed)
    ys = [y for x, y in changed if x >= right - 10 * width / 750]
    middle = (min(ys) + max(ys) + 1) / 2 * 750 / width

    # measured on the frames: the band is from y 601 to 673, and a highlight along its top makes it look lower
    assert abs(middle - expected) <= 750 / width / 2 + 0.5


def test_backs_are_the_same_whatever_the_card():
    assert card_faces.render_back(200).get_size() == (200, 280)
    assert pixels(card_faces.render_back(200)) != pixels(card_faces.render_safeguard(200, number=3))
    assert pixels(card_faces.render_safeguard(200, number=3)) != pixels(card_faces.render_safeguard(200, number=4))


# keyword tooltips


def printed_keywords(card):
    """The keywords in the card's text, without their amounts."""
    marked = [span.text for span in typesetting.parse(card.text) if span.style is typesetting.Style.KEYWORD]
    names = (name.strip() for text in marked for name in text.split("."))
    return {re.sub(r" \+?\d+$", "", name) for name in names if name}


def tooltip_names(card):
    explained = [*keywords.keywords_of(card), *keywords.named_by_auras(card)]
    return {re.sub(r" \+?\d+$", "", keyword.name) for keyword in explained}


def test_every_ability_has_a_tooltip():
    assert set(keywords.BY_ABILITY) == set(Ability)


@pytest.mark.parametrize("card", CARDS.values(), ids=lambda card: card.slug)
def test_every_keyword_printed_on_a_card_has_a_tooltip(card):
    assert tooltip_names(card) == printed_keywords(card)


def test_keywords_with_amounts_and_revive_have_tooltips_with_their_amounts():
    tough = Card(
        id=1,
        slug="earth_tough",
        name="Tough",
        type=CardType.CREATURE,
        element=Element.EARTH,
        cost=1,
        power=1000,
        race="Giant",
        text="",
        fortify=1500,
        guardbreaker=3000,
        bloodthirst=500,
        abilities=frozenset({Ability.HUNTER, Ability.RECKLESS, Ability.CIRCUIT}),
        effects=(BY_NAME["Ejzif"].effects[0],),
    )

    shown = {keyword.name: keyword.definition for keyword in keywords.keywords_of(tough)}

    assert shown["Fortify +1500"] == "+1500 power while blocking."
    expected = "Creatures whose power while blocking would be 3000 or less can't block it."
    assert shown["Guardbreaker 3000"] == expected
    assert shown["Bloodthirst +500"] == "+500 power while attacking."
    assert {"Hunter", "Reckless", "Circuit", "Revive"} <= set(shown)


def test_every_tooltip_has_its_icon():
    for keyword in [
        *keywords.BY_ABILITY.values(),
        *keywords.keywords_of(BY_NAME["Qroax"]),
        *keywords.keywords_of(BY_NAME["Ejzif"]),
    ]:
        assert assets.path(f"icons/{keyword.icon}.png")


# the power that a creature has now

PLATE = pygame.Rect(card_faces.power_plate(750))


@pytest.mark.parametrize("face", [Face.COMPACT, Face.FULL])
def test_power_that_is_not_the_printed_one_is_drawn_in_green_when_more_and_red_when_less(face):
    zrul = BY_NAME["Zrul"]
    plate = PLATE if face is Face.FULL else pygame.Rect(211, 925, 328, 80)

    def counts(power):
        image = card_faces.render(zrul, face, 750, power=power)
        patch = image.subsurface(plate.clip(image.get_rect())).copy()
        greens = reds = 0
        for x in range(patch.get_width()):
            for y in range(patch.get_height()):
                red, green, blue, alpha = patch.get_at((x, y))
                greens += alpha > 200 and green > red + 60 and green > blue + 40
                reds += alpha > 200 and red > green + 80 and red > blue + 60
        return greens, reds

    printed, more, less = counts(None), counts(4500), counts(1000)
    assert counts(zrul.power) == printed
    assert more[0] > printed[0] + 100 and more[1] <= printed[1]
    assert less[1] > printed[1] + 100 and less[0] <= printed[0]


def test_power_that_is_the_printed_one_is_drawn_exactly_as_printed():
    zrul = BY_NAME["Zrul"]

    same = card_faces.render(zrul, Face.COMPACT, 300, power=zrul.power)
    printed = card_faces.render(zrul, Face.COMPACT, 300)

    assert pygame.image.tobytes(same, "RGBA") == pygame.image.tobytes(printed, "RGBA")
    assert pygame.image.tobytes(card_faces.render(zrul, Face.COMPACT, 300, power=1), "RGBA") != pygame.image.tobytes(
        printed, "RGBA"
    )


# the keywords that a creature has now


def now(card, abilities=None, cannot_block=False):
    return [
        (shown.keyword.name, shown.granted, shown.cancelled)
        for shown in keywords.keywords_now(card, abilities, cannot_block)
    ]


def test_keywords_now_are_the_printed_ones_when_nothing_changes_them():
    hulor = BY_NAME["Hulor"]

    assert now(hulor) == [("Defender", False, False), ("Cannot Attack", False, False)]
    assert now(hulor, hulor.abilities) == now(hulor)


def test_a_keyword_that_an_aura_grants_is_marked_as_granted():
    zrul = BY_NAME["Zrul"]

    assert now(zrul, {Ability.RUSH, Ability.DEFENDER}) == [("Defender", True, False), ("Rush", False, False)]


def test_defender_that_can_not_block_is_cancelled_whether_it_is_printed_or_granted():
    hulor, zrul = BY_NAME["Hulor"], BY_NAME["Zrul"]

    assert ("Defender", False, True) in now(hulor, hulor.abilities, cannot_block=True)
    assert ("Defender", True, True) in now(zrul, {Ability.RUSH, Ability.DEFENDER}, cannot_block=True)
    # no Defender, nothing to cancel, as it could not block anyway
    assert now(zrul, zrul.abilities, cannot_block=True) == [("Rush", False, False)]


def test_a_printed_keyword_that_an_aura_takes_away_is_cancelled():
    hulor = BY_NAME["Hulor"]

    assert now(hulor, {Ability.CANNOT_ATTACK}) == [("Cannot Attack", False, False), ("Defender", False, True)]
