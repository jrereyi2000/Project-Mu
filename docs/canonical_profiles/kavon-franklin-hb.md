# Ka'Von Franklin — HB

**Status:** Full origin draft v0.9 · 2026-12-11 · JR-approved expansion + personality (both drafted in chat before commit, per JR)
**Endpoint:** high-school senior year and Tulane signing day. From his Tulane
freshman season onward is `TBD-RTG`, except JR's locked shape: All-Conference
freshman → transfer up → elite sophomore campaign → catastrophic injury into
the sophomore playoffs → entire junior season lost to rehab → senior
committee comeback → drafted at 22 in rounds 6–7, same draft as Davis.
Transfer destination decided at the post-freshman portal moment. Names/jobs
are `INVENTED-DRAFT` unless tagged `FIXED-JR`; mother is **Tonya Franklin**
and sister is **Yasira** (`FIXED-JR`, 2026-12-11).

> **Writing rule for this folder (JR, 2026-12-11): people before plot.**
> Family and friends are people first — busy, flawed, sometimes bored,
> sometimes unfair, with lives that don't orbit the athlete's arc. If a
> detail exists mainly to mirror the storyline (the dad's knee echoing the
> son's leg, the perfect quote at the perfect moment), it gets cut or made
> mundane. v0.6 was too seamless; v0.7 is the correction.

## Snapshot

- Born: one year before Davis, two school classes ahead of Crawford
  (`FIXED-JR` distribution; exact year `TBD-JR` — he drafts at 22), New
  Orleans East (`FIXED-JR` city; neighbourhood `INVENTED-DRAFT`)
- Build at HS graduation: ~5'10", 195 lb (`INVENTED-DRAFT` placeholder —
  Tulane/RTG sets the real build)
- School: East New Orleans High School (`INVENTED-DRAFT`; rename freely) — a
  small program in a city full of famous football schools
- Family in one line: Jerome, the port taskmaster who drilled him from age
  six; Tonya, former college sprinter turned salon owner whose cooking is
  the house's soft landing; Yasira, older sister working nights and doing
  school between; Malik, four years younger, in middle-school pads wearing
  Ka'Von's No. 22; and Mama Rose's Sunday dinners.
- The wound, plainly: LSU — the school his house has watched every Saturday
  of his life — pulled his offer in signing week. It still makes him angry
  in a way football talk doesn't fix.
- What he's like, plainly: funny, stubborn, tidy about football and messy
  about almost everything else, much better with kids and old people than
  with reporters, and inclined to go quiet for a day when he's hurt instead
  of saying so.

## Personality (JR-approved 2026-12-11 — mapped to the `personality/` system)

Sliders are `(temperament, sociability, confidence, openness, warmth, drive)`,
each 0–10 (`newsroom/personas.py:23-35`), validated total 24–36. Traits are
from `newsroom/config/persona_traits.json` (player-eligible, max two per
category, conflicts checked). **Engine effects for every trait picked here are
currently 0.0/empty in the catalogue — this section is character and voice
material, with no hidden numeric consequences** until a consuming feature is
ever activated for him.

**Sliders: `[4, 4, 5, 3, 7, 9]` = 32.**

| Slider | Value | Reading |
|---|---|---|
| Temperament | 4 | Calm-leaning, but not serene — he goes quiet and tight rather than loud. The boil is slow, which is why the grudge keeps. |
| Sociability | 4 | Small-circle man: warm and funny inside the fence (family, Dre, locker room), reserved with strangers, reporters, adult authority. Private, not antisocial. |
| Confidence | 5 | The honest average of a split — an 8 in pads, a 3 advocating for himself with a coach or staff. One slider can't split it; the prose below carries the split. |
| Openness | 3 | Traditional. Wing-T, reps, stopwatch — trusts what has been done ten thousand times over anything experimental. New schemes are endured before they're believed. |
| Warmth | 7 | Warm and loyal, plainly. Family-first, rides-for-people. The slider his friends would name first. |
| Drive | 9 | Obsessive about the work. Drilled since six; levee stairs unasked by senior year. His highest number and the truest. |

**Traits (4, conflicts clear):**

- **WORKOUT_FANATIC** *(work)* — conditioning and the grind above all.
  Jerome's driveway system, made permanent.
