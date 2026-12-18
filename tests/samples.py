import gzip

VCF_HEADER = b"##fileformat=VCFv4.2\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\n"
SIMPLIFIED_ANNOTATION_HEADER = (
    "AlleleID\tType\tName\tAssembly\tGeneSymbol\tClinicalSignificance\t"
    "ReviewStatus\tChromosome\tPositionVCF\tStop\tReferenceAlleleVCF\tAlternateAlleleVCF"
)
FULL_ANNOTATION_HEADER = [
    "AlleleID",
    "Type",
    "Name",
    "Assembly",
    "GeneSymbol",
    "ClinicalSignificance",
    "ReviewStatus",
    "Chromosome",
    "PositionVCF",
    "Stop",
    "ReferenceAlleleVCF",
    "AlternateAlleleVCF",
] + [f"Column{index}" for index in range(12, 32)]


def vcf_record(
    pos: int = 1,
    *,
    alt: str = "C",
    ref: str = "A",
    info: str = ".",
    chrom: str = "chr1",
    qual: str = ".",
    filter: str = "PASS",
) -> bytes:
    return f"{chrom}\t{pos}\t.\t{ref}\t{alt}\t{qual}\t{filter}\t{info}\n".encode()


def vcf_bytes(*records: bytes, assembly: str | None = None) -> bytes:
    header = VCF_HEADER
    if assembly is not None:
        header = header.replace(b"#CHROM", f"##reference={assembly}\n#CHROM".encode(), 1)
    return header + b"".join(records)


def gzip_members(data: bytes, chunk_size: int = 40) -> bytes:
    chunks = [data[index : index + chunk_size] for index in range(0, len(data), chunk_size)]
    return b"".join(gzip.compress(chunk) for chunk in chunks)


def annotation_bytes(*rows: list[str], full: bool = False) -> bytes:
    header = FULL_ANNOTATION_HEADER if full else SIMPLIFIED_ANNOTATION_HEADER.split("\t")
    return ("\t".join(header) + "\n" + "".join("\t".join(row) + "\n" for row in rows)).encode()


def simplified_annotation_row(allele_id: str = "1") -> list[str]:
    return [
        allele_id,
        "single nucleotide variant",
        "Example variant",
        "GRCh38",
        "GENE1",
        "Pathogenic",
        "criteria provided",
        "1",
        "100",
        "100",
        "A",
        "C",
    ]


def full_annotation_row(allele_id: str = "1") -> list[str]:
    return simplified_annotation_row(allele_id) + ["."] * 20
