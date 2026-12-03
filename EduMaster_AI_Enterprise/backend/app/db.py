from __future__ import annotations
import hashlib, hmac, json, os, random, sqlite3, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = BASE_DIR / 'data'
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = Path(os.getenv('EDUMASTER_DB_PATH', DATA_DIR / 'edumaster.db'))

SCHEMA = r'''
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS organizations(id TEXT PRIMARY KEY, name TEXT NOT NULL, code TEXT NOT NULL UNIQUE, status TEXT NOT NULL, timezone TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS roles(id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, name TEXT NOT NULL, description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS permissions(id TEXT PRIMARY KEY, code TEXT UNIQUE NOT NULL, description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS role_permissions(role_id TEXT NOT NULL REFERENCES roles(id), permission_id TEXT NOT NULL REFERENCES permissions(id), PRIMARY KEY(role_id,permission_id));
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), email TEXT NOT NULL, full_name TEXT NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, last_login_at TEXT, UNIQUE(organization_id,email));
CREATE TABLE IF NOT EXISTS students(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), user_id TEXT REFERENCES users(id), external_code TEXT NOT NULL, name TEXT NOT NULL, email TEXT NOT NULL, program TEXT NOT NULL, city TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(organization_id,external_code));
CREATE TABLE IF NOT EXISTS instructors(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), user_id TEXT REFERENCES users(id), staff_code TEXT NOT NULL, name TEXT NOT NULL, specialty TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cohorts(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), code TEXT NOT NULL, name TEXT NOT NULL, period TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS courses(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), code TEXT NOT NULL, title TEXT NOT NULL, description TEXT NOT NULL, category TEXT NOT NULL, level TEXT NOT NULL, status TEXT NOT NULL, duration_hours INTEGER NOT NULL, instructor_id TEXT REFERENCES instructors(id), version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, UNIQUE(organization_id,code));
CREATE TABLE IF NOT EXISTS course_modules(id TEXT PRIMARY KEY, course_id TEXT NOT NULL REFERENCES courses(id), title TEXT NOT NULL, position INTEGER NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lessons(id TEXT PRIMARY KEY, module_id TEXT NOT NULL REFERENCES course_modules(id), title TEXT NOT NULL, kind TEXT NOT NULL, duration_minutes INTEGER NOT NULL, position INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS course_resources(id TEXT PRIMARY KEY, lesson_id TEXT NOT NULL REFERENCES lessons(id), title TEXT NOT NULL, resource_type TEXT NOT NULL, url TEXT NOT NULL, visibility TEXT NOT NULL DEFAULT 'enrolled');
CREATE TABLE IF NOT EXISTS lesson_completions(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), student_id TEXT NOT NULL REFERENCES students(id), course_id TEXT NOT NULL REFERENCES courses(id), lesson_id TEXT NOT NULL REFERENCES lessons(id), completed_at TEXT NOT NULL, UNIQUE(student_id,lesson_id));
CREATE TABLE IF NOT EXISTS course_offerings(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), course_id TEXT NOT NULL REFERENCES courses(id), instructor_id TEXT REFERENCES instructors(id), cohort_id TEXT REFERENCES cohorts(id), period TEXT NOT NULL, starts_at TEXT NOT NULL, ends_at TEXT NOT NULL, status TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS enrollments(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), offering_id TEXT NOT NULL REFERENCES course_offerings(id), student_id TEXT NOT NULL REFERENCES students(id), status TEXT NOT NULL, progress REAL NOT NULL DEFAULT 0, enrolled_at TEXT NOT NULL, completed_at TEXT, UNIQUE(offering_id,student_id));
CREATE TABLE IF NOT EXISTS learning_paths(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), title TEXT NOT NULL, objective TEXT NOT NULL, version INTEGER NOT NULL, duration_weeks INTEGER NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS path_steps(id TEXT PRIMARY KEY, path_id TEXT NOT NULL REFERENCES learning_paths(id), course_id TEXT REFERENCES courses(id), title TEXT NOT NULL, position INTEGER NOT NULL, prerequisite TEXT, estimated_hours REAL NOT NULL, UNIQUE(path_id,position));
CREATE TABLE IF NOT EXISTS path_assignments(id TEXT PRIMARY KEY, path_id TEXT NOT NULL REFERENCES learning_paths(id), student_id TEXT NOT NULL REFERENCES students(id), progress REAL NOT NULL DEFAULT 0, assigned_at TEXT NOT NULL, target_date TEXT, status TEXT NOT NULL, UNIQUE(path_id,student_id));
CREATE TABLE IF NOT EXISTS attendance(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), student_id TEXT NOT NULL REFERENCES students(id), course_id TEXT NOT NULL REFERENCES courses(id), session_date TEXT NOT NULL, status TEXT NOT NULL, minutes_present INTEGER NOT NULL DEFAULT 0, recorded_by TEXT);
CREATE TABLE IF NOT EXISTS assessments(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), course_id TEXT NOT NULL REFERENCES courses(id), title TEXT NOT NULL, assessment_type TEXT NOT NULL, max_score REAL NOT NULL, weight REAL NOT NULL, due_at TEXT NOT NULL, status TEXT NOT NULL, rubric TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assessment_questions(id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL REFERENCES assessments(id), prompt TEXT NOT NULL, question_type TEXT NOT NULL, options_json TEXT, answer_key TEXT, points REAL NOT NULL, position INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS assessment_attempts(id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL REFERENCES assessments(id), student_id TEXT NOT NULL REFERENCES students(id), attempt_number INTEGER NOT NULL, score REAL NOT NULL, submitted_at TEXT NOT NULL, feedback TEXT NOT NULL, official INTEGER NOT NULL DEFAULT 1, answers_json TEXT NOT NULL DEFAULT '{}');
CREATE TABLE IF NOT EXISTS assessment_files(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), assessment_id TEXT NOT NULL REFERENCES assessments(id), attempt_id TEXT NOT NULL REFERENCES assessment_attempts(id), student_id TEXT NOT NULL REFERENCES students(id), original_name TEXT NOT NULL, stored_name TEXT NOT NULL, mime_type TEXT NOT NULL, size_bytes INTEGER NOT NULL, checksum TEXT NOT NULL, uploaded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS skills(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), code TEXT NOT NULL, name TEXT NOT NULL, parent_skill_id TEXT REFERENCES skills(id), description TEXT NOT NULL, UNIQUE(organization_id,code));
CREATE TABLE IF NOT EXISTS course_skills(course_id TEXT NOT NULL REFERENCES courses(id), skill_id TEXT NOT NULL REFERENCES skills(id), weight REAL NOT NULL, PRIMARY KEY(course_id,skill_id));
CREATE TABLE IF NOT EXISTS skill_evidence(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), student_id TEXT NOT NULL REFERENCES students(id), skill_id TEXT NOT NULL REFERENCES skills(id), source_type TEXT NOT NULL, source_id TEXT, score REAL NOT NULL, verified_by TEXT, observed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS learning_events(event_id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), actor_id TEXT, student_id TEXT REFERENCES students(id), course_id TEXT REFERENCES courses(id), activity_id TEXT, event_type TEXT NOT NULL, occurred_at TEXT NOT NULL, duration_seconds INTEGER NOT NULL DEFAULT 0, payload_json TEXT NOT NULL, schema_version INTEGER NOT NULL DEFAULT 1, correlation_id TEXT, source TEXT NOT NULL DEFAULT 'web');
CREATE TABLE IF NOT EXISTS recommendations(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), student_id TEXT NOT NULL REFERENCES students(id), model_version TEXT, recommendation_type TEXT NOT NULL, title TEXT NOT NULL, resource TEXT NOT NULL, rationale TEXT NOT NULL, impact TEXT NOT NULL, priority TEXT NOT NULL, score REAL NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, expires_at TEXT);
CREATE TABLE IF NOT EXISTS recommendation_feedback(id TEXT PRIMARY KEY, recommendation_id TEXT NOT NULL REFERENCES recommendations(id), actor_id TEXT NOT NULL, action TEXT NOT NULL, useful INTEGER, comment TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS certificates(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), student_id TEXT NOT NULL REFERENCES students(id), course_id TEXT NOT NULL REFERENCES courses(id), folio TEXT NOT NULL UNIQUE, verification_code TEXT NOT NULL UNIQUE, issued_at TEXT NOT NULL, status TEXT NOT NULL, template_version TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS community_posts(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), author_id TEXT NOT NULL REFERENCES users(id), course_id TEXT REFERENCES courses(id), title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS community_comments(id TEXT PRIMARY KEY, post_id TEXT NOT NULL REFERENCES community_posts(id), author_id TEXT NOT NULL REFERENCES users(id), body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'published', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS community_reports(id TEXT PRIMARY KEY, post_id TEXT NOT NULL REFERENCES community_posts(id), reporter_id TEXT NOT NULL REFERENCES users(id), reason TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), user_id TEXT NOT NULL REFERENCES users(id), type TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL, read_at TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notification_preferences(user_id TEXT PRIMARY KEY REFERENCES users(id), preferences_json TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS consent_records(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), user_id TEXT NOT NULL REFERENCES users(id), purpose TEXT NOT NULL, status TEXT NOT NULL, recorded_at TEXT NOT NULL, policy_version TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS datasets(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), name TEXT NOT NULL, version TEXT NOT NULL, schema_version TEXT NOT NULL, record_count INTEGER NOT NULL, source TEXT NOT NULL, checksum TEXT NOT NULL, quality_score REAL NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(organization_id,name,version));
CREATE TABLE IF NOT EXISTS model_runs(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), dataset_id TEXT REFERENCES datasets(id), model_name TEXT NOT NULL, status TEXT NOT NULL, epoch INTEGER NOT NULL DEFAULT 0, total_epochs INTEGER NOT NULL DEFAULT 0, loss REAL, metrics_json TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS model_versions(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), model_name TEXT NOT NULL, version TEXT NOT NULL, artifact_path TEXT, dataset_id TEXT REFERENCES datasets(id), metrics_json TEXT NOT NULL, stage TEXT NOT NULL, approval_status TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(organization_id,model_name,version));
CREATE TABLE IF NOT EXISTS predictions(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), student_id TEXT NOT NULL REFERENCES students(id), model_version_id TEXT REFERENCES model_versions(id), task TEXT NOT NULL, score REAL NOT NULL, explanation TEXT NOT NULL, feature_schema_version TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit_logs(id TEXT PRIMARY KEY, organization_id TEXT NOT NULL REFERENCES organizations(id), actor_id TEXT, action TEXT NOT NULL, resource TEXT NOT NULL, resource_id TEXT, result TEXT NOT NULL, ip_address TEXT, occurred_at TEXT NOT NULL, previous_hash TEXT, entry_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS org_settings(organization_id TEXT PRIMARY KEY REFERENCES organizations(id), settings_json TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS revoked_tokens(jti TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_events_org_time ON learning_events(organization_id,occurred_at);
CREATE INDEX IF NOT EXISTS idx_events_student_course ON learning_events(student_id,course_id);
CREATE INDEX IF NOT EXISTS idx_enrollments_student ON enrollments(student_id,status);
CREATE INDEX IF NOT EXISTS idx_attempts_student ON assessment_attempts(student_id,submitted_at);
CREATE INDEX IF NOT EXISTS idx_recommendations_student ON recommendations(student_id,status);
CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id,read_at,created_at);
CREATE INDEX IF NOT EXISTS idx_audit_org_time ON audit_logs(organization_id,occurred_at);
'''

