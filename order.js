const qs = (s) => document.querySelector(s); const toast = qs('#toast'); let order;
let identificationSelection = new Set();
const showToast = (message) => { toast.textContent = message; toast.classList.add('show'); clearTimeout(window.toastTimer); window.toastTimer = setTimeout(() => toast.classList.remove('show'), 3200); };
const money = (n) => `$${Number(n || 0).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2})}`;
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const statusLabel = (status) => ({completed:'Выполнен', needs_attention:'Требует внимания', in_progress:'В процессе'}[status] || 'В процессе');
const tableColumns = [
  ['row_number', '№'], ['russian_name', 'Русское название'], ['product_name', 'Английское название'], ['article', 'Артикул'],
  ['quantity', 'Количество'], ['unit_price_usd', 'Цена USD'], ['total_price_usd', 'Сумма USD'], ['unit_weight_kg', 'Вес, кг'],
  ['tnved_code', 'ТН ВЭД'], ['identification_act_names', 'Акт идентификации'], ['oktru_code', 'ОКТРУ']
];
const numericSortKeys = new Set(['quantity', 'unit_price_usd', 'total_price_usd', 'unit_weight_kg']);
const tableView = {query: '', completeness: 'all', act: 'all', sortKey: '', sortDirection: 1, columns: new Set(tableColumns.map(([key]) => key))};

function applyTableColumns() {
  document.querySelectorAll('[data-column]').forEach((cell) => { cell.hidden = !tableView.columns.has(cell.dataset.column); });
}

function filteredItems() {
  const query = tableView.query.trim().toLocaleLowerCase('ru');
  let items = order.items.filter((item) => {
    const missing = !item.russian_name || !Number(item.unit_weight_kg) || !item.tnved_code;
    const hasAct = Boolean(String(item.identification_act_names || '').trim());
    if (tableView.completeness === 'incomplete' && !missing) return false;
    if (tableView.completeness === 'complete' && missing) return false;
    if (tableView.act === 'has' && !hasAct) return false;
    if (tableView.act === 'none' && hasAct) return false;
    if (query && ![item.russian_name, item.product_name, item.article, item.tnved_code, item.identification_act_names, item.oktru_code]
      .some((value) => String(value ?? '').toLocaleLowerCase('ru').includes(query))) return false;
    return true;
  });
  if (tableView.sortKey) {
    const key = tableView.sortKey;
    items = items.slice().sort((a, b) => {
      const left = a[key] ?? ''; const right = b[key] ?? '';
      const result = numericSortKeys.has(key)
        ? (Number(left || 0) - Number(right || 0))
        : String(left).localeCompare(String(right), 'ru', {numeric: true, sensitivity: 'base'});
      return result * tableView.sortDirection;
    });
  }
  return items;
}

function renderStats() {
  const docs = order.documents || [];
  const has = (type) => docs.some((d) => d.document_type === type);
  const hasContract = has('contract_original') || has('contract_signed');
  const missing = [['contract', hasContract], ['invoice', has('invoice')], ['packing', has('packing')], ['gtd', has('gtd')]].filter(([, ok]) => !ok).length;
  qs('#orderStats').innerHTML = `<div class="stat-card"><span class="stat-icon ${order.status === 'completed' ? 'green' : 'orange'}">●</span><p class="stat-label">Статус заказа</p><strong class="stat-value small-value">${statusLabel(order.status)}</strong></div><div class="stat-card"><span class="stat-icon blue">Б</span><p class="stat-label">Бухгалтерия</p><strong class="stat-value small-value">${order.accountant_exported_at ? 'Передано' : 'Не передано'}</strong></div><div class="stat-card"><span class="stat-icon purple">Ю</span><p class="stat-label">Юрист</p><strong class="stat-value small-value">${order.lawyer_exported_at ? 'Передано' : 'Не передано'}</strong></div>`;
  const documentsSummary = qs('#documentsSummary');
  documentsSummary.textContent = missing ? `Не хватает ${missing}` : 'Комплект собран';
  documentsSummary.classList.toggle('is-complete', missing === 0);
  qs('#docStatuses').innerHTML = [['contract','Контракт',hasContract],['invoice','Инвойс',has('invoice')],['packing','Упаковочный лист',has('packing')],['gtd','ГТД',has('gtd')]].map(([type,name,ok]) => `<div class="doc-status"><span class="doc-dot ${ok ? 'ok' : ''}">${ok ? '✓' : '!'}</span><span>${name}</span><small>${ok ? 'Прикреплён' : 'Не прикреплён'}</small></div>`).join('');
}

