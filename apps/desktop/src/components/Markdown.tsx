/**
 * Safe markdown for model output and documents: no raw HTML (react-markdown default),
 * sanitized AST, no images, and links rendered as inert text with the URL visible —
 * model output can never navigate the app or load remote content. Mermaid and
 * chart fences render only after validating their data. Other syntax stays text.
 */
import { Check, Copy, Play } from "lucide-react";
import { memo, useMemo, useState, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import remarkGfm from "remark-gfm";

import { runnableLanguage, useRunCode } from "../features/session/runCodeContext";
import { parseDataChart } from "../lib/dataChart";
import { parseFlowchart } from "../lib/flowchart";
import { DataChart } from "./DataChart";
import { Flowchart } from "./Flowchart";

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  return (
    <button
      type="button"
      onClick={() => {
        void navigator.clipboard?.writeText(text).then(() => {
          setDone(true);
          setTimeout(() => setDone(false), 1200);
        });
      }}
      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted hover:bg-surface hover:text-fg"
      aria-label={done ? "Copied" : "Copy code"}
    >
      {done ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
      {done ? "Copied" : "Copy"}
    </button>
  );
}

function textOf(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(textOf).join("");
  if (node && typeof node === "object" && "props" in node) {
    return textOf((node as { props: { children?: ReactNode } }).props.children);
  }
  return "";
}

function MermaidBlock({ code, children }: { code: string; children: ReactNode }) {
  const chart = useMemo(() => parseFlowchart(code), [code]);
  if (!chart) {
    return (
      <>
        <pre className="overflow-x-auto p-3 text-[0.85rem] leading-relaxed">{children}</pre>
        <p className="border-t border-line px-3 py-1 text-xs text-muted">
          Diagram shown as source: only simple flowcharts (boxes and arrows, no links, styling or
          HTML) are drawn.
        </p>
      </>
    );
  }
  return (
    <>
      <div className="overflow-x-auto p-3" role="region" aria-label="Diagram viewport" tabIndex={0}>
        <Flowchart chart={chart} />
      </div>
      <details className="border-t border-line px-3 py-1 text-xs text-muted">
        <summary className="cursor-pointer">Diagram source</summary>
        <pre className="overflow-x-auto py-2 text-[0.85rem] leading-relaxed">{children}</pre>
      </details>
    </>
  );
}

function ChartBlock({ code, children }: { code: string; children: ReactNode }) {
  const chart = useMemo(() => parseDataChart(code), [code]);
  if (!chart) {
    return (
      <>
        <pre className="overflow-x-auto p-3 text-[0.85rem] leading-relaxed">{children}</pre>
        <p className="border-t border-line px-3 py-1 text-xs text-muted">
          Chart shown as source. Use a plain-text title and matching lists of plain-text labels and
          finite values for a bar or line chart.
        </p>
      </>
    );
  }
  return (
    <>
      <DataChart chart={chart} />
      <details className="border-t border-line px-3 py-1 text-xs text-muted">
        <summary className="cursor-pointer">Chart source</summary>
        <pre className="overflow-x-auto py-2 text-[0.85rem] leading-relaxed">{children}</pre>
      </details>
    </>
  );
}

/** Opens the review-then-run dialog; never runs anything by itself. */
function RunButton({ lang, code }: { lang: string; code: string }) {
  const runCode = useRunCode();
  const language = runnableLanguage(lang);
  if (!runCode || !language) return null;
  return (
    <button
      type="button"
      onClick={() => runCode.open(language, code)}
      className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted hover:bg-surface hover:text-fg"
      aria-label="Review and run this code in the sandbox"
    >
      <Play className="h-3 w-3" aria-hidden />
      Run…
    </button>
  );
}

function makeComponents(runnable: boolean): Components {
  return {
    a: ({ children, href }) => (
      <span className="underline decoration-dotted" title={href ?? undefined}>
        {children}
        {href && textOf(children) !== href ? <span className="text-muted"> ({href})</span> : null}
      </span>
    ),
    img: ({ alt }) => <span className="text-muted">[image omitted{alt ? `: ${alt}` : ""}]</span>,
    pre: ({ children }) => {
      const child = Array.isArray(children) ? children[0] : children;
      const className =
        child && typeof child === "object" && "props" in child
          ? String((child as { props: { className?: string } }).props.className ?? "")
          : "";
      const lang = /language-([\w+-]+)/.exec(className)?.[1] ?? "text";
      const code = textOf(children).replace(/\n$/, "");
      return (
        <div className="my-2 overflow-hidden rounded-lg border border-line bg-bg">
          <div className="flex items-center justify-between border-b border-line px-3 py-1">
            <span className="font-mono text-xs text-muted">{lang}</span>
            <span className="flex items-center gap-1">
              {runnable ? <RunButton lang={lang} code={code} /> : null}
              <CopyButton text={code} />
            </span>
          </div>
          <FencedBlock language={lang} code={code}>
            {children}
          </FencedBlock>
        </div>
      );
    },
  };
}

function FencedBlock({
  language,
  code,
  children,
}: {
  language: string;
  code: string;
  children: ReactNode;
}) {
  if (language === "mermaid") return <MermaidBlock code={code}>{children}</MermaidBlock>;
  if (language === "chart") return <ChartBlock code={code}>{children}</ChartBlock>;
  return <pre className="overflow-x-auto p-3 text-[0.85rem] leading-relaxed">{children}</pre>;
}

const components = makeComponents(false);
const runnableComponents = makeComponents(true);

export const Markdown = memo(function Markdown({
  text,
  runnable = false,
}: {
  text: string;
  /** Offer "Run…" on code blocks (finished answers inside a session only). */
  runnable?: boolean;
}) {
  return (
    <div className="prose-answer text-[0.95rem] leading-relaxed">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        rehypePlugins={[rehypeSanitize]}
        components={runnable ? runnableComponents : components}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
});
