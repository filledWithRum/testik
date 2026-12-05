'use strict';

const byId = id => document.getElementById(id);
const number = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 3});
const amount = value => value == null ? '—' : number.format(value);
const tonnes = kg => `${amount(kg / 1000)} т`;
const rubles = rub => `${amount(rub)} ₽`;
const formatDate = value => value ? value.split('-').reverse().join('.') : '—';
const shortDate = value => value ? formatDate(value).slice(0, 5) : '—';
const escapeText = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[char]);
const series = {
  stage_cm: 'Гидропост Усть-Куйга',
  kuyga_severny_cm: 'Усть-Куйга — Северный',
  severny_nizhneyansk_cm: 'Северный — Нижнеянск'
};
const iceNames = {
  spring_drift: 'Начало ледохода',
  ice_free: 'Очищение ото льда',
  first_ice: 'Первые осенние ледовые явления',
  freeze_up: 'Устойчивый ледостав'
};
const places = {ust_kuyga: 'Усть-Куйга', nizhneyansk: 'Нижнеянск', yakutsk: 'Якутск', batagay: 'Батагай'};
const modes = {water: 'Вода', air: 'Авиация', winter: 'Зимник', rail: 'Ж/д', road: 'Авто'};

let input = null;
let report = null;
let currentRequest = null;

function table(label, columns, rows) {
  return `<div class="plan-table-wrap" tabindex="0" role="region" aria-label="${escapeText(label)}">
    <table class="plan-table"><thead><tr>${columns.map(column => `<th scope="col">${escapeText(column)}</th>`).join('')}</tr></thead>
    <tbody>${rows.map(([head, ...cells]) => `<tr><th scope="row">${head}</th>${cells.map(cell => `<td>${cell}</td>`).join('')}</tr>`).join('')}</tbody></table>
  </div>`;
}

function renderSummary(data) {
  const atRisk = data.shipments.reduce((sum, row) => sum + row.at_risk_kg, 0);
  const kpis = [
    ['Осталось доставить', tonnes(data.proposed.to_deliver_kg)],
    ['Под риском в исходном плане', tonnes(atRisk)],
    ['Предложено доставить в договорный срок', tonnes(data.proposed.on_time_kg)],
    ['Полные расходы остатка плана', rubles(data.proposed.cost_rub)]
  ];
  const options = data.demo_options;
  byId('planning-summary').innerHTML = `<p class="planning-alert">
    <strong>${escapeText(data.name)} · ${formatDate(data.forecast.as_of)}</strong><br>
    ${data.data_status === 'synthetic'
      ? 'Партии, ресурсы и цены заданы для сценария. Встроенный пример использует открытые наблюдения по воде и исторические данные по льду.'
      : 'Открытые входные данные. Доступность транспорта и ограничения проверяются для каждого рейса.'}
    ${options ? `<br><strong>В расчёте:</strong> ${options.allow_air ? 'авиация доступна' : 'авиация отключена'} · перевалка до ${tonnes(options.lightering_kg)}.` : ''}
    <br>Результат — предложение для согласования; решение принимает человек.</p>
    <div class="planning-kpis">${kpis.map(([label, value]) => `<div class="planning-kpi"><span>${label}</span><strong>${value}</strong></div>`).join('')}</div>`;
}

