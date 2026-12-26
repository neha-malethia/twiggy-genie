// Entry point: wires the parts together, then opens the right view.
import {$, setUpDialogs} from './js/dom.js';
import {setUpAccount, restoreSession, setView} from './js/account.js';
import {setUpAddresses} from './js/addresses.js';
import {setUpCart} from './js/cart.js';
import {send, setUpChat} from './js/chat.js';
import {loadGuestPage, setUpGuest, setUpHost} from './js/group.js';
import {setUpOrders} from './js/orders.js';
import {setUpStudio} from './js/studio.js';
import {setUpSuggestions} from './js/suggestions.js';
import {setUpVoice} from './js/voice.js';

const query = new URLSearchParams(location.search);
const groupCode = query.get('group');

setUpDialogs();
if (groupCode !== null) {
  setView('guest');
  setUpGuest(groupCode);
  loadGuestPage(groupCode);
} else {
  setUpCart();
  setUpChat();
  setUpSuggestions();
  setUpOrders();
  setUpAddresses();
  setUpHost();
  setUpStudio();
  setUpVoice(send);
  setUpAccount();
  // Reviewers can open the page with every tool call in view.
  $('trace-card').open = query.get('trace') === '1';
  restoreSession();
}
