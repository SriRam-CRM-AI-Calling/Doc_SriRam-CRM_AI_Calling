import csv
import io
from dataclasses import dataclass

from openpyxl import load_workbook

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
MAX_UPLOAD_ROWS = 500


@dataclass(frozen=True)
class ParsedRow:
    row_number: int
    data: dict[str, str]


def parse_tabular_upload(filename: str, raw: bytes) -> list[ParsedRow]:
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("File exceeds 2 MB limit")
    lower = (filename or "").lower()
    if lower.endswith(".xlsx"):
        return _parse_xlsx(raw)
    if lower.endswith(".csv"):
        return _parse_csv(raw)
    raise ValueError("Only .csv and .xlsx files are supported")


def _normalize_headers(headers: list[str]) -> list[str]:
    return [str(h or "").strip().lower().replace(" ", "_") for h in headers]


def _parse_csv(raw: bytes) -> list[ParsedRow]:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("CSV must be UTF-8 encoded") from exc
    reader = csv.reader(io.StringIO(text))
    header_row = next(reader, None)
    if header_row is None:
        return []
    headers = _normalize_headers(header_row)
    data_rows: list[list[str]] = []
    for row in reader:
        if len(data_rows) >= MAX_UPLOAD_ROWS:
            raise ValueError(f"Upload exceeds {MAX_UPLOAD_ROWS} row limit")
        data_rows.append(row)
    return _collect_rows(headers, data_rows)


def _parse_xlsx(raw: bytes) -> list[ParsedRow]:
    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        ws = wb.active
        if ws is None:
            return []
        row_iter = ws.iter_rows(values_only=True)
        header_row = next(row_iter, None)
        if header_row is None:
            return []
        headers = _normalize_headers(["" if v is None else str(v) for v in header_row])
        str_rows: list[list[str]] = []
        for row in row_iter:
            if len(str_rows) >= MAX_UPLOAD_ROWS:
                raise ValueError(f"Upload exceeds {MAX_UPLOAD_ROWS} row limit")
            str_rows.append(["" if v is None else str(v) for v in row])
    finally:
        wb.close()
    return _collect_rows(headers, str_rows)


def _collect_rows(headers: list[str], data_rows: list[list[str]]) -> list[ParsedRow]:
    if len(data_rows) > MAX_UPLOAD_ROWS:
        raise ValueError(f"Upload exceeds {MAX_UPLOAD_ROWS} row limit")
    parsed: list[ParsedRow] = []
    for idx, values in enumerate(data_rows, start=2):
        if not any(str(v).strip() for v in values):
            continue
        mapped = {
            headers[col]: str(values[col]).strip() if col < len(values) else ""
            for col in range(len(headers))
            if headers[col]
        }
        parsed.append(ParsedRow(row_number=idx, data=mapped))
    return parsed


def parse_tabular_with_headers(filename: str, raw: bytes) -> tuple[list[str], list[ParsedRow]]:
    rows = parse_tabular_upload(filename, raw)
    headers = list(rows[0].data.keys()) if rows else []
    return headers, rows
