const qs = (selector) => document.querySelector(selector);
const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (char) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const toast = qs('#toast');
let currentActId = null;
let searchTimer;

function showToast(message) {
  toast.textContent = message;
  toast.classList.add('show');
  clearTimeout(window.toastTimer);
  window.toastTimer = setTimeout(() => toast.classList.remove('show'), 3000);
}

async function api(url, options = {}) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'Не удалось выполнить запрос');
  return data;
}

function setModal(modal, open) {
  modal.classList.toggle('show', open);
  modal.setAttribute('aria-hidden', String(!open));
}

async function loadActs() {
  const data = await api('/api/identification-acts');
  qs('#actsCount').textContent = `${data.acts.length} ${data.acts.length === 1 ? 'акт' : 'актов'}`;
  qs('#actsBody').innerHTML = data.acts.map((act) => `<tr>
    <td><button class="act-open-link" data-open-act="${act.act_id}">${esc(act.name)}</button></td>
    <td>${act.part_count} поз.</td>
    <td>${act.file_name ? `<a href="/api/identification-acts/${act.act_id}/file" target="_blank" rel="noopener">${esc(act.file_name)}</a>` : '<span class="muted">Не прикреплён</span>'}</td>
    <td>${new Date(`${act.created_at.replace(' ', 'T')}Z`).toLocaleDateString('ru-RU')}</td>
    <td><button class="row-arrow" data-open-act="${act.act_id}" aria-label="Открыть акт">→</button></td>
  </tr>`).join('') || '<tr><td colspan="5" class="empty-state">Актов пока нет. Создайте первый акт кнопкой выше.</td></tr>';
}

function showActView(showDetail) {
  qs('#actsView').hidden = showDetail;
  qs('#actView').hidden = !showDetail;
}

async function openAct(actId) {
  const act = await api(`/api/identification-acts/${actId}`);
  currentActId = act.act_id;
  qs('#actTitle').textContent = act.name;
  qs('#deleteAct').dataset.actId = act.act_id;
  qs('#actFileLine').innerHTML = act.file_name
    ? `Файл акта: <a href="/api/identification-acts/${act.act_id}/file" target="_blank" rel="noopener">${esc(act.file_name)}</a>`
    : '<span class="muted">Файл к акту не прикреплён</span>';
  qs('#actPartsBody').innerHTML = act.parts.map((part) => `<tr>
    <td><b class="article-value">${esc(part.article)}</b></td>
    <td>${esc(part.russian_name || part.original_name || '—')}</td>
    <td>${esc(part.supplier_name)}</td>
    <td><button class="text-button remove-act-part" data-part-id="${part.part_id}" aria-label="Убрать запчасть из акта">Убрать</button></td>
  </tr>`).join('') || '<tr><td colspan="4" class="empty-state">Список пуст. Добавьте запчасть из базы или импортируйте Excel.</td></tr>';
  showActView(true);
}

async function uploadActFile(actId, file) {
  const form = new FormData();
  form.append('file', file);
  await api(`/api/identification-acts/${actId}/file`, {method: 'POST', body: form});
}

