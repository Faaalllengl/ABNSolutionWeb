const currentPage = () => {
  const page = window.location.pathname.split('/').pop();
  return page || 'index.html';
};

const applyNavigation = () => {
  const page = currentPage();
  document.querySelectorAll('[data-route]').forEach((control) => {
    const target = control.dataset.route;
    const [targetPage, targetHash] = target.split('#');
    if ((targetPage === page || (page === 'index.html' && targetPage === '/')) && (!targetHash || window.location.hash === `#${targetHash}`)) {
      control.classList.add('active');
      control.setAttribute('aria-current', 'page');
    }
    control.addEventListener('click', () => {
      if (control.disabled || control.getAttribute('aria-disabled') === 'true') return;
      window.location.href = target;
    });
  });

  const sidebar = document.querySelector('#sidebar');
  const collapse = document.querySelector('#collapseSidebar');
  if (!sidebar || !collapse) return;
  if (window.localStorage.getItem('abn-sidebar-collapsed') === 'true') sidebar.classList.add('collapsed');
  const syncCollapseLabel = () => {
    const collapsed = sidebar.classList.contains('collapsed');
    collapse.title = collapsed ? 'Развернуть меню' : 'Свернуть меню';
    collapse.setAttribute('aria-label', collapse.title);
    const label = collapse.querySelector('.nav-label');
    if (label) label.textContent = collapsed ? 'Развернуть' : 'Свернуть';
  };
  syncCollapseLabel();
  collapse.addEventListener('click', () => {
    sidebar.classList.toggle('collapsed');
    window.localStorage.setItem('abn-sidebar-collapsed', String(sidebar.classList.contains('collapsed')));
    syncCollapseLabel();
  });
};

applyNavigation();