- **GRUDGE_HOLDER** *(social)* — remembers slights in date order, Tonya's
  shoebox instinct in his own head. LSU is the folder; small slights file
  themselves too.
- **LOYAL** *(social)* — sticks with his people through bad stretches.
  Tulane believed first; Dre; family; the small school.
- **OLD_SCHOOL** *(football_mind)* — toughness, the run game, fundamentals,
  winning at the line of scrimmage. A wing-T product; openness 3 in trait form.

Deliberately not picked (JR overrules freely): `HOMETOWN_GUY` (loves New
Orleans but leaves it twice — first candidate for a reviewed 5-trait profile),
`GUARDED` (true with media, but sociability 4 already says it), `FILM_ROOM_RAT` /
`PERFECTIONIST` (Crawford's territory — Ka'Von's edge is the levee, not the
notebook), `FAMILY_MAN`/`FOODIE`/`GAMER` (texture in the prose below, too
light as identity traits).

### What that feels like, day to day

- **Social life:** narrow and deep — maybe a dozen people known since
  childhood (family, Dre, two or three teammates, church-youth orbit), fully
  himself inside it: funny, loud at cookouts, first to a fullback's kid in the
  stands. Outside it he goes quiet in a way adults misread as sullenness. He
  attends the party, stays an hour past ready to leave, and is home doing
  stairs he doesn't need by midnight. Not a loner, not a climber — a
  small-room person, whole-hearted about the room's occupants. With reporters
  he is "yes sir," three words, gone; five minutes later, genuinely funny with
  a middle-schooler asking about Malik's number.
- **Friends:** **Dre Coleman** is load-bearing (Southern, Baton Rouge; group
  chat since thirteen; rides, kitchen tables, a hundred told-badly LSU jokes).
  Added in this pass (`INVENTED-DRAFT`, vetoable): **Marcellus "Cell" Turner**,
  the East New Orleans fullback whose job was hitting people so Ka'Von didn't
  have to — louder, looser, Tulane preferred-walk-on track; Ka'Von's opposite
  and first call after bad news. Plus one quieter lineman as driver/calendar
  person, cousins and play-cousins, Mama Rose's porch. Small partly by
  temperament, partly by arithmetic — a kid working port weekends doesn't
  accumulate acquaintances.
- **Interests:** training as routine and religion, not hobby (levee, track —
  Tonya's sprint heritage, school relays — stock tank, Jerome's stopwatch when
  Jerome is there). Then the ordinary Eastside stuff: fishing with Jerome and
  Malik when the ships allow; dominoes at Mama Rose's, at which he is bad and
  is told so; music all through the house (Ray's trombone gigs, Malik's trumpet
  now sharing a life with football, second-line dancing he claims is warm-up);
  working on Jerome's truck, badly and learning; food — not performance, just
  a boy raised by a great cook who grades a plate honestly, which Tonya
  accepts as criticism; video games with Dre and Malik, mediocre and
  competitive about the mediocrity. School subjects bore him except the ones
  with numbers attached.
- **Girlfriend:** yes — **Amaya Reed** (see Origin). Sixteen-to-eighteen
  normal, distance-zero while Tulane keeps him twenty minutes from home,
  which makes the transfer-up decision their first real test when RTG gets
  there. She talks to anybody, including the recruiting writers who terrify
  him, and finds his three-word press conferences genuinely funny. He doesn't
  post her or perform the relationship; he called her from the Tulane visit
  grinning like an idiot, and Tonya clocked it in one evening. She is not a
  saint-in-waiting for the rehab year — own classes, own meet schedule, own
  opinions, when RTG reaches both.
- **Under stress:** pressure narrows him — fewer words, more reps, lists made
  silently. He advocates badly, trusts paper over people, and will hold a
  slight in a folder while helping the person who slighted him move furniture.
  That's the committee senior year in one behaviour: split carries with the
  man who took his job during rehab, call it fairness, mean it, and resent it —
  in that order, on the same Tuesday.

## Origin — birth to high-school senior year

### Where he grew up

New Orleans East — wide streets, big yards, the lake to the north, Saints
and LSU on every TV in every house on the block, and high-school football
on Friday nights treated by adults like weather: something you plan around
and argue about. The Franklins live in a raised house that-family-money
built in pieces over twenty years, with a yard that has hosted, at various
times, a stock tank (ice baths, Jerome's idea), a busted goalpost (Malik's
idea), and more cookout chairs than the family owns.

