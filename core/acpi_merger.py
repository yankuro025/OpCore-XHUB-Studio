"""
acpi_merger.py - ASL-aware SSDT/DSDT merger that combines multiple SSDT/DSDT
tables (from OpCore-Simplify, XHUB-Mapper, or user-provided .dsl/.aml files)
into ONE single unified SSDT (.dsl + compiled .aml).

Key guarantees:
- Only ONE output .aml in EFI/OC/ACPI (no mixed/scattered SSDT files).
- Deduplicates External(...) declarations across all merged tables.
- Omits External(...) declarations for objects that are defined inside the
  merged table itself (prevents iasl "Object already exists" errors).
- Deduplicates identical top-level helper Methods/Names (e.g., OSDW, XOSI).
- Compiles the single merged .dsl with iasl and verifies output.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple


_DEFBLOCK_RE = re.compile(
    r'DefinitionBlock\s*\((?:[^()]*|\([^()]*\))*\)\s*\{',
    re.S,
)
_EXTERNAL_LINE_RE = re.compile(
    r'^\s*External\s*\(\s*([^,()\s]+)\s*(?:,\s*([^,()\s]+))?(?:\s*,\s*([^)]+))?\)\s*(?://.*)?$',
    re.M,
)
_TOP_DECL_RE = re.compile(
    r'^(Device|Scope|Method|Name|Processor|ThermalZone|PowerResource|OperationRegion)\s*\(\s*([^,()\s]+)'
)


@dataclass
class MergeResult:
    dsl_path: Path
    aml_path: Optional[Path]
    merged_sources: List[str] = field(default_factory=list)
    external_count: int = 0
    deduped_symbols: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    compiler_output: str = ""
    success: bool = False


def _norm_acpi_symbol(raw: str) -> str:
    """Normalize an ACPI path for deduplication (e.g. \\_SB_.PCI0 -> _SB.PCI0)."""
    s = raw.strip().lstrip("\\")
    segs = []
    for part in s.split("."):
        p = part.strip()
        if not p:
            continue
        # Strip trailing padding underscores for comparison, keep leading underscore (e.g. _SB)
        if p.startswith("_"):
            p = "_" + p[1:].rstrip("_")
        else:
            p = p.rstrip("_")
        segs.append(p.upper())
    return ".".join(segs)


def _strip_comments_for_brace_scan(src: str) -> str:
    """Replace string literals and comments with same-length spaces for exact brace matching."""
    out = list(src)
    n = len(src)
    i = 0
    while i < n:
        ch = src[i]
        if ch == '"':
            out[i] = ' '
            i += 1
            while i < n:
                if src[i] == '\\' and i + 1 < n:
                    out[i] = ' '
                    out[i + 1] = ' '
                    i += 2
                    continue
                out[i] = ' '
                if src[i] == '"':
                    i += 1
                    break
                i += 1
        elif ch == '/' and i + 1 < n and src[i + 1] == '/':
            while i < n and src[i] != '\n':
                out[i] = ' '
                i += 1
        elif ch == '/' and i + 1 < n and src[i + 1] == '*':
            out[i] = ' '
            out[i + 1] = ' '
            i += 2
            while i < n:
                if src[i] == '*' and i + 1 < n and src[i + 1] == '/':
                    out[i] = ' '
                    out[i + 1] = ' '
                    i += 2
                    break
                if src[i] != '\n':
                    out[i] = ' '
                i += 1
        else:
            i += 1
    return "".join(out)


def extract_definition_body(dsl_text: str) -> str:
    """Extract the inner body of DefinitionBlock (...) { <body> }."""
    clean = _strip_comments_for_brace_scan(dsl_text)
    m = _DEFBLOCK_RE.search(clean)
    if not m:
        return dsl_text.strip()

    open_brace = m.end() - 1
    depth = 0
    close_brace = -1
    for i in range(open_brace, len(clean)):
        if clean[i] == "{":
            depth += 1
        elif clean[i] == "}":
            depth -= 1
            if depth == 0:
                close_brace = i
                break

    if close_brace == -1:
        return dsl_text[open_brace + 1:].strip()
    return dsl_text[open_brace + 1:close_brace]


def _split_top_level_blocks(body: str) -> List[Tuple[str, str]]:
    """
    Split a DefinitionBlock inner body into top-level statements/blocks.
    Returns list of (header_or_line, full_text).
    """
    clean = _strip_comments_for_brace_scan(body)
    items: List[Tuple[str, str]] = []
    n = len(body)
    i = 0
    depth = 0
    stmt_start = 0

    while i < n:
        ch = clean[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                chunk = body[stmt_start:i + 1].strip()
                if chunk:
                    first_code_line = _first_code_line(chunk)
                    items.append((first_code_line, chunk))
                stmt_start = i + 1
        elif ch == "\n" and depth == 0:
            # Check if we have a complete single-line statement (no trailing open block)
            segment = body[stmt_start:i].strip()
            clean_seg = clean[stmt_start:i].strip()
            if clean_seg and _is_complete_single_stmt(clean_seg):
                items.append((_first_code_line(segment), segment))
                stmt_start = i + 1
        i += 1

    tail = body[stmt_start:].strip()
    if tail:
        items.append((_first_code_line(tail), tail))
    return items


def _first_code_line(chunk: str) -> str:
    for line in chunk.splitlines():
        s = line.strip()
        if s and not s.startswith("//") and not s.startswith("/*") and not s.startswith("*"):
            return s
    return ""


def _is_complete_single_stmt(clean_seg: str) -> bool:
    """True if clean_seg is a standalone top-level statement like External(...) or Name(X, 1)."""
    if not clean_seg:
        return False
    # If it starts with a block-owning keyword, wait for '{' ... '}'
    if re.match(r'^(Device|Scope|Method|If|Else|ElseIf|While|Processor|ThermalZone|PowerResource|Switch|Case|Default)\b', clean_seg):
        return False
    # Balanced parens?
    if clean_seg.count("(") != clean_seg.count(")"):
        return False
    if "(" in clean_seg and clean_seg.endswith(")"):
        return True
    return False


def _collect_defined_symbols(body: str) -> Set[str]:
    """Find top-level Device/Method/Name/Processor paths defined inside a table body."""
    defined: Set[str] = set()
    clean = _strip_comments_for_brace_scan(body)
    for m in re.finditer(r'\b(Device|Method|Name|Processor)\s*\(\s*([^,()\s]+)', clean):
        sym = _norm_acpi_symbol(m.group(2))
        if sym:
            defined.add(sym)
    return defined


def merge_dsl_sources(
    sources: Sequence[Tuple[str, str]],
    oem_id: str = "OCXH",
    table_id: str = "UNIFIED",
    oem_rev: str = "0x00000000",
) -> Tuple[str, int, List[str], List[str]]:
    """
    Merge multiple (label, dsl_text) tuples into one single unified ASL DefinitionBlock.
    Returns (merged_dsl_text, external_count, deduped_symbols, warnings).
    """
    externals: Dict[str, Tuple[str, str]] = {}  # norm_sym -> (raw_line, obj_type)
    defined_global: Set[str] = set()
    seen_top_defs: Dict[str, str] = {}  # (kind:norm_sym) -> first source label
    deduped_symbols: List[str] = []
    warnings: List[str] = []
    sections: List[Tuple[str, List[str]]] = []

    # Pass 1: Extract bodies, deduplicate identical sources, & discover all defined symbols
    extracted: List[Tuple[str, str]] = []
    seen_source_fingerprints: Set[str] = set()
    seen_source_labels: Set[str] = set()
    for label, dsl_text in sources:
        if not dsl_text or not dsl_text.strip():
            continue
        body = extract_definition_body(dsl_text)
        norm_fp = re.sub(r"\s+", " ", body).strip()
        lbl_key = label.strip().lower()
        if norm_fp in seen_source_fingerprints or lbl_key in seen_source_labels:
            deduped_symbols.append(f"Duplicate SSDT source skipped: {label}")
            continue
        seen_source_fingerprints.add(norm_fp)
        seen_source_labels.add(lbl_key)
        extracted.append((label, body))
        defined_global |= _collect_defined_symbols(body)

    # Pass 2: Extract Externals and collect top-level blocks with deduplication
    type_priority = {
        "UnknownObj": 0,
        "IntObj": 1,
        "StrObj": 1,
        "BuffObj": 1,
        "PkgObj": 1,
        "FieldUnitObj": 1,
        "DeviceObj": 3,
        "MethodObj": 4,
        "ProcessorObj": 3,
        "ThermalZoneObj": 2,
        "PowerResObj": 2,
    }

    for label, body in extracted:
        blocks = _split_top_level_blocks(body)
        kept_blocks: List[str] = []

        for header, chunk in blocks:
            # Handle External(...) lines
            ext_m = _EXTERNAL_LINE_RE.match(header)
            if ext_m and "{" not in chunk:
                ext_path = ext_m.group(1)
                ext_type = (ext_m.group(2) or "UnknownObj").strip()
                norm_sym = _norm_acpi_symbol(ext_path)
                if norm_sym in defined_global:
                    # Defined locally in this unified SSDT; skip External to avoid iasl conflict
                    continue
                clean_line = header.strip()
                if norm_sym not in externals:
                    externals[norm_sym] = (clean_line, ext_type)
                else:
                    prev_line, prev_type = externals[norm_sym]
                    if type_priority.get(ext_type, 2) > type_priority.get(prev_type, 0):
                        externals[norm_sym] = (clean_line, ext_type)
                continue

            # Deduplicate identical top-level Method/Name definitions (e.g. OSDW, XOSI, _OSI helpers)
            decl_m = _TOP_DECL_RE.match(header)
            if decl_m:
                kind, sym_raw = decl_m.group(1), decl_m.group(2)
                if kind in ("Method", "Name", "OperationRegion"):
                    key = f"{kind}:{_norm_acpi_symbol(sym_raw)}"
                    if key in seen_top_defs:
                        deduped_symbols.append(f"{kind}({sym_raw}) skipped in {label} (already in {seen_top_defs[key]})")
                        continue
                    seen_top_defs[key] = label

            kept_blocks.append(chunk)

        if kept_blocks:
            sections.append((label, kept_blocks))

    # Build final unified ASL document
    safe_oem = re.sub(r"[^A-Za-z0-9]", "", oem_id)[:6] or "OCXH"
    safe_tbl = re.sub(r"[^A-Za-z0-9]", "", table_id)[:8] or "UNIFIED"

    lines: List[str] = [
        "/*",
        " * Unified SSDT generated by OpCore XHUB Studio",
        f" * Merged {len(sections)} ACPI source(s) into ONE single SSDT:",
    ]
    for label, _ in sections:
        lines.append(f" *   - {label}")
    lines.extend([
        " */",
        f'DefinitionBlock ("", "SSDT", 2, "{safe_oem}", "{safe_tbl}", {oem_rev})',
        "{",
    ])

    if externals:
        lines.append("    // ---- Unified External Declarations ----")
        for _, (ext_line, _) in sorted(externals.items(), key=lambda kv: kv[0]):
            lines.append(f"    {ext_line}")
        lines.append("")

    for label, blocks in sections:
        lines.append(f"    // ======================================================================")
        lines.append(f"    // Source: {label}")
        lines.append(f"    // ======================================================================")
        for blk in blocks:
            # Normalize indentation to 4 spaces inside DefinitionBlock
            raw_lines = blk.splitlines()
            non_empty = [ln for ln in raw_lines if ln.strip()]
            min_indent = min((len(ln) - len(ln.lstrip(" ")) for ln in non_empty), default=0)
            for ln in raw_lines:
                if not ln.strip():
                    lines.append("")
                else:
                    stripped = ln[min_indent:] if len(ln) >= min_indent else ln.lstrip()
                    lines.append("    " + stripped)
            lines.append("")

    lines.append("}")
    lines.append("")

    return "\n".join(lines), len(externals), deduped_symbols, warnings


def decompile_aml_to_dsl(aml_path: Path, iasl_path: str) -> Optional[str]:
    """Decompile a single .aml file into ASL source text using iasl."""
    with tempfile.TemporaryDirectory(prefix="ocxh_dec_") as tmp:
        tmp_dir = Path(tmp)
        copied = tmp_dir / aml_path.name
        shutil.copy2(aml_path, copied)
        subprocess.run([iasl_path, "-dl", copied.name], cwd=str(tmp_dir), capture_output=True)
        dsl_file = copied.with_suffix(".dsl")
        if dsl_file.is_file() and dsl_file.stat().st_size > 0:
            return dsl_file.read_text(encoding="utf-8", errors="replace")
    return None


def merge_and_compile_ssdts(
    sources: Sequence[Tuple[str, str]],
    output_dir: Path,
    iasl_path: Optional[str] = None,
    output_name: str = "SSDT-UNIFIED",
    oem_id: str = "OCXH",
    table_id: str = "UNIFIED",
    clean_other_amls: bool = False,
    archive_sources_dir: Optional[Path] = None,
) -> MergeResult:
    """
    Merge multiple (label, dsl_text) sources into ONE single .dsl and compile to ONE .aml.
    If clean_other_amls=True, removes any other .aml files in output_dir so ONLY the
    unified .aml exists in EFI/OC/ACPI.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = output_name[:-4] if output_name.lower().endswith((".dsl", ".aml")) else output_name
    dsl_path = output_dir / f"{stem}.dsl"
    aml_path = output_dir / f"{stem}.aml"

    merged_dsl, ext_count, deduped, warnings = merge_dsl_sources(
        sources, oem_id=oem_id, table_id=table_id
    )

    if archive_sources_dir is not None:
        archive_sources_dir.mkdir(parents=True, exist_ok=True)
        for label, content in sources:
            safe_name = re.sub(r"[^A-Za-z0-9_.-]", "_", Path(label).stem) + ".dsl"
            (archive_sources_dir / safe_name).write_text(content, encoding="utf-8")

    dsl_path.write_text(merged_dsl, encoding="utf-8")

    res = MergeResult(
        dsl_path=dsl_path,
        aml_path=None,
        merged_sources=[label for label, content in sources if content and content.strip()],
        external_count=ext_count,
        deduped_symbols=deduped,
        warnings=warnings,
        success=False,
    )

    if not iasl_path:
        res.warnings.append("iasl not provided; generated merged .dsl without compiling .aml.")
        res.success = True
        return res

    proc = subprocess.run(
        [iasl_path, dsl_path.name],
        cwd=str(output_dir),
        capture_output=True,
        text=True,
        errors="replace",
    )
    res.compiler_output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode == 0 and aml_path.is_file() and aml_path.stat().st_size > 0:
        res.aml_path = aml_path
        res.success = True
        if clean_other_amls:
            for f in output_dir.iterdir():
                if f.is_file() and f.suffix.lower() == ".aml" and f.name.lower() != aml_path.name.lower():
                    try:
                        f.unlink()
                    except OSError:
                        pass
    else:
        res.warnings.append(f"iasl compilation failed (exit {proc.returncode}).")

    return res


