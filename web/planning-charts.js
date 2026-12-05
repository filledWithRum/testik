'use strict';

const policyNames = {base: 'Базовая корректировка', cautious: 'Осторожная корректировка'};
const comparisonMeasures = {
  on_time_kg: {label: 'В срок', format: value => tonnes(value)},
  air_kg: {label: 'Авиация', format: value => tonnes(value)},
  cost_rub: {label: 'Расходы', format: value => rubles(value)},
  unassigned_kg: {label: 'Без рейса', format: value => tonnes(value)}
};
const waterLayers = {
  predicted: 'Прогноз',
  fact: 'Замеры',
  last: 'Последний замер',
  interval: 'Интервал',
  threshold: 'Порог глубины'
};

let comparisonMeasure = 'on_time_kg';
let forecastSeries = 'kuyga_severny_cm';
const visibleWaterLayers = new Set(Object.keys(waterLayers));

function signedAmount(value, format = amount) {
  if (!Number.isFinite(value)) return '—';
  const sign = value > 0 ? '+' : (value < 0 ? '−' : '');
  return sign + format(Math.abs(value));
}

function comparisonVariants(data, includeApproved = false) {
  const variants = [];
  if (data.retrospective) {
    variants.push({id: 'reference', label: 'Реконструкция «как было»', result: data.retrospective.reference});
  }
  if (includeApproved || !data.retrospective) {
    variants.push({id: 'approved', label: 'Исходные рейсы при выбранном прогнозе', result: data.approved});
  }
  if (data.comparison) {
    for (const [id, label] of Object.entries(policyNames)) {
      variants.push({id, label, result: data.comparison[id]});
    }
  } else {
    variants.push({id: data.policy, label: 'С корректировкой', result: data.proposed});
  }
  return variants;
}

function renderComparisonChart(data, showPolicy = () => {}) {
  const root = byId('comparison-chart');
  const variants = comparisonVariants(data);
  const reference = variants[0];
  let selected = variants.find(row => row.id === data.policy) || reference;
  root.innerHTML = `
    <div class="chart-buttons" role="group" aria-label="Показатель диаграммы">
      ${Object.entries(comparisonMeasures).map(([id, measure]) =>
        `<button class="chart-button" type="button" data-measure="${id}">${measure.label}</button>`).join('')}
    </div>
    <div class="chart-layout">
      <div>
        <div class="variant-bars" data-bars role="group" aria-label="Выбрать вариант для сравнения"></div>
        <div class="chart-scale" data-scale></div>
      </div>
      <aside class="chart-aside" data-variant-summary aria-live="polite"></aside>
    </div>
    ${data.retrospective
      ? '<p class="planning-copy">Расходы и распределение грузов в сравнении сценарные. Базовый и осторожный варианты используют одинаковые заданные ресурсы. Экономию оценивайте вместе с объёмом в срок и без рейса.</p>'
      : ''}`;

  const bars = root.querySelector('[data-bars]');
  const detail = root.querySelector('[data-variant-summary]');

  function showSelection() {
    const result = selected.result;
    const measure = comparisonMeasures[comparisonMeasure];
    const value = result[comparisonMeasure];
    const difference = value - reference.result[comparisonMeasure];
    const canOpen = data.comparison && selected.id in policyNames && selected.id !== data.policy;
    detail.innerHTML = `<span class="step-label">${selected.label}</span>
      <strong class="chart-number">${measure.format(value)}</strong>
      <p>${selected === reference
        ? 'Точка сравнения'
        : `${signedAmount(difference, measure.format)} к варианту «${data.retrospective ? 'как было' : 'Исходные рейсы'}»`}</p>
      <dl class="chart-stats">
        <div><dt>В срок</dt><dd>${tonnes(result.on_time_kg)} из ${tonnes(result.to_deliver_kg)}</dd></div>
        <div><dt>Позже срока</dt><dd>${tonnes(result.late_kg)}</dd></div>
        <div><dt>Без рейса</dt><dd>${tonnes(result.unassigned_kg)}</dd></div>
        <div><dt>Авиация</dt><dd>${tonnes(result.air_kg)}</dd></div>
        <div><dt>Расходы</dt><dd>${rubles(result.cost_rub)}</dd></div>
      </dl>
      ${canOpen ? '<button type="button" class="chart-button chart-open" data-show-policy>Разобрать этот вариант</button>' : ''}`;
    detail.querySelector('[data-show-policy]')?.addEventListener('click', () => showPolicy(selected.id));
    bars.querySelectorAll('button').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.variant === selected.id));
    });
  }

  function drawBars() {
    const measure = comparisonMeasures[comparisonMeasure];
    const maximum = Math.max(...variants.map(({result}) => comparisonMeasure === 'on_time_kg'
      ? result.to_deliver_kg : result[comparisonMeasure]));
    bars.innerHTML = variants.map(({id, label, result}) => {
      const value = result[comparisonMeasure];
      const percent = maximum ? 100 * value / maximum : 0;
      return `<button type="button" class="variant-row" data-variant="${id}" data-tone="${id}">
        <span>${label}</span><strong>${measure.format(value)}</strong>
        <span class="variant-track" aria-hidden="true"><span style="width:${percent}%"></span></span>
      </button>`;
    }).join('');
    root.querySelector('[data-scale]').innerHTML = `<span>${measure.format(0)}</span><span>${measure.format(maximum)}</span>`;
    root.querySelectorAll('[data-measure]').forEach(button => {
      button.setAttribute('aria-pressed', String(button.dataset.measure === comparisonMeasure));
    });
    showSelection();
  }

  root.querySelectorAll('[data-measure]').forEach(button => {
    button.addEventListener('click', () => {
      comparisonMeasure = button.dataset.measure;
      drawBars();
    });
  });
  bars.addEventListener('click', event => {
    const button = event.target.closest('[data-variant]');
    if (!button) return;
    selected = variants.find(row => row.id === button.dataset.variant);
    showSelection();
  });
  drawBars();
}

