# ULM 2028 — the freshman-year census (pilot)

**Status:** pilot roster · 2026-12-14 · for JR's approval
**Source:** the **67-man ULM roster** in `DYNASTY-TEMP` (the end-of-2028
checkpoint) with the fourteen 2028 box scores, plus invented dorm, class
and orbit seeds (`INVENTED-DRAFT`). **This is the pilot for the whole
college-cast model: if it works, the schema is copied to Oregon and Ohio
State 2029 and scaled up for USC 2031.**

## Why ULM 2028 is the right pilot

- **The team is real save data:** 67 names, positions, classes, OVR and
  jersey numbers; **51 of the 67** have a 2028 box row, so the
  active/bench split is measured, not guessed.
- **The season is finished and the outlines exist:** W1–W3 are written,
  W4 is next, and the weekly summaries are the source.
- **It is the smallest world,** so the schema can be tested before it is
  repeated at Oregon (bigger), Ohio State (bigger) and USC (biggest).

## The size question (for JR)

ULM is **~150**; Oregon **~200**; Ohio State **~220**; USC **~250**. It is
not a quota and not only school size. Four things set the size:

1. **Institutional size** — ULM is a regional campus of roughly 8,000;
   Oregon and USC are around 20,000–25,000; Ohio State is a 60,000-person
   city with a football team. A freshman meets more distinct people at a
   bigger school.
2. **Roster size** — ULM's save roster is 67; the power-four rosters are
   85-plus, and the travel party and staff are bigger.
3. **Social geography** — ULM is a small-town, commuter-heavy campus where
   the same faces recur; USC and Ohio State are anonymous and sprawling,
   so the POV runs into more strangers in a week.
4. **Story density** — the ULM season is a fishbowl (the whole town knows
   him); the power-four years are louder, with more media and more orbit.

The **page budget does not scale**: ~8–12 named people per chapter, 2–3
new names per chapter, ~35–45 distinct names a season. The extra names are
background, not promises. The census can grow; the chapter cannot.

## The rule

- **Tier 0:** a name, a bucket, a place, one line at most. No bible, no
  backstory, no appearance.
- **Promotion is earned by use:** a seed who recurs in the weekly outlines
  moves to Tier 1/2 and only then gets a bible and a likeness request.
- **Appearances are JR's.** Nothing here describes a face.
- **Names are placeholders** until they appear; a name not yet on the page
  is free to change.
- **The team bucket is save data.** Do not invent a player the save names.
- **Tier -1 is allowed.** A stranger invented for one scene — a friend of
  a friend, someone at a party — is not a census row. Log the full name in
  [`../NAME_INDEX.md`](../NAME_INDEX.md), one line of context, and promote
  it to Tier 0 only if it recurs. One or two per scene.
- The census is a lookup table: the weekly outline queries it; nobody
  reads all of it every week.

## Counts

| Bucket | Rows | With a line | Note |
|---|---|---|---|
| Team | 67 | 25 marked | save roster; 51 played in 2028 |
| Dorm floor | 35 | 18 | invented; ULM freshman floor |
| Classes | 30 | 10 | 12 professors + 18 students (some cross-listed with the floor) |
| Orbit / staff / campus | 19 | 7 | invented; coaching names TBD from the save |
| **Total** | **151** | **~60** | **151 distinct names** |

The `•` marks the active census — the names a weekly outline is allowed to
use without promoting them first. A blank row is a bare name: it exists,
but it is not a character yet.

## Team — 67 (save roster, end of 2028)

The depth chart is the **end-of-season** room, not a weekly chart; the
`2028` column is season participation from the fourteen box scores, not a
Week 1 two-deep.

