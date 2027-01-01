# Suggested load currents, jumpers and the board beside the rail setup

## Why

The rail setup asked for every load current by hand, ignored that solder jumpers drawn open are usually closed on the real board, and
covered the board while it was being filled in.

## Goals

- Every load gets a starting current where a safe one exists, with its origin in words.
- A suggested current can never lead to a sign-off. Only the user's click or entry confirms it.
- The user sets each jumper as it is on the real board, and supplies and loads follow.
- The board is beside the window: what is being filled in lights up, and a click on the board finds its row.

## Not goals

- Reading datasheets online: it needs a parts service or an AI key. The table of known parts is in `load_hints.py`.
- Comparing the sum of the loads with the limit of the source.

## Approaches

1. **Starting values that stay marked until confirmed (chosen).** Little typing, and the gap stays visible: the rail reads "Not signed
   off". Costs one more field in the project file (version 4, which older versions refuse instead of dropping the mark).
2. Values filled in as if entered. Least work for the user, but a low guess passes a rail that fails.
3. Only datasheet values, nothing assumed. Safe, but most parts would still be empty.

## Rules

- Known parts: the datasheet maximum. Other chips: 100 mA a supply pin. Connectors: 500 mA. LEDs: 20 mA. A whole board fitted as a part
  (a Nucleo): 500 mA a supply, and never its chip's figures. Motor drivers, amplifiers, FPGAs and the like: no number.
- Jumpers, 0R links and linear regulators carry the sum of the loads behind them; a switching converter that sum at 80 % efficiency.
- A two-pad jumper drawn open is taken as bridged, unless both sides have a supply of their own. A three-way jumper is as it is drawn;
  drawn open it is for the user to decide.
- A jumper to a whole board carries a warning: such a board can make the supply itself, and two sources on one net push current back
  into each other.
- A library's nickname is not read as a description of the part: it names the user's project as often.
- Only the rails the user worked on, or has on screen, are added; "Add all" is a second button.
