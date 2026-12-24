"""Portable AMC validation and deterministic rendering; Python 3.10+, stdlib only."""
from __future__ import annotations
import argparse
import base64
import csv
import hashlib
from html import escape
import io
import json
import math
import re
import sys
from collections import defaultdict
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("asin_in_creative", "asin_purchased", "occurrences")
MAX_SAFE = 2**53 - 1
TITLE = "Creative ASIN impact analysis 多变体广告投放分析看板"
SANKEY = {"version": "1.0.0", "max_advertised_nodes": 6, "purchase_node_limit": 7}
STATIC_KEYS = ("flow_panel", "kpi_occurrences", "kpi_rows", "kpi_asins", "kpi_inbound", "winner_asin", "winner_context",
               "winner_score", "leaders", "zero_guide", "scatter_wide", "scatter_mobile",
               "detail_summary", "visible_count", "table_rows", "rounding_note", "source_foot")

class GateError(ValueError):
    pass

def digest(data):
    return hashlib.sha256(data).hexdigest()

def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")

def load_bundle(root=ROOT):
    raw = (root / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("version"), str):
        raise GateError("包清单格式无效。")
    if manifest.get("sankey_contract") != SANKEY:
        raise GateError("桑基图分组契约版本或阈值与程序不匹配。")
    needed = {"references/sankey-contract.md", "scripts/creative_asin_dashboard.py", "assets/dashboard_template.html", "assets/header_logo.jpg",
              "assets/dashboard_interactions.js",
              "SKILL.md", "agents/openai.yaml", "references/data-contract.md", "references/layout-contract.md"}
    hashes = manifest.get("sha256", {})
    if not isinstance(hashes, dict) or not needed.issubset(hashes):
        raise GateError("包清单缺少必需文件；请重新安装完整 Skill。")
    files = {}
    for name, expected in hashes.items():
        if not isinstance(name, str) or not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise GateError("包清单文件名或 SHA-256 格式无效。")
        path = (root / name).resolve()
        if not path.is_relative_to(root.resolve()):
            raise GateError("包清单包含越界路径。")
        content = path.read_bytes()
        if digest(content) != expected:
            raise GateError(f"完整性校验失败：{name}；请恢复原始 Skill 包。")
        files[name] = content
    template = files["assets/dashboard_template.html"].decode("utf-8")
    tokens = ["__DASHBOARD_DATA__", "__HEADER_LOGO_DATA__", "__DASHBOARD_SCRIPT__"]
    tokens.extend("__STATIC_" + key.upper() + "__" for key in STATIC_KEYS)
    if any(template.count(t) != 1 for t in tokens):
        raise GateError("固定模板的数据插槽无效。")
    return {"manifest": manifest, "fingerprint": digest(raw), "files": files, "template": template}

def validate_csv_quotes(text):
    """Reject bare quotes which csv.reader(strict=True) otherwise accepts."""
    state, line = "start", 1
    for char in text:
        if state == "quoted":
            if char == '"':
                state = "closed"
        elif state == "closed":
            if char == '"':
                state = "quoted"
            elif char in ",\r\n":
                state = "start"
            else:
                raise ValueError(f"第 {line} 行：带引号字段结束后有非法字符。")
        elif char == '"':
            if state != "start":
                raise ValueError(f"第 {line} 行：未加引号的字段中出现裸双引号。")
            state = "quoted"
        elif char in ",\r\n":
            state = "start"
        else:
            state = "plain"
        if char == "\n":
            line += 1
    if state == "quoted":
        raise ValueError(f"第 {line} 行：双引号未闭合。")

