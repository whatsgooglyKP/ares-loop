"""Canonical skill taxonomy + deterministic extraction from job-description text."""

from __future__ import annotations

import re

# canonical skill -> regex alternatives (matched case-insensitively unless noted)
TAXONOMY: dict[str, str] = {
    "Python": r"python",
    "C++": r"c\+\+",
    "C": r"(?<![\w+.])C(?=\s*(?:,|/|\)|$|\bor\b|\band\b))",
    "Java": r"\bjava\b(?!script)",
    "Go": r"\bgolang\b|\bGo\b(?= programming|,| or|/)",
    "Rust": r"\brust\b",
    "Kotlin": r"kotlin",
    "Swift": r"\bswift\b",
    "JavaScript": r"javascript",
    "TypeScript": r"typescript",
    "React": r"\breact\b",
    "Node.js": r"node\.js|nodejs",
    "Android": r"android",
    "iOS": r"\bios\b",
    "Mobile development": r"(?<!ui design and )\bmobile\b|\bmobile (?:development|apps?|engineering)",
    "SQL": r"\bsql\b",
    "NoSQL / databases": r"nosql|database",
    "Data pipelines": r"data pipelines?|etl|elt\b|data engineering",
    "Distributed systems": r"distributed (?:systems|computing|training)",
    "Real-time systems": r"real[- ]time (?:systems?|processing|operating|constraints|computing|embedded)",
    "Embedded systems": r"embedded",
    "Low-level / performance": (
        r"low[- ]level|performance optimi[sz]ation|performance engineering|systems performance"
        r"|tail latency|profil(?:ing|er)"
    ),
    "GPU / CUDA": r"\bcuda\b|\bgpus?\b",
    "Linux": r"\blinux\b|unix",
    "Kubernetes / Docker": r"kubernetes|\bdocker\b|container",
    "Cloud": r"\bcloud\b|\bgcp\b|\baws\b|azure",
    "BigQuery": r"bigquery",
    "CI/CD": r"ci/cd|continuous integration",
    "Testing": (
        r"unit[- ]test|integration[- ]test|automated test|test automation|testing frameworks?"
        r"|software testing|debugging, performance optimi[sz]ation and testing"
    ),
    "Machine learning": r"machine learning|\bml\b",
    "Deep learning": r"deep learning|neural network",
    "PyTorch": r"pytorch",
    "TensorFlow / JAX": r"tensorflow|\bjax\b",
    "Computer vision": r"computer vision|image classification",
    "NLP": r"\bnlp\b|natural language",
    "LLMs": r"\bllms?\b|large language model|generative ai|genai",
    "Fine-tuning": r"fine[- ]tun",
    "AI agents": r"\bagents?\b|agentic",
    "Model evaluation": r"evaluation|\bevals?\b|benchmark",
    "On-device ML": r"on[- ]device|edge (?:ai|ml)|\bml kit\b",
    "Statistics": r"statistic|hypothesis test",
    "Experimentation / A-B testing": r"a/b test|experiment",
    "Data analysis": r"data analysis|analytics|analy[sz]e data|data analy",
    "Data visualization": r"visuali[sz]ation|dashboard|tableau|power bi",
    "Forecasting": r"forecast|time[- ]series",
    "Optimization": (
        r"optimi[sz]ation (?:systems|engines|problems)|numerical optimi[sz]ation"
        r"|algorithmic foundations of optimi[sz]ation"
    ),
    "ML / AI research": (
        r"\bresearch (?:scientist|intern(?:ship)?|engineer|papers?|publications?|experience)\b"
        r"|\bstudent researcher\b|\bfoundational research\b|\b(?:ml|ai|machine learning) research\b"
        r"|\bresearch (?:in|on) (?:ml|ai|machine learning|deep learning|scaling)\b"
        r"|\b(?:neurips|icml|iclr|cvpr|iccv|acl|emnlp)\b|\bablation stud(?:y|ies)\b"
        r"|\bnovel architectures?\b|\bpublish(?:ing)? (?:papers|research)\b|\bexperimental research\b"
        r"|\bresearch projects? focused on"
    ),
    "Publications": r"publication|published|peer[- ]reviewed",
    "APIs": r"\bapis?\b|\bbackend (?:services?|development|experience|engineering|systems?)\b|\brest/grpc\b",
    "Security / privacy": r"security|privacy(?! notice)",
}

_COMPILED = {k: re.compile(v, 0 if k in ("C", "Go") else re.IGNORECASE) for k, v in TAXONOMY.items()}

# Aliases mapping registry project skill labels onto canonical skills.
ALIASES: dict[str, str] = {
    "c++17": "C++",
    "qnx / rtos": "Real-time systems",
    "telemetry": "Real-time systems",
    "performance benchmarking": "Model evaluation",
    "qlora / peft": "Fine-tuning",
    "gemma": "LLMs",
    "privacy / pii": "Security / privacy",
    "pytest": "Testing",
    "statistical analysis": "Statistics",
    "hypothesis testing": "Statistics",
    "bootstrap": "Statistics",
    "pandas": "Data analysis",
    "sports analytics": "Data analysis",
    "etl": "Data pipelines",
    "scikit-learn": "Machine learning",
    "render deployment": "Cloud",
    "gemini": "LLMs",
    "multilingual nlp": "NLP",
    "cnns": "Deep learning",
}

# Boilerplate that is not a skill requirement.
_BOILERPLATE_RE = re.compile(
    r"google (?:research, )?google cloud|recruitment privacy notice|privacy notice", re.IGNORECASE
)

_PREF_RE = re.compile(r"preferred (?:qualifications|skills)|nice to have|bonus points", re.IGNORECASE)


def extract_skills(text: str) -> list[str]:
    text = _BOILERPLATE_RE.sub(" ", text)
    return sorted(k for k, pat in _COMPILED.items() if pat.search(text))


def split_required_preferred(description: str) -> tuple[list[str], list[str]]:
    """Skills before the first 'preferred' heading are required; the rest preferred."""
    m = _PREF_RE.search(description)
    if not m:
        return extract_skills(description), []
    required = extract_skills(description[: m.start()])
    preferred = [s for s in extract_skills(description[m.start() :]) if s not in required]
    return required or extract_skills(description), preferred


def canonical(skill: str) -> str:
    s = skill.strip()
    if s in TAXONOMY:
        return s
    low = s.lower()
    if low in ALIASES:
        return ALIASES[low]
    for k in TAXONOMY:
        if k.lower() == low:
            return k
    return s
