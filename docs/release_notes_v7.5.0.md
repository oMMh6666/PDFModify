## PDFModify 7.5.0 正式版（修复空白页 / 异常页面框加水印失败：CropBox not in MediaBox）

本版基于 7.4.0，修复部分空白页或页面框不规范的 PDF 在整批加水印时报错中断的问题；其余功能保持不变。

### 修复内容

- **修复 `CropBox not in MediaBox`**：部分 PDF（常见于排版/扫描软件生成的空白页，以及个别旋转页）的 `MediaBox` 带极小负偏移（如 `-14.1732`、`-0.0000305176`），或 `CropBox` 与 `MediaBox` 原始坐标不规范，PyMuPDF 读取的 CropBox 与 MediaBox 不相容，临时展开 CropBox 时会抛出 `CropBox not in MediaBox`，导致整批水印失败。
- **异常页面自动回退**：现在遇到无法展开 CropBox 的页面，不再报错中断，而是保持页面原始 `MediaBox` / `CropBox` 不变，直接按当前可见页叠加水印；空白页同样可以正常铺满水印，普通裁剪页仍沿用原「展开 → 贴图 → 恢复 CropBox」流程。
- **验证**：水印自检新增异常空白页、普通无内容空白页、MediaBox 极小负偏移页与普通裁剪页回归用例，共 55 项全部通过；使用 396 页实际 PDF 全书加水印验证通过（含第 4 页等异常空白页及末尾多个旋转页）。

### 打包与交付

- 版本号 7.5.0；exe 文件属性版本资源为 7.5.0.0。
- 发布包为目录版 zip `PDFModify-7.5.0-win64.zip`，压缩包内一级目录 `PDFModify_V7.5.0\`；`signature\` 只保留空目录（不含个人签名 PNG），`config\settings.json` 重置为默认值。

### 下载与运行

1. 下载 `PDFModify-7.5.0-win64.zip`；
2. 解压得到一级目录 `PDFModify_V7.5.0\`，双击其中的 `PDFModify.exe` 直接运行，无需安装 Python；
3. 配置在 `config\`，签名图片放 `signature\`，删掉整个目录即卸载。

### 隐私说明

发布包内 `signature\` 为空，不含任何个人签名图片或本机路径配置；演示与测试截图均使用虚构示例文件与合成印章，不含真实人名、签名图片或公章。