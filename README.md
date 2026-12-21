# PDF水印清理工具

> **PDF 水印删不掉？从页面内容里找出那层“顽疾”。**
>
> Windows 本地 PDF watermark remover，支持文字、平铺文字、FreeText/Stamp 注释和一类受限的图片水印；带图形界面、整本多页处理、多文件批处理和命令行模式。

很多 PDF 水印不是阅读器菜单里的“水印对象”：它可能已经写进页面内容流，或作为注释、图片放在页面上。此时阅读器的删除按钮找不到目标。本工具会逐页识别可处理的水印，删除选中的内容，并把结果另存为新文件。

这是一个**本地离线工具**。图形界面、命令行和 MCP 服务均在用户电脑处理 PDF，不会把输入文件上传到本项目的服务器。

## 下载使用

1. 打开 [Releases](https://github.com/Wangjunxiang1027/pdf-watermark-cleaner/releases/latest)，下载 Windows 压缩包。
2. 解压整个文件夹，运行 `PDF水印清理.exe`。`_internal` 运行目录需要保留。
3. 添加一个或多个 PDF，查看水印清单和预览，选择保存目录后开始清理。

原 PDF 不会被 GUI 覆盖，清理结果会另存为新文件。首次启动需要加载本地 PDF 引擎，可能稍慢。

## 能处理什么

| 类型 | 支持方式 | 注意事项 |
|---|---|---|
| 写入页面内容流的浅色、半透明、大字号文字 | 支持 | 自动识别每一页，清单允许逐项取消 |
| 旋转或平铺文字 | 支持 | 同页重复的同类文字合并显示，删除时处理所有匹配块 |
| FreeText、Stamp 注释 | 支持 | 其他注释类型会保留，避免误删批注或图形 |
| 图片水印 | 有限支持 | 仅识别页面唯一图片、页面存在文字层、图片占页面4%至75%的情况 |
| 扫描件整页图片、正文配图、复杂矢量图水印 | 不保证 | 扫描页的图片与正文是一体的，程序不会把整页图片当水印删除 |

文字识别按颜色、透明度和字号特征判断，不能保证对所有 PDF 布局都准确。页面中的浅色正文、大字号标题或符合图片条件的装饰图也可能成为候选；清理前请查看清单并确认。图片规则刻意保守，宁可漏掉不确定的图，也不自动删除整页扫描内容。

## 命令行和 AI 调用

程序自带 `--cli`，本机 AI 助手或自动化程序在获得本地文件和命令执行权限后，可以通过命令行调用，无需先做 MCP 封装。

处理单个文件：

```powershell
PDF水印清理.exe --cli "D:\PDF\输入.pdf" -o "D:\输出\输入_无水印.pdf" --report "D:\输出\处理结果.txt"
```

处理文件夹内的 PDF：

```powershell
PDF水印清理.exe --cli "D:\待处理" -o "D:\处理结果" --report "D:\处理结果\报告.txt"
```

文件夹模式会逐份处理并写出报告。没有候选水印的 PDF 会原样复制到输出目录。

## MCP 服务

仓库另含本地 stdio MCP 服务，兼容支持 stdio MCP 的 AI 客户端。它提供 `analyze_pdf_watermarks` 和 `remove_pdf_watermarks` 两个工具：先分析并返回候选 ID，再按选中 ID 另存处理结果。服务默认只允许访问启动目录；建议通过 `PDF_WATERMARK_ALLOWED_DIRS` 设置专用输入/输出目录。接入步骤见[《MCP 接入说明》](docs/mcp-setup-zh.md)。

MCP 工具会把候选水印文字、文件名和输出路径返回给 AI 客户端。PDF 文件本身在本地处理；请只把适合交给 AI 查看候选信息的目录加入允许列表。

## 从源码运行

要求 Windows、Python 3.11 和 pip：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python src\pdf_watermark_cleaner.py
```

安装 MCP 服务依赖：

```powershell
python -m pip install -r requirements-mcp.txt
```

运行检查：

```powershell
python -m unittest discover -s tests -v
```

打包 Windows 版本：

```powershell
python -m pip install -r requirements-build.txt
.\build_windows.ps1
```

打包结果位于 `dist\PDF水印清理`，压缩下载包位于 `dist\PDF水印清理-v1.1.0-win-x64.zip`。

## 许可证

本项目采用 **GNU AGPL-3.0**，许可证全文见 [`LICENSE`](LICENSE)。PyMuPDF 采用 AGPL 或 Artifex 商业许可双重许可；本项目按 AGPL 路线发布。第三方组件和版本见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 搜索关键词

PDF去水印、PDF水印清理、PDF删除水印、PDF水印移除、批量去水印、Windows PDF工具、PDF watermark remover、remove watermark from PDF、batch PDF watermark removal、PyMuPDF。

AI 搜索和网页搜索是否收录由索引服务决定，无法保证排名或收录时间；本仓库使用中英文标题、功能说明、命令行示例和 GitHub topics 帮助检索系统理解项目。