def merge_files_in_directory(
    input_paths: Sequence[Path],
    output_dir: Path,
    iasl_path: Optional[str] = None,
    output_name: str = "SSDT-UNIFIED",
    oem_id: str = "OCXH",
    table_id: str = "UNIFIED",
) -> MergeResult:
    """
    Standalone helper: take any list of .dsl / .aml files or folders, decompile any .aml
    if needed, and merge them into ONE single unified SSDT (.dsl + .aml).
    """
    files: List[Path] = []
    for p in input_paths:
        if p.is_dir():
            for child in sorted(p.iterdir()):
                if child.is_file() and child.suffix.lower() in (".dsl", ".aml"):
                    files.append(child)
        elif p.is_file() and p.suffix.lower() in (".dsl", ".aml"):
            files.append(p)

    # Prefer .dsl over .aml if both exist with same stem
    by_stem: Dict[str, Path] = {}
    for f in files:
        key = f.stem.lower()
        if key not in by_stem or f.suffix.lower() == ".dsl":
            by_stem[key] = f

    sources: List[Tuple[str, str]] = []
    for f in sorted(by_stem.values(), key=lambda x: x.name.lower()):
        if f.suffix.lower() == ".dsl":
            sources.append((f.name, f.read_text(encoding="utf-8", errors="replace")))
        elif f.suffix.lower() == ".aml" and iasl_path:
            dec = decompile_aml_to_dsl(f, iasl_path)
            if dec:
                sources.append((f.name, dec))

    return merge_and_compile_ssdts(
        sources=sources,
        output_dir=output_dir,
        iasl_path=iasl_path,
        output_name=output_name,
        oem_id=oem_id,
        table_id=table_id,
    )
