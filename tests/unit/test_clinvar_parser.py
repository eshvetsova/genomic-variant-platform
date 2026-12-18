import csv
import gzip

import pytest

from app.domain.analysis import CoordinateSource
from app.domain.errors import InvalidInputError
from app.parsers.clinvar import ClinVarReadStats, ClinVarRecord, iter_clinvar_records
from tests.samples import SIMPLIFIED_ANNOTATION_HEADER, annotation_bytes, simplified_annotation_row


def test_clinvar_skips_invalid_rows_and_prefers_vcf_coordinates(tmp_path):
    rows = [simplified_annotation_row() + ["120"] for _ in range(4)]
    rows[0][4] = "."
    rows[1][-1] = "wrong"
    rows[2][-1] = "0"
    rows[3][7] = " ChrX "
    legacy_header = SIMPLIFIED_ANNOTATION_HEADER.replace("PositionVCF", "Start")
    header = f"#{legacy_header}\tPositionVCF\n"
    tsv = header + "\n" + "\t".join([" "] * len(rows[0])) + "\n"
    tsv += "".join("\t".join(row) + "\n" for row in rows)
    source = tmp_path / "clinvar.tsv.gz"
    source.write_bytes(gzip.compress(tsv.encode("utf-8-sig")))

    assert list(iter_clinvar_records(source, compressed=True)) == [
        ClinVarRecord("1", 120, "A", "C", None, "Pathogenic", "GRCh38"),
        ClinVarRecord("X", 120, "A", "C", "GENE1", "Pathogenic", "GRCh38"),
    ]


def test_clinvar_does_not_fall_back_when_position_vcf_column_exists(tmp_path):
    row = simplified_annotation_row()
    row[8] = "."
    data = annotation_bytes(row + ["100"] + ["."] * 19, full=True)
    data = data.replace(b"Column12", b"Start", 1)
    source = tmp_path / "clinvar.tsv"
    source.write_bytes(data)
    stats = ClinVarReadStats()

    assert list(iter_clinvar_records(source, stats=stats)) == []
    assert stats.coordinate_source == CoordinateSource.POSITION_VCF
    assert stats.skipped_non_snv_rows == 0


def test_clinvar_start_excludes_ambiguous_and_equal_alleles(tmp_path):
    rows = []
    for ref, alt in (("A", "C"), ("AT", "C"), ("A", "AT"), ("A", "N"), ("A", "a")):
        row = simplified_annotation_row()
        row[10:12] = [ref, alt]
        rows.append(row)
    source = tmp_path / "clinvar.tsv"
    source.write_bytes(annotation_bytes(*rows).replace(b"PositionVCF", b"Start", 1))
    stats = ClinVarReadStats()

    assert [(row.ref, row.alt) for row in iter_clinvar_records(source, stats=stats)] == [("A", "C")]
    assert stats.coordinate_source == CoordinateSource.START
    assert stats.skipped_non_snv_rows == 4


@pytest.mark.parametrize(
    ("data", "compressed", "message"),
    [
        (b"", False, "file is empty"),
        (b"Chromosome\n", False, "header is missing required columns"),
        (
            annotation_bytes(simplified_annotation_row()) + b"short\n",
            False,
            "Line 3: expected 12 columns, found 1",
        ),
        (b"not gzip", True, "not valid UTF-8 or gzip"),
        (b"\xff", False, "not valid UTF-8 or gzip"),
    ],
)
def test_clinvar_reports_invalid_input(tmp_path, data, compressed, message):
    source = tmp_path / "clinvar.tsv"
    source.write_bytes(data)

    with pytest.raises(InvalidInputError, match=message):
        list(iter_clinvar_records(source, compressed=compressed))


def test_clinvar_reports_unreadable_tsv_as_incompatible(tmp_path):
    row = simplified_annotation_row()
    row[2] = "N" * (csv.field_size_limit() + 1)
    source = tmp_path / "clinvar.tsv"
    source.write_bytes(annotation_bytes(row))

    with pytest.raises(InvalidInputError, match="not valid TSV"):
        list(iter_clinvar_records(source))


def test_clinvar_skips_coordinates_outside_the_database_range(tmp_path):
    rows = []
    for position in (2**63, 10**19, 2**63 - 1):
        row = simplified_annotation_row(str(position))
        row[8] = str(position)
        rows.append(row)
    source = tmp_path / "clinvar.tsv"
    source.write_bytes(annotation_bytes(*rows))

    assert [row.pos for row in iter_clinvar_records(source)] == [2**63 - 1]
