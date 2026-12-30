"""Lost acknowledgements after real durable writes, with an isolated headless browser."""
import base64
import contextlib
import http.server
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tests/piper-unit'))
import _env
from test_dbtools import DbManagerTest
import dbtools

DbManagerTest.setUpClass()
case = DbManagerTest('test_grid_operation_replay_and_unknown_retry_never_duplicate')
case.setUp()
manager, key = case.m, case.key
connection = key + '/local'
store = manager._db_store()
store['connections'] = [dict(c, engine='postgres') for c in store['connections'] if c['name'] == connection]
manager._db_save(store)
dbtools.write_secret(connection, 'fixture-only')
with contextlib.closing(sqlite3.connect(case.dbs['dev'])) as db:
    db.executescript("CREATE TABLE race_item(id INTEGER PRIMARY KEY, label INTEGER);"
                     "INSERT INTO race_item VALUES(1,'111'),(2,'222'),(3,'333');")
    db.execute('CREATE TABLE ack_item(id INTEGER PRIMARY KEY,label TEXT)')
    db.execute('CREATE TABLE long_item(id INTEGER PRIMARY KEY, label TEXT)')
    db.executemany("INSERT INTO long_item VALUES(?, ?)", [(i, 'ok' if i != 501 else 'x' * 1048577) for i in range(1, 502)])
    db.execute('CREATE TABLE bulk_item(id INTEGER PRIMARY KEY, label TEXT)')
    db.executemany("INSERT INTO bulk_item VALUES(?, 'original')", [(i,) for i in range(1, 1202)])
    db.commit()
driver = Path(_env.ROOT) / 'ack-driver.py'
driver.write_text("import sys\nsys.path.insert(0," + repr(str(ROOT / 'tests/piper-unit')) + ")\nfrom dbfake_sqlite import SQLite\nDRIVERS={'postgres':SQLite}\n")
os.environ['PIPER_DB_TEST_DRIVERS'] = str(driver)
HTML = '''<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="/piper/app.css">
<style>html,body,#fixture{height:100%;margin:0}#fixture{display:flex}#toast{position:fixed;bottom:0;left:0;z-index:99;background:var(--panel);padding:10px}</style>
<div id="fixture"></div><div id="toast" role="status"></div><script>window.startupErrors=[];window.addEventListener("error",e=>startupErrors.push(e.message||e.target?.src));</script><script type="module">
import {createDbView,dbApi} from '/piper/dist/dbview.js';
window.errors=[];window.requests=[];window.lost=[];window.drop='';window.closedCommit=false;
window.api=dbApi;
window.addEventListener('error',e=>errors.push(e.message+' '+(e.error?.stack??'')));
const request=async(name,args)=>{
  requests.push({name,args});
  const r=await fetch('/fixture/'+name,{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify(args)});
  const data=await r.json();
  if(!r.ok)throw new Error(data.error);
  if(name==='query' && window.shortPage) {
    window.shortPage=false;
    data.rows=data.rows.slice(0,2);data.more=true;data.truncated_cells=[[0,'label']];
  }
  if(name==='query' && window.failRead){ window.failRead=false;throw new Error('Synthetic reload failure'); }
  if(window.hold===name){
    window.hold=null;
    await new Promise(resolve=>window.release=resolve);
    window.release=null;
  }
  if(data.committed===true && (drop==='grid' && name==='execute' || drop==='commit' && name==='tx' && args[0].op==='commit')) {
    lost.push({name,args,status:r.status,data});drop='';throw new TypeError('Synthetic lost acknowledgement after completed HTTP 200');
  }
  return {data};
};
for(const name of ['all','meta','connections','history'])dbApi[name]=(...args)=>request(name,args);
for(const name of ['query','execute','tx'])dbApi[name]=b=>request(name,[b]);
dbApi.running=async()=>({data:{running:[]}});
window.view=createDbView({toast:t=>document.querySelector('#toast').textContent=t,modal:(title,...nodes)=>{const modal=document.createElement('div');modal.id='dialog';modal.append(title,...nodes);document.body.append(modal)},closeModal:()=>document.querySelector('#dialog')?.remove(),projects:()=>[{key:'__KEY__',title:'Synthetic acknowledgements'}],pending:()=>[]});
view.el.style.cssText='width:100%;height:100%;min-width:0';document.querySelector('#fixture').append(view.el);view.show();window.addEventListener('keydown',e=>view.onKey(e));window.ready=true;
</script>'''.replace('__KEY__', key)

