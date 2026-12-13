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

## Book One — the 2029–30 year

The save is at preseason 2029. Book One follows it.

| Strand | Character | 2029–30 | Age | The distance |
|---|---|---|---|---|
| A | **Ka'Von Franklin** | Oregon sophomore; the Heisman follow-up; the injury in the sophomore playoffs (Dec 2029) | 19 | **The tested** — the year the body pays for the rise |
| B | **Trey'mane Davis** | Ohio State freshman; the room, the NIL, the fame arriving at full weight | 18 | **The paid** — the year the machine meets the man |
| C | **George Crawford** | Santa Margarita **high-school junior**; the recruitment starting, the Davis shadow | 16 | **The recruited** — the year before the circus is his |

**Crawford is not a college freshman in 2029.** He commits to USC on
26 July 2030 and enrols January 2031; the only year all three are in
college is 2031–32 (Franklin's senior comeback, Davis's draft year,
Crawford's freshman year). That convergence year is a later book, earned
by the first two.

**Introductions.** All three appear in Chapter 1, weighted: Franklin opens
(the return, the new room), Davis second (the arrival, the circus),
Crawford third (the letter, the shadow, the ordinary Tuesday). Each strand
takes one to three scenes a chapter; they braid when the characters
actually touch (Davis–Crawford calls and visits; Franklin–Davis through the
draft class and the awards circuit; Crawford's recruitment touching the
schools the other two play).

**The book's spine.** Franklin's Oregon season builds to the knee in the
playoffs; Davis's freshman year is the education of a famous man; Crawford's
junior year is the last ordinary year of his life. The book ends in
January 2030 with three different silences: a rehab room, a freshman
season over, a recruitment heating up.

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
JR review → canon
```

Artifacts:

```
docs/canonical_profiles/series/2029/
  book.md                     # the book's shape and chapter list
  beats/W01.md                # the chapter's beat sheet
  scenes/W01/01-<slug>.md     # scene cards + drafts
  chapters/W01.md             # the assembled chapter
```

The phone issue for the same week is generated from the same beat sheet
(`state/phone/<player>/weeks/<week>/packet.md`), not from the chapter
prose, so the two cannot drift.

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
