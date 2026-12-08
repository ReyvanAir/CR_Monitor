"""Excel copies of the monitor's daily CSVs: <folder>/<date>.csv -> <folder>/xlsx/<date>.xlsx.

The CSVs are comma-separated with '.' decimals. Excel on a PC set to a region like
en-ID (';' lists, ',' decimals) puts each whole row in column A. An .xlsx stores real
columns and numbers, so it opens correctly whatever the region setting.

    python ClassroomCSV/csv_to_xlsx.py ClassroomCSV/simulated        # every YYYY-MM-DD.csv in a folder
    python ClassroomCSV/csv_to_xlsx.py ClassroomCSV/2026-12-01.csv   # or single files

Needs openpyxl (pip install openpyxl). The CSVs are never changed.
"""
import csv, sys
from datetime import datetime
from pathlib import Path
from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Font

INTS = {"sound_clipped", "rssi", "seq"}
FLOATS = {"temp_c", "hum_pct", "lux", "sound_avg_db", "sound_peak_db"}
WIDTH = {"time_utc": 25, "time_local": 20, "rejected": 40}


def read_rows(src):
    with open(src, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(line.replace("\x00", "") for line in f))   # some copies end in NUL padding
    return rows[0], [r for r in rows[1:] if len(r) == len(rows[0]) and r[1].strip()]


def value(col, v):
    if v == "":
        return None
    if col == "time_local":
        return datetime.strptime(v, "%Y-%m-%d %H:%M:%S")
    return int(v) if col in INTS else float(v) if col in FLOATS else v


def out_path(src):
    return src.parent / "xlsx" / (src.stem + ".xlsx")   # own folder, apart from the CSVs


def convert(src):
    header, rows = read_rows(src)
    dst = out_path(src)
    dst.parent.mkdir(exist_ok=True)
    wb = Workbook(write_only=True)
    ws = wb.create_sheet(src.stem)
    ws.freeze_panes = "A2"
    for i, h in enumerate(header):
        ws.column_dimensions[chr(65 + i)].width = WIDTH.get(h, 13)
    bold = Font(bold=True)
    head = []
    for h in header:
        c = WriteOnlyCell(ws, value=h)
        c.font = bold
        head.append(c)
    ws.append(head)
    ti = header.index("time_local")
    for r in rows:
        out = [value(h, v) for h, v in zip(header, r)]
        t = WriteOnlyCell(ws, value=out[ti])
        t.number_format = "yyyy-mm-dd hh:mm:ss"
        out[ti] = t
        ws.append(out)
    wb.save(dst)
    return dst, header, rows


def check(dst, header, rows):
    ws = load_workbook(dst, read_only=True).active
    got = [list(r) + [None] * (len(header) - len(r)) for r in ws.iter_rows(values_only=True)]  # reader drops trailing blanks
    assert got[0] == header and len(got) == len(rows) + 1, dst
    for i in (0, -1):
        want = [value(h, v) for h, v in zip(header, rows[i])]
        assert got[i + 1 if i == 0 else -1] == want, (got[i], want)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for arg in map(Path, sys.argv[1:]):
        for src in sorted(arg.glob("????-??-??.csv")) if arg.is_dir() else [arg]:
            try:
                dst, header, rows = convert(src)
            except PermissionError:
                print(f"{src.name}: skipped, {out_path(src)} is open in Excel")
                continue
            check(dst, header, rows)
            print(f"{dst}: {len(rows)} rows")
