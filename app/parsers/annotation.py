import csv
import gzip
import io
import zlib
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from app.domain.errors import InvalidInputError, PayloadTooLargeError

DEFAULT_MAX_UPLOAD_BYTES = 104_857_600


class AnnotationValidationError(InvalidInputError):
    def __init__(self, message: str, line_number: int = 1) -> None:
        self.line_number = line_number
        super().__init__(f"Line {line_number}: {message}")


@dataclass(frozen=True)
class ParsedAnnotation:
    column_format: str
    entry_count: int


SIMPLIFIED_COLUMNS = 12
MIN_FULL_COLUMNS = 32
REQUIRED_COLUMNS = {
    "AlleleID",
    "Type",
    "Name",
    "Chromosome",
    "Stop",
    "ReferenceAlleleVCF",
    "AlternateAlleleVCF",
    "GeneSymbol",
    "ClinicalSignificance",
}


def _bounded_lines(stream: TextIO, max_bytes: int):
    total = 0
    try:
        for line in stream:
            total += len(line.encode("utf-8"))
            if total > max_bytes:
                raise PayloadTooLargeError(f"decompressed file exceeds {max_bytes} bytes")
            yield line
    except (UnicodeDecodeError, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise AnnotationValidationError("invalid UTF-8 text or gzip stream") from exc
    finally:
        stream.close()


def parse_annotation(
    data: bytes | Path,
    *,
    compressed: bool = False,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> ParsedAnnotation:
    """Validate ClinVar TSV rows.

    Wrong column counts reject the file; rows with empty required values are skipped.
    """
    if isinstance(data, bytes) and len(data) > max_bytes:
        raise PayloadTooLargeError(f"compressed upload exceeds {max_bytes} bytes")
    stack = ExitStack()
    try:
        raw = stack.enter_context(data.open("rb")) if isinstance(data, Path) else io.BytesIO(data)
        binary = stack.enter_context(gzip.GzipFile(fileobj=raw, mode="rb")) if compressed else raw
        text: TextIO = stack.enter_context(
            io.TextIOWrapper(binary, encoding="utf-8-sig", newline="")
        )
    except (UnicodeDecodeError, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        stack.close()
        raise AnnotationValidationError("invalid UTF-8 text or gzip stream") from exc

    rows = csv.reader(_bounded_lines(text, max_bytes), delimiter="\t")
    try:
        header = next(rows)
    except StopIteration as exc:
        raise AnnotationValidationError("file is empty", 1) from exc

    normalized_header = [column.removeprefix("#").strip() for column in header]
    column_count = len(normalized_header)
    if column_count == SIMPLIFIED_COLUMNS:
        column_format = "simplified"
    elif column_count >= MIN_FULL_COLUMNS and normalized_header[0] == "AlleleID":
        column_format = "full"
    else:
        raise AnnotationValidationError(
            "expected 12 simplified columns or at least 32 full ClinVar columns "
            "beginning with AlleleID",
            1,
        )
    if not REQUIRED_COLUMNS.issubset(normalized_header):
        missing = ", ".join(sorted(REQUIRED_COLUMNS - set(normalized_header)))
        raise AnnotationValidationError(f"header is missing required columns: {missing}", 1)
    position_column = "PositionVCF" if "PositionVCF" in normalized_header else "Start"
    if position_column not in normalized_header:
        raise AnnotationValidationError("header requires PositionVCF or Start", 1)

    required_indexes = [
        normalized_header.index(name)
        for name in (REQUIRED_COLUMNS | {position_column}) - {"GeneSymbol", "ClinicalSignificance"}
    ]
    entry_count = 0
    for line_number, row in enumerate(rows, start=2):
        if not row or all(not value.strip() for value in row):
            continue
        if len(row) != column_count:
            raise AnnotationValidationError(
                f"expected {column_count} columns, found {len(row)}", line_number
            )
        if all(row[index].strip() not in {"", "-", "na", "NA"} for index in required_indexes):
            entry_count += 1

    if entry_count == 0:
        raise AnnotationValidationError("file contains no valid annotation entries", 2)
    stack.close()
    return ParsedAnnotation(column_format=column_format, entry_count=entry_count)
