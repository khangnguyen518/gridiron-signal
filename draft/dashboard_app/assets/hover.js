/* Shows a player's card (GET /player-card) when a name in a table or a tier is hovered, or a tier
   button gets keyboard focus. Left and right arrows change its season. Clicking a name still opens the Player tab, so nothing is hover-only. */
(function () {
  const NAMES = '.links td[data-dash-column=full_name], .tp';
  const cache = new Map();
  let card, timer, current = null, wanted = null;

  function hide() {
    clearTimeout(timer);
    current = wanted = null;
    if (card) card.hidden = true;
  }

  function url(el, year) {
    const value = el.querySelector('.dash-cell-value');
    const name = (el.classList.contains('tp') ? el.title : value ? value.textContent : '').trim();
    if (!name) return null;
    const query = new URLSearchParams({ name });
    if (year) {
      query.set('season', year);
    } else if (el.closest('#ss-table')) {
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

  async function show(el, year) {
    const u = url(el, year);
    if (!u) return;
    wanted = u; // a later key press replaces it
    if (!cache.has(u)) {
      try {
        const r = await fetch(u);
        if (!r.ok && r.status !== 404) return; // try again next time
        cache.set(u, r.ok ? await r.text() : '');
      } catch (e) { return; }
    }
    if (current !== el || wanted !== u || !el.isConnected || !cache.get(u)) return;
    if (!card) {
      card = document.createElement('div');
      card.className = 'peek';
      card.setAttribute('role', 'tooltip');
      document.body.appendChild(card);
    }
    card.innerHTML = cache.get(u);
    if (card.hidden || !year) { // changing the year keeps the card where it is
      card.hidden = false;
      place(el);
    }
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
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') return hide();
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step || !current || !card || card.hidden || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (e.target.matches('input:not([type=radio]):not([type=checkbox]), textarea')) return; // typing
    // Otherwise the arrows would also move the table's cell or the selected position button
    e.preventDefault();
    e.stopImmediatePropagation();
    // Count from the year last asked for, so quick presses add up
    const { season, seasons } = card.firstElementChild.dataset, years = seasons.split(',');
    const from = (wanted && new URLSearchParams(wanted.split('?')[1]).get('season')) || season;
    const next = years[years.indexOf(from) + step];
    if (next) show(current, next);
  }, true);
  document.documentElement.addEventListener('mouseleave', hide);
})();
