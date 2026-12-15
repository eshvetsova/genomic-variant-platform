import csv
import gzip
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from app.domain.analysis import CoordinateSource
from app.domain.assembly import normalize_assembly
from app.domain.clinvar import match_key
from app.domain.errors import InvalidInputError

MISSING_VALUES = frozenset({"", "-", "na", "."})
DNA_BASES = frozenset("ACGT")


class IncompatibleClinVarFile(InvalidInputError):
    """The stored file cannot be used as a ClinVar annotation source."""


@dataclass(frozen=True)
class ClinVarRecord:
    chrom: str
    pos: int
    ref: str
    alt: str
    gene: str | None
    clinical_significance: str | None
    assembly: str | None = None


@dataclass
class ClinVarReadStats:
    coordinate_source: CoordinateSource = CoordinateSource.POSITION_VCF
    skipped_non_snv_rows: int = 0


def iter_clinvar_records(
    path: Path,
    *,
    compressed: bool = False,
    file_assembly: str | None = None,
    target_assembly: str | None = None,
    stats: ClinVarReadStats | None = None,
) -> Iterator[ClinVarRecord]:
    """Yield valid ClinVar rows; skip rows missing matching fields."""
    if stats is None:
        stats = ClinVarReadStats()
    opener = gzip.open if compressed else open
    try:
        with opener(path, "rt", encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, delimiter="\t")
            header = next(rows)
            columns = [value.removeprefix("#").strip() for value in header]
            indexes = {name: index for index, name in enumerate(columns)}
            position_column = "PositionVCF"
            if position_column not in indexes and "Start" in indexes:
                position_column = "Start"
            stats.coordinate_source = (
                CoordinateSource.START
                if position_column == "Start"
                else CoordinateSource.POSITION_VCF
            )
            stats.skipped_non_snv_rows = 0
            key_columns = (
                "Chromosome",
                "ReferenceAlleleVCF",
                "AlternateAlleleVCF",
                position_column,
            )
            required = (*key_columns, "GeneSymbol", "ClinicalSignificance")
            missing = [name for name in required if name not in indexes]
            if missing:
                message = f"ClinVar header is missing required columns: {', '.join(missing)}"
                raise IncompatibleClinVarFile(message)
            assembly_index = indexes.get("Assembly")
            for line_number, row in enumerate(rows, start=2):
                if not row or all(not value.strip() for value in row):
                    continue
                if len(row) != len(columns):
                    raise IncompatibleClinVarFile(
                        f"Line {line_number}: expected {len(columns)} columns, found {len(row)}"
                    )
                values = {name: row[index].strip() for name, index in indexes.items()}
                if any(values[name].casefold() in MISSING_VALUES for name in key_columns):
                    continue
                assembly = (
                    file_assembly
                    if assembly_index is None
                    else normalize_assembly(row[assembly_index])
                )
                if target_assembly is not None and assembly != target_assembly:
                    continue
                position = values[position_column]
                if not position.isdecimal() or len(position) > 19:
                    continue
                pos = int(position)
                if not 1 <= pos <= 2**63 - 1:
                    continue
                chrom, pos, ref, alt = match_key(
                    values["Chromosome"],
                    pos,
                    values["ReferenceAlleleVCF"],
                    values["AlternateAlleleVCF"],
                )
                if stats.coordinate_source == CoordinateSource.START:
                    if ref not in DNA_BASES or alt not in DNA_BASES or ref == alt:
                        stats.skipped_non_snv_rows += 1
                        continue
                gene = values["GeneSymbol"]
                significance = values["ClinicalSignificance"]
                yield ClinVarRecord(
                    chrom=chrom,
                    pos=pos,
                    ref=ref,
                    alt=alt,
                    gene=None if gene.casefold() in MISSING_VALUES else gene,
                    clinical_significance=(
                        None if significance.casefold() in MISSING_VALUES else significance
                    ),
                    assembly=assembly,
                )
    except StopIteration as exc:
        raise IncompatibleClinVarFile("ClinVar annotation file is empty") from exc
    except csv.Error as exc:
        raise IncompatibleClinVarFile("ClinVar annotation file is not valid TSV") from exc
    except (UnicodeDecodeError, gzip.BadGzipFile, EOFError, zlib.error) as exc:
        raise IncompatibleClinVarFile("ClinVar annotation file is not valid UTF-8 or gzip") from exc
