(() => {
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const url = p => String(p).split('/').map(encodeURIComponent).join('/');
const HTML = document.documentElement;
let frozen = false;

/* ---------- theme ---------- */
const setTheme = (t, keep) => { HTML.dataset.theme = t; $('#theme-label').textContent = t === 'dark' ? 'Dark' : 'Light'; if (!keep && !frozen) { try { localStorage.setItem('canon-hub-theme', t); } catch (e) {} } };
setTheme(HTML.dataset.theme, true);
$('#theme-btn').onclick = () => setTheme(HTML.dataset.theme === 'dark' ? 'light' : 'dark');

const D = window.CANON_HUB;
if (!D || !Array.isArray(D.rounds) || !D.rounds.length) { document.body.classList.add('bare'); return; }
$('#brand-t').textContent = D.product;
document.title = 'Canon hub \u00b7 ' + D.product;

/* ---------- data ---------- */
const ROUNDS = D.rounds, NEW = ROUNDS[ROUNDS.length - 1], CUR = NEW.n;
const STAT = {open:'Open', approved:'Approved', declined:'Turned down'};
const R = {love:{l:'Love',i:'\u2665',k:'1'}, like:{l:'Like',i:'\u2191',k:'2'}, mixed:{l:'Mixed',i:'\u2248',k:'3'}, dislike:{l:'Dislike',i:'\u2193',k:'4'}};
const ABOUT = ['Idea','Layout','Type','Colour','Imagery','Motion','Tone'];
const CALL = {again:['Fix it', 'Another round: its builder fixes every problem, then it is checked again.', 'Another round'], drop:['Drop it', 'It leaves the hub. Its rough stays.', 'Drop it'], other:['Replace it', 'Have another rough or mix built in its place.', 'Build something else in its place']};
const MONTHS = ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'];
const day = d => { const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d); return m ? (+m[3]) + ' ' + MONTHS[+m[2] - 1] : d; };
const label = id => { const s = String(id).replace(/[-_]+/g, ' '); return s[0].toUpperCase() + s.slice(1); };
const hash = s => { let h = 5381; for (const c of String(s)) h = ((h * 33) ^ c.codePointAt(0)) >>> 0; return h.toString(36); };
const draftHash = () => NEW.draft ? hash(NEW.draft.text) : '';
const changeHash = () => NEW.change ? hash([NEW.change.part, NEW.change.now || '', NEW.change.would || '', JSON.stringify(NEW.change.art || []), NEW.change.as_built ? 'built' : ''].join('\u0001')) : '';
const KINDS = ['surfaces', 'brief', 'references', 'roughs', 'designs'];
const stagesOf = rd => rd.change ? ['change'] : rd.kind === 'Canon' ? ['canon'] : [...KINDS.filter(k => rd[k]), 'canon'];
const isLocked = (rd, id) => id === 'canon' && !rd.draft;
const present = rd => stagesOf(rd).filter(id => !isLocked(rd, id));
const STAGE = {surfaces:['Surfaces', 'As built'], brief:['Brief', 'What I understood'], references:['References', 'Real work, viewed'], roughs:['Roughs', 'First screens'], designs:['Designs', 'Your picks, built'], canon:['Draft canon', 'Read it, approve it'], change:['Change', 'Your decision']};

/* ---------- state (kept in this browser only, survives reloads) ---------- */
const fresh = () => ({view:null, round:CUR, refs:{}, brief:{}, roughs:{}, picks:[], dreact:{}, marks:[], chosen:null, nr:{}, surf:{}, cnotes:{}, approve:false, decision:null, cnote:'', dh:'', ch:''});
const freshU = () => ({ref:0, shot:0, rough:null, dsel:null, vers:{}, dpage:0, dstate:'look', dmotion:null, marking:false, cdev:0, cstate:'look', cmp:'draft', sec:null, limit:null, sideFor:null, sideTop:0});
const KEY = 'canon-hub:' + location.pathname + ':round-' + CUR;
const BLANK = fresh();
let S = fresh(), U = freshU();
try { Object.assign(S, JSON.parse(localStorage.getItem(KEY) || '{}')); } catch (e) {}
if (S.dh !== draftHash()) { S.approve = false; S.cnotes = {}; }
if (S.ch !== changeHash()) { S.decision = null; S.cnote = ''; }
S.dh = draftHash(); S.ch = changeHash();
const names = (l, k = 'name') => (l || []).map(x => x[k]);
S.picks = (S.picks || []).filter(p => names(NEW.roughs).includes(p)).slice(0, 3);
const plain = o => !!o && typeof o === 'object' && !Array.isArray(o);
if (!plain(S.brief)) S.brief = {};
if (!plain(S.cnotes)) S.cnotes = {};
for (const h of Object.keys(S.brief)) {
  let n = S.brief[h];
  if (typeof n === 'string') { const m = /^(Correct|Add): */.exec(n); n = {k: m ? m[1] : 'Correct', t: m ? n.slice(m[0].length) : n}; }
  if (plain(n) && (n.k === 'Correct' || n.k === 'Add') && typeof n.t === 'string' && n.t.trim()) S.brief[h] = {k: n.k, t: n.t}; else delete S.brief[h];
}
for (const h of Object.keys(S.cnotes)) if (typeof S.cnotes[h] !== 'string' || !S.cnotes[h].trim()) delete S.cnotes[h];
if (!ROUNDS.some(r => r.n === S.round)) S.round = CUR;
const home = rd => present(rd)[present(rd).length - 1];
if (!stagesOf(ROUNDS.find(r => r.n === S.round)).includes(S.view)) S.view = home(ROUNDS.find(r => r.n === S.round));
let UNDO = null, CLEAN = '';
const cleanOf = s => JSON.stringify({...s, view: undefined, round: undefined});
const save = () => { if (frozen) return; if (UNDO !== null && cleanOf(S) !== CLEAN) UNDO = null; try { localStorage.setItem(KEY, JSON.stringify(S)); } catch (e) {} };
const RD = () => ROUNDS.find(r => r.n === S.round);
const ro = () => S.round !== CUR;
const X = () => ro() ? BLANK : S;

/* ---------- text helpers ---------- */
const has = r => r && (r.r || (r.note && r.note.trim()) || (r.about && r.about.length));
function inline(s) {
  let p = String(s).split('`'); if (p.length % 2 === 0) p = [...p.slice(0, -2), p.slice(-2).join('`')];
  return p.map((t, i) => i % 2 ? '<code>' + esc(t) + '</code>' : esc(t).replace(/\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')).join('');
}
function blocks(lines) {
  let out = '', list = false;
  const close = () => { if (list) { out += '</ul>'; list = false; } };
  for (const raw of lines) {
    const l = raw.trimEnd(); let m;
    if ((m = /^(#{1,6})\s+(.*)$/.exec(l))) { close(); out += m[1].length === 1 ? '<div class="doc-title">' + inline(m[2]) + '</div>' : '<h4>' + inline(m[2]) + '</h4>'; }
    else if ((m = /^\s*[-*]\s+(.*)$/.exec(l))) { if (!list) { out += '<ul>'; list = true; } out += '<li>' + inline(m[1]) + '</li>'; }
    else if (!l.trim()) close();
    else { close(); out += '<p>' + inline(l) + '</p>'; }
  }
  close(); return out;
}
function briefText(lines) {
  let out = '', list = false;
  for (const t of lines) { const b = /^-\s+(.*)$/.exec(t); if (b) { if (!list) { out += '<ul>'; list = true; } out += '<li>' + inline(b[1]) + '</li>'; } else { if (list) { out += '</ul>'; list = false; } out += '<p>' + inline(t) + '</p>'; } }
  return out + (list ? '</ul>' : '');
}
function draftParts(text) {
  const pre = [], secs = []; let cur = null;
  for (const line of String(text).split(/\r?\n/)) { const m = /^##\s+(.*)$/.exec(line); if (m) { cur = {h:m[1].trim(), lines:[]}; secs.push(cur); } else (cur ? cur.lines : pre).push(line); }
  return {pre, secs};
}

/* ---------- rail ---------- */
const said = n => (typeof n === 'string' ? n : n && typeof n.t === 'string' ? n.t : '').trim();
const notes = o => Object.values(o).filter(said).length;
function badge(id, rd) {
  if (id === 'surfaces') return S.surf.call ? (S.surf.call === 'consolidate' ? 'consolidate' : 'new look') : rd.surfaces.differences.length + '';
  if (id === 'brief') { const n = notes(S.brief); return n ? n + ' note' + (n > 1 ? 's' : '') : ''; }
  if (id === 'references') return rd.references.filter(x => has(S.refs[x.name])).length + ' / ' + rd.references.length;
  if (id === 'roughs') return S.picks.length ? S.picks.length + ' picked' : rd.roughs.length + '';
  if (id === 'designs') return S.marks.length ? S.marks.length + (S.marks.length === 1 ? ' mark' : ' marks') : groups(rd).length + '';
  if (id === 'canon') { const n = notes(S.cnotes); return S.approve ? 'approve' : (n ? n + ' noted' : ''); }
  if (id === 'change') return S.decision ? (S.decision === 'approve' ? 'approve' : 'turn down') : '';
  return '';
}
function sub(id, rd) { return id === 'roughs' ? rd.roughs.length + ' first screens' : id === 'canon' && isLocked(rd, id) ? 'Unlocks when you choose' : STAGE[id][1]; }
function rail() {
  const rd = RD(), r_o = ro(), list = stagesOf(rd), cur = present(rd).indexOf(S.view);
  let h = r_o ? `<button class="stage back" data-round="${CUR}"><span class="stage-n"><svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M10 4L6 8l4 4"/></svg></span><span class="stage-t">Back to round ${CUR}<span class="stage-s">The open round</span></span></button>` : '';
  h += `<div class="rail-h round-h">Round ${rd.n} \u00b7 ${esc(rd.kind)}</div><div class="round-stat"><span class="rstat ${rd.status}">${STAT[rd.status]}</span></div>` + list.map((id, i) => {
    const lk = isLocked(rd, id), done = rd.status === 'approved' ? true : !lk && present(rd).indexOf(id) < cur;
    return `<button class="stage ${S.view === id ? 'on' : ''} ${lk ? 'locked' : ''} ${done ? 'done' : ''}" data-go="${id}" ${lk ? 'aria-disabled="true"' : ''}>
      <span class="stage-n">${done ? '\u2713' : i + 1}</span><span class="stage-t">${STAGE[id][0]}<span class="stage-s">${sub(id, rd)}</span></span><span class="stage-badge">${r_o ? '' : badge(id, rd)}</span></button>`;
  }).join('');
  const others = ROUNDS.filter(r => r.n !== rd.n && r.n !== CUR).reverse();
  if (others.length) h += `<div class="rail-h" style="margin-top:22px">${r_o ? 'Other rounds' : 'Earlier rounds'}</div>` + others.map(r =>
    `<button class="round" data-round="${r.n}"><span class="round-n">${r.n}</span><span class="stage-t">${esc(r.kind)}<span class="stage-s">${esc(day(r.date))} \u00b7 ${STAT[r.status]}</span></span></button>`).join('');
  h += `<div class="rail-foot"><b>Nothing here is sent anywhere.</b> Your reactions stay in this browser until you copy them into chat.</div>`;
  const keep = ($('#rail .rail-in') || {}).scrollTop || 0; $('#rail').innerHTML = '<div class="rail-in">' + h + '</div>'; $('#rail .rail-in').scrollTop = keep;
  $('#crumb').innerHTML = `Round ${rd.n} \u00b7 ${esc(rd.kind)} <span>\u203a</span> <b>${STAGE[S.view][0]}</b>${r_o ? '<span class="ro-tag">Read only</span>' : ''}`;
}
$('#rail').onclick = e => {
  const rb = e.target.closest('[data-round]');
  if (rb) { openRound(+rb.dataset.round); return; }
  const b = e.target.closest('[data-go]'); if (!b || b.classList.contains('locked')) return; go(b.dataset.go);
};
function openRound(n) { S.round = n; U = freshU(); const rd = RD(); if (!present(rd).includes(S.view)) S.view = home(rd); save(); render(); }
function go(v) { S.view = v; U.rough = null; U.marking = false; save(); render(); $('#main').scrollTop = 0; }

/* ---------- reaction widgets ---------- */
function reactBlock(r, ph) {
  r = r || {};
  return `<div><div class="lbl">Your reaction <span>1\u20134</span></div><div class="react">${Object.entries(R).map(([k, v]) =>
    `<button data-r="${k}" class="${r.r === k ? 'on' : ''}" aria-pressed="${r.r === k}"><span class="ico">${v.i}</span>${v.l}</button>`).join('')}</div></div>
  <div><div class="lbl">What is it about? <span>pick any</span></div><div class="chips">${ABOUT.map(a =>
    `<button class="chip ${(r.about || []).includes(a) ? 'on' : ''}" data-a="${a}">${a}</button>`).join('')}</div></div>
  <div><div class="lbl">Say more <span>N</span></div><textarea class="note" data-note placeholder="${esc(ph)}">${esc(r.note || '')}</textarea></div>`;
}
function wireReact(root, get, set) {
  $$('[data-r]', root).forEach(b => b.onclick = () => { const r = get(); r.r = r.r === b.dataset.r ? null : b.dataset.r; set(r); });
  $$('[data-a]', root).forEach(b => b.onclick = () => { const r = get(); r.about = r.about || []; const a = b.dataset.a; r.about = r.about.includes(a) ? r.about.filter(x => x !== a) : [...r.about, a]; set(r); });
  const t = $('[data-note]', root); if (t) t.oninput = () => { const r = get(); r.note = t.value; set(r, true); };
}
const frame = (r, extra = '') => { const q = r.width / r.height; return `style="aspect-ratio:${r.width}/${r.height};width:min(100%,calc(62vh * ${q.toFixed(4)}))${extra}"`; };

/* ---------- surfaces ---------- */
function vSurfaces(rd) {
  const sf = rd.surfaces, c = X().surf;
  return `<section class="view"><div class="view-h"><div><div class="kicker">Adoption \u00b7 your built surfaces</div><h1>Make these one look?</h1>
  <p class="lede">Your built surfaces share no look, and no design system holds them. Each is labelled with its path.</p></div>
  <div class="counter"><b>${sf.differences.length}</b> differences</div></div>
  <div class="focus"><div class="stage-view"><div class="frame auto" id="frame"><img src="${url(sf.image)}" alt="Your built surfaces side by side"></div>
   <div class="viewer-foot"><span>One image \u00b7 your built surfaces side by side</span><button class="zoom" data-zoom>Full size \u2197</button></div></div>
   <aside class="side" id="side"><div><div class="kicker">What differs</div><h2 style="font-size:17px">${sf.differences.length} difference${sf.differences.length === 1 ? '' : 's'}</h2></div>
    <ol class="probs">${sf.differences.map((t, i) => `<li><b>${i + 1}</b><div><p>${esc(t)}</p></div></li>`).join('')}</ol>
   <div><div class="lbl">Your decision</div><div class="decide"><button class="btn ${c.call === 'consolidate' ? 'primary' : ''}" data-sv="consolidate">Consolidate on ${esc(sf.strongest)}</button><button class="btn no ${c.call === 'redirect' ? 'on' : ''}" data-sv="redirect">New direction</button></div>
   <p class="hint"><b>Why ${esc(sf.strongest)}:</b> ${esc(sf.why)}</p>
   <textarea class="note" data-svnote rows="2" placeholder="Anything to keep from the others?">${esc(c.note || '')}</textarea></div></aside></div></section>`;
}
function afterSurfaces(rd) {
  $$('[data-sv]').forEach(b => b.onclick = () => { S.surf.call = S.surf.call === b.dataset.sv ? null : b.dataset.sv; save(); render(); });
  const t = $('[data-svnote]'); t.oninput = () => { S.surf.note = t.value; save(); tray(); rail(); };
  $('[data-zoom]').onclick = () => lightbox(`<img src="${url(rd.surfaces.image)}" alt="">`);
}

/* ---------- brief ---------- */
function vBrief(rd) {
  const x = X();
  return `<section class="view"><div class="view-h"><div><div class="kicker">Brief \u00b7 what I understood</div><h1>Correct anything that's wrong or missing.</h1>
  <p class="lede">Each part takes a note. Hover a card and choose <b>Correct</b> or <b>Add</b>. Your notes join the copy for chat.</p></div></div>
  <div class="brief">${rd.brief.map((b, i) => { const n = x.brief[b.heading]; return `<article class="card ${b.wide ? 'wide' : ''} ${said(n) ? 'has' : ''} ${n ? 'open' : ''}" data-b="${i}">
    <h3>${esc(b.heading)}</h3>${briefText(b.text)}<div class="card-act">${['Correct', 'Add'].map(k => `<button class="mini ${n && n.k === k ? 'on' : ''}" data-bn="${k}" aria-pressed="${!!n && n.k === k}">${k}</button>`).join('')}</div>
    ${n ? `<div class="note-wrap"><textarea class="note" data-bt="${i}" placeholder="What should it say?">${esc(n.t)}</textarea><div class="note-foot"><button class="link" data-bx="${i}">Cancel</button></div></div>` : ''}</article>`; }).join('')}</div></section>`;
}
function afterBrief(rd) {
  $$('[data-bn]').forEach(b => b.onclick = () => {
    const i = +b.closest('[data-b]').dataset.b, h = rd.brief[i].heading, K = b.dataset.bn, n = S.brief[h];
    if (n && n.k === K && !said(n)) { delete S.brief[h]; save(); render(); $(`[data-b="${i}"] [data-bn="${K}"]`).focus(); return; }
    if (n) n.k = K; else S.brief[h] = {k: K, t: ''};
    save(); render(); const t = $(`[data-bt="${i}"]`); t.focus(); t.setSelectionRange(t.value.length, t.value.length);
  });
  $$('[data-bx]').forEach(b => b.onclick = () => { const i = +b.dataset.bx, n = S.brief[rd.brief[i].heading]; delete S.brief[rd.brief[i].heading]; save(); render(); $(`[data-b="${i}"] [data-bn="${n.k}"]`).focus(); });
  $$('[data-bt]').forEach(t => t.oninput = () => { S.brief[rd.brief[+t.dataset.bt].heading].t = t.value; t.closest('.card').classList.toggle('has', !!t.value.trim()); save(); tray(); rail(); });
}

/* ---------- references ---------- */
function vReferences(rd) {
  const refs = rd.references, x = X(); U.ref = Math.min(U.ref, refs.length - 1);
  const ref = refs[U.ref], r = x.refs[ref.name] || {}; U.shot = Math.min(U.shot, ref.screens.length - 1);
  const done = refs.filter(q => has(x.refs[q.name])).length;
  return `<section class="view refs">
  <div class="view-h"><div><div class="kicker">References \u00b7 real work, viewed</div><h1>What draws you, and what puts you off?</h1>
  <p class="lede">Step through each with \u2190 \u2192. React with a tap, say what it's about, and add a few words if you like. Nothing is required.</p></div>
  <div class="view-side"><div class="counter"><b>${done}</b> of ${refs.length} reacted</div><div class="step-nav"><button class="btn" data-step="-1">\u2190 Previous</button><button class="btn primary" data-step="1">Next <kbd>\u2192</kbd></button></div></div></div>
  <div class="strip" role="tablist" style="grid-template-columns:repeat(${Math.max(9, refs.length)},minmax(0,1fr))">${refs.map((q, i) => { const rr = x.refs[q.name] || {};
    const dot = rr.r ? rr.r : (has(rr) ? 'note' : '');
    return `<button class="thumb ${i === U.ref ? 'on' : ''}" data-ref="${i}" role="tab" aria-selected="${i === U.ref}"><img src="${url(q.screens[0])}" alt=""><span class="thumb-t"><span class="thumb-n">${String(i + 1).padStart(2, '0')}</span><span>${esc(q.name)}</span><i class="rdot ${dot}"></i></span></button>`; }).join('')}</div>
  <div class="focus">
    <div class="stage-view">
      <div class="frame" id="frame"><img src="${url(ref.screens[U.shot])}" alt="${esc(ref.name)}, screen ${U.shot + 1}"></div>
      <button class="nav-arrow l" data-step="-1" aria-label="Previous reference">\u2190</button><button class="nav-arrow r" data-step="1" aria-label="Next reference">\u2192</button>
      <div class="viewer-foot"><div class="pager">${ref.screens.map((s, i) => `<button class="${i === U.shot ? 'on' : ''}" data-shot="${i}" aria-label="Screen ${i + 1}"></button>`).join('')}
      <span style="margin-left:8px">Screen ${U.shot + 1} of ${ref.screens.length}</span></div>
      <button class="zoom" data-zoom>Full size \u2197</button></div>
    </div>
    <aside class="side" id="side">
      <div><div class="kicker">Reference ${String(U.ref + 1).padStart(2, '0')}</div><h2>${esc(ref.name)}</h2></div>
      <dl class="meta"><dt>Maker</dt><dd>${esc(ref.maker)}</dd><dt>Medium</dt><dd>${esc(ref.medium)}</dd><dt>Link</dt><dd><a href="${esc(ref.url)}" target="_blank" rel="noopener">${esc(ref.url.replace(/^https?:\/\/(www\.)?/, '').replace(/\/$/, ''))} \u2197</a></dd></dl>
      ${reactBlock(r, 'What about it draws you in, or puts you off?')}
    </aside>
  </div></section>`;
}
function afterReferences(rd) {
  const refs = rd.references, name = refs[U.ref].name;
  $$('[data-ref]').forEach(b => b.onclick = () => { U.ref = +b.dataset.ref; U.shot = 0; render(); });
  $$('[data-step]').forEach(b => b.onclick = () => stepRef(+b.dataset.step));
  $$('[data-shot]').forEach(b => b.onclick = () => setShot(+b.dataset.shot));
  $('[data-zoom]').onclick = () => lightbox(`<img src="${url(refs[U.ref].screens[U.shot])}" alt="">`);
  wireReact($('#side'), () => S.refs[name] || (S.refs[name] = {}), (r, quiet) => { S.refs[name] = r; save(); quiet ? (tray(), rail(), strip()) : render(); });
}
function strip() {
  const rd = RD();
  $$('.thumb').forEach((t, i) => { const rr = S.refs[rd.references[i].name] || {}; $('.rdot', t).className = 'rdot ' + (rr.r || (has(rr) ? 'note' : '')); });
  const c = $('.counter b'); if (c) c.textContent = rd.references.filter(q => has(S.refs[q.name])).length;
}
function stepRef(d) { const n = RD().references.length; U.ref = (U.ref + d + n) % n; U.shot = 0; render(); }
function setShot(i) { if (i < 0 || i >= RD().references[U.ref].screens.length) return; U.shot = i; render(); }

/* ---------- roughs ---------- */
const art = r => `<div class="art"><iframe src="${url(r.page)}" title="${esc(r.name)}" tabindex="-1"></iframe></div>`;
const fitOne = a => { const p = a.parentElement; if (p.clientWidth) a.style.transform = `scale(${p.clientWidth / 1440}, ${p.clientHeight / 900})`; };
const rob = new ResizeObserver(es => es.forEach(e => { const a = $(':scope > .art', e.target); if (a) fitOne(a); }));
function fitArt() { $$('.art').forEach(a => { fitOne(a); rob.observe(a.parentElement); }); }
addEventListener('resize', () => { fitArt(); cueSide(); cueSegs(); if (S.view === 'designs') sizeDevice(); if (S.view === 'change') { cueCards(); fitPair(); } });
const LIMIT = '<span class="limit" role="status">Three is the limit. Unpick one to pick this.</span>';
function vRoughs(rd) {
  const x = X();
  return `<section class="view"><div class="view-h"><div><div class="kicker">Roughs \u00b7 ${rd.roughs.length} first screens</div><h1>Pick two or three to build in full.</h1>
  <p class="lede">Open one to see it live and react to its character. Each passed a fresh art director's trace and a fresh judge before it reached you.</p></div>
  <div class="counter">Picked <b>${x.picks.length}</b> of 3</div></div>
  <div class="wall">${rd.roughs.map((r, i) => { const rr = x.roughs[r.name] || {}; const p = x.picks.includes(r.name);
    return `<article class="rough ${p ? 'picked' : ''}"><button class="rough-shot" data-open="${i}" aria-label="Open ${esc(r.name)}">${art(r)}</button>
     <div class="rough-body"><div class="rough-name">${esc(r.name)}<i class="rdot ${rr.r || (has(rr) ? 'note' : '')}" style="margin-left:auto"></i></div><div class="rough-char">${esc(r.character)}</div>
    <div class="rough-foot">${U.limit === r.name ? LIMIT : ''}<button class="pick" data-pick="${i}">${p ? '\u2713 Picked' : 'Pick'}</button></div></div></article>`; }).join('')}</div>
  </section>`;
}
function roughFocus(rd) {
  const x = X(), r = rd.roughs[U.rough], rr = x.roughs[r.name] || {}, p = x.picks.includes(r.name);
  return `<div class="overlay" data-close>
  <div class="focus" style="max-width:1400px;width:100%;margin:auto" onclick="event.stopPropagation()">
   <div class="stage-view"><div class="frame" style="background:#fff">${art(r)}</div>
   <div class="kicker" style="margin-top:12px;color:var(--faint)">${U.rough + 1} of ${rd.roughs.length}</div>
    <button class="nav-arrow l" data-rstep="-1" style="opacity:1">\u2190</button><button class="nav-arrow r" data-rstep="1" style="opacity:1">\u2192</button>
   <div class="viewer-foot"><span>Live page \u00b7 first screen</span><button class="zoom" data-close>Close <kbd>Esc</kbd></button></div></div>
   <aside class="side" id="side"><div><div class="kicker">Rough</div><h2>${esc(r.name)}</h2></div>
    <p style="margin:0;color:var(--muted);font-size:13.5px">${esc(r.thesis)}</p>
    <p style="margin:0;font-size:13.5px"><span style="color:var(--faint)">Character:</span> ${esc(r.character)}</p>
    <button class="btn ${p ? 'primary' : ''}" data-pick="${U.rough}">${p ? '\u2713 Picked' : 'Pick this rough'} <kbd>P</kbd></button>${U.limit === r.name ? LIMIT : ''}
    ${reactBlock(rr, 'Anything about it, in your words')}
    ${p ? `<div><div class="lbl">What feels right about its character?</div><textarea class="note" data-cr placeholder="How it treats the person using it, apart from its look">${esc(rr.right || '')}</textarea></div>
    <div><div class="lbl">What feels off?</div><textarea class="note" data-co>${esc(rr.off || '')}</textarea></div>` : ''}
   </aside></div></div>`;
}
function afterRoughs(rd) {
  $('#layer').innerHTML = U.rough !== null ? roughFocus(rd) : '';
  $$('[data-open]').forEach(b => b.onclick = () => { U.rough = +b.dataset.open; render(); });
  $$('[data-pick]').forEach(b => b.onclick = e => { e.stopPropagation(); togglePick(+b.dataset.pick); });
  $$('[data-close]').forEach(b => b.onclick = e => { if (e.target === b || b.tagName === 'BUTTON') { U.rough = null; render(); } });
  $$('[data-rstep]').forEach(b => b.onclick = () => stepRough(+b.dataset.rstep));
  if (U.rough !== null) {
    const name = rd.roughs[U.rough].name, side = $('#side');
    wireReact(side, () => S.roughs[name] || (S.roughs[name] = {}), (r, quiet) => { S.roughs[name] = r; save(); quiet ? (tray(), rail()) : render(); });
    const cr = $('[data-cr]', side), co = $('[data-co]', side);
    if (cr) cr.oninput = () => { (S.roughs[name] = S.roughs[name] || {}).right = cr.value; save(); tray(); };
    if (co) co.oninput = () => { (S.roughs[name] = S.roughs[name] || {}).off = co.value; save(); tray(); };
    if (U.sideFor === name) side.scrollTop = U.sideTop; else { U.sideFor = name; U.sideTop = 0; }
    side.onscroll = () => { U.sideTop = side.scrollTop; cueSide(); };
    cueSide(); $$('#side textarea').forEach(t => sob.observe(t));
  }
}
function cueSide() { const side = $('.overlay #side'); if (side) side.classList.toggle('more', side.scrollHeight - side.clientHeight - side.scrollTop > 1); }
const sob = new ResizeObserver(() => cueSide());
function togglePick(i) {
  const n = RD().roughs[i].name;
  if (S.picks.includes(n)) { S.picks = S.picks.filter(q => q !== n); U.limit = null; }
  else if (S.picks.length < 3) { S.picks = [...S.picks, n]; U.limit = null; }
  else U.limit = n;
  save(); render();
}
function stepRough(d) { const n = RD().roughs.length; U.rough = (U.rough + d + n) % n; render(); }

/* ---------- designs ---------- */
function groups(rd) { const m = new Map(); rd.designs.forEach(d => { if (!m.has(d.name)) m.set(d.name, []); m.get(d.name).push(d); }); return [...m.values()].map(l => l.sort((a, b) => a.version - b.version)); }
const newest = g => g[g.length - 1];
const dk = d => d.name + '|' + d.version;
function curGroup(rd) { const gs = groups(rd); return gs.find(g => g[0].name === U.dsel) || gs.find(g => !newest(g).not_ready) || gs[0]; }
function curDesign(rd) { const g = curGroup(rd), v = U.vers[g[0].name]; return g.find(d => d.version === v) || newest(g); }
function shotOf(r, st, mo) {
  const m = (r.motions || []).find(q => q.name === mo); if (m) return m.file;
  const s = (r.states || []).find(q => q.name === st); return s ? s.file : r.look;
}
const dtab = g => { const d = newest(g); return `<button class="dtab ${U.dsel === d.name ? 'on' : ''} ${d.not_ready ? 'nr' : ''}" data-dsel="${esc(d.name)}">${esc(d.name)}<span class="thumb-n">v${d.version}</span></button>`; };
function seg(k, opts, cur) { return `<div class="segw"><div class="seg">${opts.map(([v, l]) => `<button class="${cur === v ? 'on' : ''}" data-${k}="${esc(v)}">${esc(l)}</button>`).join('')}</div><button class="segarr l" data-segarr="-1" tabindex="-1" aria-hidden="true"><svg viewBox="0 0 12 12"><path d="M7.5 2.5 4 6l3.5 3.5"/></svg></button><button class="segarr r" data-segarr="1" tabindex="-1" aria-hidden="true"><svg viewBox="0 0 12 12"><path d="M4.5 2.5 8 6l-3.5 3.5"/></svg></button></div>`; }
function cueSegs() {
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  $$('.toolbar.one > .segw:first-child').forEach(w => { w.style.minWidth = Math.min(140, $(':scope > .seg', w).scrollWidth) + 'px'; });
  $$('.segw').forEach(w => {
    const s = $(':scope > .seg', w), on = $('.on', s);
    if (on) s.scrollLeft = on.offsetLeft - (s.clientWidth - on.offsetWidth) / 2;
    const cue = () => { w.classList.toggle('cl', s.scrollLeft > 1); w.classList.toggle('cr', s.scrollWidth - s.clientWidth - s.scrollLeft > 1); };
    cue(); s.onscroll = cue;
    $$(':scope > [data-segarr]', w).forEach(a => a.onclick = () => s.scrollBy({left: +a.dataset.segarr * 0.8 * s.clientWidth, behavior: still.matches ? 'auto' : 'smooth'}));
  });
}
function vDesigns(rd) {
  const x = X(), gs = groups(rd), g = curGroup(rd), d = curDesign(rd), latest = d === newest(g), nr = d.not_ready && latest;
  U.dsel = g[0].name; U.dpage = Math.min(U.dpage, d.pages.length - 1);
  const pg = d.pages[U.dpage], states = pg.states || [], motions = pg.motions || [];
  if (!states.some(s => s.name === U.dstate)) U.dstate = 'look';
  if (!motions.some(m => m.name === U.dmotion)) U.dmotion = null;
  const mo = U.dmotion, src = shotOf(pg, U.dstate, mo);
  const ok = gs.filter(q => !newest(q).not_ready), bad = gs.filter(q => newest(q).not_ready);
  const marks = x.marks.filter(m => m.d === d.name && m.v === d.version);
  const chosen = x.chosen === dk(d);
  const head = nr
    ? `<div><div class="kicker">Design \u00b7 not ready</div><h1>${esc(d.name)} isn't ready <span style="color:var(--faint);font-weight:500">\u00b7 version ${d.version}</span></h1>
  <p class="lede">It failed its check, so you can't choose it yet. Here is what's wrong, and what you can do with it.</p></div>
  <div class="counter"><span class="rstat declined">Not ready</span></div>`
    : `<div><div class="kicker">Design \u00b7 full build of a pick</div><h1>${esc(d.name)} <span style="color:var(--faint);font-weight:500">\u00b7 version ${d.version}</span></h1>
  <p class="lede">${esc(d.thesis)}</p></div>
  ${d.chosen ? '<span class="rstat approved">Chosen</span>' : d.not_chosen ? '<span class="rstat declined">Not chosen</span>' : `<button class="btn primary" style="flex:0 0 auto" data-choose ${latest ? '' : 'disabled'}>${chosen ? '\u2713 Chosen' : 'Choose this design'}</button>`}`;
  const c = x.nr[dk(d)] || {};
  const side = nr
    ? `<div><div class="kicker">What's wrong</div><h2 style="font-size:17px">${d.not_ready.length} problem${d.not_ready.length === 1 ? '' : 's'}</h2></div>
   <ol class="probs">${d.not_ready.map((p, i) => `<li><b>${i + 1}</b><div><p>${esc(p.what)}</p><span><em>Where</em>${esc(p.where)}</span><span><em>Fix</em>${esc(p.fix)}</span></div></li>`).join('')}</ol>
   <div><div class="lbl">Your call</div><div class="seg call">${Object.entries(CALL).map(([k, q]) => `<button class="${c.call === k ? 'on' : ''}" data-call="${k}">${q[0]}</button>`).join('')}</div>
   <p class="hint">${c.call ? CALL[c.call][1] : 'Choose one, or say what you want in the note.'}</p>
    <textarea class="note" data-nrnote rows="2" placeholder="Anything to add?">${esc(c.note || '')}</textarea></div>`
    : `<div><div class="kicker">Your marks</div><h2 style="font-size:17px">${marks.length ? marks.length + ' to change' : 'Nothing marked yet'}</h2></div>
   <div class="marks">${marks.length ? marks.map(m => `<div class="markrow"><b>${m.i}</b><div><div style="font-size:11.5px;color:var(--faint);margin-bottom:4px">${esc(label(m.rid))} \u00b7 ${esc(m.st)}</div><textarea class="note" data-mk="${x.marks.indexOf(m)}" placeholder="What should change here?">${esc(m.note || '')}</textarea></div><button class="mx" data-mx="${x.marks.indexOf(m)}" aria-label="Remove mark ${m.i}" title="Remove mark ${m.i}"><svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8"/></svg></button></div>`).join('') : '<div class="empty">Choose <b>Mark a part</b>, then drag a box on the page.</div>'}</div>
   ${reactBlock(x.dreact[dk(d)] || {}, 'Your overall reaction to this version')}`;
  const boxes = mo ? '' : marks.filter(m => m.rid === pg.id && m.st === U.dstate).map(m => `<div class="markbox" style="left:${m.x / m.iw * 100}%;top:${m.y / m.ih * 100}%;width:${m.w / m.iw * 100}%;height:${m.h / m.ih * 100}%"><b>${m.i}</b></div>`).join('');
  return `<section class="view"><div class="view-h">${head}</div>
  <div class="dtabs">${ok.map(dtab).join('')}${bad.length ? `<span class="dsep">Not ready</span>${bad.map(dtab).join('')}` : ''}</div>
  <div class="toolbar one">${seg('dpage', d.pages.map((p, i) => [String(i), label(p.id)]), String(U.dpage))}
  ${states.length ? seg('dstate', [['look', 'Look'], ...states.map(s => [s.name, label(s.name)])], U.dstate) : ''}
  ${motions.length ? seg('dmotion', [['', 'Still'], ...motions.map(m => [m.name, label(m.name)])], mo || '') : ''}<span class="sp"></span>
  ${g.length > 1 ? seg('ver', g.map(q => [String(q.version), 'v' + q.version]), String(d.version)) : ''}
  ${d.page ? `<a class="btn" style="flex:0 0 auto" href="${url(d.page)}" target="_blank" rel="noopener">Open live \u2197</a>` : ''}
  ${pg.pdf ? `<a class="btn" style="flex:0 0 auto" href="${url(pg.pdf)}" target="_blank" rel="noopener">PDF \u2197</a>` : ''}
  ${nr ? '' : `<button class="btn ${U.marking ? 'primary' : ''}" style="flex:0 0 auto" data-mark ${latest && !mo ? '' : 'disabled'}>${U.marking ? 'Drawing\u2026 drag on the page' : '<svg class="ic" viewBox="0 0 16 16" aria-hidden="true"><rect x="2.5" y="2.5" width="11" height="11" rx="1.5" stroke-dasharray="2.2 2"/></svg> Mark a part'}</button>`}</div>
  <div class="focus"><div class="devwrap ${U.marking ? 'marking' : ''}"><span class="device-label">${esc(label(pg.id))} \u00b7 ${pg.width}\u00d7${pg.height}</span>
   <div class="device ${mo ? 'strip' : ''}" id="device" data-w="${pg.width}" data-h="${pg.height}"><div class="shot" id="shot"><img id="shotimg" src="${url(src)}" alt="${esc(d.name)}, ${esc(pg.id)}">${boxes}</div></div></div>
   <aside class="side" id="side">${side}</aside></div></section>`;
}
function sizeDevice() {
  const d = $('#device'); if (!d) return; const wrap = d.parentElement, w = +d.dataset.w, h = +d.dataset.h;
  if (d.classList.contains('strip')) { d.style.width = Math.max(300, wrap.clientWidth - 60) + 'px'; d.style.height = ''; return; }
  const room = Math.max(300, Math.min(520, innerHeight - wrap.getBoundingClientRect().top - 76));
  const s = Math.min((wrap.clientWidth - 60) / w, room / h, 1); d.style.width = Math.round(w * s) + 'px'; d.style.height = Math.round(h * s) + 'px';
}
function afterDesigns(rd) {
  sizeDevice();
  const d = curDesign(rd), pg = d.pages[U.dpage], key = dk(d);
  $$('[data-dsel]').forEach(b => b.onclick = () => { U.dsel = b.dataset.dsel; U.dpage = 0; U.dstate = 'look'; U.dmotion = null; U.marking = false; render(); });
  $$('[data-dpage]').forEach(b => b.onclick = () => { U.dpage = +b.dataset.dpage; U.dstate = 'look'; U.dmotion = null; render(); });
  $$('[data-dstate]').forEach(b => b.onclick = () => { U.dstate = b.dataset.dstate; render(); });
  $$('[data-dmotion]').forEach(b => b.onclick = () => { U.dmotion = b.dataset.dmotion || null; U.marking = false; render(); });
  $$('[data-ver]').forEach(b => b.onclick = () => { U.vers[d.name] = +b.dataset.ver; U.marking = false; render(); });
  const ch = $('[data-choose]'); if (ch) ch.onclick = () => { S.chosen = S.chosen === key ? null : key; save(); render(); };
  const mb = $('[data-mark]'); if (mb) mb.onclick = () => { U.marking = !U.marking; render(); };
  $$('[data-mk]').forEach(t => t.oninput = () => { S.marks[+t.dataset.mk].note = t.value; save(); tray(); });
  $$('[data-mx]').forEach(b => b.onclick = () => {
    const at = +b.dataset.mx, m = S.marks[at], mine = k => k.d === m.d && k.v === m.v, pos = S.marks.filter(mine).indexOf(m);
    S.marks.splice(at, 1); S.marks.filter(mine).forEach((k, j) => { k.i = j + 1; });
    save(); render();
    const left = $$('[data-mx]'), mk = $('[data-mark]'), to = left[pos] || left[pos - 1] || (mk && !mk.disabled ? mk : null) || $('#side [data-r]');
    if (to) to.focus();
  });
  $$('[data-call]').forEach(b => b.onclick = () => { const c = S.nr[key] || (S.nr[key] = {}); c.call = c.call === b.dataset.call ? null : b.dataset.call; save(); render(); });
  const nn = $('[data-nrnote]'); if (nn) nn.oninput = () => { (S.nr[key] || (S.nr[key] = {})).note = nn.value; save(); tray(); };
  if (!(d.not_ready && d === newest(groups(rd).find(g => g[0].name === d.name)))) wireReact($('#side'), () => S.dreact[key] || (S.dreact[key] = {}), (r, quiet) => { S.dreact[key] = r; save(); quiet ? tray() : render(); });
  const sh = $('#shot'); let st = null, box = null;
  if (!sh) return;
  sh.ondragstart = e => e.preventDefault();
  const at = e => { const r = sh.getBoundingClientRect(); return [Math.max(0, Math.min(100, (e.clientX - r.left) / r.width * 100)), Math.max(0, Math.min(100, (e.clientY - r.top) / r.height * 100))]; };
  sh.onpointerdown = e => { if (!U.marking) return; st = at(e); box = document.createElement('div'); box.className = 'markbox'; sh.appendChild(box); sh.setPointerCapture(e.pointerId); };
  sh.onpointermove = e => { if (!st) return; const [px, py] = at(e); Object.assign(box.style, {left: Math.min(px, st[0]) + '%', top: Math.min(py, st[1]) + '%', width: Math.abs(px - st[0]) + '%', height: Math.abs(py - st[1]) + '%'}); };
  sh.onpointerup = () => {
    if (!st) return;
    const m = {x: parseFloat(box.style.left), y: parseFloat(box.style.top), w: parseFloat(box.style.width) || 0, h: parseFloat(box.style.height) || 0};
    st = null;
    if (m.w > 2 && m.h > 2) {
      const img = $('#shotimg'), iw = img.naturalWidth || pg.width, ih = img.naturalHeight || Math.round(pg.width * (img.clientHeight / (img.clientWidth || 1))) || pg.height;
      const n = S.marks.filter(k => k.d === d.name && k.v === d.version).length + 1;
      S.marks.push({i: n, d: d.name, v: d.version, rid: pg.id, st: U.dstate, iw, ih, x: Math.round(m.x * iw / 100), y: Math.round(m.y * ih / 100), w: Math.round(m.w * iw / 100), h: Math.round(m.h * ih / 100), note: ''});
      U.marking = false; save(); render(); const t = $(`[data-mk="${S.marks.length - 1}"]`); if (t) t.focus();
    } else box.remove();
  };
}

/* ---------- draft canon ---------- */
function pairShot(rd, which) { const dr = rd.draft, l = which === 'replaces' && dr.replaces ? dr.replaces.renders : dr.renders; return l[Math.min(U.cdev, l.length - 1)]; }
const devSeg = rs => seg('cdev', rs.map((r, i) => [String(i), label(r.id)]), String(Math.min(U.cdev, rs.length - 1)));
const stSeg = rs => { const r = rs[Math.min(U.cdev, rs.length - 1)], st = r.states || []; if (!st.some(s => s.name === U.cstate)) U.cstate = 'look'; return st.length ? seg('cst', [['look', 'Look'], ...st.map(s => [s.name, label(s.name)])], U.cstate) : ''; };
function vCanon(rd) {
  const dr = rd.draft, x = X(), rep = dr.replaces, showRep = rep && U.cmp === 'replaces', r_o = ro();
  const parts = draftParts(dr.text), rs = showRep ? rep.renders : dr.renders, r = pairShot(rd, showRep ? 'replaces' : 'draft');
  const noted = notes(x.cnotes), sec = U.sec || (parts.secs[0] || {}).h;
  return `<section class="view"><div class="view-h"><div><div class="kicker">Draft canon \u00b7 from ${esc(dr.from)}</div><h1>Is this the canon you want?</h1>
  <p class="lede">Read it beside the design it came from${rep ? ', and the canon it would replace' : ''}. Nothing becomes canon until you approve it in chat.</p></div>
  <div class="counter"><b>${parts.secs.length}</b> parts \u00b7 <b data-noted>${noted}</b> noted</div></div>
  <div class="focus read"><div class="stage-view">
   <div class="toolbar">${devSeg(rs)}${stSeg(rs)}<span class="sp"></span>${rep ? seg('cmp', [['draft', 'This draft'], ['replaces', 'Canon it replaces']], U.cmp) : ''}</div>
   <div class="frame fit" ${frame(r)}><img src="${url(shotOf(r, U.cstate))}" alt="${esc(showRep ? rep.name : dr.from)}, ${esc(r.id)}"></div>
   <div class="viewer-foot"><span class="cap"><span>${showRep ? 'Approved canon it would replace \u00b7 ' + esc(rep.name) + ', approved ' + esc(day(rep.date)) : 'Your final choice \u00b7 ' + esc(dr.from)}\u00a0\u00b7\u00a0</span><span class="cut">${esc(label(r.id))}</span><span>\u00a0\u00b7 ${r.width}\u00d7${r.height} \u00b7 ${esc(U.cstate)}</span></span><button class="zoom" data-zoom>Full size \u2197</button></div></div>
  <aside class="side reader" id="side"><div><div class="kicker">canon.md \u00b7 as it now reads</div><h2>The draft, in full</h2></div>
   <div class="toc">${parts.secs.map((s, i) => `<button class="chip ${sec === s.h ? 'on' : ''}" data-sec="${i}">${esc(s.h)}</button>`).join('')}</div>
   <div class="doc" id="doc">${parts.pre.some(l => l.trim()) ? `<section>${blocks(parts.pre)}</section>` : ''}${parts.secs.map((s, i) => `<section data-s="${i}"><div class="doc-h"><h3>${esc(s.h)}</h3><button class="mini ${x.cnotes[s.h] !== undefined ? 'on' : ''}" data-cn="${i}" aria-pressed="${x.cnotes[s.h] !== undefined}">Note</button></div>${blocks(s.lines)}${x.cnotes[s.h] !== undefined ? `<textarea class="note" data-ct="${i}" placeholder="What should this part say?">${esc(x.cnotes[s.h])}</textarea><div class="note-foot"><button class="link" data-cx="${i}">Cancel</button></div>` : ''}</section>`).join('')}</div>
   <div class="side-foot">${r_o ? `<div class="done-note">${rd.status === 'declined' ? 'Turned down' : STAT[rd.status]} on ${esc(day(rd.date))}</div>` : `<button class="btn ${x.approve ? 'primary' : ''}" data-approve>${x.approve ? '\u2713 Approval ready to copy' : 'Approve this canon'}</button>`}</div>
   </aside></div></section>`;
}
function afterCanon(rd) {
  const parts = draftParts(rd.draft.text);
  $$('[data-cdev]').forEach(b => b.onclick = () => { U.cdev = +b.dataset.cdev; render(); });
  $$('[data-cst]').forEach(b => b.onclick = () => { U.cstate = b.dataset.cst; render(); });
  $$('[data-cmp]').forEach(b => b.onclick = () => { U.cmp = b.dataset.cmp; render(); });
  const doc = $('#doc'), jump = i => { const s = $(`[data-s="${i}"]`, doc); if (s) doc.scrollTop = s.offsetTop - doc.offsetTop; };
  $$('[data-sec]').forEach(b => b.onclick = () => { U.sec = parts.secs[+b.dataset.sec].h; render(); jump(+b.dataset.sec); }); if (U.sec) jump(parts.secs.findIndex(s => s.h === U.sec));
  $$('[data-cn]').forEach(b => b.onclick = () => {
    const i = +b.dataset.cn, h = parts.secs[i].h, n = S.cnotes[h]; U.sec = h;
    if (n !== undefined && !n.trim()) { delete S.cnotes[h]; save(); render(); jump(i); $(`[data-cn="${i}"]`).focus(); return; }
    if (n === undefined) S.cnotes[h] = '';
    save(); render(); jump(i); $(`[data-ct="${i}"]`).focus();
  });
  $$('[data-cx]').forEach(b => b.onclick = () => { const i = +b.dataset.cx, h = parts.secs[i].h; delete S.cnotes[h]; U.sec = h; save(); render(); jump(i); $(`[data-cn="${i}"]`).focus(); });
  $$('[data-ct]').forEach(t => t.oninput = () => { S.cnotes[parts.secs[+t.dataset.ct].h] = t.value; save(); tray(); rail(); $('[data-noted]').textContent = notes(S.cnotes); });
  const ap = $('[data-approve]'); if (ap) ap.onclick = () => { S.approve = !S.approve; save(); render(); };
  $('[data-zoom]').onclick = () => lightbox(`<img src="${url(shotOf(pairShot(rd, U.cmp === 'replaces' ? 'replaces' : 'draft'), U.cstate))}" alt="">`);
}

/* ---------- proposed change ---------- */
function vChange(rd) {
  const c = rd.change, x = X(), i = Math.min(U.cdev, c.before.length - 1), b = c.before[i], a = c.after[Math.min(i, c.after.length - 1)];
  const st = [...new Set([...(b.states || []), ...(a.states || [])].map(s => s.name))];
  if (U.cstate !== 'look' && !st.includes(U.cstate)) U.cstate = 'look';
  const tag = c.rebuild ? ' (rebuilt)' : '', ov = rd.kind === 'Override', bl = ov ? (c.as_built ? 'as built \u00b7 the canon settles no fix' : 'as the canon asks, with the finding fixed') : 'as the canon reads now', al = ov ? 'what the change allows' : 'with this change';
  const q = (c.reactions || []).map(t => '"' + esc(t) + '"').join(' '), art = (c.art || []).length ? '<ul class="art-files">' + c.art.map(f => '<li><code>' + esc(f.file) + '</code><span>' + (f.status === 'new' ? 'New' : 'Changed') + '</span></li>').join('') + '</ul>' : '';
  return `<section class="view"><div class="view-h"><div><div class="kicker">Change round ${rd.n} \u00b7 ${esc(rd.kind.toLowerCase())}</div><h1>Approve this change?</h1>
  <p class="lede">Why: ${esc(c.reason)}${q ? ' You said: ' + q : ''} Before and after differ only by this change.</p></div>
  <div class="counter"><span class="rstat ${rd.status}">${STAT[rd.status]}</span></div></div>
  <div class="cards3">
   <div class="card"><h3>Now reads \u00b7 ${esc(c.part)}</h3><p>${c.now ? esc(c.now) : 'No rule yet.'}</p></div>
   <div class="card new"><h3>Would read</h3><p>${c.would ? esc(c.would) : 'The rule goes.'}</p>${art}</div>
   <div class="card"><h3>Your decision</h3><div class="decide"><button class="btn ${x.decision === 'approve' ? 'primary' : ''}" data-dec="approve">Approve</button><button class="btn no ${x.decision === 'decline' ? 'on' : ''}" data-dec="decline">Turn down</button></div>
   <textarea class="note" data-cnote rows="2" placeholder="Anything to change in it?">${esc(x.cnote || '')}</textarea></div></div>
  <div class="stage-view"><div class="toolbar">${devSeg(c.before)}${st.length ? seg('cst', [['look', 'Look'], ...st.map(s => [s, label(s)])], U.cstate) : ''}<span class="sp"></span><button class="zoom" data-zoom>Full size \u2197</button></div>
   <div class="pair"><figure><figcaption>Before${tag}<span>${bl}</span></figcaption><div class="frame fit" ${frame(b)}><img src="${url(shotOf(b, U.cstate))}" alt="Before"></div></figure>
   <figure><figcaption>After${tag}<span>${al}</span></figcaption><div class="frame fit" ${frame(a)}><img src="${url(shotOf(a, U.cstate))}" alt="After"></div></figure></div>
   <div class="viewer-foot"><span>${esc(label(b.id))} \u00b7 ${b.width}\u00d7${b.height} \u00b7 ${esc(U.cstate)}</span><span>Both rendered fresh, the same way</span></div></div></section>`;
}
function fitPair() {
  const fr = $$('.pair .frame'); if (!fr.length) return;
  fr.forEach(f => { if (f._w === undefined) f._w = f.style.width; f.style.width = f._w; });
  const sv = fr[0].closest('.stage-view'), v = sv.closest('.view'), tf = getComputedStyle(v).transform;
  const over = sv.getBoundingClientRect().bottom - (tf && tf !== 'none' ? new DOMMatrix(tf).m42 : 0) + $('#main').scrollTop - (innerHeight - 12);
  if (over <= 0) return;
  const hs = fr.map(f => f.getBoundingClientRect().height), tall = Math.max(...hs);
  fr.forEach((f, k) => {
    const [w, h] = f.style.aspectRatio.split('/').map(Number), target = Math.max(0, Math.min(hs[k], tall - over));
    f.style.width = `min(100%, ${Math.floor(target * w / h)}px)`;
  });
}
function cueCards() {
  const ps = $$('.cards3 .card>p');
  ps.forEach(p => p.classList.remove('more'));
  ps.forEach(p => {
    if (p.scrollHeight - p.clientHeight > 1) p.setAttribute('tabindex', '0'); else p.removeAttribute('tabindex');
    const mark = () => p.classList.toggle('more', p.scrollHeight - p.clientHeight - p.scrollTop > 1);
    p.onscroll = mark; mark();
  });
}
function afterChange(rd) {
  const c = rd.change, i = Math.min(U.cdev, c.before.length - 1), b = c.before[i], a = c.after[Math.min(i, c.after.length - 1)]; cueCards(); fitPair(); document.fonts.ready.then(() => { cueCards(); fitPair(); });
  $$('[data-cdev]').forEach(q => q.onclick = () => { U.cdev = +q.dataset.cdev; render(); });
  $$('[data-cst]').forEach(q => q.onclick = () => { U.cstate = q.dataset.cst; render(); });
  $$('[data-dec]').forEach(q => q.onclick = () => { S.decision = S.decision === q.dataset.dec ? null : q.dataset.dec; save(); render(); });
  const t = $('[data-cnote]'); t.oninput = () => { S.cnote = t.value; save(); tray(); };
  $('[data-zoom]').onclick = () => lightbox(`<div class="lb-pair"><div><img src="${url(shotOf(b, U.cstate))}" alt="Before"></div><div><img src="${url(shotOf(a, U.cstate))}" alt="After"></div></div>`);
}

/* ---------- copy tray ---------- */
function compile() {
  const out = [], rd = NEW, line = (lab, r) => { let s = '- ' + lab; if (r.r) s += ' \u2014 ' + R[r.r].l.toLowerCase(); if (r.about && r.about.length) s += ' [' + r.about.join(', ').toLowerCase() + ']'; if (r.note && r.note.trim()) s += ': "' + r.note.trim() + '"'; return s; };
  if (rd.surfaces && (S.surf.call || (S.surf.note || '').trim())) { out.push('Surfaces'); if (S.surf.call) out.push(S.surf.call === 'consolidate' ? '- Consolidate on ' + rd.surfaces.strongest : '- Choose a new direction'); if ((S.surf.note || '').trim()) out.push('- "' + S.surf.note.trim() + '"'); }
  const briefs = (rd.brief || []).filter(b => said(S.brief[b.heading]));
  if (briefs.length) { out.push('Brief'); briefs.forEach(b => out.push('- ' + b.heading + ': "' + S.brief[b.heading].k + ': ' + S.brief[b.heading].t.trim() + '"')); }
  const refs = (rd.references || []).filter(q => has(S.refs[q.name]));
  if (refs.length) { out.push('References'); refs.forEach(q => out.push(line('#' + (rd.references.indexOf(q) + 1) + ' ' + q.name, S.refs[q.name]))); }
  const rs = (rd.roughs || []).filter(r => has(S.roughs[r.name]) || S.picks.includes(r.name));
  if (rs.length) { out.push('Roughs'); if (S.picks.length) out.push('- Picks: ' + S.picks.join(', '));
    rs.forEach(r => { const rr = S.roughs[r.name] || {}; if (has(rr)) out.push(line(r.name, rr)); if ((rr.right || '').trim()) out.push('  - ' + r.name + ', right about its character: "' + rr.right.trim() + '"'); if ((rr.off || '').trim()) out.push('  - ' + r.name + ', off: "' + rr.off.trim() + '"'); }); }
  (rd.designs || []).forEach(d => {
    const key = dk(d), dr = S.dreact[key], dm = S.marks.filter(m => m.d === d.name && m.v === d.version && (m.note || '').trim()), ch = S.chosen === key, c = S.nr[key];
    if (d.not_ready && c && (c.call || (c.note || '').trim())) { out.push('Not ready: ' + d.name + ', version ' + d.version); if (c.call) out.push('- ' + CALL[c.call][2]); if ((c.note || '').trim()) out.push('- "' + c.note.trim() + '"'); }
    if (!d.not_ready && (dm.length || has(dr) || ch)) { out.push('Design: ' + d.name + ', version ' + d.version + (ch ? ', chosen' : '')); if (has(dr)) out.push(line('Overall', dr)); dm.forEach(m => out.push(`- Mark ${m.i} (${m.rid}, ${m.st}, box ${m.x},${m.y},${m.w}\u00d7${m.h} px): "${m.note.trim()}"`)); }
  });
  const parts = rd.draft ? draftParts(rd.draft.text) : null, cn = parts ? parts.secs.filter(s => (S.cnotes[s.h] || '').trim()) : [];
  if (parts && (S.approve || cn.length)) { out.push('Draft canon: from ' + rd.draft.from); if (S.approve) out.push('- Approve the draft canon as it now reads'); cn.forEach(s => out.push('- ' + s.h + ': "' + S.cnotes[s.h].trim() + '"')); }
  if (rd.change && (S.decision || (S.cnote || '').trim())) { out.push('Change: ' + rd.change.part); if (S.decision) out.push('- ' + (S.decision === 'approve' ? 'Approve' : 'Turn down')); if ((S.cnote || '').trim()) out.push('- "' + S.cnote.trim() + '"'); }
  return out.length ? ['Canon hub \u00b7 ' + D.product + ' \u00b7 round ' + rd.n + ' (' + rd.kind + ')', ''].concat(out).join('\n') : '';
}
function count() {
  const rd = NEW, parts = rd.draft ? draftParts(rd.draft.text) : null;
  return (rd.brief || []).filter(b => said(S.brief[b.heading])).length + (rd.references || []).filter(q => has(S.refs[q.name])).length + (rd.roughs || []).filter(r => has(S.roughs[r.name])).length + S.picks.length
    + S.marks.filter(m => (m.note || '').trim()).length + (rd.designs || []).filter(d => !d.not_ready && has(S.dreact[dk(d)])).length + (S.chosen ? 1 : 0)
    + (rd.designs || []).filter(d => d.not_ready && S.nr[dk(d)] && (S.nr[dk(d)].call || (S.nr[dk(d)].note || '').trim())).length
    + (rd.surfaces ? (S.surf.call ? 1 : 0) + ((S.surf.note || '').trim() ? 1 : 0) : 0) + (parts ? (S.approve ? 1 : 0) + parts.secs.filter(s => (S.cnotes[s.h] || '').trim()).length : 0)
    + (rd.change ? (S.decision ? 1 : 0) + ((S.cnote || '').trim() ? 1 : 0) : 0);
}
let lastN = null;
function tray() {
  const n = count(), t = $('#tray'); if (n > 0) UNDO = null;
  const cleared = UNDO !== null;
  t.classList.toggle('show', n > 0 || cleared); t.classList.toggle('cleared', cleared); $('#tray-toggle').disabled = cleared;
  if (lastN !== null && n > lastN) { t.classList.remove('pulse'); void t.offsetWidth; t.classList.add('pulse'); }
  lastN = n;
  if (!n) closePreview();
  $('#tray-n').textContent = cleared ? 'Cleared' : n + (n === 1 ? ' reaction' : ' reactions') + ' ready';
  const cols = [...Object.values(S.refs), ...Object.values(S.roughs), ...Object.values(S.dreact)].filter(r => r && r.r).map(r => r.r).slice(0, 5);
  $('#tray-dots').innerHTML = cols.map(c => `<i style="background:var(--${c})"></i>`).join('');
  $('#tray-text').value = compile();
}
let reverting = 0;
function copyLabel() { clearTimeout(reverting); $('#tray-copy-l').textContent = 'Copy for chat'; $('#tray-copy').classList.remove('ok'); }
function openPreview() { $('#tray-preview').hidden = false; $('#tray').classList.add('open'); $('#tray-toggle').setAttribute('aria-expanded', 'true'); }
function closePreview() { $('#tray-preview').hidden = true; $('#tray').classList.remove('open'); $('#tray-toggle').setAttribute('aria-expanded', 'false'); copyLabel(); }
$('#tray-toggle').onclick = () => { if ($('#tray-preview').hidden) openPreview(); else closePreview(); };
$('#tray-clear').onclick = () => {
  const view = S.view, round = S.round; UNDO = JSON.stringify(S);
  S = fresh(); S.view = view; S.round = round; S.dh = draftHash(); S.ch = changeHash(); CLEAN = cleanOf(S);
  U = freshU(); closePreview(); save(); render(); $('#tray-undo').focus();
};
$('#tray-undo').onclick = () => {
  const view = S.view, round = S.round; S = Object.assign(fresh(), JSON.parse(UNDO)); S.view = view; S.round = round; UNDO = null; save(); render();
};
async function copy() {
  const txt = compile(); if (!txt) return; const b = $('#tray-copy'), l = $('#tray-copy-l');
  try { await navigator.clipboard.writeText(txt); l.textContent = 'Copied \u2014 paste it in chat'; b.classList.add('ok'); clearTimeout(reverting); reverting = setTimeout(copyLabel, 2600); }
  catch (e) { clearTimeout(reverting); openPreview(); const ta = $('#tray-text'); ta.focus(); ta.select(); l.textContent = 'Press Ctrl+C'; b.classList.remove('ok'); }
}
$('#tray-copy').onclick = copy;

/* ---------- misc ---------- */
function lightbox(inner) { const d = document.createElement('div'); d.className = 'lightbox'; d.innerHTML = inner; d.onclick = () => d.remove(); document.body.appendChild(d); }
$('#keys-btn').onclick = () => $('#keys').hidden = false;
$('#keys').onclick = () => $('#keys').hidden = true;
function closeOverlays() {
  $$('.lightbox').forEach(x => x.remove()); $('#keys').hidden = true;
  if (!$('#tray-preview').hidden) closePreview();
  if (U.rough !== null) { U.rough = null; render(); }
}
const sideNote = () => ['[data-note]', '[data-cr]', '[data-nrnote]'].map(s => $('#side ' + s)).find(Boolean);
document.addEventListener('keydown', e => {
  if (e.target.matches('textarea,input')) {
    if (e.key === 'Escape') {
      const t = e.target, c = t.matches('[data-bt]') ? $(`[data-bx="${t.dataset.bt}"]`) : t.matches('[data-ct]') ? $(`[data-cx="${t.dataset.ct}"]`) : null;
      if (c && !t.value.trim()) c.click(); else t.blur();
    }
    return;
  }
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const k = e.key.toLowerCase();
  if (k === 'escape') { closeOverlays(); if (U.marking) { U.marking = false; render(); } return; }
  if (k === '?') { $('#keys').hidden = !$('#keys').hidden; return; }
  if (k === 't') { $('#theme-btn').click(); return; }
  if (k === 'c') { copy(); return; }
  if (S.view === 'references') {
    if (k === 'arrowright') stepRef(1); else if (k === 'arrowleft') stepRef(-1);
    else if (k === 'arrowdown') { e.preventDefault(); setShot(U.shot + 1); } else if (k === 'arrowup') { e.preventDefault(); setShot(U.shot - 1); }
    else if ('1234'.includes(k) && k) { const b = $(`#side [data-r="${Object.keys(R)[+k - 1]}"]`); if (b) b.click(); }
    else if (k === 'n') { e.preventDefault(); const t = $('#side [data-note]'); if (t) t.focus(); }
  } else if (S.view === 'roughs' && U.rough !== null) {
    if (k === 'arrowright') stepRough(1); else if (k === 'arrowleft') stepRough(-1); else if (k === 'p') { if (!ro()) togglePick(U.rough); }
    else if ('1234'.includes(k) && k) { const b = $(`#side [data-r="${Object.keys(R)[+k - 1]}"]`); if (b) b.click(); }
    else if (k === 'n') { e.preventDefault(); const t = sideNote(); if (t) t.focus(); }
  } else if (S.view === 'designs') {
    if ('1234'.includes(k) && k) { const b = $(`#side [data-r="${Object.keys(R)[+k - 1]}"]`); if (b) b.click(); }
    else if (k === 'n') { e.preventDefault(); const t = sideNote(); if (t) t.focus(); }
  }
});

/* ---------- render ---------- */
const VIEWS = {surfaces:[vSurfaces, afterSurfaces], brief:[vBrief, afterBrief], references:[vReferences, afterReferences], roughs:[vRoughs, afterRoughs], designs:[vDesigns, afterDesigns], canon:[vCanon, afterCanon], change:[vChange, afterChange]};
function render() {
  const rd = RD(); if (!present(rd).includes(S.view)) S.view = home(rd);
  const V = VIEWS[S.view];
  $('#layer').innerHTML = ''; $('#main').innerHTML = V[0](rd); V[1](rd); rail(); tray(); fitArt(); cueSegs(); if (U.rough === null) U.sideFor = null; document.fonts.ready.then(() => { cueSegs(); cueSide(); });
  $('#main').classList.toggle('readonly', ro());
  if (ro()) { $('#main .view').insertAdjacentHTML('afterbegin', `<div class="ro-note">Round ${rd.n} was ${STAT[rd.status].toLowerCase()} on ${esc(day(rd.date))}. It stays as it was: read it here, and react in round ${CUR}.</div>`);
    $$('#main [data-r],#main [data-a],#main [data-pick],#main [data-bn],#main [data-mark],#main [data-approve],#main [data-dec],#main [data-cn],#main [data-call],#main [data-sv],#main [data-choose],#main textarea').forEach(e => e.disabled = true); }
}

/* ---------- capture states ---------- */
const press = key => document.body.dispatchEvent(new KeyboardEvent('keydown', {key, bubbles:true}));
const click = sel => { const e = $(sel); if (e && !e.disabled) e.click(); return e; };
const type = (sel, text) => { const t = $(sel); if (t) { t.focus(); t.value = text; t.dispatchEvent(new Event('input', {bubbles:true})); t.blur(); } };
const stage = id => { const rd = RD(); if (stagesOf(rd).includes(id) && !isLocked(rd, id) && S.view !== id) click(`#rail [data-go="${id}"]`); return S.view === id; };
const newestRound = () => { if (ro()) click('#rail [data-round]'); };
const STATES = {
  references: () => stage('references'), brief: () => stage('brief'), roughs: () => stage('roughs'), designs: () => stage('designs'), canon: () => stage('canon'), change: () => stage('change'), surfaces: () => stage('surfaces'),
  reacted() { if (!stage('references')) return; click('[data-ref="0"]'); click('#side [data-r="dislike"]'); press('ArrowRight'); click('#side [data-r="like"]'); },
  'tray-open'() { if ($('#tray-preview').hidden) click('#tray-toggle'); },
  refused() {
    if (!count()) STATES.reacted();
    Object.defineProperty(navigator, 'clipboard', {value: {writeText: () => Promise.reject(new Error('refused'))}, configurable: true});
    copy();
  },
  fullsize() { if (stage('references')) click('[data-zoom]'); },
  noted() { if (!stage('brief')) return; click('[data-bn]'); type('[data-bt]', 'This is not quite right.'); },
  switched() { if (!stage('brief')) return; click('[data-b="0"] [data-bn="Correct"]'); type('[data-bt="0"]', 'This is not quite right.'); click('[data-b="0"] [data-bn="Add"]'); },
  'picked-react'() { if (!stage('roughs')) return; if (U.rough !== 0) click('[data-open="0"]'); click('#side [data-r="like"]'); const p = $('#side [data-pick]'); if (p && !/Picked/.test(p.textContent)) p.click(); },
  'fourth-pick'() { if (!stage('roughs')) return; [0, 1, 2].forEach(i => { const b = $(`[data-pick="${i}"]`); if (b && !/Picked/.test(b.textContent)) b.click(); }); click('[data-pick="3"]'); },
  cleared() { if (!count()) STATES.reacted(); if ($('#tray-preview').hidden) click('#tray-toggle'); click('#tray-clear'); },
  picked() { if (!stage('roughs')) return; const picked = $$('.pick'); picked.slice(0, 2).forEach(b => { if (!/Picked/.test(b.textContent)) b.click(); }); },
  focus() { if (!stage('roughs')) return; U.rough === null && click('[data-open="0"]'); },
  'middle-page'() { if (!stage('canon')) return; const b = $$('[data-cdev]'); if (b.length) b[Math.floor(b.length / 2)].click(); },
  marking() {
    if (!stage('designs')) return; const tab = $('.dtab:not(.nr)'); if (tab && !tab.classList.contains('on')) tab.click();
    if (!$('[data-mark]') || $('[data-mark]').disabled) return;
    if (!U.marking) click('[data-mark]');
    const sh = $('#shot'), r = sh.getBoundingClientRect(), ev = (t, x, y) => sh.dispatchEvent(new PointerEvent(t, {clientX: r.left + r.width * x, clientY: r.top + r.height * y, pointerId: 1, bubbles: true}));
    sh.setPointerCapture = () => {};
    ev('pointerdown', .08, .1); ev('pointermove', .6, .3); ev('pointerup', .6, .3);
    type('[data-mk]', 'Make this part stand out more.'); click('[data-mark]');
  },
  section() { if (!stage('canon')) return; const c = $$('[data-sec]'); if (!c.length) return; c[Math.min(2, c.length - 1)].click(); const n = $$('[data-cn]')[Math.min(2, c.length - 1)]; if (n) { n.click(); type(`[data-ct="${Math.min(2, c.length - 1)}"]`, 'Say this more plainly.'); } },
  approve() { if (stage('canon') && !S.approve) click('[data-approve]'); },
  replacing() { if (stage('canon')) click('[data-cmp="replaces"]'); },
  decided() { if (!stage('change')) return; if (S.decision !== 'approve') click('[data-dec="approve"]'); type('[data-cnote]', 'Go ahead with this.'); },
  notready() { if (stage('designs')) click('.dtab.nr'); },
  called() { if (!stage('designs')) return; if (!$('[data-call]')) click('.dtab.nr'); if (!S.nr[Object.keys(S.nr)[0]] || S.nr[Object.keys(S.nr)[0]].call !== 'again') click('[data-call="again"]'); type('[data-nrnote]', 'Keep the look, fix the problems.'); },
  consolidated() { if (stage('surfaces') && S.surf.call !== 'consolidate') click('[data-sv="consolidate"]'); },
  earlier() { const first = ROUNDS.find(r => r.n !== CUR); if (first) { const b = $(`#rail [data-round="${first.n}"]`); if (b) b.click(); } },
  keys() { if ($('#keys').hidden) press('?'); },
  light() { if (HTML.dataset.theme !== 'light') press('t'); }
};
let armed = false;
function applyState(name) {
  if (!armed) { armed = true; frozen = true; S = fresh(); S.dh = draftHash(); S.ch = changeHash(); U = freshU(); S.view = home(NEW); lastN = null; setTheme('dark', true); closeOverlays(); render(); }
  else { closeOverlays(); }
  if (STATES[name]) { if (ro() && !['earlier', 'light', 'keys'].includes(name)) newestRound(); STATES[name](); }
}
new MutationObserver(() => { const v = HTML.getAttribute('data-capture-state'); if (v) applyState(v); }).observe(HTML, {attributes: true, attributeFilter: ['data-capture-state']});

render();
if (HTML.getAttribute('data-capture-state')) applyState(HTML.getAttribute('data-capture-state'));
})();