function renderItems() {
  const items = filteredItems();
  qs('#itemsCount').textContent = items.length === order.items.length ? `${order.items.length} позиций` : `${items.length} из ${order.items.length} позиций`;
  qs('#itemsBody').innerHTML = items.map((item, i) => `<tr class="${Number(item.requires_identification_act) ? (item.identification_act_names ? 'identification-target-complete' : 'identification-target-missing') : ''}" data-id="${item.order_item_id}"><td data-column="row_number">${i+1}</td><td data-column="russian_name"><input class="cell-input" data-key="russian_name" value="${esc(item.russian_name)}" placeholder="Заполнить"></td><td data-column="product_name" class="english-name">${esc(item.product_name)}</td><td data-column="article" class="article">${esc(item.article)}</td><td data-column="quantity"><input class="cell-input number" data-key="quantity" type="number" min="0" step="any" value="${item.quantity}"></td><td data-column="unit_price_usd"><input class="cell-input number" data-key="unit_price_usd" type="number" min="0" step="0.01" value="${item.unit_price_usd}"></td><td data-column="total_price_usd" class="line-total">${money(item.total_price_usd)}</td><td data-column="unit_weight_kg"><input class="cell-input number" data-key="unit_weight_kg" type="number" min="0" step="0.001" value="${item.unit_weight_kg ?? ''}" placeholder="—"></td><td data-column="tnved_code"><input class="cell-input" data-key="tnved_code" value="${esc(item.tnved_code)}" placeholder="Заполнить"></td><td data-column="identification_act_names" class="act-name-cell">${item.identification_act_names ? esc(item.identification_act_names) : '<span class="muted">—</span>'}</td><td data-column="oktru_code"><input class="cell-input" data-key="oktru_code" value="${esc(item.oktru_code)}" placeholder="—"></td><td><button class="order-delete order-item-delete" type="button" data-delete-order-item="${item.order_item_id}" aria-label="Удалить ${esc(item.russian_name || item.product_name || item.article)} из этого заказа" title="Удалить из заказа">×</button></td></tr>`).join('') || '<tr><td class="table-empty" colspan="12">По заданным условиям позиции не найдены</td></tr>';
  qs('#missingHint').textContent = order.items.filter((x) => !x.russian_name || !x.unit_weight_kg || !x.tnved_code).length ? 'Есть поля для заполнения' : '';
  document.querySelectorAll('.cell-input').forEach((input) => input.addEventListener('input', updateItem));
  document.querySelectorAll('[data-delete-order-item]').forEach((button) => button.addEventListener('click', removeOrderItem));
  document.querySelectorAll('.table-sort').forEach((button) => {
    const active = tableView.sortKey === button.dataset.sort;
    button.closest('th').setAttribute('aria-sort', active ? (tableView.sortDirection === 1 ? 'ascending' : 'descending') : 'none');
    button.dataset.direction = active ? (tableView.sortDirection === 1 ? '▲' : '▼') : '';
  });
  applyTableColumns();
}

