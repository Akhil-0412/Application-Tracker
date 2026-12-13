/* Injected into every frame. Tags usable controls with data-ap and returns the questions they form. */
() => {
  const vis = e => { if (!e) return false; const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return s.visibility !== 'hidden' && s.display !== 'none' && r.width > 0 && r.height > 0; };
  const sq = t => (t || '').replace(/[\s ]+/g, ' ').trim();
  // Question text only: a nested .application-label/legend wins; otherwise strip widget/status nodes structurally.
  const WIDGET = 'input,select,textarea,button,svg,script,style,ul,[role=status],[role=alert],[role=listbox],[aria-live],[hidden],[aria-hidden=true],.application-field,.loading,[class*=loading],[class*=spinner],[class*=upload],[class*=dropdown]';
  const textOf = e => {
    const q = e.querySelector('legend,.application-label'); if (q && q !== e) e = q;
    const c = e.cloneNode(true); c.querySelectorAll(WIDGET).forEach(x => x.remove());
    // fallback for text-only widget noise that carries no marker
    const full = sq(c.textContent), cut = full.replace(/\s*(attach\s+\S+|analy[sz]ing\s+\w+|no\s+\w+\s+found|loading)\W*$/i, '').trim();
    return cut || full; };
  const labelOf = el => {
    let t = '';
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) t = textOf(l); }
    const lb = el.getAttribute('aria-labelledby');
    if (!t && lb) t = sq(lb.split(' ').map(i => (document.getElementById(i) || {}).textContent || '').join(' '));
    if (!t) { const l = el.closest('label'); if (l) t = textOf(l); }
    if (!t) t = sq(el.getAttribute('aria-label'));
    for (let w = el.parentElement, i = 0; !t && w && i < 6; w = w.parentElement, i++) {
      const l = w.querySelector('label:not(:has(input,select,textarea)),legend,.label,.application-label'); if (l) t = textOf(l); }
    return t || sq(el.placeholder || el.name);
  };
  const groupLabel = el => {
    const fs = el.closest('fieldset'), lg = fs && fs.querySelector('legend'); if (lg) return textOf(lg);
    let w = el.parentElement;
    for (let i = 0; i < 6 && w; i++, w = w.parentElement) {
      const l = w.querySelector(':scope > legend, :scope > .application-label, :scope > .label, :scope > label:not(:has(input))');
      if (l) return textOf(l);
    }
    return labelOf(el);
  };
  const optText = el => { const l = (el.id && document.querySelector('label[for="' + CSS.escape(el.id) + '"]')) || el.closest('label');
    return l ? textOf(l) : sq(el.value); };
  document.querySelectorAll('[data-ap]').forEach(e => e.removeAttribute('data-ap'));
  const out = [], groups = {}; let n = 0;
  for (const el of document.querySelectorAll('input,select,textarea')) {
    const t = (el.type || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'image', 'reset', 'search'].includes(t)) continue;
    if (/captcha/i.test(el.name + el.id + el.className) || el.readOnly || el.disabled) continue;
    const box = t === 'radio' || t === 'checkbox';
    if (t !== 'file' && !vis(el) && !(box && vis(el.closest('label') || el.parentElement))) continue;
    const id = String(n++); el.setAttribute('data-ap', id);
    const w = el.closest('.field,.application-question,[class*=question],fieldset,li,div');
    const req = el.required || el.getAttribute('aria-required') === 'true' || !!(w && /required/i.test(w.className));
    if (box) {
      const key = t + ':' + (el.name || id);
      let g = groups[key];
      if (!g) { g = groups[key] = { ids: [], opts: [], type: t, el, required: false }; out.push(g); }
      g.ids.push(id); g.opts.push(optText(el)); g.required = g.required || req; continue;
    }
    const combo = el.getAttribute('role') === 'combobox';
    const type = t === 'file' ? 'file' : t === 'date' ? 'date' : (el.tagName === 'SELECT' || combo) ? 'select'
      : el.tagName === 'TEXTAREA' ? 'textarea' : 'text';
    const options = el.tagName === 'SELECT' ? [...el.options].map(o => sq(o.text)).filter(x => x && !/^(select|choose|please select|--|—)/i.test(x)) : [];
    out.push({ ids: [id], label: labelOf(el), type, options, required: req, combo });
  }
  return out.map(g => {
    if (g.opts === undefined) { const lab = g.label; return { ...g, label: lab.replace(/\s*[*✱]+\s*/g, ' ').trim(), required: g.required || /[*✱]/.test(lab) }; }
    const single = g.ids.length === 1;
    const lab = single ? (g.opts[0] || groupLabel(g.el)) : groupLabel(g.el);
    return { ids: g.ids, label: lab.replace(/\s*[*✱]+\s*/g, ' ').trim(), required: g.required || /[*✱]/.test(lab),
      type: g.type === 'radio' ? 'radio' : 'checkbox', options: single ? [] : g.opts, combo: false };
  });
}
