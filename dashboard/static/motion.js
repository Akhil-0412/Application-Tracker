/* Motion for the dashboard, matching the hotel site: Lenis smooth scroll (lerp 0.085) and
   cross-document view transitions that morph a job row's company and title into the detail header. */
(() => {
    const reduce = matchMedia('(prefers-reduced-motion: reduce)');

    // Smooth wheel scroll only: touch keeps native iOS momentum (Lenis default syncTouch: false).
    let lenis = null;
    const sync = () => {
        if (reduce.matches) { lenis && lenis.destroy(); lenis = null; }
        else if (!lenis && window.Lenis) lenis = new Lenis({ lerp: 0.085, smoothWheel: true, anchors: false, autoRaf: true });
    };
    addEventListener('DOMContentLoaded', sync);
    reduce.addEventListener('change', sync);

    // View-transition names must be unique per page, so a list row only gets them while it is the one in transit.
    const NAMES = [['.jr-company', 'vt-company'], ['.jr-role', 'vt-title']];
    const rowFor = (url) => {
        if (!url) return null;
        const path = new URL(url, location.href).pathname;
        return [...document.querySelectorAll('a.job-row')].find((a) => a.pathname === path) || null;
    };
    const tag = (row, on) => NAMES.forEach(([sel, name]) => {
        const el = row && row.querySelector(sel);
        if (el) el.style.viewTransitionName = on ? name : '';
    });

    // Leaving the list for a job: name that row's elements so they morph into the detail header.
    addEventListener('pageswap', (e) => {
        if (!e.viewTransition || !e.activation || !e.activation.entry) return;
        tag(rowFor(e.activation.entry.url), true);
    });
    // Arriving back on the list: name the row we came from so the header morphs back into it.
    addEventListener('pagereveal', async (e) => {
        const from = window.navigation && navigation.activation && navigation.activation.from;
        if (!e.viewTransition || !from) return;
        const row = rowFor(from.url);
        tag(row, true);
        await e.viewTransition.finished;
        tag(row, false);
    });
})();
