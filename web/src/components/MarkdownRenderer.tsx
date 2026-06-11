import { Streamdown } from "streamdown";
import { code } from "@streamdown/code";
import { mermaid } from "@streamdown/mermaid";
import { createMathPlugin } from "@streamdown/math";
import { cjk } from "@streamdown/cjk";
import "streamdown/styles.css";
import "katex/dist/katex.min.css";

// 默认只认块级 $$…$$；开 singleDollarTextMath 让行内 $…$ 也渲染（skill 文档里
// 行内公式比 $ 货币符号常见）。
const math = createMathPlugin({ singleDollarTextMath: true });

// 渲染 skill 文档（SKILL.md / README）。从 react-markdown 切到 streamdown：
// 自带 shiki 代码高亮、mermaid 流程图、KaTeX 数学公式、CJK 排版，并对链接/图片
// 做安全加固。这些内容是已完整的静态文本，不走流式，但 streamdown 渲染质量更高。
// 主题颜色由 index.css 里映射到 [data-theme] 的 shadcn 设计令牌驱动（不用 dark: 类）。
const plugins = { code, mermaid, math, cjk };

export default function MarkdownRenderer({ content }: { content: string }) {
  return (
    <div className="streamdown-body max-w-none text-foreground">
      <Streamdown plugins={plugins}>{content}</Streamdown>
    </div>
  );
}
