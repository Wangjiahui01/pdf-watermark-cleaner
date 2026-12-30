# Changelog

## v1.2.1

- Fixes garbled watermark labels: text is now decoded with each font's real encoding, including UCS-2 CMaps such as `UniGB-UCS2-H` and `Identity-H` fonts with `/ToUnicode` maps, instead of showing raw glyph bytes as Western characters.
- Fixes watermark text pairing when a `BT...ET` block resets `Tm` to the identity matrix before `ET`; rotation, diagonal preview box and label background now match the actual watermark position.
- Reworks text-trace pairing to match by decoded text (including consecutive split spans) plus style checks instead of style/order alone, so a watermark candidate can never inherit the text or bounding box of a different body block when MuPDF splits or reorders text spans.
- Fixes false-positive tiled-text detection that could delete normal body phrases such as repeated "重点专项" in titles/paragraphs and "仪器仪表" in lists. Tiled grouping now requires the same text, size, color, opacity and font, and keeps style cues or genuine two-dimensional repetition.
- Fixes GUI issues: watermark info text is no longer squeezed out by the listbox, both lists have vertical scrollbars, Chinese preview labels size their background by measured text width, long file names are elided with an ellipsis, and the cleaned-watermark count shown after saving matches the candidate count.
- Adds regression tests for matrix resets, UCS-2/ToUnicode decoding, text pairing, tiled body phrases and file-name elision (28 tests total).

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