def inspect_source(source, bundle):
    raw = source.read_bytes()
    report = {"schema_version": 1, "status": "blocked", "source_name": source.name,
              "source_sha256": digest(raw), "skill_version": bundle["manifest"]["version"],
              "package_sha256": bundle["fingerprint"], "required_columns": list(REQUIRED),
              "errors": [], "excluded_rows": [], "summary": {}}
    errors = report["errors"]
    if source.suffix.lower() != ".csv":
        errors.append({"code": "file_type", "message": "仅接受 CSV，请重新导出 Creative ASIN impact analysis CSV。"})
        return report, None
    try:
        encoding = "utf-16" if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = raw.decode(encoding)
        if "\x00" in text:
            raise ValueError("文件含空字节，无法识别为 CSV。")
        validate_csv_quotes(text)
        # Ignore-column payloads must not trip csv's small default field limit.
        csv.field_size_limit(max(csv.field_size_limit(), len(text)))
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        header = next(reader, None)
        if not header:
            raise ValueError("CSV 缺少表头。")
        header = [h.strip() for h in header]
        missing = [k for k in REQUIRED if k not in header]
        duplicate = [k for k in REQUIRED if header.count(k) > 1]
        if missing or duplicate:
            errors.append({"code": "columns", "message": "必需字段缺失或重复。", "missing": missing, "duplicate": duplicate})
            return report, None
        indices = [header.index(k) for k in REQUIRED]
        report["encoding"] = encoding
        report["ignored_columns"] = [h for h in header if h not in REQUIRED]
        pairs, sources = defaultdict(int), set()
        valid_rows = raw_rows = total = 0
        for row in reader:
            raw_rows += 1
            line = reader.line_num
            if not row:
                report["excluded_rows"].append({"line": line, "reasons": ["blank_line"]})
                continue
            if len(row) != len(header):
                errors.append({"code": "row_width", "line": line, "message": "行字段数与表头不一致。"})
                continue
            x, y, value = (row[i].strip() for i in indices)
            if x:
                sources.add(x)
            reasons = []
            if not x:
                reasons.append("empty_asin_in_creative")
            if not y:
                reasons.append("empty_asin_purchased")
            try:
                count = Decimal(value)
                if not count.is_finite():
                    reasons.append("nonfinite_occurrences")
                elif count < 0 or count != count.to_integral_value():
                    errors.append({"code": "count_format", "line": line, "message": "occurrences 必须是非负整数；禁止负数、小数和截断取整。"})
                elif count > MAX_SAFE:
                    errors.append({"code": "count_range", "line": line, "message": "计数超过离线看板安全整数范围。"})
            except InvalidOperation:
                count = None
                reasons.append("invalid_occurrences")
            if reasons:
                report["excluded_rows"].append({"line": line, "asin_in_creative": x, "asin_purchased": y,
                                               "occurrences": value, "reasons": reasons})
                continue
            if count is None or count < 0 or count > MAX_SAFE or count != count.to_integral_value():
                continue
            integer = int(count)
            pairs[x, y] += integer
            valid_rows += 1
            total += integer
    except (UnicodeError, csv.Error, ValueError) as exc:
        errors.append({"code": "csv_structure", "message": str(exc)})
        return report, None
    outbound, inbound, self_purchase = defaultdict(int), defaultdict(int), defaultdict(int)
    external = 0
    for (x, y), value in pairs.items():
        outbound[x] += value
        if x == y:
            self_purchase[x] += value
        elif y in sources:
            inbound[y] += value
        else:
            external += value
    inbound_total = sum(inbound.values())
    report["summary"] = {"raw_rows": raw_rows, "valid_rows": valid_rows, "excluded_rows": len(report["excluded_rows"]),
                         "valid_occurrences": total, "source_asins": sorted(sources), "asin_count": len(sources), "inbound_total": inbound_total}
    if not valid_rows:
        errors.append({"code": "no_valid_rows", "message": "排除无效行后没有有效数据。"})
    if total > MAX_SAFE:
        errors.append({"code": "total_range", "message": "有效计数总和超过 JavaScript 安全整数范围。"})
    empty_sources = sorted(a for a in sources if outbound[a] <= 0)
    if empty_sources:
        errors.append({"code": "zero_outbound", "asins": empty_sources, "message": "投放 ASIN 无有效成交分母，无法计算同购率；不能静默删除该评分对象。"})
    if inbound_total <= 0:
        errors.append({"code": "zero_inbound", "message": "集合内承接总量为零，承接贡献度及加权得分无定义。"})
    if errors:
        return report, None
    report["status"] = "ready"
    return report, {"sources": sorted(sources), "outbound": outbound, "inbound": inbound,
                    "self_purchase": self_purchase, "external": external, "pairs": pairs}

def round_percent_hundredths(ratio):
    v = ratio * 10000
    return (v.numerator * 2 + v.denominator) // (2 * v.denominator)

def percent_text(ratio, decimals=2):
    scaled = ratio * 100 * 10**decimals
    rounded = (scaled.numerator * 2 + scaled.denominator) // (2 * scaled.denominator)
    whole, fraction = divmod(rounded, 10**decimals)
    return f"{whole}.{fraction:0{decimals}d}%"

