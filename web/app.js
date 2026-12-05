'use strict';

const byId = id => document.getElementById(id);
const escapeText = value => String(value ?? '').replace(/[&<>"']/g, character => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
})[character]);
const dateLabel = value => value.split('-').reverse().join('.');
const normalize = value => value.trim().toLocaleLowerCase('ru').replaceAll('ё', 'е');
const availability = {open: 'Есть действующее сообщение об открытии', closed: 'Закрыто', unknown: 'На эту дату не подтверждено'};
const evidence = {documented: 'Опубликованная схема', service: 'Опубликованное направление услуги'};
const fileHint = byId('file-status').textContent;
const pointFields = [byId('origin'), byId('destination')];

let catalog, points, sources, modes, map, pathLayer, pointLayer, tiles;
let paths = null;
let endpoints = [];
let selectedPath = 0;
let request;
const markers = new Map();
const lines = new Map();

const legPoints = leg => [leg.origin, ...(leg.via_point_ids || []), leg.destination];
const latLng = id => [points.get(id).lat, points.get(id).lon];
const pointName = id => escapeText(points.get(id).name);
const modeLabel = id => escapeText(modes[id].label);
const color = id => /^#[0-9a-f]{6}$/i.test(modes[id].color) ? modes[id].color : '#14324a';
const dot = id => `<i class="mode-dot" style="--mode:${color(id)}" aria-hidden="true"></i>`;

