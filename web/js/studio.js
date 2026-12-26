// Meal studio: compare dishes, plan a two-dish meal, save on the cart and split the bill.
import {$, button, el, inlineError, onSubmit, plural, rupees} from './dom.js';
import {api, isAbort} from './api.js';
import {applyCartChange} from './cart.js';
import {dishImage} from './dishes.js';

const dialog = $('meal-studio');
const form = $('studio-form');
const results = $('studio-results');
let latestLoad = 0;

function dishText(dish) {
  const text = el('div', undefined, 'dish-text');
  if (dish.labels) text.append(el('p', dish.labels.join(', '), 'dish-label'));
  text.append(el('h4', dish.name), el('p', dish.restaurant + ', ' + dish.cuisine),
    el('p', rupees(dish.price_paise) + ', about ' + dish.eta + ' min, rated ' + dish.rating));
  if (dish.orders) text.append(el('p', 'You ordered this ' + (dish.orders === 1 ? 'once' : dish.orders + ' times') + ' before.'));
  return text;
}

function addButton(label, dishNames, path, body) {
  const add = button(label, 'btn btn-soft', () => change(path, body, 'Added ' + dishNames + ' to your cart.'));
  add.setAttribute('aria-label', label + ': ' + dishNames);
  return add;
}

/** Apply a cart change, then reload: budget, options and savings all depend on the cart. */
async function change(path, body, message) {
  results.querySelectorAll('button').forEach(node => { node.disabled = true; });
  inlineError('studio-error');
  try {
    applyCartChange(await api(path, {method: 'POST', body}));
    await load(message);
  } catch (error) {
    if (isAbort(error)) return;
    await load();
    inlineError('studio-error', error.message);
  }
}

function budgetSection({cart, limit}) {
  const left = limit - cart.total_paise;
  const section = el('section', undefined, 'studio-budget');
  const meter = el('progress', undefined, left < 0 ? 'over' : '');
  meter.max = Math.max(limit, 1);
  meter.value = cart.total_paise;
  meter.setAttribute('aria-label', 'Budget used');
  section.append(el('strong', rupees(Math.abs(left)) + (left < 0 ? ' over budget' : ' left to spend')),
    el('span', rupees(cart.total_paise) + ' in the cart, ' + rupees(limit) + ' budget'), meter);
  return section;
}

function nothingFits({cart, limit}) {
  if (cart.order_limit_paise === limit) return 'Nothing more fits the ' + rupees(limit) + ' order limit from chat. You can clear it in the cart.';
  return 'Nothing more fits this budget and cuisine. Raise the budget or clear the cuisine.';
}

function compareSection(data) {
  const {cards} = data;
  const section = el('section');
  section.append(el('h3', 'Compare dishes'));
  if (!cards.length) {
    section.append(el('p', nothingFits(data)));
    return section;
  }
  const grid = el('div', undefined, 'comparison-grid');
  for (const dish of cards) {
    const card = el('article', undefined, 'dish-card');
    card.append(dishImage(dish.name), dishText(dish),
      addButton('Add to cart', dish.name, '/api/cart/items', {dish_id: dish.id, quantity: 1}));
    grid.append(card);
  }
  section.append(grid);
  return section;
}

function mealSection({plan}, choices) {
  const [first, second] = plan.items;
  const names = first.name + ' and ' + second.name;
  const section = el('section');
  const card = el('article', undefined, 'dish-row');
  const photos = el('div', undefined, 'photo-pair');
  photos.append(dishImage(first.name), dishImage(second.name));
  const text = el('div');
  text.append(el('h4', names), el('p', first.restaurant),
    el('p', rupees(first.price_paise) + ' + ' + rupees(second.price_paise) + (plan.people > 1 ? ' per person' : '')),
    el('p', rupees(plan.total) + ' for ' + (plan.people === 1 ? '1 person' : plan.people + ' people'), 'price'));
  card.append(photos, text, addButton('Add both', names, '/api/meal-studio/cart', {
    ids: [first.id, second.id], people: plan.people, cuisine: choices.cuisine || null, budget: Number(choices.budget) || null,
  }));
  section.append(el('h3', 'Two-dish meal'), card);
  return section;
}

function savingsSection(swaps) {
  const section = el('section');
  section.append(el('h3', 'Save on your cart'));
  for (const swap of swaps) {
    const row = el('div', undefined, 'swap');
    const text = 'Swap ' + swap.quantity + ' × ' + swap.old + ' for ' + swap.new + ' and save ' + rupees(swap.saving) + '.';
    const apply = button('Swap', 'btn btn-soft', () => change('/api/meal-studio/swap',
      {old_id: swap.old_id, new_id: swap.new_id, quantity: swap.quantity}, 'Swapped ' + swap.old + ' for ' + swap.new + '.'));
    apply.setAttribute('aria-label', 'Swap ' + swap.old + ' for ' + swap.new);
    row.append(el('p', text), apply);
    section.append(row);
  }
  return section;
}

function splitSection(total, people) {
  const share = Math.floor(total / people);
  const extra = total % people; // paise that do not divide evenly
  const text = extra ? plural(people - extra, 'share') + ' of ' + rupees(share) + ' and ' + extra + ' of ' + rupees(share + 1)
    : rupees(share) + ' each for ' + people + ' people';
  const section = el('section');
  section.append(el('h3', 'Split the bill'), el('p', text + '.'));
  return section;
}

function favouritesSection(history) {
  const section = el('section');
  const list = el('ul');
  list.append(...history.map(item => el('li', item.name + ' from ' + item.restaurant_name + ', ordered '
    + (item.times_ordered === 1 ? 'once' : item.times_ordered + ' times'))));
  section.append(el('h3', 'You order most'), list);
  return section;
}

async function load(message = '') {
  const thisLoad = ++latestLoad;
  const choices = Object.fromEntries([...new FormData(form)].filter(([, value]) => value));
  const scroll = dialog.scrollTop;
  if (!message) inlineError('studio-error');
  results.setAttribute('aria-busy', 'true');
  if (!results.children.length) results.replaceChildren(el('p', 'Checking menus…', 'empty-note'));
  try {
    const data = await api('/api/meal-studio?' + new URLSearchParams(choices));
    if (thisLoad !== latestLoad) return;
    const people = Number(choices.people);
    // A dish a friend added is theirs to change, so it gets no swap.
    const isShared = id => data.cart.items.find(item => item.id === id)?.added_by;
    const swaps = data.swaps.filter(swap => !isShared(swap.old_id));
    results.replaceChildren(budgetSection(data), compareSection(data));
    if (data.plan) results.append(mealSection(data, choices));
    if (swaps.length) results.append(savingsSection(swaps));
    if (people > 1 && data.cart.items.length) results.append(splitSection(data.cart.total_paise, people));
    if (data.history.length) results.append(favouritesSection(data.history));
    $('studio-status').textContent = message;
    if (message) $('studio-status').focus({preventScroll: true});
    dialog.scrollTop = message ? 0 : scroll;
  } catch (error) {
    if (thisLoad !== latestLoad || isAbort(error)) return;
    results.replaceChildren();
    $('studio-status').textContent = '';
    inlineError('studio-error', error.message);
  } finally {
    if (thisLoad === latestLoad) results.removeAttribute('aria-busy');
  }
}

export function setUpStudio() {
  $('chat-studio').addEventListener('click', () => {
    form.reset();
    results.replaceChildren();
    $('studio-status').textContent = '';
    dialog.showModal();
    load();
  });
  onSubmit(form, () => load());
}
