import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf
from mcp import Client, StdioServerParameters

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from pdf_watermark_mcp import _ALLOWED_DIRS_ENV, mcp


def _tool_payload(result):
    if result.structured_content is not None:
        return result.structured_content
    text_blocks = [item.text for item in result.content if hasattr(item, "text")]
    if not text_blocks:
        raise AssertionError("MCP tool returned no readable content.")
    return json.loads(text_blocks[0])


class McpServerTests(unittest.TestCase):
    def test_stdio_client_can_start_server_and_list_tools(self):
        async def call_tools():
            parameters = StdioServerParameters(
                command=sys.executable,
                args=[str(REPO_ROOT / "src" / "pdf_watermark_mcp.py")],
            )
            async with Client(parameters) as client:
                listing = await client.list_tools()
                return {tool.name for tool in listing.tools}

        names = asyncio.run(call_tools())
        self.assertIn("analyze_pdf_watermarks", names)
        self.assertIn("remove_pdf_watermarks", names)

    def test_analyze_then_remove_selected_candidate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            input_path = root / "marked.pdf"
            output_dir = root / "out"
            output_dir.mkdir()
            output_path = output_dir / "clean.pdf"

            doc = pymupdf.open()
            page = doc.new_page(width=595, height=842)
            page.insert_text((48, 72), "MCP source body", fontsize=11)
            page.insert_text(
                (70, 350), "CONFIDENTIAL", fontsize=52,
                color=(0.72, 0.72, 0.85), fill_opacity=0.35,
            )
            doc.save(input_path)
            doc.close()

            async def call_tools():
                async with Client(mcp) as client:
                    listed = await client.list_tools()
                    names = {tool.name for tool in listed.tools}
                    self.assertIn("analyze_pdf_watermarks", names)
                    self.assertIn("remove_pdf_watermarks", names)

                    analysis = await client.call_tool(
                        "analyze_pdf_watermarks", {"input_pdf": str(input_path)}
                    )
                    self.assertFalse(analysis.is_error)
                    candidate_id = _tool_payload(analysis)["candidates"][0]["candidate_id"]

                    removal = await client.call_tool(
                        "remove_pdf_watermarks",
                        {
                            "input_pdf": str(input_path),
                            "output_pdf": str(output_path),
                            "candidate_ids": [candidate_id],
                        },
                    )
                    self.assertFalse(removal.is_error)
                    return _tool_payload(removal)

            with patch.dict(os.environ, {_ALLOWED_DIRS_ENV: str(root)}):
                result = asyncio.run(call_tools())

            self.assertEqual(result["removed_blocks"], 1)
            self.assertTrue(output_path.is_file())
            cleaned = pymupdf.open(output_path)
            text = cleaned[0].get_text()
            self.assertIn("MCP source body", text)
            self.assertNotIn("CONFIDENTIAL", text)
            cleaned.close()

    def test_server_rejects_paths_outside_allowed_directories(self):
        with tempfile.TemporaryDirectory() as allowed_dir, tempfile.TemporaryDirectory() as denied_dir:
            outside = Path(denied_dir) / "outside.pdf"
            doc = pymupdf.open()
            doc.new_page()
            doc.save(outside)
            doc.close()

            async def call_tool():
                async with Client(mcp) as client:
                    return await client.call_tool(
                        "analyze_pdf_watermarks", {"input_pdf": str(outside)}
                    )

            with patch.dict(os.environ, {_ALLOWED_DIRS_ENV: allowed_dir}):
                result = asyncio.run(call_tool())

            self.assertTrue(result.is_error)
            message = " ".join(item.text for item in result.content if hasattr(item, "text"))
            self.assertIn("outside the configured directories", message)

    def test_mcp_removes_candidate_inside_form_xobject(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            stamp_path = root / "stamp.pdf"
            stamp_doc = pymupdf.open()
            stamp_page = stamp_doc.new_page(width=595, height=842)
            stamp_page.insert_text(
                (120, 420), "FORM WATERMARK", fontsize=46,
                color=(0.7, 0.7, 0.75), fill_opacity=0.4,
            )
            stamp_doc.save(stamp_path)
            stamp_doc.close()

            input_path = root / "form.pdf"
            doc = pymupdf.open()
            page = doc.new_page(width=595, height=842)
            page.insert_text((48, 72), "MCP form body", fontsize=11)
            with pymupdf.open(stamp_path) as source:
                page.show_pdf_page(page.rect, source, 0, overlay=True)
            doc.save(input_path)
            doc.close()
            output_path = root / "form-clean.pdf"

            async def call_tools():
                async with Client(mcp) as client:
                    analysis = await client.call_tool(
                        "analyze_pdf_watermarks", {"input_pdf": str(input_path)}
                    )
                    payload = _tool_payload(analysis)
                    self.assertTrue(payload["candidates"][0]["embedded_object"])
                    candidate_id = payload["candidates"][0]["candidate_id"]
                    removal = await client.call_tool(
                        "remove_pdf_watermarks",
                        {
                            "input_pdf": str(input_path),
                            "output_pdf": str(output_path),
                            "candidate_ids": [candidate_id],
                        },
                    )
                    return _tool_payload(removal)

            with patch.dict(os.environ, {_ALLOWED_DIRS_ENV: str(root)}):
                result = asyncio.run(call_tools())

            self.assertGreaterEqual(result["removed_blocks"], 1)
            with pymupdf.open(output_path) as cleaned:
                text = cleaned[0].get_text()
                self.assertIn("MCP form body", text)
                self.assertNotIn("FORM WATERMARK", text)


if __name__ == "__main__":
    unittest.main()
