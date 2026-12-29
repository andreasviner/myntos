/**
 * Shared portal layout chrome wiring (theme button, other-tab reload banner,
 * and mobile navigation drawer keyboard/outside-click handling).
 */

export interface PortalLayoutChromeDeps {
  installClientErrorReporting: () => void;
  initI18n: () => void;
  initTheme: () => void;
  toggleTheme: () => void;
}

export function initPortalLayoutChrome(deps: PortalLayoutChromeDeps): void {
  deps.installClientErrorReporting();
  deps.initI18n();
  deps.initTheme();

  const themeBtn = document.getElementById('btn-theme');
  if (themeBtn) themeBtn.addEventListener('click', () => deps.toggleTheme());

  const reloadBtn = document.getElementById('btn-other-tab-reload');
  if (reloadBtn) reloadBtn.addEventListener('click', () => window.location.reload());

  const navToggle = document.getElementById('btn-nav-toggle');
  const navDrawer = document.getElementById('portal-nav-drawer');
  if (navToggle && navDrawer) {
    const setDrawer = (open: boolean) => {
      navToggle.setAttribute('aria-expanded', String(open));
      navDrawer.dataset.open = open ? 'true' : 'false';
    };
    navToggle.addEventListener('click', () => {
      setDrawer(navDrawer.dataset.open !== 'true');
    });
    document.addEventListener('keydown', (ev) => {
      if (ev.key === 'Escape' && navDrawer.dataset.open === 'true') {
        setDrawer(false);
        navToggle.focus();
      }
    });
    document.addEventListener('click', (ev) => {
      if (
        navDrawer.dataset.open === 'true' &&
        ev.target instanceof Node &&
        !navDrawer.contains(ev.target) &&
        !navToggle.contains(ev.target)
      ) {
        setDrawer(false);
      }
    });
  }
}
