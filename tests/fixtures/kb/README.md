# 扫描版 PDF 回归样本

`scan-zh-en.pdf` 是自行生成的单页图片 PDF，不含文字层、业务数据或外部文档。

正文包含“季度报告显示营业收入增长。”、“销售合同已经完成审批。”以及“Quarterly revenue increased in 2026.”。测试先确认 pypdf 无法提取文字，再使用真实 Poppler/Tesseract，验证中英文可检索及原页码。识别不要求逐字一致，扫描质量和排版会影响 OCR 准确率。

生成方式：Pillow 创建 1654×2339 白底图片，STHeiti Medium 64px 黑字，文字左边距 100px、行坐标 180/310/440/570，200dpi 保存为纯图片 PDF。生成所用 Pillow 和字体只用于制作样本，运行测试不需要安装它们。
