"""Course modules indexed from the original KTU 2024 CSE syllabus."""
import json
from functools import lru_cache
from pathlib import Path


@lru_cache(maxsize=1)
def _index():
    return json.loads(Path(__file__).with_name("ktu_cse_modules.json").read_text(encoding="utf-8"))


def course_modules(code):
    course = _index()["courses"].get(code.strip().upper())
    return course["modules"] if course else []


def syllabus_summary(code):
    course = _index()["courses"].get(code.strip().upper())
    if not course:
        return {"modules": []}
    return {"title": course["title"], "modules": [{"number": number, "pages": entry["pages"]}
                                                 for number, entry in enumerate(course["modules"], 1)]}


def syllabus_topics(code, count):
    modules = course_modules(code)
    if count > len(modules):
        raise ValueError("Numbered syllabus modules aren’t available for this course.")
    return list(dict.fromkeys(f"M{number} · {topic}" for number, entry in enumerate(modules[:count], 1)
                              for topic in entry["topics"]))
