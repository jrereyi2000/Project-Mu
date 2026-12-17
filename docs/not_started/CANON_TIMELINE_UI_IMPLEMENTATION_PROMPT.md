# Canon Timeline UI — implementation prompt (for an AI Studio agent)

**Status:** ready for JR · 2026-12-17 · canon-ui (claude-opus-5-5)
**How to use:** start a new AI Studio build chat. Attach the three files listed under
"Attachments", then paste everything between the two `=====` lines as the first message.
Answer the agent's questions from the spec's open questions (§10) if it asks; otherwise let it
work milestone by milestone and check each milestone's acceptance list before saying "next".

**Attachments (from `docs/not_started/`):**
1. `canon_timeline_ui_wireframe.html` — the clickable wireframe; its `ENTITIES` array and
   `DEFAULT_MANIFEST` are the fixture data and the default views.
2. `CANON_TIMELINE_UI_SPEC.md` — the design spec (the contract).
3. `CANON_TIMELINE_UI_BACKEND_CONTEXT.md` — where the data comes from and its shapes.

Optional, for look and feel: `Mu_Network/src/index.css` (first 40 lines: the tokens) and
`Mu_Network/src/App.tsx` (the hash router the module will plug into).

=====

You are building **`canon-ui`**, a standalone React + TypeScript module: a live, collaborative
workspace for viewing and reviewing a fiction project's **canon timeline**. It will later be
imported into an existing app (Mu_Network: React 19, TypeScript 5.7, Vite 8, hash routing). I
have attached a clickable HTML wireframe, a design spec and a backend-context document. **The
spec is the contract. The wireframe shows the intended behaviour and holds the fixture data.**
Read all three before writing code, then tell me in ≤10 lines what you will build and any
spec conflicts you found.

## What it is — read this twice

This is a **generic, extensible surface**, **not a 1:1 mapping** of the backend files to fixed
pages. The UI knows four things:

1. **Entities** — one flat store of records with an envelope (`id`, `type`, `title`, `status`,
   `date`, `fields`, `links`, `source`, `rev`, `provenance`); `type` and `fields` are open.
2. **Block primitives** — renderers registered by name: `timeline`, `board`, `cards`, `table`,
   `markdown`, `factbox`, `kpi`, `graph`, `matrix`, `gallery`, `phone`, `list`, `record`,
   `comments`, `approval`, `log`.
3. **A view manifest** (JSON) — views → blocks → `{type, query, props, span}`. Every screen,
   including the curated ones, is a manifest entry. **No view may be hardcoded in a component.**
4. **A data adapter** — the only way data and manifests get in, and how live updates arrive.

"**Live updating**" means: while the UI is running, a new or changed entity, or a new or
changed manifest (layer or patch), arrives through the adapter and the UI re-renders the
affected blocks — **with no code change and no reload**. An agent adding a new panel, or a whole
new view, must be possible by publishing JSON only.

Robustness is required: an unknown block type renders a fallback table of its query; an
unknown status renders a neutral chip; a block that throws shows an inline error and the rest of
the view keeps working; an invalid manifest layer is rejected with a log line and never replaces
a valid one.

## Module contract (implement exactly)

```tsx
// src/index.ts
export function CanonWorkspace(props: CanonWorkspaceProps): JSX.Element;
export interface CanonWorkspaceProps {
  adapter: CanonAdapter;
  routePrefix?: string;                    // default "#canon"
  identity?: { id: string; role: "jr" | "agent" | "writer"; label?: string };
  baseManifest?: Manifest;                 // default: src/manifests/default.json
  blocks?: Record<string, BlockRenderer>;  // extra primitives merged into the registry
  onNavigateOutside?: (hash: string) => void;
  className?: string;
}
export { StaticAdapter, SSEAdapter, MemoryAdapter, registerBlock };
export type { Entity, EntityId, Manifest, ManifestLayer, View, Block, Query,
              CanonAdapter, CanonEvent, BlockRenderer, Comment, Transition };
```

Use the type definitions in spec §3.1 (Entity), §3.3 (Query), §3.4 (Manifest/View/Block) and
§3.6 (CanonAdapter, CanonEvent) verbatim. `BlockRenderer` is
`(p: { block: Block; entities: Entity[]; ctx: BlockContext }) => ReactNode`, where `ctx` gives
`openEntity(id)`, `identity`, `focusId`, `resolveAsset`, `status(id)` (effective status after
local transitions) and per-block UI state (filters, zoom).

