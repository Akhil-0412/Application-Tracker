"""Playwright applier: visible Chrome, DOM-driven field detection, fill, page walk. Submit is clicked only when submit_mode=True."""

import difflib
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
DOM_JS = (HERE / "dom.js").read_text(encoding="utf-8")
BLOCKER_JS = (HERE / "blocker.js").read_text(encoding="utf-8")
REFUSED_HOSTS = ("linkedin.com", "indeed.com")
NEXT_RE = re.compile(r"^(next|continue|save (and|&) continue|next step)\b", re.I)
SUBMIT_RE = re.compile(r"^(?!.*(linkedin|indeed)).*(submit|apply|send application)", re.I)
DONE_RE = re.compile(r"thank you|application (has been )?(submitted|received)|successfully (submitted|applied)", re.I)
MAX_PAGES = 8

# All Playwright work runs on one thread: sync Playwright objects are thread-bound, and the session must outlive a call.
_EX = ThreadPoolExecutor(max_workers=1)
_S: dict = {}  # pw, ctx, page, run_id


def on_worker(fn, *a, **kw):
    return _EX.submit(fn, *a, **kw).result()


def is_refused(url: str) -> bool:
    host = urlparse(url).netloc.lower()
    return any(host == h or host.endswith("." + h) for h in REFUSED_HOSTS)


def entry_url(url: str) -> str:
    u = urlparse(url)
    if "lever.co" in u.netloc and not u.path.rstrip("/").endswith("/apply"):
        return url.split("?")[0].rstrip("/") + "/apply"
    return url


def best_option(answer: str, options: list[str]) -> str:
    a = answer.strip().lower()
    for test in (lambda o: o.lower() == a, lambda o: o.lower().startswith(a), lambda o: a in o.lower() or o.lower() in a):
        for o in options:
            if a and test(o):
                return o
    m = difflib.get_close_matches(a, [o.lower() for o in options], n=1, cutoff=0.6)
    return next((o for o in options if o.lower() == m[0]), "") if m else ""


def _context():
    if _S.get("ctx"):
        try:
            _S["ctx"].pages  # raises if the user closed the browser
            return _S["ctx"]
        except Exception:
            _S.clear()
    _S["pw"] = sync_playwright().start()
    d = os.getenv("APPLIER_PROFILE_DIR") or str(Path.home() / ".applier" / "chrome-profile")
    headless = os.getenv("APPLIER_HEADLESS") == "1"
    try:  # real Chrome if installed, bundled Chromium otherwise; no stealth flags
        _S["ctx"] = _S["pw"].chromium.launch_persistent_context(d, channel="chrome", headless=headless, no_viewport=True)
    except Exception:
        _S["ctx"] = _S["pw"].chromium.launch_persistent_context(d, headless=headless)
    return _S["ctx"]


def close_browser():
    def _close():
        try:
            _S["ctx"].close(); _S["pw"].stop()
        except Exception:
            pass
        _S.clear()
    on_worker(_close)


def _frames(page):
    return [f for f in page.frames if f.url != "about:blank" or f == page.main_frame]


def _blocker(page) -> str:
    for f in _frames(page):
        try:
            if r := f.evaluate(BLOCKER_JS):
                return r
        except Exception:
            pass
    return ""


def _scan(page) -> list[tuple]:
    """[(frame, field)] across all frames, in DOM order per frame."""
    out = []
    for f in _frames(page):
        try:
            out += [(f, fld) for fld in f.evaluate(DOM_JS)]
        except Exception:
            pass
    return out


def _combo_options(page, loc) -> list[str]:
    try:
        loc.click(timeout=2000)
        page.wait_for_timeout(300)
        opts = [t.strip() for t in page.locator('[role=option]').all_inner_texts()][:40]
        page.keyboard.press("Escape")
        return opts
    except Exception:
        return []


def _fill(page, frame, fld, answer: str, resume: str) -> bool:
    """Fill one field. Returns False if it could not be filled."""
    locs = [frame.locator(f'[data-ap="{i}"]') for i in fld["ids"]]
    try:
        t = fld["type"]
        if t == "file":
            if re.search(r"resume|\bcv\b", fld["label"], re.I) and resume:
                locs[0].set_input_files(resume)
                return True
            return not answer
        if not answer:
            return True
        if fld.get("combo"):
            locs[0].click(timeout=3000); locs[0].fill(answer[:30])
            page.wait_for_timeout(400)
            opt = page.locator('[role=option]', has_text=re.compile(re.escape(answer[:30]), re.I)).first
            opt.click(timeout=2000) if opt.count() else page.keyboard.press("Escape")  # never Enter: could submit
        elif t == "select":
            locs[0].select_option(label=best_option(answer, fld["options"]) or answer)
        elif t == "radio":
            pick = best_option(answer, fld["options"])
            locs[fld["options"].index(pick)].check(force=True) if pick else None
            return bool(pick)
        elif t == "checkbox":
            if not fld["options"]:
                locs[0].check(force=True) if re.match(r"(yes|true|agree|i agree|checked)", answer, re.I) else None
            else:
                for want in re.split(r"\s*,\s*", answer):
                    if pick := best_option(want, fld["options"]):
                        locs[fld["options"].index(pick)].check(force=True)
        else:
            locs[0].fill(answer)
        return True
    except Exception:
        return False


