// Placed orders: the live tracker in the chat and the "Your orders" dialog.
import {$, askInPlace, button, closeDialogs, el, icon, plural, rupees, scrollBehavior, shield} from './dom.js';
import {api, isAbort, streamEvents} from './api.js';
import {applyCartChange, currentCart} from './cart.js';
import {announce, append, note, scrollToEnd} from './thread.js';

const STEPS = [
  {status: 'PLACED', label: 'Placed', text: 'Order placed. Waiting for the restaurant.'},
  {status: 'ACCEPTED', label: 'Accepted', text: 'The restaurant accepted your order.'},
  {status: 'PREPARING', label: 'Preparing', text: 'Your food is being prepared.'},
  {status: 'OUT_FOR_DELIVERY', label: 'On the way', text: 'Your rider is on the way.'},
  {status: 'DELIVERED', label: 'Delivered', text: 'Delivered. Enjoy your meal.'},
];
const canCancel = status => status === 'PLACED' || status === 'ACCEPTED';
const isActive = status => status !== 'DELIVERED' && status !== 'CANCELLED';
const statusLabel = status => status === 'CANCELLED' ? 'Cancelled' : STEPS.find(step => step.status === status)?.label || status;

// ---------- active orders ----------

const trackers = new Map(); // order id -> {card, update}
const activeOrders = new Set();
let onActiveChange = () => {};

export const newestActiveOrder = () => [...activeOrders].at(-1);

export function onActiveOrdersChange(handler) {
  onActiveChange = handler;
}

function rememberStatus(orderId, status) {
  const wasActive = activeOrders.has(orderId);
  if (isActive(status)) activeOrders.add(orderId);
  else activeOrders.delete(orderId);
  if (wasActive !== activeOrders.has(orderId)) onActiveChange();
}

/** Called on entry: a reload should still offer to track an order that is on its way. */
export async function loadActiveOrders() {
  try {
    const orders = await api('/api/orders');
    // Oldest first, so the newest active order ends up last in the set.
    for (const order of orders.reverse()) rememberStatus(order.id, order.status);
  } catch {
    // Tracking stays available from "Your orders", which reports its own errors.
  }
}

export function resetOrders() {
  trackers.clear();
  activeOrders.clear();
}

// ---------- live tracker ----------

function createTracker(orderId) {
  const card = el('section', undefined, 'tracker');
  card.tabIndex = -1;
  card.setAttribute('aria-label', 'Order ' + orderId.slice(0, 8));
  const heading = el('h2', 'Your order');
  heading.append(el('small', '#' + orderId.slice(0, 8)));
  const list = el('ol', undefined, 'steps');
  for (const step of STEPS) {
    const item = el('li');
    const dot = el('span', undefined, 'dot');
    dot.append(icon('check'));
    item.append(dot, el('span', step.label));
    list.append(item);
  }
  const statusText = el('p', 'Checking the order…', 'status-text');
  const controls = el('div', undefined, 'button-row');
  const error = el('p', undefined, 'form-error');
  error.setAttribute('role', 'alert');
  const cancel = button('Cancel order', 'btn btn-outline', () => confirmCancel(controls, orderId, message => {
    error.textContent = message;
  }));
  controls.append(cancel);
  controls.hidden = true;
  card.append(heading, list, statusText, controls, error);

  let isFirstUpdate = true;
  function update(status) {
    rememberStatus(orderId, status);
    if (canCancel(status)) {
      controls.hidden = Boolean(card.querySelector('.ask')); // the open question stands in for the button
    } else {
      card.querySelector('.ask')?.remove();
      controls.hidden = true;
    }
    if (status === 'CANCELLED') {
      list.remove();
      card.classList.add('cancelled');
      statusText.textContent = 'This order was cancelled.';
      announce(statusText.textContent);
      return;
    }
    const at = STEPS.findIndex(step => step.status === status);
    if (at < 0) return;
    [...list.children].forEach((item, index) => {
      const isDone = index < at || status === 'DELIVERED';
      item.className = isDone ? 'done' : index === at ? 'current' : '';
      if (index === at) item.setAttribute('aria-current', 'step');
      else item.removeAttribute('aria-current');
    });
    statusText.textContent = STEPS[at].text;
    announce(STEPS[at].text);
    if (isFirstUpdate) scrollToEnd(); // the cancel button has just made the card taller
    isFirstUpdate = false;
  }
  return {card, controls, error, update};
}

/** One tracker per order: asking again scrolls to the one that is already there. */
export function trackOrder(orderId) {
  const existing = trackers.get(orderId);
  if (existing) {
    existing.card.scrollIntoView({block: 'center', behavior: scrollBehavior()});
    existing.card.focus({preventScroll: true});
    return;
  }
  const tracker = createTracker(orderId);
  trackers.set(orderId, tracker);
  append(tracker.card);
  followOrder(orderId, tracker);
}

async function followOrder(orderId, tracker) {
  try {
    await streamEvents('/api/orders/' + encodeURIComponent(orderId) + '/events', {}, event => {
      if (event.type === 'order_status') tracker.update(event.status);
      if (event.type === 'error') throw new Error(event.message);
    });
  } catch (error) {
    if (isAbort(error)) return;
    tracker.error.textContent = 'Live updates stopped. ';
    const resume = button('Resume', 'link-button', () => {
      tracker.error.textContent = '';
      followOrder(orderId, tracker);
    });
    tracker.error.append(resume);
  }
}

