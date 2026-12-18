from collections.abc import Iterable, Sequence

type MatchKey = tuple[str, int, str, str]
type Classification = tuple[str | None, str | None]


def normalize_chromosome(chromosome: str) -> str:
    value = chromosome.strip()
    return value[3:] if value[:3].lower() == "chr" else value


def match_key(chrom: str, pos: int, ref: str, alt: str) -> MatchKey:
    return normalize_chromosome(chrom), pos, ref.upper(), alt.upper()


class ClinVarIndex:
    def __init__(self, entries: Iterable[tuple[MatchKey, Classification]]) -> None:
        self._entries: dict[MatchKey, list[Classification]] = {}
        for key, classification in entries:
            classifications = self._entries.setdefault(key, [])
            if classification not in classifications:
                classifications.append(classification)
        for classifications in self._entries.values():
            if len(classifications) > 1:
                classifications.sort(key=lambda item: (item[0] or "", item[1] or ""))

    def __len__(self) -> int:
        return sum(len(classifications) for classifications in self._entries.values())

    def lookup(self, chrom: str, pos: int, ref: str, alt: str) -> Sequence[Classification]:
        return self._entries.get(match_key(chrom, pos, ref, alt), ())
