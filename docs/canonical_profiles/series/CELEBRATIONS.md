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
| **Franklin** | Deuce, KF2 | **Two fingers**, quick (Deuce). No separate move for KF2 — the initials and the number are the brand. | after a touchdown | proposed |
| **Davis** | Six | Holds up six fingers (three and three) and taps his chest once. Alternate: mimes rolling dice and flashes six. | after a touchdown, from 2030 | planned (gated with the nickname) |
| **Crawford** | Apollo (primary), King George (fan secondary) | **No celebration at first.** After the sports writer's Apollo/archery article, he adopts **the Archer**: draw an imaginary bow, release, follow through. Asked about it, he says only "happy coincidence." **The crown** is reserved for the night he accepts King George (MVP + Super Bowl in one season). | after a touchdown, from the Apollo era; the crown only on that night | proposed |

## Notes

- **Franklin's** is the least showy and the most collective: two fingers
  is the prompt for the stadium's long "Deeeeuuuuce" — the Deuce McBride
  at MSG model — so the move belongs to the crowd as much as to him. It
  is not a conversational name and has no alternate move.
- **Davis's** is the most theatrical because he is: six fingers is simple
  enough for a crowd to copy, and the dice-roll alternate fits the gamer
  in him. It waits until the number change and the scoring run that earn
  the name.
- **Crawford's** is an adoption, not an origin: he has no celebration
  until the Apollo article, then he leans into the public's archer reading
  with the bow move. The boxing origin stays private; "happy coincidence"
  is the only answer he gives. The crown waits for the night he accepts
  King George.
- **Story use:** a celebration can be born on the page (a player invents
  it, teammates copy it, a fan account clips it) and then become the
  nickname's visual. The phone feed can carry the clip; the chapter can
  show the first time.
- **Encoding:** if a save-writer slot exists, the college save gets
  Franklin's first; the pro save gets Davis's and Crawford's when they
  arrive. Until verified, the celebrations live in the story, not the
  save.

## Can it be done in the game? (review, 2026-12-13)

**The field exists, but it is not the signature slot.** Both Madden 27 and
CFB 27 carry a per-player **`PLYR_CELEBRATION`** integer (Madden
`CAREER-MU2026` 0–100 distinct values; CFB `DYNASTY-TEMP`, Franklin 65),
and our save tooling can edit it. But the field is a **generic celebration
ID**: the known signature values are shared by many players (83 by 94
players, 87 by 111, 85 by 185), and the signature animation is a
player-specific asset read by the game's `SignatureCelebrationController`.
Editing the field changes a player's generic celebration; it does not give
a custom player Caleb Williams' Iceman.

**The public list is in
[`MADDEN_27_CELEBRATIONS.md`](MADDEN_27_CELEBRATIONS.md)**: 47 standard
celebrations and 18 player-specific signatures (Caleb's Iceman, Shedeur's
watch, Lamar's dance, Mahomes' jump/wipe/flex, CeeDee's Peek-A-Boo,
Jameis's Eat a W, Saquon's and Kelce's running celebrations, Rodgers's
four, and the rest).

**Our moves are not in the standard list.**
- **Franklin, two fingers (Deuce):** "2 Fly" is the closest generic.
- **Davis, six fingers or dice (Six):** no six-finger or dice animation;
  "Point At Fans" is the generic fallback.
- **Crawford, the Archer:** no archery animation; "Swing For The Fences"
  is the nearest, and it is a swing, not a bow.

**What this means.** The exact moves are story-side. A custom signature is
not available through the save field, so the in-game celebration will be a
generic one unless the game itself gives the player a signature. A scratch
save test can still confirm what `PLYR_CELEBRATION` changes (pick a value,
score, press RS Up); it will not create the Iceman for a custom player.

## Open questions for JR

- Franklin is settled: Deuce and KF2, two fingers (no separate KF2 move).
- Crawford is settled: Apollo, King George, GC10; no celebration until
  the Apollo article, then the Archer; number 10. The USC teammate who
  coins Apollo is left to the weekly timeline.
- Whether Davis's dice-roll alternate or the six-finger tap is the one.
- Which closest generic celebrations we accept for Franklin (2 Fly),
  Davis (Point At Fans) and Crawford (Swing For The Fences), if any.
- Whether a scratch-save test of `PLYR_CELEBRATION` is still worth running
  to see the generic behavior, knowing it cannot assign a signature.
