// Интерфейс без сборки и зависимостей: один файл, fetch к API.
const $ = (s) => document.querySelector(s);
const $$ = (s) => [...document.querySelectorAll(s)];

const COLORS = { cogs: 'var(--cogs)', commission: 'var(--commission)', logistics: 'var(--logistics)',
  ads: 'var(--ads)', other: 'var(--other)', profit: 'var(--profit)' };
const NAMES = { cogs: 'Себестоимость', commission: 'Комиссия', logistics: 'Логистика', ads: 'Реклама',
  other: 'Прочее', profit: 'Прибыль' };
const EXP_NAMES = { commission: 'Комиссия', logistics: 'Логистика', ads: 'Реклама' };

const state = { meta: null, data: null, from: null, to: null };

// ---------- утилиты ----------
const money = (v) => (v ?? 0).toLocaleString('ru-RU', { maximumFractionDigits: 2 }) + ' ₽';
const pct = (v) => (v ?? 0).toLocaleString('ru-RU', { maximumFractionDigits: 1 }) + '%';
const d = (iso) => iso ? iso.split('-').reverse().join('.') : '';
const sign = (v) => v < 0 ? 'neg' : 'pos';
const mpTag = (name) => `<span class="tag ${name === 'Ozon' ? 'ozon' : 'wb'}">${name}</span>`;
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

async function api(path, opts = {}) {
  const r = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...opts });
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const det = body.detail;
    throw new Error(Array.isArray(det) ? det.map((x) => x.msg).join('; ') : det || r.statusText);
  }
  return body;
}
const q = () => `date_from=${state.from}&date_to=${state.to}`;

function toast(msg, err = false) {
  const t = $('#toast');
  t.textContent = msg; t.className = 'toast' + (err ? ' err' : '');
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.add('hidden'), 3500);
}

function table(cols, rows, opts = {}) {
  if (!rows.length) return `<p class="muted">Нет данных за период.</p>`;
  const th = cols.map((c) => `<th class="${c.n ? 'n' : ''}">${c.t}</th>`).join('');
  const tr = rows.map((r, i) => {
    const cls = [opts.click ? 'click' : '', r._cls || ''].join(' ');
    return `<tr class="${cls}" data-i="${i}">${cols.map((c) => `<td class="${c.n ? 'n' : ''}">${c.f ? c.f(r) : esc(r[c.k])}</td>`).join('')}</tr>`;
  }).join('');
  return `<table><thead><tr>${th}</tr></thead><tbody>${tr}</tbody></table>`;
}

// ---------- загрузка ----------
async function load() {
  state.data = await api(`/api/dashboard?${q()}`);
  renderSummary(); renderMatrix(); renderStock();
  if (!$('#tab-ops').classList.contains('hidden')) renderOps();
  if (!$('#tab-integrations').classList.contains('hidden')) renderIntegrations();
}

async function init() {
  state.meta = await api('/api/meta');
  setPreset('all', false);
  await load();
}

function setPreset(p, reload = true) {
  const { min, max } = state.meta.period;
  const last = new Date(max);
  if (p === 'all') { state.from = min; state.to = max; }
  if (p === 'month') { state.from = max.slice(0, 8) + '01'; state.to = max; }
  if (p === 'week') { const f = new Date(last); f.setDate(f.getDate() - 6); state.from = f.toISOString().slice(0, 10); state.to = max; }
  $('#from').value = state.from; $('#to').value = state.to;
  $$('.presets button').forEach((b) => b.classList.toggle('on', b.dataset.preset === p));
  if (reload) load();
}

