# 验证记录

基线：`origin/main` / `16fa8fd9439dce770a3a0aea470a1baadf35b24f`；关联 #346。

- `python -m pytest tests/test_kb_pdf_ocr.py -q`：12 passed（5.28s）。真实图片 PDF 经中英文 OCR 后可索引、检索；混合文档扫描页在第 3 页，中文“营业收入”和英文 revenue 命中均保留第 3 页。重建后不重复切片。
- `python -m pytest -q`：882 passed、1 skipped（25.04s），包括已有上传、网盘、重建、权限和外部引擎用例。未配置真实 PostgreSQL 的既有用例跳过。
- `python -m ruff check blade_hub/kb/parse.py tests/test_kb_pdf_ocr.py`、`git diff --check`：通过。
- event loop 定向回归：事件同步证明 OCR 在工作线程等待时主循环仍继续；OCR 失败后 document 为 failed、无新切片。
- 本机实际扫描样本解析：1.448s，10ms 心跳采样 133 次，循环间隔中位数 11.06ms、最大 12.80ms。仅说明该本机小样本的响应情况，不推断生产吞吐。

默认和限制：仅无文字层的页面启动 OCR；最长边 3500px、单进程单步最多 60s、整份文件 OCR 最多 600s。空白页跳过；全空文件失败；组件缺失、进程错误、超时均失败并清理临时文件。原有文字层结果不重复合并。

真实样本为仓库自制清晰印刷体，正文可检索，部分标题仍可能误识别；未用客户真实影印件验收低清、倾斜和复杂表格。未自动重建历史资料、未发版部署。镜像构建和 Linux 上的真实 OCR 由 PR CI 补充验证。
