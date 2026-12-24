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
  var data, records, state = {sort: 'score', desc: true, query: '', selected: null};
  var tipAnchor = null, resizeTimer;
  function hideTip() {
    byId('tooltip').hidden = true;
    if (tipAnchor) tipAnchor.removeAttribute('aria-describedby');
    tipAnchor = null;
  }
  function showTip(anchor, text) {
    hideTip();
    var tip = byId('tooltip');
    tip.textContent = '';
    tip.className = 'tooltip';
    if (anchor.parentNode === byId('scatter')) {
      tip.className += ' scores-only';
      each(text.split('\n'), function (line) {
        var split = line.indexOf(' '), row = document.createElement('div'), value = document.createElement('b');
        row.textContent = line.slice(0, split + 1);
        value.textContent = line.slice(split + 1);
        row.appendChild(value); tip.appendChild(row);
      });
    } else {
      tip.textContent = text;
    }
    tip.hidden = false; tipAnchor = anchor;
    anchor.setAttribute('aria-describedby', 'tooltip');
    var r = anchor.getBoundingClientRect(), t = tip.getBoundingClientRect();
    if (anchor.parentNode === byId('scatter')) {
      var cx = (r.left + r.right) / 2;
      var below = r.bottom + 6;
      tip.style.left = Math.max(12, Math.min(cx - t.width/2, window.innerWidth - t.width - 12)) + 'px';
      tip.style.top = Math.max(12, below + t.height < window.innerHeight - 12 ? below : r.top - t.height - 8) + 'px';
      return;
    }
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
  function scoreText(r) {
    return '同购得分 ' + r.display.sr_weight3 +
      '\n承接得分 ' + r.display.contribution_weight3 +
      '\n综合得分 ' + r.display.score3;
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
      elem('circle', {cx: x(r.sr), cy: y(r.inbound), r: 14, fill: 'transparent'}, undefined, point);
      elem('circle', {cx: x(r.sr), cy: y(r.inbound), r: r.rank <= 3 ? 8 : 6, 'class': 'dot'}, undefined, point);
      bindTip(point, scoreText(r));
      point.addEventListener('mousemove', function () {
        if (tipAnchor !== point) showTip(point, scoreText(r));
      });
      point.addEventListener('click', function () { hideTip(); select(r.asin); });
      point.addEventListener('keydown', function (ev) {
        if (ev.key === 'Enter' || ev.key === ' ' || ev.keyCode === 13 || ev.keyCode === 32) {
          ev.preventDefault(); hideTip(); select(r.asin);
        }
      });
    });
    // Same label offsets and collision rules as the pre-rendered scatter plot.
    var used = [], leaders = records.slice(0, 3);
    each(leaders, function (r) {
      var label = width >= 680 && r.asin.length <= 14 ? r.asin : '#' + r.rank;
      var px = x(r.sr), py = y(r.inbound), span = label.length * 8 + 4;
      var side = px - 15 - span >= left ? -1 : 1;
      var steps = [0, -18, 18, -36, 36, -54, 54];
      function place(sx, mid, sign) {
        elem('text', {x: sx, y: mid+4, 'text-anchor': sign < 0 ? 'end' : 'start', 'class': 'top-label'}, label);
      }
      for (var k = 0; k < steps.length; k++) {
        var mid = py + steps[k];
        if (mid < top+3 || mid > bottom-3) continue;
        for (var sign = side, pass = 0; pass < 2; pass++, sign = -side) {
          var sx = px+sign*15, a = sign < 0 ? sx-span : sx, b = a+span, hit = false;
          if (a < left || b > width-4) continue;
          each(used, function (box) {
            if (a < box[1]+4 && b > box[0]-4 && Math.abs(mid-box[2]) < 20) hit = true;
          });
          each(leaders, function (t) {
            if (a-10 < x(t.sr) && x(t.sr) < b+10 && Math.abs(mid-y(t.inbound)) < 16) hit = true;
          });
          if (!hit) {
            used.push([a,b,mid]); place(sx,mid,sign); return;
          }
        }
      }
      place(px+side*15,py,side);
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
  function enableFlows() {
    var picks = [byId('flowSelect0'), byId('flowSelect1')], reset = byId('flowReset');
    var overview = byId('flowOverview'), focusBox = byId('flowFocus'), hint = byId('flowHint');
    var savedHint = hint.cloneNode(true), expand = byId('flowExpand'), activeSide = -1, full = false;
    var rows = byId('flowRows').rows, flowDetail = byId('flowDetail');
    var kinds = {self: '买回本 ASIN', cross: '其他投放 ASIN 承接', outside: '仅在购买列出现'};
    var ns = 'http://www.w3.org/2000/svg';
    function child(parent, tag, cls, value) {
      var el = document.createElement(tag);
      el.className = cls;
      if (value != null) el.textContent = value;
      parent.appendChild(el);
      return el;
    }
    function choose(side, name) {
      var options = picks[side].options;
      for (var i = 1; i < options.length; i++) {
        if (options[i].textContent === name) {
          picks[side].selectedIndex = i;
          switchSide(side);
          return;
        }
      }
    }
    function wire(graph) {
      var bands = graph.querySelectorAll('.flow-band'), nodes = graph.querySelectorAll('.flow-node');
      function dim() {
        graph.className = 'flow-graph';
        each(nodes, function (el) { el.classList.remove('lit'); });
        each(bands, function (el) { el.classList.remove('lit'); });
        hideTip();
      }
      function light(band, side, index) {
        dim();
        graph.className = 'flow-graph tracing';
        var matches = [{}, {}];
        each(bands, function (path) {
          if (band ? path === band : attr(path, side ? 'data-right' : 'data-left') === index) {
            path.classList.add('lit');
            matches[0][attr(path, 'data-left')] = true;
            matches[1][attr(path, 'data-right')] = true;
          }
        });
        each(nodes, function (el) {
          if (matches[attr(el, 'data-end')][attr(el, 'data-idx')]) el.classList.add('lit');
        });
      }
      each(nodes, function (el) {
        var side = Number(attr(el, 'data-end')), index = attr(el, 'data-idx');
        function trace() { light(null, side, index); }
        el.addEventListener('mouseenter', trace);
        el.addEventListener('focus', trace);
        el.addEventListener('mouseleave', dim);
        el.addEventListener('blur', dim);
        if (el.tagName === 'BUTTON') el.addEventListener('click', function () {
          dim(); choose(side, el.querySelector('.flow-name').textContent);
        });
      });
      each(bands, function (path) {
        var title = path.querySelector('title');
        if (!title) return;
        var label = title.textContent;
        path.setAttribute('aria-label', label);
        path.removeChild(title);
        function trace() { light(path); showTip(path, label); }
        path.addEventListener('mouseenter', trace);
        path.addEventListener('mouseleave', dim);
        path.addEventListener('click', trace);
      });
      document.addEventListener('keydown', clearTrace);
      function clearTrace(e) {
        if (e.key === 'Escape' || e.keyCode === 27) dim();
      }
      function outside(e) { if (graph.classList.contains('tracing') && !graph.contains(e.target)) dim(); }
      document.addEventListener('touchstart', outside);
      graph.cleanup = function () {
        document.removeEventListener('keydown', clearTrace);
        document.removeEventListener('touchstart', outside);
        dim();
      };
    }
    function compactFlows(side, name, subset) {
      // Membership comes from the validated generator, never from viewport size.
      var views = data.sankey.focus[side], other = 1 - side, parts = [], merged = 0, self = false;
      function single(row) {
        return {name: row[other], count: row[2], kind: row[3], out: row[4], incoming: row[5]};
      }
      var plan = Object.prototype.hasOwnProperty.call(views, name) ? views[name] : null;
      if (plan && !full) {
        each(plan, function (ids) {
          var row = subset[ids[0]];
          if (ids.length === 1) {
            parts.push(single(row));
            if (row[3] === 'self') self = true;
            return;
          }
          var amount = 0, kind = row[3];
          each(ids, function (i) { amount += subset[i][2]; });
          var advertised = other === 0 || kind === 'cross';
          if (advertised) merged = ids.length;
          parts.push({kind: kind, count: amount, grouped: ids.length,
                      name: (advertised ? '其余投放' : '仅购买') + '（' + ids.length + '）'});
        });
      } else {
        each(subset, function (row) { parts.push(single(row)); });
      }
      return {parts: parts, grouped: !!plan, merged: merged, hasSelf: self};
    }
    function focusedGraph(side, name, subset, total, compact) {
      var other = 1 - side, parts = compact.parts;
      var graph = document.createElement('div'), height = 4, used = 0, offset = 2;
      var scale = (parts.length <= 3 ? 208 : 300) / total;
      graph.className = 'flow-graph';
      each(parts, function (item) {
        item.size = item.count * scale;
        item.span = Math.max(item.size, 40);
        height += item.span + 14;
      });
      height -= 14;
      graph.style.height = height + 'px';
      var left = child(graph, 'div', 'flow-side flow-side-0'), svg = document.createElementNS(ns, 'svg');
      svg.setAttribute('class', 'flow-svg'); svg.setAttribute('preserveAspectRatio', 'none');
      svg.setAttribute('viewBox', '0 0 1000 ' + height); svg.setAttribute('role', 'img');
      svg.setAttribute('aria-label', name + (side ? ' 的成交来源' : ' 的购买去向'));
      graph.appendChild(svg);
      var columns = [left, child(graph, 'div', 'flow-side flow-side-1')];
      function node(end, index, label, volume, mid, ext, clickable) {
        var el = child(columns[end], clickable ? 'button' : 'div', 'flow-node' + (ext ? ' ext' : ''));
        if (clickable) el.type = 'button';
        el.setAttribute('data-end', end); el.setAttribute('data-idx', index);
        el.style.top = mid + 'px'; el.title = label + ' · ' + n(volume) + ' 次';
        child(el, 'span', 'flow-name', label); child(el, 'strong', '', n(volume));
        child(el, 'i', '').style.height = (volume * scale) + 'px';
      }
      node(side, 0, name, total, height / 2, side === 1 && subset[0][3] === 'outside', false);
      each(parts, function (item, i) {
        var center = offset + item.span / 2, mid = center - item.size / 2;
        var start = (height - total * scale) / 2 + used * scale;
        var a = side === 0 ? start : mid, b = side === 0 ? mid : start;
        node(other, i, item.name, item.count, center, other === 1 && item.kind === 'outside', !item.grouped);
        var band = document.createElementNS(ns, 'path');
        band.setAttribute('class', 'flow-band ' + item.kind);
        band.setAttribute('data-left', side ? i : 0); band.setAttribute('data-right', side ? 0 : i);
        band.setAttribute('data-count', item.count);
        band.setAttribute('d', 'M0 ' + a + ' C460 ' + a + ' 540 ' + b + ' 1000 ' + b +
          ' v' + item.size + ' C540 ' + (b + item.size) + ' 460 ' + (a + item.size) + ' 0 ' + (a + item.size) + ' Z');
        var title = document.createElementNS(ns, 'title');
        title.textContent = (side ? item.name + ' → ' + name : name + ' → ' + item.name) +
          '\n' + kinds[item.kind] + ' · ' + n(item.count) + ' 次' +
          (item.grouped ? '' : '\n占该来源 ' + item.out + ' · 占该去向 ' + item.incoming);
        band.appendChild(title); svg.appendChild(band);
        used += item.count; offset += item.span + 14;
      });
      wire(graph);
      return graph;
    }
    function refresh() {
      hideTip();
      var side = activeSide, selected = side === -1 ? null : picks[side].options[picks[side].selectedIndex].textContent;
      var subset = [], total = 0, sums = {self: 0, cross: 0, outside: 0};
      each(data.flows, function (row) {
        if (side === -1 || row[side] === selected) {
          total += row[2]; sums[row[3]] += row[2]; subset.push(row);
        }
      });
      var compact = side === -1 ? null : compactFlows(side, selected, subset);
      var graph = compact ? focusedGraph(side, selected, subset, total, compact) : null;
      if (focusBox.firstChild) focusBox.firstChild.cleanup();
      clear(focusBox);
      if (graph) focusBox.appendChild(graph);
      focusBox.hidden = !graph; overview.hidden = !!graph; reset.disabled = !graph;
      each(['self','cross','outside'], function (kind) { byId('flow-' + kind).textContent = n(sums[kind]); });
      byId('flowTotal').textContent = n(total) + ' 次';
      byId('flowCount').textContent = n(subset.length) + ' 条';
      each(data.flows, function (flow, i) { rows[i].hidden = side !== -1 && flow[side] !== selected; });
      flowDetail.querySelector('.flow-scroll').scrollTop = 0;
      byId('flowRule').hidden = full;
      expand.hidden = !compact || !compact.grouped;
      expand.textContent = full ? '收起流向' : '展开全部 ' + subset.length + ' 条流向';
      if (graph) {
        var notice = '';
        if (full) notice = '已展开全部流向。';
        else if (compact.merged) {
          var keep = data.sankey.contract.max_advertised_nodes - 1;
          notice = (compact.hasSelf ? '单列自购和成交次数最多的其他 ' + (keep - 1) + ' 个投放 ASIN' :
                    '按成交次数单列前 ' + keep + ' 个投放 ASIN') + '，其余 ' + compact.merged + ' 个合并显示。';
        }
        hint.textContent = (side ? '购买 ' : '投放 ') + selected + (side ? ' 的成交来自 ' : ' 后买到 ') +
          subset.length + ' 个 ASIN。' + notice;
      } else {
        hint.parentNode.replaceChild(savedHint.cloneNode(true), hint);
        hint = byId('flowHint');
      }
    }
    function switchSide(side) {
      activeSide = side;
      if (side >= 0 && !picks[side].selectedIndex) activeSide = -1;
      each(picks, function (pick, i) { if (i !== activeSide) pick.selectedIndex = 0; });
      full = false; refresh();
    }
    wire(overview.querySelector('.flow-graph'));
    each(picks, function (pick, i) {
      pick.selectedIndex = 0;
      pick.addEventListener('change', function () { switchSide(i); });
    });
    reset.addEventListener('click', function () { switchSide(-1); });
    expand.addEventListener('click', function () {
      full = !full; refresh();
      if (!full) byId('flowCard').scrollIntoView();
    });
  }
  try {
    data = JSON.parse(byId('dashboardData').textContent); records = data.records;
    if (!records || !records.length) return;
    renderScatter();
    enableFlows();
    each(document.querySelectorAll('[data-help]'), function (el) {
      var text = attr(el, 'data-help').replace(/\\n/g, '\n');
      bindTip(el, text); el.addEventListener('click', function () { showTip(el, text); });
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' || e.keyCode === 27) hideTip(); });
    document.addEventListener('mousedown', function (e) { if (tipAnchor && !tipAnchor.contains(e.target)) hideTip(); });
    document.addEventListener('touchstart', function (e) { if (tipAnchor && !tipAnchor.contains(e.target)) hideTip(); });
    window.addEventListener('scroll', hideTip, true);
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