// ---------- сводка ----------
function renderSummary() {
  const k = state.data.kpi;
  const cards = [
    { id: 'profit', label: 'Прибыль', value: money(k.profit), sub: `${k.sales_count} продаж за период`, main: true },
    { id: 'revenue', label: 'Выручка', value: money(k.revenue), sub: 'за вычетом возвратов' },
    { id: 'cogs', label: 'Себестоимость', value: money(k.cogs), sub: 'по FIFO' },
    { id: 'expenses', label: 'Расходы площадок', value: money(k.expenses), sub: 'комиссия, логистика, реклама' },
    { id: 'margin', label: 'Маржинальность', value: pct(k.margin_pct), sub: 'прибыль / выручка' },
    { id: 'stock', label: 'Деньги в остатках', value: money(k.stock_value), sub: `${k.stock_qty} шт. на ${d(state.to)}` },
  ];
  $('#kpis').innerHTML = cards.map((c) => `
    <div class="kpi ${c.main ? 'main' : ''} ${c.main && k.profit < 0 ? 'neg' : ''}" data-kpi="${c.id}">
      <span class="more">из чего сложилось →</span>
      <div class="label">${c.label}</div><div class="value">${c.value}</div><div class="sub">${c.sub}</div>
    </div>`).join('');
  $$('.kpi[data-kpi]').forEach((el) => el.onclick = () => drillKpi(el.dataset.kpi));

  $('#insights').innerHTML = state.data.insights.map((s) => `<li>${esc(s)}</li>`).join('');
  $('#split-total').innerHTML = splitBar(k, true);
  $('#legend').innerHTML = Object.keys(NAMES).filter((x) => x !== 'other' || k.other)
    .map((x) => `<div class="leg-row"><span><i style="background:${COLORS[x]}"></i>${NAMES[x]}</span>
      <b class="${x === 'profit' ? sign(k.profit) : ''}">${money(k[x])}</b>
      <span class="muted">${k.revenue ? pct(100 * k[x] / k.revenue) : '-'}</span></div>`).join('');

  const rows = (list, kind) => list.map((r) => `
    <div class="bar-row" data-kind="${kind}" data-name="${esc(r.name)}">
      <div class="name">${esc(r.name)}<small>выручка ${money(r.revenue)}</small></div>
      ${splitBar(r)}
      <div class="num ${sign(r.profit)}">${money(r.profit)}<small>маржа ${pct(r.margin_pct)}</small></div>
    </div>`).join('') || '<p class="muted">Нет продаж за период.</p>';
  $('#by-product').innerHTML = rows(state.data.by_product, 'product');
  $('#by-mp').innerHTML = rows(state.data.by_marketplace, 'marketplace');
  $$('.bar-row').forEach((el) => el.onclick = () => drillSales(el.dataset.kind, el.dataset.name));

  // теплокарта расходов: площадка × товар × статья
  const lines = state.data.matrix;
  const max = Math.max(1, ...lines.flatMap((l) => [l.commission, l.logistics, l.ads]));
  const heat = (v) => `<span style="display:inline-block;min-width:80px;padding:3px 8px;border-radius:6px;background:rgba(245,158,11,${0.08 + 0.6 * v / max})">${money(v)}</span>`;
  $('#expense-heat').innerHTML = table([
    { t: 'Площадка', f: (r) => mpTag(r.marketplace) }, { t: 'Товар', k: 'product' },
    { t: 'Комиссия', n: 1, f: (r) => heat(r.commission) }, { t: 'Логистика', n: 1, f: (r) => heat(r.logistics) },
    { t: 'Реклама', n: 1, f: (r) => heat(r.ads) }, { t: 'Всего', n: 1, f: (r) => money(r.expenses) },
    { t: '% от выручки', n: 1, f: (r) => r.revenue ? pct(100 * r.expenses / r.revenue) : '-' },
  ], [...lines].sort((a, b) => b.expenses - a.expenses));
}

function splitBar(r, labels = false) {
  if (!r.revenue) return '<div class="split"></div>';
  const parts = ['cogs', 'commission', 'logistics', 'ads', 'other', 'profit'];
  return `<div class="split">${parts.map((p) => {
    const v = Math.max(0, r[p]); const w = 100 * v / r.revenue;
    if (w <= 0) return '';
    return `<div style="width:${w}%;background:${COLORS[p]}" title="${NAMES[p]}: ${money(r[p])} (${pct(w)})">${labels && w > 7 ? Math.round(w) + ' ₽' : ''}</div>`;
  }).join('')}</div>`;
}

// ---------- матрица ----------
function renderMatrix() {
  const lines = state.data.matrix;
  const k = state.data.kpi;
  const rows = [...lines, { product: 'Итого', marketplace: '', ...k, _cls: 'total' }];
  $('#matrix').innerHTML = table([
    { t: 'Товар', k: 'product' }, { t: 'Площадка', f: (r) => r.marketplace ? mpTag(r.marketplace) : '' },
    { t: 'Выручка', n: 1, f: (r) => money(r.revenue) }, { t: 'Себестоимость', n: 1, f: (r) => money(r.cogs) },
    { t: 'Комиссия', n: 1, f: (r) => money(r.commission) }, { t: 'Логистика', n: 1, f: (r) => money(r.logistics) },
    { t: 'Реклама', n: 1, f: (r) => money(r.ads) },
    { t: 'Прибыль', n: 1, f: (r) => `<span class="${sign(r.profit)}">${money(r.profit)}</span>` },
    { t: 'Маржа', n: 1, f: (r) => pct(r.margin_pct) },
  ], rows, { click: true });
  $$('#matrix tr.click').forEach((tr) => tr.onclick = () => {
    const r = rows[tr.dataset.i];
    if (r._cls) return drillKpi('profit');
    const pid = state.meta.products.find((p) => p.name === r.product)?.id;
    const mid = state.meta.marketplaces.find((m) => m.name === r.marketplace)?.id;
    openSalesDrawer(`${r.product} на ${r.marketplace}`, { product_id: pid, marketplace_id: mid }, 'profit');
  });
}

