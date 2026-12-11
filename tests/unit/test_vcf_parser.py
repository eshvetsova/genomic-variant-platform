import gzip
from types import SimpleNamespace

import pytest

from app.domain.errors import InvalidInputError, PayloadTooLargeError
from app.parsers import vcf as parser
from app.parsers.vcf import VCFValidationError, parse_vcf, read_vcf_assembly
from tests.samples import VCF_HEADER, gzip_members, vcf_bytes, vcf_record

BASE_RECORD = vcf_record(
    pos=100,
    alt="G",
    qual="50",
    info="AF=0.25;DP=10",
)


def change_base_record(old: bytes, new: bytes) -> bytes:
    assert old in BASE_RECORD
    return vcf_bytes(BASE_RECORD.replace(old, new, 1))


def test_read_vcf_assembly_normalizes_a_compressed_header(tmp_path):
    path = tmp_path / "sample.vcf.gz"
    path.write_bytes(gzip.compress(vcf_bytes(BASE_RECORD, assembly="hg38")))
    assert read_vcf_assembly(path, compressed=True) == "GRCh38"


def test_read_vcf_assembly_rejects_conflicting_header_declarations(tmp_path):
    path = tmp_path / "sample.vcf"
    path.write_bytes(
        vcf_bytes(BASE_RECORD, assembly="GRCh38").replace(
            b"#CHROM", b"##assembly=GRCh37\n#CHROM", 1
        )
    )
    with pytest.raises(InvalidInputError, match="conflicts"):
        read_vcf_assembly(path, compressed=False)


def test_read_vcf_assembly_enforces_decompressed_header_size(tmp_path):
    path = tmp_path / "sample.vcf.gz"
    header = VCF_HEADER.replace(b"#CHROM", b"##comment=" + b"x" * 1024 + b"\n#CHROM")
    path.write_bytes(gzip.compress(header))
    with pytest.raises(PayloadTooLargeError, match="decompressed file exceeds"):
        read_vcf_assembly(path, compressed=True, max_bytes=200)


@pytest.mark.parametrize(("data", "compressed"), [(b"not gzip", True), (b"\xff", False)])
def test_read_vcf_assembly_reports_invalid_stream(tmp_path, data, compressed):
    path = tmp_path / "broken.vcf"
    path.write_bytes(data)

    with pytest.raises(VCFValidationError, match="invalid UTF-8 VCF data or gzip stream"):
        read_vcf_assembly(path, compressed=compressed)


def test_read_vcf_assembly_returns_none_when_metadata_has_no_recognized_assembly(tmp_path):
    path = tmp_path / "header.vcf"
    path.write_bytes(b"##fileformat=VCFv4.2\n##reference=file:///reference.fa\n")

    assert read_vcf_assembly(path, compressed=False) is None


def test_vcf_parser_closes_input_when_stream_initialization_fails(monkeypatch, tmp_path):
    path = tmp_path / "sample.vcf"
    path.write_bytes(VCF_HEADER)
    handles = []

    def invalid_stream(raw, **kwargs):
        handles.append(raw)
        raise EOFError("stream initialization failed")

    monkeypatch.setattr(parser, "io", SimpleNamespace(TextIOWrapper=invalid_stream))
    with pytest.raises(VCFValidationError, match="invalid UTF-8 VCF data or gzip stream"):
        parse_vcf(path, compressed=False)
    assert handles[0].closed


@pytest.mark.parametrize(
    "contents", [b"", b"##fileformat=VCFv4.2\n", b"##fileformat=VCFv4.2\n" + BASE_RECORD]
)
def test_vcf_parser_requires_column_header(contents):
    with pytest.raises(VCFValidationError, match=r"missing (?:the )?#CHROM column header"):
        parse_vcf(contents, compressed=False)


def test_vcf_parser_rejects_reference_only_alt_mixed_with_alternate_allele():
    with pytest.raises(VCFValidationError, match="must be the only alternate allele"):
        parse_vcf(vcf_bytes(vcf_record(alt=".,C")), compressed=False)