async function removeOrderItem(event) {
  const button = event.currentTarget;
  const item = order.items.find((candidate) => candidate.order_item_id === Number(button.dataset.deleteOrderItem));
  if (!item) return;
  const name = item.russian_name || item.product_name || item.article;
  if (!window.confirm(`Удалить «${name}» из этого заказа? Запись запчасти в общей базе останется.`)) return;

  const hadUnsavedChanges = qs('#saveState').textContent === 'Есть несохранённые изменения';
  button.disabled = true;
  try {
    const response = await fetch(`/api/orders/${order.order_id}/items/${item.order_item_id}`, {method: 'DELETE'});
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Не удалось удалить позицию из заказа');
    order.items = order.items.filter((candidate) => candidate.order_item_id !== item.order_item_id);
    renderItems();
    qs('#saveState').textContent = hadUnsavedChanges ? 'Есть несохранённые изменения' : 'Состав заказа сохранён';
    showToast('Запчасть удалена из заказа');
  } catch (error) {
    button.disabled = false;
    showToast(error.message);
  }
}

function setIdentificationView(view) {
  document.querySelectorAll('[data-identification-view]').forEach((section) => { section.hidden = section.dataset.identificationView !== view; });
  if (view === 'manual') {
    identificationSelection = new Set(order.items.filter((item) => Number(item.requires_identification_act)).map((item) => Number(item.order_item_id)));
    qs('#identificationSearch').value = '';
    renderIdentificationChoices();
  } else if (view === 'file') {
    qs('#identificationExcelFile').value = '';
    qs('#identificationImportStatus').textContent = '';
  }
}

function renderIdentificationChoices() {
  const query = qs('#identificationSearch').value.trim().toLocaleLowerCase('ru');
  const visibleItems = order.items.filter((item) => !query || [item.article, item.russian_name, item.product_name]
    .some((value) => String(value ?? '').toLocaleLowerCase('ru').includes(query)));
  qs('#identificationItemList').innerHTML = visibleItems.map((item) => {
    const required = Number(item.requires_identification_act) === 1;
    const selected = required || identificationSelection.has(Number(item.order_item_id));
    const actName = String(item.identification_act_names || '').trim();
    return `<button class="identification-choice ${selected ? 'is-selected' : ''}" type="button" ${required ? 'disabled' : ''} data-identification-item="${item.order_item_id}" aria-pressed="${selected}"><span class="identification-choice-copy"><strong>${esc(item.russian_name || item.product_name || 'Без названия')}</strong><small>${esc(item.article)}</small></span><span class="identification-choice-act ${actName ? 'has-act' : ''}">${required ? 'Уже отмечена в базе' : actName ? `Акт: ${esc(actName)}` : 'Акт не прикреплён'}</span></button>`;
  }).join('') || '<p class="empty-note identification-empty">Позиции не найдены</p>';
  qs('#identificationSelectionCount').textContent = `Отмечено: ${identificationSelection.size}`;
}

async function applyIdentificationSelection() {
  const button = qs('#applyIdentificationSelection'); button.disabled = true;
  try {
    const response = await fetch(`/api/orders/${order.order_id}/identification-targets`, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({order_item_ids: [...identificationSelection]})});
    const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Не удалось сохранить отметки');
    const selected = new Set(identificationSelection);
    const flaggedParts = new Set((data.flagged_part_ids || []).map(Number));
    order.items.forEach((item) => { if (selected.has(Number(item.order_item_id)) || flaggedParts.has(Number(item.part_id))) item.requires_identification_act = 1; });
    renderItems(); qs('#identificationDialog').close(); showToast(`Отмечено позиций: ${data.selected}`);
  } catch (error) { showToast(error.message); }
  finally { button.disabled = false; }
}