// ---------- остатки ----------
function renderStock() {
  const s = state.data.stock;
  $('#stock-kpis').innerHTML = [
    ['Стоимость остатков', money(s.total_value)], ['Штук на складе', s.total_qty],
    ['Товаров с остатком', s.by_product.length],
  ].map(([l, v]) => `<div class="kpi"><div class="label">${l}</div><div class="value">${v}</div><div class="sub">на ${d(state.to)}</div></div>`).join('');
  $('#stock-lots').innerHTML = stockTable(s);
}

function stockTable(s) {
  const total = s.lots.length ? [{ product: 'Итого', qty_left: s.total_qty, value: s.total_value, _cls: 'total' }] : [];
  const t = (fn) => (r) => r._cls ? '' : fn(r);
  return table([
    { t: 'Товар', k: 'product' },
    { t: 'Партия', f: t((r) => `${r.lot_kind === 'return' ? 'возврат' : 'поступление'} #${r.lot_id}`) },
    { t: 'Дата', f: t((r) => d(r.date)) }, { t: 'Пришло', n: 1, f: t((r) => r.qty_in) },
    { t: 'Осталось', n: 1, k: 'qty_left' },
    { t: 'Цена закупки', n: 1, f: t((r) => money(r.unit_cost)) }, { t: 'Стоимость', n: 1, f: (r) => money(r.value) },
  ], [...s.lots, ...total]);
}

// ---------- детализация ----------
function openDrawer(title, html) {
  $('#drawer-title').textContent = title;
  $('#drawer-body').innerHTML = html;
  $('#drawer').classList.remove('hidden'); $('#shade').classList.remove('hidden');
}
function closeDrawer() { $('#drawer').classList.add('hidden'); $('#shade').classList.add('hidden'); }

function drillKpi(kind) {
  const k = state.data.kpi;
  if (kind === 'stock') {
    return openDrawer(`Деньги в остатках на ${d(state.to)}`,
      `<div class="formula">Остаток партии × цена закупки этой партии (FIFO: старые партии списываются первыми)\n= <b>${money(k.stock_value)}</b></div>` + stockTable(state.data.stock));
  }
  const title = { profit: 'Прибыль', revenue: 'Выручка', cogs: 'Себестоимость по FIFO', expenses: 'Расходы площадок', margin: 'Маржинальность' }[kind];
  openSalesDrawer(`${title} за ${d(state.from)} - ${d(state.to)}`, {}, kind);
}

async function drillSales(kind, name) {
  const p = kind === 'product' ? state.meta.products.find((x) => x.name === name) : null;
  const m = kind === 'marketplace' ? state.meta.marketplaces.find((x) => x.name === name) : null;
  openSalesDrawer(name, { product_id: p?.id, marketplace_id: m?.id }, 'profit');
}

