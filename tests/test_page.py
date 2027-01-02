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
 const node=k=>document.querySelector(`#map [href="#s-${k}"]`),say=t=>{$("ct").value=t;$("cadd").click()};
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

    def test_step_opens_beside_the_map_without_scrolling(self):
        self.task["detail"] = "一行目\n二行目"
        self.save_plan()
        out = self.drive("""
          const top=()=>node("work").getBoundingClientRect().top,y=scrollY,t=top();window.more={map:node("work").textContent};
          node("work").click();await wait();
          more.open=!$("peek").hidden;more.title=$("pt").textContent;more.body=$("pb").innerText;more.moved=[scrollY-y,top()-t];
          more.next=$("pnext").disabled;$("pprev").click();await wait();more.prev=$("pt").textContent;
          document.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));await wait();
          more.closed=$("peek").hidden;more.focus=document.activeElement===node("plan")""")
        self.assertIn("使えるようにするため", out["map"])
        self.assertEqual((out["open"], out["title"], out["moved"]), (True, "作業", [0, 0]))
        for text in ("何のために\n", "使えるようにするため", "一行目\n二行目", "検証", "レビュー観点", "元の観点"):
            self.assertIn(text, out["body"])
        self.assertEqual((out["next"], out["prev"], out["closed"], out["focus"]), (True, "計画", True, True))

    def test_map_is_drawn_as_bpmn(self):
        step = lambda i, who, *deps: dict(id=i, row=1, who=who, title=i, why="理由", detail="内容", evidence="証拠", deps=list(deps))
        first = self.plan["steps"][0]["id"]
        # c は a の後なので、c から見た first への依存は線にしない
        self.plan["steps"] = [self.plan["steps"][0], step("a", "AI", first), step("b", "人", first), step("c", "AI", first, "a", "b"), step("d", "gate", "c"), step("e", "AI", first)]
        self.save_plan()
        out = self.drive("""const all=q=>[...document.querySelectorAll("#map "+q)],box=all(".node").map(n=>n.getBoundingClientRect());
          window.more={lanes:all(".hd div").map(x=>x.textContent),edges:all("[data-e]").map(x=>x.dataset.e).sort(),
           kinds:all("[data-k]").map(x=>x.dataset.k).sort(),nodes:box.length,
           hit:box.some((a,i)=>box.slice(i+1).some(b=>a.left<b.right&&b.left<a.right&&a.top<b.bottom&&b.top<a.bottom)),
           lane:["b","d","a"].map(k=>node(k).getBoundingClientRect().top)};
          $("fit").click();more.fit=$("map").getBoundingClientRect().width<=$("mapbox").clientWidth+1""")
        self.assertEqual(out["lanes"][1:], ["責任者", "担当者（人）", "AI"])
        self.assertEqual(out["kinds"], ["and", "and", "end", "end", "start"])
        s = f"s-{first}"
        self.assertEqual(out["edges"], sorted([f"start|{s}", f"{s}|{s}>", f"{s}>|s-a", f"{s}>|s-b", f"{s}>|s-e", "s-a|>s-c", "s-b|>s-c", ">s-c|s-c", "s-c|s-d", "s-d|end0", "s-e|end1"]))
        self.assertEqual((out["nodes"], out["hit"], out["fit"]), (6, False, True))
        self.assertTrue(out["lane"][1] < out["lane"][0] < out["lane"][2])

    def test_old_plan_without_a_reason_is_still_shown(self):
        del self.task["why"]
        self.save_plan()
        out = self.drive("""node("work").click();await wait();window.more={body:$("pb").innerText}""")
        self.assertIn("計画に書かれていません", out["body"])

    def test_comments_are_collected_and_copied_together(self):
        (self.directory / "design.html").write_text("<section><h2>仕組み</h2><p>説明</p></section>", encoding="utf-8")
        for approve in (False, True):
            if approve:
                self.approve()
            out = self.drive("""localStorage.clear();
              node("work").click();await wait();say("範囲を狭めたい");
              document.querySelector("[data-rv=r1]").click();say("観点を足したい");
              $("px").click();document.querySelector("#doc .cb").click();say("図が読みにくい");
              $("cp").value="{}";say("期限を延ばしたい");await wait();
              window.more={node:node("work").textContent,saved:JSON.parse(localStorage.getItem("mission-comments-sample")).c.length};
              $("ca").click();await wait();more.msg=$("cs").textContent""")
            self.assertEqual(len(out["copied"]), 1)
            for text in (self.mid, "第1版へのコメント（4件）", "1. 作業 work（作業）\n→ 範囲を狭めたい",
                         "2. 作業 work（作業）のレビュー r1 の観点\n→ 観点を足したい",
                         "3. 設計と結果「仕組み」\n→ 図が読みにくい", "4. 計画の全体\n→ 期限を延ばしたい"):
                self.assertIn(text, out["copied"][0])
            self.assertIn("コメント 2", out["node"])
            self.assertEqual(out["saved"], 4)
            self.assertIn("チャットに貼って", out["msg"])

    def test_comment_can_be_edited_deleted_and_restored(self):
        out = self.drive("""localStorage.clear();const act=x=>document.querySelector(`[data-do=${x}]`).click();
          node("work").click();await wait();say("元の文");
          $("ct").value="書きかけ";$("ct").oninput();$("pprev").click();await wait();$("pnext").click();await wait();
          window.more={draft:$("ct").value};
          act("edit");$("ce").value="<b>直した文</b>";act("save");more.edited=$("pc").innerText;
          act("del");more.deleted=$("pc").innerText;$("cs").querySelector("button").click();
          $("plist").click();$("ca").click()""")
        self.assertEqual(out["draft"], "書きかけ")
        self.assertIn("<b>直した文</b>", out["edited"])
        self.assertNotIn("直した文", out["deleted"])
        self.assertIn("→ <b>直した文</b>", out["copied"][0])
    def test_answers(self):
        out = self.drive("""$("q1-1").click();$("note").value="補足あり";$("copy").click()""")
        self.assertIn("第1版への回答", out["copied"][0])
        self.assertIn("→ 案B", out["copied"][0])
        self.assertIn("補足あり", out["copied"][0])

    def test_overturn(self):
        self.approve()
        self.cli("decide", "--step", "work", "--kind", "provisional", "--fact", "形式が未定", "--option", "維持",
                 "--option", "変更", "--chosen", "維持", "--why", "互換性", "--undo", "設定を戻す")
        out = self.drive("""document.querySelector("#decb textarea").value="変更にする";document.querySelector("#decb button").click()""")
        self.assertIn("判断を覆します", out["copied"][0])
        self.assertIn("→ 変更にする", out["copied"][0])

    def test_text_is_shown_when_copy_fails(self):
        out = self.drive("""localStorage.clear();window.noCopy=true;$("cm").click();say("意見");
          $("ca").click();await wait();$("ca").click();await wait();
          window.more={shown:[...document.querySelectorAll("textarea.out")].map(x=>x.value)}""")
        self.assertEqual(len(out["shown"]), 1)
        self.assertIn("→ 意見", out["shown"][0])
    def test_answer_to_cloud_question(self):
        self.approve()
        report = dict(id="work", run="run1", status="question", question=dict(id="q", text="どちらにしますか"))
        out = self.drive("""document.querySelector("#repb textarea").value="案B";document.querySelector("#repb button").click()""", [report])
        self.assertIn("作業 work（作業）：どちらにしますか\n→ 案B", out["copied"][0])
