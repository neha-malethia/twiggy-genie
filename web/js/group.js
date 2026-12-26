// Group orders. The host shares a link; friends add dishes on the guest page without an account.
import {$, button, el, inlineError, plural, rupees} from './dom.js';
import {api, isAbort, storage} from './api.js';
import {applyCartChange, currentCart, isSameCart, showCart, totalRow} from './cart.js';
import {isBusy} from './chat.js';
import {dishImage} from './dishes.js';
import {clearActions, note} from './thread.js';

// ---------- host ----------

const INVITE_KEY = 'twiggy.invite';
const POLL_MS = 5000;
let poll = 0;

export function stopInvite() {
  clearInterval(poll);
  storage.remove(INVITE_KEY);
  $('invite-box').hidden = true;
  $('invite-link').value = '';
}

function showInvite(code) {
  storage.set(INVITE_KEY, code);
  $('invite-link').value = location.origin + '/?group=' + encodeURIComponent(code);
  $('invite-box').hidden = false;
  clearInterval(poll);
  poll = setInterval(checkForFriends, POLL_MS);
}

/** After a reload, keep showing the link and watching for friends. */
export function resumeInvite() {
  const code = storage.get(INVITE_KEY);
  if (code && currentCart()?.items.length) showInvite(code);
}

function friendsAdded(before, after) {
  const oldQuantity = new Map(before.items.map(item => [item.id, item.quantity]));
  return after.items
    .filter(item => item.added_by && item.quantity > (oldQuantity.get(item.id) || 0))
    .map(item => item.added_by.join(' and ') + ' added ' + item.name + '.')
    .join(' ');
}

async function checkForFriends() {
  if (document.hidden || isBusy()) return;
  const before = currentCart();
  let after;
  try {
    after = await api('/api/cart');
  } catch {
    return; // offline for a moment: the next check tries again; an ended session stops the polling
  }
  // The host changed something while this was on its way: that newer cart wins.
  if (!before || currentCart() !== before || isBusy()) return;
  if (isSameCart(before, after)) return;
  const news = friendsAdded(before, after);
  if (!news) {
    applyCartChange(after);
    return;
  }
  showCart(after);
  const wasConfirming = clearActions();
  note('users', news + (wasConfirming ? ' Review the order again before you confirm.' : ''));
}

export function setUpHost() {
  document.addEventListener('cart-shown', event => {
    if (!event.detail.items.length) stopInvite();
  });
  $('invite').addEventListener('click', async () => {
    inlineError('cart-error');
    $('invite').disabled = true;
    try {
      const {code} = await api('/api/group', {method: 'POST'});
      showInvite(code);
      $('invite-link').focus();
      $('invite-link').select();
    } catch (error) {
      if (!isAbort(error)) inlineError('cart-error', error.message);
    } finally {
      $('invite').disabled = false;
    }
  });
  $('copy-link').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('invite-link').value);
      $('copy-status').textContent = 'Link copied.';
    } catch {
      $('invite-link').focus();
      $('invite-link').select();
      $('copy-status').textContent = 'The link is selected. Copy it with your keyboard or the menu.';
    }
  });
}

// ---------- guest ----------

const NAME_KEY = 'twiggy.guest-name';