@pytest.mark.parametrize("events", [[], [("variant", 1)], [("header", None)]])
def test_vcf_stream_rejects_invalid_initial_parser_event(monkeypatch, events):
    monkeypatch.setattr(parser, "_iter_vcf_events", lambda *args, **kwargs: iter(events))
    with pytest.raises(VCFValidationError, match="missing the #CHROM column header"):
        parser.parse_vcf_stream(VCF_HEADER, compressed=False)


def test_vcf_stream_exposes_only_variant_events(monkeypatch):
    monkeypatch.setattr(
        parser,
        "_iter_vcf_events",
        lambda *args, **kwargs: iter([("header", 0), ("header", 1)]),
    )
    sample_count, variants = parser.parse_vcf_stream(VCF_HEADER, compressed=False)
    assert sample_count == 0
    assert list(variants) == []


def test_parser_expands_records_and_normalizes_variant_fields():
    parsed = parse_vcf(
        vcf_bytes(
            vcf_record(100, alt="G", qual="50", info="AF=0.25;DP=10"),
            vcf_record(101, alt="T", info="AF=0.1;DP=20"),
            vcf_record(102, chrom="chr2", ref="C", alt="A", info="AF=0.2;DB"),
        ),
        compressed=False,
    )

    assert parsed.sample_count == 0
    assert len(parsed.variants) == 3
    assert [variant.alt for variant in parsed.variants] == ["G", "T", "A"]
    assert [variant.af for variant in parsed.variants] == [0.25, 0.1, 0.2]
    assert parsed.variants[0].qual == 50
    assert parsed.variants[0].info == {"AF": 0.25, "DP": 10}
    assert parsed.variants[-1].info == {"AF": 0.2, "DB": True}


def test_missing_af_is_stored_as_none():
    parsed = parse_vcf(vcf_bytes(vcf_record(info="DP=10")), compressed=False)

    assert parsed.variants[0].af is None


def test_filter_dot_is_normalized_to_none():
    parsed = parse_vcf(vcf_bytes(vcf_record(filter=".")), compressed=False)

    assert parsed.variants[0].filter is None


def test_vcf_requires_fileformat_line_before_column_header():
    data = VCF_HEADER.replace(b"##fileformat=VCFv4.2\n", b"")

    with pytest.raises(VCFValidationError, match="missing ##fileformat line"):
        parse_vcf(data, compressed=False)


def test_multiallelic_record_creates_one_variant_per_alt_with_matching_af():
    parsed = parse_vcf(
        vcf_bytes(vcf_record(alt="G,T", info="AF=0.25,0.1;DP=10")),
        compressed=False,
    )

    assert [variant.alt for variant in parsed.variants] == ["G", "T"]
    assert [variant.af for variant in parsed.variants] == [0.25, 0.1]


def test_plain_and_gzip_inputs_produce_identical_records():
    data = vcf_bytes(vcf_record(100), vcf_record(200, alt="G"))

    assert parse_vcf(gzip.compress(data), compressed=True) == parse_vcf(
        data,
        compressed=False,
    )


def test_bgzip_style_multi_member_input_parses_all_records():
    data = vcf_bytes(vcf_record(100), vcf_record(200, alt="G"))
    parsed = parse_vcf(gzip_members(data, chunk_size=13), compressed=True)

    assert len(parsed.variants) == 2
    assert [variant.pos for variant in parsed.variants] == [100, 200]


def test_header_with_sample_columns_sets_sample_count():
    header = VCF_HEADER.replace(
        b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n",
        b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\tS2\n",
    )
    record = b"chr1\t100\t.\tA\tG\t.\tPASS\t.\tGT\t0/1\t1/1\n"
    parsed = parse_vcf(header + record, compressed=False)

    assert parsed.sample_count == 2
    assert len(parsed.variants) == 1


