(() => {
  const $ = s => document.querySelector(s), post = (u, b, h = {}) => fetch(u, { method: 'POST', body: JSON.stringify(b), headers: h }).then(async r => ({ ok: r.ok, ...(await r.json().catch(() => ({}))) }));
  const pay = $('#pay'), owner = $('#owner');
  if (pay) {
    const W = JSON.parse(pay.dataset.words), msg = $('.msg'), day = s => new Date(s * 1000).toLocaleDateString(document.documentElement.lang === 'hi' ? 'hi-IN' : 'en-IN', { day: 'numeric', month: 'long' });
    const tell = r => { msg.textContent = (W[r.state || r.code] || W.failed).replace('{code}', r.pass || '').replace('{day}', r.until ? day(r.until) : ''); };
    pay.addEventListener('submit', async e => { e.preventDefault(); const utr = $('#utr').value.replace(/\s/g, ''); if (!/^\d{12}$/.test(utr)) { msg.textContent = W.utr; return; } tell(await post('/api/pass', { utr, ref: pay.dataset.ref }).catch(() => ({}))); });
    $('#use').addEventListener('click', async () => tell(await post('/api/pass', { code: $('#code').value.trim().toLowerCase() }).catch(() => ({}))));
  }
  if (owner) {
    const list = $('.orders'), msg = $('.msg');
    const show = async body => {
      const r = await post('/api/owner', body, { 'X-Owner-Key': $('#key').value }); if (!r.ok) { msg.textContent = r.code === 'key' ? 'That key is not right.' : 'Could not load. Try again.'; return; }
      msg.textContent = r.orders.length ? '' : 'No payments yet.'; list.replaceChildren(...r.orders.map(o => {
        const li = document.createElement('li'), p = document.createElement('p'); p.textContent = `₹${o.price} · UPI reference ${o.utr} · note ${o.ref} · ${new Date(o.made * 1000).toLocaleString('en-IN')} · ${{ new: 'waiting for you', paid: 'confirmed', refused: 'refused' }[o.state]}`; li.append(p);
        for (const [ok, label] of [[true, 'Money received'], [false, 'Not received']]) if (o.state === 'new' || (o.state === 'paid') !== ok) { const b = document.createElement('button'); b.type = 'button'; b.className = ok ? 'btn' : 'again'; b.textContent = label; b.addEventListener('click', () => show({ code: o.code, ok })); li.append(b); }
        return li;
      }));
    };
    owner.addEventListener('submit', e => { e.preventDefault(); show({}); });
  }
})();