async function importIdentificationFile(file) {
  if (!file) return;
  const status = qs('#identificationImportStatus'); status.textContent = 'Сверяю артикулы…';
  qs('#chooseIdentificationFile').disabled = true;
  const form = new FormData(); form.append('file', file);
  try {
    const response = await fetch(`/api/orders/${order.order_id}/identification-targets/import`, {method: 'POST', body: form});
    const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Не удалось обработать Excel-файл');
    const matched = new Set(data.matched_order_item_ids.map(Number));
    const flaggedParts = new Set((data.flagged_part_ids || []).map(Number));
    order.items.forEach((item) => { if (matched.has(Number(item.order_item_id)) || flaggedParts.has(Number(item.part_id))) item.requires_identification_act = 1; });
    renderItems();
    const message = data.matched_positions
      ? `Совпадений: ${data.matched_articles} артикулов, отмечено позиций: ${data.matched_positions}. Не найдено артикулов: ${data.unmatched_count}.`
      : `Совпадений с позициями заказа не найдено (${data.unmatched_count} артикулов). Состав заказа и база запчастей не изменены.`;
    status.textContent = message;
    qs('#identificationDialog').close(); showToast(message);
  } catch (error) { status.textContent = error.message; }
  finally { qs('#chooseIdentificationFile').disabled = false; qs('#identificationExcelFile').value = ''; }
}

function initTableControls() {
  try {
    const saved = JSON.parse(localStorage.getItem('abn.order.table-columns.v1') || 'null');
    if (Array.isArray(saved)) tableView.columns = new Set(saved.filter((key) => tableColumns.some(([column]) => column === key)));
  } catch { /* use default columns if browser storage is unavailable */ }
  qs('#columnSettings').innerHTML = tableColumns.map(([key, label]) => `<label><input type="checkbox" data-column-toggle="${key}" ${tableView.columns.has(key) ? 'checked' : ''}><span>${label}</span></label>`).join('');
  qs('#itemsSearch').addEventListener('input', (event) => { tableView.query = event.target.value; renderItems(); });
  qs('#itemsCompleteness').addEventListener('change', (event) => { tableView.completeness = event.target.value; renderItems(); });
  qs('#itemsActFilter').addEventListener('change', (event) => { tableView.act = event.target.value; renderItems(); });
  qs('#itemsBody').closest('table').addEventListener('click', (event) => {
    const button = event.target.closest('.table-sort'); if (!button) return;
    const key = button.dataset.sort;
    tableView.sortDirection = tableView.sortKey === key ? tableView.sortDirection * -1 : 1;
    tableView.sortKey = key; renderItems();
  });
  qs('#columnSettings').addEventListener('change', (event) => {
    const checkbox = event.target.closest('[data-column-toggle]'); if (!checkbox) return;
    const key = checkbox.dataset.columnToggle;
    if (!checkbox.checked && tableView.columns.size === 1) { checkbox.checked = true; return; }
    if (checkbox.checked) tableView.columns.add(key); else tableView.columns.delete(key);
    try { localStorage.setItem('abn.order.table-columns.v1', JSON.stringify([...tableView.columns])); } catch { /* keep the current selection for this page */ }
    applyTableColumns();
  });
  qs('#resetTableView').addEventListener('click', () => {
    tableView.query = ''; tableView.completeness = 'all'; tableView.act = 'all'; tableView.sortKey = ''; tableView.sortDirection = 1;
    tableView.columns = new Set(tableColumns.map(([key]) => key));
    qs('#itemsSearch').value = ''; qs('#itemsCompleteness').value = 'all'; qs('#itemsActFilter').value = 'all';
    document.querySelectorAll('[data-column-toggle]').forEach((checkbox) => { checkbox.checked = true; });
    try { localStorage.removeItem('abn.order.table-columns.v1'); } catch { /* reset applies to the current page */ }
    qs('.column-settings').open = false;
    renderItems();
  });
}

function updateItem(e) {
  const row = e.target.closest('tr'); const item = order.items.find((x) => x.order_item_id === Number(row.dataset.id)); const key = e.target.dataset.key;
  item[key] = e.target.type === 'number' ? (e.target.value === '' ? '' : Number(e.target.value)) : e.target.value;
  item.total_price_usd = Math.round(Number(item.quantity || 0) * Number(item.unit_price_usd || 0) * 100) / 100;
  row.querySelector('.line-total').textContent = money(item.total_price_usd); qs('#saveState').textContent = 'Есть несохранённые изменения';
}

