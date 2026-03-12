import { useMemo, useState } from "react";
import { ChevronRight, File, Folder, FolderOpen } from "lucide-react";
import type { FileEntry } from "../api/types";

interface TreeNode {
  name: string;
  path?: string;
  is_binary?: boolean;
  children: Map<string, TreeNode>;
}

function buildTree(files: FileEntry[]): TreeNode {
  const root: TreeNode = { name: "", children: new Map() };
  for (const f of files) {
    const parts = f.path.split("/");
    let node = root;
    for (let i = 0; i < parts.length; i++) {
      const part = parts[i];
      if (!node.children.has(part)) {
        const isFile = i === parts.length - 1;
        node.children.set(part, {
          name: part,
          path: isFile ? f.path : undefined,
          is_binary: isFile ? f.is_binary : undefined,
          children: new Map(),
        });
      }
      node = node.children.get(part)!;
    }
  }
  return root;
}

function sortChildren(node: TreeNode) {
  return [...node.children.values()].sort((a, b) => {
    const aIsFolder = !a.path;
    const bIsFolder = !b.path;
    if (aIsFolder !== bIsFolder) return aIsFolder ? -1 : 1;
    return a.name.localeCompare(b.name);
  });
}

function TreeItem({
  node,
  selectedPath,
  onSelect,
  depth,
  modifiedPaths,
}: {
  node: TreeNode;
  selectedPath: string | null;
  onSelect: (path: string) => void;
  depth: number;
  modifiedPaths?: Set<string>;
}) {
  const [open, setOpen] = useState(depth < 1);
  const isFolder = node.children.size > 0 && !node.path;
  const isSelected = node.path === selectedPath;

  const sorted = sortChildren(node);

  if (isFolder) {
    return (
      <div>
        <button
          onClick={() => setOpen(!open)}
          className="flex items-center gap-1 w-full px-2 py-1 hover:bg-gray-800 rounded text-sm text-gray-300 text-left"
          style={{ paddingLeft: `${depth * 12 + 8}px` }}
        >
          <ChevronRight
            className={`w-3.5 h-3.5 shrink-0 transition-transform ${open ? "rotate-90" : ""}`}
          />
          {open ? (
            <FolderOpen className="w-4 h-4 shrink-0 text-indigo-400" />
          ) : (
            <Folder className="w-4 h-4 shrink-0 text-indigo-400" />
          )}
          <span className="truncate">{node.name}</span>
        </button>
        {open && sorted.map((child) => (
          <TreeItem
            key={child.name}
            node={child}
            selectedPath={selectedPath}
            onSelect={onSelect}
            depth={depth + 1}
            modifiedPaths={modifiedPaths}
          />
        ))}
      </div>
    );
  }

  // #23: Binary file tooltip
  return (
    <button
      onClick={() => node.path && !node.is_binary && onSelect(node.path)}
      className={`flex items-center gap-1 w-full px-2 py-1 rounded text-sm text-left ${
        isSelected ? "bg-indigo-500/20 text-indigo-300" : "text-gray-400 hover:bg-gray-800 hover:text-gray-300"
      } ${node.is_binary ? "opacity-50 cursor-not-allowed" : ""}`}
      style={{ paddingLeft: `${depth * 12 + 8}px` }}
      disabled={node.is_binary}
      title={node.is_binary ? "二进制文件 - 无法预览" : undefined}
    >
      <span className="w-3.5 shrink-0" />
      <File className="w-4 h-4 shrink-0" />
      <span className="truncate">{node.name}</span>
      {node.path && modifiedPaths?.has(node.path) && (
        <span className="w-2 h-2 rounded-full bg-indigo-400 shrink-0 ml-auto" />
      )}
    </button>
  );
}

export default function FileTree({
  files,
  selectedPath,
  onSelect,
  modifiedPaths,
}: {
  files: FileEntry[];
  selectedPath: string | null;
  onSelect: (path: string) => void;
  modifiedPaths?: Set<string>;
}) {
  // #20: useMemo for buildTree
  const tree = useMemo(() => buildTree(files), [files]);
  const sorted = sortChildren(tree);

  return (
    <div className="py-2 overflow-y-auto h-full">
      {sorted.map((node) => (
        <TreeItem
          key={node.name}
          node={node}
          selectedPath={selectedPath}
          onSelect={onSelect}
          depth={0}
          modifiedPaths={modifiedPaths}
        />
      ))}
    </div>
  );
}