function renderVerdict(data) {
  const root = byId('planning-verdict');
  if (!data.comparison) {
    const result = data.proposed;
    root.innerHTML = `<div class="verdict-head"><div>
        <span class="eyebrow">Короткий ответ</span>
        <h2>${tonnes(result.on_time_kg)} в срок</h2>
      </div></div>
      <p class="verdict-lead">Без рейса — ${tonnes(result.unassigned_kg)}, авиацией — ${tonnes(result.air_kg)},
      расходы — ${rubles(result.cost_rub)}. Это расчёт для загруженного плана; решение принимает человек.</p>`;
    return;
  }
  const base = data.comparison.base;
  const cautious = data.comparison.cautious;
  const alternative = data.policy === 'base' ? 'cautious' : 'base';
  const alternativeLabel = alternative === 'base' ? 'базовую' : 'осторожную';
  const biases = Object.values(data.retrospective?.forecast_check?.mae_cm || {})
    .map(row => row.bias).filter(Number.isFinite);
  const maxBias = biases.length ? Math.max(...biases) : null;
  const risk = maxBias != null && maxBias > 0
    ? `она опирается на нижнюю границу интервала, тогда как точечный прогноз на этой проверке завышал глубину до +${amount(maxBias)} см`
    : 'она опирается на нижнюю границу интервала вместо точки';
  root.innerHTML = `<div class="verdict-head"><div>
      <span class="eyebrow">Короткий ответ</span>
      <h2>Базовая дешевле, осторожная — консервативнее</h2>
      <p class="verdict-lead">Если важнее стоимость и объём — выбирайте базовую. Если важнее гарантия
      прохода по глубине — осторожную: ${risk}.</p>
    </div></div>
    <div class="verdict-options">
      <article class="verdict-option" data-tone="base">
        <div class="verdict-option-head"><h3>Базовая</h3><span class="verdict-tag">дешевле</span></div>
        <small>Точечный прогноз</small>
        <strong class="verdict-value">${tonnes(base.on_time_kg)} <span>в срок</span></strong>
        <dl class="verdict-stats">
          <div><dt>Расходы</dt><dd>${rubles(base.cost_rub)}</dd></div>
          <div><dt>Авиация</dt><dd>${tonnes(base.air_kg)}</dd></div>
          <div><dt>Без рейса</dt><dd>${tonnes(base.unassigned_kg)}</dd></div>
        </dl>
      </article>
      <article class="verdict-option" data-tone="cautious">
        <div class="verdict-option-head"><h3>Осторожная</h3><span class="verdict-tag">нижняя граница</span></div>
        <small>Проверка по худшему краю интервала</small>
        <strong class="verdict-value">${tonnes(cautious.on_time_kg)} <span>в срок</span></strong>
        <dl class="verdict-stats">
          <div><dt>Расходы</dt><dd>${rubles(cautious.cost_rub)}</dd></div>
          <div><dt>Авиация</dt><dd>${tonnes(cautious.air_kg)}</dd></div>
          <div><dt>Без рейса</dt><dd>${tonnes(cautious.unassigned_kg)}</dd></div>
        </dl>
      </article>
    </div>
    <p class="verdict-note"><strong>Разница осторожной к базовой:</strong>
      ${signedAmount(cautious.cost_rub - base.cost_rub, rubles)} по расходам,
      ${signedAmount(cautious.on_time_kg - base.on_time_kg, tonnes)} в срок,
      ${signedAmount(cautious.air_kg - base.air_kg, tonnes)} авиацией.
      Это цена страховки от завышения прогноза, а не более выгодный план по деньгам.</p>
    <div class="verdict-actions">
      <button class="button plan-primary" type="button" data-scroll-comparison>Смотреть сравнение</button>
      <button class="button" type="button" data-show-policy="${alternative}">Разобрать ${alternativeLabel}</button>
    </div>`;
  root.querySelector('[data-scroll-comparison]').addEventListener('click', () => {
    byId('comparison-title').scrollIntoView({behavior: 'smooth', block: 'start'});
  });
  root.querySelector('[data-show-policy]').addEventListener('click', event => {
    byId('policy').value = event.currentTarget.dataset.showPolicy;
    fetchReport();
  });
}