function renderTasks() {
  qs('#taskList').innerHTML = (order.tasks || []).map((task, i) => `<label class="task-item"><input type="checkbox" data-task="${i}" ${task.is_completed ? 'checked' : ''}><span class="checkmark"></span><span>${esc(task.title)}</span><button type="button" class="task-delete" data-delete-task="${i}">×</button></label>`).join('') || '<p class="empty-note">Задач пока нет</p>';
  qs('#taskCount').textContent = (order.tasks || []).length;
  document.querySelectorAll('[data-task]').forEach((x) => x.addEventListener('change', () => { order.tasks[x.dataset.task].is_completed = x.checked ? 1 : 0; qs('#saveState').textContent = 'Есть несохранённые изменения'; }));
  document.querySelectorAll('[data-delete-task]').forEach((x) => x.addEventListener('click', (event) => { event.preventDefault(); event.stopPropagation(); order.tasks.splice(Number(x.dataset.deleteTask), 1); renderTasks(); qs('#saveState').textContent = 'Есть несохранённые изменения'; }));
}

async function loadClients() {
  const response = await fetch('/api/clients'); if (!response.ok) return;
  const {clients} = await response.json(); const select = qs('#orderClient');
  select.innerHTML = '<option value="">Не выбран</option>' + clients.map((client) => `<option value="${client.client_id}">${esc(client.name_ru)} / ${esc(client.name_en)}</option>`).join('');
  select.value = order.client_id ? String(order.client_id) : '';
}