Ka'Von was the neighbourhood kid every adult timed in the street. He was
also, by his own family's cheerful testimony, an ordinary annoying kid:
terrible about putting dishes in the sink, allergic to homework until the
night before, and capable of sulking for a full Sunday because a dominoes
game went wrong. Football was the thing he was good at early. It was not
the only thing happening in the house, and for most of his childhood it
wasn't even the loudest.

### Parents

- **Father — Jerome Franklin**, 45 (`INVENTED-DRAFT`). Longshoreman at the
  Port of New Orleans. The work is physical, the hours swing with the
  ships, and Jerome is home-tired a lot of evenings in a way that has made
  him, over the years, an expert recliner sleeper through second halves.
  He played football in high school — backup varsity, mostly special
  teams, a kid who liked the team bus more than the depth chart — and
  describes it without romance: "I was on the team. Don't let nobody make
  it bigger." He is blunt, funny when he's not tired, cheap about gas,
  generous about food, and convinced every problem in the house can be
  solved before 7 a.m. with coffee and a list. He and Tonya argue weekly
  about money in the unglamorous way couples do — a truck repair, a salon
  supply order, whether the yard needs a fence *again* — and make up the
  same way: by whoever gets home first cooking.
  With Ka'Von, Jerome was never hands-off — he was a taskmaster from the
  start. He saw the talent at six, in Pop Warner, and started running his
  son in the driveway after practice: soda bottles for cones, a rope
  ladder, ten perfect footwork reps before you come in the house,
  ball-security drills carrying grocery bags through the kitchen doorway
  without dropping one — first a family game, then just how things were
  done. By nine it was levee stairs twice a week; by eleven Jerome had a
  stopwatch and a rotation (stairs Tuesdays, hill sprints Thursdays,
  push-ups and sit-ups as the price of complaining). He was not cruel
  and he was not gentle. He watched his son cry at the top of the levee
  once, at eight, stood there until the crying stopped, and said: "Again.
  Slower this time, but again." Ka'Von quit for exactly one day. Jerome
  let him have the day. Then they ran stairs.
  What it built was a nervous system: by fourteen Ka'Von had done ten
  thousand reps where most kids had done a thousand. What it cost is in
  him too — a boy whose father's love arrived most reliably as work, who
  trusts effort and paper over voices, and who will spend his career
  suspicious of any kindness that doesn't ask him to earn it on a Tuesday
  morning. Jerome eased off as high school took over — the levee became
  Ka'Von's own habit, which is the point the old man never says out loud
  — and he still falls asleep in the recliner during film some nights.
  Both things are love. Neither is a speech. Senior year, on the worst
  week of Ka'Von's life, the taskmaster had no drill for a phone call:
  he went quiet, fixed truck brakes that didn't need fixing, and told
  his son to eat something.
- **Mother — Tonya Franklin**, 42 (`FIXED-JR` name). Cosmetologist;
  chair in a small suite she rents, book full most weeks, phone full of
  client messages at hours no salon should keep. Tonya is the house's
  loudest laugh and its shortest fuse, sometimes within the same hour.
  She spends too much on shoes, argues with Jerome about it using
  arithmetic, and wins most of those arguments because her arithmetic is
  better. She records her kids' games on her phone — vertical, half the
  field out of frame, narrating — and also keeps, in no system anyone can
  decode, photos, church programs, report cards, a couple of newspaper
  clippings, and an heroic quantity of random receipts. It is a mom's
  pile, not an archive with a thesis. She is proud of Ka'Von in the
  specific, embarrassing, phone-in-your-face way mothers are, and she
  also once made him miss curfew enforcement's finest hour by keeping
  him at the salon until 10 because a client's color ran long. She
  apologised with gumbo. He accepted. Both moved on.
  Before the salon chair there was a track scholarship. Tonya ran the 100
  and 200m and anchored a relay at Southern University in Baton Rouge —
  good enough for a full ride and a school-record relay leg, not
  Olympic-good, and she is precise about that distinction the way
  athletes always are. The spikes live in a closet box next to the salon
  supplies. She times her sons' starts in the yard with a stopwatch and
  the standards of a woman who once lined up against professionals at a
  regional meet; her PR is a number her children can recite under mild
  duress. Track explains Ka'Von's first step better than any scouting
  report, and Tonya knows it, and is far too busy cooking to be
  insufferable about it.
  Tonya is a great cook in the serious New Orleans sense — a gumbo with a
  roux she would defend in court, red beans on Mondays because Monday is
  when you make them, étouffée when the crawfish are right, fried-chicken
  Sundays that take four hours to clear. Food is how she loves people,
  full stop: post-drill plates appear whether Jerome's session went well
  or badly, ice packs arrive with dinner, and the kitchen is where a
  hurt kid in this house ends up even if he sat down somewhere else to
  be angry. That made her the household's balancing instrument. Jerome
  ran the mornings; Tonya ran the recovery. When a drill session ended
  in tears, Tonya decided from the kitchen doorway that a nine-year-old
  was done for the day — and Jerome, who argues with her about
  everything else at full volume, never once overruled her on that.
  Ka'Von grew up inside that arrangement the way you grow up inside
  weather: the push and the landing, both daily, both normal.

