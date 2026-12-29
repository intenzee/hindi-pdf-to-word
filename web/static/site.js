(() => {
  const W = JSON.parse(document.getElementById('words').textContent), $ = (s, r = document) => r.querySelector(s);
  const say = (t, o = {}) => t.replace(/\{(\w+)\}/g, (_, k) => o[k] ?? '');
  const pdf = $('#pdf'), text = $('#text');
  const totals = () => fetch('/api/visit', { method: 'POST', body: '{}' }).then(r => r.json()).then(t => {
    if (!(t.visitors > 0)) return;
    for (const k of ['visitors', 'documents']) $('#' + k).textContent = t[k].toLocaleString('en-IN');
    $('.tally').hidden = false;
  }).catch(() => {});
  totals();
  if (pdf) {
    const drop = $('.drop', pdf), input = $('#file'), state = $('.state', pdf), msg = $('.msg', pdf), work = $('.work', pdf), notes = $('.notes', pdf), save = $('.save', pdf), again = $('.again', pdf), left = $('#left'), rules = left.textContent;
    let link, running = false;
    let mine = false;  // a bought pass
    const count = n => { left.textContent = mine ? say(W.paid, { n }) : n > 0 ? rules + ' ' + say(W.left, { n }) + (W.left.endsWith('today') ? '.' : '।') : W.none; };
    const show = (t, bad) => { drop.hidden = true; state.hidden = false; state.classList.toggle('bad', !!bad); msg.textContent = t; };
    const reset = () => { drop.hidden = false; state.hidden = true; input.value = ''; input.focus(); };
    const fail = (code, o) => { work.hidden = true; again.hidden = false; show(say(W.err[code] || W.err.failed, o), true); };
    const shrink = async f => {  // phone photos are larger than the upload limit and sharper than the reader needs
      if (!/^image\//.test(f.type)) return f;
      try {
        const b = await createImageBitmap(f, { imageOrientation: 'from-image' }), k = Math.min(1, 3200 / Math.max(b.width, b.height)), c = document.createElement('canvas'), x = c.getContext('2d');
        c.width = Math.round(b.width * k); c.height = Math.round(b.height * k); x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); x.drawImage(b, 0, 0, c.width, c.height); b.close();
        const small = await new Promise(done => c.toBlob(done, 'image/jpeg', .88)); return small && small.size < f.size || k < 1 ? new File([small], f.name, { type: 'image/jpeg' }) : f;
      } catch { return f; }
    };
    const whole = async r => {  // the server says something every 4 seconds; 25 quiet seconds mean the connection is lost
      const from = r.body.getReader(), parts = []; let size = 0;
      for (;;) {
        let t; const quiet = new Promise((_, no) => { t = setTimeout(() => no(new Error('quiet')), 25000); });
        let got; try { got = await Promise.race([from.read(), quiet]); } catch (e) { from.cancel().catch(() => {}); throw e; } finally { clearTimeout(t); }
        if (got.done) break; parts.push(got.value); size += got.value.length;
      }
      const all = new Uint8Array(size); let at = 0; for (const p of parts) { all.set(p, at); at += p.length; } return all;
    };
    const send = async f => {
      if (!f || running) return;
      running = true; f = await shrink(f); notes.replaceChildren(); save.hidden = again.hidden = true; if (link) URL.revokeObjectURL(link);
      if (f.size > pdf.dataset.mb * 1048576) { running = false; return fail('too_big', { mb: pdf.dataset.mb }); }
      show(say(W.working, { f: f.name })); work.hidden = false; const slow = setTimeout(() => { msg.textContent = W.slow; }, 6000);
      try {
        const body = new FormData(); body.append('file', f);
        const r = await fetch('/api/stream', { method: 'POST', body });
        if (!r.ok) { const e = await r.json().catch(() => ({ code: r.status === 413 ? 'too_big' : 'failed' })); fail(e.code, { mb: pdf.dataset.mb, ...e }); return; }
        const all = await whole(r), end = all.indexOf(10), e = JSON.parse(new TextDecoder().decode(all.subarray(0, end)));  // spaces, one line of JSON, the file
        fetch('/api/left').catch(() => {});  // lets the browser carry today's count
        if (e.status !== 200) { fail(e.code, { mb: pdf.dataset.mb, ...e }); if (e.code === 'limit') count(0); return; }
        const i = e.report; link = URL.createObjectURL(new Blob([all.subarray(end + 1)], { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }));
        clearTimeout(slow); work.hidden = true; show(W.done);
        const add = t => { const li = document.createElement('li'); li.textContent = t; notes.append(li); };
        if (i.fixed) add(say(W.fixed, { n: i.fixed, p: i.pages })); if (i.read.length) add(say(W.read, { l: i.read.join(', ') })); if (i.mended.length) add(say(W.mended, { l: i.mended.join(', ') })); if (!i.fixed && !i.read.length && !i.mended.length) add(W.plain);
        const kept = i.warnings.flatMap(w => w.pages).sort((a, b) => a - b); if (kept.length) add(say(W.kept, { l: kept.join(', ') }));
        save.href = link; save.download = f.name.replace(/\.(pdf|jpe?g|png|webp)$/i, '') + '.docx'; save.textContent = W.save; save.hidden = again.hidden = false; save.focus(); count(i.left); totals();
      } catch { fail('network'); } finally { running = false; clearTimeout(slow); }
    };
    input.addEventListener('change', () => send(input.files[0])); again.addEventListener('click', reset); pdf.addEventListener('submit', e => e.preventDefault());
    for (const t of ['dragover', 'drop']) document.addEventListener(t, e => e.preventDefault());
    pdf.addEventListener('dragover', () => drop.classList.add('over')); pdf.addEventListener('dragleave', () => drop.classList.remove('over'));
    pdf.addEventListener('drop', e => { drop.classList.remove('over'); send(e.dataTransfer.files[0]); });
    const want = $('#want'); if (want) want.addEventListener('click', () => { want.disabled = true; fetch('/api/want', { method: 'POST', body: '{}' }).then(r => { if (!r.ok) throw 0; want.textContent = W.wanted; }).catch(() => { want.disabled = false; }); });
    fetch('/api/left').then(r => r.json()).then(d => { mine = !!d.pass; count(d.left); }).catch(() => {});
  }
  if (text) {
    const from = $('#in'), to = $('#outt'), note = $('.msg', text); let t, n = 0;
    from.addEventListener('input', () => { clearTimeout(t); t = setTimeout(async () => {
      const me = ++n; note.textContent = '';
      try { const r = await fetch('/api/text', { method: 'POST', body: JSON.stringify({ text: from.value, to: text.dataset.to }) }), d = await r.json(); if (me === n) { if (r.ok) to.value = d.text; else note.textContent = W.err[d.code]; } }
      catch { if (me === n) note.textContent = W.err.network; }
    }, 200); });
    $('.copy', text).addEventListener('click', async () => { if (!to.value) return; try { await navigator.clipboard.writeText(to.value); } catch { to.select(); document.execCommand('copy'); } note.textContent = W.copied; });
  }
})();
