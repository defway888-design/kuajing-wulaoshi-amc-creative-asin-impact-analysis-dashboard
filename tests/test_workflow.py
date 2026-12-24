"""Synthetic business and failure-gate tests. No customer data."""
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import csv
import io
import random
from fractions import Fraction
from pathlib import Path
from html.parser import HTMLParser

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/creative_asin_dashboard.py"
spec = importlib.util.spec_from_file_location("runner", SCRIPT)
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
HEADER = "asin_in_creative,asin_purchased,occurrences\n"
GOOD = HEADER + "B0TEST0001,B0TEST0001,60\nB0TEST0001,B0TEST0002,10\nB0TEST0001,B0TEST0002,10\nB0TEST0001,B0OTHER001,20\nB0TEST0002,B0TEST0002,20\nB0TEST0002,B0TEST0001,20\nB0TEST0003,B0TEST0003,5\nB0TEST0003,B0TEST0002,5\n"

class StaticReport(HTMLParser):
    """Read report content without executing any script."""
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.ids, self.stack, self.rows, self.current_row, self.cell = {}, [], [], None, None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('meta', 'img', 'input', 'br', 'hr', 'link'):
            return
        self.stack.append((tag, attrs.get('id')))
        if attrs.get('id'):
            self.ids[attrs['id']] = ''
        if tag == 'tr' and any(id == 'tableBody' for _, id in self.stack):
            self.current_row = []
        if tag == 'td' and self.current_row is not None:
            self.cell = ''

    def handle_data(self, data):
        for _, id in self.stack:
            if id:
                self.ids[id] += data
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag == 'td' and self.cell is not None:
            self.current_row.append(self.cell)
            self.cell = None
        if tag == 'tr' and self.current_row is not None:
            self.rows.append(self.current_row)
            self.current_row = None
        if self.stack and self.stack[-1][0] == tag:
            self.stack.pop()

