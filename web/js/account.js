// Home page, sign-up, log-in, session start and end, and the profile form.
import {$, button, clearToasts, closeDialogs, el, icon, inlineError, onSubmit} from './dom.js';
import {api, closeSession, hasSession, isAbort, onSessionExpired, openSession, revokeToken, SESSION_ENDED,
  storage} from './api.js';
import {loadAddresses} from './addresses.js';
import {clearCart, refreshCart} from './cart.js';
import {focusChat, resetChat, send} from './chat.js';
import {dishImage, HOME_MENU} from './dishes.js';
import {resumeInvite, stopInvite} from './group.js';
import {loadActiveOrders, resetOrders} from './orders.js';
import {loadSuggestions} from './suggestions.js';
import {clearActions, note} from './thread.js';
import {stopVoice} from './voice.js';

const DEMO_KEY = 'twiggy.demo';
const DIETS = {veg: 'Vegetarian', jain: 'Jain', eggetarian: 'Eggetarian', nonveg: 'Non-veg'};

// ---------- views ----------

const VIEWS = {home: 'profile', restoring: 'restoring', app: 'chat', guest: 'guest'};

export function setView(name) {
  document.documentElement.dataset.view = name;
  for (const [view, id] of Object.entries(VIEWS)) $(id).hidden = view !== name;
  $('session').hidden = name !== 'app';
  $('signin').hidden = name !== 'home';
}

// ---------- session ----------

async function enterApp() {
  // The profile decides whether the session is usable; everything else can fill in after.
  await loadProfile();
  setView('app');
  scrollTo(0, 0);
  focusChat();
  refreshCart().then(resumeInvite);
  loadAddresses();
  loadActiveOrders();
  loadSuggestions();
}

async function startSession(token, isDemo) {
  openSession(token);
  if (isDemo) storage.set(DEMO_KEY, '1');
  else storage.remove(DEMO_KEY);
  resetPage();
  await enterApp();
}

/** Stop everything tied to the old session: chat turn, trackers, polling, voice, open dialogs. */
function resetPage() {
  stopVoice();
  stopInvite();
  resetChat();
  resetOrders();
  clearCart();
  clearToasts();
  closeDialogs();
}

function endSession() {
  closeSession();
  resetPage();
  setView('home');
  scrollTo(0, 0);
}

let isRestoring = false;

function sessionExpired() {
  const wasDemo = storage.get(DEMO_KEY);
  endSession();
  if (isRestoring) return; // an old tab was reopened: the home page is enough
  openAccount('login');
  $('account-message').textContent = SESSION_ENDED
    + (wasDemo ? ' Demo accounts are used once: close this and choose Try demo for a new one.' : '');
}

export async function restoreSession() {
  if (!hasSession()) {
    setView('home');
    return;
  }
  setView('restoring');
  $('restore-message').textContent = 'Opening your session…';
  $('restore-retry').hidden = true;
  isRestoring = true;
  try {
    await enterApp();
  } catch (error) {
    if (isAbort(error)) return;
    $('restore-message').textContent = error.message;
    $('restore-retry').hidden = false;
  } finally {
    isRestoring = false;
  }
}

// ---------- log in and sign up ----------

const tabs = [$('tab-signup'), $('tab-login')];

function selectTab(active) {
  for (const tab of tabs) {
    const isActive = tab === active;
    tab.tabIndex = isActive ? 0 : -1;
    tab.setAttribute('aria-selected', String(isActive));
    $(tab.getAttribute('aria-controls')).hidden = !isActive;
  }
  inlineError('signup-error');
  inlineError('login-error');
}

function openAccount(formId) {
  $('account-message').textContent = '';
  selectTab($('tab-' + formId));
  if (!$('account-dialog').open) $('account-dialog').showModal();
  $(formId).elements.email.focus();
}

