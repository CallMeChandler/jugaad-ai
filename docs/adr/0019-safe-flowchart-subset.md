# ADR 0019 — Render a validated flowchart subset instead of the Mermaid library

Status: accepted (2026-12-08)

## Context
System-design answers may include a ```` ```mermaid ```` block. Model output is untrusted:
- the full Mermaid library supports HTML labels, `click` callbacks, links, styling and `%%{init}%%` directives (which can lower `securityLevel`);
- it renders through `innerHTML`/`foreignObject`;
- it is a large dependency with a history of XSS advisories.

UI_UX requires safe markdown.

## Decision
- Do not ship Mermaid. `apps/desktop/src/lib/flowchart.ts` parses a strict subset:
  - a `flowchart` or `graph` header with a direction;
  - node shapes `[ ]`, `( )`, `[( )]`, `{ }` and `(( ))`;
  - links `-->`, `---`, `-.->` and `==>`, with optional `|label|`;
  - chains of links;
  - `%%` comments.
- Anything else rejects the **whole** diagram, which is then shown as source with a note. This covers:
  - `click`, `style`, `classDef`, `linkStyle`, `subgraph` and `:::`;
  - directives;
  - `< > \` ` and HTML entities;
  - URLs and `javascript:`;
  - labels over 60 characters;
  - more than 40 nodes or 80 edges.
- Layout is a small layered algorithm: rank by longest path, with back edges ignored so cycles terminate.
- `Flowchart.tsx` draws plain SVG elements. Labels are React text nodes, so they are escaped. There is no `foreignObject`, no links and no event handlers. The diagram's source remains available under "Diagram source".
- The system-design prompt asks the model for this subset; the canned fixtures use it.

## Data charts

The desktop answer renderer also accepts a `chart` fence containing one JSON object with `type`, `title`, `labels` and `values`. Supported types are `bar` and `line`. The parser validates plain-text labels, matching arrays of at most 24 entries, and finite numeric values within the supported range. React renders the chart using SVG elements. An invalid chart is shown as source. The prompt instructs the model to use provided values and label requested examples as illustrative.

The chart and flowchart renderers are shared by the main answer and Presenter. Wider architecture diagrams can be scrolled horizontally in Presenter. To see an illustrative chart in mock mode, ask **Draw a sample chart of API requests**.

## Consequences
- Anything outside the subset — sequence diagrams, subgraphs and so on — appears as source only. The parser can be extended later; each addition needs a rejection test.
- No new runtime dependency.