function sourceLink(id) {
  const source = sources.get(id);
  const known = source.published_at || source.effective_from;
  const title = `${source.title}${known ? ` · ${dateLabel(known)}` : ''}`;
  if (!/^https?:\/\//i.test(source.url)) return escapeText(title);
  return `<a href="${escapeText(source.url)}" target="_blank" rel="noopener noreferrer">${escapeText(title)}</a>`;
}

function connectionsAt(id) {
  return catalog.connections.filter(leg => legPoints(leg).includes(id));
}

function selectSettlement(id, showPopup = false) {
  byId('settlement-picker').value = id;
  const panel = byId('settlement-details');
  panel.hidden = !id;
  if (!id) {
    map.closePopup();
    return;
  }
  const point = points.get(id);
  const connections = connectionsAt(id);
  const entries = Object.keys(modes).map(mode => {
    const legs = connections.filter(leg => leg.mode === mode);
    if (!legs.length) return '';
    const items = legs.map(leg => {
      const notice = leg.latest_notice;
      const passage = id !== leg.origin && id !== leg.destination ? ' · проезд через пункт' : '';
      return `<li>${pointName(leg.origin)} → ${pointName(leg.destination)}${passage} · ${availability[leg.availability]}
        ${notice ? `<br>${escapeText(notice.text)} ${sourceLink(notice.source_id)}` : ''}
        ${leg.source_ids.filter(key => key !== notice?.source_id).map(sourceLink).map(link => `<br>${link}`).join('')}</li>`;
    }).join('');
    return `<li><div class="settlement-mode">${dot(mode)}<strong>${modeLabel(mode)}</strong></div>
      <ul class="settlement-links">${items}</ul></li>`;
  });
  const missing = Object.keys(modes).filter(mode => !connections.some(leg => leg.mode === mode));
  panel.innerHTML = `<span class="eyebrow">Транспорт пункта · на ${dateLabel(catalog.as_of)}</span>
    <h2 id="settlement-title">${escapeText(point.name)}</h2><p class="muted">${escapeText(point.role)}</p>
    <ul class="settlement-modes">${entries.join('')}</ul>
    ${missing.length ? `<p class="muted">Нет сведений по видам: ${missing.map(modeLabel).join(', ')}.</p>` : ''}`;
  const marker = markers.get(id);
  if (showPopup && marker) marker.openPopup();
}

function settlementPopup(id) {
  const popup = document.createElement('div');
  const availableModes = [...new Set(connectionsAt(id).map(leg => leg.mode))];
  popup.innerHTML = `<strong class="popup-title">${pointName(id)}</strong>
    <span>${availableModes.map(modeLabel).join(' · ') || 'Нет данных о сообщении'}</span>
    <div class="popup-actions">
      <button class="button" type="button" data-endpoint-index="0">Отсюда</button>
      <button class="button" type="button" data-endpoint-index="1">Сюда</button>
    </div>`;
  for (const button of popup.querySelectorAll('button')) {
    button.addEventListener('click', () => {
      const field = pointFields[Number(button.dataset.endpointIndex)];
      field.value = points.get(id).name;
      resetResults();
      field.focus();
    });
  }
  return popup;
}

function paintNetwork() {
  pointLayer.clearLayers();
  pathLayer.clearLayers();
  markers.clear();
  lines.clear();

  const legs = new Map((paths || []).flatMap(path => path.legs).map(leg => [leg.id, leg]));
  for (const leg of legs.values()) {
    const line = L.polyline(legPoints(leg).map(latLng), {
      color: color(leg.mode), lineCap: 'round', className: 'transport-line', weight: 8
    }).bindTooltip(`${pointName(leg.origin)} → ${pointName(leg.destination)} · ${modeLabel(leg.mode)}`);
    line.on('click', () => {
      const current = paths[selectedPath];
      const index = current.legs.some(item => item.id === leg.id)
        ? selectedPath : paths.findIndex(path => path.legs.some(item => item.id === leg.id));
      selectPath(index);
    });
    pathLayer.addLayer(line);
    lines.set(leg.id, line);
  }

  const ids = paths === null ? [...points.keys()] : [...new Set([...endpoints, ...[...legs.values()].flatMap(legPoints)])];
  for (const id of ids) {
    const endpoint = id === endpoints[0] ? 'А' : id === endpoints[1] ? 'Б' : '';
    const position = L.latLng(latLng(id));
    const neighbour = ids.find(other => other !== id && position.distanceTo(latLng(other)) < 20000);
    const direction = neighbour && position.lng < points.get(neighbour).lon ? 'left' : 'right';
    const marker = L.marker(position, {
      title: points.get(id).name,
      icon: L.divIcon({className: 'settlement-marker', html: endpoint, iconSize: [21, 21]})
    }).bindTooltip(pointName(id), {
      permanent: true, direction, offset: [direction === 'left' ? -9 : 9, 0],
      className: endpoint ? 'settlement-tooltip endpoint-label' : 'settlement-tooltip'
    }).bindPopup(() => settlementPopup(id));
    marker.on('popupopen', () => selectSettlement(id));
    pointLayer.addLayer(marker);
    if (endpoint) marker.getElement().dataset.endpoint = endpoint;
    markers.set(id, marker);
  }
}

function fitMap() {
  if (markers.size) {
    map.fitBounds([...markers.values()].map(marker => marker.getLatLng()), {padding: [28, 28], maxZoom: 8, animate: false});
  }
}

function selectPath(index) {
  selectedPath = index;
  const path = paths[index];
  const active = new Set(path.legs.map(leg => leg.id));
  for (const [id, line] of lines) {
    const selected = active.has(id);
    line.setStyle({weight: selected ? 9 : 7, opacity: selected ? .94 : .62, dashArray: selected ? null : '8 7'});
    if (selected) line.bringToFront();
  }
  for (const button of byId('route-options').querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(Number(button.dataset.index) === index));
  }
  const chain = [path.legs[0].origin, ...path.legs.flatMap(leg => legPoints(leg).slice(1))].map(pointName);
  byId('route-details').innerHTML = `<h3>Маршрут ${index + 1} · ${path.legs.length === 1 ? 'прямое плечо' : `этапов: ${path.legs.length}`}</h3>
    <p class="route-chain">${chain.join(' → ')}</p>
    <ol class="legs">${path.legs.map((leg, step) => {
      const via = leg.via_point_ids?.length ? leg.via_point_ids.map(pointName) : leg.via.map(escapeText);
      return `<li>
        <div class="leg-heading">${dot(leg.mode)}<strong>${pointName(leg.origin)} → ${pointName(leg.destination)}</strong> · ${modeLabel(leg.mode)}</div>
        ${via.length ? `<p>Через: ${via.join(', ')}</p>` : ''}
        ${leg.documented_cargo ? `<p>Груз по источнику: ${escapeText(leg.documented_cargo)}.</p>` : ''}
        ${step ? `<p class="leg-meta">Стыковка в пункте ${pointName(leg.origin)}: время и грузовые операции уточняются.</p>` : ''}
        <p class="leg-meta">${escapeText(leg.season)} · ${availability[leg.availability]}</p>
        <details class="leg-more"><summary>Условия и источники</summary>
          <p>${escapeText(leg.title)} · ${escapeText(leg.operator)} · ${evidence[leg.evidence]}</p>
          <p>${escapeText(leg.description)}</p>
          ${leg.latest_notice ? `<p>${escapeText(leg.latest_notice.text)} ${sourceLink(leg.latest_notice.source_id)}</p>` : ''}
          ${leg.source_ids.filter(id => id !== leg.latest_notice?.source_id).map(sourceLink).join('<br>')}
        </details>
      </li>`;
    }).join('')}</ol>`;
}

