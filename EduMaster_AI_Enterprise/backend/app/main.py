from __future__ import annotations
import asyncio, csv, hashlib, json, os, re, secrets, sqlite3, subprocess, sys, time, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from fastapi import FastAPI, HTTPException, Depends, Request, Response, BackgroundTasks, WebSocket, WebSocketDisconnect, UploadFile, File
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, FileResponse
from pydantic import BaseModel, Field
from . import db as database
from .db import init_db, connect, uid, now_iso, audit, hash_password, verify_password, BASE_DIR, DATA_DIR
from .security import create_access_token, get_current_user, require_roles, has_permission

API='/api/v1'
app=FastAPI(title='EduMaster.ai Enterprise API',version='2.2.2',description='Plataforma de aprendizaje inteligente. Los registros iniciales son sintéticos y están identificados como DEMO.')
# Allow the deployed Vercel frontend plus optional origins configured in Render.
default_origins=[
    'https://edumasterenterprise.vercel.app',
    'http://localhost:5173',
    'http://127.0.0.1:5173',
]
configured_origins=os.getenv('EDUMASTER_CORS_ORIGINS','').split(',')
origins=list(dict.fromkeys(default_origins+[x.strip() for x in configured_origins if x.strip()]))
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=['*'],
    allow_headers=['*'],
)

@app.on_event('startup')
def startup(): init_db()

class LoginInput(BaseModel):
    email: str = Field(min_length=5,max_length=180)
    password: str = Field(min_length=8,max_length=256)
class StudentInput(BaseModel):
    name: str = Field(min_length=2,max_length=120)
    email: str = Field(min_length=5,max_length=180)
    program: str = Field(min_length=2,max_length=120)
    city: str = 'Lima'
    temporary_password: str = Field(default='Demo2026!',min_length=10,max_length=128)
class FeedbackInput(BaseModel):
    action: str = Field(pattern='^(accepted|dismissed|completed|useful)$')
    useful: bool | None = None
    comment: str | None = Field(default=None,max_length=1000)
class AttemptInput(BaseModel):
    answers: dict[str,Any] = {}
    score: float | None = Field(default=None,ge=0,le=20)
    feedback: str = Field(default='Respuesta registrada. La calificación oficial requiere revisión docente.',max_length=2000)
class EventInput(BaseModel):
    event_id: str | None = None
    event_type: str = Field(min_length=3,max_length=100)
    student_id: str | None = None
    course_id: str | None = None
    activity_id: str | None = None
    occurred_at: str | None = None
    duration_seconds: int = Field(default=0,ge=0,le=86400)
    payload: dict[str,Any] = {}
    schema_version: int = Field(default=1,ge=1)
    correlation_id: str | None = None

login_attempts: dict[str,list[float]]={}
clients: dict[WebSocket,dict[str,Any]]={}
event_loop: asyncio.AbstractEventLoop | None = None

ROLE_LABELS={'superadmin':'Superadministrador','admin':'Administrador institucional','coordinator':'Director / coordinador','instructor':'Docente / instructor','student':'Estudiante','analyst':'Analista de datos','ml_engineer':'Científico de datos / ML Engineer','auditor':'Auditor'}

def rows(conn,sql,params=()): return [dict(x) for x in conn.execute(sql,params).fetchall()]
def row(conn,sql,params=()):
    x=conn.execute(sql,params).fetchone(); return dict(x) if x else None
def as_json(value,default=None):
    if value is None: return default
    try: return json.loads(value)
    except Exception: return default

def audit_action(user,action,resource,resource_id=None,result='success',ip=None):
    conn=connect()
    try: audit(conn,user['organization_id'],user['id'],action,resource,resource_id,result,ip); conn.commit()
    finally: conn.close()

def student_for_user(conn,user):
    return row(conn,'SELECT * FROM students WHERE user_id=? AND organization_id=?',(user['id'],user['organization_id']))

def ensure_student_scope(conn,user,student_id):
    s=row(conn,'SELECT * FROM students WHERE id=? AND organization_id=?',(student_id,user['organization_id']))
    if not s: raise HTTPException(404,'Estudiante no encontrado')
    if user['role']=='student':
        own=student_for_user(conn,user)
        if not own or own['id']!=student_id: raise HTTPException(403,'Solo puedes consultar tu propio registro')
    if user['role']=='instructor':
        allowed=row(conn,'''SELECT e.id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?) LIMIT 1''',(student_id,user['id']))
        # The seeded demo instructor has no mapped profile; an unmapped instructor only receives aggregated data.
        if not allowed: raise HTTPException(403,'El estudiante no pertenece a tus cursos asignados')
    return s

def require_permission(user,permission):
    if not has_permission(user,permission): raise HTTPException(403,'Permiso insuficiente: '+permission)

def publish_event(event):
    # Sync FastAPI handlers execute in a worker thread. Submit broadcasts to the
    # loop captured by the active WebSocket connection rather than silently dropping them.
    async def _send():
        dead=[]
        target_org=event.get('organization_id')
        for ws, subscription in list(clients.items()):
            if target_org and subscription.get('organization_id') != target_org: continue
            role=subscription.get('role')
            if role=='student' and event.get('student_id') != subscription.get('student_id'):
                continue
            if role=='instructor':
                course_id=event.get('course_id')
                if not course_id or course_id not in subscription.get('course_ids',set()):
                    if event.get('actor_id') != subscription.get('user_id'): continue
            try: await ws.send_json(event)
            except Exception: dead.append(ws)
        for ws in dead: clients.pop(ws,None)
    loop=event_loop
    if loop and not loop.is_closed():
        try: asyncio.run_coroutine_threadsafe(_send(),loop)
        except RuntimeError: pass

def public_user(u):
    return {'id':u['id'],'organization_id':u['organization_id'],'email':u['email'],'full_name':u['full_name'],'role':u['role'],'role_label':ROLE_LABELS.get(u['role'],u['role']),'must_change_password':bool(u.get('must_change_password',0))}

@app.get('/')
def root(): return {'name':'EduMaster.ai Enterprise','version':'2.2.2','api':API,'docs':'/docs','mode':'demo-ready','disclaimer':'Datos sintéticos; valida seguridad, datos y modelo antes de producción.'}
@app.get('/health')
def health():
    conn=connect()
    try: counts=row(conn,'SELECT (SELECT COUNT(*) FROM users) users,(SELECT COUNT(*) FROM students) students,(SELECT COUNT(*) FROM learning_events) events')
    finally: conn.close()
    return {'status':'ok','timestamp':now_iso(),'database':'sqlite-local','counts':counts,'realtime':'websocket-enabled','ml':'pytorch-optional; train with requirements-ml.txt'}

@app.post(API+'/auth/login')
def login(data:LoginInput,request:Request):
    ip=request.client.host if request.client else 'unknown'; attempts=login_attempts.setdefault(ip,[]); now=time.time(); attempts[:]=[t for t in attempts if now-t<300]
    if len(attempts)>=10: raise HTTPException(429,'Demasiados intentos. Espera cinco minutos.')
    conn=connect()
    try:
        u=row(conn,'SELECT * FROM users WHERE lower(email)=lower(?)',(data.email.strip(),))
        if not u or not verify_password(data.password,u['password_hash']) or u['status']!='active':
            attempts.append(now); raise HTTPException(401,'Correo o contraseña incorrectos')
        conn.execute('UPDATE users SET last_login_at=? WHERE id=?',(now_iso(),u['id']))
        audit(conn,u['organization_id'],u['id'],'auth.login','auth',u['id'],'success',ip); conn.commit()
        return {'access_token':create_access_token(u),'token_type':'bearer','expires_in':1800,'user':public_user(u)}
    finally: conn.close()

@app.get(API+'/auth/me')
def me(user=Depends(get_current_user)): return {'user':public_user(user),'permissions':permission_list(user['role'])}
@app.post(API+'/auth/logout')
def logout(request:Request,user=Depends(get_current_user)):
    from .security import SECRET, ALGORITHM
    header=request.headers.get('authorization','')
    token=header[7:] if header.lower().startswith('bearer ') else ''
    try:
        import jwt
        payload=jwt.decode(token,SECRET,algorithms=[ALGORITHM],issuer='edumaster.ai',options={'verify_exp':False})
        if payload.get('jti'):
            conn=connect()
            try: conn.execute('INSERT OR IGNORE INTO revoked_tokens VALUES(?,?,?,?)',(payload['jti'],user['id'],datetime.fromtimestamp(payload['exp'],timezone.utc).isoformat(),now_iso()));conn.commit()
            finally: conn.close()
    except Exception: pass
    audit_action(user,'auth.logout','auth',user['id']); return {'ok':True,'message':'Sesión revocada.'}

@app.post(API+'/auth/change-password')
def change_password(data:dict,user=Depends(get_current_user)):
    current=str(data.get('current_password',''));new=str(data.get('new_password',''))
    if len(new)<12: raise HTTPException(422,'La nueva contraseña debe tener al menos 12 caracteres')
    conn=connect()
    try:
        record=row(conn,'SELECT password_hash FROM users WHERE id=?',(user['id'],))
        if not record or not verify_password(current,record['password_hash']): raise HTTPException(400,'La contraseña actual no coincide')
        conn.execute('UPDATE users SET password_hash=?,must_change_password=0 WHERE id=?',(hash_password(new),user['id']))
        audit(conn,user['organization_id'],user['id'],'auth.password.changed','users',user['id']);conn.commit()
        return {'ok':True,'message':'Contraseña actualizada. Inicia sesión de nuevo en los demás dispositivos.'}
    finally: conn.close()

@app.post(API+'/auth/password-reset/request')
def password_reset_request(data:dict):
    # No confirmation of account existence; email delivery must be configured by the operator.
    return {'ok':True,'message':'Si la cuenta existe, contacta al administrador institucional para validar la identidad y emitir un enlace de recuperación. No se envía correo en el entorno local DEMO.'}


def permission_list(role):
    conn=connect()
    try:return [r['code'] for r in rows(conn,'SELECT p.code FROM permissions p JOIN role_permissions rp ON rp.permission_id=p.id WHERE rp.role_id=?',(role,))]
    finally:conn.close()

@app.get(API+'/dashboard/summary')
def dashboard(user=Depends(get_current_user)):
    require_permission(user,'dashboard:read'); conn=connect()
    try:
        org=user['organization_id']
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own: return {'kpis':{'students':0,'active_students':0,'published_courses':0,'enrollments':0,'completion_rate':0,'learning_hours':0,'certificates':0,'learning_events':0,'new_recommendations':0},'trend':[],'activity':[],'source':'sin perfil vinculado','updated_at':now_iso()}
            enrollments=rows(conn,'SELECT e.progress,c.title course FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id JOIN courses c ON c.id=o.course_id WHERE e.student_id=?',(own['id'],))
            active_events=rows(conn,'SELECT event_type,occurred_at,duration_seconds FROM learning_events WHERE student_id=? ORDER BY occurred_at DESC LIMIT 12',(own['id'],))
            return {'kpis':{'students':1,'active_students':1,'published_courses':len(enrollments),'enrollments':len(enrollments),'completion_rate':round(sum(x['progress'] for x in enrollments)/max(1,len(enrollments)),1),'learning_hours':round(sum(x['duration_seconds'] for x in active_events)/3600,1),'certificates':conn.execute("SELECT COUNT(*) FROM certificates WHERE student_id=? AND status='issued'",(own['id'],)).fetchone()[0],'learning_events':len(active_events),'new_recommendations':conn.execute("SELECT COUNT(*) FROM recommendations WHERE student_id=? AND status='new'",(own['id'],)).fetchone()[0]},'trend':[],'activity':[],'source':'perfil propio','updated_at':now_iso()}
        if user['role']=='instructor':
            scoped='''SELECT DISTINCT e.student_id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id JOIN instructors i ON i.id=o.instructor_id WHERE o.organization_id=? AND i.user_id=?'''
            ids=[x['student_id'] for x in rows(conn,scoped,(org,user['id']))]
            course_ids=[x['course_id'] for x in rows(conn,'''SELECT DISTINCT o.course_id FROM course_offerings o JOIN instructors i ON i.id=o.instructor_id WHERE o.organization_id=? AND i.user_id=?''',(org,user['id']))]
            if not ids: return {'kpis':{'students':0,'active_students':0,'published_courses':len(course_ids),'enrollments':0,'completion_rate':0,'learning_hours':0,'certificates':0,'learning_events':0,'new_recommendations':0},'trend':[],'activity':[],'source':'cursos asignados','updated_at':now_iso()}
            marks=','.join('?' for _ in ids)
            en=rows(conn,f'SELECT progress FROM enrollments WHERE student_id IN ({marks})',ids)
            ev=rows(conn,f'SELECT duration_seconds FROM learning_events WHERE student_id IN ({marks}) ORDER BY occurred_at DESC LIMIT 500',ids)
            total_events=conn.execute(f'SELECT COUNT(*) FROM learning_events WHERE student_id IN ({marks})',ids).fetchone()[0]
            cert_count=conn.execute(f"SELECT COUNT(*) FROM certificates WHERE status='issued' AND student_id IN ({marks})",ids).fetchone()[0]
            rec_count=conn.execute(f"SELECT COUNT(*) FROM recommendations WHERE status='new' AND student_id IN ({marks})",ids).fetchone()[0]
            feed=rows(conn,f'''SELECT e.event_id id,e.event_type,e.occurred_at,e.duration_seconds,s.name student,c.title course FROM learning_events e LEFT JOIN students s ON s.id=e.student_id LEFT JOIN courses c ON c.id=e.course_id WHERE e.student_id IN ({marks}) ORDER BY e.occurred_at DESC LIMIT 12''',ids)
            monthly=rows(conn,f"SELECT substr(occurred_at,1,7) month,COUNT(*) events,COUNT(DISTINCT student_id) active_students FROM learning_events WHERE student_id IN ({marks}) GROUP BY month ORDER BY month DESC LIMIT 6",ids)[::-1]
            active_ids=conn.execute(f"SELECT COUNT(DISTINCT student_id) FROM learning_events WHERE student_id IN ({marks}) AND occurred_at>=?",(*ids,(datetime.now(timezone.utc)-timedelta(days=30)).isoformat())).fetchone()[0]
            return {'kpis':{'students':len(ids),'active_students':active_ids,'published_courses':len(course_ids),'enrollments':len(en),'completion_rate':round(sum(x['progress'] for x in en)/max(1,len(en)),1),'learning_hours':round(sum(x['duration_seconds'] for x in ev)/3600,1),'certificates':cert_count,'learning_events':total_events,'new_recommendations':rec_count},'trend':monthly,'activity':feed,'source':'estudiantes de ofertas asignadas','updated_at':now_iso()}
        students_total=conn.execute('SELECT COUNT(*) FROM students WHERE organization_id=?',(org,)).fetchone()[0]
        active=conn.execute("SELECT COUNT(*) FROM students WHERE organization_id=? AND status='active'",(org,)).fetchone()[0]
        courses=conn.execute("SELECT COUNT(*) FROM courses WHERE organization_id=? AND status='published'",(org,)).fetchone()[0]
        enroll=conn.execute('SELECT COUNT(*) FROM enrollments WHERE organization_id=?',(org,)).fetchone()[0]
        avg=conn.execute('SELECT AVG(progress) FROM enrollments WHERE organization_id=?',(org,)).fetchone()[0] or 0
        hours=conn.execute('SELECT SUM(duration_seconds)/3600.0 FROM learning_events WHERE organization_id=?',(org,)).fetchone()[0] or 0
        certs=conn.execute("SELECT COUNT(*) FROM certificates WHERE organization_id=? AND status='issued'",(org,)).fetchone()[0]
        evts=conn.execute('SELECT COUNT(*) FROM learning_events WHERE organization_id=?',(org,)).fetchone()[0]
        recs=conn.execute("SELECT COUNT(*) FROM recommendations WHERE organization_id=? AND status='new'",(org,)).fetchone()[0]
        monthly=rows(conn,'''SELECT substr(occurred_at,1,7) month,COUNT(*) events,COUNT(DISTINCT student_id) active_students FROM learning_events WHERE organization_id=? GROUP BY month ORDER BY month DESC LIMIT 6''',(org,))[::-1]
        feed=rows(conn,'''SELECT e.event_id id,e.event_type,e.occurred_at,e.duration_seconds,s.name student,c.title course FROM learning_events e LEFT JOIN students s ON s.id=e.student_id LEFT JOIN courses c ON c.id=e.course_id WHERE e.organization_id=? ORDER BY e.occurred_at DESC LIMIT 12''',(org,))
        return {'kpis':{'students':students_total,'active_students':active,'published_courses':courses,'enrollments':enroll,'completion_rate':round(avg,1),'learning_hours':round(hours,1),'certificates':certs,'learning_events':evts,'new_recommendations':recs},'trend':monthly,'activity':feed,'source':'synthetic-demo + local records','updated_at':now_iso()}
    finally:conn.close()

@app.get(API+'/students')
def get_students(q:str|None=None,limit:int=100,offset:int=0,user=Depends(get_current_user)):
    if user['role']!='student': require_permission(user,'students:read')
    conn=connect()
    try:
        sql='SELECT s.*, (SELECT ROUND(AVG(progress),1) FROM enrollments e WHERE e.student_id=s.id) progress, (SELECT ROUND(AVG(score),1) FROM assessment_attempts a WHERE a.student_id=s.id) average_score FROM students s WHERE s.organization_id=?'
        params=[user['organization_id']]
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own:return {'items':[],'total':0}
            sql+=' AND s.id=?';params.append(own['id'])
        elif user['role']=='instructor':
            sql+=' AND s.id IN (SELECT e.student_id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?))';params.append(user['id'])
        if q: sql+=' AND (lower(s.name) LIKE ? OR lower(s.email) LIKE ? OR lower(s.program) LIKE ?)';params += [f'%{q.lower()}%']*3
        count_sql='SELECT COUNT(*) FROM students s WHERE s.organization_id=?';count_params=[user['organization_id']]
        if user['role']=='student':
            own=student_for_user(conn,user);count_sql+=' AND s.id=?';count_params.append(own['id'] if own else '')
        elif user['role']=='instructor':
            count_sql+=' AND s.id IN (SELECT e.student_id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?))';count_params.append(user['id'])
        if q:count_sql+=' AND (lower(s.name) LIKE ? OR lower(s.email) LIKE ? OR lower(s.program) LIKE ?)';count_params += [f'%{q.lower()}%']*3
        total=conn.execute(count_sql,count_params).fetchone()[0]
        items=rows(conn,sql+' ORDER BY s.name LIMIT ? OFFSET ?',(*params,max(1,min(limit,500)),max(0,offset)))
        return {'items':items,'total':total,'limit':max(1,min(limit,500)),'offset':max(0,offset),'source':'database-demo'}
    finally:conn.close()

