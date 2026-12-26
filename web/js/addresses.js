// Saved delivery addresses.
import {$, askInPlace, button, el, icon, inlineError, onSubmit, shield} from './dom.js';
import {api, isAbort} from './api.js';
import {refreshCart} from './cart.js';
import {clearActions, note} from './thread.js';

const list = $('address-list');
let addresses = [];

function show(rows) {
  addresses = rows;
  const current = rows.find(address => address.current) || rows[0];
  $('deliver').hidden = !current;
  if (current) {
    $('deliver-label').textContent = current.label;
    $('deliver-address').textContent = current.address;
  }
  list.replaceChildren(...rows.map(entry));
}

function entry(address) {
  const row = el('li', undefined, address.current ? 'current' : '');
  const text = el('p', undefined, 'addr');
  text.append(el('b', address.label), address.address);
  row.append(icon(address.current ? 'check' : 'pin'), text);
  if (address.current) {
    text.append(el('small', 'Delivering here'));
    return row;
  }
  const actions = el('div', undefined, 'button-row');
  const remove = button(undefined, 'btn-icon', () => askInPlace(actions, 'Delete this address?', [
    {label: 'Delete', className: 'btn btn-danger', run: () => deleteAddress(address)},
    {label: 'Keep', className: 'btn btn-outline'},
  ]));
  remove.setAttribute('aria-label', 'Delete ' + address.label + ' address: ' + address.address);
  remove.append(icon('trash'));
  actions.append(button('Deliver here', 'btn btn-soft', () => deliverTo(address)), remove);
  row.append(actions);
  return row;
}

async function change(path, options) {
  inlineError('address-error');
  try {
    show(await api(path, options));
    return true;
  } catch (error) {
    if (!isAbort(error)) inlineError('address-error', error.message);
    return false;
  }
}

/** The order preview was for the old address, so its confirm button must go. */
function deliveryChanged(label) {
  $('address-dialog').close();
  const wasConfirming = clearActions();
  note('pin', 'Delivering to ' + label + '.' + (wasConfirming ? ' Review the order again before you confirm.' : ''));
  refreshCart();
}

async function deliverTo(address) {
  shield(list);
  if (await change('/api/addresses/' + address.id + '/use', {method: 'POST'})) deliveryChanged(address.label);
}

async function deleteAddress(address) {
  const index = addresses.indexOf(address);
  const deleted = await change('/api/addresses/' + address.id, {method: 'DELETE'});
  const rows = [...list.children];
  const next = rows[deleted ? Math.min(index, rows.length - 1) : index];
  (next?.querySelector('button') || $('address-title')).focus();
}

export async function loadAddresses() {
  try {
    show(await api('/api/addresses'));
  } catch (error) {
    if (!isAbort(error)) inlineError('address-error', error.message);
  }
}

export function setUpAddresses() {
  $('deliver').addEventListener('click', () => {
    inlineError('address-error');
    $('address-dialog').showModal();
    loadAddresses();
  });
  onSubmit($('address-form'), async form => {
    const address = {label: form.get('label'), address: form.get('address')};
    if (!await change('/api/addresses', {method: 'POST', body: address})) return;
    $('address-form').reset();
    deliveryChanged(address.label);
  });
}