def calculate(report, model):
    if report["status"] != "ready" or model is None:
        raise GateError("报表未通过验证，禁止计算和生成看板。")
    summary = report["summary"]
    inbound_total = summary["inbound_total"]
    records, ratios = [], []
    for asin in model["sources"]:
        sr = Fraction(model["self_purchase"][asin], model["outbound"][asin])
        contribution = Fraction(model["inbound"][asin], inbound_total)
        score = (sr + contribution)/2
        ratios.append(contribution)
        records.append({"asin": asin, "sr": float(sr*100), "inbound": model["inbound"][asin],
                        "contribution": float(contribution*100), "score": float(score*100),
                        "self_purchase": model["self_purchase"][asin], "outbound": model["outbound"][asin],
                        "display": {"sr": percent_text(sr), "contribution": percent_text(contribution),
                                    "score": percent_text(score), "score3": percent_text(score, 3),
                                    "sr_weight3": percent_text(sr/2, 3), "contribution_weight3": percent_text(contribution/2, 3)},
                        "_sr": sr, "_score": score})
    records.sort(key=lambda r: (-r["_score"], -r["_sr"], -r["inbound"], r["asin"]))
    sr_order = {value: i for i, value in enumerate(sorted({r["_sr"] for r in records}))}
    score_order = {value: i for i, value in enumerate(sorted({r["_score"] for r in records}))}
    for rank, record in enumerate(records, 1):
        record["rank"] = rank
        record["sort_values"] = {"sr": sr_order[record["_sr"]], "score": score_order[record["_score"]], "contribution": record["inbound"]}
        del record["_sr"], record["_score"]
    self_total = sum(model["self_purchase"].values())
    if sum(ratios) != 1 or self_total + inbound_total + model["external"] != summary["valid_occurrences"]:
        raise GateError("内部汇总校验失败，禁止生成看板。")
    stats = {k: summary[k] for k in ("raw_rows", "valid_rows", "excluded_rows", "valid_occurrences", "asin_count", "inbound_total")}
    stats.update(self_total=self_total, external_total=model["external"], contribution_total=float(sum(ratios)*100),
                 displayed_contribution_total=sum(round_percent_hundredths(r) for r in ratios)/100)
    flows = purchase_flows(model, stats)
    return {"source_name": report["source_name"], "records": records, "stats": stats,
            "chart": chart_scales(records), "flows": flows,
            "sankey": {"contract": SANKEY, "focus": focus_plans(flows, set(model["sources"]))}}

FLOW_LABELS = {"self": "买回本 ASIN", "cross": "其他投放 ASIN 承接", "outside": "仅在购买列出现"}

def purchase_flows(model, stats):
    """Classify original pairs before grouping so 'other' never implies a self purchase."""
    sources = set(model["sources"])
    targets, sent, received = defaultdict(int), defaultdict(int), defaultdict(int)
    for (a, b), value in model["pairs"].items():
        if value:
            targets[b] += value
    flows = []
    totals = defaultdict(int)
    for (a, b), value in sorted(model["pairs"].items(), key=lambda item: (-item[1], item[0])):
        if not value:
            continue
        kind = "self" if a == b else "cross" if b in sources else "outside"
        sent[a] += value
        if kind == "cross":
            received[b] += value
        totals[kind] += value
        flows.append([a, b, value, kind, percent_text(Fraction(value, model["outbound"][a])),
                      percent_text(Fraction(value, targets[b]))])
    if (sum(totals.values()) != stats["valid_occurrences"] or
            [totals[k] for k in FLOW_LABELS] != [stats["self_total"], stats["inbound_total"], stats["external_total"]] or
            any(sent[a] != model["outbound"][a] or received[a] != model["inbound"][a] for a in sources)):
        raise GateError("桑基图与评分统计不一致。")
    return flows

def chart_scales(records):
    positive = [r["inbound"] for r in records if r["inbound"] > 0]
    low_exp, high_exp = len(str(min(positive)))-1, len(str(max(positive)))-1
    y_min, base = 10**low_exp, 10**high_exp
    y_max = next(m*base for m in (1, 1.2, 1.5, 2, 3, 5, 10) if m*base > max(positive))
    ticks = [m*10**e for e in range(low_exp, high_exp+2) for m in (1, 3) if y_min <= m*10**e <= y_max]
    return {"score_max": max(10, math.ceil(max(r["score"] for r in records)/10)*10),
            "sr_max": max(10, math.ceil(max(r["sr"] for r in records)/10)*10),
            "inbound_min": y_min, "inbound_max": y_max, "inbound_ticks": ticks,
            "has_zero": any(r["inbound"] == 0 for r in records)}

def number_text(value):
    return format(value, ",")

def detail_text(record):
    d = record["display"]
    return f'同购得分 {d["sr_weight3"]}\n承接得分 {d["contribution_weight3"]}\n综合得分 {d["score3"]}'

