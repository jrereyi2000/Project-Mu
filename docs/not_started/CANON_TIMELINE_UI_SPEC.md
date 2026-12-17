# Canon Timeline UI — design spec

**Status:** draft for JR · 2026-12-17 · canon-ui (claude-opus-5-5), from HANDOFF M-5414
**Companions:** [`canon_timeline_ui_wireframe.html`](canon_timeline_ui_wireframe.html) (clickable, open in a browser) ·
[`CANON_TIMELINE_UI_BACKEND_CONTEXT.md`](CANON_TIMELINE_UI_BACKEND_CONTEXT.md) (data sources and shapes) ·
[`CANON_TIMELINE_UI_IMPLEMENTATION_PROMPT.md`](CANON_TIMELINE_UI_IMPLEMENTATION_PROMPT.md) (the AI Studio prompt)
**Scope:** design only. No production code, no `Mu_Network/` edits, no canon edits.

> **This spec is not a 1:1 mapping of the backend.** It does not turn each canon file into a
> fixed page. It defines a **generic surface**: a small set of render primitives, an entity
> store, and a view manifest. The curated views below are *examples written in the manifest*,
> not hardcoded screens. New canon information, or a new way of showing it, arrives as data or
> as a manifest entry, and the running UI re-renders without a code change.

---

## 1. Goals and non-goals

**Goals**

1. **One place to see the canon on a clock.** The four lives, the eras, the gates in the
   future-canon register, and each season's weeks, on one timeline JR can filter and zoom.
2. **The surface JR lives in: Week/Chapter review.** Beat sheet, scene cards, save facts, the
   phone issue, open questions, comments and the approval state, on one screen.
3. **Collaboration.** JR, the canon-writing agents and future writers can comment, propose and
   move work through review. Only JR approves or rejects.
4. **Generic and live.** Any new entity type, field, status or view can be shown without new
   code, and arrives while the UI is open.
5. **Standalone and importable.** Built as its own module, imported into `Mu_Network` later
   with no dependency on Mu internals.

**Non-goals**

- Not an editor of canon prose. Markdown is read and rendered; writing the canon stays with the
  agents and JR in the repo. (A later phase may let JR edit a status or answer a question,
  which writes a *proposal*, never the canon file directly.)
- Not a 1:1 mirror of `docs/canonical_profiles/`. Files are sources; the UI shows entities.
- Not a replacement for the coordination board, the phone sim (MuPhone) or the save reader.
- Not the authority. JR's authority stays server-held (the coordination plane's JR token);
  the UI only carries it.
- No image generation, no likeness work; it displays existing `appearances/` previews.

## 2. Personas