function setUpTabs() {
  for (const tab of tabs) {
    tab.addEventListener('click', () => selectTab(tab));
    tab.addEventListener('keydown', event => {
      const other = tabs.find(item => item !== tab);
      const next = {Home: tabs[0], End: tabs[1], ArrowLeft: other, ArrowRight: other}[event.key];
      if (!next || event.altKey || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      selectTab(next);
      next.focus();
    });
  }
}

const profileFields = form => ({
  address: form.get('address'),
  city: form.get('city'),
  diet: form.get('diet'),
  allergens: form.get('allergens').split(',').map(name => name.trim()).filter(Boolean),
  budget: Number(form.get('budget')),
});

/** Ask for a token and open the app. Failures show in the form that was used. */
async function authenticate(path, body, errorId, isDemo = false) {
  inlineError(errorId);
  try {
    const {token} = await api(path, {method: 'POST', body, signedIn: false});
    await startSession(token, isDemo);
    return true;
  } catch (error) {
    if (isAbort(error)) return false;
    if (hasSession()) closeSession(); // signed in, but the profile did not load
    inlineError(errorId, error.status === 401 ? "That email and password don't match an account." : error.message);
    return false;
  }
}

function setUpAccountForms() {
  setUpTabs();
  $('signin').addEventListener('click', () => openAccount('login'));
  $('account-link').addEventListener('click', () => openAccount('signup'));
  onSubmit($('signup'), async form => {
    const account = {email: form.get('email'), password: form.get('password'), ...profileFields(form)};
    if (await authenticate('/api/signup', account, 'signup-error')) $('signup').reset();
  });
  onSubmit($('login'), async form => {
    const account = {email: form.get('email'), password: form.get('password')};
    if (await authenticate('/api/login', account, 'login-error')) $('login').reset();
  });
}

// ---------- home ----------

function setUpHome() {
  const craving = $('first-craving');
  onSubmit($('demo'), async () => {
    const text = craving.value.trim();
    if (!await authenticate('/api/demo', {}, 'demo-error', true)) return;
    $('demo').reset();
    if (text) send(text); // ordering still needs a yes
  });

  const showGroup = group => {
    for (const filter of $('filters').children) {
      filter.setAttribute('aria-pressed', String(filter.textContent === group.label));
    }
    $('pick-grid').replaceChildren(...group.dishes.map(name => {
      const card = button(undefined, undefined, () => {
        craving.value = 'One ' + name + ' within my budget';
        craving.focus({preventScroll: true});
        craving.scrollIntoView({block: 'center'});
      });
      card.append(dishImage(name), el('span', name));
      return card;
    }));
  };
  $('filters').replaceChildren(...HOME_MENU.map(group => button(group.label, undefined, () => showGroup(group))));
  showGroup(HOME_MENU[0]);
}

// ---------- profile ----------

async function loadProfile() {
  const profile = await api('/api/profile');
  const fields = $('edit-profile').elements;
  for (const name of ['address', 'city', 'diet', 'budget']) fields[name].value = profile[name] ?? '';
  fields.allergens.value = profile.allergens.map(name => name.replaceAll('_', ' ')).join(', ');
  $('studio-form').elements.budget.placeholder = '₹' + profile.budget;
  const tags = [
    ['pin', profile.city],
    ['leaf', DIETS[profile.diet] || profile.diet],
    ...profile.allergens.map(name => ['shield', 'No ' + name.replaceAll('_', ' ')]),
    ['wallet', '₹' + profile.budget.toLocaleString('en-IN')],
  ];
  $('who').replaceChildren(...tags.map(([iconName, text]) => {
    const tag = el('li');
    tag.append(icon(iconName), text);
    return tag;
  }));
}

function setUpProfile() {
  $('profile-toggle').addEventListener('click', () => {
    inlineError('profile-error');
    $('profile-dialog').showModal();
    loadProfile().catch(error => {
      if (!isAbort(error)) inlineError('profile-error', error.message);
    });
  });
  onSubmit($('edit-profile'), async form => {
    inlineError('profile-error');
    try {
      await api('/api/profile', {method: 'PUT', body: profileFields(form)});
      await loadProfile();
    } catch (error) {
      if (!isAbort(error)) inlineError('profile-error', error.message);
      return;
    }
    $('profile-dialog').close();
    // Diet, city, address and budget all feed the preview, so an earlier one no longer counts.
    const wasConfirming = clearActions();
    note('check', 'Profile saved.' + (wasConfirming ? ' Review the order again before you confirm.' : ''));
    refreshCart();
    loadAddresses();
    loadSuggestions();
  });
}

export function setUpAccount() {
  onSessionExpired(sessionExpired);
  setUpAccountForms();
  setUpHome();
  setUpProfile();
  $('restore-retry').addEventListener('click', restoreSession);
  $('logout').addEventListener('click', () => {
    revokeToken();
    endSession();
    $('signin').focus({preventScroll: true});
  });
  document.querySelector('.brand').addEventListener('click', event => {
    if (!hasSession()) return;
    // Already home: going to "/" would reload and drop the conversation.
    event.preventDefault();
    scrollTo(0, 0);
    $('chat-heading').focus({preventScroll: true});
  });
}
