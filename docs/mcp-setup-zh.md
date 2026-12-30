# MCP 接入

本项目提供本地 stdio MCP 服务。AI 客户端会在用户电脑启动 `src/pdf_watermark_mcp.py`，PDF 不会发到本项目的远程服务器。

服务公开两个工具：

- `analyze_pdf_watermarks`：扫描允许目录中的 PDF 全部页面，返回候选水印 ID、页码、类型（`text`、`image`、`annotation`、`ocg`、`vector`）、识别依据，以及 `embedded_object`（水印是否位于 Form XObject / Pattern 等嵌入对象中）。
- `remove_pdf_watermarks`：接收选中的候选 ID，把结果另存为新 PDF。

可识别的候选包括文字水印（浅色、半透明、大字号、倾斜、平铺、遮挡正文、水印关键词）、透明或蒙版叠加图片、注释对象、OCG 水印图层、矢量路径，以及嵌套在 Form XObject / 平铺 Pattern 里的水印。已经栅格化进扫描页图片像素里的水印无法无损移除，不会作为候选返回。

服务默认只访问启动目录。推荐通过 `PDF_WATERMARK_ALLOWED_DIRS` 明确指定允许读取和写入的文件夹。输入、输出都必须在允许目录内；输出目录必须预先存在；输出文件不得覆盖输入文件或已有文件。

## 安装

要求 Python 3.11 或更新版本。

```powershell
git clone https://github.com/Wangjiahui01/pdf-watermark-cleaner.git
cd pdf-watermark-cleaner
py -3.11 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements-mcp.txt
```

也可以下载 GitHub Release 的 Windows ZIP 并完整解压。压缩包内含 `pdf_watermark_mcp.py`、`wm_core.py` 和 `requirements-mcp.txt`；在解压后的 `PDF水印清理` 目录运行上面的虚拟环境和依赖安装命令，再把 MCP 配置中的脚本路径指向该目录下的 `pdf_watermark_mcp.py`。

## Codex

在用户级 `~/.codex/config.toml` 添加 MCP 配置，修改为本机仓库路径和允许访问的目录：

```toml
[mcp_servers.pdf_watermark_cleaner]
command = "D:/path/to/pdf-watermark-cleaner/.venv-mcp/Scripts/python.exe"
args = ["D:/path/to/pdf-watermark-cleaner/src/pdf_watermark_mcp.py"]
env = { PDF_WATERMARK_ALLOWED_DIRS = "D:/PDFs;D:/PDFs/cleaned" }
```

重启或重新加载 Codex 后，客户端可列出两个工具。Codex 的 MCP 配置见[官方配置说明](https://developers.openai.com/codex/mcp)。

## Claude Desktop

在 `%APPDATA%\Claude\claude_desktop_config.json` 的 `mcpServers` 对象中加入：

```json
{
  "mcpServers": {
    "pdf-watermark-cleaner": {
      "command": "D:\\path\\to\\pdf-watermark-cleaner\\.venv-mcp\\Scripts\\python.exe",
      "args": ["D:\\path\\to\\pdf-watermark-cleaner\\src\\pdf_watermark_mcp.py"],
      "env": {
        "PDF_WATERMARK_ALLOWED_DIRS": "D:\\PDFs;D:\\PDFs\\cleaned"
      }
    }
  }
}
```

保存配置后完全退出并重启 Claude Desktop。Windows 配置路径和 stdio 连接方式参见[MCP 官方本地服务说明](https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-local-servers)。Cursor 等其他支持 stdio MCP 的客户端也可使用同一 `command`、`args` 和 `env` 设置；配置文件位置以对应客户端文档为准。

## AI 使用流程

让 AI 先调用 `analyze_pdf_watermarks`，检查候选文字、类型、页码和识别依据，再把确认要处理的 `candidate_id` 传给 `remove_pdf_watermarks`。工具要求显式传入候选 ID，并拒绝覆盖现有文件；嵌入对象中的水印按对象删除，同一嵌入对象被多页复用时会一并生效。

MCP 结果会把候选水印文字、文件名和输出路径返回给 AI 客户端。PDF 文件本身由本地进程读取和处理；候选信息会进入 AI 客户端上下文，因此请只配置适合交给该 AI 查看信息的目录。
