"""Build the Planner module index from the KTU 2024 CSE syllabus PDF.

Run with pdfplumber installed:
    python scripts/import_ktu_syllabus.py "docs/Computer Science and Engineering (1).pdf"
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

import pdfplumber

COURSE_CODE = re.compile(r"[A-Z]{4,8}\d{3}")
COURSE_HEADER = re.compile(r"^\s*Course[ \t]+Code", re.M)
SEMESTER_HEADER = re.compile(r"^SEMESTER\s+S?\d+(?:/S?\d+)?\s*$", re.M)
SOURCE_OBJECT = "curriculum-documents/ktu/2024/cse-syllabus.pdf"
OUTPUT = Path(__file__).resolve().parents[1] / "backend" / "ktu_cse_modules.json"
HAND_REVIEWED = {
    "PECST416": [
        ["Continuous and discrete-time signals, sampling, and aliasing", "Elementary sequences and signal properties",
         "Time shifting, reversal, and scaling", "Discrete-time Fourier series and its properties"],
        ["Discrete-time Fourier transform and its properties", "Frequency spectra, bandwidth, and energy density",
         "Characterizing LTI systems with the Fourier transform"],
        ["Representations and elements of discrete-time systems", "Linearity, time invariance, and convolution",
         "Impulse response, causality, stability, and eigenfunctions"],
        ["Z-transform and region of convergence", "Z-transform properties and inverse Z-transform",
         "Transfer functions, difference equations, and LTI block diagrams"],
    ],
    "PCCST601": [
        ["Compiler structure and the translation pipeline", "Scanners, finite automata, and regular expressions",
         "Recognizing tokens with Lex"],
        ["Parsing and grammar notation", "Top-down parsing and grammar transformations",
         "Recursive descent and table-driven LL(1) parsing"],
        ["Bottom-up, shift-reduce, and LR(1) parsing", "Building a calculator with YACC",
         "Graphical and linear intermediate representations", "Syntax-driven translation of expressions and control flow"],
        ["Code generation for operators, control flow, and calls", "Local optimization and value numbering",
         "Regional optimization and loop unrolling", "Global optimization and live-variable analysis"],
    ],
    "PCCST602": [
        ["High-performance, high-throughput, and distributed computing", "IoT and cyber-physical systems",
         "Multicore CPUs, GPU computing, and virtual machines", "Clusters, grids, peer-to-peer systems, and clouds"],
        ["Computer cluster architecture and GPU clusters", "Single system image and high availability",
         "Fault tolerance, checkpoints, and recovery", "Cluster job scheduling and resource management"],
        ["Virtualization levels and virtual machine monitor design", "CPU, memory, and I/O virtualization",
         "Virtual cluster resource management and live migration"],
        ["Cloud deployment and service models", "Microservice communication, discovery, and API gateways",
         "Containers, virtual machines, and Docker architecture"],
    ],
    "PCCST402": [
        ["Database architecture, schemas, and data independence", "DBMS languages, interfaces, and client-server architecture",
         "Entity-relationship modeling, keys, and constraints"],
        ["Relational models and integrity constraints", "Relational algebra and calculus",
         "SQL definitions, queries, triggers, and views", "ER-to-relational mapping"],
        ["Functional dependencies and normalization through 3NF", "Transactions, recoverability, and serializability",
         "Two-phase locking and database recovery"],
        ["NoSQL models, CAP, and BASE", "Key-value, graph, column-family, and document stores",
         "NoSQL use cases and limitations"],
    ],
    "PCCST501": [
        ["Internet architecture and protocol layers", "HTTP, FTP, email, and DNS", "Peer-to-peer networks and BitTorrent"],
        ["TCP, UDP, and socket programming", "I/O multiplexing", "IP, unicast and multicast routing, and quality of service",
         "Linux routing tables and caches"],
        ["Data-link control, MAC protocols, and Ethernet", "Wireless LANs and Mobile IP",
         "Data-link interfaces and packet sockets"],
        ["SNMP and ASN.1", "Signals, digital and analog transmission, and bandwidth", "Transmission media"],
    ],
    "PCCST502": [
        ["Time and space complexity and asymptotic notation", "Recurrences and the master theorem",
         "AVL trees, insertion, deletion, and rotations"],
        ["Disjoint sets, union by rank, and path compression", "Graph traversal, connected components, and topological sorting",
         "Divide and conquer, merge sort, and Strassen's multiplication"],
        ["Greedy algorithms, fractional knapsack, and minimum spanning trees", "Dijkstra's and Floyd–Warshall algorithms",
         "Dynamic programming and matrix chain multiplication", "Backtracking and the N-queens problem"],
        ["Branch and bound and the travelling salesman problem", "Complexity classes and NP-completeness",
         "Approximation and bin packing", "Randomized algorithms and randomized quicksort"],
    ],
    "PBCST604": [
        ["Information security principles, threats, and risk assessment", "Reconnaissance concepts and software vulnerability classes",
         "Vulnerability assessment principles"],
        ["Web application security and common vulnerability classes", "DNS security and DNSSEC", "Email risks and secure operation"],
        ["Network security and common threats", "Network monitoring and traffic analysis", "TCP and UDP port scanning concepts"],
        ["Windows authentication, access controls, patching, and firewalls",
         "Linux authentication, access controls, patching, and SELinux"],
    ],
}
# The source table for Signals and Systems uses nested cells that interrupt
# the row borders. These page references were checked against the PDF.
IRREGULAR_PAGES = {"PECST416": [[83, 84], [84], [84], [84]]}


def clean(text):
    return " ".join((text or "").split())


def topic_groups(text):
    text = re.sub(r"\[(?:Text|Book|Ref)[^\]]*\]", "", text, flags=re.I)
    text = re.sub(r"\((?:Text|Book|Ref)[^()]*\d[^()]*\)", "", text, flags=re.I)
    text = re.sub(r"(?<=\w)-\s*\n(?=[a-z])", "-", text)
    groups = []
    current = ""
    for part in re.split(r"(?<=[.;])\s+(?=[A-Z])|\s*[,;]\s*|\n\s*\n", text):
        part = clean(part).strip(" .;")
        if not part:
            continue
        while len(part) > 110:
            boundary = part.rfind(" ", 0, 111)
            if boundary < 1:
                boundary = 110
            if current:
                groups.append(current)
                current = ""
            groups.append(part[:boundary].rstrip(" ,;"))
            part = part[boundary:].lstrip()
        joined = f"{current}; {part}" if current else part
        if len(joined) > 110:
            groups.append(current)
            current = part
        else:
            current = joined
    if current:
        groups.append(current)
    if len(groups) > 1 and len(groups[-1]) < 25 and len("; ".join(groups[-2:])) <= 110:
        groups[-2:] = ["; ".join(groups[-2:])]
    return list(dict.fromkeys(groups))


def module_row(row):
    if len(row) != 3:
        return False
    number, description, hours = map(clean, row)
    return number in {"", "1", "2", "3", "4"} and len(description) >= 20 and (
        not hours or hours.isdigit()
    )


def extract(pdf_path):
    courses = []
    course = None
    current = None
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            header = COURSE_HEADER.search(text[:600])
            tables = page.extract_tables() if header or current is not None else []
            if header:
                code = next((clean(row[1]) for table in tables for row in table[:2] if len(row) > 1
                             and clean(row[0]).lower() == "course code" and COURSE_CODE.fullmatch(clean(row[1]))), None)
                if not code:
                    course = current = None
                    continue
                heading = text[:header.start()]
                semester = SEMESTER_HEADER.search(heading)
                title = heading[semester.end():] if semester else heading
                title = clean(re.split(r"\n\s*\(|\n\s*" + code + r"\b", title, maxsplit=1)[0])
                course = {"code": code, "title": title, "modules": {}}
                courses.append(course)
                current = None
            if course is None or course.get("ended"):
                continue
            if not header and current is None:
                continue
            for table in tables:
                is_module_table = bool(table and len(table[0]) == 3 and
                                       "syllabus" in clean(table[0][1]).lower() and
                                       "module" in clean(table[0][0]).lower().replace(" ", ""))
                if is_module_table:
                    rows = table[1:]
                elif current is not None and table and all(module_row(row) for row in table):
                    rows = table
                else:
                    if current is not None:
                        course["ended"] = True
                        break
                    continue
                for row in rows:
                    if not module_row(row):
                        course["ended"] = True
                        break
                    number, text, _ = row
                    if clean(number):
                        current = int(number)
                    if current is not None:
                        entry = course["modules"].setdefault(current, {"pages": [], "text": []})
                        entry["pages"].append(page.page_number)
                        entry["text"].append(text)

    index = {}
    titles_by_code = {}
    for course in courses:
        code, title, modules = course["code"], course["title"], course["modules"]
        titles_by_code.setdefault(code, set()).add(title.casefold())
        if code in IRREGULAR_PAGES:
            index[code] = {"title": title, "modules": [
                {"pages": pages, "topics": topics}
                for pages, topics in zip(IRREGULAR_PAGES[code], HAND_REVIEWED[code], strict=True)
            ]}
            continue
        if set(modules) != {1, 2, 3, 4}:
            continue
        if code in index:
            continue
        reviewed = HAND_REVIEWED.get(code)
        entries = [
            {"pages": sorted(set(modules[i]["pages"])),
             "topics": reviewed[i - 1] if reviewed else topic_groups("\n".join(modules[i]["text"]))}
            for i in range(1, 5)
        ]
        if all(entry["topics"] for entry in entries) and sum(len(entry["topics"]) for entry in entries) <= 60:
            index[code] = {"title": title, "modules": entries}
    for code, titles in titles_by_code.items():
        if len(titles) > 1:
            index.pop(code, None)
    return index


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    args = parser.parse_args()
    index = extract(args.pdf)
    if not HAND_REVIEWED.keys() <= index.keys():
        raise SystemExit("The PDF is missing expected KTU CSE module tables.")
    output = {"source": SOURCE_OBJECT, "sha256": hashlib.sha256(args.pdf.read_bytes()).hexdigest(), "courses": index}
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Indexed {len(index)} courses with four numbered modules.")
