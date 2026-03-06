import { Link } from "react-router-dom";
import { FileQuestion } from "lucide-react";

// #16: 404 page
export default function NotFoundPage() {
  return (
    <div className="text-center py-24">
      <div className="inline-flex items-center justify-center w-20 h-20 rounded-full bg-gray-800 mb-6">
        <FileQuestion className="w-10 h-10 text-gray-500" />
      </div>
      <h1 className="text-4xl font-bold text-white mb-3">404</h1>
      <p className="text-gray-400 mb-8 text-lg">Page not found</p>
      <Link
        to="/"
        className="inline-flex items-center gap-2 px-5 py-2.5 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg transition-colors"
      >
        Back to home
      </Link>
    </div>
  );
}
