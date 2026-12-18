"""Isolated synthetic HTTP integration. See smoke_preqc_http_README.md."""
import argparse
import contextlib
import copy
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Report:
    def __init__(self):
        self.rows = []
        self.root = None

    def check(self, name, condition):
        ok = bool(condition)
        self.rows.append({'number': len(self.rows) + 1, 'name': name, 'pass': ok})
        print(f"{len(self.rows):03d} {'PASS' if ok else 'FAIL'} {name}", flush=True)
        if not ok:
            raise AssertionError(name)

    def cleanup(self, name, action):
        # Each independent cleanup runs even if an earlier one fails.
        try:
            self.check(name, action())
        except AssertionError:
            if not self.rows or self.rows[-1]['pass']:
                try:
                    self.check(name + ' (AssertionError)', False)
                except AssertionError:
                    pass
        except Exception as exc:
            try:
                self.check(name + ' (' + type(exc).__name__ + ')', False)
            except AssertionError:
                pass

    def finish(self):
        passed = sum(row['pass'] for row in self.rows)
        failed = len(self.rows) - passed
        summary = {'executed': len(self.rows), 'pass': passed, 'fail': failed,
                   'success': failed == 0, 'checks': self.rows}
        if self.root:
            try:
                (self.root / 'report.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
                print('Report: ' + str(self.root / 'report.json'))
            except OSError as exc:
                self.rows.append({'number': len(self.rows) + 1,
                                  'name': 'report write: ' + type(exc).__name__, 'pass': False})
                print(f"{len(self.rows):03d} FAIL report write: {type(exc).__name__}")
                failed += 1
        print(f'SUMMARY: {passed} PASS / {failed} FAIL / {len(self.rows)} CHECKS EXECUTED', flush=True)
        return 1 if failed else 0


def retry_checks(root, sender_env, record, report):
    """Real sender/client + local fault HTTP server; NOT faults in the Pilot API.

    A controlled clock advances retry deadlines without waiting minutes. Socket
    timeout is real; the timeout fixture never forwards/commits the first request.
    """
    from pilot_sync import client, config, main as sender_main, state

    for mode in ('timeout', '503', '429'):
        work = root / ('retry-' + mode)
        work.mkdir()
        source = work / 'results.jsonl'
        source.write_text('', encoding='utf-8')
        fixture = {'requests': 0, 'accepted': [], 'delivered': threading.Event()}

        class FaultHandler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get('Content-Length', '0')))
                fixture['requests'] += 1
                first = fixture['requests'] == 1
                if first and mode == 'timeout':
                    # Wait for the client to observe its timeout before replying.
                    fixture['delivered'].wait(10)
                    status = 503
                elif first:
                    status = int(mode)
                else:
                    fixture['accepted'].append(json.loads(body))
                    status = 201
                # Same ACK as the real receiver: JSON object with the request's validation_id (strict sender ACK).
                vid = json.loads(body).get('validation_id') if body else None
                response = json.dumps({'validation_id': vid, 'duplicate': False}).encode()
                try:
                    self.send_response(status)
                    self.send_header('Content-Type', 'application/json')
                    self.send_header('Content-Length', str(len(response)))
                    if status == 429:
                        self.send_header('Retry-After', '120')
                    self.end_headers()
                    self.wfile.write(response)
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), FaultHandler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        clock = [state.now()]
        outcomes = []
        settings = replace(config.load(dotenv=False), enabled=True,
                           url=f'http://127.0.0.1:{server.server_port}/api/v1/preqc/validations',
                           token=sender_env['PQCV_PILOT_TOKEN'], results=source,
                           state=work / 'checkpoint.json', lock=work / 'sender.lock',
                           source_id='synthetic-retry', allow_insecure_localhost=True,
                           backoff_base_s=60, backoff_cap_s=21600, max_attempts=3)

        def send(url, token, payload, timeout):
            outcome = client.send(url, token, payload, 0.2 if mode == 'timeout' and not outcomes else 10)
            outcomes.append(outcome)
            fixture['delivered'].set()
            return outcome

        def run():
            with contextlib.redirect_stdout(io.StringIO()):
                return sender_main.run_once(settings, sender=send, now_fn=lambda: clock[0])

        try:
            with contextlib.redirect_stdout(io.StringIO()):
                code = sender_main.arm(settings, True)
            report.check(mode + ' retry fixture armed', code == 0)
            retry_record = dict(record, ts=clock[0].isoformat())
            source.write_text(json.dumps(retry_record) + '\n', encoding='utf-8')
            code, result = run()
            checkpoint = state.load(settings.state)
            report.check(mode + ' real HTTP failure classified RETRY', code == 0 and
                         result['retry'] == 1 and len(outcomes) == 1 and outcomes[0].kind == client.RETRY and
                         (outcomes[0].status is None if mode == 'timeout' else outcomes[0].status == int(mode)))
            # G2: a network timeout never reached the server, so it does not consume an attempt
            item = checkpoint['outbox'][0] if checkpoint['outbox'] else {}
            spent = (item.get('attempts') == 0 and item.get('net_failures') == 1) if mode == 'timeout' \
                else item.get('attempts') == 1
            report.check(mode + ' queue persisted without delivery', len(checkpoint['outbox']) == 1 and
                         spent and not checkpoint['dead'] and
                         checkpoint['sent_total'] == 0 and not fixture['accepted'])
            due = dt.datetime.fromisoformat(checkpoint['outbox'][0]['next_at'])
            report.check(mode + ' backoff / Retry-After deadline',
                         (due - clock[0]).total_seconds() == (120 if mode == '429' else 60))
            code, result = run()
            report.check(mode + ' no request before deadline', code == 0 and len(outcomes) == 1 and
                         result['sent'] == 0 and len(state.load(settings.state)['outbox']) == 1)
            clock[0] = due
            code, result = run()
            report.check(mode + ' retry at deadline HTTP 201', code == 0 and result['sent'] == 1 and
                         len(outcomes) == 2 and outcomes[1].status == 201 and len(fixture['accepted']) == 1)
            checkpoint = state.load(settings.state)
            report.check(mode + ' successful retry clears persisted queue',
                         not checkpoint['outbox'] and not checkpoint['dead'] and checkpoint['sent_total'] == 1)
        finally:
            fixture['delivered'].set()
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
            report.check(mode + ' fault server stopped', not thread.is_alive())


