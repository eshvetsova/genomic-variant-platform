from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, Field, FiniteFloat, model_validator

MAX_PAGE_SIZE = 1000


class CoordinateSource(StrEnum):
    POSITION_VCF = "position_vcf"
    START = "start"


class VariantQuery(BaseModel):
    min_quality: FiniteFloat | None = None
    max_quality: FiniteFloat | None = None
    min_af: FiniteFloat | None = Field(default=None, ge=0, le=1)
    max_af: FiniteFloat | None = Field(default=None, ge=0, le=1)
    chrom: str | None = Field(default=None, min_length=1)
    gene: str | None = Field(default=None, min_length=1)
    significance: str | None = Field(default=None, min_length=1)
    limit: int = Field(default=50, ge=1, le=MAX_PAGE_SIZE)
    offset: int = Field(default=0, ge=0, le=2**63 - 1)

    @model_validator(mode="after")
    def validate_ranges(self) -> "VariantQuery":
        for name, minimum, maximum in (
            ("quality", self.min_quality, self.max_quality),
            ("af", self.min_af, self.max_af),
        ):
            if minimum is not None and maximum is not None and minimum > maximum:
                raise ValueError(f"min_{name} must be less than or equal to max_{name}")
        return self


class HighRiskVariantQuery(BaseModel):
    min_qual: FiniteFloat = 100.0
    min_af: FiniteFloat = Field(default=0.1, ge=0, le=1)
    limit: int = Field(default=50, ge=1, le=MAX_PAGE_SIZE)
    offset: int = Field(default=0, ge=0, le=2**63 - 1)


@dataclass(frozen=True)
class QualityStatistics:
    mean: float | None
    median: float | None
    min: float | None
    max: float | None


@dataclass(frozen=True)
class AlleleFrequencyBucket:
    lower_bound: float
    upper_bound: float
    upper_inclusive: bool
    variant_count: int


@dataclass(frozen=True)
class AlleleFrequencyDistribution:
    buckets: list[AlleleFrequencyBucket]
    missing_count: int
    out_of_range_count: int


@dataclass(frozen=True)
class GeneCount:
    gene: str
    variant_count: int


@dataclass(frozen=True)
class ClinicalSignificanceCount:
    significance: str
    variant_count: int


@dataclass(frozen=True)
class VcfSummary:
    total_variant_count: int
    quality: QualityStatistics
    allele_frequency: AlleleFrequencyDistribution
    top_genes: list[GeneCount]
    clinical_significance: list[ClinicalSignificanceCount]