def test_invalid_gzip_stream_reports_line_one():
    with pytest.raises(VCFValidationError) as error:
        parse_vcf(b"not a gzip stream", compressed=True)

    assert error.value.line_number == 1


@pytest.mark.parametrize(
    ("data", "compressed"),
    [
        (vcf_bytes(vcf_record()), False),
        (gzip.compress(vcf_bytes(vcf_record())), True),
    ],
)
def test_compressed_and_plain_inputs_obey_upload_size_limit(data, compressed):
    with pytest.raises(PayloadTooLargeError):
        parse_vcf(data, compressed=compressed, max_bytes=1)


def test_gzip_input_obeys_decompressed_size_limit():
    data = vcf_bytes(vcf_record()) + b"#" * 500
    compressed = gzip.compress(data)

    with pytest.raises(PayloadTooLargeError, match="decompressed"):
        parse_vcf(compressed, compressed=True, max_bytes=len(compressed) + 1)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (b"AF=0.25;DP=10", b"DB;DP=10", {"DB": True, "DP": 10}),
        (b"AF=0.25;DP=10", b"AF=.;DP=10", {"AF": None, "DP": 10}),
        (
            b"AF=0.25;DP=10",
            b"AF=0.25;DP=10;FLAG=a,b",
            {"AF": 0.25, "DP": 10, "FLAG": ["a", "b"]},
        ),
        (
            b"AF=0.25;DP=10",
            b"AF=0.25;DP=10;FLOAT=2.5",
            {"AF": 0.25, "DP": 10, "FLOAT": 2.5},
        ),
        (
            b"AF=0.25;DP=10",
            b"AF=0.25;DP=10;TEXT=word",
            {"AF": 0.25, "DP": 10, "TEXT": "word"},
        ),
        (
            b"AF=0.25;DP=10",
            b"AF=0.25;DP=10;ODD=NaN",
            {"AF": 0.25, "DP": 10, "ODD": "NaN"},
        ),
    ],
)
def test_info_values_are_normalized(old, new, expected):
    parsed = parse_vcf(change_base_record(old, new), compressed=False)

    assert parsed.variants[0].info == expected


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"chr1\t100", b"chr1\t0"),
        (b"chr1\t100", b"\t100"),
        (b"A\tG\t50", b"\tG\t50"),
        (b"A\tG\t50", b"A\t\t50"),
        (b"A\tG\t50", b"A\tG\tbad"),
        (b"A\tG\t50", b"A\tG\tinf"),
        (b"AF=0.25;DP=10", b"AF=1.5;DP=10"),
        (b"AF=0.25;DP=10", b"AF=bad;DP=10"),
        (b"AF=0.25;DP=10", b"AF=nan;DP=10"),
        (b"AF=0.25;DP=10", b"AF=0.25;DP=10;DP=11"),
        (b"AF=0.25;DP=10", b"AF=0.25;DP=10;"),
        (b"AF=0.25;DP=10", b"AF=0.25;DP=10\textra"),
    ],
)
def test_malformed_record_is_rejected(old, new):
    with pytest.raises(VCFValidationError):
        parse_vcf(change_base_record(old, new), compressed=False)


def test_af_cardinality_error_includes_record_line():
    data = vcf_bytes(vcf_record(alt="G", info="AF=0.1,0.2"))

    with pytest.raises(VCFValidationError) as error:
        parse_vcf(data, compressed=False)

    assert error.value.line_number == 3
    assert "one value per alternate allele" in str(error.value)


def test_duplicate_allele_is_rejected_on_second_record_line():
    record = vcf_record(pos=100, alt="G")

    with pytest.raises(VCFValidationError, match="duplicate variant allele") as error:
        parse_vcf(vcf_bytes(record, record), compressed=False)

    assert error.value.line_number == 4


