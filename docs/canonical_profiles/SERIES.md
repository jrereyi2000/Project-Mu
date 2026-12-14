# The Mu Series — publication model and story pipeline

**Status:** draft for JR's approval · 2026-12-12

What this is: the canonical profiles become the character truth for a
publishable fiction series — **one ensemble book per year, one chapter per
week, ~3,000 words a chapter** — with the phone simulator as a companion
view of the same week. The book is the primary artifact; the phone is the
second window.

## Decisions (JR, 2026-12-12)

1. **Third person.** Limited, past tense; one POV per scene.
2. **One ensemble book per year**, cutting across all three players, with
   their strands twisting and eventually overlapping.
3. **~3,000 words per chapter.** Production is scene-first: beat sheet →
   scene cards → one agent per scene → a continuity editor who merges the
   scenes into the chapter.
4. **Every recurring character gets a full bible**, including physical
   appearance — first for headshots, then for AI UGC-level avatars used in
   the phone and other story surfaces.
5. **The phone is a plugin to the story.** Texts, DMs and the feed are the
   characters' off-page life; a chapter does not have to mention them, but
   they must agree with the chapter and can seed it (a number exchanged, a
   DM arriving).

## Main cast and the character economy (JR, 2026-12-13)

**The mains are four:** Franklin, Davis, Crawford, and Whitfield when his
path crosses theirs (in 2028–29 he is a Stanford GA and stays off-page).
The chapters revolve around them and **their worlds**, not only football:
family, school, money, love, friendship, faith, city. Every chapter should
carry at least one scene or thread that is not football.

**The world is bigger than the cast list.** Each week and each book may
introduce characters who matter, and let others fall away — high-school
friends after graduation, teammates after a transfer, a girl who does not
make it to college. Nobody is kept in the story because they were once in
a scene. A character exits on the page or by absence, and the registry
records it.

**Promotion system.** Side characters start rough and grow with use:

| Tier | File | What it holds | Appearance |
|---|---|---|---|
| **-1 — Ephemeral** | none; logged in `series/NAME_INDEX.md` | a name invented for one scene; no backstory, no card | none |
| **0 — Extra** | `cast/extras/<slug>.md` | one line: name, role, one visual note | a look note only |
| **1 — Bit** | `cast/extras/<slug>.md` | 3–5 lines: voice, want, relationship | a look note, optional |
| **2 — Recurring** | `cast/<slug>.md` | 300–600 words, template-lite | full likeness block |
| **3 — Full** | `cast/<slug>.md` | 800–1,500 words, full template | full likeness + avatar |
| **Departed** | `cast/departed/<slug>.md` | the card as it stood, an exit note | kept |

**Promotion triggers:** a Tier -1 used a second time becomes **Tier 0**
first (a census row and one sentence); named and speaking in two scenes →
Bit; central to a main's arc or appearing in three chapters → Recurring;
JR asks, or the character becomes a series regular → Full. A character
with no appearance for a whole book becomes **Departed** (a return is a
new entry). Promotions
happen between scenes or chapters, never by silently inflating a card
mid-scene: if a scene needs more of a Tier 0 character than the card holds,
the writer stops and requests the promotion.

**The registry** (`cast/REGISTRY.md`) is the live list: every character,
tier, first and last appearance, status, and the promotion/exit note. It
is the source of truth for who exists in the story at any point.

## Book One — the 2028–29 year

The series starts at **Franklin's first college game week**: Monday
**28 August 2028**. The ULM–Mississippi State game is Saturday
**2 September 2028** (save-verified). Everything before that — the
childhoods, the two Trinity League title games, the recruitments — is
backstory already written in the profiles.

| Strand | Character | 2028–29 | Age | The distance |
|---|---|---|---|---|
| A | **Ka'Von Franklin** | ULM freshman: 14 games, 3,746 scrimmage yards, 40 TDs, first-team All-America, Heisman runner-up; the Myrtle Beach Bowl loss; the portal in December | 18 | **the tested** |
| B | **Trey'mane Davis** | Santa Margarita senior: the Trinity League title with Crawford; commits to Ohio State on 21 September 2028; early enrollee in January | 17→18 | **the chosen** |
| C | **George Crawford** | Santa Margarita sophomore: the title with Davis; the heir; the first recruiting circus | 15→16 | **the next** |

Book One is the last year the three are in the same "before": Davis and
Crawford are teammates; Franklin is already gone to college. The book ends
in January 2029 — Franklin's portal decision (Oregon, 9 January), Davis
enrolled at Ohio State, Crawford inheriting the school.

**Introductions.** All three appear in Chapter 1, weighted: Franklin opens
on the Monday of his first game week, Davis second on the Santa Margarita
practice field, Crawford third beside him. The first Friday is the HS
opener (1 September); the first Saturday is Franklin's college debut
(2 September). Each strand takes one to three scenes a chapter and they
braid when the characters actually touch — Davis and Crawford every day,
Franklin through calls and the group chat, all three through the season's
calendar.

