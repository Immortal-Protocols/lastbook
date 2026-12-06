'use strict';
function tr(key, params, fallback) {
  const text = globalThis.LastbookI18n?.t?.(key, params);
  if (text != null) return text;
  if (params && typeof fallback === 'string') {
    return fallback.replace(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (_, n) => (params[n] != null ? String(params[n]) : '{' + n + '}'));
  }
  return fallback;
}
globalThis.lastbookTr = tr;
function trResult(key, params, fallback) {
  const result = globalThis.LastbookI18n?.resolve?.(key, params);
  return result || { text: tr(key, params, fallback), locale: 'en' };
}
function localizedHtml(result) {
  const direction = globalThis.LastbookI18n?.direction?.(result.locale);
  return `<span lang="${esc(result.locale)}"${direction === 'rtl' ? ' dir="rtl"' : ''}>${esc(result.text ?? '')}</span>`;
}
function trHtml(key, params, fallback) { return localizedHtml(trResult(key, params, fallback)); }
function chatDate(value, options) {
  const date = value instanceof Date ? value : new Date(value);
  if (!Number.isFinite(date.getTime())) return '';
  try {
    const formatted = globalThis.LastbookI18n?.date?.(date, options);
    if (formatted != null) return formatted;
    return options && ('dateStyle' in options || 'timeStyle' in options)
      ? date.toLocaleString(undefined, options)
      : date.toLocaleDateString(undefined, options);
  } catch { return '' }
}
const CHAT_ERROR_KEYS = ['chat.stoppedUnexpectedly', 'chat.stopped', 'chat.modelNotRunning', 'chat.internalError',
  'chat.emptyResponse', 'chat.serverRefused', 'chat.modelServerNotAnswering', 'chat.wrongFile', 'chat.memoryEstimate',
  'chat.startFailed', 'app.errorGeneric'];
