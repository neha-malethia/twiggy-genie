// The message thread: bubbles, notes, order previews, error rows and what screen readers hear.
import {$, button, el, icon, rupees, shield} from './dom.js';

const messages = $('messages');
const welcome = $('welcome');

export function resetThread() {
  messages.replaceChildren(welcome);
  $('suggestions').hidden = true;
  announce('');
}

function startConversation() {
  if (!welcome.isConnected) return;
  welcome.remove();
  $('suggestions').hidden = false;
}

/** The thread itself is not live (it changes with every token); this one line is. */
export function announce(text) {
  $('chat-status').textContent = text;
}

export function append(node) {
  startConversation();
  messages.append(node);
  scrollToEnd();
  return node;
}

export function scrollToEnd() {
  messages.scrollTop = messages.scrollHeight;
}

/** Add a message and return its bubble. */
export function bubble(role, text) {
  const row = el('div', undefined, 'row ' + role);
  const turn = el('div', undefined, 'chat-turn');
  const body = el('div', text, 'bubble');
  if (role === 'assistant') {
    const avatar = el('span', undefined, 'avatar');
    avatar.append(icon('sparkles'));
    row.append(avatar);
  }
  turn.append(el('strong', role === 'user' ? 'You' : 'Genie', 'speaker'), body);
  row.append(turn);
  append(row);
  return body;
}

export function note(iconName, text) {
  const node = el('p', undefined, 'note');
  node.append(icon(iconName), text);
  append(node);
  announce(text);
}

export function showTyping(node) {
  const dots = el('span', undefined, 'typing');
  dots.setAttribute('role', 'img');
  dots.setAttribute('aria-label', 'Genie is thinking');
  dots.append(el('i'), el('i'), el('i'));
  node.replaceChildren(dots);
}

/** Show **bold** and "* " bullets as formatting. */
function appendFormatted(node, text) {
  text.split(/\*\*(.+?)\*\*/g).forEach((part, index) => {
    if (index % 2) node.append(el('strong', part));
    else node.append(part.replace(/^\* /gm, '• '));
  });
}

const PREVIEW_HEADING = 'Order preview:';

/** The server ends a reply with the official preview as plain lines; lay those out as a bill. */
function previewCard(text) {
  const card = el('div', undefined, 'preview');
  card.append(el('strong', PREVIEW_HEADING, 'preview-title'));
  const lines = el('ul');
  const total = el('p', undefined, 'preview-total');
  const notes = [];
  for (const line of text.split('\n').map(part => part.trim()).filter(Boolean)) {
    const item = line.match(/^(\d+) × (.+): (₹[\d.,]+)$/);
    const sum = line.match(/^Total: (₹[\d,]+\.\d\d)\.?$/);
    if (item) {
      const row = el('li');
      row.append(el('span', item[1] + ' × ' + item[2]), el('span', tidyAmount(item[3])));
      lines.append(row);
    } else if (sum) {
      total.append(el('span', 'Total'), el('span', tidyAmount(sum[1])));
    } else {
      notes.push(el('p', tidyAmount(line), 'preview-note'));
    }
  }
  card.append(lines);
  if (total.hasChildNodes()) card.append(total);
  card.append(...notes);
  return card;
}

/** "₹2744.00" from the server reads as "₹2,744", like every other amount on the page. */
const tidyAmount = text => text.replace(/₹(\d+)\.(\d\d)/g, (_, whole, paise) => rupees(Number(whole + paise)));

export function renderAnswer(node, text) {
  const at = text.lastIndexOf(PREVIEW_HEADING);
  const intro = at < 0 ? text : text.slice(0, at).trim();
  node.replaceChildren();
  appendFormatted(node, intro);
  if (at < 0) return;
  const card = previewCard(text.slice(at + PREVIEW_HEADING.length));
  if (intro) card.classList.add('after-text');
  node.append(card);
}

/** An error in the thread, with what to do next on the right. */
export function errorRow(message, actionLabel, action) {
  const row = el('div', undefined, 'error-row');
  row.setAttribute('role', 'alert');
  row.append(icon('alert'), el('p', message));
  if (actionLabel) row.append(button(actionLabel, 'btn btn-outline turn-action', action));
  return append(row);
}

/** Buttons that answer an approval prompt. `reference` is the server's name for that prompt. */
export function offerActions(reference, ...buttons) {
  const box = el('div', undefined, 'actions button-row');
  box.dataset.reference = reference;
  shield(box);
  box.append(...buttons);
  append(box);
}

/** The approval prompt the user can see right now, so that a yes can only answer that one. */
export function shownPrompt() {
  return messages.querySelector('.actions')?.dataset.reference ?? 'none';
}

/** Confirm buttons go stale when the cart, profile or address changes. True if any were shown. */
export function clearActions() {
  const stale = messages.querySelectorAll('.actions');
  stale.forEach(node => node.remove());
  return stale.length > 0;
}
