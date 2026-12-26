/* ==========================================================================
   Santa's Post Office — front-end app (letters only)
   Plain JavaScript, no build step. Everything user-supplied is rendered with
   textContent (never innerHTML) to keep the app safe.
   ========================================================================== */
(function () {
  'use strict';

  // ----------------------------- tiny helpers -----------------------------

  const $ = (id) => document.getElementById(id);

  function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'class') el.className = value;
      else if (key === 'text') el.textContent = value;
      else if (key === 'dataset') Object.assign(el.dataset, value);
      else if (key === 'style' && typeof value === 'object') Object.assign(el.style, value);
      else if (key.startsWith('on') && typeof value === 'function') el.addEventListener(key.slice(2).toLowerCase(), value);
      else if (['checked', 'disabled', 'hidden', 'selected', 'value', 'type', 'id', 'htmlFor', 'tabIndex'].includes(key)) el[key] = value;
      else el.setAttribute(key, value === true ? '' : String(value));
    }
    const append = (child) => {
      if (child === null || child === undefined || child === false) return;
      if (Array.isArray(child)) { child.forEach(append); return; }
      el.append(child instanceof Node ? child : document.createTextNode(String(child)));
    };
    children.forEach(append);
    return el;
  }

  async function api(path, { method = 'GET', body = null } = {}) {
    const opts = { method, headers: { Accept: 'application/json' } };
    if (body !== null) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    let res;
    try {
      res = await fetch(path, opts);
    } catch (_err) {
      const err = new Error('Network error—please check your connection and try again.');
      err.status = 0;
      throw err;
    }
    let data = null;
    try { data = await res.json(); } catch (_err) { /* not JSON */ }
    if (!res.ok) {
      const err = new Error((data && data.message) || 'Something went wrong. Please try again.');
      err.status = res.status;
      err.code = data && data.error;
      throw err;
    }
    return data;
  }

  function truncate(text, max) {
    const s = String(text || '').replace(/\s+/g, ' ').trim();
    return s.length > max ? `${s.slice(0, max - 1).trim()}…` : s;
  }

  function formatClock(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' });
  }

  function formatDateTime(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
  }

  function formatPostmarkDate(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric' }).toUpperCase();
  }

  function formatRemaining(ms) {
    const total = Math.max(0, Math.ceil(ms / 1000));
    const m = Math.floor(total / 60);
    const s = total % 60;
    if (m >= 1) return s > 0 ? `${m} min ${String(s).padStart(2, '0')} sec` : `${m} min`;
    return `${s} sec`;
  }

  // -------------------------------- state --------------------------------

  const state = {
    health: null,
    phone: localStorage.getItem('santa_phone') || '',
    currentTab: 'write',
    mailbox: null,
    mailboxPhone: '',
    mailboxPoll: null,
    lastDeadlineFire: 0,
  };

  // ------------------------------- elements -------------------------------

  const el = {
    snowCanvas: $('snowCanvas'),
    // tabs
    tabButtons: Array.from(document.querySelectorAll('.tab-btn')),
    tabPanels: Array.from(document.querySelectorAll('.tab-panel')),
    // write form
    letterForm: $('letterForm'),
    childName: $('childName'),
    childAge: $('childAge'),
    writePhone: $('writePhone'),
    letterText: $('letterText'),
    letterCount: $('letterCount'),
    formError: $('formError'),
    sendBtn: $('sendBtn'),
    sendBtnLabel: $('sendBtnLabel'),
    // mailbox
    mailboxForm: $('mailboxForm'),
    mailboxPhone: $('mailboxPhone'),
    mailboxError: $('mailboxError'),
    mailboxContent: $('mailboxContent'),
    mailboxPhoneLabel: $('mailboxPhoneLabel'),
    mailboxSummary: $('mailboxSummary'),
    mailboxRefresh: $('mailboxRefresh'),
    letterList: $('letterList'),
    mailboxEmpty: $('mailboxEmpty'),
    // modals
    successModal: $('successModal'),
    successTitle: $('successTitle'),
    successMessage: $('successMessage'),
    successDetails: $('successDetails'),
    successActions: $('successActions'),
    letterModal: $('letterModal'),
    letterPaper: $('letterPaper'),
    sentLetterDetails: $('sentLetterDetails'),
    sentLetterText: $('sentLetterText'),
    // misc
    toast: $('toast'),
  };

  // -------------------------------- toast --------------------------------

  let toastTimer = null;
  function toast(message, type = 'info') {
    if (!el.toast) return;
    el.toast.textContent = message;
    el.toast.className = `toast is-${type}`;
    el.toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.toast.hidden = true; }, 4600);
  }

  // -------------------------------- modals --------------------------------

  function openModal(id) {
    const modal = $(id);
    if (!modal) return;
    modal.hidden = false;
    document.body.classList.add('modal-open');
  }

  function closeModal(id) {
    const modal = $(id);
    if (!modal) return;
    modal.hidden = true;
    if (!document.querySelector('.modal:not([hidden])')) {
      document.body.classList.remove('modal-open');
    }
  }

  // ------------------------------- phone ---------------------------------

  function savePhone(phone) {
    state.phone = phone;
    try { localStorage.setItem('santa_phone', phone); } catch (_err) { /* private mode */ }
    for (const input of [el.writePhone, el.mailboxPhone]) {
      if (input && input.value.trim() !== phone) input.value = phone;
    }
  }

  // ------------------------------- tabs ----------------------------------

  function switchTab(name, { updateHash = true } = {}) {
    if (!['write', 'mailbox'].includes(name)) name = 'write';
    state.currentTab = name;
    el.tabButtons.forEach((btn) => {
      const active = btn.dataset.tab === name;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    el.tabPanels.forEach((panel) => {
      const active = panel.id === `tab-${name}`;
      panel.classList.toggle('is-active', active);
      panel.hidden = !active;
    });
    if (updateHash) {
      try {
        history.replaceState(null, '', name === 'write' ? location.pathname + location.search : `#${name}`);
      } catch (_err) { /* ignore */ }
    }

    if (name === 'mailbox' && state.phone) {
      if (!el.mailboxPhone.value.trim()) el.mailboxPhone.value = state.phone;
      loadMailbox(state.phone, { silent: true });
    }
  }

  // ------------------------------- health --------------------------------

  async function loadHealth() {
    try {
      state.health = await api('/api/health');
    } catch (_err) {
      state.health = null;
    }
  }

  // -------------------------------- snow ---------------------------------

  function startSnow() {
    const canvas = el.snowCanvas;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    if (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    const hero = document.querySelector('.hero');
    let w = 0;
    let h = 0;
    let flakes = [];

    const resize = () => {
      w = window.innerWidth;
      h = hero ? hero.offsetHeight : 380;
      canvas.width = w;
      canvas.height = h;
      canvas.style.height = `${h}px`;
      const count = Math.min(95, Math.floor(w / 16));
      flakes = Array.from({ length: count }, () => ({
        x: Math.random() * w,
        y: Math.random() * h,
        r: 1 + Math.random() * 2.3,
        speed: 0.5 + Math.random() * 1.2,
        drift: (Math.random() - 0.5) * 0.5,
        phase: Math.random() * Math.PI * 2,
        sway: 0.4 + Math.random() * 0.9,
      }));
    };
    resize();
    window.addEventListener('resize', resize);

    let last = performance.now();
    const frame = (now) => {
      const dt = Math.min(48, now - last);
      last = now;
      ctx.clearRect(0, 0, w, h);
      ctx.fillStyle = 'rgba(255, 255, 255, 0.85)';
      for (const f of flakes) {
        f.y += f.speed * dt * 0.055;
        f.phase += dt * 0.0012;
        f.x += Math.sin(f.phase) * f.sway * dt * 0.03 + f.drift * dt * 0.015;
        if (f.y > h + 6) { f.y = -6; f.x = Math.random() * w; }
        if (f.x < -6) f.x = w + 6;
        else if (f.x > w + 6) f.x = -6;
        ctx.beginPath();
        ctx.arc(f.x, f.y, f.r, 0, Math.PI * 2);
        ctx.fill();
      }
      requestAnimationFrame(frame);
    };
    requestAnimationFrame(frame);
  }

  // ----------------------------- write form -------------------------------

  function showFormError(message) {
    el.formError.textContent = message;
    el.formError.hidden = false;
  }
  function hideFormError() {
    el.formError.hidden = true;
    el.formError.textContent = '';
  }
  function setSending(busy) {
    el.sendBtn.disabled = busy;
    el.sendBtn.classList.toggle('is-loading', busy);
    el.sendBtnLabel.textContent = busy ? 'Sending to the North Pole…' : 'Send Letter to Santa';
  }

  function updateLetterCount() {
    const len = el.letterText.value.length;
    el.letterCount.textContent = `${len} / 1000`;
    el.letterCount.classList.toggle('is-near', len >= 950);
  }

  async function submitLetter(e) {
    e.preventDefault();
    hideFormError();
    const fd = new FormData(el.letterForm);
    const payload = {
      child_name: String(fd.get('child_name') || '').trim(),
      age: String(fd.get('age') || '').trim(),
      phone: String(fd.get('phone') || '').trim(),
      letter_text: String(fd.get('letter_text') || '').trim(),
    };

    if (!payload.child_name) { showFormError("Please enter the child's name."); el.childName.focus(); return; }
    if (!payload.phone) { showFormError('Please enter a phone number so Santa can reply.'); el.writePhone.focus(); return; }
    if (payload.letter_text.length < 5) { showFormError('Please write a short letter to Santa first!'); el.letterText.focus(); return; }

    setSending(true);
    try {
      const res = await api('/api/letters', { method: 'POST', body: payload });
      savePhone(payload.phone);
      el.letterText.value = '';
      updateLetterCount();
      showSuccessModal(res);
    } catch (err) {
      showFormError(err.message);
      el.formError.scrollIntoView({ behavior: 'smooth', block: 'center' });
    } finally {
      setSending(false);
    }
  }

  function detailRow(label, value) {
    return h('div', { class: 'detail-row' }, h('span', { text: label }), h('span', { text: value }));
  }

  function showSuccessModal(res) {
    const letter = res.letter;

    el.successTitle.textContent = 'Your letter is on its way!';
    el.successMessage.textContent = res.message;

    el.successDetails.replaceChildren(
      detailRow('Child', `${letter.child_name}${letter.age ? ` (age ${letter.age})` : ''}`),
      detailRow('Reply type', '💌 Handwritten letter reply'),
      detailRow('Arrives', `Within the hour · around ${formatClock(letter.scheduled_at)}`),
      detailRow('Phone', letter.phone_masked)
    );

    el.successActions.replaceChildren(
      h('button', {
        type: 'button', class: 'btn btn-primary',
        onclick: () => {
          closeModal('successModal');
          switchTab('mailbox');
          loadMailbox(state.phone, { silent: true });
        },
      }, "📬 Go to Santa's Mailbox"),
      h('button', {
        type: 'button', class: 'btn btn-ghost',
        onclick: () => closeModal('successModal'),
      }, '✍️ Write Another Letter')
    );

    openModal('successModal');
  }

  // ------------------------------ status UI -------------------------------

  function statusClass(letter) {
    return letter.status === 'scheduled' ? 'chip-scheduled' : 'chip-delivered';
  }

  function statusText(letter) {
    if (letter.status === 'scheduled') return '⏳ On its way';
    return '💌 Delivered';
  }

  function notifyTransitions(previousLetters, nextLetters) {
    if (!previousLetters || !previousLetters.length) return;
    const prevMap = new Map(previousLetters.map((l) => [l.id, l.status]));
    for (const letter of nextLetters) {
      const oldStatus = prevMap.get(letter.id);
      if (oldStatus === 'scheduled' && letter.status === 'delivered') {
        toast(`💌 A handwritten reply from Santa just arrived for ${letter.child_name}!`, 'success');
      }
    }
  }

  function buildCountdownBox(letter) {
    const line = h('div', { class: 'countdown-line' });
    line.append(document.createTextNode("Santa's reply arrives in about "));
    line.append(h('strong', { class: 'countdown', dataset: { deadline: letter.scheduled_at }, text: '…' }));
    const sub = h('div', {
      class: 'countdown-sub',
      text: `Expected arrival: around ${formatClock(letter.scheduled_at)} · within 1 hour`,
    });
    const box = h('div', { class: 'countdown-box' }, line, sub);
    box.append(h('div', { class: 'progress' },
      h('div', { class: 'progress-fill', dataset: { start: letter.created_at, end: letter.scheduled_at } })
    ));
    return box;
  }

  function buildLetterCard(letter) {
    const card = h('article', {
      class: 'letter-item',
      dataset: { id: letter.id, status: letter.status },
    });

    card.append(h('div', { class: 'letter-item-head' },
      h('div', { class: 'letter-avatar', 'aria-hidden': 'true' }, '✉️'),
      h('div', { class: 'letter-item-title' },
        h('strong', { text: letter.child_name }),
        h('span', { class: 'letter-item-meta', text: `· Letter to Santa · ${formatDateTime(letter.created_at)}` })
      ),
      h('span', { class: `status-chip ${statusClass(letter)}`, text: statusText(letter) })
    ));

    card.append(h('p', { class: 'letter-preview', text: `“${truncate(letter.letter_text, 120)}”` }));

    if (letter.status === 'scheduled') {
      card.append(buildCountdownBox(letter));
    } else {
      card.classList.add('is-clickable');
      card.tabIndex = 0;
      card.setAttribute('role', 'button');
      card.setAttribute('aria-label', `Open Santa's handwritten reply for ${letter.child_name}`);
      card.addEventListener('click', () => openLetterModal(letter));
      card.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openLetterModal(letter); }
      });
      card.append(h('p', {
        class: 'letter-item-status',
        text: `💌 Delivered ${formatDateTime(letter.delivered_at)} · Santa's handwritten reply is ready to read!`,
      }));
      const actions = h('div', { class: 'letter-item-actions' },
        h('button', {
          type: 'button', class: 'btn btn-primary',
          onclick: (e) => { e.stopPropagation(); openLetterModal(letter); },
        }, "💌 Open Santa's Reply")
      );
      card.append(actions);
    }

    return card;
  }

  // ------------------------------- mailbox --------------------------------

  function showMailboxError(message) {
    el.mailboxError.textContent = message;
    el.mailboxError.hidden = false;
  }
  function hideMailboxError() {
    el.mailboxError.hidden = true;
    el.mailboxError.textContent = '';
  }

  async function loadMailbox(phone, { silent = false } = {}) {
    if (!silent) hideMailboxError();
    try {
      const data = await api(`/api/mailbox?phone=${encodeURIComponent(phone)}`);
      const previous = (state.mailbox && state.mailboxPhone === phone) ? state.mailbox.letters : [];
      state.mailbox = data;
      state.mailboxPhone = phone;
      savePhone(phone);
      notifyTransitions(previous, data.letters);
      renderMailbox();
      scheduleMailboxPoll();
      return data;
    } catch (err) {
      if (!silent) showMailboxError(err.message);
      return null;
    }
  }

  function renderMailbox() {
    const data = state.mailbox;
    if (!data) return;
    el.mailboxContent.hidden = false;
    el.mailboxPhoneLabel.textContent = data.phone_masked;
    el.mailboxSummary.textContent = `${data.letters.length} ${data.letters.length === 1 ? 'letter' : 'letters'} in this mailbox`;
    el.letterList.replaceChildren();
    el.mailboxEmpty.hidden = data.letters.length > 0;
    for (const letter of data.letters) {
      el.letterList.append(buildLetterCard(letter));
    }
  }

  function scheduleMailboxPoll() {
    if (state.mailboxPoll) clearInterval(state.mailboxPoll);
    state.mailboxPoll = null;
    const hasScheduled = !!(state.mailbox && state.mailbox.letters.some((l) => l.status === 'scheduled'));
    if (!hasScheduled) return;
    state.mailboxPoll = setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (state.currentTab === 'mailbox' && state.mailboxPhone) {
        loadMailbox(state.mailboxPhone, { silent: true });
      }
    }, 10000);
  }

  // ---------------------------- countdown tick ----------------------------

  function tickCountdowns() {
    document.querySelectorAll('.countdown[data-deadline]').forEach((node) => {
      const ms = new Date(node.dataset.deadline).getTime() - Date.now();
      node.textContent = ms <= 0 ? 'just a moment…' : formatRemaining(ms);
    });
    document.querySelectorAll('.progress-fill[data-end]').forEach((node) => {
      const start = new Date(node.dataset.start).getTime();
      const end = new Date(node.dataset.end).getTime();
      const pct = end <= start ? 100 : Math.min(100, Math.max(0, ((Date.now() - start) / (end - start)) * 100));
      node.style.width = `${pct}%`;
    });

    let fired = false;
    document.querySelectorAll('.countdown[data-deadline]').forEach((node) => {
      if (new Date(node.dataset.deadline).getTime() <= Date.now() && node.dataset.fired !== '1') {
        node.dataset.fired = '1';
        fired = true;
      }
    });
    if (fired) triggerDeadlineRefresh();
  }

  function triggerDeadlineRefresh() {
    const now = Date.now();
    if (now - state.lastDeadlineFire < 3000) return;
    state.lastDeadlineFire = now;
    if (state.currentTab === 'mailbox' && state.mailboxPhone) loadMailbox(state.mailboxPhone, { silent: true });
  }

  // ---------------------------- letter modal ------------------------------

  function openLetterModal(letter) {
    const reply = letter.reply_text || '';
    el.letterPaper.replaceChildren();

    const postmark = h('div', { class: 'postmark', 'aria-hidden': 'true' },
      h('span', { class: 'postmark-top', text: 'NORTH POLE' }),
      h('span', { class: 'postmark-mid', text: 'POST OFFICE' }),
      h('span', { class: 'postmark-date', text: formatPostmarkDate(letter.delivered_at || letter.created_at) }),
      h('span', { class: 'postmark-star', text: '★' })
    );
    const stamp = h('div', { class: 'stamp', 'aria-hidden': 'true' },
      h('span', { class: 'stamp-emoji', text: '🎅' }),
      h('span', { class: 'stamp-text', text: 'NORTH POLE POST' }),
      h('span', { class: 'stamp-price', text: '25¢' })
    );
    el.letterPaper.append(h('div', { class: 'letter-top' }, postmark, stamp));
    el.letterPaper.append(h('div', {
      class: 'letter-to',
      text: `To: ${letter.child_name}${letter.age ? ` (age ${letter.age})` : ''}`,
    }));

    const body = h('div', { class: 'letter-body' });
    const paragraphs = reply.split(/\n\s*\n/).map((p) => p.trim()).filter(Boolean);
    paragraphs.forEach((paragraph, index) => {
      const lines = paragraph.split('\n');
      let cls = 'letter-para';
      if (index === 0 && /^(dear|my dear|hello|hi|dearest)\b/i.test(paragraph) && paragraph.length < 60) {
        cls += ' letter-salutation';
      } else if (/santa claus/i.test(paragraph) && lines.length <= 5 && !/^p\.?\s?s\.?/i.test(paragraph)) {
        cls += ' letter-signature';
      } else if (/^p\.?\s?s\.?\b/i.test(paragraph)) {
        cls += ' letter-ps';
      }
      const p = h('p', { class: cls });
      lines.forEach((line, i) => {
        if (i > 0) p.append(h('br'));
        p.append(document.createTextNode(line));
      });
      body.append(p);
    });
    el.letterPaper.append(body);

    el.letterPaper.append(h('button', {
      type: 'button', class: 'wax-seal', 'aria-label': 'Close letter',
      onclick: () => closeModal('letterModal'),
    }, 'S'));

    el.sentLetterText.textContent = letter.letter_text;
    el.sentLetterDetails.open = false;
    openModal('letterModal');
    const closeBtn = el.letterModal.querySelector('.letter-close');
    if (closeBtn) closeBtn.focus();
  }

  // ------------------------------- events ---------------------------------

  function bindEvents() {
    // tabs
    el.tabButtons.forEach((btn) => btn.addEventListener('click', () => switchTab(btn.dataset.tab)));
    document.querySelectorAll('[data-goto]').forEach((btn) => {
      btn.addEventListener('click', () => switchTab(btn.dataset.goto));
    });
    window.addEventListener('hashchange', () => {
      const name = (location.hash || '').replace('#', '');
      if (['write', 'mailbox'].includes(name) && name !== state.currentTab) {
        switchTab(name, { updateHash: false });
      }
    });

    // modal close buttons / backdrop
    document.querySelectorAll('[data-close]').forEach((node) => {
      node.addEventListener('click', () => closeModal(node.dataset.close));
    });
    window.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      for (const id of ['letterModal', 'successModal']) {
        const modal = $(id);
        if (modal && !modal.hidden) { closeModal(id); break; }
      }
    });

    // write form
    el.letterForm.addEventListener('submit', submitLetter);
    el.letterText.addEventListener('input', updateLetterCount);
    updateLetterCount();

    // mailbox
    el.mailboxForm.addEventListener('submit', (e) => {
      e.preventDefault();
      const phone = el.mailboxPhone.value.trim();
      if (!phone) { showMailboxError('Please enter your phone number.'); return; }
      loadMailbox(phone, { silent: false });
    });
    el.mailboxRefresh.addEventListener('click', () => {
      const phone = el.mailboxPhone.value.trim() || state.mailboxPhone;
      if (phone) loadMailbox(phone, { silent: false });
    });
  }

  // --------------------------------- init ---------------------------------

  function init() {
    bindEvents();
    if (state.phone) {
      for (const input of [el.writePhone, el.mailboxPhone]) {
        if (input) input.value = state.phone;
      }
    }
    loadHealth();
    startSnow();

    const hash = (location.hash || '').replace('#', '');
    if (hash === 'mailbox') switchTab(hash, { updateHash: false });
    else switchTab('write', { updateHash: false });

    setInterval(tickCountdowns, 1000);
    tickCountdowns();

    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState !== 'visible') return;
      if (state.currentTab === 'mailbox' && state.mailboxPhone) loadMailbox(state.mailboxPhone, { silent: true });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
