const qs = (selector) => document.querySelector(selector);
const toast = qs('#toast');
let orders = [];

const showToast = (message) => {
  if (!toast) return;
  toast.textContent = message;
  toast.classList.add('show');
  clearTimeout(window.toastTimer);
  window.toastTimer = setTimeout(() => toast.classList.remove('show'), 2800);
};
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const orderStatus = (status) => ({completed: ['status-done', 'Выполнен'], needs_attention: ['status-progress', 'Требует внимания'], in_progress: ['status-progress', 'В работе']}[status] || ['status-progress', 'В работе']);

const TASKS_STORAGE_KEY = 'abn-dashboard-tasks';
const taskList = qs('#taskList');
const taskForm = qs('#taskForm');
const taskInput = qs('#taskInput');
const addTaskButton = qs('#addTask');
let tasks = [];
try {
  const savedTasks = JSON.parse(localStorage.getItem(TASKS_STORAGE_KEY));
  if (Array.isArray(savedTasks)) tasks = savedTasks;
} catch {}

const saveTasks = () => {
  try { localStorage.setItem(TASKS_STORAGE_KEY, JSON.stringify(tasks)); } catch {}
};

const renderTasks = () => {
  if (!taskList) return;
  taskList.innerHTML = tasks.map((task) => `<div class="task-item" data-task-id="${esc(task.id)}">
    <label class="task-toggle"><input type="checkbox" ${task.done ? 'checked' : ''}><span class="checkmark"></span><span class="task-title">${esc(task.title)}</span></label>
    <button class="task-delete" type="button" title="Удалить задачу" aria-label="Удалить задачу: ${esc(task.title)}">×</button>
  </div>`).join('') || '<p class="task-empty">Задач пока нет</p>';
};

renderTasks();

qs('#orderSearch')?.addEventListener('input', (event) => {
  const query = event.target.value.toLowerCase().trim();
  document.querySelectorAll('#ordersTable tr[data-search]').forEach((row) => { row.hidden = query && !row.dataset.search.toLowerCase().includes(query); });
});
taskList?.addEventListener('change', (event) => {
  if (!event.target.matches('.task-toggle input')) return;
  const item = event.target.closest('[data-task-id]');
  tasks = tasks.map((task) => task.id === item.dataset.taskId ? { ...task, done: event.target.checked } : task);
  saveTasks();
  showToast(event.target.checked ? 'Задача отмечена выполненной' : 'Задача возвращена в список');
});

taskList?.addEventListener('click', (event) => {
  const button = event.target.closest('.task-delete');
  if (!button) return;
  const item = button.closest('[data-task-id]');
  tasks = tasks.filter((task) => task.id !== item.dataset.taskId);
  saveTasks();
  renderTasks();
  showToast('Задача удалена');
});

addTaskButton?.addEventListener('click', () => {
  taskForm.hidden = !taskForm.hidden;
  if (taskForm.hidden) {
    taskInput.value = '';
    addTaskButton.focus();
    return;
  }
  taskInput.focus();
});

taskForm?.addEventListener('submit', (event) => {
  event.preventDefault();
  const title = taskInput.value.trim();
  if (!title) {
    taskInput.focus();
    return;
  }
  tasks.push({ id: `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`, title, done: false });
  saveTasks();
  renderTasks();
  taskForm.reset();
  taskForm.hidden = true;
  addTaskButton.focus();
  showToast('Задача добавлена');
});

taskInput?.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  taskForm.hidden = true;
  taskForm.reset();
  addTaskButton.focus();
});

async function loadClients() {
  const select = qs('#clientSelect');
  if (!select) return;
  try {
    const response = await fetch('/api/clients');
    if (!response.ok) throw new Error();
    const { clients } = await response.json();
    select.innerHTML = '<option value="">Выберите клиента</option>' + clients.map((client) => `<option value="${client.client_id}">${esc(client.name_ru)} / ${esc(client.name_en)}</option>`).join('');
    if (clients.length === 1) select.value = String(clients[0].client_id);
  } catch { select.innerHTML = '<option value="">Не удалось загрузить клиентов</option>'; }
}

