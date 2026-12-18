import gzip
import io
import math
import re
import sqlite3
import zlib
from collections.abc import Iterator
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.domain.assembly import normalize_assembly, resolve_assembly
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
    alt: str | None
    qual: float | None
    filter: str | None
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


def _iter_vcf_events(
    data: bytes | Path,
    *,
    compressed: bool,
    max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> Iterator[tuple[str, int | ParsedVariant]]:
    """Parse VCF records, expanding one row per alternate allele."""
    if isinstance(data, bytes) and len(data) > max_bytes:
        raise PayloadTooLargeError(f"compressed upload exceeds {max_bytes} bytes")
    stack = ExitStack()
    try:
        raw = stack.enter_context(data.open("rb")) if isinstance(data, Path) else io.BytesIO(data)
        binary = stack.enter_context(gzip.GzipFile(fileobj=raw, mode="rb")) if compressed else raw
        stream = stack.enter_context(io.TextIOWrapper(binary, encoding="utf-8-sig", newline=""))
    except (UnicodeDecodeError, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        stack.close()
        raise VCFValidationError("invalid UTF-8 VCF data or gzip stream", 1) from exc
    header: list[str] | None = None
    saw_fileformat = False
    sample_count = 0
    seen_alleles = sqlite3.connect("", check_same_thread=False)
    seen_alleles.execute(
        "CREATE TABLE alleles (chrom TEXT, pos INTEGER, ref TEXT, alt TEXT, "
        "PRIMARY KEY (chrom, pos, ref, alt))"
    )

    try:
        decompressed_bytes = 0
        line_number = 1
        for line_number, raw_line in enumerate(stream, start=1):
            decompressed_bytes += len(raw_line.encode("utf-8"))
            if decompressed_bytes > max_bytes:
                raise PayloadTooLargeError(f"decompressed file exceeds {max_bytes} bytes")
            line = raw_line.rstrip("\r\n")
            if not line:
                continue
            if not saw_fileformat:
                if not line.startswith("##fileformat=VCF"):
                    raise VCFValidationError("missing ##fileformat line", line_number)
                saw_fileformat = True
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
                yield ("header", sample_count)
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
            reference_only = raw_alts == "."
            alts: list[str | None] = [None] if reference_only else raw_alts.split(",")
            if any(alt == "" for alt in alts):
                raise VCFValidationError(f"Line {line_number}: ALT contains an empty allele")
            if "." in alts:
                raise VCFValidationError(
                    f"Line {line_number}: ALT='.' must be the only alternate allele"
                )

            raw_af = info.get("AF")
            af_values = raw_af if isinstance(raw_af, list) else [raw_af]
            if reference_only:
                af_values = [None]
            elif raw_af is None:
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

                try:
                    seen_alleles.execute(
                        "INSERT INTO alleles VALUES (?, ?, ?, ?)",
                        (chrom, pos, ref, alt if alt is not None else "."),
                    )
                except sqlite3.IntegrityError:
                    raise VCFValidationError(f"Line {line_number}: duplicate variant allele")
                yield (
                    "variant",
                    ParsedVariant(
                        chrom=chrom,
                        pos=pos,
                        vcf_id=None if raw_id == "." else raw_id,
                        ref=ref,
                        alt=alt,
                        qual=qual,
                        filter=None if filter_value == "." else filter_value,
                        af=af,
                        info=info,
                    ),
                )
    except VCFValidationError, PayloadTooLargeError:
        stack.close()
        raise
    except (UnicodeDecodeError, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        stack.close()
        raise VCFValidationError("invalid UTF-8 VCF data or gzip stream", line_number) from exc
    finally:
        stack.close()
        seen_alleles.close()
    if header is None:
        raise VCFValidationError("VCF is missing the #CHROM column header", 1)


def read_vcf_assembly(
    path: Path, *, compressed: bool, max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
) -> str | None:
    opener = gzip.open if compressed else open
    assembly = None
    remaining = max_bytes
    try:
        with opener(path, "rb") as stream:
            while raw_line := stream.readline(remaining + 1):
                remaining -= len(raw_line)
                if remaining < 0:
                    raise PayloadTooLargeError(f"decompressed file exceeds {max_bytes} bytes")
                line = raw_line.decode("utf-8-sig")
                if not line.startswith("##"):
                    break
                key, _, value = line.partition("=")
                if key in {"##reference", "##assembly"}:
                    declared = normalize_assembly(value.strip().strip('"'))
                    assembly = resolve_assembly(assembly, declared)
    except (UnicodeDecodeError, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise VCFValidationError("invalid UTF-8 VCF data or gzip stream", 1) from exc
    return assembly


def parse_vcf_stream(
    data: bytes | Path, *, compressed: bool, max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
) -> tuple[int, Iterator[ParsedVariant]]:
    events = _iter_vcf_events(data, compressed=compressed, max_bytes=max_bytes)
    try:
        kind, sample_count = next(events)
    except StopIteration as exc:
        raise VCFValidationError("VCF is missing the #CHROM column header", 1) from exc
    if kind != "header" or not isinstance(sample_count, int):
        raise VCFValidationError("VCF is missing the #CHROM column header", 1)

    def variants() -> Iterator[ParsedVariant]:
        for event_kind, value in events:
            if event_kind == "variant":
                assert isinstance(value, ParsedVariant)
                yield value

    return sample_count, variants()


def parse_vcf(
    data: bytes | Path, *, compressed: bool, max_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
) -> ParsedVCF:
    sample_count, variants = parse_vcf_stream(data, compressed=compressed, max_bytes=max_bytes)
    return ParsedVCF(sample_count=sample_count, variants=list(variants))