def static_scatter(data, width, height):
    """Use the same data scales as the interactive SVG; render before JavaScript."""
    c, records = data["chart"], data["records"]
    left, top = (48 if width < 400 else 60), 24
    w, h = width - left - 22, height - top - 57
    bottom, zero_gap = top + h, 24 if c["has_zero"] else 0
    def x(value):
        return left + value / c["sr_max"] * w
    def y(value):
        return bottom if value == 0 else top + h - zero_gap - (
            (math.log(value) - math.log(c["inbound_min"])) /
            (math.log(c["inbound_max"]) - math.log(c["inbound_min"])) * (h - zero_gap))
    def element(tag, attributes, text=""):
        attrs = " ".join(f'{key}="{escape(str(value), quote=True)}"' for key, value in attributes.items())
        return f'<{tag} {attrs}>{escape(str(text))}</{tag}>'
    parts = [element("text", {"x": left, "y": 13, "class": "axis-title"},
                     "承接数量（次，0 单独展示）" if c["has_zero"] else "承接数量（次，对数刻度）")]
    limit = 5 if width < 400 else 8
    ticks = [v for i, v in enumerate(c["inbound_ticks"])
             if len(c["inbound_ticks"]) <= limit or i % math.ceil(len(c["inbound_ticks"]) / limit) == 0]
    for tick in ([0] if c["has_zero"] else []) + ticks:
        label = (format(tick, ".0e").replace("e+0", "e").replace("e+", "e") if tick >= 10**9 else
                 f"{tick/10**6:g}M" if tick >= 10**6 else f"{tick/1000:g}k" if tick >= 100000 else number_text(tick))
        parts.extend([element("line", {"x1": left, "y1": y(tick), "x2": left+w, "y2": y(tick), "class": "grid"}),
                      element("text", {"x": left-9, "y": y(tick)+4, "text-anchor": "end"}, label)])
    for i in range(6):
        tick = i * c["sr_max"] / 5
        parts.extend([element("line", {"x1": x(tick), "y1": top, "x2": x(tick), "y2": bottom, "class": "grid"}),
                      element("text", {"x": x(tick), "y": bottom+20, "text-anchor": "middle"}, f"{tick:g}")])
    parts.extend([element("line", {"x1": left, "y1": top, "x2": left, "y2": bottom, "class": "axis"}),
                  element("line", {"x1": left, "y1": bottom, "x2": left+w, "y2": bottom, "class": "axis"}),
                  element("text", {"x": left+w/2, "y": height-7, "text-anchor": "middle", "class": "axis-title"}, "同购率 SR（%）")])
    for r in reversed(records):
        parts.append(f'<g class="point{" top" if r["rank"] == 1 else ""}" data-asin="{escape(r["asin"], quote=True)}">')
        parts.append(element("title", {}, detail_text(r)))
        parts.append(element("circle", {"cx": x(r["sr"]), "cy": y(r["inbound"]), "r": 14, "fill": "transparent"}))
        parts.append(element("circle", {"cx": x(r["sr"]), "cy": y(r["inbound"]), "r": 8 if r["rank"] <= 3 else 6, "class": "dot"}))
        parts.append("</g>")
    # Locate labels, never displace the data points. Mirror this in renderScatter.
    used = []
    for r in records[:3]:
        label = r["asin"] if width >= 680 and len(r["asin"]) <= 14 else f'#{r["rank"]}'
        px, py = x(r["sr"]), y(r["inbound"])
        span = 8 * len(label) + 4
        side = -1 if px - 15 - span >= left else 1
        def position():
            for shift in (0, -18, 18, -36, 36, -54, 54):
                mid = py + shift
                if not top + 3 <= mid <= bottom - 3:
                    continue
                for sign in (side, -side):
                    sx = px + sign * 15
                    a, b = (sx - span, sx) if sign < 0 else (sx, sx + span)
                    if a < left or b > width - 4:
                        continue
                    if any(a < end+4 and b > start-4 and abs(mid-yy) < 20 for start, end, yy in used):
                        continue
                    if any(a-10 < x(t["sr"]) < b+10 and abs(mid-y(t["inbound"])) < 16 for t in records[:3]):
                        continue
                    used.append((a, b, mid))
                    return sx, mid+4, "end" if sign < 0 else "start"
            return px+side*15, py+4, "end" if side < 0 else "start"
        sx, sy, anchor = position()
        parts.append(element("text", {"x": sx, "y": sy, "text-anchor": anchor, "class": "top-label"}, label))
    return "".join(parts)