qs('#createAct').addEventListener('click', () => {
  qs('#createActForm').reset();
  qs('#actFileName').textContent = 'Можно прикрепить PDF, документ, таблицу или изображение';
  qs('#createActError').textContent = '';
  setModal(qs('#createActModal'), true);
});
qs('#closeCreateAct').addEventListener('click', () => setModal(qs('#createActModal'), false));
qs('#cancelCreateAct').addEventListener('click', () => setModal(qs('#createActModal'), false));
qs('#createActModal').addEventListener('click', (event) => { if (event.target === qs('#createActModal')) setModal(qs('#createActModal'), false); });
qs('#createActForm input[type="file"]').addEventListener('change', (event) => {
  qs('#actFileName').textContent = event.target.files[0]?.name || 'Можно прикрепить PDF, документ, таблицу или изображение';
});
qs('#createActForm').addEventListener('submit', async (event) => {
  event.preventDefault();
  const submit = event.currentTarget.querySelector('[type="submit"]');
  submit.disabled = true;
  qs('#createActError').textContent = '';
  try {
    const form = new FormData(event.currentTarget);
    const result = await api('/api/identification-acts', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({name: form.get('name')})});
    const file = form.get('file');
    if (file?.size) await uploadActFile(result.act_id, file);
    setModal(qs('#createActModal'), false);
    await loadActs();
    await openAct(result.act_id);
    showToast('Акт создан');
  } catch (error) {
    qs('#createActError').textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

qs('#actsBody').addEventListener('click', async (event) => {
  const button = event.target.closest('[data-open-act]');
  if (!button) return;
  try { await openAct(Number(button.dataset.openAct)); }
  catch (error) { showToast(error.message); }
});
qs('#backToActs').addEventListener('click', () => { currentActId = null; showActView(false); loadActs().catch((error) => showToast(error.message)); });
qs('#deleteAct').addEventListener('click', async () => {
  if (!currentActId || !window.confirm('Удалить акт и список прикреплённых к нему запчастей?')) return;
  try {
    await api(`/api/identification-acts/${currentActId}`, {method: 'DELETE'});
    currentActId = null;
    showActView(false);
    await loadActs();
    showToast('Акт удалён');
  } catch (error) { showToast(error.message); }
});

qs('#openPartPicker').addEventListener('click', () => {
  qs('#partSearch').value = '';
  qs('#partPickerResults').innerHTML = '<p class="empty-state">Введите артикул или название для поиска</p>';
  setModal(qs('#partPickerModal'), true);
  qs('#partSearch').focus();
});
qs('#closePartPicker').addEventListener('click', () => setModal(qs('#partPickerModal'), false));
qs('#partPickerModal').addEventListener('click', (event) => { if (event.target === qs('#partPickerModal')) setModal(qs('#partPickerModal'), false); });
qs('#partSearch').addEventListener('input', () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    const query = qs('#partSearch').value.trim();
    if (!query) {
      qs('#partPickerResults').innerHTML = '<p class="empty-state">Введите артикул или название для поиска</p>';
      return;
    }
    qs('#partPickerResults').innerHTML = '<p class="empty-state">Ищем запчасти…</p>';
    try {
      const data = await api(`/api/parts?search=${encodeURIComponent(query)}`);
      qs('#partPickerResults').innerHTML = data.parts.map((part) => `<div class="part-picker-row">
        <div><b>${esc(part.article)}</b><span>${esc(part.russian_name || part.original_name || 'Без названия')}</span></div>
        <button class="outline-button attach-part" data-part-id="${part.part_id}">Прикрепить</button>
      </div>`).join('') || '<p class="empty-state">Ничего не найдено</p>';
    } catch (error) { qs('#partPickerResults').innerHTML = `<p class="empty-state">${esc(error.message)}</p>`; }
  }, 180);
});
qs('#partPickerResults').addEventListener('click', async (event) => {
  const button = event.target.closest('.attach-part');
  if (!button || !currentActId) return;
  button.disabled = true;
  try {
    await api(`/api/identification-acts/${currentActId}/parts`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({part_id: Number(button.dataset.partId)})});
    await openAct(currentActId);
    setModal(qs('#partPickerModal'), false);
    showToast('Запчасть прикреплена');
  } catch (error) { button.disabled = false; showToast(error.message); }
});
qs('#actPartsBody').addEventListener('click', async (event) => {
  const button = event.target.closest('.remove-act-part');
  if (!button || !currentActId) return;
  try {
    await api(`/api/identification-acts/${currentActId}/parts/${button.dataset.partId}`, {method: 'DELETE'});
    await openAct(currentActId);
    showToast('Запчасть убрана из акта');
  } catch (error) { showToast(error.message); }
});
qs('#actExcelFile').addEventListener('change', async (event) => {
  const file = event.target.files[0];
  if (!file || !currentActId) return;
  const form = new FormData();
  form.append('file', file);
  try {
    const result = await api(`/api/identification-acts/${currentActId}/import`, {method: 'POST', body: form});
    await openAct(currentActId);
    showToast(`Добавлено: ${result.attached}; создано новых запчастей: ${result.created}${result.skipped ? `; пропущено: ${result.skipped}` : ''}`);
  } catch (error) { showToast(error.message); }
  event.target.value = '';
});

loadActs().catch((error) => showToast(error.message));
