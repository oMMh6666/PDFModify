# PDFModify 7.1.2（主窗口标题显示版本号）

- 主窗口标题（caption）改为显示版本号：未打开文件时为 `PDFModify V7.1.2`；打开文件后为 `文件名 — PDFModify V7.1.2`（有未保存修改时文件名后带 `*`）。
- 其余功能、启动提速、签名后台懒加载与 7.1.1 一致；发布包仍为目录版 zip `PDFModify-7.1.2-win64.zip`，压缩包内一级目录 `PDFModify_V7.1.2/`。
- 打包规则：`build.py` 打 zip 时**不再把 `signature\` 里的个人签名 PNG 打进压缩包**（只保留空目录），`config/settings.json` 重置为默认值；`delivery\PDFModify` 本地目录里的签名和配置保持不变。