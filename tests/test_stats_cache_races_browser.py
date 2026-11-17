"""Independent browser regressions for stats request/cache orchestration.

Uses the actual cache/load functions and startup expression from stats.js, with
controlled fetch promises and tiny DOM/render doubles. No server or DB is used.
Run this file only; QCP_QA_BROWSER may point to Chromium/Chrome/Edge. An isolated
headless profile is created under pytest's temporary directory. No downloads.
QCP_QA_STATS_JS optionally selects an older JS file for negative-control checks.
"""
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest


CASES = ("late_main_after_refresh", "same_key_tickets_both_apis", "reload_refresh_overlap",
         "filters_by_and_view_as_scope", "late_ops_after_by_change")


def _browser():
    candidates = [os.environ.get("QCP_QA_BROWSER"),
                  shutil.which("chromium"), shutil.which("chromium-browser"),
                  shutil.which("google-chrome"), shutil.which("msedge"),
                  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"]
    return next((p for p in candidates if p and Path(p).is_file()), None)


def _harness(source):
    cache = source[source.index("  const SC = (() => {"):source.index("  function showAsOf(")]
    ops = source[source.index("  async function loadOps("):source.index("  function renderOps() {")]
    start = source.index("  const refreshBtn =")
    end = source.index("\n  // ", source.index("  let loadSeq = 0, opsSeq = 0;"))
    load = source[start:end]
    startup = source.strip().splitlines()[-2].strip().removesuffix(";")
    setup = r"""
const nodes={'stats-root':{dataset:{cacheScope:scopeValue},style:{}},'xlsx':{},'kpis':{innerHTML:''},
 'stats-refresh':{disabled:false,addEventListener(t,cb){this.cb=cb}}};
const document={getElementById(id){return nodes[id]||null}};
const performance={getEntriesByType(){return [{type:navType}]}};
const history={replaceState(){}};
let filter='source=new',last=null,trendEnd=null,opsBy='week',opsData=null;
const opsSec={hidden:false},requests=[],rendered=[];
function params(){return filter}function scope(){}function esc(x){return String(x)}function showAsOf(){}
function render(d){rendered.push(['main',d.marker])}function renderOps(){rendered.push(['ops',opsData.marker])}
function fetch(url){return new Promise(resolve=>requests.push({url,resolve(marker){
 resolve({ok:true,json:async()=>({marker})})}}))}
"""
    body = setup + cache + ops + load + """
return {load,loadOps,getJSON,SC,requests,rendered,refresh:()=>nodes['stats-refresh'].cb(),
setFilter(v){filter=v},setBy(v){opsBy=v},start:()=>STARTUP};
""".replace("STARTUP", startup)
    scenarios = r"""
const build=new Function('sessionStorage','navType','scopeValue',BODY);
const tick=()=>new Promise(r=>setTimeout(r,0));
const results={};
(async()=>{
 sessionStorage.clear();let h=build(sessionStorage,'navigate','scope-A');
 const old=h.start(),refresh=h.refresh();h.requests[1].resolve('FRESH');await tick();
 h.requests[2].resolve('FRESH_OPS');await refresh;h.requests[0].resolve('OLD');await old;
 results.late_main_after_refresh={pass:h.SC.get('/api/stats','source=new').data.marker==='FRESH',
  cache:h.SC.get('/api/stats','source=new').data.marker,visible:h.rendered};

 const ticketResults=[];
 for(const api of ['/api/stats','/api/stats/operators']){
  sessionStorage.clear();h=build(sessionStorage,'navigate','scope-A');
  const a=h.getJSON(api,'source=new',true,()=>true),b=h.getJSON(api,'source=new',true,()=>true);
  h.requests[1].resolve('NEWER');await b;h.requests[0].resolve('OLDER');await a;
  ticketResults.push(h.SC.get(api,'source=new').data.marker);
 }
 results.same_key_tickets_both_apis={pass:ticketResults.every(v=>v==='NEWER'),values:ticketResults};

 sessionStorage.clear();sessionStorage.setItem('qcp-stats:scope','scope-A');
 sessionStorage.setItem('qcp-stats:scope-A|/api/stats/operators?source=new&by=week',
  JSON.stringify({at:1,data:{marker:'CACHED_OLD_OPS'}}));
 h=build(sessionStorage,'reload','scope-A');const initial=h.start(),again=h.refresh();
 h.requests[0].resolve('OLD_MAIN');await initial;h.requests[1].resolve('FRESH_MAIN');await tick();
 if(h.requests[2])h.requests[2].resolve('FRESH_OPS');await again;
 results.reload_refresh_overlap={pass:h.requests.length===3&&h.rendered.some(r=>r[0]==='ops'&&r[1]==='FRESH_OPS'),
  requests:h.requests.map(r=>r.url),visible:h.rendered};

 sessionStorage.clear();h=build(sessionStorage,'navigate','scope-A');
 h.SC.set('/api/stats','source=new',{marker:'NEW'});h.SC.set('/api/stats','source=all',{marker:'ALL'});
 h.SC.set('/api/stats/operators','source=new&by=day',{marker:'DAY'});
 h.SC.set('/api/stats/operators','source=new&by=week',{marker:'WEEK'});
 const keysOK=h.SC.get('/api/stats','source=new').data.marker==='NEW'&&
  h.SC.get('/api/stats','source=all').data.marker==='ALL'&&
  h.SC.get('/api/stats/operators','source=new&by=day').data.marker==='DAY'&&
  h.SC.get('/api/stats/operators','source=new&by=week').data.marker==='WEEK';
 const returned=build(sessionStorage,'navigate','scope-A');
 const returnOK=returned.SC.get('/api/stats','source=new').data.marker==='NEW';
 const viewAs=build(sessionStorage,'navigate','scope-VIEW-AS');
 const isolate=viewAs.SC.get('/api/stats','source=new')===null&&
  !Object.keys(sessionStorage).some(k=>k.includes('scope-A|'));
 results.filters_by_and_view_as_scope={pass:keysOK&&returnOK&&isolate};

 sessionStorage.clear();h=build(sessionStorage,'navigate','scope-A');
 const week=h.loadOps('source=new',true);h.setBy('day');const day=h.loadOps('source=new',true);
 h.requests[1].resolve('DAY');await day;h.requests[0].resolve('OLD_WEEK');await week;
 results.late_ops_after_by_change={pass:h.SC.get('/api/stats/operators','source=new&by=week')===null&&
  h.SC.get('/api/stats/operators','source=new&by=day').data.marker==='DAY'&&
  h.rendered.length===1&&h.rendered[0][1]==='DAY',visible:h.rendered};
 document.body.textContent=JSON.stringify(results);
})().catch(e=>{document.body.textContent=JSON.stringify({error:String(e),stack:e.stack})});
""".replace("BODY", json.dumps(body, ensure_ascii=True))
    return '<!doctype html><meta charset="utf-8"><body><script>' + scenarios + "</script>"


@pytest.fixture(scope="module")
def browser_results(tmp_path_factory):
    browser = _browser()
    if not browser:
        pytest.skip("Set QCP_QA_BROWSER to a local Chromium/Chrome/Edge executable")
    path = tmp_path_factory.mktemp("stats-cache-races")
    js = Path(os.environ.get("QCP_QA_STATS_JS") or
              Path(__file__).resolve().parents[1] / "app/static/js/stats.js")
    page = path / "races.html"
    page.write_text(_harness(js.read_text(encoding="utf-8-sig")), encoding="utf-8")
    result = subprocess.run([browser, "--headless=new", "--disable-gpu", "--no-first-run",
                             "--disable-background-networking", "--user-data-dir=" + str(path / "profile"),
                             "--virtual-time-budget=3000", "--dump-dom", page.as_uri()],
                            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=35)
    assert result.returncode == 0, "Headless browser failed"
    body = re.search(r"<body[^>]*>(.*?)</body>", result.stdout, re.S)
    assert body, "Browser returned no document"
    data = json.loads(html.unescape(body.group(1)))
    assert "error" not in data, data
    return data


@pytest.mark.parametrize("case", CASES)
def test_cache_race_browser_regression(browser_results, case):
    assert browser_results[case]["pass"], browser_results[case]