@app.post(API+'/students',status_code=201)
def create_student(data:StudentInput,request:Request,user=Depends(require_roles('admin','coordinator','superadmin'))):
    conn=connect()
    try:
        if row(conn,'SELECT id FROM students WHERE organization_id=? AND lower(email)=lower(?)',(user['organization_id'],data.email)) or row(conn,'SELECT id FROM users WHERE organization_id=? AND lower(email)=lower(?)',(user['organization_id'],data.email)): raise HTTPException(409,'El correo ya está registrado')
        ident=uid();user_id=uid();external=f'EST-{uuid.uuid4().hex[:8].upper()}'
        conn.execute('INSERT INTO users(id,organization_id,email,full_name,password_hash,role,status,created_at,must_change_password) VALUES(?,?,?,?,?,?,?,?,1)',(user_id,user['organization_id'],data.email,data.name,hash_password(data.temporary_password),'student','active',now_iso()))
        conn.execute('INSERT INTO students VALUES(?,?,?,?,?,?,?,?,?,?)',(ident,user['organization_id'],user_id,external,data.name,data.email,data.program,data.city,'active',now_iso()))
        audit(conn,user['organization_id'],user['id'],'student.created','students',ident,'success',request.client.host if request.client else None);conn.commit()
        return {'item':row(conn,'SELECT * FROM students WHERE id=?',(ident,)),'account':{'email':data.email,'role':'student','temporary_password':data.temporary_password,'must_change_password':True},'notice':'Entrega esta contraseña temporal por un canal seguro. El usuario debe cambiarla.'}
    finally:conn.close()

@app.patch(API+'/students/{student_id}')
def update_student(student_id:str,data:dict,request:Request,user=Depends(require_roles('admin','coordinator','superadmin'))):
    allowed={'name','email','program','city','status'}; changes={k:v for k,v in data.items() if k in allowed}
    if not changes: raise HTTPException(400,'No hay campos editables')
    conn=connect()
    try:
        s=row(conn,'SELECT * FROM students WHERE id=? AND organization_id=?',(student_id,user['organization_id']))
        if not s: raise HTTPException(404,'Estudiante no encontrado')
        conn.execute('UPDATE students SET '+','.join(f'{k}=?' for k in changes)+' WHERE id=?',(*changes.values(),student_id))
        audit(conn,user['organization_id'],user['id'],'student.updated','students',student_id);conn.commit();return {'item':row(conn,'SELECT * FROM students WHERE id=?',(student_id,))}
    finally:conn.close()
@app.delete(API+'/students/{student_id}')
def deactivate_student(student_id:str,user=Depends(require_roles('admin','superadmin'))):
    conn=connect()
    try:
        conn.execute("UPDATE students SET status='inactive' WHERE id=? AND organization_id=?",(student_id,user['organization_id']))
        if conn.total_changes==0: raise HTTPException(404,'Estudiante no encontrado')
        audit(conn,user['organization_id'],user['id'],'student.deactivated','students',student_id);conn.commit();return {'ok':True}
    finally:conn.close()

@app.get(API+'/courses')
def get_courses(q:str|None=None,status:str|None=None,user=Depends(get_current_user)):
    require_permission(user,'courses:read');conn=connect()
    try:
        sql='SELECT c.*,i.name instructor FROM courses c LEFT JOIN instructors i ON i.id=c.instructor_id WHERE c.organization_id=?';p=[user['organization_id']]
        if user['role']=='student': sql+=" AND c.status='published' AND c.id IN (SELECT o.course_id FROM course_offerings o JOIN enrollments e ON e.offering_id=o.id JOIN students s ON s.id=e.student_id WHERE s.user_id=?)";p.append(user['id'])
        elif user['role']=='instructor': sql+=' AND c.instructor_id IN (SELECT id FROM instructors WHERE user_id=?)';p.append(user['id'])
        if q:sql+=' AND lower(c.title||c.code||c.category) LIKE ?';p.append('%'+q.lower()+'%')
        if status:sql+=' AND c.status=?';p.append(status)
        return {'items':rows(conn,sql+' ORDER BY c.title',p),'total':conn.execute('SELECT COUNT(*) FROM courses WHERE organization_id=?',(user['organization_id'],)).fetchone()[0]}
    finally:conn.close()
