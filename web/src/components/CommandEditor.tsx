import RefEditor, { type RefOption } from "./RefEditor";

// 命令输入框 = 引用胶囊编辑器(mono)+ 例子条(点击一键填入)。命令步骤与条件的
// 「命令判断」共用。引用经 env 传值(后端编译成 "${BLADE_STEP_id}"),引用型例子在
// 没有前序步骤时自动隐藏。

export interface CommandExample {
  label: string;
  /** lastRef = 最近一个可引用步骤的 id(needsRef 时保证存在)。 */
  build: (lastRef: string) => string;
  needsRef?: boolean;
}

export default function CommandEditor({
  value, onChange, refs, examples, placeholder, minHeightCls = "min-h-[64px]",
}: {
  value: string;
  onChange: (next: string) => void;
  refs: RefOption[];
  examples: CommandExample[];
  placeholder?: string;
  minHeightCls?: string;
}) {
  const lastRef = refs.length > 0 ? refs[refs.length - 1].id : "";
  const usable = examples.filter((e) => !e.needsRef || lastRef);
  return (
    <div>
      <RefEditor value={value} onChange={onChange} refs={refs} mono
        placeholder={placeholder ?? "填一条 shell 命令,或点下方例子一键带入"} minHeightCls={minHeightCls} />
      {usable.length > 0 && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
          <span className="text-[10px] text-gray-600">例子·点击填入:</span>
          {usable.map((e) => (
            <button key={e.label} type="button" onClick={() => onChange(e.build(lastRef))} title={e.build(lastRef)}
              className="rounded-full border border-gray-700 px-2 py-0.5 text-[10px] text-gray-400 transition-colors hover:border-emerald-500 hover:text-emerald-400">
              {e.label}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
