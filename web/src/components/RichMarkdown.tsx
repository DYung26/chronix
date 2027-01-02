import { Check, Copy } from "lucide-react";
import { Fragment, useMemo, useState, type ReactNode } from "react";

const SAFE_URL_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);

export function sanitizeUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  try {
    const parsed = new URL(trimmed);
    if (SAFE_URL_PROTOCOLS.has(parsed.protocol.toLowerCase())) {
      return parsed.href;
    }
    return null;
  } catch {
    return null;
  }
}

function CodeBlock({ language, code }: { language: string; code: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      // Clipboard may be blocked in non-HTTPS contexts
    }
  };

  return (
    <div
      className="my-2 overflow-hidden rounded-lg border"
      style={{
        backgroundColor: "var(--bg-input)",
        borderColor: "var(--border-default)",
      }}
    >
      <div
        className="flex items-center justify-between border-b px-3 py-1 text-[10px]"
        style={{
          backgroundColor: "var(--bg-elevated)",
          borderColor: "var(--border-subtle)",
          color: "var(--ink-muted)",
        }}
      >
        <span className="font-mono-tabular uppercase tracking-wider">
          {language || "code"}
        </span>
        <button
          type="button"
          onClick={handleCopy}
          className="flex items-center gap-1 rounded px-1.5 py-0.5 transition-colors hover:bg-[var(--bg-hover)] cursor-pointer"
          style={{ color: copied ? "var(--live)" : "var(--ink-secondary)" }}
          title="Copy code"
        >
          {copied ? <Check className="h-3 w-3" /> : <Copy className="h-3 w-3" />}
          <span>{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre className="overflow-x-auto p-3 font-mono-tabular text-[12px] leading-relaxed">
        <code style={{ color: "var(--ink-primary)" }}>{code}</code>
      </pre>
    </div>
  );
}

