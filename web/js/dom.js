// Small DOM helpers. Text from the server or the model is only ever inserted with textContent,
// so restaurant data or model output cannot inject markup.

export const $ = id => document.getElementById(id);

export function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

export function icon(name) {
  const namespace = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(namespace, 'svg');
  const use = document.createElementNS(namespace, 'use');
  use.setAttribute('href', '#i-' + name);
  svg.setAttribute('aria-hidden', 'true');
  svg.append(use);
  return svg;
}

export function button(label, className, onClick) {
  const node = el('button', label, className);
  node.type = 'button';
  if (onClick) node.addEventListener('click', onClick);
  return node;
}

export function rupees(paise) {
  const fractionDigits = paise % 100 ? 2 : 0;
  return '₹' + (paise / 100).toLocaleString('en-IN', {minimumFractionDigits: fractionDigits, maximumFractionDigits: 2});
}

export function plural(count, word) {
  return count + ' ' + word + (count === 1 ? '' : 's');
}

export function scrollBehavior() {
  return matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';
}

// ---------- messages ----------

/** Show an error next to the form or panel it belongs to. An empty message clears it. */
export function inlineError(id, message = '') {
  $(id).textContent = message;
}

const TOAST_MS = 8000;

/** A short message under the top bar. It leaves after 8 s, but not while hovered or focused. */
export function toast(message) {
  const box = el('div', undefined, 'toast');
  let timer;
  const pause = () => clearTimeout(timer);
  const resume = () => {
    clearTimeout(timer);
    timer = setTimeout(() => box.remove(), TOAST_MS);
  };
  const dismiss = button(undefined, 'btn-icon', () => {
    pause();
    box.remove();
  });
  dismiss.setAttribute('aria-label', 'Dismiss message');
  dismiss.append(icon('x'));
  box.append(el('span', message), dismiss);
  box.addEventListener('mouseenter', pause);
  box.addEventListener('mouseleave', resume);
  box.addEventListener('focusin', pause);
  box.addEventListener('focusout', resume);
  $('toasts').replaceChildren(box);
  resume();
}

export function clearToasts() {
  $('toasts').replaceChildren();
}

// ---------- double clicks ----------

const SHIELD_MS = 400;
const shields = new WeakMap();

/** Ignore pointer clicks on `node` for a moment, so the second click of a double-click cannot hit what just appeared. */
export function shield(node) {
  clearTimeout(shields.get(node));
  node.classList.add('shielded');
  shields.set(node, setTimeout(() => node.classList.remove('shielded'), SHIELD_MS));
}

// ---------- in-place confirmation ----------

/**
 * Swap `container` for a question and its choices, and put it back when one is picked.
 * choices: [{label, className, run}]. Leave out `run` for "keep things as they are".
 * While `run` is working the question stays, inactive.
 */
export function askInPlace(container, question, choices) {
  if (container.hidden) return;
  const opener = document.activeElement;
  const box = el('div', undefined, 'ask');
  box.setAttribute('role', 'group');
  box.setAttribute('aria-label', question);
  const row = el('div', undefined, 'button-row');
  async function pick(choice) {
    if (box.getAttribute('aria-busy') === 'true') return;
    box.setAttribute('aria-busy', 'true');
    // What replaces the question may be a different row with its own buttons under the pointer.
    shield(container.closest('ul, .tracker') || container.parentElement);
    await choice.run?.();
    if (!box.isConnected) return; // the action redrew or removed this part of the page
    const hadFocus = box.contains(document.activeElement);
    box.remove();
    container.hidden = false;
    if (hadFocus) opener?.focus();
  }
  for (const choice of choices) row.append(button(choice.label, choice.className, () => pick(choice)));
  box.append(el('p', question), row);
  container.hidden = true;
  container.after(box);
  shield(box);
  row.lastChild.focus();
}

// ---------- dialogs ----------

/** Close on the backdrop or any .close button. Delegated, because the cart panel moves in and out of its dialog. */
export function setUpDialogs() {
  for (const dialog of document.querySelectorAll('dialog')) {
    dialog.addEventListener('click', event => {
      const box = dialog.getBoundingClientRect();
      const isOutside = event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom;
      // A click on the dialog's own padding, or through a shielded list, also has the dialog as its target.
      const isBackdrop = event.target === dialog && isOutside;
      if (isBackdrop || event.target.closest('.close')) dialog.close();
    });
    dialog.addEventListener('close', () => shield(document.body));
  }
}

export function closeDialogs() {
  document.querySelectorAll('dialog[open]').forEach(dialog => dialog.close());
}

/** Run a form's action once at a time, with its submit button disabled meanwhile. */
export function onSubmit(form, action) {
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const submit = form.querySelector('button:not([type=button])');
    if (submit.disabled) return;
    submit.disabled = true;
    try {
      await action(new FormData(form));
    } finally {
      submit.disabled = false;
    }
  });
}