### Grandmother

- **Mama Rose Franklin**, 71 (`INVENTED-DRAFT`). Retired school cafeteria
  worker — she can still tell you what 400 children will and won't eat,
  which she does regularly and at length. Her house two streets over is
  Sunday-dinner central: red beans, fried chicken, somebody's cousin
  nobody can place, a Saints game nobody agrees about, and a weather
  forecast delivered like scripture. Rose is forgetful about passwords,
  ruthless about dominoes, partial to Malik in a way she denies unevenly,
  and entirely capable of liking one grandchild's game more than another's
  on any given Sunday and saying so. She is not wise in the movie way.
  She is funny, stubborn, tired sometimes, and the reason the family
  eats together at all.

### Siblings

- **Sister — Yasira Franklin**, 24 (`FIXED-JR` first name). Five years
  older, working nights as a CNA and taking nursing classes in the
  seams of that schedule, which means she is exhausted much of the time
  and honest about it. Yasira loves her little brother without
  reservation *and* is sometimes resentful anyway — of the recruiting
  calls at dinner, of the house revolving around a seventeen-year-old's
  season, of being the family member who did college the expensive,
  slow way while everybody assumes Ka'Von's ride is free. She says some
  of that out loud, at kitchen-table volume, and then helps him fill out
  forms anyway. She misses games after night shifts because she is
  asleep, not because of symbolism, and she has a car that eats money
  (alternator, then tires), a boyfriend situation that changes by the
  month, and a laugh people in the grocery store turn around for.
  Ka'Von calls her about money and test dates and girl problems; she
  answers maybe the third time, reads the document he sends a photo of,
  and tells him the truth in one sentence. Not a perfect sentence. A
  tired, specific one.
- **Brother — Malik Franklin**, 14 (`FIXED-JR`: 3–4 years younger than
  Ka'Von; details `INVENTED-DRAFT`). Middle-school football player —
  Pop Warner tailback, now middle-school running back and safety —
  wearing **No. 22** because Ka'Von wears 22, settled by Malik at about
  age eight with the finality of scripture. Coaches call him "Little
  Franklin" before they learn his name. He idolises Ka'Von openly and
  is also a normal fourteen-year-old: steals his brother's snacks,
  imitates his walk until chased, gets embarrassed by the shadow when
  an uncle says so at a cookout, has forgotten more of Ka'Von's games
  than he's attended when something better was on, and sulks when the
  campfire consensus is that he's good but not Ka'Von-good. Jerome runs
  him through the drills too — levee stairs, at a gentler setting; by
  the second son the old man has learned some things, mostly about his
  own volume. Malik still plays trumpet in class, because middle school
  is allowed to contain multitudes, and once wore the 22 jersey to a
  band concert anyway. On signing week he told a reporter, unprompted,
  that Baton Rouge was "dumb," and was gently removed from the room by
  Yasira. He is not a symbol of anything. He is a kid with his brother's
  whole life as a template and a depth chart of his own to survive.

### Uncle

- **Uncle Raymond "Ray" Baptiste**, 50 (`INVENTED-DRAFT`). Tonya's brother;
  trombone on weekends with a Social Aid & Pleasure Club — funerals,
  second lines, gigs that pay in cash and beer. Ray is late to most
  things, funny in a dry way, currently arguing with his own truck, and
  no more profound than anyone else at the table. He taught the boys to
  dance at cookouts because that's what uncles at cookouts do, and his
  advice, when he gives any, tends to come while he's fixing something
  with his hands and sounds like this: "Eat something. Sleep. You'll
  feel different Tuesday." It happens to be good advice. He'd be annoyed
  to be quoted as a philosopher.

### The house, day to day

No mottoes on the wall. The actual rules, as enforced:

1. School eligibility gets checked on Fridays, by Tonya, herself, because
   she doesn't trust the school's list and says so.
2. Chores are chores — trash, yard, dishes — and football stars do them
   too, badly on Tuesdays.
3. Sunday dinner at Mama Rose's. You're expected. If you have film, you
   eat first and watch later; her house, her schedule, argue with her.
4. Money conversations happen at the table, out loud, with numbers. The
   kids have always known what things cost. It isn't anxiety. It's just
   how this house has always operated.

### Childhood scaffolding, ages 6–18 (the detail layer JR asked to keep)

- **6–9:** Pop Warner Eastside. Jerome's driveway system begins (cones,
  ladder, grocery-bag ball security). Tonya times everything and feeds
  everyone after. Dre Coleman, two doors down, is already the
  quarterback handing him the ball — a backfield before they were a
  scouting problem.