async function translateOrder() {
  const button = qs('#translateOrder'); button.disabled = true; button.querySelector('span').textContent = 'Переводим…';
  try { const response = await fetch(`/api/orders/${order.order_id}/translate`, {method:'POST'}); const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Не удалось перевести позиции'); order.items = data.items; renderItems(); showToast(data.translated ? `Переведено позиций: ${data.translated}` : 'Новых позиций для перевода нет'); if (data.failed) showToast(`Не удалось перевести: ${data.failed}`); }
  catch (error) { showToast(error.message); } finally { button.disabled = false; button.querySelector('span').textContent = 'Перевести доступные позиции'; }
}

async function save() {
  const button = qs('#saveOrder'); button.disabled = true;
  order.name = qs('#orderName').value; order.order_date = qs('#orderDate').value; order.status = qs('#orderStatus').value; order.client_id = qs('#orderClient').value ? Number(qs('#orderClient').value) : null; order.contract_number = qs('#contractNumber').value.trim(); order.contract_date = qs('#contractDate').value; order.delivery_city = qs('#deliveryCity').value.trim() || 'Уральск'; order.packing = qs('#packing').value.trim() || 'Коробка';
  const response = await fetch(`/api/orders/${order.order_id}`, {method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify(order)}); button.disabled = false;
  if (!response.ok) { showToast('Не удалось сохранить изменения'); return; } qs('#saveState').textContent = 'Сохранено только что'; showToast('Изменения сохранены'); renderStats();
}

async function generateDocuments() {
  await save(); const button = qs('#generateDocuments'); button.disabled = true; button.querySelector('span').textContent = 'Генерируем…';
  try { const response = await fetch(`/api/orders/${order.order_id}/generate-documents`, {method:'POST'}); const data = await response.json(); if (!response.ok) throw new Error(data.error || 'Не удалось сгенерировать документы'); showToast(`Создано документов: ${data.files.length}`); qs('#generationNote').textContent = (data.warnings || []).join(' '); await init(); }
  catch (error) { showToast(error.message); } finally { button.disabled = false; button.querySelector('span').textContent = 'Сгенерировать документы'; }
}

let pendingDocumentType = 'other';
async function uploadDocument(file) {
  const form = new FormData();
  form.append('file', file);
  form.append('document_type', pendingDocumentType);
  const response = await fetch(`/api/orders/${order.order_id}/documents`, {method: 'POST', body: form});
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Не удалось прикрепить файл');
  showToast(`Файл прикреплён: ${file.name}`);
  await init();
}

async function init() {
  const id = new URLSearchParams(location.search).get('id'); if (!id) return showToast('Не указан заказ');
  const response = await fetch(`/api/orders/${id}`); if (!response.ok) return showToast('Заказ не найден'); order = await response.json();
  qs('#orderTitle').textContent = order.name; qs('#breadcrumbName').textContent = order.name; qs('#orderNumber').textContent = `#${order.order_number}`; qs('#orderName').value = order.name; qs('#orderDate').value = order.order_date || ''; qs('#orderStatus').value = order.status; qs('#contractNumber').value = order.contract_number || ''; qs('#contractDate').value = order.contract_date || ''; qs('#deliveryCity').value = order.delivery_city || 'Уральск'; qs('#packing').value = order.packing || 'Коробка';
  await loadClients(); renderStats(); renderItems(); renderTasks();
}

qs('#backButton').addEventListener('click', () => location.href='index.html'); qs('#saveOrder').addEventListener('click', save); qs('#generateDocuments').addEventListener('click', generateDocuments); qs('#translateOrder').addEventListener('click', translateOrder);
qs('#editOrder').addEventListener('click', () => { const button = qs('#editOrder'); const meta = qs('#orderMeta'); meta.hidden = !meta.hidden; button.setAttribute('aria-expanded', String(!meta.hidden)); });
const identificationDialog = qs('#identificationDialog');
qs('#openIdentificationTargets').addEventListener('click', () => { setIdentificationView('choose'); identificationDialog.showModal(); });
qs('#closeIdentificationDialog').addEventListener('click', () => identificationDialog.close());
identificationDialog.addEventListener('click', (event) => { if (event.target === identificationDialog) identificationDialog.close(); });
document.querySelectorAll('[data-identification-mode]').forEach((button) => button.addEventListener('click', () => setIdentificationView(button.dataset.identificationMode)));
document.querySelectorAll('[data-identification-back]').forEach((button) => button.addEventListener('click', () => setIdentificationView('choose')));
qs('#identificationSearch').addEventListener('input', renderIdentificationChoices);
qs('#identificationItemList').addEventListener('click', (event) => {
  const button = event.target.closest('[data-identification-item]'); if (!button) return;
  const itemId = Number(button.dataset.identificationItem);
  if (identificationSelection.has(itemId)) identificationSelection.delete(itemId); else identificationSelection.add(itemId);
  const selected = identificationSelection.has(itemId);
  button.classList.toggle('is-selected', selected); button.setAttribute('aria-pressed', String(selected));
  qs('#identificationSelectionCount').textContent = `Отмечено: ${identificationSelection.size}`;
});
qs('#applyIdentificationSelection').addEventListener('click', applyIdentificationSelection);
qs('#chooseIdentificationFile').addEventListener('click', () => qs('#identificationExcelFile').click());
qs('#identificationExcelFile').addEventListener('change', (event) => importIdentificationFile(event.target.files[0]));
qs('#addTask').addEventListener('click', () => { const title = prompt('Введите задачу'); if (title?.trim()) { order.tasks.push({title:title.trim(),is_completed:0}); renderTasks(); qs('#saveState').textContent = 'Есть несохранённые изменения'; } });
const hiddenFiles = qs('#hiddenFiles');
['attachContract','attachGtd','addPermit'].forEach((id) => qs(`#${id}`).addEventListener('click', () => { pendingDocumentType = qs(`#${id}`).dataset.documentType; hiddenFiles.accept = '.pdf,.doc,.docx,.xls,.xlsx,.jpg,.jpeg,.png'; hiddenFiles.value = ''; hiddenFiles.click(); }));
hiddenFiles.addEventListener('change', async () => { const file = hiddenFiles.files[0]; if (!file) return; try { await uploadDocument(file); } catch (error) { showToast(error.message); } finally { hiddenFiles.value = ''; } });
qs('#openFolder').addEventListener('click', () => showToast(`Папка заказа: ${order?.folder_path || 'не указана'}`)); initTableControls(); init();
