# Madden 27 celebrations — the full public list

**Status:** reference · 2026-12-13 · compiled from Operation Sports (standard
inputs), the EricRayweather celebration video (signatures), EA's October 21
title update, and a save probe of `CAREER-MU2026`.
**Not canon:** this is the game's menu, not our story's choices.

## Standard celebrations (any player)

Trigger the Celebration prompt after a score or big play, then:

| # | Celebration | Input |
|---|---|---|
| 1 | Upstream | RS Down |
| 2 | Classic Spike | RS Left |
| 3 | Stepback On 'Em | RS Right |
| 4 | Point At Fans / Signature | RS Up |
| 5 | Fancy Flip | RT + RS Down |
| 6 | Two Step Shuffle | RT + RS Left |
| 7 | Run Up Flex | RT + RS Right |
| 8 | Headstand | RT + RS Up |
| 9 | Wavy Hand | LT + RS Down |
| 10 | He's A Dawg | LT + RS Left |
| 11 | Shake With It | LT + RS Right |
| 12 | Reach Low Flex | LT + RS Up |
| 13 | Peek-A-Boo | LB + RS Down |
| 14 | Throw Dirt | LB + RS Left |
| 15 | Afterburners | LB + RS Right |
| 16 | Standing On Biz | LB + RS Up |
| 17 | Griddy | RB + RS Down |
| 18 | Vibes | RB + RS Left |
| 19 | Wait For It | RB + RS Right |
| 20 | Candy Karate | RB + RS Up |
| 21 | My House | LB + RB + RS Down |
| 22 | Camera Time | LB + RB + RS Left |
| 23 | Low Clap Toss | LB + RB + RS Right |
| 24 | Knock Knock | LB + RB + RS Up |
| 25 | Fake Leg Injury | LB + RB + RS Down |
| 26 | Swing For The Fences | LT + RT + RS Left |
| 27 | Shake 'Em Up | LT + RT + RS Right |
| 28 | Power Spike | LT + RT + RS Up |
| 29 | Wave Goodbye | LT + RT + Y |
| 30 | On His Head | LT + RT + B |
| 31 | This Or That (the 6-7) | LT + RT + X |
| 32 | Dusting The Rug (BTA) | LB + RB + Y |
| 33 | Ol Skool Spike | LB + RB + B |
| 34 | Through The Legs | LB + RB + A |
| 35 | 1 Leg Hop | LB + RB + X |
| 36 | 2 Fly | RB + Y |
| 37 | Blinded | RB + B |
| 38 | On The Clock | LB + Y |
| 39 | Rip It | LB + B |
| 40 | Cry Me A River | LB + A |
| 41 | Free Throw | LB + X |
| 42 | You See Me | LT + Y |
| 43 | Trolol | LT + B |
| 44 | Been Here Before | LT + A |
| 45 | I'm Eating | LT + X |
| 46 | On One | RT + Y |
| 47 | Ready For Whatever | RT + B |

The article also lists a second "Fake Leg Injury" entry; the duplicate is
the same celebration. If no signature is equipped, **RS Up** gives the
generic **point-to-the-crowd** celebration.

## Player-specific signatures

Confirmed from the EricRayweather video, EA's update, and the save. These
are triggered with **RS Up**; the game plays the player's own animation.

| Player | Team (2026) | Signature | Notes |
|---|---|---|---|
| Caleb Williams | Bears | **Iceman** | The cover celebration; save value 83 |
| Shedeur Sanders | Browns | **The Watch** | Taps the wrist, then holds the hand up; save 97 |
| Jonathan Taylor | Colts | Signature touchdown dance | — |
| Justin Jefferson | Vikings | **Fake hamstring + dance** | New signature; the Griddy is no longer his |
| Ja'Marr Chase | Bengals | **Griddy** | Still his signature |
| Puka Nacua | Rams | Signature celebration | — |
| Jaxson Dart | Giants | Signature touchdown dance | — |
| CeeDee Lamb | Cowboys | **Peek-A-Boo** | Brought over from College Football 27 |
| Lamar Jackson | Ravens | Signature dance | Save 87 |
| Patrick Mahomes | Chiefs | Jump, wipe the jersey, flex | Updated version; save 86 |
| Jameis Winston | Giants | **Eat a W** | In the game, but **not equipped as his signature**; any player can do it; save 93 |
| Cam Ward | Titans | Signature dance | In since last year; any player can do it |
| DK Metcalf | Steelers | Sign-language celebration | — |
| Amon-Ra St. Brown | Lions | Headstand | — |
| Travis Hunter | Jaguars | Signature celebration | — |
| Saquon Barkley | Eagles | Signature **running** celebration | Triggered on a breakaway run, ~20 yards out |
| Travis Kelce | Chiefs | Signature **running** celebration | — |
| Aaron Rodgers | Steelers | Four new animations | Added in the October 21 title update; save 85 |

