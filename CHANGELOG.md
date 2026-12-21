# Changelog

## v1.1.1

- Fixes Windows PowerShell Unicode path handling in the rebuild script.
- Makes the build script produce the same ASCII-named ZIP used by GitHub Releases.

## v1.1.0

- Adds a local stdio MCP service with analyze-first, candidate-ID-based cleanup tools.
- Restricts MCP reads and writes to configured directories and refuses to overwrite files.
- Refines image-watermark safeguards and preserves individual annotation selection.

## v1.0.0

- Windows desktop application for local PDF watermark cleanup.
- Detects text, tiled text, FreeText/Stamp annotations, and conservative image-watermark candidates.
- Adds multi-page and multi-file processing, preview comparison, and a command-line mode for automation and local AI tools.