def flow_groups(amounts, sources, focus=None):
    """Single grouping rule shared by overview columns and every selectable ASIN."""
    names = sorted((x for x in amounts if amounts[x] > 0), key=lambda x: (-amounts[x], x))
    inside = [x for x in names if x in sources]
    outside = [x for x in names if x not in sources]
    retained = set(inside)
    if len(inside) > SANKEY["max_advertised_nodes"]:
        limit = SANKEY["max_advertised_nodes"] - 1
        priority = [focus] if focus in retained else []
        ranked = priority + [x for x in inside if x != focus]
        retained = set(ranked[:limit])
    tail = [x for x in inside if x not in retained]
    merge_outside = len(names) > SANKEY["purchase_node_limit"] and len(outside) > 1
    groups = [[x] for x in names if x in retained or (x not in sources and not merge_outside)]
    if tail:
        groups.append(tail)
    if merge_outside:
        groups.append(outside)
    if (set(x for g in groups for x in g) != set(names) or sum(map(len, groups)) != len(names)
            or len(tail) == 1 or (focus in inside and focus not in retained)):
        raise GateError("桑基图分组校验失败。")
    return names, groups

def focus_plans(flows, sources):
    """Store compact plans as indices in each filtered list. No client-side ranking."""
    plans = []
    for side in (0, 1):
        amounts = defaultdict(dict)
        for row in flows:
            amounts[row[side]][row[1-side]] = row[2]
        views = {}
        for focus, counts in amounts.items():
            order = {x: i for i, x in enumerate(counts)}
            _, groups = flow_groups(counts, sources, focus)
            # Unmerged views already follow the sorted pair order.
            if len(groups) < len(counts):
                groups.sort(key=lambda g: (len(g) > 1, g[0] not in sources if len(g) > 1 else False, order[g[0]]))
                views[focus] = [[order[x] for x in group] for group in groups]
        plans.append(views)
    return plans

def flow_overview(flows):
    amounts = [defaultdict(int), defaultdict(int)]
    for a, b, count, *_ in flows:
        amounts[0][a] += count
        amounts[1][b] += count
    sources = set(amounts[0])
    ranks, groups = [], []
    for side in amounts:
        names, grouped = flow_groups(side, sources)
        ranks.append(names)
        groups.append(grouped)
    # Align the two ends of major self-purchases.
    left = {g[0]: i for i, g in enumerate(groups[0]) if len(g) == 1}
    groups[1].sort(key=lambda g: (g[0] not in sources, len(g) > 1,
                                  left.get(g[0], len(left)) if len(g) == 1 else len(left)))
    nodes, indices = [], []
    for i, side in enumerate(groups):
        column, lookup = [], {}
        for j, group in enumerate(side):
            for asin in group:
                lookup[asin] = j
            external = group[0] not in sources
            title = ("仅购买" if external else "其余投放") + f"（{len(group)}）"
            column.append({"label": group[0] if len(group) == 1 else title,
                           "single": len(group) == 1, "external": external,
                           "count": sum(amounts[i][x] for x in group)})
        nodes.append(column)
        indices.append(lookup)
    bundles = defaultdict(int)
    for a, b, count, kind, *_ in flows:
        bundles[indices[0][a], indices[1][b], kind] += count
    return ranks, nodes, bundles

def flow_graph(nodes, bundles, total):
    # A common count-to-pixel scale keeps both ends of every ribbon equal.
    scale = (208 if max(map(len, nodes)) <= 3 else 300) / total
    for column in nodes:
        for node in column:
            node["size"] = node["count"] * scale
            node["span"] = max(40, node["size"])
    heights = [sum(n["span"] + 14 for n in side) - 14 for side in nodes]
    height = max(heights) + 4
    columns = []
    for side, column in enumerate(nodes):
        top = (height - heights[side]) / 2
        labels = []
        for i, node in enumerate(column):
            mid = top + node["span"] / 2
            size = node["size"]
            node["start"] = mid - size/2
            node["used"] = 0
            top += node["span"] + 14
            name = escape(node["label"], quote=True).replace("\r", "&#13;")
            cls = " ext" if node["external"] else ""
            tag = "button" if node["single"] else "div"
            action = ' type="button" disabled data-enhance-control' if node["single"] else ""
            labels.append(
                f'<{tag}{action} class="flow-node{cls}" data-end="{side}" data-idx="{i}" '
                f'style="top:{mid:.4f}px" title="{name}"><span class="flow-name">{name}</span>'
                f'<strong>{number_text(node["count"])}</strong><i style="height:{size:.6f}px"></i></{tag}>')
        columns.append(f'<div class="flow-side flow-side-{side}">{"".join(labels)}</div>')
    paths = []
    # Iterate by target within each source and by source within each target.
    for (i, j, kind), count in sorted(bundles.items()):
        a, b = nodes[0][i], nodes[1][j]
        y0, y1 = (n["start"] + n["used"] * scale for n in (a, b))
        a["used"] += count
        b["used"] += count
        thick = count * scale
        d = (f'M0 {y0:.6f} C460 {y0:.6f} 540 {y1:.6f} 1000 {y1:.6f} '
             f'v{thick:.12f} C540 {y1+thick:.6f} 460 {y0+thick:.6f} 0 {y0+thick:.6f} Z')
        desc = (f'{a["label"]} → {b["label"]}\n{FLOW_LABELS[kind]} · {number_text(count)} 次\n'
                f'占该来源 {percent_text(Fraction(count, a["count"]))} · 占该去向 {percent_text(Fraction(count, b["count"]))}')
        paths.append((count, f'<path class="flow-band {kind}" data-left="{i}" data-right="{j}" '
                      f'data-count="{count}" d="{d}"><title>{escape(desc)}</title></path>'))
    if any(n["used"] != n["count"] for col in nodes for n in col):
        raise GateError("桑基图节点流量校验失败。")
    ribbons = "".join(path for _, path in sorted(paths, reverse=True))
    return (f'<div class="flow-graph" style="height:{height:.4f}px">{columns[0]}'
            f'<svg class="flow-svg" role="img" aria-label="投放 ASIN 到购买 ASIN 的成交去向" '
            f'viewBox="0 0 1000 {height:.4f}" preserveAspectRatio="none">{ribbons}</svg>{columns[1]}</div>')