async function openSalesDrawer(title, filter, focus) {
  const params = new URLSearchParams({ date_from: state.from, date_to: state.to });
  Object.entries(filter).forEach(([k, v]) => v && params.set(k, v));
  const [sales, rets] = await Promise.all([api(`/api/sales?${params}`), api(`/api/returns?${q()}`)]);
  const s = sales.reduce((a, x) => ({ revenue: a.revenue + x.revenue, cogs: a.cogs + x.cogs, expenses: a.expenses + x.expenses, profit: a.profit + x.profit }),
    { revenue: 0, cogs: 0, expenses: 0, profit: 0 });
  const relRets = rets.filter((r) => sales.some((x) => x.id === r.sale_id) || (!filter.product_id && !filter.marketplace_id));
  const rRev = relRets.reduce((a, r) => a + r.revenue, 0), rCogs = relRets.reduce((a, r) => a + r.cogs, 0);
  const f = {
    revenue: `Σ (кол-во × цена) по продажам${relRets.length ? ' − возвраты' : ''}\n= ${money(s.revenue)}${relRets.length ? ` − ${money(-rRev)}` : ''} = <b>${money(s.revenue + rRev)}</b>`,
    cogs: `Σ (списано из партии × цена партии) по каждой продаже${relRets.length ? ' − себестоимость возвратов' : ''}\n= <b>${money(s.cogs + rCogs)}</b>`,
    expenses: `Σ комиссия + логистика + реклама по продажам\n= <b>${money(s.expenses)}</b>`,
    profit: `Выручка − Себестоимость − Расходы\n= ${money(s.revenue + rRev)} − ${money(s.cogs + rCogs)} − ${money(s.expenses)} = <b>${money(s.profit + rRev - rCogs)}</b>`,
    margin: `Прибыль / Выручка\n= ${money(s.profit + rRev - rCogs)} / ${money(s.revenue + rRev)} = <b>${pct((s.revenue + rRev) ? 100 * (s.profit + rRev - rCogs) / (s.revenue + rRev) : 0)}</b>`,
  }[focus];
  let html = `<div class="formula">${f}</div>`;
  html += `<p class="muted">Продажи, из которых сложился показатель. У каждой - списанные партии и расходы:</p>`;
  html += sales.map(saleCard).join('') || '<p class="muted">Продаж нет.</p>';
  if (relRets.length) {
    html += `<h4>Возвраты за период</h4>` + table([
      { t: 'Дата', f: (r) => d(r.date) }, { t: 'Продажа', f: (r) => '#' + r.sale_id }, { t: 'Товар', k: 'product' },
      { t: 'Шт.', n: 1, k: 'qty' }, { t: 'Выручка', n: 1, f: (r) => money(r.revenue) }, { t: 'Себестоимость', n: 1, f: (r) => money(r.cogs) },
    ], relRets);
  }
  openDrawer(title, html);
}

function saleCard(x) {
  const lots = x.allocations.map((a) => `${a.qty} шт. × ${money(a.unit_cost)} (${a.lot_kind === 'return' ? 'возврат' : 'партия'} от ${d(a.lot_date)})`).join(' + ');
  const exps = x.expense_items.map((e) => `${EXP_NAMES[e.type] || e.type} ${money(e.amount)}`).join(', ') || 'нет';
  return `<div class="card" style="box-shadow:none;border:1px solid var(--line)">
    <b>Продажа #${x.id}</b> · ${d(x.date)} · ${mpTag(x.marketplace)} · ${esc(x.product)} · ${x.qty} шт. × ${money(x.unit_price)}
    ${x.external_id ? `<span class="tag api" title="Загружено из API площадки">${esc(x.external_id)}</span>` : ''}
    <div class="formula">${'Выручка'.padEnd(14)}${money(x.revenue)}
${'Себестоимость'.padEnd(14)}${money(x.cogs)} = ${lots}
${'Расходы'.padEnd(14)}${money(x.expenses)} = ${exps}
${'Прибыль'.padEnd(14)}<b>${money(x.profit)}</b>${x.revenue ? ` (маржа ${pct(100 * x.profit / x.revenue)})` : ''}</div></div>`;
}

