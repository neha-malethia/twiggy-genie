// "How Genie works": each tool call in plain words, with the exact call and result behind it.
import {$, el, icon, plural, rupees} from './dom.js';

const TOOLS = {
  search_restaurants: {icon: 'search', label: 'Searched restaurants', attempt: 'search restaurants'},
  get_menu: {icon: 'utensils', label: 'Read the menu', attempt: 'read the menu'},
  get_order_history: {icon: 'history', label: 'Looked up your past orders', attempt: 'look up your past orders'},
  view_cart: {icon: 'bag', label: 'Checked your cart', attempt: 'check your cart'},
  add_to_cart: {icon: 'bag', label: 'Added to your cart', attempt: 'add to your cart'},
  set_cart_quantity: {icon: 'bag', label: 'Changed a quantity', attempt: 'change the quantity'},
  preview_order: {icon: 'receipt', label: 'Prepared the order preview', attempt: 'prepare the order preview'},
  place_order: {icon: 'check', label: 'Placed the order', attempt: 'place the order'},
  track_order: {icon: 'bike', label: 'Checked the delivery', attempt: 'check the delivery'},
  cancel_order: {icon: 'x', label: 'Cancelled the order', attempt: 'cancel the order'},
};

const dishCount = count => count === 1 ? '1 dish' : count + ' dishes';

function describeArguments(args = {}) {
  const phrases = {
    query: value => '“' + value + '”',
    cuisine: value => value,
    diet: value => value,
    spice_level: value => value,
    max_price_paise: value => 'under ' + rupees(value),
    max_eta_minutes: value => 'within ' + value + ' min',
    min_rating: value => 'rated ' + value + ' or more',
    quantity: value => 'quantity ' + value,
  };
  return Object.entries(args)
    .filter(([name, value]) => phrases[name] && value !== null && value !== '')
    .map(([name, value]) => phrases[name](value))
    .join(', ');
}

function describeResult(tool, result) {
  if (!result) return '';
  if (result.error) return result.error.replace(/^Error executing tool \w+: /, '');
  if (Array.isArray(result.result)) {
    const count = result.result.length;
    if (tool === 'get_menu') return dishCount(count) + ' you can eat';
    if (tool === 'get_order_history') return plural(count, 'past favourite');
    return plural(count, 'restaurant') + ' found';
  }
  if (result.items) return dishCount(result.items.length) + ', ' + rupees(result.total_paise);
  if (tool === 'track_order' && result.status) return result.status.replaceAll('_', ' ').toLowerCase();
  return '';
}

export function addStep({tool, arguments: args, result}) {
  const info = TOOLS[tool] || {icon: 'sparkles', label: tool.replaceAll('_', ' '), attempt: tool.replaceAll('_', ' ')};
  const failed = Boolean(result?.error);
  const item = el('li', undefined, failed ? 'failed' : '');
  const mark = el('span', undefined, 't-icon');
  mark.append(icon(failed ? 'alert' : info.icon));
  const details = el('details');
  const summary = el('summary');
  const outcome = [describeArguments(args), describeResult(tool, result)].filter(Boolean).join(': ');
  summary.append(el('span', failed ? 'Could not ' + info.attempt : info.label, 't-name'), el('span', outcome, 't-out'));
  const raw = tool + ' ' + JSON.stringify(args || {}, null, 2) + '\n\n' + JSON.stringify(result, null, 2);
  const pre = el('pre', raw);
  pre.tabIndex = 0; // scrolls, so it must be reachable by keyboard
  details.append(summary, pre);
  item.append(mark, details);
  $('trace').querySelector('.empty-note')?.remove();
  $('trace').append(item);
  $('trace-count').textContent = plural($('trace').children.length, 'tool call');
}

export function showTrace(steps, emptyText = 'No tools were needed for that reply.') {
  $('trace').replaceChildren(el('li', emptyText, 'empty-note'));
  $('trace-count').textContent = '';
  steps.forEach(addStep);
}

export function resetTrace() {
  showTrace([], 'Send a message to see each tool Genie calls and what came back.');
}