| Persona | Needs | Can |
|---|---|---|
| **JR — showrunner** | See what needs him, read a week end to end, decide fast, leave a note. Mostly desktop; sometimes phone over Tailscale. | Read, comment, move status, **approve / reject**, answer a decision, edit the manifest. |
| **Canon-writing agents** (`canon-timeline`, `creative-beats`, future writers' rooms) | Publish new records and new views without asking for code; see JR's comments and decisions as data. | Read, comment, propose status (`draft → in-review`), push entities and manifest patches through the adapter. **Never approve.** |
| **Future writers / readers** | Browse the bible, the timeline and a season with context. | Read and comment (configurable). |

## 3. The generic surface model

Four parts: **entities** (what exists), **primitives** (how a thing can be drawn), the
**manifest** (which primitives, arranged how, over which entities), and the **adapter** (where
entities and manifests come from, and how updates arrive).

### 3.1 Entities

Everything the UI shows is an entity in one store. The UI knows the envelope, never a fixed
schema per type.

```ts
type EntityId = string;            // "<type>:<slug>", e.g. "person:franklin", "week:2028-W01"
interface Entity {
  id: EntityId;
  type: string;                    // open set: person, event, week, scene, factbox, phone, ...
  title: string;
  status?: string;                 // any value in the status registry (3.5); unknown = neutral
  date?: string;                   // ISO date or partial ("2029", "2029-12") for clock placement
  end?: string;                    // optional span end
  tags?: string[];
  img?: string;                    // resolved URL (adapter resolves repo paths)
  fields: Record<string, unknown>; // free-form; renderers read paths like "fields.week"
  links?: { rel: string; to: EntityId }[];   // explicit cross-links
  source?: { path: string; anchor?: string; line?: number; sha?: string };
  rev?: string;                    // content hash or version for change detection
  provenance?: "save" | "canon" | "draft" | "placeholder";   // drives the PLACEHOLDER marking
}
```

**Known types today** (examples, not a closed list): `person`, `event`, `season`, `week`,
`chapter`, `scene`, `factbox`, `phone`, `relationship`, `arc`, `trope`, `census`, `seed`,
`namepool`, `name`, `nickname`, `question`, `decision`, `comment`. A new type needs no code:
any block can query it, and the fallback renderer shows it as a table.

**Links.** Explicit `links[]` plus implicit links: any field value that is a known
`EntityId` (e.g. `fields.week = "week:2028-W01"`) is a link. The detail drawer lists both
directions ("Linked (n)").

### 3.2 Primitives (block types)

A block is one rectangle in a view. Each block type is a renderer registered by name. The
first set (all present in the wireframe):

| Type | Shows | Key props |
|---|---|---|
| `timeline` | entities with `date` on swimlanes; diamonds for points, bars for `end` spans; solid = fixed status, hollow = open | `laneBy`, `lanes[]`, `zoom[][]`, `filters[]` |
| `board` | kanban columns grouped by a field | `groupBy`, `columns[]`, `card{sub,body,foot}` |
| `cards` | a card grid | `sub`, `body`, `foot`, `avatar`, `width` |
| `table` | rows × chosen columns; sortable; filter chips | `columns[]`, `filters[]` |
| `markdown` | rendered markdown (inline or from a source file + heading anchor) | `md` or `source{path,anchor}` |
| `factbox` | key numbers + a line score; provenance line | `keys[]`, `quarters` path |
| `kpi` | counts by a field, or sums | `countBy` / `sumField`, `labelField` |
| `graph` | node-link web (people ↔ relationships) | `nodeType`, edge `a`/`b` paths |
| `matrix` | rows × columns presence grid (e.g. arcs × tropes) | `rowsFrom`, `colsFrom` |
| `gallery` | images with captions and initials fallback | `items[]` or a query |
| `phone` | a phone-frame rendering of a phone issue | `messages` path |
| `list` | compact status + title lines | — |
| `record` | one entity's fields as a definition list | — |
| `comments` | the thread on one entity, with a composer | — |
| `approval` | status, allowed transitions, history | — |
| `log` | the live event stream | — |

**Fallback rule.** An unknown block type renders the block's query as a `table` (title, type,
status) with a one-line notice. An unknown status renders as a neutral chip. A block that
throws renders an inline error and never takes the view down. A new primitive is added by
registering a renderer (`registerBlock("swimlane-heatmap", Component)`); a manifest that names
it before it is shipped still works through the fallback.

### 3.3 Queries

Blocks select entities with a small declarative query, not code:

```ts
interface Query {
  id?: EntityId;                         // one entity
  type?: string | string[];
  where?: Record<string, Scalar | Scalar[] | { gte?: Scalar; lte?: Scalar; contains?: Scalar; exists?: boolean }>;
  // keys are paths: "status", "year", "fields.week", "fields.tier", "tags"
  sort?: string | { by: string; dir: "asc" | "desc" }[];
  limit?: number;
  link?: { from: EntityId; rel?: string };   // entities linked to/from one entity
}
```

`$focus` may appear as a value: it resolves to the view's focus entity (from the route), so
one "Week review" view definition serves every week (`#canon/week/week:2028-W02`).

### 3.4 The view manifest

```ts
interface Manifest {
  version: number;                 // monotonically increasing; UI shows "LIVE · vN"
  views: View[];
  statuses?: StatusDef[];          // extends/overrides the status registry (3.5)
  types?: Record<string, { label?: string; icon?: string; defaultBlock?: string; titleField?: string }>;
}
interface View {
  id: string;                      // route segment: #canon/<id>
  title: string;
  group?: string;                  // rail section
  subtitle?: string;
  focus?: "param" | EntityId;      // "param" = take the focus id from the route
  layout?: "grid" | "stack";       // grid = 12 columns; stack = one column
  blocks: Block[];
  owner?: string;                  // who added it (agent label or "jr")
  placeholder?: boolean;
}
interface Block {
  id: string;                      // stable; used for flash-on-change, comments and filters state
  type: string;                    // a registered primitive; unknown -> fallback
  title?: string;
  query?: Query;
  props?: Record<string, unknown>;
  span?: number;                   // 1..12 columns on desktop
  minSpan?: number;
  placeholder?: boolean;
}
```