NAMES = ['Valentina Rojas','Mateo Castillo','Camila Torres','Santiago Flores','Luciana Vargas','Diego Mendoza','Mariana Silva','Sebastián Paredes','Daniela Cruz','Gabriel Herrera','Renata León','Nicolás Vega','Isabella Campos','Thiago Navarro','Sofía Medina','Adrián Salazar','Paula Reyes','Bruno Cárdenas','Ariana Soto','Emilio Fuentes','Mía Cabrera','Joaquín Herrera','Alessia Ramos','Benjamín Torres','Julieta Flores','Lucas Medina','Antonella Vega','Martín Rojas','Zoe Castillo','Ian Paredes','Abril Silva','Dylan Cruz','Emma Navarro','Gael Mendoza','Aitana León','Liam Campos','Catalina Soto','Samuel Fuentes','Victoria Reyes','Máximo Cárdenas','Ariadna Luna','Franco Arias','Bianca Espinoza','Facundo Ríos','Renata Ponce','Thiago Salas','Alma Cárdenas','Dante Valdez','Olivia Peña','Enzo Cabrera','Carolina Soto','Andrés Flores','María José León','Pablo Navarro','Lucía Rivas','Alejandro Mora','Eva Castillo','Sebastián Rojas','Isabel Vega','Tomás Campos']
PROGRAMS = ['Ciencia de Datos','Desarrollo Web','Gestión Empresarial','Inteligencia Artificial','Ciberseguridad']
CITIES = ['Lima','Arequipa','Cusco','Trujillo','Piura','Chiclayo','Huancayo','Iquitos','Tacna','Puno']
COURSES = [
 ('Python inicial','Programación','Básico'),('Estadística aplicada','Datos','Intermedio'),('Visualización de datos','Datos','Intermedio'),('Bases de datos SQL','Datos','Básico'),('Machine Learning','IA','Avanzado'),('Deep Learning con PyTorch','IA','Avanzado'),('Desarrollo Frontend','Desarrollo','Intermedio'),('APIs con FastAPI','Desarrollo','Intermedio'),('Diseño UX/UI','Diseño','Básico'),('Ciberseguridad esencial','Seguridad','Básico'),('Arquitectura de software','Desarrollo','Avanzado'),('Cloud Computing','Tecnología','Intermedio'),('DevOps y CI/CD','Tecnología','Avanzado'),('Ética profesional y digital','Transversal','Básico'),('Gestión de proyectos ágiles','Gestión','Intermedio'),('Comunicación efectiva','Transversal','Básico'),('Analítica empresarial','Datos','Avanzado'),('Fundamentos de redes','Seguridad','Básico'),('Ingeniería de datos','Datos','Avanzado'),('Modelado de procesos','Gestión','Intermedio')]