def flow_panel(data):
    flows, stats = data["flows"], data["stats"]
    ranks, nodes, bundles = flow_overview(flows)
    selectors = []
    for i, label in enumerate(("投放 ASIN", "购买 ASIN")):
        options = "".join(f'<option value="{k}">{escape(name)}</option>' for k, name in enumerate(ranks[i])).replace("\r", "&#13;")
        selectors.append(f'<label>{label}<select id="flowSelect{i}" disabled data-enhance-control>'
                         f'<option value="">全部 {len(ranks[i])} 个</option>{options}</select><i class="caret" aria-hidden="true"></i></label>')
    legend = "".join(f'<span><i class="swatch {kind}"></i>{FLOW_LABELS[kind]} '
                     f'<b id="flow-{kind}">{number_text(count)}</b></span>'
                     for kind, count in zip(FLOW_LABELS, (stats["self_total"], stats["inbound_total"], stats["external_total"])))
    rows = "".join(
        f'<tr><td>{escape(a)}</td><td>{escape(b)}</td><td><i class="swatch {kind}"></i>{FLOW_LABELS[kind]}</td>'
        f'<td>{number_text(v)}</td><td>{out_share}</td><td>{in_share}</td></tr>'
        for a, b, v, kind, out_share, in_share in flows)
    limit = SANKEY["max_advertised_nodes"]
    rule = (f"每侧有成交的投放 ASIN 不超过 {limit} 个时全部单列。{limit+1} 个及以上时保留 {limit-1} 个，其余合并为“其余投放”。"
            "仅出现在购买列的 ASIN 单独统计。")
    hint = "两侧分别按成交次数从高到低选取，括号内为 ASIN 数量。"
    return (
        '<div class="section-head"><div class="section-title"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="2.5" y="3" width="3" height="8" rx=".9" fill="currentColor" stroke="none"/><rect x="2.5" y="14" width="3" height="7" rx=".9" fill="currentColor" stroke="none"/><rect x="18.5" y="3" width="3" height="6" rx=".9" fill="currentColor" stroke="none"/><rect x="18.5" y="12" width="3" height="9" rx=".9" fill="currentColor" stroke="none"/><path d="M5 5.5H19M5 18.5H19M5 9C12 9 12 14 19 14" stroke-width="2.4"/></svg><div><h2>变体去向桑基图</h2>'
        '<p>从左到右追踪成交，流带越宽，成交次数越多</p></div></div>'
        f'<div class="flow-tools">{"".join(selectors)}'
        '<button type="button" class="quiet-btn" id="flowReset" disabled><svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 5v6h6M4 10a8.5 8.5 0 1 1 1.5 7.5"/></svg>重置</button></div></div>'
        f'<div class="flow-body"><div class="legend">{legend}</div>'
        '<div class="flow-captions"><span>投放 ASIN</span><span class="flow-total" aria-live="polite" '
        f'id="flowTotal">{number_text(stats["valid_occurrences"])} 次</span><span>购买 ASIN</span></div>'
        f'<div id="flowOverview">{flow_graph(nodes, bundles, stats["valid_occurrences"])}</div>'
        '<div id="flowFocus" hidden></div>'
        f'<div class="flow-tips"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M12 11.2V16m0-8.4v.2"/></svg><div><p id="flowRule" class="chart-note">{rule}</p>'
        f'<p id="flowHint" class="chart-note">{hint}<span class="interactive-note">选择投放 ASIN 查看去向，选择购买 ASIN 反查来源。筛选只影响本图和流向明细。</span><span class="static-note">展开流向明细可查看每个 ASIN 的去向和占比。</span></p>'
        '<button type="button" id="flowExpand" hidden>展开全部流向</button></div></div>'
        '</div><details id="flowDetail"><summary><svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3.5" width="18" height="17" rx="2.8"/><path d="M3 9h18M3 14.6h18M9 9v11"/></svg>流向明细 <span id="flowCount">'
        f'{number_text(len(flows))} 条</span><i class="caret" aria-hidden="true"></i></summary><div class="flow-scroll" tabindex="0" role="region" aria-label="成交流向表">'
        '<table class="flow-table"><thead><tr><th>投放 ASIN</th><th>购买 ASIN</th><th>成交类型</th>'
        '<th>成交次数</th><th>占该投放成交</th><th>占该购买成交</th></tr></thead>'
        f'<tbody id="flowRows">{rows}</tbody></table></div></details>')


