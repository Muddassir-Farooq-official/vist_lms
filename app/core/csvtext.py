"""Reading an uploaded CSV the way offices actually save it.

Excel's plain "CSV (Comma delimited)" on Windows saves in Windows-1252, not UTF-8; refusing those files ("save as CSV
UTF-8") was the most common upload failure. UTF-8 (with or without Excel's BOM) is read first; otherwise Windows-1252.
An Excel workbook (.xlsx) uploaded by mistake gets a plain instruction instead of a decoding error.
"""
from __future__ import annotations

from app.core.exceptions import ValidationAppError

XLSX_HINT = "This is an Excel workbook (.xlsx), not a CSV. In Excel choose File → Save As → CSV UTF-8 (Comma delimited), then upload that file."


def decode_csv(raw: bytes) -> str:
    if raw[:2] == b"PK" or raw[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1":       # .xlsx (zip) or old .xls
        raise ValidationAppError(XLSX_HINT)
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")