function renderWalkthrough(data) {
  const select = byId('walkthrough-shipment');
  const id = select.value;
  const shipment = data.shipments.find(row => row.id === id)
    || data.shipments.find(row => row.at_risk_kg > 0) || data.shipments[0];
  if (select.options.length !== data.shipments.length
      || data.shipments.some((row, i) => select.options[i]?.value !== row.id || select.options[i].text !== row.label)) {
    select.replaceChildren(...data.shipments.map(row => new Option(row.label, row.id)));
  }
  select.value = shipment.id;
  const blocked = shipment.approved_trips.find(row => row.feasible_kg < row.requested_kg);
  const check = blocked && data.trip_checks.find(trip => trip.id === blocked.id);
  const reason = check
    ? `<h3>${escapeText(check.label)}</h3>
       <p>В исходном рейсе исполнимо ${tonnes(blocked.feasible_kg)} из ${tonnes(blocked.requested_kg)}.</p>
       <small>${check.notes.slice(0, 2).map(escapeText).join(' ')}</small>`
    : `<p>${shipment.at_risk_kg
      ? 'Исходный график не закрывает нужный объём к дате потребности.'
      : 'Исходный график покрывает объём к дате потребности.'}</p>`;
  const orders = shipment.recommendations.map(row => `<li>
      <strong>${tonnes(row.mass_kg)}</strong> · ${escapeText(row.label)} · прибытие ${formatDate(row.arrives_on)}
    </li>`).join('');
  byId('walkthrough-results').innerHTML = `<div class="walkthrough">
    <article class="walkthrough-step"><span class="step-label">1 · Риск</span>
      <strong class="step-value">${tonnes(shipment.at_risk_kg)}</strong>
      <p>Столько по исходному плану под риском к ${formatDate(shipment.need_by)}.</p></article>
    <article class="walkthrough-step"><span class="step-label">2 · Причина</span>${reason}</article>
    <article class="walkthrough-step"><span class="step-label">3 · Решение</span>
      <strong class="step-value">${tonnes(shipment.still_at_risk_kg)}</strong>
      <p>Остаётся под риском после пересчёта.</p>
      ${orders ? `<ul>${orders}</ul>` : '<p>Новых назначений нет.</p>'}
      ${shipment.unassigned_kg ? `<small>Без рейса: ${tonnes(shipment.unassigned_kg)}.</small>` : ''}
    </article>
  </div>`;
}

function renderShipments(data) {
  byId('shipment-results').innerHTML = data.shipments.map(shipment => {
    const recommendations = shipment.recommendations.map(row => `<li>
      <strong>${escapeText(row.label)} · ${tonnes(row.mass_kg)}</strong> · ${modes[row.mode]} ·
      ${escapeText(places[row.origin] || row.origin)} · ${shortDate(row.departs_on)} → ${formatDate(row.arrives_on)}
      <br><small>${row.reasons.map(escapeText).join(' ')}</small></li>`).join('');
    const fixed = shipment.fixed_arrivals.map(row => `${tonnes(row.mass_kg)} к ${formatDate(row.arrives_on)}`).join(', ');
    const original = shipment.approved_trips.map(row =>
      `${escapeText(data.trip_checks.find(trip => trip.id === row.id)?.label || row.id)}: ${tonnes(row.feasible_kg)} из ${tonnes(row.requested_kg)}`
    ).join('; ');
    return `<article class="shipment-card">
      <div class="shipment-head"><h3>${escapeText(shipment.label)}</h3><span class="priority-tag">Категория ${shipment.priority}</span>
      <span class="risk-tag">Под риском: ${tonnes(shipment.at_risk_kg)} → ${tonnes(shipment.still_at_risk_kg)}</span></div>
      <div>${escapeText(places[shipment.destination] || shipment.destination)} · Нужно к ${formatDate(shipment.need_by)}
      · Договорный срок ${formatDate(shipment.due_on)} · План ${tonnes(shipment.mass_kg)} · Принято ${tonnes(shipment.delivered_kg)}
      ${fixed ? ` · В пути без изменений: ${fixed}` : ''}</div>
      ${original ? `<small>Исполнимость исходных рейсов: ${original}.</small>` : ''}
      ${recommendations ? `<ul>${recommendations}</ul>` : '<p>Подходящий новый рейс не найден.</p>'}
      ${shipment.unassigned_kg ? `<p class="risk-tag">Без подтверждённого варианта: ${tonnes(shipment.unassigned_kg)}</p>` : ''}
    </article>`;
  }).join('');
}

