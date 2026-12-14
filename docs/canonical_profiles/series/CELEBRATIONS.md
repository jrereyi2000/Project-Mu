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

**The field exists.** Both saves store a per-player **`PLYR_CELEBRATION`**
integer on the `Player` record: Madden 27 (`CAREER-MU2026`, 3,325 players,
0–100 distinct values) and CFB 27 (`DYNASTY-TEMP`; Franklin reads 65). It
is editable with our save tooling. The schema does not expose the enum, so
the value-to-animation mapping is empirical.

**Madden 27 has two layers.** Standard celebrations (Upstream, Classic
Spike, Griddy, Point At Fans, 2 Fly, On The Clock, Free Throw, etc.) and
**player-specific signature celebrations** triggered with RS Up — Caleb
Williams' "Iceman" (value 83 in the save), Shedeur Sanders' watch (97),
Lamar Jackson (87), Aaron Rodgers (85). The field is the assignment.

**Our moves are not in the standard list.**
- **Franklin, two fingers (Deuce):** no confirmed two-finger celebration;
  "2 Fly" is the closest candidate and needs a test.
- **Davis, six fingers or dice (Six):** no six-finger or dice animation;
  the closest is "Point At Fans" or "2 Fly."
- **Crawford, the Archer:** no archery animation; "Swing For The Fences"
  (a swing) or "Free Throw" are the nearest, and neither is a bow.

**What this means.** The exact moves are story-side today. The save can
assign an existing celebration; it cannot create a new animation. We can
either choose the closest animation per player or leave the field alone
and let the game use its default. **Rookies** are not blocked by the field
(it exists for every player), but whether the signature prompt appears for
a custom player is a game rule, not a save rule.

**Test plan (needs the PC/Madden, one scratch save):** clone a
`CAREER-TUNE-*` save, set a generic player's `PLYR_CELEBRATION` to 83
(Iceman) and to a candidate (2 Fly / Swing For The Fences), load, score,
press RS Up, and record what plays. Repeat once in a CFB 27 scratch save
for Franklin. Until that test, do not promise an encoded move.

## Open questions for JR

- Franklin is settled: Deuce and KF2, two fingers (no separate KF2 move).
- Crawford is settled: Apollo, King George, GC10; no celebration until
  the Apollo article, then the Archer; number 10. The USC teammate who
  coins Apollo is left to the weekly timeline.
- Whether Davis's dice-roll alternate or the six-finger tap is the one.
- Who runs the `PLYR_CELEBRATION` test on a scratch Madden/CFB save, and
  which closest animations we accept if the exact moves do not exist.
