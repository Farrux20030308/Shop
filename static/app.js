/* Витрина магазина (SPA без зависимостей). Админка — в admin.js */
(() => {
  'use strict';

  const state = { cfg: null, user: null, cart: { items: [], total: 0, count: 0 } };
  const $app = document.getElementById('app');
  const routes = [];     // [RegExp, async (match[], params) => void]
  const actions = {};    // data-act="name"
  const forms = {};      // <form data-form="name">
  const changes = {};    // data-change="name"

  const STATUS = {
    awaiting_payment: 'Ожидает оплаты', new: 'Новый', processing: 'В обработке',
    shipped: 'Отправлен', done: 'Выполнен', cancelled: 'Отменён',
  };
  const PAY = {
    pending: 'Ожидает оплаты', paid: 'Оплачен', cod: 'Оплата при получении',
    expired: 'Время оплаты истекло', refund_needed: 'Требуется возврат',
  };

  // ---------- утилиты
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  async function api(method, url, body) {
    const opt = { method, headers: { 'X-Requested-With': 'shop' }, credentials: 'same-origin' };
    if (body !== undefined) { opt.headers['Content-Type'] = 'application/json'; opt.body = JSON.stringify(body); }
    let res;
    try { res = await fetch(url, opt); } catch (_) { throw new Error('Нет соединения с сервером'); }
    let data = null;
    try { data = await res.json(); } catch (_) { /* пустой ответ */ }
    if (!res.ok) {
      const e = new Error((data && data.error) || ('Ошибка ' + res.status));
      e.status = res.status;
      throw e;
    }
    return data;
  }

  function money(v) {
    const d = state.cfg ? state.cfg.decimals : 0;
    const n = v / Math.pow(10, d);
    return n.toLocaleString('ru-RU', { minimumFractionDigits: d, maximumFractionDigits: d }) + ' ' + (state.cfg ? state.cfg.currency_symbol : '');
  }

  const fmtDate = (ts) => new Date(ts * 1000).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });

  let toastTimer;
  function toast(msg, bad) {
    const t = document.getElementById('toast');
    t.textContent = msg;
    t.className = 'toast show' + (bad ? ' bad' : '');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.className = 'toast'; }, 2600);
  }

  const go = (path) => { location.hash = '#' + path; };

  function setPage(html, title) {
    $app.innerHTML = html;
    document.title = (title ? title + ' — ' : '') + (state.cfg ? state.cfg.shop_name : 'Магазин');
  }

  const imgTag = (url, alt) => url
    ? `<img src="${esc(url)}" alt="${esc(alt)}" loading="lazy">`
    : `<div class="ph">${esc((alt || '?').trim().charAt(0).toUpperCase())}</div>`;

  const statusBadge = (s) => `<span class="status st-${esc(s)}">${esc(STATUS[s] || s)}</span>`;

  function btnBusy(btn, on) {
    if (!btn) return;
    if (on) { btn.disabled = true; btn.dataset.label = btn.innerHTML; btn.innerHTML = '<span class="spinner"></span>'; }
    else { btn.disabled = false; if (btn.dataset.label) btn.innerHTML = btn.dataset.label; }
  }

  // ---------- шапка
  function renderHeader() {
    const u = state.user;
    document.getElementById('header').innerHTML = `
      <div class="header-in">
        <a class="brand" href="#/">${esc(state.cfg.shop_name)}</a>
        <form class="search" data-form="search" role="search">
          <input type="search" name="q" placeholder="Поиск товаров" autocomplete="off" aria-label="Поиск" value="${esc(parseHash().params.q || '')}">
        </form>
        <nav class="nav">
          ${u && u.is_admin ? '<a href="#/admin">Админка</a>' : ''}
          ${u ? `<a href="#/orders">Заказы</a><button data-act="logout">Выйти</button>`
              : '<a href="#/login">Войти</a>'}
          <a class="cart-btn" href="#/cart" aria-label="Корзина">Корзина${state.cart.count ? `<span class="badge">${state.cart.count}</span>` : ''}</a>
        </nav>
      </div>`;
    document.getElementById('footer').textContent = `© ${new Date().getFullYear()} ${state.cfg.shop_name}`;
  }

  // ---------- маршрутизация
  function parseHash() {
    const h = location.hash.slice(1) || '/';
    const i = h.indexOf('?');
    const path = i < 0 ? h : h.slice(0, i);
    const params = Object.fromEntries(new URLSearchParams(i < 0 ? '' : h.slice(i + 1)));
    return { path, params };
  }
  const hashQuery = (o) => { const q = new URLSearchParams(); Object.entries(o).forEach(([k, v]) => { if (v) q.set(k, v); }); const s = q.toString(); return s ? '?' + s : ''; };

  async function route() {
    const { path, params } = parseHash();
    for (const [rx, fn] of routes) {
      const m = path.match(rx);
      if (!m) continue;
      try { await fn(m.slice(1), params); }
      catch (e) {
        if (e.status === 401) { go('/login' + hashQuery({ next: path })); return; }
        setPage(`<div class="empty"><h2>Что-то пошло не так</h2><p>${esc(e.message)}</p><p><a class="btn ghost" href="#/">На главную</a></p></div>`);
      }
      renderHeader();
      window.scrollTo(0, 0);
      return;
    }
    setPage('<div class="empty"><h2>Страница не найдена</h2><p><a class="btn ghost" href="#/">На главную</a></p></div>', 'Не найдено');
  }

  async function refreshCart() {
    state.cart = await api('GET', '/api/cart');
    renderHeader();
  }

  // ---------- главная: сетка товаров (только фото, название, цена)
  routes.push([/^\/$/, async (_, p) => {
    const q = new URLSearchParams();
    if (p.q) q.set('q', p.q);
    if (p.cat) q.set('category', p.cat);
    if (p.sort) q.set('sort', p.sort);
    q.set('limit', '60');
    const [list, cats] = await Promise.all([api('GET', '/api/products?' + q), api('GET', '/api/categories')]);
    const chip = (label, cat) => `<a class="chip${(p.cat || '') === cat ? ' on' : ''}" href="#/${hashQuery({ q: p.q, cat, sort: p.sort })}">${esc(label)}</a>`;
    const card = (it) => `
      <a class="card" href="#/product/${it.id}">
        <div class="card-img">${imgTag(it.image, it.title)}${it.in_stock ? '' : '<span class="tag">Нет в наличии</span>'}</div>
        <div class="card-body"><div class="card-title">${esc(it.title)}</div><div class="card-price">${money(it.price)}</div></div>
      </a>`;
    setPage(`
      <div class="toolbar">
        <div class="chips">${chip('Все', '')}${cats.items.map((c) => chip(c, c)).join('')}</div>
        <select data-change="sort" aria-label="Сортировка">
          <option value="">Сначала новые</option>
          <option value="price_asc"${p.sort === 'price_asc' ? ' selected' : ''}>Сначала дешёвые</option>
          <option value="price_desc"${p.sort === 'price_desc' ? ' selected' : ''}>Сначала дорогие</option>
        </select>
      </div>
      ${p.q ? `<p class="muted">Результаты по запросу «${esc(p.q)}»: ${list.total}</p>` : ''}
      ${list.items.length ? `<div class="grid">${list.items.map(card).join('')}</div>`
        : '<div class="empty"><h2>Ничего не найдено</h2><p>Попробуйте изменить запрос или фильтр.</p></div>'}
    `);
  }]);
  changes.sort = (el) => { const { params } = parseHash(); go('/' + hashQuery({ q: params.q, cat: params.cat, sort: el.value })); };
  forms.search = (f) => { const { params } = parseHash(); go('/' + hashQuery({ q: f.q.value.trim(), cat: params.cat })); };

  // ---------- страница товара (заголовок, описание — только здесь)
  routes.push([/^\/product\/(\d+)$/, async ([id]) => {
    const p = await api('GET', '/api/products/' + id);
    const imgs = p.images;
    setPage(`
      <div class="crumbs"><a href="#/">Каталог</a>${p.category ? ` / <a href="#/${hashQuery({ cat: p.category })}">${esc(p.category)}</a>` : ''}</div>
      <div class="product">
        <div>
          <div class="gallery-main" id="gmain">${imgs.length ? `<img src="${esc(imgs[0].url)}" alt="${esc(p.title)}">` : imgTag(null, p.title)}</div>
          ${imgs.length > 1 ? `<div class="thumbs">${imgs.map((im, i) =>
            `<button class="thumb${i ? '' : ' on'}" data-act="thumb" data-src="${esc(im.url)}" aria-label="Фото ${i + 1}"><img src="${esc(im.url)}" alt=""></button>`).join('')}</div>` : ''}
        </div>
        <div>
          <h1>${esc(p.title)}</h1>
          ${p.subtitle ? `<p class="lead">${esc(p.subtitle)}</p>` : ''}
          <div class="price">${money(p.price)}</div>
          ${p.stock > 0 ? `<p class="stock-ok">В наличии${p.stock <= 5 ? ` — осталось ${p.stock} шт.` : ''}</p>` : '<p class="stock-no">Нет в наличии</p>'}
          ${p.stock > 0 ? `
          <div class="row" style="margin:16px 0">
            <div class="qty"><button data-act="step" data-d="-1" aria-label="Меньше">−</button>
              <input id="qty" type="number" value="1" min="1" max="${Math.min(p.stock, 99)}" inputmode="numeric" aria-label="Количество">
              <button data-act="step" data-d="1" aria-label="Больше">+</button></div>
            <button class="btn" data-act="add" data-id="${p.id}" style="flex:1;min-width:160px">В корзину</button>
          </div>` : ''}
          ${p.description ? `<div class="desc">${esc(p.description)}</div>` : ''}
        </div>
      </div>`, p.title);
  }]);
  actions.thumb = (el) => {
    document.querySelector('#gmain img').src = el.dataset.src;
    document.querySelectorAll('.thumb').forEach((t) => t.classList.toggle('on', t === el));
  };
  actions.step = (el) => {
    const inp = el.parentElement.querySelector('input');
    const v = Math.max(+inp.min || 1, Math.min(+inp.max || 99, (parseInt(inp.value, 10) || 1) + (+el.dataset.d)));
    inp.value = v;
  };
  actions.add = async (el) => {
    const inp = document.getElementById('qty');
    const qty = Math.max(1, parseInt(inp && inp.value, 10) || 1);
    btnBusy(el, true);
    try { state.cart = await api('POST', '/api/cart/add', { product_id: +el.dataset.id, qty }); renderHeader(); toast('Добавлено в корзину'); }
    catch (e) { toast(e.message, true); }
    btnBusy(el, false);
  };

  // ---------- корзина
  routes.push([/^\/cart$/, async () => {
    await refreshCart();
    const c = state.cart;
    if (!c.items.length) {
      setPage('<div class="empty"><h2>Корзина пуста</h2><p>Добавьте что-нибудь из каталога.</p><p><a class="btn" href="#/">Перейти в каталог</a></p></div>', 'Корзина');
      return;
    }
    setPage(`
      <h1>Корзина</h1>
      ${c.adjusted ? '<div class="notice" style="margin-bottom:14px">Количество некоторых товаров изменено в соответствии с наличием.</div>' : ''}
      <div class="cols">
        <div class="panel">
          ${c.items.map((i) => `
            <div class="line">
              <a class="line-img" href="#/product/${i.product_id}">${imgTag(i.image, i.title)}</a>
              <div>
                <a class="line-title" href="#/product/${i.product_id}">${esc(i.title)}</a>
                <div class="muted small">${money(i.price)} за шт.</div>
                <div class="row" style="margin-top:8px">
                  <div class="qty">
                    <button data-act="cart-qty" data-id="${i.product_id}" data-qty="${i.qty - 1}" aria-label="Меньше">−</button>
                    <input type="number" value="${i.qty}" readonly aria-label="Количество">
                    <button data-act="cart-qty" data-id="${i.product_id}" data-qty="${i.qty + 1}" aria-label="Больше"${i.qty >= i.stock ? ' disabled' : ''}>+</button>
                  </div>
                  <button class="btn ghost sm" data-act="cart-qty" data-id="${i.product_id}" data-qty="0">Удалить</button>
                </div>
              </div>
              <div class="right"><b>${money(i.line_total)}</b></div>
            </div>`).join('')}
        </div>
        <div class="panel summary">
          <h3>Итого</h3>
          <div class="row between"><span class="muted">Товары (${c.count})</span><span>${money(c.total)}</span></div>
          <div class="row between total"><span>К оплате</span><span>${money(c.total)}</span></div>
          <p style="margin-top:16px"><a class="btn block" href="#/checkout">Оформить заказ</a></p>
        </div>
      </div>`, 'Корзина');
  }]);
  actions['cart-qty'] = async (el) => {
    try { state.cart = await api('POST', '/api/cart/set', { product_id: +el.dataset.id, qty: +el.dataset.qty }); await route(); }
    catch (e) { toast(e.message, true); }
  };

  // ---------- оформление заказа
  routes.push([/^\/checkout$/, async () => {
    await refreshCart();
    const c = state.cart, u = state.user || {};
    if (!c.items.length) { go('/cart'); return; }
    const methods = state.cfg.payment_methods;
    setPage(`
      <h1>Оформление заказа</h1>
      <div class="cols">
        <form class="panel" data-form="checkout" novalidate>
          <h3>Контакты и доставка</h3>
          ${state.user ? '' : '<p class="muted small">Уже есть аккаунт? <a href="#/login?next=/checkout" style="text-decoration:underline">Войдите</a>, чтобы видеть историю заказов.</p>'}
          <div class="grid2">
            <div class="field"><label for="f-name">Имя</label><input id="f-name" type="text" name="name" value="${esc(u.name)}" autocomplete="name" required></div>
            <div class="field"><label for="f-phone">Телефон</label><input id="f-phone" type="tel" name="phone" value="${esc(u.phone)}" autocomplete="tel" placeholder="+998 90 123 45 67" required></div>
          </div>
          <div class="field"><label for="f-email">Email (необязательно)</label><input id="f-email" type="email" name="email" value="${esc(u.email)}" autocomplete="email"></div>
          <div class="field"><label for="f-addr">Адрес доставки</label><textarea id="f-addr" name="address" style="min-height:80px" autocomplete="street-address" required></textarea></div>
          <div class="field"><label for="f-note">Комментарий к заказу</label><input id="f-note" type="text" name="note"></div>
          <h3 style="margin-top:22px">Способ оплаты</h3>
          ${methods.includes('card') ? `<label class="radio"><input type="radio" name="payment_method" value="card" ${methods[0] === 'card' ? 'checked' : ''}><span>Банковской картой онлайн${state.cfg.demo_payments ? '<br><span class="muted small">Тестовый режим — деньги не списываются</span>' : ''}</span></label>` : ''}
          ${methods.includes('cod') ? `<label class="radio"><input type="radio" name="payment_method" value="cod" ${methods[0] === 'cod' ? 'checked' : ''}><span>Оплата при получении</span></label>` : ''}
          <p class="err" id="form-err"></p>
          <button class="btn block" type="submit">Подтвердить заказ</button>
        </form>
        <div class="panel summary">
          <h3>Ваш заказ</h3>
          ${c.items.map((i) => `<div class="row between small"><span>${esc(i.title)} × ${i.qty}</span><span>${money(i.line_total)}</span></div>`).join('')}
          <hr style="border:0;border-top:1px solid var(--line);margin:12px 0">
          <div class="row between total"><span>Итого</span><span>${money(c.total)}</span></div>
        </div>
      </div>`, 'Оформление заказа');
  }]);
  forms.checkout = async (f) => {
    const err = document.getElementById('form-err'), btn = f.querySelector('button[type=submit]');
    err.textContent = '';
    const body = { name: f.name.value, phone: f.phone.value, email: f.email.value, address: f.address.value, note: f.note.value,
      payment_method: (f.querySelector('input[name=payment_method]:checked') || {}).value };
    btnBusy(btn, true);
    try {
      const o = await api('POST', '/api/checkout', body);
      await refreshCart();
      go((o.status === 'awaiting_payment' ? '/pay/' : '/done/') + o.id + '?token=' + encodeURIComponent(o.token));
    } catch (e) { err.textContent = e.message; btnBusy(btn, false); }
  };

  // ---------- оплата картой
  routes.push([/^\/pay\/(\d+)$/, async ([id], p) => {
    const o = await api('GET', `/api/orders/${id}?token=${encodeURIComponent(p.token || '')}`);
    if (o.status !== 'awaiting_payment') { go(`/done/${id}?token=${encodeURIComponent(p.token || '')}`); return; }
    setPage(`
      <div class="narrow">
        <h1>Оплата заказа №${o.id}</h1>
        <div class="panel">
          <div class="row between total" style="margin-bottom:12px"><span>К оплате</span><span>${money(o.total)}</span></div>
          ${state.cfg.demo_payments ? '<div class="notice" style="margin-bottom:16px"><b>Тестовый режим.</b> Реальные деньги не списываются. Успешная оплата — карта 4242 4242 4242 4242, любой будущий срок и любой CVC. Отказ — 4000 0000 0000 0002.</div>' : ''}
          <form data-form="pay" data-id="${o.id}" data-token="${esc(p.token || '')}" novalidate>
            <div class="field"><label for="c-num">Номер карты</label><input id="c-num" class="card-input" type="text" name="number" inputmode="numeric" autocomplete="cc-number" placeholder="0000 0000 0000 0000" data-fmt="card" maxlength="23"></div>
            <div class="grid2">
              <div class="field"><label for="c-exp">Срок (ММ/ГГ)</label><input id="c-exp" type="text" name="exp" inputmode="numeric" autocomplete="cc-exp" placeholder="12/30" data-fmt="exp" maxlength="5"></div>
              <div class="field"><label for="c-cvc">CVC</label><input id="c-cvc" type="password" name="cvc" inputmode="numeric" autocomplete="cc-csc" placeholder="•••" maxlength="4"></div>
            </div>
            <p class="err" id="form-err"></p>
            <button class="btn block" type="submit">Оплатить ${money(o.total)}</button>
          </form>
        </div>
        <p class="muted small" style="margin-top:12px">Заказ резервируется на 30 минут. Если оплата не поступит, он будет отменён автоматически.</p>
      </div>`, 'Оплата');
  }]);
  forms.pay = async (f) => {
    const err = document.getElementById('form-err'), btn = f.querySelector('button[type=submit]');
    err.textContent = '';
    btnBusy(btn, true);
    try {
      await api('POST', `/api/orders/${f.dataset.id}/pay`, { token: f.dataset.token, card: { number: f.number.value, exp: f.exp.value, cvc: f.cvc.value } });
      go(`/done/${f.dataset.id}?token=${encodeURIComponent(f.dataset.token)}`);
    } catch (e) { err.textContent = e.message; btnBusy(btn, false); }
  };
  document.addEventListener('input', (e) => {
    const t = e.target;
    if (t.dataset && t.dataset.fmt === 'card') t.value = t.value.replace(/\D/g, '').slice(0, 19).replace(/(.{4})/g, '$1 ').trim();
    if (t.dataset && t.dataset.fmt === 'exp') {
      let v = t.value.replace(/\D/g, '').slice(0, 4);
      if (v.length > 2) v = v.slice(0, 2) + '/' + v.slice(2);
      t.value = v;
    }
  });

  // ---------- заказ оформлен / карточка заказа
  const orderItemsHtml = (o) => o.items.map((i) => `<div class="row between small"><span>${esc(i.title)} × ${i.qty}</span><span>${money(i.price * i.qty)}</span></div>`).join('');
  routes.push([/^\/done\/(\d+)$/, async ([id], p) => {
    const o = await api('GET', `/api/orders/${id}?token=${encodeURIComponent(p.token || '')}`);
    const ok = o.status !== 'cancelled';
    setPage(`
      <div class="narrow">
        <div class="panel stack">
          <h1>${ok ? 'Спасибо за заказ!' : 'Заказ отменён'}</h1>
          <p>Заказ <b>№${o.id}</b> от ${fmtDate(o.created_at)} — ${statusBadge(o.status)}</p>
          <p class="muted">${esc(PAY[o.payment_status] || o.payment_status)}${o.payment_status === 'cod' ? ': оплатите курьеру при получении.' : ''}</p>
          <div>${orderItemsHtml(o)}<hr style="border:0;border-top:1px solid var(--line);margin:10px 0"><div class="row between total"><span>Итого</span><span>${money(o.total)}</span></div></div>
          <div class="small muted">Доставка: ${esc(o.address)}<br>Получатель: ${esc(o.name)}, ${esc(o.phone)}</div>
          ${o.status === 'awaiting_payment' ? `<a class="btn" href="#/pay/${o.id}?token=${encodeURIComponent(p.token || '')}">Перейти к оплате</a>` : ''}
          <a class="btn ghost" href="#/">Продолжить покупки</a>
        </div>
      </div>`, 'Заказ №' + o.id);
  }]);

  routes.push([/^\/orders$/, async () => {
    if (!state.user) { const e = new Error('auth'); e.status = 401; throw e; }
    const r = await api('GET', '/api/orders');
    setPage(`<h1>Мои заказы</h1>${r.items.length ? r.items.map((o) => `
      <div class="order">
        <div class="row between"><b>Заказ №${o.id}</b>${statusBadge(o.status)}</div>
        <div class="muted small" style="margin:4px 0 10px">${fmtDate(o.created_at)} · ${esc(PAY[o.payment_status] || o.payment_status)}</div>
        ${orderItemsHtml(o)}
        <div class="row between total" style="margin-top:8px"><span>Итого</span><span>${money(o.total)}</span></div>
      </div>`).join('') : '<div class="empty"><p>Заказов пока нет.</p><a class="btn" href="#/">В каталог</a></div>'}`, 'Мои заказы');
  }]);

  // ---------- вход и регистрация
  const authForm = (kind, next) => `
    <div class="narrow"><div class="panel">
      <h1>${kind === 'login' ? 'Вход' : 'Регистрация'}</h1>
      <form data-form="${kind}" data-next="${esc(next || '/')}" novalidate>
        ${kind === 'register' ? `<div class="field"><label for="a-name">Имя</label><input id="a-name" type="text" name="name" autocomplete="name"></div>
          <div class="field"><label for="a-phone">Телефон</label><input id="a-phone" type="tel" name="phone" autocomplete="tel"></div>` : ''}
        <div class="field"><label for="a-email">Email</label><input id="a-email" type="email" name="email" autocomplete="email"></div>
        <div class="field"><label for="a-pass">Пароль${kind === 'register' ? ' (не короче 8 символов)' : ''}</label><input id="a-pass" type="password" name="password" autocomplete="${kind === 'login' ? 'current-password' : 'new-password'}"></div>
        <p class="err" id="form-err"></p>
        <button class="btn block" type="submit">${kind === 'login' ? 'Войти' : 'Создать аккаунт'}</button>
      </form>
      <p class="muted small" style="margin-top:14px">${kind === 'login'
        ? `Нет аккаунта? <a style="text-decoration:underline" href="#/register${hashQuery({ next })}">Зарегистрируйтесь</a>`
        : `Уже есть аккаунт? <a style="text-decoration:underline" href="#/login${hashQuery({ next })}">Войдите</a>`}</p>
    </div></div>`;
  routes.push([/^\/login$/, async (_, p) => setPage(authForm('login', p.next), 'Вход')]);
  routes.push([/^\/register$/, async (_, p) => setPage(authForm('register', p.next), 'Регистрация')]);
  async function submitAuth(f, kind) {
    const err = document.getElementById('form-err'), btn = f.querySelector('button[type=submit]');
    err.textContent = '';
    const body = { email: f.email.value, password: f.password.value };
    if (kind === 'register') { body.name = f.name.value; body.phone = f.phone.value; }
    btnBusy(btn, true);
    try {
      const r = await api('POST', '/api/' + kind, body);
      state.user = r.user; state.cart = r.cart;
      renderHeader();
      const next = f.dataset.next || '/';
      go(next.startsWith('/') ? next : '/');
    } catch (e) { err.textContent = e.message; btnBusy(btn, false); }
  }
  forms.login = (f) => submitAuth(f, 'login');
  forms.register = (f) => submitAuth(f, 'register');
  actions.logout = async () => {
    try { await api('POST', '/api/logout'); } catch (_) { /* ignore */ }
    state.user = null; state.cart = { items: [], total: 0, count: 0 };
    renderHeader(); go('/'); toast('Вы вышли из аккаунта');
  };

  // ---------- делегирование событий
  document.addEventListener('click', (e) => {
    const el = e.target.closest('[data-act]');
    if (el && actions[el.dataset.act]) { e.preventDefault(); actions[el.dataset.act](el, e); }
  });
  document.addEventListener('submit', (e) => {
    const f = e.target.closest('form[data-form]');
    if (f && forms[f.dataset.form]) { e.preventDefault(); forms[f.dataset.form](f, e); }
  });
  document.addEventListener('change', (e) => {
    const el = e.target.closest('[data-change]');
    if (el && changes[el.dataset.change]) changes[el.dataset.change](el, e);
  });
  window.addEventListener('hashchange', route);

  // ---------- публичный интерфейс для admin.js и запуск
  window.Shop = { state, api, esc, money, toast, fmtDate, go, setPage, imgTag, statusBadge, btnBusy, route, routes, actions, forms, changes, STATUS, PAY, hashQuery };

  document.addEventListener('DOMContentLoaded', async () => {
    try {
      const b = await api('GET', '/api/bootstrap');
      state.cfg = b.config; state.user = b.user; state.cart = b.cart;
    } catch (e) {
      $app.innerHTML = `<div class="empty"><h2>Магазин недоступен</h2><p>${esc(e.message)}</p></div>`;
      return;
    }
    renderHeader();
    route();
  });
})();