def exercise(report):
    parser = argparse.ArgumentParser()
    parser.add_argument('--sender-root', type=Path, required=True)
    parser.add_argument('--work-base', type=Path, required=True,
                        help='Existing git-ignored .qa-* directory inside this worktree')
    args = parser.parse_args()
    repo = Path(__file__).resolve().parents[1]
    temp_base = args.work_base.resolve(strict=True)
    if temp_base.parent != repo or not temp_base.name.startswith('.qa-') or not temp_base.is_dir():
        raise ValueError('work-base must be an existing .qa-* directory directly inside this worktree')
    ignored = subprocess.run(['git', 'check-ignore', '-q', '--', str(temp_base)], cwd=repo)
    report.check('work-base is ignored by Git', ignored.returncode == 0)
    root = Path(tempfile.mkdtemp(prefix='run-', dir=temp_base)).resolve()
    report.root = root
    print('Isolated run: ' + str(root), flush=True)
    # Scope the documented temporary directory to this subprocess and its children.
    # This also keeps app.config's QCP_AGENT guard inside this isolated run.
    os.environ.update(TEMP=str(root), TMP=str(root), TMPDIR=str(root))
    tempfile.tempdir = str(root)
    sender = root / 'sender'
    package = sender / 'pilot_sync'
    package.mkdir(parents=True)
    originals = {}
    # The whole package (the Sender grows modules: extras, f2_note, map_snapshot, schema/...), never .env/caches.
    for source in sorted((args.sender_root / 'pilot_sync').rglob('*')):
        rel = source.relative_to(args.sender_root / 'pilot_sync')
        if source.is_dir() or '__pycache__' in rel.parts or source.name.startswith('.env') or source.suffix == '.pyc':
            continue
        name = rel.as_posix()
        originals[name] = hashlib.sha256(source.read_bytes()).hexdigest()
        (package / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, package / rel)
    # The real CLI loads this explicitly isolated empty configuration file.
    (package / '.env').write_text('', encoding='utf-8')
    data = root / 'pilot-data'
    data.mkdir()
    results = root / 'results.jsonl'
    results.write_text('', encoding='utf-8')
    for key in list(os.environ):
        if key.startswith(('QCP_', 'PQCV_', 'GOOGLE_', 'SMTP_')):
            del os.environ[key]
    os.environ.update(
        QCP_AGENT='1', QCP_DATA_DIR=str(data),
        QCP_DATABASE_URL='sqlite:///' + (data / 'synthetic.db').as_posix(),
        QCP_DISTRIBUTOR_DB=str(data / 'unused-distributor.sqlite'),
        QCP_QC_WORKBOOK=str(data / 'unused.xlsx'), QCP_DEMO_LOGIN='1',
        QCP_API_DOCS='0', QCP_DEMO_PIN='', QCP_SESSION_SECRET=secrets.token_hex(32),
        # HMAC pilot gate (fail closed): both flags + key (>=32) + exactly two pilot managers. Field roles see a
        # result only through a trusted surveyor_refs match (personal ID fingerprint) — never by protocol
        # number / QC case. Production runs Admin-only until enabled (tests/test_preqc_admin_only.py).
        QCP_PREQC_FIELD_VISIBLE='1', QCP_PREQC_REQUIRE_SURVEYOR='1',
        QCP_PREQC_SURVEYOR_KEY='synthetic-smoke-key-' + secrets.token_hex(16),
        QCP_GOOGLE_CLIENT_ID='', QCP_GOOGLE_CLIENT_SECRET='', QCP_SMTP_HOST='',
        QCP_BASE_URL='', PYTHONDONTWRITEBYTECODE='1', PYTHONIOENCODING='utf-8',
        NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost',
    )
    sys.path.insert(0, str(repo))
    sys.path.insert(0, str(sender))
    import httpx
    from sqlalchemy import select
    from app import domain as D
    from app import config as app_config
    expected_db = 'sqlite:///' + (data / 'synthetic.db').as_posix()
    report.check('agent guard uses only isolated paths before database import',
                 app_config.AGENT and app_config.DATA_DIR.resolve() == data.resolve() and
                 app_config.DATABASE_URL == expected_db and
                 app_config.DISTRIBUTOR_DB.resolve() == (data / 'unused-distributor.sqlite').resolve() and
                 app_config.QC_WORKBOOK.resolve() == (data / 'unused.xlsx').resolve())
    from app.db import Base, SessionLocal, engine
    from app.models import (ItemPerson, PreqcApiToken, PreqcValidation, QcItem, Setting, Team, TeamMember, User,
                            UserRole)
    from app.services import preqc_identity
    from app.services.preqc_ingest import issue_token, history
    from app.security import Ctx
    from pilot_sync import client, contract

    Base.metadata.create_all(engine)
    users = {}
    roles = (D.ADMIN, D.SURVEYOR, D.FIELD_MANAGER, D.QC_OPERATOR, D.QC_MANAGER)
    token_id = None
    token = None
    process = None
    with SessionLocal() as db:
        db.add(Setting(key='allowed_responses', value=D.DEFAULT_ALLOWED_RESPONSES))
        for role in roles:
            user = User(full_name='Synthetic ' + role, name_key='synthetic-' + role,
                        email=role + '@example.com', is_demo=True)
            user.roles.append(UserRole(role=role))
            db.add(user)
            db.flush()
            users[role] = user.id
        item = QcItem(protocol_number='9990001', cadcode='synthetic-only', kind=D.SYSTEMATIC,
                      state=D.PENDING, operator_id=users[D.QC_OPERATOR],
                      field_manager_id=users[D.FIELD_MANAGER], protocol_creator_id=users[D.SURVEYOR],
                      first_sent_at=dt.datetime.now())
        item.people = [ItemPerson(kind=D.P_SURVEYOR, user_id=users[D.SURVEYOR], position=0, is_primary=True),
                       ItemPerson(kind=D.P_MANAGER, user_id=users[D.FIELD_MANAGER], position=0, is_primary=True)]
        db.add(item)
        db.commit()
        item_id = item.id
        for role in (D.SURVEYOR, D.FIELD_MANAGER):
            user = User(full_name='Synthetic Other ' + role, name_key='synthetic-other-' + role,
                        email='other-' + role + '@example.com', is_demo=True)
            user.roles.append(UserRole(role=role))
            db.add(user)
            db.flush()
            users['other-' + role] = user.id
        fake_pids = {D.SURVEYOR: '01234567891', 'other-' + D.SURVEYOR: '01234567892'}     # გამოგონილი
        for key, pid in fake_pids.items():
            db.get(User, users[key]).personal_id = pid
        for mgr, member in ((D.FIELD_MANAGER, D.SURVEYOR), ('other-' + D.FIELD_MANAGER, 'other-' + D.SURVEYOR)):
            team = Team(name='Synthetic team ' + mgr, manager_id=users[mgr], active=True)
            db.add(team)
            db.flush()
            db.add(TeamMember(team_id=team.id, user_id=users[member]))
        db.commit()
    pilot_ids = f"{users[D.FIELD_MANAGER]},{users['other-' + D.FIELD_MANAGER]}"
    os.environ['QCP_PREQC_PILOT_MANAGER_IDS'] = pilot_ids                 # server subprocess
    app_config.PREQC_PILOT_MANAGER_IDS = (users[D.FIELD_MANAGER], users['other-' + D.FIELD_MANAGER])
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    base = f'http://127.0.0.1:{port}'
    endpoint = base + '/api/v1/preqc/validations'
    env = dict(os.environ, PQCV_DATA_DIR=str(root / 'validator-data'),
               PQCV_PILOT_ENABLED='1', PQCV_PILOT_URL=endpoint, PQCV_PILOT_TOKEN=token,
               PQCV_PILOT_RESULTS=str(results), PQCV_PILOT_STATE=str(root / 'checkpoint.json'),
               PQCV_PILOT_LOCK=str(root / 'sender.lock'), PQCV_PILOT_SOURCE_ID='synthetic-http',
               PQCV_PILOT_ALLOW_INSECURE_LOCALHOST='1')
    payload = {}
    check = report.check

    def cli(*flags):
        result = subprocess.run([sys.executable, '-B', '-m', 'pilot_sync.main', *flags],
                                cwd=sender, env=env, capture_output=True, text=True,
                                encoding='utf-8', errors='replace', timeout=30)
        # Do not print subprocess output: credentials/payload must stay private.
        check('CLI ' + ' '.join(flags) + ' exit 0', result.returncode == 0)
        return result.stdout

    try:
        with SessionLocal() as db:
            token_id, token = issue_token(db, 'synthetic-http-only')
        env['PQCV_PILOT_TOKEN'] = token
        with (root / 'server.log').open('w', encoding='utf-8') as log:
            process = subprocess.Popen([sys.executable, '-B', '-m', 'uvicorn', 'app.main:app',
                                        '--host', '127.0.0.1', '--port', str(port), '--no-access-log'],
                                       cwd=repo, env=os.environ.copy(), stdout=log, stderr=log)
        with httpx.Client(trust_env=False, timeout=10) as web:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError('Local server exited; inspect synthetic server.log')
                try:
                    if web.get(base + '/login').status_code == 200:
                        break
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
            else:
                raise RuntimeError('Local server readiness timed out')
        cli('--arm')
        check('arm preview does not write checkpoint', not (root / 'checkpoint.json').exists())
        cli('--arm', '--apply')
        record = {'protocol_number': '9990001', 'ts': dt.datetime.now(dt.timezone.utc).isoformat(),
                  'ruleset_version': 6, 'score': 40, 'status': 'fail', 'tag': 'TST001',
                  'municipality': 'Synthetic', 'note': 'SYNTHETIC-NOTE-DO-NOT-FORWARD',
                  'findings': [{'code': 'DOC_001', 'severity': 'fail', 'crit': True,
                                'advisory': False, 'message': 'SYNTHETIC-PRIVATE-MESSAGE',
                                'official': {'code': 'DOC-01', 'title': 'Synthetic document'}}]}
        with results.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(record) + '\n')
        before = (root / 'checkpoint.json').read_bytes()
        cli('--once', '--dry-run')
        with SessionLocal() as db:
            check('dry-run no database writes and unchanged checkpoint',
                  not db.scalars(select(PreqcValidation)).all() and before == (root / 'checkpoint.json').read_bytes())
        first_output = cli('--once')
        state = json.loads((root / 'checkpoint.json').read_text())
        check('real sender received HTTP 201', '(201)' in first_output and state['sent_total'] == 1 and not state['outbox'] and not state['dead'])
        payload = contract.build(record, 'synthetic-http')
        with SessionLocal() as db:
            rows = db.scalars(select(PreqcValidation)).all()
            check('SQLite exact payload, case link and no private text', len(rows) == 1 and
                  rows[0].payload == payload and rows[0].item_id == item_id and
                  'SYNTHETIC-NOTE' not in json.dumps(rows[0].payload) and
                  'SYNTHETIC-PRIVATE' not in json.dumps(rows[0].payload))
        duplicate = client.send(endpoint, token, payload)
        check('idempotent HTTP 200 duplicate', duplicate.status == 200 and duplicate.duplicate)
        altered = copy.deepcopy(payload)
        altered['result']['score'] = 41
        check('different payload same ID HTTP 409', client.send(endpoint, token, altered).status == 409)
        with SessionLocal() as db:
            rows = db.scalars(select(PreqcValidation)).all()
            check('duplicate/conflict did not add rows or overwrite original',
                  len(rows) == 1 and rows[0].payload == payload)
        cli('--once')
        state_after_repeat = json.loads((root / 'checkpoint.json').read_text())
        check('repeat CLI keeps sent_total 1 and empty outbox',
              state_after_repeat['sent_total'] == 1 and not state_after_repeat['outbox'])
        later = dict(record, ts=(dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=2)).isoformat(), score=95, status='pass')
        later['findings'] = [dict(record['findings'][0], severity='pass')]
        with results.open('a', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(later) + '\n')
        cli('--once')
        later_payload = contract.build(later, 'synthetic-http')
        expected_ids = [later_payload['validation_id']]          # a newer check replaces the older one
        with SessionLocal() as db:
            rows = db.scalars(select(PreqcValidation).order_by(PreqcValidation.checked_at.desc(),
                                                             PreqcValidation.validation_id.desc())).all()
            check('only the newest result is stored', [r.validation_id for r in rows] == expected_ids)
            check('stored payload is the newest one, unchanged', [r.payload for r in rows] == [later_payload])
        check('replaced result cannot come back HTTP 409', client.send(endpoint, token, payload).status == 409)
        with SessionLocal() as db:
            snapshots = history(db, item_id, Ctx(db.get(User, users[D.ADMIN]), D.ADMIN))
            check('admin sees the newest result only',
                  [row.validation_id for row in snapshots] == expected_ids and
                  [row.payload['result']['score'] for row in snapshots] == [95])
        # HMAC: the same receiver, a payload carrying the protocol's surveyor fingerprint (Sender patch not installed
        # yet — built here exactly as the patch does). No QC case for this number: ownership comes only from the ref.
        hmac_payload = contract.build(dict(record, protocol_number='9990002', score=70, status='warn'), 'synthetic-http')
        hmac_payload['protocol']['surveyor_refs'] = [preqc_identity.surveyor_ref(fake_pids[D.SURVEYOR])]
        hmac_payload['validation_id'] = 'pqv1-' + hashlib.sha1(b'synthetic-hmac-9990002').hexdigest()
        sent = client.send(endpoint, token, hmac_payload)
        check('HMAC payload accepted HTTP 201', sent.status == 201 and not sent.duplicate)
        check('HMAC payload resend is a duplicate', client.send(endpoint, token, hmac_payload).duplicate)
        sees_hmac = {D.ADMIN, D.SURVEYOR, D.FIELD_MANAGER}
        for key, role in [(role, role) for role in roles] + [('other-' + role, role) for role in (D.SURVEYOR, D.FIELD_MANAGER)]:
            with httpx.Client(trust_env=False, timeout=10) as web:
                login = web.post(base + '/login/demo', data={'user_id': users[key], 'role': role}, headers={'Origin': base})
                check(key + ' synthetic login 303', login.status_code == 303)
                listing = web.get(base + '/preqc')
                received = web.get(base + '/preqc/received/' + later_payload['validation_id'])
                own = web.get(base + '/preqc/received/' + hmac_payload['validation_id'])
                if role == D.ADMIN:
                    check('admin sees sender result (no refs)', received.status_code == 200 and '9990001' in received.text)
                else:
                    check(key + ' sender result without refs stays Admin-only (no leak)',
                          received.status_code != 200 and '9990001' not in received.text and
                          later_payload['validation_id'] not in received.text)
                if key in sees_hmac:
                    check(key + ' sees the HMAC-linked result', own.status_code == 200 and '9990002' in own.text)
                else:
                    check(key + ' never sees the HMAC-linked result',
                          own.status_code != 200 and '9990002' not in own.text and
                          '9990002' not in (listing.text if listing.status_code == 200 else ''))
                check(key + ' no-store on list and details',
                      all(r.headers.get('cache-control') == 'no-store' for r in (received, own)) and
                      (listing.status_code != 200 or listing.headers.get('cache-control') == 'no-store'))
        retry_checks(root, env, record, report)
    finally:
        def revoke():
            if token_id is None:
                return True
            with SessionLocal() as db:
                db.get(PreqcApiToken, token_id).revoked = True
                db.commit()
                return db.get(PreqcApiToken, token_id).revoked

        def stop():
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)
            return process is None or process.poll() is not None

        report.cleanup('temporary token revoked in SQLite', revoke)
        if token_id is not None and process is not None and process.poll() is None:
            report.cleanup('revoked temporary token HTTP 401',
                           lambda: client.send(endpoint, token, payload).status == 401)
        report.cleanup('local server stopped', stop)
        def port_closed():
            with socket.socket() as probe:
                probe.settimeout(1)
                return probe.connect_ex(('127.0.0.1', port)) != 0

        report.cleanup('Pilot loopback port closed', port_closed)
        report.cleanup('sender CLI lock released', lambda: not (root / 'sender.lock').exists())
        report.cleanup('sender originals unchanged', lambda: all(
            hashlib.sha256((args.sender_root / 'pilot_sync' / name).read_bytes()).hexdigest() == digest
            for name, digest in originals.items()))
        report.cleanup('database connections closed', lambda: engine.dispose() is None)


def main():
    report = Report()
    try:
        exercise(report)
    except AssertionError:
        # Include assertions raised by a dependency, not just report.check.
        if not report.rows or report.rows[-1]['pass']:
            try:
                report.check('execution error: AssertionError', False)
            except AssertionError:
                pass
    except (Exception, KeyboardInterrupt) as exc:
        # Never print exception values: they may contain a URL or credentials.
        try:
            report.check('execution error: ' + type(exc).__name__, False)
        except AssertionError:
            pass
    return report.finish()


if __name__ == '__main__':
    sys.exit(main())
