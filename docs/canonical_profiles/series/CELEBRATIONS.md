# Signature celebrations — proposal

**Status:** story-side draft · 2026-12-13 · implementation in saves TBD
**Idea (JR):** every main gets a custom celebration, ideally correlated
with the nickname. Start by picking the celebration so the nickname and
the move reinforce each other; encode them into the saves later.

**Reality check:** we do not yet know whether CFB 27 or Madden 27 exposes a
per-player signature-celebration slot that a save writer can set, and
rookies may not get one. This file records the **story-side choice** now;
the technical spike (which table/field, whether a roster edit or an in-game
unlock is needed) is separate and must not be promised before it is
verified.

## The proposals

| Player | Nickname | Celebration | Trigger | Status |
|---|---|---|---|---|
| **Franklin** | Deuce (fan primary), The Hammer (media) | **Two fingers**, quick (Deuce). Alternate: one fist strikes the open palm (The Hammer); Mule variant: a shoulder shrug and a chest pat. | after a touchdown | proposed |
| **Davis** | Six | Holds up six fingers (three and three) and taps his chest once. Alternate: mimes rolling dice and flashes six. | after a touchdown, from 2030 | planned (gated with the nickname) |
| **Crawford** | King George (primary), The Marksman (media) | **The crown:** both hands raised above the head, fingers spread like a crown, then a single point. Alternate (Marksman): a calm bullseye — tap the chest, then point at the sky. | after a touchdown | proposed |

## Notes

- **Franklin's** is the least showy: two fingers is the simplest version
  and fits "Deuce"; the hammer is the physical alternate, and the Mule
  shrug is the workhorse version.
- **Davis's** is the most theatrical because he is: six fingers is simple
  enough for a crowd to copy, and the dice-roll alternate fits the gamer
  in him. It waits until the number change and the scoring run that earn
  the name.
- **Crawford's** is the most royal and the calmest: the crown is
  instantly readable in a stadium and fits "King George"; the bullseye
  alternate fits "The Marksman" if the media name wins.
- **Story use:** a celebration can be born on the page (a player invents
  it, teammates copy it, a fan account clips it) and then become the
  nickname's visual. The phone feed can carry the clip; the chapter can
  show the first time.
- **Encoding:** if a save-writer slot exists, the college save gets
  Franklin's first; the pro save gets Davis's and Crawford's when they
  arrive. Until verified, the celebrations live in the story, not the
  save.

## Open questions for JR

- Pick Franklin's primary (Deuce / The Hammer / The Mule) and confirm the move.
- Pick Crawford's primary (Blueprint / Mainframe / Textbook) and confirm
  the typing move; confirm his number (10?).
- Whether Davis's dice-roll alternate or the six-finger tap is the one.
