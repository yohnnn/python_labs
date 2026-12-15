"""Детерминированные учебные примеры. Строки с кодом не исполняются."""

import json
import re
from itertools import combinations
from pathlib import Path
from textwrap import indent

DATA = Path(__file__).resolve().parents[1] / "data"
OUT = DATA / "corpus"

# Независимые исходники подобраны вручную, а не взяты из работ студентов.
SOLUTIONS = {
    "even": (
        "return [n for n in values if n % 2 == 0]",
        "out = []\nfor n in values:\n    if n & 1 == 0:\n        out.append(n)\nreturn out",
        "return list(filter(lambda n: not n % 2, values))",
        "out = [n for n in values if not n & 1]\nreturn out",
        "return list(n for n in values if n % 2 != 1)",
        "out = []\nfor n in values:\n    if n % 2:\n        continue\n    out += [n]\nreturn out",
    ),
    "total": (
        "out = 0\nfor n in values:\n    out += n\nreturn out",
        "return sum(n for n in values)",
        "from functools import reduce\nreturn reduce(lambda x, n: x + n, values, 0)",
        "out = sum(values)\nreturn out",
        "out = 0\ni = len(values)\nwhile i:\n    i -= 1\n    out += values[i]\nreturn out",
        "seq = list(values)\nout = 0\nwhile seq:\n    out = seq.pop() + out\nreturn out",
    ),
}
SCALE_TEMPLATE = """def scale(values):
    magnitude = max((abs(n) for n in values), default=0)
    if magnitude == 0:
        return [0.0] * len(values)"""
SCALE_BODIES = (
    "return [x / magnitude for x in values]",
    "return list(map(lambda v: v / magnitude, values))",
    "factor = 1 / magnitude\nreturn [n * factor for n in values]",
    "out = []\nfor item in values:\n    out.append(item / magnitude)\nreturn out",
    "return list(v / magnitude for v in values)",
    "return [float(number) * (1.0 / magnitude) for number in values]",
)


def write_jsonl(name: str, rows: list[dict[str, object]]) -> None:
    with (OUT / name).open("w", encoding="utf-8") as file:
        for record in rows:
            print(json.dumps(record, ensure_ascii=False, separators=(",", ":")), file=file)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    config = json.loads((DATA / "assignments.json").read_bytes())
    config["assignments"].append(
        {"assignment_id": "scale", "title": "Нормировать по модулю", "template": SCALE_TEMPLATE}
    )
    templates = {row["assignment_id"]: row["template"] for row in config["assignments"]}
    (OUT / "assignments.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    rows: list[dict[str, object]] = []
    origins: list[dict[str, object]] = []
    pairs: list[dict[str, object]] = []
    for split, letters in [("tune", "abc"), ("eval", "def")]:

        def record(
            assignment: str, family: str, variant: str, code: str, *, split_name: str = split
        ) -> None:
            sid = f"{family}-{variant}"
            student = f"u-{family}-base" if variant == "revision" else f"u-{sid}"
            rows.append(
                {
                    "submission_id": sid,
                    "student_id": student,
                    "assignment_id": assignment,
                    "timestamp": f"2026-09-01T10:{len(rows) // 60:02d}:{len(rows) % 60:02d}Z",
                    "text": "",
                    "code": code,
                    "ai_declaration": {"used": False},
                }
            )
            origins.append(
                {
                    "submission_id": sid,
                    "assignment_id": assignment,
                    "family_id": family,
                    "split": split_name,
                    "variant": variant,
                    "derived_from": None if variant == "base" else f"{family}-base",
                }
            )

        def pair(
            assignment: str,
            left: str,
            right: str,
            related: bool,
            *,
            template: bool = False,
            split_name: str = split,
        ) -> None:
            pairs.append(
                {
                    "assignment_id": assignment,
                    "split": split_name,
                    "left_id": left,
                    "right_id": right,
                    "derivation_relation": related,
                    "template_only": template,
                }
            )

        for assignment, solutions in SOLUTIONS.items():
            template = templates[assignment]
            for letter in letters:
                family = f"{assignment}-{letter}"
                body = indent(solutions[ord(letter) - ord("a")], "    ")
                original = template + "\n" + body + "\n"
                record(assignment, family, "base", original)
                variants = {
                    "copy": original,
                    "format": "# Вариант записи\n"
                    + template
                    + "\n\n"
                    + indent(body, "    ")
                    + "\n",
                    "rename": template
                    + "\n"
                    + re.sub(r"\b(n|out|i|x|seq)\b", r"local_\1", body)
                    + "\n",
                }
                for name, code in variants.items():
                    record(assignment, family, name, code)
                    pair(assignment, family + "-base", family + "-" + name, True)
                if letter == letters[0]:
                    record(assignment, family, "revision", original + "# Вторая версия\n")
            for a, b in combinations(letters, 2):
                for variant in ("base", "rename"):
                    pair(
                        assignment,
                        f"{assignment}-{a}-{variant}",
                        f"{assignment}-{b}-{variant}",
                        False,
                    )

        # У разных авторов общий каркас. В одной группе копий строки каркаса
        # содержат комментарий: точное сравнение с шаблоном их уже не удалит.
        for letter in letters:
            family = "scale-" + letter
            body = indent(SCALE_BODIES[ord(letter) - ord("a")], "    ")
            scaffold = "\n".join(line + "  # каркас" for line in SCALE_TEMPLATE.splitlines())
            record("scale", family, "base", SCALE_TEMPLATE + "\n" + body + "\n")
            record("scale", family, "annotated", scaffold + "\n" + body + "\n")
            pair("scale", family + "-base", family + "-annotated", True)
        for a, b in combinations(letters, 2):
            for variant in ("base", "annotated"):
                pair("scale", f"scale-{a}-{variant}", f"scale-{b}-{variant}", False, template=True)

        incomplete = f"incomplete-{split}"
        record("total", incomplete, "base", f"def total(values):\n    return (  # {split}")
        pair("total", f"{incomplete}-base", f"total-{letters[0]}-base", False)
    write_jsonl("submissions.jsonl", rows)
    write_jsonl("origins.jsonl", origins)
    write_jsonl("pairs.jsonl", pairs)
    print(f"{len(rows)} сдач, {len(pairs)} размеченных пар")


if __name__ == "__main__":
    main()
