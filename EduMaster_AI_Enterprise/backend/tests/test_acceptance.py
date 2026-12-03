import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))

import pytest
from fastapi.testclient import TestClient
from app import db
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, 'DB_PATH', tmp_path / 'acceptance.sqlite3')
    with TestClient(app) as test_client:
        yield test_client


def token(client, email='admin@edumaster.demo', password='Demo2026!'):
    response = client.post('/api/v1/auth/login', json={'email': email, 'password': password})
    assert response.status_code == 200, response.text
    return response.json()['access_token'], response.json()['user']


def auth(value):
    return {'Authorization': f'Bearer {value}'}


def test_all_eight_demo_roles_and_seed_volume(client):
    emails = [
        'superadmin@edumaster.demo', 'admin@edumaster.demo', 'coordinacion@edumaster.demo',
        'docente@edumaster.demo', 'estudiante@edumaster.demo', 'analista@edumaster.demo',
        'ml@edumaster.demo', 'auditor@edumaster.demo',
    ]
    for email in emails:
        assert token(client, email)[1]['role']
    health = client.get('/health').json()
    assert health['counts']['users'] >= 10
    assert health['counts']['students'] >= 10
    assert health['counts']['events'] >= 100
    conn = db.connect()
    try:
        required = ['courses','cohorts','instructors','course_modules','lessons','enrollments','learning_paths',
                    'assessments','assessment_attempts','skills','skill_evidence','recommendations','certificates',
                    'community_posts','community_comments','community_reports','notifications','notification_preferences','consent_records','datasets','model_runs','model_versions','predictions','attendance','lesson_completions','recommendation_feedback','audit_logs']
        counts = {name: conn.execute(f'SELECT COUNT(*) FROM {name}').fetchone()[0] for name in required}
        assert all(counts[name] >= 10 for name in required), counts
    finally:
        conn.close()


def test_auth_rbac_and_student_privacy(client):
    assert client.get('/api/v1/dashboard/summary').status_code == 401
    admin, _ = token(client)
    student, student_user = token(client, 'estudiante@edumaster.demo')
    assert student_user['role'] == 'student'
    assert client.get('/api/v1/admin/users', headers=auth(student)).status_code == 403
    own = client.get('/api/v1/students', headers=auth(student))
    assert own.status_code == 200
    assert len(own.json()['items']) == 1
    assert client.get('/api/v1/admin/users', headers=auth(admin)).status_code == 200


def test_course_publish_guard_and_idempotent_lesson_completion(client):
    admin, _ = token(client)
    student, _ = token(client, 'estudiante@edumaster.demo')
    created = client.post('/api/v1/courses', headers=auth(admin), json={
        'code':'EMPTY-TEST','title':'Curso sin lecciones','description':'Curso para validar publicación',
        'category':'Pruebas','level':'Básico','duration_hours':10,'status':'draft'
    })
    assert created.status_code == 201, created.text
    course_id = created.json()['item']['id']
    publish = client.patch(f'/api/v1/courses/{course_id}', headers=auth(admin), json={'status':'published'})
    assert publish.status_code == 409

    conn = db.connect()
    try:
        student_id = conn.execute('SELECT id FROM students WHERE user_id=(SELECT id FROM users WHERE email=?)',
                                  ('estudiante@edumaster.demo',)).fetchone()['id']
        enrollment = conn.execute('''SELECT c.id course_id,l.id lesson_id FROM enrollments e
            JOIN course_offerings o ON o.id=e.offering_id JOIN courses c ON c.id=o.course_id
            JOIN course_modules m ON m.course_id=c.id JOIN lessons l ON l.module_id=m.id
            WHERE e.student_id=? AND e.status IN ('active','completed') AND c.status='published' AND m.status='published'
            LIMIT 1''', (student_id,)).fetchone()
    finally:
        conn.close()
    assert enrollment
    done1 = client.post(f"/api/v1/lessons/{enrollment['lesson_id']}/complete", headers=auth(student))
    done2 = client.post(f"/api/v1/lessons/{enrollment['lesson_id']}/complete", headers=auth(student))
    assert done1.status_code == 200, done1.text
    assert done1.json()['duplicate'] is False
    assert done2.status_code == 200 and done2.json()['duplicate'] is True


def test_new_user_must_change_temporary_password(client):
    admin, _ = token(client)
    created = client.post('/api/v1/admin/users', headers=auth(admin), json={
        'full_name':'Cuenta temporal','email':'temporal@example.demo','role':'student','password':'Temporal-2026!'
    })
    assert created.status_code == 201, created.text
    user_token, user = token(client, 'temporal@example.demo', 'Temporal-2026!')
    assert user['must_change_password'] is True
    assert client.get('/api/v1/dashboard/summary', headers=auth(user_token)).status_code == 403
    changed = client.post('/api/v1/auth/change-password', headers=auth(user_token), json={
        'current_password':'Temporal-2026!','new_password':'MiClaveSegura-2026!'
    })
    assert changed.status_code == 200, changed.text
    _, updated = token(client, 'temporal@example.demo', 'MiClaveSegura-2026!')
    assert updated['must_change_password'] is False


def test_certificate_public_verify_and_audit_chain(client):
    admin, _ = token(client)
    conn = db.connect()
    try:
        certificate = conn.execute("SELECT verification_code FROM certificates WHERE status='issued' LIMIT 1").fetchone()
    finally:
        conn.close()
    assert certificate
    verified = client.get('/api/v1/certificates/verify/' + certificate['verification_code'])
    assert verified.status_code == 200, verified.text
    chain = client.get('/api/v1/audit-logs/verify-chain', headers=auth(admin))
    assert chain.status_code == 200 and chain.json().get('valid') is True


