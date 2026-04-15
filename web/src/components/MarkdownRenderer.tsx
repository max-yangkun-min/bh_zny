import { useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import {
  oneDark,
  oneLight,
} from "react-syntax-highlighter/dist/esm/styles/prism";
import { Copy, Check } from "lucide-react";
import type { Components } from "react-markdown";
import { useTheme } from "../ThemeContext";

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = async () => {
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };
  return (
    <button
      onClick={handleCopy}
      className="absolute top-2 right-2 p-1.5 rounded bg-gray-700/80 hover:bg-gray-600 text-gray-300 transition-colors opacity-0 group-hover:opacity-100"
    >
      {copied ? <Check className="w-3.5 h-3.5 text-green-400" /> : <Copy className="w-3.5 h-3.5" />}
    </button>
  );
}

function makeComponents(isLight: boolean): Components {
  return {
    code({ className, children, ...props }) {
      const match = /language-(\w+)/.exec(className || "");
      const code = String(children).replace(/\n$/, "");

      if (match) {
        return (
          <div className="relative group">
            <CopyButton text={code} />
            <SyntaxHighlighter
              style={isLight ? oneLight : oneDark}
              language={match[1]}
              PreTag="div"
              customStyle={{ borderRadius: "0.5rem", fontSize: "0.875rem" }}
            >
              {code}
            </SyntaxHighlighter>
          </div>
        );
      }

      return (
        <code className="bg-gray-800 px-1.5 py-0.5 rounded text-sm" {...props}>
          {children}
        </code>
      );
    },
  };
}

export default function MarkdownRenderer({ content }: { content: string }) {
  const { theme } = useTheme();
  const isLight = theme === "light";
  const proseClass = isLight
    ? "prose prose-sm max-w-none prose-headings:text-gray-100 prose-a:text-indigo-600 prose-code:text-indigo-600 prose-pre:bg-transparent prose-pre:p-0"
    : "prose prose-invert prose-sm max-w-none prose-headings:text-gray-100 prose-a:text-indigo-400 prose-code:text-indigo-300 prose-pre:bg-transparent prose-pre:p-0";

  return (
    <div className={proseClass}>
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={makeComponents(isLight)}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
