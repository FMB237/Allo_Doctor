from fastapi import APIRouter, Depends, HTTPException, status, Response, Request
from fastapi.security import OAuth2PasswordRequestForm
from fastapi.responses import RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
import secrets
from datetime import datetime, timedelta

from app.database import get_db
from app import models, schemas
from app.auth_utils import hash_password, verify_password, create_access_token, get_current_user
from app.services.email_service import send_email, verification_email_template, password_reset_email_template

router = APIRouter()

@router.post("/register", status_code=status.HTTP_201_CREATED)
async def register(request: Request, user_data: schemas.UserCreate, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).where(models.User.email == user_data.email))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    try:
        user_role = models.UserRole(user_data.role.lower())
    except (ValueError, TypeError):
        user_role = models.UserRole.PATIENT

    verification_token = secrets.token_urlsafe(32)
    verification_expires = datetime.utcnow() + timedelta(hours=24)

    new_user = models.User(
        full_name=user_data.full_name,
        email=user_data.email,
        hashed_password=hash_password(user_data.password),
        role=user_role.value,
        is_verified=False,
        verification_token=verification_token,
        verification_expires=verification_expires
    )
    db.add(new_user)
    await db.flush()

    if user_role == models.UserRole.DOCTOR:
        if not user_data.specialization:
            raise HTTPException(status_code=400, detail="Specialization is required for doctors")
        result = await db.execute(select(models.DoctorProfile).where(models.DoctorProfile.user_id == new_user.id))
        existing = result.scalar_one_or_none()
        if not existing:
            doctor_profile = models.DoctorProfile(
                user_id=new_user.id,
                specialization=user_data.specialization,
                bio="New doctor profile"
            )
            db.add(doctor_profile)

    await db.commit()
    await db.refresh(new_user)

    # Send verification email
    base_url = str(request.base_url).rstrip('/')
    verification_link = f"{base_url}/verify-email?token={verification_token}"
    html = verification_email_template(new_user.full_name, verification_link)
    await send_email(new_user.email, "Vérifiez votre email - Allo Doctor", html)

    return {"message": "User registered successfully. Please verify your email.", "user_id": new_user.id, "role": new_user.role}

@router.post("/login")
async def login(response: Response, form_data: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).where(models.User.email == form_data.username))
    user = result.scalar_one_or_none()

    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Incorrect email or password")

    if not user.is_verified:
        raise HTTPException(status_code=403, detail="Email not verified. Please verify your email first.")

    access_token = create_access_token(data={"sub": user.email, "role": user.role})
    response.set_cookie(key="access_token", value=access_token, httponly=True, samesite="lax", max_age=60*60*24)
    return {
        "message": "Login successful",
        "access_token": access_token,
        "user": {"full_name": user.full_name, "role": user.role}
    }

@router.get("/me")
async def read_users_me(current_user: models.User = Depends(get_current_user)):
    return {
        "id": current_user.id,
        "full_name": current_user.full_name,
        "email": current_user.email,
        "role": current_user.role,
        "is_verified": current_user.is_verified
    }

@router.get("/api/verify-email")
async def verify_email_token(token: str, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(models.User).where(models.User.verification_token == token))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid verification token")
    if user.verification_expires and user.verification_expires < datetime.utcnow():
        raise HTTPException(status_code=400, detail="Verification token expired")
    user.is_verified = True
    user.verification_token = None
    user.verification_expires = None
    await db.commit()
    return {"message": "Email verified successfully. You can now login."}

@router.post("/forgot-password/request")
async def forgot_password_request(request: Request, payload: dict, db: AsyncSession = Depends(get_db)):
    email = payload.get("email")
    if not email:
        raise HTTPException(status_code=400, detail="Email required")
    result = await db.execute(select(models.User).where(models.User.email == email))
    user = result.scalar_one_or_none()
    if not user:
        # Don't reveal if email exists
        return {"message": "If the email exists, a reset link has been sent."}
    reset_token = secrets.token_urlsafe(32)
    reset_expires = datetime.utcnow() + timedelta(hours=1)
    user.reset_token = reset_token
    user.reset_expires = reset_expires
    await db.commit()
    base_url = str(request.base_url).rstrip('/')
    reset_link = f"{base_url}/reset-password?token={reset_token}"
    html = password_reset_email_template(user.full_name, reset_link)
    await send_email(user.email, "Réinitialisation de mot de passe - Allo Doctor", html)
    return {"message": "If the email exists, a reset link has been sent."}

@router.post("/reset-password")
async def reset_password(payload: dict, db: AsyncSession = Depends(get_db)):
    token = payload.get("token")
    new_password = payload.get("new_password")
    if not token or not new_password:
        raise HTTPException(status_code=400, detail="Token and new password required")
    result = await db.execute(select(models.User).where(models.User.reset_token == token))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid reset token")
    if user.reset_expires and user.reset_expires < datetime.utcnow():
        raise HTTPException(status_code=400, detail="Reset token expired")
    user.hashed_password = hash_password(new_password)
    user.reset_token = None
    user.reset_expires = None
    await db.commit()
    return {"message": "Password reset successful"}

@router.get("/redirect")
async def auth_redirect(current_user: models.User = Depends(get_current_user)):
    role = current_user.role
    if role == models.UserRole.ADMIN.value:
        return RedirectResponse(url="/admin/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    elif role == models.UserRole.DOCTOR.value:
        return RedirectResponse(url="/doctor/dashboard", status_code=status.HTTP_303_SEE_OTHER)
    else:
        return RedirectResponse(url="/patient/dashboard", status_code=status.HTTP_303_SEE_OTHER)