**Adapters**
- `MemoryAdapter(bundle)` with `push(event: CanonEvent)` — for the demo and tests.
- `StaticAdapter({ url, pollMs = 5000 })` — fetches `{entities, manifest}` JSON; polls with
  `If-None-Match`/`ETag` (fallback: compare a `rev` field); emits `snapshot` + diffs as
  `entity.upsert` / `entity.remove` / `manifest` events.
- `SSEAdapter({ base })` — `GET {base}/canon/bundle`, then `EventSource({base}/canon/events)`
  carrying `CanonEvent` JSON; `POST {base}/canon/comments`, `POST {base}/canon/transitions`.
  Reconnect with backoff; show **OFFLINE · retrying** in the top bar while down; request a
  snapshot on reconnect. (No server exists yet: build it against a tiny mock in tests.)

**Routing:** hash routes under `routePrefix`: `#canon` → first view; `#canon/<viewId>`;
`#canon/<viewId>/<entityId>` opens the detail drawer; a view with `focus: "param"` takes the
entity id from the route (`#canon/week/week:2028-W02`) and resolves `"$focus"` in its queries.
Ignore hashes outside the prefix. Do not use a router library.

**Styling:** one stylesheet `src/styles/canon.css`; every class `cn-…`, every custom property
`--cn-…`, all rules under `.cn-root`; tokens fall back to the host's: `--cn-ink: var(--ink, #101114)`,
charcoal `#1b1d21`, paper `#f4f3f0`, red `#e31837`, red text `#c4162f`, greys `#e7e5e0 / #c2c0bb`,
muted `#5c5d63`; font `var(--font-sans, Archivo, system-ui)` / `var(--font-mono, "Roboto Mono", ui-monospace)`.
Status colours and solid/hollow rules from spec §3.5. **No Tailwind, no global selectors, no
font loading, no CSS-in-JS library.** Match the wireframe's look (square corners, ink top bar,
charcoal rail, uppercase mono block titles).

**Dependencies:** `react` and `react-dom` ^19 as peerDependencies only. Dev: `vite`,
`typescript`, `vitest`, `@testing-library/react`, `jsdom`. **No other runtime dependencies**
(no router, no state library, no chart library, no date library; SVG by hand; a ~100-line
internal markdown renderer covering headings, paragraphs, bold/italic, links, lists, tables,
blockquotes and code — escape all HTML).

## Behaviour to build (match the wireframe)

- **Shell:** top bar (brand, ⌘K search, MANIFEST button, LIVE · v*n* / OFFLINE indicator,
  decision count badge, identity), rail generated from `manifest.views` grouped by `group`,
  12-column grid of blocks by `span`, right detail drawer, command palette, manifest editor.
- **Detail drawer:** chip, type, title, image or initials, fields as a definition list,
  source path, id, **linked entities in both directions** (explicit `links` + any field whose
  value is a known entity id + `fields.who` slugs), approval panel, comment thread.
- **Timeline block:** lanes from `props.lanes` plus any extra lane found in data; points as
  diamonds (solid for `FIXED-JR`/`CANON-SPEC`/`approved`, hollow otherwise), `end` as a span
  bar; zoom presets from `props.zoom`; status filter chips; **row stacking so labels never
  overlap** (hide labels that still collide; reveal on hover/focus); horizontal scroll on
  narrow screens; every mark is a keyboard-focusable button with an accessible name
  `date · title · status`.
- **Board / cards / table / kpi / matrix / graph / gallery / phone / factbox / markdown /
  list / record / comments / approval / log**: as in the wireframe and spec §3.2.
- **Command palette:** `Ctrl/Cmd+K` only while the route is under the prefix; fuzzy match on
  view titles and entity titles/types; arrow keys + Enter; `>` prefix lists commands (open
  manifest editor, reset local layer, export local data, and in the demo "simulate update").
- **Manifest editor:** shows the merged manifest; edits are saved as JR's local layer
  (`user:jr`) in localStorage; Apply validates (views array; each view `id` + `blocks[]`; each
  block `id` + `type`), bumps the version, re-renders; errors show inline; Reset removes the
  local layer. Show which layer each block came from.
- **Manifest layers:** base → project → `agent:<label>` → `user:jr`; whole-manifest or op-list
  patches (`addView`, `addBlock {viewId, block, index?}`, `moveBlock`, `removeBlock`,
  `updateBlock`); later wins.