SKILLS = ['Programación','Pensamiento analítico','Estadística','SQL y modelado de datos','Aprendizaje automático','Redes neuronales','Visualización','Comunicación','Resolución de problemas','Ciberseguridad','Diseño centrado en usuario','Arquitectura de software','Trabajo colaborativo','Ética digital','Gestión ágil','Cloud','DevOps','Ingeniería de datos','Pensamiento crítico','Alfabetización digital']
ROLES = [
 ('superadmin','Superadministrador','Gobierno global'),('admin','Administrador institucional','Administración de institución'),('coordinator','Director / coordinador','Seguimiento académico'),('instructor','Docente / instructor','Gestión de enseñanza'),('student','Estudiante','Aprendizaje personal'),('analyst','Analista de datos','Analítica y datasets'),('ml_engineer','Científico de datos / ML Engineer','Ciclo de vida ML'),('auditor','Auditor','Control y cumplimiento')]
ROLE_ACCESS = {
 'superadmin':['*'],
 'admin':['dashboard:read','students:*','courses:*','paths:*','assessments:*','attempts:*','certificates:*','community:*','skills:read','analytics:read','recommendations:*','events:read','notifications:*','users:*','settings:*','audit:read','datasets:*','models:*','predictions:*','tutor:use'],
 'coordinator':['dashboard:read','students:read','courses:read','paths:*','assessments:read','attempts:read','certificates:read','community:*','skills:read','analytics:read','recommendations:read','events:read','notifications:*','audit:read','tutor:use'],
 'instructor':['dashboard:read','students:read','courses:read','paths:read','assessments:*','attempts:*','certificates:read','community:*','skills:read','analytics:read','recommendations:read','events:*','notifications:*','tutor:use'],
 'student':['dashboard:read','courses:read','paths:read','assessments:read','attempts:own','certificates:own','community:*','skills:own','analytics:own','recommendations:own','events:own','notifications:own','tutor:use'],
 'analyst':['dashboard:read','students:read','courses:read','skills:read','analytics:read','events:read','datasets:*','audit:read'],
 'ml_engineer':['dashboard:read','students:read','skills:read','analytics:read','datasets:*','models:*','predictions:*','recommendations:read','audit:read'],
 'auditor':['dashboard:read','courses:read','analytics:read','events:read','audit:read','datasets:read','models:read']
}