**Manifest merge.** The UI loads a base manifest (shipped with the module) and then any number
of **layers** from the adapter, in order: `base` → `project` (repo file) → `agent:<label>` →
`user:jr` (local overrides). A layer is either a whole manifest or a JSON patch (RFC 6902 or a
simple `{ addBlock, moveBlock, removeBlock, addView }` op list). Later layers win. JR's local
layer is kept per browser and can be reset. Each block records which layer put it there.

**How an agent adds a view or block without code.** It writes a manifest layer (for example
`docs/canonical_profiles/ui/manifests/canon-timeline.json`) or posts one to the adapter
endpoint. The adapter emits `manifest` with the new version; the UI re-renders, flashes the new
block, and adds an entry to the live log. The wireframe's **▶ SIMULATE UPDATE** shows four such
arrivals (two data, two manifest), and the **{ } MANIFEST** editor shows the same by hand.

### 3.5 Status registry

Statuses are data. The base set comes from the canon files; manifests may add more.

| Status | Family | Meaning (source) | Colour | Glyph |
|---|---|---|---|---|
| `FIXED-JR` | canon | JR decided it; binding (README, FUTURE_CANON) | red `#e31837` | solid |
| `CANON-SPEC` | canon | from spec / migrations / the save | ink `#101114` | solid |
| `PLANNED` | register | story intent, adjustable until played | blue `#2f62c9` | hollow |
| `TBD`, `TBD-JR`, `TBD-RTG`, `TBD-SIM` | open | waits for JR / for the game / for the sim | amber `#a86a00` | hollow |
| `INVENTED-DRAFT` | draft | drafted, never approved | violet `#7a45b8` | hollow |
| `draft`, `in-review`, `approved`, `rejected`, `captured` | workflow | the approval machine (§6.2) | grey / amber / green `#1d7f47` / red / ink | — |
| `CONFIRMED`, `DEFERRED`, `PENDING`, `NEW` | reconciliation | season-summary reconciliation | green / blue / amber / ink | — |
| `PLACEHOLDER` | demo | invented by the UI or a demo, never canon | pink `#d14f9a`, dashed outline | dashed |

Colour is never the only signal: every chip carries its label, and the timeline uses solid vs
hollow for fixed vs open.

### 3.6 The data adapter

The UI never reads files or URLs directly; it talks to one interface. The module ships two
adapters and a contract for more.

```ts
interface CanonAdapter {
  load(): Promise<{ entities: Entity[]; manifest: Manifest | ManifestLayer[] }>;
  subscribe(onEvent: (e: CanonEvent) => void): () => void;     // live updates
  resolveAsset?(repoPath: string): string;                    // repo path -> URL
  readSource?(path: string, anchor?: string): Promise<string>; // raw markdown for markdown blocks
  // collaboration (optional; absent = read-only + local-only collaboration)
  comment?(entityId: EntityId, text: string): Promise<Comment>;
  transition?(entityId: EntityId, to: string, note?: string): Promise<Transition>;  // JR-gated server-side
  answer?(questionId: EntityId, answer: string): Promise<void>;
}
type CanonEvent =
  | { kind: "entity.upsert"; entity: Entity; by?: string; rev?: string }
  | { kind: "entity.remove"; id: EntityId; by?: string }
  | { kind: "manifest"; layer: string; manifest?: Manifest; patch?: unknown; version: number; by?: string }
  | { kind: "comment"; comment: Comment }
  | { kind: "transition"; transition: Transition }
  | { kind: "snapshot"; rev: string };                         // "reload everything"
```

- **`StaticAdapter`** — takes a JSON bundle (`canon.bundle.json`: `{entities, manifest}`) by
  URL or import. `subscribe` polls the URL's `ETag`/`rev` every *n* seconds (default 5). This is
  the first deliverable: a Python or Node script in the repo can emit the bundle from the canon
  files, and the UI is live as soon as the bundle is rewritten.
- **`SSEAdapter`** — `GET {base}/canon/bundle` once, then `EventSource({base}/canon/events)`
  for `CanonEvent`s; `POST` endpoints for comments and transitions. This is the target once a
  canon endpoint exists (none exists today; see the backend context §8).
- **`MemoryAdapter`** — in-process, for tests and the demo; exposes `push(event)`.

**Live-update contract.** (1) Every event is idempotent; an `entity.upsert` with an unchanged
`rev` is dropped. (2) The UI applies events in arrival order and re-renders only blocks whose
query matches the changed entity (or every block for a manifest change). (3) A block whose
content changed flashes once (respecting reduced motion) and the change goes in the live log
with `by`. (4) If the stream drops, the UI shows **OFFLINE · retrying** and falls back to
polling; on reconnect it asks for a `snapshot`. (5) Open drawers, filters, zoom and scroll
survive a re-render.

