# Testing positions

A position starts a match in the middle of play, without time limits and without counting for anyone's record, so that a card or a control can be tried without the turns that lead to it. The files are in `tools/positions`, and their format is described in the README ("Starting in the middle of a match").

```
tools/gpu.sh tools.duel --position NAME
uv run python -m tools.duel --list
```

In every position it is the turn of the **left** window ("you" below). The **right** window is the opponent. Safeguards are numbered as on the board.

A change that can be played comes with the positions that test it, and they are listed here. A position is never edited to hide a bug: if a rule changes, the positions that depend on it change with the rule.

## Contents

- [Attacking and blocking](#attacking-and-blocking)
- [Power and status on cards](#power-and-status-on-cards)
- [Removing, returning and reviving](#removing-returning-and-reviving)
- [Engaging and readying](#engaging-and-readying)
- [Destroyed creatures](#destroyed-creatures)
- [Winning battles and Reckless](#winning-battles-and-reckless)
- [Drawing, mana and the deck](#drawing-mana-and-the-deck)
- [Broken and added safeguards](#broken-and-added-safeguards)
- [Searching, looking and discarding](#searching-looking-and-discarding)
- [Circuits and auras](#circuits-and-auras)
- [Layout and end of the match](#layout-and-end-of-the-match)
- [Animations](#animations)

## Attacking and blocking

| Position | Tests | Do | Expect |
|---|---|---|---|
| `blocking` | Blocking against attacks on safeguards, a creature and the player | Attack each kind of target. In the right window drag a Defender onto the guard marked `Block`, or press `Don't block` | The three ready Defenders can block. Creatures that can't say why. The block takes over the attack |
| `direct_attack` | Attacking a player without safeguards | Drag an arrow from Zrul or Flux to the opponent's portrait. Right window: block with Hulor, or don't | The portraits slide in. An unblocked attack wins the match and the result is shown |
| `guardbreaker_and_fortify` | Guardbreaker, Fortify, Bloodthirst, Cannot Attack | Attack a safeguard with Goliath Breaker, then with Spark Skitterer, blocking it with Aegis Drifter. Try Bastion Cub | Only Aegis-Plate Rhino and Siorvys can block Goliath Breaker. Spark shows 2000 and the Drifter 3000 while the block is shown, 1500 again afterwards. Bastion Cub can't attack |
| `hunters` | Hunter (Magma Stalker 4500, Galewing Drake 3500) | Hold each Hunter's arrow over the ready creatures | Only engaged creatures and ready ones with less power can be reached. They stay faintly lit, the one under the arrow strongly |
| `big_attackers` | Rush, Crush, Double Breaker, Unblockable | Summon Overclock Drake and attack safeguard 1 with it. Summon Leviathan Nexus, and attack two safeguards with the one already in play | The Drake attacks at once and Flare Trap is crushed without being offered. Summoning the Nexus draws 2. The attacking Nexus breaks two past the Defender |

## Power and status on cards

| Position | Tests | Do | Expect |
|---|---|---|---|
| `power_and_status` | Changed power, cannot block, summoning sickness | Point at each creature | Higher power is green, lower is red, a creature that can't block has a red icon, and the inspector explains each |
| `live_numbers` | Numbers that follow the arrow and a held Defender | Attack with Qroax, Spark Skitterer and Magma Stalker, holding the arrow over different targets. Right window: hold a Defender over the guard. Enlarge Magma Stalker. Drag a hand card where it can't go | Bloodthirst and Fortify show while the arrow or Defender is there and go when it moves away. The enlarged card is as printed. The card that can't go there shows the forbidden grab cursor |
| `live_numbers_direct` | The same for an attack on the player | Attack the portrait with Qroax or Spark Skitterer. Right window: block with Aegis Drifter on the portrait | The numbers follow, as above |

## Removing, returning and reviving

| Position | Tests | Do | Expect |
|---|---|---|---|
| `removal_spells` | Flare Trap, Meltdown Barrage, Grave Snare, Breach Ignition | Play each spell | Only creatures within the power limit can be chosen, the rest show the forbidden cursor. Barrage keeps an arrow on the first target (right click takes it back). Breach Ignition also takes a safeguard, and says so |
| `cataclysm` | One spell with three choices | Play Cataclysm | A creature, a card of the mana zone and another creature are chosen in turn. The opponent sees the arrow before each effect |
| `spell_without_targets` | The warning for a spell that would do nothing | Play Black Plague, then Elemental Burn | A warning with `Don't ask again` |
| `revive_and_return` | Bone-Weaver Matron, Soul Reclamation, Spiral Surge | Play all three | The Matron offers creatures of cost 4 or less, Soul Reclamation any creature, and Spiral Surge returns a creature to its owner's hand |
| `lydia_with_three` | Returning two of three creatures | Summon Lydia Von Stein | Choose 2 with the counter, then `Confirm` |
| `lydia_with_one` | Fewer creatures than asked for | Summon Lydia Von Stein | The one creature is taken with `Confirm` |
| `lydia_with_none` | No creature to return | Summon Lydia Von Stein | No choice, she is just summoned |
| `mass_returns` | Several creatures returned at once | Summon June, then play Tsunami | June returns the other creatures of 3000 or less on both sides, Spark Skitterer of yours too: a ring of light spreads from June and each is lifted, turned over into its full card and sent as the ring reaches it, the nearest first. Tsunami then sweeps what is left up in a wave from left to right. Flux and Eliondrox stay for June |
| `revive_chain` | Choices in a row | Summon Ejzif, revive Ejzif, then Murriephan, then return a mana card | The graveyard tray opens and closes for each, and a choice on the board follows those in the tray |

## Engaging and readying

| Position | Tests | Do | Expect |
|---|---|---|---|
| `engage_and_ready` | Crosswind Snare, Belfry Squall, Spindle-Wind Duelist, Twin-Gale Binder | Play each. Also pick up a hand card and let it go over where it came from, then far away over a zone that refuses it, and drag Belfry Squall onto the battle zone | Only ready creatures can be engaged. Squall engages everything of 4000 or less and readies all of yours. Duelist returns to hand after attacking. A card let go flies back once, a near one in a quick hop. The spell flies from the battle zone to the graveyard without jumping back |
| `engage_from_safeguards` | The same effects from broken safeguards | Attack safeguard 4 with Zrul and, in the right window, drag Overdrive Pulse onto the battle zone. Attack the other safeguards too. With safeguard 1 shown large, click the gear | The choices are on the attacker's creatures, and the bonus lasts through your turn. A spell played free flies on to the graveyard. The settings cover the card, the ribbon and the board |
| `power_for_a_turn` | Bonuses until end of turn, cannot block, attack triggers | Play Overdrive Pulse, Cryo-Veil and Deep Scan. Press `To attack`. Hold the arrows of Ironbark Crusher and Thistledown Swarm over nothing and over a safeguard. Attack with Current Weaver. Drag Iron-Vane Weathercock to safeguard 1 and ready an engaged creature of yours | Pulse adds 1500 to all your creatures. The veiled Defender isn't offered to block. Ironbark shows 4000 over nothing and 6000 over a safeguard, Thistledown 1500 and 3000. Weaver draws after a spell. The Weathercock's line to the safeguard stays through the choice, and Zrul or Hulor can be readied, Jugguro not |

## Destroyed creatures

A destroyed creature with something to do about it keeps its place, with a skull, until that is done.

| Position | Tests | Do | Expect |
|---|---|---|---|
| `destroyed_in_turn` | The order of death effects, and dead cards that can't be chosen | Attack safeguards with Zrul and Qroax. Attack their Reliquary Gargoyle with yours and destroy Ash-Cowl Stalker. While choosing, click their dead Gargoyle | The ribbon says why the dead card can't be chosen. Your Gargoyle acts first, then theirs, then the Stalker. Each leaves after its own effect |
| `destroyed_without_arrows` | Death effects that aim at nothing on the board | Attack Jugguro with Rockoz and revive a creature. Then attack it with Crypt Gnat | Rockoz stays while the graveyard is open and leaves before the revived creature does anything. The Gnat goes to the graveyard first, then two cards from the deck are shown in the middle and land on top of it |
| `rockoz_dies` | Revive from a graveyard with cards of every cost | Attack Rockoz with Eliondrox. In the right window choose from the tray. Close and reopen a window during the choice | Cards over cost 5 are dimmed. Select, then `Confirm`, with the prompt in the tray header. Rockoz stays on the board until the revived creature is back, also after rejoining |

## Winning battles and Reckless

| Position | Tests | Do | Expect |
|---|---|---|---|
| `wins_battles` | Effects on winning a battle, as attacker and blocker | Attack engaged creatures with Pyre-Blade Duelist, Runestone Ram and Diving-Bell Ray (right window: `Don't block`). Attack Clothesline Phantom with Pyre-Blade. Let Abyssal Sentinel and the other Diving-Bell Ray block | The Duelist readies and attacks again. The Ram puts a card into mana. A winning Ray returns a creature. The Phantom can't return the readied Duelist. The Sentinel draws |
| `reckless` | Reckless | Press `To attack`, then `End turn`. Attack with Forge-Breaker Titan, and break safeguard 1 | The creatures that still have to attack shake, and `End turn` says why it waits. Defenders of 3000 or less can't block the Titan. Leyline Surge can be played from the safeguard |

## Drawing, mana and the deck

| Position | Tests | Do | Expect |
|---|---|---|---|
| `draw_and_mana_denial` | Deep Scan, Updraft Snatch, Trade-Wind Toll | Play all three | Cards are drawn. Mana of the opponent goes back to their hand, two arrows for the Toll |
| `top_of_deck` | Cards taken from the top of the deck | Play Runestone Conduit, Leyline Surge, Terra Reclamation, Grave Hound and Grave Dredge | Cards for mana or graveyard fly to the middle on both screens, then on together. Terra takes two arrows to your own mana first. Dredge can return what it just put into the graveyard |
| `empty_decks` | Both decks empty | Pass turns | Nothing is drawn, an empty deck looks empty, and the match ends in a draw after 10 turns without a battle or a safeguard leaving |

## Broken and added safeguards

| Position | Tests | Do | Expect |
|---|---|---|---|
| `safeguard_active` | The three ways of being asked about a broken safeguard | Attack safeguard 1 with Zrul, under each setting of the right window's gear | **Ask me every time** shows the card. **Only for Safeguard Active** asks for Decadence of Life and takes others at once. **Never** takes it to hand. The ribbon stays while the answer is on its way |
| `double_breaker_order` | Ordering two broken safeguards | Attack two safeguards with Rockoz. In the right window choose the order and confirm. Also close and reopen a window during the choice | Numbers on the chosen cards, each revealed in that order, and the choice survives rejoining |
| `spells_from_safeguards` | Spells played free from safeguards | Attack safeguards 1 to 3 with Zrul, Orkallion and Rockoz. Right window: play each | Flare Trap, Spiral Surge and Grave Snare take effect for free |
| `broken_safeguard_look` | A broken safeguard that waits its turn | Attack safeguards 1 and 2 with Rockoz. Right window: order 1 then 2, play Sonar Seeker | Safeguard 2 can't be picked for the look (forbidden cursor). The others can. Safeguard 2 is then shown to be taken |
| `adding_safeguards` | Canopy Bastion, Tectonic Verdict | Play both Canopy Bastions and the Verdict | Safeguards past the fifth place, face down, shown to nobody |

## Searching, looking and discarding

| Position | Tests | Do | Expect |
|---|---|---|---|
| `searching` | Overgrowth Call, Tidegrid Archivist, Archive Uplink | Play each. Close the tray and click your deck | The whole deck, what can be taken first, by cost. A card has to be taken, one of each kind for Uplink. Found cards are shown in the middle to both. The safeguards are the cards missing from the deck |
| `looking` | Sonar Seeker, Pelagic Arbiter, Canopy Bastion | Summon both Seekers and the Arbiter, look at safeguards of both sides. Point at them in both windows. Then break a known one with Zrul | Only safeguards nobody has seen can be picked. They are shown in the middle to both, then lie face down with an eye, and can be read by pointing. The Arbiter also returns a creature |
| `discarding` | Random discard | Play Hollow Whisper, attack with Dread-Wing Drake, and beat Jollish with Blight-Fang Stalker | Each discarded card is shown in the middle on both screens. Whisper also puts two cards of your deck into the graveyard |
| `looking_from_safeguards` | A look and a discard from broken safeguards | Attack safeguards 1 and 2 with Zrul and Qroax. Right window: play Sonar Seeker and Hollow Whisper | The defender looks during your turn, and you discard at random |

## Circuits and auras

A Circuit creature's mark is lit and a line joins the working ones of a side while there are two or more of them.

| Position | Tests | Do | Expect |
|---|---|---|---|
| `circuit_relays` | Granted keywords, marks and the rail | Summon the relays one at a time. Point at the creatures | Each grant appears as its relay arrives: green marks and power, listed in the inspector. All marks show, down the right edge and then the left, also on engaged cards. The opponent's lone Circuit creature is unlit |
| `circuit_broken` | Circuits that come apart | Destroy and return relays with your spells, then attack with what has Bloodthirst and Rush from them | Marks, power and the rail go with the source. A creature that attacks with granted Rush finishes its attack if it loses it |
| `circuit_summons` | Summoning effects that need a circuit | Summon Slag-Coil Runner first, then the others | Alone it does nothing and nothing is asked or warned. The later ones destroy, draw, fill the mana zone, engage and revive |
| `circuit_attacks` | Circuit effects on attacking and on destruction | Attack with Ember Node, Pulse Skimmer and Brass-Chime Starling. Lose Tectonic Node and Ossuary Wisp against Goliath Breaker | Ember grows, Pulse looks, Brass returns an engaged creature. The Node adds a safeguard, the Wisp keeps its place until the discard |
| `lords` | Auras of an element, cheaper spells | Summon each, and Hydro-Glyph Savant before the spells | The others of the element show 1000 more as soon as the lord arrives. Stormwake engages all enemies. Spells in hand show their lower cost in green |

## Layout and end of the match

| Position | Tests | Do | Expect |
|---|---|---|---|
| `crowded_board` | 12 creatures a side, 20 cards in hand, 25 mana, 9 safeguards, 40 cards in each graveyard | Point at, pick and attack in crowded zones, open the graveyards, resize the window | Everything can be reached and reads well at every size |

## Animations

Where each animation of a match can be seen played for real. The viewer (`tools/gpu.sh tools.animations`) plays each of them alone, over and over; these positions show them in play, where something may bother that the viewer doesn't show.

| Animation | Positions |
|---|---|
| A creature summoned, flashing into its card of the battle zone | any with a creature in hand, e.g. `big_attackers` |
| A card played into mana, condensing | any in the mana phase, e.g. `reckless` after the turn passes |
| A card from the top of a deck into mana, shown and condensing | `top_of_deck` |
| A spell cast, shown large and released | `removal_spells`, `mass_returns`, `power_for_a_turn` |
| An attack, block or effect's line, with the light that runs along it | `blocking`, `removal_spells` |
| The shield of a broken safeguard breaking | `safeguard_active`, `double_breaker_order`, `big_attackers` (Crush) |
| A card played free from a broken safeguard, sprung | `safeguard_active`, `spells_from_safeguards`, `engage_from_safeguards` |
| Two creatures clashing in a battle | `wins_battles`, `blocking` |
| A destroyed creature shattering into a ghost | `destroyed_in_turn`, `removal_spells` |
| A creature returned to a hand, lifted and turned over | `revive_and_return` (Spiral Surge) |
| Several returned at once, reached by a ripple; Tsunami's wave | `mass_returns` |
| A creature put into mana without being destroyed, drawn into it | `safeguard_active` (Decadence of Life) |
| Mana returned to a hand | `draw_and_mana_denial` (Trade-Wind Toll) |
| A creature revived from a graveyard, rising | `revive_and_return`, `rockoz_dies`, `revive_chain` |
| Power given or taken, with chevrons and a count | `power_for_a_turn`, `lords` |
| Creatures engaged or readied by an effect, swept | `engage_and_ready` |
| A Circuit's line, with sparks, flashes and flickering out | `circuit_relays`, `circuit_broken` |
| Cards drawn, dealt and shuffled | `searching` (shuffle), `draw_and_mana_denial` (draws) |
| A Reckless creature rocking | `reckless` |
| The portraits of a direct attack sliding in | `direct_attack` |
| A card that waits for the server, a pressed button, a refused card shaking | any; a refusal in `live_numbers` by dropping a card where it can't go |
