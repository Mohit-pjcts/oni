import { isValidElement, memo, useState, type ComponentProps, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import { Check, Copy } from "lucide-react";
import { cn } from "@/lib/utils";

// Renders an assistant reply as formatted prose, the way the Claude app does
// (headings, lists, tables, quotes, fenced code with a copy button) instead of
// dumping the raw markdown source into a `whitespace-pre-wrap` div.
//
// Security posture, deliberate: model output can carry text pulled from web
// pages and emails, so this renderer is strictly display-only.
//  - react-markdown never parses raw HTML (no rehype-raw), so `<script>`/
//    `<iframe>` in a reply is shown as literal text.
//  - `![alt](url)` is NOT turned into an <img>: a remote image fetch is a
//    zero-click request to an attacker-chosen host (the exact "phone home"
//    channel a2ui.py already closes by accepting only `data:` URIs). The alt
//    text is shown instead.
//  - Links keep react-markdown's default protocol allowlist (no `javascript:`)
//    and open in a new tab with `noopener noreferrer`.

function nodeText(node: ReactNode): string {
  if (typeof node === "string" || typeof node === "number") return String(node);
  if (Array.isArray(node)) return node.map(nodeText).join("");
  if (isValidElement<{ children?: ReactNode }>(node)) return nodeText(node.props.children);
  return "";
}

function CodeBlock({ language, code }: { language: string; code: string }) {
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard can be unavailable (permissions, insecure context); the
      // button simply does nothing rather than surfacing an error for a
      // convenience feature.
    }
  }
  return (
    <div className="code-block">
      <div className="code-head">
        <span>{language || "text"}</span>
        <button
          type="button"
          onClick={() => void copy()}
          aria-label="Copy code"
        >
          {copied ? <Check aria-hidden /> : <Copy aria-hidden />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre>
        <code>{code}</code>
      </pre>
    </div>
  );
}

const components: Components = {
  a: ({ href, children }) => (
    <a
      href={href}
      target="_blank"
      rel="noopener noreferrer"
    >
      {children}
    </a>
  ),
  // See the security note above: never fetch a remote image from model output.
  img: ({ alt }) => (alt ? <span className="muted">[{alt}]</span> : null),
  pre: ({ children }) => {
    // react-markdown hands us <pre><code class="language-x">…</code></pre>;
    // swap the whole thing for the copy-button block.
    const child = Array.isArray(children) ? children[0] : children;
    if (isValidElement<ComponentProps<"code">>(child)) {
      const match = /language-([\w-]+)/.exec(child.props.className ?? "");
      return (
        <CodeBlock
          language={match?.[1] ?? ""}
          code={nodeText(child.props.children).replace(/\n$/, "")}
        />
      );
    }
    return <pre>{children}</pre>;
  },
  code: ({ className, children }) => (
    // Fenced blocks are replaced wholesale by `pre` above; this branch only
    // ever styles inline `code`.
    <code className={cn("inline-code", className)}>{children}</code>
  ),
  table: ({ children }) => (
    <div className="table-scroll">
      <table>
        {children}
      </table>
    </div>
  ),
  th: ({ children, style }) => <th style={style}>{children}</th>,
  td: ({ children, style }) => <td style={style}>{children}</td>,
};

interface MarkdownProps {
  children: string;
  className?: string;
}

/** Formatted-prose rendering of a markdown string. Memoized: a streaming reply
 * re-renders on every token, but earlier messages' text never changes. */
export const Markdown = memo(function Markdown({ children, className }: MarkdownProps) {
  return (
    <div className={className}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={components}>
        {children}
      </ReactMarkdown>
    </div>
  );
});
