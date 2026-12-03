"""Write a portable, dependency-free viewer for intervals measured by the RTL bench."""

import json
from pathlib import Path


def write_report(path, results, jobs, row, seed):
    template = Path(__file__).with_name("workbench.html").read_text(encoding="utf8")
    data = dict(jobs=jobs, focus=row, seed=seed, plans=results)
    payload = json.dumps(data, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    path.write_text(template.replace("/*MEASUREMENTS*/null", payload), encoding="utf8")