## 4. Curated default views (written in the manifest)

Each is a manifest entry built on §3; the wireframe ships all of them.

| View | Route | Blocks (type) |
|---|---|---|
| **Timeline** | `#canon/timeline` | master clock (`timeline`, lanes Franklin/Davis/Crawford/Whitfield, zoom 2026–39 / 2004–39 / 2028–31, status filters) · upcoming gates (`table`) · register counts (`kpi`) |
| **Season workspace** | `#canon/season/<year>` | week board (`board` by status) · capture summary (`table`) · year in one paragraph (`markdown` from `season-summary.md`) · future-canon reconciliation (`table`, later) |
| **Week / Chapter review** | `#canon/week/<weekId>` | approval (`approval`) · facts (`factbox`) · scene cards (`cards`) · phone issue (`phone`) · open questions on this week (`list`) · comments (`comments`) · beat sheet text (`markdown`, sections by anchor) |
| **Cast** | `#canon/cast` | principals (`cards` with faces) · appearance previews (`gallery`) · Tier 2 table · tier filter (3 → -1) · aliases/nicknames (`table`, added live in the demo) |
| **Relationships & Romance** | `#canon/relationships` | web (`graph`) · edges (`table`) · the three arcs (`cards`) · trope matrix (`matrix`) |
| **Future canon** | `#canon/future` | register (`table` with status filters and source links) · reconciliation (`markdown`/`table`) |
| **World & names** | `#canon/world` | census counts (`kpi`) · ULM census by bucket and college seeds (`table`) · Tier 0 seeds · Tier -1 log and pool (`record`) · promotion (`board` Tier -1 → 0 → 1 → 2) |
| **Decisions** | `#canon/decisions` | every open question for JR with where it was asked (`table`) · live log (`log`) |
| **Search / command palette** | `Ctrl/Cmd+K` | fuzzy search over views and entities; `>` for commands (open manifest, reset, simulate in demo) |

The rail is generated from `manifest.views` grouped by `group`; a view an agent adds appears
in the rail with its owner shown on hover.

## 5. Design system

Matches `Mu_Network/src/index.css` so the import looks native.

- **Tokens:** ink `#101114`, charcoal `#1b1d21`, paper `#f4f3f0`, white, red `#e31837`
  (accent), red-text `#c4162f` (red on paper, ≥ 4.5:1), greys `#e7e5e0 / #c2c0bb`, muted text
  `#5c5d63`. Status colours from §3.5. All live as CSS custom properties under the module
  prefix (`--cn-*`) with Mu's tokens as fallbacks: `--cn-ink: var(--ink, #101114)`.
- **Type:** Archivo (UI, headings 800 weight, uppercase block titles with 0.08em tracking);
  Roboto Mono for metadata, chips, IDs, numbers. Scale from Mu (`--fs-10` … `--fs-28` here).
  Do not import fonts in the module; inherit Mu's, fall back to system sans/mono.
- **Spacing:** 4-px base; block gap 14 px; block padding 12 px; radius 2 px (Mu is square).
- **Layout:** top bar 52 px (ink), left rail 220 px (charcoal), 12-column content grid;
  detail drawer 440 px from the right.
- **Breakpoints:** ≥ 1100 px: 12 columns. 760–1100: 6 columns, blocks clamp to full width.
  < 760: rail becomes a horizontal tab strip, drawer is full-screen, timeline scrolls
  horizontally, manifest editor stacks.
- **Motion:** 180 ms drawer slide, 1.6 s change flash, pulse on LIVE. All off under
  `prefers-reduced-motion`.
- **Accessibility:** WCAG 2.2 AA. Chips have text, not just colour. Every clickable card,
  timeline mark and graph node is a button or has `role="button"` + keyboard. Visible focus
  ring (2 px red). Drawer and dialogs trap focus and close on Esc. Live log and toasts use
  `aria-live="polite"`. Timeline marks carry a `title` and an accessible name
  (date · title · status). Graph has a table twin (the Edges block).
- **Placeholder marking:** anything with `provenance: "placeholder"` or status `PLACEHOLDER`
  gets a dashed pink outline and a chip. The UI never shows invented content unmarked.

## 6. Collaboration model

### 6.1 Comments and annotations
- A comment attaches to an entity id, optionally to an anchor inside it
  (`{entityId, anchor: "scene-3/beats/2"}`) for line-level notes on markdown.