function matchLegacyError(text) {
  const catalogs = [['en', globalThis.lastbookI18nEnglish || {}], ...Object.entries(globalThis.lastbookI18nLocales || {})];
  const match = source => {
    if (typeof source !== 'string') return null;
    for (const [, catalog] of catalogs) for (const key of CHAT_ERROR_KEYS) {
      const template = catalog[key];
      if (typeof template !== 'string') continue;
      const names = [...template.matchAll(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g)].map(m => m[1]);
      const parts = template.split(/\{[A-Za-z_][A-Za-z0-9_]*\}/g);
      const escaped = value => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      const pattern = new RegExp('^' + parts.map((part, i) => escaped(part) + (i < names.length ? '([\\s\\S]*?)' : '')).join('') + '$');
      const found = source.match(pattern);
      if (found) return { key, params: Object.fromEntries(names.map((name, i) => [name, found[i + 1]])) };
    }
    return null;
  };
  if (text === 'stopped') return { parts: [{ key: 'chat.stopped', params: null }] };
  const direct = match(text);
  if (direct) return { parts: [{ key: direct.key, params: direct.params }] };
  for (const [, catalog] of catalogs) {
    const suffix = catalog['chat.fallbackNothing'];
    if (typeof suffix !== 'string' || !text.endsWith(suffix)) continue;
    const first = match(text.slice(0, -suffix.length).trimEnd());
    if (first) return { parts: [{ key: first.key, params: first.params }, { key: 'chat.fallbackNothing', params: null }] };
  }
  return null;
}
function errorParts(m) {
  if (Array.isArray(m?.errorInfo?.parts)) return m.errorInfo.parts;
  if (m?.errorInfo?.key) return [{ key: m.errorInfo.key, params: m.errorInfo.params || null, fallback: m.errorInfo.fallback }];
  if (m?.errorInfo?.text != null) return [{ text: m.errorInfo.text, locale: m.errorInfo.locale || 'en' }];
  if (m?.errorKey || m?.error_key) return [{ key: m.errorKey || m.error_key, params: m.errorParams || m.error_params || null, fallback: m.errorFallback }];
  if (!m?.error) return [];
  const legacy = matchLegacyError(String(m.error));
  return legacy ? legacy.parts : [{ text: String(m.error), locale: 'en' }];
}
function errorResult(part) { return part.key ? trResult(part.key, part.params || null, part.fallback) : { text: part.text || '', locale: part.locale || 'en' } }
function chatErrorResult(m) { return errorParts(m).map(errorResult) }
function chatErrorHtml(m) { return chatErrorResult(m).map(localizedHtml).join('') }
function chatErrorText(m) { return chatErrorResult(m).map(result => result.text).join('') }
function contentText(m) {
  const text = String(m?.content || '');
  if (!m?.stopped) return text;
  const catalogs = [globalThis.lastbookI18nEnglish || {}, ...Object.values(globalThis.lastbookI18nLocales || {})];
  for (const catalog of catalogs) {
    const stopped = catalog['chat.stopped'];
    if (typeof stopped !== 'string') continue;
    const suffix = '\n\n(' + stopped + ')';
    if (text.endsWith(suffix)) return text.slice(0, -suffix.length);
  }
  return text;
}
/* "Ask the library" — chat with the local model, grounded in the library. Conversations stay on this device only. */
const Chat = (() => {
  const chatResult = (key, params, fallback) => globalThis.LastbookI18n?.resolve?.(key, params)
    || { text: tr(key, params, fallback), locale: 'en' };
  const chatHtml = result => {
    const direction = globalThis.LastbookI18n?.direction?.(result.locale);
    return `<span lang="${esc(result.locale)}"${direction === 'rtl' ? ' dir="rtl"' : ''}>${esc(result.text ?? '')}</span>`;
  };
  const chatDate = (value, options) => {
    const date = value instanceof Date ? value : new Date(value);
    if (!Number.isFinite(date.getTime())) return '';
    try {
      const formatted = globalThis.LastbookI18n?.date?.(date, options);
      if (formatted != null) return formatted;
      return options && ('dateStyle' in options || 'timeStyle' in options)
        ? date.toLocaleString(undefined, options)
        : date.toLocaleDateString(undefined, options);
    } catch { return '' }
  };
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
  const ABOUT_STARTERS = { doc: ['chat.explainPage', 'chat.pageWarnings', 'chat.videoForThis'],
    video: ['chat.summariseVideo', 'chat.videoSafety', 'chat.findManual'],
    topic: ['chat.doFirst', 'chat.importantWarnings', 'chat.whichVideo'] };
  // Where an answer is: search, then read, then write (none yet while the local AI starts). A later round can search again, so a step can light up a second time.
  const STAGES = ['search', 'read', 'write'], STAGE_AT = { starting: -1, thinking: 0, searching: 0, reading: 1, writing: 2 };
  function stateHtml(state) {
    switch (state) {
      case 'starting': return trHtml('chat.state.starting', null, 'Starting the local AI…');
      case 'thinking': return trHtml('chat.state.thinking', null, 'Thinking…');
      case 'searching': return trHtml('chat.state.searching', null, 'Searching the library…');
      case 'reading': return trHtml('chat.state.reading', null, 'Reading the pages it found…');
      case 'writing': return trHtml('chat.state.writing', null, 'Writing the answer…');
      default: return trHtml('chat.working', null, 'Working…');
    }
  }
  function stageHtml(key) {
    switch (key) {
      case 'search': return trHtml('chat.stage.search', null, 'Search');
      case 'read': return trHtml('chat.stage.read', null, 'Read');
      default: return trHtml('chat.stage.write', null, 'Write');
    }
  }
  // The stage the answer is at, and how far the local AI has loaded (null: no figure, so the bar sweeps).
  const stage = m => ({ at: STAGE_AT[m.state] ?? 0, pct: m.state === 'starting' && m.pct != null ? Math.max(0, Math.min(100, +m.pct || 0)) : null });
  const stageClass = (i, at) => i < at ? 'done' : i === at ? 'now' : '';
  function progress(m) {
    const at = STAGE_AT[m.state] ?? 0, pct = m.state === 'starting' && m.pct != null ? Math.max(0, Math.min(100, +m.pct || 0)) : null;
    const stages = STAGES.map((key, i) => `<li class="${i < at ? 'done' : i === at ? 'now' : ''}">${stageHtml(key)}</li>`).join('');
    return `<ol class="wk-stages" aria-hidden="true">${stages}</ol><span class="wk-bar${pct === null ? ' run' : ''}" aria-hidden="true"><span${pct === null ? '' : ` style="width:${pct}%"`}></span></span>`;
  }
  let chats = load(), live = {};   // live[chatId] = {abort, state, steps}
  let status = null;

  function load() { try { return JSON.parse(localStorage.getItem('sg.chats')) || [] } catch { return [] } }
  const keep = () => { try { return localStorage.getItem('sg.chatKeep') !== 'no' } catch { return true } };
  function persist() { if (!keep()) return; try { localStorage.setItem('sg.chats', JSON.stringify(chats.slice(0, 60))) } catch { } }
  const byId = id => chats.find(c => c.id === id);
  const newId = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
  const count = () => chats.length;

  async function getStatus() {
    try { status = await (await fetch('/api/assistant/status')).json() } catch { status = { online: false, error: 'server' } }
    return status;
  }

  /* ---------------------------------------------------------------- page -- */
  let root = null, cur = null, aboutCtx = null;
  async function page(main, parts, q, options = {}) {
    root = main;
    const id = parts[0];
    cur = id ? byId(id) : null;
    if (id && !cur) { swap('#/ask'); return }
    const about = q.get('about'), me = routeSeq;
    const ctx = !cur && about ? await describe(about) : (cur && cur.about ? cur.aboutInfo : null);
    if (stale(me)) return;   // the person has gone to another page: the chat now open keeps its own context
    aboutCtx = ctx;
    document.title = (cur ? cur.title : tr('nav.chat', null, 'Chat')) + ' · Lastbook';
    $('#tbTitle').textContent = cur ? cur.title : tr('nav.chat', null, 'Chat');
    const conversations = trResult('chat.conversations', null, 'Conversations');
    main.innerHTML = `<div class="chat">
      <aside class="chat-side" id="chatSide" aria-label="${esc(conversations.text)}" lang="${esc(conversations.locale)}">
        <div class="cs-head"><b data-i18n="library.chats">${tr('library.chats', null, 'Chats')}</b><button class="iconbtn" id="closeSide" aria-label="${tr('chat.closeList', null, "Close chat list")}">${ico('back')}</button></div>
        <a class="btn plain" href="#/ask" id="newChat2">${ico('ask')}<span data-i18n="chat.new">New chat</span></a>
        <ul class="cs-list" id="csList"></ul>
        <div class="cs-privacy">
          <label><input type="checkbox" id="keepChats" ${keep() ? 'checked' : ''}> ${tr('chat.keepHistory', null, 'Keep chat history on this device')}</label>
          <p class="small muted" data-i18n="chat.stayOnDevice">Chats stay on this device. Nothing is sent anywhere except this computer’s own assistant.</p>
          <button class="btn plain" id="clearChats" data-i18n="chat.deleteAll">Delete all chats</button>
        </div>
      </aside>
      <section class="chat-main">
        <div class="chat-top">
          <button class="btn plain chat-histbtn" id="openSide" aria-label="${esc(tr('chat.showList', null, 'Show chats'))}" data-i18n-aria-label="chat.showList">${ico("clock")}<span data-i18n="library.chats">Chats</span></button>
          <div class="chat-status" id="chatStatus" aria-live="polite"></div>
          <a class="btn plain" href="#/ask" id="newChat" aria-label="${esc(tr('chat.new', null, 'New chat'))}" data-i18n-aria-label="chat.new">${ico('ask')}<span data-i18n="chat.newShort">New</span></a>
        </div>
        ${q.get('from') && !cur ? `<div style="margin:2px 0 8px">${backButton(q.get('from'))}</div>` : ''}
        <div class="ai-setup" id="aiSetup" hidden></div>
        <div class="chat-log" id="chatLog" role="log" aria-live="polite" aria-label="${esc(tr('chat.conversation', null, 'Conversation'))}" data-i18n-aria-label="chat.conversation"></div>
        <form class="composer" id="composer">
          <div class="ctxchip" id="ctxChip" hidden></div>
          <div class="comp-row">
            <label class="sr" for="chatIn" data-i18n="chat.yourQuestion">Your question</label>
            <textarea id="chatIn" rows="1" placeholder="${esc(tr('chat.placeholder', null, 'Ask a question…'))}" data-i18n-placeholder="chat.placeholder" enterkeyhint="send"></textarea>
            <button class="sendbtn" id="sendBtn" aria-label="${esc(tr('chat.send', null, 'Send'))}" data-i18n-aria-label="chat.send">${ico("up")}</button>
          </div>
          <p class="comp-note" data-i18n="chat.disclaimer">Answers come from the library on this computer and can be wrong. Check the linked pages; get trained help for anything serious.</p>
        </form>
        <div class="ask-more" id="askMore" hidden></div>
      </section></div>`;
    renderSide(); renderCtx(); renderLog(); setBusy(!!busy());   // back on a chat whose answer is still being written: its Stop button
    const ta = $('#chatIn');
    ta.addEventListener('input', autosize);
    ta.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); $('#composer').requestSubmit() }
      if (e.key === 'Escape') stop();
    });
    $('#composer').addEventListener('submit', e => { e.preventDefault(); if (busy()) { if (e.submitter) stop(); return } send(ta.value) });   // Enter while an answer is written leaves it be: only the Stop button stops it
    $('#openSide').onclick = () => side(true);
    $('#closeSide').onclick = () => side(false);
    $('#keepChats').onchange = e => {
      try { localStorage.setItem('sg.chatKeep', e.target.checked ? 'yes' : 'no') } catch { }
      if (!e.target.checked) { try { localStorage.removeItem('sg.chats') } catch { } toast(tr('chat.forgotten', null, 'Chats will be forgotten when you close this page')) } else { persist(); toast(tr('chat.kept', null, 'Chats will be kept on this device')) }
    };
    $('#clearChats').onclick = () => { if (!confirm(tr('chat.deleteAllConfirm', null, 'Delete all chats on this device?'))) return; Object.values(live).forEach(l => l.abort && l.abort()); chats = []; try { localStorage.removeItem('sg.chats') } catch { } location.hash = '#/ask' };
    // A link in the chats list (New chat on the new-chat screen, the chat already open) may not change the page: close the list
    $('#chatSide').addEventListener('click', e => { if (e.target.closest('a[href]') && $('#chatSide.open')) side(false, '#chatIn') });
    // Widened past the chats column's breakpoint: the list is a column there, not a cover over the chat
    const wide = matchMedia('(min-width: 1000px)'), widened = () => { if (wide.matches && $('#chatSide.open')) side(false, '#chatIn') };
    wide.addEventListener('change', widened);
    leaving = () => { document.removeEventListener('keydown', escStop); wide.removeEventListener('change', widened) };
    document.addEventListener('keydown', escStop);
    statusLine();
    setBusy(!!busy());
    const initial = q.get('q');
    if (initial && !cur) { history.replaceState(null, '', '#/ask'); send(initial) }
    else if (!options.preserveFocus && matchMedia('(hover:hover)').matches) setTimeout(() => ta.focus({ preventScroll: true }), 60);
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
    const translated = (key, params, fallback) => trResult(key, params, fallback);
    const english = text => ({ text, locale: 'en' });
    const diagnostic = (key, params, fallback) => {
      const messageKey = l.message_key || l.why_key;
      if (messageKey) return translated(messageKey, l.message_params || l.why_params || params, l.message || fallback);
      return l.message ? english(l.message) : translated(key, params, fallback);
    };
    return ({
      ready: [true, translated('chat.ready', null, 'Local AI ready')],
      stopped: [true, translated('chat.available', null, 'Local AI available · your first question loads it and may take a while')],
      loading: [true, translated('chat.state.startingPct', { pct: l.pct != null ? ' ' + l.pct + '%' : '…' }, 'Starting the local AI{pct}')],
      checking: [false, translated('chat.checkingLocalAiFile', { pct: l.pct != null ? ' ' + l.pct + '%' : '…' }, 'Checking the local AI file{pct}')],
      measuring: [false, translated('chat.checkingMemory', null, 'Checking this computer’s memory…')],
      absent: [false, translated('chat.notAdded', null, 'No local AI added')],
      wrong: [false, diagnostic('chat.wrongFile', null, 'The local AI file is not the right one.')],
      too_big: [false, diagnostic('chat.memoryEstimate', { size: gb(l.needs_bytes || 0) }, 'The local AI needs about {size} of memory.')],
      off: [false, translated('chat.isOff', null, 'Local AI is off')],
      error: [false, diagnostic('chat.startFailed', null, 'The local AI could not start.')],
    })[l.state] || [false, l.message ? english(l.message) : translated('chat.unavailable', null, 'Local AI unavailable')];
  }
  let polling = null;
  async function statusLine() {
    const s = await getStatus(), el = $('#chatStatus'); if (!el) return;
    const ix = s.index || {}, l = s.local;
    const still = ix.state === 'indexing' || ix.state === 'indexing (other process)' ? ` · <span class="muted">${trHtml('chat.stillIndexing', { count: (ix.chunks || 0).toLocaleString() }, 'still indexing ({count} passages so far)')}</span>` : '';
    if (l && (/ready|stopped|loading/.test(l.state) || !s.online)) {
      const [ok, line] = localLine(l);
      el.innerHTML = `<span class="${ok ? 'dotok' : 'dotoff'}"></span>${localizedHtml(line)}${ok ? still : trHtml('chat.searchReadingStill', null, ' — search and reading still work')}`;
    } else {
      el.innerHTML = s.online ? `<span class="dotok"></span>${trHtml('chat.ready', null, 'Local AI ready')}${still}`
        : `<span class="dotoff"></span><span>${trHtml('chat.assistantOffline', null, 'Assistant offline')}<span class="long">${trHtml('chat.searchBrowsingStill', null, ' — search and browsing still work')}</span></span>`;
    }
    const sb = $('#sendBtn'); if (sb) {
      const label = s.online ? trResult('chat.send', null, 'Send') : trResult('chat.offlinePages', null, 'The assistant is offline; you will get matching pages instead');
      sb.title = label.text; sb.lang = label.locale;
    }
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
      ? `<p>${esc(tr('chat.aiTurnedOff', null, 'The local AI is turned off.'))}</p><div class="row"><button class="btn" data-ai="on">${esc(tr('about.turnOn', null, 'Turn on'))}</button></div>`
      : l.state === 'error' ? `<p>${esc(localLine(l)[1])}</p><div class="row"><button class="btn" data-ai="rescan">${esc(tr('about.lookAgain', null, 'Look again'))}</button></div>`
      : `<p><b>${esc(tr('chat.addAiToGetAnswers', null, 'Add the local AI to get written answers.'))}</b> ${esc(tr('chat.addAiRunsOnThisComputer', null, 'It is about 17 GB, and runs on this computer only.'))}</p>
         <div class="row"><a class="btn" href="/ui/setup.html#manage">${esc(tr('about.addTheLocalAi', null, 'Add the local AI'))}</a><button class="btn plain" data-ai="rescan">${esc(tr('about.lookAgain', null, 'Look again'))}</button></div>
         <p class="small">${esc(tr('chat.alreadyHaveModelLead', null, 'Already downloaded'))} <code>${esc(l.file)}</code>? ${esc(tr('chat.alreadyHaveModelHint', null, 'Move it into the models folder inside your LastbookData folder, then Look again. Or open Add the local AI and pick the file you already have.'))}</p>`;
    $$('[data-ai]', box).forEach(b => b.onclick = async () => {
      b.disabled = true;
      try { await fetch('/api/assistant/local', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action: b.dataset.ai }) }) } catch { }
      setTimeout(statusLine, 300);
    });
  }
  async function describe(about) {
    const [kind, id, n] = about.split(':');
    try {
      if (kind === 'topic') { const t = (await topics()).find(x => x.id === id); return { about, label: t ? (SHORT[id] || t.title) : id, subResult: trResult('guide.topicKind', null, 'Guide'), kind } }
      const d = await api('/api/doc/' + encodeURIComponent(id));
      const subResult = kind === 'video'
        ? (n ? trResult('chat.videoAt', { time: clock(+n) }, 'Video at {time}') : trResult('nav.video', null, 'Video'))
        : trResult('reader.pagePrefix', { page: n || 1 }, 'Page {page}');
      return { about, kind, label: d.title, subResult, href: kind === 'video' ? `#/watch/${encodeURIComponent(id)}${n ? '?t=' + n : ''}` : `#/read/${encodeURIComponent(id)}?p=${n || 1}` };
    } catch { return null }
  }
  function renderCtx() {
    const el = $('#ctxChip'); if (!el) return;
    const a = aboutCtx;
    if (!a) { el.hidden = true; return }
    el.hidden = false;
    const sub = a.subResult ? localizedHtml(a.subResult) : a.sub ? `<span lang="en">${esc(a.sub)}</span>` : '';
    el.innerHTML = `${ico(a.kind === 'video' ? 'video' : a.kind === 'topic' ? 'book' : 'page')}<span>${esc(tr('chat.askingAbout', null, 'Asking about:'))} <b>${esc(a.label)}</b> <span class="muted">${sub}</span></span>${cur && cur.messages.length ? '' : `<button type="button" aria-label="${esc(tr('chat.dontUseContext', null, "Don’t use this as context"))}" id="ctxX">×</button>`}`;
    const x = $('#ctxX'); if (x) x.onclick = () => { aboutCtx = null; renderCtx(); renderLog() };
  }
  function renderSide() {
    const el = $('#csList'); if (!el) return;
    el.innerHTML = chats.length ? chats.map(c => {
      const date = chatDate(c.updated, { month: 'short', day: 'numeric' });
      const datePrefix = date ? `${esc(date)} · ` : '';
      return `<li><a href="#/ask/${c.id}" ${cur && cur.id === c.id ? 'aria-current="page"' : ''}><b>${esc(c.title)}</b><small>${datePrefix}${tr('chat.questions', { count: c.messages.filter(m => m.role === 'user').length })}</small></a><button class="iconbtn" data-del="${c.id}" aria-label="${esc(tr('chat.deleteThis', null, 'Delete this chat'))}">×</button></li>`;
    }).join('')
      : `<li class="muted small" style="padding:8px 4px">${trHtml('chat.noneYet', null, 'No chats yet.')}</li>`;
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
        <div><h1 data-i18n="chat.heroTitle">${tr('chat.heroTitle', null, 'What do you need to know?')}</h1>
        <p class="lead" data-i18n="chat.heroLead">${tr('chat.heroLead', null, 'Answers from the guides, manuals and videos on this computer, with the page or video moment for each point.')}</p></div>
        <img class="ink-art" src="/ui/ink-pair.svg" alt="" width="240" height="120"></div>`;
      $$('[data-start]', more).forEach(b => b.onclick = () => send(b.dataset.start));
      return;
    }
    if (empty) {
      const st = ABOUT_STARTERS[aboutCtx.kind] || [];
      log.innerHTML = `<div class="chat-empty">
        <div class="ce-mark">${ico('ask')}</div>
        <h1 data-i18n="nav.chat">Chat</h1>
        <p class="lead" data-i18n="chat.emptyLead">Answers are built only from the manuals, guides and video transcripts on this computer — with the exact page or video moment for each point.</p>
        <div class="starters">${st.map(key => { const item = trResult(key, null, key); return `<button class="starter" ${tcStyle('ask')} data-start="${esc(item.text)}"><span class="ico">${ico('ask')}</span>${localizedHtml(item)}</button>`; }).join('')}</div>
        <p class="small muted" style="margin-top:18px" data-i18n="chat.emptyNote">It reads text only: it can’t see inside videos without captions, scanned pages without text, or raw map files. It tells you when the library has nothing on a question.</p></div>`;
      globalThis.LastbookI18n?.apply(log);
      $$('[data-start]', log).forEach(b => b.onclick = () => send(b.dataset.start));
      fitEmpty();
      return;
    }
    log.innerHTML = cur.messages.map((m, i) => m.role === 'user' ? `<div class="msg user"><div class="bubble">${esc(m.content)}</div></div>` : `<div class="msg bot" id="m${i}">${botHtml(m, i)}</div>`).join('');
    wire(log);
  }
  function homeMore() {
    const q = Object.fromEntries(STARTERS.map(([id, en]) => [id, trResult('chat.starter.' + id, null, en)]));
    const title = id => localizedHtml(trResult('topic.' + id, null, (typeof shortName === 'function' ? shortName(id) : SHORT[id]) || id));
    return `<p class="ask-safe"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3 4.5 6v5.5c0 4.4 3.2 8.2 7.5 9.5 4.3-1.3 7.5-5.1 7.5-9.5V6z"/><path d="m8.8 12 2.2 2.2 4.2-4.6"/></svg>${trHtml('chat.runsLocal', null, 'Runs on this computer. Nothing you ask leaves it.')}</p>
      <h2 class="ask-h" data-i18n="chat.startWithWhatMatters">${tr('chat.startWithWhatMatters', null, 'Start with what matters')}</h2>
      <div class="ask-cards">${HOME.map(([id, art]) => `<button class="ask-card" ${tcStyle(id)} data-start="${esc(q[id].text)}">
        <span class="ink-tile"><img src="/ui/ink-${art}.svg" alt="" width="44" height="44"></span><span class="ac-t"><b>${title(id)}</b>${localizedHtml(q[id])}</span>${ico('right', 'ac-go')}</button>`).join('')}</div>
      <div class="ask-learn-head"><h2 class="ask-h" data-i18n="chat.keepLearning">${tr('chat.keepLearning', null, 'Keep learning')}</h2><a href="#/library" data-i18n="chat.allSkills">${tr('chat.allSkills', null, 'All skills')}</a></div>
      <div class="ask-learn">${LEARN.map(([id, art]) => `<a href="#/t/${id}" ${tcStyle(id)}><span class="ink-tile"><img src="/ui/ink-${art}.svg" alt="" width="44" height="44"></span><span><b>${title(id)}</b><small data-i18n="guide.stepByStep">${tr('guide.stepByStep', null, 'Step-by-step guide')}</small></span></a>`).join('')}</div>`;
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
  addEventListener('resize', () => { if ($('.chat-empty')) fitEmpty() });
  function updateBot(i) {
    const el = $('#m' + i); if (!el || !cur) return renderLog();
    const m = cur.messages[i], l = live[cur.id], running = l && l.running && i === cur.messages.length - 1;
    if (running && !m.error && !m.fallback) { patchStream(el, m); wire(el); return }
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
  function patchStream(el, m) {
    const doc = el.ownerDocument, { at, pct } = stage(m);
    let work = kid(el, 'working');
    if (!work) {   // the same parts progress() writes, made here when the message has none yet
      work = doc.createElement('div'); work.className = 'working';
      const ol = doc.createElement('ol'); ol.className = 'wk-stages'; ol.setAttribute('aria-hidden', 'true');
      for (const key of STAGES) { const li = doc.createElement('li'); li.innerHTML = stageHtml(key); ol.append(li) }
      const bar = doc.createElement('span'); bar.className = 'wk-bar'; bar.setAttribute('aria-hidden', 'true'); bar.append(doc.createElement('span'));
      work.append(doc.createElement('b'), ol, bar);
      el.prepend(work);
    }
    const label = stateHtml(m.state) + (m.state === 'starting' && m.pct != null ? ` ${m.pct}%` : ''), b = work.children[0];
    if (b.lbHtml !== label) { b.innerHTML = label; b.lbHtml = label }
    // The stage list and the bar keep their elements, so the spinner and the bar's sweep carry on.
    [...kid(work, 'wk-stages').children].forEach((li, k) => { const c = stageClass(k, at); if (li.className !== c) li.className = c });
    const bar = kid(work, 'wk-bar'), fill = bar.children[0], width = pct === null ? '' : pct + '%';
    bar.classList.toggle('run', pct === null);
    if (fill.style.width !== width) fill.style.width = width;
    region(work, 'ul', 'steps', (m.steps || []).map(s => `<li>${stepText(s)}</li>`).join(''), n => work.append(n));
    const html = m.content ? md(m.content, m) : '';
    let ans = kid(el, 'answer');
    if (!html) { if (ans) ans.remove() }
    else {
      if (!ans) { ans = doc.createElement('div'); ans.className = 'answer'; work.after(ans) }
      patchAnswer(ans, html);
    }

    const found = m.sources || [];
    region(el, 'div', 'prefound', found.length ? `<p class="small muted">${tr('chat.pagesFoundSoFar', null, 'Pages found so far — you can open them while the answer is written:')}</p>${srcCards(found.slice(0, 6), true)}` : '', n => el.append(n));
  }
  // sources-finish:start (app/tests/test_chat_steps.py)
  // After a normal `done` event, `cited` is the final list. If the user stops mid-stream,
  // `cited` is empty, so keep the sources already received.
  const sourcesForFinish = m => m.cited || (m.stopped ? (m.sources || []) : []) || [];
  // sources-finish:end
  function botHtml(m, i) {
    const l = live[cur.id], running = l && l.running && i === cur.messages.length - 1;
    const steps = (m.steps || []).map(s => `<li>${stepText(s)}</li>`).join('');
    const found = m.sources || [];
    let h = '';
    if (running) h += `<div class="working"><b>${stateHtml(m.state)}${m.state === 'starting' && m.pct != null ? ` ${m.pct}%` : ''}</b>${progress(m)}${steps ? `<ul class="steps">${steps}</ul>` : ''}</div>`;
    if (m.error) h += `<div class="ans-error">${ico('warn')}<div><b>${chatErrorHtml(m)}</b>${m.offline ? `<p>${esc(tr('chat.offlineSearchPages', null, 'You can keep browsing and searching. Here are the pages that best match your question:'))}</p>` : ''}</div></div>`;
    if (contentText(m)) h += `<div class="answer">${md(contentText(m), m)}</div>`;
    if (m.stopped && contentText(m)) h += `<p class="small ans-stopped">${trHtml('chat.stopped', null, 'Stopped.')}</p>`;
    if (running && found.length) h += `<div class="prefound"><p class="small muted">${esc(tr('chat.pagesFoundSoFar', null, 'Pages found so far — you can open them while the answer is written:'))}</p>${srcCards(found.slice(0, 6), true)}</div>`;
    if (m.fallback) h += srcFilter(m.fallback, m.srcType, i) + srcCards(m.fallback, true, m.srcType);
    if (!running && m.content) {
      const cited = sourcesForFinish(m);
      if ((m.invalid || []).length) h += `<p class="small" style="color:var(--stop)">${esc(tr('chat.invalidSources', { list: m.invalid.join(', ') }, 'The model referred to sources that don’t exist ({list}); those markers were removed.'))}</p>`;
      h += `<div class="legend small"><span><span class="lg-c">1</span> ${esc(tr('chat.linkedToPageOrVideo', null, 'linked to a page or video'))}</span><span><span class="lg-u">${esc(tr('chat.dottedLine', null, 'dotted'))}</span> ${esc(tr('chat.modelsOwnWording', null, 'the model’s own wording, not linked to a source'))}</span></div>`;
      if (cited.length) h += `<h3 class="srch">${esc(tr('chat.sourcesCount', { count: cited.length }, 'Sources ({count})'))}</h3>${srcFilter(cited, m.srcType, i)}${srcCards(cited, false, m.srcType)}`;
      else h += `<p class="notice small">${esc(tr('chat.noLinkedSources', null, 'This answer has no linked sources. Treat it as unverified.'))}</p>`;
      const other = (m.consulted || []).filter(s => s.kind !== 'place');
      if (other.length) h += `<details class="also"><summary>${esc(tr('chat.alsoLookedAt', { count: other.length }, 'Also looked at ({count}, not used)'))}</summary>${srcCards(other.slice(0, 10), true)}</details>`;
      if ((m.steps || []).length) h += `<details class="also"><summary>${esc(tr(m.steps.length === 1 ? 'chat.howSearchedOne' : 'chat.howSearched', { count: m.steps.length, latency: m.latency ? `, ${m.latency.total_s}s` : '' }, m.steps.length === 1 ? 'How it searched ({count} step{latency})' : 'How it searched ({count} steps{latency})'))}</summary><ul class="steps">${steps}</ul></details>`;
      h += `<div class="ans-actions"><button class="btn plain" data-act="copy" data-i="${i}">${esc(tr('common.copy', null, 'Copy'))}</button><button class="btn plain" data-act="save" data-i="${i}">${ico('save')}${esc(tr('chat.saveAnswer', null, 'Save answer'))}</button><button class="btn plain" data-act="export">${esc(tr('chat.exportChat', null, 'Export chat'))}</button>${i === cur.messages.length - 1 ? `<button class="btn plain" data-act="retry">${esc(tr('chat.askAgain', null, 'Ask again'))}</button>` : ''}</div>`;
    }
    return h;
  }
  function stepText(s) {
    const tr = (k, p, f) => { const fill = (s) => (!p || s == null) ? s : String(s).replace(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (m, n) => (p[n] != null ? p[n] : m)); return fill(typeof globalThis.lastbookTr === 'function' ? globalThis.lastbookTr(k, p, f) : f); };
    // s.args is the model's own tool call, as it sent it: use only plain text and numbers from it, never convert anything else.
    const plain = v => typeof v === 'string' || typeof v === 'number' ? v : '';
    const raw = s.args && typeof s.args === 'object' ? s.args : {}, r = s.summary || {};
    const a = { query: plain(raw.query), kind: plain(raw.kind), doc_id: plain(raw.doc_id), page: plain(raw.page), pages: raw.pages, article: plain(raw.article) };
    if (s.name === 'search_library') return tr(r.count === 1 ? 'chat.step.searchedOne' : 'chat.step.searched', { query: esc(a.query || ''), kind: a.kind && a.kind !== 'any' ? ' (' + esc(a.kind) + 's)' : '', count: r.count ?? '…' }, r.count === 1 ? 'Searched “{query}”{kind} — {count} passage' : 'Searched “{query}”{kind} — {count} passages');
    if (s.name === 'read_pages') {
      const pages = (Array.isArray(a.pages) ? a.pages : [a.pages]).filter(p => typeof p === 'number' || typeof p === 'string');
      return r.error ? tr('chat.unknownDocument', null, 'Tried to read an unknown document') : tr(pages.length > 1 ? 'chat.step.readPages' : 'chat.step.readPage', { title: esc(r.title || a.doc_id), pages: esc(pages.join(', ')) }, pages.length > 1 ? 'Read {title}, pages {pages}' : 'Read {title}, page {pages}');
    }
    if (s.name === 'view_page') return r.error ? tr('chat.couldntView', null, 'Couldn’t view that page') : tr('chat.step.viewedPage', { title: esc(r.title || ''), page: esc(a.page) }, 'Looked at the picture of {title}, page {page}');
    if (s.name === 'get_timed_transcript') return r.error ? tr('chat.step.noTranscript', { title: esc(r.title || tr('chat.thatVideo', null, 'that video')) }, 'No transcript for {title}') : tr('chat.step.readTranscript', { title: esc(r.title || '') }, 'Read the transcript of {title}');
    if (s.name === 'lookup_place') return tr('chat.step.lookupPlace', { query: esc(a.query || '') }, 'Looked up “{query}” on the offline map');
    if (s.name === 'search_encyclopedia') return tr(r.count === 1 ? 'chat.step.searchedWikiOne' : 'chat.step.searchedWiki', { query: esc(a.query || ''), count: r.count ?? '…' }, r.count === 1 ? 'Searched the encyclopedias for “{query}” — {count} article' : 'Searched the encyclopedias for “{query}” — {count} articles');
    if (s.name === 'read_encyclopedia') return r.error ? tr('chat.unknownArticle', null, 'Tried to read an unknown encyclopedia article') : tr('chat.step.readArticle', { title: esc(r.title || a.article) }, 'Read the encyclopedia article “{title}”');
    if (s.name === 'found') return tr(s.count === 1 ? 'chat.step.matchedOne' : 'chat.step.matched', { count: s.count }, s.count === 1 ? 'Matched {count} passage for your question' : 'Matched {count} passages for your question');
    return esc(s.name);
  }
  function srcHref(s) {
    const tr = (k, p, f) => { const fill = (s) => (!p || s == null) ? s : String(s).replace(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (m, n) => (p[n] != null ? p[n] : m)); return fill(typeof globalThis.lastbookTr === 'function' ? globalThis.lastbookTr(k, p, f) : f); };
    if (s.kind === 'place') return `#/map?lat=${s.lat}&lon=${s.lon}&z=16&pin=${encodeURIComponent(s.title || s.name || tr('chat.placeFromAnswer', null, 'Place from the answer'))}`;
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
  const SRC_TYPE_KEYS = { page: 'pages', video: 'videos', wiki: 'encyclopedias', place: 'places' };
  const srcType = s => s.kind === 'video' ? 'video' : s.kind === 'zim' || s.zim ? 'wiki' : s.kind === 'place' ? 'place' : 'page';
  // Server messages carry their catalogue key next to the English text (server.py msg(), trustKey).
  const keyedText = (key, params, text) => key ? tr(key, params, text || '') : (text || '');
  const excerptText = s => Array.isArray(s.excerptParts)
    ? s.excerptParts.map(x => x && typeof x === 'object' ? keyedText(x.key, x.params, x.text) : String(x ?? '')).join(' · ')
    : (s.excerpt || '');
  function srcCards(list, compact, type) {
    return `<div class="srccards ${compact ? 'compact' : ''}">${list.map(s => {
      let pv;
      if (s.kind === 'video') pv = `<span class="pv v">${s.thumb ? `<img loading="lazy" alt="" src="${fileUrl(s.thumb)}">` : ''}<span class="pg">${s.t != null ? clock(s.t) : esc(tr('common.video', null, 'Video'))}</span></span>`;
      else if (s.kind === 'pdf' && s.page) pv = `<span class="pv"><img loading="lazy" alt="" src="/api/page/${encodeURIComponent(s.doc_id)}/${s.page}.png?w=300" onerror="this.remove()"><span class="pg">${esc(tr('reader.pagePrefix', { page: s.page }, 'Page {page}'))}</span></span>`;
      else pv = `<span class="pv w">${ico(s.kind === 'zim' || s.zim ? 'wiki' : s.kind === 'place' ? 'pin' : 'page')}</span>`;
      const where = s.kind === 'video' ? (s.t != null ? tr('chat.atTime', { time: clock(s.t) }, 'at {time}') : '') : s.page ? (s.pages ? tr('reader.pageOfTotal', { page: s.page, total: s.pages }, 'Page {page} of {total}') : tr('reader.pagePrefix', { page: s.page }, 'Page {page}')) : '';
      return `<a class="srccard" href="${esc(srcHref(s))}" id="src-${esc(s.key || '')}" data-type="${srcType(s)}"${type && srcType(s) !== type ? ' hidden' : ''}>${pv}<span class="sc-body">${s.key ? `<span class="sc-key">${esc(s.key.replace(/^S/, ''))}</span>` : ''}<b>${esc(s.title)}</b>
        <small>${esc(keyedText(s.publisherKey, null, s.publisher))}${s.year ? ' · ' + esc(s.year) : ''}${where ? ' · ' + where : ''}${s.trust ? ' · ' + esc(keyedText(s.trustKey, null, s.trust)) : ''}</small>
         ${!compact && s.excerpt ? (ex => `<span class="sc-ex">${tr('chat.sourceExcerpt', { excerpt: esc(ex.slice(0, 220)) + (ex.length > 220 ? '…' : '') }, '“{excerpt}”')}</span>`)(excerptText(s)) : ''}
        ${s.image ? `<span class="sc-tag">${esc(tr('chat.diagramViewed', null, 'diagram viewed'))}</span>` : ''}</span></a>`;
    }).join('')}</div>`;
  }
  // Buttons that show one type of source at a time, with how many of each. Only when the sources are of two types or more.
  function srcFilter(list, type, i) {
    const n = {}; for (const s of list) n[srcType(s)] = (n[srcType(s)] || 0) + 1;
    const types = Object.keys(SRC_TYPE_KEYS).filter(t => n[t]);
    if (types.length < 2) return '';
    const on = type || '';
    const btn = (t, key, count) => `<button type="button" class="chip" data-type="${t}" aria-pressed="${t === on ? 'true' : 'false'}">${trHtml('chat.sourceType.' + key, null, key)} <small>${count}</small></button>`;
    return `<div class="srcfilter" role="group" aria-label="${tr('chat.sourcesByType', null, 'Show sources by type')}"${i != null ? ` data-i="${i}"` : ''}>${btn('', 'all', list.length)}${types.map(t => btn(t, SRC_TYPE_KEYS[t], n[t])).join('')}</div>`;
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
  function md(text, m) {
    const tr = (k, p, f) => { const fill = (s) => (!p || s == null) ? s : String(s).replace(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g, (m, n) => (p[n] != null ? p[n] : m)); return fill(typeof globalThis.lastbookTr === 'function' ? globalThis.lastbookTr(k, p, f) : f); };
    const keys = new Set((m.cited || m.sources || []).map(s => s.key));
    const cite = k => {
      if (!keys.has(k) && m.cited) return '';
      const title = trResult('chat.sourceKey', { key: k }, 'Source {key}');
      return `<a class="cite" href="#src-${k}" data-key="${k}" lang="${esc(title.locale)}" title="${esc(title.text)}">${k.replace(/^S/, '')}</a>`;
    };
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
      const cited = section !== 'main' || m.running || /\[[SM]\d+\]/.test(table.join(' ') + ' ' + before);
      const no = cited ? '' : ` title="${esc(tr('chat.notLinked', null, 'Not linked to a source'))}"`, width = head ? head.length : (rows[0] || []).length;
      // A row with more or fewer cells than the header would put numbers under the wrong heading, so show the lines as written.
      if (rows.some(r => r.length !== width)) out += `<p class="ans-raw${cited ? '' : ' uncited'}"${no}>${table.map(inline).join('<br>')}</p>`;
      else out += `<div class="ans-table${cited ? '' : ' uncited'}"${no}><table>${head ? `<thead><tr>${head.map(c => `<th>${inline(c)}</th>`).join('')}</tr></thead>` : ''}<tbody>${rows.map(r => `<tr>${r.map(c => `<td>${inline(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
      table = null; before = '';  // a key before one table says nothing about the next
    };
    const mark = raw => {  // wrap sentences that carry no citation (main sections only)
      if (section !== 'main' || m.running) return inline(raw);
      return raw.split(/(?<=[.!?])\s+(?=[A-Z(“"])/).map(sn => /\[[SM]\d+\]/.test(sn) || sn.replace(/\*|_/g, '').trim().length < 28 || /:$/.test(sn.trim()) ? inline(sn) : `<span class="uncited" title="${esc(tr('chat.notLinked', null, 'Not linked to a source'))}">${inline(sn)}</span>`).join(' ');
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
        if (sec) { out += `<div class="sec-${sec}"><h4>${sec === 'missing' ? trHtml('chat.notInLibrary', null, 'Not found in the library') : sec === 'disagree' ? trHtml('chat.sourcesDisagree', null, 'Sources disagree') : trHtml('chat.modelReasoning', null, 'The model’s own reasoning — not from the library')}</h4>`; const rest = t.replace(/^[#*\s]*(not found in the library|sources disagree|my own reasoning \(not from the library\)|my own reasoning)[:*\s]*/i, ''); if (rest) out += `<p>${inline(rest)}</p>`; continue }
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
      if (b.dataset.act === 'copy') { navigator.clipboard?.writeText(plain(m)).then(() => toast(tr('chat.copied', null, 'Copied')), () => toast(tr('chat.couldntCopy', null, 'Couldn’t copy'))) }
      if (b.dataset.act === 'save') {
        const q = cur.messages[i - 1]?.content || cur.title;
        const text = q.slice(0, 80);
        toggleSave({ key: `a:${cur.id}:${i}`, title: tr('chat.answerPrefix', { text }, 'Answer: {text}'), title_params: { text }, href: '#/ask/' + cur.id, sub: `${(m.cited || []).length} sources · ${chatDate(new Date())}` }, null);
      }
      if (b.dataset.act === 'export') exportChat(cur);
      if (b.dataset.act === 'retry') { const q = cur.messages[cur.messages.length - 2]?.content; cur.messages.splice(-2, 2); send(q) }
    });
    $$('.srcfilter button', el).forEach(b => b.onclick = () => { showType(b.parentNode, b.dataset.type); persist() });
    // citation chips scroll to their card instead of changing the route; a card the filter hides comes back with all the others
    $$('a.cite', el).forEach(a => a.onclick = e => { e.preventDefault(); const c = $('#src-' + a.dataset.key, el.closest('.msg') || el); if (c && c.hidden) { const f = c.parentNode.previousElementSibling; if (f && f.matches('.srcfilter')) { showType(f, ''); persist() } } if (c) { c.scrollIntoView({ block: 'center', behavior: 'smooth' }); c.classList.add('flash'); setTimeout(() => c.classList.remove('flash'), 1200) } });
    $$('.srcfilter', el).forEach(f => { const type = (cur && cur.messages[+f.dataset.i] && cur.messages[+f.dataset.i].srcType) || ''; if (type) showType(f, type) });
  }
  function plain(m) {
    const map = Object.fromEntries((m.cited || []).map(s => [s.key, s]));
    let t = contentText(m).replace(/\[([SM]\d+)\]/g, (_, k) => map[k] ? `[${k.replace(/^S/, '')}]` : '');
    if (m.stopped && contentText(m)) t += '\n\n(' + tr('chat.stopped', null, 'Stopped.') + ')';
    if ((m.cited || []).length) t += '\n\n' + tr('chat.sourcesHeading', null, 'Sources:') + '\n' + m.cited.map(s => `[${s.key.replace(/^S/, '')}] ${s.title} — ${s.publisher || ''}${s.year ? ', ' + s.year : ''}${s.page ? tr('chat.citePage', { page: s.page }, ', page {page}') : ''}${s.t != null ? tr('chat.citeAt', { time: clock(s.t) }, ', at {time}') : ''}  ${location.origin}/${srcHref(s).replace(/&?from=[^&]*/, '')}`).join('\n');
    return t;
  }
  function exportChat(c) {
    const date = chatDate(new Date(), { dateStyle: 'medium', timeStyle: 'short' });
    let md = `# ${tr('chat.exportTitle', { title: c.title }, 'Chat: {title}')}\n\n`;
    md += tr('chat.exportedFrom', { date }, 'Exported from Lastbook (offline library) on {date}.') + '\n';
    md += tr('chat.exportNotice', null, 'Answers were written by a local AI model from the library’s documents. Check the linked pages; get trained help for anything serious.') + '\n';
    for (const m of c.messages) {
      const heading = m.role === 'user' ? tr('chat.exportQuestion', null, 'Question') : tr('chat.exportAnswer', null, 'Answer');
      const reason = chatErrorText(m) || tr('chat.stopped', null, 'Stopped.');
      md += m.role === 'user' ? `\n## ${heading}\n\n${m.content}\n`
        : `\n## ${heading}\n\n${m.content ? plain(m) : tr('chat.exportNoAnswer', { reason }, '(no answer: {reason})')}\n`;
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob([md], { type: 'text/markdown' }));
    a.download = `survival-chat-${new Date().toISOString().slice(0, 10)}.md`;
    document.body.append(a); a.click(); setTimeout(() => { URL.revokeObjectURL(a.href); a.remove() }, 500);
    toast(tr('chat.savedAsFile', null, 'Saved as a file on this device'));
  }

  // Earlier answers' [S#] keys only mean something inside their own turn; give the model readable references instead.
  function history_(c) {
    return c.messages.filter(m => contentText(m)).map(m => {
      if (m.role !== 'assistant') return { role: m.role, content: m.content };
      const map = Object.fromEntries((m.cited || []).map(s => [s.key, s]));
      return { role: 'assistant', content: contentText(m).replace(/\[([SM]\d+)\]/g, (_, k) => map[k] ? `(${map[k].title}${map[k].page ? tr('chat.citePageShort', { page: map[k].page }, ', p. {page}') : ''}${map[k].t != null ? ', ' + clock(map[k].t) : ''})` : '') };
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
    renderSide(); renderCtx(); renderLog(); setBusy(true); scrollEnd(true);
    const idx = c.messages.length - 1, ctl = new AbortController();
    live[c.id] = { running: true, abort: () => ctl.abort() };
    // The view follows the end of the answer (see follow) until the reader moves it. Each redraw first reads where the
    // page is now: moved up from where it was left, the reader went back to read; moved down, it keeps following only
    // while the answer's end is still in view. A wheel or a key upward stops it at once, before the page has moved.
    let stick = true, left = null;
    const sc = document.scrollingElement;
    sc.style.overflowAnchor = 'none';   // so the browser does not move the page itself as the answer grows
    const up = e => { if (e.type === 'wheel' ? e.deltaY < 0 : /^(ArrowUp|PageUp|Home)$/.test(e.key) && !(e.target.closest && e.target.closest('textarea,input,select,[contenteditable]'))) stick = false };
    const seen = ['wheel', 'keydown'];
    seen.forEach(t => addEventListener(t, up, { passive: true }));
    const look = () => {
      const y = scrollY, shorter = y < left && y >= sc.scrollHeight - innerHeight - 1;   // the page got shorter, not the reader
      if (left != null && y !== left && !shorter) stick = y > left && following(idx);
      left = y;
      return stick ? answerEnd(idx) : null;
    };
    // what is above the answer can get shorter (the progress goes away when it is done): the answer's end stays where it was
    const keep = was => {
      if (stick) { const b = answerEnd(idx); if (was != null && b != null && b < was) scrollBy(0, b - was); follow(idx) }
      left = scrollY;
    };
    const redraw = throttle(() => { if (cur === c) { const was = look(); updateBot(idx); keep(was) } }, 80);
    try {
      const st = await getStatus();
      if (!st.online) throw Object.assign(new Error('offline'), { offline: true, why: st.local ? localLine(st.local)[1]?.text : st.server && tr('chat.modelServerNotAnswering', { address: esc(st.server.address) }, 'The model server at {address} is not answering. Check that it is running.') });
      const r = await fetch('/api/chat', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ messages: history_(c).slice(0, -1).concat([{ role: 'user', content: text }]), about: c.about }), signal: ctl.signal });
      if (!r.ok || !r.body) throw new Error(tr('chat.serverRefused', { detail: r.status }, 'The server refused the question ({detail})'));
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
          redraw();
        }
      }
      if (m.running && !m.content && !m.error) m.error = tr('chat.stoppedUnexpectedly', null, 'The answer stopped unexpectedly.');
      if (m.offline && !m.fallback) await fallback(m, text);
    } catch (e) {
      if (e.name === 'AbortError') { m.stopped = true; if (!m.content) m.error = tr('chat.stopped', null, 'Stopped.') }
      else if (e.offline || /model_unavailable/.test(e.message)) { m.offline = true; m.error = e.why || tr('chat.modelNotRunning', null, 'The local assistant model isn’t running right now.'); await fallback(m, text) }
      else m.error = e instanceof TypeError ? tr('chat.connectionLost', null, 'The connection was lost before the answer finished.') : e.message || tr('app.errorGeneric', null, 'Something went wrong.');
    }
    seen.forEach(t => removeEventListener(t, up, { passive: true }));
    m.running = false; delete m.state;
    // Stopped or cut off by an error, the `done` event never arrives, so `cited` would be empty and the finished view
    // would say the answer is unverified. Keep the sources already received.
    if (m.content && m.cited == null && (m.sources || []).length) m.cited = m.sources;
    live[c.id].running = false;
    if (!Object.values(live).some(l => l.running)) sc.style.overflowAnchor = '';   // another chat's answer may still be written
    c.updated = Date.now(); persist();
    if (cur === c) { const was = look(); updateBot(idx); setBusy(false); keep(was); const t = $('#chatIn'); if (t && matchMedia('(hover:hover)').matches) t.focus({ preventScroll: true }) }
  }
  function onEvent(m, ev) {
    if (ev.type === 'state') { m.state = ev.state; m.pct = ev.pct }
    else if (ev.type === 'found') m.steps.push({ name: 'found', count: ev.count });
    else if (ev.type === 'tool') { if (ev.phase === 'start') m.steps.push({ name: ev.name, args: ev.args }); else { const s = [...m.steps].reverse().find(x => x.name === ev.name && !x.summary); if (s) s.summary = ev.summary } m.state = 'searching' }
    else if (ev.type === 'sources') m.sources = ev.sources;
    else if (ev.type === 'delta') m.content += ev.text;
    else if (ev.type === 'reset') m.content = '';
    else if (ev.type === 'done') { m.content = ev.answer; m.cited = ev.sources; m.consulted = ev.consulted; m.invalid = ev.invalid; m.latency = ev.latency; m.content = m.content.replace(/\[([SM]\d+)\]/g, (x, k) => (ev.invalid || []).includes(k) ? '' : x) }
    else if (ev.type === 'error') {
      if (ev.error === 'model_unavailable') { m.offline = true; m.error = tr('chat.modelNotRunning', null, 'The local assistant model isn’t running right now.'); fallback(m, (cur.messages[cur.messages.length - 2] || {}).content || '') }
      else if (ev.error === 'internal') m.error = tr('chat.internalError', { reason: ev.reason || 'unknown' }, 'The assistant stopped on an internal error ({reason}).');
      else { m.error = ev.error === 'empty' ? tr('chat.emptyResponse', null, 'The model did not produce an answer. The passages it found are listed below.') : ev.text; if (ev.sources) m.fallback = ev.sources.slice(0, 8) }
    }
    else if (ev.type === 'stopped') m.stopped = true;
  }
  async function fallback(m, q) {
    try { const d = await api('/api/retrieve?q=' + encodeURIComponent([...q].slice(0, 200).join('')) + '&k=8'); m.fallback = d.results.map((r, i) => ({ ...r, key: '' })); if (!m.fallback.length) m.error += tr('chat.fallbackNothing', null, ' The library search also found nothing for this question.') }
    catch { m.fallback = []; m.error += tr('chat.retrievalFailed', null, ' The library search did not work either.') }
  }
  function refreshLanguage() {
    if (!document.getElementById('chatLog')) return;
    const y = scrollY, active = document.activeElement, message = active?.closest?.('.msg'), action = active?.dataset?.act;
    const messageId = message?.id || '', id = active?.id || '';
    const list = $('#csList'), listTop = list?.scrollTop || 0;
    const disclosures = new Map([...document.querySelectorAll('#chatLog .msg[id]')].map(el => [
      el.id, [...el.querySelectorAll('details.also')].map(item => item.open),
    ]));
    renderSide(); renderCtx(); renderLog(); setBusy(!!busy());
    for (const [messageId, openStates] of disclosures) {
      const fresh = document.getElementById(messageId);
      fresh?.querySelectorAll('details.also').forEach((item, index) => { item.open = !!openStates[index]; });
    }
    if (list) list.scrollTop = listTop;
    const focus = id ? document.getElementById(id) : (messageId && action ? document.querySelector(`#${CSS.escape(messageId)} [data-act=\"${CSS.escape(action)}\"]`) : null);
    if (focus?.isConnected) focus.focus({ preventScroll: true });
    scrollTo(0, y);
  }
  document.addEventListener('lastbook:languagechange', refreshLanguage);
  function stop() { if (cur && live[cur.id]) live[cur.id].abort() }
  function setBusy(on) {
    const b = $('#sendBtn'); if (!b) return;
    b.innerHTML = on ? '<span class="stopsq"></span>' : ico('up');
    b.dataset.i18nAriaLabel = on ? 'chat.stopAnswer' : 'chat.send';
    b.setAttribute('aria-label', on ? tr('chat.stopAnswer', null, 'Stop the answer') : tr('chat.send', null, 'Send'));
    b.title = on ? tr('chat.stopAnswer', null, 'Stop the answer') : status && !status.online
      ? tr('chat.offlinePages', null, 'The assistant is offline; you will get matching pages instead') : tr('chat.send', null, 'Send');
    b.classList.toggle('stop', on);
  }
  // While an answer is written, the view follows the end of the answer, not the end of the page: the sources come after
  // the answer, and following the page's end scrolled the answer out of view once they were drawn.
  function viewBottom() { const c = $('.composer'), t = c ? c.getBoundingClientRect().top : innerHeight; return t > 0 && t < innerHeight ? t : innerHeight }
  function answerEnd(i) { const el = $('#m' + i); if (!el) return null; return ($('.answer', el) || $('.working', el) || el).getBoundingClientRect().bottom }
  // the answer's end is in view, or just below the question box
  function following(i) { const b = answerEnd(i); return b != null && b > 0 && b < viewBottom() + 40 }
  function follow(i) { const b = answerEnd(i), v = viewBottom(); if (b != null && b > v) scrollTo(0, scrollY + b - v + 8) }
  function scrollEnd(force) {
    const near = innerHeight + scrollY > document.body.scrollHeight - 260;
    if (force || near) requestAnimationFrame(() => scrollTo(0, document.body.scrollHeight));
  }
  function throttle(f, ms) { let t = 0, p = null; return () => { const n = Date.now(); if (n - t > ms) { t = n; f() } else { clearTimeout(p); p = setTimeout(() => { t = Date.now(); f() }, ms) } } }

  return { page, count, refreshLanguage };
})();