class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = app.load_bundle()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)

    def inspect(self, text=GOOD, name="report.csv", encoding="utf-8"):
        source = self.path / name
        source.write_bytes(text.encode(encoding))
        report, model = app.inspect_source(source, self.bundle)
        return source, report, model

    def cli(self, *args, script=SCRIPT, cwd=None):
        result = subprocess.run([sys.executable, str(script), *map(str, args)], cwd=cwd,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return result.returncode

    def test_metrics_duplicates_and_external_destinations(self):
        _, report, model = self.inspect()
        data = app.calculate(report, model)
        self.assertEqual([r["asin"] for r in data["records"]], ["B0TEST0002", "B0TEST0001", "B0TEST0003"])
        b, a, c = data["records"]
        self.assertEqual((a["outbound"], a["self_purchase"], a["sr"], a["inbound"]), (100, 60, 60, 20))
        self.assertEqual((b["sr"], b["inbound"], c["inbound"]), (50, 25, 0))
        self.assertAlmostEqual(b["score"], (50+25/45*100)/2)
        self.assertEqual(data["stats"]["valid_occurrences"], 150)
        self.assertEqual((data["stats"]["inbound_total"], data["stats"]["external_total"]), (45, 20))
        self.assertEqual(data["stats"]["contribution_total"], 100)
        self.assertEqual((data["chart"]["has_zero"], data["chart"]["sr_max"], data["chart"]["score_max"]), (True, 60, 60))

    def test_sankey_cutoff_and_ties_do_not_depend_on_csv_order(self):
        for size in (5, 6, 7, 8):
            names = [f"T{i}" for i in range(size)]
            lines = [f"{x},{y},1\n" for x in names for y in names]
            outputs = []
            for order in (lines, reversed(lines)):
                _, report, model = self.inspect(HEADER + "".join(order))
                data = app.calculate(report, model)
                outputs.append(app.render(data, self.bundle))
                _, nodes, _ = app.flow_overview(data["flows"])
                for side in nodes:
                    listed = [n["label"] for n in side if n["single"]]
                    self.assertEqual(listed, names if size <= 6 else names[:5])
                    tails = [n for n in side if not n["single"]]
                    self.assertEqual([n["count"] for n in tails], [] if size <= 6 else [(size-5)*size])
                for side, plans in enumerate(data["sankey"]["focus"]):
                    if size <= 6:
                        self.assertEqual(plans, {})
                        continue
                    # Last ASIN is self. Its own place is reserved on both ends.
                    plan = plans[names[-1]]
                    self.assertIn([size-1], plan)
                    self.assertIn(list(range(4, size-1)), plan)
                    self.assertEqual(sorted(i for group in plan for i in group), list(range(size)))
            self.assertEqual(outputs[0], outputs[1])

    def test_purchase_only_destinations_are_not_advertised_nodes(self):
        names = [f"T{i}" for i in range(7)]
        lines = [f"{x},Z,12\n" for x in names] + [f"{x},W,10\n" for x in names]
        lines += [f"T0,T{i},1\n" for i in range(6)]
        _, report, model = self.inspect(HEADER + "".join(lines))
        data = app.calculate(report, model)
        _, nodes, _ = app.flow_overview(data["flows"])
        self.assertEqual([x["label"] for x in nodes[0] if not x["single"]], ["其余投放（2）"])
        self.assertEqual([x["label"] for x in nodes[1] if not x["single"]], ["仅购买（2）"])
        for side, asin in [(0, "T0"), (1, "Z")]:
            plan = data["sankey"]["focus"][side][asin]
            subset = [r for r in data["flows"] if r[side] == asin]
            merged = [[subset[i][1-side] for i in g] for g in plan if len(g) > 1]
            self.assertEqual(merged, [["Z", "W"]] if side == 0 else [["T5", "T6"]])
        self.assertTrue(all(r["asin"] in names for r in data["records"]))

    def test_sankey_contract_drift_is_blocked(self):
        copied = self.path/"changed"
        shutil.copytree(ROOT, copied)
        manifest = copied/"manifest.json"
        config = json.loads(manifest.read_bytes())
        config["sankey_contract"]["max_advertised_nodes"] = 9
        manifest.write_bytes(app.json_bytes(config))
        with self.assertRaises(app.GateError):
            app.load_bundle(copied)
        manifest.write_bytes((ROOT/"manifest.json").read_bytes())
        (copied/"references/sankey-contract.md").write_bytes(b"wrong")
        with self.assertRaises(app.GateError):
            app.load_bundle(copied)

    def test_leaders_are_independent_static_and_tie_safe(self):
        _, report, model = self.inspect()
        data = app.calculate(report, model)
        html = app.render(data, self.bundle).decode()
        page = StaticReport(html)
        self.assertLess(html.index('id="scatterCard"'), html.index('id="leadersCard"'))
        self.assertNotIn('id="rankingCard"', html)
        self.assertIn("同购率最高B0TEST0001", page.ids["leadersCard"])
        self.assertIn("承接数量最高B0TEST0002", page.ids["leadersCard"])
        self.assertIn("来源 ASIN 数2 个", page.ids["leadersCard"])
        _, report, model = self.inspect(HEADER + "A,B,2\nB,A,2\n")
        data = app.calculate(report, model)
        self.assertEqual(app.leaders_panel(data["records"], data["flows"]).count('class="lead-item"'), 4)

    def test_sankey_preserves_pairs_and_different_share_denominators(self):
        _, report, model = self.inspect(GOOD + "B0TEST0002,ONLYZERO,0\n,B0TEST0001,9999\n")
        data = app.calculate(report, model)
        flows = {(a, b): (v, kind, out, incoming) for a, b, v, kind, out, incoming in data["flows"]}
        self.assertEqual(len(flows), 7)
        self.assertEqual(flows["B0TEST0001", "B0TEST0002"], (20, "cross", "20.00%", "44.44%"))
        self.assertEqual(flows["B0TEST0001", "B0OTHER001"], (20, "outside", "20.00%", "100.00%"))
        self.assertEqual(flows["B0TEST0001", "B0TEST0001"], (60, "self", "60.00%", "75.00%"))
        self.assertEqual(sum(v[0] for v in flows.values()), 150)
        self.assertEqual(sum(v[0] for v in flows.values() if v[1] == "cross"), 45)

    def test_grouped_ribbons_retain_original_purchase_type(self):
        # The same two 'other' nodes have both self and cross purchases.
        text = HEADER + "".join(f"A{i},A{i},100\n" for i in range(5))
        text += "X,X,3\nY,Y,5\nX,Y,1\nY,X,2\nY,OTHER,7\nY,OTHER2,1\n"
        _, report, model = self.inspect(text)
        data = app.calculate(report, model)
        _, nodes, bands = app.flow_overview(data["flows"])
        self.assertEqual((bands[5, 5, "self"], bands[5, 5, "cross"], bands[5, 6, "outside"]), (8, 3, 8))
        for end, side in enumerate(nodes):
            self.assertEqual(sum(n["count"] for n in side), 519)
            for idx, node in enumerate(side):
                self.assertEqual(sum(v for k, v in bands.items() if k[end] == idx), node["count"])

    def test_scriptless_sankey_and_detail_are_complete(self):
        import re
        import xml.etree.ElementTree as ET
        _, report, model = self.inspect()
        data = app.calculate(report, model)
        html = re.sub(r'<script\b[^>]*>.*?</script>', '', app.render(data, self.bundle).decode(), flags=re.S)
        self.assertLess(html.index('id="flowCard"'), html.index('id="scatterCard"'))
        svg = ET.fromstring(re.search(r'<svg class="flow-svg".*?</svg>', html, re.S)[0])
        paths = svg.findall('path')
        self.assertEqual(sum(int(p.get("data-count")) for p in paths), 150)
        self.assertEqual(len(paths), 7)
        for path in paths:
            size = float(path.get("d").split(" v")[1].split()[0])
            self.assertAlmostEqual(size / int(path.get("data-count")), 300 / 150)
        body = ET.fromstring(re.search(r'<tbody id="flowRows">.*?</tbody>', html, re.S)[0])
        self.assertEqual([(r[0].text, r[1].text, int(r[3].text)) for r in body],
                         [(r[0], r[1], r[2]) for r in data["flows"]])

    def test_exclude_either_empty_asin_and_nonnumeric_rows(self):
        text = GOOD + ",B0TEST0001,12\nB0TEST0001,,13\nB0TEST0001,B0TEST0002,bad\nB0TEST0001,B0TEST0002,NaN\nB0TEST0001,B0TEST0002,Infinity\nB0TEST0001,B0TEST0002,0\n"
        _, report, model = self.inspect(text)
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["summary"]["excluded_rows"], 5)
        self.assertEqual(report["summary"]["valid_rows"], 9)
        self.assertEqual(app.calculate(report, model)["stats"]["valid_occurrences"], 150)

    def test_source_set_cannot_silently_lose_excluded_only_source(self):
        _, report, model = self.inspect(GOOD + "B0TEST0004,,9\n")
        self.assertEqual(report["status"], "blocked")
        self.assertIn("B0TEST0004", report["summary"]["source_asins"])
        self.assertIsNone(model)

    def test_block_bad_schema_structure_and_counts(self):
        cases = [("asin_in_creative,asin_purchased\nA,B\n", "columns"),
                 ("asin_in_creative,asin_purchased,occurrences,occurrences\nA,B,1,1\n", "columns"),
                 (GOOD+"A,B,1,extra\n", "row_width"), (GOOD+'"unfinished', "csv_structure"),
                 (GOOD+"B0TEST0001,B0TEST0002,-1\n", "count_format"),
                 (GOOD+"B0TEST0001,B0TEST0002,1.2\n", "count_format"),
                 (GOOD+"B0TEST0001,B0TEST0002,9007199254740992\n", "count_range"),
                 (HEADER+"A,A,1\nB,B,1\n", "zero_inbound"),
                 (GOOD+"B0TEST0004,B0TEST0004,0\n", "zero_outbound"),
                 (HEADER+",,bad\n", "no_valid_rows")]
        for text, code in cases:
            with self.subTest(code=code):
                _, report, model = self.inspect(text)
                self.assertEqual(report["status"], "blocked")
                self.assertIn(code, [e["code"] for e in report["errors"]])
                with self.assertRaises(app.GateError):
                    app.calculate(report, model)

    def test_other_columns_order_and_encodings(self):
        text = "ignored,occurrences,asin_purchased,asin_in_creative\nignore,3,B,A\nignore,7,A,B\n"
        for encoding in ("utf-8", "utf-8-sig", "utf-16"):
            with self.subTest(encoding=encoding):
                _, report, model = self.inspect(text, encoding=encoding)
                self.assertEqual(report["status"], "ready")
                self.assertEqual(app.calculate(report, model)["stats"]["inbound_total"], 10)
        _, report, _ = self.inspect(GOOD, name="report.xlsx")
        self.assertEqual(report["status"], "blocked")

    def test_ties_and_unrounded_score_order(self):
        _, report, model = self.inspect(HEADER+"B,B,10\nB,A,10\nA,A,10\nA,B,10\n")
        data = app.calculate(report, model)
        self.assertEqual([r["asin"] for r in data["records"]], ["A", "B"])
        # Scores round to the same two decimals, but B wins before lexical fallback.
        _, report, model = self.inspect(HEADER+"A,A,10000\nA,B,10000\nB,B,10001\nB,A,10000\n")
        data = app.calculate(report, model)
        self.assertEqual(data["records"][0]["asin"], "B")
        self.assertEqual(round(data["records"][0]["score"], 2), round(data["records"][1]["score"], 2))

    def test_validation_receipt_gates_and_no_overwrite(self):
        source, _, _ = self.inspect()
        receipt, output = self.path/"validation.json", self.path/"dashboard.html"
        self.assertEqual(self.cli("build", "--input", source, "--validation", receipt, "--output", output), 2)
        self.assertFalse(output.exists())
        self.assertEqual(self.cli("inspect", "--input", source, "--report", receipt), 0)
        self.assertEqual(self.cli("build", "--input", source, "--validation", receipt, "--output", output), 0)
        before = output.read_bytes()
        self.assertEqual(self.cli("verify-output", "--input", source, "--validation", receipt, "--output", output), 0)
        self.assertEqual(self.cli("build", "--input", source, "--validation", receipt, "--output", output), 2)
        self.assertEqual(output.read_bytes(), before)
        source.write_bytes((GOOD+"B0TEST0001,B0TEST0001,1\n").encode())
        newer = self.path/"changed.html"
        self.assertEqual(self.cli("build", "--input", source, "--validation", receipt, "--output", newer), 2)
        self.assertFalse(newer.exists())
        output.write_bytes(before+b"changed")
        self.assertEqual(self.cli("verify-output", "--input", source, "--validation", receipt, "--output", output), 2)

    def test_failed_validation_cannot_build(self):
        source, _, _ = self.inspect("bad,columns\n1,2\n")
        receipt, output = self.path/"failed.json", self.path/"forbidden.html"
        self.assertEqual(self.cli("inspect", "--input", source, "--report", receipt), 2)
        self.assertEqual(self.cli("build", "--input", source, "--validation", receipt, "--output", output), 2)
        self.assertFalse(output.exists())

    def test_relocation_and_tampered_template(self):
        source, report, model = self.inspect()
        relocated = self.path/"路径 with spaces"/ROOT.name
        shutil.copytree(ROOT, relocated)
        bundle = app.load_bundle(relocated)
        self.assertEqual(app.render(app.calculate(report, model), bundle), app.render(app.calculate(report, model), self.bundle))
        receipt = self.path/"validation.json"
        receipt.write_bytes(app.json_bytes(report))
        output = self.path/"relocated.html"
        self.assertEqual(self.cli("build", "--input", source, "--validation", receipt, "--output", output,
                                 script=relocated/"scripts/creative_asin_dashboard.py", cwd=self.path), 0)
        self.assertEqual(output.read_bytes(), app.render(app.calculate(report, model), self.bundle))
        with (relocated/"assets/dashboard_template.html").open("ab") as handle:
            handle.write(b"tampered")
        with self.assertRaises(app.GateError):
            app.load_bundle(relocated)
        self.assertEqual(self.cli("check-package", script=relocated/"scripts/creative_asin_dashboard.py"), 2)

    def test_payload_cannot_escape_script(self):
        _, report, model = self.inspect(HEADER+'"</script><script>bad()",B,2\nB,"</script><script>bad()",1\n')
        html = app.render(app.calculate(report, model), self.bundle)
        self.assertNotIn(b"<script>bad()", html)
        self.assertIn(b"\\u003c/script>", html)

    def test_complete_report_exists_without_javascript(self):
        import re
        _, report, model = self.inspect()
        data = app.calculate(report, model)
        html = app.render(data, self.bundle).decode('utf-8')
        stripped = re.sub(r'<script\b[^>]*>.*?</script>', '', html, flags=re.S)
        page = StaticReport(stripped)
        self.assertEqual(page.ids['kpiOccurrences'], '150')
        self.assertEqual(page.ids['kpiAsins'], '3')
        self.assertEqual(page.ids['kpiInbound'], '45')
        self.assertEqual(page.ids['winnerAsin'], data['records'][0]['asin'])
        self.assertEqual(page.ids['winnerScore'], data['records'][0]['display']['score'])
        self.assertEqual(len(page.rows), len(data['records']))
        for row, r in zip(page.rows, data['records']):
            self.assertEqual(row, [str(r['rank']), r['asin'], r['display']['sr'], app.number_text(r['inbound']),
                                   r['display']['contribution'], r['display']['score3']])
        self.assertEqual(stripped.count('class="dot"'), len(data['records']) * 2)

    def test_static_content_escapes_html_attributes_and_markers(self):
        import re
        identifier = '<img src=x onerror=bad()> & <!--/STATIC:table_rows--> __STATIC_WINNER_ASIN__'
        stream = io.StringIO(newline='')
        writer = csv.writer(stream)
        writer.writerow(app.REQUIRED)
        writer.writerow([identifier, 'B', 1])
        writer.writerow(['B', identifier, 1])
        _, report, model = self.inspect(stream.getvalue())
        html = app.render(app.calculate(report, model), self.bundle).decode('utf-8')
        stripped = re.sub(r'<script\b[^>]*>.*?</script>', '', html, flags=re.S)
        self.assertNotIn('<img src=x', stripped)
        self.assertNotIn('<!--/STATIC:table_rows--> __STATIC_WINNER_ASIN__', stripped)
        self.assertIn(identifier, [row[1] for row in StaticReport(stripped).rows])

    def test_static_scatter_coordinates_and_complete_rows_for_many_asins(self):
        import xml.etree.ElementTree as ET
        identifiers = [f'TEST{i:03}' for i in range(30)]
        text = HEADER + ''.join(f'{a},{identifiers[(i+1)%30]},{i+1}\n' for i,a in enumerate(identifiers))
        _, report, model = self.inspect(text)
        data = app.calculate(report, model)
        html = app.render(data, self.bundle).decode('utf-8')
        self.assertEqual(len(StaticReport(html).rows), 30)
        slots = app.static_slots(data)
        self.assertIn('class="flow-band cross"', slots['__STATIC_FLOW_PANEL__'])
        for width, height in ((1100, 380), (300, 290)):
            svg = ET.fromstring('<svg>' + app.static_scatter(data, width, height) + '</svg>')
            circles = [e for e in svg.iter('circle') if e.get('class') == 'dot']
            self.assertEqual(len(circles), 30)
            for e in circles:
                self.assertTrue(0 <= float(e.get('cx')) <= width)
                self.assertTrue(0 <= float(e.get('cy')) <= height)

    def test_layout_static_winner_and_tied_labels(self):
        import xml.etree.ElementTree as ET
        text = HEADER + "".join(f"{a},{b},10\n" for a in "ABC" for b in "ABC")
        _, report, model = self.inspect(text)
        data = app.calculate(report, model)
        values = ET.fromstring("<dl>" + app.static_slots(data)["__STATIC_WINNER_CONTEXT__"] + "</dl>")
        self.assertEqual(["".join(v.itertext()) for v in values],
                         ["同购率33.33%", "承接20次", "承接贡献度33.33%"])
        for width, height in ((1100, 380), (300, 290)):
            chart = ET.fromstring("<svg>" + app.static_scatter(data, width, height) + "</svg>")
            marks = chart.findall(".//circle[@class='dot']")
            labels = chart.findall(".//text[@class='top-label']")
            self.assertEqual(len(labels), 3)
            self.assertEqual(len(marks), 3)
            self.assertEqual(len({(m.get("cx"), m.get("cy")) for m in marks}), 1)
            self.assertEqual(len({(n.get("x"), n.get("y")) for n in labels}), 3)

    def test_exact_rounding_and_displayed_total(self):
        _, report, model = self.inspect(HEADER+"A,A,201\nA,B,19799\nB,A,201\nB,B,19799\n")
        data = app.calculate(report, model)
        a = next(r for r in data["records"] if r["asin"] == "A")
        self.assertEqual(a["display"]["sr"], "1.01%")
        self.assertEqual(a["display"]["contribution"], "1.01%")
        shown = sum(Fraction(r["display"]["contribution"][:-1]) for r in data["records"])
        self.assertEqual(shown, Fraction(10001, 100))
        self.assertEqual(data["stats"]["displayed_contribution_total"], float(shown))

    def test_score_tie_uses_sr_and_exact_sort_survives_float_collision(self):
        _, report, model = self.inspect(HEADER+"Z,Z,120\nZ,A,30\nA,A,30\nA,Z,20\n")
        data = app.calculate(report, model)
        self.assertEqual([r["score"] for r in data["records"]], [60, 60])
        self.assertEqual([r["asin"] for r in data["records"]], ["Z", "A"])
        n = 10**12
        _, report, model = self.inspect(HEADER+f"A,A,{n}\nA,B,{n+1}\nB,B,{n+1}\nB,A,{n+2}\n")
        records = {r["asin"]:r for r in app.calculate(report, model)["records"]}
        self.assertEqual(records["A"]["sr"], records["B"]["sr"])
        self.assertGreater(records["B"]["sort_values"]["sr"], records["A"]["sort_values"]["sr"])

    def test_zero_self_and_large_count_chart_domains(self):
        _, report, model = self.inspect(HEADER+"A,B,1\nB,A,1\n")
        data = app.calculate(report, model)
        self.assertEqual([r["sr"] for r in data["records"]], [0, 0])
        self.assertGreater(data["chart"]["sr_max"], 0)
        for value in (1, 9, 10, 99, 100, 999999999999999, app.MAX_SAFE):
            chart = app.chart_scales([{"sr":100,"score":50,"inbound":value}])
            self.assertLessEqual(chart["inbound_min"], value)
            self.assertGreater(chart["inbound_max"], value)

    def test_reserved_tokens_in_filename_and_identifiers(self):
        for token in ("__HEADER_LOGO_DATA__", "__DASHBOARD_DATA__"):
            _, report, model = self.inspect(HEADER+f"{token},B,1\nB,{token},1\n",name=token+".csv")
            data=app.calculate(report, model)
            html=app.render(data,self.bundle).decode()
            import re
            payload=json.loads(re.search(r'<script id="dashboardData" type="application/json">(.*?)</script>',html,re.S)[1])
            self.assertEqual(payload,data)

    def test_strict_quotes_and_ignored_long_fields(self):
        for bad in (GOOD+'A"B,C,1\n',GOOD+'"A"junk,B,1\n'):
            _, report, _ = self.inspect(bad)
            self.assertEqual(report["status"], "blocked")
        buffer=io.StringIO(newline="")
        writer=csv.writer(buffer)
        writer.writerow([*app.REQUIRED,"ignored"])
        writer.writerow(['A"B','C',1,'long,"quoted"\n'+"x"*150000])
        writer.writerow(['C','A"B',2,''])
        _, report, model=self.inspect(buffer.getvalue())
        self.assertEqual(report["status"],"ready")
        self.assertEqual(app.calculate(report,model)["stats"]["valid_occurrences"],3)

    def test_count_total_range_and_alternate_encodings(self):
        _, report, _ = self.inspect(HEADER+f"A,B,{app.MAX_SAFE}\nB,A,1\n")
        self.assertIn("total_range",[e["code"] for e in report["errors"]])
        source=self.path/'utf16be.csv'
        source.write_bytes(b'\xfe\xff'+GOOD.encode('utf-16-be'))
        report,_=app.inspect_source(source,self.bundle)
        self.assertEqual(report["status"],"ready")
        source.write_bytes(b'\xff\x80\x81invalid')
        report,_=app.inspect_source(source,self.bundle)
        self.assertEqual(report["status"],"blocked")

    def test_invalid_receipt_and_output_tamper_are_cleanly_blocked(self):
        source,report,model=self.inspect()
        receipt,output=self.path/'receipt.json',self.path/'out.html'
        for bad in ('[]','null','broken'):
            receipt.write_text(bad,encoding='utf-8')
            result=subprocess.run([sys.executable,str(SCRIPT),'build','--input',str(source),'--validation',str(receipt),'--output',str(output)],capture_output=True)
            self.assertEqual(result.returncode,2)
            self.assertEqual(json.loads(result.stderr.decode('utf-8'))['status'],'blocked')
            self.assertFalse(output.exists())
        receipt.write_bytes(app.json_bytes(report))
        output.write_bytes(app.render(app.calculate(report,model),self.bundle)+b'altered')
        self.assertEqual(self.cli('verify-output','--input',source,'--validation',receipt,'--output',output),2)

    def test_missing_packaged_resource_stops(self):
        relocated=self.path/'package'
        shutil.copytree(ROOT,relocated)
        (relocated/'assets/header_logo.jpg').unlink()
        self.assertEqual(self.cli('check-package',script=relocated/'scripts/creative_asin_dashboard.py'),2)

    def test_randomized_transfer_matrix_reconciliation(self):
        rng=random.Random(20261208)
        for size in range(2,15):
            asins=[f'TEST{i}' for i in range(size)]
            matrix={(x,y):rng.randrange(1,200) for x in asins for y in [*asins,'EXTERNAL']}
            text=HEADER+''.join(f'{x},{y},{count}\n' for (x,y),count in matrix.items())
            _,report,model=self.inspect(text)
            data=app.calculate(report,model)
            self.assertEqual(data['stats']['valid_occurrences'],sum(matrix.values()))
            incoming={a:sum(matrix[x,a] for x in asins if x!=a) for a in asins}
            rates={a:Fraction(matrix[a,a],sum(matrix[a,y] for y in [*asins,'EXTERNAL'])) for a in asins}
            shares={a:Fraction(incoming[a],sum(incoming.values())) for a in asins}
            expected=sorted(asins,key=lambda a:(-(rates[a]+shares[a])/2,-rates[a],-incoming[a],a))
            self.assertEqual([r['asin'] for r in data['records']],expected)
            self.assertEqual(sum(r['inbound'] for r in data['records']),sum(incoming.values()))

if __name__ == "__main__":
    unittest.main(verbosity=2)
