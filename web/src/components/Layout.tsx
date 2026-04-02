import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Moon, Sun } from "lucide-react";
import { useTheme } from "../ThemeContext";

export default function Layout({ children }: { children: ReactNode }) {
  const { theme, toggle } = useTheme();

  return (
    <div className="min-h-screen bg-gray-950 flex flex-col">
      <header className="border-b border-gray-800 bg-gray-950/80 backdrop-blur-sm sticky top-0 z-50">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 h-16 flex items-center justify-between">
          <div className="flex items-center gap-6">
            <Link to="/" className="flex items-center gap-2 text-gray-50 hover:text-indigo-400 transition-colors">
              <img src="/logo.png" className="w-8 h-8" alt="BladeHub" />
              <span className="text-xl font-semibold">BladeHub</span>
            </Link>
            <nav className="hidden sm:flex items-center gap-4">
              <Link to="/" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                Skills
              </Link>
              <Link to="/tools" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                工具
              </Link>
              <Link to="/data-sources" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                数据源
              </Link>
              <Link to="/knowledge-bases" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                知识库
              </Link>
              <Link to="/agents" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                Agent
              </Link>
              <Link to="/scenarios" className="text-base text-gray-400 hover:text-gray-50 transition-colors">
                场景
              </Link>
            </nav>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={toggle}
              className="p-2 rounded-lg text-gray-400 hover:text-gray-50 hover:bg-gray-800 transition-colors"
              title={theme === "dark" ? "切换到浅色模式" : "切换到深色模式"}
            >
              {theme === "dark" ? <Sun className="w-6 h-6" /> : <Moon className="w-6 h-6" />}
            </button>
          </div>
        </div>
      </header>
      <main className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 flex-1 w-full">
        {children}
      </main>
      <footer className="border-t border-gray-800 py-6 mt-auto">
        <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 flex flex-col sm:flex-row items-center justify-between gap-4 text-sm text-gray-500">
          <span>&copy; {new Date().getFullYear()} BladeHub</span>
          <div className="flex items-center gap-4">
            <a
              href="http://www.bladeai.com.cn/"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-gray-300 transition-colors"
            >
              BladeAI
            </a>
          </div>
        </div>
      </footer>
    </div>
  );
}
