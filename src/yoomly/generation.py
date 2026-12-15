"""Rule-table compilation and context-aware OOV beam generation."""

import math
from collections import defaultdict
from collections.abc import Callable, Container, Mapping
from typing import Any

from .keyspace import latin_context_class

_UNSET = object()


def compile_rule_tables(raw_rules: Mapping[str, Any]):
    """Compile one extracted rules payload for alignment and generation.

    Returns ``(edge_logp, context_logp, generation_rules)``. The context table
    includes only cells backed by at least five observations, while generation
    keeps outputs whose top-1 mass is strictly greater than 0.003.
    """

    edge_logp: dict[tuple[str, str], float] = {}
    context_logp: dict[tuple[str, str, str], float] = {}
    generation_rules: defaultdict[str, list[tuple[str, float]]] = defaultdict(list)
    for unit, outputs in raw_rules.items():
        context_totals: defaultdict[str, float] = defaultdict(float)
        for output, stats in outputs.items():
            edge_logp[(unit, output)] = math.log(max(stats["p_all"], 1e-4))
            if stats["p_top1"] > 0.003:
                generation_rules[unit].append((output, math.log(stats["p_top1"])))
            for context, count in (stats.get("ctx_top1") or {}).items():
                context_totals[context] += count
        for output, stats in outputs.items():
            for context, count in (stats.get("ctx_top1") or {}).items():
                if context_totals[context] >= 5.0:
                    context_logp[(unit, output, context)] = math.log(
                        max(count / context_totals[context], 1e-4)
                    )

    # Typed word-initial vowels are silent only 0.4% of the time. Final-vowel
    # elision is handled as a learned ranking feature instead of a hard cap.
    for unit in ("a", "e", "i", "o", "u"):
        if (unit, "") not in edge_logp:
            continue
        for following in "aiuC$":
            key = (unit, "", f"^|{following}")
            context_logp[key] = min(
                context_logp.get(key, 0.0),
                math.log(0.01),
            )
    return edge_logp, context_logp, generation_rules


def apply_generation_overrides(
    rules: dict[str, list[tuple[str, float]]],
) -> None:
    """Apply serving-only generation units absent from extracted artifacts."""

    rules["ck"] = [("ك", math.log(0.8)), ("كك", math.log(0.1))]
    rules["kh"] = list(rules.get("kh") or []) + [("كه", math.log(0.05))]


def fine_context_class(character: str) -> str:
    """Return the hamza-seat context class for one Latin character."""

    if character in "^$'2":
        return character
    if character in "ou":
        return "U"
    if character in "ei":
        return "I"
    if character == "a":
        return "a"
    return "C"


class OOVGenerator:
    """Generate unseen Arabic forms from core/name rules and seat contexts."""

    def __init__(
        self,
        core_rules: dict[str, list[tuple[str, float]]],
        core_context: Mapping[tuple[str, str, str], float],
        name_rules: dict[str, list[tuple[str, float]]],
        name_context: Mapping[tuple[str, str, str], float],
        seat_rules: Mapping[str, Any],
        max_unit: Any = _UNSET,
    ) -> None:
        self.core_rules = core_rules
        self.core_context = core_context
        self.name_rules = name_rules
        self.name_context = name_context
        self.seat_rules = seat_rules
        self.max_unit = (
            max(len(unit) for unit in core_rules) if max_unit is _UNSET else max_unit
        )

    def seat_distribution(
        self,
        unit: str,
        previous: str,
        following: str,
    ):
        table = self.seat_rules["carrier_tables"].get(unit, {})
        cell = table.get(f"{previous}|{following}")
        return cell["dist"] if cell else None

    def generate(
        self,
        query: str,
        beam: int = 24,
        topn: int = 5,
        table: dict[str, list[tuple[str, float]]] | None = None,
        fine_context: Callable[[str], str] = fine_context_class,
        seat_distribution: Callable[[str, str, str], Any] | None = None,
    ) -> list[tuple[str, float]]:
        """Return the highest-scoring generated forms for one Latin token."""

        rules = self.core_rules if table is None else table
        context = self.name_context if table is self.name_rules else self.core_context
        seat_lookup = (
            self.seat_distribution if seat_distribution is None else seat_distribution
        )
        length = len(query)
        beams: dict[int, list[tuple[float, str]]] = {0: [(0.0, "")]}
        for index in range(length):
            current = beams.pop(index, None)
            if not current:
                continue
            for unit_length in range(
                1,
                min(self.max_unit, length - index) + 1,
            ):
                unit = query[index : index + unit_length]
                outputs = rules.get(unit) or self.core_rules.get(unit)
                if not outputs:
                    continue
                previous = fine_context(query[index - 1]) if index else "^"
                following = (
                    fine_context(query[index + unit_length])
                    if index + unit_length < length
                    else "$"
                )
                coarse_context = (
                    latin_context_class(query[index - 1] if index else "^")
                    + "|"
                    + latin_context_class(
                        query[index + unit_length]
                        if index + unit_length < length
                        else "$"
                    )
                )
                seat = (
                    seat_lookup(unit, previous, following)
                    if unit in ("'", "2")
                    else None
                )
                initial = (
                    self.seat_rules["initial_seats"].get(unit) if index == 0 else None
                )
                for output, logp in outputs:
                    if (
                        seat
                        and output
                        and all(character in "ءأإئؤآ" for character in output)
                    ):
                        logp = math.log(max(seat.get(output, 0.005), 0.005))
                    elif initial is not None:
                        if output == "":
                            logp = math.log(0.02)
                        elif output in initial["dist"]:
                            logp = math.log(initial["dist"][output] * 0.9)
                    else:
                        contextual_logp = context.get((unit, output, coarse_context))
                        if contextual_logp is not None:
                            logp = contextual_logp
                    next_beam = beams.setdefault(index + unit_length, [])
                    for score, word in current:
                        next_beam.append((score + logp, word + output))
            for position in list(beams):
                if position <= index:
                    continue
                beams[position] = sorted(
                    set(beams[position]),
                    key=lambda item: (-item[0], item[1]),
                )[:beam]

        final = beams.get(length, [])
        generated: list[tuple[str, float]] = []
        seen: set[str] = set()
        for score, word in sorted(final, key=lambda item: (-item[0], item[1])):
            if word and word not in seen:
                seen.add(word)
                generated.append((word, score))
            if len(generated) >= topn:
                break
        return generated


def merge_fallback_candidates(
    query: str,
    generate: Callable[..., list[tuple[str, float]]],
    name_rules: dict[str, list[tuple[str, float]]],
    exclude: Container[str] = (),
    topn_per_table: int = 8,
) -> list[tuple[str, float]]:
    """Merge core/name generation through the Engine's public delegate."""

    merged: dict[str, float] = {}
    candidates = generate(query, topn=topn_per_table) + generate(
        query,
        table=name_rules,
        topn=topn_per_table,
    )
    for word, score in candidates:
        if word not in merged or merged[word] < score:
            merged[word] = score
    return [
        (word, score)
        for word, score in sorted(
            merged.items(),
            key=lambda item: (-item[1], item[0]),
        )
        if word not in exclude
    ]


__all__ = [
    "OOVGenerator",
    "apply_generation_overrides",
    "compile_rule_tables",
    "fine_context_class",
    "merge_fallback_candidates",
]