// ---------- cancel ----------

function confirmCancel(controls, orderId, onError) {
  onError('');
  askInPlace(controls, 'Cancel this order?', [
    {label: 'Yes, cancel it', className: 'btn btn-danger', run: () => cancelOrder(orderId, onError)},
    {label: 'Keep order', className: 'btn btn-outline'},
  ]);
}

async function cancelOrder(orderId, onError) {
  try {
    const order = await api('/api/orders/' + encodeURIComponent(orderId) + '/cancel', {method: 'POST'});
    rememberStatus(orderId, order.status);
    const tracker = trackers.get(orderId);
    tracker?.update(order.status);
    if ($('orders-dialog').open) {
      await loadOrders();
      $('orders-title').focus();
    } else {
      tracker?.card.focus({preventScroll: true});
    }
  } catch (error) {
    if (isAbort(error)) return;
    onError(error.message === 'Order cannot be cancelled'
      ? 'The restaurant has already started on this order, so it can no longer be cancelled.' : error.message);
  }
}

// ---------- orders dialog ----------

const list = $('orders-list');

function orderEntry(order) {
  const entry = el('li');
  const top = el('div', undefined, 'split-row');
  top.append(el('span', statusLabel(order.status), 'status ' + order.status), el('b', rupees(order.total_paise)));
  const placedAt = new Date(order.created * 1000)
    .toLocaleString('en-IN', {day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit'});
  const details = el('p', placedAt + (order.address ? ', to ' + order.address : ''), 'order-meta');
  const error = el('p', undefined, 'form-error');
  error.setAttribute('role', 'alert');
  const showError = message => { error.textContent = message; };
  const actions = el('div', undefined, 'button-row');
  if (isActive(order.status)) {
    actions.append(button('Track', 'btn btn-soft', () => {
      $('orders-dialog').close();
      trackOrder(order.id);
    }));
  }
  if (canCancel(order.status)) {
    actions.append(button('Cancel order', 'btn btn-outline', () => confirmCancel(actions, order.id, showError)));
  }
  actions.append(button('Order again', 'btn btn-outline', () => askOrderAgain(order, actions, showError)));
  entry.append(top, el('p', order.items.map(item => item.quantity + ' × ' + item.name).join(', ')), details, actions, error);
  return entry;
}

async function loadOrders() {
  list.replaceChildren(el('li', 'Loading your orders…', 'empty-note'));
  try {
    const orders = await api('/api/orders');
    if (orders.length) list.replaceChildren(...orders.map(orderEntry));
    else list.replaceChildren(el('li', 'No orders yet. Orders you place with Genie show up here.', 'empty-note'));
  } catch (error) {
    if (isAbort(error)) return;
    const failure = el('li', undefined, 'error-row');
    failure.setAttribute('role', 'alert');
    failure.append(icon('alert'), el('p', error.message), button('Retry', 'btn btn-outline', loadOrders));
    list.replaceChildren(failure);
  }
}

export function openOrders() {
  if (!$('orders-dialog').open) $('orders-dialog').showModal();
  loadOrders();
}

// ---------- order again ----------

function askOrderAgain(order, actions, showError) {
  showError('');
  const inCart = currentCart()?.items || [];
  if (!inCart.length) {
    orderAgain(order, false, showError);
    return;
  }
  const count = inCart.reduce((sum, item) => sum + item.quantity, 0);
  askInPlace(actions, 'Your cart already has ' + plural(count, 'item') + '.', [
    {label: 'Add to cart', className: 'btn btn-soft', run: () => orderAgain(order, false, showError)},
    {label: 'Replace cart', className: 'btn btn-soft', run: () => orderAgain(order, true, showError)},
    {label: 'Keep current', className: 'btn btn-outline'},
  ]);
}

/** Add dishes one by one: the server re-checks diet, allergies, availability and the order limit. */
async function addDishes(items) {
  const failures = [];
  let cart = null;
  for (const item of items) {
    try {
      cart = await api('/api/cart/items', {method: 'POST', body: {dish_id: item.id, quantity: item.quantity}});
    } catch (error) {
      if (isAbort(error)) throw error;
      failures.push(item.name + ': ' + error.message.replace(/\.$/, ''));
    }
  }
  return {cart, failures};
}

async function orderAgain(order, replace, showError) {
  shield(list);
  const controls = list.querySelectorAll('button');
  controls.forEach(node => { node.disabled = true; });
  const previous = currentCart()?.items || [];
  try {
    if (replace) {
      for (const item of previous) {
        await api('/api/cart/items', {method: 'PUT', body: {dish_id: item.id, quantity: 0}});
      }
    }
    const {cart, failures} = await addDishes(order.items);
    // Nothing from the old order fits any more: put the cart back as it was.
    if (!cart && replace) await addDishes(previous);
    applyCartChange(await api('/api/cart'));
    if (!failures.length) {
      closeDialogs();
      note('repeat', 'Your earlier order is in the cart. Choose Review order when you are ready.');
      return;
    }
    const outcome = cart ? 'The other dishes are in your cart.' : 'Your cart is unchanged.';
    showError('Could not add ' + failures.join('; ') + '. ' + outcome);
  } catch (error) {
    if (isAbort(error)) return;
    showError(error.message);
    api('/api/cart').then(applyCartChange, () => {});
  } finally {
    controls.forEach(node => { node.disabled = false; });
  }
}

export function setUpOrders() {
  $('orders-toggle').addEventListener('click', openOrders);
}