def leaders_panel(records, flows):
    origins = defaultdict(int)
    for _, target, _, kind, *_ in flows:
        if kind == "cross":
            origins[target] += 1
    columns = []
    for key, title in (("sr", "同购率最高"), ("inbound", "承接数量最高")):
        # Exact ordering keys keep ties stable even when display values round together.
        best = max(r["sort_values"]["sr"] if key == "sr" else r[key] for r in records)
        items = []
        for r in records:
            if (r["sort_values"]["sr"] if key == "sr" else r[key]) != best:
                continue
            d, asin = r["display"], r["asin"]
            if key == "sr":
                value = d["sr"]
                metrics = [("自购次数", number_text(r["self_purchase"]) + " 次"),
                           ("投放后成交", number_text(r["outbound"]) + " 次"), ("同购得分", d["sr_weight3"])]
            else:
                value = number_text(r["inbound"]) + "<small>次</small>"
                metrics = [("来源 ASIN 数", number_text(origins[asin]) + " 个"),
                           ("承接贡献度", d["contribution"]), ("承接得分", d["contribution_weight3"])]
            pairs = "".join(f'<div><dt>{k}</dt><dd>{v}</dd></div>' for k, v in metrics)
            items.append(f'<div class="lead-item"><div class="lead-main"><strong class="lead-asin">{escape(asin)}</strong>'
                         f'<strong class="lead-value">{value}</strong></div><dl>{pairs}</dl></div>')
        columns.append(f'<section class="lead-side"><h3>{title}</h3>{"".join(items)}</section>')
    return ('<article class="card" id="leadersCard" aria-labelledby="leadersTitle">'
            '<div class="section-head"><div class="section-title"><svg class="icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M2.2 19.2H22M4 16.5v-6h4v6m2 0V4h4v12.5m2 0V8h4v8.5" stroke-width="2"/></svg><h2 id="leadersTitle">单项领先商品</h2></div></div>'
            f'<div class="lead-columns">{"".join(columns)}</div></article>')

def static_slots(data):
    stats, records = data["stats"], data["records"]
    winner, rows = records[0], []
    for r in records:
        asin, display = escape(r["asin"], quote=True), r["display"]
        cells = [("rank", r["rank"]), ("asin", r["asin"]), ("", display["sr"]),
                 ("", number_text(r["inbound"])), ("", display["contribution"]), ("score", display["score3"])]
        rows.append(f'<tr data-asin="{asin}">' + "".join(
            f'<td class="{cls}">{escape(str(value))}</td>' for cls, value in cells) + "</tr>")
    plain = {
        "kpi_occurrences": number_text(stats["valid_occurrences"]), "kpi_rows": f'{number_text(stats["valid_rows"])} 条有效记录',
        "kpi_asins": number_text(stats["asin_count"]), "kpi_inbound": number_text(stats["inbound_total"]),
        "winner_asin": winner["asin"], "winner_score": winner["display"]["score"],
        "detail_summary": f'{len(records)} 个 ASIN · 展开查看完整排名',
        "visible_count": f'显示 {len(records)} / {len(records)}', "source_foot": f'数据来源：{data["source_name"]}',
        "zero_guide": '承接量为 0 的 ASIN 单独放在底部 0 刻度，不参与正数对数缩放。' if data["chart"]["has_zero"] else '',
        "rounding_note": f'排名按未舍入得分、同购率、承接量依次降序确定。承接量合计 {number_text(stats["inbound_total"])}，'
                         f'承接贡献度未舍入合计 {stats["contribution_total"]:.2f}%；逐行保留两位小数后合计 '
                         f'{stats["displayed_contribution_total"]:.2f}%，差额来自展示舍入。',
    }
    slots = {key: escape(value, quote=True) for key, value in plain.items()}
    slots['winner_context'] = (
        f'<div><dt>同购率</dt><dd>{winner["display"]["sr"]}</dd></div>'
        f'<div><dt>承接</dt><dd>{number_text(winner["inbound"])}<small>次</small></dd></div>'
        f'<div><dt>承接贡献度</dt><dd>{winner["display"]["contribution"]}</dd></div>')
    slots.update(flow_panel=flow_panel(data), leaders=leaders_panel(records, data["flows"]), table_rows="".join(rows), scatter_wide=static_scatter(data, 1100, 380),
                 scatter_mobile=static_scatter(data, 300, 290))
    return {"__STATIC_"+key.upper()+"__": value for key, value in slots.items()}

