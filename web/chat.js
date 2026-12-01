'use strict';
/* "Ask the library" — chat with the local model, grounded in the library. Conversations stay on this device only. */
const Chat = (() => {
  const STARTERS = [
    ['water', 'The tap water is off. How do I make water safe to drink?'],
    ['hurt', 'Someone has a deep cut that won’t stop bleeding. What do I do?'],
    ['power', 'How do I run a generator safely during a power outage?'],
    ['food', 'The fridge has been off for 6 hours. What food is still safe?'],
    ['sanitation', 'The toilets don’t work. How do we make an emergency toilet?'],
    ['comms', 'Phones are down. How can our household stay in contact?'],
    ['grow', 'What vegetables can I plant this month?'],
    ['repair', 'How do I change the oil on a Honda EU2200i generator?'],
  ];
  // The Chat page's first screen: one card per urgent guide, each asking its guide's starter question, then a few learning guides.
  // The ink drawings are the website's own (website-next/img/ink/), copied flat into web/ because builds ship web/ without folders.
  const HOME = [['water', 'water'], ['hurt', 'aid'], ['food', 'food'], ['power', 'power'], ['comms', 'radio'], ['grow', 'garden']];
  const LEARN = [['grow', 'garden'], ['health', 'carer'], ['energy', 'lantern']];
  const ABOUT_STARTERS = { doc: ['Explain this page in simple words', 'What are the warnings on this page?', 'Is there a video that shows this?'],
    video: ['Summarise what this video shows', 'What safety points does this video make?', 'Find a manual page that covers the same thing'],
    topic: ['What should I do first?', 'What are the most important warnings?', 'Which video should I watch first?'] };
  // Said with an answer that did not finish, on screen and in what is copied or saved: its warnings may be what is missing.
  const PAGE_INTERRUPTED = 'This answer was interrupted when the page closed.';
  const CUT = {
    length: 'It reached the length limit before it finished.',
    disconnected: 'The connection was lost before the answer finished.',
    interrupted: 'It stopped before it finished.',
  };
  const cutText = m => `This answer is incomplete. ${CUT[m.incomplete] || CUT.interrupted} Steps or warnings may be missing.`;
  const STATES = { starting: 'Starting the local AI…', thinking: 'Thinking…', searching: 'Searching the library…', reading: 'Reading the pages it found…', writing: 'Writing the answer…', queued: 'Waiting for the local AI…', prompt: 'Preparing the question…', generation: 'Writing the answer…' };
  // Where an answer is: search, then read, then write (none yet while the local AI starts). A later round can search again, so a step can light up a second time.
  const STAGES = ['Search', 'Read', 'Write'], STAGE_AT = { starting: -1, thinking: 0, searching: 0, reading: 1, writing: 2, queued: -1, prompt: 1, generation: 2 };
  // The stage the answer is at, and how far the local AI has loaded (null: no figure, so the bar sweeps).
  const stage = m => ({ at: STAGE_AT[m.state] ?? 0, pct: m.state === 'starting' && m.pct != null ? Math.max(0, Math.min(100, +m.pct || 0)) : null });
  const stageClass = (i, at) => i < at ? 'done' : i === at ? 'now' : '';
  function progress(m) {
    const { at, pct } = stage(m);
    const stages = STAGES.map((t, i) => `<li class="${stageClass(i, at)}">${t}</li>`).join('');
    return `<ol class="wk-stages" aria-hidden="true">${stages}</ol><span class="wk-bar${pct === null ? ' run' : ''}" aria-hidden="true"><span${pct === null ? '' : ` style="width:${pct}%"`}></span></span>`;
  }
  let storageError = '';
  let chats = load(), live = {};   // live[chatId] = {abort, running}
  const sourceOpen = new Map();
  const progressOpen = new Map();
  const progressKey = i => (cur ? cur.id : 'live') + ':' + (i ?? 0);
  const wideSources = () => typeof matchMedia === 'function' && matchMedia('(min-width: 700px)').matches;
  const isOpen = d => 'open' in d ? !!d.open : d.hasAttribute('open');
  let status = null;

  function load() {
    try {
      if (localStorage.getItem('sg.chatKeep') === 'no') return [];
      const saved = JSON.parse(localStorage.getItem('sg.chats') || '[]');
      if (!Array.isArray(saved)) throw new Error('invalid history');
      return saved.filter(c => c && typeof c.id === 'string' && typeof c.title === 'string' && Array.isArray(c.messages)).map(c => ({ ...c,
        messages: c.messages.filter(m => m && ['user', 'assistant'].includes(m.role) && typeof m.content === 'string').map(restoreMessage) }));
    } catch { storageError = 'Chat history could not be read. New chats are available for this visit.'; return [] }
  }
  function restoreMessage(m) {
    if (m.running) m = { ...m, running: false, error: PAGE_INTERRUPTED };
    // Older versions may already have saved this error without marking the draft incomplete.
    if (m.role === 'assistant' && m.content && !m.stopped && m.error === PAGE_INTERRUPTED) {
      return { ...m, incomplete: m.incomplete || 'interrupted', complete: false };
    }
    return m;
  }
  const keep = () => { try { return localStorage.getItem('sg.chatKeep') !== 'no' } catch { return true } };
  function persist() {
    if (!keep()) return true;
    try { localStorage.setItem('sg.chats', JSON.stringify(chats.slice(0, 60))); storageError = ''; storageNotice(); return true }
    catch { storageError = 'Chat history could not be saved. Keep this page open and export any chats you need.'; storageNotice(); return false }
  }
  function storageNotice() {
    const el = $('#chatStorage'); if (!el) return;
    el.textContent = storageError;
  }
  const byId = id => chats.find(c => c.id === id);
  const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  const count = () => chats.length;

  async function getStatus(signal) {
    try { status = await (await fetch('/api/assistant/status', { signal })).json() } catch { status = { online: false, error: 'server' } }
    return status;
  }

  /* ---------------------------------------------------------------- page -- */
  let root = null, cur = null, aboutCtx = null;
  async function page(main, parts, q) {
    root = main;
    const id = parts[0];
    cur = id ? byId(id) : null;
    if (id && !cur) { swap('#/ask'); return }
    const about = q.get('about'), me = routeSeq;
    const ctx = !cur && about ? await describe(about) : (cur && cur.about ? cur.aboutInfo : null);
    if (stale(me)) return;   // the person has gone to another page: the chat now open keeps its own context
    aboutCtx = ctx;
    document.title = (cur ? cur.title : 'Chat') + ' · Lastbook';
    $('#tbTitle').textContent = cur ? cur.title : 'Chat';
    main.innerHTML = `<div class="chat">
      <aside class="chat-side" id="chatSide" aria-label="Conversations">
        <div class="cs-head"><b>Chats</b><button class="iconbtn" id="closeSide" aria-label="Close chat list">${ico('back')}</button></div>
        <a class="btn plain" href="#/ask" id="newChat2">${ico('ask')}New chat</a>
        <ul class="cs-list" id="csList"></ul>
        <div class="cs-privacy">
          <label><input type="checkbox" id="keepChats" ${keep() ? 'checked' : ''}> Keep chat history on this device</label>
          <p class="small muted">Chats stay on this device. Nothing is sent anywhere except this computer’s own assistant.</p>
          <button class="btn plain" id="clearChats">Delete all chats</button>
        </div>
      </aside>
      <section class="chat-main">
        <div class="chat-top">
          <button class="btn plain chat-histbtn" id="openSide" aria-label="Show chats">${ico("clock")}<span>Chats</span></button>
          <div class="chat-status" id="chatStatus" aria-live="polite"></div>
          <button class="btn plain chat-export" type="button" id="exportChat" hidden>Export chat</button>
          <a class="btn plain" href="#/ask" id="newChat" aria-label="New chat">${ico('ask')}<span>New</span></a>
        </div>
        ${q.get('from') && !cur ? `<div style="margin:2px 0 8px">${backButton(q.get('from'))}</div>` : ''}
        <p class="chat-storage notice small" id="chatStorage" role="status"></p>
        <div class="ai-setup" id="aiSetup" hidden></div>
        <div class="chat-log" id="chatLog" role="log" aria-live="polite" aria-label="Conversation"></div>
        <form class="composer" id="composer">
          <div class="ctxchip" id="ctxChip" hidden></div>
          <div class="comp-row">
            <label class="sr" for="chatIn">Your question</label>
            <textarea id="chatIn" rows="1" placeholder="Ask a question…" enterkeyhint="send"></textarea>
            <button class="sendbtn" id="sendBtn" aria-label="Send">${ico("up")}</button>
          </div>
          <p class="comp-note">Answers come from the library on this computer and can be wrong. Check the linked pages; get trained help for anything serious.</p>
        </form>
        <div class="ask-more" id="askMore" hidden></div>
      </section></div>`;
    renderSide(); renderCtx(); renderLog(); setBusy(!!busy()); storageNotice();
    const ta = $('#chatIn');
    ta.addEventListener('input', autosize);
    ta.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('#composer').requestSubmit() }
      if (e.key === 'Escape') stop();
    });
    $('#composer').addEventListener('submit', e => { e.preventDefault(); if (busy()) { if (e.submitter) stop(); return } send(ta.value) });   // Enter while an answer is written leaves it be: only the Stop button stops it
    $('#exportChat').onclick = () => { if (cur) exportChat(cur) };
    $('#openSide').onclick = () => side(true);
    $('#closeSide').onclick = () => side(false);
    $('#keepChats').onchange = e => {
      try { localStorage.setItem('sg.chatKeep', e.target.checked ? 'yes' : 'no') } catch { e.target.checked = keep(); storageError = 'The chat history setting could not be saved.'; storageNotice(); return }
      if (!e.target.checked) { try { localStorage.removeItem('sg.chats'); storageError = ''; storageNotice(); toast('Chats will be forgotten when you close this page') } catch { storageError = 'Saved chats could not be removed. This browser is blocking local storage.'; storageNotice() } } else if (persist()) toast('Chats will be kept on this device')
    };
    $('#clearChats').onclick = () => { if (!confirm('Delete all chats on this device?')) return; Object.values(live).forEach(l => l.abort && l.abort()); chats = []; try { localStorage.removeItem('sg.chats'); storageError = '' } catch { storageError = 'Saved chats could not be deleted. This browser is blocking local storage.' } location.hash = '#/ask'; cur = null; renderSide(); renderLog(); storageNotice() };
    // A link in the chats list (New chat on the new-chat screen, the chat already open) may not change the page: close the list
    $('#chatSide').addEventListener('click', e => { if (e.target.closest('a[href]') && $('#chatSide.open')) side(false, '#chatIn') });
    // Widened past the chats column's breakpoint: the list is a column there, not a cover over the chat
    const wide = matchMedia('(min-width: 1000px)'), widened = () => { if (wide.matches && $('#chatSide.open')) side(false, '#chatIn') };
    wide.addEventListener('change', widened);
    leaving = () => { document.removeEventListener('keydown', escStop); wide.removeEventListener('change', widened); clearTimeout(polling) };
    document.addEventListener('keydown', escStop);
    statusLine();
    const initial = q.get('q');
    if (initial && !cur) { history.replaceState(null, '', '#/ask'); send(initial) }
    else if (matchMedia('(hover:hover)').matches) setTimeout(() => ta.focus({ preventScroll: true }), 60);
    const y = scrolls[here()];
    if (y != null) requestAnimationFrame(() => scrollTo(0, y)); else if (cur && cur.messages.length) scrollEnd(true); else scrollTo(0, 0);   // a new chat opens at its top
  }
  const escStop = e => { if (e.key !== 'Escape') return; if ($('#chatSide.open')) side(false); else if (busy()) stop() };
  // The chats list over the whole window (narrow windows): the chat behind it is out of reach until it closes.
  function side(open, to) {
    $('#chatSide').classList.toggle('open', open);
    $('.chat-main').inert = open;
    $(to || (open ? '#closeSide' : '#openSide')).focus();
  }
  function autosize() { const ta = $('#chatIn'); if (!ta) return; ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 180) + 'px' }
  const busy = () => cur && live[cur.id] && live[cur.id].running;
  // The optional local AI (desktop app): [ready?, the line to show]. The server version has no s.local.
  function localLine(l) {
    const gb = n => (n / 1e9).toFixed(0) + ' GB';
    return ({
      ready: [true, 'Local AI ready'],
      stopped: [true, 'Local AI available · your first question loads it and may take a while'],
      loading: [true, `Starting the local AI${l.pct != null ? ' ' + l.pct + '%' : '…'}`],
      checking: [false, `Checking the local AI file${l.pct != null ? ' ' + l.pct + '%' : '…'}`],
      measuring: [false, 'Checking this computer’s memory…'],
      absent: [false, 'No local AI added'],
      wrong: [false, l.message || 'The local AI file is not the right one.'],
      too_big: [false, l.message || `The local AI needs about ${gb(l.needs_bytes || 0)} of memory.`],
      off: [false, 'Local AI is off'],
      error: [false, l.message || 'The local AI could not start.'],
    })[l.state] || [false, l.message || 'Local AI unavailable'];
  }
  let polling = null;
  async function statusLine() {
    const s = await getStatus(), el = $('#chatStatus'); if (!el) return;
    const ix = s.index || {}, l = s.local;
    const still = ix.state === 'indexing' || ix.state === 'indexing (other process)' ? ` · <span class="muted">still indexing (${(ix.chunks || 0).toLocaleString()} passages so far)</span>` : '';
    if (l && (/ready|stopped|loading/.test(l.state) || !s.online)) {
      const [ok, line] = localLine(l);
      el.innerHTML = `<span class="${ok ? 'dotok' : 'dotoff'}"></span><span>${esc(line)}${ok ? still : '<span class="long"> — search and reading still work</span>'}</span>`;
    } else {
      const srv = s.server;   // a model server the person chose in Settings (#78)
      el.innerHTML = s.online ? `<span class="dotok"></span>${srv ? esc(srv.model) + ' ready' : 'Local assistant ready'}${still}`
        : `<span class="dotoff"></span><span>${srv ? `The model server at ${esc(srv.address)} is not answering` : 'Assistant offline'}<span class="long"> — search and browsing still work</span></span>`;
    }
    const sb = $('#sendBtn'); if (sb) sb.title = s.online ? 'Send' : 'The assistant is offline; you will get matching pages instead';
    setupCard(s);
    clearTimeout(polling);
    if (l && /checking|measuring|loading/.test(l.state) && $('#chatStatus')) polling = setTimeout(statusLine, 1000);
  }
  // How to add the local AI, on a new chat when it is missing, wrong or off. The file comes from the website, outside the app.
  function setupCard(s) {
    const box = $('#aiSetup'), l = s.local; if (!box) return;
    const show = !!l && !s.online && /absent|wrong|off|error/.test(l.state) && !(cur && cur.messages.length);
    box.hidden = !show;
    if (!show) return;
    box.innerHTML = l.state === 'off'
      ? `<p>The local AI is turned off.</p><div class="row"><button class="btn" data-ai="on">Turn on</button></div>`
      : l.state === 'error' ? `<p>${esc(l.message || 'The local AI could not start.')}</p><div class="row"><button class="btn" data-ai="rescan">Look again</button></div>`
      : `<p><b>Add the local AI to get written answers.</b> It is about 17 GB, and runs on this computer only.</p>
         <div class="row"><a class="btn" href="/ui/setup.html#manage">Add the local AI</a><button class="btn plain" data-ai="rescan">Look again</button></div>
         <p class="small">Already downloaded <code>${esc(l.file)}</code>? Move it into the <b>models</b> folder inside your <b>LastbookData</b> folder, then Look again. Or open <b>Add the local AI</b> and pick the file you already have.</p>`;
    $$('[data-ai]', box).forEach(b => b.onclick = async () => {
      b.disabled = true;
      try { await fetch('/api/assistant/local', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: b.dataset.ai }) }) } catch { }
      setTimeout(statusLine, 300);
    });
  }
  async function describe(about) {
    const [kind, id, n] = about.split(':');
    try {
      if (kind === 'topic') { const t = (await topics()).find(x => x.id === id); return { about, label: t ? (SHORT[id] || t.title) : id, sub: 'Guide', kind } }
      const d = await api('/api/doc/' + encodeURIComponent(id));
      return { about, kind, label: d.title, sub: kind === 'video' ? (n ? 'Video at ' + clock(+n) : 'Video') : 'Page ' + (n || 1), href: kind === 'video' ? `#/watch/${encodeURIComponent(id)}${n ? '?t=' + n : ''}` : `#/read/${encodeURIComponent(id)}?p=${n || 1}` };
    } catch { return null }
  }
  function renderCtx() {
    const el = $('#ctxChip'); if (!el) return;
    const a = aboutCtx;
    if (!a) { el.hidden = true; return }
    el.hidden = false;
    el.innerHTML = `${ico(a.kind === 'video' ? 'video' : a.kind === 'topic' ? 'book' : 'page')}<span>Asking about: <b>${esc(a.label)}</b> <span class="muted">${esc(a.sub || '')}</span></span>${cur && cur.messages.length ? '' : '<button type="button" aria-label="Don’t use this as context" id="ctxX">×</button>'}`;
    const x = $('#ctxX'); if (x) x.onclick = () => { aboutCtx = null; renderCtx(); renderLog() };
  }
  function renderSide() {
    const el = $('#csList'); if (!el) return;
    el.innerHTML = chats.length ? chats.map(c => `<li><a href="#/ask/${c.id}" ${cur && cur.id === c.id ? 'aria-current="page"' : ''}><b>${esc(c.title)}</b><small>${new Date(c.updated).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })} · ${c.messages.filter(m => m.role === 'user').length} question${c.messages.filter(m => m.role === 'user').length > 1 ? 's' : ''}</small></a><button class="iconbtn" data-del="${c.id}" aria-label="Delete this chat">×</button></li>`).join('')
      : '<li class="muted small" style="padding:8px 4px">No chats yet.</li>';
    const ex = $('#exportChat'); if (ex) ex.hidden = !cur || !cur.messages.length;
    const clr = $('#clearChats'); if (clr) clr.hidden = !chats.length;   // nothing to delete
    $$('[data-del]', el).forEach(b => b.onclick = () => { const id = b.dataset.del; live[id]?.abort?.(); chats = chats.filter(c => c.id !== id); persist(); if (cur && cur.id === id) location.hash = '#/ask'; else renderSide() });
    // the list fades at an edge with more chats past it, so a row cut off there reads as more to scroll to
    const edge = () => { const more = el.scrollHeight - el.clientHeight; el.classList.toggle('more-b', more > 1 && el.scrollTop < more - 1); el.classList.toggle('more-t', more > 1 && el.scrollTop > 1) };
    el.onscroll = edge; edge();
    if (!el.lbEdge) { el.lbEdge = new ResizeObserver(edge); el.lbEdge.observe(el) }
  }

  /* --------------------------------------------------------------- log --- */
  function renderLog() {
    const log = $('#chatLog'); if (!log) return;
    const empty = !cur || !cur.messages.length, home = empty && !aboutCtx, more = $('#askMore');
    log.closest('.chat-main').classList.toggle('home', home);
    if (more) { more.hidden = !home; more.innerHTML = home ? homeMore() : '' }
    if (home) {
      log.innerHTML = `<div class="ask-hero">
        <div><h1>What do you need to know?</h1>
        <p class="lead">Answers from the guides, manuals and videos on this computer, with the page or video moment for each point.</p></div>
        <img class="ink-art" src="/ui/ink-pair.svg" alt="" width="240" height="120"></div>`;
      $$('[data-start]', more).forEach(b => b.onclick = () => send(b.dataset.start));
      return;
    }
    if (empty) {
      const st = ABOUT_STARTERS[aboutCtx.kind] || [];
      log.innerHTML = `<div class="chat-empty">
        <div class="ce-mark">${ico('ask')}</div>
        <h1>Chat</h1>
        <p class="lead">Ask about the manuals, guides, transcripts and maps on this device. Open the linked sources to check an answer.</p>
        <div class="starters">${st.map(t => ['ask', t]).map(([i, t]) => `<button class="starter" ${tcStyle(i)} data-start="${esc(t)}"><span class="ico">${ico(i)}</span><span>${esc(t)}</span></button>`).join('')}</div>
        <p class="small muted" style="margin-top:18px">It reads text only: it can’t see inside videos without captions, scanned pages without text, or raw map files.</p></div>`;
      $$('[data-start]', log).forEach(b => b.onclick = () => send(b.dataset.start));
      fitEmpty();
      return;
    }
    log.innerHTML = cur.messages.map((m, i) => m.role === 'user' ? `<div class="msg user"><div class="bubble">${esc(m.content)}</div></div>` : `<div class="msg bot" id="m${i}">${botHtml(m, i)}</div>`).join('');
    wire(log);
  }
  function homeMore() {
    const q = Object.fromEntries(STARTERS), title = id => esc(SHORT[id] || id);
    return `<p class="ask-safe"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4.5 6v5.5c0 4.4 3.2 8.2 7.5 9.5 4.3-1.3 7.5-5.1 7.5-9.5V6z"/><path d="m8.8 12 2.2 2.2 4.2-4.6"/></svg>Runs on this computer. Nothing you ask leaves it.</p>
      <h2 class="ask-h">Start with what matters</h2>
      <div class="ask-cards">${HOME.map(([id, art]) => `<button class="ask-card" ${tcStyle(id)} data-start="${esc(q[id])}">
        <span class="ink-tile"><img src="/ui/ink-${art}.svg" alt="" width="44" height="44"></span><span class="ac-t"><b>${title(id)}</b><span>${esc(q[id])}</span></span>${ico('right', 'ac-go')}</button>`).join('')}</div>
      <div class="ask-learn-head"><h2 class="ask-h">Keep learning</h2><a href="#/library">All skills</a></div>
      <div class="ask-learn">${LEARN.map(([id, art]) => `<a href="#/t/${id}" ${tcStyle(id)}><span class="ink-tile"><img src="/ui/ink-${art}.svg" alt="" width="44" height="44"></span><span><b>${title(id)}</b><small>Step-by-step guide</small></span></a>`).join('')}</div>`;
  }
  // The page itself never scrolls while a chat is empty: in a window too short for every suggestion (or with lines wrapped narrow beside
  // the chats column), the last ones go, a row at a time down to one row, then the note under them, the introduction and the mark.
  function fitEmpty() {
    const e = $('.chat-empty'); if (!e) return;
    const all = $$('.starter', e), extra = ['p.small', '.lead', '.ce-mark'].map(s => $(s, e)).filter(Boolean);
    [...all, ...extra].forEach(x => x.style.removeProperty('display'));
    const over = () => document.scrollingElement.scrollHeight > innerHeight;
    if (!over()) return;
    const shown = all.filter(x => x.offsetWidth);
    for (let k = shown.length; k > 2 && over(); k -= 2) shown.slice(k - 2, k).forEach(x => x.style.display = 'none');
    for (const x of extra) if (over()) x.style.display = 'none';
  }
  addEventListener('resize', () => { if (typeof $ === 'function' && $('.chat-empty')) fitEmpty() });
  function updateBot(i) {
    const el = $('#m' + i); if (!el || !cur) return renderLog();
    const m = cur.messages[i], l = live[cur.id], running = l && l.running && i === cur.messages.length - 1;
    if (running && !m.error && !m.fallback) { patchStream(el, m, i); wire(el); return }
    el.innerHTML = botHtml(m, i); wire(el);
  }
  /* An answer being written changes many times a second. Rebuilding the whole message each time loaded every page thumbnail
     again (they blinked), started the spinner and the progress bar over, and dropped any text being selected. While it is
     written, only the parts that changed are touched. Finished answer paragraphs keep their nodes, so a selection in an
     earlier paragraph stays put while the last, still-growing block is updated. When the answer is done, the message is
     drawn once in full, as before. */
  const kid = (parent, cls) => [...parent.children].find(n => n.classList.contains(cls));
  // patch-answer:start
  // Put new HTML into el without replacing earlier block nodes whose markup has not changed, so a selection in a
  // finished paragraph stays put while the trailing, still-growing block is updated.
  const PATCH_DESCEND = new Set(['UL', 'OL', 'TABLE', 'THEAD', 'TBODY', 'TFOOT', 'DIV', 'BLOCKQUOTE']);
  function sameNode(a, b) {
    if (a.nodeType !== b.nodeType) return false;
    if (a.nodeType === 3) return a.nodeValue === b.nodeValue;
    if (a.nodeType !== 1) return false;
    return a.tagName === b.tagName && a.outerHTML === b.outerHTML;
  }
  function syncAttrs(a, b) {
    for (const at of [...b.attributes]) if (a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value);
    for (const at of [...a.attributes]) if (!b.hasAttribute(at.name)) a.removeAttribute(at.name);
  }
  function syncChildren(dst, src) {
    const want = [...src.childNodes];
    let i = 0;
    while (i < want.length) {
      const b = want[i], a = dst.childNodes[i];
      if (a && sameNode(a, b)) { i++; continue }
      if (a && b && a.nodeType === 1 && b.nodeType === 1 && a.tagName === b.tagName && PATCH_DESCEND.has(a.tagName)) {
        syncAttrs(a, b);
        syncChildren(a, b);
        i++;
        continue;
      }
      break;
    }
    while (dst.childNodes.length > i) dst.removeChild(dst.lastChild);
    for (; i < want.length; i++) dst.appendChild(want[i]);
  }
  function patchAnswer(el, html) {
    if (!html) { while (el.firstChild) el.removeChild(el.firstChild); el.lbHtml = ''; return }
    if (el.lbHtml === html) return;
    const tmp = el.ownerDocument.createElement('div');
    tmp.innerHTML = html;
    syncChildren(el, tmp);
    el.lbHtml = html;
  }
  // patch-answer:end
  // One part of the message: made when it first has something to show, removed when it has nothing (a reset clears the
  // draft), and its HTML set only when that HTML changed. The answer uses patchAnswer so finished paragraphs stay put.
  function region(parent, tag, cls, inner, place) {
    let n = kid(parent, cls);
    if (!inner) { if (n) n.remove(); return }
    if (!n) { n = parent.ownerDocument.createElement(tag); n.className = cls; place(n) }
    if (n.lbHtml !== inner) { n.innerHTML = inner; n.lbHtml = inner }
  }
  function patchStream(el, m, i) {
    const doc = el.ownerDocument, { at, pct } = stage(m);
    let work = kid(el, 'working');
    if (!work) {   // the same parts progress() writes, made here when the message has none yet
      work = doc.createElement('div'); work.className = 'working';
      const stopBtn = doc.createElement('button');
      stopBtn.className = 'btn plain';
      stopBtn.setAttribute('type', 'button');
      stopBtn.setAttribute('data-act', 'stop');
      stopBtn.textContent = 'Stop';
      stopBtn.onclick = stop;
      const ol = doc.createElement('ol'); ol.className = 'wk-stages'; ol.setAttribute('aria-hidden', 'true');
      for (const t of STAGES) { const li = doc.createElement('li'); li.textContent = t; ol.append(li) }
      const bar = doc.createElement('span'); bar.className = 'wk-bar'; bar.setAttribute('aria-hidden', 'true'); bar.append(doc.createElement('span'));
      work.append(doc.createElement('b'), stopBtn, ol, bar);
      el.prepend(work);
    }
    const label = esc(STATES[m.state] || 'Working…') + (m.state === 'starting' && m.pct != null ? ` ${m.pct}%` : ''), b = work.children[0];
    if (b.lbHtml !== label) { b.innerHTML = label; b.lbHtml = label }
    // The Stop button, stage list and bar keep their elements, so focus, the spinner and the bar's sweep carry on.
    [...kid(work, 'wk-stages').children].forEach((li, k) => { const c = stageClass(k, at); if (li.className !== c) li.className = c });
    const bar = kid(work, 'wk-bar'), fill = bar.children[0], width = pct === null ? '' : pct + '%';
    bar.classList.toggle('run', pct === null);
    if (fill.style.width !== width) fill.style.width = width;
    const stepList = m.steps || [], stepHtml = stepList.map(s => `<li>${stepText(s)}</li>`).join('');
    const pKey = progressKey(i);
    let wd = kid(work, 'work-details');
    if (!stepHtml) {
      if (wd) wd.remove();
    } else {
      if (!wd) {
        wd = doc.createElement('details');
        wd.className = 'also work-details';
        wd.setAttribute('data-progress-group', pKey);
        if (progressOpen.get(pKey)) { wd.open = true; wd.setAttribute('open', '') }
        wd.ontoggle = () => progressOpen.set(pKey, isOpen(wd));
        const sum = doc.createElement('summary'), ul = doc.createElement('ul');
        ul.className = 'steps';
        wd.append(sum, ul);
        work.append(wd);
      } else if (wd.getAttribute('data-progress-group') !== pKey) {
        wd.setAttribute('data-progress-group', pKey);
      }
      const sum = wd.children[0], ul = kid(wd, 'steps');
      const sumText = `Search progress (${stepList.length})`;
      if (sum && sum.lbText !== sumText) { sum.textContent = sumText; sum.lbText = sumText }
      if (ul && ul.lbHtml !== stepHtml) { ul.innerHTML = stepHtml; ul.lbHtml = stepHtml }
    }
    const html = m.content ? md(m.content, m) : '';
    let ans = kid(el, 'answer');
    if (!html) { if (ans) ans.remove() }
    else {
      if (!ans) { ans = doc.createElement('div'); ans.className = 'answer'; work.after(ans) }
      patchAnswer(ans, html);
    }

    const found = m.sources || [];
    region(el, 'div', 'prefound', found.length ? sourceGroup(found.slice(0, 6), 'Pages found so far', i, 'found', true) : '', n => el.append(n));
  }
  // sources-finish:start (app/tests/test_chat_steps.py)
  // Retrieved pages remain available as related reading. Only a verified terminal list supports citations.
  const sourcesForFinish = m => m.cited || [];
  // sources-finish:end
  function botHtml(m, i) {
    const l = live[cur.id], running = l && l.running && i === cur.messages.length - 1;
    const steps = (m.steps || []).map(s => `<li>${stepText(s)}</li>`).join('');
    const found = m.sources || [];
    const pKey = progressKey(i);
    let h = '';
    if (running) h += `<div class="working"><b>${esc(STATES[m.state] || 'Working…')}${m.state === 'starting' && m.pct != null ? ` ${m.pct}%` : ''}</b><button type="button" class="btn plain" data-act="stop">Stop</button>${progress(m)}${steps ? `<details class="also work-details" data-progress-group="${esc(pKey)}"${progressOpen.get(pKey) ? ' open' : ''}><summary>Search progress (${m.steps.length})</summary><ul class="steps">${steps}</ul></details>` : ''}</div>`;
    if (m.stopped && !m.error) h += '<p class="notice small">Answer stopped. Any text below may be incomplete.</p>';
    if (m.error) {
      const matching = m.fallback?.length ? ' Here are the pages that best match your question:' : '';
      h += `<div class="ans-error">${ico('warn')}<div><b>${esc(m.error)}</b>${m.offline ? `<p>You can keep browsing and searching.${matching}</p>` : ''}</div></div>`;
    }
    // A message still marked running that nothing is writing any more was cut off, by a reload for instance.
    const cut = !running && m.content && !m.stopped && (m.incomplete || (m.running ? 'interrupted' : null));
    if (cut) { m.incomplete = cut; h += `<div class="ans-error">${ico('warn')}<div><b>${esc(cutText(m))}</b><p>${sourcesForFinish(m).length ? 'Check the linked pages' : 'Check a guide or the library'}, or ask again${cut === 'length' ? ' about it one step at a time' : ''}.</p></div></div>` }
    if (m.content) {
      const [notice, body] = answerParts(m), linked = sourcesForFinish(m);
      h += `<div class="answer">${notice ? `<div class="verified-notice">${md(notice, { cited: linked, running: m.running })}</div><hr>` : ''}<div class="answer-body">${md(body, { cited: m.running ? undefined : bodySources(m), sources: m.running ? m.sources : undefined, running: m.running })}</div></div>`;
    }
    if (cut) h += `<p class="notice small">The answer breaks off here. It is incomplete.</p>`;
    if (running && found.length) h += `<div class="prefound">${sourceGroup(found.slice(0, 6), 'Pages found so far', i, 'found', true)}</div>`;
    if (m.fallback?.length) h += sourceGroup(m.fallback, 'Matching library pages', i, 'fallback', true, true, m.srcType);
    if (!running && m.content) {
      const cited = sourcesForFinish(m);
      if (!m.error && unavailableKeys(m).length) h += `<p class="notice small">${esc(citationWarning(m))}</p>`;
      h += `<div class="legend small"><span><span class="lg-c">1</span> linked to a page or video</span><span><span class="lg-u">dotted</span> the model’s own wording, not linked to a source</span></div>`;
      if (cited.length) h += sourceGroup(cited, 'Sources', i, 'cited', false, false, m.srcType);
      else h += `<p class="notice small">This answer has no linked sources. Treat it as unverified.</p>`;
      const other = (m.consulted || m.sources || []).filter(s => s.kind !== 'place');
      if (other.length) {
        const label = m.cited == null ? 'Related pages found before the answer ended' : 'Also looked at';
        h += `<details class="also"><summary>${label} (${other.length})</summary>${srcCards(other.slice(0, 10), true)}</details>`;
      }
      if ((m.steps || []).length) h += `<details class="also"><summary>How it searched (${m.steps.length} ${m.steps.length === 1 ? 'step' : 'steps'}${m.latency ? `, ${m.latency.total_s}s` : ''})</summary><ul class="steps">${steps}</ul></details>`;
    }
    if (!running) {
      h += `<div class="ans-actions">${m.content ? `<button class="btn plain" data-act="copy" data-i="${i}">Copy</button><button class="btn plain" data-act="save" data-i="${i}">${ico('save')}Save answer</button>` : ''}<button class="btn plain" data-act="export">Export chat</button>${i === cur.messages.length - 1 ? `<button class="btn plain" data-act="retry">Ask again</button>` : ''}</div>`;
    }
    return h;
  }
  function sourceGroup(sources, label, i, kind, compact, fallback = false, type = '') {
    const key = (cur ? cur.id : 'live') + ':' + (i ?? 0) + ':' + kind;
    const open = sourceOpen.has(key) ? sourceOpen.get(key) : fallback || wideSources();
    const filter = kind === 'found' ? '' : srcFilter(sources, type, i);
    return `<details class="chat-sources ${fallback ? 'fallback-sources' : ''}" data-source-group="${esc(key)}"${open ? ' open' : ''}><summary>${esc(label)} <span class="source-count">${sources.length}</span><span class="source-hint">Open a page to check</span></summary>${filter}${srcCards(sources, compact, filter ? type : '')}</details>`;
  }
  function stepText(s) {
    // s.args is the model's own tool call, as it sent it: use only plain text and numbers from it, never convert anything else.
    const plain = v => typeof v === 'string' || typeof v === 'number' ? v : '';
    const raw = s.args && typeof s.args === 'object' ? s.args : {}, r = s.summary || {};
    const a = { query: plain(raw.query), kind: plain(raw.kind), doc_id: plain(raw.doc_id), page: plain(raw.page), pages: raw.pages, article: plain(raw.article) };
    if (s.name === 'search_library') return `Searched “${esc(a.query || '')}”${a.kind && a.kind !== 'any' ? ' (' + esc(a.kind) + 's)' : ''} — ${r.count ?? '…'} passage${r.count === 1 ? '' : 's'}`;
    if (s.name === 'read_pages') {
      const pages = (Array.isArray(a.pages) ? a.pages : [a.pages]).filter(p => typeof p === 'number' || typeof p === 'string');
      return r.error ? 'Tried to read an unknown document' : `Read ${esc(r.title || a.doc_id)}, page${pages.length > 1 ? 's' : ''} ${esc(pages.join(', '))}`;
    }
    if (s.name === 'view_page') return r.error ? 'Couldn’t view that page' : `Looked at the picture of ${esc(r.title || '')}, page ${esc(a.page)}`;
    if (s.name === 'get_timed_transcript') return r.error ? `No transcript for ${esc(r.title || 'that video')}` : `Read the transcript of ${esc(r.title || '')}`;
    if (s.name === 'lookup_place') return `Looked up “${esc(a.query || '')}” on the offline map`;
    if (s.name === 'search_encyclopedia') return `Searched the encyclopedias for “${esc(a.query || '')}” — ${r.count ?? '…'} article${r.count === 1 ? '' : 's'}`;
    if (s.name === 'read_encyclopedia') return r.error ? 'Tried to read an unknown encyclopedia article' : `Read the encyclopedia article “${esc(r.title || a.article)}”`;
    if (s.name === 'found') return `Matched ${s.count} passage${s.count === 1 ? '' : 's'} for your question`;
    return esc(s.name);
  }
  function srcHref(s) {
    if (s.kind === 'place') return `#/map?lat=${s.lat}&lon=${s.lon}&z=16&pin=${encodeURIComponent(s.title || s.name || 'Place from the answer')}`;
    if (s.kind === 'video') return `#/watch/${encodeURIComponent(s.doc_id)}?${s.t != null ? 't=' + Math.floor(s.t) + '&' : ''}from=${encodeURIComponent(here())}`;
    if (s.kind === 'zim' || s.zim) {
      // s.path is already percent-encoded (encyclopedias.ui_path), as on the Encyclopedias page. A row without one
      // gets each part of its key encoded here: article names can hold ?, % and ".
      const path = typeof s.path === 'string' && s.path ? s.path.replace(/^\/?zim\//, '')
        : String(s.zim || s.doc_id || '').replace(/^\/?zim\//, '').split('/').map(encodeURIComponent).join('/');
      return `#/wiki/${path}?from=${encodeURIComponent(here())}`;
    }
    return `#/read/${encodeURIComponent(s.doc_id)}?${s.page ? 'p=' + s.page + '&' : ''}from=${encodeURIComponent(here())}`;
  }
  // What a source is, for the filter above an answer's sources: a page (manuals, PDFs, saved pages), a video, an encyclopedia article or a place on the map.
  const SRC_TYPES = [['page', 'Pages'], ['video', 'Videos'], ['wiki', 'Encyclopedias'], ['place', 'Places']];
  const srcType = s => s.kind === 'video' ? 'video' : s.kind === 'zim' || s.zim ? 'wiki' : s.kind === 'place' ? 'place' : 'page';
  function srcCards(list, compact, type) {
    return `<div class="srccards ${compact ? 'compact' : ''}">${list.map(s => {
      let pv;
      if (s.kind === 'video') pv = `<span class="pv v">${s.thumb ? `<img loading="lazy" alt="" src="${fileUrl(s.thumb)}">` : ''}<span class="pg">${s.t != null ? clock(s.t) : 'video'}</span></span>`;
      else if (s.kind === 'pdf' && s.page) pv = `<span class="pv"><img loading="lazy" alt="" src="/api/page/${encodeURIComponent(s.doc_id)}/${s.page}.png?w=300" onerror="this.remove()"><span class="pg">p. ${s.page}</span></span>`;
      else pv = `<span class="pv w">${ico(s.kind === 'zim' || s.zim ? 'wiki' : s.kind === 'place' ? 'pin' : 'page')}</span>`;
      const where = s.kind === 'video' ? (s.t != null ? 'at ' + clock(s.t) : '') : s.page ? `page ${s.page}${s.pages ? ' of ' + s.pages : ''}` : '';
      return `<a class="srccard" href="${esc(srcHref(s))}" id="src-${esc(s.key || '')}" data-type="${srcType(s)}"${type && srcType(s) !== type ? ' hidden' : ''}>${pv}<span class="sc-body">${s.key ? `<span class="sc-key">${esc(s.key.replace(/^S/, ''))}</span>` : ''}<b>${esc(s.title)}</b>
        <small>${esc(s.publisher || '')}${s.year ? ' · ' + esc(s.year) : ''}${where ? ' · ' + where : ''}${s.trust ? ' · ' + esc(s.trust) : ''}</small>
        ${!compact && s.excerpt ? `<span class="sc-ex">“${esc(s.excerpt.slice(0, 220))}${s.excerpt.length > 220 ? '…' : ''}”</span>` : ''}
        ${s.image ? '<span class="sc-tag">diagram viewed</span>' : ''}</span></a>`;
    }).join('')}</div>`;
  }
  // Buttons that show one type of source at a time, with how many of each. Only when the sources are of two types or more.
  function srcFilter(list, type, i) {
    const n = {}; for (const s of list) n[srcType(s)] = (n[srcType(s)] || 0) + 1;
    const types = SRC_TYPES.filter(([t]) => n[t]);
    if (types.length < 2) return '';
    const on = type || '';
    const btn = (t, label, count) => `<button type="button" class="chip" data-type="${t}" aria-pressed="${t === on ? 'true' : 'false'}">${label} <small>${count}</small></button>`;
    return `<div class="srcfilter" role="group" aria-label="Show sources by type"${i != null ? ` data-i="${i}"` : ''}>${btn('', 'All', list.length)}${types.map(([t, label]) => btn(t, label, n[t])).join('')}</div>`;
  }
  // Show only the cards of one type (or all of them, for ''), in the cards that follow this filter.
  function showType(filter, type) {
    $$('button', filter).forEach(b => b.setAttribute('aria-pressed', String(b.dataset.type === type)));
    const cards = filter.nextElementSibling;
    if (cards) $$('.srccard', cards).forEach(c => { c.hidden = !!type && c.dataset.type !== type });
    const m = cur && cur.messages[+filter.dataset.i];
    if (m) m.srcType = type;
  }

  /* markdown-lite with citation chips; sentences without a citation are marked as the model's own wording */
  function unavailableKeys(m) {
    return Array.isArray(m.invalid) ? m.invalid.filter(k => typeof k === 'string' && /^[SM]\d+$/.test(k)) : [];
  }
  function citationWarning(m) {
    return `This answer is unverified. Evidence for these citation keys was unavailable: ${unavailableKeys(m).join(', ')}.`;
  }
  function answerParts(m) {
    const notice = m.verifiedNotice, prefix = notice + '\n\n---\n\n';
    return notice && m.content.startsWith(prefix) ? [notice, m.content.slice(prefix.length)] : ['', m.content];
  }
  function bodySources(m) {
    const invalid = new Set(unavailableKeys(m));
    return sourcesForFinish(m).filter(s => !invalid.has(s.key));
  }
  function md(text, { cited, sources, running }) {
    const keys = new Set((cited || sources || []).map(s => s.key));
    const hasCitation = s => Array.from(s.matchAll(/\[([SM]\d+)\]/g)).some(([, k]) => keys.has(k));
    const cite = k => keys.has(k) ? `<a class="cite" href="#src-${k}" data-key="${k}" title="Source ${k}">${k.replace(/^S/, '')}</a>` : `[${k}]`;
    const inline = s => esc(s).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/(^|\W)\*(?!\s)(.+?)\*(?=\W|$)/g, '$1<em>$2</em>')
      .replace(/\[([SM]\d+)\]/g, (_, k) => cite(k));
    const lines = text.replace(/\r/g, '').split('\n');
    let out = '', list = null, section = 'main', table = null, before = '';
    const close = () => { if (list) { out += `</${list}>`; list = null } };
    // A table the model copied from a source. It counts as cited when a key is in it or in the line just before it, as the instructions ask.
    // Cells split on bare pipes only: "\|" is a pipe inside a cell.
    const cells = r => {
      const s = r.replace(/^\|/, '').replace(/(?<!\\)\|$/, ''), c = [];
      let cur = '';
      for (let i = 0; i < s.length; i++) {
        if (s[i] === '\\' && s[i + 1] === '|') { cur += '|'; i++ } else if (s[i] === '|') { c.push(cur.trim()); cur = '' } else cur += s[i];
      }
      c.push(cur.trim());
      return c;
    };
    const SEP = /^\|?(\s*:?-{2,}:?\s*\|)*\s*:?-{2,}:?\s*\|?$/;
    const flush = () => {
      if (!table) return;
      const head = table.length > 1 && SEP.test(table[1]) ? cells(table[0]) : null, rows = table.slice(head ? 2 : 0).filter(r => !SEP.test(r)).map(cells);
      const cited = section !== 'main' || running || hasCitation(table.join(' ') + ' ' + before);
      const no = cited ? '' : ' title="Not linked to a source"', width = head ? head.length : (rows[0] || []).length;
      // A row with more or fewer cells than the header would put numbers under the wrong heading, so show the lines as written.
      if (rows.some(r => r.length !== width)) out += `<p class="ans-raw${cited ? '' : ' uncited'}"${no}>${table.map(inline).join('<br>')}</p>`;
      else out += `<div class="ans-table${cited ? '' : ' uncited'}"${no}><table>${head ? `<thead><tr>${head.map(c => `<th>${inline(c)}</th>`).join('')}</tr></thead>` : ''}<tbody>${rows.map(r => `<tr>${r.map(c => `<td>${inline(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
      table = null; before = '';  // a key before one table says nothing about the next
    };
    const mark = raw => {  // wrap sentences that carry no citation (main sections only)
      if (section !== 'main' || running) return inline(raw);
      return raw.split(/(?<=[.!?])\s+(?=[A-Z(“"])/).map(sn => hasCitation(sn) || sn.replace(/\*|_/g, '').trim().length < 28 || /:$/.test(sn.trim()) ? inline(sn) : `<span class="uncited" title="Not linked to a source">${inline(sn)}</span>`).join(' ');
    };
    for (let ln of lines) {
      const t = ln.trim();
      if (/^\|.*\|$/.test(t)) { close(); (table = table || []).push(t); continue }
      flush();
      if (!t) { close(); before = ''; continue }
      before = t;
      const head = /^#{1,4}\s+(.*)$/.exec(t) || /^\*\*([^*]+:)\*\*$/.exec(t) || /^\*\*([^*]+)\*\*:?$/.exec(t);
      const hText = head ? head[1] : '';
      const sec = /not found in the library/i.test(t) ? 'missing' : /sources disagree/i.test(t) ? 'disagree' : /own reasoning/i.test(t) ? 'reasoning' : null;
      if (sec || head) {
        close();
        if (out.includes('<div class="sec-')) out += '</div>';
        section = sec || (head ? 'main' : section);
        if (sec) { out += `<div class="sec-${sec}"><h4>${sec === 'missing' ? 'Not found in the library' : sec === 'disagree' ? 'Sources disagree' : 'The model’s own reasoning — not from the library'}</h4>`; const rest = t.replace(/^[#*\s]*(not found in the library|sources disagree|my own reasoning \(not from the library\)|my own reasoning)[:*\s]*/i, ''); if (rest) out += `<p>${inline(rest)}</p>`; continue }
        out += `<h4>${inline(hText.replace(/:$/, ''))}</h4>`; continue;
      }
      const ul = /^[-*•]\s+(.*)$/.exec(t), ol = /^(\d+)[.)]\s+(.*)$/.exec(t);
      if (ul || ol) {
        const want = ul ? 'ul' : 'ol';
        if (list !== want) { close(); out += `<${want}>`; list = want }
        out += `<li>${mark(ul ? ul[1] : ol[2])}</li>`; continue;
      }
      close(); out += `<p>${mark(t)}</p>`;
    }
    flush(); close();
    if (out.includes('<div class="sec-')) out += '</div>';
    return out;
  }

  function wire(el) {
    $$('[data-act]', el).forEach(b => b.onclick = () => {
      const i = +b.dataset.i, m = cur.messages[i];
      if (b.dataset.act === 'stop') stop();
      if (b.dataset.act === 'copy') { navigator.clipboard?.writeText(plain(m)).then(() => toast('Copied'), () => toast('Couldn’t copy')) }
      if (b.dataset.act === 'save') {
        const q = cur.messages[i - 1]?.content || cur.title;
        toggleSave({ key: `a:${cur.id}:${i}`, title: 'Answer: ' + q.slice(0, 80), href: '#/ask/' + cur.id, sub: `${(m.cited || []).length} sources · ${new Date().toLocaleDateString()}` }, null);
      }
      if (b.dataset.act === 'export') exportChat(cur);
      if (b.dataset.act === 'retry') { const q = cur.messages[cur.messages.length - 2]?.content; cur.messages.splice(-2, 2); send(q) }
    });
    $$('[data-source-group]', el).forEach(d => d.ontoggle = () => sourceOpen.set(d.dataset.sourceGroup, isOpen(d)));
    $$('[data-progress-group]', el).forEach(d => d.ontoggle = () => progressOpen.set(d.dataset.progressGroup, isOpen(d)));
    $$('.srcfilter button', el).forEach(b => b.onclick = () => { showType(b.parentNode, b.dataset.type); persist() });
    // citation chips scroll to their card instead of changing the route; open collapsed groups and reveal filtered-out cards
    $$('a.cite', el).forEach(a => a.onclick = e => {
      e.preventDefault();
      const c = $('#src-' + a.dataset.key, el.closest('.msg') || el);
      if (!c) return;
      const group = c.closest('details');
      if (group) {
        group.open = true;
        if (group.dataset && group.dataset.sourceGroup) sourceOpen.set(group.dataset.sourceGroup, true);
      }
      if (c.hidden) {
        const f = c.parentNode && c.parentNode.previousElementSibling;
        if (f && f.matches('.srcfilter')) { showType(f, ''); persist() }
      }
      const reduce = typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
      c.scrollIntoView({ block: 'center', behavior: reduce ? 'auto' : 'smooth' });
      c.classList.add('flash');
      setTimeout(() => c.classList.remove('flash'), 1200);
    });
    $$('.srcfilter', el).forEach(f => { const type = (cur && cur.messages[+f.dataset.i] && cur.messages[+f.dataset.i].srcType) || ''; if (type) showType(f, type) });
  }
  function draftWarning(m) {
    if (unavailableKeys(m).length) return citationWarning(m);
    if (m.stopped) return 'Answer stopped; may be incomplete.';
    if (m.error) return 'Answer failed; any text may be incomplete.';
    if (m.running) return 'Answer still in progress.';
    return m.complete === false ? 'This answer is incomplete.' : '';
  }
  function plain(m) {
    const links = (text, sources) => {
      const keys = new Set(sources.map(s => s.key));
      return text.replace(/\[([SM]\d+)\]/g, (marker, k) => keys.has(k) ? `[${k.replace(/^S/, '')}]` : marker);
    };
    const [notice, body] = answerParts(m), warning = unavailableKeys(m).length ? citationWarning(m) : (m.incomplete ? '' : draftWarning(m));
    let t = (warning ? `[${warning}]\n\n` : '') + (notice ? links(notice, m.cited || []) + '\n\n---\n\n' : '') + links(body, bodySources(m));
    if (m.incomplete) t = `${cutText(m)}\n\n${t}\n\n(The answer breaks off here.)`;
    if ((m.cited || []).length) t += '\n\nSources:\n' + m.cited.map(s => `[${s.key.replace(/^S/, '')}] ${s.title} — ${s.publisher || ''}${s.year ? ', ' + s.year : ''}${s.page ? ', page ' + s.page : ''}${s.t != null ? ', at ' + clock(s.t) : ''}  ${s.kind === 'place' ? '(offline map reference)' : srcHref(s).replace(/&?from=[^&]*/, '')}`).join('\n');
    return t;
  }
  function exportChat(c) {
    let md = `# ${exportText(c.title)}\n\nExported from Lastbook (offline library) on ${new Date().toLocaleString()}.\nAnswers were written by a local AI model from the library's documents. Check the linked pages; get trained help for anything serious.\n`;
    for (const m of c.messages) {
      if (m.role === 'user') { md += `\n## Question\n\n${exportText(m.content)}\n`; continue }
      const w = !m.content ? draftWarning(m) : '';
      md += `\n## Answer\n\n${w ? `[${exportText(w)}]\n\n` : ''}${m.content ? exportText(plain(m)) : '(No written answer.)'}${m.fallback?.length ? '\n\nMatching library pages:\n' + m.fallback.map(s => exportText(s.title) + (s.page ? ', page ' + s.page : '') + (s.kind === 'place' ? '' : ' ' + srcHref(s).replace(/&?from=[^&]*/, ''))).join('\n') : ''}\n`;
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([md], { type: 'text/markdown' }));
    a.download = `lastbook-chat-${new Date().toISOString().slice(0, 10)}.md`;
    document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove() }, 500);
    toast('Chat export requested. Check your downloads.');
  }
  // Export conversation and library references only, never diagnostics, origins or storage metadata.
  function exportText(value) {
    return String(value || '').replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f]/g, '')
      .replace(/\b(Bearer)\s+[^\s]+/gi, '$1 [redacted]')
      .replace(/\b(api[_ -]?key|access[_ -]?token|password|secret)\s*[:=]\s*(?:"[^"]*"|'[^']*'|[^\s,;]+)/gi, '$1=[redacted]')
      .replace(/(?:\/Users\/|\/home\/|[A-Z]:\\Users\\)[^\s)"<>]+/gi, '[local path]');
  }
  // Earlier answers' [S#] keys only mean something inside their own turn; give the model readable references instead.
  function history_(c) {
    return c.messages.filter(m => {
      if (!m.content) return false;
      if (m.role === 'user') return true;
      const done = m.complete === true || (m.complete == null && Array.isArray(m.cited) && Array.isArray(m.consulted));
      return done && !m.stopped && !m.incomplete && !m.error && !m.running && !unavailableKeys(m).length;
    }).map(m => {
      if (m.role !== 'assistant') return { role: m.role, content: m.content };
      const map = Object.fromEntries((m.cited || []).map(s => [s.key, s]));
      return { role: 'assistant', content: m.content.replace(/\[([SM]\d+)\]/g, (_, k) => map[k] ? `(${map[k].title}${map[k].page ? ', p. ' + map[k].page : ''}${map[k].t != null ? ', ' + clock(map[k].t) : ''})` : '') };
    });
  }

  /* -------------------------------------------------------------- send --- */
  async function send(text) {
    text = (text || '').trim();
    if (!text) return;
    if (!cur) {
      cur = { id: newId(), title: text.slice(0, 70), created: Date.now(), updated: Date.now(), messages: [], about: aboutCtx ? aboutCtx.about : null, aboutInfo: aboutCtx };
      chats.unshift(cur);
      history.replaceState(null, '', '#/ask/' + cur.id);
    }
    const c = cur;
    c.messages.push({ role: 'user', content: text });
    const m = { role: 'assistant', content: '', state: 'thinking', steps: [], sources: [], running: true };
    c.messages.push(m);
    c.updated = Date.now(); persist();
    const ta = $('#chatIn'); if (ta) { ta.value = ''; autosize() }
    const idx = c.messages.length - 1, ctl = new AbortController();
    live[c.id] = { running: true, abort: () => ctl.abort() };
    renderSide(); renderCtx(); renderLog(); setBusy(true); scrollEnd(true);
    const redraw = throttle(() => { if (cur === c) { updateBot(idx); scrollEnd() } }, 80);
    let ended = false;      // the server said how the answer ended: `done`, `error` or `stopped`
    try {
      const st = await getStatus(ctl.signal);
      if (ctl.signal.aborted) throw new DOMException('Stopped', 'AbortError');
      if (!st.online) throw Object.assign(new Error('offline'), { offline: true, why: st.local ? localLine(st.local)[1] : st.server && `The model server at ${st.server.address} is not answering. Check that it is running.` });
      const r = await fetch('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ messages: history_(c), about: c.about }), signal: ctl.signal });
      if (!r.ok || !r.body) throw new Error('The server refused the question (' + r.status + ').');
      const rd = r.body.getReader(), dec = new TextDecoder();
      let buf = '';
      for (;;) {
        const { value, done } = await rd.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let k;
        while ((k = buf.indexOf('\n\n')) >= 0) {
          const chunk = buf.slice(0, k); buf = buf.slice(k + 2);
          if (!chunk.startsWith('data:')) continue;
          let ev; try { ev = JSON.parse(chunk.slice(5)) } catch { continue }
          onEvent(m, ev);
          if (ev.type === 'done' || ev.type === 'error' || ev.type === 'stopped') ended = true;
          redraw();
        }
      }
      if (!ended && !m.content && !m.error) m.error = 'The answer stopped unexpectedly.';
      if (m.offline && !m.fallback) await fallback(m, text, ctl.signal);   // the model went away: wait for matching pages before saving and drawing
    } catch (e) {
      if (e.name === 'AbortError') { m.stopped = true; if (!m.content) m.error = 'Stopped.' }
      else if (e.offline || /model_unavailable/.test(e.message)) { m.offline = true; m.error = e.why || 'The local assistant model isn’t running right now.'; await fallback(m, text, ctl.signal) }
      else if (e instanceof TypeError) { m.disconnected = true; m.error = 'The connection was lost before the answer finished.' }
      else m.error = e.message || 'Something went wrong.';
    }
    // Text with no `done` behind it (`done` sets `cited`) is only part of an answer, unless the person stopped it.
    if (m.content && !m.stopped && m.cited == null) {
      m.incomplete = m.disconnected ? 'disconnected' : 'interrupted';
      if (!ended) delete m.error;      // a broken connection's own words ("network error") say less than the notice
    }
    delete m.disconnected;
    if (m.stopped && m.content && !m.content.endsWith('(Stopped.)')) m.content += '\n\n(Stopped.)';
    if (!m.complete && !m.consulted && !m.fallback?.length && !m.cited?.length) m.consulted = m.sources;
    m.running = false; delete m.state;
    live[c.id].running = false;
    c.updated = Date.now(); persist();
    if (cur === c) { updateBot(idx); setBusy(false); scrollEnd(); const t = $('#chatIn'); if (t && matchMedia('(hover:hover)').matches) t.focus({ preventScroll: true }) }
  }
  function onEvent(m, ev) {
    if (ev.type === 'runtime' && ['queued', 'prompt', 'generation'].includes(ev.phase)) m.state = ev.phase;
    else if (ev.type === 'state') { m.state = ev.state; m.pct = ev.pct }
    else if (ev.type === 'found') m.steps.push({ name: 'found', count: ev.count });
    else if (ev.type === 'tool') { if (ev.phase === 'start') m.steps.push({ name: ev.name, args: ev.args }); else { const s = [...m.steps].reverse().find(x => x.name === ev.name && !x.summary); if (s) s.summary = ev.summary } m.state = 'searching' }
    else if (ev.type === 'sources') m.sources = ev.sources;
    else if (ev.type === 'delta') m.content += ev.text;
    else if (ev.type === 'reset') m.content = '';
    else if (ev.type === 'done') {
      if (ev.incomplete) m.incomplete = ev.incomplete;
      m.content = ev.answer; m.cited = ev.sources; m.consulted = ev.consulted; m.invalid = ev.invalid; m.latency = ev.latency;
      m.complete = !ev.incomplete && !unavailableKeys(m).length;
      if (!m.complete && unavailableKeys(m).length) m.error = citationWarning(m);
    }
    else if (ev.type === 'error') {
      if (ev.incomplete) m.incomplete = ev.incomplete;
      if (ev.error === 'invalid_citations') {
        m.complete = false; m.content = ev.answer ?? m.content; m.cited = ev.verified_sources || [];
        m.consulted = ev.consulted || []; m.invalid = ev.invalid; m.verifiedNotice = ev.verified_notice;
        m.error = citationWarning(m);
      }
      else if (ev.error === 'model_unavailable') { m.offline = true; m.error = ev.text }
      else {
        m.error = ev.text;
        if (ev.answer != null) m.content = ev.answer;
        if (ev.verified_notice) m.verifiedNotice = ev.verified_notice;
        if (Array.isArray(ev.verified_sources)) {
          m.cited = ev.verified_sources;
          if (Array.isArray(ev.consulted)) m.consulted = ev.consulted;
          if (Array.isArray(ev.invalid)) m.invalid = ev.invalid;
        } else if (ev.sources) {
          if (m.content) { if (!m.sources?.length) m.sources = ev.sources } else m.fallback = ev.sources.slice(0, 8);
        }
      }
    }
    else if (ev.type === 'stopped') m.stopped = true;
  }
  async function fallback(m, q, signal) {
    // the server reads the first 200 characters only, and a very long question would exceed the URL limit
    try { if (signal?.aborted) return; const d = await api('/api/retrieve?q=' + encodeURIComponent([...q].slice(0, 200).join('')) + '&k=8', { signal }); m.fallback = d.results.map((r, i) => ({ ...r, key: '' })); if (!m.fallback.length) m.error += ' The library search also found nothing for this question.' }
    catch (e) { if (e.name === 'AbortError') { m.stopped = true; return } m.fallback = []; m.searchError = true; m.error += ' The library search did not work either.' }
  }
  function stop() { if (cur && live[cur.id]) live[cur.id].abort() }
  function setBusy(on) {
    const b = $('#sendBtn'); if (!b) return;
    b.innerHTML = on ? '<span class="stopsq"></span>' : ico('up');
    b.setAttribute('aria-label', on ? 'Stop the answer' : 'Send');
    b.classList.toggle('stop', on);
  }
  function scrollEnd(force) {
    const near = innerHeight + scrollY > document.body.scrollHeight - 260;
    if (force || near) requestAnimationFrame(() => scrollTo(0, document.body.scrollHeight));
  }
  function throttle(f, ms) { let t = 0, p = null; return () => { const n = Date.now(); if (n - t > ms) { t = n; f() } else { clearTimeout(p); p = setTimeout(() => { t = Date.now(); f() }, ms) } } }

  return { page, count };
})();
