import { FileCode } from "lucide-react";
import MDEditor from "@uiw/react-md-editor";
import { useTheme } from "../ThemeContext";

interface Props {
  path: string;
  content: string;
  onChange: (newContent: string) => void;
}

export default function MarkdownEditor({ path, content, onChange }: Props) {
  const { theme } = useTheme();

  return (
    <div className="h-full flex flex-col" data-color-mode={theme}>
      <div className="flex items-center px-4 py-2 bg-gray-800 border-b border-gray-700 text-sm text-gray-300 shrink-0">
        <div className="flex items-center gap-2">
          <FileCode className="w-4 h-4" />
          <span className="font-mono">{path}</span>
        </div>
      </div>
      <div className="flex-1 overflow-hidden">
        <MDEditor
          value={content}
          onChange={(val) => onChange(val ?? "")}
          height="100%"
          visibleDragbar={false}
          preview="live"
        />
      </div>
    </div>
  );
}
