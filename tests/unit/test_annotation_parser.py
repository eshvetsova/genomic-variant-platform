import gzip
from types import SimpleNamespace

import pytest

from app.domain.errors import PayloadTooLargeError
from app.parsers import annotation as parser
from app.parsers.annotation import AnnotationValidationError, parse_annotation
from tests.samples import (
    FULL_ANNOTATION_HEADER,
    annotation_bytes,
    full_annotation_row,
    gzip_members,
    simplified_annotation_row,
)


def test_annotation_parser_detects_simplified_and_counts_valid_rows():
    invalid = simplified_annotation_row("2")
    invalid[0] = "-"
    parsed = parse_annotation(annotation_bytes(simplified_annotation_row(), invalid))
    assert parsed.column_format == "simplified"
    assert parsed.entry_count == 1


def test_annotation_parser_closes_input_when_stream_initialization_fails(monkeypatch, tmp_path):
    data = annotation_bytes(simplified_annotation_row())
    path = tmp_path / "sample.tsv"
    path.write_bytes(data)
    handles = []

    def invalid_stream(raw, **kwargs):
        handles.append(raw)
        raise EOFError("stream initialization failed")

    monkeypatch.setattr(parser, "io", SimpleNamespace(TextIOWrapper=invalid_stream))
    with pytest.raises(AnnotationValidationError, match="invalid UTF-8 text or gzip stream"):
        parse_annotation(path)
    assert handles[0].closed


@pytest.mark.parametrize("column_count", [32, 42, 55])
def test_annotation_parser_accepts_full_clinvar_with_at_least_32_columns(column_count):
    extra_count = column_count - len(FULL_ANNOTATION_HEADER)
    header = FULL_ANNOTATION_HEADER + [f"col{i}" for i in range(extra_count)]
    row = full_annotation_row() + ["."] * extra_count
    data = ("\t".join(header) + "\n" + "\t".join(row) + "\n").encode()
    assert parse_annotation(data).column_format == "full"


def test_annotation_parser_accepts_bgzip_multi_member_input():
    data = annotation_bytes(simplified_annotation_row())
    parsed = parse_annotation(gzip_members(data, chunk_size=11), compressed=True)
    assert parsed.entry_count == 1


@pytest.mark.parametrize(
    ("data", "line"),
    [
        (b"", 1),
        (b"a\tb\tc\n", 1),
        (b"AlleleID\t" + b"\t".join([b"x"] * 31) + b"\n", 1),
        (annotation_bytes(simplified_annotation_row()) + b"short\n", 3),
    ],
)
def test_annotation_parser_rejects_bad_rows_with_line_number(data, line):
    with pytest.raises(AnnotationValidationError) as error:
        parse_annotation(data)
    assert error.value.line_number == line


def test_annotation_parser_requires_alleleid_first_for_full_format():
    header = ["Type", "AlleleID"] + [f"c{i}" for i in range(30)]
    with pytest.raises(AnnotationValidationError):
        parse_annotation(("\t".join(header) + "\n").encode())


def test_annotation_parser_rejects_header_missing_required_names():
    header = ["AlleleID"] + [f"c{i}" for i in range(11)]
    with pytest.raises(AnnotationValidationError, match="missing required columns"):
        parse_annotation(("\t".join(header) + "\n").encode())


@pytest.mark.parametrize("column", ["GeneSymbol", "ClinicalSignificance"])
def test_annotation_upload_requires_clinical_columns(column):
    data = annotation_bytes(simplified_annotation_row()).replace(column.encode(), b"Unused", 1)
    with pytest.raises(AnnotationValidationError, match=column):
        parse_annotation(data)


def test_annotation_upload_requires_a_coordinate_column():
    data = annotation_bytes(simplified_annotation_row()).replace(b"PositionVCF", b"Unused", 1)
    with pytest.raises(AnnotationValidationError, match="header requires PositionVCF or Start"):
        parse_annotation(data)


def test_annotation_parser_skips_blank_rows_and_counts_nonempty_rows():
    row = simplified_annotation_row()
    data = annotation_bytes(row) + b"\t\t\n"
    assert parse_annotation(data).entry_count == 1


@pytest.mark.parametrize("missing", ["", "-", "na", "NA"])
def test_annotation_parser_ignores_rows_missing_required_values(missing):
    row = simplified_annotation_row()
    row[0] = missing
    with pytest.raises(AnnotationValidationError, match="no valid"):
        parse_annotation(annotation_bytes(row))


@pytest.mark.parametrize("columns", [1, 2, 11, 13, 31, 32, 42, 55])
def test_annotation_parser_rejects_unsupported_or_incomplete_headers(columns):
    header = ["AlleleID"] + [f"column{i}" for i in range(1, columns)]
    with pytest.raises(AnnotationValidationError):
        parse_annotation(("\t".join(header) + "\n").encode())


def test_annotation_parser_rejects_empty_entries_invalid_encoding_and_gzip():
    for data, compressed in [(b"\xff", False), (b"broken", True), (b"", False)]:
        with pytest.raises(AnnotationValidationError):
            parse_annotation(data, compressed=compressed)


def test_annotation_parser_rejects_compressed_and_decompressed_oversize():
    sample = annotation_bytes(simplified_annotation_row())
    with pytest.raises(PayloadTooLargeError):
        parse_annotation(sample, max_bytes=5)
    compressed = gzip.compress(sample)
    with pytest.raises(PayloadTooLargeError, match="decompressed"):
        parse_annotation(compressed, compressed=True, max_bytes=len(compressed) + 1)
