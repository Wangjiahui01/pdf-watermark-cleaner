"""Local stdio MCP server for PDF watermark cleanup."""

from __future__ import annotations

import os
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

import wm_core


mcp = MCPServer("pdf-watermark-cleaner")
_ALLOWED_DIRS_ENV = "PDF_WATERMARK_ALLOWED_DIRS"


def _allowed_roots() -> tuple[Path, ...]:
    raw = os.environ.get(_ALLOWED_DIRS_ENV, "")
    entries = [entry.strip() for entry in raw.split(os.pathsep) if entry.strip()]
    if not entries:
        return (Path.cwd().resolve(),)

    roots = []
    for entry in entries:
        try:
            root = Path(entry).expanduser().resolve(strict=True)
        except OSError as exc:
            raise ToolError("An allowed directory does not exist or cannot be accessed.") from exc
        if not root.is_dir():
            raise ToolError("Every allowed path must be an existing directory.")
        roots.append(root)
    return tuple(roots)


def _ensure_allowed(path: Path) -> Path:
    resolved = path.resolve(strict=False)
    roots = _allowed_roots()
    if not any(resolved == root or root in resolved.parents for root in roots):
        raise ToolError(
            f"Path is outside the configured directories. Set {_ALLOWED_DIRS_ENV}."
        )
    return resolved


def _input_pdf(input_pdf: str) -> Path:
    try:
        path = Path(input_pdf).expanduser().resolve(strict=True)
    except OSError as exc:
        raise ToolError("The input PDF does not exist or cannot be accessed.") from exc
    if not path.is_file() or path.suffix.lower() != ".pdf":
        raise ToolError("input_pdf must be an existing PDF file.")
    return _ensure_allowed(path)


def _output_pdf(output_pdf: str, input_path: Path) -> Path:
    path = _ensure_allowed(Path(output_pdf).expanduser())
    if path.suffix.lower() != ".pdf":
        raise ToolError("output_pdf must end in .pdf.")
    if path == input_path:
        raise ToolError("The output path must be different from the input path.")
    if path.exists():
        raise ToolError("The output file already exists; choose a new filename.")
    if not path.parent.is_dir():
        raise ToolError("The output directory must already exist.")
    return path


def _candidate_kind(candidate: wm_core.Candidate) -> str:
    if candidate.kind:
        return candidate.kind
    if candidate.font == "image":
        return "image"
    if candidate.font == "annotation":
        return "annotation"
    if candidate.font == "ocg":
        return "ocg"
    if candidate.font == "vector":
        return "vector"
    return "text"


def _collect_candidates(path: Path):
    reports = wm_core.analyze_document(path)
    records = []
    candidates_by_id = {}
    notes = []

    for report in reports:
        if report.note:
            notes.append(f"Page {report.page_number}: {report.note}")
        for index, candidate in enumerate(report.candidates, start=1):
            candidate_id = f"p{report.page_number}-c{index}"
            candidates_by_id[candidate_id] = candidate
            records.append(
                {
                    "candidate_id": candidate_id,
                    "page": candidate.page_number,
                    "type": _candidate_kind(candidate),
                    "text": candidate.text,
                    "reasons": candidate.reasons,
                    "color": candidate.color_hex,
                    "opacity": candidate.opacity,
                    "font_size": candidate.size,
                    "rotation": candidate.rotation,
                    "bbox": list(candidate.bbox) if candidate.bbox else None,
                    "matched_blocks": len(candidate.all_blocks()),
                    "embedded_object": bool(candidate.source_xref),
                }
            )
    return reports, records, candidates_by_id, notes


@mcp.tool()
def analyze_pdf_watermarks(input_pdf: str) -> dict:
    """Scan every page and return selectable watermark candidate IDs.

    Covers text (including rotated, tiled, keyword and overlay text), image,
    annotation, optional-content layer, vector-path and embedded Form/Pattern
    watermark objects. Watermarks already rasterized into a scanned page image
    cannot be removed losslessly and are not returned as candidates.

    The input PDF must be inside a directory listed in
    PDF_WATERMARK_ALLOWED_DIRS. If unset, only the server's current working
    directory is accessible.
    """
    path = _input_pdf(input_pdf)
    reports, candidates, _, notes = _collect_candidates(path)
    return {
        "input_name": path.name,
        "page_count": len(reports),
        "candidate_count": len(candidates),
        "candidates": candidates,
        "notes": notes,
        "next_step": (
            "Pass selected candidate_id values to remove_pdf_watermarks."
            if candidates else (
                "No removable watermark candidates were found. Watermarks baked "
                "into scanned page pixels need image restoration and are not "
                "supported by this tool."
            )
        ),
    }


@mcp.tool()
def remove_pdf_watermarks(
    input_pdf: str,
    output_pdf: str,
    candidate_ids: list[str],
) -> dict:
    """Remove selected candidate IDs and save a new PDF without overwriting.

    Call analyze_pdf_watermarks first. Both paths must be inside configured
    allowed directories. The output directory must exist, and output_pdf must
    not already exist.
    """
    if not candidate_ids:
        raise ToolError("Select at least one candidate_id from the analysis result.")
    if len(set(candidate_ids)) != len(candidate_ids):
        raise ToolError("candidate_ids must not contain duplicates.")

    source = _input_pdf(input_pdf)
    destination = _output_pdf(output_pdf, source)
    reports, _, candidates_by_id, _ = _collect_candidates(source)

    unknown = [candidate_id for candidate_id in candidate_ids
               if candidate_id not in candidates_by_id]
    if unknown:
        raise ToolError("Unknown candidate_id values: " + ", ".join(unknown))

    targets = []
    for candidate_id in candidate_ids:
        candidate = candidates_by_id[candidate_id]
        targets.extend(candidate.targets())

    removed, notes = wm_core.remove_watermarks(source, destination, targets)
    return {
        "input_name": source.name,
        "output_path": str(destination),
        "page_count": len(reports),
        "selected_candidates": len(candidate_ids),
        "removed_blocks": removed,
        "notes": notes,
    }


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
