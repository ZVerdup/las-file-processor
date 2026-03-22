"""
LAS File Processor
Reads a LAS 2.0 file, generates a Markdown report, and exports a CSV.
"""

import csv
import re
import sys
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional


# ── Data structures ──────────────────────────────────────────────────────────

@dataclass
class LASCurve:
    mnemonic: str
    unit: str
    log_id: str
    description: str
    data: list[float] = field(default_factory=list)


@dataclass
class LASFile:
    version: str = "2.0"
    wrap: str = "NO"
    well_info: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)
    curves: list[LASCurve] = field(default_factory=list)
    null_value: float = -9999.0


# ── Parser ───────────────────────────────────────────────────────────────────

def parse_line(line: str) -> Optional[tuple[str, str, str, str]]:
    """Parse a LAS header line: MNEM.UNIT  VALUE : DESCRIPTION

    Per LAS 2.0 spec: unit is the non-whitespace characters immediately
    following the dot (no leading space). If there is a space right after
    the dot, the unit is empty and everything after the whitespace is value.
    """
    line = line.strip()
    if not line or line.startswith("#"):
        return None

    colon_idx = line.rfind(":")
    description = line[colon_idx + 1:].strip() if colon_idx != -1 else ""
    left = line[:colon_idx] if colon_idx != -1 else line

    dot_idx = left.find(".")
    if dot_idx == -1:
        return None
    mnemonic = left[:dot_idx].strip()
    rest = left[dot_idx + 1:]  # everything after the dot

    # Unit = leading non-whitespace (may be empty); value = remainder stripped
    m = re.match(r'^(\S*)\s*(.*)', rest)
    if m:
        unit = m.group(1).strip()
        value = m.group(2).strip()
    else:
        unit, value = "", ""

    return mnemonic, unit, value, description


def parse_las(path: Path) -> LASFile:
    las = LASFile()
    section = None

    with open(path, "r", encoding="utf-8", errors="replace") as f:
        lines = f.readlines()

    data_lines = []

    for line in lines:
        stripped = line.strip()

        # Section headers
        if stripped.startswith("~V"):
            section = "version"
            continue
        elif stripped.startswith("~W"):
            section = "well"
            continue
        elif stripped.startswith("~P"):
            section = "param"
            continue
        elif stripped.startswith("~C"):
            section = "curve"
            continue
        elif stripped.startswith("~A"):
            section = "ascii"
            continue
        elif stripped.startswith("~"):
            section = "other"
            continue

        if section == "ascii":
            if stripped and not stripped.startswith("#"):
                data_lines.append(stripped)
            continue

        if stripped.startswith("#") or not stripped:
            continue

        parsed = parse_line(stripped)
        if not parsed:
            continue
        mnemonic, unit, value, desc = parsed

        if section == "version":
            if mnemonic == "VERS":
                las.version = value
            elif mnemonic == "WRAP":
                las.wrap = value

        elif section == "well":
            if mnemonic == "NULL":
                try:
                    las.null_value = float(value)
                except ValueError:
                    pass
            las.well_info[mnemonic] = {"unit": unit, "value": value, "desc": desc}

        elif section == "param":
            las.params[mnemonic] = {"unit": unit, "value": value, "desc": desc}

        elif section == "curve":
            las.curves.append(LASCurve(
                mnemonic=mnemonic,
                unit=unit,
                log_id=value,
                description=desc,
            ))

    # Parse ASCII data
    num_curves = len(las.curves)
    col_data = [[] for _ in range(num_curves)]

    for raw in data_lines:
        tokens = raw.split()
        if len(tokens) != num_curves:
            continue
        for i, tok in enumerate(tokens):
            try:
                col_data[i].append(float(tok))
            except ValueError:
                col_data[i].append(las.null_value)

    for i, curve in enumerate(las.curves):
        curve.data = col_data[i]

    return las


# ── Statistics ───────────────────────────────────────────────────────────────

def stats(values: list[float], null: float) -> dict:
    valid = [v for v in values if v != null]
    n_null = len(values) - len(valid)
    if not valid:
        return {"count": 0, "null_count": n_null, "min": None, "max": None,
                "mean": None, "std": None}
    mean = sum(valid) / len(valid)
    variance = sum((v - mean) ** 2 for v in valid) / len(valid)
    std = variance ** 0.5
    return {
        "count": len(valid),
        "null_count": n_null,
        "min": min(valid),
        "max": max(valid),
        "mean": mean,
        "std": std,
    }


# ── Markdown report ───────────────────────────────────────────────────────────

