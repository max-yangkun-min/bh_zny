import { useEffect, useRef, useState } from "react";
import { Plus } from "lucide-react";

// 引用胶囊编辑器:对外的值是带 {{id}} 的纯文本(flow.json 格式),用户看到/操作的是
// 彩色胶囊——点「插入引用」从前序步骤挑,胶囊整体删除,永远不用手写花括号。
// DOM 全部用 createElement 构造(step id / 名称来自服务端,不走 innerHTML)。

export interface RefOption {
  id: string;
  label: string;
  kind: "agent" | "command" | "parallel" | "choice" | "input";
}

const KIND_ICON: Record<RefOption["kind"], string> = { agent: "🤖", command: "＞_", parallel: "⑂", choice: "⑃", input: "▶" };
const PILL_CLS: Record<RefOption["kind"], string> = {
  agent: "border-violet-500/40 bg-violet-500/10 text-violet-400",
  command: "border-amber-500/40 bg-amber-500/10 text-amber-400",
  parallel: "border-violet-500/40 bg-violet-500/10 text-violet-400",
  choice: "border-emerald-500/40 bg-emerald-500/10 text-emerald-400",
  input: "border-teal-500/40 bg-teal-500/10 text-teal-400",
};
const TOKEN_RE = /\{\{([a-z][a-z0-9_]{0,31})\}\}/g;

function pill(id: string, refs: RefOption[]): HTMLElement {
  const opt = refs.find((r) => r.id === id);
  const kind = opt?.kind ?? "agent";
  const el = document.createElement("span");
  el.dataset.ref = id;
  el.contentEditable = "false";
  el.className = `mx-0.5 inline-flex select-none items-center gap-1 rounded-full border px-2 py-px text-[11px] ${PILL_CLS[kind]}`;
  el.append(document.createTextNode(`${KIND_ICON[kind]} ${opt?.label || id}`));
  const x = document.createElement("span");
  x.dataset.x = "";
  x.className = "cursor-pointer opacity-60 hover:opacity-100";
  x.textContent = "✕";
  el.append(x);
  return el;
}

function render(el: HTMLElement, value: string, refs: RefOption[]) {
  el.replaceChildren();
  let last = 0;
  for (const m of value.matchAll(TOKEN_RE)) {
    appendText(el, value.slice(last, m.index));
    el.append(pill(m[1], refs));
    last = (m.index ?? 0) + m[0].length;
  }
  appendText(el, value.slice(last));
}

function appendText(el: HTMLElement, text: string) {
  const parts = text.split("\n");
  parts.forEach((p, i) => {
    if (i > 0) el.append(document.createElement("br"));
    if (p) el.append(document.createTextNode(p));
  });
}

function serialize(node: Node): string {
  if (node.nodeType === Node.TEXT_NODE) return (node.textContent ?? "").replace(/\u00a0/g, " ");
  if (!(node instanceof HTMLElement)) return "";
  if (node.dataset.ref) return `{{${node.dataset.ref}}}`;
  if (node.tagName === "BR") return "\n";
  let out = "";
  for (const child of Array.from(node.childNodes)) out += serialize(child);
  if (node.tagName === "DIV" && node.previousSibling) out = "\n" + out; // 浏览器换行段落包成 div
  return out;
}

export default function RefEditor({
  value, onChange, refs, placeholder, minHeightCls = "min-h-[80px]", mono = false,
}: {
  value: string;
  onChange: (next: string) => void;
  refs: RefOption[];
  placeholder?: string;
  minHeightCls?: string;
  /** 命令框样式:等宽绿字深底。 */
  mono?: boolean;
}) {
  const boxRef = useRef<HTMLDivElement>(null);
  const lastEmitted = useRef<string | null>(null);
  const [menuOpen, setMenuOpen] = useState(false);

  // 外部值变化(切换选中步骤/载入)时重建;自己输入的回流跳过,保光标
  useEffect(() => {
    if (value === lastEmitted.current) return;
    lastEmitted.current = value;
    if (boxRef.current) render(boxRef.current, value, refs);
  }, [value, refs]);

  function emit() {
    const el = boxRef.current;
    if (!el) return;
    const next = serialize(el);
    lastEmitted.current = next;
    onChange(next);
  }

  function insertPill(id: string) {
    const el = boxRef.current;
    if (!el) return;
    el.focus();
    const node = pill(id, refs);
    const sel = window.getSelection();
    const range = sel && sel.rangeCount > 0 && el.contains(sel.getRangeAt(0).startContainer) ? sel.getRangeAt(0) : null;
    if (range) {
      range.deleteContents();
      range.insertNode(node);
      const after = document.createRange();
      after.setStartAfter(node);
      after.collapse(true);
      sel!.removeAllRanges();
      sel!.addRange(after);
    } else {
      el.append(node);
    }
    setMenuOpen(false);
    emit();
  }

  return (
    <div className="relative">
      <div
        ref={boxRef}
        contentEditable
        suppressContentEditableWarning
        spellCheck={false}
        data-placeholder={placeholder}
        onInput={emit}
        onClick={(e) => {
          const x = (e.target as HTMLElement).closest?.("[data-x]");
          if (x) {
            x.closest("[data-ref]")?.remove();
            emit();
          }
        }}
        className={`w-full whitespace-pre-wrap rounded-lg border border-gray-700 p-2.5 leading-7 focus:border-violet-500 focus:outline-none ${
          mono ? "bg-[#0d1017] font-mono text-xs text-emerald-300" : "bg-gray-950 text-sm text-gray-100"
        } ${minHeightCls} empty:before:text-gray-600 empty:before:content-[attr(data-placeholder)]`}
      />
      <div className="mt-1.5 flex items-center gap-2">
        <button type="button" onClick={() => setMenuOpen((v) => !v)} disabled={refs.length === 0}
          className="inline-flex items-center gap-1 rounded-md border border-gray-700 bg-gray-800 px-2.5 py-1 text-[11px] text-gray-300 hover:border-violet-500 disabled:opacity-40"
          title={refs.length === 0 ? "前面还没有可引用的步骤" : "插入前序步骤的输出"}>
          <Plus className="h-3 w-3 text-violet-400" />
          插入引用
        </button>
        <span className="text-[10px] text-gray-600">引用 = 把某一步的输出填进这里</span>
      </div>
      {menuOpen && (
        <div className="absolute left-0 top-full z-20 mt-1 w-60 rounded-lg border border-gray-600 bg-gray-800 p-1.5 shadow-xl shadow-black/50">
          <p className="px-2 py-1 text-[10px] tracking-wide text-gray-500">插入前序步骤的输出</p>
          {refs.map((r) => (
            <button key={r.id} type="button" onClick={() => insertPill(r.id)}
              className="flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-gray-200 hover:bg-gray-700">
              <span>{KIND_ICON[r.kind]}</span>
              <span className="truncate">{r.label}</span>
              <span className="ml-auto shrink-0 text-[10px] text-gray-500">{r.id}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