def _buttons(page):
    """(next_button, submit_button) among visible, enabled buttons/inputs. Anchors are ignored on purpose."""
    nxt = sub = None
    for f in _frames(page):
        for b in f.locator('button, input[type=submit], input[type=button]').all():
            try:
                if not (b.is_visible() and b.is_enabled()):
                    continue
                txt = (b.inner_text() or b.get_attribute("value") or "").strip()
            except Exception:
                continue
            if NEXT_RE.match(txt):
                nxt = nxt or b
            elif SUBMIT_RE.search(txt) and (sub is None or re.search("submit", txt, re.I)):
                sub = b
    return nxt, sub


def _errors(page) -> str:
    try:
        return "; ".join(t.strip() for t in page.locator('[role=alert], .error, .field-error, [class*=error]:visible').all_inner_texts() if t.strip())[:300]
    except Exception:
        return ""


def run_form(url: str, run_id: str, resume: str, resolve, submit_mode: bool = False) -> dict:
    """Walk the form. `resolve(field, page_no, options) -> dict(answer, ...)`. Returns {status, message, fields}.
    Without submit_mode the final Submit button is located but never clicked."""
    ctx = _context()
    reuse = submit_mode and _S.get("run_id") == run_id and _S.get("page") and not _S["page"].is_closed()
    if not reuse:
        if _S.get("page") and not _S["page"].is_closed():
            _S["page"].close()
        _S["page"] = ctx.new_page()
        _S["page"].goto(entry_url(url), wait_until="domcontentloaded")
    _S["run_id"] = run_id
    page, fields = _S["page"], []
    try:
        page.wait_for_selector("input,textarea,select", timeout=10000)
    except Exception:
        pass
    page.wait_for_timeout(1000)
    for page_no in range(1, MAX_PAGES + 1):
        if reason := _blocker(page):
            return {"status": "needs_user", "message": f"{reason}: solve it in the open browser window, then retry", "fields": fields}
        scanned = _scan(page)
        if not scanned and page_no == 1:
            return {"status": "needs_user", "message": "no form fields detected (unknown blocker or unsupported page); window left open", "fields": fields}
        sig = {(f["label"], f["type"]) for _, f in scanned}
        seen = set()
        for frame, fld in scanned:
            if fld.get("combo") and not fld["options"]:
                fld["options"] = _combo_options(page, frame.locator(f'[data-ap="{fld["ids"][0]}"]'))
            if fld["options"] and sum(bool(re.search(r"\+\d+$", o)) for o in fld["options"]) > len(fld["options"]) / 2:
                continue  # phone country-code picker, not a question
            if (fld["label"], fld["type"]) in seen and fld["type"] != "file":
                continue  # widgets that render the same input twice
            seen.add((fld["label"], fld["type"]))
            res = resolve(fld, page_no)
            ok = _fill(page, frame, fld, res["answer"], resume)
            fields.append({**fld, **res, "page": page_no, "filled": ok})
        nxt, sub = _buttons(page)
        if nxt:
            nxt.click()
            page.wait_for_timeout(1500)
            if {(f["label"], f["type"]) for _, f in _scan(page)} == sig:  # did not advance (validation)
                return {"status": "needs_user", "message": f"could not advance past page {page_no}: {_errors(page)}", "fields": fields}
            continue
        if sub is None:
            return {"status": "needs_user", "message": "no Submit/Next button found; window left open", "fields": fields}
        if not submit_mode:
            return {"status": "dry_run_ready", "message": "stopped before Submit", "fields": fields}
        before = " ".join(f.locator("body").inner_text() for f in _frames(page)); url0 = page.url
        sub.click()  # the only place a submit is ever clicked
        page.wait_for_timeout(4000)
        if reason := _blocker(page):
            return {"status": "needs_user", "message": f"{reason} after submit: solve it in the open window", "fields": fields}
        body = " ".join(f.locator("body").inner_text() for f in _frames(page))
        if (body != before or page.url != url0) and (DONE_RE.search(body) or re.search(r"confirm|thank|submitted", page.url, re.I)):
            return {"status": "submitted", "message": "confirmation page seen", "fields": fields}
        return {"status": "no_confirmation", "message": f"no confirmation seen: {_errors(page) or 'unknown'}", "fields": fields}
    return {"status": "needs_user", "message": f"more than {MAX_PAGES} pages", "fields": fields}