def write_markdown(las: LASFile, output_path: Path):
    wi = las.well_info

    def wv(key):
        return wi.get(key, {}).get("value", "").strip() or "—"

    depth_curve = las.curves[0] if las.curves else None
    depth_min = min(depth_curve.data) if depth_curve and depth_curve.data else None
    depth_max = max(depth_curve.data) if depth_curve and depth_curve.data else None
    n_rows = len(depth_curve.data) if depth_curve else 0

    lines = []
    lines.append(f"# LAS File Report\n")
    lines.append(f"**File:** `{output_path.stem.replace('_report', '')}`  \n")
    lines.append(f"**Generated:** {__import__('datetime').date.today()}\n\n")

    lines.append("---\n\n## Well Information\n\n")
    lines.append(f"| Parameter | Value |\n|---|---|\n")
    info_keys = [
        ("WELL", "Well Name"), ("UWI", "UWI"), ("API", "API"),
        ("COMP", "Company"), ("SRVC", "Service Company"),
        ("DATE", "Log Date"), ("LOC", "Location"), ("LOC2", "Location 2"),
        ("CNTY", "County"), ("STAT", "State"), ("CTRY", "Country"),
        ("Depth_Reference", "Depth Reference"),
        ("Kelly_Bushing", "Kelly Bushing Elev"),
        ("Ground_Elevation", "Ground Elevation"),
    ]
    for key, label in info_keys:
        v = wv(key)
        u = wi.get(key, {}).get("unit", "").strip()
        display = f"{v} {u}".strip() if u and v != "—" else v
        lines.append(f"| {label} | {display} |\n")

    lines.append(f"\n---\n\n## Depth Coverage\n\n")
    lines.append(f"| | Value |\n|---|---|\n")
    lines.append(f"| Start depth | {wv('STRT')} ft |\n")
    lines.append(f"| Stop depth | {wv('STOP')} ft |\n")
    lines.append(f"| Step | {wv('STEP')} ft |\n")
    lines.append(f"| Total rows | {n_rows:,} |\n")
    lines.append(f"| Null value | {las.null_value} |\n")

    lines.append(f"\n---\n\n## Curves ({len(las.curves)} channels)\n\n")
    lines.append("| Mnemonic | Unit | Description |\n|---|---|---|\n")
    for c in las.curves:
        lines.append(f"| `{c.mnemonic}` | {c.unit or '—'} | {c.description or '—'} |\n")

    lines.append(f"\n---\n\n## Data Statistics\n\n")
    lines.append("| Curve | Unit | Valid Rows | Nulls | Min | Max | Mean | Std Dev |\n")
    lines.append("|---|---|---|---|---|---|---|---|\n")
    for c in las.curves:
        s = stats(c.data, las.null_value)
        def fmt(v):
            return f"{v:.4f}" if v is not None else "—"
        lines.append(
            f"| `{c.mnemonic}` | {c.unit or '—'} | {s['count']:,} | {s['null_count']:,} "
            f"| {fmt(s['min'])} | {fmt(s['max'])} | {fmt(s['mean'])} | {fmt(s['std'])} |\n"
        )

    lines.append("\n---\n\n## Tool / Parameter Information\n\n")
    if las.params:
        lines.append("| Parameter | Unit | Value | Description |\n|---|---|---|---|\n")
        for k, v in las.params.items():
            lines.append(f"| `{k}` | {v['unit'] or '—'} | {v['value'] or '—'} | {v['desc'] or '—'} |\n")
    else:
        lines.append("_No parameter block found._\n")

    with open(output_path, "w") as f:
        f.writelines(lines)

    print(f"  Report written → {output_path}")


# ── CSV export ────────────────────────────────────────────────────────────────

def write_csv(las: LASFile, output_path: Path):
    headers = [c.mnemonic for c in las.curves]
    n_rows = len(las.curves[0].data) if las.curves else 0

    with open(output_path, "w", newline="") as f:
        writer = csv.writer(f)
        # Header row with units as second row
        writer.writerow(headers)
        writer.writerow([c.unit for c in las.curves])
        # Data rows — replace null values with empty string for clean CSV
        for i in range(n_rows):
            row = []
            for c in las.curves:
                v = c.data[i]
                row.append("" if v == las.null_value else f"{v:.4f}")
            writer.writerow(row)

    print(f"  CSV written    → {output_path}")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    if len(sys.argv) > 1:
        las_path = Path(sys.argv[1])
    else:
        # Auto-detect single LAS file in current directory
        candidates = list(Path(".").glob("*.las")) + list(Path(".").glob("*.LAS"))
        if not candidates:
            print("Error: no .las file found. Pass path as argument.")
            sys.exit(1)
        las_path = candidates[0]

    print(f"\nProcessing: {las_path.name}")

    las = parse_las(las_path)

    stem = las_path.stem
    out_dir = las_path.parent

    report_path = out_dir / f"{stem}_report.md"
    csv_path = out_dir / f"{stem}_data.csv"

    write_markdown(las, report_path)
    write_csv(las, csv_path)

    print(f"\nDone. {len(las.curves)} curves, {len(las.curves[0].data):,} rows.\n")


if __name__ == "__main__":
    main()
