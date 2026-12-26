// Runs before first paint, so a signed-in tab never flashes the signed-out home page.
// app.js takes over once the page has loaded.
(() => {
  let signedIn = false;
  try { signedIn = Boolean(sessionStorage.getItem('twiggy.token')); } catch { /* storage is blocked */ }
  const isGuest = new URLSearchParams(location.search).has('group');
  document.documentElement.dataset.view = isGuest ? 'guest' : signedIn ? 'restoring' : 'home';
})();
