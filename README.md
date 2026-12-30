# PDF水印清理工具

> **PDF 水印删不掉？把藏进页面内容流、图层和表单里的那层“顽疾”连根揭掉。**
>
> Windows 本地 PDF 去水印工具：把 PDF 直接拖进窗口即可批量处理，支持文字、图片、注释、OCG 图层、矢量路径、嵌入 Form XObject 与平铺图案水印；清理完成后弹出保存位置选择，原文件始终不会被改动。

很多 PDF 水印根本不是阅读器菜单里的“水印对象”：它可能已经写进页面内容流，藏在可选内容图层（OCG）里，嵌套在 Form XObject 或平铺 Pattern 里，或者作为注释、透明图片叠加在正文之上。这时阅读器自带的“删除水印”往往找不到目标。本工具逐页解析 PDF 绘制指令，定位这些水印对象，只把它们对应的绘制指令或对象裁掉——不重绘页面、不转成图片，正文、字体、页面尺寸和版式保持原样。

这是一个**本地离线工具**。图形界面、命令行和 MCP 服务都在本机处理 PDF，不会上传文件，也不需要联网账号。

## 下载与使用

1. 打开 [Releases](https://github.com/Wangjiahui01/pdf-watermark-cleaner/releases/latest)，下载 `pdf-watermark-cleaner-v1.2.1-windows-x64.zip`。
2. 解压整个文件夹，运行 `PDF水印清理.exe`；`_internal` 运行目录需要保留。
3. 导入 PDF，三种方式任选：
   - **直接拖入**：把一个或多个 PDF、或包含 PDF 的文件夹拖到窗口任意主要区域，松开鼠标即可加入队列；
   - 点击“添加文件”多选 PDF；
   - 点击“导入文件夹”载入该文件夹下的全部 PDF。
4. 程序会自动检测每个文件的每一页。左侧水印清单默认全选，可逐项取消；右侧预览用朱线对比原件与清理结果，朱色虚线框标出当前将被清理的区域。
5. 点击“开始清理”。**清理完成后才会弹出保存位置选择**：
   - 单个文件：弹出“另存为”对话框，可自由选择文件名和位置；
   - 多个文件：弹出文件夹选择对话框，统一保存为 `原文件名_无水印.pdf`；重名时自动改为 `_无水印_2.pdf`、`_无水印_3.pdf`，不覆盖已有文件；
   - 取消保存：临时结果会被丢弃，不会写出任何文件，原 PDF 不受影响。

程序不会覆盖或修改输入的原 PDF。

## 能处理哪些水印

| 水印类型 | 支持情况 | 识别依据与说明 |
|---|---|---|
| 文字水印 | 支持 | 浅色、白色、深色、半透明、大字号等；深色不透明文字在倾斜、平铺或遮挡正文时同样可识别 |
| 旋转/倾斜文字 | 支持 | 任意角度，包括 45° 这类非直角；旋转信息来自页面文字追踪 |
| 平铺文字 | 支持 | 同页重复出现的同款水印会合并成一条列出，一次删除全部；跨页水印逐页处理 |
| 水印关键词 | 支持 | “内部资料、机密、草稿、样本、DRAFT、CONFIDENTIAL、SAMPLE”等；需同时具有字号、倾斜、平铺、透明度或遮挡正文等版式特征，避免误伤正文中提到的词 |
| 遮挡正文的文字 | 支持 | 文字框压在更小字号的正文上（文字型叠印水印）会被标为“遮挡正文” |
| 平铺图案水印 | 支持 | PDF Tiling Pattern 里的文字/图形水印，直接修改 Pattern 源内容，不重复每个格子 |
| 图片水印 | 支持 | 透明/带蒙版图片、覆盖正文的图片、旋转或变形的图片、重复平铺的图片；多图页面里的透明叠加图也能识别 |
| 整页唯一覆盖图 | 有条件支持 | 有文字层且页面只引用一张图片、占版面 4%～75% 时列为候选，仍需在预览中确认 |
| 注释型水印 | 支持 | 注释对象里的 FreeText、Stamp、Watermark；半透明或大面积的 Square、Circle、Polygon、PolyLine、Ink 图形注释 |
| OCG 可选内容图层 | 支持 | 图层名包含 Watermark、水印、样本、机密、保密、DRAFT 等标识的可选内容层 |
| 矢量路径水印 | 支持 | 浅色、半透明或整体倾斜的复杂矢量路径/轮廓图形 |
| 嵌入 Form/Pattern 的水印 | 支持 | 递归进入嵌套的 Form XObject 与 Pattern，找到真正的绘制流并从源对象删除 |
| 已加密或损坏的 PDF | 不保证 | 打开失败会在队列中标记“读取失败”，不影响其他文件 |
| 整页扫描图 / 已合成进像素的水印 | 不支持无损移除 | 水印与正文属于同一张位图，需要 OCR/图像修复；工具会提示，不会把整页图当水印删除，也不会涂抹画面 |

水印识别是启发式判断，不保证 100% 准确。浅色的大标题、装饰图形、页面唯一插图、页眉 logo 等版式元素也可能成为候选；请先看清单依据和朱线预览，取消不应删除的项目。图片规则刻意保留了保守边界：没有文字层的整页扫描图不会自动列为图片水印。

## 命令行和 AI 调用

程序自带 `--cli`，本机 AI 助手或自动化程序在获得本地文件和命令执行权限后，可以像普通命令行工具一样调用，无需先做 MCP 封装。

处理单个文件：

```powershell
PDF水印清理.exe --cli "D:\PDF\输入.pdf" -o "D:\输出\输入_无水印.pdf" --report "D:\输出\处理结果.txt"
```

处理文件夹内的 PDF：

```powershell
PDF水印清理.exe --cli "D:\待处理" -o "D:\处理结果" --report "D:\处理结果\报告.txt"
```

文件夹模式逐份处理并写出报告；没有候选水印的 PDF 会原样复制到输出目录。命令行与图形界面共用同一套检测与裁剪引擎。

## MCP 服务

仓库另含本地 stdio MCP 服务，兼容支持 stdio MCP 的 AI 客户端。服务名 `pdf-watermark-cleaner`，提供两个工具：

- `analyze_pdf_watermarks(input_pdf)`：返回每页候选水印的 `candidate_id`、页码、`type`（text / image / annotation / ocg / vector）、识别依据、颜色、透明度、字号、旋转和 `embedded_object`；
- `remove_pdf_watermarks(input_pdf, output_pdf, candidate_ids)`：按选中的候选 ID 另存为新 PDF，拒绝覆盖已有文件。

MCP 服务默认只能访问启动目录；建议通过 `PDF_WATERMARK_ALLOWED_DIRS` 设置专用输入/输出目录。接入步骤见[《MCP 接入说明》](docs/mcp-setup-zh.md)。

MCP 工具会把候选水印文字、文件名和输出路径返回给 AI 客户端。PDF 文件本身在本地处理；请只把适合交给 AI 查看候选信息的目录加入允许列表。已栅格化进扫描像素的水印不会作为候选返回。

## 从源码运行

要求 Windows 10/11、Python 3.11 和 pip：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python src\pdf_watermark_cleaner.py
```

`requirements.txt` 包含 `PyMuPDF==2.1`、`Pillow==10.1.0` 和用于原生 Windows 拖放的 `tkinterdnd2==0.7.0`。

安装 MCP 服务依赖：

```powershell
python -m pip install -r requirements-mcp.txt
```

运行检查（28 项测试，覆盖基础行为、新增水印类型、字体解码、文字配对、拖放辅助与 MCP）：

```powershell
python -m unittest discover -s tests -v
```

打包 Windows 版本：

```powershell
python -m pip install -r requirements-build.txt
.\build_windows.ps1
```

打包结果位于 `dist\PDF水印清理`，压缩下载包位于 `dist\pdf-watermark-cleaner-v1.2.1-windows-x64.zip`。

## 检测思路

1. **内容流解析**：用轻量 PDF 词法分析器读取页面和嵌入对象的绘制指令，跟踪 `q/Q` 图形状态、CTM、填充/描边颜色、`ExtGState` 透明度、文本矩阵、渲染模式与标记内容（BDC/EMC）。
2. **字体解码与文字追踪配对**：按字体的 UCS-2 编码或 `/ToUnicode` 映射把绘制指令中的原始字符串还原为 Unicode；同时把 `BT...ET` 文本块与 MuPDF 的文字追踪结果配对，取回真实文本、外框、方向与图层名；用分桶索引避免长文档上的平方级比较。
3. **版式与语义判定**：综合颜色、透明度、字号、倾斜角、平铺重复、遮挡正文、水印关键词和图层名等证据；用空间网格索引加速重叠判断。
4. **嵌入对象递归**：递归遍历 Form XObject 与平铺 Pattern，得到页面坐标下的大小和位置，并记录水印真正所在的流（页面流或嵌入对象流）。
5. **无损裁剪**：对页面流或嵌入流裁剪目标绘制块，对注释对象直接删除；校验 `q/Q` 配平，跳过可能破坏版面的异常块。

## 许可证

本项目采用 **GNU AGPL-3.0**，许可证全文见 [`LICENSE`](LICENSE)。PyMuPDF 采用 AGPL 或 Artifex 商业许可双重许可；本项目按 AGPL 路线发布。第三方组件和版本见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 搜索关键词

PDF去水印、PDF水印清理、PDF删除水印、PDF水印移除、批量去水印、拖拽去水印、PDF图层水印、PDF矢量水印、Windows PDF工具、PDF watermark remover、remove watermark from PDF、batch PDF watermark removal、PDF drag and drop watermark remover、PyMuPDF。

AI 搜索和网页搜索是否收录由索引服务决定，无法保证排名或收录时间；本仓库使用中英文标题、功能说明、命令行示例和 GitHub topics 帮助检索系统理解项目。
