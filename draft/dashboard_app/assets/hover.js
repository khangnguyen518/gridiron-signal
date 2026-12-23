/* Shows a player's card (GET /player-card) when a name in a table or a tier is hovered, or a tier
   button gets keyboard focus. Clicking a name still opens the Player tab, so nothing is hover-only. */
(function () {
  const NAMES = '.links td[data-dash-column=full_name], .tp';
  const cache = new Map();
  let card, timer, current = null;

  function hide() {
    clearTimeout(timer);
    current = null;
    if (card) card.hidden = true;
  }

  function url(el) {
    const value = el.querySelector('.dash-cell-value');
    const name = (el.classList.contains('tp') ? el.title : value ? value.textContent : '').trim();
    if (!name) return null;
    const query = new URLSearchParams({ name });
    if (el.closest('#ss-table')) {
      // Season stats shows one season, so its card does too
      const box = document.getElementById('ss-season-dropdown');
      const season = box && box.textContent.match(/\d{4}/);
      if (season) query.set('season', season[0]);
    }
    return '/player-card?' + query;
  }

  function place(el) {
    const at = el.getBoundingClientRect(), gap = 10;
    const w = card.offsetWidth, h = card.offsetHeight;
    // In a table, start right after the name. In a tier, clear the whole button, points included
    const text = el.querySelector('.dash-cell-value') || el;
    let x = Math.min(text.getBoundingClientRect().right, at.right) + gap;
    let y = at.top - 12;
    if (x + w > innerWidth - gap) { // no room beside the name: go under it, or over it near the bottom
      x = Math.max(gap, Math.min(at.left, innerWidth - w - gap));
      y = at.bottom + 4 + h > innerHeight - gap ? at.top - h - 4 : at.bottom + 4;
    }
    card.style.left = x + 'px';
    card.style.top = Math.max(gap, Math.min(y, innerHeight - h - gap)) + 'px';
  }

  async function show(el) {
    const u = url(el);
    if (!u) return;
    if (!cache.has(u)) {
      try {
        const r = await fetch(u);
        if (!r.ok && r.status !== 404) return; // try again next time
        cache.set(u, r.ok ? await r.text() : '');
      } catch (e) { return; }
    }
    if (current !== el || !el.isConnected || !cache.get(u)) return;
    if (!card) {
      card = document.createElement('div');
      card.className = 'peek';
      card.setAttribute('role', 'tooltip');
      document.body.appendChild(card);
    }
    card.innerHTML = cache.get(u);
    card.hidden = false;
    place(el);
  }

  function enter(el, wait) {
    if (el === current) return;
    hide();
    current = el;
    timer = setTimeout(() => show(el), wait);
  }

  document.addEventListener('mouseover', (e) => {
    if (!matchMedia('(hover: hover)').matches) return;
    const el = e.target.closest && e.target.closest(NAMES);
    if (el) enter(el, 250); else if (current) hide();
  });
  document.addEventListener('focusin', (e) => {
    if (e.target.matches('.tp:focus-visible')) enter(e.target, 250);
  });
  document.addEventListener('focusout', hide);
  document.addEventListener('scroll', hide, true);
  document.addEventListener('click', hide, true);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
  document.documentElement.addEventListener('mouseleave', hide);
})();
