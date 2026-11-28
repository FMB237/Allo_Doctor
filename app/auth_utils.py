from passlib.context import CryptContext
from jose import JWTError, jwt
from datetime import datetime, timedelta, timezone
import hashlib
from fastapi import Depends, HTTPException, status, Request
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.database import get_db
from app import models

# ========== Password Hashing Tools ==========
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

def hash_password(password: str) -> str:
    return pwd_context.hash(password[:72])

def is_strong_password(password: str) -> bool:
    if len(password) < 8:
        return False
    has_upper = any(c.isupper() for c in password)
    has_lower = any(c.islower() for c in password)
    has_digit = any(c.isdigit() for c in password)
    return has_upper and has_lower and has_digit

def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password[:72], hashed_password)

# ========== JWT Configuration ==========
SECRET_KEY = "85ae72460af690743f351987085f721387563d7c6f4862dfce6197b4630919ca"
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def decode_access_token(token: str):
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        return payload if payload else None
    except JWTError:
        return None

# ========== Shared Dependency (used by ALL routers) ==========
async def get_current_user(request: Request, db: AsyncSession = Depends(get_db)):
    """
    This dependency is used by doctors.py, appointments.py, sse.py, etc.
    That's why it MUST live here in auth_utils.py, NOT in routers/auth.py
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    # Try cookie first, fallback to Authorization header
    token = request.cookies.get("access_token")
    if not token:
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ", 1)[1]
    if not token:
        raise credentials_exception
    payload = decode_access_token(token)
    if payload is None:
        raise credentials_exception
    
    email: str = payload.get("sub")
    if email is None:
        raise credentials_exception
        
    result = await db.execute(select(models.User).where(models.User.email == email))
    user = result.scalar_one_or_none()
    if user is None:
        raise credentials_exception
    return user

# ========== Email Verification Helpers ==========
def token_fingerprint(token: str) -> str:
    """
    Short, non-reversible fingerprint of a verification token.
    Used to remember "this exact link was already used" without storing
    the raw token in a cookie.
    """
    return hashlib.sha256(token.encode()).hexdigest()

def _utc_now_comparable_to(value: datetime) -> datetime:
    """
    Return a UTC 'now' that can be compared with `value`.
    SQLite drops timezone info, so stored datetimes come back naive while
    PostgreSQL returns them timezone-aware. This keeps both comparisons valid.
    """
    now_utc = datetime.now(timezone.utc)
    return now_utc if value.tzinfo is not None else now_utc.replace(tzinfo=None)

async def verify_email_token(db: AsyncSession, token: str) -> tuple[bool, str]:
    """
    Verify an account using its email verification token.
    Returns (success, message). On success the account is flagged as verified
    and the token is cleared so the link cannot be replayed.
    """
    if not token:
        return False, "Aucun token de vérification fourni."

    result = await db.execute(select(models.User).where(models.User.verification_token == token))
    user = result.scalar_one_or_none()
    if user is None:
        return False, "Lien de vérification invalide ou déjà utilisé."

    if user.verification_expires and user.verification_expires < _utc_now_comparable_to(user.verification_expires):
        return False, "Ce lien de vérification a expiré. Veuillez vous réinscrire."

    user.is_verified = True
    user.verification_token = None
    user.verification_expires = None
    await db.commit()
    return True, "Votre email a été vérifié avec succès. Vous pouvez maintenant vous connecter."

# ========== Role-based dependencies ==========
def require_admin(current_user: models.User = Depends(get_current_user)):
    if current_user.role != models.UserRole.ADMIN.value:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required")
    return current_user