@app.post(API+'/courses',status_code=201)
def create_course(data:dict,request:Request,user=Depends(require_roles('admin','superadmin'))):
    title=str(data.get('title','')).strip();code=str(data.get('code','')).strip()
    if len(title)<3 or len(code)<3:raise HTTPException(422,'Código y título son obligatorios')
    conn=connect()
    try:
        ident=uid()
        try:conn.execute('INSERT INTO courses VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(ident,user['organization_id'],code,title,str(data.get('description','Curso institucional')),str(data.get('category','General')),str(data.get('level','Básico')),str(data.get('status','draft')),int(data.get('duration_hours',24)),data.get('instructor_id'),1,now_iso()))
        except Exception as ex:raise HTTPException(409,'El código del curso ya existe o los datos no son válidos') from ex
        audit(conn,user['organization_id'],user['id'],'course.created','courses',ident);conn.commit();return {'item':row(conn,'SELECT * FROM courses WHERE id=?',(ident,))}
    finally:conn.close()
@app.patch(API+'/courses/{course_id}')
def update_course(course_id:str,data:dict,user=Depends(require_roles('admin','superadmin'))):
    allowed={'title','description','category','level','status','duration_hours','instructor_id'}; c={k:v for k,v in data.items() if k in allowed}
    if not c:raise HTTPException(400,'No hay campos válidos')
    conn=connect()
    try:
        existing=row(conn,'SELECT * FROM courses WHERE id=? AND organization_id=?',(course_id,user['organization_id']))
        if not existing: raise HTTPException(404,'Curso no encontrado')
        if 'instructor_id' in c and c['instructor_id'] is not None and not row(conn,'SELECT id FROM instructors WHERE id=? AND organization_id=?',(c['instructor_id'],user['organization_id'])): raise HTTPException(422,'Docente no válido')
        if c.get('status')=='published':
            modules=conn.execute("SELECT COUNT(*) FROM course_modules WHERE course_id=? AND status='published'",(course_id,)).fetchone()[0]
            lessons=conn.execute("SELECT COUNT(*) FROM lessons l JOIN course_modules m ON m.id=l.module_id WHERE m.course_id=? AND m.status='published'",(course_id,)).fetchone()[0]
            if modules<1 or lessons<1: raise HTTPException(409,'Publica al menos un módulo con una lección antes de publicar el curso')
        conn.execute('UPDATE courses SET '+','.join(f'{k}=?' for k in c)+',version=version+1 WHERE id=? AND organization_id=?',(*c.values(),course_id,user['organization_id']))
        if conn.execute('SELECT changes()').fetchone()[0]==0:raise HTTPException(404,'Curso no encontrado')
        audit(conn,user['organization_id'],user['id'],'course.updated','courses',course_id);conn.commit();return {'item':row(conn,'SELECT * FROM courses WHERE id=?',(course_id,))}
    finally:conn.close()

@app.get(API+'/paths')
def get_paths(user=Depends(get_current_user)):
    require_permission(user,'paths:read');conn=connect()
    try:
        data=rows(conn,'''SELECT p.*,COUNT(DISTINCT ps.id) steps,COUNT(DISTINCT pa.student_id) assigned,ROUND(AVG(pa.progress),1) average_progress FROM learning_paths p LEFT JOIN path_steps ps ON ps.path_id=p.id LEFT JOIN path_assignments pa ON pa.path_id=p.id WHERE p.organization_id=? GROUP BY p.id ORDER BY p.title''',(user['organization_id'],))
        if user['role']=='student':
            s=student_for_user(conn,user);data=[x for x in data if x['status']=='published' and s and row(conn,'SELECT id FROM path_assignments WHERE path_id=? AND student_id=?',(x['id'],s['id']))]
        for x in data:x['items']=rows(conn,'SELECT ps.*,c.title course FROM path_steps ps LEFT JOIN courses c ON c.id=ps.course_id WHERE ps.path_id=? ORDER BY position',(x['id'],))
        return {'items':data}
    finally:conn.close()
@app.post(API+'/paths',status_code=201)
def create_path(data:dict,user=Depends(require_roles('admin','coordinator','superadmin'))):
    title=str(data.get('title','')).strip()
    if len(title)<3:raise HTTPException(422,'El nombre de la ruta es obligatorio')
    conn=connect()
    try:
        ident=uid();conn.execute('INSERT INTO learning_paths VALUES(?,?,?,?,?,?,?,?)',(ident,user['organization_id'],title,str(data.get('objective','Ruta formativa')),1,int(data.get('duration_weeks',8)),'draft',now_iso()))
        for i,step in enumerate(data.get('steps',[])[:30]):conn.execute('INSERT INTO path_steps VALUES(?,?,?,?,?,?,?)',(uid(),ident,step.get('course_id'),step.get('title',f'Etapa {i+1}'),i+1,step.get('prerequisite'),float(step.get('estimated_hours',4))))
        audit(conn,user['organization_id'],user['id'],'path.created','learning_paths',ident);conn.commit();return {'item':row(conn,'SELECT * FROM learning_paths WHERE id=?',(ident,))}
    finally:conn.close()
@app.post(API+'/paths/{path_id}/assign')
def assign_path(path_id:str,data:dict,user=Depends(require_roles('admin','coordinator','superadmin'))):
    conn=connect()
    try:
        path=row(conn,'SELECT id,status FROM learning_paths WHERE id=? AND organization_id=?',(path_id,user['organization_id']))
        if not path:raise HTTPException(404,'Ruta no encontrada')
        if path['status']!='published':raise HTTPException(409,'Publica la ruta antes de asignarla')
        student_ids=data.get('student_ids') or []
        added=0
        for sid in student_ids[:500]:
            if row(conn,'SELECT id FROM students WHERE id=? AND organization_id=?',(sid,user['organization_id'])):
                conn.execute('INSERT OR IGNORE INTO path_assignments VALUES(?,?,?,?,?,?,?)',(uid(),path_id,sid,0,now_iso(),data.get('target_date'),'active'));added+=1
        audit(conn,user['organization_id'],user['id'],'path.assigned','learning_paths',path_id);conn.commit();return {'assigned':added}
    finally:conn.close()

@app.get(API+'/assessments')
def get_assessments(user=Depends(get_current_user)):
    require_permission(user,'assessments:read');conn=connect()
    try:
        sql='SELECT a.*,c.title course,(SELECT COUNT(*) FROM assessment_attempts t WHERE t.assessment_id=a.id) attempts FROM assessments a JOIN courses c ON c.id=a.course_id WHERE a.organization_id=?'
        if user['role']=='student':sql+=" AND a.status='published' AND c.id IN (SELECT o.course_id FROM course_offerings o JOIN enrollments e ON e.offering_id=o.id JOIN students s ON s.id=e.student_id WHERE s.user_id=?)";return {'items':rows(conn,sql+' ORDER BY a.due_at',[user['organization_id'],user['id']])}
        if user['role']=='instructor':sql+=' AND c.instructor_id IN (SELECT id FROM instructors WHERE user_id=?)';return {'items':rows(conn,sql+' ORDER BY a.due_at',[user['organization_id'],user['id']])}
        return {'items':rows(conn,sql+' ORDER BY a.due_at',(user['organization_id'],))}
    finally:conn.close()
@app.post(API+'/assessments',status_code=201)
def create_assessment(data:dict,user=Depends(require_roles('admin','coordinator','instructor','superadmin'))):
    conn=connect()
    try:
        course=row(conn,'SELECT id FROM courses WHERE id=? AND organization_id=?',(data.get('course_id'),user['organization_id']))
        if not course:raise HTTPException(422,'Selecciona un curso válido')
        if user['role']=='instructor' and not row(conn,'SELECT id FROM courses WHERE id=? AND instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(data['course_id'],user['id'])): raise HTTPException(403,'Solo puedes crear evaluaciones en tus cursos')
        ident=uid();conn.execute('INSERT INTO assessments(id,organization_id,course_id,title,assessment_type,max_score,weight,due_at,status,rubric,created_at,attempts_allowed,allow_late) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(ident,user['organization_id'],data['course_id'],str(data.get('title','Evaluación nueva')),str(data.get('assessment_type','multiple_choice')),float(data.get('max_score',20)),float(data.get('weight',1)),data.get('due_at',now_iso()),'draft',json.dumps(data.get('rubric',{'criteria':['Comprensión','Aplicación','Evidencia']})),now_iso(),max(1,min(10,int(data.get('attempts_allowed',2)))),1 if data.get('allow_late') else 0))
        for i,q in enumerate(data.get('questions',[])[:100]):conn.execute('INSERT INTO assessment_questions VALUES(?,?,?,?,?,?,?,?)',(uid(),ident,q.get('prompt','Pregunta'),q.get('type','short_answer'),json.dumps(q.get('options')) if q.get('options') else None,q.get('answer_key'),float(q.get('points',1)),i+1))
        audit(conn,user['organization_id'],user['id'],'assessment.created','assessments',ident);conn.commit();return {'item':row(conn,'SELECT * FROM assessments WHERE id=?',(ident,))}
    finally:conn.close()
@app.get(API+'/assessments/{assessment_id}/questions')
def assessment_questions(assessment_id:str,user=Depends(get_current_user)):
    conn=connect()
    try:
        a=row(conn,'SELECT * FROM assessments WHERE id=? AND organization_id=?',(assessment_id,user['organization_id']))
        if not a:raise HTTPException(404,'Evaluación no encontrada')
        if user['role']=='student' and a['status']!='published':raise HTTPException(403,'La evaluación todavía no está publicada')
        if user['role']=='student':
            own=student_for_user(conn,user)
            enrolled=row(conn,'''SELECT e.id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.course_id=?''',(own['id'] if own else '',a['course_id']))
            if not enrolled: raise HTTPException(403,'No estás matriculado en este curso')
        return {'assessment':{k:a[k] for k in ['id','title','assessment_type','max_score','due_at','status']},'items':rows(conn,'SELECT id,prompt,question_type,options_json,points,position FROM assessment_questions WHERE assessment_id=? ORDER BY position',(assessment_id,))}
    finally:conn.close()
@app.post(API+'/assessments/{assessment_id}/attempts',status_code=201)
def submit_attempt(assessment_id:str,data:AttemptInput,request:Request,user=Depends(get_current_user)):
    conn=connect()
    try:
        a=row(conn,'SELECT * FROM assessments WHERE id=? AND organization_id=?',(assessment_id,user['organization_id']))
        if not a: raise HTTPException(404,'Evaluación no encontrada')
        if a['status']!='published': raise HTTPException(409,'La evaluación no está publicada')
        now=datetime.now(timezone.utc)
        try:
            due=datetime.fromisoformat(a['due_at'].replace('Z','+00:00'))
            if due.tzinfo is None: due=due.replace(hour=23,minute=59,second=59,tzinfo=timezone.utc)
        except Exception: due=None
        if due and due<now and not a['allow_late']: raise HTTPException(409,'La fecha límite de esta evaluación ya venció')
        if user['role']=='student':
            s=student_for_user(conn,user)
            if not s: raise HTTPException(403,'Perfil de estudiante no vinculado')
            sid=s['id']
        else:
            sid=str(data.answers.get('_student_id',''))
            if not sid: raise HTTPException(422,'Indica student_id para registrar un intento por un docente')
            ensure_student_scope(conn,user,sid)
        enrolled=row(conn,'''SELECT e.id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.course_id=?''',(sid,a['course_id']))
        if not enrolled: raise HTTPException(403,'El estudiante no está matriculado en este curso')
        count=conn.execute('SELECT COUNT(*) FROM assessment_attempts WHERE assessment_id=? AND student_id=?',(assessment_id,sid)).fetchone()[0]
        max_tries=int(a['attempts_allowed'] or 1)
        if count>=max_tries: raise HTTPException(409,'Se alcanzó el máximo de intentos permitidos')
        questions=rows(conn,'SELECT * FROM assessment_questions WHERE assessment_id=? ORDER BY position',(assessment_id,))
        answers={k:v for k,v in data.answers.items() if not k.startswith('_')}
        if user['role']=='student':
            points=0.0;possible=0.0
            for q in questions:
                possible+=float(q['points'])
                expected=str(q['answer_key'] or '').strip().casefold();given=str(answers.get(q['id'],'')).strip().casefold()
                if expected and given and expected==given: points+=float(q['points'])
            score=(points/possible*float(a['max_score'])) if possible else 0.0
            official=1 if all(q['answer_key'] for q in questions) else 0
            feedback='Calificación automática según la clave de respuestas.' if official else 'Intento recibido; requiere revisión docente para preguntas abiertas o archivos.'
        else:
            if data.score is None: raise HTTPException(422,'El docente debe proporcionar una calificación')
            score=float(data.score);official=1;feedback=data.feedback
        normalized=round(min(max(score,0),float(a['max_score'])),2)
        attempt=uid();conn.execute('INSERT INTO assessment_attempts(id,assessment_id,student_id,attempt_number,score,submitted_at,feedback,official,answers_json) VALUES(?,?,?,?,?,?,?,?,?)',(attempt,assessment_id,sid,count+1,normalized,now_iso(),feedback,official,json.dumps(answers,ensure_ascii=False)))
        event_id=uid();conn.execute('INSERT INTO learning_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(event_id,user['organization_id'],user['id'],sid,a['course_id'],assessment_id,'assessment_submitted',now_iso(),0,json.dumps({'attempt_id':attempt,'score':normalized,'max_score':a['max_score'],'official':bool(official)}),1,str(uuid.uuid4()),'web'))
        audit(conn,user['organization_id'],user['id'],'assessment.submitted','assessment_attempts',attempt);conn.commit()
        publish_event({'event_type':'assessment.submitted','event_id':event_id,'organization_id':user['organization_id'],'student_id':sid,'course_id':a['course_id'],'actor_id':user['id'],'assessment_id':assessment_id,'occurred_at':now_iso()})
        return {'item':row(conn,'SELECT * FROM assessment_attempts WHERE id=?',(attempt,)),'notice':feedback,'official':bool(official)}
    finally: conn.close()

@app.patch(API+'/assessments/{assessment_id}/attempts/{attempt_id}/grade')
def grade_attempt(assessment_id:str,attempt_id:str,data:dict,user=Depends(require_roles('admin','coordinator','instructor','superadmin'))):
    conn=connect()
    try:
        a=row(conn,'SELECT * FROM assessments WHERE id=? AND organization_id=?',(assessment_id,user['organization_id']))
        attempt=row(conn,'SELECT * FROM assessment_attempts WHERE id=? AND assessment_id=?',(attempt_id,assessment_id))
        if not a or not attempt: raise HTTPException(404,'Intento no encontrado')
        score=float(data.get('score',-1))
        if score<0 or score>float(a['max_score']): raise HTTPException(422,'Calificación fuera del rango permitido')
        if user['role']=='instructor' and not row(conn,'SELECT id FROM courses WHERE id=? AND instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(a['course_id'],user['id'])): raise HTTPException(403,'No impartes este curso')
        conn.execute('UPDATE assessment_attempts SET score=?,feedback=?,official=1 WHERE id=?',(score,str(data.get('feedback','Calificación confirmada por docente')),attempt_id))
        audit(conn,user['organization_id'],user['id'],'assessment.graded','assessment_attempts',attempt_id);conn.commit()
        return {'item':row(conn,'SELECT * FROM assessment_attempts WHERE id=?',(attempt_id,)),'official':True}
    finally: conn.close()

@app.patch(API+'/assessments/{assessment_id}/publish')
def publish_assessment(assessment_id:str,data:dict|None=None,user=Depends(require_roles('admin','coordinator','instructor','superadmin'))):
    conn=connect()
    try:
        a=row(conn,'SELECT * FROM assessments WHERE id=? AND organization_id=?',(assessment_id,user['organization_id']))
        if not a: raise HTTPException(404,'Evaluación no encontrada')
        if user['role']=='instructor' and not row(conn,'SELECT id FROM courses WHERE id=? AND instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(a['course_id'],user['id'])): raise HTTPException(403,'No impartes este curso')
        count=conn.execute('SELECT COUNT(*) FROM assessment_questions WHERE assessment_id=?',(assessment_id,)).fetchone()[0]
        if count<1: raise HTTPException(409,'Agrega al menos una pregunta antes de publicar')
        attempts=max(1,min(10,int((data or {}).get('attempts_allowed',a['attempts_allowed'] or 1))))
        allow_late=1 if (data or {}).get('allow_late') else 0
        conn.execute("UPDATE assessments SET status='published',attempts_allowed=?,allow_late=? WHERE id=?",(attempts,allow_late,assessment_id))
        audit(conn,user['organization_id'],user['id'],'assessment.published','assessments',assessment_id);conn.commit()
        return {'status':'published','attempts_allowed':attempts,'allow_late':bool(allow_late)}
    finally: conn.close()

@app.get(API+'/assessments/{assessment_id}/attempts')
def list_attempts(assessment_id:str,user=Depends(get_current_user)):
    if user['role']=='student':raise HTTPException(403,'No puedes consultar intentos de otros estudiantes')
    require_permission(user,'attempts:read');conn=connect()
    try:
        assessment=row(conn,'SELECT * FROM assessments WHERE id=? AND organization_id=?',(assessment_id,user['organization_id']))
        if not assessment:raise HTTPException(404,'Evaluación no encontrada')
        if user['role']=='instructor' and not row(conn,'SELECT id FROM courses WHERE id=? AND instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(assessment['course_id'],user['id'])):raise HTTPException(403,'Evaluación fuera de tus cursos')
        return {'items':rows(conn,'''SELECT a.*,s.name student FROM assessment_attempts a JOIN students s ON s.id=a.student_id JOIN assessments x ON x.id=a.assessment_id WHERE a.assessment_id=? AND x.organization_id=? ORDER BY a.submitted_at DESC''',(assessment_id,user['organization_id']))}
    finally:conn.close()

@app.post(API+'/assessments/{assessment_id}/attempts/{attempt_id}/files',status_code=201)
async def upload_attempt_file(assessment_id:str,attempt_id:str,file:UploadFile=File(...),user=Depends(get_current_user)):
    allowed={'.pdf':'application/pdf','.png':'image/png','.jpg':'image/jpeg','.jpeg':'image/jpeg','.txt':'text/plain','.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document','.xlsx':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}
    original=Path(file.filename or 'entrega').name
    ext=Path(original).suffix.lower()
    if ext not in allowed: raise HTTPException(415,'Formato no permitido. Usa PDF, PNG, JPG, TXT, DOCX o XLSX.')
    payload=await file.read(10*1024*1024+1)
    if not payload: raise HTTPException(422,'El archivo está vacío')
    if len(payload)>10*1024*1024: raise HTTPException(413,'El tamaño máximo permitido es 10 MB')
    if file.content_type and file.content_type not in [allowed[ext],'application/octet-stream']: raise HTTPException(415,'El tipo de contenido no coincide con la extensión')
    conn=connect()
    try:
        a=row(conn,'SELECT * FROM assessments WHERE id=? AND organization_id=?',(assessment_id,user['organization_id']))
        attempt=row(conn,'SELECT * FROM assessment_attempts WHERE id=? AND assessment_id=?',(attempt_id,assessment_id))
        if not a or not attempt: raise HTTPException(404,'Intento no encontrado')
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own or attempt['student_id']!=own['id']: raise HTTPException(403,'No puedes adjuntar archivos a otro estudiante')
        elif user['role']=='instructor' and not row(conn,'SELECT id FROM course_offerings WHERE course_id=? AND instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(a['course_id'],user['id'])):
            raise HTTPException(403,'Evaluación fuera de tus cursos')
        count=conn.execute('SELECT COUNT(*) FROM assessment_files WHERE attempt_id=?',(attempt_id,)).fetchone()[0]
        if count>=5: raise HTTPException(409,'Se permiten como máximo cinco archivos por intento')
        digest=hashlib.sha256(payload).hexdigest();ident=uid();stored=f'{ident}{ext}'
        target=DATA_DIR/'assessment-files';target.mkdir(parents=True,exist_ok=True);(target/stored).write_bytes(payload)
        conn.execute('INSERT INTO assessment_files VALUES(?,?,?,?,?,?,?,?,?,?,?)',(ident,user['organization_id'],assessment_id,attempt_id,attempt['student_id'],original,stored,allowed[ext],len(payload),digest,now_iso()))
        audit(conn,user['organization_id'],user['id'],'assessment.file.uploaded','assessment_files',ident);conn.commit()
        return {'id':ident,'original_name':original,'size_bytes':len(payload),'sha256':digest,'status':'stored-local-demo'}
    finally: conn.close()

@app.get(API+'/assessments/{assessment_id}/attempts/{attempt_id}/files')
def list_attempt_files(assessment_id:str,attempt_id:str,user=Depends(get_current_user)):
    conn=connect()
    try:
        a=row(conn,'SELECT * FROM assessments WHERE id=? AND organization_id=?',(assessment_id,user['organization_id']))
        attempt=row(conn,'SELECT * FROM assessment_attempts WHERE id=? AND assessment_id=?',(attempt_id,assessment_id))
        if not a or not attempt: raise HTTPException(404,'Intento no encontrado')
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own or own['id']!=attempt['student_id']: raise HTTPException(403,'No tienes acceso a este intento')
        elif user['role']=='instructor' and not row(conn,'SELECT id FROM course_offerings WHERE course_id=? AND instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(a['course_id'],user['id'])):
            raise HTTPException(403,'Evaluación fuera de tus cursos')
        return {'items':rows(conn,'SELECT id,original_name,mime_type,size_bytes,checksum,uploaded_at FROM assessment_files WHERE attempt_id=? ORDER BY uploaded_at',(attempt_id,))}
    finally: conn.close()

@app.get(API+'/assessments/files/{file_id}')
def download_attempt_file(file_id:str,user=Depends(get_current_user)):
    conn=connect()
    try:
        f=row(conn,'SELECT * FROM assessment_files WHERE id=? AND organization_id=?',(file_id,user['organization_id']))
        if not f: raise HTTPException(404,'Archivo no encontrado')
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own or own['id']!=f['student_id']: raise HTTPException(403,'No puedes descargar este archivo')
        elif user['role']=='instructor' and not row(conn,'SELECT id FROM assessments a JOIN course_offerings o ON o.course_id=a.course_id JOIN instructors i ON i.id=o.instructor_id WHERE a.id=? AND i.user_id=?',(f['assessment_id'],user['id'])):
            raise HTTPException(403,'Archivo fuera de tus cursos')
    finally: conn.close()
    path=DATA_DIR/'assessment-files'/f['stored_name']
    if not path.is_file(): raise HTTPException(410,'El archivo local ya no está disponible')
    return FileResponse(path,media_type=f['mime_type'],filename=f['original_name'])

@app.get(API+'/certificates')
def get_certificates(user=Depends(get_current_user)):
    if user['role']!='student': require_permission(user,'certificates:read')
    conn=connect()
    try:
        sql='SELECT ct.*,s.name student,c.title course FROM certificates ct JOIN students s ON s.id=ct.student_id JOIN courses c ON c.id=ct.course_id WHERE ct.organization_id=?';p=[user['organization_id']]
        if user['role']=='student':
            s=student_for_user(conn,user)
            if not s:return {'items':[]}
            sql+=' AND ct.student_id=?';p.append(s['id'])
        return {'items':rows(conn,sql+' ORDER BY ct.issued_at DESC',p)}
    finally:conn.close()
@app.post(API+'/certificates/issue',status_code=201)
def issue_certificate(data:dict,user=Depends(require_roles('admin','coordinator','superadmin'))):
    conn=connect()
    try:
        sid=data.get('student_id');cid=data.get('course_id')
        ensure_student_scope(conn,user,sid)
        if not row(conn,'SELECT id FROM courses WHERE id=? AND organization_id=?',(cid,user['organization_id'])):raise HTTPException(422,'Curso no válido')
        completed=conn.execute("SELECT COUNT(*) FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.course_id=? AND e.progress>=100",(sid,cid)).fetchone()[0]
        override=bool(data.get('force_demo',False))
        if not completed and not override:raise HTTPException(409,'El estudiante aún no cumple la finalización. Usa force_demo solo para probar la emisión.')
        folio=f'EDU-{datetime.now().year}-{secrets.token_hex(4).upper()}';code='VER-'+secrets.token_hex(8).upper();ident=uid()
        conn.execute('INSERT INTO certificates VALUES(?,?,?,?,?,?,?,?,?)',(ident,user['organization_id'],sid,cid,folio,code,now_iso(),'issued','v1.0'))
        audit(conn,user['organization_id'],user['id'],'certificate.issued','certificates',ident);conn.commit();return {'item':row(conn,'SELECT * FROM certificates WHERE id=?',(ident,))}
    finally:conn.close()
@app.get(API+'/certificates/verify/{code}')
def verify_certificate(code:str):
    conn=connect()
    try:
        cert=row(conn,"SELECT ct.folio,ct.issued_at,ct.status,s.name student,c.title course,o.name organization FROM certificates ct JOIN students s ON s.id=ct.student_id JOIN courses c ON c.id=ct.course_id JOIN organizations o ON o.id=ct.organization_id WHERE ct.verification_code=?",(code,))
        if not cert:raise HTTPException(404,'Código de verificación no encontrado')
        return {'valid':cert['status']=='issued','certificate':cert}
    finally:conn.close()
@app.get(API+'/certificates/{certificate_id}/pdf')
def certificate_pdf(certificate_id:str,user=Depends(get_current_user)):
    conn=connect()
    try:
        cert=row(conn,'SELECT ct.*,s.name student,c.title course,o.name organization FROM certificates ct JOIN students s ON s.id=ct.student_id JOIN courses c ON c.id=ct.course_id JOIN organizations o ON o.id=ct.organization_id WHERE ct.id=? AND ct.organization_id=?',(certificate_id,user['organization_id']))
        if not cert:raise HTTPException(404,'Certificado no encontrado')
        if user['role']=='student':
            s=student_for_user(conn,user)
            if not s or s['id']!=cert['student_id']:raise HTTPException(403,'No puedes descargar este certificado')
    finally:conn.close()
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
        from reportlab.lib.colors import HexColor
        from reportlab.lib.units import mm
        from reportlab.graphics.barcode import qr
        from reportlab.graphics.shapes import Drawing
        from reportlab.graphics import renderPDF
        target=DATA_DIR/'certificates';target.mkdir(exist_ok=True);out=target/f'{certificate_id}.pdf'
        c=canvas.Canvas(str(out),pagesize=A4);w,h=A4
        c.setFillColor(HexColor('#071a33'));c.rect(0,h-42*mm,w,42*mm,fill=1,stroke=0)
        c.setFillColor(HexColor('#ffffff'));c.setFont('Helvetica-Bold',22);c.drawCentredString(w/2,h-25*mm,'EDUMASTER.AI')
        c.setFillColor(HexColor('#087fe5'));c.setFont('Helvetica-Bold',18);c.drawCentredString(w/2,h-76*mm,'CERTIFICADO DE FINALIZACIÓN')
        c.setFillColor(HexColor('#25364b'));c.setFont('Helvetica',12);c.drawCentredString(w/2,h-96*mm,'Se certifica que')
        c.setFont('Helvetica-Bold',22);c.drawCentredString(w/2,h-112*mm,cert['student'])
        c.setFont('Helvetica',12);c.drawCentredString(w/2,h-130*mm,'ha completado satisfactoriamente el curso')
        c.setFont('Helvetica-Bold',16);c.drawCentredString(w/2,h-145*mm,cert['course'])
        c.setFont('Helvetica',10);c.drawCentredString(w/2,h-165*mm,f"Folio: {cert['folio']} | Emitido: {cert['issued_at'][:10]}")
        qr_widget=qr.QrCodeWidget(f"EduMaster Verify: {cert['verification_code']}");bounds=qr_widget.getBounds();d=Drawing(30*mm,30*mm,transform=[30*mm/(bounds[2]-bounds[0]),0,0,30*mm/(bounds[3]-bounds[1]),0,0]);d.add(qr_widget);renderPDF.draw(d,c,w/2-15*mm,35*mm)
        c.setFont('Helvetica',8);c.drawCentredString(w/2,27*mm,f"Verificación: {cert['verification_code']}");c.save()
        audit_action(user,'certificate.downloaded','certificates',certificate_id)
        return FileResponse(out,media_type='application/pdf',filename=f"{cert['folio']}.pdf")
    except ImportError:raise HTTPException(503,'Instala reportlab para generar el PDF del certificado.')

@app.get(API+'/community/posts')
def community_posts(user=Depends(get_current_user)):
    conn=connect()
    try:
        sql='SELECT p.*,u.full_name author,c.title course,(SELECT COUNT(*) FROM community_comments cm WHERE cm.post_id=p.id AND cm.status="published") replies FROM community_posts p JOIN users u ON u.id=p.author_id LEFT JOIN courses c ON c.id=p.course_id WHERE p.organization_id=?';p=[user['organization_id']]
        if user['role'] not in ['admin','superadmin','coordinator','auditor']:sql+=" AND p.status='published'"
        return {'items':rows(conn,sql+' ORDER BY p.created_at DESC',p)}
    finally:conn.close()
@app.post(API+'/community/posts',status_code=201)
def create_post(data:dict,user=Depends(get_current_user)):
    require_permission(user,'community:write')
    title=str(data.get('title','')).strip();body=str(data.get('body','')).strip()
    if len(title)<4 or len(body)<8:raise HTTPException(422,'El título y el mensaje son obligatorios')
    conn=connect()
    try:
        if data.get('course_id'):
            if not row(conn,'SELECT id FROM courses WHERE id=? AND organization_id=?',(data.get('course_id'),user['organization_id'])): raise HTTPException(422,'Curso no válido')
            if user['role']=='student':
                own=student_for_user(conn,user)
                if not own or not row(conn,'SELECT e.id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.course_id=?',(own['id'],data.get('course_id'))): raise HTTPException(403,'No estás matriculado en este espacio de curso')
        ident=uid();conn.execute('INSERT INTO community_posts VALUES(?,?,?,?,?,?,?,?,?)',(ident,user['organization_id'],user['id'],data.get('course_id'),title,body,'published',now_iso(),now_iso()))
        audit(conn,user['organization_id'],user['id'],'community.post.created','community_posts',ident);conn.commit();return {'item':row(conn,'SELECT * FROM community_posts WHERE id=?',(ident,))}
    finally:conn.close()
@app.get(API+'/community/posts/{post_id}/comments')
def get_comments(post_id:str,user=Depends(get_current_user)):
    conn=connect()
    try:return {'items':rows(conn,'SELECT cm.*,u.full_name author FROM community_comments cm JOIN users u ON u.id=cm.author_id WHERE cm.post_id=? AND cm.status="published" ORDER BY cm.created_at',(post_id,))}
    finally:conn.close()
@app.post(API+'/community/posts/{post_id}/comments',status_code=201)
def comment_post(post_id:str,data:dict,user=Depends(get_current_user)):
    require_permission(user,'community:write')
    body=str(data.get('body','')).strip()
    if len(body)<2:raise HTTPException(422,'El comentario no puede estar vacío')
    conn=connect()
    try:
        if not row(conn,'SELECT id FROM community_posts WHERE id=? AND organization_id=? AND status="published"',(post_id,user['organization_id'])):raise HTTPException(404,'Publicación no disponible')
        ident=uid();conn.execute('INSERT INTO community_comments VALUES(?,?,?,?,?,?)',(ident,post_id,user['id'],body,'published',now_iso()));conn.commit();return {'id':ident,'created':True}
    finally:conn.close()
@app.post(API+'/community/posts/{post_id}/report')
def report_post(post_id:str,data:dict,user=Depends(get_current_user)):
    conn=connect()
    try:
        if not row(conn,'SELECT id FROM community_posts WHERE id=? AND organization_id=?',(post_id,user['organization_id'])):raise HTTPException(404,'Publicación no encontrada')
        conn.execute('INSERT INTO community_reports VALUES(?,?,?,?,?,?)',(uid(),post_id,user['id'],str(data.get('reason','Contenido reportado')),'open',now_iso()));conn.commit();return {'reported':True}
    finally:conn.close()
@app.get(API+'/community/reports')
def list_reports(user=Depends(require_roles('admin','coordinator','superadmin','auditor'))):
    conn=connect()
    try:return {'items':rows(conn,'SELECT r.*,p.title,u.full_name reporter FROM community_reports r JOIN community_posts p ON p.id=r.post_id JOIN users u ON u.id=r.reporter_id WHERE p.organization_id=? ORDER BY r.created_at DESC',(user['organization_id'],))}
    finally:conn.close()
@app.patch(API+'/community/posts/{post_id}/moderate')
def moderate_post(post_id:str,data:dict,user=Depends(require_roles('admin','coordinator','superadmin'))):
    status_value=data.get('status')
    if status_value not in ['published','hidden','removed']:raise HTTPException(422,'Estado de moderación no válido')
    conn=connect()
    try:
        conn.execute('UPDATE community_posts SET status=?,updated_at=? WHERE id=? AND organization_id=?',(status_value,now_iso(),post_id,user['organization_id']))
        audit(conn,user['organization_id'],user['id'],'community.moderated','community_posts',post_id);conn.commit();return {'status':status_value}
    finally:conn.close()

@app.get(API+'/skills')
def get_skills(user=Depends(get_current_user)):
    if user['role']!='student': require_permission(user,'skills:read')
    conn=connect()
    try:
        if user['role']=='student':
            own=student_for_user(conn,user)
            return {'items':rows(conn,'''SELECT sk.*,COUNT(ev.id) evidence_count,ROUND(AVG(ev.score),3) observed_score FROM skills sk LEFT JOIN skill_evidence ev ON ev.skill_id=sk.id AND ev.student_id=? WHERE sk.organization_id=? GROUP BY sk.id ORDER BY sk.name''',(own['id'] if own else '',user['organization_id']))}
        return {'items':rows(conn,'SELECT sk.*,COUNT(ev.id) evidence_count,ROUND(AVG(ev.score),3) observed_score FROM skills sk LEFT JOIN skill_evidence ev ON ev.skill_id=sk.id WHERE sk.organization_id=? GROUP BY sk.id ORDER BY sk.name',(user['organization_id'],))}
    finally:conn.close()
@app.get(API+'/analytics/skill-mastery')
def skill_mastery(student_id:str|None=None,user=Depends(get_current_user)):
    if user['role']!='student': require_permission(user,'skills:read')
    conn=connect()
    try:
        sql='SELECT sk.id,sk.name,COUNT(ev.id) evidences,ROUND(AVG(ev.score),3) observed_score,MAX(ev.observed_at) last_evidence FROM skills sk LEFT JOIN skill_evidence ev ON ev.skill_id=sk.id AND ev.organization_id=sk.organization_id WHERE sk.organization_id=?';p=[user['organization_id']]
        if student_id:
            ensure_student_scope(conn,user,student_id);sql+=' AND ev.student_id=?';p.append(student_id)
        elif user['role']=='instructor':
            sql+=' AND ev.student_id IN (SELECT e.student_id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?))';p.append(user['id'])
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own:return {'items':[],'levels':['Principiante','Elemental','Intermedio','Avanzado','Experto']}
            if not student_id: sql+=' AND ev.student_id=?';p.append(own['id'])
        return {'items':rows(conn,sql+' GROUP BY sk.id ORDER BY sk.name',p),'levels':['Principiante','Elemental','Intermedio','Avanzado','Experto'],'source':'evidencia DEMO; niveles estimados no certificados'}
    finally:conn.close()
@app.get(API+'/analytics/progress')
def analytics_progress(user=Depends(get_current_user)):
    if user['role']!='student': require_permission(user,'analytics:read')
    conn=connect()
    try:
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own:return {'items':[]}
            sql='''SELECT c.title course,COUNT(e.id) enrollments,ROUND(AVG(e.progress),1) average_progress,SUM(CASE WHEN e.progress>=100 THEN 1 ELSE 0 END) completed FROM courses c JOIN course_offerings o ON o.course_id=c.id JOIN enrollments e ON e.offering_id=o.id WHERE e.student_id=? GROUP BY c.id ORDER BY average_progress DESC'''
            return {'items':rows(conn,sql,(own['id'],))}
        if user['role']=='instructor':
            return {'items':rows(conn,'''SELECT c.title course,COUNT(e.id) enrollments,ROUND(AVG(e.progress),1) average_progress,SUM(CASE WHEN e.progress>=100 THEN 1 ELSE 0 END) completed FROM courses c LEFT JOIN course_offerings o ON o.course_id=c.id LEFT JOIN enrollments e ON e.offering_id=o.id WHERE c.organization_id=? AND c.instructor_id IN (SELECT id FROM instructors WHERE user_id=?) GROUP BY c.id ORDER BY average_progress DESC''',(user['organization_id'],user['id']))}
        return {'items':rows(conn,'''SELECT c.title course,COUNT(e.id) enrollments,ROUND(AVG(e.progress),1) average_progress,SUM(CASE WHEN e.progress>=100 THEN 1 ELSE 0 END) completed FROM courses c LEFT JOIN course_offerings o ON o.course_id=c.id LEFT JOIN enrollments e ON e.offering_id=o.id WHERE c.organization_id=? GROUP BY c.id ORDER BY average_progress DESC''',(user['organization_id'],))}
    finally:conn.close()
@app.get(API+'/analytics/export.csv')
def export_analytics(user=Depends(get_current_user)):
    require_permission(user,'analytics:read');conn=connect()
    try:
        sql='SELECT s.external_code,s.name,s.program,s.city,e.progress,c.title course FROM students s JOIN enrollments e ON e.student_id=s.id JOIN course_offerings o ON o.id=e.offering_id JOIN courses c ON c.id=o.course_id WHERE s.organization_id=?';params=[user['organization_id']]
        if user['role']=='instructor':sql+=' AND o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?)';params.append(user['id'])
        data=rows(conn,sql,params)
    finally:conn.close()
    from io import StringIO
    buf=StringIO();w=csv.DictWriter(buf,fieldnames=list(data[0].keys()) if data else ['sin_datos']);w.writeheader();w.writerows(data)
    audit_action(user,'analytics.exported','analytics',None)
    return StreamingResponse(iter([buf.getvalue()]),media_type='text/csv',headers={'Content-Disposition':'attachment; filename=edumaster-analytics-demo.csv'})

@app.get(API+'/analytics/export.xlsx')
def export_analytics_xlsx(user=Depends(get_current_user)):
    require_permission(user,'analytics:read')
    conn=connect()
    try:
        sql='SELECT s.external_code,s.name,s.program,s.city,e.progress,c.title course FROM students s JOIN enrollments e ON e.student_id=s.id JOIN course_offerings o ON o.id=e.offering_id JOIN courses c ON c.id=o.course_id WHERE s.organization_id=?';params=[user['organization_id']]
        if user['role']=='instructor':sql+=' AND o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?)';params.append(user['id'])
        data=rows(conn,sql,params)
    finally:conn.close()
    from io import BytesIO
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    wb=Workbook();ws=wb.active;ws.title='Analitica DEMO'
    headers=list(data[0].keys()) if data else ['sin_datos']
    ws.append(headers)
    for item in data: ws.append([item.get(k) for k in headers])
    for cell in ws[1]:
        cell.font=Font(bold=True,color='FFFFFF');cell.fill=PatternFill('solid',fgColor='17365D');cell.alignment=Alignment(horizontal='center')
    ws.freeze_panes='A2';ws.auto_filter.ref=ws.dimensions
    for column in ws.columns:
        letter=get_column_letter(column[0].column);width=min(42,max(14,max((len(str(c.value or '')) for c in column),default=10)+2));ws.column_dimensions[letter].width=width
    buf=BytesIO();wb.save(buf);buf.seek(0)
    audit_action(user,'analytics.exported.xlsx','analytics',None)
    return StreamingResponse(buf,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename=edumaster-analytics-demo.xlsx'})

@app.get(API+'/analytics/export.pdf')
def export_analytics_pdf(user=Depends(get_current_user)):
    require_permission(user,'analytics:read')
    conn=connect()
    try:
        sql='SELECT s.external_code,s.name,s.program,s.city,e.progress,c.title course FROM students s JOIN enrollments e ON e.student_id=s.id JOIN course_offerings o ON o.id=e.offering_id JOIN courses c ON c.id=o.course_id WHERE s.organization_id=?';params=[user['organization_id']]
        if user['role']=='instructor':sql+=' AND o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?)';params.append(user['id'])
        data=rows(conn,sql,params)
    finally:conn.close()
    from io import BytesIO
    from xml.sax.saxutils import escape
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    buf=BytesIO();doc=SimpleDocTemplate(buf,pagesize=landscape(A4),rightMargin=12*mm,leftMargin=12*mm,topMargin=12*mm,bottomMargin=12*mm)
    styles=getSampleStyleSheet();title=ParagraphStyle('EduTitle',parent=styles['Title'],alignment=TA_CENTER,textColor=colors.HexColor('#17365D'))
    story=[Paragraph('EduMaster.ai · Reporte de analítica educativa',title),Paragraph('Datos DEMO · Exportación generada '+escape(now_iso()),styles['Normal']),Spacer(1,6*mm)]
    headers=list(data[0].keys()) if data else ['sin_datos'];table_data=[[Paragraph('<b>'+escape(str(h))+'</b>',styles['BodyText']) for h in headers]]
    for item in data:
        table_data.append([Paragraph(escape(str(item.get(h,'') if item.get(h) is not None else '')),styles['BodyText']) for h in headers])
    widths=[24*mm,44*mm,36*mm,24*mm,24*mm,52*mm] if len(headers)==6 else None
    tbl=Table(table_data,repeatRows=1,colWidths=widths)
    tbl.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#17365D')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),0.35,colors.HexColor('#CBD5E1')),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#F1F5F9')]),('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),5),('RIGHTPADDING',(0,0),(-1,-1),5),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
    story.append(tbl);doc.build(story);buf.seek(0)
    audit_action(user,'analytics.exported.pdf','analytics',None)
    return StreamingResponse(buf,media_type='application/pdf',headers={'Content-Disposition':'attachment; filename=edumaster-analytics-demo.pdf'})

@app.get(API+'/regions')
def regions(user=Depends(get_current_user)):
    require_permission(user,'analytics:read');conn=connect()
    try:
        sql='''WITH scoped_students AS (SELECT s.id,s.city FROM students s WHERE s.organization_id=?'''
        params=[user['organization_id']]
        if user['role']=='instructor':
            sql+=''' AND s.id IN (SELECT e.student_id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id JOIN instructors i ON i.id=o.instructor_id WHERE i.user_id=?)'''
            params.append(user['id'])
        sql+='''), scoped AS (SELECT ss.id,ss.city,e.progress,o.course_id FROM scoped_students ss LEFT JOIN enrollments e ON e.student_id=ss.id LEFT JOIN course_offerings o ON o.id=e.offering_id)
        SELECT x.city name,COUNT(DISTINCT x.id) students,ROUND(AVG(x.progress),1) completion,COUNT(DISTINCT x.course_id) courses,
        ROUND((SELECT SUM(ev.duration_seconds)/3600.0 FROM learning_events ev JOIN scoped_students z ON z.id=ev.student_id WHERE z.city=x.city),1) hours
        FROM scoped x GROUP BY x.city ORDER BY students DESC'''
        return {'items':rows(conn,sql,params),'privacy':'Agregado por ciudad y restringido a estudiantes visibles para el perfil; no contiene coordenadas individuales.'}
    finally:conn.close()

@app.get(API+'/recommendations')
def recommendations(user=Depends(get_current_user)):
    if user['role']!='student': require_permission(user,'recommendations:read')
    conn=connect()
    try:
        sql='SELECT r.*,s.name student FROM recommendations r JOIN students s ON s.id=r.student_id WHERE r.organization_id=?';p=[user['organization_id']]
        if user['role']=='student':
            s=student_for_user(conn,user)
            if not s:return {'items':[],'notice':'Sin perfil vinculado'}
            sql+=' AND r.student_id=?';p.append(s['id'])
        elif user['role']=='instructor':
            sql+=' AND r.student_id IN (SELECT e.student_id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?))';p.append(user['id'])
        data=rows(conn,sql+' ORDER BY CASE r.priority WHEN "high" THEN 0 WHEN "medium" THEN 1 ELSE 2 END,r.created_at DESC',p)
        for x in data:x['feedback']=rows(conn,'SELECT action,useful,comment,created_at FROM recommendation_feedback WHERE recommendation_id=?',(x['id'],))
        return {'items':data,'notice':'Las recomendaciones iniciales son reglas DEMO explicables, no inferencias de un modelo validado.'}
    finally:conn.close()
@app.post(API+'/recommendations/{recommendation_id}/feedback')
def recommendation_feedback(recommendation_id:str,data:FeedbackInput,user=Depends(get_current_user)):
    conn=connect()
    try:
        r=row(conn,'SELECT * FROM recommendations WHERE id=? AND organization_id=?',(recommendation_id,user['organization_id']))
        if not r:raise HTTPException(404,'Recomendación no encontrada')
        if user['role']=='student':
            s=student_for_user(conn,user)
            if not s or r['student_id']!=s['id']:raise HTTPException(403,'Solo puedes responder tus recomendaciones')
        conn.execute('INSERT INTO recommendation_feedback VALUES(?,?,?,?,?,?,?)',(uid(),recommendation_id,user['id'],data.action,1 if data.useful else 0 if data.useful is not None else None,data.comment,now_iso()))
        if data.action in ['accepted','dismissed','completed']:conn.execute('UPDATE recommendations SET status=? WHERE id=?',(data.action,recommendation_id))
        audit(conn,user['organization_id'],user['id'],'recommendation.feedback','recommendations',recommendation_id);conn.commit();return {'ok':True,'status':data.action}
    finally:conn.close()

@app.post(API+'/tutor/ask')
def tutor_ask(data:dict,user=Depends(get_current_user)):
    require_permission(user,'tutor:use');q=str(data.get('question','')).strip()
    if len(q)<2:raise HTTPException(422,'Escribe una pregunta')
    conn=connect()
    try:
        s=student_for_user(conn,user) if user['role']=='student' else None
        if s:
            stats=row(conn,'SELECT ROUND(AVG(progress),1) progress,COUNT(*) enrollments FROM enrollments WHERE student_id=?',(s['id'],)) or {}
            context=f"Tu avance promedio registrado es {stats.get('progress') or 0}% en {stats.get('enrollments') or 0} matrículas."
        else:context='La consulta se responde en modo de ayuda general; no se cargó un perfil individual.'
    finally:conn.close()
    ql=q.lower()
    if 'relu' in ql or 'activan' in ql or 'encienden' in ql or 'apag' in ql:
        answer='Paso 1: la neurona recibe valores de entrada. Paso 2: multiplica cada valor por su peso y suma los resultados más un sesgo. Paso 3: aplica ReLU, f(x)=max(0,x). Ejemplo: si la suma es 2.4, la salida es 2.4 y la neurona está activa; si la suma es -1.2, la salida es 0 y queda inactiva. No se activa una sola neurona de toda la red: muchas pueden activarse simultáneamente según los datos y los pesos aprendidos.'
    elif 'ruta' in ql or 'competencia' in ql or 'recomend' in ql:
        answer='La relación funciona así: 1) la ruta define objetivos, cursos, actividades, prerrequisitos y competencias; 2) el sistema registra evidencias como intentos, resultados, progreso y tiempo activo; 3) la red analiza variables académicas y, en la arquitectura propuesta, secuencias temporales; 4) sus salidas estiman finalización, dominio y riesgo, mientras una cabeza de ranking ordena recursos candidatos; 5) el recomendador aplica prerrequisitos y disponibilidad y sugiere el siguiente paso. Importante: la red neuronal no es la ruta de aprendizaje; ayuda a personalizarla. El docente conserva la decisión.'
    elif 'gru' in ql or 'transformer' in ql or 'temporal' in ql:
        answer='La rama temporal analiza eventos en orden (por ejemplo, sesiones, intentos y entregas durante varias semanas). La GRU procesa esa secuencia y resume cómo evoluciona la actividad del estudiante. El PDF recomienda GRU como primera opción; un Transformer Encoder se contempla si existe suficiente volumen de datos y validación. La rama temporal se combina con la rama tabular antes de producir las salidas.'
    elif 'sigmoid' in ql or 'softmax' in ql:
        answer='Sigmoid transforma una salida en un valor entre 0 y 1 y se usa para tareas binarias, como estimar finalización o riesgo. Softmax convierte varios valores en probabilidades que suman 1 y permite estimar una categoría, como uno de cinco niveles de dominio. Ejemplo: [0.05, 0.10, 0.60, 0.20, 0.05] indica que el nivel con mayor probabilidad es el tercero.'
    elif 'entrenamiento' in ql or 'inferencia' in ql or 'epoch' in ql or 'loss' in ql:
        answer='Entrenamiento: la red procesa ejemplos, calcula una pérdida (loss), compara la predicción con la etiqueta y ajusta los pesos mediante retropropagación y un optimizador. Una época (epoch) es una pasada completa por los datos de entrenamiento. Validación: mide el comportamiento con datos separados y ayuda a elegir el modelo. Inferencia: usa los pesos ya aprendidos para producir predicciones nuevas, sin actualizarlos.'
    elif 'neurona' in ql or 'red neuronal' in ql or 'machine learning' in ql:
        answer='La arquitectura del PDF se llama EduMaster Multi-Task Learning Network. Tiene una rama tabular para métricas académicas, una rama temporal GRU (primera opción) o Transformer, una fusión de ambas representaciones y cuatro cabezas: A) probabilidad de finalización (Sigmoid), B) dominio de competencias (Softmax ordinal o regresión), C) riesgo de desconexión (Sigmoid) y D) ranking de recursos/actividades. Las salidas apoyan decisiones educativas; no reemplazan al docente.'
    elif 'abandono' in ql or 'riesgo' in ql:
        answer='El riesgo de desconexión es una señal preventiva, no una sentencia. Puede considerar cambios en la actividad, entregas pendientes, progreso y tiempo desde el último evento. La salida debe explicarse, validarse por segmentos y revisarse por una persona. El PDF prohíbe usarla para sancionar o excluir automáticamente.'
    elif 'dataset' in ql or 'datos' in ql or 'fuga' in ql:
        answer='Primero define qué representa cada fila y cuál es la variable objetivo. Después valida datos faltantes, duplicados y valores imposibles; documenta las variables; separa entrenamiento, validación y prueba; y versiona el dataset. En educación también debe respetarse el tiempo y evitar que eventos futuros se filtren a una predicción del pasado. Los datos DEMO sintéticos sirven para probar el pipeline, no para demostrar precisión institucional.'
    elif 'estad' in ql or 'promedio' in ql or 'desviación' in ql:
        answer='Primero identifica la variable y la población. El promedio es la suma de valores válidos dividida entre su cantidad. La desviación estándar expresa cuánto se dispersan respecto al promedio. Revisa valores faltantes y atípicos, y acompaña el promedio con el tamaño de muestra.'
    elif 'python' in ql:
        answer='Para resolver un ejercicio de Python: 1) identifica la entrada; 2) define la salida esperada; 3) separa el problema en pasos o funciones; 4) prueba con un caso pequeño; 5) revisa tipos de datos y casos límite. Si compartes el ejercicio, lo desarrollamos paso a paso.'
    elif 'sql' in ql or 'base de datos' in ql or 'join' in ql:
        answer='Construye la consulta por partes: FROM/JOIN define las relaciones, WHERE filtra filas, GROUP BY agrupa y HAVING filtra agregados. Antes de sumar o contar, comprueba que un JOIN uno-a-muchos no multiplique registros.'
    elif 'evaluación' in ql or 'examen' in ql:
        answer='Lee primero las instrucciones y la rúbrica. Divide la evaluación en preguntas, identifica qué evidencia pide cada una y empieza por las que dominas. Después revisa las respuestas con los criterios. La nota oficial corresponde a la evaluación del curso, no a una predicción de IA.'
    else:
        answer='Vamos por partes. Dime el tema, qué parte no entiendes y qué has intentado. Puedo explicarlo con una definición sencilla, un ejemplo y una aplicación en EduMaster.ai. También puedes preguntar por rutas, competencias, redes neuronales, ReLU, GRU, Sigmoid, Softmax, entrenamiento, inferencia, Python, SQL o estadística.'
    return {'answer':answer,'context':context,'mode':'tutor-reglas-demo','notice':'Tutor pedagógico local basado en reglas temáticas y contexto autorizado. No es un LLM generativo ni sustituye al docente.','next_step':'Puedes pedirme un ejemplo numérico, una explicación más sencilla o un ejercicio para practicar.'}

@app.get(API+'/events')
def event_feed(event_type:str|None=None,limit:int=100,user=Depends(get_current_user)):
    if user['role']!='student': require_permission(user,'events:read')
    conn=connect()
    try:
        sql='SELECT e.*,s.name student,c.title course FROM learning_events e LEFT JOIN students s ON s.id=e.student_id LEFT JOIN courses c ON c.id=e.course_id WHERE e.organization_id=?';p=[user['organization_id']]
        if user['role']=='student':
            s=student_for_user(conn,user)
            if not s:return {'items':[]}
            sql+=' AND e.student_id=?';p.append(s['id'])
        elif user['role']=='instructor':
            sql+=' AND e.course_id IN (SELECT course_id FROM course_offerings WHERE instructor_id IN (SELECT id FROM instructors WHERE user_id=?))';p.append(user['id'])
        if event_type:sql+=' AND e.event_type=?';p.append(event_type)
        return {'items':rows(conn,sql+' ORDER BY e.occurred_at DESC LIMIT ?',(*p,max(1,min(limit,500))))}
    finally:conn.close()
@app.post(API+'/events',status_code=201)
def ingest_event(data:EventInput,request:Request,user=Depends(get_current_user)):
    conn=connect()
    try:
        sid=data.student_id
        if user['role']=='student':
            s=student_for_user(conn,user)
            if not s:raise HTTPException(403,'Perfil de estudiante no vinculado')
            sid=s['id']
            if data.course_id and not row(conn,"SELECT e.id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.course_id=? AND e.status IN ('active','completed')",(sid,data.course_id)):
                raise HTTPException(403,'No estás matriculado en este curso')
        elif sid:ensure_student_scope(conn,user,sid)
        event_id=data.event_id or uid()
        existing=row(conn,'SELECT event_id FROM learning_events WHERE event_id=?',(event_id,))
        if existing:return {'event_id':event_id,'duplicate':True,'accepted':False}
        if data.course_id and not row(conn,'SELECT id FROM courses WHERE id=? AND organization_id=?',(data.course_id,user['organization_id'])):raise HTTPException(422,'Curso no válido')
        if user['role']=='instructor' and data.course_id and not row(conn,'SELECT id FROM course_offerings WHERE course_id=? AND instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(data.course_id,user['id'])):
            raise HTTPException(403,'No impartes este curso')
        if user['role']=='instructor' and sid and data.course_id and not row(conn,'SELECT id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.course_id=? AND o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(sid,data.course_id,user['id'])):
            raise HTTPException(403,'El estudiante no pertenece a tu curso asignado')
        at=data.occurred_at or now_iso()
        conn.execute('INSERT INTO learning_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(event_id,user['organization_id'],user['id'],sid,data.course_id,data.activity_id,data.event_type,at,data.duration_seconds,json.dumps(data.payload),data.schema_version,data.correlation_id or str(uuid.uuid4()),'web'))
        # Client telemetry never changes official progress. Only the server-validated
        # completion endpoint updates lesson progress transactionally.
        if user['role'] not in ['student']:
            # Domain event may create user notifications for institutional operators.
            for target in rows(conn,'SELECT id FROM users WHERE organization_id=? AND role IN ("admin","coordinator")',(user['organization_id'],))[:4]:
                conn.execute('INSERT INTO notifications VALUES(?,?,?,?,?,?,?,?)',(uid(),user['organization_id'],target['id'],'learning_event','Nuevo evento de aprendizaje',data.event_type,None,now_iso()))
        audit(conn,user['organization_id'],user['id'],'learning_event.ingested','learning_events',event_id);conn.commit()
        result={'event_id':event_id,'event_type':data.event_type,'occurred_at':at,'accepted':True,'organization_id':user['organization_id'],'student_id':sid,'course_id':data.course_id,'actor_id':user['id']};publish_event(result);return result
    finally:conn.close()

@app.get(API+'/notifications')
def notifications(unread_only:bool=False,user=Depends(get_current_user)):
    conn=connect()
    try:
        sql='SELECT * FROM notifications WHERE organization_id=? AND user_id=?';p=[user['organization_id'],user['id']]
        if unread_only:sql+=' AND read_at IS NULL'
        return {'items':rows(conn,sql+' ORDER BY created_at DESC LIMIT 200',p),'unread':conn.execute('SELECT COUNT(*) FROM notifications WHERE user_id=? AND read_at IS NULL',(user['id'],)).fetchone()[0]}
    finally:conn.close()
@app.post(API+'/notifications/{notification_id}/read')
def mark_notification_read(notification_id:str,user=Depends(get_current_user)):
    conn=connect()
    try:
        conn.execute('UPDATE notifications SET read_at=? WHERE id=? AND user_id=? AND organization_id=?',(now_iso(),notification_id,user['id'],user['organization_id']))
        if conn.execute('SELECT changes()').fetchone()[0]==0: raise HTTPException(404,'Notificación no encontrada')
        conn.commit();return {'ok':True}
    finally:conn.close()
@app.post(API+'/notifications/read-all')
def mark_all_read(user=Depends(get_current_user)):
    conn=connect()
    try:conn.execute('UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL',(now_iso(),user['id']));conn.commit();return {'ok':True}
    finally:conn.close()

@app.get(API+'/admin/users')
def admin_users(user=Depends(require_roles('admin','superadmin','auditor'))):
    conn=connect()
    try:return {'items':rows(conn,'SELECT id,email,full_name,role,status,created_at,last_login_at FROM users WHERE organization_id=? ORDER BY role,email',(user['organization_id'],)),'roles':[{'code':k,'name':v} for k,v in ROLE_LABELS.items()]}
    finally:conn.close()
@app.post(API+'/admin/users',status_code=201)
def create_user(data:dict,request:Request,user=Depends(require_roles('admin','superadmin'))):
    email=str(data.get('email','')).strip().lower();name=str(data.get('full_name','')).strip();role=data.get('role','student');password=str(data.get('password',''))
    if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$',email) or len(name)<2 or role not in ROLE_LABELS or len(password)<10:raise HTTPException(422,'Correo, nombre, rol o contraseña no válidos (mínimo 10 caracteres)')
    if user['role']=='admin' and role in ['superadmin','admin']:raise HTTPException(403,'Solo el superadministrador puede crear administradores')
    conn=connect()
    try:
        ident=uid()
        try:conn.execute('INSERT INTO users(id,organization_id,email,full_name,password_hash,role,status,created_at,must_change_password) VALUES(?,?,?,?,?,?,?,?,1)',(ident,user['organization_id'],email,name,hash_password(password),role,'active',now_iso()))
        except Exception as ex:raise HTTPException(409,'El correo ya está registrado') from ex
        profile=None
        if role=='student':
            sid=uid();conn.execute('INSERT INTO students VALUES(?,?,?,?,?,?,?,?,?,?)',(sid,user['organization_id'],ident,'EST-'+uuid.uuid4().hex[:8].upper(),name,email,str(data.get('program','Programa institucional')),str(data.get('city','Lima')),'active',now_iso()));profile={'student_id':sid}
        elif role=='instructor':
            iid=uid();conn.execute('INSERT INTO instructors VALUES(?,?,?,?,?,?)',(iid,user['organization_id'],ident,'DOC-'+uuid.uuid4().hex[:8].upper(),name,str(data.get('specialty','General'))));profile={'instructor_id':iid}
        audit(conn,user['organization_id'],user['id'],'user.created','users',ident);conn.commit();return {'item':{'id':ident,'email':email,'full_name':name,'role':role,**(profile or {})},'account':{'email':email,'temporary_password':password,'must_change_password':True}}

    finally:conn.close()
@app.patch(API+'/admin/users/{user_id}')
def update_user(user_id:str,data:dict,user=Depends(require_roles('admin','superadmin'))):
    role=data.get('role');status_value=data.get('status')
    if role and role not in ROLE_LABELS:raise HTTPException(422,'Rol desconocido')
    if user['role']=='admin' and role in ['admin','superadmin']:raise HTTPException(403,'No puedes asignar ese rol')
    conn=connect()
    try:
        target=row(conn,'SELECT * FROM users WHERE id=? AND organization_id=?',(user_id,user['organization_id']))
        if not target:raise HTTPException(404,'Usuario no encontrado')
        if target['role']=='superadmin' and user['role']!='superadmin':raise HTTPException(403,'No puedes modificar al superadministrador')
        if role:conn.execute('UPDATE users SET role=? WHERE id=?',(role,user_id))
        if status_value in ['active','inactive']:conn.execute('UPDATE users SET status=? WHERE id=?',(status_value,user_id))
        audit(conn,user['organization_id'],user['id'],'user.updated','users',user_id);conn.commit();return {'ok':True}
    finally:conn.close()
@app.post(API+'/admin/users/{user_id}/reset-password')
def admin_reset_password(user_id:str,data:dict,user=Depends(require_roles('admin','superadmin'))):
    password=str(data.get('temporary_password',''))
    if len(password)<12: raise HTTPException(422,'La contraseña temporal debe tener al menos 12 caracteres')
    conn=connect()
    try:
        target=row(conn,'SELECT id,role FROM users WHERE id=? AND organization_id=?',(user_id,user['organization_id']))
        if not target: raise HTTPException(404,'Usuario no encontrado')
        if user['role']=='admin' and target['role'] in ['admin','superadmin']: raise HTTPException(403,'No puedes restablecer esa cuenta')
        conn.execute('UPDATE users SET password_hash=?,must_change_password=1 WHERE id=?',(hash_password(password),user_id))
        audit(conn,user['organization_id'],user['id'],'user.password.reset','users',user_id);conn.commit()
        return {'ok':True,'must_change_password':True,'message':'Contraseña temporal asignada. El usuario deberá cambiarla.'}
    finally:conn.close()

@app.get(API+'/admin/settings')
def get_settings(user=Depends(require_roles('admin','superadmin','coordinator','auditor'))):
    conn=connect()
    try:return row(conn,'SELECT settings_json FROM org_settings WHERE organization_id=?',(user['organization_id'],)) or {'settings_json':'{}'}
    finally:conn.close()
@app.put(API+'/admin/settings')
def update_settings(data:dict,user=Depends(require_roles('admin','superadmin'))):
    conn=connect()
    try:
        conn.execute('UPDATE org_settings SET settings_json=?,updated_at=? WHERE organization_id=?',(json.dumps(data),now_iso(),user['organization_id']));audit(conn,user['organization_id'],user['id'],'organization.settings.updated','org_settings',user['organization_id']);conn.commit();return {'settings':data}
    finally:conn.close()

@app.get(API+'/audit-logs')
def get_audit_logs(limit:int=200,user=Depends(require_roles('admin','superadmin','auditor','analyst','ml_engineer'))):
    conn=connect()
    try:return {'items':rows(conn,'SELECT a.*,u.full_name actor FROM audit_logs a LEFT JOIN users u ON u.id=a.actor_id WHERE a.organization_id=? ORDER BY a.occurred_at DESC LIMIT ?',(user['organization_id'],max(1,min(limit,500))))}
    finally:conn.close()
@app.get(API+'/audit-logs/verify-chain')
def verify_audit_chain(user=Depends(require_roles('admin','superadmin','auditor'))):
    conn=connect()
    try:
        all_rows=rows(conn,'SELECT * FROM audit_logs WHERE organization_id=? ORDER BY occurred_at',(user['organization_id'],));prev='GENESIS';valid=True
        for r in all_rows:
            payload={'id':r['id'],'organization_id':r['organization_id'],'actor_id':r['actor_id'],'action':r['action'],'resource':r['resource'],'resource_id':r['resource_id'],'result':r['result'],'ip_address':r['ip_address'],'occurred_at':r['occurred_at'],'previous_hash':prev}
            check=hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            if r['previous_hash']!=prev or r['entry_hash']!=check:valid=False;break
            prev=r['entry_hash']
        return {'valid':valid,'entries':len(all_rows),'method':'SHA-256 chained integrity; not equivalent to immutable external WORM storage'}
    finally:conn.close()

TABULAR_FEATURES=['active_days_14d','sessions_14d','completion_ratio','assessment_mean','assessment_trend','late_submissions_30d','content_engagement','skill_evidence_score','days_since_last_activity']
SEQUENCE_FEATURES=[f'seq_{step}_{field}' for step in range(1,6) for field in ('event_code','duration_norm','days_ago_norm')]
FEATURES=TABULAR_FEATURES+SEQUENCE_FEATURES
def build_dataset_file(org_id):
    import numpy as np
    conn=connect()
    try:
        students=rows(conn,'SELECT * FROM students WHERE organization_id=?',(org_id,));out=[]
        for s in students:
            ev=rows(conn,'SELECT * FROM learning_events WHERE student_id=? ORDER BY occurred_at DESC',(s['id'],)); recent=ev[:100]
            now=datetime.now(timezone.utc);dates=set()
            for e in recent:
                try:
                    dt=datetime.fromisoformat(e['occurred_at'].replace('Z','+00:00'))
                    if (now-dt).days<=14:dates.add(dt.date().isoformat())
                except:pass
            sessions=len({e['correlation_id'] for e in recent if e['event_type']=='login'})
            durations=[e['duration_seconds'] for e in recent]
            enroll=rows(conn,'SELECT progress FROM enrollments WHERE student_id=?',(s['id'],));completion=float(np.mean([e['progress'] for e in enroll])/100) if enroll else 0
            attempts=rows(conn,'SELECT score FROM assessment_attempts WHERE student_id=?',(s['id'],));assess=float(np.mean([a['score'] for a in attempts])/20) if attempts else .5
            evidence=rows(conn,'SELECT score FROM skill_evidence WHERE student_id=?',(s['id'],));skill=float(np.mean([e['score'] for e in evidence])) if evidence else .5
            last=recent[0]['occurred_at'] if recent else now.isoformat()
            try:days=(now-datetime.fromisoformat(last.replace('Z','+00:00'))).days
            except:days=10
            active=len(dates);sessions=max(sessions,1);late=sum(1 for a in attempts if float(a['score'])<10)
            engagement=min(1.0,float(np.mean(durations))/1800) if durations else .2
            trend=round(assess-.5,4)
            # Labels are synthetic targets for reproducible pipeline tests, never institutional outcomes.
            completion_target=int(completion>.62 and active>=4)
            dropout_target=int(days>24 or (completion<.25 and active<2))
            mastery=min(4,max(0,int(skill*5)))
            event_codes={'login':1,'lesson_view':2,'content_view':2,'assessment_attempt':3,'assignment_submit':4,'course_complete':5,'video_complete':6}
            sequence={}
            for step in range(1,6):
                event=recent[step-1] if len(recent)>=step else None
                if event:
                    try: event_days=max(0,(now-datetime.fromisoformat(event['occurred_at'].replace('Z','+00:00'))).days)
                    except: event_days=30
                    code=event_codes.get(str(event.get('event_type','')).lower(),7)
                    duration_norm=min(1.0,max(0.0,float(event.get('duration_seconds') or 0)/3600))
                    days_norm=min(1.0,event_days/30)
                else: code=0;duration_norm=0.0;days_norm=1.0
                sequence[f'seq_{step}_event_code']=code
                sequence[f'seq_{step}_duration_norm']=round(duration_norm,4)
                sequence[f'seq_{step}_days_ago_norm']=round(days_norm,4)
            # Etiqueta de recomendación sintética para probar la cuarta cabeza; no representa una recomendación institucional.
            recommendation_target=0 if mastery<=1 else (1 if completion<0.5 else (2 if dropout_target else 3))
            record={'student_key':s['external_code'],'active_days_14d':active,'sessions_14d':sessions,'completion_ratio':round(completion,4),'assessment_mean':round(assess,4),'assessment_trend':trend,'late_submissions_30d':late,'content_engagement':round(engagement,4),'skill_evidence_score':round(skill,4),'days_since_last_activity':days,'target_completion_30d':completion_target,'target_mastery_level':mastery,'target_dropout_risk':dropout_target,'target_recommendation':recommendation_target,'source':'synthetic-demo'}
            record.update(sequence);out.append(record)
        return out
    finally:conn.close()
@app.get(API+'/datasets')
def datasets(user=Depends(get_current_user)):
    require_permission(user,'datasets:read');conn=connect()
    try:return {'items':rows(conn,'SELECT * FROM datasets WHERE organization_id=? ORDER BY created_at DESC',(user['organization_id'],)),'feature_columns':FEATURES,'source_policy':'Dataset DEMO sintético; no usar para validar resultados educativos reales.'}
    finally:conn.close()
@app.post(API+'/datasets/build')
def create_dataset(user=Depends(require_roles('admin','analyst','ml_engineer','superadmin'))):
    data=build_dataset_file(user['organization_id']);target=DATA_DIR/'datasets';target.mkdir(exist_ok=True);version=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S');path=target/f'learning-features-{version}.csv'
    fields=list(data[0].keys()) if data else ['student_key']+FEATURES+['target_completion_30d','target_mastery_level','target_dropout_risk','target_recommendation','source']
    with path.open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(data)
    checksum=hashlib.sha256(path.read_bytes()).hexdigest();quality=100.0 if data and all(all(r.get(k) is not None for k in FEATURES) for r in data) else 60.0
    conn=connect()
    try:
        ident=uid();conn.execute('INSERT INTO datasets VALUES(?,?,?,?,?,?,?,?,?,?,?)',(ident,user['organization_id'],'learning-features',version,'features-v1',len(data),'learning-events+evidence-synthetic',checksum,quality,'approved-demo',now_iso()));audit(conn,user['organization_id'],user['id'],'dataset.built','datasets',ident);conn.commit()
        return {'item':row(conn,'SELECT * FROM datasets WHERE id=?',(ident,)),'path':str(path.relative_to(BASE_DIR)),'records':len(data),'columns':fields,'quality_checks':{'required_features_present':True,'null_feature_cells':0,'checksum':checksum,'source_labeled_demo':True}}
    finally:conn.close()
@app.get(API+'/datasets/{dataset_id}/download')
def download_dataset(dataset_id:str,user=Depends(get_current_user)):
    require_permission(user,'datasets:read');conn=connect()
    try:d=row(conn,'SELECT * FROM datasets WHERE id=? AND organization_id=?',(dataset_id,user['organization_id']))
    finally:conn.close()
    if not d:raise HTTPException(404,'Dataset no encontrado')
    path=DATA_DIR/'datasets'/f"learning-features-{d['version']}.csv"
    if not path.exists():
        # export snapshot for initial seed metadata too
        records=build_dataset_file(user['organization_id']);path.parent.mkdir(exist_ok=True);fields=list(records[0].keys())
        with path.open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(records)
    audit_action(user,'dataset.downloaded','datasets',dataset_id);return FileResponse(path,media_type='text/csv',filename=f"{d['name']}-{d['version']}.csv")

@app.get(API+'/ml/status')
def ml_status(user=Depends(get_current_user)):
    try:
        import torch
        framework=f'PyTorch {torch.__version__}'
        engine_installed=True
    except Exception:
        framework='PyTorch no instalado'
        engine_installed=False
    conn=connect()
    try:
        latest=row(conn,'SELECT * FROM model_versions WHERE organization_id=? ORDER BY created_at DESC LIMIT 1',(user['organization_id'],));return {'state':'ready_for_demo_training' if engine_installed else 'install_required','engine_installed':engine_installed,'framework':framework,'active_model':row(conn,'SELECT * FROM model_versions WHERE organization_id=? AND stage="production" ORDER BY created_at DESC LIMIT 1',(user['organization_id'],)),'latest_candidate':latest,'architecture':{'name':'EduMaster Multi-Task Learning Network','input_features':TABULAR_FEATURES,'sequence_features':SEQUENCE_FEATURES,'layers':[{'name':'Entrada tabular','neurons':9,'type':'variables normalizadas','description':'Actividad, progreso, evaluaciones y evidencias académicas'},{'name':'Rama densa','neurons':32,'type':'Linear + ReLU + Dropout','description':'Procesa las variables tabulares agregadas'},{'name':'Rama temporal GRU','neurons':16,'type':'GRU · secuencia de 5 eventos','description':'Orden, tipo, duración y antigüedad de eventos'},{'name':'Fusión compartida','neurons':32,'type':'Concatenación + Dense + LayerNorm + Dropout','description':'Combina la representación tabular y la temporal'},{'name':'Cabezas de salida','neurons':11,'type':'Finalización(1) + Dominio(5) + Riesgo(1) + Ranking(4)'}]},'notice':'Los registros y las etiquetas son DEMO; métricas no representan capacidad educativa validada.'}
    finally:conn.close()
@app.get(API+'/ml/models')
def ml_models(user=Depends(get_current_user)):
    require_permission(user,'models:read');conn=connect()
    try:
        items=rows(conn,'SELECT * FROM model_versions WHERE organization_id=? ORDER BY created_at DESC',(user['organization_id'],))
        for x in items:x['metrics']=as_json(x.pop('metrics_json'),{})
        return {'items':items}
    finally:conn.close()
@app.get(API+'/ml/training-runs')
def ml_runs(user=Depends(get_current_user)):
    require_permission(user,'models:read');conn=connect()
    try:
        items=rows(conn,'SELECT * FROM model_runs WHERE organization_id=? ORDER BY started_at DESC',(user['organization_id'],))
        for x in items:x['metrics']=as_json(x.pop('metrics_json'),{})
        return {'items':items}
    finally:conn.close()
@app.post(API+'/ml/training-runs',status_code=202)
def start_training(background:BackgroundTasks,data:dict|None=None,user=Depends(require_roles('admin','ml_engineer','superadmin'))):
    conn=connect()
    try:
        ds_id=(data or {}).get('dataset_id');ds=row(conn,'SELECT * FROM datasets WHERE id=? AND organization_id=?',(ds_id,user['organization_id'])) if ds_id else row(conn,'SELECT * FROM datasets WHERE organization_id=? ORDER BY created_at DESC LIMIT 1',(user['organization_id'],))
        if not ds:raise HTTPException(409,'Primero construye o selecciona un dataset')
        # Evita encolar entrenamientos que fallaran por falta del motor PyTorch.
        try:
            import torch  # noqa: F401
        except Exception as exc:
            raise HTTPException(503,'El motor de entrenamiento no está instalado. Ejecuta backend/INSTALAR_ML.bat; en Render instala requirements-ml.txt y usa un plan con memoria suficiente.') from exc
        csv_path=DATA_DIR/'datasets'/f"learning-features-{ds['version']}.csv"
        if not csv_path.exists():
            records=build_dataset_file(user['organization_id']);csv_path.parent.mkdir(exist_ok=True);fields=list(records[0].keys())
            with csv_path.open('w',newline='',encoding='utf-8') as f:w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(records)
        with csv_path.open('r',newline='',encoding='utf-8') as f:
            available=set(next(csv.reader(f),[]))
        required=set(FEATURES+['target_recommendation'])
        missing=sorted(required-available)
        if missing:raise HTTPException(409,'El dataset seleccionado es de una versión anterior. Entra a Dataset y modelos y pulsa Construir nueva versión antes de entrenar.')
        run_id=uid();conn.execute('INSERT INTO model_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(run_id,user['organization_id'],ds['id'],'EduMaster Multi-Task Learning Network','queued',0,60,None,'{}',now_iso(),None,None));audit(conn,user['organization_id'],user['id'],'model.training.queued','model_runs',run_id);conn.commit()
        background.add_task(execute_training,run_id,str(csv_path),user['organization_id'],ds['id'])
        return {'run_id':run_id,'status':'queued','message':'Entrenamiento DEMO iniciado como trabajo en segundo plano.'}
    finally:conn.close()

def execute_training(run_id,csv_path,org_id,dataset_id):
    cmd=[sys.executable,str(BASE_DIR/'ml'/'train.py'),'--run-id',run_id,'--csv',csv_path,'--org-id',org_id,'--dataset-id',dataset_id]
    env=os.environ.copy();env['PYTHONPATH']=str(BASE_DIR)+os.pathsep+env.get('PYTHONPATH','')
    try:
        result=subprocess.run(cmd,capture_output=True,text=True,timeout=900,env=env)
        if result.returncode!=0:
            conn=connect();conn.execute('UPDATE model_runs SET status="failed",error=? WHERE id=?',(result.stderr[-2000:],run_id));conn.commit();conn.close()
    except Exception as exc:
        conn=connect();conn.execute('UPDATE model_runs SET status="failed",error=?,finished_at=? WHERE id=?',(str(exc),now_iso(),run_id));conn.commit();conn.close()
@app.get(API+'/ml/training-runs/{run_id}')
def get_run(run_id:str,user=Depends(get_current_user)):
    require_permission(user,'models:read');conn=connect()
    try:
        r=row(conn,'SELECT * FROM model_runs WHERE id=? AND organization_id=?',(run_id,user['organization_id']))
        if not r:raise HTTPException(404,'Ejecución no encontrada')
        r['metrics']=as_json(r.pop('metrics_json'),{});return r
    finally:conn.close()
@app.post(API+'/ml/models/{model_id}/approve')
def approve_model(model_id:str,user=Depends(require_roles('admin','superadmin'))):
    conn=connect()
    try:
        model=row(conn,'SELECT * FROM model_versions WHERE id=? AND organization_id=?',(model_id,user['organization_id']))
        if not model: raise HTTPException(404,'Modelo no encontrado')
        if not model['artifact_path'] or not Path(model['artifact_path']).is_file():
            raise HTTPException(409,'No se puede aprobar un modelo de muestra sin artefacto entrenado. Ejecuta un entrenamiento PyTorch primero.')
        card_path=Path(model['artifact_path']).with_name(Path(model['artifact_path']).stem+'-model-card.json')
        if not card_path.is_file(): raise HTTPException(409,'El modelo no tiene una ficha técnica verificable.')
        try: card=json.loads(card_path.read_text(encoding='utf-8'))
        except Exception: raise HTTPException(409,'La ficha técnica del modelo no es válida.')
        if not card.get('dataset_id') or not card.get('metrics'):
            raise HTTPException(409,'La ficha técnica no contiene dataset y métricas de evaluación.')
        conn.execute("UPDATE model_versions SET approval_status='approved' WHERE id=? AND organization_id=?",(model_id,user['organization_id']))
        audit(conn,user['organization_id'],user['id'],'model.approved','model_versions',model_id);conn.commit();return {'ok':True,'approval_status':'approved','notice':'Aprobación local DEMO. Requiere revisión humana y dataset institucional antes de producción.'}
    finally:conn.close()
@app.post(API+'/ml/models/{model_id}/deploy')
def deploy_model(model_id:str,user=Depends(require_roles('admin','superadmin'))):
    conn=connect()
    try:
        m=row(conn,'SELECT * FROM model_versions WHERE id=? AND organization_id=?',(model_id,user['organization_id']))
        if not m:raise HTTPException(404,'Modelo no encontrado')
        if m['approval_status']!='approved':raise HTTPException(409,'El modelo requiere aprobación antes de desplegarse')
        if not m['artifact_path'] or not Path(m['artifact_path']).is_file():raise HTTPException(409,'No existe el artefacto del modelo')
        scaler_path=str(m['artifact_path']).replace('.pt','-scaler.npz')
        if not Path(scaler_path).is_file():raise HTTPException(409,'No existe el normalizador del modelo; vuelve a entrenar antes de desplegarlo.')
        conn.execute("UPDATE model_versions SET stage='archived' WHERE organization_id=? AND stage='production'",(user['organization_id'],));conn.execute("UPDATE model_versions SET stage='production' WHERE id=?",(model_id,));audit(conn,user['organization_id'],user['id'],'model.deployed','model_versions',model_id);conn.commit();return {'ok':True,'stage':'production'}
    finally:conn.close()
@app.post(API+'/ml/predictions')
def predict(data:dict,user=Depends(get_current_user)):
    require_permission(user,'predictions:read');sid=data.get('student_id')
    if not sid and user['role']=='student':
        conn=connect();s=student_for_user(conn,user);conn.close();sid=s['id'] if s else None
    if not sid:raise HTTPException(422,'student_id es obligatorio')
    conn=connect()
    try:
        s=ensure_student_scope(conn,user,sid);m=row(conn,'SELECT * FROM model_versions WHERE organization_id=? AND stage="production" ORDER BY created_at DESC LIMIT 1',(user['organization_id'],))
        if not m:raise HTTPException(409,'No hay un modelo aprobado y desplegado. Entrena, aprueba y despliega uno primero.')
    finally:conn.close()
    try:
        import torch, numpy as np
        from ml.train import MultiTaskNet, TABULAR_FEATURES, SEQUENCE_FEATURES
        rec=build_dataset_file(user['organization_id']);sample=next((r for r in rec if r['student_key']==s['external_code']),None)
        if not sample:raise HTTPException(404,'No hay features para ese estudiante')
        x=torch.tensor([[float(sample[k]) for k in TABULAR_FEATURES]],dtype=torch.float32)
        seq_values=np.array([[float(sample[k]) for k in SEQUENCE_FEATURES]],dtype='float32').reshape(1,5,3);seq_values[:,:,0]/=7.0
        seq=torch.tensor(seq_values,dtype=torch.float32);model=MultiTaskNet(len(TABULAR_FEATURES));state=torch.load(m['artifact_path'],map_location='cpu',weights_only=True);model.load_state_dict(state);model.eval()
        scaler_path=str(m['artifact_path']).replace('.pt','-scaler.npz')
        if not Path(scaler_path).is_file():
            raise HTTPException(409,'El modelo no tiene su normalizador asociado. Vuelve a entrenar el modelo antes de desplegarlo.')
        scaler=np.load(scaler_path,allow_pickle=False)
        if list(scaler['tabular_columns']) != list(TABULAR_FEATURES) or list(scaler['sequence_columns']) != list(SEQUENCE_FEATURES):
            raise HTTPException(409,'El esquema de variables del modelo no coincide con el dataset actual.')
        x=(x-scaler['mean'])/np.where(scaler['std']<1e-6,1,scaler['std'])
        with torch.no_grad():out=model(x,seq);completion=float(torch.sigmoid(out['completion']).item());dropout=float(torch.sigmoid(out['dropout']).item());mastery=int(out['mastery'].argmax().item());recommendation=int(out['recommendation'].argmax().item())
        recommendation_labels={0:'Reforzar dominio de competencias',1:'Reforzar progreso y finalización',2:'Acompañamiento por señal de desconexión',3:'Continuar con la siguiente etapa de la ruta'}
        scores={'completion_30d':round(completion,4),'dropout_risk':round(dropout,4),'mastery_level':mastery,'recommended_action_class':recommendation,'recommended_action':recommendation_labels.get(recommendation,'Revisión docente')}
    except ImportError:raise HTTPException(503,'Instala PyTorch con pip install -r requirements-ml.txt')
    ident=uid();conn=connect()
    try:
        for task,score,desc in [('completion_30d',scores['completion_30d'],'Probabilidad estimada de completar la ventana definida.'),('dropout_risk',scores['dropout_risk'],'Señal de acompañamiento; no es diagnóstico ni sanción.'),('mastery_level',scores['mastery_level']/4,'Nivel de dominio estimado; requiere rúbrica y revisión docente.'),('recommendation_class',scores['recommended_action_class']/3,scores['recommended_action'])]:
            conn.execute('INSERT INTO predictions VALUES(?,?,?,?,?,?,?,?,?)',(uid(),user['organization_id'],sid,m['id'],task,score,desc,'features-v1',now_iso()))
        audit(conn,user['organization_id'],user['id'],'model.predicted','predictions',ident);conn.commit()
    finally:conn.close()
    return {'prediction_id':ident,'model_name':m['model_name'],'model_version':m['version'],'scores':scores,'timestamp':now_iso(),'feature_schema_version':'features-v1','explanation':'Resultado calculado por el candidato desplegado sobre datos sintéticos DEMO. No usar como diagnóstico ni decisión académica automática.'}

@app.get(API+'/ml/predictions')
def prediction_history(student_id:str|None=None,user=Depends(get_current_user)):
    require_permission(user,'predictions:read');conn=connect()
    try:
        sql='SELECT p.*,s.name student,m.version model_version FROM predictions p JOIN students s ON s.id=p.student_id LEFT JOIN model_versions m ON m.id=p.model_version_id WHERE p.organization_id=?';p=[user['organization_id']]
        if student_id:ensure_student_scope(conn,user,student_id);sql+=' AND p.student_id=?';p.append(student_id)
        return {'items':rows(conn,sql+' ORDER BY p.created_at DESC LIMIT 200',p)}
    finally:conn.close()

@app.post(API+'/learning-events',status_code=201)
def ingest_learning_event_alias(data:EventInput,request:Request,user=Depends(get_current_user)):
    return ingest_event(data,request,user)

@app.get(API+'/learning-events')
def list_learning_event_alias(event_type:str|None=None,limit:int=100,user=Depends(get_current_user)):
    return event_feed(event_type,limit,user)

@app.websocket('/ws')
async def websocket_endpoint(ws:WebSocket,token:str):
    global event_loop
    from .security import SECRET,ALGORITHM
    import jwt
    try:
        payload=jwt.decode(token,SECRET,algorithms=[ALGORITHM],issuer='edumaster.ai')
    except Exception:
        await ws.close(code=1008);return
    conn=connect()
    try:
        if row(conn,'SELECT 1 FROM revoked_tokens WHERE jti=?',(payload.get('jti'),)):
            await ws.close(code=1008);return
        u=row(conn,'SELECT id,organization_id,role,must_change_password FROM users WHERE id=? AND status="active"',(payload.get('sub'),))
        if not u or u['must_change_password']:
            await ws.close(code=1008);return
        student=student_for_user(conn,u) if u['role']=='student' else None
        if u['role']=='student' and not student:
            await ws.close(code=1008);return
        instructor_ids=[x['id'] for x in rows(conn,'SELECT id FROM instructors WHERE user_id=?',(u['id'],))]
        course_ids={x['course_id'] for x in rows(conn,'SELECT DISTINCT course_id FROM course_offerings WHERE instructor_id IN ('+','.join('?' for _ in instructor_ids)+')',instructor_ids)} if instructor_ids else set()
    finally:conn.close()
    await ws.accept();event_loop=asyncio.get_running_loop()
    clients[ws]={'organization_id':u['organization_id'],'user_id':u['id'],'role':u['role'],'student_id':student['id'] if student else None,'course_ids':course_ids}
    try:
        await ws.send_json({'event_type':'connected','organization_id':u['organization_id'],'timestamp':now_iso()})
        while True:
            try: msg=await asyncio.wait_for(ws.receive_text(),timeout=25)
            except asyncio.TimeoutError: await ws.send_json({'event_type':'heartbeat','timestamp':now_iso()});continue
            if msg=='ping':await ws.send_json({'event_type':'pong','timestamp':now_iso()})
    except (WebSocketDisconnect,RuntimeError):pass
    finally:
        clients.pop(ws,None)
        if not clients:event_loop=None

@app.get(API+'/events/stream')
async def events_stream(request:Request,user=Depends(get_current_user)):
    # Short-lived SSE feed; student and instructor feeds remain scoped to assigned work.
    async def stream():
        last=''
        conn=connect()
        try:
            if user['role']=='student':
                own=student_for_user(conn,user)
                base_sql='SELECT event_id,event_type,occurred_at,student_id,course_id FROM learning_events WHERE organization_id=? AND student_id=? AND occurred_at>? ORDER BY occurred_at LIMIT 50'
                base_params=(user['organization_id'],own['id'] if own else '',)
            elif user['role']=='instructor':
                ids=[x['id'] for x in rows(conn,'SELECT id FROM instructors WHERE user_id=?',(user['id'],))]
                course_ids=[x['course_id'] for x in rows(conn,'SELECT DISTINCT course_id FROM course_offerings WHERE instructor_id IN ('+','.join('?' for _ in ids)+')',ids)] if ids else []
                if not course_ids: base_sql='SELECT event_id,event_type,occurred_at,student_id,course_id FROM learning_events WHERE organization_id=? AND 1=0 AND occurred_at>? ORDER BY occurred_at LIMIT 50';base_params=(user['organization_id'],)
                else:
                    base_sql='SELECT event_id,event_type,occurred_at,student_id,course_id FROM learning_events WHERE organization_id=? AND course_id IN ('+','.join('?' for _ in course_ids)+') AND occurred_at>? ORDER BY occurred_at LIMIT 50';base_params=(user['organization_id'],*course_ids)
            else:
                base_sql='SELECT event_id,event_type,occurred_at,student_id,course_id FROM learning_events WHERE organization_id=? AND occurred_at>? ORDER BY occurred_at LIMIT 50';base_params=(user['organization_id'],)
        finally:conn.close()
        for _ in range(30):
            if await request.is_disconnected():break
            conn=connect()
            try:items=rows(conn,base_sql,(*base_params,last or ''))
            finally:conn.close()
            for item in items:
                last=item['occurred_at'];yield f"id: {item['event_id']}\nevent: {item['event_type']}\ndata: {json.dumps(item)}\n\n"
            yield ': heartbeat\n\n';await asyncio.sleep(2)
    return StreamingResponse(stream(),media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})

@app.get(API+'/system/metrics')
def system_metrics(user=Depends(require_roles('admin','superadmin','auditor'))):
    conn=connect()
    try:
        return {'database':'sqlite-local','database_size_bytes':Path(os.getenv('EDUMASTER_DB_PATH',DATA_DIR/'edumaster.db')).stat().st_size if Path(os.getenv('EDUMASTER_DB_PATH',DATA_DIR/'edumaster.db')).exists() else 0,'tables':{t:conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in ['users','students','courses','learning_events','audit_logs','model_runs']},'api_uptime_note':'Use reverse-proxy/Prometheus for production uptime and p95 latency.','updated_at':now_iso()}
    finally:conn.close()

@app.get(API+'/system/backup')
def backup_db(user=Depends(require_roles('admin','superadmin'))):
    target=DATA_DIR/'backups';target.mkdir(exist_ok=True);stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S');out=target/f'edumaster-{stamp}.sqlite3'
    src=connect();dst=sqlite3.connect(out)
    try:src.backup(dst);dst.commit()
    finally:dst.close();src.close()
    audit_action(user,'database.backup.created','database',out.name)
    return FileResponse(out,media_type='application/vnd.sqlite3',filename=out.name)

@app.post(API+'/system/restore')
async def restore_db(backup_file:UploadFile=File(...),user=Depends(require_roles('admin','superadmin'))):
    # Restore is available only in local/dev mode. Production requires a maintenance
    # window and an infrastructure-specific restore procedure.
    if os.getenv('EDUMASTER_ENV','development').lower()=='production':
        raise HTTPException(409,'En producción restaura durante una ventana de mantenimiento mediante el runbook de infraestructura.')
    raw=await backup_file.read(100*1024*1024+1)
    if len(raw)>100*1024*1024:raise HTTPException(413,'La copia supera el límite de 100 MB')
    folder=DATA_DIR/'backups';folder.mkdir(exist_ok=True);temp=folder/f'restore-{uid()}.sqlite3'
    try:
        temp.write_bytes(raw)
        check=sqlite3.connect(f'file:{temp}?mode=ro',uri=True)
        try:
            integrity=check.execute('PRAGMA integrity_check').fetchone()[0]
            tables={x[0] for x in check.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            required={'organizations','users','students','courses','audit_logs'}
            if integrity!='ok' or not required.issubset(tables):raise HTTPException(422,'La copia no es una base EduMaster válida o está dañada')
        finally:check.close()
        if database.DB_PATH.exists():
            stamp=datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S');prior=folder/f'pre-restore-{stamp}.sqlite3'
            src=connect();dst=sqlite3.connect(prior)
            try:src.backup(dst);dst.commit()
            finally:dst.close();src.close()
        # Flush WAL before swapping the database file.
        live=connect()
        try:live.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        finally:live.close()
        for suffix in ('-wal','-shm'):
            sidecar=Path(str(database.DB_PATH)+suffix)
            if sidecar.exists():sidecar.unlink()
        os.replace(temp,database.DB_PATH)
        audit_action(user,'database.restore.completed','database',backup_file.filename or 'uploaded-backup')
        return {'ok':True,'message':'Base restaurada. Se guardó una copia de seguridad previa a la restauración.','restored_at':now_iso()}
    finally:
        if temp.exists():temp.unlink()

@app.get(API+'/openapi-summary')
def openapi_summary():return {'api_prefix':API,'auth':'Bearer JWT','docs':'/docs','sse':API+'/events/stream','websocket':'/ws?token=...','note':'OpenAPI interactivo en /docs'}

# -----------------------------------------------------------------------------
# Extended academic operations required by the functional and procedural manuals
# -----------------------------------------------------------------------------
@app.get(API+'/cohorts')
def list_cohorts(user=Depends(get_current_user)):
    if user['role'] not in ['student']: require_permission(user,'students:read')
    conn=connect()
    try:
        sql='''SELECT h.*,COUNT(DISTINCT e.student_id) students,COUNT(DISTINCT o.course_id) courses
               FROM cohorts h LEFT JOIN course_offerings o ON o.cohort_id=h.id
               LEFT JOIN enrollments e ON e.offering_id=o.id WHERE h.organization_id=? GROUP BY h.id ORDER BY h.period DESC,h.name'''
        items=rows(conn,sql,(user['organization_id'],))
        if user['role']=='student':
            own=student_for_user(conn,user)
            ids={x['cohort_id'] for x in rows(conn,'''SELECT DISTINCT o.cohort_id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=?''',(own['id'] if own else '',))}
            items=[x for x in items if x['id'] in ids]
        return {'items':items,'total':len(items),'source':'database-demo'}
    finally:conn.close()

@app.post(API+'/cohorts',status_code=201)
def create_cohort(data:dict,user=Depends(require_roles('admin','coordinator','superadmin'))):
    code=str(data.get('code','')).strip();name=str(data.get('name','')).strip();period=str(data.get('period','')).strip()
    if len(code)<3 or len(name)<3 or not period: raise HTTPException(422,'Código, nombre y periodo son obligatorios')
    conn=connect()
    try:
        ident=uid()
        try:conn.execute('INSERT INTO cohorts VALUES(?,?,?,?,?,?)',(ident,user['organization_id'],code,name,period,str(data.get('status','active'))))
        except sqlite3.IntegrityError: raise HTTPException(409,'Código de cohorte duplicado')
        audit(conn,user['organization_id'],user['id'],'cohort.created','cohorts',ident);conn.commit();return {'item':row(conn,'SELECT * FROM cohorts WHERE id=?',(ident,))}
    finally:conn.close()

@app.patch(API+'/cohorts/{cohort_id}')
def update_cohort(cohort_id:str,data:dict,user=Depends(require_roles('admin','coordinator','superadmin'))):
    allowed={'name','period','status'};changes={k:v for k,v in data.items() if k in allowed}
    if not changes: raise HTTPException(400,'No hay campos válidos')
    conn=connect()
    try:
        conn.execute('UPDATE cohorts SET '+','.join(f'{k}=?' for k in changes)+' WHERE id=? AND organization_id=?',(*changes.values(),cohort_id,user['organization_id']))
        if conn.execute('SELECT changes()').fetchone()[0]==0: raise HTTPException(404,'Cohorte no encontrada')
        audit(conn,user['organization_id'],user['id'],'cohort.updated','cohorts',cohort_id);conn.commit();return {'item':row(conn,'SELECT * FROM cohorts WHERE id=?',(cohort_id,))}
    finally:conn.close()

@app.get(API+'/instructors')
def list_instructors(user=Depends(get_current_user)):
    require_permission(user,'courses:read')
    conn=connect()
    try:
        return {'items':rows(conn,'''SELECT i.*,COUNT(DISTINCT c.id) courses FROM instructors i LEFT JOIN courses c ON c.instructor_id=i.id WHERE i.organization_id=? GROUP BY i.id ORDER BY i.name''',(user['organization_id'],))}
    finally:conn.close()

@app.get(API+'/enrollments')
def list_enrollments(student_id:str|None=None,course_id:str|None=None,user=Depends(get_current_user)):
    if user['role'] not in ['student']: require_permission(user,'students:read')
    conn=connect()
    try:
        sql='''SELECT e.*,s.name student,s.external_code,c.title course,c.code course_code,h.name cohort,i.name instructor
               FROM enrollments e JOIN students s ON s.id=e.student_id JOIN course_offerings o ON o.id=e.offering_id
               JOIN courses c ON c.id=o.course_id LEFT JOIN cohorts h ON h.id=o.cohort_id LEFT JOIN instructors i ON i.id=o.instructor_id
               WHERE e.organization_id=?''';p=[user['organization_id']]
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own:return {'items':[]}
            sql+=' AND e.student_id=?';p.append(own['id'])
        elif user['role']=='instructor':
            sql+=' AND o.instructor_id IN (SELECT id FROM instructors WHERE user_id=?)';p.append(user['id'])
        if student_id:
            ensure_student_scope(conn,user,student_id);sql+=' AND e.student_id=?';p.append(student_id)
        if course_id:sql+=' AND o.course_id=?';p.append(course_id)
        return {'items':rows(conn,sql+' ORDER BY e.enrolled_at DESC',p)}
    finally:conn.close()

@app.post(API+'/enrollments',status_code=201)
def create_enrollment(data:dict,user=Depends(require_roles('admin','coordinator','superadmin'))):
    conn=connect()
    try:
        sid=str(data.get('student_id',''));cid=str(data.get('course_id',''))
        if not row(conn,'SELECT id FROM students WHERE id=? AND organization_id=?',(sid,user['organization_id'])):raise HTTPException(422,'Estudiante no válido')
        course=row(conn,'SELECT * FROM courses WHERE id=? AND organization_id=?',(cid,user['organization_id']))
        if not course:raise HTTPException(422,'Curso no válido')
        offering=row(conn,'SELECT * FROM course_offerings WHERE course_id=? AND organization_id=? AND period=? AND COALESCE(cohort_id,\'\')=COALESCE(?,\'\') LIMIT 1',(cid,user['organization_id'],str(data.get('period','2026-II')),data.get('cohort_id')))
        if not offering:
            offering_id=uid();conn.execute('INSERT INTO course_offerings VALUES(?,?,?,?,?,?,?,?,?)',(offering_id,user['organization_id'],cid,course['instructor_id'],data.get('cohort_id'),str(data.get('period','2026-II')),str(data.get('starts_at','2026-08-01')),str(data.get('ends_at','2026-12-31')), 'active'))
        else:offering_id=offering['id']
        eid=uid()
        try:conn.execute('INSERT INTO enrollments VALUES(?,?,?,?,?,?,?,?)',(eid,user['organization_id'],offering_id,sid,'active',0,now_iso(),None))
        except sqlite3.IntegrityError:raise HTTPException(409,'El estudiante ya está matriculado en esta oferta')
        audit(conn,user['organization_id'],user['id'],'enrollment.created','enrollments',eid);conn.commit()
        publish_event({'event_type':'enrollment.created','organization_id':user['organization_id'],'student_id':sid,'course_id':cid,'event_id':eid,'occurred_at':now_iso()})
        return {'item':row(conn,'SELECT * FROM enrollments WHERE id=?',(eid,)),'offering_id':offering_id}
    finally:conn.close()

@app.get(API+'/courses/{course_id}/content')
def course_content(course_id:str,user=Depends(get_current_user)):
    require_permission(user,'courses:read');conn=connect()
    try:
        course=row(conn,'SELECT * FROM courses WHERE id=? AND organization_id=?',(course_id,user['organization_id']))
        if not course:raise HTTPException(404,'Curso no encontrado')
        if user['role']=='student':
            own=student_for_user(conn,user)
            if course['status']!='published' or not row(conn,'''SELECT e.id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.course_id=?''',(own['id'] if own else '',course_id)):
                raise HTTPException(403,'No tienes acceso al contenido de este curso')
        if user['role']=='instructor' and not row(conn,'SELECT id FROM course_offerings WHERE course_id=? AND organization_id=? AND instructor_id IN (SELECT id FROM instructors WHERE user_id=?)',(course_id,user['organization_id'],user['id'])):raise HTTPException(403,'Curso fuera de tu asignación')
        modules=rows(conn,"SELECT * FROM course_modules WHERE course_id=? "+('AND status=\'published\' ' if user['role']=='student' else '')+'ORDER BY position',(course_id,))
        for m in modules:
            m['lessons']=rows(conn,'SELECT * FROM lessons WHERE module_id=? ORDER BY position',(m['id'],))
            if user['role']=='student':
                own=student_for_user(conn,user)
                for lesson in m['lessons']:
                    lesson['completed']=bool(row(conn,'SELECT id FROM lesson_completions WHERE student_id=? AND lesson_id=?',(own['id'] if own else '',lesson['id'])))
            for lesson in m['lessons']:lesson['resources']=rows(conn,'SELECT id,title,resource_type,url,visibility FROM course_resources WHERE lesson_id=?',(lesson['id'],))
        return {'course':course,'modules':modules,'total_modules':len(modules)}
    finally:conn.close()

@app.post(API+'/courses/{course_id}/modules',status_code=201)
def create_course_module(course_id:str,data:dict,user=Depends(require_roles('admin','coordinator','instructor','superadmin'))):
    conn=connect()
    try:
        course=row(conn,'SELECT * FROM courses WHERE id=? AND organization_id=?',(course_id,user['organization_id']))
        if not course:raise HTTPException(404,'Curso no encontrado')
        if user['role']=='instructor' and course['instructor_id'] not in [x['id'] for x in rows(conn,'SELECT id FROM instructors WHERE user_id=?',(user['id'],))]:raise HTTPException(403,'Curso fuera de tu asignación')
        title=str(data.get('title','')).strip()
        if len(title)<3:raise HTTPException(422,'El título del módulo es obligatorio')
        position=int(data.get('position',conn.execute('SELECT COALESCE(MAX(position),0)+1 FROM course_modules WHERE course_id=?',(course_id,)).fetchone()[0]))
        ident=uid();conn.execute('INSERT INTO course_modules VALUES(?,?,?,?,?)',(ident,course_id,title,position,'draft'))
        audit(conn,user['organization_id'],user['id'],'course.module.created','course_modules',ident);conn.commit()
        return {'item':row(conn,'SELECT * FROM course_modules WHERE id=?',(ident,))}
    finally:conn.close()

@app.patch(API+'/modules/{module_id}/publish')
def publish_module(module_id:str,user=Depends(require_roles('admin','coordinator','instructor','superadmin'))):
    conn=connect()
    try:
        m=row(conn,'SELECT m.*,c.organization_id,c.instructor_id FROM course_modules m JOIN courses c ON c.id=m.course_id WHERE m.id=? AND c.organization_id=?',(module_id,user['organization_id']))
        if not m:raise HTTPException(404,'Módulo no encontrado')
        if user['role']=='instructor' and m['instructor_id'] not in [x['id'] for x in rows(conn,'SELECT id FROM instructors WHERE user_id=?',(user['id'],))]:raise HTTPException(403,'Módulo fuera de tu asignación')
        if conn.execute('SELECT COUNT(*) FROM lessons WHERE module_id=?',(module_id,)).fetchone()[0]<1:raise HTTPException(409,'Agrega al menos una lección antes de publicar')
        conn.execute("UPDATE course_modules SET status='published' WHERE id=?",(module_id,));audit(conn,user['organization_id'],user['id'],'course.module.published','course_modules',module_id);conn.commit()
        return {'status':'published'}
    finally:conn.close()

@app.post(API+'/modules/{module_id}/lessons',status_code=201)
def create_lesson(module_id:str,data:dict,user=Depends(require_roles('admin','coordinator','instructor','superadmin'))):
    conn=connect()
    try:
        m=row(conn,'SELECT m.*,c.organization_id,c.instructor_id FROM course_modules m JOIN courses c ON c.id=m.course_id WHERE m.id=? AND c.organization_id=?',(module_id,user['organization_id']))
        if not m:raise HTTPException(404,'Módulo no encontrado')
        if user['role']=='instructor' and m['instructor_id'] not in [x['id'] for x in rows(conn,'SELECT id FROM instructors WHERE user_id=?',(user['id'],))]:raise HTTPException(403,'Módulo fuera de tu asignación')
        title=str(data.get('title','')).strip();kind=str(data.get('kind','reading'))
        if len(title)<2 or kind not in ['video','reading','practice','quiz','file','link']:raise HTTPException(422,'Título o tipo de lección no válido')
        position=int(data.get('position',conn.execute('SELECT COALESCE(MAX(position),0)+1 FROM lessons WHERE module_id=?',(module_id,)).fetchone()[0]))
        ident=uid();conn.execute('INSERT INTO lessons VALUES(?,?,?,?,?,?)',(ident,module_id,title,kind,max(1,min(600,int(data.get('duration_minutes',15)))),position))
        audit(conn,user['organization_id'],user['id'],'course.lesson.created','lessons',ident);conn.commit()
        return {'item':row(conn,'SELECT * FROM lessons WHERE id=?',(ident,))}
    finally:conn.close()

@app.post(API+'/lessons/{lesson_id}/resources',status_code=201)
def create_lesson_resource(lesson_id:str,data:dict,user=Depends(require_roles('admin','coordinator','instructor','superadmin'))):
    conn=connect()
    try:
        l=row(conn,'SELECT l.id,c.organization_id,c.instructor_id FROM lessons l JOIN course_modules m ON m.id=l.module_id JOIN courses c ON c.id=m.course_id WHERE l.id=? AND c.organization_id=?',(lesson_id,user['organization_id']))
        if not l:raise HTTPException(404,'Lección no encontrada')
        if user['role']=='instructor' and l['instructor_id'] not in [x['id'] for x in rows(conn,'SELECT id FROM instructors WHERE user_id=?',(user['id'],))]:raise HTTPException(403,'Lección fuera de tu asignación')
        title=str(data.get('title','')).strip();url=str(data.get('url','')).strip()
        if not title or not re.match(r'^https://',url):raise HTTPException(422,'El recurso requiere título y URL HTTPS')
        ident=uid();conn.execute('INSERT INTO course_resources VALUES(?,?,?,?,?,?)',(ident,lesson_id,title,str(data.get('resource_type','link'))[:30],url,str(data.get('visibility','enrolled'))))
        audit(conn,user['organization_id'],user['id'],'course.resource.created','course_resources',ident);conn.commit()
        return {'item':row(conn,'SELECT * FROM course_resources WHERE id=?',(ident,))}
    finally:conn.close()

@app.post(API+'/lessons/{lesson_id}/complete')
def complete_lesson(lesson_id:str,user=Depends(get_current_user)):
    if user['role']!='student': raise HTTPException(403,'La finalización personal de lecciones requiere una sesión de estudiante')
    conn=connect()
    try:
        student=student_for_user(conn,user)
        if not student: raise HTTPException(403,'Perfil de estudiante no vinculado')
        lesson=row(conn,"SELECT l.*,m.course_id,m.status module_status,c.status course_status,c.organization_id FROM lessons l JOIN course_modules m ON m.id=l.module_id JOIN courses c ON c.id=m.course_id WHERE l.id=? AND c.organization_id=?",(lesson_id,user['organization_id']))
        if not lesson or lesson['module_status']!='published' or lesson['course_status']!='published': raise HTTPException(404,'Lección publicada no encontrada')
        enrollment=row(conn,"SELECT e.id FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id WHERE e.student_id=? AND o.course_id=? AND e.status IN ('active','completed') LIMIT 1",(student['id'],lesson['course_id']))
        if not enrollment: raise HTTPException(403,'No estás matriculado en este curso')
        existed=row(conn,'SELECT id FROM lesson_completions WHERE student_id=? AND lesson_id=?',(student['id'],lesson_id))
        if existed:
            current=row(conn,'SELECT progress FROM enrollments WHERE id=?',(enrollment['id'],))
            return {'completed':True,'duplicate':True,'progress':current['progress']}
        conn.execute('INSERT INTO lesson_completions VALUES(?,?,?,?,?,?)',(uid(),user['organization_id'],student['id'],lesson['course_id'],lesson_id,now_iso()))
        total=conn.execute("SELECT COUNT(*) FROM lessons l JOIN course_modules m ON m.id=l.module_id WHERE m.course_id=? AND m.status='published'",(lesson['course_id'],)).fetchone()[0]
        done=conn.execute('SELECT COUNT(*) FROM lesson_completions WHERE student_id=? AND course_id=?',(student['id'],lesson['course_id'])).fetchone()[0]
        progress=round(min(100,done/max(1,total)*100),1)
        conn.execute("UPDATE enrollments SET progress=?,status=?,completed_at=? WHERE student_id=? AND offering_id IN (SELECT id FROM course_offerings WHERE course_id=?)",(progress,'completed' if progress>=100 else 'active',now_iso() if progress>=100 else None,student['id'],lesson['course_id']))
        event_id=uid();conn.execute('INSERT INTO learning_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(event_id,user['organization_id'],user['id'],student['id'],lesson['course_id'],lesson_id,'lesson_completed',now_iso(),lesson['duration_minutes']*60,json.dumps({'progress':progress,'completed_lessons':done,'total_lessons':total}),1,str(uuid.uuid4()),'web'))
        audit(conn,user['organization_id'],user['id'],'lesson.completed','lesson_completions',lesson_id);conn.commit()
        publish_event({'event_type':'learning.progress.updated','event_id':event_id,'organization_id':user['organization_id'],'student_id':student['id'],'course_id':lesson['course_id'],'progress':progress,'occurred_at':now_iso()})
        return {'completed':True,'duplicate':False,'progress':progress,'completed_lessons':done,'total_lessons':total}
    finally: conn.close()

@app.get(API+'/students/{student_id}/progress')
def student_progress(student_id:str,user=Depends(get_current_user)):
    conn=connect()
    try:
        student=ensure_student_scope(conn,user,student_id)
        enrollments=rows(conn,'''SELECT e.*,c.title course,c.code FROM enrollments e JOIN course_offerings o ON o.id=e.offering_id JOIN courses c ON c.id=o.course_id WHERE e.student_id=? ORDER BY e.enrolled_at DESC''',(student_id,))
        attempts=rows(conn,'''SELECT a.id,a.score,a.submitted_at,a.feedback,a.official,x.title assessment,c.title course FROM assessment_attempts a JOIN assessments x ON x.id=a.assessment_id JOIN courses c ON c.id=x.course_id WHERE a.student_id=? ORDER BY a.submitted_at DESC''',(student_id,))
        events=rows(conn,'SELECT event_id,event_type,occurred_at,duration_seconds,course_id FROM learning_events WHERE student_id=? ORDER BY occurred_at DESC LIMIT 100',(student_id,))
        evidence=rows(conn,'SELECT ev.*,sk.name skill FROM skill_evidence ev JOIN skills sk ON sk.id=ev.skill_id WHERE ev.student_id=? ORDER BY ev.observed_at DESC',(student_id,))
        return {'student':{'id':student['id'],'name':student['name'],'program':student['program']},'enrollments':enrollments,'attempts':attempts,'events':events,'skill_evidence':evidence,'updated_at':now_iso()}
    finally:conn.close()

@app.post(API+'/attendance',status_code=201)
def record_attendance(data:dict,user=Depends(require_roles('admin','coordinator','instructor','superadmin'))):
    conn=connect()
    try:
        sid=str(data.get('student_id',''));cid=str(data.get('course_id',''));status_value=str(data.get('status','present'))
        if status_value not in ['present','absent','late','excused']:raise HTTPException(422,'Estado de asistencia no válido')
        ensure_student_scope(conn,user,sid)
        course=row(conn,'SELECT * FROM courses WHERE id=? AND organization_id=?',(cid,user['organization_id']))
        if not course:raise HTTPException(422,'Curso no válido')
        offering=row(conn,'''SELECT o.id FROM course_offerings o JOIN enrollments e ON e.offering_id=o.id WHERE o.course_id=? AND e.student_id=? AND o.organization_id=? AND o.status='active' LIMIT 1''',(cid,sid,user['organization_id']))
        if not offering: raise HTTPException(409,'El estudiante no tiene matrícula activa en este curso')
        if user['role']=='instructor' and not row(conn,'''SELECT o.id FROM course_offerings o JOIN instructors i ON i.id=o.instructor_id WHERE o.course_id=? AND o.organization_id=? AND i.user_id=?''',(cid,user['organization_id'],user['id'])):raise HTTPException(403,'Curso fuera de tu asignación')
        date=str(data.get('session_date',datetime.now(timezone.utc).date().isoformat()))
        ident=uid();conn.execute('INSERT INTO attendance VALUES(?,?,?,?,?,?,?,?)',(ident,user['organization_id'],sid,cid,date,status_value,max(0,min(1440,int(data.get('minutes_present',0)))),user['id']))
        audit(conn,user['organization_id'],user['id'],'attendance.recorded','attendance',ident);conn.commit()
        return {'item':row(conn,'SELECT * FROM attendance WHERE id=?',(ident,))}
    finally:conn.close()

@app.get(API+'/attendance')
def list_attendance(student_id:str|None=None,course_id:str|None=None,user=Depends(get_current_user)):
    conn=connect()
    try:
        sql='''SELECT a.*,s.name student,c.title course FROM attendance a JOIN students s ON s.id=a.student_id JOIN courses c ON c.id=a.course_id WHERE a.organization_id=?''';p=[user['organization_id']]
        if user['role']=='student':
            own=student_for_user(conn,user)
            if not own:return {'items':[]}
            sql+=' AND a.student_id=?';p.append(own['id'])
        elif user['role']=='instructor':sql+=' AND a.course_id IN (SELECT id FROM courses WHERE instructor_id IN (SELECT id FROM instructors WHERE user_id=?))';p.append(user['id'])
        if student_id:ensure_student_scope(conn,user,student_id);sql+=' AND a.student_id=?';p.append(student_id)
        if course_id:sql+=' AND a.course_id=?';p.append(course_id)
        if user['role'] not in ['student','instructor']:require_permission(user,'analytics:read')
        return {'items':rows(conn,sql+' ORDER BY a.session_date DESC LIMIT 500',p)}
    finally:conn.close()

@app.get(API+'/learning-paths/{path_id}/assignments')
def path_assignments(path_id:str,user=Depends(get_current_user)):
    require_permission(user,'paths:read');conn=connect()
    try:
        if not row(conn,'SELECT id FROM learning_paths WHERE id=? AND organization_id=?',(path_id,user['organization_id'])):raise HTTPException(404,'Ruta no encontrada')
        sql='SELECT pa.*,s.name student FROM path_assignments pa JOIN students s ON s.id=pa.student_id WHERE pa.path_id=?';p=[path_id]
        if user['role']=='student':
            own=student_for_user(conn,user);sql+=' AND pa.student_id=?';p.append(own['id'] if own else '')
        return {'items':rows(conn,sql+' ORDER BY assigned_at DESC',p)}
    finally:conn.close()

@app.patch(API+'/paths/{path_id}/publish')
def publish_path(path_id:str,user=Depends(require_roles('admin','coordinator','superadmin'))):
    conn=connect()
    try:
        p=row(conn,'SELECT * FROM learning_paths WHERE id=? AND organization_id=?',(path_id,user['organization_id']))
        if not p:raise HTTPException(404,'Ruta no encontrada')
        step_rows=rows(conn,'SELECT position,title,prerequisite FROM path_steps WHERE path_id=? ORDER BY position',(path_id,))
        if not step_rows:raise HTTPException(409,'Agrega al menos una etapa antes de publicar')
        known=set()
        for step in step_rows:
            prerequisite=(step.get('prerequisite') or '').strip()
            if prerequisite and prerequisite not in known:
                raise HTTPException(409,f"El prerrequisito '{prerequisite}' de la etapa {step['title']} no corresponde a una etapa anterior de esta ruta")
            known.add(step['title'])
        conn.execute("UPDATE learning_paths SET status='published',version=version+1 WHERE id=?",(path_id,))
        audit(conn,user['organization_id'],user['id'],'path.published','learning_paths',path_id);conn.commit()
        return {'status':'published','version':p['version']+1}
    finally:conn.close()

@app.post(API+'/paths/{path_id}/steps',status_code=201)
def add_path_step(path_id:str,data:dict,user=Depends(require_roles('admin','coordinator','superadmin'))):
    conn=connect()
    try:
        p=row(conn,'SELECT id FROM learning_paths WHERE id=? AND organization_id=?',(path_id,user['organization_id']))
        if not p:raise HTTPException(404,'Ruta no encontrada')
        cid=data.get('course_id')
        if cid and not row(conn,'SELECT id FROM courses WHERE id=? AND organization_id=?',(cid,user['organization_id'])):raise HTTPException(422,'Curso no válido')
        pos=int(conn.execute('SELECT COALESCE(MAX(position),0)+1 FROM path_steps WHERE path_id=?',(path_id,)).fetchone()[0])
        ident=uid();conn.execute('INSERT INTO path_steps VALUES(?,?,?,?,?,?,?)',(ident,path_id,cid,str(data.get('title','Etapa '+str(pos))),pos,data.get('prerequisite'),float(data.get('estimated_hours',4))))
        audit(conn,user['organization_id'],user['id'],'path.step.created','path_steps',ident);conn.commit()
        return {'item':row(conn,'SELECT * FROM path_steps WHERE id=?',(ident,))}
    finally:conn.close()

@app.post(API+'/certificates/{certificate_id}/revoke')
def revoke_certificate(certificate_id:str,data:dict|None=None,user=Depends(require_roles('admin','coordinator','superadmin'))):
    conn=connect()
    try:
        cert=row(conn,'SELECT * FROM certificates WHERE id=? AND organization_id=?',(certificate_id,user['organization_id']))
        if not cert:raise HTTPException(404,'Certificado no encontrado')
        if cert['status']!='issued':raise HTTPException(409,'El certificado no está vigente')
        conn.execute("UPDATE certificates SET status='revoked' WHERE id=?",(certificate_id,))
        audit(conn,user['organization_id'],user['id'],'certificate.revoked','certificates',certificate_id,'success',str((data or {}).get('reason','revocación administrativa')));conn.commit()
        return {'status':'revoked','verification_code':cert['verification_code']}
    finally:conn.close()

@app.get(API+'/notification-preferences')
def get_notification_preferences(user=Depends(get_current_user)):
    conn=connect()
    try:
        item=row(conn,'SELECT * FROM notification_preferences WHERE user_id=?',(user['id'],))
        return {'preferences':as_json(item['preferences_json'],{}) if item else {'in_app':True,'email':False,'course_updates':True,'recommendations':True}}
    finally:conn.close()

@app.put(API+'/notification-preferences')
def put_notification_preferences(data:dict,user=Depends(get_current_user)):
    allowed={'in_app','email','course_updates','recommendations','assessment_updates','community_updates'}
    prefs={k:bool(v) for k,v in data.items() if k in allowed}
    conn=connect()
    try:
        conn.execute('INSERT INTO notification_preferences(user_id,preferences_json,updated_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET preferences_json=excluded.preferences_json,updated_at=excluded.updated_at',(user['id'],json.dumps(prefs),now_iso()))
        audit(conn,user['organization_id'],user['id'],'notification.preferences.updated','notification_preferences',user['id']);conn.commit()
        return {'preferences':prefs}
    finally:conn.close()

@app.get(API+'/consents')
def get_consents(user=Depends(get_current_user)):
    conn=connect()
    try:return {'items':rows(conn,'SELECT purpose,status,recorded_at,policy_version FROM consent_records WHERE organization_id=? AND user_id=? ORDER BY recorded_at DESC',(user['organization_id'],user['id']))}
    finally:conn.close()

@app.post(API+'/consents')
def record_consent(data:dict,user=Depends(get_current_user)):
    purpose=str(data.get('purpose','')).strip()
    status_value=str(data.get('status','accepted'))
    if not purpose or len(purpose)>100 or status_value not in ['accepted','withdrawn','declined']:raise HTTPException(422,'Finalidad o estado de consentimiento no válido')
    conn=connect()
    try:
        ident=uid();conn.execute('INSERT INTO consent_records VALUES(?,?,?,?,?,?,?)',(ident,user['organization_id'],user['id'],purpose,status_value,now_iso(),str(data.get('policy_version','demo-policy-v1'))[:40]))
        audit(conn,user['organization_id'],user['id'],'privacy.consent.recorded','consent_records',ident);conn.commit()
        return {'id':ident,'purpose':purpose,'status':status_value,'recorded_at':now_iso()}
    finally:conn.close()

@app.post(API+'/recommendations/generate')
def generate_recommendations(data:dict|None=None,user=Depends(require_roles('admin','coordinator','ml_engineer','superadmin'))):
    conn=connect()
    try:
        student_id=(data or {}).get('student_id')
        sql='SELECT id FROM students WHERE organization_id=? AND status=\'active\'';params=[user['organization_id']]
        if student_id:ensure_student_scope(conn,user,student_id);sql+=' AND id=?';params.append(student_id)
        candidates=rows(conn,sql+' LIMIT 500',params);created=[]
        for student in candidates:
            s=student['id']
            gaps=rows(conn,'''SELECT sk.id,sk.name,AVG(ev.score) score FROM skill_evidence ev JOIN skills sk ON sk.id=ev.skill_id WHERE ev.student_id=? GROUP BY sk.id,sk.name HAVING AVG(ev.score)<0.72 ORDER BY AVG(ev.score) LIMIT 3''',(s,))
            if not gaps:continue
            for gap in gaps:
                existing=row(conn,"SELECT id FROM recommendations WHERE student_id=? AND status='new' AND title=?",(s,'Refuerzo: '+gap['name']))
                if existing:continue
                rid=uid();score=max(.5,1-float(gap['score'] or 0))
                conn.execute('INSERT INTO recommendations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(rid,user['organization_id'],s,'rules-demo-v1','skill_gap','Refuerzo: '+gap['name'],'Actividad práctica guiada: '+gap['name'],'La evidencia observada indica una oportunidad de mejora en '+gap['name']+'. Promedio actual: '+str(round(float(gap['score']),2)), 'Cerrar brecha de competencia','high' if score>.5 else 'medium',round(score,3),'new',now_iso(),None));created.append(rid)
        audit(conn,user['organization_id'],user['id'],'recommendations.generated','recommendations',str(len(created)));conn.commit()
        return {'created':len(created),'ids':created,'mode':'rules-demo','notice':'Sugerencias basadas en reglas y evidencias sintéticas. Requieren revisión humana.'}
    finally:conn.close()

@app.get(API+'/ml/models/{model_id}/card')
def model_card(model_id:str,user=Depends(get_current_user)):
    require_permission(user,'models:read');conn=connect()
    try:
        m=row(conn,'SELECT m.*,d.name dataset_name,d.version dataset_version,d.checksum dataset_checksum,d.source dataset_source FROM model_versions m LEFT JOIN datasets d ON d.id=m.dataset_id WHERE m.id=? AND m.organization_id=?',(model_id,user['organization_id']))
        if not m:raise HTTPException(404,'Modelo no encontrado')
        return {'model':m,'metrics':as_json(m['metrics_json'],{}),'limitations':['Entrenamiento con datos DEMO sintéticos','No demuestra validez predictiva en población institucional','Revisión humana obligatoria','No usar para calificaciones, sanciones o exclusiones automáticas'],'intended_use':'Pruebas de ingeniería y visualización del ciclo MLOps'}
    finally:conn.close()

@app.post(API+'/ml/models/{model_id}/rollback')
def rollback_model(model_id:str,user=Depends(require_roles('admin','superadmin'))):
    conn=connect()
    try:
        target=row(conn,'SELECT * FROM model_versions WHERE id=? AND organization_id=?',(model_id,user['organization_id']))
        if not target:raise HTTPException(404,'Modelo no encontrado')
        if target['approval_status']!='approved' or not target['artifact_path'] or not Path(target['artifact_path']).exists():raise HTTPException(409,'El modelo de rollback debe estar aprobado y tener artefacto disponible')
        conn.execute("UPDATE model_versions SET stage='archived' WHERE organization_id=? AND stage='production'",(user['organization_id'],))
        conn.execute("UPDATE model_versions SET stage='production' WHERE id=?",(model_id,))
        audit(conn,user['organization_id'],user['id'],'model.rollback','model_versions',model_id);conn.commit()
        return {'ok':True,'active_version':target['version'],'stage':'production','rollback':True}
    finally:conn.close()

@app.get(API+'/ml/monitoring')
def ml_monitoring(user=Depends(get_current_user)):
    require_permission(user,'models:read');conn=connect()
    try:
        active=row(conn,'SELECT id,model_name,version,stage,created_at FROM model_versions WHERE organization_id=? AND stage=\'production\' ORDER BY created_at DESC LIMIT 1',(user['organization_id'],))
        predictions=rows(conn,'SELECT task,COUNT(*) count,ROUND(AVG(score),4) mean,MIN(score) min,MAX(score) max FROM predictions WHERE organization_id=? GROUP BY task',(user['organization_id'],))
        latest_runs=rows(conn,'SELECT id,status,loss,started_at,finished_at,error FROM model_runs WHERE organization_id=? ORDER BY started_at DESC LIMIT 10',(user['organization_id'],))
        return {'active_model':active,'prediction_distribution':predictions,'recent_runs':latest_runs,'drift_status':'not_assessed','notice':'No se puede declarar drift estable sin etiquetas reales y ventanas históricas representativas. Las métricas DEMO no son monitorización productiva.'}
    finally:conn.close()

@app.get(API+'/admin/roles')
def admin_roles(user=Depends(require_roles('admin','superadmin','auditor'))):
    conn=connect()
    try:
        result=[]
        for r in rows(conn,'SELECT * FROM roles ORDER BY code'):
            r['permissions']=[x['code'] for x in rows(conn,'SELECT p.code FROM role_permissions rp JOIN permissions p ON p.id=rp.permission_id WHERE rp.role_id=?',(r['id'],))]
            result.append(r)
        return {'items':result}
    finally:conn.close()

@app.get(API+'/admin/users/{user_id}/activity')
def user_activity(user_id:str,user=Depends(require_roles('admin','superadmin','auditor'))):
    conn=connect()
    try:
        if not row(conn,'SELECT id FROM users WHERE id=? AND organization_id=?',(user_id,user['organization_id'])):raise HTTPException(404,'Usuario no encontrado')
        return {'items':rows(conn,'SELECT action,resource,resource_id,result,occurred_at FROM audit_logs WHERE actor_id=? AND organization_id=? ORDER BY occurred_at DESC LIMIT 200',(user_id,user['organization_id']))}
    finally:conn.close()

@app.get(API+'/system/readiness')
def readiness(user=Depends(require_roles('admin','superadmin','auditor'))):
    conn=connect()
    try:
        checks={'database':'ok','seed_data':'ok' if conn.execute('SELECT COUNT(*) FROM students').fetchone()[0]>=10 else 'warning','jwt_secret':'warning' if os.getenv('EDUMASTER_JWT_SECRET','local-demo-secret-change-this-before-deployment')=='local-demo-secret-change-this-before-deployment' else 'configured','environment':os.getenv('EDUMASTER_ENV','development'),'storage':'local-filesystem','realtime':'websocket+sse','ml_dependencies':'optional'}
        production_blockers=['Configurar PostgreSQL administrado y migraciones','Configurar Redis/broker y workers duraderos','Configurar proveedor de identidad/correo para recuperación','Configurar HTTPS, secretos y almacenamiento cifrado','Validar datos reales autorizados, consentimiento y sesgo','Configurar monitorización externa, backup remoto y restauración probada']
        return {'checks':checks,'production_blockers':production_blockers,'production_ready':False,'updated_at':now_iso()}
    finally:conn.close()