- **10–12:** Middle-school ball plus track — Tonya's genes, Jerome's
  insistence. Sprint relays give him the top-end speed his later
  high-4.5s file undersells. Saturday LSU television in the house
  becomes a curriculum: Jerome's commentary, Tonya's corrections of it.
- **13–14:** Coach Tut Mitchell gets him at East New Orleans High. The
  handoff from Jerome's driveway to Tut's wing-T is the smoothest
  transition of his childhood: both men believe in reps, both keep
  notebooks, both are unimpressed by talk. Jerome defers to Tut
  completely in public. Privately, the stopwatch and the levee stay.
- **15–16:** Varsity starter; the numbers start embarrassing the
  roundup writers. Tulane offers in writing after a junior-year workout
  Tonya drives him to herself (Jerome's ship schedule that week says
  so). LSU offers late, after a spring workout, and the house makes
  room for a dream rehearsed since he was nine.
- **17–18:** Senior season (conference records, career rushing record),
  the verbal, the pull, the quiet week, the Tulane signing table. Dre
  signs with Southern — Tonya's old school, in Baton Rouge, in LSU's
  city — which the family finds funnier and better than any revenge
  speech. Amaya is UNO-bound at distance zero. Malik, fourteen, is in
  the 22 jersey at the signing, asleep by the time the cake appears,
  already the next Franklin the Eastside will argue about.

### Football path to senior year

Ka'Von was a Pop Warner standout, a high-school starter as a sophomore,
and by senior year the Eastside's worst-kept secret — to the Eastside.

- **East New Orleans High** (`INVENTED-DRAFT`) runs a power offence from
  another era: wing-T bones, fullback dive, counters, and a feature
  tailback who carries it 25–30 times a game. It wins the district.
  It also means his production lives in an offence no college runs, at a
  school two parishes of famous programs overshadow without trying —
  the Karrs and St. Augustines get the recruiting writers; East New
  Orleans gets a roundup paragraph when the printer works.
- **Coach Alvin "Coach Tut" Mitchell**, 58 (`INVENTED-DRAFT`). Been at
  the school since the last century, Southern University man, keeps
  season stats in a ruled notebook and reads them aloud on Mondays
  whether the room wants them or not. Tut is stubborn, computer-shy to
  the point of comedy (his "film sending system" is a booster with a
  good laptop), forever feuding mildly with the front office about
  bus money, and entirely sincere about his players. He runs the
  offence he knows with the staff he has. He believes — correctly, as
  it turns out — that his tailback is a college player. He has never
  learned to make the rest of the world's machines believe it for him.
  Ka'Von runs extra stairs with Tut on mornings when Tut's knee hurts
  too much to climb them himself, and helps him carry the notebook the
  way you'd help any older man you respect. Neither of them comments
  on the symbolism, because there isn't any to them. It's Tuesday.
- **The numbers (`FIXED-JR` shape — conference records, ridiculous career;
  figures `INVENTED-DRAFT` placeholders for the RTG build):** three-year
  starter; drafted senior line 2,347 rushing yards, 31 TDs; school career
  rushing record in the final regular-season game. He returns kicks,
  fills in at safety when the roster thins, and is the player opposing
  bands use as a bathroom break. College men who came to East New Orleans
  for other reasons left asking about the running back. Almost none came.

