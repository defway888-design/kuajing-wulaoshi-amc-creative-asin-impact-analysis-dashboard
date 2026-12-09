/* Static HTML already contains the complete report. Enhance it when scripts run. */
(function () {
  'use strict';
  function byId(id) { return document.getElementById(id); }
  function each(items, fn) { for (var i = 0; i < items.length; i++) fn(items[i], i); }
  function n(value) { return String(value).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
  function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }
  function commitChildren(target, staging) {
    clear(target);
    while (staging.firstChild) target.appendChild(staging.firstChild);
  }
  function attr(node, key) { return node.getAttribute(key); }
  function focus(node) { if (node && node.focus) node.focus(); }
  function findRecord(asin) {
    for (var i = 0; i < records.length; i++) if (records[i].asin === asin) return records[i];
    return null;
  }
  function findPoint(asin) {
    var points = byId('scatter').querySelectorAll('.point');
    for (var i = 0; i < points.length; i++) if (attr(points[i], 'data-asin') === asin) return points[i];
    return null;
  }
  var data, records, state = {limit: 10, sort: 'score', desc: true, query: '', selected: null};
  var tipAnchor = null, resizeTimer;
  function hideTip() {
    byId('tooltip').hidden = true;
    if (tipAnchor) tipAnchor.removeAttribute('aria-describedby');
    tipAnchor = null;
  }
  function showTip(anchor, text) {
    hideTip();
    var tip = byId('tooltip');
    tip.textContent = text; tip.hidden = false; tipAnchor = anchor;
    anchor.setAttribute('aria-describedby', 'tooltip');
    var r = anchor.getBoundingClientRect(), t = tip.getBoundingClientRect();
    var left = r.right + 12, top = r.top;
    if (left + t.width > window.innerWidth - 12) left = r.left - t.width - 12;
    if (left < 12) {
      left = Math.min(Math.max(12, r.left), window.innerWidth - t.width - 12);
      top = r.top - t.height - 10;
      if (top < 12) top = r.bottom + 10;
    }
    tip.style.left = Math.max(12, Math.min(left, window.innerWidth - t.width - 12)) + 'px';
    tip.style.top = Math.max(12, Math.min(top, window.innerHeight - t.height - 12)) + 'px';
  }
  function bindTip(el, text) {
    el.addEventListener('mouseenter', function () { showTip(el, text); });
    el.addEventListener('mouseleave', hideTip);
    el.addEventListener('focus', function () { showTip(el, text); });
    el.addEventListener('blur', hideTip);
  }
  function detailText(r) {
    return r.asin + '\n同购率 ' + r.display.sr + ' × 50% = ' + r.display.sr_weight3 +
      '\n承接贡献度 ' + r.display.contribution + ' × 50% = ' + r.display.contribution_weight3 +
      '\n加权得分 ' + r.display.score3 + ' · 承接量 ' + n(r.inbound) + ' 次';
  }
  function updateSelection() {
    each(document.querySelectorAll('[data-asin]'), function (el) {
      var selected = attr(el, 'data-asin') === state.selected;
      var cls = (attr(el, 'class') || '').replace(/\s*\bselected\b/g, '');
      el.setAttribute('class', cls + (selected ? ' selected' : ''));
      if (attr(el, 'role') === 'button') el.setAttribute('aria-pressed', String(selected));
    });
  }
  function select(asin) { state.selected = asin; updateSelection(); renderInspector(); }
  function renderBars() {
    var staging = document.createElement('div');
    each(records.slice(0, state.limit), function (r) {
      var row = document.createElement('div'), rank = document.createElement('span');
      row.className = 'bar-row'; row.setAttribute('data-asin', r.asin);
      rank.className = 'bar-rank'; rank.textContent = (r.rank < 10 ? '0' : '') + r.rank;
      var name = document.createElement('button');
      name.type = 'button'; name.className = 'bar-asin'; name.textContent = r.asin; name.title = r.asin;
      name.setAttribute('aria-label', r.asin + '，查看得分拆分'); bindTip(name, detailText(r));
      name.addEventListener('click', function () { select(r.asin); showTip(name, detailText(r)); });
      var track = document.createElement('div'), self = document.createElement('span');
      var inbound = document.createElement('span'), value = document.createElement('span');
      track.className = 'bar-track'; track.setAttribute('aria-hidden', 'true');
      self.className = 'bar-self'; self.style.width = (r.sr / 2 / data.chart.score_max * 100) + '%';
      inbound.className = 'bar-in'; inbound.style.width = (r.contribution / 2 / data.chart.score_max * 100) + '%';
      track.appendChild(self); track.appendChild(inbound);
      value.className = 'bar-val'; value.textContent = r.display.score;
      each([rank, name, track, value], function (child) { row.appendChild(child); });
      staging.appendChild(row);
    });
    commitChildren(byId('rankChart'), staging); updateSelection();
  }
  function renderScatter() {
    var svg = byId('scatter'), active = document.activeElement;
    var focusAsin = svg.contains(active) ? attr(active, 'data-asin') : null;
    var NS = 'http://www.w3.org/2000/svg', staging = document.createElementNS(NS, 'svg');
    var width = Math.max(260, byId('scatterCard').querySelector('.scatter-wrap').clientWidth -
      (window.innerWidth <= 760 ? 24 : 40));
    var height = width < 600 ? 290 : 380, c = data.chart;
    var left = width < 400 ? 48 : 60, top = 24, w = width - left - 22;
    var h = height - top - 57, bottom = top + h, zeroGap = c.has_zero ? 24 : 0;
    function x(v) { return left + v / c.sr_max * w; }
    function y(v) {
      return v === 0 ? bottom : top + h - zeroGap -
        (Math.log(v) - Math.log(c.inbound_min)) / (Math.log(c.inbound_max) - Math.log(c.inbound_min)) * (h - zeroGap);
    }
    function elem(tag, attrs, text, parent) {
      var e = document.createElementNS(NS, tag);
      for (var key in attrs) if (Object.prototype.hasOwnProperty.call(attrs, key)) e.setAttribute(key, String(attrs[key]));
      if (text !== undefined) e.textContent = text;
      (parent || staging).appendChild(e); return e;
    }
    elem('text', {x: left, y: 13, 'class': 'axis-title'}, c.has_zero ? '承接数量（次，0 单独展示）' : '承接数量（次，对数刻度）');
    var ticks = [], count = width < 400 ? 5 : 8;
    each(c.inbound_ticks, function (v, i) {
      if (c.inbound_ticks.length <= count || i % Math.ceil(c.inbound_ticks.length / count) === 0) ticks.push(v);
    });
    if (c.has_zero) ticks.unshift(0);
    each(ticks, function (t) {
      var yy = y(t), label = t >= 1000000000 ? t.toExponential(0).replace('+', '') :
        t >= 1000000 ? (t / 1000000) + 'M' : t >= 100000 ? (t / 1000) + 'k' : n(t);
      elem('line', {x1: left, y1: yy, x2: left + w, y2: yy, 'class': 'grid'});
      elem('text', {x: left - 9, y: yy + 4, 'text-anchor': 'end'}, label);
    });
    for (var i = 0; i < 6; i++) {
      var t = i * c.sr_max / 5, xx = x(t);
      elem('line', {x1: xx, y1: top, x2: xx, y2: bottom, 'class': 'grid'});
      elem('text', {x: xx, y: bottom + 20, 'text-anchor': 'middle'}, String(t));
    }
    elem('line', {x1: left, y1: top, x2: left, y2: bottom, 'class': 'axis'});
    elem('line', {x1: left, y1: bottom, x2: left + w, y2: bottom, 'class': 'axis'});
    elem('text', {x: left + w / 2, y: height - 7, 'text-anchor': 'middle', 'class': 'axis-title'}, '同购率 SR（%）');
    each(records.slice().reverse(), function (r) {
      var point = elem('g', {'class': 'point' + (r.rank === 1 ? ' top' : ''), tabindex: 0, role: 'button',
        'data-asin': r.asin, 'aria-label': r.asin + '，第 ' + r.rank + ' 名，同购率 ' + r.display.sr + '，承接量 ' + n(r.inbound) + ' 次'});
      elem('title', {}, detailText(r), point);
      elem('circle', {cx: x(r.sr), cy: y(r.inbound), r: 14, fill: 'transparent'}, undefined, point);
      elem('circle', {cx: x(r.sr), cy: y(r.inbound), r: r.rank <= 3 ? 8 : 6, 'class': 'dot'}, undefined, point);
      bindTip(point, detailText(r));
      point.addEventListener('click', function () { hideTip(); select(r.asin); });
      point.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter' || ev.key === ' ' || ev.keyCode === 13 || ev.keyCode === 32) {
          ev.preventDefault(); hideTip(); select(r.asin);
        }
      });
    });
    each(records.slice(0, 3), function (r) {
      var label = width >= 680 && r.asin.length <= 14 ? r.asin : '#' + r.rank;
      var anchor = x(r.sr) - (width >= 680 ? 110 : 35) < left ? 'start' : 'end';
      elem('text', {x: anchor === 'start' ? x(r.sr) + 11 : x(r.sr) - 11,
        y: Math.max(top + 12, y(r.inbound) - 11), 'text-anchor': anchor, 'class': 'top-label'}, label);
    });
    commitChildren(svg, staging);
    svg.style.height = height + 'px'; svg.setAttribute('viewBox', '0 0 ' + width + ' ' + height);
    updateSelection(); if (focusAsin) focus(findPoint(focusAsin));
  }
  function renderInspector() {
    var box = byId('inspector'), r = findRecord(state.selected); box.hidden = !r;
    if (!r) return;
    byId('selectedAsin').textContent = r.asin; byId('selectedRank').textContent = '模型排名 #' + r.rank;
    var staging = document.createElement('div');
    each([['同购率', r.display.sr], ['承接量', n(r.inbound) + ' 次'], ['承接贡献度', r.display.contribution],
      ['加权得分', r.display.score3], ['自购 / 投放后成交', n(r.self_purchase) + ' / ' + n(r.outbound)]], function (pair) {
      var span = document.createElement('span'), b = document.createElement('b');
      span.textContent = pair[0] + ' '; b.textContent = pair[1]; span.appendChild(b); staging.appendChild(span);
    });
    commitChildren(byId('selectedMetrics'), staging);
  }
  function renderTable() {
    var filtered = [], key = state.sort, dir = state.desc ? -1 : 1;
    each(records, function (r) { if (r.asin.toLowerCase().indexOf(state.query) !== -1) filtered.push(r); });
    filtered.sort(function (a, b) {
      var av = a.sort_values && a.sort_values[key] != null ? a.sort_values[key] : a[key];
      var bv = b.sort_values && b.sort_values[key] != null ? b.sort_values[key] : b[key];
      return (typeof av === 'string' ? (av < bv ? -1 : av > bv ? 1 : 0) : av - bv) * dir || a.rank - b.rank;
    });
    var staging = document.createElement('tbody');
    each(filtered, function (r) {
      var tr = document.createElement('tr'); tr.setAttribute('data-asin', r.asin);
      each([['rank', r.rank], ['asin', r.asin], ['', r.display.sr], ['', n(r.inbound)],
        ['', r.display.contribution], ['score', r.display.score3]], function (pair) {
        var td = document.createElement('td'); td.className = pair[0]; td.textContent = String(pair[1]); tr.appendChild(td);
      });
      staging.appendChild(tr);
    });
    commitChildren(byId('tableBody'), staging);
    byId('visibleCount').textContent = '显示 ' + filtered.length + ' / ' + records.length;
    byId('empty').hidden = filtered.length > 0;
    each(document.querySelectorAll('.data-table thead th'), function (th) { th.removeAttribute('aria-sort'); });
    document.querySelector('[data-sort="' + key + '"]').parentNode.setAttribute('aria-sort', state.desc ? 'descending' : 'ascending');
    updateSelection();
  }
  try {
    data = JSON.parse(byId('dashboardData').textContent); records = data.records;
    if (!records || !records.length) return;
    renderBars(); renderScatter();
    each(document.querySelectorAll('[data-help]'), function (el) {
      var text = attr(el, 'data-help').replace(/\\n/g, '\n');
      bindTip(el, text); el.addEventListener('click', function () { showTip(el, text); });
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' || e.keyCode === 27) hideTip(); });
    document.addEventListener('mousedown', function (e) { if (tipAnchor && !tipAnchor.contains(e.target)) hideTip(); });
    document.addEventListener('touchstart', function (e) { if (tipAnchor && !tipAnchor.contains(e.target)) hideTip(); });
    window.addEventListener('scroll', hideTip, true);
    byId('top10').addEventListener('click', function () {
      hideTip(); state.limit = 10; renderBars();
      byId('top10').setAttribute('aria-pressed', 'true'); byId('showAll').setAttribute('aria-pressed', 'false');
    });
    byId('showAll').addEventListener('click', function () {
      hideTip(); state.limit = records.length; renderBars();
      byId('top10').setAttribute('aria-pressed', 'false'); byId('showAll').setAttribute('aria-pressed', 'true');
    });
    byId('closeInspector').addEventListener('click', function () {
      var selected = state.selected; state.selected = null; updateSelection(); renderInspector();
      focus(findPoint(selected)); hideTip();
    });
    byId('detail').addEventListener('toggle', function () { if (byId('detail').open) renderTable(); });
    byId('search').addEventListener('input', function (e) { state.query = e.target.value.trim().toLowerCase(); renderTable(); });
    each(document.querySelectorAll('[data-sort]'), function (button) {
      button.addEventListener('click', function () {
        var key = attr(button, 'data-sort');
        if (state.sort === key) state.desc = !state.desc;
        else { state.sort = key; state.desc = key !== 'asin' && key !== 'rank'; }
        renderTable();
      });
    });
    window.addEventListener('resize', function () {
      hideTip(); clearTimeout(resizeTimer); resizeTimer = setTimeout(renderScatter, 100);
    });
    byId('detailSummary').textContent = records.length + ' 个 ASIN · 展开后可搜索、排序';
    each(document.querySelectorAll('[data-enhance-control]'), function (el) { el.disabled = false; });
    document.body.className += ' enhanced';
  } catch (error) {
    // Keep the pre-rendered metrics, SVG and complete table available.
    if (window.console && window.console.warn) window.console.warn('交互增强未启用；报告数据已保留。', error);
  }
}());
