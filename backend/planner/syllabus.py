"""Course modules indexed from the original KTU 2024 CSE syllabus."""
import json
from functools import lru_cache
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


@lru_cache(maxsize=1)
def _index():
    return json.loads(Path(__file__).with_name("ktu_cse_modules.json").read_text(encoding="utf-8"))


def course_modules(code):
    course = _index()["courses"].get(code.strip().upper())
    return course["modules"] if course else []


def syllabus_summary(code, *, include_topics=False):
    code = code.strip().upper()
    course = _index()["courses"].get(code.strip().upper())
    if not course:
        return {"modules": []}
    modules = []
    for number, entry in enumerate(course["modules"], 1):
        module = {"number": number, "pages": entry["pages"]}
        if include_topics:
            # Stable across reordering within a module. Reuse this mapping when
            # validating Quiz Agent requests and recording Progress observations.
            prefix = f"nudge:ktu:2024:cse:{code}:m{number}:"
            module["topics"] = [
                {"id": str(uuid5(NAMESPACE_URL, prefix + name)), "name": name}
                for name in dict.fromkeys(entry["topics"])
            ]
        modules.append(module)
    return {"title": course["title"], "modules": modules}


def syllabus_topics(code, count):
    modules = course_modules(code)
    if count > len(modules):
        raise ValueError("Numbered syllabus modules aren’t available for this course.")
    return list(dict.fromkeys(f"M{number} · {topic}" for number, entry in enumerate(modules[:count], 1)
                              for topic in entry["topics"]))
