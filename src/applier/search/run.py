"""python -m src.applier.search.run : discover (ATS + UK boards via Tavily) -> verify -> fresh -> gate -> dedupe -> store."""

from concurrent.futures import ThreadPoolExecutor

from dotenv import load_dotenv

from . import ats, boards, sources, store
from .discover import EXTRACT_URLS, discover, title_ok
from .gate import gate

FRESH_HOURS = 168  # Tavily time_range=week, so accept ATS postings up to 7 days old


def main() -> None:
    load_dotenv()
    known = store.known_ids()
    urls, c_ats = discover()
    parsed = [u for u in urls if ats.parse_url(u) and store.make_id(u) not in known]
    todo = [u for u in parsed if title_ok(urls[u])]  # skip verification for clearly off-topic/senior titles

    found, c_board = boards.search_boards()
    new_board = [u for u in found if store.make_id(u) not in known][:EXTRACT_URLS]
    pages, c_ext = boards.extract(new_board)
    board_ls, resolved = [], 0
    for u, text in pages.items():
        link = boards.resolve_apply_link(text)
        if link and store.make_id(link) not in known:
            todo.append(link)
            resolved += 1
        board_ls.append(boards.board_listing(u, found.get(u, {}).get("title", ""), text))

    todo = list(dict.fromkeys(todo))
    with ThreadPoolExecutor(max_workers=8) as ex:
        verified = [l for l in ex.map(ats.enrich, todo) if l]
    fresh = [l for l in verified if ats.is_fresh(l, FRESH_HOURS)]
    extra = [l for l in sources.reed() + sources.adzuna() if l.id not in known]  # already fresh (<=48h)
    batch = boards.dedupe(fresh + extra + board_ls)
    for l in batch:
        l.gate, l.gate_reasons = gate(l)
        if l.ats == "other" and l.gate == "pass":  # board link: manual apply, never auto
            l.gate, l.gate_reasons = "review", ["manual apply (job board)"]
    new, dup = store.save(batch)
    counts = {g: sum(l.gate == g for l in batch) for g in ("pass", "review", "reject")}
    print(f"credits: ats search {c_ats} | board search {c_board} | extract {c_ext}")
    print(f"ats urls: {len(urls)} (title-dropped {len(parsed) - len([u for u in parsed if title_ok(urls[u])])}) | "
          f"board urls: {len(found)} | extracted: {len(pages)} | resolved to ATS: {resolved} | "
          f"ats verified: {len(verified)} | fresh: {len(fresh)} | reed/adzuna: {len(extra)}")
    print(f"stored new: {new} (dup: {dup}) | {counts}")
    for l in [x for x in batch if x.gate in ("pass", "review")][:8]:
        print(f"  - [{l.gate}] {l.title} @ {l.company} | {l.apply_url} | {l.posted_at}")


if __name__ == "__main__":
    main()