const INLINE_TOKEN_RE =
  /(`[^`\n]+`)|(\[[^\]\n]+\]\([^)\n]+\))|(\*\*[^*\n]+\*\*|__[^_\n]+__)|(~~[^~\n]+~~)|(\*[^*\n]+\*|_[^_\n]+_)|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g;

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let lastIndex = 0;
  let tokenIndex = 0;

  INLINE_TOKEN_RE.lastIndex = 0;
  let match: RegExpExecArray | null;
  while ((match = INLINE_TOKEN_RE.exec(text)) !== null) {
    const start = match.index;
    if (start > lastIndex) {
      nodes.push(
        <Fragment key={`${keyPrefix}-t-${tokenIndex++}`}>
          {text.slice(lastIndex, start)}
        </Fragment>
      );
    }

    const token = match[0];
    if (match[1]) {
      // Inline code
      nodes.push(
        <code
          key={`${keyPrefix}-c-${tokenIndex++}`}
          className="rounded px-1.5 py-0.5 font-mono-tabular text-[0.9em]"
          style={{
            backgroundColor: "var(--bg-hover)",
            color: "var(--primary)",
            border: "1px solid var(--border-subtle)",
          }}
        >
          {token.slice(1, -1)}
        </code>
      );
    } else if (match[2]) {
      // Markdown link [label](url)
      const splitIdx = token.indexOf("](");
      const label = token.slice(1, splitIdx);
      const rawUrl = token.slice(splitIdx + 2, -1);
      const safeHref = sanitizeUrl(rawUrl);
      if (safeHref) {
        nodes.push(
          <a
            key={`${keyPrefix}-l-${tokenIndex++}`}
            href={safeHref}
            target="_blank"
            rel="noopener noreferrer"
            className="underline decoration-[var(--primary-border)] underline-offset-2 transition-colors hover:decoration-[var(--primary)]"
            style={{ color: "var(--primary)" }}
          >
            {renderInline(label, `${keyPrefix}-li-${tokenIndex}`)}
          </a>
        );
      } else {
        nodes.push(
          <Fragment key={`${keyPrefix}-lu-${tokenIndex++}`}>
            {label} ({rawUrl})
          </Fragment>
        );
      }
    } else if (match[3]) {
      // Bold
      nodes.push(
        <strong key={`${keyPrefix}-b-${tokenIndex++}`} className="font-semibold">
          {renderInline(token.slice(2, -2), `${keyPrefix}-bi-${tokenIndex}`)}
        </strong>
      );
    } else if (match[4]) {
      // Strikethrough
      nodes.push(
        <del
          key={`${keyPrefix}-s-${tokenIndex++}`}
          className="line-through opacity-75"
        >
          {renderInline(token.slice(2, -2), `${keyPrefix}-si-${tokenIndex}`)}
        </del>
      );
    } else if (match[5]) {
      // Italic
      nodes.push(
        <em key={`${keyPrefix}-i-${tokenIndex++}`} className="italic">
          {renderInline(token.slice(1, -1), `${keyPrefix}-ii-${tokenIndex}`)}
        </em>
      );
    } else if (match[6]) {
      // Bare URL
      const safeHref = sanitizeUrl(token);
      if (safeHref) {
        nodes.push(
          <a
            key={`${keyPrefix}-u-${tokenIndex++}`}
            href={safeHref}
            target="_blank"
            rel="noopener noreferrer"
            className="break-all underline decoration-[var(--secondary-border)] underline-offset-2 transition-colors hover:decoration-[var(--secondary)]"
            style={{ color: "var(--secondary)" }}
          >
            {token}
          </a>
        );
      } else {
        nodes.push(
          <Fragment key={`${keyPrefix}-uu-${tokenIndex++}`}>{token}</Fragment>
        );
      }
    }

    lastIndex = start + token.length;
  }

  if (lastIndex < text.length) {
    nodes.push(
      <Fragment key={`${keyPrefix}-end`}>{text.slice(lastIndex)}</Fragment>
    );
  }
  return nodes;
}

type Block =
  | { type: "heading"; level: number; text: string }
  | { type: "code"; language: string; code: string }
  | { type: "blockquote"; lines: string[] }
  | { type: "checklist"; items: Array<{ checked: boolean; text: string }> }
  | { type: "ul"; items: string[] }
  | { type: "ol"; items: string[] }
  | { type: "hr" }
  | { type: "table"; headers: string[]; alignments: Array<"left" | "center" | "right">; rows: string[][] }
  | { type: "paragraph"; lines: string[] };

const HEADING_RE = /^(#{1,6})\s+(.*)$/;
const FENCE_RE = /^```([A-Za-z0-9_+-]*)\s*$/;
const HR_RE = /^(?:---+|___+|\*\*\*+)\s*$/;
const CHECKLIST_RE = /^[-*+]\s+\[([ xX])\]\s+(.*)$/;
const UL_RE = /^[-*+]\s+(.*)$/;
const OL_RE = /^\d+\.\s+(.*)$/;
const QUOTE_RE = /^>\s?(.*)$/;
const TABLE_SEP_RE = /^\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?$/;

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function parseTableAlignments(line: string): Array<"left" | "center" | "right"> {
  return splitTableRow(line).map((cell) => {
    const starts = cell.startsWith(":");
    const ends = cell.endsWith(":");
    if (starts && ends) return "center";
    if (ends) return "right";
    return "left";
  });
}

