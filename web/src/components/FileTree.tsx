import { useEffect, useRef, useState } from "react";
import { ChevronRight, File, Folder, FolderOpen, Loader2 } from "lucide-react";
import { fetchSkillTree } from "../api/client";
import type { DirEntry } from "../api/types";

// 懒加载文件树：挂载只拉根目录一层，点开文件夹才拉那一层。
// 不再一次性递归拉全 repo——含上万文件的 skill 详情页因此从数十秒降到秒开。
//
// 版本(gitRef)切换时的状态重置走「父层 key」而非 effect 内重置：父组件以
// `key={org/name/gitRef}` 渲染本组件，ref 一变整棵树重挂载，所有展开/已加载状态
// 自动归零。如此既符合 react-hooks/set-state-in-effect（effect 体不同步 setState），
// 也省掉每个 FolderNode 的重置 effect。

interface NodeProps {
  org: string;
  name: string;
  gitRef: string | null;
  entry: DirEntry;
  depth: number;
  selectedPath: string | null;
  onSelect: (path: string) => void;
}

function FileNode({ entry, depth, selectedPath, onSelect }: NodeProps) {
  const isSelected = entry.path === selectedPath;
  return (
    <button
      onClick={() => !entry.is_binary && onSelect(entry.path)}
      className={`flex items-center gap-1 w-full px-2 py-1 rounded text-sm text-left ${
        isSelected
          ? "bg-indigo-500/20 text-indigo-300"
          : "text-gray-400 hover:bg-gray-800 hover:text-gray-300"
      } ${entry.is_binary ? "opacity-50 cursor-not-allowed" : ""}`}
      style={{ paddingLeft: `${depth * 12 + 8}px` }}
      disabled={entry.is_binary}
      title={entry.is_binary ? "二进制文件 - 无法预览" : undefined}
    >
      <span className="w-3.5 shrink-0" />
      <File className="w-4 h-4 shrink-0" />
      <span className="truncate">{entry.name}</span>
    </button>
  );
}

function FolderNode(props: NodeProps) {
  const { org, name, gitRef, entry, depth, selectedPath, onSelect } = props;
  const [open, setOpen] = useState(false);
  const [children, setChildren] = useState<DirEntry[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // 父文件夹收起会卸载本节点；用 ref 守卫，避免请求未回时对已卸载组件 setState。
  const mounted = useRef(true);
  useEffect(() => () => {
    mounted.current = false;
  }, []);

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && children === null && !loading) {
      setLoading(true);
      setError(null);
      fetchSkillTree(org, name, entry.path, gitRef)
        .then((r) => mounted.current && setChildren(r.entries))
        .catch((e) => mounted.current && setError(e.message))
        .finally(() => mounted.current && setLoading(false));
    }
  };

  return (
    <div>
      <button
        onClick={toggle}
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
        <span className="truncate">{entry.name}</span>
        {loading && (
          <Loader2 className="w-3.5 h-3.5 shrink-0 ml-auto animate-spin text-gray-500" />
        )}
      </button>
      {open && (
        <>
          {error && (
            <p
              className="px-2 py-1 text-xs text-red-400"
              style={{ paddingLeft: `${(depth + 1) * 12 + 8}px` }}
            >
              加载失败：{error}
            </p>
          )}
          {children?.map((child) => (
            <TreeNode
              key={child.path}
              org={org}
              name={name}
              gitRef={gitRef}
              entry={child}
              depth={depth + 1}
              selectedPath={selectedPath}
              onSelect={onSelect}
            />
          ))}
        </>
      )}
    </div>
  );
}

function TreeNode(props: NodeProps) {
  return props.entry.type === "dir" ? <FolderNode {...props} /> : <FileNode {...props} />;
}

export default function FileTree({
  org,
  name,
  gitRef,
  selectedPath,
  onSelect,
}: {
  org: string;
  name: string;
  gitRef: string | null;
  selectedPath: string | null;
  onSelect: (path: string) => void;
}) {
  const [roots, setRoots] = useState<DirEntry[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // loading 初值即 true；本组件由父层按 org/name/gitRef 作 key 重挂载，故 effect
  // 每次挂载只跑一次、只在 async 回调里 setState（不在 effect 体内同步 setState）。
  useEffect(() => {
    let alive = true;
    fetchSkillTree(org, name, "", gitRef)
      .then((r) => {
        if (alive) {
          setRoots(r.entries);
          setError(null);
        }
      })
      .catch((e) => alive && setError(e.message))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
  }, [org, name, gitRef]);

  if (loading) {
    return (
      <div className="flex items-center justify-center py-6 text-gray-500">
        <Loader2 className="w-5 h-5 animate-spin" />
      </div>
    );
  }
  if (error) {
    return <p className="px-3 py-2 text-xs text-red-400">加载失败：{error}</p>;
  }
  if (!roots || roots.length === 0) {
    return <p className="px-3 py-2 text-xs text-gray-500">空仓库</p>;
  }

  return (
    <div className="py-2 overflow-y-auto h-full">
      {roots.map((entry) => (
        <TreeNode
          key={entry.path}
          org={org}
          name={name}
          gitRef={gitRef}
          entry={entry}
          depth={0}
          selectedPath={selectedPath}
          onSelect={onSelect}
        />
      ))}
    </div>
  );
}