- **Collaboration (local, phase 1):** comments per entity (optionally with an `anchor`),
  approval state machine `draft → in-review → approved | rejected`, `rejected → draft`,
  `approved → in-review`, `captured → in-review`. **`approved` and `rejected` are allowed only
  when `identity.role === "jr"`**; buttons are disabled with a tooltip otherwise. A transition
  records `{from, to, by, at, rev}`; if the entity's `rev` later changes, mark the approval
  **stale** and show it back in review. Persist in localStorage under `mu-canon-ui/…`; offer
  **Export JSON**. When the adapter implements `comment`/`transition`, call it instead and treat
  a 401/403 as "JR token required" (never prompt for or store a token).
- **Live updates:** apply `CanonEvent`s idempotently (drop an upsert whose `rev` is unchanged);
  re-render only blocks whose query matches a changed entity, all blocks for a manifest change;
  flash changed blocks once (none under `prefers-reduced-motion`); append to the live log with
  `by`; keep drawer, filters, zoom and scroll position across re-renders.
- **Placeholder honesty:** entities with `provenance: "placeholder"` or status `PLACEHOLDER`
  render with a dashed pink outline and a chip. Never invent canon content outside fixtures
  marked this way.
- **Responsive:** ≥1100 px 12 columns; 760–1100 px 6 columns (blocks full width); <760 px rail
  becomes a horizontal tab strip, drawer full screen.
- **Accessibility:** WCAG 2.2 AA contrast; visible focus ring; dialogs and drawer trap focus
  and close on Esc; toasts and log `aria-live="polite"`; graph has a table twin.

## Fixtures and demo

- Convert the wireframe's `ENTITIES` and `DEFAULT_MANIFEST` into
  `fixtures/canon.bundle.json` and `src/manifests/default.json`. Keep every value as in the
  wireframe (it is real canon). Generalise the week-review view to `focus: "param"` with route
  `#canon/week/<id>` and `"$focus"` in its queries, defaulting to `week:2028-W01`.
  Image paths: keep the repo-relative path in `img` and resolve through `resolveAsset`
  (default: prefix with a configurable `assetBase`); fall back to initials on error.
- `demo/main.tsx`: mounts `CanonWorkspace` full page with a `MemoryAdapter` and a small
  floating **Simulate** panel that reproduces the wireframe's four steps (W2 moves to review;
  an agent manifest layer adds a Nicknames table to Cast; a PLACEHOLDER event arrives on the
  clock; an agent layer adds a "Season 2029" view) plus a "push custom JSON event" textarea.
  Add an identity switcher (JR / agent / writer) to the demo only.

## File layout

```
canon-ui/
  package.json  tsconfig.json  vite.config.ts  index.html (demo)  README.md
  src/index.ts  src/CanonWorkspace.tsx
  src/store/{entities.ts,query.ts,manifest.ts,events.ts,status.ts}
  src/adapters/{types.ts,memory.ts,static.ts,sse.ts}
  src/blocks/{registry.ts,Fallback.tsx,Timeline.tsx,Board.tsx,Cards.tsx,Table.tsx,Markdown.tsx,
              FactBox.tsx,Kpi.tsx,Graph.tsx,Matrix.tsx,Gallery.tsx,Phone.tsx,List.tsx,Record.tsx,
              Comments.tsx,Approval.tsx,Log.tsx}
  src/shell/{TopBar.tsx,Rail.tsx,Drawer.tsx,Palette.tsx,ManifestEditor.tsx,router.ts}
  src/collab/{comments.ts,approval.ts,persist.ts}
  src/lib/{markdown.ts,format.ts}
  src/styles/canon.css
  src/manifests/default.json
  fixtures/canon.bundle.json
  demo/main.tsx
  tests/*.test.ts(x)
```

`vite.config.ts` builds a library (`build.lib`, ES module, `react`/`react-dom`/`react/jsx-runtime`
external) and serves the demo in dev. TypeScript `strict: true`, no `any` in exported types.

## Milestones (stop after each and report what passes)

1. **Core:** types, entity store, query engine (paths, `gte/lte/contains/exists`, arrays,
   `$focus`, sort, limit), status registry, manifest validate + layer merge + patch ops, event
   reducer. Unit tests for each. No UI yet.
2. **Shell:** router, top bar, rail, grid, drawer, palette, manifest editor, fallback block,
   error boundary per block, `MemoryAdapter`, demo mounting the fixtures. Tables and cards only.
3. **Primitives:** every block type in §3.2 of the spec, matching the wireframe; timeline row
   stacking and zoom; graph with table twin.
4. **Collaboration + live:** comments, approval machine with role gate and stale rule, local
   persistence and export, live-update flash/log, Simulate panel; `StaticAdapter` with polling.
