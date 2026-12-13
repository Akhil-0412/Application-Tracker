"""python -m src.applier.match.bench <cv folder|glob> --jds <list file|folder|glob> [--out bench_results.json]

Score each CV (PDF) against each JD with the real pipeline. Uses a throwaway in-memory SQLite, never the live DB."""

import argparse
import glob
import json
import os
import sqlite3
import statistics
import time
from pathlib import Path

for _k in ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"):
    os.environ[_k] = ""  # belt and braces: nothing below may reach Turso (set before src.config loads)

from dotenv import load_dotenv

from .. import db
from . import judge as _judge
from .jd import parse_jd
from .resume import parse_resume

RETRIES, BACKOFF = 4, 20  # free providers rate-limit: wait 20s, 40s, ...


def paths(spec: str, pattern: str) -> list[Path]:
    p = Path(spec)
    return sorted(p.glob(pattern)) if p.is_dir() else sorted(Path(x) for x in glob.glob(spec))


def jd_paths(spec: str) -> list[Path]:
    p = Path(spec)
    if p.is_file() and p.suffix.lower() != ".md":  # a list file: one jd.md path per line
        return [Path(l.strip()) for l in p.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]
    return [x for x in paths(spec, "**/jd.md")] if not p.is_file() else [p]


def retry(fn):
    for i in range(RETRIES + 1):
        try:
            return fn()
        except RuntimeError as e:  # "All LLM providers failed"
            if i == RETRIES:
                raise
            print(f"  llm busy ({e}); retry in {BACKOFF * (i + 1)}s")
            time.sleep(BACKOFF * (i + 1))


def run(cvs: list[Path], jds: list[Path]) -> dict:
    conn = sqlite3.connect(":memory:")
    for stmt in db.SCHEMA:
        conn.execute(stmt)
    resumes = {c.stem: retry(lambda c=c: parse_resume(c, conn)) for c in cvs}
    texts = {j: j.read_text(encoding="utf-8", errors="ignore") for j in jds}
    jps = {j: retry(lambda j=j: parse_jd(f"bench:{j.parent.name}", texts[j], conn)) for j in jds}
    scores = {}
    for cv, r in resumes.items():
        scores[cv] = {}
        for j in jds:
            m = retry(lambda: _judge.judge(jps[j], r, texts[j]))
            if m.chance_reasons and m.chance_reasons[0].startswith("judging failed"):
                scores[cv][str(j)] = None  # failed judge is not a 0
            else:
                scores[cv][str(j)] = {"score": m.score, "chance": m.chance, "missing": m.missing,
                                      "judges_disagree": m.judges_disagree}
            print(f"  {cv} x {j.parent.name}: {scores[cv][str(j)] and scores[cv][str(j)]['score']}")
    def _mean(s):
        v = [x["score"] for x in s.values() if x and x["score"] is not None]
        return round(statistics.mean(v), 1) if v else None
    mean = {cv: _mean(s) for cv, s in scores.items()}
    return {"cvs": list(resumes), "jds": [str(j) for j in jds], "scores": scores, "mean": mean}


def show(res: dict) -> None:
    names = [Path(j).parent.name[:14] for j in res["jds"]]
    print("\n" + "CV".ljust(28) + "".join(n.rjust(16) for n in names) + "   mean")
    for cv in res["cvs"]:
        cells = [(res["scores"][cv][j] or {}).get("score", "-") for j in res["jds"]]
        print(cv[:27].ljust(28) + "".join(str(c).rjust(16) for c in cells) + f"  {res['mean'][cv]}")


def main() -> None:
    load_dotenv()
    ap = argparse.ArgumentParser()
    ap.add_argument("cvs", help="folder of CV PDFs, or a glob")
    ap.add_argument("--jds", required=True, help="list file (one jd.md path per line), folder or glob of jd.md")
    ap.add_argument("--out", default="bench_results.json")
    a = ap.parse_args()
    cvs = [p for p in paths(a.cvs, "*.pdf") if p.suffix.lower() == ".pdf"]
    jds = jd_paths(a.jds)
    if not cvs or not jds:
        raise SystemExit(f"need CVs and JDs (found {len(cvs)} CVs, {len(jds)} JDs)")
    res = run(cvs, jds)
    show(res)
    Path(a.out).write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
