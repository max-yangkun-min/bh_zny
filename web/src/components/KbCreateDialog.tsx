import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { ChevronDown, ChevronRight, Loader2, X } from "lucide-react";
import { createKb, listKbPlatforms, updateKb, type KbCollection, type KbPlatformPublic, type KbSettings } from "../api/kbClient";
import { CHUNK_MODES } from "../pages/kbVisibility";

interface Props {
  /** 传了就是编辑；不传是新建 */
  kb?: KbCollection;
  onClose: () => void;
  /** 新建：返回新库 id；编辑：返回同一个 id */
  onSaved: (id: number) => void;
}

const field = "w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500";

/** 新建 / 编辑知识库弹窗。基础：名称、描述、参与默认检索、给智能助手的说明；高级折起：切片方式、专有名词。 */
export default function KbCreateDialog({ kb, onClose, onSaved }: Props) {
  const editing = !!kb;
  const [name, setName] = useState(kb?.name ?? "");
  const [desc, setDesc] = useState(kb?.description ?? "");
  const [autoSearch, setAutoSearch] = useState(kb?.auto_search ?? true);
  const [hint, setHint] = useState(kb?.agent_hint ?? "");
  const [retrievalMode, setRetrievalMode] = useState<KbSettings["retrieval_mode"]>(kb?.retrieval_mode ?? "keyword");
  const [keywordWeight, setKeywordWeight] = useState(kb?.keyword_weight_percent?.toString() ?? "");
  const [semanticRerank, setSemanticRerank] = useState(kb?.semantic_rerank ?? false);
  const [chunkMode, setChunkMode] = useState<KbSettings["chunk_mode"]>(kb?.chunk_mode ?? "section");
  const [userDict, setUserDict] = useState(kb?.user_dict ?? "");
  const origDict = (kb?.user_dict ?? "").trim();
  const [advanced, setAdvanced] = useState(editing && kb.engine === "local" && (kb.chunk_mode !== "section" || !!kb.user_dict));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 存放位置：null = 内嵌；否则是管理员登记并探测通过的外部平台（列表为空就不显示这一项）
  const [platforms, setPlatforms] = useState<KbPlatformPublic[]>([]);
  const [platformId, setPlatformId] = useState<number | null>(null);
  // 平台列表没拿到之前不许建：不然用户可能在下拉出现前就把库建成了本机的；拿失败要说清楚，别当成「没有平台」
  const [platformsState, setPlatformsState] = useState<"loading" | "ready" | "error">(editing ? "ready" : "loading");
  const loadPlatforms = () => {
    setPlatformsState("loading");
    listKbPlatforms()
      .then((rows) => {
        setPlatforms(rows);
        setPlatformsState("ready");
      })
      .catch(() => setPlatformsState("error"));
  };
  useEffect(() => {
    if (!editing) void Promise.resolve().then(loadPlatforms);
  }, [editing]);
  // 新建时看选的平台；编辑时看库本身的引擎——外部库没有本机的切片 / 词典这些设置
  const external = platformId !== null || (kb?.engine ?? "local") !== "local";

  const smart = !external && retrievalMode === "smart";
  const keywordPercent = keywordWeight === "" ? null : Number(keywordWeight);
  const validWeight = keywordPercent === null || (/^\d{1,3}$/.test(keywordWeight) && keywordPercent <= 100);
  const canSubmit = name.trim().length > 0 && platformsState === "ready" && (!smart || validWeight);
  // 关键词占 100% 时不算向量，重排不会执行：开关禁用，并按关闭保存
  const rerankAvailable = keywordPercent !== 100;
  const effectiveRerank = rerankAvailable && semanticRerank;
  const reindexWarn = editing && (chunkMode !== kb.chunk_mode || userDict.trim() !== origDict || retrievalMode !== kb.retrieval_mode);

  const handleSubmit = async () => {
    if (!canSubmit || saving) return;
    setSaving(true);
    setError(null);
    const body: Partial<KbSettings> & Pick<KbSettings, "name"> = {
      name: name.trim(),
      description: desc.trim(),
      auto_search: autoSearch,
      agent_hint: hint.trim(),
    };
    if (!external) {
      if (retrievalMode !== kb?.retrieval_mode) body.retrieval_mode = retrievalMode;
      if (smart && keywordPercent !== (kb?.keyword_weight_percent ?? null)) body.keyword_weight_percent = keywordPercent;
      if (smart && effectiveRerank !== (kb?.semantic_rerank ?? false)) body.semantic_rerank = effectiveRerank;
      body.chunk_mode = chunkMode;
      // 编辑时词典没改就不发：库里的原值可能带首尾空行，trim 后回写会被当成改了词典而整库重建
      if (!editing || userDict.trim() !== origDict) body.user_dict = userDict.trim();
    }
    try {
      const saved = editing ? await updateKb(kb.id, body) : await createKb({ ...body, platform_id: platformId });
      onSaved(saved.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : editing ? "保存失败" : "创建失败");
      setSaving(false);
    }
  };

  // 创建中不许关：关了请求照样完成、回调照样跳转，用户会被莫名带走
  const close = () => {
    if (!saving) onClose();
  };

  // 挂到 body 上：页面容器带 transform（进场动画）会把 fixed 的定位基准变成它自己，遮罩就盖不满视口
  // 遮罩不响应点击：在输入框里拖选文字、鼠标松在弹窗外面会触发一次遮罩 click，整个表单就没了
  return createPortal(
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      {/* 展开高级设置时变宽、两栏并排，别往下堆 */}
      <div className={`max-h-[90vh] w-full overflow-y-auto rounded-xl border border-gray-700 bg-gray-900 p-6 shadow-xl ${advanced && !external ? "max-w-4xl" : "max-w-lg"}`}>
        <div className="mb-4 flex items-center justify-between">
          <h2 className="text-lg font-semibold text-gray-50">{editing ? "知识库设置" : "新建知识库"}</h2>
          <button type="button" onClick={close} disabled={saving} className="p-1 text-gray-400 transition-colors hover:text-gray-200 disabled:opacity-50">
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className={advanced && !external ? "grid gap-6 md:grid-cols-2" : ""}>
        <div className="space-y-4">
          <div>
            <label className="mb-1 block text-sm text-gray-400">名称</label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="例如：季度报告库"
              maxLength={100}
              autoFocus={!editing}
              className={field}
              onKeyDown={(e) => {
                // 中文输入法选词的回车也会到这里，正在组字时不能当提交（229 是老浏览器的组字 keyCode）
                if (e.key === "Enter" && !e.nativeEvent.isComposing && e.keyCode !== 229) void handleSubmit();
              }}
            />
            <p className="mt-1 text-xs text-gray-500">在智能助手里 @ 这个名字就能检索它。</p>
          </div>

          <div>
            <label className="mb-1 block text-sm text-gray-400">描述（可选）</label>
            <textarea value={desc} onChange={(e) => setDesc(e.target.value)} placeholder="这个库里放什么、给谁用。上架到市场后别人靠它判断要不要安装。" maxLength={2000} rows={2} className={`${field} resize-none`} />
          </div>

          {!editing && platformsState === "error" && (
            <p className="text-xs text-amber-300">
              外部平台列表加载失败，暂时不能建库。
              <button type="button" onClick={loadPlatforms} className="ml-1 text-sky-400 hover:underline">重试</button>
            </p>
          )}
          {!editing && platforms.length > 0 && (
            <div>
              <label className="mb-1 block text-sm text-gray-400">存放位置</label>
              <select value={platformId ?? ""} onChange={(e) => setPlatformId(e.target.value ? Number(e.target.value) : null)} className={field}>
                <option value="">Blade 内置（本机索引）</option>
                {platforms.map((p) => (
                  <option key={p.id} value={p.id}>{p.name}（{p.engine}）</option>
                ))}
              </select>
              <p className="mt-1 text-xs text-gray-500">
                {external
                  ? "文档会上传到该平台解析和检索，Blade 只保留一份源文件用于预览。这个库其他用户不可见，但管理员可见（平台管理员和 Blade 管理员）。"
                  : "文档在 Blade 本机切片和检索，不出网。"}
              </p>
            </div>
          )}

          {!external && (
            <fieldset className="space-y-2">
              <legend className="mb-1 text-sm text-gray-400">检索方式</legend>
              {([
                ["keyword", "关键词检索", "按名称、编号和原文关键词查找，资源占用较少。"],
                ["smart", "智能检索", "同时按关键词和含义查找，适合自然语言提问和中英文资料，首次索引稍慢。"],
              ] as const).map(([mode, label, help]) => (
                <label key={mode} className="flex items-start gap-2 text-sm text-gray-300">
                  <input type="radio" name="retrieval_mode" checked={retrievalMode === mode} onChange={() => setRetrievalMode(mode)} className="mt-0.5" />
                  <span>{label}<span className="block text-xs text-gray-500">{help}</span></span>
                </label>
              ))}
              {smart && (
                <div className="space-y-1 pl-6">
                  <label className="block text-sm text-gray-300">
                    关键词占比（%）
                    <input
                      type="text"
                      inputMode="numeric"
                      value={keywordWeight}
                      onChange={(e) => setKeywordWeight(e.target.value)}
                      placeholder="默认 RRF（等权）"
                      aria-invalid={!validWeight}
                      className={`${field} mt-1`}
                    />
                  </label>
                  {validWeight ? (
                    <p className="text-xs text-gray-500">向量占比 {100 - (keywordPercent ?? 50)}%。留空使用默认 RRF，改比例无需重建索引。</p>
                  ) : (
                    <p className="text-xs text-amber-300">请输入 0 到 100 的整数，或留空使用默认 RRF。</p>
                  )}
                  <label className="flex items-start gap-2 pt-2 text-sm text-gray-300">
                    <input
                      type="checkbox"
                      checked={effectiveRerank}
                      disabled={!rerankAvailable}
                      onChange={(e) => setSemanticRerank(e.target.checked)}
                      className="mt-0.5"
                    />
                    <span className={rerankAvailable ? undefined : "text-gray-500"}>
                      启用语义重排
                      <span className="block text-xs text-gray-500">
                        {rerankAvailable
                          ? "复用向量对前 12 条候选重新排序。改设置无需重建索引。"
                          : "关键词占比为 100% 时只按关键词查找，语义重排不生效。"}
                      </span>
                    </span>
                  </label>
                </div>
              )}
              {reindexWarn && <p className="text-xs text-amber-300">保存后会重新索引文档，期间检索结果可能不完整。</p>}
            </fieldset>
          )}

          <label className="flex items-start gap-2 text-sm text-gray-300">
            <input type="checkbox" checked={autoSearch} onChange={(e) => setAutoSearch(e.target.checked)} className="mt-0.5" />
            <span>
              参与对话的默认检索
              <span className="block text-xs text-gray-500">开着：智能助手判断需要资料时会自动来这个库找。关掉：只有在消息里 @ 到它才检索，适合个人存档、临时资料这类不想干扰日常对话的库。</span>
            </span>
          </label>

          <div>
            <label className="mb-1 block text-sm text-gray-400">给智能助手的使用说明（可选）</label>
            <textarea value={hint} onChange={(e) => setHint(e.target.value)} placeholder="例如：合同条款库。问付款、违约、期限相关的问题先查这里，引用时带上条款号。" maxLength={2000} rows={2} className={`${field} resize-none`} />
            <p className="mt-1 text-xs text-gray-500">比描述更进一步：告诉智能助手这个库装的是什么、什么问题该来查、引用时注意什么。</p>
          </div>

          {!external && (
            <button type="button" onClick={() => setAdvanced((v) => !v)} className="flex items-center gap-1 text-sm text-gray-400 hover:text-gray-200">
              {advanced ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />} 高级设置
            </button>
          )}
        </div>
          {advanced && !external && (
            <div className="flex flex-col gap-4 rounded-lg border border-gray-800 bg-gray-950/60 p-3">
              <div>
                <p className="mb-1 text-sm text-gray-400">切片方式</p>
                <div className="space-y-1.5">
                  {(Object.keys(CHUNK_MODES) as KbSettings["chunk_mode"][]).map((m) => (
                    <label key={m} className="flex items-start gap-2 text-sm text-gray-300">
                      <input type="radio" name="chunk_mode" checked={chunkMode === m} onChange={() => setChunkMode(m)} className="mt-0.5" />
                      <span>
                        {CHUNK_MODES[m].label}
                        <span className="block text-xs text-gray-500">{CHUNK_MODES[m].hint}</span>
                      </span>
                    </label>
                  ))}
                </div>
              </div>
              <div className="flex min-h-0 flex-1 flex-col">
                <label className="mb-1 block text-sm text-gray-400">专有名词词典（可选）</label>
                <textarea value={userDict} onChange={(e) => setUserDict(e.target.value)} placeholder={"一行一个词，例如：\n智能作战筹划\n毛利率预警"} maxLength={20000} rows={4} className={`${field} min-h-[6rem] flex-1 resize-none font-mono`} />
                <p className="mt-1 text-xs text-gray-500">分词器不认识的产品名、项目代号、内部术语写在这里，检索时会当成一个整词匹配，不会被切碎成「智能 / 作战 / 筹划」。一行一个，不能含空格和标点。</p>
              </div>
              {reindexWarn && <p className="text-xs text-amber-300">切片方式或词典变了，保存后这个库的文档会全部重新索引，期间检索结果不完整。</p>}
            </div>
          )}
        </div>

        <div className="mt-4 space-y-3">
          {error && <div className="rounded-lg border border-red-500/20 bg-red-500/10 p-2 text-sm text-red-400">{error}</div>}

          <div className="flex justify-end gap-2">
            <button type="button" onClick={close} disabled={saving} className="rounded-lg bg-gray-800 px-4 py-2 text-sm text-gray-300 transition-colors hover:bg-gray-700 disabled:opacity-50">
              取消
            </button>
            <button type="button" onClick={() => void handleSubmit()} disabled={saving || !canSubmit} className="flex items-center gap-2 rounded-lg bg-blue-600 px-4 py-2 text-sm text-white transition-colors hover:bg-blue-500 disabled:opacity-50">
              {saving && <Loader2 className="h-4 w-4 animate-spin" />}
              {saving ? (editing ? "保存中…" : "创建中…") : editing ? "保存" : "创建并上传文档"}
            </button>
          </div>
        </div>
      </div>
    </div>
    , document.body,
  );
}
