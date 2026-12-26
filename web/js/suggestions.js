// Quick starts from the server (time of day, weather, usual order), plus tracking when it applies.
import {$, button, el, icon} from './dom.js';
import {api} from './api.js';
import {suggestDraft} from './chat.js';
import {newestActiveOrder, onActiveOrdersChange, trackOrder} from './orders.js';

const FALLBACK = [
  {icon: 'flame', label: 'Spicy under ₹300', prompt: 'order something spicy under 300 that arrives in 30 minutes'},
  {icon: 'leaf', label: 'Light lunch', prompt: 'a light lunch under 250'},
];
// The welcome block leaves the page after the first message, so keep hold of its parts.
const cards = $('welcome-cards');
const chips = $('suggestions');
const greeting = $('hello');
let prompts = FALLBACK;

const FILLER = new Set(['a', 'an', 'my', 'order', 'something', 'that', 'like', 'your']);

/** The prompt, unless the label already says the same thing. */
function extraDetail(label, prompt) {
  const words = text => text.toLowerCase().replace(/[₹,:]/g, '').split(/\s+/);
  const inLabel = new Set(words(label));
  return words(prompt).some(word => !inLabel.has(word) && !FILLER.has(word)) ? prompt : '';
}

function render() {
  const orderId = newestActiveOrder();
  const entries = prompts.map(({icon: iconName, label, prompt}) => {
    const text = prompt.replace(/under (\d)/, 'under ₹$1');
    const sentence = text.charAt(0).toUpperCase() + text.slice(1);
    return {iconName, label, detail: extraDetail(label, sentence), run: () => suggestDraft(sentence)};
  });
  if (orderId) {
    entries.unshift({iconName: 'bike', label: 'Track my order', detail: 'See where it is right now', run: () => trackOrder(orderId)});
  }
  cards.replaceChildren(...entries.map(entry => {
    const card = button(undefined, undefined, entry.run);
    const text = el('span');
    text.append(el('b', entry.label));
    if (entry.detail) text.append(el('small', entry.detail));
    card.append(icon(entry.iconName), text);
    return card;
  }));
  chips.replaceChildren(...entries.map(entry => {
    const chip = button(undefined, undefined, entry.run);
    chip.append(icon(entry.iconName), entry.label);
    return chip;
  }));
}

export async function loadSuggestions() {
  prompts = FALLBACK;
  render();
  try {
    const data = await api('/api/suggestions');
    // The server always offers tracking; here it only shows while an order is on its way.
    prompts = data.prompts.filter(prompt => prompt.icon !== 'bike');
    const part = data.context.match(/morning|afternoon|evening|night/)?.[0];
    if (part) greeting.textContent = 'What sounds good ' + (part === 'night' ? 'tonight' : 'this ' + part) + '?';
    render();
  } catch {
    // The fallback suggestions stay.
  }
}

export function setUpSuggestions() {
  onActiveOrdersChange(render);
}