function renderPaths() {
  const options = byId('route-options');
  options.innerHTML = (paths || []).map((path, index) => {
    const transport = [...new Set(path.legs.map(leg => leg.mode))].map(modeLabel).join(' + ');
    return `<button class="route-option" data-index="${index}" type="button" aria-pressed="false">
      Маршрут ${index + 1}<small>${transport}</small></button>`;
  }).join('');
  byId('route-details').replaceChildren();
  if (paths?.length) selectPath(0);
}

function status(message, error = false) {
  const element = byId('search-status');
  element.textContent = message;
  element.toggleAttribute('data-error', error);
}

function resetResults() {
  request?.abort();
  request = null;
  if (!map || !catalog) return;
  paths = null;
  endpoints = [];
  byId('find-routes').disabled = false;
  byId('results-hint').textContent = 'Укажите пункт А и пункт Б, чтобы увидеть этапы перевозки.';
  status('Введите населённые пункты или выберите их на карте.');
  renderPaths();
  paintNetwork();
}

async function getJSON(url, signal) {
  const response = await fetch(url, {signal});
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function searchRoutes(event) {
  event.preventDefault();
  if (!catalog) return;
  const selected = pointFields.map(field => [...points.values()].find(point => normalize(point.name) === normalize(field.value)));
  const invalid = selected.findIndex(point => !point);
  for (const [index, field] of pointFields.entries()) {
    if (invalid === index) field.setAttribute('aria-invalid', 'true');
    else field.removeAttribute('aria-invalid');
  }
  if (invalid >= 0) {
    status('Укажите населённый пункт из подсказок. Дома и улицы пока не ищутся.', true);
    pointFields[invalid].focus();
    return;
  }
  const [origin, destination] = selected.map(point => point.id);
  if (origin === destination) {
    status('Пункты отправления и назначения должны различаться.', true);
    pointFields[1].focus();
    return;
  }
  const checked = [...byId('transport-options').querySelectorAll('input:checked')];
  if (!checked.length) {
    status('Выберите хотя бы один вид транспорта.', true);
    byId('transport-options').querySelector('input').focus();
    return;
  }
  resetResults();
  const controller = new AbortController();
  request = controller;
  byId('find-routes').disabled = true;
  status('Ищем связи…');
  try {
    const params = new URLSearchParams({origin, destination});
    for (const input of checked) params.append('mode', input.value);
    const data = await getJSON(`/api/network/paths?${params}`, controller.signal);
    if (data.as_of !== catalog.as_of) {
      const latest = await getJSON('/api/network/catalog', controller.signal);
      if (controller.signal.aborted) return;
      showReferenceDate(latest);
      catalog = latest;
      selectSettlement(byId('settlement-picker').value);
    }
    if (controller.signal.aborted) return;
    paths = data.paths;
    endpoints = [origin, destination];
    byId('results-hint').textContent = paths.length
      ? 'Выберите линию на карте или вариант ниже. Порядок вариантов — по числу плеч.'
      : 'В справочной сети нет цепочки с выбранным транспортом. Попробуйте добавить другие виды.';
    status(paths.length
      ? `Вариантов: ${paths.length}${data.truncated ? '+' : ''}. Доступность проверяйте по каждому плечу.`
      : 'Маршруты не найдены.');
    paintNetwork();
    renderPaths();
    fitMap();
  } catch (error) {
    if (!controller.signal.aborted) status('Не удалось получить маршруты. Повторите поиск.', true);
  } finally {
    if (request === controller) {
      request = null;
      byId('find-routes').disabled = false;
    }
  }
}

async function addGeography() {
  const layers = await Promise.allSettled([
    getJSON('/assets/land.geojson'), getJSON('/assets/rivers.geojson')
  ]);
  if (layers[0].status === 'fulfilled') {
    L.geoJSON(layers[0].value, {pane: 'land', interactive: false,
      style: {color: '#a3bcc2', fillColor: '#f0f3e8', fillOpacity: 1, weight: 1}}).addTo(map);
  }
  if (layers[1].status === 'fulfilled') {
    L.geoJSON(layers[1].value, {pane: 'rivers',
      style: feature => ({color: '#5e9bb3', opacity: .8, weight: feature.properties.rank <= 4 ? 1.65 : 1}),
      onEachFeature: (feature, layer) => {
        if (feature.properties.name) layer.bindTooltip(escapeText(feature.properties.name), {sticky: true});
      }}).addTo(map);
  } else {
    byId('map-note').textContent = 'Слой рек недоступен. Линии показывают схему связей.';
  }
}

function toggleTiles() {
  const button = byId('tiles-toggle');
  if (tiles) {
    tiles.remove();
    tiles = null;
  } else {
    const layer = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 12, attribution: '© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
    });
    tiles = layer.addTo(map);
    layer.once('tileerror', () => {
      if (tiles !== layer) return;
      tiles.remove();
      tiles = null;
      button.setAttribute('aria-pressed', 'false');
      status('Подложка OSM недоступна. Локальная карта остаётся на экране.', true);
    });
  }
  button.setAttribute('aria-pressed', String(Boolean(tiles)));
}