- Author is the acting identity (JR, an agent label, a writer). Threads, replies, resolve.
- Agents read comments as data (the adapter exposes them) so a JR note on a scene card
  reaches `creative-beats` without anyone copying it.

### 6.2 Approval transitions (JR authority)

```
draft ──▶ in-review ──▶ approved
  ▲           │  └────▶ rejected ──▶ draft
  └───────────┘ (send back)        approved ──▶ in-review (reopen)
captured ──▶ in-review
```

- `approved` and `rejected` are **JR only**. In the UI the buttons are disabled for others. On
  the server they require JR's token (`X-Mu-JR-Token`, as on the coordination plane); the UI
  never stores or asserts the token itself and cannot fake it.
- An approval of a draft does **not** edit canon. It records a decision (who, when, from → to,
  note, entity `rev`) that the canon-writing agent acts on. If the entity's `rev` changed after
  the approval, the approval is flagged **stale** and the item returns to `in-review`.
- Canon tags (`FIXED-JR`, `PLANNED` …) are not workflow states; the UI can *propose* a tag
  change (a decision for JR) but never sets one.

### 6.3 Decision inbox
Every `question` entity with an open status, plus every item in `in-review`, appears in the
Decisions view and as a count badge in the top bar. JR can answer inline; the answer is a
`decision` entity linked to the question.

### 6.4 History and audit
Every comment, transition and manifest change is an event with `by`, time and the entity `rev`.
The entity drawer shows its history; the Decisions view shows the stream.

### 6.5 Persistence
- **Phase 1 (local):** comments, transitions and JR's manifest layer in `localStorage`
  (namespaced `mu-canon-ui/…`), with **Export JSON** so JR can hand them to an agent.
- **Phase 2 (API):** the adapter's `comment` / `transition` / `answer` endpoints, written to
  the coordination plane or a canon review store (a repo decision — open question Q4).

## 7. Standalone module boundary

The module is built alone (in AI Studio or a fresh Vite project) and imported into `Mu_Network`
later. It must not import anything from Mu.

- **Package:** `canon-ui/` with entry `src/index.ts`.
- **Entry component:**

```tsx
export interface CanonWorkspaceProps {
  adapter: CanonAdapter;                 // required; StaticAdapter/SSEAdapter/MemoryAdapter exported
  routePrefix?: string;                  // default "#canon"; the module owns routes under it
  identity?: { id: string; role: "jr" | "agent" | "writer"; label?: string };
  baseManifest?: Manifest;               // default: the curated views
  blocks?: Record<string, BlockRenderer>;// extra primitives
  onNavigateOutside?: (hash: string) => void;  // links to Mu pages (e.g. #player-123)
  className?: string;
}
export function CanonWorkspace(props: CanonWorkspaceProps): JSX.Element;
export { StaticAdapter, SSEAdapter, MemoryAdapter, registerBlock };
export type { Entity, Manifest, View, Block, Query, CanonAdapter, CanonEvent };
```

- **Routing:** hash routes under the prefix, matching Mu's hash router:
  `#canon` → first view; `#canon/<viewId>`; `#canon/<viewId>/<entityId>` (drawer open);
  `#canon/week/<weekId>` (focus param). The module listens to `hashchange` and ignores hashes
  outside its prefix. In Mu, `App.tsx` adds one branch: `route.startsWith("#canon")` →
  `<CanonWorkspace …/>`. Standalone, `main.tsx` mounts it full-page.
- **CSS scoping:** one stylesheet, every class prefixed `cn-`, every custom property `--cn-*`,
  all rules under a root `.cn-root`. No global element selectors, no resets outside `.cn-root`,
  no Tailwind dependency (Mu has Tailwind 4, but the module must not need it).
- **Dependencies:** React 19 and React DOM as **peer** dependencies; no others at runtime
  (markdown via a tiny internal renderer or one small library if JR allows — open question Q6).
  No fetch libraries, no state libraries, no chart libraries; SVG by hand.
- **File layout:**

```
canon-ui/
  src/index.ts                 exports
  src/CanonWorkspace.tsx       shell: top bar, rail, grid, drawer, palette, manifest editor
  src/store/                   entity store, query engine, manifest merge, event reducer
  src/adapters/                static.ts, sse.ts, memory.ts, types.ts
  src/blocks/                  one file per primitive + registry.ts + Fallback.tsx
  src/collab/                  comments, approval machine, local persistence
  src/styles/canon.css         cn- prefixed, tokens
  src/manifests/default.json   the curated views
  fixtures/canon.bundle.json   real canon sample (from the wireframe) for dev and tests
  tests/                       vitest + @testing-library/react
  demo/main.tsx                standalone mount with MemoryAdapter + simulate panel
```