def test_placeholder_model_cannot_be_approved(client):
    admin, _ = token(client)
    conn = db.connect()
    try:
        placeholder = conn.execute("SELECT id FROM model_versions WHERE artifact_path IS NULL OR artifact_path='' LIMIT 1").fetchone()
    finally:
        conn.close()
    assert placeholder
    result = client.post(f"/api/v1/ml/models/{placeholder['id']}/approve", headers=auth(admin))
    assert result.status_code == 409


def test_course_cohort_create_and_student_cannot_create(client):
    admin, _ = token(client)
    student, _ = token(client, 'estudiante@edumaster.demo')
    payload = {'code':'COH-ACCEPT','name':'Cohorte aceptación','period':'2027-I','status':'active'}
    assert client.post('/api/v1/cohorts',headers=auth(admin),json=payload).status_code == 201
    assert client.post('/api/v1/cohorts',headers=auth(student),json={**payload,'code':'COH-NO'}).status_code == 403


def test_websocket_receives_scoped_learning_events(client):
    student_token, student_user = token(client, 'estudiante@edumaster.demo')
    conn = db.connect()
    try:
        student_id = conn.execute('SELECT id FROM students WHERE user_id=?', (student_user['id'],)).fetchone()['id']
        course = conn.execute('''SELECT c.id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id
            JOIN courses c ON c.id=o.course_id WHERE e.student_id=? AND c.status='published' LIMIT 1''', (student_id,)).fetchone()
    finally:
        conn.close()
    assert course
    with client.websocket_connect('/ws?token=' + student_token) as websocket:
        assert websocket.receive_json()['event_type'] == 'connected'
        event = client.post('/api/v1/events', headers=auth(student_token), json={
            'event_type':'lesson_viewed','course_id':course['id'],'duration_seconds':90,'payload':{'demo_test':True}
        })
        assert event.status_code == 201, event.text
        pushed = websocket.receive_json()
        assert pushed['event_type'] == 'lesson_viewed'
        assert pushed['student_id'] == student_id
        # A student's client cannot manufacture telemetry for a course where they are not enrolled.
        conn = db.connect()
        try:
            outside = conn.execute('SELECT id FROM courses WHERE id NOT IN (SELECT o.course_id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=?) LIMIT 1', (student_id,)).fetchone()
        finally:
            conn.close()
        if outside:
            denied = client.post('/api/v1/events', headers=auth(student_token), json={'event_type':'lesson_viewed','course_id':outside['id']})
            assert denied.status_code == 403


def test_analytics_exports_csv_xlsx_pdf(client):
    admin, _ = token(client)
    headers = auth(admin)
    csv_result = client.get('/api/v1/analytics/export.csv', headers=headers)
    xlsx_result = client.get('/api/v1/analytics/export.xlsx', headers=headers)
    pdf_result = client.get('/api/v1/analytics/export.pdf', headers=headers)
    assert csv_result.status_code == 200 and 'external_code' in csv_result.text
    assert xlsx_result.status_code == 200
    assert 'spreadsheetml' in xlsx_result.headers.get('content-type','')
    assert xlsx_result.content[:2] == b'PK'
    assert pdf_result.status_code == 200 and pdf_result.content.startswith(b'%PDF')


def test_local_backup_and_validated_restore(client):
    admin, _ = token(client)
    headers = auth(admin)
    backup = client.get('/api/v1/system/backup', headers=headers)
    assert backup.status_code == 200 and backup.content.startswith(b'SQLite format 3')
    created = client.post('/api/v1/admin/users', headers=headers, json={
        'full_name':'Usuario posterior a copia','email':'postbackup@demo.local','role':'student','password':'TempPassword-26!'
    })
    assert created.status_code == 201
    restored = client.post('/api/v1/system/restore', headers=headers,
        files={'backup_file':('edumaster-backup.sqlite3',backup.content,'application/vnd.sqlite3')})
    assert restored.status_code == 200, restored.text
    conn=db.connect()
    try:
        found=conn.execute('SELECT id FROM users WHERE email=?',('postbackup@demo.local',)).fetchone()
        assert found is None
    finally:
        conn.close()


def test_path_prerequisites_are_checked_before_publication(client):
    admin, _ = token(client)
    headers = auth(admin)
    path = client.post('/api/v1/paths', headers=headers, json={'title':'Ruta con prerrequisitos','objective':'Orden de aprendizaje'})
    assert path.status_code == 201
    pid = path.json()['item']['id']
    first = client.post(f'/api/v1/paths/{pid}/steps',headers=headers,json={'title':'Fundamentos','estimated_hours':4})
    assert first.status_code == 201
    second = client.post(f'/api/v1/paths/{pid}/steps',headers=headers,json={'title':'Aplicación','prerequisite':'Fundamentos','estimated_hours':5})
    assert second.status_code == 201
    assert client.patch(f'/api/v1/paths/{pid}/publish',headers=headers).status_code == 200

    invalid = client.post('/api/v1/paths',headers=headers,json={'title':'Ruta inválida','objective':'Prueba prerequisito'})
    iid = invalid.json()['item']['id']
    client.post(f'/api/v1/paths/{iid}/steps',headers=headers,json={'title':'Etapa inicial','prerequisite':'Etapa inexistente'})
    rejected = client.patch(f'/api/v1/paths/{iid}/publish',headers=headers)
    assert rejected.status_code == 409
