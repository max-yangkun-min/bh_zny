import { useEffect, useState } from "react";
import { useParams, Link } from "react-router-dom";
import { ArrowLeft, Download } from "lucide-react";
import { fetchSkillDetail, fetchSkillFiles, fetchFileContent } from "../api/client";
import type { SkillDetail, FileEntry, FileContentResponse } from "../api/types";
import MarkdownRenderer from "../components/MarkdownRenderer";
import FileTree from "../components/FileTree";
import FileViewer from "../components/FileViewer";

export default function SkillDetailPage() {
  const { org, name } = useParams<{ org: string; name: string }>();
  const [skill, setSkill] = useState<SkillDetail | null>(null);
  const [files, setFiles] = useState<FileEntry[]>([]);
  const [selectedFile, setSelectedFile] = useState<FileContentResponse | null>(null);
  const [selectedPath, setSelectedPath] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [fileLoading, setFileLoading] = useState(false);

  useEffect(() => {
    if (!org || !name) return;
    Promise.all([fetchSkillDetail(org, name), fetchSkillFiles(org, name)])
      .then(([detail, fileList]) => {
        setSkill(detail);
        setFiles(fileList.files);
      })
      .finally(() => setLoading(false));
  }, [org, name]);

  const handleSelectFile = (path: string) => {
    if (!org || !name || path === selectedPath) return;
    setSelectedPath(path);
    setFileLoading(true);
    fetchFileContent(org, name, path)
      .then(setSelectedFile)
      .finally(() => setFileLoading(false));
  };

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-8 w-48 bg-gray-800 rounded animate-pulse" />
        <div className="h-64 bg-gray-900 rounded-xl animate-pulse" />
        <div className="h-96 bg-gray-900 rounded-xl animate-pulse" />
      </div>
    );
  }

  if (!skill) {
    return <p className="text-center text-gray-500 mt-16">Skill not found.</p>;
  }

  return (
    <div>
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div className="flex items-center gap-3">
          <Link
            to="/"
            className="p-2 rounded-lg hover:bg-gray-800 text-gray-400 hover:text-white transition-colors"
          >
            <ArrowLeft className="w-5 h-5" />
          </Link>
          <div>
            <div className="flex items-center gap-2">
              <span className="text-xs font-medium px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-300">
                {org}
              </span>
              <h1 className="text-2xl font-bold text-white">{skill.name}</h1>
            </div>
            <p className="text-gray-400 text-sm mt-1">{skill.description}</p>
          </div>
        </div>
        <a
          href={`/skills/${org}/${name}/download`}
          className="flex items-center gap-2 px-4 py-2 bg-indigo-600 hover:bg-indigo-500 text-white text-sm rounded-lg transition-colors"
        >
          <Download className="w-4 h-4" />
          Download
        </a>
      </div>

      {/* Markdown content */}
      <div className="bg-gray-900 rounded-xl border border-gray-800 p-6 mb-6">
        <MarkdownRenderer content={skill.content} />
      </div>

      {/* File browser */}
      {files.length > 0 && (
        <div className="bg-gray-900 rounded-xl border border-gray-800 overflow-hidden">
          <div className="px-4 py-3 border-b border-gray-800">
            <h2 className="text-sm font-semibold text-gray-300">Files</h2>
          </div>
          <div className="flex h-[500px]">
            {/* File tree */}
            <div className="w-64 shrink-0 border-r border-gray-800 overflow-y-auto">
              <FileTree
                files={files}
                selectedPath={selectedPath}
                onSelect={handleSelectFile}
              />
            </div>
            {/* File content */}
            <div className="flex-1 overflow-hidden">
              {fileLoading ? (
                <div className="flex items-center justify-center h-full">
                  <div className="w-6 h-6 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />
                </div>
              ) : selectedFile ? (
                <FileViewer
                  path={selectedFile.path}
                  content={selectedFile.content}
                  language={selectedFile.language}
                />
              ) : (
                <div className="flex items-center justify-center h-full text-gray-600 text-sm">
                  Select a file to view its contents
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