- **Build / test:** Vite library mode (`build.lib`, ES module, React external); `tsc --noEmit`
  strict; Vitest + Testing Library for the store, query engine, manifest merge, approval
  machine and each block's fallback; one Playwright smoke run of the demo if available.

## 8. Phases

| Phase | Delivers | Exit |
|---|---|---|
| **0 — wireframe** (this) | Clickable HTML, this spec, backend context, AI Studio prompt | JR reacts |
| **1 — module, static data** | `CanonWorkspace` with all §3 primitives, `StaticAdapter` polling a bundle, `MemoryAdapter` demo, curated views, local comments/approvals | Acceptance criteria in the prompt pass; imports into Mu with one `App.tsx` branch |
| **2 — bundle exporter** (repo side, separate work) | A script that reads `docs/canonical_profiles` and writes `canon.bundle.json` + manifest layers | Bundle regenerates after an agent commit; UI live within the poll interval |
| **3 — live API** (repo side) | `/canon/bundle`, `/canon/events` (SSE), comment/transition endpoints with JR token | Agents push events; JR approvals land as decisions |
| **4 — deeper review** | Markdown anchor comments, diff between beat-sheet versions, stale-approval flow, answer-in-place | — |

## 9. Risks

| Risk | Mitigation |
|---|---|
| Markdown is the real source and is irregular (tables, bold labels, free prose) | The exporter (phase 2) owns parsing; the UI only takes entities. Unparsed sections still render as `markdown` blocks by anchor. |
| A generic surface feels generic | Curated views are tuned with real data; primitives have good defaults (status colours, solid/hollow, faces). |
| Agents push noisy or broken manifests | Validate on receipt; an invalid layer is rejected with a log line and never replaces a good one; JR can disable a layer. |
| Approval taken as canon edit | Approvals are decisions; agents apply them; the stale-rev rule catches drift. |
| Authority spoofing from the browser | JR actions need the server-held token; the UI shows the role but enforces nothing it can't prove. |
| CSS collisions on import | `cn-` prefix, `.cn-root` scope, no globals; checked by mounting inside Mu's shell. |
| Large timeline crowding | Row stacking, hidden labels with hover/focus reveal, zoom presets, filters. |
| Images missing or large | Initials fallback; use `previews/*.webp`, never `sheet/*.png`. |

## 10. Open questions for JR

1. **Where do comments and approvals live** in phase 3 — the coordination plane (`mu_coord`),
   a new canon review table, or files under `docs/canonical_profiles/ui/`?
2. **Who may edit the manifest** — any agent (layered, JR can disable) or only `canon-timeline`?
3. **Phone access:** should the workspace be reachable from JR's phone over Tailscale
   (read + approve), or desktop only?
4. **Writers' access:** can future writers comment, or read only?
5. **Week review default:** should W1 open on the beat sheet text, or on the scene cards
   (wireframe: cards)?
6. **Markdown library:** allow one small dependency (e.g. `marked`), or keep the internal
   renderer?
7. **Where it mounts in Mu:** a top-level `#canon` page in the nav, or hidden (JR-only link)?

## 11. Demo and rationale notes

- **Why entities + manifest rather than pages:** the canon grows by kinds the UI can't
  predict (the census did not exist two weeks ago; the name index is a few days old). A page per
  file would need code each time. A typed envelope + query + primitive covers the new thing on
  day one (fallback table), and a better view is one manifest edit away.
- **Why the timeline is the home:** JR's canon is organised by time (births, gates, seasons,
  weeks). Every other view is reachable from a mark on the clock.
- **The demo:** in the wireframe press **▶ SIMULATE UPDATE** four times: (1) data — W2 moves to
  review and the week board re-sorts; (2) manifest — `canon-timeline` adds a Nicknames block to
  Cast from `LEDGER.md` data; (3) data — a PLACEHOLDER event lands on the clock; (4) manifest —
  a whole new **Season 2029** view appears in the rail. Then open **{ } MANIFEST**, change a
  `span` or add a block, **Apply**. Switch the role selector to *writer* to see approve/reject
  disabled.
- **Data honesty:** wireframe data is copied from the canon files on 2026-12-17; scene cards
  S4–S5 show "—" where the beat sheet's want/turn were not copied; the one seeded comment and
  the demo event are marked PLACEHOLDER.