The video's framing: "they added it for quite a few" — this is the
comprehensive public list, not an official EA manifest.

## Running celebrations

Separate from the post-score prompt: hold the celebration input on a
breakaway run (around the 20, or held near the 3-yard line) for running
variations — the anime run, high steps, through-the-legs, and teammate
interactions like rock-paper-scissors. Saquon and Kelce have signatures
here.

## What the save actually stores (correction)

The Player record has a **`PLYR_CELEBRATION`** integer, and both Madden 27
and CFB 27 carry it (Franklin reads 65 in the college save). But the field
is **a generic celebration ID, not the signature assignment**: the known
signature values are shared by many players — 83 by 94 players, 87 by 111,
85 by 185. The signature itself is a player-specific asset read by the
`SignatureCelebrationController`, not a value this field can assign to a
custom player. Editing the field can change a player's **generic**
celebration; it will not give a custom player Caleb's Iceman.

**Decision (JR, 2026-12-13): closed as infeasible.** Custom
player-specific signatures cannot be assigned through the save (or by the
field); the signature system is asset/code side. The story-side
celebrations remain, and the game will show a generic celebration. The
closest generics — **2 Fly** (two fingers), **Point At Fans** (Six),
**Swing For The Fences** (the archer) — are recorded for reference only;
**no generic assignment is written to any save** (JR, 2026-12-13).

**Reopened check (2026-12-17, desk-only; decision unchanged): the resolver
is code.** `SignatureCelebrationController` is only an exe string (postplay
game-state block, file offset `0xA0D7770`), not an EBX asset or class. The
player-to-signature mapping is a 339-row, 16-byte struct array in
`Madden27.exe` `.rdata` (file offset `0xAB09A40`, RVA `0xAB0A840`, VA
`0x14AB0A840`): `{const char* PLYR_ASSETNAME, uint32_t SignatureStyleEnum,
uint32_t pad}`. It is keyed by the exact `PLYR_ASSETNAME` string (e.g.
`WilliamsCaleb_14500` -> 310 `SIGNATURESTYLEENUM_CALEBWILLIAMS`,
`sandersShedeur_14770` -> 327 `SHEDEURSANDERS`), and the enum also exists
as EBX `antifreeze/Shared/Utility/Enumeration/SignatureStyleEnum`. The
animations are per-player EBX graphs plus RES payloads (type `0x4088BF7E`),
e.g. `antifreeze/Shared/PostPlay/Celebration/PostPlay_TD_Sig_Celeb_CWilliams_1man0.seq`,
`CWilliams_PlayerSpecific_TD_Celeb_Random_Chooser`,
`antifreeze/Shared/Signature/CalebWilliams` and
`ProxyBankDSub/CalebWilliams/CalebWilliams`. The save schema re-check
(1,931 tables, all schema attributes) found no signature column: only
`PLYR_CELEBRATION` (generic), `PLYR_STYLE` (`PlayerStyle`, all Normal) and
`PLYR_QBSTYLE` (`QBStyle` throwing motion); `ActiveSignatureData` is
X-Factor/Gamebreaker abilities, not celebrations. Therefore an
asset+table-row mod cannot add a player (the table is in the exe), a save
write cannot assign a signature, and an exe patch is the only route for a
new `PLYR_ASSETNAME` (build-pinned to `3495249`, broken by title updates).
Full detail and the four-route answer are in
[`CELEBRATIONS.md`](CELEBRATIONS.md#reopened-question-2026-12-17-desk-check-is-the-resolver-data-or-code).

**First-down celebrations (separate from signatures):** the player-named
first-down clips are legacy/orphaned in Madden 27 — there is no live
player-to-asset resolver, and the live first-down branch is generic behind
the user/star post-play celebration chooser. See
[`docs/reference/FIRST_DOWN_CELEBRATIONS.md`](../../reference/FIRST_DOWN_CELEBRATIONS.md).

## Sources

- Operation Sports, "All Celebrations in Madden 27 & How to Do Them"
  (2026-08-06) — standard inputs.
- EricRayweather, "Crazy New Celebrations in Madden 27!" (2026-08-10) —
  signature list and running celebrations.
- EA, Madden NFL 27 Title Update (2026-10-21) — Aaron Rodgers's four new
  animations.
- EA Madden Facebook (2026-08-03) — Jameis Winston's Eat a W.
- Save probe, `CAREER-MU2026` (2026-12-13) — the `PLYR_CELEBRATION` field
  and its distribution; CFB probe on `DYNASTY-TEMP` (Franklin 65).
