(() => {
  const root = document.documentElement;
  let dark = false;
  try { dark = localStorage.getItem('archer-theme') === 'dark'; } catch {}
  function applyTheme() {
    root.dataset.theme = dark ? 'dark' : 'light';
    document.querySelector('meta[name="theme-color"]').content = dark ? '#1A1A1A' : '#FAF8F5';
    const button = document.querySelector('.theme-toggle');
    if (!button) return;
    button.title = dark ? 'Activează tema luminoasă' : 'Activează tema întunecată';
    button.setAttribute('aria-label', button.title);
    button.innerHTML = '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" aria-hidden="true">' +
      (dark ? '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>' :
       '<path d="M21 13A9 9 0 1 1 11 3a7 7 0 0 0 10 10Z"/>') + '</svg>';
  }
  applyTheme();
  document.addEventListener('DOMContentLoaded', () => {
    applyTheme();
    document.querySelector('.theme-toggle').onclick = () => {
      dark = !dark;
      applyTheme();
      try { localStorage.setItem('archer-theme', root.dataset.theme); } catch {}
    };
  });
  window.addEventListener('pageshow', () => {
    try { dark = localStorage.getItem('archer-theme') === 'dark'; } catch {}
    applyTheme();
  });
})();