function renderComparison(data) {
  const variants = comparisonVariants(data, true);
  const rows = variants.map(({label, result}) => [
    label,
    tonnes(result.on_time_kg) + (result.on_time_percent == null ? '' : ` (${amount(result.on_time_percent)}%)`),
    tonnes(result.late_kg) + (result.max_delay_days ? `, до ${result.max_delay_days} дн.` : ''),
    tonnes(result.unassigned_kg), tonnes(result.air_kg), rubles(result.cost_rub)
  ]);
  const stocks = variants.flatMap(({label, result}) => result.stocks.map(stock => [
    label, escapeText(places[stock.destination] || stock.destination),
    escapeText(data.shipments.find(row => row.destination === stock.destination && row.cargo_type === stock.cargo_type)?.label || stock.cargo_type),
    formatDate(stock.first_shortage_on), amount(stock.days_short), tonnes(stock.shortage_kg),
    formatDate(stock.until)
  ]));
  byId('plan-comparison').innerHTML = table('Сравнение вариантов',
    ['Вариант', 'В договорный срок', 'Позже срока', 'Без рейса', 'Авиация', 'Расходы'], rows) +
    (stocks.length ? `<h3>Запасы у получателей</h3>${table('Запасы',
      ['Вариант', 'Пункт', 'Груз', 'Первый день нехватки', 'Дней нехватки', 'Не покрыто', 'Горизонт'], stocks)}` : '') +
    (data.retrospective ? '<p class="planning-copy">В реконструкции подтверждены 11 т продовольствия, довезённые двумя рейсами 13 и 15 октября. Стоимость и остальные строки оценены по сценарию.</p>' : '');
}

function renderForecast(data) {
  const {forecast, windows} = data;
  const observations = new Map((data.retrospective?.forecast_check.observations || []).map(row => [row.date, row]));
  const rows = [[`${shortDate(forecast.as_of)} · замер`, ...Object.keys(series).map(key => amount(forecast.observed_today[key]))]];
  for (const [day, predictions] of Object.entries(forecast.water)) {
    rows.push([shortDate(day), ...Object.keys(series).map(key => {
      const prediction = predictions[key];
      const observed = observations.get(day)?.[key];
      return (prediction
        ? `${amount(prediction.value_cm)} <em>${amount(prediction.lower_cm)}–${amount(prediction.upper_cm)}</em>`
        : '—') + (observed != null ? `<em>факт ${amount(observed)}</em>` : '');
    })]);
  }
  const ice = Object.entries(forecast.ice).map(([event, row]) =>
    [iceNames[event], formatDate(row.estimate), `${formatDate(row.earliest)} — ${formatDate(row.latest)}`, formatDate(row.issued_on)]);
  const spans = Object.entries(windows.reaches).map(([reach, range]) => `<li>
    ${series[reach]}: ${range.map(span => `${shortDate(span.from)}–${shortDate(span.to)}`).join(', ') || 'окно не найдено'}.</li>`).join('');
  byId('forecast-results').innerHTML = `<p class="planning-copy">Уровень гидропоста и доступная глубина участков прогнозируются отдельно; все значения воды — в см. Под оценкой указан интервал, а в ретропроверке — позднее опубликованный факт.</p>
    ${table('Уровень воды и глубины', ['Дата', 'Уровень поста', 'Глубина: Усть-Куйга — Северный', 'Глубина: Северный — Нижнеянск'], rows)}
    <h3>Окна для осадки ${windows.draft_cm} см, запас ${windows.clearance_cm} см</h3><ul>${spans}</ul>
    <h3>Ледовые явления · пост Юбилейная</h3>
    ${ice.length ? table('Сроки ледовых явлений', ['Явление', 'Ожидаемая дата', 'Интервал', 'Выпуск'], ice) : '<p>Для даты расчёта нет подготовленного выпуска прогноза льда.</p>'}`;
}

function renderTrips(data) {
  const used = new Map(data.trips.map(trip => [trip.id, trip]));
  byId('trip-results').innerHTML = table('Проверка рейсов', ['Рейс', 'Допустимая загрузка', 'В предложении', 'Проверка и тариф'],
    data.trip_checks.map(check => {
      const trip = used.get(check.id);
      const tariff = trip ? `<em>${escapeText(trip.tariff.source)} · действует с ${formatDate(trip.tariff.effective_from)}.
        ${rubles(trip.tariff.fixed_rub)} за рейс + ${rubles(trip.tariff.per_kg_rub)}/кг. ${trip.tariff.services.map(escapeText).join(', ')}.</em>` : '';
      return [escapeText(check.label), tonnes(check.limit_kg),
        trip ? `${tonnes(trip.mass_kg)} · ${rubles(trip.cost_rub)}` : '—',
        `${check.notes.map(escapeText).join(' ')}${tariff}`];
    }));
}

