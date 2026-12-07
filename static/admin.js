/* Админ-панель: товары, фото, заказы. Подключается после app.js */
(() => {
  'use strict';
  const S = window.Shop;
  const { state, api, esc, money, toast, go, setPage, imgTag, statusBadge, btnBusy, routes, actions, forms, changes } = S;

  function needAdmin() {
    if (!state.user) { const e = new Error('auth'); e.status = 401; throw e; }
    if (!state.user.is_admin) throw new Error('Недостаточно прав для просмотра этой страницы');
  }
  const tabs = (on) => `<div class="tabs">
    <a href="#/admin" class="${on === 'home' ? 'on' : ''}">Обзор</a>
    <a href="#/admin/products" class="${on === 'products' ? 'on' : ''}">Товары</a>
    <a href="#/admin/orders" class="${on === 'orders' ? 'on' : ''}">Заказы</a></div>`;

  // ---------- обзор
  routes.push([/^\/admin$/, async () => {
    needAdmin();
    const st = await api('GET', '/api/admin/stats');
    const by = st.orders_by_status;
    setPage(`<h1>Админ-панель</h1>${tabs('home')}
      <div class="stats">
        <div class="stat"><span class="muted small">Товаров</span><b>${st.products}</b></div>
        <div class="stat"><span class="muted small">Покупателей</span><b>${st.users}</b></div>
        <div class="stat"><span class="muted small">Выручка (оплачено)</span><b>${money(st.revenue_paid)}</b></div>
        <div class="stat"><span class="muted small">За 7 дней</span><b>${money(st.revenue_paid_7d)}</b></div>
      </div>
      <div class="panel"><h3>Заказы по статусам</h3>
        ${Object.keys(S.STATUS).map((k) => `<div class="row between small" style="padding:4px 0"><span>${esc(S.STATUS[k])}</span><b>${by[k] || 0}</b></div>`).join('')}
        <p style="margin-top:14px" class="row"><a class="btn" href="#/admin/product/new">Добавить товар</a><a class="btn ghost" href="#/admin/orders">Все заказы</a></p>
      </div>`, 'Админ-панель');
  }]);

  // ---------- список товаров
  routes.push([/^\/admin\/products$/, async () => {
    needAdmin();
    const r = await api('GET', '/api/admin/products');
    setPage(`<div class="row between"><h1>Товары</h1><a class="btn" href="#/admin/product/new">+ Добавить товар</a></div>${tabs('products')}
      <div class="panel alist">${r.items.length ? r.items.map((p) => `
        <div class="item">
          <a class="thumb-sm" href="#/admin/product/${p.id}">${imgTag(p.image, p.title)}</a>
          <div>
            <a href="#/admin/product/${p.id}"><b>${esc(p.title)}</b></a>
            <div class="muted small">${money(p.price)} · остаток: ${p.stock}${p.category ? ' · ' + esc(p.category) : ''}</div>
          </div>
          <div>${p.active ? '<span class="status st-done">В продаже</span>' : '<span class="status">Скрыт</span>'}</div>
        </div>`).join('') : '<div class="empty"><p>Товаров пока нет.</p></div>'}</div>`, 'Товары');
  }]);

  // ---------- форма товара
  let cur = null;       // редактируемый товар
  let pending = [];     // файлы, выбранные до сохранения нового товара

  const imagesHtml = (p) => p.images.length ? p.images.map((im, i) => `
    <div class="imgbox">${i === 0 ? '<span class="cover">Главное</span>' : ''}<img src="${esc(im.url)}" alt="">
      <div class="acts">${i === 0 ? '' : `<button type="button" data-act="img-cover" data-id="${im.id}">Главным</button>`}
      <button type="button" data-act="img-del" data-id="${im.id}">Удалить</button></div></div>`).join('')
    : '<p class="muted small" style="grid-column:1/-1">Фото пока нет.</p>';

  const productForm = async ([id]) => {
    needAdmin();
    cur = id ? await api('GET', '/api/admin/products/' + id)
             : { id: null, title: '', subtitle: '', description: '', price: 0, category: '', stock: 1, images: [], active: true };
    pending = [];
    const d = Math.pow(10, state.cfg.decimals);
    setPage(`<div class="row between"><h1>${id ? 'Редактирование товара' : 'Новый товар'}</h1><a class="btn ghost sm" href="#/admin/products">← К списку</a></div>${tabs('products')}
      <form class="panel" data-form="admin-product" novalidate style="max-width:760px">
        <div class="field"><label for="p-title">Название</label><input id="p-title" type="text" name="title" value="${esc(cur.title)}" maxlength="200"></div>
        <div class="field"><label for="p-sub">Заголовок</label><input id="p-sub" type="text" name="subtitle" value="${esc(cur.subtitle)}" maxlength="300" placeholder="Короткая строка под названием на странице товара"></div>
        <div class="field"><label for="p-desc">Описание</label><textarea id="p-desc" name="description" maxlength="10000" placeholder="Показывается только на странице товара">${esc(cur.description)}</textarea></div>
        <div class="grid2">
          <div class="field"><label for="p-price">Цена, ${esc(state.cfg.currency_symbol)}</label><input id="p-price" type="text" inputmode="decimal" name="price" value="${cur.price / d}"></div>
          <div class="field"><label for="p-stock">Остаток на складе, шт.</label><input id="p-stock" type="number" min="0" step="1" name="stock" value="${cur.stock}"></div>
        </div>
        <div class="field"><label for="p-cat">Категория</label><input id="p-cat" type="text" name="category" value="${esc(cur.category)}" maxlength="100" placeholder="Например: Посуда"></div>
        <div class="field"><label>Фотографии</label>
          <div class="imgs" id="imgs">${imagesHtml(cur)}</div>
          <div id="pending" class="muted small"></div>
          <input type="file" id="p-files" accept="image/*" multiple data-change="admin-files">
          <div class="muted small" style="margin-top:4px">Первое фото — главное (показывается в каталоге). Фото автоматически уменьшаются до 1600 px.</div>
        </div>
        <label class="check field"><input type="checkbox" name="active" ${cur.active ? 'checked' : ''}> Показывать в магазине</label>
        <p class="err" id="form-err"></p>
        <div class="row"><button class="btn" type="submit">Сохранить</button>
          ${id ? '<button class="btn danger" type="button" data-act="admin-del-product">Удалить товар</button>' : ''}</div>
      </form>`, id ? 'Редактирование' : 'Новый товар');
  };
  routes.push([/^\/admin\/product\/(\d+)$/, productForm]);
  routes.push([/^\/admin\/product\/(new)$/, async () => productForm([null])]);

  async function prepareImage(file) {
    if (!/^image\//.test(file.type)) throw new Error('«' + file.name + '» не является изображением');
    const url = URL.createObjectURL(file);
    try {
      const img = await new Promise((ok, bad) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => bad(new Error('Не удалось прочитать «' + file.name + '»')); i.src = url; });
      const k = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
      const c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(img.naturalWidth * k)); c.height = Math.max(1, Math.round(img.naturalHeight * k));
      const ctx = c.getContext('2d');
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, c.width, c.height);
      ctx.drawImage(img, 0, 0, c.width, c.height);
      return c.toDataURL('image/jpeg', 0.88);
    } finally { URL.revokeObjectURL(url); }
  }
  const refreshImgs = () => { const el = document.getElementById('imgs'); if (el) el.innerHTML = imagesHtml(cur); };

  async function uploadFiles(pid, files) {
    for (const f of files) {
      const data = await prepareImage(f);
      cur = await api('POST', `/api/admin/products/${pid}/images`, { data });
    }
  }

  changes['admin-files'] = async (el) => {
    const files = Array.from(el.files);
    el.value = '';
    if (!files.length) return;
    if (!cur.id) {
      pending.push(...files);
      document.getElementById('pending').textContent = 'Будут загружены после сохранения: ' + pending.map((f) => f.name).join(', ');
      return;
    }
    try { toast('Загрузка фото…'); await uploadFiles(cur.id, files); refreshImgs(); toast('Фото загружено'); }
    catch (e) { toast(e.message, true); refreshImgs(); }
  };
  actions['img-del'] = async (el) => {
    if (!confirm('Удалить это фото?')) return;
    try { cur = await api('DELETE', '/api/admin/images/' + el.dataset.id); refreshImgs(); } catch (e) { toast(e.message, true); }
  };
  actions['img-cover'] = async (el) => {
    const id = +el.dataset.id;
    const ids = [id, ...cur.images.map((i) => i.id).filter((x) => x !== id)];
    try { cur = await api('POST', `/api/admin/products/${cur.id}/images/order`, { ids }); refreshImgs(); } catch (e) { toast(e.message, true); }
  };
  actions['admin-del-product'] = async () => {
    if (!confirm('Удалить товар «' + cur.title + '» вместе с фото? История заказов сохранится.')) return;
    try { await api('DELETE', '/api/admin/products/' + cur.id); toast('Товар удалён'); go('/admin/products'); } catch (e) { toast(e.message, true); }
  };

  forms['admin-product'] = async (f) => {
    const err = document.getElementById('form-err'), btn = f.querySelector('button[type=submit]');
    err.textContent = '';
    const priceNum = parseFloat(String(f.price.value).replace(/\s/g, '').replace(',', '.'));
    if (!isFinite(priceNum) || priceNum < 0) { err.textContent = 'Укажите корректную цену'; return; }
    const stock = parseInt(f.stock.value, 10);
    if (!(stock >= 0)) { err.textContent = 'Остаток должен быть целым числом, 0 или больше'; return; }
    const body = {
      title: f.title.value, subtitle: f.subtitle.value, description: f.description.value,
      price: Math.round(priceNum * Math.pow(10, state.cfg.decimals)), stock, category: f.category.value, active: f.active.checked,
    };
    btnBusy(btn, true);
    try {
      const saved = cur.id ? await api('PUT', '/api/admin/products/' + cur.id, body) : await api('POST', '/api/admin/products', body);
      cur = saved;
      if (pending.length) { await uploadFiles(saved.id, pending); pending = []; }
      toast('Сохранено');
      if (location.hash.indexOf('/new') > -1) go('/admin/product/' + saved.id); else { refreshImgs(); btnBusy(btn, false); }
    } catch (e) { err.textContent = e.message; btnBusy(btn, false); }
  };

  // ---------- заказы
  routes.push([/^\/admin\/orders$/, async (_, p) => {
    needAdmin();
    const r = await api('GET', '/api/admin/orders' + (p.status ? '?status=' + encodeURIComponent(p.status) : ''));
    const opts = (cur) => Object.keys(S.STATUS).filter((k) => k !== 'awaiting_payment')
      .map((k) => `<option value="${k}"${k === cur ? ' selected' : ''}>${esc(S.STATUS[k])}</option>`).join('');
    setPage(`<div class="row between"><h1>Заказы</h1>
      <select data-change="admin-filter" style="width:auto" aria-label="Фильтр по статусу"><option value="">Все статусы</option>
        ${Object.keys(S.STATUS).map((k) => `<option value="${k}"${p.status === k ? ' selected' : ''}>${esc(S.STATUS[k])}</option>`).join('')}</select></div>${tabs('orders')}
      ${r.items.length ? r.items.map((o) => `
        <div class="order">
          <div class="row between"><b>Заказ №${o.id}</b><span class="muted small">${S.fmtDate(o.created_at)}</span></div>
          <div class="row" style="margin:8px 0">${statusBadge(o.status)} <span class="muted small">${esc(S.PAY[o.payment_status] || o.payment_status)}</span></div>
          <div class="small" style="margin-bottom:8px"><b>${esc(o.name)}</b> · <a href="tel:${esc(o.phone)}" style="text-decoration:underline">${esc(o.phone)}</a>${o.email ? ' · ' + esc(o.email) : ''}<br>${esc(o.address)}${o.note ? `<br><i>Комментарий: ${esc(o.note)}</i>` : ''}</div>
          ${o.items.map((i) => `<div class="row between small"><span>${esc(i.title)} × ${i.qty}</span><span>${money(i.price * i.qty)}</span></div>`).join('')}
          <div class="row between total" style="margin:8px 0 12px"><span>Итого</span><span>${money(o.total)}</span></div>
          ${o.status === 'cancelled' ? '' : o.status === 'awaiting_payment'
            ? `<button class="btn danger sm" data-act="admin-cancel" data-id="${o.id}">Отменить заказ</button>`
            : `<div class="row"><select data-change="admin-status" data-id="${o.id}" style="width:auto" aria-label="Статус заказа">${opts(o.status)}</select></div>`}
        </div>`).join('') : '<div class="empty"><p>Заказов нет.</p></div>'}`, 'Заказы');
  }]);
  changes['admin-filter'] = (el) => go('/admin/orders' + S.hashQuery({ status: el.value }));
  async function setStatus(id, status) {
    if (status === 'cancelled' && !confirm('Отменить заказ? Товары вернутся на склад.')) return false;
    try { await api('PUT', '/api/admin/orders/' + id, { status }); toast('Статус обновлён'); } catch (e) { toast(e.message, true); }
    S.route();
    return true;
  }
  changes['admin-status'] = (el) => setStatus(el.dataset.id, el.value);
  actions['admin-cancel'] = (el) => setStatus(el.dataset.id, 'cancelled');
})();
