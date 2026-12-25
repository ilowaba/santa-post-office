/* ==========================================================================
   Santa's Post Office — front-end app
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

  function formatDateShort(iso) {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return '';
    return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', year: 'numeric' });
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
    demoEnabled: true,
    twilioConfigured: false,
    phone: localStorage.getItem('santa_phone') || '',
    currentTab: 'write',
    mailbox: null,
    mailboxPhone: '',
    mailboxPoll: null,
    callLetters: [],
    callPhone: '',
    callPoll: null,
    autoRung: new Set(),
    lastDeadlineFire: 0,
    phoneCallUsedToday: false,
    call: {
      phase: 'idle', // idle | ringing | talking | ended
      letter: null,
      phone: '',
      messages: [],
      sending: false,
      listening: false,
      speaking: false,
      muted: false,
      timerHandle: null,
      startedAt: 0,
      ringHandle: null,
      ringCtx: null,
      recognition: null,
      sttSupported: false,
      autoListen: false,
      pendingFinal: '',
      voices: [],
    },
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
    choiceLetterCard: $('choiceLetterCard'),
    choiceCallCard: $('choiceCallCard'),
    callUsedWarning: $('callUsedWarning'),
    callLimitNotice: $('callLimitNotice'),
    demoToggleWrap: $('demoToggleWrap'),
    demoToggle: $('demoToggle'),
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
    mailboxCallUsed: $('mailboxCallUsed'),
    letterList: $('letterList'),
    mailboxEmpty: $('mailboxEmpty'),
    // calls tab
    callLead: $('callLead'),
    callTipsPhone: $('callTipsPhone'),
    callTipsBrowser: $('callTipsBrowser'),
    callForm: $('callForm'),
    callPhone: $('callPhone'),
    callError: $('callError'),
    callListWrap: $('callListWrap'),
    callList: $('callList'),
    callEmpty: $('callEmpty'),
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
    transcriptModal: $('transcriptModal'),
    transcriptTitle: $('transcriptTitle'),
    transcriptSub: $('transcriptSub'),
    transcriptList: $('transcriptList'),
    // call overlay
    callOverlay: $('callOverlay'),
    callIncoming: $('callIncoming'),
    callTalking: $('callTalking'),
    callEnded: $('callEnded'),
    incomingChild: $('incomingChild'),
    declineCallBtn: $('declineCallBtn'),
    answerCallBtn: $('answerCallBtn'),
    callTimer: $('callTimer'),
    muteBtn: $('muteBtn'),
    callChat: $('callChat'),
    callStatus: $('callStatus'),
    micBtn: $('micBtn'),
    micBtnLabel: $('micBtnLabel'),
    endCallBtn: $('endCallBtn'),
    callTextForm: $('callTextForm'),
    callTextInput: $('callTextInput'),
    callSendBtn: $('callSendBtn'),
    endedSub: $('endedSub'),
    endedTranscript: $('endedTranscript'),
    closeCallBtn: $('closeCallBtn'),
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
    for (const input of [el.writePhone, el.mailboxPhone, el.callPhone]) {
      if (input && input.value.trim() !== phone) input.value = phone;
    }
  }

  // ------------------------------- tabs ----------------------------------

  function switchTab(name, { updateHash = true } = {}) {
    if (!['write', 'mailbox', 'call'].includes(name)) name = 'write';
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
      if (state.mailbox && state.mailboxPhone === state.phone) {
        loadMailbox(state.phone, { silent: true });
      } else if (!state.mailbox) {
        loadMailbox(state.phone, { silent: true });
      }
    }
    if (name === 'call' && state.phone && state.call.phase === 'idle') {
      if (!el.callPhone.value.trim()) el.callPhone.value = state.phone;
      loadCallList(state.phone, { silent: state.callLetters.length > 0 });
    }
  }

  // ------------------------------- health --------------------------------

  async function loadHealth() {
    try {
      state.health = await api('/api/health');
      state.demoEnabled = !!state.health.demo_enabled;
      state.twilioConfigured = !!state.health.twilio_configured;
    } catch (_err) {
      state.demoEnabled = true;
    }
    el.demoToggleWrap.hidden = !state.demoEnabled;
    applyCallModeCopy();
  }

  // Copy in the "Santa's Call" tab follows the active call mode: a real phone
  // call when Twilio is configured, otherwise the in-browser call simulator.
  function applyCallModeCopy() {
    const real = state.twilioConfigured;
    if (el.callLead) {
      el.callLead.textContent = real
        ? 'When Santa calls, your phone rings! Answer and talk with Santa in real time about your letter.'
        : 'When Santa calls, the phone rings right here! Answer and chat with Santa in real time about your letter.';
    }
    if (el.callTipsPhone) el.callTipsPhone.hidden = !real;
    if (el.callTipsBrowser) el.callTipsBrowser.hidden = real;
  }

  // Real phone calls (Twilio) are the primary experience. The in-browser
  // simulator is used only when Twilio is not configured, or as a fallback
  // when a real call could not be placed.
  function usesRealPhoneCall(letter) {
    return state.twilioConfigured && !(letter && letter.call_error);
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

  function updateChoiceCards() {
    const checked = document.querySelector('input[name="delivery_type"]:checked');
    const value = checked ? checked.value : 'letter';
    el.choiceLetterCard.classList.toggle('is-selected', value === 'letter');
    el.choiceCallCard.classList.toggle('is-selected', value === 'call');
  }

  // Demo / test mode is exempt from the 1-call-per-day limit.
  function demoModeOn() {
    return !!(state.demoEnabled && el.demoToggle && el.demoToggle.checked);
  }

  function applyCallUsedWarning(callUsedToday) {
    state.phoneCallUsedToday = !!callUsedToday;
    const demo = demoModeOn();
    el.callUsedWarning.hidden = !state.phoneCallUsedToday || demo;
    if (el.callLimitNotice) el.callLimitNotice.hidden = demo;
  }

  let phoneCheckTimer = null;
  function schedulePhoneCheck() {
    clearTimeout(phoneCheckTimer);
    phoneCheckTimer = setTimeout(async () => {
      const raw = el.writePhone.value.trim();
      const digits = raw.replace(/\D/g, '');
      if (digits.length < 8) {
        applyCallUsedWarning(false);
        return;
      }
      try {
        const data = await api(`/api/mailbox?phone=${encodeURIComponent(raw)}`);
        applyCallUsedWarning(data.call_used_today);
      } catch (_err) {
        applyCallUsedWarning(false);
      }
    }, 600);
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
      delivery_type: String(fd.get('delivery_type') || 'letter'),
      demo: !!el.demoToggle.checked,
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
      if (err.code === 'DAILY_CALL_LIMIT') applyCallUsedWarning(true);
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
    const isLetter = letter.delivery_type === 'letter';
    const deliveredNow = letter.status === 'delivered';
    const realCallNow = !isLetter && deliveredNow && usesRealPhoneCall(letter);

    if (realCallNow) {
      el.successTitle.textContent = 'Santa is calling your real phone now!';
      el.successMessage.textContent = 'Pick up your phone and talk with Santa! Follow your call status in Santa\'s Call.';
    } else if (!isLetter && deliveredNow && state.twilioConfigured && letter.call_error) {
      el.successTitle.textContent = "Santa's call couldn't connect";
      el.successMessage.textContent = letter.call_error;
    } else {
      el.successTitle.textContent = isLetter
        ? (deliveredNow ? "Santa's reply is already here!" : 'Your letter is on its way!')
        : (deliveredNow ? "Santa's call is ready!" : 'Your call request is on its way!');
      el.successMessage.textContent = res.message;
    }

    el.successDetails.replaceChildren();
    el.successDetails.append(
      detailRow('Child', `${letter.child_name}${letter.age ? ` (age ${letter.age})` : ''}`),
      detailRow('Reply type', isLetter ? '💌 Handwritten letter reply' : '📞 Phone call from Santa')
    );
    if (deliveredNow && letter.demo) {
      el.successDetails.append(detailRow('Delivery', 'Instantly (demo mode)'));
    } else if (isLetter) {
      el.successDetails.append(detailRow('Arrives', `Within the hour · around ${formatClock(letter.scheduled_at)}`));
    } else {
      el.successDetails.append(detailRow('Call time', `Within the hour · around ${formatClock(letter.scheduled_at)}`));
    }
    el.successDetails.append(detailRow('Phone', letter.phone_masked));

    el.successActions.replaceChildren();
    const writeAnother = () => closeModal('successModal');

    if (isLetter) {
      if (deliveredNow) {
        el.successActions.append(h('button', {
          type: 'button', class: 'btn btn-primary',
          onclick: () => { closeModal('successModal'); openLetterModal(letter); },
        }, "💌 Read Santa's Reply"));
      } else {
        el.successActions.append(h('button', {
          type: 'button', class: 'btn btn-primary',
          onclick: () => { closeModal('successModal'); switchTab('mailbox'); loadMailbox(state.phone, { silent: true }); },
        }, "📮 Go to Santa's Mailbox"));
      }
      el.successActions.append(h('button', { type: 'button', class: 'btn btn-ghost', onclick: writeAnother }, '✍️ Write Another Letter'));
    } else {
      if (deliveredNow && state.twilioConfigured) {
        el.successActions.append(
          h('button', {
            type: 'button', class: 'btn btn-primary',
            onclick: () => { closeModal('successModal'); switchTab('call'); loadCallList(state.phone, { silent: true }); },
          }, '📞 View Call Status'),
          h('button', {
            type: 'button', class: 'btn btn-ghost',
            onclick: () => { closeModal('successModal'); switchTab('mailbox'); loadMailbox(state.phone, { silent: true }); },
          }, "📮 Go to Santa's Mailbox")
        );
      } else if (deliveredNow) {
        el.successActions.append(h('button', {
          type: 'button', class: 'btn btn-primary',
          onclick: async () => {
            closeModal('successModal');
            state.autoRung.add(letter.id);
            switchTab('call');
            startIncomingCall(letter, state.phone);
            loadCallList(state.phone, { silent: true });
          },
        }, "📞 Answer Santa's Call"));
      } else {
        el.successActions.append(
          h('button', {
            type: 'button', class: 'btn btn-primary',
            onclick: () => { closeModal('successModal'); switchTab('mailbox'); loadMailbox(state.phone, { silent: true }); },
          }, "📮 Go to Santa's Mailbox"),
          h('button', {
            type: 'button', class: 'btn btn-ghost',
            onclick: () => { closeModal('successModal'); switchTab('call'); loadCallList(state.phone, { silent: true }); },
          }, "📞 Go to Santa's Call")
        );
      }
      el.successActions.append(h('button', { type: 'button', class: 'btn btn-ghost', onclick: writeAnother }, '✍️ Write Another Letter'));
    }

    openModal('successModal');
  }

  // ------------------------------ status UI -------------------------------

  function statusClass(letter) {
    if (letter.delivery_type === 'letter') {
      return letter.status === 'scheduled' ? 'chip-scheduled' : 'chip-delivered';
    }
    if (letter.status === 'scheduled') return 'chip-scheduled';
    if (letter.status === 'delivered') return 'chip-ringing';
    return 'chip-completed';
  }

  function statusText(letter) {
    if (letter.delivery_type === 'letter') {
      if (letter.status === 'scheduled') return '⏳ On its way';
      return '💌 Delivered';
    }
    if (letter.status === 'scheduled') return '⏳ Call scheduled';
    if (letter.status === 'delivered') {
      if (state.twilioConfigured && !letter.call_error) return '📞 Calling your phone';
      if (state.twilioConfigured && letter.call_error) return '⚠️ Call not connected';
      return '📞 Ringing now';
    }
    return '✅ Call completed';
  }

  function notifyTransitions(previousLetters, nextLetters) {
    if (!previousLetters || !previousLetters.length) return;
    const prevMap = new Map(previousLetters.map((l) => [l.id, l.status]));
    for (const letter of nextLetters) {
      const oldStatus = prevMap.get(letter.id);
      if (oldStatus === 'scheduled' && letter.status === 'delivered') {
        if (letter.delivery_type === 'letter') {
          toast(`💌 A handwritten reply from Santa just arrived for ${letter.child_name}!`, 'success');
        } else if (usesRealPhoneCall(letter)) {
          toast(`📞 Santa is calling ${letter.child_name}'s phone right now! Pick up the phone!`, 'info');
        } else {
          toast(`📞 Santa is calling ${letter.child_name} right now! Answer in Santa's Call.`, 'info');
        }
      }
    }
  }

  function buildCountdownBox(letter, kind) {
    const isCall = kind === 'call';
    const line = h('div', { class: 'countdown-line' });
    line.append(document.createTextNode(isCall ? 'Santa will call in about ' : "Santa's reply arrives in about "));
    line.append(h('strong', { class: 'countdown', dataset: { deadline: letter.scheduled_at }, text: '…' }));
    const sub = h('div', {
      class: 'countdown-sub',
      text: `${isCall ? 'Scheduled call' : 'Expected arrival'}: around ${formatClock(letter.scheduled_at)} · within 1 hour`,
    });
    const box = h('div', { class: 'countdown-box' }, line, sub);
    box.append(h('div', { class: 'progress' },
      h('div', { class: 'progress-fill', dataset: { start: letter.created_at, end: letter.scheduled_at } })
    ));
    return box;
  }

  function buildLetterCard(letter, phone) {
    const isLetter = letter.delivery_type === 'letter';
    const card = h('article', {
      class: 'letter-item',
      dataset: { id: letter.id, status: letter.status, type: letter.delivery_type },
    });

    card.append(h('div', { class: 'letter-item-head' },
      h('div', { class: 'letter-avatar', 'aria-hidden': 'true' }, isLetter ? '✉️' : '📞'),
      h('div', { class: 'letter-item-title' },
        h('strong', { text: letter.child_name }),
        h('span', { class: 'letter-item-meta', text: `· ${isLetter ? 'Letter reply' : "Santa's call"} · ${formatDateTime(letter.created_at)}` })
      ),
      h('span', { class: `status-chip ${statusClass(letter)}`, text: statusText(letter) })
    ));

    card.append(h('p', { class: 'letter-preview', text: `“${truncate(letter.letter_text, 120)}”` }));

    const actions = h('div', { class: 'letter-item-actions' });

    if (isLetter && letter.status === 'scheduled') {
      card.append(buildCountdownBox(letter, 'letter'));
      if (state.demoEnabled) {
        actions.append(h('button', {
          type: 'button', class: 'btn btn-primary btn-sm',
          onclick: () => deliverNow(letter, phone),
        }, '⚡ Get it now (demo)'));
      }
    } else if (isLetter && letter.status === 'delivered') {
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
      actions.append(h('button', {
        type: 'button', class: 'btn btn-primary',
        onclick: (e) => { e.stopPropagation(); openLetterModal(letter); },
      }, "💌 Open Santa's Reply"));
    } else if (!isLetter && letter.status === 'scheduled') {
      card.append(h('p', {
        class: 'letter-item-status',
        text: state.twilioConfigured
          ? '⏳ Scheduled — Santa will call your phone within 1 hour.'
          : '⏳ Scheduled — Santa will call you right here in your browser within 1 hour.',
      }));
      card.append(buildCountdownBox(letter, 'call'));
      if (state.demoEnabled) {
        actions.append(h('button', {
          type: 'button', class: 'btn btn-primary btn-sm',
          onclick: () => deliverNow(letter, phone),
        }, state.twilioConfigured ? '⚡ Call now (demo)' : '⚡ Ring now (demo)'));
      }
    } else if (!isLetter && letter.status === 'delivered' && usesRealPhoneCall(letter)) {
      card.append(h('p', {
        class: 'letter-item-status',
        text: '📞 Calling your phone now — Santa is ringing your phone! Pick up to talk with Santa.',
      }));
      actions.append(h('button', {
        type: 'button', class: 'btn btn-ghost btn-sm',
        onclick: () => { toast('Checking your call status…', 'info'); loadCallList(phone, { silent: true }); },
      }, '🔄 Refresh status'));
    } else if (!isLetter && letter.status === 'delivered') {
      const failed = !!letter.call_error;
      card.append(h('p', {
        class: 'letter-item-status',
        text: failed
          ? "📞 Santa tried to call your phone, but the call couldn't connect. You can still answer right here in your browser."
          : '📞 Santa is calling you right now! Answer right here in your browser.',
      }));
      if (letter.call_error) card.append(h('p', { class: 'call-error-note', text: letter.call_error }));
      actions.append(h('button', {
        type: 'button', class: 'btn btn-primary',
        onclick: () => answerFromCard(letter, phone),
      }, failed ? '📞 Answer in browser instead' : '📞 Answer Now'));
    } else if (!isLetter && letter.status === 'completed') {
      card.append(h('p', { class: 'letter-item-status', text: '✅ Call completed — you talked with Santa! 🎄' }));
      actions.append(h('button', {
        type: 'button', class: 'btn btn-ghost btn-sm',
        onclick: () => openTranscript(letter, phone),
      }, '📜 View conversation'));
    }

    if (actions.childNodes.length) card.append(actions);
    return card;
  }

  async function deliverNow(letter, phone) {
    try {
      const res = await api(`/api/letters/${letter.id}/deliver-now`, { method: 'POST', body: { phone } });
      if (res.letter.delivery_type === 'letter') {
        toast(res.message, 'success');
        if (state.currentTab === 'mailbox') await loadMailbox(phone, { silent: true });
        openLetterModal(res.letter);
      } else if (res.letter.status === 'delivered' && usesRealPhoneCall(res.letter)) {
        await loadCallList(phone, { silent: true });
        switchTab('call');
        toast('📞 Santa is calling your real phone now! Pick up your phone.', 'success');
      } else {
        if (res.letter.status === 'delivered' && res.letter.call_error) {
          toast(res.letter.call_error, 'error');
        } else {
          toast(res.message, 'success');
        }
        state.autoRung.add(res.letter.id);
        await loadCallList(phone, { silent: true });
        switchTab('call');
        startIncomingCall(res.letter, phone);
      }
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function answerFromCard(letter, phone) {
    state.autoRung.add(letter.id);
    switchTab('call');
    startIncomingCall(letter, phone);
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
      state.demoEnabled = !!data.demo_enabled;
      if (typeof data.twilio_configured === 'boolean') state.twilioConfigured = data.twilio_configured;
      el.demoToggleWrap.hidden = !state.demoEnabled;
      applyCallModeCopy();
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
    el.mailboxCallUsed.hidden = !data.call_used_today;
    el.letterList.replaceChildren();
    el.mailboxEmpty.hidden = data.letters.length > 0;
    for (const letter of data.letters) {
      el.letterList.append(buildLetterCard(letter, state.mailboxPhone));
    }
  }

  function scheduleMailboxPoll() {
    if (state.mailboxPoll) clearInterval(state.mailboxPoll);
    state.mailboxPoll = null;
    const hasScheduled = !!(state.mailbox && state.mailbox.letters.some((l) => (
      l.status === 'scheduled' || (state.twilioConfigured && l.delivery_type === 'call' && l.status === 'delivered')
    )));
    if (!hasScheduled) return;
    state.mailboxPoll = setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (state.currentTab === 'mailbox' && state.mailboxPhone) {
        loadMailbox(state.mailboxPhone, { silent: true });
      }
    }, 10000);
  }

  // ------------------------------ call list -------------------------------

  function showCallError(message) {
    el.callError.textContent = message;
    el.callError.hidden = false;
  }
  function hideCallError() {
    el.callError.hidden = true;
    el.callError.textContent = '';
  }

  async function loadCallList(phone, { silent = false } = {}) {
    if (!silent) hideCallError();
    try {
      const data = await api(`/api/mailbox?phone=${encodeURIComponent(phone)}`);
      const previous = state.callPhone === phone ? state.callLetters : [];
      const nextLetters = data.letters.filter((l) => l.delivery_type === 'call');
      state.callPhone = phone;
      state.callLetters = nextLetters;
      state.callUsedToday = data.call_used_today;
      state.demoEnabled = !!data.demo_enabled;
      if (typeof data.twilio_configured === 'boolean') state.twilioConfigured = data.twilio_configured;
      el.demoToggleWrap.hidden = !state.demoEnabled;
      applyCallModeCopy();
      savePhone(phone);
      notifyTransitions(previous, nextLetters);
      renderCallList();
      scheduleCallPoll();

      if (state.currentTab === 'call' && state.call.phase === 'idle' && !state.twilioConfigured) {
        const ringing = nextLetters.find((l) => l.status === 'delivered');
        if (ringing && !state.autoRung.has(ringing.id)) {
          state.autoRung.add(ringing.id);
          startIncomingCall(ringing, phone);
        }
      }
      return data;
    } catch (err) {
      if (!silent) showCallError(err.message);
      return null;
    }
  }

  function renderCallList() {
    el.callListWrap.hidden = false;
    el.callList.replaceChildren();
    el.callEmpty.hidden = state.callLetters.length > 0;
    if (state.callUsedToday) {
      el.callList.append(h('p', {
        class: 'call-used-note',
        text: "📵 Santa's phone call has already been used today for this number. (Santa is extra busy getting gifts ready—only 1 phone call per day!)",
      }));
    }
    for (const letter of state.callLetters) {
      el.callList.append(buildLetterCard(letter, state.callPhone));
    }
  }

  function scheduleCallPoll() {
    if (state.callPoll) clearInterval(state.callPoll);
    state.callPoll = null;
    const hasScheduled = state.callLetters.some((l) => (
      l.status === 'scheduled' || (state.twilioConfigured && l.status === 'delivered')
    ));
    if (!hasScheduled) return;
    state.callPoll = setInterval(() => {
      if (document.visibilityState !== 'visible') return;
      if (state.currentTab === 'call' && state.callPhone && state.call.phase === 'idle') {
        loadCallList(state.callPhone, { silent: true });
      }
    }, 8000);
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
    if (state.currentTab === 'call' && state.callPhone && state.call.phase === 'idle') loadCallList(state.callPhone, { silent: true });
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

  // --------------------------- transcript modal ----------------------------

  async function openTranscript(letter, phone) {
    try {
      const res = await api(`/api/call/history?letter_id=${letter.id}&phone=${encodeURIComponent(phone)}`);
      renderTranscriptModal(res.letter, res.messages || []);
    } catch (err) {
      toast(err.message, 'error');
    }
  }

  function renderTranscriptModal(letter, messages) {
    el.transcriptTitle.textContent = `Your call with Santa — ${letter.child_name}`;
    el.transcriptSub.textContent = `${formatDateTime(letter.delivered_at || letter.created_at)} · ${messages.length} ${messages.length === 1 ? 'message' : 'messages'}`;
    el.transcriptList.replaceChildren();
    if (!messages.length) {
      el.transcriptList.append(h('p', { class: 'letter-item-status', text: 'No conversation was recorded for this call.' }));
    }
    for (const message of messages) {
      el.transcriptList.append(buildBubble(message.role, message.content));
    }
    openModal('transcriptModal');
  }

  function buildBubble(role, text) {
    const isSanta = role === 'santa';
    return h('div', { class: `bubble ${isSanta ? 'bubble-santa' : 'bubble-child'}` },
      isSanta ? h('span', { class: 'bubble-avatar', 'aria-hidden': 'true' }, '🎅') : null,
      h('div', { class: 'bubble-content' },
        h('span', { class: 'bubble-speaker', text: isSanta ? 'Santa Claus' : 'You' }),
        h('p', { class: 'bubble-text', text })
      )
    );
  }

  function appendCallBubble(role, text, animate = true) {
    const bubble = buildBubble(role, text);
    if (animate) bubble.classList.add('bubble-new');
    el.callChat.append(bubble);
    scrollCallChat();
    return bubble;
  }

  function scrollCallChat() {
    el.callChat.scrollTop = el.callChat.scrollHeight;
  }

  // ------------------------------ ringtone --------------------------------

  function ensureAudioCtx() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    if (!state.call.ringCtx) {
      try { state.call.ringCtx = new Ctx(); } catch (_err) { return null; }
    }
    if (state.call.ringCtx.state === 'suspended') {
      state.call.ringCtx.resume().catch(() => {});
    }
    return state.call.ringCtx;
  }

  function playRingBurst() {
    const ctx = ensureAudioCtx();
    if (!ctx || state.call.muted) return;
    const t0 = ctx.currentTime;
    const notes = [
      [880, 0, 0.22],
      [1174.66, 0.28, 0.22],
      [880, 0.56, 0.22],
      [1174.66, 0.84, 0.3],
    ];
    for (const [freq, offset, duration] of notes) {
      try {
        const osc = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.type = 'sine';
        osc.frequency.value = freq;
        gain.gain.setValueAtTime(0.0001, t0 + offset);
        gain.gain.exponentialRampToValueAtTime(0.12, t0 + offset + 0.02);
        gain.gain.exponentialRampToValueAtTime(0.0001, t0 + offset + duration);
        osc.connect(gain).connect(ctx.destination);
        osc.start(t0 + offset);
        osc.stop(t0 + offset + duration + 0.02);
      } catch (_err) { /* ignore audio errors */ }
    }
  }

  function vibrateRing() {
    if (navigator.vibrate) {
      try { navigator.vibrate([300, 200, 300, 600]); } catch (_err) { /* ignore */ }
    }
  }

  function startRingtone() {
    stopRingtone();
    playRingBurst();
    vibrateRing();
    state.call.ringHandle = setInterval(() => {
      playRingBurst();
      vibrateRing();
    }, 2200);
  }

  function stopRingtone() {
    if (state.call.ringHandle) {
      clearInterval(state.call.ringHandle);
      state.call.ringHandle = null;
    }
    if (navigator.vibrate) {
      try { navigator.vibrate(0); } catch (_err) { /* ignore */ }
    }
  }

  // ------------------------------- speech ---------------------------------

  function refreshVoices() {
    if (!('speechSynthesis' in window)) return;
    try { state.call.voices = window.speechSynthesis.getVoices() || []; } catch (_err) { state.call.voices = []; }
  }

  function pickSantaVoice() {
    let voices = state.call.voices || [];
    if (!voices.length && 'speechSynthesis' in window) {
      try { voices = window.speechSynthesis.getVoices() || []; } catch (_err) { voices = []; }
    }
    const english = voices.filter((v) => /^en[-_]/i.test(v.lang || ''));
    const preferred = ['Google US English', 'Samantha', 'Microsoft Aria', 'Microsoft Guy', 'Daniel', 'Alex'];
    for (const name of preferred) {
      const found = english.find((v) => (v.name || '').includes(name));
      if (found) return found;
    }
    return english.find((v) => /en-US/i.test(v.lang || '')) || english[0] || null;
  }

  function cancelSpeech() {
    state.call.speaking = false;
    if ('speechSynthesis' in window) {
      try { window.speechSynthesis.cancel(); } catch (_err) { /* ignore */ }
    }
  }

  function speakSanta(text) {
    return new Promise((resolve) => {
      if (!('speechSynthesis' in window) || state.call.muted || !text) {
        updateCallStatus();
        resolve();
        return;
      }
      try { window.speechSynthesis.cancel(); } catch (_err) { /* ignore */ }
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = 'en-US';
      utterance.pitch = 0.55; // a jolly grandpa Santa voice
      utterance.rate = 0.95;
      utterance.volume = 1;
      const voice = pickSantaVoice();
      if (voice) utterance.voice = voice;

      let done = false;
      let safetyTimer = null;
      const finish = () => {
        if (done) return;
        done = true;
        if (safetyTimer) clearTimeout(safetyTimer);
        state.call.speaking = false;
        updateCallStatus();
        resolve();
        if (state.call.autoListen && state.call.phase === 'talking' && !state.call.sending) {
          setTimeout(() => {
            if (state.call.autoListen && state.call.phase === 'talking' && !state.call.sending && !state.call.speaking) {
              startListening();
            }
          }, 400);
        }
      };
      utterance.onend = finish;
      utterance.onerror = finish;

      state.call.speaking = true;
      updateCallStatus();
      try {
        window.speechSynthesis.speak(utterance);
      } catch (_err) {
        finish();
        return;
      }
      safetyTimer = setTimeout(finish, Math.min(45000, Math.max(7000, text.length * 95)));
    });
  }

  function createRecognition(SpeechRecognitionCtor) {
    const rec = new SpeechRecognitionCtor();
    rec.lang = 'en-US';
    rec.interimResults = true;
    rec.continuous = false;
    rec.maxAlternatives = 1;

    rec.onstart = () => {
      state.call.listening = true;
      updateMicUi();
      updateCallStatus();
    };
    rec.onresult = (event) => {
      let interim = '';
      let finalText = '';
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const result = event.results[i];
        if (result.isFinal) finalText += result[0].transcript;
        else interim += result[0].transcript;
      }
      if (interim) el.callStatus.textContent = `“${interim.trim()}”`;
      if (finalText.trim()) state.call.pendingFinal = finalText.trim();
    };
    rec.onerror = (event) => {
      state.call.listening = false;
      state.call.autoListen = false;
      updateMicUi();
      if (event.error === 'not-allowed' || event.error === 'service-not-allowed') {
        toast('Microphone permission was blocked. You can type your replies to Santa below instead!', 'error');
      } else if (event.error === 'network') {
        toast('Voice recognition needs an internet connection. You can type your reply to Santa instead!', 'error');
      }
      updateCallStatus();
    };
    rec.onend = () => {
      state.call.listening = false;
      updateMicUi();
      const text = state.call.pendingFinal;
      state.call.pendingFinal = '';
      if (text && state.call.phase === 'talking' && !state.call.sending && !state.call.speaking) {
        sendChildMessage(text);
      } else {
        updateCallStatus();
      }
    };
    return rec;
  }

  function initSpeechSupport() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      state.call.sttSupported = false;
      return;
    }
    state.call.sttSupported = true;
    try {
      state.call.recognition = createRecognition(SR);
    } catch (_err) {
      state.call.sttSupported = false;
      state.call.recognition = null;
    }
    if ('speechSynthesis' in window) {
      refreshVoices();
      try { window.speechSynthesis.onvoiceschanged = refreshVoices; } catch (_err) { /* ignore */ }
    }
    updateMicUi();
  }

  function startListening() {
    if (state.call.phase !== 'talking' || state.call.sending || state.call.speaking) return;
    if (!state.call.recognition) {
      if (!state.call.sttSupported) {
        toast('Voice input is not supported in this browser. No problem—type your message to Santa below!', 'info');
        return;
      }
      return;
    }
    if (state.call.listening) return;
    try {
      state.call.pendingFinal = '';
      state.call.autoListen = true;
      state.call.recognition.start();
    } catch (_err) {
      /* InvalidStateError when already started — ignore */
    }
  }

  function stopListening() {
    state.call.autoListen = false;
    state.call.pendingFinal = '';
    if (state.call.recognition) {
      try { state.call.recognition.stop(); } catch (_err) { /* ignore */ }
    }
    state.call.listening = false;
    updateMicUi();
  }

  function toggleListening() {
    if (state.call.listening) stopListening();
    else startListening();
  }

  function updateMicUi() {
    if (!el.micBtn) return;
    el.micBtn.classList.toggle('is-listening', !!state.call.listening);
    el.micBtn.setAttribute('aria-pressed', state.call.listening ? 'true' : 'false');
    el.micBtnLabel.textContent = state.call.listening ? 'Listening… (tap to stop)' : 'Start Talking';
  }

  function updateCallStatus() {
    if (!el.callStatus) return;
    el.callStatus.classList.remove('is-speaking', 'is-listening');
    if (state.call.phase !== 'talking') {
      el.callStatus.textContent = '';
      return;
    }
    if (state.call.sending) {
      el.callStatus.textContent = 'Santa is reading your message…';
    } else if (state.call.speaking) {
      el.callStatus.classList.add('is-speaking');
      el.callStatus.textContent = 'Santa is talking…';
    } else if (state.call.listening) {
      el.callStatus.classList.add('is-listening');
      el.callStatus.textContent = 'Listening… speak now!';
    } else {
      el.callStatus.textContent = 'Tap 🎤 Start Talking, or type your message below.';
    }
  }

  // ----------------------------- call flow --------------------------------

  function stopCallTimer() {
    if (state.call.timerHandle) {
      clearInterval(state.call.timerHandle);
      state.call.timerHandle = null;
    }
  }

  function startCallTimer() {
    stopCallTimer();
    state.call.startedAt = Date.now();
    el.callTimer.textContent = '00:00';
    state.call.timerHandle = setInterval(() => {
      const seconds = Math.floor((Date.now() - state.call.startedAt) / 1000);
      el.callTimer.textContent = `${String(Math.floor(seconds / 60)).padStart(2, '0')}:${String(seconds % 60).padStart(2, '0')}`;
    }, 500);
  }

  function cleanupCallResources() {
    stopCallTimer();
    stopRingtone();
    cancelSpeech();
    if (state.call.recognition) {
      try { state.call.recognition.abort(); } catch (_err) { /* ignore */ }
    }
    state.call.listening = false;
    state.call.speaking = false;
    state.call.sending = false;
    state.call.autoListen = false;
    state.call.pendingFinal = '';
    updateMicUi();
  }

  function setChatBusy(busy) {
    state.call.sending = busy;
    el.callSendBtn.disabled = busy;
    el.callTextInput.disabled = busy;
    el.micBtn.disabled = busy;
    updateCallStatus();
  }

  function startIncomingCall(letter, phone) {
    if (!letter || letter.status !== 'delivered') return;
    // With Twilio configured, the real phone rings instead of the browser.
    if (usesRealPhoneCall(letter)) return;
    if (state.call.phase === 'ringing' || state.call.phase === 'talking') return;
    cleanupCallResources();
    state.call.letter = letter;
    state.call.phone = phone || state.callPhone || state.phone;
    state.call.phase = 'ringing';
    state.call.messages = [];
    state.call.muted = false;
    el.muteBtn.textContent = '🔊';
    el.incomingChild.textContent = `${letter.child_name}, Santa is calling for you!`;
    el.callIncoming.hidden = false;
    el.callTalking.hidden = true;
    el.callEnded.hidden = true;
    el.callOverlay.hidden = false;
    document.body.classList.add('call-open');
    startRingtone();
    setTimeout(() => { try { el.answerCallBtn.focus(); } catch (_err) { /* ignore */ } }, 40);
  }

  async function answerCall() {
    const letter = state.call.letter;
    const phone = state.call.phone;
    if (!letter || state.call.phase !== 'ringing') return;
    stopRingtone();
    try {
      const res = await api('/api/call/start', { method: 'POST', body: { letter_id: letter.id, phone } });
      state.call.letter = res.letter;
      state.call.messages = (res.messages || []).slice();
      state.call.phase = 'talking';
      el.callIncoming.hidden = true;
      el.callEnded.hidden = true;
      el.callTalking.hidden = false;
      el.callChat.replaceChildren();
      state.call.messages.forEach((message) => appendCallBubble(message.role, message.content, false));
      startCallTimer();
      setChatBusy(false);
      updateMicUi();
      updateCallStatus();
      scrollCallChat();

      const last = state.call.messages[state.call.messages.length - 1];
      if (res.new_greeting && last && last.role === 'santa') {
        await speakSanta(last.content);
      }
      updateCallStatus();
    } catch (err) {
      stopRingtone();
      toast(err.message, 'error');
      state.call.phase = 'idle';
      el.callOverlay.hidden = true;
      document.body.classList.remove('call-open');
      if (err.code === 'CALL_FINISHED' && phone) loadCallList(phone, { silent: true });
    }
  }

  async function sendChildMessage(text) {
    const message = String(text || '').trim();
    if (!message || state.call.sending || state.call.phase !== 'talking') return;
    setChatBusy(true);
    appendCallBubble('child', message, true);
    state.call.messages.push({ role: 'child', content: message });

    try {
      const res = await api('/api/call/chat', {
        method: 'POST',
        body: { letter_id: state.call.letter.id, phone: state.call.phone, message },
      });
      state.call.messages.push({ role: 'santa', content: res.reply });
      appendCallBubble('santa', res.reply, true);
      state.call.letter = res.letter;
      setChatBusy(false);
      await speakSanta(res.reply);
      if (res.end_call || res.status === 'completed') {
        showCallEnded('Santa waved goodbye. Merry Christmas! 🎄');
        return;
      }
      updateCallStatus();
    } catch (err) {
      setChatBusy(false);
      toast(err.message, 'error');
      if (err.code === 'CALL_FINISHED' || err.code === 'CALL_NOT_READY') {
        showCallEnded('This call has ended.');
      } else {
        updateCallStatus();
      }
    }
  }

  async function endCall() {
    if (state.call.phase !== 'talking') return;
    if (state.call.sending) return;
    cleanupCallResources();
    const letter = state.call.letter;
    const phone = state.call.phone;
    try {
      const res = await api('/api/call/end', { method: 'POST', body: { letter_id: letter.id, phone } });
      state.call.letter = res.letter;
      state.call.messages = res.messages || state.call.messages;
    } catch (err) {
      toast(err.message, 'error');
    }
    showCallEnded('Thanks for talking with Santa! He is already looking forward to your next letter.');
  }

  function showCallEnded(subtitle) {
    cleanupCallResources();
    state.call.phase = 'ended';
    el.callIncoming.hidden = true;
    el.callTalking.hidden = true;
    el.callEnded.hidden = false;
    el.endedSub.textContent = subtitle || 'Thank you for talking with Santa!';
    el.endedTranscript.replaceChildren();
    for (const message of state.call.messages) {
      el.endedTranscript.append(buildBubble(message.role, message.content));
    }
    el.callOverlay.hidden = false;
    document.body.classList.add('call-open');
    try { el.closeCallBtn.focus(); } catch (_err) { /* ignore */ }
  }

  function declineCall() {
    stopRingtone();
    state.call.phase = 'idle';
    el.callOverlay.hidden = true;
    document.body.classList.remove('call-open');
    toast('No problem! You can answer Santa\'s call anytime from "Santa\'s Call" or Santa\'s Mailbox.', 'info');
    if (state.call.phone) loadCallList(state.call.phone, { silent: true });
  }

  function closeCallOverlay() {
    cleanupCallResources();
    state.call.phase = 'idle';
    el.callOverlay.hidden = true;
    document.body.classList.remove('call-open');
    const phone = state.call.phone || state.callPhone;
    state.call.phone = '';
    if (phone) {
      if (state.currentTab === 'mailbox') loadMailbox(phone, { silent: true });
      else if (state.currentTab === 'call') loadCallList(phone, { silent: true });
    }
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
      if (['write', 'mailbox', 'call'].includes(name) && name !== state.currentTab) {
        switchTab(name, { updateHash: false });
      }
    });

    // modal close buttons / backdrop
    document.querySelectorAll('[data-close]').forEach((node) => {
      node.addEventListener('click', () => closeModal(node.dataset.close));
    });
    window.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      for (const id of ['transcriptModal', 'letterModal', 'successModal']) {
        const modal = $(id);
        if (modal && !modal.hidden) { closeModal(id); break; }
      }
    });

    // write form
    el.letterForm.addEventListener('submit', submitLetter);
    el.letterText.addEventListener('input', updateLetterCount);
    document.querySelectorAll('input[name="delivery_type"]').forEach((radio) => {
      radio.addEventListener('change', updateChoiceCards);
    });
    el.writePhone.addEventListener('input', schedulePhoneCheck);
    el.demoToggle.addEventListener('change', () => applyCallUsedWarning(state.phoneCallUsedToday));
    updateLetterCount();
    updateChoiceCards();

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

    // calls tab
    el.callForm.addEventListener('submit', (e) => {
      e.preventDefault();
      const phone = el.callPhone.value.trim();
      if (!phone) { showCallError('Please enter your phone number.'); return; }
      loadCallList(phone, { silent: false });
    });

    // call overlay
    el.answerCallBtn.addEventListener('click', answerCall);
    el.declineCallBtn.addEventListener('click', declineCall);
    el.endCallBtn.addEventListener('click', endCall);
    el.closeCallBtn.addEventListener('click', closeCallOverlay);
    el.micBtn.addEventListener('click', toggleListening);
    el.muteBtn.addEventListener('click', () => {
      state.call.muted = !state.call.muted;
      el.muteBtn.textContent = state.call.muted ? '🔇' : '🔊';
      el.muteBtn.setAttribute('aria-label', state.call.muted ? "Unmute Santa's voice" : "Mute Santa's voice");
      el.muteBtn.title = state.call.muted ? "Unmute Santa's voice" : "Mute Santa's voice";
      if (state.call.muted) cancelSpeech();
    });
    el.callTextForm.addEventListener('submit', (e) => {
      e.preventDefault();
      const text = el.callTextInput.value.trim();
      if (!text) return;
      el.callTextInput.value = '';
      sendChildMessage(text);
    });
  }

  // --------------------------------- init ---------------------------------

  function init() {
    bindEvents();
    if (state.phone) {
      for (const input of [el.writePhone, el.mailboxPhone, el.callPhone]) {
        if (input) input.value = state.phone;
      }
    }
    loadHealth();
    initSpeechSupport();
    startSnow();

    const hash = (location.hash || '').replace('#', '');
    if (['mailbox', 'call'].includes(hash)) switchTab(hash, { updateHash: false });
    else switchTab('write', { updateHash: false });

    setInterval(tickCountdowns, 1000);
    tickCountdowns();

    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState !== 'visible') return;
      if (state.currentTab === 'mailbox' && state.mailboxPhone) loadMailbox(state.mailboxPhone, { silent: true });
      if (state.currentTab === 'call' && state.callPhone && state.call.phase === 'idle') loadCallList(state.callPhone, { silent: true });
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