### Why the recruiting went the way it went

Not a conspiracy — a pile-up of ordinary reasons, which is why it stings
the way it does:

- The offence: wing-T production gets discounted by evaluators
  reflexively, fairly or not.
- The exposure: no camp circuit beyond one Tulane workout the family
  drove to themselves; no seven-on-seven showcase season; a head coach
  whose advocacy predates email.
- The measurables file: 5'10″, 195, high-4.5s — good, not a burner, and
  at a small school that reads as "maybe" to a regional scout with
  forty schools on his board.
- **Tulane** recruited him the whole way, offered in writing, and held
  it. **LSU** offered after a spring workout and a junior-season tape
  a booster mailed. Both things were true at once for months, and the
  family believed the bigger one because everybody in the East would
  have.

### Signing week, senior year (`FIXED-JR` event; texture now deliberately ordinary)

He verballed to LSU the summer before his senior season. It was a big
week in the house. It was also, to hear Tonya tell it now, a week of
phone calls, a borrowed LSU cap, Malik wearing his jersey to school, and
Jerome telling the guys at the port with the studied casualness of a man
who has said the wrong thing before and learned.

Signing week, the call came — not a sit-down, a phone call, during a
salon day. The five-star from Texas flipped. A veteran stayed. The
roster math, delivered in a calm adult voice, un-offered him. Tonya
wrote the date on the back of a receipt. Nobody in the house has a
better version of the sentence than that, years of retelling included,
because nobody remembers it perfectly — which is realistic, and which
Tonya will tell you is the part that still makes her mad: a decision
that big, and she can't quote it back.

The days after were not a movie. Jerome went quiet at dinner and fixed
the truck's brakes instead. Yasira, home between a shift and a class,
read the Tulane offer letter out loud at the table because somebody had
to say what was still true, and got bored halfway through the fine
print and became Yasira about it — *"Whatever. Page two matters. Sign
the page two thing."* Ka'Von missed a workout. Tut ran practice. Dre
came over and they played video games badly and said almost nothing,
which is what best friends are for. Mama Rose fed everybody and
announced, to no one in particular, that LSU's loss-fixing would be
watched with interest.

He signed with Tulane at a table in the school gym. There were photos.
Uncle Ray's trombone was, in fact, in the parking lot, because Ray plays
in the parking lot at half the events in this family's life, and nobody
thought it was a parade at the time. Jerome said something to the local
reporter who'd finally come — something short and tired and not very
quotable — and then helped fold the table.

### School off the field

Grades: eligible, checked, unremarkable in the way of a kid working
enough jobs to know homework is a negotiation. He is not a bad student;
he is a tired one. He has failed one quiz spectacularly by
studying the wrong chapter and tells that story on himself more often
than his ribbing teammates do. Work: summer weekends loading at the port
with Jerome from 16 (paid, hot, character-building in the unglamorous
sense that most character is built), lawns in the East for cash, one
summer at the bakery counter where Amaya's family works — a job he was
correctly terrible at in week one and merely slow at by August. He has
no car; he rides with Dre, Yasira when she's awake, and Jerome when the
ship schedule allows, and pays people back in food with a reliability
his chore record does not match.

### Friendships

- **DeAndre "Dre" Coleman**, 18 (`INVENTED-DRAFT`). Neighbour two doors
  down, "cousin" by long custom, East New Orleans' quarterback. Dre
  threw less than any QB in the district and handed off like a metronome;
  his friendship with Ka'Von is mostly kitchen tables, rides, shared
  headphones, and a group chat that has run since they were thirteen.
  Dre is funny, occasionally flakes on plans he made himself, is a much
  better driver than student, and signed with Southern University in
  Baton Rouge as a defensive back — a real scholarship, his own path,
  no one's consolation prize. That it's in LSU's city is a joke the two
  of them have already told each other a hundred times, badly, every
  time. Dre is not Ka'Von's rock or his witness. He's his best friend,
  which on most days is a more ordinary and better thing.

### Romantic life so far