| Name | Pos | Class | OVR | # | 2028 | • |
|---|---|---|---|---|---|---|
| Jaxon Smolik | QB | Senior | 79 | 13 | 14 G · 869 downs | • |
| Bryson Kimbrough | QB | Sophomore | 71 | 14 | no 2028 box row |  |
| Dorian Patterson | QB | Sophomore | 69 | 17 | no 2028 box row |  |
| Ka'Von Franklin | HB | Freshman | 88 | 22 | 14 G · 782 downs | • |
| J.R. Westbrook | HB | Sophomore | 74 | 5 | 14 G · 181 downs | • |
| Orlando Kavanagh | HB | Freshman | 68 | 0 | 14 G · 168 downs | • |
| Ethan Hatcher | HB | Freshman | 62 | 12 | 1 G · 1 downs | • |
| Jeremiah Cagnolatti | FB | Freshman | 67 | 45 | 14 G · 179 downs | • |
| Evan Simmons | FB | Freshman | 61 | 36 | 14 G · 64 downs | • |
| Gavin Howard | WR | Sophomore | 84 | 3 | 14 G · 846 downs | • |
| Damarion Joe | WR | Junior | 72 | 10 | 14 G · 846 downs | • |
| Gabriel Valentine | WR | Freshman | 72 | 1 | 14 G · 242 downs | • |
| Zane Render | WR | Freshman | 72 | 16 | 14 G · 798 downs | • |
| Bryan Maiden | WR | Sophomore | 69 | 19 | 14 G · 99 downs | • |
| Randy Courage | WR | Freshman | 67 | 18 | no 2028 box row |  |
| Ajani Moxey | WR | Freshman | 65 | 8 | no 2028 box row |  |
| Cade Callahan | TE | Senior | 78 | 89 | 14 G · 818 downs | • |
| Jaedon Ahmed | TE | Freshman | 67 | 88 | 14 G · 287 downs | • |
| David Applewhite | LT | Senior | 66 | 55 | no 2028 box row |  |
| Sergio Simpson | LT | Sophomore | 66 | 66 | 2 G · 29 downs |  |
| Noah Mercer | LG | Senior | 76 | 57 | 7 G · 402 downs |  |
| Kenny Fenton | LG | Junior | 66 | 56 | 14 G · 79 downs |  |
| Maddox Domingue | C | Sophomore | 67 | 70 | 14 G · 869 downs | • |
| Julio Madero IV | RG | Senior | 74 | 63 | 14 G · 948 downs | • |
| Freddie Gavin Jr. | RG | Senior | 70 | 65 | 8 G · 534 downs |  |
| Jeremiah Lambe | RG | Sophomore | 64 | 79 | 2 G · 12 downs |  |
| John Bragg | RT | Senior | 77 | 72 | 14 G · 946 downs | • |
| Kai Holec | RT | Senior | 75 | 54 | 14 G · 919 downs |  |
| Sergio Sheard | RT | Junior | 68 | 52 | 14 G · 81 downs |  |
| Marcus Edwards | RT | Sophomore | 66 | 67 | 14 G · 161 downs |  |
| Le'Kell McGowan | LE | Senior | 78 | 19 | 14 G · 176 downs |  |
| Fred Clark | LE | Junior | 76 | 22 | 14 G · 315 downs |  |
| Hunter Zirkle | LE | Senior | 71 | 6 | no 2028 box row |  |
| Ethan Bailey | RE | Junior | 73 | 35 | no 2028 box row |  |
| Parker Crim | RE | Sophomore | 73 | 51 | 14 G · 52 downs |  |
| Avery Boyles | RE | Freshman | 62 | 97 | no 2028 box row |  |
| Alijah Wayne | DT | Junior | 80 | 91 | 14 G · 899 downs | • |
| Joey VanWetzinga | DT | Junior | 78 | 95 | 14 G · 892 downs | • |
| Zyan Tremont | DT | Senior | 76 | 90 | 12 G · 766 downs |  |
| Moses Madubuike | DT | Senior | 73 | 25 | 6 G · 213 downs |  |
| Julian Hancock | DT | Freshman | 71 | 96 | 1 G · 12 downs |  |
| Michael Ayala | DT | Freshman | 70 | 94 | no 2028 box row |  |
| Alonzo Jackson Jr. | LOLB | Senior | 76 | 40 | 14 G · 920 downs |  |
| Nolan Freitas | LOLB | Freshman | 72 | 24 | no 2028 box row |  |
| Bradley Shaw | MLB | Senior | 84 | 33 | 14 G · 972 downs | • |
| Noah O'Malley | MLB | Junior | 74 | 36 | 14 G · 456 downs |  |
| Rickey Banks | MLB | Senior | 69 | 10 | 14 G · 107 downs |  |
| Kaleb Rupard | MLB | Freshman | 64 | 0 | no 2028 box row |  |
| Myles Brown | ROLB | Senior | 78 | 41 | 14 G · 455 downs |  |
| Brian Huff | ROLB | Senior | 75 | 12 | 14 G · 339 downs |  |
| Jonah Flowers | ROLB | Senior | 69 | 42 | 14 G · 368 downs |  |
| Jeremiah Arroyo | ROLB | Freshman | 68 | 55 | no 2028 box row |  |
| Jaylon Edmond | CB | Senior | 79 | 9 | 14 G · 1012 downs | • |
| Jaden Allen | CB | Senior | 78 | 20 | 14 G · 920 downs |  |
| Jordan Pride | CB | Senior | 77 | 4 | 14 G · 266 downs |  |
| Drayson Crane | CB | Junior | 76 | 14 | no 2028 box row |  |
| Kyle Williams | CB | Senior | 76 | 16 | 14 G · 380 downs |  |
| Brody Barnhardt | FS | Senior | 78 | 29 | 14 G · 1010 downs | • |
| Chris Payne | FS | Senior | 77 | 17 | 14 G · 329 downs |  |
| Ameyr Adams | FS | Senior | 73 | 7 | no 2028 box row |  |
| Logan Bartley | SS | Junior | 79 | 21 | 14 G · 1167 downs | • |
| Taijh Overton | SS | Junior | 79 | 18 | 14 G · 1026 downs | • |
| Logan Judd | SS | Freshman | 76 | 1 | 14 G · 66 downs |  |
| Ivan Burciaga | K | Freshman | 79 | 96 | 14 G · 79 downs | • |
| Jason Keiser | K | Junior | 75 | 40 | no 2028 box row |  |
| Johnny Driscoll | P | Freshman | 77 | 99 | no 2028 box row |  |
| Wyatt Drag | P | Senior | 77 | 47 | 14 G · 239 downs |  |