def test_reference_only_alt_is_kept_as_a_variant_with_null_alt():
    parsed = parse_vcf(
        vcf_bytes(vcf_record(100, alt="."), vcf_record(200, alt="G")),
        compressed=False,
    )

    assert len(parsed.variants) == 2
    assert parsed.variants[0].pos == 100
    assert parsed.variants[0].alt is None
    assert parsed.variants[0].af is None
    assert parsed.variants[1].pos == 200
    assert parsed.variants[1].alt == "G"


def test_vcf_stream_parser_yields_records_without_materializing_a_list(tmp_path):
    from app.parsers.vcf import parse_vcf_stream

    path = tmp_path / "sample.vcf"
    path.write_bytes(vcf_bytes(vcf_record(100), vcf_record(200, alt="G")))

    sample_count, variants = parse_vcf_stream(path, compressed=False)

    assert sample_count == 0
    assert iter(variants) is variants
    assert next(variants).pos == 100
    assert next(variants).pos == 200
    with pytest.raises(StopIteration):
        next(variants)


def test_invalid_column_header_reports_header_line():
    data = VCF_HEADER.replace(b"#CHROM\tPOS", b"#WRONG\tPOS") + BASE_RECORD

    with pytest.raises(VCFValidationError) as error:
        parse_vcf(data, compressed=False)

    assert error.value.line_number == 2


def test_metadata_after_column_header_is_rejected():
    data = VCF_HEADER + b"##late=value\n" + BASE_RECORD

    with pytest.raises(VCFValidationError) as error:
        parse_vcf(data, compressed=False)

    assert error.value.line_number == 3


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"chr1\t100", b"chr1\tx"),
        (b"#CHROM\tPOS\tID\tREF", b"#CHROM\tPOS\tREF\tID"),
        (
            b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO",
            b"#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tBAD",
        ),
        (b"A\tG\t50", b"A\tG\tnan"),
        (b"A\tG\t50", b"A\tG\tbad"),
        (b"A\tG\t50", b"A\tG,\t50"),
        (b"AF=0.25;DP=10", b"AF"),
        (b"AF=0.25;DP=10", b"AF=-0.1"),
        (b"AF=0.25;DP=10", b"AF=1.01"),
        (b"AF=0.25;DP=10", b"AF=0.1,"),
        (b"AF=0.25;DP=10", b"AF=0.1;DP=10;"),
    ],
)
def test_invalid_record_and_header_cases_are_rejected(old, new):
    if old.startswith(b"#CHROM"):
        data = VCF_HEADER.replace(old, new, 1) + BASE_RECORD
    else:
        data = change_base_record(old, new)

    with pytest.raises(VCFValidationError):
        parse_vcf(data, compressed=False)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        (b"AF=0.25;DP=10", b".", {}),
        (b"AF=0.25;DP=10", b"DB", {"DB": True}),
        (b"AF=0.25;DP=10", b"FLAG=a,b", {"FLAG": ["a", "b"]}),
        (b"AF=0.25;DP=10", b"DP=10;RATIO=2.1", {"DP": 10, "RATIO": 2.1}),
        (b"AF=0.25;DP=10", b"DP=10;TEXT=word", {"DP": 10, "TEXT": "word"}),
        (b"AF=0.25;DP=10", b"DP=10;ODD=NaN", {"DP": 10, "ODD": "NaN"}),
        (b"AF=0.25;DP=10", b"DP=10;FLAG", {"DP": 10, "FLAG": True}),
        (
            b"AF=0.25;DP=10",
            b"AF=0.25;DP=10;EMPTY=",
            {"AF": 0.25, "DP": 10, "EMPTY": ""},
        ),
    ],
)
def test_info_fields_are_normalized(old, new, expected):
    parsed = parse_vcf(change_base_record(old, new), compressed=False)

    assert parsed.variants[0].info == expected


def test_blank_line_is_ignored():
    data = b"\n" + vcf_bytes(vcf_record(100), vcf_record(200, alt="G"))
    parsed = parse_vcf(data, compressed=False)

    assert len(parsed.variants) == 2