def render(data, bundle):
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).replace("<", "\\u003c")
    logo = "data:image/jpeg;base64," + base64.b64encode(bundle["files"]["assets/header_logo.jpg"]).decode("ascii")
    slots = {"__DASHBOARD_DATA__": payload, "__HEADER_LOGO_DATA__": logo,
             "__DASHBOARD_SCRIPT__": bundle["files"]["assets/dashboard_interactions.js"].decode("utf-8"), **static_slots(data)}
    html = re.sub("|".join(map(re.escape, slots)), lambda m: slots[m[0]], bundle["template"])
    normalized = re.sub(r'(<script id="dashboardData" type="application/json">).*?(</script>)',
                        lambda m: m[1]+"__DASHBOARD_DATA__"+m[2], html, flags=re.S)
    normalized = re.sub(r'(<img class="header-logo" src=")[^"]*(")',
                        lambda m: m[1]+"__HEADER_LOGO_DATA__"+m[2], normalized)
    normalized = re.sub(r'(<script id="dashboardInteractions">).*?(</script>)',
                        lambda m: m[1]+"__DASHBOARD_SCRIPT__"+m[2], normalized, flags=re.S)
    normalized = re.sub(r'(<!--STATIC:([a-z_]+)-->).*?(<!--/STATIC:\2-->)',
                        lambda m: m[1]+"__STATIC_"+m[2].upper()+"__"+m[3], normalized, flags=re.S)
    if normalized != bundle["template"] or f"<title>{TITLE}</title>" not in html or f"<h1>{TITLE}</h1>" not in html:
        raise GateError("输出与锁定模板不一致。")
    if re.search(r'<(?:script|link)[^>]+(?:src|href)=["\']https?://', html, re.I):
        raise GateError("看板包含外部依赖，禁止生成。")
    return html.encode("utf-8")

def write_new(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as handle:
        handle.write(content)

def confirmed_data(source, receipt, bundle):
    previous = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(previous, dict):
        raise GateError("验证记录须为 JSON 对象；请重新执行 inspect。")
    current, model = inspect_source(source, bundle)
    if previous.get("status") != "ready" or previous != current:
        raise GateError("验证记录未通过、已过期或与当前报表/Skill 不匹配；请重新执行 inspect。")
    return calculate(current, model)

def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    if sys.version_info < (3, 10):
        print(json.dumps({"status": "blocked", "message": "需要 Python 3.10 或以上版本。"}, ensure_ascii=False), file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(description="跨境吴老师 Creative ASIN 报表验证与固定看板生成")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-package")
    inspect = commands.add_parser("inspect")
    inspect.add_argument("--input", type=Path, required=True)
    inspect.add_argument("--report", type=Path, required=True)
    for name in ("build", "verify-output"):
        command = commands.add_parser(name)
        command.add_argument("--input", type=Path, required=True)
        command.add_argument("--validation", type=Path, required=True)
        command.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        bundle = load_bundle()
        if args.command == "check-package":
            print(json.dumps({"status": "ready", "version": bundle["manifest"]["version"], "package_sha256": bundle["fingerprint"]}))
            return 0
        if args.command == "inspect":
            report, _ = inspect_source(args.input, bundle)
            write_new(args.report, json_bytes(report))
            print(json.dumps({"status": report["status"], "report": str(args.report), "summary": report["summary"], "errors": report["errors"]}, ensure_ascii=False))
            return 0 if report["status"] == "ready" else 2
        data = confirmed_data(args.input, args.validation, bundle)
        content = render(data, bundle)
        if args.command == "verify-output":
            if args.output.read_bytes() != content:
                raise GateError("输出字节与本报表、固定模板不一致。")
            print(json.dumps({"status": "verified", "output_sha256": digest(content)}))
            return 0
        write_new(args.output, content)
        print(json.dumps({"status": "generated", "output": str(args.output), "output_sha256": digest(content), "stats": data["stats"]}, ensure_ascii=False))
        return 0
    except (GateError, OSError, ValueError, KeyError) as exc:
        print(json.dumps({"status": "blocked", "message": "跨境吴老师当前无法继续多变体广告投放分析：" + str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