## Dorm floor — 35 (invented)

| Name | Room / role | One line | • |
|---|---|---|---|
| Terrance Landry | roommate | graphic design; Shreveport; keeps the room dark, the desk neat, and a poster of a building he wants to design | • |
| Chelsea Dupree | RA | nursing; Baton Rouge; runs the floor like a triage nurse; the first name on the emergency sheet | • |
| Jayla Washington | floor | kinesiology; Monroe; the one who organizes the group chat and the study hall | • |
| Brady Thibodeaux | floor | agribusiness; Lafayette; boots by the door, a truck he is proud of | • |
| Anaís Flores | floor | biology; Houston; studies with headphones, talks with the whole face | • |
| Derek Nguyen | floor | computer science; New Orleans; the floor's IT department | • |
| Kendra Smith | floor | education; Jackson, MS; wants to teach third grade; keeps a sticker chart for the floor | • |
| Trent Arceneaux | floor | business; Lake Charles; the floor's unofficial promoter |  |
| Megan LeBlanc | floor | communications; Houma; the one who knows what everyone is majoring in | • |
| Jamal Jackson | floor | sports management; Dallas; plays pickup, talks trash, means none of it | • |
| Hannah Broussard | floor | psychology; Lafayette; quiet until she is not; the floor's real listener | • |
| Cody Daigle | floor | engineering; Thibodaux; builds things; sleeps through alarms |  |
| Sierra Guillory | floor | nursing; Opelousas; the one who notices when someone is sick | • |
| Beau Sonnier | floor | history; Crowley; the floor's trivia menace |  |
| Lauren Prejean | floor | biology; Lafayette; pre-med; coffee for blood |  |
| Andre Comeaux | floor | business; Breaux Bridge; the floor's connector |  |
| Micah Hebert | floor | music; Houma; practices with a mute; the floor's soundtrack | • |
| Destiny Rogers | floor | social work; Shreveport; the one who checks on everyone | • |
| Curtis Boudreaux | floor | criminal justice; Lafayette; wants to be a cop; the floor's worst liar |  |
| Paige Cormier | floor | journalism; Monroe; the student paper; always has a recorder | • |
| Morgan Trahan | floor | undecided; West Monroe; the one who switched majors in week one |  |
| Blake Henderson | floor | undecided; Texarkana; the quiet one with a guitar |  |
| Colby Breaux | floor | math; Sulphur; the floor's homework hotline | • |
| Reese Guidry | floor | English; Lafayette; reads in the stairwell |  |
| Dalton Pierce | floor | psychology; Ruston; the floor's gym rat |  |
| Alexis Thibodeaux | floor | art; Houma; paints in the lounge at 2 a.m. | • |
| Mason Prejean | floor | business; Lafayette; the floor's fantasy-football commissioner |  |
| Grant Hollier | floor | history; Monroe; the one who actually goes to office hours |  |
| Drew Segura | floor | engineering; Lafayette; builds a bike from parts; never finishes |  |
| Reid Landreneau | floor | engineering; Ville Platte; the floor's fixer |  |
| Brittany Odom | floor | education; Monroe; the one who decorates the door | • |
| Tasha Green | floor | nursing; Monroe; the floor's first-aid kit | • |
| Darius Henry | floor | kinesiology; Shreveport; the floor's trainer, unpaid | • |
| Kayla Rice | floor | communications; West Monroe; the one who films everything | • |
| Troy Bellow | floor | business; Opelousas; the floor's chef, one dish, very good |  |

## Classes — 30 (invented)