function guestDetails(dish) {
  const parts = [];
  if (dish.spice_level) parts.push(dish.spice_level.charAt(0).toUpperCase() + dish.spice_level.slice(1));
  parts.push('ready in ' + dish.prep_minutes + ' min');
  if (dish.allergens.length) parts.push('contains ' + dish.allergens.map(name => name.replaceAll('_', ' ')).join(', '));
  const text = parts.join(', ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Some menus list the same dish twice. Drop exact copies; the details tell the others apart. */
function withoutCopies(menu) {
  const seen = new Set();
  return menu.filter(dish => {
    const key = JSON.stringify([dish.name, dish.price_paise, guestDetails(dish)]);
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function showGuestCart(cart) {
  const count = cart.items.reduce((sum, item) => sum + item.quantity, 0);
  const list = el('ul', undefined, 'line-items');
  list.append(...cart.items.map(item => {
    const row = el('li', undefined, 'plain');
    const name = el('div', undefined, 'item-name');
    name.append(el('span', item.quantity + ' × ' + item.name));
    if (item.added_by) name.append(el('small', 'Added by ' + item.added_by.join(', ')));
    row.append(name, el('span', rupees(item.price_paise * item.quantity), 'price'));
    return row;
  }));
  $('guest-cart').replaceChildren(list, totalRow(cart));
  $('guest-summary').textContent = plural(count, 'item') + ', ' + rupees(cart.total_paise);
}

function showLinkProblem(message, {title = "This group link doesn't work", canRetry = false} = {}) {
  $('guest-content').hidden = true;
  $('guest-problem').hidden = false;
  $('guest-title').textContent = title;
  $('guest-intro').textContent = message;
  $('guest-retry').hidden = !canRetry;
}

function guestDish(dish, code) {
  const row = el('li');
  const text = el('div');
  text.append(el('h3', dish.name), el('p', guestDetails(dish)), el('p', rupees(dish.price_paise), 'price'));
  const error = el('p', undefined, 'form-error');
  error.setAttribute('role', 'alert');
  const add = button('Add', 'btn btn-soft', async () => {
    const name = $('guest-name').value.trim();
    error.textContent = '';
    inlineError('guest-name-error');
    if (!name) {
      inlineError('guest-name-error', 'Enter your name first, so your friend knows who added what.');
      $('guest-name').focus();
      return;
    }
    storage.set(NAME_KEY, name);
    add.disabled = true;
    try {
      const body = {name, dish_id: dish.id, quantity: 1};
      showGuestCart(await api('/api/group/' + encodeURIComponent(code) + '/items', {method: 'POST', body, signedIn: false}));
      add.textContent = 'Added';
      $('guest-status').textContent = 'Added ' + dish.name + '.';
      setTimeout(() => { add.textContent = 'Add'; }, 1500);
    } catch (failure) {
      if (/invalid or has expired|host must pick/.test(failure.message)) {
        showLinkProblem('The order was placed, or the link expired. Ask your friend for a new link.', {title: 'This group order is closed'});
      } else {
        error.textContent = failure.message;
      }
    } finally {
      add.disabled = false;
    }
  });
  add.setAttribute('aria-label', 'Add ' + dish.name + ', ' + rupees(dish.price_paise));
  row.append(dishImage(dish.name), text, add, error);
  return row;
}

export async function loadGuestPage(code) {
  $('guest-title').textContent = 'Opening the group order…';
  $('guest-intro').textContent = '';
  $('guest-retry').hidden = true;
  try {
    const data = await api('/api/group/' + encodeURIComponent(code), {signedIn: false});
    $('guest-title').textContent = 'Add to the order from ' + data.restaurant.name;
    $('guest-intro').textContent = "These dishes fit your friend's diet and allergies. Your friend reviews and places the order.";
    $('guest-menu').replaceChildren(...withoutCopies(data.menu).map(dish => guestDish(dish, code)));
    showGuestCart(data.cart);
    $('guest-problem').hidden = true;
    $('guest-content').hidden = false;
  } catch (error) {
    if (error.status === 400) showLinkProblem('It is not valid or has expired. Ask your friend for a new one.');
    else showLinkProblem(error.message, {title: 'The group order did not load', canRetry: true});
  }
}

export function setUpGuest(code) {
  $('guest-name').value = storage.get(NAME_KEY) || '';
  $('guest-retry').addEventListener('click', () => loadGuestPage(code));
  $('guest-view-cart').addEventListener('click', () => {
    $('guest-cart-heading').scrollIntoView({block: 'start'});
    $('guest-cart-heading').focus({preventScroll: true});
  });
}
