// The cart panel: a column on desktop, a sheet on small screens.
import {$, button, el, icon, inlineError, plural, rupees} from './dom.js';
import {api, isAbort} from './api.js';
import {dishImage} from './dishes.js';
import {announce, clearActions, note} from './thread.js';

const cartBox = $('cart');
const sheet = $('tray');
const panel = $('cart-panel');
const narrow = matchMedia('(max-width: 1000px)');
let current = null;

export const currentCart = () => current;

export function clearCart() {
  current = null;
  showCart({items: [], total_paise: 0});
}

// ---------- layout ----------

function dockCart() {
  if (sheet.open) sheet.close();
  if (narrow.matches) sheet.append(panel);
  else document.querySelector('#chat .side').prepend(panel);
}

export function closeCartSheet() {
  if (sheet.open) sheet.close();
}

export function setUpCart() {
  dockCart();
  narrow.addEventListener('change', dockCart);
  $('jump-cart').addEventListener('click', () => sheet.showModal());
}

// ---------- rendering ----------

function lineItem(item) {
  const row = el('li');
  const name = el('div', undefined, 'item-name');
  name.append(el('span', item.name), el('small', rupees(item.price_paise) + ' each'));
  if (item.added_by) name.append(el('small', 'Added by ' + item.added_by.join(', ')));
  const isLast = item.quantity === 1;
  const minus = button(undefined, undefined, () => changeQuantity(item.id, item.quantity - 1));
  minus.setAttribute('aria-label', (isLast ? 'Remove ' : 'One less ') + item.name);
  minus.dataset.key = item.id + ' minus';
  minus.append(icon(isLast ? 'trash' : 'minus'));
  const plus = button(undefined, undefined, () => changeQuantity(item.id, item.quantity + 1));
  plus.setAttribute('aria-label', 'One more ' + item.name);
  plus.dataset.key = item.id + ' plus';
  plus.append(icon('plus'));
  const stepper = el('div', undefined, 'stepper');
  stepper.append(minus, el('span', item.quantity), plus);
  row.append(dishImage(item.name), name, stepper, el('span', rupees(item.price_paise * item.quantity), 'price'));
  return row;
}

export function totalRow(cart) {
  const row = el('div', undefined, 'total-row');
  row.append(el('span', 'Total'), el('span', rupees(cart.total_paise)));
  return row;
}

function budgetMeter(cart) {
  const isOver = cart.total_paise > cart.budget_paise;
  const box = el('div', undefined, 'budget');
  const label = el('div', undefined, 'split-row');
  label.append(el('span', 'Saved budget'), el('span', rupees(cart.total_paise) + ' of ' + rupees(cart.budget_paise)));
  const bar = el('div', undefined, isOver ? 'bar over' : 'bar');
  const fill = el('span');
  const share = cart.budget_paise ? cart.total_paise / cart.budget_paise : 1;
  fill.style.width = Math.min(100, share * 100) + '%';
  bar.append(fill);
  box.append(label, bar);
  if (isOver) box.append(el('p', rupees(cart.total_paise - cart.budget_paise) + ' over your saved budget', 'over-text'));
  return box;
}

/** `box` receives focus back on the same control after its contents are replaced. */
function keepFocus(box, render) {
  const key = box.contains(document.activeElement) ? document.activeElement.dataset.key : undefined;
  const position = [...box.querySelectorAll('button')].indexOf(document.activeElement);
  render();
  if (key === undefined) return;
  const buttons = [...box.querySelectorAll('button')];
  const same = buttons.find(node => node.dataset.key === key);
  (same || buttons[Math.min(position, buttons.length - 1)] || $('cart-heading')).focus();
}

/** What the panel shows of a cart. Chat and REST responses differ in fields that do not matter here. */
const fingerprint = cart => JSON.stringify([
  cart.items.map(item => [item.id, item.quantity, item.price_paise, item.added_by || []]),
  cart.budget_paise ?? null, cart.order_limit_paise ?? null,
]);
export const isSameCart = (a, b) => fingerprint(a) === fingerprint(b);

export function showCart(cart) {
  if (!cart) return;
  // Unchanged carts keep their DOM, so polling never steals focus or restarts a tap.
  if (current && isSameCart(current, cart)) return;
  current = cart;
  const items = cart.items;
  const total = items.length ? rupees(cart.total_paise) : '';
  const count = items.reduce((sum, item) => sum + item.quantity, 0);
  $('nav-total').textContent = total;
  $('review-total').textContent = total;
  $('cart-count').hidden = !items.length;
  $('cart-count').textContent = plural(count, 'item');
  $('checkout').hidden = !items.length;
  $('invite').hidden = !items.length;
  $('order-limit').hidden = cart.order_limit_paise == null;
  if (cart.order_limit_paise != null) $('order-limit-amount').textContent = rupees(cart.order_limit_paise);
  keepFocus(cartBox, () => {
    if (!items.length) {
      cartBox.replaceChildren(el('p', 'Your cart is empty. Ask Genie for a dish, or open the meal studio.', 'empty-note'));
      return;
    }
    const list = el('ul', undefined, 'line-items');
    list.append(...items.map(lineItem));
    cartBox.replaceChildren(list, totalRow(cart), budgetMeter(cart));
  });
  document.dispatchEvent(new CustomEvent('cart-shown', {detail: cart}));
}

export async function refreshCart() {
  try {
    showCart(await api('/api/cart'));
    inlineError('cart-error');
  } catch (error) {
    if (!isAbort(error)) inlineError('cart-error', error.message);
  }
}

// ---------- changes ----------

/** Show a cart the user just changed. Any order preview in the chat no longer matches it. */
export function applyCartChange(cart) {
  showCart(cart);
  if (clearActions()) note('bag', 'Your cart changed. Review the order again before you confirm.');
}

async function changeQuantity(dishId, quantity) {
  if (cartBox.getAttribute('aria-busy') === 'true') return;
  cartBox.setAttribute('aria-busy', 'true');
  inlineError('cart-error');
  try {
    applyCartChange(await api('/api/cart/items', {method: 'PUT', body: {dish_id: dishId, quantity}}));
    announce('Cart total ' + rupees(current.total_paise));
  } catch (error) {
    if (!isAbort(error)) inlineError('cart-error', error.message);
  } finally {
    cartBox.removeAttribute('aria-busy');
  }
}
