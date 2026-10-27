import { createContext } from "react";

/** 嵌在「Skill 管理」这类带侧边子导航的外壳里：子导航已标明在哪，子页不再出大标题，只留说明和操作。 */
export const EmbeddedPage = createContext(false);

/** 管理类表格统一样式（按 Skill 管理草图：13px、10px 圆角、表头加粗） */
export const tableWrapClass = "overflow-x-auto rounded-[10px] border border-gray-700";
export const tableClass = "w-full text-[13px]";
export const theadClass = "bg-gray-800/60 text-left text-[13px] text-gray-400";