function forecastPath(values, x, y) {
  return values.map((value, index) => {
    if (value == null) return '';
    return `${values[index - 1] == null ? 'M' : 'L'}${x(index)} ${y(value)}`;
  }).join(' ');
}

function intervalPath(rows, x, y) {
  const polygons = [];
  let group = [];
  for (const [index, row] of rows.entries()) {
    if (row.prediction) {
      group.push(index);
    } else if (group.length) {
      polygons.push(group);
      group = [];
    }
  }
  if (group.length) polygons.push(group);
  return polygons.map(indices => {
    const top = indices.map(i => `${x(i)} ${y(rows[i].prediction.upper_cm)}`);
    const bottom = indices.slice().reverse().map(i => `${x(i)} ${y(rows[i].prediction.lower_cm)}`);
    return `M${top.concat(bottom).join(' L')} Z`;
  }).join(' ');
}

function renderForecastChart(data) {
  const root = byId('forecast-chart');
  const observed = new Map((data.retrospective?.forecast_check.observations || []).map(row => [row.date, row]));
  const {forecast, windows} = data;
  const dates = [forecast.as_of, ...Object.keys(forecast.water).sort()];
  let selectedDay = Math.max(0, dates.length - 1);
  root.innerHTML = `
    <label class="panel-select" for="forecast-series">Ряд на графике
      <select id="forecast-series">${Object.entries(series).map(([id, label]) =>
        `<option value="${id}">${label}</option>`).join('')}</select>
    </label>
    <div class="chart-buttons" data-layers role="group" aria-label="Слои графика"></div>
    <div class="chart-layout">
      <div>
        <div data-plot></div>
        <p class="planning-copy chart-hint">Нажмите на день на графике или используйте ползунок. Пунктир — последний замер, заливка — интервал.</p>
        <div class="forecast-axis-control" data-day-control>
          <label for="forecast-day">Дата на графике <output for="forecast-day" data-day-label></output></label>
          <input type="range" id="forecast-day" min="0" max="${dates.length - 1}" step="1" value="${selectedDay}">
        </div>
      </div>
      <aside class="chart-aside" data-day-summary aria-live="polite"></aside>
    </div>
    <div data-model-score></div>`;

  const plot = root.querySelector('[data-plot]');
  const dayInput = byId('forecast-day');
  const seriesInput = byId('forecast-series');
  seriesInput.value = forecastSeries;
  let inspectDay = () => {};

  function drawForecast() {
    const key = forecastSeries;
    const last = forecast.observed_today[key];
    const threshold = key === 'stage_cm' ? null : windows.draft_cm + windows.clearance_cm;
    const rows = dates.map((day, index) => ({
      day,
      prediction: forecast.water[day]?.[key],
      fact: index ? observed.get(day)?.[key] : last
    }));
    const hasForecast = rows.some(row => row.prediction);
    const columns = {
      predicted: rows.map(row => row.prediction?.value_cm ?? (hasForecast && row.day === forecast.as_of ? last : null)),
      fact: rows.map(row => row.fact),
      last: rows.map(() => last),
      threshold: rows.map(() => threshold)
    };
    const measurements = rows.flatMap(row => [row.fact, row.prediction?.lower_cm, row.prediction?.upper_cm])
      .filter(Number.isFinite);
    const layers = Object.entries(waterLayers).filter(([id]) =>
      id === 'interval' ? hasForecast : columns[id].some(Number.isFinite)
    );
    const legend = root.querySelector('[data-layers]');
    legend.innerHTML = layers.map(([id, label]) => `<button class="chart-button forecast-choice" type="button"
      data-layer="${id}" aria-pressed="${visibleWaterLayers.has(id)}">${label}</button>`).join('');
    legend.querySelectorAll('button').forEach(button => {
      button.addEventListener('click', () => {
        const layer = button.dataset.layer;
        if (visibleWaterLayers.has(layer)) visibleWaterLayers.delete(layer);
        else visibleWaterLayers.add(layer);
        paint();
        button.setAttribute('aria-pressed', String(visibleWaterLayers.has(layer)));
      });
    });
    const dayControl = root.querySelector('[data-day-control]');
    dayControl.hidden = !measurements.length;
    const detail = root.querySelector('[data-day-summary]');
    detail.hidden = !measurements.length;
    const scores = data.retrospective?.forecast_check.mae_cm[key];
    const coverage = scores?.covered_days == null ? '—' : `${scores.covered_days} из ${scores.n}`;
    const biasVerdict = scores?.bias == null ? ''
      : Math.abs(scores.bias) >= 5
        ? `На этом выпуске модель систематически ${scores.bias > 0 ? 'завышает' : 'занижает'} ряд: смещение ${signedAmount(scores.bias)} см.`
        : 'Заметного систематического смещения на этом выпуске нет.';
    const baselineVerdict = scores?.last_measurement_mae == null ? ''
      : scores.mae < scores.last_measurement_mae
        ? `Точечный прогноз точнее простого последнего замера на ${amount(Math.round((scores.last_measurement_mae - scores.mae) * 10) / 10)} см.`
        : 'Простой последний замер оказался не хуже точечного прогноза.';
    const accuracy = scores?.n ? `<dl class="model-score">
      <div><dt>Ошибка модели (MAE)</dt><dd>${amount(scores.mae)} см</dd></div>
      <div><dt>Ошибка последнего замера</dt><dd>${amount(scores.last_measurement_mae)} см</dd></div>
      <div><dt>Смещение: прогноз − факт</dt><dd>${signedAmount(scores.bias)} см</dd></div>
      <div><dt>Замеров внутри интервала</dt><dd>${coverage}</dd></div>
    </dl><p class="model-verdict">${biasVerdict} ${baselineVerdict}</p>
    <p class="planning-copy">Сравнение по ${scores.n} дням одного исторического выпуска. Положительное смещение — в среднем прогноз выше замеров. Ширину интервала оценивайте вместе с точечной ошибкой.</p>`
      : '<p class="planning-copy">Для этого ряда нет фактов после даты расчёта, поэтому ошибку нельзя оценить.</p>';
    root.querySelector('[data-model-score]').innerHTML = accuracy;
    if (!measurements.length) {
      plot.innerHTML = '<p class="planning-copy">Для этого ряда нет замеров и прогноза на выбранную дату.</p>';
      inspectDay = () => {};
      return;
    }

    const values = threshold == null ? measurements : [...measurements, threshold];
    const minimum = Math.min(...values);
    const maximum = Math.max(...values);
    const targetStep = Math.max((maximum - minimum) / 4, 1);
    const power = 10 ** Math.floor(Math.log10(targetStep));
    const step = [1, 2, 5, 10].find(factor => factor * power >= targetStep) * power;
    const low = Math.floor(minimum / step) * step;
    const high = Math.max(low + step, Math.ceil(maximum / step) * step);
    const x = i => 56 + i * 688 / Math.max(1, rows.length - 1);
    const y = value => 214 - (value - low) * 195 / (high - low);
    const ticks = Array.from({length: Math.round((high - low) / step) + 1}, (_, i) => low + i * step);
    const grid = ticks.map(value => `<line x1="56" x2="744" y1="${y(value)}" y2="${y(value)}" class="plot-grid"/>
      <text x="49" y="${y(value) + 4}" text-anchor="end" class="plot-label">${amount(value)}</text>`).join('');
    const days = rows.map((row, i) => (i === 0 || i === rows.length - 1 || i % 2 === 0)
      ? `<text x="${x(i)}" y="237" text-anchor="middle" class="plot-label">${shortDate(row.day)}</text>` : '').join('');
    const width = 688 / Math.max(1, rows.length - 1);
    const zones = rows.map((_, i) => {
      const start = Math.max(56, x(i) - width / 2);
      const end = Math.min(744, x(i) + width / 2);
      return `<rect class="plot-hit" data-day-index="${i}" x="${start}" y="19" width="${end - start}" height="195"/>`;
    }).join('');

    function paint() {
      const lines = Object.entries(columns).filter(([id]) => visibleWaterLayers.has(id)).map(([id, values]) =>
        `<path class="plot-curve plot-${id}" d="${forecastPath(values, x, y)}"/>`).join('');
      plot.innerHTML = `<svg class="forecast-plot" viewBox="0 0 760 249" role="img"
        aria-label="${series[key]}, сантиметры. Выберите дату ползунком для просмотра точных значений.">
        <text x="8" y="14" class="plot-label">см</text>${grid}${days}
        ${visibleWaterLayers.has('interval') ? `<path class="plot-interval" d="${intervalPath(rows, x, y)}"/>` : ''}
        ${lines}<line class="plot-current" y1="19" y2="214"/><g data-plot-markers></g>${zones}
      </svg>`;
      inspectDay(selectedDay);
    }

    inspectDay = index => {
      selectedDay = index;
      const row = rows[index];
      const horizon = Math.round((Date.parse(row.day) - Date.parse(forecast.as_of)) / 86400000);
      const dayLabel = horizon ? `${formatDate(row.day)} · ${horizon} дн.` : `${formatDate(row.day)} · замер`;
      dayInput.value = index;
      dayInput.setAttribute('aria-valuetext', dayLabel);
      root.querySelector('[data-day-label]').textContent = dayLabel;
      const cursor = plot.querySelector('.plot-current');
      cursor.setAttribute('x1', x(index));
      cursor.setAttribute('x2', x(index));
      plot.querySelector('[data-plot-markers]').innerHTML = ['predicted', 'fact'].filter(id =>
        visibleWaterLayers.has(id) && columns[id][index] != null).map(id =>
        `<circle class="plot-point plot-${id}" cx="${x(index)}" cy="${y(columns[id][index])}" r="4"/>`).join('');
      const prediction = row.prediction;
      const error = row.fact == null || !prediction ? null : Math.round((prediction.value_cm - row.fact) * 10) / 10;
      const method = {persistence: 'Последний замер', ridge: 'Регрессия'}[prediction?.method];
      detail.innerHTML = `<span class="step-label">${dayLabel}</span>
        <p>${method ? `Метод: ${method}` : (prediction ? 'Точечный прогноз' : 'Дата расчёта или прогноз отсутствует')}</p>
        <dl class="chart-stats">
          <div><dt>Прогноз, см</dt><dd>${amount(prediction?.value_cm)}</dd></div>
          <div><dt>Замер, см</dt><dd>${amount(row.fact)}</dd></div>
          <div><dt>Интервал, см</dt><dd>${prediction ? `${amount(prediction.lower_cm)}–${amount(prediction.upper_cm)}` : '—'}</dd></div>
          <div><dt>Прогноз − факт, см</dt><dd>${error == null ? '—' : signedAmount(error)}</dd></div>
          ${threshold == null ? '' : `<div><dt>Порог глубины, см</dt><dd>${threshold}</dd></div>`}
        </dl>`;
    };
    paint();
  }

  seriesInput.addEventListener('change', () => {
    forecastSeries = seriesInput.value;
    drawForecast();
  });
  dayInput.addEventListener('input', () => inspectDay(dayInput.valueAsNumber));
  for (const eventName of ['pointerover', 'click']) {
    plot.addEventListener(eventName, event => {
      const target = event.target.closest('[data-day-index]');
      if (target && Number(target.dataset.dayIndex) !== selectedDay) inspectDay(Number(target.dataset.dayIndex));
    });
  }
  drawForecast();
}
