from app.domain.clinvar import ClinVarIndex, match_key


def test_clinvar_index_matches_allele_case_and_deduplicates_missing_metadata():
    key = match_key("1", 100, "A", "c")
    index = ClinVarIndex(
        [(key, (None, "Pathogenic")), (key, ("GENE1", None)), (key, (None, "Pathogenic"))]
    )

    assert len(index) == 2
    assert list(index.lookup("chr1", 100, "a", "C")) == [
        (None, "Pathogenic"),
        ("GENE1", None),
    ]
    assert not index.lookup("chr1", 100, "A", "G")