http_events = []

class Handler(http.server.SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)
    def log_message(self, *args):
        http_events.append(str(args))
    def do_GET(self):
        if self.path == '/':
            self.send_response(200); self.send_header('content-type', 'text/html'); self.send_header('content-length', str(len(HTML.encode()))); self.end_headers(); self.wfile.write(HTML.encode())
        elif self.path.startswith('/piper/'):
            self.path = '/piper/web/' + self.path[7:]; super().do_GET()
        else:
            self.send_error(404)
    def do_POST(self):
        try:
            args = json.loads(self.rfile.read(int(self.headers['content-length'])))
            name = self.path.rsplit('/', 1)[1]
            if name in ('query', 'execute', 'tx'):
                kwargs = dict(args[0]); kwargs['key'] = kwargs.pop('project')
                result = getattr(manager, 'db_gui_' + name)(**kwargs)
            elif name == 'all':
                result = manager.db_gui_all(); result['status']['ready'] = False
            else:
                result = getattr(manager, 'db_gui_' + name)(*args)
            self.send_response(200)
        except Exception as error:
            self.send_response(409); result = {'error': str(error)}
        payload = json.dumps(result).encode()
        self.send_header('content-type', 'application/json'); self.send_header('content-length', str(len(payload))); self.end_headers(); self.wfile.write(payload)

class FixtureServer(http.server.ThreadingHTTPServer):
    request_queue_size = 128