// ---------- операции ----------
async function renderOps() {
  const [sales, receipts, rets, exps] = await Promise.all([
    api(`/api/sales?${q()}`), api(`/api/receipts?${q()}`), api(`/api/returns?${q()}`), api(`/api/expenses?${q()}`)]);
  const del = (kind, id) => `<button class="del" title="Удалить" data-del="${kind}/${id}">×</button>`;
  $('#ops-sales').innerHTML = table([
    { t: '#', k: 'id' }, { t: 'Дата', f: (r) => d(r.date) }, { t: 'Площадка', f: (r) => mpTag(r.marketplace) },
    { t: 'Товар', k: 'product' }, { t: 'Шт.', n: 1, k: 'qty' }, { t: 'Цена', n: 1, f: (r) => money(r.unit_price) },
    { t: 'Выручка', n: 1, f: (r) => money(r.revenue) }, { t: 'Себест. FIFO', n: 1, f: (r) => money(r.cogs) },
    { t: 'Расходы', n: 1, f: (r) => money(r.expenses) },
    { t: 'Прибыль', n: 1, f: (r) => `<span class="${sign(r.profit)}">${money(r.profit)}</span>` },
    { t: 'Источник', f: (r) => r.source === 'api' ? '<span class="tag api">API</span>' : '<span class="tag">вручную</span>' },
    { t: '', f: (r) => del('sales', r.id) },
  ], sales, { click: true });
  $$('#ops-sales tr.click').forEach((tr) => tr.onclick = (e) => {
    if (e.target.closest('[data-del]')) return;
    const next = tr.nextElementSibling;
    if (next?.classList.contains('detail-row')) return next.remove();
    tr.insertAdjacentHTML('afterend', `<tr class="detail-row"><td colspan="12">${saleCard(sales[tr.dataset.i])}</td></tr>`);
  });
  $('#ops-receipts').innerHTML = table([
    { t: '#', k: 'id' }, { t: 'Дата', f: (r) => d(r.date) }, { t: 'Товар', k: 'product' }, { t: 'Шт.', n: 1, k: 'qty' },
    { t: 'Цена', n: 1, f: (r) => money(r.unit_cost) }, { t: 'Сумма', n: 1, f: (r) => money(r.total) },
    { t: 'Списано / осталось', n: 1, f: (r) => `${r.used} / ${r.left}` }, { t: '', f: (r) => del('receipts', r.id) },
  ], receipts);
  $('#ops-returns').innerHTML = table([
    { t: '#', k: 'id' }, { t: 'Дата', f: (r) => d(r.date) }, { t: 'Продажа', f: (r) => '#' + r.sale_id },
    { t: 'Товар', k: 'product' }, { t: 'Шт.', n: 1, k: 'qty' }, { t: 'Выручка', n: 1, f: (r) => money(r.revenue) },
    { t: '', f: (r) => del('returns', r.id) },
  ], rets);
  $('#ops-expenses').innerHTML = table([
    { t: '#', k: 'id' }, { t: 'Дата', f: (r) => d(r.date) }, { t: 'Площадка', f: (r) => mpTag(r.marketplace) },
    { t: 'Товар', k: 'product' }, { t: 'Статья', f: (r) => EXP_NAMES[r.type] || r.type },
    { t: 'Сумма', n: 1, f: (r) => money(r.amount) }, { t: 'К продаже', f: (r) => r.sale_id ? '#' + r.sale_id : '-' },
    { t: '', f: (r) => del('expenses', r.id) },
  ], exps);
  $$('[data-del]').forEach((b) => b.onclick = async (e) => {
    e.stopPropagation();
    if (!confirm('Удалить запись? Показатели пересчитаются.')) return;
    try { await api('/api/' + b.dataset.del, { method: 'DELETE' }); toast('Удалено, показатели пересчитаны'); await refreshAll(); }
    catch (err) { toast(err.message, true); }
  });
}

// ---------- интеграции ----------
async function renderIntegrations() {
  state.meta = await api('/api/meta');
  $('#imports').innerHTML = table([
    { t: '#', k: 'id' }, { t: 'Когда', k: 'started_at' }, { t: 'Площадка', f: (r) => mpTag(r.marketplace) },
    { t: 'Период', f: (r) => `${d(r.period_from)} - ${d(r.period_to)}` }, { t: 'Получено', n: 1, k: 'rows_received' },
    { t: 'Новых', n: 1, k: 'rows_inserted' }, { t: 'Обновлено', n: 1, k: 'rows_updated' }, { t: 'Статус', k: 'status' },
  ], state.meta.imports);
}

// ---------- формы ----------
function opt(list) { return list.map((x) => `<option value="${x.id}">${esc(x.name)}</option>`).join(''); }
const field = (label, html) => `<div class="field"><label>${label}</label>${html}</div>`;

