"""ページのボタンを、本物のブラウザで押して確かめる。Chromeがなければ飛ばす。"""

import html
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from helpers import MissionCase

CHROME = next((p for p in [*map(shutil.which, ("google-chrome", "chromium", "chrome")),
                           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"] if p and Path(p).exists()), None)

# データベースへの書き込みとコピーを記録する。
STUB = """<script>
const wrote=[],copied=[];
Object.defineProperty(navigator,"clipboard",{value:{writeText:async t=>{if(window.noCopy)throw 1;copied.push(t)}}});
window.claude={use:async()=>({
 doc:p=>({set:async d=>{wrote.push([p,d])},onSnapshot:f=>f({exists:false,metadata:{fromCache:false}})}),
 collection:c=>({onSnapshot:f=>f({metadata:{fromCache:false},docs:(c==="reports"?__REPORTS__:[]).map(d=>({id:d.id,data:()=>d}))})})})};
addEventListener("load",()=>setTimeout(async()=>{
 const $=i=>document.getElementById(i),wait=()=>new Promise(r=>setTimeout(r,50));let out;
 try{await(async()=>{__DRIVE__})();await wait();
  out={wrote,copied,buttons:[...document.querySelectorAll("button")].map(b=>b.textContent),...window.more}}catch(e){out={error:String(e)}}
 const p=document.createElement("pre");p.id="result";p.textContent=JSON.stringify(out);document.body.append(p)},50));
</script>"""


@unittest.skipUnless(CHROME, "Chromeがない")
class PageTest(MissionCase):
    def setUp(self):
        super().setUp()
        self.task.update(reviews=[dict(by="claude", focus=["元の観点"])])
        self.plan.update(contract=True, done_when=["使える"], rules=[], gates=["plan"], protected=[], extra_budget=dict(lines=0), required_reviews=[],
                         questions=[dict(id="q1", q="どちらにしますか", note="", options=["案A（推奨）", "案B"])])
        self.plan["stop_rules"] = dict(go=["調査"], note=["選択"], stop=["要確認"])
        self.save_plan()

    def drive(self, script, reports=()):
        page = self.root / "page.html"
        self.cli("render", "--out", str(page))
        stub = STUB.replace("__REPORTS__", json.dumps(list(reports))).replace("__DRIVE__", script)
        text = page.read_text(encoding="utf-8")
        if reports:  # クラウドで作業中の状態にする
            data = re.search(r'(<script id="data"[^>]*>)(.*?)(</script>)', text, re.S)
            view = json.loads(data.group(2))
            view["state"]["work"].update(status="doing", run="run1")
            text = text[:data.start(2)] + json.dumps(view).replace("<", "\\u003c") + text[data.end(2):]
        page.write_text(stub + text, encoding="utf-8")
        r = subprocess.run([CHROME, "--headless", "--disable-gpu", "--no-sandbox", f"--user-data-dir={self.root / 'chrome'}",
                            "--virtual-time-budget=5000", "--dump-dom", page.as_uri()], capture_output=True, encoding="utf-8", timeout=60)
        found = re.search(r'<pre id="result">(.*?)</pre>', r.stdout, re.S)
        self.assertTrue(found, r.stderr[-2000:])
        out = json.loads(html.unescape(found.group(1)))
        self.assertNotIn("error", out)
        self.assertEqual(out["wrote"], [])
        self.assertFalse([b for b in out["buttons"] if "送る" in b or "伝える" in b])
        return out

    def test_opinion_before_and_after_approval(self):
        script = """
          document.querySelector('[data-fb="plan"]').click();await wait();
          window.more={shown:$("fb").getClientRects().length>0,step:$("fbs").value};
          $("fbt").value="範囲を狭めたい";$("fbx").click();await wait();more.msg=$("fbm").textContent"""
        for approve in (False, True):
            if approve:
                self.approve()
            out = self.drive(script)
            self.assertEqual((out["shown"], out["step"]), (True, "plan"))
            self.assertIn("作業 plan（計画）\n→ 範囲を狭めたい", out["copied"][0])
            self.assertIn(self.mid, out["copied"][0])
            self.assertIn("チャットに貼って", out["msg"])

    def test_answers(self):
        out = self.drive("""$("q1-1").click();$("note").value="補足あり";$("copy").click()""")
        self.assertIn("第1版への回答", out["copied"][0])
        self.assertIn("→ 案B", out["copied"][0])
        self.assertIn("補足あり", out["copied"][0])

    def test_review_focus(self):
        out = self.drive("""$("revs").click();await wait();$("i-v-work-r1").value="直した観点";$("revs").click()""")
        self.assertEqual(len(out["copied"]), 1)  # 直していなければコピーしない
        self.assertIn("レビュー r1\n- 直した観点", out["copied"][0])
        self.approve()
        out = self.drive("""$("i-v-work-r1").value="足す観点";document.querySelector("#revb button").click()""")
        self.assertIn("レビュー r1\n- 足す観点", out["copied"][0])

    def test_overturn(self):
        self.approve()
        self.cli("decide", "--step", "work", "--kind", "provisional", "--fact", "形式が未定", "--option", "維持",
                 "--option", "変更", "--chosen", "維持", "--why", "互換性", "--undo", "設定を戻す")
        out = self.drive("""document.querySelector("#decb textarea").value="変更にする";document.querySelector("#decb button").click()""")
        self.assertIn("判断を覆します", out["copied"][0])
        self.assertIn("→ 変更にする", out["copied"][0])

    def test_text_is_shown_when_copy_fails(self):
        out = self.drive("""window.noCopy=true;$("fbt").value="意見";$("fbx").click();await wait();$("fbx").click();await wait();
          window.more={shown:[...document.querySelectorAll("textarea.out")].map(x=>x.value)}""")
        self.assertEqual(len(out["shown"]), 1)
        self.assertIn("→ 意見", out["shown"][0])

    def test_answer_to_cloud_question(self):
        self.approve()
        report = dict(id="work", run="run1", status="question", question=dict(id="q", text="どちらにしますか"))
        out = self.drive("""document.querySelector("#repb textarea").value="案B";document.querySelector("#repb button").click()""", [report])
        self.assertIn("作業 work（作業）：どちらにしますか\n→ 案B", out["copied"][0])