**Not in sync with the live franchise.** The 2028 season comes from
`DYNASTY-TEMP` (the end-of-2028 checkpoint) and the archived snapshots;
later books come from the later checkpoints. The series is written at its
own pace and catches up to the sim as it can. Book Two is 2029–30;
the all-three-in-college year is 2031–32 and is a later book.

**Title:** TBD.

## POV rules

- Third limited, past tense; one POV per scene, never omniscient.
- A chapter may cut among the three strands; every scene is anchored to
  one character's knowledge.
- No phone-transcript dumps in prose. A text can be quoted once if it
  matters; otherwise the phone shows it.
- Knowledge limits are canon: a character cannot know a fact the chapter
  has not given them.

## The pipeline (scene-first)

```
facts (save: line, box score, depth chart)
   ↓
beat sheet (1 page per chapter: strands, scenes, each scene's want /
obstacle / turn, phone artifacts, continuity notes)
   ↓
scene cards (one per scene: POV, setting, cast, time, goal, conflict,
turn, target length, facts used, phone artifacts)
   ↓
scene drafts (one agent per scene, 600–900 words; voice brief + bibles +
facts + continuity notes)
   ↓
continuity editor (merges, writes transitions, fixes voice and continuity,
checks facts and phone consistency, produces ~3,000 words)
   ↓
chapter canon delta (canon/CH<nn>.md: every new fact, who knows it)
   ↓
JR review → canon (chapter + delta); ledger and bibles updated
```

The continuity system is specified in [`series/CANON.md`](series/CANON.md):
the bibles hold current state, the chapter delta records what a chapter
established, and `series/<year>/canon/LEDGER.md` is the index. A chapter
cannot contradict an active fact; a retcon is a new entry with `supersedes`
and JR's approval. The phone layer reads the same delta for its artifacts.

Artifacts (Book One is `series/2028/`; the example below shows the
shape for a later year):

```
docs/canonical_profiles/series/2028/
  book.md                     # Book One's shape, parts and 19 chapters
  beats/W01.md                # the chapter's beat sheet + scene cards
  scenes/W01/01-<slug>.md     # scene cards + drafts (when split)
  chapters/W01.md             # the assembled chapter
  canon/CH01.md               # what the chapter established
  canon/LEDGER.md             # the book's continuity index
```

The phone issue for the same week is generated from the same beat sheet
(`state/phone/<player>/weeks/<week>/packet.md`), not from the chapter
prose, so the two cannot drift.

**Season workflow** — live capture of the weekly facts, a retrospective
season summary, then the book — is specified in
[`series/SEASON_WORKFLOW.md`](series/SEASON_WORKFLOW.md).
**Future canon events** (the gates the timeline is heading toward — the
knee, the 8→6 switch, Apollo at USC, King George, the draft and the
convergence) are registered in [`series/FUTURE_CANON.md`](series/FUTURE_CANON.md).
**Nickname usage** (levels, audiences, the Apollo correction lore) is
in [`series/NICKNAME_USAGE.md`](series/NICKNAME_USAGE.md). **Signature celebrations** are recorded in
[`series/CELEBRATIONS.md`](series/CELEBRATIONS.md): each main's move should
correlate with the nickname, and the story-side choice comes before any
save implementation (which is unverified).

## Character truth

- **Principals** (Franklin, Davis, Crawford, Whitfield): a full bible,
  1,500–2,500 words, covering voice, want/need/fear, flaw, routines,
  relationships, knowledge limits, arc, phone persona, and appearance.
- **Recurring cast**: 400–800 words with the same spine, plus appearance.
- **One-offs**: a card (name, age, job, look, why they exist).
- **Save-generated people** (Smolik, Hecklinski, Arrington, the Oregon
  room): names, positions, ratings and classes are save facts; their
  voices and appearances are `INVENTED-DRAFT` until JR approves.

## Appearance and avatars

Every recurring character carries a **likeness block** in the bible:

- physical description (height, weight, build, face, skin, hair, eyes,
  distinguishing features, posture, wardrobe palette)
- 5–8 visual anchors that must survive every generation
- age variants per book year
- an image-generation prompt and a negative list
- the approved reference image path and approval date

**Rule:** the approved reference image is canon. A character's look is not
regenerated ad hoc; a new look is a JR decision. Headshots come first
(front, neutral, three-quarter); UGC-level avatars (expressions, outfits)
come after the headshot is approved. Assets live under
`docs/canonical_profiles/cast/assets/<slug>/`.

## What this changes in the phone layer

The weekly checkpoint's primary artifact becomes the **chapter**; the phone
issue is the companion view derived from the same beats. The phone store
remains the canonical record of texts/DMs/feed, and its facts still come
from the save. PHONE_LAYER's v3 flow keeps its shape, with the chapter
added as the story artifact and the phone as the second window.
