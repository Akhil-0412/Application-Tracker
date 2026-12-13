"""python -m src.applier.match.run : score every pass/review listing that has no match results yet."""

from dotenv import load_dotenv

from .. import db
from . import score_listing


def main() -> None:
    load_dotenv()
    conn = db.connect()
    if not conn.execute("SELECT COUNT(*) FROM resumes").fetchone()[0]:
        print("no resumes stored: parse them locally first (parse_resumes)")
        return
    todo = [r[0] for r in conn.execute(
        "SELECT id FROM listings WHERE gate IN ('pass','review') AND id NOT IN (SELECT DISTINCT listing_id FROM match_results)").fetchall()]
    print(f"scoring {len(todo)} listings")
    for lid in todo:
        try:
            best = score_listing(lid)[:1]
            print(f"  {lid}: {best[0].score if best else '-'}")
        except Exception as e:  # one bad listing must not stop the batch
            print(f"  {lid}: error {e}")


if __name__ == "__main__":
    main()
