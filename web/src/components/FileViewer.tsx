import { Prism as SyntaxHighlighter } from "react-syntax-highlighter";
import { oneDark } from "react-syntax-highlighter/dist/esm/styles/prism";
import { FileCode } from "lucide-react";

interface Props {
  path: string;
  content: string;
  language: string;
}

export default function FileViewer({ path, content, language }: Props) {
  return (
    <div className="h-full flex flex-col">
      <div className="flex items-center gap-2 px-4 py-2 bg-gray-800 border-b border-gray-700 text-sm text-gray-300 shrink-0">
        <FileCode className="w-4 h-4" />
        <span className="font-mono">{path}</span>
      </div>
      <div className="flex-1 overflow-auto">
        <SyntaxHighlighter
          language={language}
          style={oneDark}
          showLineNumbers
          customStyle={{
            margin: 0,
            borderRadius: 0,
            fontSize: "0.8125rem",
            minHeight: "100%",
            background: "#0d1117",
          }}
          lineNumberStyle={{ color: "#484f58", minWidth: "3em" }}
        >
          {content}
        </SyntaxHighlighter>
      </div>
    </div>
  );
}
