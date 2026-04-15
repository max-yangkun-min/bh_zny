import { FileCode } from "lucide-react";
import { useTheme } from "../ThemeContext";

interface Props {
  path: string;
  content: string;
  onChange: (newContent: string) => void;
}

export default function FileEditor({ path, content, onChange }: Props) {
  const { theme } = useTheme();
  const isLight = theme === "light";

  return (
    <div className="h-full flex flex-col">
      <div className="flex items-center px-4 py-2 bg-gray-800 border-b border-gray-700 text-sm text-gray-300 shrink-0">
        <div className="flex items-center gap-2">
          <FileCode className="w-4 h-4" />
          <span className="font-mono">{path}</span>
        </div>
      </div>
      <div className="flex-1 overflow-hidden">
        <textarea
          value={content}
          onChange={(e) => onChange(e.target.value)}
          className="w-full h-full p-4 font-mono text-[0.8125rem] leading-relaxed resize-none focus:outline-none border-none"
          style={{
            background: isLight ? "#ffffff" : "#0d1117",
            color: isLight ? "#1f2937" : "#e5e7eb",
          }}
          spellCheck={false}
        />
      </div>
    </div>
  );
}
