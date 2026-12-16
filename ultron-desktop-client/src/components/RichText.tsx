import type { ReactNode } from "react";
import { openExternal } from "../lib/tauri";

const INLINE_TOKEN_RE =
  /(\[[^\]]+\]\(https?:\/\/[^\s)]+\)|\*\*[^*]+\*\*|`[^`]+`|https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;

function renderInline(text: string): ReactNode[] {
  const parts = text.split(INLINE_TOKEN_RE);
  return parts.map((p, i) => {
    if (!p) return null;
    const mdLink = p.match(/^\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)$/);
    if (mdLink) {
      const [, label, href] = mdLink;
      return (
        <a
          key={i}
          href={href}
          onClick={(e) => {
            e.preventDefault();
            void openExternal(href);
          }}
        >
          {label}
        </a>
      );
    }
    if (p.startsWith("**") && p.endsWith("**") && p.length > 4) {
      return <strong key={i}>{p.slice(2, -2)}</strong>;
    }
    if (p.startsWith("`") && p.endsWith("`") && p.length > 2) {
      return <code key={i}>{p.slice(1, -1)}</code>;
    }
    if (/^https?:\/\//.test(p)) {
      return (
        <a
          key={i}
          href={p}
          onClick={(e) => {
            e.preventDefault();
            void openExternal(p);
          }}
        >
          {p}
        </a>
      );
    }
    return <span key={i}>{p}</span>;
  });
}

function renderTextBlock(block: string, blockKey: number): ReactNode {
  const lines = block.trim().split(/\r?\n/);
  const nodes: ReactNode[] = [];
  let listItems: { ordered: boolean; text: string }[] = [];

  const flushList = (keySuffix: number) => {
    if (listItems.length === 0) return;
    const isOrdered = listItems[0].ordered;
    const Tag = isOrdered ? "ol" : "ul";
    nodes.push(
      <Tag key={`${blockKey}-list-${keySuffix}`} style={{ margin: "6px 0", paddingLeft: "20px" }}>
        {listItems.map((it, idx) => (
          <li key={idx} style={{ marginBottom: "4px" }}>
            {renderInline(it.text)}
          </li>
        ))}
      </Tag>,
    );
    listItems = [];
  };

  lines.forEach((rawLine, idx) => {
    const line = rawLine.trim();
    if (!line) {
      flushList(idx);
      return;
    }
    const heading = line.match(/^#{1,4}\s+(.+)$/);
    if (heading) {
      flushList(idx);
      nodes.push(
        <div key={`${blockKey}-h-${idx}`} style={{ fontWeight: 700, fontSize: "0.98rem", margin: "6px 0 4px" }}>
          {renderInline(heading[1])}
        </div>,
      );
      return;
    }
    const ulMatch = line.match(/^[-*•]\s+(.+)$/);
    if (ulMatch) {
      if (listItems.length > 0 && listItems[0].ordered) flushList(idx);
      listItems.push({ ordered: false, text: ulMatch[1] });
      return;
    }
    const olMatch = line.match(/^\d+\.\s+(.+)$/);
    if (olMatch) {
      if (listItems.length > 0 && !listItems[0].ordered) flushList(idx);
      listItems.push({ ordered: true, text: olMatch[1] });
      return;
    }
    flushList(idx);
    nodes.push(
      <p key={`${blockKey}-p-${idx}`} style={{ margin: "4px 0" }}>
        {renderInline(line)}
      </p>,
    );
  });
  flushList(lines.length);
  return <div key={blockKey}>{nodes}</div>;
}

/** Lightweight Markdown renderer: code fences, headings, bold, inline code, lists, and clickable links. */
export function RichText({ text }: { text: string }) {
  const blocks = (text || "").split(/```/);
  return (
    <div className="rich">
      {blocks.map((block, i) =>
        i % 2 === 1 ? (
          <pre key={i}>
            <code>{block.replace(/^[a-zA-Z0-9_+-]*\n/, "")}</code>
          </pre>
        ) : block.trim() ? (
          renderTextBlock(block, i)
        ) : null,
      )}
    </div>
  );
}