def now_iso(): return datetime.now(timezone.utc).isoformat()
def uid(): return str(uuid.uuid4())
def connect():
    conn=sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory=sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    conn.execute('PRAGMA journal_mode=WAL')
    return conn

def hash_password(password: str, salt: bytes | None = None) -> str:
    salt=salt or os.urandom(16)
    key=hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f'scrypt${salt.hex()}${key.hex()}'

def verify_password(password: str, encoded: str) -> bool:
    try:
        _,salt_hex,key_hex=encoded.split('$',2)
        actual=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt_hex),n=2**14,r=8,p=1)
        return hmac.compare_digest(actual.hex(),key_hex)
    except Exception: return False

def audit(conn, org_id, actor_id, action, resource, resource_id=None, result='success', ip=None):
    prev=conn.execute('SELECT entry_hash FROM audit_logs WHERE organization_id=? ORDER BY occurred_at DESC LIMIT 1',(org_id,)).fetchone()
    previous=prev['entry_hash'] if prev else 'GENESIS'
    at=now_iso(); ident=uid()
    payload={'id':ident,'organization_id':org_id,'actor_id':actor_id,'action':action,'resource':resource,'resource_id':resource_id,'result':result,'ip_address':ip,'occurred_at':at,'previous_hash':previous}
    entry=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    conn.execute('INSERT INTO audit_logs VALUES(?,?,?,?,?,?,?,?,?,?,?)',(ident,org_id,actor_id,action,resource,resource_id,result,ip,at,previous,entry))