server = FixtureServer(('127.0.0.1', 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
env = dict(os.environ, AGENT_BROWSER_PROFILE=str(Path(os.environ['TEST_SANDBOX_WORK']) / 'db-ack-profile'))
SESSION = 'audit-db-ack-' + str(os.getpid())
def ab(*args):
    result = subprocess.run(['agent-browser', '--session', SESSION, '--json', *args], capture_output=True, text=True, env=env, timeout=45)
    if result.returncode:
        raise RuntimeError(result.stderr or result.stdout)
    data = json.loads(result.stdout)
    if not data.get('success'):
        raise RuntimeError(str(data))
    return data.get('data', {})
def js(code):
    return ab('eval', code).get('result')
def wait(code):
    ab('wait', '--fn', code)
def button(name):
    if name == 'Commit': ab('click', '.db-tx button.primary')
    else: ab('find', 'role', 'button', 'click', '--name', name, '--exact')
def check(value, label):
    assert value, label
    checks.append(label); print('CHECK ' + label, flush=True)
def screen(name):
    # The fixture's persistent status node stands in for the app's transient toast.
    # Confirmed / closed-result captures show the new result after that toast expires.
    if 'confirmed' in name or 'closed' in name:
        js('document.querySelector("#toast").textContent=""')
    path = Path(os.environ['TEST_SANDBOX_WORK']) / name
    ab('screenshot', str(path)); screens[name] = base64.b64encode(path.read_bytes()).decode()
def count(label):
    with contextlib.closing(sqlite3.connect(case.dbs['dev'])) as db:
        return db.execute('SELECT count(*) FROM ack_item WHERE label=?', (label,)).fetchone()[0]
def row(label):
    button('+ Row')
    cell = '.db-gc[data-r="-1"][data-c="1"]'
    ab('click', cell); ab('focus', '.db-grid'); ab('press', 'F2'); wait('!!document.querySelector(".db-gc.editing input,.db-gc.editing textarea")')
    ab('fill', '.db-gc.editing input,.db-gc.editing textarea', label); ab('press', 'Enter')
    wait('!![...document.querySelectorAll("button")].find(b=>b.textContent.includes("Submit"))')
def submit():
    ab('click', '.db-pending button.primary')
def run(sql):
    before = js('requests.filter(r=>r.name==="tx"&&r.args[0].op==="exec").length')
    ab('fill', 'textarea[aria-label=SQL]', sql)
    js('(()=>{const t=document.querySelector("textarea[aria-label=SQL]");t.focus();t.setSelectionRange(t.value.length,t.value.length);t.dispatchEvent(new Event("keyup"));})()')
    ab('press', 'Control+Enter')
    wait('requests.filter(r=>r.name==="tx"&&r.args[0].op==="exec").length>' + str(before) + '&&!document.querySelector(".db-bar button[aria-label=cancel]")')

def grid_races():
    """Only delivery is delayed. Both queries and the write are real."""
    def where(condition):
        ab('fill', '.db-where-in', condition)
        ab('press', 'Enter')

    def edit(row, value, column=1):
        cell = f'.db-gc[data-r="{row}"][data-c="{column}"]'
        ab('click', cell)
        ab('press', 'F2')
        ab('fill', '.db-cedit', value)
        ab('press', 'Enter')
        if row:
            ab('click', cell)

    def hold(method):
        js('window.hold=' + json.dumps(method))

    def release():
        js('release();true')
        wait('!window.release&&!document.querySelector(".db-count").innerText.includes("loading")')

    js('view.openReference(' + json.dumps(key) + ',' + json.dumps(connection) + ',"main","race_item")')
    wait('document.querySelector(".db-gr .db-gc")?.textContent==="1" && !document.querySelector(".db-count").innerText.includes("loading")')
    hold('query')
    where('id=1')
    wait('!!window.release')
    where('id=2')
    wait('document.querySelector(".db-gr .db-gc")?.textContent==="2" && !document.querySelector(".db-count").innerText.includes("loading")')
    edit(0, '444')
    release()
    latest = js('document.querySelector(".db-where-in").value==="id=2" && document.querySelector(".db-gr .db-gc").textContent==="2"')
    draft = js('!!document.querySelector(".db-pending")?.innerText.includes("444")')
    if js('!!document.querySelector(".db-pending")'):
        ab('click', '.db-pending .db-pend-h > button:nth-last-child(2)')
        wait('!document.querySelector(".db-pending")')
    where('id>0')
    wait('document.querySelector(".db-grid")?.innerText.includes("333")')
    ab('click', 'xpath=//*[contains(@class,"db-ghn") and text()="label"]')
    wait('!document.querySelector(".db-count").innerText.includes("loading")')
    edit(1, '555')
    hold('execute')
    submit()
    wait('!!window.release')
    ab('click', '.db-gc[data-r="0"][data-c="1"]')
    ab('press', 'F2')
    accepted = js('!!document.querySelector(".db-cedit")')
    if accepted:
        ab('fill', '.db-cedit', '666')
        ab('press', 'Enter')
    release()
    wait('document.querySelector(`.db-gc[data-r="2"][data-c="1"]`)?.textContent==="555"')
    kept = not accepted or js('!!document.querySelector(".db-pending")?.innerText.includes("666")')
    selected = js('document.querySelector(".db-gc.sel")?.textContent??null')
    with contextlib.closing(sqlite3.connect(case.dbs['dev'])) as db:
        check(db.execute('SELECT * FROM race_item ORDER BY id').fetchall() ==
              [(1, 111), (2, 555), (3, 333)], 'only the approved row changed')
    check((latest, draft, kept, selected) == (True, True, True, '555'),
          f'latest filter={latest}, draft={draft}, pending save protected={kept}, selected={selected}')

    # In one batch, a different row can take over the selected row's old key.
    edit(1, '4', 0)
    edit(2, '3', 0)
    ab('click', '.db-gc[data-r="1"][data-c="1"]')
    submit()
    wait('document.querySelector(`.db-gc[data-r="1"][data-c="0"]`)?.textContent==="4"')
    with contextlib.closing(sqlite3.connect(case.dbs['dev'])) as db:
        check(db.execute('SELECT * FROM race_item ORDER BY id').fetchall() ==
              [(1, 111), (3, 555), (4, 333)], 'key reassignment changed just the selected keys')
    check(js('document.querySelector(".db-gc.sel")?.textContent??null') in (None, '333'),
          'reusing a primary key cannot transfer selection to its new owner')

    # Sort descending and remove the selected row from the filter by editing it.
    ab('click', 'xpath=//*[contains(@class,"db-ghn") and text()="label"]')
    wait('document.querySelector(`.db-gc[data-r="0"][data-c="1"]`)?.textContent==="555"')
    where('label < 600')
    wait('!document.querySelector(".db-count").innerText.includes("loading")')
    edit(0, '777')
    submit()
    wait('document.querySelector(`.db-gc[data-r="0"][data-c="1"]`)?.textContent==="333"')
    ab('focus', '.db-grid')
    ab('press', 'Control+Alt+n')
    check(js('!document.querySelector(".db-gc.sel,.db-pending")'), 'a filtered-out row leaves no shortcut target')

    def writes():
        return js('requests.filter(r=>r.name==="execute").length')

    before = writes()
    edit(0, '451')
    with contextlib.closing(sqlite3.connect(case.dbs['dev'])) as db:
        db.execute('UPDATE race_item SET label=452 WHERE id=4')
        db.commit()
    submit()
    wait('document.querySelector("#toast").textContent.includes("Not saved")')
    check(writes() == before + 1 and js('document.querySelector(".db-pending")?.innerText.includes("451")'),
          'conflict retains the draft and never retries automatically')
    ab('click', '.db-pending .db-pend-h > button:nth-last-child(2)')
    where('id=4')
    wait('document.querySelector(".db-grid")?.innerText.includes("452")')
    edit(0, '453')
    js('window.failRead=true')
    submit()
    wait('document.querySelector(".db-err")?.textContent.includes("Synthetic reload failure")')
    ab('press', 'Control+s')
    check(writes() == before + 2 and js('!document.querySelector(".db-pending,.db-gc[data-r],.db-gc.sel,.db-cedit")'),
          'a failed read after commit cannot rearm a stale write')
    with contextlib.closing(sqlite3.connect(case.dbs['dev'])) as db:
        check(db.execute('SELECT * FROM race_item ORDER BY id').fetchall() ==
              [(1, 111), (3, 777), (4, 453)], 'other rows survive conflict, reload and retry')

        db.executemany('INSERT INTO race_item VALUES(?,0)', [(i,) for i in range(5, 506)])
        db.commit()
    where('label=0')
    wait('document.querySelector(".db-gr .db-gc")?.textContent==="5"')
    ab('click', '.db-gc[data-r="0"][data-c="1"]')
    ab('click', '.db-page button[aria-label="next page"]')
    wait('document.querySelector(".db-gr .db-gc")?.textContent==="505"')
    ab('focus', '.db-grid')
    ab('press', 'Control+Alt+n')
    check(writes() == before + 2 and js('!document.querySelector(".db-gc.sel,.db-pending")'),
          'page change with equal sort values uses key order and leaves no stale selection')
    js('window.shortPage=true')
    ab('click', '.db-page button[aria-label="previous page"]')
    wait('document.querySelector(".db-gr .db-gc")?.textContent==="5"')
    check(js('!!document.querySelector(\'.db-page [aria-label="next page"]:enabled\')'), 'byte-budget limited page still has more rows')
    js('document.querySelector(".db-gr .db-gc").dispatchEvent(new MouseEvent("contextmenu",{bubbles:true}))')
    js('[...document.querySelectorAll("[data-menu-id]")].find(e=>e.dataset.menuId==="Clone row").click()')
    check(js('!document.querySelector(".db-pending")&&document.querySelector("#toast").textContent.includes("incomplete")'),
          'cannot clone an incomplete cell into a new row')
    js('localStorage.setItem("piper.db.page","100")')
    ab('click', '.db-page button[aria-label="next page"]')
    wait('document.querySelector(".db-gr .db-gc")?.textContent==="7"')
    ab('click', '.db-page button[aria-label="previous page"]')
    wait('document.querySelector(".db-gr .db-gc")?.textContent==="5"')
    js('localStorage.removeItem("piper.db.page")')


checks, screens, error = [], {}, None
try:
    ab('open', f'http://127.0.0.1:{server.server_port}/'); ab('set', 'viewport', '1440', '1000')
    wait('window.ready&&!!document.querySelector(".db-cname2")'); ab('click', '.db-cname2')
    wait('document.querySelector(".db-tree")?.innerText.includes("ack_item")')
    js('view.openReference(' + json.dumps(key) + ',' + json.dumps(connection) + ',"main","ack_item")')
    wait('!![...document.querySelectorAll("button")].find(b=>b.textContent==="+ Row")')
    button('new console')
    ab('fill','textarea[aria-label=SQL]','-- DRAFT-781\nselect 7;')
    check(js('view.hasUnsaved()'), 'SQL draft participates in unload and navigation guards')
    js('view.refresh()')
    wait('document.querySelector("textarea[aria-label=SQL]")?.value.includes("DRAFT-781")')
    ab('click','.db-tab.on .db-tab-x')
    wait('!!document.querySelector("#dialog")')
    button('Keep')
    check('DRAFT-781' in js('document.querySelector("textarea[aria-label=SQL]").value'), 'declining discard preserves the SQL')
    ab('click','.db-tab.on .db-tab-x')
    js('document.querySelector("textarea[aria-label=SQL]").value="select 123";document.querySelector("textarea[aria-label=SQL]").dispatchEvent(new Event("input"));true')
    button('Discard')
    check(js('document.querySelector("textarea[aria-label=SQL]")?.value==="select 123"'), 'old discard never deletes newer SQL')
    ab('click','.db-tab.on .db-tab-x')
    button('Discard')
    check(js('!view.hasUnsaved() && !requests.some(r=>JSON.stringify(r).includes("DRAFT-781"))'), 'explicitly discarded SQL never executes')
    row('grid-lost'); js('window.drop="grid"'); submit()
    wait('document.querySelector("#toast").textContent.includes("Save outcome unknown")')
    check(count('grid-lost') == 1, 'lost grid HTTP200 acknowledgement follows one durable generated row')
    check(js('lost[0].status===200&&lost[0].data.committed===true'), 'seam drops only a finished successful execute response')
    check('Not saved' not in js('document.querySelector("#toast").textContent'), 'unknown save does not falsely claim Not saved')
    screen('db-ack-grid-unknown.png')
    submit(); wait('!document.querySelector(".db-pending")')
    check(count('grid-lost') == 1, 'explicit Submit retry retrieves receipt without duplicate row')
    check(js('(()=>{const a=requests.filter(r=>r.name==="execute");return a[0].args[0].operation_id===a[1].args[0].operation_id&&a[1].args[0].retry===true})()'), 'grid retry keeps exact operation id and marks explicit retry')
    row('grid-lost'); submit(); wait('!document.querySelector(".db-pending")')
    check(count('grid-lost') == 2, 'new intentional identical grid INSERT creates a second row')
    check(js('requests.filter(r=>r.name==="execute").at(-1).args[0].operation_id!==requests.filter(r=>r.name==="execute")[0].args[0].operation_id'), 'new intentional grid operation has a new id')
    screen('db-ack-grid-confirmed.png')
    ab('press', 'Control+Shift+l'); wait('!!document.querySelector("textarea[aria-label=SQL]")'); button('Read-write')
    run("INSERT INTO ack_item(label) VALUES('tx-lost')"); wait('!!document.querySelector(".db-tx")')
    js('window.drop="commit"'); button('Commit')
    wait('document.querySelector("#toast").textContent.includes("Transaction outcome unknown")')
    check(count('tx-lost') == 1, 'lost console Commit acknowledgement follows one durable row')
    check(js('lost[1].status===200&&lost[1].data.committed===true'), 'seam drops only a finished successful Commit response')
    check('outcome unknown' in js('document.querySelector(".db-status").innerText'), 'unknown Commit status bar does not claim an open transaction')
    check('not committed' not in js('document.querySelector(".db-tx").innerText'), 'unknown transaction banner never falsely claims not committed')
    check('Nothing is written until' not in js('document.querySelector(".db-tx").innerText'), 'unknown banner does not claim the write is still pending')
    screen('db-ack-commit-unknown.png')
    before = js('requests.filter(r=>r.name==="tx"&&r.args[0].op==="exec").length')
    ab('press', 'Control+Enter')
    check(js('requests.filter(r=>r.name==="tx"&&r.args[0].op==="exec").length') == before, 'unknown Commit blocks repeated SQL until acknowledgement is resolved')
    button('Commit'); wait('!document.querySelector(".db-tx")')
    check(count('tx-lost') == 1, 'explicit Commit retry confirms previous commit without repeating SQL')
    check('Run the statements again' not in js('document.body.innerText'), 'Commit recovery never advises rerunning committed SQL')
    check(js('(()=>{const a=requests.filter(r=>r.name==="tx"&&r.args[0].op==="commit");return a[0].args[0].operation_id===a[1].args[0].operation_id&&a[1].args[0].retry===true})()'), 'Commit retry keeps its own operation identity')
    run("INSERT INTO ack_item(label) VALUES('tx-lost')"); wait('!!document.querySelector(".db-tx")'); button('Commit'); wait('!document.querySelector(".db-tx")')
    check(count('tx-lost') == 2, 'new transaction in same console commits intentional same SQL')
    check(js('(()=>{const a=requests.filter(r=>r.name==="tx"&&r.args[0].op==="commit");return a[0].args[0].tx===a.at(-1).args[0].tx&&a[0].args[0].operation_id!==a.at(-1).args[0].operation_id})()'), 'reused console txId has a distinct new Commit operation id')
    screen('db-ack-commit-confirmed.png')

    def blocked_export(label):
        js('document.querySelector("#toast").textContent=""')
        button('Export')
        check(js('document.body.innerText.includes("incomplete values") && ![...document.querySelectorAll("[data-menu-id]")].some(e=>e.dataset.menuId.startsWith("Copy as "))'), label)
        ab('press', 'Escape')

    for in_tx in (False, True):
        if in_tx:
            run("UPDATE long_item SET label='changed' WHERE id IN (1,501)")
            wait('!!document.querySelector(".db-tx")')
            blocked_export('sampled before value truncated by worker cannot be exported')
            button('Rollback')
            wait('!document.querySelector(".db-tx")')
            run("UPDATE long_item SET label='changed' WHERE id=1")
            wait('!!document.querySelector(".db-tx")')
        run("SELECT id, label FROM long_item ORDER BY id")
        wait('!!document.querySelector(\'.db-rhead [aria-label="next page"]:enabled\')')
        ab('click', '.db-rhead [aria-label="next page"]')
        wait('document.querySelector(".db-gr .db-gc")?.textContent==="501"')
        blocked_export('second page of read-write SELECT retains truncation information, open transaction=' + str(in_tx))
        if in_tx:
            button('Rollback')
            wait('!document.querySelector(".db-tx")')


    for sql in ("UPDATE bulk_item SET label='new'", "DELETE FROM bulk_item"):
        run(sql + " WHERE id BETWEEN 1 AND 1201")
        wait('!!document.querySelector(".db-tx")')
        header = js('document.querySelector(".db-rhead").innerText')
        check('1201 affected' in header and 'sample' in header.lower() and '20' in header,
              sql + ': distinguish the 20 sampled rows from 1201 affected')
        ab('click', '.db-tx button:first-of-type')
        wait('!document.querySelector(".db-tx")')
        with contextlib.closing(sqlite3.connect(case.dbs['dev'])) as db:
            check(db.execute("SELECT COUNT(*) FROM bulk_item WHERE label='original'").fetchone()[0] == 1201,
                  sql + ': rollback preserved all rows')
    # A genuinely absent worker is UNKNOWN, including the secondary result note.
    run("UPDATE ack_item SET label=label WHERE 0=1"); wait('!!document.querySelector(".db-tx")')   # a plain SELECT opens none (2026-12-16)
    tx = js('requests.filter(r=>r.name==="tx"&&r.args[0].op==="exec").at(-1).args[0].tx')
    manager.db_gui_tx(key, connection, 'rollback', tx=tx)
    button('Commit'); wait('!document.querySelector(".db-tx")')
    check('its outcome could not be confirmed' in js('document.querySelector(".db-err").innerText'), 'closed transaction error says outcome unknown')
    check('Transaction committed' not in js('document.querySelector(".db-result")?.innerText??document.querySelector(".db-body").innerText'), 'unknown result note does not falsely claim committed')
    screen('db-ack-closed-unknown.png')
    grid_races()
    # Data is available even if its description is not. Never claim that it is still loading.
    js("""window.meta=api.meta;api.meta=(...a)=>a[2]==='describe'
        ?Promise.reject(new Error('metadata unavailable')):meta(...a);true""")
    js('view.openReference(' + json.dumps(key) + ',' + json.dumps(connection) + ',"main","customer")')
    wait('document.querySelector(".db-rscroll")?.innerText.includes("customer") && !document.querySelector(".db-count")?.innerText.includes("loading")')
    missing = js('document.querySelector(".db-rscroll").innerText')
    js("api.meta=meta;true")
    ab('click', '.db-rfoot button')
    wait('!!document.querySelector(".db-hi")')
    first = js('document.querySelector(".db-hi").innerText')
    js("window.hist=api.history;api.history=()=>new Promise((_,no)=>window.rejectHistory=no);view.refresh();true")
    wait('!!window.rejectHistory')
    loading = js('document.querySelector(".db-rscroll").innerText')
    js("rejectHistory(new Error('history unavailable'));true")
    failed = js('document.querySelector(".db-rscroll").innerText')
    check('failed' in missing.lower() and 'loading' not in missing.lower(), 'metadata error ends loading and disables editing')
    check('loading' in loading.lower() and first in loading, 'refresh keeps SQL history visible')
    check('failed' in failed.lower() and first in failed and 'No queries yet' not in failed, 'failed refresh keeps previous history')
    js("api.history=hist;view.refresh();true")
    wait('!document.querySelector(".db-rscroll").innerText.includes("failed") && !!document.querySelector(".db-hi")')
    check(not js('errors.length'), 'no browser JavaScript errors')
except Exception:
    error = traceback.format_exc() + '\nHTTP ' + str(http_events)
    try:
        screen('db-ack-error.png')
    except Exception as diagnostic:
        error += '\nSCREEN ' + str(diagnostic)
    try:
        error += '\nDOM ' + str(js('({text:document.body.innerText,ready:window.ready,startupErrors:window.startupErrors,errors:window.errors,requests:window.requests?.slice(-6)})'))
    except Exception as diagnostic:
        error += '\nDOM unavailable ' + str(diagnostic)
finally:
    try: ab('close')
    except Exception: pass
    server.shutdown(); server.server_close()
    for worker in list(manager._db_workers.values()): worker.kill()
    case.doCleanups(); DbManagerTest.doClassCleanups()
print('RESULT ' + json.dumps({'checks': checks, 'screenshots': screens, 'error': error}))
if error: sys.exit(1)
