// One chat turn: send, stream, stop, fail, retry, and offer the confirm button.
import {$, button, clearToasts, el, icon, rupees} from './dom.js';
import {isAbort, streamEvents} from './api.js';
import {closeCartSheet, refreshCart, showCart} from './cart.js';
import {dishImage} from './dishes.js';
import {openOrders, trackOrder} from './orders.js';
import {announce, bubble, clearActions, errorRow, note, offerActions, renderAnswer, resetThread, scrollToEnd,
  showTyping, shownPrompt} from './thread.js';
import {addStep, resetTrace, showTrace} from './trace.js';
import {speak} from './voice.js';

const input = $('prompt');
const sendButton = $('send-btn');
const CART_TOOLS = ['add_to_cart', 'set_cart_quantity'];
// Replies the server takes as approval of the pending preview. Keep in step with APPROVALS in app/agent.py.
const APPROVALS = new Set(['yes', 'yes please', 'yes confirm', 'yes go ahead', 'go ahead', 'confirm', 'confirm order',
  'place order', 'place the order', 'yes place order', 'yes place the order',
  'haan', 'han', 'haan ji', 'haanji', 'ji haan', 'haan please', 'haan confirm', 'order kar do', 'haan order kar do']);
const isApprovalText = text => APPROVALS.has(text.toLowerCase().replace(/[\s,]+/g, ' ').trim().replace(/[.!]+$/, ''));

let turn = null; // {controller, startedAt} while a reply is on its way

export const isBusy = () => Boolean(turn);

// ---------- composer ----------

function resizeInput() {
  input.style.height = 'auto';
  input.style.height = Math.min(input.scrollHeight, 160) + 'px';
}

function setDraft(text) {
  input.value = text;
  resizeInput();
}

let replacedDraft = '';

/** Put a suggestion in the composer to edit or send. A draft it replaces can be brought back. */
export function suggestDraft(text) {
  replacedDraft = input.value.trim() === text ? '' : input.value.trim();
  setDraft(text);
  $('draft-notice').hidden = !replacedDraft;
  input.focus();
  input.setSelectionRange(text.length, text.length);
}

function showBusy(busy) {
  sendButton.type = busy ? 'button' : 'submit';
  sendButton.setAttribute('aria-label', busy ? 'Stop' : 'Send');
  sendButton.replaceChildren(icon(busy ? 'stop' : 'send'));
  document.querySelectorAll('#checkout, #clear-limit, .turn-action').forEach(node => { node.disabled = busy; });
}

export function resetChat() {
  turn?.controller.abort();
  turn = null;
  setDraft('');
  $('draft-notice').hidden = true;
  resetThread();
  resetTrace();
  showBusy(false);
}

/** Put the keyboard back in the chat. On touch the heading takes it, so the on-screen keyboard stays closed. */
export function focusChat() {
  const isTouch = matchMedia('(pointer: coarse)').matches;
  (isTouch ? $('chat-heading') : input).focus({preventScroll: true});
}

/** Take focus back if the control that had it was just removed or disabled. */
function keepFocusInChat() {
  const active = document.activeElement;
  if (!active || active === document.body || active.disabled) focusChat();
}

// ---------- turn ----------

export async function send(raw) {
  const text = (raw || '').trim();
  if (!text || turn) return;
  const thisTurn = {controller: new AbortController(), startedAt: Date.now()};
  turn = thisTurn;
  const preview = shownPrompt();
  clearToasts();
  clearActions();
  document.querySelectorAll('.error-row .turn-action').forEach(node => node.remove());
  $('draft-notice').hidden = true;
  setDraft('');
  showBusy(true);
  keepFocusInChat();
  const question = bubble('user', text);
  const reply = bubble('assistant');
  showTyping(reply);
  showTrace([], 'Working on your message…');
  announce('Genie is replying.');
  const isApproval = isApprovalText(text);
  let streamed = '';
  let cartTouched = false;
  let finished = false;

  function handle(event) {
    if (event.type === 'waiting') {
      reply.textContent = 'Genie is busy. Trying again in ' + event.seconds + ' seconds.';
      announce(reply.textContent);
    }
    if (event.type === 'delta') {
      streamed += event.text;
      reply.textContent = streamed;
      scrollToEnd();
    }
    if (event.type === 'tool') {
      addStep(event);
      if (CART_TOOLS.includes(event.tool) && event.result?.items) {
        cartTouched = true;
        showCart(event.result);
      }
    }
    if (event.type === 'error') throw new Error(event.message);
    if (event.type === 'done') {
      finished = true;
      finishTurn(reply, event);
    }
  }

  function removeTurn() {
    question.closest('.row').remove();
    reply.closest('.row').remove();
  }

  try {
    await streamEvents('/api/chat/stream', {method: 'POST', body: {message: text, preview}, signal: thisTurn.controller.signal}, handle);
    if (!finished) throw new Error('The connection dropped before Genie finished.');
    endTurn();
  } catch (error) {
    if (turn !== thisTurn) return; // logged out meanwhile
    endTurn();
    if (streamed) reply.textContent = streamed;
    else reply.closest('.row').remove();
    showTraceInterrupted();
    refreshCart();
    if (isAbort(error) && !isApproval) {
      note('stop', 'Stopped.');
    } else if (isApproval) {
      // The order may have gone through before the reply was lost. Never resend an approval.
      const lead = isAbort(error) ? 'Stopped.' : error.message;
      errorRow(lead + ' The order may still have been placed. Check Your orders before you try again.', 'Your orders', openOrders);
    } else {
      const warning = cartTouched ? ' Genie had already changed your cart, so check it before you retry.' : '';
      const row = errorRow(error.message + warning, 'Retry', () => {
        row.remove();
        removeTurn();
        send(text);
      });
    }
  }
}

