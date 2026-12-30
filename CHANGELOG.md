# Changelog

## v1.2.0

- Adds drag and drop: drop one or more PDFs, or a folder, directly onto the window; the queue hint and empty preview explain the drop target.
- Adds a save-location dialog after cleaning: single files use a Save As dialog, multiple files choose one output folder, cancelling discards the temporary results, and the source PDF is never overwritten.
- Expands watermark detection beyond light text: dark opaque diagonal text, tiled and dense text, watermark keywords, text overlapping body copy, tiled-pattern fills, embedded Form XObjects, optional-content (OCG) watermark layers, vector path watermarks, transparent/masked overlay images among multiple images, and semi-transparent shape annotations.
- Rewrites the content-stream scanner with graphics-state tracking, recursive Form/Pattern traversal and PDF-level targets, so edits inside shared embedded objects are removed at the source.
- Speeds up text trace matching and overlap detection with bucket lookup and a spatial grid; tightens tiled and low-contrast text rules to avoid flagging repeated body phrases, punctuation overlaps and small light header text.
- Keeps lossless structural removal: watermarks already rasterized into scanned page pixels are reported as unsupported rather than painted over.
- Updates CLI and MCP to use the unified target format; MCP candidate records gain `embedded_object`.
- Adds `tkinterdnd2==0.7.0` for native Windows drag and drop and updates the third-party notices.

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
