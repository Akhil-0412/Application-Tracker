"""python -m src.applier.search.run : discover -> verify -> fresh -> gate -> store."""

from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv

from . import ats, sources, store
from .discover import discover
from .gate import gate


def main() -> None:
    load_dotenv()
    urls, calls = discover()
    known = store.known_ids()
    todo = [u for u in urls if ats.parse_url(u) and store.make_id(u) not in known]
    with ThreadPoolExecutor(max_workers=8) as ex:
        verified = [l for l in ex.map(ats.enrich, todo) if l]
    fresh = [l for l in verified if ats.is_fresh(l)]
    extra = [l for l in sources.reed() + sources.adzuna() if l.id not in known]  # already fresh (<=48h)
    batch = fresh + extra
    for l in batch:
        l.gate, l.gate_reasons = gate(l)
    new, dup = store.save(batch)
    counts = {g: sum(l.gate == g for l in batch) for g in ("pass", "review", "reject")}
    print(f"tavily calls: {calls} | urls found: {len(urls)} | to verify: {len(todo)} | verified: {len(verified)} | "
          f"fresh: {len(fresh)} | reed/adzuna: {len(extra)}")
    print(f"stored new: {new} (dup: {dup}) | {counts}")
    for l in [x for x in batch if x.gate == "pass"][:5]:
        print(f"  - {l.title} @ {l.company} | {l.apply_url} | {l.posted_at}")


if __name__ == "__main__":
    main()
