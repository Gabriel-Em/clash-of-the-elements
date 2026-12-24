# Clash of the Elements, a 2D Online Trading Card Game

A two-player online card game inspired by an old TCG called **Duel Masters** that people used to play with physical cards. Build a deck of **creatures** and **spells**, break your opponent's **safeguards**, and attack one more time to win.

It is a Python remake of [Clash of the Elements](https://github.com/Gabriel-Em/Clash-of-the-Elements___Online-2D-TCG), my degree project, which was written in C# with WPF.

> **Status:** in development. The game can be played from start to finish, on one computer or over an encrypted connection.

![Login screen with a fan of cards](docs/screenshots/login.png)

![Collection screen, where decks are built](docs/screenshots/collection.png)

# About this remake

The turn structure and the first 26 cards come from the original, ten of the cards with revised texts. 74 new cards have joined them, for 100 in all. The code is new: a `pygame` client and a server that talk over WebSockets. The main differences are:

- **The server runs the rules.** In the original, each client worked out the results itself. Here the server checks every move and sends each player only what they are allowed to see.
- **Cards do what they say.** Effects follow the card texts, so "creature" never includes spells. Effects that have a valid card must be used.
- **Everything happens on the board.** Cards are dragged into the mana and battle zones, an attack is an arrow from a creature to what it attacks, a Defender is dragged onto what is attacked to block, and the cards for an effect are clicked, instead of buttons and separate windows.
- **Disconnecting doesn't break a match.** It pauses for up to a minute, then goes on, and the player can still come back.
- **An empty deck no longer crashes the game**, and a match that gets stuck without cards to draw ends in a draw.
- **Rooms** have their own screen with deck choice and chat, which continues during the match.
- **New interface, artwork and animations.** Cards are drawn from their artwork, frame and data, sharp at every window size, and everything that happens in a match is shown as it happens, see [What the match shows](#what-the-match-shows).
- **Safer accounts and connections**: salted password hashes, a "Remember me" that doesn't store the password, and optional encryption for playing over the internet.
- **Simpler to run**: the data is in one SQLite file, and the client can be packaged for Windows so that players don't have to install anything.

# Gameplay and Rules

## Goal

Each player starts the match protected by **5 safeguards**, which are face-down cards. Use your creatures and spells to break all of your opponent's safeguards, then land one more attack on your opponent to win.

## Key Terms

| Term | Meaning |
|---|---|
| Element | Every card belongs to one of five elements: **Air**, **Earth**, **Ether**, **Fire** or **Water** |
| Safeguards | Face-down cards that protect a player. A broken safeguard goes to its owner's hand |
| Battle zone | Where creatures are played and fight |
| Mana zone | Your resource pool, built from cards in your hand |
| Graveyard | Where destroyed creatures and used spells go. Both graveyards can be viewed at any time |
| Engaged | A card that has been used: spent mana, or a creature that attacked or blocked. It is turned sideways and becomes ready again at the start of its owner's next turn |
| Summoning sickness | A creature can't attack on the turn it is played |

## Cards

There are two card types:

- **Creatures** stay in the battle zone and have **Power**, which decides who wins a battle.
- **Spells** have a one-time effect and then go to the graveyard.

Every card has an **element**, a **cost**, and may have one or more [abilities](#card-abilities).

## Deck Building

- A deck needs exactly **40 cards** to be played. Unfinished decks can be saved.
- You can include up to **4 copies** of the same card.
- An account can have up to **50 decks**.

## Starting a Match

1. One player creates a room and another joins it. Both choose a deck and set themselves as ready.
2. A random player is chosen to go first.
3. Both decks are shuffled.
4. Each player puts the top **5** cards of their deck face down as their safeguards.
5. Each player draws the next **5** cards as their opening hand.

## Turn Structure

Each turn goes through these phases in order. You can't go back to an earlier phase.

```
Start of turn ─► Mana phase ─► Summon phase ─► Attack phase ─► End of turn
```

### 1. Start of Turn

- All your engaged mana and creatures become ready again.
- Your creatures lose summoning sickness.
- You draw a card.

The player who goes first skips this step on their first turn, so **they don't draw on turn 1**.

### 2. Mana Phase

- You may put **one** card from your hand into your mana zone. Any card can be used as mana.
- This is optional, and you can skip straight to the Summon phase, also by playing a card right away.

### 3. Summon Phase

- Play as many cards from your hand as you can pay for (see [Mana and Costs](#mana-and-costs)).
- Creatures enter the battle zone with summoning sickness.
- Spells take effect immediately and go to the graveyard as soon as they have resolved.

![Putting a card into the mana zone, then summoning Zrul with Water, Fire and Air mana](docs/screenshots/summon.gif)

### 4. Attack Phase

Each of your creatures without summoning sickness may attack **once** per turn. Attacking engages the creature. For each attack, choose one:

- **Attack safeguards:** break one of your opponent's safeguards (some creatures break 2 at once). You choose which ones.
- **Attack a creature:** battle one of your opponent's **engaged** creatures. Ready creatures can't be attacked.
- **Attack the opponent:** only possible once your opponent has **no safeguards left**. If the attack isn't blocked, you win.

Some creatures have effects that happen whenever they attack. These take effect before your opponent can block.

An attack can also start during the Mana or Summon phase. The phases in between are then skipped.

#### Breaking safeguards

A broken safeguard goes into its owner's hand. If several break at once, the defending player chooses the order they are revealed in. If a broken card has **Safeguard Active**, its owner can instead play it immediately **for free**, even though it's the opponent's turn. Playing it is never required.

![A safeguard is broken and goes to its owner's hand](docs/screenshots/break_safeguard.gif)

![Decadence of Life is revealed from a broken safeguard, played for free, and sends the attacker to its owner's mana zone](docs/screenshots/safeguard_active.gif)

#### Blocking

When one of your creatures or safeguards, or you yourself, are attacked, you may block with one of your ready creatures that has **Defender**. The blocker battles the attacker instead, and blocking engages it. Some creatures can't be blocked.

![Hulor, a Defender, blocks an attack on a safeguard and wins the battle](docs/screenshots/block.gif)

### 5. End of Turn

Your opponent's turn begins. There is no hand size limit.

## Mana and Costs

To play a card with cost **N**, engage **N** cards in your mana zone. **At least one** of them must be the same element as the card you're playing; the rest can be any element.

*Example: a Fire card with cost 5 needs 5 ready mana cards, at least one of them Fire (e.g. 1 Fire + 4 Water).*

Mana cards stay in your mana zone unless an effect moves them.

## Elements

Elements have no strengths or weaknesses against each other, so a battle only compares Power. An element only matters when paying costs: you need mana of a card's element to play it.

## Battles

- The creature with **higher Power wins**, and the loser is destroyed.
- On a **tie**, both creatures are destroyed.
- Power bonuses from **Bloodthirst** only apply while the creature is attacking, and those from **Fortify** only while it is blocking.
- Some creatures change how a battle ends. For example, Araneidae always takes the other creature down with it.

A destroyed creature goes to its owner's graveyard, unless an effect sends it somewhere else.

![Zrul attacks an engaged Qroax, wins with 3000 against 2000 power, and Qroax goes to the graveyard](docs/screenshots/battle.gif)

## Card Abilities

| Ability | Effect |
|---|---|
| Defender | It can block attacks while it is ready |
| Bloodthirst | Extra Power while attacking |
| Fortify | Extra Power while blocking |
| Rush | It can attack the turn it is summoned |
| Cannot Attack | It can never attack |
| Warden | It can only attack creatures |
| Unblockable | Its attacks can't be blocked |
| Double Breaker | It breaks two safeguards with one attack |
| Crush | Safeguards that it breaks go to the graveyard instead of the hand |
| Bane | When it battles, both creatures are destroyed |
| Rebound | After it attacks, it returns to its owner's hand |
| Safeguard Active | It can be played for free when it is a broken safeguard |
| Revive | A creature comes back from the graveyard into the battle zone for free, as if summoned |
| Hunter | It can attack ready enemy creatures with lower power |
| Guardbreaker | Creatures whose power while blocking would be the number or less can't block it |
| Reckless | It must attack each turn if it can |
| Circuit | Its text only works while you control another Circuit creature |

Many cards also have their own effects, such as drawing cards, destroying creatures or returning cards to their owner's hand when they are played, or effects that happen whenever the creature attacks. Each card's text describes exactly what it does, and pointing at a card in a match shows what its abilities mean.

### Choosing cards for an effect

- If an effect asks for cards and valid ones exist, you **must** choose as many as it asks for, or all of them if there are fewer. You can't do anything else in the match until you have.
- If no valid card exists, that effect is skipped. The card itself is still played.
- An effect that says "creature" can only choose creatures, never spells.
- A creature that another card puts into the battle zone counts as summoned, so its own effects happen too. For example, if Ejzif brings back Murriephan, you must return a card from your mana zone to your hand.
- A **search** shows you your whole deck, what can be taken first. You must take a card of each kind that it asks for, as long as the deck has one, and the deck is shuffled once the effect is over. What is found and revealed is shown to both players.
- A **look** picks face-down safeguards that nobody has looked at yet. Both players see them, and from then on they lie face down with an eye on them, and either player reads them by pointing at them.

![Black Plague is played, and one of the opponent's creatures is chosen on the board](docs/screenshots/card_effect.gif)

## Winning the Game

You win when:

- one of your creatures makes an **unblocked attack on an opponent who has no safeguards**, or
- your opponent **surrenders**.

![The opponent has no safeguards left, and an attack on them wins the match](docs/screenshots/win.gif)

Running out of cards in your deck doesn't make you lose. Anything that would make you draw is skipped, and the match goes on.

The match is a **draw** when both decks are empty and **10 turns in a row** (5 for each player) pass without a battle or a safeguard leaving. Any battle and any safeguard that leaves starts the count again. A draw doesn't count as a win or a loss.

### Time Limits

Each turn lasts up to **90 seconds**. A choice during the other player's turn, such as blocking, has **20 seconds**, and the active player's time stops meanwhile. Animations don't use up time.

When time runs out, the game does as little as possible:

| Time runs out during | What happens |
|---|---|
| Your turn | It ends. A choice that was still open is made as below |
| Blocking | You don't block, even if you lose by it |
| Looking at a broken safeguard | It goes to your hand |
| Ordering broken safeguards | They are revealed in the order of their numbers |
| Choosing cards for an effect | Random valid cards are chosen |
| Searching your deck | A random card of each kind asked for is taken |
| Your turn, with a Reckless creature that can still attack | It attacks something at random first |

Running out of time never loses a match by itself, however often it happens.

### Disconnecting

- Each player has **60 seconds for the whole match** during which the match pauses while they are disconnected. Coming back doesn't refill them.
- When they are used up, the match goes on and the player's time drops to **10 seconds** for a turn and **3 seconds** for a choice. If less was left, it stays as it was. Their turns and choices stay this short until they are back, with the same automatic actions, so the opponent can play to win.
- A player who logs in again can rejoin for as long as the match lasts, and finds it as it is by then.
- If both players are gone and have used up their pauses, the match ends without a result.
- If the server has an error when a player's time runs out, the match also ends without a result.

# Controls

| Where | Mouse | What it does |
|---|---|---|
| Collection | Left click on a card or a deck entry | Adds a copy to the deck |
| Collection | Right click on a card or a deck entry | Removes a copy from the deck |
| Collection | Mouse wheel | Turns the pages, or scrolls the list under the mouse |
| Match | Point at a card | Shows it large, with what its keywords mean and its current state |
| Match | Drag a card from the hand to your mana zone | Puts it into mana, during the Mana phase |
| Match | Drag a card from the hand to your battle zone | Plays it. During the Mana phase this also skips putting a card into mana, after asking |
| Match | Left click on a card of the hand, then on a zone | The same as dragging it there |
| Match | Left click on your mana | Selects what pays for the next card, or deselects it |
| Match | Drag an arrow from one of your creatures to what it attacks | Attacks an engaged creature, a safeguard, or, once they have no safeguards left, your opponent: their portrait slides in from the top as soon as you hold a creature that can attack them, and the arrow is let go on it. During the Mana or Summon phase this also skips the phases before the attack, after asking |
| Match | Left click on one of your creatures, then on what it attacks | The same as dragging the arrow |
| Match | Drag a Defender onto what is attacked, marked **Block** | Blocks, when your opponent attacks and you are asked: onto the attacked safeguard, either of two, the attacked creature, or your portrait for an attack on you, which slides in while your hand slides away. Left click on the Defender, then on the mark, does the same |
| Match | Left click on a card for an effect | Chooses it: at once when the effect takes one card of the board. When it takes several, an arrow stays on each card clicked while another follows the mouse, and the last click sends them all. Right click or Escape takes back the last arrow. Cards of a graveyard are chosen with Confirm, next to Close above the graveyards, which says how many are chosen. An arrow can also be dragged from the card whose effect it is. Cards that can be chosen glow faintly, chosen ones glow gold, those that can't be chosen are dimmed, and the cursor over them is forbidden |
| Match | Drag the broken safeguard that is shown large beside the banner onto your hand, or, if it has Safeguard Active, onto the battle zone | Takes it to your hand, or plays it for free; clicking it and then the place does the same, and the buttons on the right do too |
| Match | Right click or Escape while holding a card or an arrow | Puts it back. With two arrows, takes back the first |
| Match | Escape | Closes the graveyards, or deselects your mana |
| Any | F11 | Switches between the window and borderless fullscreen |
| Match | Hold the right button on a card | Enlarges it |
| Match | Left click on a graveyard | Shows both graveyards |

While you hold a card, the zones that it can go to light up, along with the mana that would pay for it. Without mana that you selected yourself, the game chooses it, and tries to leave the other cards of your hand payable. A card that can't go where it was let go, and one that is let go anywhere else or taken back with a right click or Escape, flies back to where it lies, and the banner in the middle says why when there is a reason. Otherwise that banner only appears when there is something to say or to choose.

While you hold an arrow, only the attacker and what it can reach stay lit, faintly, everything else is dimmed, and the cursor over it is forbidden. The arrow follows the mouse wherever it goes, and what letting go would attack lights up under it. Pointing it at a creature shows both powers and which of them the battle would destroy, and pointing it at something that can't be attacked says why when you let go. A Double Breaker breaks two safeguards: its first arrow stays where it was let go, and a second one follows the mouse to the other. When you are attacked, the arrow of the attack stays on the board, the Defenders that can block glow, and **Block** marks what is attacked; holding a Defender over the mark makes the Defender, the attacker and what would be saved glow green, bends the arrow of the attack onto the Defender, says in the banner that letting go blocks, and shows what the battle would do. A Defender on either of two attacked safeguards blocks the whole attack. Let go there, the Defender flies back to its place and blocks from there, while the guard and the arrow of the attack stay. A Defender let go anywhere else flies back and the decision stays open. A broken safeguard that you look at turns face up as it grows from where it lay to its place beside the banner.

The button that passes is always at the same place on the right and says what it does: **Skip mana**, **To attack**, **End turn**. The gear at the bottom right opens the settings. With **Auto-advance** on, the Mana and Summon phases pass by themselves once there is nothing left to do in them. The Attack phase never does, so a turn only ends when you end it or its time runs out. What happens to your broken safeguards is one of three choices. **Ask me every time**, the default, asks about each one. **Ask only for Safeguard Active** sends a safeguard that couldn't be played to your hand at once and only asks about one that could; your opponent can then tell when you have one, which the game says before the choice is made. **Never ask me** sends every one to your hand, also one with Safeguard Active, and several broken at once go in the order of their numbers. **Reduced motion** takes away what flies and flashes: a card that changes its zone, or its row in the mana zone, fades out where it was and in where it goes, a card that changes its face fades into the new one, and the effects of light, the lifting and the rocking are left out. Cards that make room still slide, engaged and readied cards still turn, and a creature that has to attack still glows red. **Fast animations** shows everything that happens faster; the clock still allows the full time, so nobody loses any. The settings are kept in `preferences.json` in the current folder. The panel also switches the question before an attack that skips a phase on again after **Don't ask again**.

In the chat of a match your name is cyan and your opponent's gold. The mouse wheel scrolls it row by row, and a click on a message copies its text. In its text field a click puts the cursor between two letters, dragging selects, a double click selects a word, and Ctrl+C, Ctrl+X, Ctrl+V and Ctrl+A copy, cut, paste and select everything. A line of light divides the two sides of the board, on every arena. Creatures in the battle zone show the power that they have now, an attacker with Bloodthirst and a blocker with Fortify as soon as the arrow is over what it can reach or the Defender over the mark, in green when it is more than is printed and in red when it is less, and the icons of the abilities that they have now along their right edge; a Defender that can't block shows the shield crossed in red in the place of its own icon, and one that an effect gives Defender is shown in green. The inspector lists what lasts under the title Aura, in green when it helps and in red when it harms, and shows a cancelled Defender struck through. Two more marks can appear on them: a **moon** means that it can't attack this turn, and a **crystal with a skull** means that it goes to its owner's mana zone when it is destroyed.

## What the match shows

Every change on the board is shown as it happens, for both players, and the clock waits for it.

- **A summoned creature** flies from the hand as a full card, and where it lands a flare of its element's colour hides its change into the card of the battle zone, with a pillar of light, a ring and its element's particles: embers, drops, leaves, swirls of air or wisps. It settles with one small bounce.
- **A card played into mana** condenses into its mana card as its element's particles spiral into it. Yours does so where you let go of it, or over your mana if you clicked it there, and then goes small into its place, while the other mana makes room. Your opponent's stops in front of their mana first, so that you can read what they gave up. A card that goes into mana from the top of a deck is shown in the middle of the board and read while nothing else moves, then condenses there.
- **A destroyed creature** cracks and breaks into shards, leaving a dark ghost of the card that becomes solid on its way to the graveyard, where cards are shown as they are printed.
- **A creature returned to a hand** lifts off the board, leaving its shadow there, and turns over like a card into its full card while its element's particles whirl around it. When a card returns several at once, a ring of light spreads from that card and reaches the nearest first. Tsunami sweeps them up in a wave. A creature put into mana without being destroyed lifts off and is drawn into its mana card.
- **An attack, a block, or cards chosen for an effect** are lines on the board. One that you drew stays whole when you let go, light runs along it and it flashes where it lands. One that your opponent drew grows and flashes as it reaches its end. While your opponent decides whether to block, light keeps running along your attack, the banner says what they are deciding, and their name glows.
- **Cards drawn or dealt** lift off the deck, turn face up early and fly in a slight bow, and **a shuffled deck** splits in two and riffles back together.
- **A spell** rises large over the middle of the board with rays of its element behind it, so that both players read it, then its energy streams to what it affects, or bursts all round when that is still to be chosen, and the emptied card lies in the battle zone until it has resolved.
- **A broken safeguard**'s shield of light cracks and bursts into shards before its owner is asked about it. A card played free from it with Safeguard Active bursts with rays inside a turning ring of runes first.
- **A revived creature** rises out of its graveyard in a pale light, with wisps, before it flies to the battle zone.
- **Two creatures that battle** lunge at each other, meet in the middle with a slash and both powers flashing, and spring back before the loser is destroyed.
- **Power given or taken** shows as chevrons rising in green or falling in red over each creature, one after the other, while its number counts to the new one.
- **Creatures that an effect engages or readies** are swept by a streak of the effect's element, and each turns as it is reached.
- **Mana returned to a hand** lifts off and turns over into its full card before it goes.
- **The line of the Circuits** throws sparks at its end while it grows, flashes each mark that it reaches, and flickers out where a Circuit stops working.
- **A Reckless creature** that still has to attack rocks and glows red every few seconds.
- **Your own moves:** a card that you let go to play pulses while the server answers, a button flashes when you press it, and a card that can't go where you let it go shakes red before it flies back.

# Building and running

#### Prerequisites
- Python 3.14 or newer

#### Installing

With [uv](https://docs.astral.sh/uv/):
```
uv sync
```

Or with pip:
```
python3.14 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

#### Running the server
```
uv run python -m clash.server
```
It listens on this computer only, and keeps accounts and decks in `clash.sqlite3` in the current folder. Use `--help` to see how to change that.

To play against yourself, create two test accounts, each with three complete decks: *Blitz*, fast creatures of Air and Fire with mana denial and removal, *Fire and Water*, which draws cards, sweeps the board with Gulgurd, June and Tsunami, and wears the safeguards down with Orkallion, which can't be blocked, and *Fortress*, which holds the board with Defenders of Fire and Earth and brings creatures back with Ejzif and Rockoz:
```
uv run python -m clash.server.create_test_accounts
```
Their usernames are `player_one` and `player_two`, and both have the password `password`. If the accounts exist already, only missing decks are added. Don't create them for a server that other people can reach.

#### Running the client
```
uv run python -m clash.client
```
It connects to a server on this computer, unless there is a [settings file](#connecting-to-a-server). Start it twice to play against yourself with the two test accounts.

With **Remember me** ticked, the next start only needs a click on Log in. The login is kept in `remembered_login.json` in the current folder, without the password: the file contains a token that works only for this server. Don't share it, because whoever has it can log in. To forget the login, untick the box and log in once.

Some questions, such as whether to skip putting a card into mana or to play a spell that has nothing to target, have a **Don't ask again** box. What is hidden is kept in `hidden_notices.json` in the current folder; deleting the file shows every question again.

Under WSL, start it with `tools/gpu.sh clash.client` to draw with the graphics card, see [Checking the graphics](#checking-the-graphics).

With pip, activate the environment and leave out `uv run` in all these commands.

## Playing over the internet

One computer runs the server, and everybody connects to it. The server and all clients must have the same version of the game, and the client says which of them needs an update if they differ.

So that nobody can flood the others, the server takes at most 5 chat messages in 5 seconds and 10 logins a minute from an account and 20 requests a second on a connection, and closes a connection that sends more than 100 in a second.

#### Hosting a server

1. Create a certificate, which encrypts the connections. `openssl` is part of most Linux systems and of Git for Windows:
   ```
   openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 -subj "/CN=Clash of the Elements" -keyout server.key -out server.crt
   ```
   In Git Bash, write `"//CN=Clash of the Elements"`. Every player needs `server.crt`. Never give `server.key` to anybody.
2. Start the server with it, for connections from everywhere, and with a database that has no test accounts:
   ```
   uv run python -m clash.server --host 0.0.0.0 --certificate server.crt --key server.key --database online.sqlite3
   ```
   The server keeps a copy of the database of each of the last 14 days on which it ran, in the folder `backups` next to the database, or in the one given with `--backups`. The first copy of a day is made before the server opens the database, so it shows it as it was before an update. To go back to a copy, stop the server and put the copy in the place of the database. A copy on the same disk doesn't help if the disk fails, so copy the folder somewhere else now and then.
3. Allow incoming TCP connections to port 8765 in the firewall of the computer.
4. In the router, forward TCP port 8765 to the computer. Players connect to the public address of the router. This doesn't work if the internet provider shares one public address between several customers.

Under WSL 2 with its default network, Windows also has to pass connections on to Linux. In PowerShell as administrator, with the address that `hostname -I` shows first in WSL, which can change when WSL restarts:
```
netsh interface portproxy add v4tov4 listenaddress=0.0.0.0 listenport=8765 connectaddress=<WSL address> connectport=8765
```
To undo it: `netsh interface portproxy delete v4tov4 listenaddress=0.0.0.0 listenport=8765`. Running the server directly in Windows doesn't need this.

#### Connecting to a server

The client reads `client_settings.toml` in the current folder:
```toml
server = "wss://203.0.113.5:8765"
certificate = "server.crt"
```
- `server` is the address. `wss://` is encrypted, `ws://` is not.
- `certificate` is the file from the host, relative to the settings file. The client then trusts only the server with this certificate, whatever its address is. Leave it out for a server whose certificate comes from a known authority.

Without the file, the client connects to this computer. `--server` with an address replaces the whole file.

#### Packaging the client for Windows

This creates `dist/clash-of-the-elements-windows.zip`, for 64-bit Windows, on any system that has `uv`:
```
uv run python -m tools.package_windows_client --server wss://203.0.113.5:8765 --certificate server.crt
```
It includes the images and fonts. Players unpack it and start `Clash of the Elements.bat`. They don't have to install anything, and the address and the certificate are already set. If something goes wrong, `client.log` in the same folder says why.

## Development

#### Checking the graphics

The client draws with the graphics card. This measures whether a busy match runs at 60 frames per second in three window sizes:
```
uv run python -m clash.client.render_check
```
In the folder `program` of the Windows package, the same is `python.exe -m clash.client.render_check`.

WSL draws with the processor unless it is told otherwise, which is too slow for large windows. `tools/gpu.sh` uses the graphics card there. It takes what would follow `uv run python -m`, so any module of the project runs with it, and the windows that `tools.duel` starts use the card too:
```
tools/gpu.sh clash.client
tools/gpu.sh clash.client.render_check
tools/gpu.sh tools.duel Deaths Blocking
tools/gpu.sh tools.duel --position live_numbers
tools/gpu.sh tools.gallery
```
On other systems it changes nothing, and the client packaged for Windows uses the graphics card by itself.

#### Running the tests
```
uv run pytest
```
The tests don't open a window, so they also run on a machine without a screen.

A whole run takes about 10 minutes in one process. `tools.run_tests` runs the tests in several processes at once:
```
uv run python -m tools.run_tests              all the tests in 4 processes, about 4 minutes
uv run python -m tools.run_tests --shards 6   in 6 processes
uv run python -m tools.run_tests --quick      without the tests marked slow, for the time spent working
uv run python -m tools.run_tests --rules      the tests that need no window, under a minute
uv run python -m tools.run_tests -k flies_back   only the tests that match, in seconds
uv run python -m tools.run_tests --check      whether the files have passed all the tests as they are now
```
The first failure stops the run, and the tests that failed are run alone first the next time, so that a red run says so within a second or two once it has been seen. `--keep-going` lets every process finish, to see all the failures at once. A run of all the tests that passes remembers the files it tested in `.tested_tree`, and `--check` says whether they are still the same. Runs of some of the tests never change it. Each process takes up to 3 GB under the memory guard below, so use fewer when the machine has little free.

The tests also run [Ruff](https://docs.astral.sh/ruff/), which looks for likely mistakes, and [mypy](https://mypy-lang.org), which checks the types. To run them alone:
```
uv run ruff check
uv run mypy
```
Some modules aren't type checked yet. `pyproject.toml` lists them.

A run takes about 1.6 GB. So that test runs never fill the memory of the computer, also when several go on at once, a run doesn't start without 3 GB free on top of 2 GB kept for everything else, and stops at once (exit code 3, with the reason) when it holds more than 3 GB or less than 2 GB is left free. This reads `/proc`, so it works on Linux and WSL.

#### Judging the look

The gallery shows every card of `docs/cards.md` at every size, and boards in every state. The arrow keys turn the pages:
```
uv run python -m tools.gallery
```
With `--save` and a folder, it saves the pages as images in three window sizes instead.

Motion is judged in a viewer that plays one animation of a match over and over on the game's own screen, with keys to show the other player's screen, to pause, step through it, slow it down and switch fast animations and reduced motion. The keys are listed on its screen:
```
tools/gpu.sh tools.animations
```
With `--frame-check`, it draws the busiest board with a screenful of particles at 1440p instead, and reports how long the frames take.

Each artwork is cropped around a point of its own, kept in `clash/client/focal_points.json`. This tool sets it while showing the card at every size, with the arrow keys or the mouse:
```
uv run python -m tools.focal_points
```

Mouse cursors are drawn from `assets/cursors/cursor_<name>.png`. `assets/cursors/cursors.json` describes each one, with its size, look and hotspot. A missing file is replaced by the default cursor, and without that by the system's.

#### Trying out cards

`clash/cards/testing_decks.json` holds decks that put effects next to what triggers, stops or changes them. With `--scenario` and two of their names, the server deals every match from those decks in a fixed order. The five safeguards are every card with Safeguard Active and then the most expensive cards; after them come two copies of each card at a time, the cheapest first, then round again. The owner of the room begins:
```
uv run python -m clash.server --scenario Deaths Blocking
```

To skip logging in and meeting in a room, the duel starts such a server together with two windows, side by side, whose players are already in a match: PlayerOne with the first deck on the left, who begins, and PlayerTwo with the second on the right. The server's accounts are thrown away afterwards. Closing either window, or Ctrl+C in the terminal, ends all of it:
```
uv run python -m tools.duel Deaths Blocking
```
Under WSL, `tools/gpu.sh tools.duel Deaths Blocking` draws both windows with the graphics card, see [Checking the graphics](#checking-the-graphics).

#### Starting in the middle of a match

A position is a match that starts in the middle of play, for trying a card out without playing the turns that lead to it. Each is a file of `tools/positions`, written by card name: what each player has in the hand, the mana, the battle zone, the safeguards, the graveyard and the deck, which cards are engaged or summoning sick, which creatures have more or less power or can't block, whose turn it is, and in which phase. What isn't said is filled in: the zones that are empty at the start stay empty, the safeguards are five filler cards, and the deck is twenty, so that nobody runs out of cards. `"deck": []` or `"safeguards": []` leaves them empty. The top of the file `clash/rules/position.py` shows the format, and a file that can't be played says where and why.

```
uv run python -m tools.duel --list
uv run python -m tools.duel --position rockoz_dies
```

The duel starts the server and the two windows as above. A match from a position has no time limit, and it counts for nobody's record. Only whoever starts the server can ask for one, with `--position FILE` of `python -m clash.server`, and only on this computer: the server refuses any other address, there is no message with which a player could ask for a position, and the position files aren't part of what the players get.

#### Changing dependencies

Dependencies are declared in `pyproject.toml`. After changing them, regenerate `requirements.txt`:
```
uv export --no-hashes --no-annotate -o requirements.txt
```

# Contributing
Pull requests are welcome. For major changes, please open an issue first to discuss what you would like to change.

# Contact
Feel free to contact me via email - gabriel.pop@yandex.com

# License
- **[MIT license](http://opensource.org/licenses/mit-license.php)**