def seed():
    conn=connect()
    try:
        if conn.execute('SELECT COUNT(*) FROM organizations').fetchone()[0]: return
        org=uid(); now=now_iso(); rnd=random.Random(20261129)
        conn.execute('INSERT INTO organizations VALUES(?,?,?,?,?,?)',(org,'EduMaster Demo Institute','EDU-DEMO','active','America/Lima',now))
        for code,name,desc in ROLES: conn.execute('INSERT INTO roles VALUES(?,?,?,?)',(code,code,name,desc))
        perms=set(p for vals in ROLE_ACCESS.values() for p in vals)
        for p in sorted(perms): conn.execute('INSERT INTO permissions VALUES(?,?,?)',(p,p,'Permiso '+p))
        for role, vals in ROLE_ACCESS.items():
            for perm in vals: conn.execute('INSERT INTO role_permissions VALUES(?,?)',(role,perm))
        demo_users=[]
        emails=['admin@edumaster.demo','coordinacion@edumaster.demo','docente@edumaster.demo','estudiante@edumaster.demo','analista@edumaster.demo','ml@edumaster.demo','auditor@edumaster.demo','superadmin@edumaster.demo']
        fullnames=['Andrea Salazar','Carlos Paredes','Lucía Torres','Valentina Rojas','Diego Herrera','Martín Vega','Paula Cruz','Sistema Global']
        role_codes=['admin','coordinator','instructor','student','analyst','ml_engineer','auditor','superadmin']
        for e,n,r in zip(emails,fullnames,role_codes):
            u=uid(); demo_users.append((u,e,n,r))
            conn.execute('INSERT INTO users(id,organization_id,email,full_name,password_hash,role,status,created_at) VALUES(?,?,?,?,?,?,?,?)',(u,org,e,n,hash_password('Demo2026!'),r,'active',now))
        # Cohorts
        cohorts=[]
        for i in range(12):
            c=uid(); cohorts.append(c); conn.execute('INSERT INTO cohorts VALUES(?,?,?,?,?,?)',(c,org,f'COH-{26+i:03}',f'Cohorte {i+1:02}',f'2026-{"I" if i<5 else "II"}','active' if i%4 else 'closed'))
        # Instructors
        instructors=[]
        for i in range(12):
            ident=uid(); instructors.append(ident); conn.execute('INSERT INTO instructors VALUES(?,?,?,?,?,?)',(ident,org,None,f'DOC-{i+1:03}', ['Ana Salazar','Luis Paredes','María Torres','Carlos Vega','Rosa Medina','Javier León','Carmen Ríos','Pedro Silva','Elena Flores','Miguel Soto','Paola Rivas','Andrés Fuentes'][i],['Datos','Desarrollo','IA','Seguridad','Gestión'][i%5]))
        conn.execute('UPDATE instructors SET user_id=? WHERE id=?',(demo_users[2][0],instructors[0]))
        # Courses, course modules and lessons
        courses=[]
        for i,(title,cat,level) in enumerate(COURSES):
            ident=uid(); courses.append(ident); instructor=instructors[i%len(instructors)]
            conn.execute('INSERT INTO courses VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(ident,org,f'CUR-{210+i}',title,f'Curso DEMO de {title.lower()} con contenidos, prácticas y evaluación.',cat,level,'published' if i%6 else 'draft',24+i%7*4,instructor,1,now))
            for m in range(3):
                mid=uid(); conn.execute('INSERT INTO course_modules VALUES(?,?,?,?,?)',(mid,ident,f'Módulo {m+1}: {title}',m+1,'published'))
                for l in range(3):
                    lesson_id=uid(); conn.execute('INSERT INTO lessons VALUES(?,?,?,?,?,?)',(lesson_id,mid,f'Lección {l+1}', ['video','reading','practice'][l],10+5*l,l+1))
                    conn.execute('INSERT INTO course_resources VALUES(?,?,?,?,?,?)',(uid(),lesson_id,f'Recurso complementario {l+1}','link',f'https://demo.edumaster.local/resources/{i+1}-{m+1}-{l+1}','enrolled'))
        # Students and enrollments
        students=[]
        for i,name in enumerate(NAMES):
            sid=uid(); students.append(sid); email=name.lower().replace(' ','_').replace('á','a').replace('é','e').replace('í','i').replace('ó','o').replace('ú','u')+f'{i}@demo.edu.pe'
            conn.execute('INSERT INTO students VALUES(?,?,?,?,?,?,?,?,?,?)',(sid,org,None,f'EST-{1001+i}',name,email,PROGRAMS[i%5],CITIES[i%10],['active','active','active','at_risk','inactive'][i%5],now))
            for j in range(2+(i%3)):
                cid=courses[(i+j*3)%len(courses)]; of=uid()
                conn.execute('INSERT INTO course_offerings VALUES(?,?,?,?,?,?,?,?,?)',(of,org,cid,instructors[(i+j)%len(instructors)],cohorts[i%len(cohorts)],'2026-II','2026-08-01','2026-12-31','active'))
                progress=float((i*13+j*17)%101); status='completed' if progress>=100 else 'active'
                conn.execute('INSERT INTO enrollments VALUES(?,?,?,?,?,?,?,?)',(uid(),org,of,sid,status,progress,now,None))
        # Link the primary student demo account and provide additional student accounts.
        conn.execute('UPDATE students SET user_id=? WHERE id=?',(demo_users[3][0],students[0]))
        for i in range(1,12):
            student_row=conn.execute('SELECT * FROM students WHERE id=?',(students[i],)).fetchone()
            student_user=uid()
            conn.execute('INSERT INTO users(id,organization_id,email,full_name,password_hash,role,status,created_at,must_change_password) VALUES(?,?,?,?,?,?,?,?,1)',(student_user,org,student_row['email'],student_row['name'],hash_password('Demo2026!'),'student','active',now))
            conn.execute('UPDATE students SET user_id=? WHERE id=?',(student_user,students[i]))
        # Learning paths and steps + assignments
        paths=[]
        titles=['Ruta de Data Analyst','Full Stack Developer','Fundamentos de IA','Liderazgo digital','Ciberseguridad esencial','Python profesional','Ingeniería de datos','UX de producto','Cloud Practitioner','Analítica empresarial','DevOps Engineer','Gestión ágil']
        for i,title in enumerate(titles):
            pid=uid(); paths.append(pid); conn.execute('INSERT INTO learning_paths VALUES(?,?,?,?,?,?,?,?)',(pid,org,title,f'Ruta para desarrollar competencias de {title.lower()}.',1,6+i%5,'published' if i%5 else 'draft',now))
            for st in range(5+i%3): conn.execute('INSERT INTO path_steps VALUES(?,?,?,?,?,?,?)',(uid(),pid,courses[(i+st)%len(courses)],f'Etapa {st+1}',st+1,f'Etapa {st}' if st else None,4.0+st))
            for sid in students[i::5]: conn.execute('INSERT OR IGNORE INTO path_assignments VALUES(?,?,?,?,?,?,?)',(uid(),pid,sid,float((i*9)%100),now,'2027-02-28','active'))
        # Historical lesson completions demonstrate an auditable progress trail.
        # Skip the primary demo student account so the first UI completion action can be tested cleanly.
        completed_pairs=set()
        for i in range(40):
            sid=students[10+i%max(1,len(students)-10)]
            lesson=conn.execute('''SELECT c.id course_id,l.id lesson_id FROM enrollments e
                JOIN course_offerings o ON o.id=e.offering_id JOIN courses c ON c.id=o.course_id
                JOIN course_modules m ON m.course_id=c.id JOIN lessons l ON l.module_id=m.id
                WHERE e.student_id=? AND c.status='published' AND m.status='published' LIMIT 1''',(sid,)).fetchone()
            if lesson and (sid,lesson['lesson_id']) not in completed_pairs:
                completed_pairs.add((sid,lesson['lesson_id']))
                conn.execute('INSERT OR IGNORE INTO lesson_completions VALUES(?,?,?,?,?,?)',(uid(),org,sid,lesson['course_id'],lesson['lesson_id'],(datetime.now(timezone.utc)-timedelta(days=1+i%30)).isoformat()))
                total=conn.execute("SELECT COUNT(*) FROM lessons l JOIN course_modules m ON m.id=l.module_id WHERE m.course_id=? AND m.status='published'",(lesson['course_id'],)).fetchone()[0]
                done=conn.execute('SELECT COUNT(*) FROM lesson_completions WHERE student_id=? AND course_id=?',(sid,lesson['course_id'])).fetchone()[0]
                conn.execute('UPDATE enrollments SET progress=?,status=? WHERE student_id=? AND offering_id IN (SELECT id FROM course_offerings WHERE course_id=?)',(round(done/max(1,total)*100,1),'completed' if done>=total else 'active',sid,lesson['course_id']))
        # Sample attendance, recorded as a separate evidence source.
        for i in range(120):
            conn.execute('INSERT INTO attendance VALUES(?,?,?,?,?,?,?,?)',(uid(),org,students[i%len(students)],courses[(i*3)%len(courses)],(datetime.now(timezone.utc)-timedelta(days=i%60)).date().isoformat(),['present','present','late','absent'][i%4],30 if i%4!=3 else 0,demo_users[1][0]))
        for u in conn.execute('SELECT id FROM users WHERE organization_id=?',(org,)).fetchall():
            conn.execute('INSERT OR IGNORE INTO notification_preferences VALUES(?,?,?)',(u['id'],json.dumps({'email':False,'in_app':True,'course_updates':True,'recommendations':True}),now))
            if not conn.execute('SELECT 1 FROM consent_records WHERE user_id=? AND purpose=?',(u['id'],'platform_demo')).fetchone():
                conn.execute('INSERT INTO consent_records VALUES(?,?,?,?,?,?,?)',(uid(),org,u['id'],'platform_demo','accepted',now,'demo-policy-v1'))
        # Skills & course mappings
        skill_ids=[]
        for i,name in enumerate(SKILLS):
            sk=uid(); skill_ids.append(sk); conn.execute('INSERT INTO skills VALUES(?,?,?,?,?,?)',(sk,org,f'SKL-{i+1:03}',name,None,f'Competencia relacionada con {name.lower()}.'))
        for i,cid in enumerate(courses):
            for j in range(3): conn.execute('INSERT INTO course_skills VALUES(?,?,?)',(cid,skill_ids[(i+j)%len(skill_ids)],round(rnd.uniform(.2,.8),2)))
        # Assessments and question banks
        assessments=[]
        for i in range(16):
            aid=uid(); assessments.append(aid); cid=courses[i%len(courses)]
            rubric={'criterios':['Comprensión','Aplicación','Calidad de evidencia'],'levels':['Inicial','En desarrollo','Logrado','Destacado']}
            conn.execute('INSERT INTO assessments(id,organization_id,course_id,title,assessment_type,max_score,weight,due_at,status,rubric,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)',(aid,org,cid,['Quiz','Proyecto','Práctica','Respuesta corta','Entrega de archivo'][i%5]+' '+str(i+1),['multiple_choice','project','practice','short_answer','file_upload'][i%5],20.0,1.0,(datetime.now(timezone.utc)+timedelta(days=(i-5))).isoformat(),'published' if i%5 else 'draft',json.dumps(rubric),now))
            for q in range(5):
                opts=['Opción A','Opción B','Opción C','Opción D']
                conn.execute('INSERT INTO assessment_questions VALUES(?,?,?,?,?,?,?,?)',(uid(),aid,f'Pregunta {q+1}: aplica el concepto clave del módulo {i+1}.','multiple_choice',json.dumps(opts),'Opción A',4.0,q+1))
        for i in range(90):
            sid=students[i%len(students)]; aid=assessments[(i*3)%len(assessments)]
            conn.execute('INSERT INTO assessment_attempts(id,assessment_id,student_id,attempt_number,score,submitted_at,feedback,official) VALUES(?,?,?,?,?,?,?,?)',(uid(),aid,sid,1+i%2,round(rnd.uniform(8,20),1),(datetime.now(timezone.utc)-timedelta(days=rnd.randrange(1,90))).isoformat(),'Revisar retroalimentación y reforzar los criterios indicados.',1))
        # Evidence and events; 2,400 learning events
        for i in range(2400):
            sid=students[i%len(students)]; cid=courses[(i*7)%len(courses)]; typ=['lesson_viewed','lesson_completed','assessment_started','assessment_submitted','course_progress_updated','login','activity_completed'][i%7]
            at=(datetime.now(timezone.utc)-timedelta(days=rnd.randrange(0,120),hours=rnd.randrange(0,24))).isoformat()
            conn.execute('INSERT INTO learning_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(uid(),org,demo_users[3][0] if i%9==0 else None,sid,cid,f'ACT-{i%40:03}',typ,at,rnd.randrange(30,1800),json.dumps({'demo':True,'sequence':i,'engagement_type':'valid_interaction'}),1,str(uuid.uuid4()),'synthetic-demo'))
        for i in range(120):
            sid=students[i%len(students)]; sk=skill_ids[(i*3)%len(skill_ids)]
            conn.execute('INSERT INTO skill_evidence VALUES(?,?,?,?,?,?,?,?,?)',(uid(),org,sid,sk,'assessment' if i%2 else 'activity',assessments[i%len(assessments)],round(rnd.uniform(.35,1),2),demo_users[1][0],(datetime.now(timezone.utc)-timedelta(days=i%60)).isoformat()))
        # Recommendations
        rec_ids=[]
        for i in range(24):
            rid=uid(); rec_ids.append(rid); sid=students[i%len(students)]
            conn.execute('INSERT INTO recommendations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(rid,org,sid,'rules-demo-v1','learning_resource',['Refuerza fundamentos de Python','Practica consultas SQL','Revisa estadística descriptiva','Completa el laboratorio guiado'][i%4],['Microcurso de Python','Laboratorio SQL','Guía de estadística','Práctica con retroalimentación'][i%4],['La última evidencia muestra una brecha en esta competencia.','El progreso reciente sugiere reforzar conceptos previos.','Existe una entrega pendiente en el curso relacionado.'][i%3],['Mejorar dominio','Reducir brecha','Consolidar aprendizaje'][i%3],['high','medium','normal'][i%3],round(rnd.uniform(.62,.91),2),['new','accepted','completed','new'][i%4],now,None))
        for i,rid in enumerate(rec_ids[:16]): conn.execute('INSERT INTO recommendation_feedback VALUES(?,?,?,?,?,?,?)',(uid(),rid,demo_users[1][0],['accepted','useful','dismissed'][i%3],1 if i%3!=2 else 0,'Feedback DEMO inicial',now))
        # Certificates
        for i in range(15):
            folio=f'EDU-2026-{1000+i:04}'; code=f'VER-{uuid.uuid4().hex[:12].upper()}'
            conn.execute('INSERT INTO certificates VALUES(?,?,?,?,?,?,?,?,?)',(uid(),org,students[i],courses[i%len(courses)],folio,code,(datetime.now(timezone.utc)-timedelta(days=i*3)).isoformat(),'issued' if i%7 else 'revoked','v1.0'))
        # Community spaces/posts/comments/reports
        post_ids=[]
        for i in range(16):
            post=uid();post_ids.append(post); conn.execute('INSERT INTO community_posts VALUES(?,?,?,?,?,?,?,?,?)',(post,org,demo_users[i%len(demo_users)][0],courses[i%len(courses)],['¿Cómo resolver el reto de Python?','Comparto un recurso de consulta','Duda sobre el proyecto integrador','Consejos para estudiar mejor'][i%4],f'Discusión DEMO #{i+1}. Comparte estrategias, preguntas y recursos respetuosos sobre el curso.', 'published' if i%9 else 'pending',now,now))
            for j in range(i%3): conn.execute('INSERT INTO community_comments VALUES(?,?,?,?,?,?)',(uid(),post,demo_users[(i+j+1)%len(demo_users)][0],f'Comentario de ejemplo {j+1} para la publicación {i+1}.','published',now))
        for i in range(12):
            conn.execute('INSERT INTO community_reports VALUES(?,?,?,?,?,?)',(uid(),post_ids[i],demo_users[(i+2)%len(demo_users)][0],['Contenido fuera de tema','Posible dato personal','Lenguaje inadecuado'][i%3],'open' if i%4 else 'reviewed',now))
        # Notifications
        for i in range(16): conn.execute('INSERT INTO notifications VALUES(?,?,?,?,?,?,?,?)',(uid(),org,demo_users[i%len(demo_users)][0],['course','assessment','recommendation','system'][i%4],['Nueva actividad','Evaluación publicada','Recomendación disponible','Actualización institucional'][i%4],f'Notificación de demostración #{i+1}.',None if i%3 else now,now))
        # Dataset initial records
        for i in range(12):
            name=['edumaster-learning-events','edumaster-features','edumaster-training-sample'][i%3]
            version=f'1.{i}.0'; checksum=hashlib.sha256(f'{name}-{version}-demo'.encode()).hexdigest()
            conn.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?,?,?,?,?,?)',(uid(),org,name,version,'features-v1',len(NAMES), 'synthetic-demo',checksum,round(94.5+i,1),'approved-demo',now))
        for i in range(12):
            conn.execute('INSERT INTO model_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(uid(),org,None,'multitask-learning-demo','completed',30,30,round(.18+i*.03,4),json.dumps({'accuracy':round(.72+i*.02,3),'f1_macro':round(.68+i*.02,3),'roc_auc':round(.75+i*.02,3),'brier':.16}),now,now,None))
            conn.execute('INSERT INTO model_versions VALUES(?,?,?,?,?,?,?,?,?,?)',(uid(),org,'EduMaster MultiTask NN',f'0.{i+1}.0',None,None,json.dumps({'accuracy':round(.72+i*.01,3),'f1_macro':round(.68+i*.01,3),'roc_auc':round(.75+i*.01,3),'source':'synthetic-demo'}),'candidate','not_approved',now))
        demo_model=conn.execute('SELECT id FROM model_versions WHERE organization_id=? ORDER BY created_at LIMIT 1',(org,)).fetchone()['id']
        for i in range(24):
            conn.execute('INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?)',(uid(),org,students[i%len(students)],demo_model,['completion_30d','dropout_risk','mastery_level'][i%3],round(rnd.uniform(.15,.95),4),'Predicción ilustrativa sintética; no válida para decisiones reales.','features-v1',now))
        # Audit chain
        for i in range(18): audit(conn,org,demo_users[i%len(demo_users)][0],['seed.initialized','auth.login','course.read','analytics.export','recommendation.review'][i%5],['system','auth','course','analytics','recommendation'][i%5],str(i),'demo')
        settings={'timezone':'America/Lima','language':'es-PE','academic_period':'2026-II','multi_tenant':True,'data_classification':'synthetic-demo','retention_days':365}
        conn.execute('INSERT INTO org_settings VALUES(?,?,?)',(org,json.dumps(settings),now))
        conn.commit()
    finally: conn.close()

def init_db():
    conn=connect()
    try:
        conn.executescript(SCHEMA)
        # Backward-compatible additive migrations for local installations.
        migrations = {
            'assessment_attempts': [('answers_json', "TEXT NOT NULL DEFAULT '{}'")],
            'assessments': [('attempts_allowed', 'INTEGER NOT NULL DEFAULT 2'), ('allow_late', 'INTEGER NOT NULL DEFAULT 0')],
            'users': [('must_change_password', 'INTEGER NOT NULL DEFAULT 0')],
        }
        for table, columns in migrations.items():
            present={r['name'] for r in conn.execute(f'PRAGMA table_info({table})').fetchall()}
            for name, definition in columns:
                if name not in present:
                    conn.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
        conn.commit()
    finally: conn.close()
    seed()
