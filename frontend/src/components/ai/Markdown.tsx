import { Fragment, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { cn } from "../../lib/cn";

/** Inline Markdown: **bold**, *italic*, `code`, [label](/app/...) — only internal links become clickable. */
function inline(text: string, keyPrefix: string): ReactNode[] {
  const out: ReactNode[] = [];
  const rx = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|\*[^*\s][^*]*\*|_[^_\s][^_]*_)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = rx.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    const tok = m[0];
    const k = `${keyPrefix}-${i++}`;
    if (tok.startsWith("**")) out.push(<strong key={k} className="font-semibold text-fg">{inline(tok.slice(2, -2), k)}</strong>);
    else if (tok.startsWith("`")) out.push(<code key={k} className="rounded bg-panel-2 px-1 font-mono text-[0.85em]">{tok.slice(1, -1)}</code>);
    else if (tok.startsWith("[")) {
      const label = tok.slice(1, tok.indexOf("]"));
      const href = tok.slice(tok.indexOf("(") + 1, -1);
      out.push(href.startsWith("/app")
        ? <Link key={k} to={href} className="font-medium text-accent underline-offset-2 hover:underline">{label}</Link>
        : <span key={k} className="font-medium">{label}</span>);
    } else out.push(<em key={k}>{inline(tok.slice(1, -1), k)}</em>);
    last = m.index + tok.length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

const cells = (row: string) => row.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());

export function Markdown({ text, className, cursor }: { text: string; className?: string; cursor?: ReactNode }) {
  const lines = text.replace(/\r/g, "").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;
  let n = 0;
  while (i < lines.length) {
    const line = lines[i];
    const key = `b${n++}`;
    if (line.startsWith("```")) {
      const code: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
      i++;
      blocks.push(<pre key={key} className="overflow-x-auto rounded-lg bg-panel-2 p-2 font-mono text-2xs">{code.join("\n")}</pre>);
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const head = cells(line);
      i += 2;
      const rows: string[][] = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
      blocks.push(
        <div key={key} className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead><tr>{head.map((h, j) => <th key={j} className="border-b border-line-strong px-2 py-1 text-left font-semibold">{inline(h, `${key}h${j}`)}</th>)}</tr></thead>
            <tbody>{rows.map((r, ri) => <tr key={ri} className="border-b border-line">{r.map((c, j) => <td key={j} className="px-2 py-1">{inline(c, `${key}${ri}${j}`)}</td>)}</tr>)}</tbody>
          </table>
        </div>,
      );
      continue;
    }
    if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      blocks.push(<hr key={key} className="border-line" />);
      i++;
      continue;
    }
    if (/^\s*>/.test(line)) {
      const quote: string[] = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) quote.push(lines[i++].replace(/^\s*>\s?/, ""));
      blocks.push(
        <blockquote key={key} className="rounded-r-lg border-l-2 border-accent-2/60 bg-accent-2/5 px-3 py-1.5">
          {quote.map((q, j) => <Fragment key={j}>{j > 0 && <br />}{inline(q, `${key}${j}`)}</Fragment>)}
        </blockquote>,
      );
      continue;
    }
    const list = /^\s*([-*•]|\d+[.)])\s+/;
    if (list.test(line)) {
      const ordered = /^\s*\d/.test(line);
      const items: string[] = [];
      while (i < lines.length && list.test(lines[i])) items.push(lines[i++].replace(list, ""));
      const Tag = ordered ? "ol" : "ul";
      blocks.push(
        <Tag key={key} className={cn("space-y-1 pl-5", ordered ? "list-decimal" : "list-disc marker:text-accent-2")}>
          {items.map((it, j) => <li key={j}>{inline(it, `${key}${j}`)}</li>)}
        </Tag>,
      );
      continue;
    }
    const h = /^(#{1,4})\s+(.*)$/.exec(line);
    if (h) {
      blocks.push(<p key={key} className="pt-1 font-display font-semibold text-fg">{inline(h[2], key)}</p>);
      i++;
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    const para: string[] = [lines[i++]];
    while (i < lines.length && lines[i].trim() && !list.test(lines[i]) && !/^#{1,4}\s/.test(lines[i]) && !lines[i].startsWith("```")
      && !/^\s*\|.*\|\s*$/.test(lines[i]) && !/^\s*>/.test(lines[i]) && !/^\s*(-{3,}|\*{3,})\s*$/.test(lines[i])) para.push(lines[i++]);
    blocks.push(
      <p key={key} className="leading-relaxed">
        {para.map((p, j) => <Fragment key={j}>{j > 0 && <br />}{inline(p, `${key}${j}`)}</Fragment>)}
      </p>,
    );
  }
  return (
    <div className={cn("space-y-2 text-sm", className)}>
      {blocks}
      {cursor}
    </div>
  );
}