function renderValidation(data) {
  const retro = data.retrospective;
  if (!retro) {
    byId('validation-results').textContent = 'Для загруженного плана отдельно не задана ретроспективная проверка.';
    return;
  }
  const evidence = retro.evidence.map(row => `<li>${formatDate(row.date)}: ${escapeText(row.text)}
    <a href="${escapeText(row.url)}">Источник</a></li>`).join('');
  const replay = Object.entries(retro.forecast_check.mae_cm).map(([key, score]) =>
    `${series[key]}: MAE ${amount(score.mae)} см (${score.n} дней)`).join('; ');
  const checks = retro.proposed_crossings.map(row => [
    escapeText(data.trip_checks.find(trip => trip.id === row.trip_id)?.label || row.trip_id),
    `${shortDate(row.on)} · ${series[row.reach]}`, amount(row.needed_cm), amount(row.observed_cm),
    row.depth_check == null ? 'Нет замера' : row.depth_check ? 'Хватало глубины' : 'Недостаточно глубины'
  ]);
  const windows = Object.entries(retro.window_check).map(([key, row]) => [
    series[key], amount(row.checked_days), amount(row.false_open_days), amount(row.missed_depth_days)
  ]);
  byId('validation-results').innerHTML = `<p class="planning-copy">Ошибки выпуска ${formatDate(data.forecast.as_of)}: ${replay}.</p>
    ${table('Проверка окон по глубинам', ['Участок', 'Дней с промером', 'Глубины не хватило в окне', 'Глубины хватало вне окна'], windows)}
    ${checks.length ? table('Проверка предложенных проходов по поздним промерам', ['Рейс', 'Участок и дата', 'Нужно, см', 'Было, см', 'По глубине'], checks) : ''}
    <ul>${evidence}</ul>`;
}

function renderModel(model) {
  const water = Object.entries(model.water.models).flatMap(([key, horizons]) => ['1', '5', '10'].map(day => {
    const row = horizons[day];
    return [series[key], `${day} дн.`, row.selected === 'ridge' ? 'Ridge' : 'Последний замер',
      amount(row.metrics[row.selected].test.mae), amount(row.metrics.persistence.test.mae),
      amount(row.metrics[row.selected].test.n)];
  }));
  const ice = Object.entries(model.ice.models).map(([key, row]) => [
    iceNames[key], row.selected === 'ridge' ? 'Ridge' : 'Медиана сезона',
    amount(row.metrics[row.selected].test.mae), amount(row.metrics.seasonal_median.test.mae),
    amount(row.metrics[row.selected].test.n)
  ]);
  byId('model-results').innerHTML =
    table('Проверка воды', ['Ряд', 'Горизонт', 'Метод', 'MAE, см', 'База, см', 'Тестовых дат'], water) +
    table('Проверка льда', ['Событие', 'Метод', 'MAE, дни', 'База, дни', 'Тестовых сезонов'], ice) +
    '<p class="planning-copy">Источники: радиобюллетени ФБУ «Администрация Ленского бассейна», NSIDC G01187, Copernicus ERA5 / Open-Meteo.</p>';
}

function status(message, error = false) {
  const element = byId('planning-status');
  element.textContent = message;
  element.toggleAttribute('data-error', error);
}

function syncDemoOptions(options) {
  byId('demo-options').hidden = !options;
  if (!options) return;
  const slider = byId('lightering-kg');
  slider.max = options.lightering_max_kg;
  slider.value = options.lightering_kg;
  byId('lightering-value').value = tonnes(options.lightering_kg);
  byId('lightering-max').textContent = tonnes(options.lightering_max_kg);
  byId('allow-air').checked = options.allow_air;
}

