"""Shared openpyxl styling helpers for the SDI workbooks."""
import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

F = "Calibri"
TITLE_FILL = PatternFill("solid", fgColor="92D050")
HEAD_FILL = PatternFill("solid", fgColor="D9E1F2")
SUB_FILL = PatternFill("solid", fgColor="FFF2CC")
INPUT_FONT = Font(name=F, size=10, color="0000FF")
thin = Side(style="thin", color="BFBFBF")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)
WRAP = Alignment(wrap_text=True, vertical="top")


def title(ws, text, sub=None, width=10):
    ws["A1"] = text
    ws["A1"].font = Font(name=F, size=17, bold=True)
    ws["A1"].fill = TITLE_FILL
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=width)
    if sub:
        ws["A2"] = sub
        ws["A2"].font = Font(name=F, size=10, italic=True, color="595959")
        ws["A2"].alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=width)
        ws.row_dimensions[2].height = 45


def table(ws, df, r0, widths=None, fmt=None, header_fill=HEAD_FILL):
    """Write a DataFrame at row r0 (header) and return the last data row."""
    for j, c in enumerate(df.columns, 1):
        cell = ws.cell(r0, j, c)
        cell.font = Font(name=F, size=10, bold=True)
        cell.fill = header_fill
        cell.border = BORDER
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for i, row in enumerate(df.itertuples(index=False), r0 + 1):
        for j, v in enumerate(row, 1):
            if isinstance(v, float) and pd.isna(v):
                v = None
            if hasattr(v, "isoformat") and not isinstance(v, str):
                v = str(v)[:19]
            cell = ws.cell(i, j, v)
            cell.font = Font(name=F, size=10)
            cell.border = BORDER
            cell.alignment = WRAP
            if fmt and df.columns[j - 1] in fmt:
                cell.number_format = fmt[df.columns[j - 1]]
    if widths:
        for j, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = ws.cell(r0 + 1, 1) if r0 <= 8 else None      # a header far down would freeze most of the screen
    return r0 + len(df)


def label(ws, r, text, bold=True, fill=None, size=11, col=1):
    c = ws.cell(r, col, text)
    c.font = Font(name=F, size=size, bold=bold)
    if fill:
        c.fill = fill
    return c


