from app.domain.errors import InvalidInputError

ASSEMBLY_ALIASES = {
    "grch38": "GRCh38",
    "hg38": "GRCh38",
    "grch37": "GRCh37",
    "hg19": "GRCh37",
    "ncbi36": "NCBI36",
    "hg18": "NCBI36",
}


def normalize_assembly(value: str | None) -> str | None:
    return ASSEMBLY_ALIASES.get(value.strip().casefold()) if value is not None else None


def validate_assembly(value: str | None) -> str | None:
    normalized = normalize_assembly(value)
    if value is not None and normalized is None:
        raise InvalidInputError("Unsupported assembly. Use GRCh38, GRCh37, or NCBI36.")
    return normalized


def resolve_assembly(declared: str | None, explicit: str | None) -> str | None:
    if declared is not None and explicit is not None and declared != explicit:
        raise InvalidInputError(
            f"Requested assembly {explicit} conflicts with VCF assembly {declared}."
        )
    return declared or explicit
