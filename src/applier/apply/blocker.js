/* Returns a short reason if a human is needed (login, CAPTCHA challenge, bot wall), else "". */
() => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return s.visibility !== 'hidden' && s.display !== 'none' && r.width >= 150 && r.height >= 50; };
  if (/just a moment|attention required|verify you are human/i.test(document.title)) return 'bot-check page';
  const pw = [...document.querySelectorAll('input[type=password]')].find(e => e.getBoundingClientRect().width > 0);
  if (pw) return 'login required';
  const sel = '.g-recaptcha,.h-captcha,.cf-turnstile,iframe[src*=captcha],iframe[src*=hcaptcha],iframe[src*="challenges.cloudflare"],iframe[title*=captcha i]';
  for (const e of document.querySelectorAll(sel))
    if (!e.closest('.grecaptcha-badge') && e.getAttribute('data-size') !== 'invisible' && vis(e)) return 'CAPTCHA';
  return '';
}
