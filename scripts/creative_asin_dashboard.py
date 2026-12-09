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
STATIC_KEYS = ("kpi_occurrences", "kpi_rows", "kpi_asins", "kpi_inbound", "winner_asin", "winner_context",
               "winner_score", "all_label", "rank_bars", "zero_guide", "scatter_wide", "scatter_mobile",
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
    needed = {"scripts/creative_asin_dashboard.py", "assets/dashboard_template.html", "assets/header_logo.jpg",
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
    return report, {"sources": sorted(sources), "outbound": outbound, "inbound": inbound, "self_purchase": self_purchase, "external": external}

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
    return {"source_name": report["source_name"], "records": records, "stats": stats, "chart": chart_scales(records)}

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
    return (f'{record["asin"]}\n同购率 {d["sr"]} × 50% = {d["sr_weight3"]}'
            f'\n承接贡献度 {d["contribution"]} × 50% = {d["contribution_weight3"]}'
            f'\n加权得分 {d["score3"]} · 承接量 {number_text(record["inbound"])} 次')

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
    for r in records[:3]:
        label = r["asin"] if width >= 680 and len(r["asin"]) <= 14 else f'#{r["rank"]}'
        anchor = "start" if x(r["sr"]) - (110 if width >= 680 else 35) < left else "end"
        parts.append(element("text", {"x": x(r["sr"])+(11 if anchor == "start" else -11),
                                      "y": max(top+12, y(r["inbound"])-11), "text-anchor": anchor, "class": "top-label"}, label))
    return "".join(parts)

def static_slots(data):
    stats, records = data["stats"], data["records"]
    winner, bars, rows = records[0], [], []
    for r in records:
        asin, display = escape(r["asin"], quote=True), r["display"]
        if r["rank"] <= 10:
            bars.append(f'<div class="bar-row" data-asin="{asin}"><span class="bar-rank">{r["rank"]:02}</span>'
                        f'<button type="button" class="bar-asin" disabled title="{escape(detail_text(r), quote=True)}">{asin}</button>'
                        f'<div class="bar-track" aria-hidden="true"><span class="bar-self" style="width:{r["sr"]/2/data["chart"]["score_max"]*100}%"></span>'
                        f'<span class="bar-in" style="width:{r["contribution"]/2/data["chart"]["score_max"]*100}%"></span></div>'
                        f'<span class="bar-val">{display["score"]}</span></div>')
        cells = [("rank", r["rank"]), ("asin", r["asin"]), ("", display["sr"]),
                 ("", number_text(r["inbound"])), ("", display["contribution"]), ("score", display["score3"])]
        rows.append(f'<tr data-asin="{asin}">' + "".join(
            f'<td class="{cls}">{escape(str(value))}</td>' for cls, value in cells) + "</tr>")
    plain = {
        "kpi_occurrences": number_text(stats["valid_occurrences"]), "kpi_rows": f'{number_text(stats["valid_rows"])} 条有效记录',
        "kpi_asins": number_text(stats["asin_count"]), "kpi_inbound": number_text(stats["inbound_total"]),
        "winner_asin": winner["asin"], "winner_score": winner["display"]["score"],
        "winner_context": f'同购率 {winner["display"]["sr"]} · 承接 {number_text(winner["inbound"])} 次 · 承接贡献度 {winner["display"]["contribution"]}',
        "all_label": f'全部 {len(records)}', "detail_summary": f'{len(records)} 个 ASIN · 展开查看完整排名',
        "visible_count": f'显示 {len(records)} / {len(records)}', "source_foot": f'数据来源：{data["source_name"]}',
        "zero_guide": '承接量为 0 的 ASIN 单独放在底部 0 刻度，不参与正数对数缩放。' if data["chart"]["has_zero"] else '',
        "rounding_note": f'排名按未舍入得分、同购率、承接量依次降序确定。承接量合计 {number_text(stats["inbound_total"])}，'
                         f'承接贡献度未舍入合计 {stats["contribution_total"]:.2f}%；逐行保留两位小数后合计 '
                         f'{stats["displayed_contribution_total"]:.2f}%，差额来自展示舍入。',
    }
    slots = {key: escape(value, quote=True) for key, value in plain.items()}
    slots.update(rank_bars="".join(bars), table_rows="".join(rows), scatter_wide=static_scatter(data, 1100, 380),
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
