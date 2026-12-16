"""Generate deterministic fake sample data for Phase 0 and Phase 1 seeding.

Run:
    .venv\\Scripts\\python.exe tools\\make_fake_data.py
"""

from __future__ import annotations

import json
from pathlib import Path
import random


SEED = 20260101
OUTPUT_PATH = Path(__file__).resolve().parent / "fake_data.json"

FIRST_NAMES = [
    "Alden", "Bram", "Cora", "Dalin", "Elora", "Fenn", "Gara", "Halen",
    "Ivor", "Jora", "Kael", "Lina", "Maren", "Nolan", "Orin", "Pria",
    "Quin", "Rhea", "Soren", "Talia", "Uren", "Veda", "Wren", "Xara",
    "Yori", "Zane",
]

MIDDLE_NAMES = [
    "Ash", "Briar", "Crest", "Dale", "Elm", "Fern", "Glen", "Hart",
    "Isle", "Jade", "Kaye", "Lake", "Moss", "North", "Oak", "Pine",
    "Reed", "Sage", "Vale", "West",
]

SURNAMES = [
    "Alder", "Barrow", "Bryn", "Cairn", "Corbin", "Dorn", "Ember", "Frost",
    "Hale", "Keene", "Kestrel", "Linden", "Marlowe", "Mercer", "Rowan",
    "Solis", "Sutton", "Tarn", "Vance", "Vex",
]

DEPARTMENTS = [
    ("ENG01", "Systems Engineering"),
    ("CSC02", "Computing Science"),
    ("MTH03", "Applied Mathematics"),
    ("PHY04", "Applied Physics"),
    ("BIO05", "Biological Sciences"),
]

COURSES_SPEC = [
    ("ENG101", "Introduction to Engineering Systems", "Systems Engineering"),
    ("CSC102", "Foundations of Computing", "Computing Science"),
    ("MTH103", "Discrete Mathematics", "Applied Mathematics"),
    ("PHY104", "Mechanics and Waves", "Applied Physics"),
    ("BIO105", "Cell Biology Basics", "Biological Sciences"),
]


def _make_tutors(rng: random.Random, count: int = 8) -> list[dict]:
    tutors = []
    used_names: set[str] = set()
    for idx in range(1, count + 1):
        while True:
            full_name = f"{rng.choice(FIRST_NAMES)} {rng.choice(SURNAMES)}"
            if full_name not in used_names:
                used_names.add(full_name)
                break
        _, dept_name = DEPARTMENTS[(idx - 1) % len(DEPARTMENTS)]
        tutors.append(
            {
                "id": idx,
                "full_name": full_name,
                "email": f"tutor{idx:02d}@cbt-demo.example",
                "department": dept_name,
                "phone": f"555-01{idx:02d}",
                "status": "ACTIVE",
            }
        )
    return tutors


def _make_courses(tutors: list[dict]) -> list[dict]:
    courses = []
    for idx, (code, title, dept) in enumerate(COURSES_SPEC, start=1):
        tutor = tutors[(idx - 1) % len(tutors)]
        courses.append(
            {
                "id": idx,
                "code": code,
                "title": title,
                "department": dept,
                "tutor_email": tutor["email"],
                "registration_open": True,
            }
        )
    return courses


def _make_students(rng: random.Random, count: int = 200) -> list[dict]:
    students = []
    levels = [100, 200, 300, 400, 500]
    for idx in range(1, count + 1):
        dept_code, dept_name = DEPARTMENTS[(idx - 1) % len(DEPARTMENTS)]
        surname = rng.choice(SURNAMES)
        first = rng.choice(FIRST_NAMES)
        middle = rng.choice(MIDDLE_NAMES)
        other_names = f"{first} {middle}"
        matric_number = f"25/{dept_code}/{idx:03d}"
        students.append(
            {
                "id": idx,
                "matric_number": matric_number,
                "surname": surname,
                "other_names": other_names,
                "full_name": f"{surname} {other_names}",
                "department": dept_name,
                "level": rng.choice(levels),
            }
        )
    return students


def _make_questions(rng: random.Random, courses: list[dict], count: int = 60) -> list[dict]:
    questions = []
    for idx in range(1, count + 1):
        course = courses[(idx - 1) % len(courses)]
        is_tf = (idx % 4 == 0)  # 45 multiple choice, 15 true/false

        if is_tf:
            base_a = rng.randint(2, 20)
            base_b = rng.randint(2, 20)
            is_true_stmt = rng.choice([True, False])
            stated_sum = base_a + base_b if is_true_stmt else base_a + base_b + rng.randint(1, 5)
            correct = "A" if is_true_stmt else "B"
            questions.append(
                {
                    "id": idx,
                    "course_code": course["code"],
                    "type": "TRUE_FALSE",
                    "text": f"[{course['code']}] Sample statement #{idx}: {base_a} + {base_b} equals {stated_sum}.",
                    "option_a": "True",
                    "option_b": "False",
                    "option_c": "",
                    "option_d": "",
                    "correct_option": correct,
                    "marks": 1,
                }
            )
        else:
            x = rng.randint(3, 25)
            y = rng.randint(2, 15)
            correct_val = x * y
            distractors = set()
            while len(distractors) < 3:
                candidate = correct_val + rng.choice([-6, -4, -2, -1, 1, 2, 4, 6, 8])
                if candidate != correct_val and candidate > 0:
                    distractors.add(candidate)
            options = [str(correct_val), *[str(d) for d in sorted(distractors)]]
            rng.shuffle(options)
            correct_key = ["A", "B", "C", "D"][options.index(str(correct_val))]
            questions.append(
                {
                    "id": idx,
                    "course_code": course["code"],
                    "type": "MULTIPLE_CHOICE",
                    "text": f"[{course['code']}] Sample item #{idx}: What is {x} multiplied by {y}?",
                    "option_a": options[0],
                    "option_b": options[1],
                    "option_c": options[2],
                    "option_d": options[3],
                    "correct_option": correct_key,
                    "marks": 1,
                }
            )
    return questions


def generate_fake_data(seed: int = SEED) -> dict:
    """Build deterministic fake data payload."""
    rng = random.Random(seed)
    tutors = _make_tutors(rng, count=8)
    courses = _make_courses(tutors)
    students = _make_students(rng, count=200)
    questions = _make_questions(rng, courses, count=60)

    return {
        "seed": seed,
        "tutors": tutors,
        "courses": courses,
        "students": students,
        "questions": questions,
    }


def main() -> None:
    payload = generate_fake_data()
    OUTPUT_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(
        f"Wrote {OUTPUT_PATH}: "
        f"{len(payload['tutors'])} tutors, "
        f"{len(payload['courses'])} courses, "
        f"{len(payload['students'])} students, "
        f"{len(payload['questions'])} questions."
    )


if __name__ == "__main__":
    main()