function parseBlocks(source: string): Block[] {
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  const blocks: Block[] = [];
  let i = 0;

  while (i < lines.length) {
    const line = lines[i];

    if (!line.trim()) {
      i++;
      continue;
    }

    const fenceMatch = FENCE_RE.exec(line);
    if (fenceMatch) {
      const language = fenceMatch[1] || "";
      const codeLines: string[] = [];
      i++;
      while (i < lines.length && !/^```\s*$/.test(lines[i])) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      blocks.push({ type: "code", language, code: codeLines.join("\n") });
      continue;
    }

    const headingMatch = HEADING_RE.exec(line);
    if (headingMatch) {
      blocks.push({
        type: "heading",
        level: headingMatch[1].length,
        text: headingMatch[2],
      });
      i++;
      continue;
    }

    if (HR_RE.test(line)) {
      blocks.push({ type: "hr" });
      i++;
      continue;
    }

    // GFM table
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      TABLE_SEP_RE.test(lines[i + 1].trim())
    ) {
      const headers = splitTableRow(line);
      const alignments = parseTableAlignments(lines[i + 1]);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim() && lines[i].includes("|")) {
        rows.push(splitTableRow(lines[i]));
        i++;
      }
      blocks.push({ type: "table", headers, alignments, rows });
      continue;
    }

    if (QUOTE_RE.test(line)) {
      const quoteLines: string[] = [];
      while (i < lines.length) {
        const qm = QUOTE_RE.exec(lines[i]);
        if (!qm) break;
        quoteLines.push(qm[1]);
        i++;
      }
      blocks.push({ type: "blockquote", lines: quoteLines });
      continue;
    }

    if (CHECKLIST_RE.test(line)) {
      const items: Array<{ checked: boolean; text: string }> = [];
      while (i < lines.length) {
        const cm = CHECKLIST_RE.exec(lines[i]);
        if (!cm) break;
        items.push({ checked: cm[1].toLowerCase() === "x", text: cm[2] });
        i++;
      }
      blocks.push({ type: "checklist", items });
      continue;
    }

    if (UL_RE.test(line)) {
      const items: string[] = [];
      while (i < lines.length) {
        if (CHECKLIST_RE.test(lines[i])) break;
        const um = UL_RE.exec(lines[i]);
        if (!um) break;
        items.push(um[1]);
        i++;
      }
      blocks.push({ type: "ul", items });
      continue;
    }

    if (OL_RE.test(line)) {
      const items: string[] = [];
      while (i < lines.length) {
        const om = OL_RE.exec(lines[i]);
        if (!om) break;
        items.push(om[1]);
        i++;
      }
      blocks.push({ type: "ol", items });
      continue;
    }

    // Paragraph: collect contiguous plain lines until next block starter
    const paraLines: string[] = [];
    while (i < lines.length) {
      const cur = lines[i];
      if (!cur.trim()) break;
      if (
        FENCE_RE.test(cur) ||
        HEADING_RE.test(cur) ||
        HR_RE.test(cur) ||
        QUOTE_RE.test(cur) ||
        CHECKLIST_RE.test(cur) ||
        UL_RE.test(cur) ||
        OL_RE.test(cur) ||
        (cur.includes("|") &&
          i + 1 < lines.length &&
          TABLE_SEP_RE.test(lines[i + 1].trim()))
      ) {
        break;
      }
      paraLines.push(cur);
      i++;
    }
    if (paraLines.length > 0) {
      blocks.push({ type: "paragraph", lines: paraLines });
    } else {
      i++;
    }
  }

  return blocks;
}

export function RichMarkdown({
  content,
  className = "",
  compact = false,
}: {
  content: string;
  className?: string;
  compact?: boolean;
}) {
  const blocks = useMemo(() => parseBlocks(content || ""), [content]);

  if (!content || !content.trim()) return null;

  const textSize = compact ? "text-[12.5px]" : "text-[13.5px]";

  return (
    <div
      className={`space-y-2 leading-relaxed ${textSize} ${className}`}
      style={{ color: "var(--ink-primary)" }}
    >
      {blocks.map((block, idx) => {
        const key = `blk-${idx}`;
        switch (block.type) {
          case "heading": {
            const cls =
              block.level === 1
                ? "text-base font-semibold tracking-tight pt-1"
                : block.level === 2
                ? "text-[15px] font-semibold tracking-tight pt-0.5"
                : block.level === 3
                ? "text-[13.5px] font-semibold"
                : "text-[12.5px] font-semibold uppercase tracking-wide";
            return (
              <div
                key={key}
                className={cls}
                style={{
                  color: block.level >= 4 ? "var(--ink-secondary)" : "var(--ink-primary)",
                }}
              >
                {renderInline(block.text, key)}
              </div>
            );
          }

          case "code":
            return (
              <CodeBlock key={key} language={block.language} code={block.code} />
            );

          case "hr":
            return (
              <hr
                key={key}
                className="my-2 border-0 border-t"
                style={{ borderColor: "var(--border-default)" }}
              />
            );

          case "blockquote":
            return (
              <blockquote
                key={key}
                className="my-1.5 rounded-r-md border-l-2 py-1 pl-3 pr-2"
                style={{
                  borderColor: "var(--primary-border)",
                  backgroundColor: "var(--primary-soft)",
                  color: "var(--ink-secondary)",
                }}
              >
                <RichMarkdown content={block.lines.join("\n")} compact />
              </blockquote>
            );

          case "checklist":
            return (
              <ul key={key} className="space-y-1 pl-0.5">
                {block.items.map((item, j) => (
                  <li key={`${key}-chk-${j}`} className="flex items-start gap-2">
                    <span
                      className="mt-0.5 inline-flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded border"
                      style={{
                        backgroundColor: item.checked
                          ? "var(--live-soft)"
                          : "var(--bg-input)",
                        borderColor: item.checked
                          ? "var(--live-border)"
                          : "var(--border-strong)",
                        color: "var(--live)",
                      }}
                      aria-hidden="true"
                    >
                      {item.checked && <Check className="h-2.5 w-2.5 stroke-[3]" />}
                    </span>
                    <span
                      className={item.checked ? "line-through opacity-70" : ""}
                    >
                      {renderInline(item.text, `${key}-chk-${j}`)}
                    </span>
                  </li>
                ))}
              </ul>
            );

          case "ul":
            return (
              <ul key={key} className="list-disc space-y-1 pl-5 marker:text-[var(--ink-muted)]">
                {block.items.map((item, j) => (
                  <li key={`${key}-li-${j}`}>
                    {renderInline(item, `${key}-li-${j}`)}
                  </li>
                ))}
              </ul>
            );

          case "ol":
            return (
              <ol
                key={key}
                className="list-decimal space-y-1 pl-5 marker:text-[var(--ink-muted)] marker:font-mono-tabular"
              >
                {block.items.map((item, j) => (
                  <li key={`${key}-ol-${j}`}>
                    {renderInline(item, `${key}-ol-${j}`)}
                  </li>
                ))}
              </ol>
            );

          case "table":
            return (
              <div
                key={key}
                className="my-2 overflow-x-auto rounded-lg border"
                style={{ borderColor: "var(--border-default)" }}
              >
                <table className="w-full border-collapse text-[12px]">
                  <thead>
                    <tr style={{ backgroundColor: "var(--bg-elevated)" }}>
                      {block.headers.map((header, j) => (
                        <th
                          key={`${key}-th-${j}`}
                          className="border-b px-2.5 py-1.5 font-semibold"
                          style={{
                            borderColor: "var(--border-default)",
                            color: "var(--ink-secondary)",
                            textAlign: block.alignments[j] || "left",
                          }}
                        >
                          {renderInline(header, `${key}-th-${j}`)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {block.rows.map((row, rIdx) => (
                      <tr
                        key={`${key}-tr-${rIdx}`}
                        className="border-b last:border-b-0"
                        style={{ borderColor: "var(--border-subtle)" }}
                      >
                        {block.headers.map((_, cIdx) => (
                          <td
                            key={`${key}-td-${rIdx}-${cIdx}`}
                            className="px-2.5 py-1.5"
                            style={{
                              color: "var(--ink-primary)",
                              textAlign: block.alignments[cIdx] || "left",
                            }}
                          >
                            {renderInline(row[cIdx] ?? "", `${key}-td-${rIdx}-${cIdx}`)}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );

          case "paragraph":
            return (
              <p key={key} className="whitespace-pre-wrap break-words">
                {block.lines.map((line, j) => (
                  <Fragment key={`${key}-p-${j}`}>
                    {j > 0 && "\n"}
                    {renderInline(line, `${key}-p-${j}`)}
                  </Fragment>
                ))}
              </p>
            );
        }
      })}
    </div>
  );
}