const importModal = qs('#importModal');
const importForm = qs('#importForm');
const fileInput = importForm?.querySelector('input[type="file"]');
const openImport = () => { importModal.classList.add('show'); importModal.setAttribute('aria-hidden', 'false'); loadClients(); };
const closeImport = () => { importModal.classList.remove('show'); importModal.setAttribute('aria-hidden', 'true'); importForm.reset(); qs('#fileName').textContent = 'Выберите файл или перетащите его сюда'; qs('#formError').textContent = ''; };
qs('#openImport')?.addEventListener('click', openImport);
qs('#closeImport')?.addEventListener('click', closeImport);
qs('#cancelImport')?.addEventListener('click', closeImport);
importModal?.addEventListener('click', (event) => { if (event.target === importModal) closeImport(); });
fileInput?.addEventListener('change', () => { qs('#fileName').textContent = fileInput.files[0]?.name || 'Выберите файл или перетащите его сюда'; });
document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && importModal?.classList.contains('show')) closeImport(); });
importForm?.addEventListener('submit', async (event) => {
  event.preventDefault();
  const error = qs('#formError');
  error.textContent = '';
  const button = importForm.querySelector('button[type="submit"]');
  button.disabled = true;
  button.textContent = 'Обрабатываем PDF…';
  try {
    const response = await fetch('/api/orders/import', { method: 'POST', body: new FormData(importForm) });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Не удалось создать заказ');
    closeImport();
    showToast(`Заказ создан: ${data.name} · ${data.rows.length} позиций`);
    await loadOrders();
  } catch (err) { error.textContent = err.message; } finally { button.disabled = false; button.textContent = 'Создать заказ'; }
});

async function loadOrders() {
  const response = await fetch('/api/orders');
  if (!response.ok) { showToast('Не удалось загрузить заказы'); return; }
  ({ orders } = await response.json());
  const table = qs('#ordersTable');
  table.innerHTML = orders.map((order) => {
    const [statusClass, statusText] = orderStatus(order.status);
    return `<tr data-search="${esc(`${order.order_number} ${order.name} ${order.total_price_usd}`)}"><td><div class="order-cell"><span class="order-number">#${esc(order.order_number)}</span><span class="order-name">${esc(order.name)}</span></div></td><td><span class="supplier-name"><i class="mini-logo">G</i> ${esc(order.supplier_name)}</span></td><td>${new Date(order.added_at.replace(' ', 'T') + 'Z').toLocaleDateString('ru-RU')}</td><td class="money">$${Number(order.total_price_usd).toLocaleString('en-US', {minimumFractionDigits: 2})}</td><td><span class="status ${statusClass}"><i></i>${statusText}</span></td><td><button class="row-arrow" title="Открыть заказ" aria-label="Открыть заказ" data-order-id="${order.order_id}">›</button></td><td><button class="order-delete" title="Удалить заказ" aria-label="Удалить заказ" data-delete-order="${order.order_id}">×</button></td></tr>`;
  }).join('') || '<tr><td colspan="7" class="empty-state">Заказов пока нет</td></tr>';
  table.querySelectorAll('[data-order-id]').forEach((button) => button.addEventListener('click', () => { window.location.href = `order.html?id=${button.dataset.orderId}`; }));
  table.querySelectorAll('[data-delete-order]').forEach((button) => button.addEventListener('click', async (event) => {
    event.stopPropagation();
    if (!window.confirm('Удалить заказ и его папку? Записи запчастей в базе сохранятся.')) return;
    button.disabled = true;
    const result = await fetch(`/api/orders/${button.dataset.deleteOrder}`, { method: 'DELETE' });
    const data = await result.json();
    if (!result.ok) { showToast(data.error || 'Не удалось удалить заказ'); button.disabled = false; return; }
    showToast('Заказ и его папка удалены');
    loadOrders();
  }));
}

loadOrders();
