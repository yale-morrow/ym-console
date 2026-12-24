'use strict';

// Production adapter. The preview scripts and sample data never enter this page.
class Sanctum {
  static workspaces = {
    home: ['', 'Your daily briefing'],
    trading: ['Trading Desk', 'Paper portfolio and cohort results'],
    lab: ['Hypothesis Lab', 'Strategy validation and paper research'],
    research: ['Trading Desk', 'SEC filings, market news and AI signals'],
    'fit-dash': ['Fit Lab', 'Readiness, recovery and training'],
    ops: ['Fleet Ops', 'Devices, backups and background jobs'],
    replay: ['Day Replay', 'Cross-domain timeline across your day'],
    tools: ['All tools', 'Saved tiles and connected services']
  };

  static destination(source) {
    switch (source) {
      case 'inbox': return ['home', 'inbox', 0];
      case 'trading_paper': case 'paper_cohort': return ['trading', 'trade', 1];
      case 'hypothesis_lab': return ['lab', 'trade', 1];
      case 'sec_edgar': case 'ai_signals': case 'trading_research': return ['research', 'trade', 1];
      case 'fit_analytics': case 'fit_oracle': return ['fit-dash', 'fit', 2];
      default: return ['ops', 'fleet', 3];
    }
  }

  constructor(app) {
    this.app = app;
    this.byId = id => document.getElementById(id);
    this.drawer = this.byId('drawer');
    this.pending = new Set();
    this.inboxVersion = 0;
    this.shelved = new Map();
    this.headline = 'Checking decisions…';
    this.rows = [];
    document.querySelectorAll('[data-icon]').forEach(node => {
      node.insertAdjacentHTML('afterbegin', icon(node.dataset.icon, node.closest('#os-tabs') ? 20 : 17));
    });
    for (const id of ['quick-inline', 'inbox-drawer']) {
      this.byId(id).innerHTML = `
        <form class="capture" data-capture>
          <input aria-label="New inbox note" placeholder="Capture a thought…" required autocomplete="off">
          <button aria-label="Add to inbox" title="Add to inbox">${icon('add', 20)}</button>
        </form>
        <div class="notes" role="status">Loading inbox…</div>
        <div class="inbox-foot"><span>${icon('phone', 14)} iPhone Shortcut</span>
          <button class="subtle" data-drawer="vault">${icon('archive')} History</button>
        </div>`;
    }
    this.setupAppearance();
    this.navigate(app.router.current);
    this.byId('close-drawer').onclick = () => this.drawer.close();
    this.drawer.addEventListener('click', event => {
      if (event.target === this.drawer && event.clientX < this.drawer.getBoundingClientRect().left) this.drawer.close();
    });
    this.drawer.addEventListener('close', () => {
      if (this.drawer.open) return;
      document.body.append(this.byId('notice'));
      this.byId('vault-drawer').replaceChildren();
      this.panel = '';
    });
    document.addEventListener('click', event => {
      const button = event.target.closest('button');
      if (!button) return;
      if (button.dataset.drawer) this.openPanel(button.dataset.drawer);
      if (button.hasAttribute('data-scene')) this.toggleScene();
      if (button.dataset.call) this.actOnCall(button);
      if (button.dataset.note) this.changeNote(button.dataset.note, button.dataset.state, button);
      if (button.dataset.restore) {
        this.setDismissal(this.data.triage.needs_call[Number(button.dataset.restore)], null);
        this.brief(this.data);
        this.renderVault();
      }
    });
    document.addEventListener('submit', event => {
      if (!event.target.matches('[data-capture]')) return;
      event.preventDefault();
      this.capture(event.target);
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && document.body.classList.contains('scenery')) this.toggleScene();
    });
  }

  navigate(tab) {
    if (this.drawer.open) this.drawer.close();
    const trading = ['trading', 'lab', 'research'].includes(tab);
    document.body.dataset.workspace = tab;
    document.querySelector('.desk-tabs').hidden = !trading;
    document.querySelectorAll('[data-tab]').forEach(el => {
      const selected = el.closest('#os-tabs') && trading ? 'trading' : tab;
      el.setAttribute('aria-pressed', String(el.dataset.tab === selected));
    });
    this.updateTitle();
  }

  updateTitle() {
    const now = new Date();
    const hour = now.getHours();
    const greeting = hour < 5 || hour >= 18 ? 'evening' : hour < 12 ? 'morning' : 'afternoon';
    const [title, description] = Sanctum.workspaces[this.app.router.current] || Sanctum.workspaces.home;
    const keys = Object.keys(Sanctum.workspaces);
    const idx = Math.max(0, keys.indexOf(this.app.router.current)) + 1;
    this.byId('today').textContent = now.toLocaleDateString('en-US', {weekday:'short', month:'short', day:'numeric'});
    this.byId('workspace-title').textContent = title || `Good ${greeting}, Yale.`;
    this.byId('home-brief-headline').textContent = title ? description : this.headline;
    this.byId('workspace-foot').textContent = 'YM // Console  /  ' + description;
    const indicator = this.byId('page-indicator');
    if (indicator) indicator.textContent = `PAGE ${idx} / ${keys.length}`;
  }

  setupAppearance() {
    const view = this.byId('landscape-choice'), motion = this.byId('motion'), intensity = this.byId('intensity');
    const key = 'ym.sanctum.appearance';
    const reduced = matchMedia('(prefers-reduced-motion: reduce)');
    let prefs;
    try { prefs = JSON.parse(localStorage.getItem(key)); } catch {}
    view.value = prefs?.view === 'park' ? 'park' : 'highlands';
    intensity.value = Number.isFinite(prefs?.intensity) ? prefs.intensity : 100;
    motion.checked = prefs?.motion !== false;
    const apply = () => {
      document.body.dataset.view = view.value;
      document.body.classList.toggle('still', !motion.checked || reduced.matches);
      this.byId('scene').style.opacity = intensity.value / 100;
      this.byId('landscape').style.translate = '';
      const park = view.value === 'park';
      document.querySelector('.location').innerHTML = icon(park ? 'sun' : 'mountain') + view.selectedOptions[0].text;
    };
    for (const input of [view, intensity, motion]) {
      input.addEventListener('input', () => {
        apply();
        try {
          localStorage.setItem(key, JSON.stringify({view:view.value, intensity:Number(intensity.value), motion:motion.checked}));
        } catch {}
      });
    }
    reduced.addEventListener('change', apply);
    apply();
    document.addEventListener('pointermove', event => {
      if (event.pointerType !== 'mouse' || document.body.classList.contains('still') ||
          document.body.classList.contains('focus-mode') || this.drawer.open) return;
      this.byId('landscape').style.translate = `${(.5-event.clientX/innerWidth)*12}px ${(.5-event.clientY/innerHeight)*9}px`;
    }, {passive:true});
  }

  toggleScene() {
    const full = document.body.classList.toggle('scenery');
    if (full) this.sceneOpener = document.activeElement;
    (full ? document.querySelector('.return') : this.sceneOpener)?.focus({preventScroll:true});
  }

  openPanel(name) {
    this.panel = name;
    const titles = {inbox:'Quick Inbox', vault:'The Vault', settings:'Settings'};
    this.byId('drawer-title').textContent = titles[name];
    for (const panel of Object.keys(titles)) this.byId(panel+'-drawer').hidden = name !== panel;
    if (!this.drawer.open) this.drawer.showModal();
    this.drawer.scrollTop = 0;
    if (name === 'vault') {
      this.byId('vault-drawer').textContent = 'Loading history…';
      this.byId('close-drawer').focus();
    } else if (name === 'inbox') this.byId('inbox-drawer').querySelector('input').focus();
    else this.byId('landscape-choice').focus();
    if (name !== 'settings') this.loadInbox();
  }

  notify(message) {
    const notice = this.byId('notice');
    (this.drawer.open ? this.drawer : document.body).append(notice);
    notice.textContent = message;
    clearTimeout(this.noticeTimer);
    this.noticeTimer = setTimeout(() => notice.textContent = '', 3200);
  }

  sync(force = false) {
    this.app.refreshBriefing(force);
    this.loadInbox();
  }

  // Hiding a decision only changes this tab. No trading, Fit or Ops action is submitted.
  dismissal(item) {
    if (item.source === 'inbox') return null;
    const id = 'ym.call.' + item.action_id;
    let entry = this.shelved.get(id);
    if (!this.shelved.has(id)) {
      try { entry = JSON.parse(sessionStorage.getItem(id)); } catch {}
    }
    return entry?.summary === item.summary && entry?.until > Date.now() ? entry : null;
  }

  setDismissal(item, state) {
    const id = 'ym.call.' + item.action_id;
    const until = state === 'done' ? new Date().setHours(24,0,0,0) : Date.now() + 3600000;
    const entry = state && {state, until, summary:item.summary};
    this.shelved.set(id, entry);
    try {
      if (state) sessionStorage.setItem(id, JSON.stringify(entry));
      else sessionStorage.removeItem(id);
    } catch {}
  }

  brief(data) {
    const esc = Formatters.esc;
    const body = this.byId('home-brief-body');
    const watchOpen = body.querySelector('details')?.open;
    this.data = data;
    this.byId('jarvis-status').textContent = data ? 'Online' : 'Unavailable';
    this.byId('jarvis-status').classList.toggle('warn', !data);
    const calls = data?.triage.needs_call || [];
    const cards = [];
    calls.forEach((item, index) => {
      if (this.dismissal(item)) return;
      const [,symbol,domain] = Sanctum.destination(item.source);
      const note = item.source === 'inbox' ? data.inbox : null;
      const summary = note ? note.body : data.contexts?.[item.action_id] || item.summary;
      const scope = note ? 'this inbox item' : 'this decision in this tab';
      const more = note?.items?.length > 1 ? ` · +${note.items.length - 1} more` : '';
      cards.push(`<article class="call d${domain}" data-action="${esc(item.action_id)}">
        <span class="token">${icon(symbol, 19)}</span>
        <div class="call-text"><h3>${esc(item.who)}${more}</h3><p>${esc(summary)}</p>
          <small><b>Your call:</b> ${esc((item.decision || '').replace(/^Your call: /,''))}</small>
        </div>
        <div class="actions" data-index="${index}">
          <button class="primary" data-call="review">Review</button>
          <button data-call="done" title="Complete ${scope}">${icon('check')} Done</button>
          <button data-call="snoozed" title="Snooze ${scope} for one hour">${icon('time')} Snooze 1h</button>
        </div>
      </article>`);
    });
    const count = cards.length;
    this.byId('decision-total').textContent = !data ? '' : count ? count + (count === 1 ? ' decision' : ' decisions') : 'All clear';
    this.byId('call-count').textContent = data ? String(count) : '–';
    document.querySelector('.core').classList.toggle('active', !!count);
    this.headline = !data ? 'Briefing unavailable' : !count ? 'Nothing needs your attention right now.' :
      count === calls.length ? data.headline : count === 1 ? '1 thing needs you today.' : count + ' things need you today.';
    this.updateTitle();
    if (!data) {
      body.textContent = 'Could not load decisions. Refresh to retry.';
      return;
    }
    const watch = data.triage.watch;
    const rows = watch.map(item => {
      const [tab,symbol] = Sanctum.destination(item.source);
      const target = item.source === 'inbox' ? 'data-drawer="inbox"' : `data-tab="${tab}"`;
      return `<button class="watch-item" ${target}>${icon(symbol)}<span>${esc(item.who)} · ${esc(item.summary)}</span>${icon('right')}</button>`;
    });
    const html = (cards.join('') || `<p class="empty">${icon('check')} All clear for now.</p>`) +
      (rows.length ? `<details class="watch"><summary>${icon('watch')} Watch (${rows.length}) ${icon('down')}</summary>${rows.join('')}</details>` : '') +
      `<div class="handled">${icon('check')}<span>${esc(data.footer)}</span></div>`;
    if (this.lastBrief !== html || !body.querySelector('.handled')) {
      body.innerHTML = html;
      if (watchOpen && rows.length) body.querySelector('details').open = true;
      this.lastBrief = html;
    }
    if (this.panel === 'vault') this.renderVault();
  }

  actOnCall(button) {
    const item = this.data.triage.needs_call[Number(button.parentElement.dataset.index)];
    const action = button.dataset.call;
    if (item.source === 'inbox') {
      if (action === 'review' || !this.data.inbox?.id) this.openPanel('inbox');
      else this.changeNote(this.data.inbox.id, action, button);
    } else if (action === 'review') {
      this.app.router.go(Sanctum.destination(item.source)[0]);
    } else {
      this.setDismissal(item, action);
      this.brief(this.data);
      this.notify(action === 'done' ? 'Hidden for today in this tab. Restore in The Vault.' : 'Snoozed for one hour in this tab.');
    }
  }

  static async saveInbox(payload, id = null) {
    const response = await fetch('/api/inbox' + (id ? '/' + encodeURIComponent(id) : ''), {
      method:id ? 'PATCH' : 'POST', headers:{'Content-Type':'application/json'},
      body:JSON.stringify(payload)
    });
    if (!response.ok || !(await response.json()).ok) throw Error('Inbox update failed');
  }

  async capture(form) {
    const input = form.querySelector('input');
    const body = input.value.trim();
    if (!body || this.pending.has('add')) return;
    this.pending.add('add');
    const button = form.querySelector('button');
    button.disabled = true;
    try {
      await Sanctum.saveInbox({body});
      if (input.value.trim() === body) input.value = '';
      this.afterWrite('Added to inbox');
    } catch {
      this.notify('Could not add note. Your draft is still here.');
    } finally {
      this.pending.delete('add');
      button.disabled = false;
      input.focus({preventScroll:true});
    }
  }

  async changeNote(id, status, button) {
    const key = String(id);
    if (this.pending.has(key)) return;
    this.pending.add(key);
    button.disabled = true;
    try {
      await Sanctum.saveInbox({status}, key);
      const success = {done:'Marked done', read:'Marked read', snoozed:'Snoozed for one hour', archived:'Archived', new:'Restored to inbox'};
      this.afterWrite(success[status]);
    } catch {
      this.notify('Inbox update failed. Please try again.');
    } finally {
      this.pending.delete(key);
      button.disabled = false;
    }
  }

  afterWrite(message) {
    this.notify(message);
    this.sync();
    this.app.grid.loadInbox();
  }

  async loadInbox() {
    const version = ++this.inboxVersion;
    const vault = this.panel === 'vault';
    const fetchRows = async (suffix = '') => {
      const resp = await fetch('/api/inbox' + suffix, {cache:'no-store'});
      if (!resp.ok) throw Error();
      const data = await resp.json();
      if (!data.ok || !Array.isArray(data.items)) throw Error();
      return data.items;
    };
    try {
      const items = await fetchRows();
      if (version !== this.inboxVersion) return;
      this.rows = items.filter(row => !Sanctum.sleeping(row));
      this.byId('inbox-total').textContent = this.rows.length;
      for (const [id,limit] of [['quick-inline',3], ['inbox-drawer',50]]) {
        const list = this.byId(id).querySelector('.notes');
        const notes = this.rows.slice(0,limit).map(row => this.note(row));
        if (this.rows.length > limit) notes.push(`<button class="subtle" data-drawer="inbox">View ${this.rows.length - limit} more ${icon('right')}</button>`);
        const html = notes.join('') || `<p class="empty">${icon('check')} Inbox clear</p>`;
        if (list.innerHTML !== html) list.innerHTML = html;
      }
    } catch {
      if (version !== this.inboxVersion) return;
      this.byId('inbox-total').textContent = '–';
      document.querySelectorAll('.notes').forEach(list => list.textContent = 'Inbox unavailable. Refresh to retry.');
    }
    if (!vault) return;
    try {
      const groups = await Promise.all(['done','archived','snoozed'].map(status => fetchRows('?status=' + status)));
      if (version !== this.inboxVersion || this.panel !== 'vault') return;
      this.history = groups.flat().filter(row => row.status !== 'snoozed' || Sanctum.sleeping(row))
        .sort((a,b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
    } catch {
      if (version !== this.inboxVersion) return;
      this.history = null;
    }
    this.renderVault();
  }

  static sleeping(row) {
    return row.status === 'snoozed' && Date.parse(row.snoozed_until) > Date.now();
  }

  static stamp(iso) {
    const date = new Date(iso);
    if (!Number.isFinite(date.getTime())) return 'Time unknown';
    const today = date.toDateString() === new Date().toDateString();
    return date.toLocaleString('en-US', {
      ...(!today && {month:'short', day:'numeric'}), hour:'numeric', minute:'2-digit'
    });
  }

  note(row) {
    const esc = Formatters.esc;
    const unread = row.status !== 'read';
    const actions = [['read','read','Mark read'],['done','check','Done'],['snoozed','time','Snooze 1h'],['archived','archive','Archive']];
    const buttons = actions.filter(([state]) => state !== 'read' || unread).map(([state, symbol, label]) =>
      `<button class="tool" type="button" data-note="${esc(row.id)}" data-state="${state}" aria-label="${label}" title="${label}">${icon(symbol)}</button>`);
    return `<article class="note">
      <p>${unread ? '<span class="dot" aria-label="Unread"></span>' : ''}${row.title ? '<strong>'+esc(row.title)+'</strong><br>' : ''}${esc(row.body)}</p>
      <div class="note-tail"><small>${esc(row.source)} · ${Sanctum.stamp(row.created_at)}</small>
      <span class="note-controls">${buttons.join('')}</span></div>
    </article>`;
  }

  renderVault() {
    if (this.panel !== 'vault') return;
    const esc = Formatters.esc;
    const history = this.history?.map(row => {
      const time = row.status === 'snoozed' ? 'Until ' + Sanctum.stamp(row.snoozed_until) : Sanctum.stamp(row.updated_at);
      return `<article class="history-row"><div><small>${esc(row.status)} · ${time}</small>
        <p>${row.title ? '<strong>'+esc(row.title)+'</strong><br>' : ''}${esc(row.body)}</p></div>
        <button data-note="${esc(row.id)}" data-state="new">Restore</button></article>`;
    }) || [];
    const hidden = [];
    this.data?.triage.needs_call.forEach((item, index) => {
      const entry = this.dismissal(item);
      if (entry) hidden.push(`<article class="history-row"><div><small>${esc(item.who)} · ${esc(entry.state)}</small>
        <p>${esc(item.summary)}</p></div><button data-restore="${index}">Restore</button></article>`);
    });
    this.byId('vault-drawer').innerHTML = `<button class="btn" data-drawer="inbox">${icon('inbox')} Quick Inbox</button>
      ${hidden.length ? '<h3 class="subheading">Hidden in this tab</h3>' + hidden.join('') : ''}
      <h3 class="subheading">Recent inbox history</h3>
      ${history.join('') || (this.history === null ? 'History unavailable.' : this.history ? 'No recent history.' : 'Loading…')}`;
  }

  hydrate(report, state) {
    const jobs = state.jobs || {};
    const archived = jobs.backup_utc && Date.parse(jobs.backup_utc);
    const recent = archived && Date.now() - archived < 36 * 3600000;
    const backup = archived ? (recent ? 'Local copies present' : 'Older than 36 hours') : 'No recent receipt';
    const feed = state.external?.zyte;
    const source = {zyte_live:'Live result', cache:'Cached result', stale_cache:'Stale cache', unconfigured:'Unconfigured', offline_fallback:'Unavailable'};
    const scrape = source[feed?.source] || (feed?.ok ? 'Last result available' : 'No result');
    const rows = [
      ['Database backups', backup, archived ? 'Paper and console · ' + Sanctum.stamp(archived) : 'Awaiting a matching backup pair'],
      ['Lab Offload', jobs.offload || 'No report', jobs.offload_utc ? Sanctum.stamp(jobs.offload_utc) : 'Local runner'],
      ['Zyte feed', scrape, feed?._fetched_utc ? 'Checked ' + Sanctum.stamp(feed._fetched_utc) : 'Latest saved check']
    ];
    this.byId('job-health').innerHTML = rows.map(([name, status, detail]) =>
      `<div class="k"><span class="caps">${name}</span><b>${Formatters.esc(status)}</b><small>${Formatters.esc(detail)}</small></div>`).join('');
  }
}

class DayReplayController {
  static LANE_COLORS = {
    focus: '#e6bb86',
    fleet: '#9ec4e2',
    fit: '#8ed1ad',
    inbox: '#e0bc92',
    trading: '#a6cfb5'
  };

  static LANE_LABELS = {
    focus: 'Focus',
    fleet: 'Fleet',
    fit: 'Fit Lab',
    inbox: 'Inbox',
    trading: 'Trading'
  };

  static LANE_TABS = {
    focus: 'home',
    fleet: 'ops',
    fit: 'fit-dash',
    inbox: 'inbox',
    trading: 'trading'
  };

  static localTodayIso() {
    const d = new Date();
    const pad = n => String(n).padStart(2, '0');
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  static shiftIsoDate(iso, deltaDays) {
    const [y, m, d] = (iso || DayReplayController.localTodayIso()).split('-').map(Number);
    const dt = new Date(Date.UTC(y, (m || 1) - 1, (d || 1) + deltaDays));
    return dt.toISOString().slice(0, 10);
  }

  static fmtTime(epoch, includeDate = false) {
    const dt = new Date(epoch * 1000);
    if (!Number.isFinite(dt.getTime())) return '—';
    return dt.toLocaleString('en-US', includeDate
      ? {month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit'}
      : {hour: 'numeric', minute: '2-digit'});
  }

  static fmtShortDate(iso) {
    const [y, m, d] = (iso || '').split('-').map(Number);
    if (!y || !m || !d) return iso || '';
    return new Date(Date.UTC(y, m - 1, d)).toLocaleDateString('en-US', {
      month: 'short', day: 'numeric', timeZone: 'UTC'
    });
  }

  constructor(router, sanctum) {
    this.router = router;
    this.sanctum = sanctum;
    this.byId = id => document.getElementById(id);
    this.days = 1;
    this.endDate = DayReplayController.localTodayIso();
    this.hiddenLanes = new Set();
    this.data = null;
    this.loading = false;
    this.loadedOnce = false;
    this.requestSeq = 0;
    this.pinnedEventId = null;
    this.pinnedEpoch = null;
    this.hoverEpoch = null;
    this.dragging = false;
    this._bindEvents();
  }

  _bindEvents() {
    const dateInput = this.byId('replay-date');
    if (!dateInput) return;
    dateInput.value = this.endDate;
    dateInput.addEventListener('change', () => {
      if (dateInput.value) {
        this.endDate = dateInput.value;
        this.clearPin(false);
        this.load();
      }
    });
    this.byId('replay-prev').addEventListener('click', () => {
      this.endDate = DayReplayController.shiftIsoDate(this.endDate, -this.days);
      dateInput.value = this.endDate;
      this.clearPin(false);
      this.load();
    });
    this.byId('replay-next').addEventListener('click', () => {
      this.endDate = DayReplayController.shiftIsoDate(this.endDate, this.days);
      dateInput.value = this.endDate;
      this.clearPin(false);
      this.load();
    });
    this.byId('replay-today').addEventListener('click', () => {
      this.endDate = DayReplayController.localTodayIso();
      dateInput.value = this.endDate;
      this.clearPin(false);
      this.load();
    });
    this.byId('replay-jump-active').addEventListener('click', () => {
      const target = this.data?.latest_active_date;
      if (!target) return;
      this.endDate = target;
      dateInput.value = target;
      this.clearPin(false);
      this.load();
    });
    this.byId('replay-refresh').addEventListener('click', () => this.load());
    this.byId('replay-clear-pin').addEventListener('click', () => this.clearPin(true));

    this.byId('replay-days').addEventListener('click', event => {
      const btn = event.target.closest('button[data-days]');
      if (!btn) return;
      this.days = Number(btn.dataset.days) || 1;
      this.byId('replay-days').querySelectorAll('button').forEach(el => {
        const active = el === btn;
        el.classList.toggle('active', active);
        el.setAttribute('aria-pressed', String(active));
      });
      this.clearPin(false);
      this.load();
    });

    this.byId('replay-lanes').addEventListener('click', event => {
      const btn = event.target.closest('button[data-lane]');
      if (!btn) return;
      const lane = btn.dataset.lane;
      if (this.hiddenLanes.has(lane)) this.hiddenLanes.delete(lane);
      else this.hiddenLanes.add(lane);
      this.render();
    });

    this.byId('replay-activity-strip').addEventListener('click', event => {
      const bar = event.target.closest('button[data-replay-date]');
      if (!bar) return;
      this.endDate = bar.dataset.replayDate;
      dateInput.value = this.endDate;
      this.clearPin(false);
      this.load();
    });

    const openTarget = target => {
      if (target === 'inbox') this.sanctum.openPanel('inbox');
      else if (target) this.router.go(target);
    };

    this.byId('replay-moment-body').addEventListener('click', event => {
      const jump = event.target.closest('button[data-jump-active]');
      if (jump && this.data?.latest_active_date) {
        this.endDate = this.data.latest_active_date;
        dateInput.value = this.endDate;
        this.clearPin(false);
        this.load();
        return;
      }
      const btn = event.target.closest('button[data-open-ref]');
      if (btn) openTarget(btn.dataset.openRef);
    });

    this.byId('replay-feed').addEventListener('click', event => {
      const jump = event.target.closest('button[data-jump-ref]');
      if (jump) {
        event.stopPropagation();
        openTarget(jump.dataset.jumpRef);
        return;
      }
      const row = event.target.closest('[data-event-id]');
      if (!row) return;
      const id = row.dataset.eventId;
      const ev = this._visibleEvents().find(e => e.id === id);
      if (!ev) return;
      this.pinnedEventId = ev.id;
      this.pinnedEpoch = ev.epoch;
      this.hoverEpoch = null;
      this.redraw();
      this.renderMoment();
      this._syncFeedSelection();
    });
    this.byId('replay-feed').addEventListener('keydown', event => {
      if (event.key !== 'Enter' && event.key !== ' ') return;
      const row = event.target.closest('[data-event-id]');
      if (!row || event.target.closest('button')) return;
      event.preventDefault();
      row.click();
    });

    const svg = this.byId('replay-svg');
    const epochFromPointer = event => {
      const meta = this._geom;
      if (!meta) return null;
      const rect = svg.getBoundingClientRect();
      const x = ((event.clientX - rect.left) / Math.max(1, rect.width)) * meta.w;
      const clamped = Math.max(meta.padL, Math.min(meta.w - meta.padR, x));
      const frac = (clamped - meta.padL) / Math.max(1, meta.plotW);
      return meta.startEpoch + frac * (meta.endEpoch - meta.startEpoch);
    };
    const updateScrub = (epoch, pin) => {
      if (epoch == null) return;
      if (pin) {
        const nearest = this._nearestEvent(epoch);
        if (nearest && Math.abs(nearest.epoch - epoch) <= (this.data.window.end_epoch - this.data.window.start_epoch) * 0.04) {
          this.pinnedEventId = nearest.id;
          this.pinnedEpoch = nearest.epoch;
        } else {
          this.pinnedEventId = null;
          this.pinnedEpoch = epoch;
        }
        this.hoverEpoch = null;
        this.renderMoment();
        this._syncFeedSelection();
      } else {
        this.hoverEpoch = epoch;
      }
      this._updateCrosshair();
    };

    svg.addEventListener('pointerdown', event => {
      if (!this._geom) return;
      this.dragging = true;
      svg.setPointerCapture?.(event.pointerId);
      updateScrub(epochFromPointer(event), true);
    });
    svg.addEventListener('pointermove', event => {
      if (!this._geom) return;
      const ep = epochFromPointer(event);
      updateScrub(ep, this.dragging);
    });
    svg.addEventListener('pointerup', () => { this.dragging = false; });
    svg.addEventListener('pointercancel', () => { this.dragging = false; });
    svg.addEventListener('pointerleave', () => {
      if (this.dragging) return;
      this.hoverEpoch = null;
      this._updateCrosshair();
    });
    svg.addEventListener('keydown', event => {
      const events = this._visibleEvents();
      if (!events.length) return;
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        event.preventDefault();
        event.stopPropagation();
        const cur = events.findIndex(e => e.id === this.pinnedEventId);
        const dir = event.key === 'ArrowRight' ? 1 : -1;
        const next = cur < 0 ? (dir > 0 ? 0 : events.length - 1) : (cur + dir + events.length) % events.length;
        this.pinnedEventId = events[next].id;
        this.pinnedEpoch = events[next].epoch;
        this.hoverEpoch = null;
        this._updateCrosshair();
        this.renderMoment();
        this._syncFeedSelection();
      } else if (event.key === 'Escape' && (this.pinnedEpoch != null || this.pinnedEventId != null)) {
        event.preventDefault();
        event.stopPropagation();
        this.clearPin(true);
      }
    });
  }

  onShow() {
    if (!this.loadedOnce) this.load();
    else requestAnimationFrame(() => this.redraw());
  }

  clearPin(redraw = true) {
    this.pinnedEventId = null;
    this.pinnedEpoch = null;
    this.hoverEpoch = null;
    const btn = this.byId('replay-clear-pin');
    if (btn) btn.hidden = true;
    if (redraw && this.data) {
      this._updateCrosshair();
      this.renderMoment();
      this._syncFeedSelection();
    }
  }

  async load() {
    const seq = ++this.requestSeq;
    const refreshBtn = this.byId('replay-refresh');
    if (refreshBtn) refreshBtn.disabled = true;
    this.loading = true;
    const tzOffsetMin = -new Date().getTimezoneOffset();
    const qs = new URLSearchParams({
      days: String(this.days),
      date: this.endDate,
      tz_offset_min: String(tzOffsetMin)
    });
    try {
      const resp = await fetch('/api/replay?' + qs.toString(), {cache: 'no-store'});
      if (seq !== this.requestSeq) return;
      if (resp.status === 401) {
        this.byId('replay-headline').textContent = 'Session locked — unlock to view Day Replay.';
        return;
      }
      const data = await resp.json();
      if (!resp.ok || !data.ok) throw new Error(data.error || 'Replay unavailable');
      this.data = data;
      this.loadedOnce = true;
      this.render();
    } catch (err) {
      if (seq !== this.requestSeq) return;
      this.byId('replay-headline').textContent = err?.message || 'Could not load timeline.';
      this.byId('replay-kpis').innerHTML = '';
      this.byId('replay-lanes').innerHTML = '';
      this.byId('replay-feed').innerHTML = '<p class="empty">Timeline unavailable. Refresh to retry.</p>';
    } finally {
      if (seq === this.requestSeq) {
        this.loading = false;
        if (refreshBtn) refreshBtn.disabled = false;
      }
    }
  }

  _activeLanes() {
    return (this.data?.lanes || []).filter(l => !this.hiddenLanes.has(l.id));
  }

  _visibleEvents() {
    return (this.data?.events || []).filter(e => !this.hiddenLanes.has(e.lane));
  }

  _nearestEvent(epoch) {
    const events = this._visibleEvents();
    let best = null;
    let bestDist = Infinity;
    for (const ev of events) {
      const dist = Math.abs(ev.epoch - epoch);
      if (dist < bestDist) {
        bestDist = dist;
        best = ev;
      }
    }
    return best;
  }

  render() {
    if (!this.data) return;
    const esc = Formatters.esc;
    const d = this.data;
    const dateInput = this.byId('replay-date');
    if (dateInput && document.activeElement !== dateInput) dateInput.value = d.window.end_date;

    const jumpBtn = this.byId('replay-jump-active');
    const hasJump = d.latest_active_date &&
      (d.latest_active_date < d.window.start_date || d.latest_active_date > d.window.end_date);
    jumpBtn.hidden = !hasJump;
    if (hasJump) jumpBtn.textContent = 'Jump to ' + DayReplayController.fmtShortDate(d.latest_active_date);

    const rangeLabel = d.window.days === 1
      ? DayReplayController.fmtShortDate(d.window.end_date)
      : `${DayReplayController.fmtShortDate(d.window.start_date)} – ${DayReplayController.fmtShortDate(d.window.end_date)}`;
    this.byId('replay-headline').textContent = `${rangeLabel} · ${d.summary.headline}`;

    this.byId('replay-lanes').innerHTML = (d.lanes || []).map(lane => {
      const on = !this.hiddenLanes.has(lane.id);
      const col = DayReplayController.LANE_COLORS[lane.id] || 'var(--accent)';
      return `<button type="button" class="fit-chip replay-lane-chip${on ? ' active' : ''}" data-lane="${esc(lane.id)}" aria-pressed="${on}">
        <i class="replay-dot" style="background:${col}"></i>${esc(lane.label)} <span class="mono">${lane.count}</span>
      </button>`;
    }).join('');

    const cards = (d.summary.highlights || []).filter(h => !this.hiddenLanes.has(h.lane));
    this.byId('replay-kpis').innerHTML = cards.map(c => {
      const col = DayReplayController.LANE_COLORS[c.lane] || 'var(--accent)';
      return `<div class="k replay-kpi">
        <span class="caps"><i class="replay-dot" style="background:${col}"></i>${esc(c.label)}</span>
        <b>${esc(c.value)}</b>
        <small>${esc(c.detail)}</small>
      </div>`;
    }).join('');

    this.renderActivityStrip();
    requestAnimationFrame(() => this.redraw());
    this.renderMoment();
    this.renderFeed();
  }

  renderActivityStrip() {
    const strip = this.byId('replay-activity-strip');
    const days = this.data?.activity_days || [];
    if (!days.length) { strip.innerHTML = ''; return; }
    const maxCount = Math.max(1, ...days.map(d => d.count));
    const startD = this.data.window.start_date;
    const endD = this.data.window.end_date;
    const esc = Formatters.esc;
    const bars = days.map(day => {
      const inWin = day.date >= startD && day.date <= endD;
      const pct = day.count ? Math.max(18, Math.round((day.count / maxCount) * 100)) : 8;
      const title = `${day.date} · ${day.count} event${day.count === 1 ? '' : 's'}`;
      return `<button type="button" class="replay-act-bar${day.count ? ' has-data' : ''}${inWin ? ' in-window' : ''}" data-replay-date="${esc(day.date)}" title="${esc(title)}" aria-label="${esc(title)}"><span style="height:${pct}%"></span></button>`;
    }).join('');
    strip.innerHTML = `<span class="caps mono">30D</span><div class="replay-act-bars">${bars}</div><span class="caps mono">${esc(DayReplayController.fmtShortDate(days[days.length - 1].date))}</span>`;
  }

  redraw() {
    const svg = this.byId('replay-svg');
    const wrap = this.byId('replay-svg-wrap');
    if (!svg || !wrap || !this.data) return;
    const esc = Formatters.esc;
    const lanes = this._activeLanes();
    const w = Math.max(320, Math.round(wrap.clientWidth || 860));
    const narrow = w < 520;
    const padL = narrow ? 58 : 78;
    const padR = 18;
    const padT = 18;
    const padB = 28;
    const laneH = lanes.length ? (narrow ? 48 : 56) : 96;
    const h = Math.max(168, padT + padB + Math.max(1, lanes.length) * laneH);
    const plotW = Math.max(80, w - padL - padR);
    const {start_epoch: startEp, end_epoch: endEp, now_epoch: nowEp, days} = this.data.window;
    const span = Math.max(1, endEp - startEp);
    const xOf = ep => padL + ((Math.max(startEp, Math.min(endEp, ep)) - startEp) / span) * plotW;

    this._geom = {w, h, padL, padR, padT, padB, plotW, startEpoch: startEp, endEpoch: endEp, lanes, laneH};
    svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
    svg.style.height = h + 'px';

    let out = '';
    // Vertical grid ticks
    const tickCount = days === 1 ? (narrow ? 4 : 6) : days;
    for (let i = 0; i <= tickCount; i++) {
      const ep = startEp + (span * i) / tickCount;
      const x = xOf(ep);
      out += `<line x1="${x.toFixed(1)}" y1="${padT}" x2="${x.toFixed(1)}" y2="${(h - padB).toFixed(1)}" stroke="rgba(218,229,215,0.08)" stroke-width="1"/>`;
      const lbl = days === 1
        ? (i === tickCount ? '12 AM' : new Date(ep * 1000).toLocaleTimeString('en-US', {hour: 'numeric'}))
        : (i === tickCount ? '' : new Date(ep * 1000).toLocaleDateString('en-US', {month: 'short', day: 'numeric'}));
      if (lbl) {
        const anchor = i === 0 ? 'start' : (i === tickCount ? 'end' : 'middle');
        out += `<text x="${x.toFixed(1)}" y="${(h - 9).toFixed(1)}" fill="rgba(177,189,181,0.75)" font-size="10" font-family="Plex,monospace" text-anchor="${anchor}">${esc(lbl)}</text>`;
      }
    }

    if (!lanes.length) {
      out += `<text x="${(padL + plotW / 2).toFixed(1)}" y="${(padT + laneH / 2 + 4).toFixed(1)}" fill="rgba(177,189,181,0.7)" font-size="12" font-family="DM,Geist,sans-serif" text-anchor="middle">No active lanes in this window</text>`;
    }

    const events = this._visibleEvents();
    lanes.forEach((lane, idx) => {
      const yTop = padT + idx * laneH;
      const yMid = yTop + laneH / 2;
      const col = DayReplayController.LANE_COLORS[lane.id] || '#a6cfb5';
      out += `<line x1="${padL}" y1="${(yTop + laneH).toFixed(1)}" x2="${(w - padR).toFixed(1)}" y2="${(yTop + laneH).toFixed(1)}" stroke="rgba(218,229,215,0.1)" stroke-width="1"/>`;
      out += `<text x="${padL - 10}" y="${(yMid + 4).toFixed(1)}" fill="${col}" font-size="${narrow ? 9.5 : 10.5}" font-weight="600" font-family="DM,Geist,sans-serif" text-anchor="end">${esc(lane.label)}</text>`;

      if (lane.id === 'focus') {
        for (const seg of (this.data.focus_segments || [])) {
          const x1 = xOf(seg.start_epoch);
          const x2 = xOf(seg.end_epoch);
          const bw = Math.max(4, x2 - x1);
          out += `<rect x="${x1.toFixed(1)}" y="${(yMid - 11).toFixed(1)}" width="${bw.toFixed(1)}" height="22" rx="6" fill="${col}" fill-opacity="0.24" stroke="${col}" stroke-opacity="0.72" stroke-width="1"><title>Focus ${esc(DayReplayController.fmtTime(seg.start_epoch))}–${esc(DayReplayController.fmtTime(seg.end_epoch))} (${esc(seg.scope)})</title></rect>`;
        }
      } else if (lane.id === 'fleet') {
        for (const s of (this.data.fleet_series || [])) {
          if (!s.points.length) continue;
          const coords = s.points.map(pt => {
            const px = xOf(pt[0]);
            const pct = Math.max(0, Math.min(100, Number(pt[1]) || 0));
            const py = yTop + laneH - 8 - (pct / 100) * (laneH - 18);
            return [px, py];
          });
          if (coords.length > 1) {
            const line = coords.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
            const base = (yTop + laneH - 8).toFixed(1);
            const area = `${coords[0][0].toFixed(1)},${base} ${line} ${coords[coords.length - 1][0].toFixed(1)},${base}`;
            out += `<polygon points="${area}" fill="${col}" fill-opacity="0.12"/>`;
            out += `<polyline points="${line}" fill="none" stroke="${col}" stroke-width="1.6" stroke-opacity="0.88"/>`;
          } else {
            out += `<circle cx="${coords[0][0].toFixed(1)}" cy="${coords[0][1].toFixed(1)}" r="3.5" fill="${col}"/>`;
          }
        }
      }

      for (const ev of events) {
        if (ev.lane !== lane.id) continue;
        const cx = xOf(ev.epoch);
        const fill = ev.severity === 'alert' ? '#e6a695' : (ev.severity === 'warn' ? '#e6bb86' : col);
        const isPinned = ev.id === this.pinnedEventId;
        const title = `${ev.label} · ${DayReplayController.fmtTime(ev.epoch, days > 1)}`;
        if (lane.id === 'inbox') {
          const r = isPinned ? 6.5 : 4.8;
          out += `<polygon points="${cx.toFixed(1)},${(yMid - r).toFixed(1)} ${(cx + r).toFixed(1)},${yMid.toFixed(1)} ${cx.toFixed(1)},${(yMid + r).toFixed(1)} ${(cx - r).toFixed(1)},${yMid.toFixed(1)}" fill="${fill}" stroke="${isPinned ? '#e8e9df' : '#141917'}" stroke-width="${isPinned ? 1.8 : 1}"><title>${esc(title)}</title></polygon>`;
        } else if (lane.id === 'trading') {
          const rw = isPinned ? 6 : 4;
          const rh = isPinned ? 24 : 18;
          out += `<rect x="${(cx - rw / 2).toFixed(1)}" y="${(yMid - rh / 2).toFixed(1)}" width="${rw}" height="${rh}" rx="2" fill="${fill}" stroke="${isPinned ? '#e8e9df' : '#141917'}" stroke-width="${isPinned ? 1.4 : 0.8}"><title>${esc(title)}</title></rect>`;
        } else if (lane.id === 'fleet') {
          if (ev.kind === 'load' || ev.kind === 'thermal') {
            out += `<circle cx="${cx.toFixed(1)}" cy="${(yTop + 12).toFixed(1)}" r="${isPinned ? 6 : 4.5}" fill="${fill}" stroke="#141917" stroke-width="1.2"><title>${esc(title)}</title></circle>`;
          } else {
            out += `<circle cx="${cx.toFixed(1)}" cy="${yMid.toFixed(1)}" r="${isPinned ? 5 : 3}" fill="${fill}" fill-opacity="0.7"><title>${esc(title)}</title></circle>`;
          }
        } else if (lane.id === 'focus') {
          const r = isPinned ? 5.8 : 4.2;
          out += `<circle cx="${cx.toFixed(1)}" cy="${yMid.toFixed(1)}" r="${r}" fill="${fill}" stroke="${isPinned ? '#e8e9df' : '#141917'}" stroke-width="${isPinned ? 1.6 : 1.1}"><title>${esc(title)}</title></circle>`;
        } else {
          const r = isPinned ? 7 : (ev.kind === 'workout' || ev.kind === 'recovery' ? 5.8 : 4.5);
          out += `<circle cx="${cx.toFixed(1)}" cy="${yMid.toFixed(1)}" r="${r}" fill="${fill}" stroke="${isPinned ? '#e8e9df' : '#141917'}" stroke-width="${isPinned ? 1.8 : 1.1}"><title>${esc(title)}</title></circle>`;
        }
      }
    });

    if (nowEp >= startEp && nowEp <= endEp) {
      const nx = xOf(nowEp);
      out += `<line x1="${nx.toFixed(1)}" y1="${padT - 4}" x2="${nx.toFixed(1)}" y2="${(h - padB).toFixed(1)}" stroke="#a6cfb5" stroke-opacity="0.55" stroke-width="1.2" stroke-dasharray="3 3"/>`;
      out += `<text x="${nx.toFixed(1)}" y="${padT - 6}" fill="#a6cfb5" font-size="8.5" font-family="Plex,monospace" text-anchor="middle">NOW</text>`;
    }

    out += `<g id="replay-crosshair"></g>`;
    svg.innerHTML = out;
    this._updateCrosshair();
  }

  _updateCrosshair() {
    const g = this.byId('replay-crosshair');
    const readout = this.byId('replay-cursor-readout');
    if (!g || !this._geom || !this.data) return;
    const activeEp = this.hoverEpoch ?? this.pinnedEpoch;
    if (activeEp == null) {
      g.innerHTML = '';
      if (readout) readout.textContent = 'Hover or drag to scrub · Click to pin';
      return;
    }
    const {padL, padT, padB, plotW, h, startEpoch, endEpoch, lanes, laneH} = this._geom;
    const span = Math.max(1, endEpoch - startEpoch);
    const x = padL + ((Math.max(startEpoch, Math.min(endEpoch, activeEp)) - startEpoch) / span) * plotW;
    const isPinned = this.hoverEpoch == null && this.pinnedEpoch != null;
    const color = isPinned ? '#e8e9df' : '#a6cfb5';
    let inner = `<line x1="${x.toFixed(1)}" y1="${padT}" x2="${x.toFixed(1)}" y2="${(h - padB).toFixed(1)}" stroke="${color}" stroke-opacity="${isPinned ? '0.85' : '0.55'}" stroke-width="1.2" stroke-dasharray="${isPinned ? '' : '3 3'}"/>`;
    const nearest = this._nearestEvent(activeEp);
    if (nearest) {
      const lIdx = lanes.findIndex(l => l.id === nearest.lane);
      if (lIdx >= 0) {
        const yMid = padT + lIdx * laneH + laneH / 2;
        const nx = padL + ((Math.max(startEpoch, Math.min(endEpoch, nearest.epoch)) - startEpoch) / span) * plotW;
        inner += `<circle cx="${nx.toFixed(1)}" cy="${yMid.toFixed(1)}" r="9" fill="none" stroke="${color}" stroke-opacity="0.7" stroke-width="1.4"/>`;
      }
      if (readout) {
        readout.textContent = `${DayReplayController.fmtTime(activeEp, this.data.window.days > 1)} · ${nearest.label}`;
      }
    } else if (readout) {
      readout.textContent = DayReplayController.fmtTime(activeEp, this.data.window.days > 1);
    }
    g.innerHTML = inner;
  }

  renderMoment() {
    const body = this.byId('replay-moment-body');
    const title = this.byId('replay-moment-title');
    const clearBtn = this.byId('replay-clear-pin');
    if (!body || !this.data) return;
    const esc = Formatters.esc;
    const events = this._visibleEvents();
    if (!events.length) {
      title.textContent = 'Selected Moment';
      clearBtn.hidden = true;
      const jump = this.data.latest_active_date
        ? `<button type="button" class="os-btn primary" data-jump-active="1">Jump to ${esc(DayReplayController.fmtShortDate(this.data.latest_active_date))}</button>`
        : '';
      body.innerHTML = `<div class="replay-empty">
        <p>No recorded events for this window.</p>
        <small>Fit logs, Focus toggles, fleet telemetry, inbox notes, and paper runs appear here as they are recorded.</small>
        ${jump}
      </div>`;
      return;
    }

    const focusEp = this.pinnedEpoch;
    clearBtn.hidden = focusEp == null;
    title.textContent = focusEp == null
      ? 'Window Highlights'
      : `Around ${DayReplayController.fmtTime(focusEp, this.data.window.days > 1)}`;

    let selected;
    if (focusEp == null) {
      selected = events.slice(-4).reverse();
    } else {
      selected = [...events]
        .sort((a, b) => Math.abs(a.epoch - focusEp) - Math.abs(b.epoch - focusEp))
        .slice(0, 4);
    }

    body.innerHTML = selected.map(ev => {
      const col = DayReplayController.LANE_COLORS[ev.lane] || 'var(--accent)';
      const laneName = DayReplayController.LANE_LABELS[ev.lane] || ev.lane;
      const target = ev.ref?.tab || DayReplayController.LANE_TABS[ev.lane] || '';
      const targetLabel = target === 'inbox' ? 'Open Inbox' : `Open ${laneName}`;
      return `<article class="replay-moment-item${ev.id === this.pinnedEventId ? ' is-pinned' : ''}">
        <div class="replay-item-top">
          <span class="replay-lane-tag"><i class="replay-dot" style="background:${col}"></i>${esc(laneName)}</span>
          <time class="mono">${esc(DayReplayController.fmtTime(ev.epoch, this.data.window.days > 1))}</time>
        </div>
        <h4>${esc(ev.label)}</h4>
        <p>${esc(ev.detail)}</p>
        ${target ? `<button type="button" class="subtle" data-open-ref="${esc(target)}">${esc(targetLabel)} ${icon('right', 14)}</button>` : ''}
      </article>`;
    }).join('');
  }

  renderFeed() {
    const feed = this.byId('replay-feed');
    const countEl = this.byId('replay-feed-count');
    if (!feed || !this.data) return;
    const esc = Formatters.esc;
    const events = this._visibleEvents().slice().reverse();
    const trunc = this.data.truncated ? ' (LATEST)' : '';
    countEl.textContent = `${events.length} EVENT${events.length === 1 ? '' : 'S'}${trunc}`;
    if (!events.length) {
      feed.innerHTML = '<p class="empty">Nothing recorded in the active lanes.</p>';
      return;
    }
    feed.innerHTML = events.map(ev => {
      const col = DayReplayController.LANE_COLORS[ev.lane] || 'var(--accent)';
      const laneName = DayReplayController.LANE_LABELS[ev.lane] || ev.lane;
      const target = ev.ref?.tab || DayReplayController.LANE_TABS[ev.lane] || '';
      const sevCls = ev.severity === 'alert' ? ' sev-alert' : (ev.severity === 'warn' ? ' sev-warn' : '');
      const pinCls = ev.id === this.pinnedEventId ? ' is-pinned' : '';
      return `<div class="replay-feed-row${sevCls}${pinCls}" data-event-id="${esc(ev.id)}" role="button" tabindex="0">
        <i class="replay-dot" style="background:${col}"></i>
        <div class="replay-feed-main">
          <div class="replay-feed-top"><strong>${esc(ev.label)}</strong><time class="mono">${esc(DayReplayController.fmtTime(ev.epoch, this.data.window.days > 1))}</time></div>
          <small>${esc(laneName)} · ${esc(ev.detail)}</small>
        </div>
        ${target ? `<button type="button" class="tool replay-jump-icon" data-jump-ref="${esc(target)}" aria-label="Open ${esc(laneName)}" title="Open ${esc(laneName)}">${icon('open', 14)}</button>` : ''}
      </div>`;
    }).join('');
  }

  _syncFeedSelection() {
    this.byId('replay-feed')?.querySelectorAll('[data-event-id]').forEach(row => {
      const active = row.dataset.eventId === this.pinnedEventId;
      row.classList.toggle('is-pinned', active);
      if (active) row.scrollIntoView({block: 'nearest', behavior: 'smooth'});
    });
  }
}