5. **SSE + polish:** `SSEAdapter` against a mock, offline state, responsive breakpoints,
   accessibility pass, reduced motion, README with the import recipe below.

## Import recipe (put in README)

In Mu_Network's `src/App.tsx`, inside the hash-route branches:

```tsx
} else if (route.startsWith("#canon")) {
  content = <CanonWorkspace adapter={canonAdapter} identity={{ id: "jr", role: "jr" }} />;
```

with `const canonAdapter = new StaticAdapter({ url: "/canon/canon.bundle.json" })` created once.
The module must render correctly inside Mu's page without changing Mu's styles, and Mu's styles
must not break it.

## Acceptance criteria

1. `npm run build` produces an ES library with React external; `tsc --noEmit` passes with
   `strict`; `npm test` passes.
2. The demo shows all curated views with the fixture data and looks like the wireframe.
3. Editing the manifest in the editor (change a `span`, reorder blocks, add a `table` block
   over `{type:"event", where:{status:"PLANNED"}}`) re-renders immediately; reload keeps it;
   Reset removes it.
4. In the demo, each Simulate step updates the UI with no reload: the board re-sorts; a new
   block appears in Cast and flashes; a PLACEHOLDER mark appears on the timeline, dashed; a new
   view appears in the rail and opens.
5. Pushing `{kind:"entity.upsert", entity:{id:"widget:1", type:"widget", title:"Brand new type",
   status:"SOMETHING-NEW", fields:{}}}` and a manifest layer with a block `{type:"widget-view",
   query:{type:"widget"}}` renders the fallback table with a neutral chip, without errors.
6. A block whose renderer throws shows an inline error; other blocks still render.
7. As `writer` or `agent`, Approve/Reject are disabled; as `jr` they work, are recorded with
   history, persist across reload, and go stale when the entity's `rev` changes.
8. Deep links work: opening `#canon/relationships/person:amaya` shows the view with the drawer
   open; Back/Forward behave.
9. `Ctrl/Cmd+K` opens the palette only under `#canon`; typing "amaya" then Enter opens her.
10. Timeline labels never overlap at any zoom preset at 1440 px width.
11. Keyboard only: every interactive element reachable; focus visible; Esc closes overlays.
    Axe (or manual) check: no contrast failures on paper/white backgrounds.
12. Mounted inside a page that has a global `button {}` / `table {}` reset and Tailwind
    preflight, the module still looks right (all styles scoped under `.cn-root`).
13. No canon text is altered from the fixtures; PLACEHOLDER content is visibly marked.

## Test / QA checklist

- Unit: query engine (each operator, paths into `fields`, `$focus`), manifest validation and
  each patch op, layer precedence, event reducer idempotency (`rev`), approval machine
  (legal/illegal transitions, role gate, stale), markdown renderer escaping (`<script>` stays
  text), StaticAdapter diffing (added, changed, removed), SSE reconnect with a mock.
- Component: each block renders fixtures; fallback for unknown type and empty results; drawer
  links both directions; palette keyboard; manifest editor error path.
- Manual: the 13 acceptance criteria at 1440 px, 900 px and 390 px.

## Constraints

- **Not a 1:1 mapping.** Do not create components named after canon files or views ("CastPage",
  "FutureCanonPage"). Views are manifest data; components are primitives and shell.
- **Generic surface + live updates** as above; new info and new views arrive as data.
- **Standalone:** no imports from Mu_Network; no backend required to run the demo.
- **No canon edits:** the module never writes canon; approvals and comments are separate records.
- **No authority in the client:** never store, prompt for or fabricate a JR token; role in the
  UI is display and gating only.
- Keep it small and readable: prefer plain functions and hooks; no premature abstraction
  beyond the registry and adapter interfaces.

## Definition of done

All five milestones complete; all acceptance criteria pass; tests green; `README.md` covers
install, the demo, the adapter interface, writing a manifest layer (with two examples: adding a
block, adding a view), registering a new block type, and the Mu import recipe; a short
`CHANGES.md` lists any place you departed from the spec and why. Then give me a zip of
`canon-ui/`.

=====

## Notes for JR (not part of the prompt)

- If the agent struggles with scope, run milestones 1–3 first and stop; 4–5 can be a second
  session with the same attachments plus its own code.
- When it is done, bring the zip back to the repo under a path you choose (suggestion:
  `Mu_Network/src/canon-ui/` or a sibling package); a repo session can then write the phase-2
  bundle exporter (`docs/canonical_profiles` → `canon.bundle.json`), which is not in this
  prompt on purpose.
- The answers to spec §10's open questions change phase 3 only; phase 1 works without them.