function showReferenceDate(data) {
  byId('reference-date').textContent = `Справка на ${dateLabel(data.as_of)} · время Якутска`;
}

async function start() {
  try {
    catalog = await getJSON('/api/network/catalog');
    points = new Map(catalog.points.map(point => [point.id, point]));
    sources = new Map(catalog.sources.map(source => [source.id, source]));
    modes = catalog.transport_modes;
    const sortedPoints = [...points.values()].sort((a, b) => a.name.localeCompare(b.name, 'ru'));
    for (const point of sortedPoints) {
      byId('settlements').append(new Option(point.name, point.name));
      byId('settlement-picker').append(new Option(point.name, point.id));
    }
    byId('transport-options').innerHTML = Object.keys(modes).map(mode => {
      const known = catalog.connections.some(leg => leg.mode === mode);
      return `<label class="transport-chip"><input type="checkbox" value="${escapeText(mode)}" ${known ? 'checked' : ''}>
        ${dot(mode)} ${modeLabel(mode)}${known ? '' : ' · нет данных'}</label>`;
    }).join('');
    showReferenceDate(catalog);
    map = L.map('map', {scrollWheelZoom: false, maxZoom: 12});
    for (const [pane, zIndex] of [['land', 190], ['rivers', 210]]) {
      map.createPane(pane).style.zIndex = zIndex;
    }
    map.attributionControl.setPrefix(false);
    map.attributionControl.addAttribution('<a href="https://www.naturalearthdata.com/">Natural Earth</a> · GeoNames');
    pathLayer = L.layerGroup().addTo(map);
    pointLayer = L.layerGroup().addTo(map);
    resetResults();
    fitMap();
    addGeography();
    new ResizeObserver(() => map.invalidateSize()).observe(byId('map'));
    byId('fit-map').disabled = false;
    byId('fit-map').addEventListener('click', fitMap);
    byId('tiles-toggle').addEventListener('click', toggleTiles);
    byId('settlement-picker').addEventListener('change', event => selectSettlement(event.target.value, true));
  } catch (error) {
    status('Не удалось загрузить справочную сеть. Проверьте запуск приложения и обновите страницу.', true);
  }
}

byId('route-form').addEventListener('submit', searchRoutes);
for (const field of pointFields) {
  field.addEventListener('input', () => {
    field.removeAttribute('aria-invalid');
    if (paths !== null || request) resetResults();
  });
}
byId('transport-options').addEventListener('change', resetResults);
byId('swap').addEventListener('click', () => {
  [pointFields[0].value, pointFields[1].value] = [pointFields[1].value, pointFields[0].value];
  for (const field of pointFields) field.removeAttribute('aria-invalid');
  resetResults();
});
byId('route-options').addEventListener('click', event => {
  const button = event.target.closest('button');
  if (button) selectPath(Number(button.dataset.index));
});

const planFile = byId('plan-file');
planFile.addEventListener('change', () => {
  const file = planFile.files[0];
  const extension = file?.name.match(/\.[^.]+$/)?.[0].toLowerCase();
  const invalid = Boolean(file && !planFile.accept.split(',').includes(extension));
  if (invalid) planFile.value = '';
  byId('remove-plan').hidden = !file || invalid;
  byId('file-status').toggleAttribute('data-error', invalid);
  byId('file-status').textContent = invalid ? `Неподдерживаемый формат. ${fileHint}`
    : file ? `План прикреплён: ${file.name}. Содержимое пока не анализируется.` : fileHint;
});
byId('remove-plan').addEventListener('click', () => {
  planFile.value = '';
  planFile.dispatchEvent(new Event('change'));
  planFile.focus();
});

start();
