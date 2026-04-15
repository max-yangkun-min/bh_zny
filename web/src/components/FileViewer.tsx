import { useState } from "react";
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import {
  oneDark,
  oneLight,
} from "react-syntax-highlighter/dist/esm/styles/prism";
import { FileCode, Copy, Check } from "lucide-react";
import { useTheme } from "../ThemeContext";

interface Props {
  path: string;
  content: string;
  language: string;
}

// #24: Copy button
export default function FileViewer({ path, content, language }: Props) {
  const [copied, setCopied] = useState(false);
  const { theme } = useTheme();
  const isLight = theme === "light";

  const handleCopy = async () => {
    await navigator.clipboard.writeText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="h-full flex flex-col">
      <div className="flex items-center justify-between px-4 py-2 bg-gray-800 border-b border-gray-700 text-sm text-gray-300 shrink-0">
        <div className="flex items-center gap-2">
          <FileCode className="w-4 h-4" />
          <span className="font-mono">{path}</span>
        </div>
        <button
          onClick={handleCopy}
          className="flex items-center gap-1 px-2 py-1 text-xs rounded hover:bg-gray-700 transition-colors"
        >
          {copied ? (
            <>
              <Check className="w-3.5 h-3.5 text-green-400" />
              <span className="text-green-400">已复制！</span>
            </>
          ) : (
            <>
              <Copy className="w-3.5 h-3.5" />
              <span>复制</span>
            </>
          )}
        </button>
      </div>
      <div className="flex-1 overflow-auto">
        <SyntaxHighlighter
          language={language}
          style={isLight ? oneLight : oneDark}
          showLineNumbers
          customStyle={{
            margin: 0,
            borderRadius: 0,
            fontSize: "0.8125rem",
            minHeight: "100%",
            background: isLight ? "#ffffff" : "#0d1117",
          }}
          lineNumberStyle={{
            color: isLight ? "#6b7280" : "#6e7681",
            minWidth: "3em",
          }}
        >
          {content}
        </SyntaxHighlighter>
      </div>
    </div>
  );
}
