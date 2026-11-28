from fastapi import APIRouter, Request, Depends
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from app.auth_utils import get_current_user, require_admin, verify_email_token, token_fingerprint
from app.database import get_db
from app import models

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")

@router.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(
        request=request, 
        name="index.html", 
        context={"message": "Allo Doctor: Classic Mode Active! 🩺"}
    )

@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse(request=request, name="login.html")

@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    return templates.TemplateResponse(request=request, name="register.html")

@router.get("/register/success", response_class=HTMLResponse)
async def register_success(request: Request):
    return templates.TemplateResponse(request=request, name="register_success.html")

@router.get("/patient/dashboard", response_class=HTMLResponse)
async def patient_dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="patient_dashboard.html")

@router.get("/doctor/dashboard", response_class=HTMLResponse)
async def doctor_dashboard(request: Request):
    return templates.TemplateResponse(request=request, name="doctor_dashboard.html", context={})

@router.get("/admin/dashboard", response_class=HTMLResponse)
async def admin_dashboard(request: Request, admin_user: models.User = Depends(require_admin)):
    return templates.TemplateResponse(request=request, name="admin_dashboard.html", context={"user": admin_user})

@router.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(request: Request):
    return templates.TemplateResponse(request=request, name="email_verification.html")

@router.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(request: Request):
    return templates.TemplateResponse(request=request, name="password_reset.html")

@router.get("/verify-email", response_class=HTMLResponse)
async def verify_email_page(request: Request, token: str = "", db: AsyncSession = Depends(get_db)):
    # Verification happens server-side on page load: no client-side fetch,
    # no extra round-trip, and the token is consumed exactly once.
    success, message = await verify_email_token(db, token)

    # The token is cleared after use, so refreshing the page would look like a
    # failure. A short-lived cookie holding the fingerprint of the token we
    # just verified lets us still show the success state -- but only for that
    # exact link, so a bogus or expired link still shows the real error.
    fingerprint = token_fingerprint(token) if token else ""
    if not success and fingerprint and request.cookies.get("email_verified") == fingerprint:
        success = True
        message = "Votre email a déjà été vérifié. Vous pouvez vous connecter."

    response = templates.TemplateResponse(
        request=request,
        name="verify_email.html",
        context={"status": "success" if success else "error", "message": message},
    )
    if success and fingerprint:
        response.set_cookie("email_verified", fingerprint, httponly=True, samesite="lax", max_age=600)
    return response