- **Amaya Reed**, 18 (`INVENTED-DRAFT`). Track sprinter/jumper, UNO-bound
  on an education scholarship, together since junior year. The
  relationship is, by senior-spring standards, boring in the healthy
  way: rides to each other's games, arguments about nothing (a missed
  text, a movie he fell asleep in, whose mother is more embarrassing at
  the salon), make-ups over gas-station snacks. She came to the Tulane
  signing with a Tulane shirt she bought that weekend and got paint on
  it at work. Tulane keeps him twenty minutes from home, so nobody has
  had a long-distance conversation yet — which means the first real
  test of this relationship isn't distance at all. It's his transfer-up
  decision after freshman year (`TBD-RTG`), and later a junior year
  spent mostly in rehab rooms (`FIXED-JR` shape). Amaya as drafted is
  not written as a saint-in-waiting for either. She's a girl with her
  own classes, her own meet schedule, and opinions about both.

### Money, as this house actually experiences it

Not rich, not broke, not a metaphor. Jerome's overtime swings. Tonya's
chair is steady and her supply costs aren't. Yasira's tuition and car
are a standing line item everyone at the table can recite. Mama Rose's
house being paid off is the family's real inheritance and everyone knows
it. A full Tulane scholarship lands in this house as a relief *and* a
loss — LSU was the dream, whatever the arithmetic — and the family does
not pretend otherwise in either direction. Ka'Von knows what his sister
pays per credit hour between night shifts; that knowledge is in him
every time a recruiting decision is made, not as nobility, just as
math he grew up hearing at the table. Whether he leaves a free ride
after freshman year for a bigger stage is a decision that exact math
will be part of — along with being nineteen and ambitious, which is
also allowed to be a reason.

### Habits & tells (small, observable, un-symbolic)

- Levee stairs with Jerome some mornings — when both of them are willing;
  not a sacrament, a habit two men in a house fell into.
- Ice baths in the stock tank in the yard. Malik uses it as a pool in
  July and has been told, monthly, that it is not a pool.
- Sleeps badly the night before games. Texting Dre at 1 a.m. about the
  opponent's linebackers is his actual pre-game ritual.
- Northwest of neat: football gear clean, room a disaster, school bag
  an archaeological site. Tut has given up on the bag.
- Bad at being interviewed. Says "yes sir" too much, answers the
  question he wishes they'd asked about twice a week, and is funnier
  with kids around than with adults and a microphone.
- Forges nothing, exaggerates stats at cookouts until Tonya corrects the
  record from the other room. The correction is part of the ritual.
- When hurt or embarrassed he goes quiet, replies in fewer words for a
  day or two, and fixes something with his hands — usually the truck,
  badly. Yasira can read it before Jerome can.

### The flaw he carries into college (unpolished version)

Ka'Von is slow to trust voices and fast to trust paper, which at
Tulane means he'll believe the scholarship letter before he believes
the depth chart — sometimes correctly. He doesn't lobby. He doesn't
campaign for carries, doesn't work the staff the way older college
backs do, and if he thinks a coach has decided about him he tends to
stop making his case and just wait to be proven right, which is a
terrible media strategy and a worse locker-room one. He also holds a
grudge the way the house holds a receipt: filed, dated, produced at
parties. LSU is that folder. It will fuel him. It will also, on the
wrong Tuesday of his college career, make him hear a routine coaching
decision as a betrayal that isn't one. The senior-year committee —
splitting carries with the back who took his job during rehab — will
test whether patience is his strength or his hiding place. He probably
won't know, and neither will we, until RTG writes it.

### Open threads at signing day (all `TBD-RTG` unless `FIXED-JR`)

- Tulane freshman season and depth chart (All-Conference `FIXED-JR` outcome).
- The transfer-up decision at freshman season's end — destination decided
  live in the portal moment (`TBD-RTG`); LSU-loop vs clean hatred is that
  decision's fork, kept in the evolution log, not pre-ruled.
- Amaya at UNO; Dre at Southern; Yasira's car, classes and boyfriend
  situation (all continuing ordinary lives, tracked only as they touch
  the file); Malik growing up.
- The LSU folder in the shoebox — paper Tonya still can't decode the
  system of, containing, among other things, one phone-call date written
  on the back of a receipt.

## Future shape (`FIXED-JR` — lived in RTG, not pre-written here)