| Name | Class | One line | • |
|---|---|---|---|
| Professor Adeline Broussard | English 101 | the attendance professor; remembers every paper; the first college class | • |
| Professor Cyril Gautreau | History 101 | lectures without slides; tells the same joke twice |  |
| Dr. Elaine Whitaker | Biology 101 | the weeder course; the curve is real | • |
| Professor Walter Kim | College Algebra | patient; the office hours that save the floor | • |
| Professor Nadine LeJeune | Intro to Communications | the professor who makes them speak in front of the room | • |
| Professor Harold Badeaux | Business 101 | case studies; hates a lazy answer |  |
| Dr. Ellen Marsh | Psychology 101 | the professor everyone likes; the class that fills first |  |
| Professor Inez Castillo | Art 101 | the studio class; no phones; the two hours that feel like a different school |  |
| Professor Etienne Robichaux | Music 101 | the listening class; the professor who plays the piano mid-lecture |  |
| Professor Carol Dunn | Education 101 | the future-teachers class; the professor who calls on everyone |  |
| Professor Alan Gentry | Criminal Justice 101 | the professor who brings in case files |  |
| Professor Louis Borel | Kinesiology 101 | the athletes' favorite; the professor who knows their schedules |  |
| Kaitlyn Romero | English 101 | the one who talks first; Monroe; wants to write | • |
| Devin Carter | English 101 | the one who never talks but leaves with the group | • |
| Tori Bellard | English 101 | the one who argues with the professor and is usually right | • |
| Brooke Delahoussaye | Biology 101 | the lab partner who writes everything down | • |
| Caleb Ardoin | College Algebra | the one who gets it first and explains it badly | • |
| Leah Guidry | Psychology 101 | the one who asks the question under the question | • |
| Isaac Trahan | Criminal Justice 101 | the one who wants to go home and fix his hometown | • |
| Ruby Thibodeaux | Education 101 | the one who already works at a daycare |  |
| Elise Comeaux | Art 101 | the one with the good sketchbook |  |
| Mia Boudreaux | Intro to Communications | the one who wants to be on air |  |
| Patrick Sweeney | Business 101 | the one with a side hustle already |  |
| Sean Landry | History 101 | the one who reads ahead |  |
| Alyssa Bergeron | Kinesiology 101 | the one who wants to coach |  |
| Dylan Hebert | Music 101 | the one who plays in the practice rooms at night |  |
| Isabel Cruz | Biology 101 | the one who studies in the library until it closes |  |
| Xavier Ledoux | History 101 | the one who takes notes by hand, in ink |  |
| Ella Sellers | Education 101 | the one who brings snacks to the class |  |
| Lucas Prejean | Business 101 | the one who asks about the exam every week |  |

## Orbit / staff / campus — 19 (invented; staff names TBD)

| Name | Role | One line | • |
|---|---|---|---|
| Miss Loretta | dining hall manager | knows every athlete's name and every athlete's order; keeps the good table | • |
| Percy | equipment manager | quiet; fixes everything; the one who finds the missing helmet | • |
| Dr. Miriam Sellers | academic advisor | the eligibility gate; the one who checks the hours | • |
| Dana Price | athletic trainer | tape, ice, and the truth; the first person to see the knee | • |
| Gloria Sims | football office admin | the phone voice; knows where everyone is | • |
| Wes Trahan | video assistant | films practice; the one who clips the freshman's runs | • |
| Keisha Lewis | Amaya's roommate | track; the one who knows Amaya before Franklin does | • |
| Otis Brown | groundskeeper | the field at 5 a.m.; the man who paints the lines |  |
| Bree Thibodeaux | equipment room student | the student who does the laundry and sees everything |  |
| Felix Ardoin | rec center desk | the night shift; the one who lets them in after hours |  |
| Nikki Tran | bookstore | the textbooks and the hoodies; the first purchase |  |
| Jules Boudreaux | campus radio | the student host who wants the first interview |  |
| Sam Odom | campus security | the golf cart; the parking lot; the one who knows the players' cars |  |
| Coach — HC | staff | name TBD from the save's generic coach record |  |
| Coach — RB | staff | name TBD; the room's direct coach |  |
| Coach — OC | staff | name TBD; the offense's author |  |
| Coach — DC | staff | name TBD; the defense's author |  |
| Coach — strength | staff | name TBD; the 6 a.m. room |  |

## How to use it

1. A weekly outline pulls names from the bucket it needs (the floor for a
   dorm scene, the class for a lecture, the team for the facility).
2. Only the `•` names get a line or a beat. A bare name can be mentioned
   in passing; it does not get a speech.
3. If a bare name is used twice, promote it: give it a want, a friction
   and a voice tic, then add it to `cast/REGISTRY.md`.
4. If a `•` name is never used, it stays a seed and costs nothing.

## Next

Rewrite `beats/W01.md` against this census — the opener, the first
lecture, the dorm floor, the facility — then JR approves W1 before W2 is
written. One week at a time.
