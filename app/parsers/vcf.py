import gzip
import io
import math
import re
import zlib
from dataclasses import dataclass
from typing import Any

from app.domain.errors import InvalidInputError, PayloadTooLargeError

DEFAULT_MAX_UPLOAD_BYTES = 104_857_600


class VCFValidationError(InvalidInputError):
    """Raised when an uploaded file is not a structurally valid VCF."""

    def __init__(self, message: str, line_number: int | None = None) -> None:
        match = re.match(r"Line (\d+):\s*(.*)", message, re.IGNORECASE)
        self.line_number = line_number or (int(match.group(1)) if match else 1)
        detail = match.group(2) if match else message
        super().__init__(f"Line {self.line_number}: {detail}")


@dataclass(frozen=True)
class ParsedVariant:
    chrom: str
    pos: int
    vcf_id: str | None
    ref: str
    alt: str
    qual: float | None
    filter: str
    af: float | None
    info: dict[str, Any]


@dataclass(frozen=True)
class ParsedVCF:
    sample_count: int
    variants: list[ParsedVariant]


def _parse_info_value(value: str) -> Any:
    if value == ".":
        return None
    if "," in value:
        return [_parse_info_value(item) for item in value.split(",")]
    try:
        return int(value)
    except ValueError:
        try:
            number = float(value)
        except ValueError:
            return value
        return number if math.isfinite(number) else value


def _parse_info(raw_info: str, line_number: int) -> dict[str, Any]:
    info: dict[str, Any] = {}
    if raw_info == ".":
        return info

    for item in raw_info.split(";"):
        if not item:
            raise VCFValidationError(f"Line {line_number}: INFO contains an empty entry")
        key, separator, value = item.partition("=")
        if not key or key in info:
            raise VCFValidationError(
                f"Line {line_number}: INFO contains an invalid or duplicate key"
            )
        info[key] = _parse_info_value(value) if separator else True
    return info


def parse_vcf(
    data: bytes,
    *,
    compressed: bool,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> ParsedVCF:
    """Parse VCF records, expanding one row per alternate allele."""
    if len(data) > max_bytes:
        raise PayloadTooLargeError(f"compressed upload exceeds {max_bytes} bytes")
    try:
        if compressed:
            with gzip.GzipFile(fileobj=io.BytesIO(data), mode="rb") as gzip_stream:
                data = gzip_stream.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise PayloadTooLargeError(f"decompressed file exceeds {max_bytes} bytes")
        text = data.decode("utf-8-sig")
    except (UnicodeDecodeError, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise VCFValidationError("invalid UTF-8 VCF data or gzip stream", 1) from exc
    lines = text.splitlines()
    header: list[str] | None = None
    sample_count = 0
    variants: list[ParsedVariant] = []
    seen_alleles: set[tuple[str, int, str, str]] = set()

    try:
        for line_number, line in enumerate(lines, start=1):
            if not line:
                continue
            if line.startswith("##"):
                if header is not None:
                    raise VCFValidationError(
                        f"Line {line_number}: metadata header appears after the column header"
                    )
                continue
            if line.startswith("#"):
                if header is not None or not line.startswith("#CHROM\t"):
                    raise VCFValidationError(f"Line {line_number}: invalid VCF column header")
                header = line.split("\t")
                expected_prefix = ["#CHROM", "POS", "ID", "REF", "ALT", "QUAL", "FILTER", "INFO"]
                if header[:8] != expected_prefix or len(header) < 8:
                    raise VCFValidationError(f"Line {line_number}: invalid VCF column names")
                if len(header) > 8 and header[8] != "FORMAT":
                    raise VCFValidationError(f"Line {line_number}: expected FORMAT column")
                sample_count = max(0, len(header) - 9)
                continue

            if header is None:
                raise VCFValidationError(f"Line {line_number}: missing #CHROM column header")

            fields = line.split("\t")
            if len(fields) != len(header):
                raise VCFValidationError(
                    f"Line {line_number}: expected {len(header)} columns, found {len(fields)}"
                )

            chrom, raw_pos, raw_id, ref, raw_alts, raw_qual, filter_value, raw_info = fields[:8]
            if not chrom or not ref or not raw_alts:
                raise VCFValidationError(
                    f"Line {line_number}: CHROM, REF, and ALT must not be empty"
                )
            try:
                pos = int(raw_pos)
            except ValueError as exc:
                raise VCFValidationError(f"Line {line_number}: POS must be an integer") from exc
            if pos < 1:
                raise VCFValidationError(f"Line {line_number}: POS must be positive")

            if raw_qual == ".":
                qual = None
            else:
                try:
                    qual = float(raw_qual)
                except ValueError as exc:
                    raise VCFValidationError(
                        f"Line {line_number}: QUAL must be numeric or '.'"
                    ) from exc
                if not math.isfinite(qual):
                    raise VCFValidationError(f"Line {line_number}: QUAL must be finite")

            info = _parse_info(raw_info, line_number)
            alts = raw_alts.split(",")
            if any(not alt for alt in alts):
                raise VCFValidationError(f"Line {line_number}: ALT contains an empty allele")

            raw_af = info.get("AF")
            af_values = raw_af if isinstance(raw_af, list) else [raw_af]
            if raw_af is None:
                af_values = [None] * len(alts)
            elif len(af_values) != len(alts):
                raise VCFValidationError(
                    f"Line {line_number}: AF must contain one value per alternate allele"
                )

            for alt, raw_af_value in zip(alts, af_values, strict=True):
                if raw_af_value is None:
                    af = None
                elif isinstance(raw_af_value, bool):
                    raise VCFValidationError(
                        f"Line {line_number}: AF values must be numeric or '.'"
                    )
                else:
                    try:
                        af = float(raw_af_value)
                    except (TypeError, ValueError) as exc:
                        raise VCFValidationError(
                            f"Line {line_number}: AF values must be numeric or '.'"
                        ) from exc
                    if not math.isfinite(af) or not 0 <= af <= 1:
                        raise VCFValidationError(
                            f"Line {line_number}: AF values must be between 0 and 1"
                        )

                if alt == ".":
                    continue
                allele = (chrom, pos, ref, alt)
                if allele in seen_alleles:
                    raise VCFValidationError(f"Line {line_number}: duplicate variant allele")
                seen_alleles.add(allele)
                variants.append(
                    ParsedVariant(
                        chrom=chrom,
                        pos=pos,
                        vcf_id=None if raw_id == "." else raw_id,
                        ref=ref,
                        alt=alt,
                        qual=qual,
                        filter=filter_value,
                        af=af,
                        info=info,
                    )
                )
    except VCFValidationError:
        raise
    if header is None:
        raise VCFValidationError("VCF is missing the #CHROM column header", 1)
    return ParsedVCF(sample_count=sample_count, variants=variants)