async function fetchReport() {
  currentRequest?.abort();
  const controller = new AbortController();
  currentRequest = controller;
  const endpoint = input ? 'solve' : 'demo';
  const demo = byId('demo-options');
  const params = new URLSearchParams({policy: byId('policy').value});
  if (!input) {
    params.set('compare', 'true');
    if (!demo.hidden) {
      params.set('allow_air', String(byId('allow-air').checked));
      params.set('lightering_kg', byId('lightering-kg').value);
    }
  }
  report = null;
  demo.disabled = true;
  byId('recalculate').disabled = true;
  byId('download-report').disabled = true;
  byId('planning-results').hidden = true;
  status('Выполняем расчёт…');
  try {
    const response = await fetch(`/api/planning/${endpoint}?${params}`, {
      signal: controller.signal,
      ...(input ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(input)} : {})
    });
    const data = await response.json();
    if (!response.ok) {
      const details = Array.isArray(data.detail)
        ? data.detail.map(issue => `${issue.loc.join('.')}: ${issue.msg}`).slice(0, 4).join('; ')
        : data.detail;
      throw new Error(details || `HTTP ${response.status}`);
    }
    if (controller.signal.aborted) return;
    syncDemoOptions(data.demo_options);
    renderSummary(data);
    renderVerdict(data);
    renderWalkthrough(data);
    renderShipments(data);
    renderComparisonChart(data, policy => {
      byId('policy').value = policy;
      fetchReport();
    });
    renderComparison(data);
    renderForecastChart(data);
    renderForecast(data);
    renderTrips(data);
    renderValidation(data);
    report = data;
    byId('planning-results').hidden = false;
    byId('download-report').disabled = false;
    status('Расчёт готов.');
  } catch (error) {
    if (!controller.signal.aborted) status(`Не удалось выполнить расчёт: ${error.message}`, true);
  } finally {
    if (!controller.signal.aborted) {
      demo.disabled = false;
      byId('recalculate').disabled = false;
    }
  }
}

byId('planning-controls').addEventListener('submit', event => {
  event.preventDefault();
  fetchReport();
});
byId('policy').addEventListener('change', fetchReport);
byId('walkthrough-shipment').addEventListener('change', () => {
  if (report) renderWalkthrough(report);
});
byId('lightering-kg').addEventListener('input', () => {
  byId('lightering-value').value = tonnes(byId('lightering-kg').valueAsNumber);
  status('Объём перевалки изменён. Нажмите «Пересчитать».');
});
byId('allow-air').addEventListener('change', () => {
  status('Доступность авиации изменена. Нажмите «Пересчитать».');
});
byId('reset-demo').addEventListener('click', () => {
  input = null;
  byId('plan-file').value = '';
  byId('policy').value = 'base';
  byId('demo-options').hidden = true;
  fetchReport();
});
byId('plan-file').addEventListener('change', async event => {
  const control = event.target;
  const file = control.files[0];
  if (!file) return;
  currentRequest?.abort();
  byId('planning-results').hidden = true;
  byId('download-report').disabled = true;
  byId('demo-options').hidden = true;
  try {
    if (file.size > 2_000_000) throw new Error('файл больше 2 МБ');
    const parsed = JSON.parse(await file.text());
    if (control.files[0] !== file) return;
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('ожидался объект JSON');
    input = parsed;
    await fetchReport();
  } catch (error) {
    if (control.files[0] !== file) return;
    input = null;
    byId('recalculate').disabled = false;
    status(`Не удалось загрузить план: ${error.message}`, true);
  }
});
byId('download-report').addEventListener('click', () => {
  if (!report) return;
  const link = document.createElement('a');
  const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], {type: 'application/json'}));
  link.href = url;
  link.download = `delivery-plan-${report.forecast.as_of}-${report.policy}.json`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
});

fetchReport();
fetch('/api/planning/metrics').then(response => {
  if (!response.ok) throw new Error(response.status);
  return response.json();
}).then(renderModel).catch(() => {
  byId('model-results').textContent = 'Метрики модели сейчас недоступны.';
});