function endTurn() {
  turn = null;
  showBusy(false);
  scrollToEnd();
}

function showTraceInterrupted() {
  const empty = $('trace').querySelector('.empty-note');
  if (empty) empty.textContent = 'The reply was interrupted before any tool ran.';
}

function finishTurn(reply, {answer, trace = [], cart, preview}) {
  renderAnswer(reply, answer);
  announce('Genie: ' + answer.replaceAll('**', ''));
  speak(answer);
  showTrace(trace);
  showCart(cart);
  if (!trace.some(step => step.tool === 'add_to_cart' || step.tool === 'place_order')) {
    const dishes = recommendedDishes(answer, trace);
    if (dishes.length) reply.append(recommendations(dishes));
  }
  const orderId = trace.find(step => step.tool === 'place_order')?.result?.order_id;
  if (orderId) {
    trackOrder(orderId);
    return;
  }
  if (!preview) return;
  // The cart may have changed while Genie was replying. Then the preview is already out of date.
  const previewTotal = answer.match(/Order preview:[\s\S]*\nTotal: ₹([\d,]+\.\d\d)/)?.[1];
  if (previewTotal && Math.round(Number(previewTotal.replaceAll(',', '')) * 100) !== cart.total_paise) return;
  offerConfirm(cart, preview);
}

/** The button only sends the word yes and which prompt it answers; the server still checks its own confirmation. */
function offerConfirm(cart, reference) {
  const yes = button(undefined, 'btn btn-primary', () => send('yes'));
  yes.append(icon('check'), 'Yes, place order', el('b', rupees(cart.total_paise)));
  const later = button('Not yet', 'btn btn-outline', () => {
    clearActions();
    note('bag', 'Nothing was ordered. Your cart is saved.');
    focusChat();
  });
  offerActions(reference, yes, later);
}

// ---------- dishes named in a reply ----------

/** Match each line of the reply to the dishes the search returned, skipping anything ambiguous. */
function recommendedDishes(answer, trace) {
  const candidates = new Map();
  for (const step of trace) {
    if (step.tool !== 'search_restaurants' || !Array.isArray(step.result?.result)) continue;
    for (const restaurant of step.result.result) {
      for (const dish of restaurant.top_dishes || []) candidates.set(dish.id, {dish, restaurant});
    }
  }
  const isLetter = character => /[a-z]/.test(character || '');
  const selected = new Map();
  for (const line of answer.toLowerCase().replace(/[*_]/g, '').split(/\n|;/)) {
    const mentions = [];
    for (const entry of candidates.values()) {
      const name = entry.dish.name.toLowerCase();
      const start = line.indexOf(name);
      const end = start + name.length;
      if (start < 0 || isLetter(line[start - 1]) || isLetter(line[end])) continue;
      mentions.push({entry, start, end});
    }
    mentions.sort((a, b) => a.start - b.start || b.end - a.end);
    let covered = -1;
    for (const match of mentions) {
      if (match.start < covered) continue;
      covered = match.end;
      const same = mentions.filter(other => other.start === match.start && other.end === match.end);
      const named = same.filter(other => line.includes(other.entry.restaurant.name.toLowerCase()));
      const choices = named.length ? named : same;
      if (choices.length === 1) selected.set(choices[0].entry.dish.id, choices[0].entry);
    }
  }
  return [...selected.values()];
}

function recommendations(entries) {
  const list = el('div', undefined, 'recommendations');
  for (const {dish, restaurant} of entries) {
    const card = el('article', undefined, 'dish-row');
    const text = el('div');
    text.append(el('p', dish.name, 'dish-name'), el('p', restaurant.name + ', rated ' + restaurant.rating),
      el('p', rupees(dish.price_paise) + ', about ' + dish.eta_minutes + ' min'));
    const choose = button('Choose dish', 'btn btn-soft',
      () => suggestDraft('Add one ' + dish.name + ' from ' + restaurant.name + ' to my cart'));
    choose.setAttribute('aria-label', 'Choose dish: ' + dish.name + ' from ' + restaurant.name);
    card.append(dishImage(dish.name), text, choose);
    list.append(card);
  }
  return list;
}

// ---------- wiring ----------

export function setUpChat() {
  $('send').addEventListener('submit', event => {
    event.preventDefault();
    send(input.value);
  });
  sendButton.addEventListener('click', event => {
    if (!turn) return;
    event.preventDefault();
    // The second click of a double-click on Send must not stop the reply it just started.
    if (Date.now() - turn.startedAt > 400) turn.controller.abort();
  });
  input.addEventListener('input', () => {
    $('draft-notice').hidden = true;
    resizeInput();
  });
  input.addEventListener('keydown', event => {
    if (event.key !== 'Enter' || event.isComposing || event.shiftKey) return;
    event.preventDefault();
    send(input.value);
  });
  $('undo-suggestion').addEventListener('click', () => {
    setDraft(replacedDraft);
    $('draft-notice').hidden = true;
    input.focus();
  });
  $('checkout').addEventListener('click', () => {
    closeCartSheet();
    send('Show me the order preview for my cart.');
  });
  $('clear-limit').addEventListener('click', () => {
    closeCartSheet();
    send('reset order limits');
  });
}