async function openForm(kind) {
  const today = state.to;
  let title, fields;
  if (kind === 'receipt') {
    title = 'Новое поступление';
    fields = field('Дата', `<input type="date" name="date" value="${today}" required>`) +
      field('Товар', `<select name="product_id">${opt(state.meta.products)}</select>`) +
      `<div class="fields3">${field('Количество', '<input type="number" name="qty" min="1" value="1" required>')}
       ${field('Цена закупки, ₽', '<input type="number" name="unit_cost" min="0" step="0.01" required>')}</div>`;
  } else if (kind === 'sale') {
    title = 'Новая продажа';
    fields = field('Дата', `<input type="date" name="date" value="${today}" required>`) +
      field('Площадка', `<select name="marketplace_id">${opt(state.meta.marketplaces)}</select>`) +
      field('Товар', `<select name="product_id">${opt(state.meta.products)}</select>`) +
      `<div class="fields3">${field('Количество', '<input type="number" name="qty" min="1" value="1" required>')}
       ${field('Цена за ед., ₽', '<input type="number" name="unit_price" min="0" step="0.01" required>')}</div>` +
      `<div class="fields3">${field('Комиссия, ₽', '<input type="number" name="commission" min="0" step="0.01" value="0">')}
       ${field('Логистика, ₽', '<input type="number" name="logistics" min="0" step="0.01" value="0">')}
       ${field('Реклама, ₽', '<input type="number" name="ads" min="0" step="0.01" value="0">')}</div>`;
  } else {
    title = 'Возврат';
    const sales = await api('/api/sales');
    if (!sales.length) return toast('Нет продаж для возврата', true);
    fields = field('Дата', `<input type="date" name="date" value="${today}" required>`) +
      field('Продажа', `<select name="sale_id">${sales.map((s) => `<option value="${s.id}">#${s.id} · ${d(s.date)} · ${s.marketplace} · ${esc(s.product)} · ${s.qty} шт.</option>`).join('')}</select>`) +
      field('Количество', '<input type="number" name="qty" min="1" value="1" required>');
  }
  $('#dlg-title').textContent = title;
  $('#dlg-fields').innerHTML = fields;
  $('#dlg-err').textContent = '';
  const dlg = $('#dlg');
  dlg.dataset.kind = kind;
  dlg.showModal();
}

$('#dlg-form').addEventListener('submit', async (e) => {
  if (e.submitter?.value !== 'ok') return;
  e.preventDefault();
  const kind = $('#dlg').dataset.kind;
  const fd = Object.fromEntries(new FormData(e.target));
  for (const k of Object.keys(fd)) if (k !== 'date') fd[k] = Number(fd[k]);
  const url = { receipt: '/api/receipts', sale: '/api/sales', return: '/api/returns' }[kind];
  try {
    await api(url, { method: 'POST', body: JSON.stringify(fd) });
    $('#dlg').close();
    // расширяем период, если операция за его пределами
    if (fd.date < state.from) state.from = fd.date;
    if (fd.date > state.to) state.to = fd.date;
    $('#from').value = state.from; $('#to').value = state.to;
    toast('Сохранено, показатели пересчитаны');
    await refreshAll();
  } catch (err) { $('#dlg-err').textContent = err.message; }
});

async function refreshAll() { state.meta = await api('/api/meta'); await load(); if (!$('#tab-ops').classList.contains('hidden')) await renderOps(); }

// ---------- события ----------
$$('.tab').forEach((t) => t.onclick = () => {
  $$('.tab').forEach((x) => x.classList.toggle('active', x === t));
  $$('.tab-body').forEach((b) => b.classList.toggle('hidden', b.id !== 'tab-' + t.dataset.tab));
  if (t.dataset.tab === 'ops') renderOps();
  if (t.dataset.tab === 'integrations') renderIntegrations();
});
$$('.presets button').forEach((b) => b.onclick = () => setPreset(b.dataset.preset));
['#from', '#to'].forEach((s) => $(s).onchange = () => {
  state.from = $('#from').value; state.to = $('#to').value;
  $$('.presets button').forEach((b) => b.classList.remove('on'));
  load();
});
$$('[data-form]').forEach((b) => b.onclick = () => openForm(b.dataset.form));
$('#drawer-close').onclick = closeDrawer; $('#shade').onclick = closeDrawer;
document.addEventListener('keydown', (e) => e.key === 'Escape' && closeDrawer());
$$('[data-import]').forEach((b) => b.onclick = async () => {
  try {
    const r = await api('/api/import/' + b.dataset.import, { method: 'POST' });
    $('#import-result').innerHTML = `<p>Получено строк: <b>${r.received}</b> · новых: <b>${r.inserted}</b> · обновлено: <b>${r.updated}</b> · без изменений: <b>${r.unchanged}</b></p>`;
    await refreshAll(); renderIntegrations();
  } catch (err) { toast(err.message, true); }
});
$('#reset').onclick = async () => {
  if (!confirm('Вернуть базу к тестовым данным из задания? Все добавленные операции пропадут.')) return;
  await api('/api/reset', { method: 'POST' });
  state.meta = await api('/api/meta'); setPreset('all', false); await load(); renderIntegrations();
  toast('База сброшена к данным задания');
};

init().catch((e) => toast('Ошибка загрузки: ' + e.message, true));
