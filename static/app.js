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
    pstnEnabled: false,
    call: {
      phase: 'idle', // idle | ringing | talking | ended
      letter: null,
      phone: '',
      messages: [],
      sending: false,
      listening: false,
      speaking: false,
      speakerOn: true,   // play Santa's voice aloud (Speaker toggle)
      micMuted: false,   // microphone muted — no speech capture (Mute toggle)
      captionsOn: true,  // Live Captions panel expanded
      primed: false,     // speechSynthesis primed inside a user gesture (iOS)
      audioEl: null,     // single reused <audio> element for Santa's neural voice
      audioPrimed: false,// <audio> unlocked inside a user gesture (iOS Safari)
      audioUrl: null,    // current blob URL for Santa's MP3
      timerHandle: null,
      startedAt: 0,
      ringHandle: null,
      ringCtx: null,
      recognition: null,
      sttSupported: false,
      autoListen: true,
      pendingFinal: '',
      listenRetries: 0,
      voices: [],
      captionTimer: null,
      captionFull: [],
      speakFinish: null,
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
    callCaptions: $('callCaptions'),
    liveCaption: $('liveCaption'),
    liveCaptionTag: $('liveCaptionTag'),
    liveCaptionText: $('liveCaptionText'),
    muteBtn: $('muteBtn'),
    muteBtnIcon: $('muteBtnIcon'),
    muteBtnLabel: $('muteBtnLabel'),
    speakerBtn: $('speakerBtn'),
    speakerBtnIcon: $('speakerBtnIcon'),
    speakerBtnLabel: $('speakerBtnLabel'),
    captionsToggleBtn: $('captionsToggleBtn'),
    callChat: $('callChat'),
    callStatus: $('callStatus'),
    micBtn: $('micBtn'),
    micBtnIcon: $('micBtnIcon'),
    micBtnLabel: $('micBtnLabel'),
    micBtnHint: $('micBtnHint'),
    endCallBtn: $('endCallBtn'),
    callTextForm: $('callTextForm'),
    callTextInput: $('callTextInput'),
    callSendBtn: $('callSendBtn'),
    endedDuration: $('endedDuration'),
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
      state.pstnEnabled = !!state.health.pstn_enabled;
    } catch (_err) {
      state.demoEnabled = true;
    }
    el.demoToggleWrap.hidden = !state.demoEnabled;
    applyCallModeCopy();
  }

  // Copy in the "Santa's Call" tab follows the active call mode. The free
  // in-app voice call is always the default; real Twilio phone calls only
  // appear when the server explicitly turns them on (ENABLE_TWILIO_PSTN=true).
  function applyCallModeCopy() {
    const real = state.pstnEnabled;
    if (el.callLead) {
      el.callLead.textContent = real
        ? 'When Santa calls, your phone rings! Answer and talk with Santa in real time about your letter.'
        : 'When Santa calls, the phone rings right here in the app—free! Answer, talk with Santa, and follow along with live captions.';
    }
    if (el.callTipsPhone) el.callTipsPhone.hidden = !real;
    if (el.callTipsBrowser) el.callTipsBrowser.hidden = real;
  }

  // The free in-app voice call is the default experience. A real phone (PSTN)
  // call is only expected when the server explicitly enabled it, and falls
  // back to the in-app call if dialling failed.
  function usesRealPhoneCall(letter) {
    return state.pstnEnabled && !(letter && letter.call_error);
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
    } else if (!isLetter && deliveredNow && state.pstnEnabled && letter.call_error) {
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
      detailRow('Reply type', isLetter
        ? '💌 Handwritten letter reply'
        : (state.pstnEnabled ? '📞 Phone call from Santa' : '📞 Free in-app voice call from Santa'))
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
      if (deliveredNow && state.pstnEnabled) {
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
      if (state.pstnEnabled && !letter.call_error) return '📞 Calling your phone';
      if (state.pstnEnabled && letter.call_error) return '⚠️ Call not connected';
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
          toast(`📞 Santa is calling ${letter.child_name} right now—free, right here in the app! Answer in Santa's Call.`, 'info');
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
        text: state.pstnEnabled
          ? '⏳ Scheduled — Santa will call your phone within 1 hour.'
          : '⏳ Scheduled — Santa will call you right here in the app within 1 hour (free!).',
      }));
      card.append(buildCountdownBox(letter, 'call'));
      if (state.demoEnabled) {
        actions.append(h('button', {
          type: 'button', class: 'btn btn-primary btn-sm',
          onclick: () => deliverNow(letter, phone),
        }, state.pstnEnabled ? '⚡ Call now (demo)' : '⚡ Ring now (demo)'));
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
          ? "📞 Santa tried to call your phone, but the call couldn't connect. You can still answer right here in the app."
          : '📞 Santa is calling you right now—free! Answer right here in the app.',
      }));
      if (letter.call_error) card.append(h('p', { class: 'call-error-note', text: letter.call_error }));
      actions.append(h('button', {
        type: 'button', class: 'btn btn-primary',
        onclick: () => answerFromCard(letter, phone),
      }, failed ? '📞 Answer in app instead' : '📞 Answer Now'));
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
      if (typeof data.pstn_enabled === 'boolean') state.pstnEnabled = data.pstn_enabled;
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
      l.status === 'scheduled' || (state.pstnEnabled && l.delivery_type === 'call' && l.status === 'delivered')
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
      if (typeof data.pstn_enabled === 'boolean') state.pstnEnabled = data.pstn_enabled;
      el.demoToggleWrap.hidden = !state.demoEnabled;
      applyCallModeCopy();
      savePhone(phone);
      notifyTransitions(previous, nextLetters);
      renderCallList();
      scheduleCallPoll();

      if (state.currentTab === 'call' && state.call.phase === 'idle' && !state.pstnEnabled) {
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
      l.status === 'scheduled' || (state.pstnEnabled && l.status === 'delivered')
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

  // ------------------------- audio unlock & ringtone ----------------------

  function ensureAudioCtx() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return null;
    if (!state.call.ringCtx) {
      try { state.call.ringCtx = new Ctx(); } catch (_err) { return null; }
    }
    if (state.call.ringCtx.state === 'suspended') {
      try { state.call.ringCtx.resume().catch(() => {}); } catch (_err) { /* ignore */ }
    }
    return state.call.ringCtx;
  }

  // iOS Safari only unlocks audio inside a user gesture: resume the
  // AudioContext and air one silent utterance so Santa's voice can play later.
  function primeSpeech() {
    if (state.call.primed || !('speechSynthesis' in window)) return;
    try {
      const warmup = new SpeechSynthesisUtterance(' ');
      warmup.volume = 0;
      warmup.rate = 1;
      warmup.pitch = 1;
      window.speechSynthesis.speak(warmup);
      state.call.primed = true;
      refreshVoices();
    } catch (_err) { /* ignore */ }
  }

  function unlockAudio() {
    const ctx = ensureAudioCtx();
    if (ctx && ctx.state === 'suspended') {
      try { ctx.resume(); } catch (_err) { /* ignore */ }
    }
    primeSpeech();
    primeSantaAudio();
  }

  // ------------------------- Santa's neural voice audio --------------------

  // A tiny silent WAV used to unlock the shared <audio> element inside a tap.
  // iOS Safari only allows later programmatic playback on an element that was
  // first played during a user gesture (the Answer tap).
  const SILENT_WAV = 'data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA';

  function ensureSantaAudio() {
    if (!state.call.audioEl) {
      try {
        const audio = new Audio();
        audio.preload = 'auto';
        audio.setAttribute('playsinline', '');
        audio.setAttribute('webkit-playsinline', '');
        state.call.audioEl = audio;
      } catch (_err) { return null; }
    }
    return state.call.audioEl;
  }

  function primeSantaAudio() {
    const audio = ensureSantaAudio();
    if (!audio || state.call.audioPrimed) return;
    try {
      audio.src = SILENT_WAV;
      const started = audio.play();
      state.call.audioPrimed = true;
      const release = () => {
        try {
          if (!state.call.speaking && audio.src === SILENT_WAV) {
            audio.pause();
            audio.currentTime = 0;
          }
        } catch (_err) { /* ignore */ }
      };
      if (started && typeof started.then === 'function') {
        started.then(release).catch(() => { state.call.audioPrimed = false; });
      }
      setTimeout(release, 500);
    } catch (_err) { /* ignore */ }
  }

  function base64ToBlobUrl(base64, mime) {
    const binary = atob(String(base64 || ''));
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return URL.createObjectURL(new Blob([bytes], { type: mime || 'audio/mpeg' }));
  }

  function releaseSantaAudioUrl() {
    if (state.call.audioUrl) {
      try { URL.revokeObjectURL(state.call.audioUrl); } catch (_err) { /* ignore */ }
      state.call.audioUrl = null;
    }
  }

  function playChime(ctx, when, freq, duration, peak) {
    try {
      const osc = ctx.createOscillator();
      const overtone = ctx.createOscillator();
      const gain = ctx.createGain();
      const overtoneGain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.value = freq;
      overtone.type = 'triangle';
      overtone.frequency.value = freq * 2;
      overtoneGain.gain.value = 0.16;
      gain.gain.setValueAtTime(0.0001, when);
      gain.gain.exponentialRampToValueAtTime(peak, when + 0.03);
      gain.gain.exponentialRampToValueAtTime(0.0001, when + duration);
      osc.connect(gain);
      overtone.connect(overtoneGain).connect(gain);
      gain.connect(ctx.destination);
      osc.start(when);
      overtone.start(when);
      osc.stop(when + duration + 0.04);
      overtone.stop(when + duration + 0.04);
    } catch (_err) { /* ignore audio errors */ }
  }

  // A gentle bell-like "Santa is calling" jingle (G-E-G-C, then a soft echo).
  function playRingBurst() {
    const ctx = ensureAudioCtx();
    if (!ctx || !state.call.speakerOn) return;
    if (ctx.state === 'suspended') return; // will ring once audio is unlocked
    const t0 = ctx.currentTime + 0.02;
    const notes = [
      [783.99, 0.00, 0.24],   // G5
      [659.25, 0.20, 0.24],   // E5
      [783.99, 0.40, 0.24],   // G5
      [1046.50, 0.60, 0.42],  // C6
      [783.99, 1.04, 0.20],   // G5
      [659.25, 1.24, 0.20],   // E5
      [1046.50, 1.44, 0.52],  // C6
    ];
    for (const [freq, offset, duration] of notes) {
      playChime(ctx, t0 + offset, freq, duration, 0.085);
    }
  }

  function vibrateRing() {
    if (navigator.vibrate) {
      try { navigator.vibrate([280, 180, 280, 600]); } catch (_err) { /* ignore */ }
    }
  }

  function startRingtone() {
    stopRingtone();
    playRingBurst();
    vibrateRing();
    state.call.ringHandle = setInterval(() => {
      playRingBurst();
      vibrateRing();
    }, 2400);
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

  // Pick the warmest, deepest English voice available for Santa. en-GB /
  // en-US male voices (Daniel, Arthur, Alex, Guy…) sound most like a jolly
  // grandpa; offline voices are preferred because they are the most reliable
  // on iPhone Safari.
  function pickSantaVoice() {
    let voices = state.call.voices || [];
    if (!voices.length && 'speechSynthesis' in window) {
      try { voices = window.speechSynthesis.getVoices() || []; } catch (_err) { voices = []; }
    }
    const english = voices.filter((v) => /^en[-_]/i.test(v.lang || ''));
    if (!english.length) return null;
    const score = (v) => {
      const name = v.name || '';
      let s = 0;
      if (/daniel|arthur|oliver|thomas|alex|fred|aaron|gordon|google uk english male/i.test(name)) s += 50;
      if (/microsoft (guy|ryan|davis|brian|christopher|eric|roger|steffan)/i.test(name)) s += 45;
      if (/male/i.test(name) && !/female/i.test(name)) s += 20;
      if (/en[-_](GB|AU|IE)/i.test(v.lang || '')) s += 12;
      else if (/en[-_](US|CA)/i.test(v.lang || '')) s += 10;
      if (/samantha|karen|moira|tessa|victoria|aria|jenny|zira|female|google us english/i.test(name)) s -= 30;
      if (v.localService) s += 6;
      if (/premium|enhanced|natural|neural/i.test(name)) s += 8;
      return s;
    };
    return english.slice().sort((a, b) => score(b) - score(a))[0] || null;
  }

  // Text as Santa should say it: no emojis or stage directions, gentle pauses.
  function forSpeech(text) {
    return String(text || '')
      .replace(/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}\u{FE0F}\u{200D}]/gu, '')
      .replace(/[*_`#]/g, '')
      .replace(/\s*[—–]\s*/g, ', ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  // --------------------------- live captions ------------------------------

  function setLiveCaptionLabel(text) {
    if (el.liveCaptionTag) el.liveCaptionTag.textContent = text;
  }

  function hideLiveCaption() {
    if (state.call.captionTimer) {
      clearInterval(state.call.captionTimer);
      state.call.captionTimer = null;
    }
    state.call.captionFull = [];
    if (!el.liveCaption) return;
    el.liveCaption.hidden = true;
    if (el.liveCaptionText) el.liveCaptionText.textContent = '';
  }

  function showLiveCaption(text, who) {
    if (!el.liveCaption || !state.call.captionsOn) return;
    const value = String(text || '').trim();
    if (!value) { hideLiveCaption(); return; }
    if (state.call.captionTimer) {
      clearInterval(state.call.captionTimer);
      state.call.captionTimer = null;
    }
    state.call.captionFull = [];
    el.liveCaption.hidden = false;
    el.liveCaption.classList.toggle('is-child', who === 'child');
    setLiveCaptionLabel(who === 'child' ? 'You said' : 'Santa said');
    if (el.liveCaptionText) el.liveCaptionText.textContent = value;
  }

  // Prepare the Live Caption panel and return the words to reveal one by one.
  function beginLiveCaption(text, who) {
    if (!el.liveCaption || !state.call.captionsOn) return [];
    hideLiveCaption();
    const words = String(text || '').trim().split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    state.call.captionFull = words;
    el.liveCaption.hidden = false;
    el.liveCaption.classList.toggle('is-child', who === 'child');
    setLiveCaptionLabel(who === 'child' ? 'You said' : 'Live Caption');
    return words;
  }

  // Type Santa's line out word by word while he speaks, like live subtitles.
  function startLiveCaption(text, who) {
    const words = beginLiveCaption(text, who);
    if (!words.length) return;
    let i = 0;
    if (el.liveCaptionText) el.liveCaptionText.textContent = '';
    state.call.captionTimer = setInterval(() => {
      i += 1;
      if (el.liveCaptionText) el.liveCaptionText.textContent = words.slice(0, i).join(' ');
      if (i >= words.length) {
        clearInterval(state.call.captionTimer);
        state.call.captionTimer = null;
      }
    }, 150);
  }

  function finishLiveCaption() {
    const words = state.call.captionFull;
    if (state.call.captionTimer) {
      clearInterval(state.call.captionTimer);
      state.call.captionTimer = null;
    }
    if (!words || !words.length || !el.liveCaptionText) return;
    el.liveCaptionText.textContent = words.join(' ');
    setLiveCaptionLabel(el.liveCaption && el.liveCaption.classList.contains('is-child') ? 'You said' : 'Santa said');
  }

  // ------------------------------ Santa voice -----------------------------

  function cancelSpeech() {
    state.call.speaking = false;
    finishLiveCaption();
    const audio = state.call.audioEl;
    if (audio) {
      try {
        audio.onended = null;
        audio.onerror = null;
        audio.pause();
        audio.currentTime = 0;
      } catch (_err) { /* ignore */ }
    }
    if ('speechSynthesis' in window) {
      try { window.speechSynthesis.cancel(); } catch (_err) { /* ignore */ }
    }
    const finish = state.call.speakFinish;
    state.call.speakFinish = null;
    if (finish) finish();
  }

  // Speak Santa's line. Order: server Neural TTS audio (a natural, human-
  // sounding grandpa voice, returned as a base64 MP3) first, then the
  // browser's built-in speech synthesis only as a last resort.
  function speakSanta(text, audioPayload) {
    return new Promise((resolve) => {
      const plain = forSpeech(text);
      if (!plain) {
        updateCallStatus();
        resolve();
        scheduleAutoListen();
        return;
      }
      if (!state.call.speakerOn) {
        // Speaker is off: captions still tell the story.
        showLiveCaption(plain, 'santa');
        updateCallStatus();
        resolve();
        scheduleAutoListen();
        return;
      }

      // If an earlier line is somehow still playing, stop it cleanly first.
      if (state.call.speakFinish) cancelSpeech();

      let done = false;
      let safetyTimer = null;
      let captionTimer = null;
      let fallbackStarted = false;
      const clearCaptionTimer = () => {
        if (captionTimer) { clearInterval(captionTimer); captionTimer = null; }
      };
      const finish = () => {
        if (done) return;
        done = true;
        if (safetyTimer) clearTimeout(safetyTimer);
        clearCaptionTimer();
        const playing = state.call.audioEl;
        if (playing) {
          playing.onended = null;
          playing.onerror = null;
          try {
            if (!playing.paused) { playing.pause(); playing.currentTime = 0; }
          } catch (_err) { /* ignore */ }
        }
        if (state.call.speakFinish === finish) state.call.speakFinish = null;
        state.call.speaking = false;
        finishLiveCaption();
        updateCallStatus();
        resolve();
        scheduleAutoListen();
      };

      // Last-resort fallback: the browser's built-in speech synthesis.
      const speakWithBrowserVoice = () => {
        if (fallbackStarted) return true;
        if (!('speechSynthesis' in window)) return false;
        fallbackStarted = true;
        try { window.speechSynthesis.cancel(); } catch (_err) { /* ignore */ }
        refreshVoices();
        const utterance = new SpeechSynthesisUtterance(plain);
        utterance.lang = 'en-US';
        utterance.pitch = 0.52; // deep, thick 70-year-old grandpa Santa voice
        utterance.rate = 0.84;  // slow and unhurried, like a kind old grandpa
        utterance.volume = 1;
        const voice = pickSantaVoice();
        if (voice) {
          utterance.voice = voice;
          utterance.lang = voice.lang || 'en-US';
        }
        utterance.onend = finish;
        utterance.onerror = finish;
        startLiveCaption(plain, 'santa');
        try {
          window.speechSynthesis.speak(utterance);
        } catch (_err) {
          finish();
          return true;
        }
        safetyTimer = setTimeout(finish, Math.min(60000, Math.max(8000, plain.length * 105)));
        return true;
      };

      state.call.speaking = true;
      state.call.speakFinish = finish;
      updateCallStatus();

      // 1) Server-generated Neural TTS MP3 (edge-tts / OpenAI).
      const audio = ensureSantaAudio();
      if (audio && audioPayload && audioPayload.audio_base64) {
        let url = null;
        try { url = base64ToBlobUrl(audioPayload.audio_base64, audioPayload.mime); } catch (_err) { url = null; }
        if (url) {
          releaseSantaAudioUrl();
          state.call.audioUrl = url;
          const words = beginLiveCaption(plain, 'santa');
          let shown = 0;
          if (el.liveCaptionText) el.liveCaptionText.textContent = '';
          const syncCaption = () => {
            const dur = audio.duration;
            if (!isFinite(dur) || dur <= 0 || !words.length) return;
            const ratio = Math.max(0, Math.min(1, audio.currentTime / dur));
            const target = Math.min(words.length, Math.max(1, Math.ceil((ratio * 0.96 + 0.04) * words.length)));
            if (target !== shown) {
              shown = target;
              if (el.liveCaptionText) el.liveCaptionText.textContent = words.slice(0, shown).join(' ');
            }
          };
          captionTimer = setInterval(syncCaption, 100);
          audio.onended = finish;
          audio.onerror = () => {
            if (done) return;
            clearCaptionTimer();
            audio.onended = null;
            audio.onerror = null;
            try { audio.pause(); } catch (_err) { /* ignore */ }
            if (!speakWithBrowserVoice()) finish();
          };
          try { audio.src = url; audio.load(); } catch (_err) { /* play() handles it */ }
          let played = null;
          try { played = audio.play(); } catch (_err) { played = null; }
          if (played && typeof played.then === 'function') {
            played.then(() => {
              if (!done) safetyTimer = setTimeout(finish, Math.min(90000, Math.max(14000, plain.length * 135)));
            }).catch(() => {
              if (done) return;
              clearCaptionTimer();
              audio.onended = null;
              audio.onerror = null;
              if (!speakWithBrowserVoice()) finish();
            });
          } else {
            safetyTimer = setTimeout(finish, Math.min(90000, Math.max(14000, plain.length * 135)));
          }
          return;
        }
      }

      // 2) Last-resort fallback: the browser's built-in speech synthesis.
      if (!speakWithBrowserVoice()) {
        // No voice available at all: captions still tell the story.
        showLiveCaption(plain, 'santa');
        finish();
      }
    });
  }

  function scheduleAutoListen() {
    if (!state.call.autoListen || state.call.phase !== 'talking') return;
    if (state.call.sending || state.call.speaking || state.call.micMuted) return;
    setTimeout(() => {
      if (state.call.autoListen && state.call.phase === 'talking' && !state.call.sending
        && !state.call.speaking && !state.call.micMuted && !state.call.listening) {
        state.call.listenRetries = 0;
        startListening({ auto: true });
      }
    }, 420);
  }

  // ------------------------------- speech recognition ----------------------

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
      if (interim.trim()) showLiveCaption(interim.trim(), 'child');
      if (finalText.trim()) state.call.pendingFinal = finalText.trim();
    };
    rec.onerror = (event) => {
      state.call.listening = false;
      updateMicUi();
      const code = event.error || '';
      if (code === 'not-allowed' || code === 'service-not-allowed') {
        state.call.autoListen = false;
        toast('Microphone access is blocked. No problem—you can type what you want to say to Santa below!', 'error');
      } else if (code === 'network') {
        state.call.autoListen = false;
        toast('Voice recognition needs an internet connection. You can type your reply to Santa instead!', 'error');
      } else if (code === 'audio-capture') {
        state.call.autoListen = false;
        toast('No microphone was found. You can type your reply to Santa instead!', 'error');
      } else if (code === 'no-speech' || code === 'aborted') {
        // stay quiet — onend decides what happens next
      } else {
        toast('Voice input had a hiccup. Tap to speak again, or type below.', 'info');
      }
      updateCallStatus();
    };
    rec.onend = () => {
      state.call.listening = false;
      updateMicUi();
      const text = state.call.pendingFinal;
      state.call.pendingFinal = '';
      if (text && state.call.phase === 'talking' && !state.call.sending && !state.call.speaking) {
        state.call.listenRetries = 0;
        sendChildMessage(text);
        return;
      }
      updateCallStatus();
      // Hands-free: after a quiet pause, try listening once more before
      // asking the child to tap the mic button.
      if (state.call.phase === 'talking' && state.call.autoListen && !state.call.micMuted
        && !state.call.sending && !state.call.speaking && state.call.listenRetries < 1) {
        state.call.listenRetries += 1;
        setTimeout(() => {
          if (state.call.phase === 'talking' && state.call.autoListen && !state.call.micMuted
            && !state.call.sending && !state.call.speaking && !state.call.listening) {
            startListening({ auto: true });
          }
        }, 600);
      }
    };
    return rec;
  }

  function initSpeechSupport() {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      state.call.sttSupported = false;
    } else {
      state.call.sttSupported = true;
      try {
        state.call.recognition = createRecognition(SR);
      } catch (_err) {
        state.call.sttSupported = false;
        state.call.recognition = null;
      }
    }
    if ('speechSynthesis' in window) {
      refreshVoices();
      try { window.speechSynthesis.onvoiceschanged = refreshVoices; } catch (_err) { /* ignore */ }
    }
    updateMicUi();
  }

  function startListening({ auto = false } = {}) {
    if (state.call.phase !== 'talking' || state.call.sending || state.call.speaking || state.call.micMuted) return;
    if (!state.call.sttSupported || !state.call.recognition) {
      if (el.callTextInput) el.callTextInput.focus();
      toast('Voice input is not available in this browser. No problem—type your message to Santa below!', 'info');
      return;
    }
    if (state.call.listening) return;
    if (!auto) state.call.listenRetries = 0;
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
    const hasPending = !!state.call.pendingFinal;
    if (state.call.recognition) {
      try {
        if (hasPending) state.call.recognition.stop();
        else state.call.recognition.abort();
      } catch (_err) { /* ignore */ }
    }
    if (!hasPending) {
      state.call.pendingFinal = '';
      state.call.listening = false;
    }
    updateMicUi();
    updateCallStatus();
  }

  function toggleListening() {
    if (state.call.phase !== 'talking' || state.call.sending) return;
    if (state.call.micMuted) {
      setMicMuted(false);
      startListening({ auto: false });
      return;
    }
    if (!state.call.sttSupported) {
      if (el.callTextInput) el.callTextInput.focus();
      toast('Voice input is not available in this browser. No problem—type your message to Santa below!', 'info');
      return;
    }
    if (state.call.listening) stopListening();
    else startListening({ auto: false });
  }

  function setMicMuted(muted) {
    state.call.micMuted = !!muted;
    if (state.call.micMuted) {
      state.call.autoListen = false;
      state.call.pendingFinal = '';
      if (state.call.recognition) {
        try { state.call.recognition.abort(); } catch (_err) { /* ignore */ }
      }
      state.call.listening = false;
    } else {
      state.call.autoListen = true;
      state.call.listenRetries = 0;
    }
    updateMicUi();
    updateCallStatus();
  }

  function setSpeakerOn(on) {
    state.call.speakerOn = !!on;
    if (!state.call.speakerOn) {
      cancelSpeech();
    }
    updateMicUi();
    updateCallStatus();
    if (state.call.speakerOn === false) scheduleAutoListen();
  }

  function updateMicUi() {
    if (el.micBtn) {
      const listening = !!state.call.listening;
      const muted = !!state.call.micMuted;
      el.micBtn.classList.toggle('is-listening', listening);
      el.micBtn.setAttribute('aria-pressed', listening ? 'true' : 'false');
      el.micBtn.disabled = !!state.call.sending;
      if (el.micBtnIcon) el.micBtnIcon.textContent = listening ? '🎙️' : (muted ? '🔇' : '🎤');
      if (!state.call.sttSupported) {
        el.micBtnLabel.textContent = 'Type your reply below';
        if (el.micBtnHint) el.micBtnHint.textContent = 'Voice input is not available in this browser';
      } else if (muted) {
        el.micBtnLabel.textContent = 'Microphone muted';
        if (el.micBtnHint) el.micBtnHint.textContent = 'Tap Mute to turn the microphone back on';
      } else if (listening) {
        el.micBtnLabel.textContent = 'Listening… tap to stop';
        if (el.micBtnHint) el.micBtnHint.textContent = 'Speak now — Santa is listening';
      } else {
        el.micBtnLabel.textContent = 'Tap to speak';
        if (el.micBtnHint) el.micBtnHint.textContent = 'Santa will listen after he finishes talking';
      }
    }
    if (el.muteBtn) {
      const muted = !!state.call.micMuted;
      el.muteBtn.classList.toggle('is-muted', muted);
      el.muteBtn.setAttribute('aria-pressed', muted ? 'true' : 'false');
      if (el.muteBtnIcon) el.muteBtnIcon.textContent = muted ? '🔇' : '🎤';
      if (el.muteBtnLabel) el.muteBtnLabel.textContent = muted ? 'Unmute' : 'Mute';
    }
    if (el.speakerBtn) {
      const on = !!state.call.speakerOn;
      el.speakerBtn.classList.toggle('is-on', on);
      el.speakerBtn.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (el.speakerBtnIcon) el.speakerBtnIcon.textContent = on ? '🔊' : '🔇';
      if (el.speakerBtnLabel) el.speakerBtnLabel.textContent = on ? 'Speaker' : 'Speaker off';
    }
    if (el.captionsToggleBtn) {
      el.captionsToggleBtn.classList.toggle('is-on', !!state.call.captionsOn);
      el.captionsToggleBtn.setAttribute('aria-pressed', state.call.captionsOn ? 'true' : 'false');
    }
    if (el.callCaptions) el.callCaptions.hidden = !state.call.captionsOn;
  }

  function updateCallStatus() {
    if (!el.callStatus) return;
    const talking = el.callTalking;
    if (talking) talking.classList.remove('is-speaking', 'is-listening', 'is-thinking');
    el.callStatus.classList.remove('is-speaking', 'is-listening', 'is-thinking');
    if (state.call.phase !== 'talking') {
      el.callStatus.textContent = '';
      return;
    }
    if (state.call.sending) {
      el.callStatus.classList.add('is-thinking');
      if (talking) talking.classList.add('is-thinking');
      el.callStatus.textContent = 'Santa is thinking…';
    } else if (state.call.speaking) {
      el.callStatus.classList.add('is-speaking');
      if (talking) talking.classList.add('is-speaking');
      el.callStatus.textContent = state.call.speakerOn ? 'Santa is speaking…' : 'Santa is talking (speaker off)…';
    } else if (state.call.listening) {
      el.callStatus.classList.add('is-listening');
      if (talking) talking.classList.add('is-listening');
      el.callStatus.textContent = 'Listening to you…';
    } else if (state.call.micMuted) {
      el.callStatus.textContent = 'Microphone is muted';
    } else if (!state.call.sttSupported) {
      el.callStatus.textContent = 'Type what you want to say to Santa below.';
    } else {
      el.callStatus.textContent = 'Tap to speak, or type below.';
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

  function formatCallDuration(seconds) {
    const m = Math.floor(seconds / 60);
    const s = seconds % 60;
    return m > 0 ? `${m} min ${String(s).padStart(2, '0')} sec` : `${s} sec`;
  }

  function cleanupCallResources() {
    state.call.autoListen = false;
    stopCallTimer();
    stopRingtone();
    cancelSpeech();
    releaseSantaAudioUrl();
    hideLiveCaption();
    if (state.call.recognition) {
      try { state.call.recognition.abort(); } catch (_err) { /* ignore */ }
    }
    state.call.listening = false;
    state.call.speaking = false;
    state.call.sending = false;
    state.call.pendingFinal = '';
    state.call.listenRetries = 0;
    updateMicUi();
  }

  function setChatBusy(busy) {
    state.call.sending = busy;
    el.callSendBtn.disabled = busy;
    el.callTextInput.disabled = busy;
    el.micBtn.disabled = busy;
    updateMicUi();
    updateCallStatus();
  }

  function startIncomingCall(letter, phone) {
    if (!letter || letter.status !== 'delivered') return;
    // With PSTN calling enabled, the real phone rings instead of the app.
    if (usesRealPhoneCall(letter)) return;
    if (state.call.phase === 'ringing' || state.call.phase === 'talking') return;
    cleanupCallResources();
    state.call.letter = letter;
    state.call.phone = phone || state.callPhone || state.phone;
    state.call.phase = 'ringing';
    state.call.messages = [];
    state.call.speakerOn = true;
    state.call.micMuted = false;
    state.call.captionsOn = true;
    state.call.autoListen = true;
    state.call.listenRetries = 0;
    state.call.audioPrimed = false; // re-unlock the <audio> element on the Answer tap
    el.incomingChild.textContent = `${letter.child_name}, Santa is calling you!`;
    el.callIncoming.hidden = false;
    el.callTalking.hidden = true;
    el.callEnded.hidden = true;
    el.callOverlay.hidden = false;
    document.body.classList.add('call-open');
    updateMicUi();
    startRingtone();
    setTimeout(() => { try { el.answerCallBtn.focus(); } catch (_err) { /* ignore */ } }, 40);
  }

  async function answerCall() {
    const letter = state.call.letter;
    const phone = state.call.phone;
    if (!letter || state.call.phase !== 'ringing') return;
    // Must run inside the tap/click gesture so iOS Safari unlocks audio.
    unlockAudio();
    stopRingtone();

    // Switch to the active call screen right away — Santa's natural voice
    // (Neural TTS MP3) is prepared by the server while we say "Connecting…".
    state.call.phase = 'talking';
    state.call.sending = true; // keep mic/send disabled while connecting
    el.callIncoming.hidden = true;
    el.callEnded.hidden = true;
    el.callTalking.hidden = false;
    el.callChat.replaceChildren();
    if (el.callStatus) el.callStatus.textContent = 'Connecting to the North Pole…';
    startCallTimer();
    hideLiveCaption();
    updateMicUi();

    try {
      const res = await api('/api/call/start', { method: 'POST', body: { letter_id: letter.id, phone } });
      state.call.letter = res.letter;
      state.call.messages = (res.messages || []).slice();
      state.call.autoListen = true;
      state.call.listenRetries = 0;
      state.call.messages.forEach((message) => appendCallBubble(message.role, message.content, false));
      setChatBusy(false);
      updateMicUi();
      updateCallStatus();
      scrollCallChat();

      const last = state.call.messages[state.call.messages.length - 1];
      if (res.new_greeting && last && last.role === 'santa') {
        await speakSanta(last.content, res.greeting_audio || null);
      } else {
        scheduleAutoListen();
      }
      updateCallStatus();
    } catch (err) {
      stopRingtone();
      state.call.sending = false;
      updateMicUi();
      state.call.phase = 'idle';
      toast(err.message, 'error');
      el.callOverlay.hidden = true;
      document.body.classList.remove('call-open');
      if (err.code === 'CALL_FINISHED' && phone) loadCallList(phone, { silent: true });
    }
  }

  async function sendChildMessage(text) {
    const message = String(text || '').trim();
    if (!message || state.call.sending || state.call.phase !== 'talking') return;
    state.call.autoListen = true;
    setChatBusy(true);
    appendCallBubble('child', message, true);
    state.call.messages.push({ role: 'child', content: message });
    showLiveCaption(message, 'child');

    try {
      const res = await api('/api/call/chat', {
        method: 'POST',
        body: { letter_id: state.call.letter.id, phone: state.call.phone, message },
      });
      state.call.messages.push({ role: 'santa', content: res.reply });
      appendCallBubble('santa', res.reply, true);
      state.call.letter = res.letter;
      const isFinal = !!(res.end_call || res.status === 'completed');
      if (isFinal) state.call.autoListen = false;
      setChatBusy(false);
      await speakSanta(res.reply, res.audio || null);
      if (isFinal) {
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
    state.call.autoListen = false;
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
    state.call.autoListen = false;
    cleanupCallResources();
    const seconds = state.call.startedAt ? Math.max(0, Math.floor((Date.now() - state.call.startedAt) / 1000)) : 0;
    state.call.phase = 'ended';
    el.callIncoming.hidden = true;
    el.callTalking.hidden = true;
    el.callEnded.hidden = false;
    el.endedSub.textContent = subtitle || 'Thank you for talking with Santa!';
    if (el.endedDuration) {
      if (seconds >= 1) {
        el.endedDuration.hidden = false;
        el.endedDuration.textContent = `Call duration · ${formatCallDuration(seconds)}`;
      } else {
        el.endedDuration.hidden = true;
      }
    }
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
    cancelSpeech();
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
    hideLiveCaption();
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
      const next = !state.call.micMuted;
      setMicMuted(next);
      if (!next) scheduleAutoListen();
    });
    el.speakerBtn.addEventListener('click', () => setSpeakerOn(!state.call.speakerOn));
    el.captionsToggleBtn.addEventListener('click', () => {
      state.call.captionsOn = !state.call.captionsOn;
      if (!state.call.captionsOn) hideLiveCaption();
      updateMicUi();
      if (state.call.captionsOn) scrollCallChat();
    });
    el.callTextForm.addEventListener('submit', (e) => {
      e.preventDefault();
      const text = el.callTextInput.value.trim();
      if (!text) return;
      el.callTextInput.value = '';
      sendChildMessage(text);
    });

    // Browsers (especially iOS Safari) only unlock audio inside a user
    // gesture, so warm up Web Audio + speech synthesis on the first tap.
    document.addEventListener('pointerdown', unlockAudio, { passive: true });
    document.addEventListener('touchstart', unlockAudio, { passive: true });
    document.addEventListener('keydown', unlockAudio);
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

    if ('speechSynthesis' in window) {
      setTimeout(refreshVoices, 300);
      setTimeout(refreshVoices, 1200);
    }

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