Tulane freshman All-Conference at 18 → transfer up, elite sophomore
campaign at 19 (Doak conversation) → catastrophic injury into the
sophomore playoffs → junior season (20) lost to rehab → senior (21)
committee comeback behind the lead back who took the job → draft at 22,
rounds 6–7, same draft as Davis. See `timeline.md`.

## Evolution log

- 2026-12-11 — Stub → lore brief v0.1 (same-draft timing, overlooked theme,
  betrayal/Doak shapes, 6/7 fall `TBD-JR`).
- 2026-12-11 — v0.3: New Orleans/LSU + pulled offer; catastrophic injury
  shape; realism note (small-school Doak back ≈3rd–4th round pre-injury,
  so 6/7 is a realistic medical fall).
- 2026-12-11 — v0.4: JR timeline (Tulane Fr 18 → transfer-up elite So 19 →
  injury into So playoffs → lost Jr 20 → committee Sr 21 → draft at 22).
- 2026-12-11 — v0.5: transfer destination deferred to the post-freshman
  portal moment (`TBD-RTG`).
- 2026-12-11 — v0.6: full origin draft (New Orleans East cast, Tut Mitchell
  wing-T no-offers mechanics, LSU signing-week pull, Tulane signing).
- 2026-12-11 — **v0.7: humanized pass (JR-directed).** Mother renamed
  **Tonya Franklin**, sister renamed **Yasira** (`FIXED-JR`). Removed the
  seamless thematic mirroring of v0.6: Jerome's injury-echo backstory cut
  (he was a backup who didn't get recruited, and says so boringly),
  Tonya's shoebox demoted from symbol to a mom's pile, Yasira given
  fatigue/resentment/car trouble instead of the perfect line, Uncle Ray
  and Mama Rose de-saged, scripted perfect quotes removed from the
  signing-week sequence, and Ka'Von himself given ordinary faults
  (messy, sulky, bad texter, falls asleep in movies). Locked JR events
  unchanged: LSU pull, Tulane signing, conference records, timeline.
- 2026-12-11 — **v0.8: approved expansion (JR-directed; draft shown in chat
  before committing, JR's new standing preference).** Tonya is a former
  college sprinter (Southern, 100/200m + relay anchor — JR picked sport
  delegation: "track or volleyball, fits his mom, you pick"), a great cook,
  and the household's balancing instrument against Jerome. Jerome is now
  explicitly the hard taskmaster: saw the talent at six, driveway drills
  from age six, levee stairs from nine, stopwatch rotation from eleven —
  the work ethic's source, with Tonya calling the stop on tearful days.
  Malik is now 3–4 years younger (14 as a senior), a middle-school football
  player wearing Ka'Von's No. 22 who idolises him. New "Childhood
  scaffolding, ages 6–18" section lays the domestic detail layer in
  sequence. Yasira/Mama Rose/Uncle Ray/Dre/Amaya unchanged from v0.7.
- 2026-12-11 — **v0.9: Personality section added (JR-approved in chat).**
  Sliders `[4,4,5,3,7,9]` = 32 (temperament/sociability/confidence/
  openness/warmth/drive); traits **WORKOUT_FANATIC, GRUDGE_HOLDER, LOYAL,
  OLD_SCHOOL** — all player-eligible, category-legal, conflict-free, with
  catalogue effects currently 0.0/empty (character material only; no hidden
  mechanics). Social life (small-circle, in-pads confidence vs. self-advocacy
  split on the confidence slider), friends (Dre load-bearing; Marcellus
  "Cell" Turner, the fullback, added `INVENTED-DRAFT`), interests (training,
  track, fishing, dominoes, music, truck work, food, mediocre gaming), and
  Amaya Reed as girlfriend (distance-zero until the transfer decision) are
  written out in the Personality section.

## JR open questions

1. **Tonya** / **Yasira** spellings locked in v0.7 — their humanized
   versions (Tonya's shoe-buying arithmetic fights, Yasira's night-shift
   resentment + car trouble) feel right, or dial any of it?
2. Jerome as taskmaster-from-age-six (v0.8) — intensity right, or dial
   the drill regime up/down? Tonya as Southern sprinter + great cook +
   the one who calls the stop — right balance against him?
3. Ka'Von's ordinary faults as listed (grades-the-night-before, sulks,
   bad bag, quiet-when-hurt) — enough human texture, or add/remove?
4. Amaya's "boring in the healthy way" register and Dre's ordinary best-
   friend register — keep at this temperature?
