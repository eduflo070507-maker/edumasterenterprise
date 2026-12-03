from __future__ import annotations
import os, jwt, uuid
from datetime import datetime, timedelta, timezone
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from .db import connect

SECRET=os.getenv('EDUMASTER_JWT_SECRET','local-demo-secret-change-this-before-deployment')
if os.getenv('EDUMASTER_ENV','development').lower()=='production' and (SECRET=='local-demo-secret-change-this-before-deployment' or len(SECRET)<32):
    raise RuntimeError('En producción configura EDUMASTER_JWT_SECRET con al menos 32 caracteres aleatorios.')
ALGORITHM='HS256'
TOKEN_MINUTES=int(os.getenv('EDUMASTER_TOKEN_MINUTES','30'))
bearer=HTTPBearer(auto_error=False)

def create_access_token(user: dict):
    now=datetime.now(timezone.utc)
    payload={'sub':user['id'],'org':user['organization_id'],'role':user['role'],'iat':now,'exp':now+timedelta(minutes=TOKEN_MINUTES),'iss':'edumaster.ai','jti':str(uuid.uuid4())}
    return jwt.encode(payload,SECRET,algorithm=ALGORITHM)

def get_current_user(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not credentials: raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,detail='Se requiere iniciar sesión')
    try:
        payload=jwt.decode(credentials.credentials,SECRET,algorithms=[ALGORITHM],issuer='edumaster.ai')
    except jwt.ExpiredSignatureError: raise HTTPException(401,'La sesión expiró. Inicia sesión nuevamente.')
    except jwt.PyJWTError: raise HTTPException(401,'Token inválido')
    conn=connect()
    try:
        if conn.execute('SELECT 1 FROM revoked_tokens WHERE jti=?',(payload.get('jti'),)).fetchone(): raise HTTPException(401,'La sesión fue cerrada. Inicia sesión nuevamente.')
        user=conn.execute('SELECT id,organization_id,email,full_name,role,status,must_change_password FROM users WHERE id=?',(payload.get('sub'),)).fetchone()
    finally: conn.close()
    if not user or user['status']!='active': raise HTTPException(401,'La cuenta no está activa')
    result=dict(user)
    if result.get('must_change_password') and request.url.path not in ('/api/v1/auth/change-password','/api/v1/auth/logout'):
        raise HTTPException(403,'Debes cambiar tu contraseña temporal antes de acceder a los módulos.')
    return result

def require_roles(*roles):
    def dependency(user=Depends(get_current_user)):
        if user['role'] not in roles and user['role'] != 'superadmin': raise HTTPException(403,'No tienes permisos para realizar esta operación')
        return user
    return dependency


def has_permission(user: dict, code: str) -> bool:
    conn=connect()
    try:
        rows=conn.execute('SELECT p.code FROM role_permissions rp JOIN permissions p ON p.id=rp.permission_id WHERE rp.role_id=?',(user['role'],)).fetchall()
        allowed={r['code'] for r in rows}
        return '*' in allowed or code in allowed or code.split(':')[0]+':*' in allowed
    finally: conn.close()
