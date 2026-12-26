from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from websocket_manager import manager
from sqlalchemy.orm import Session
from typing import List
import models
import crud
import schemas
from database import get_db, SessionLocal
from typing import Optional
from firebase_push import send_push_to_token
from firebase_auth import (
    get_optional_firebase_claims,
    get_verified_firebase_claims,
    verify_firebase_token_or_none,
)
from starlette.concurrency import run_in_threadpool
from firebase_storage import get_storage_bucket
from datetime import datetime, UTC, date, timedelta
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from contextlib import asynccontextmanager
from zoneinfo import ZoneInfo
from urllib.parse import unquote
import uuid
import solapi_alimtalk
import os
import hmac
import re

APP_ENV = os.getenv("APP_ENV", "local")

scheduler = BackgroundScheduler(timezone=ZoneInfo("Asia/Seoul"))


def send_table_out_pushes(
    company_id: str,
    table_id: str,
    tablename: str,
):
    db = SessionLocal()

    try:
        users = crud.get_users_by_company(db, company_id)
        push_targets = [
            {"user_id": user.id, "fcmtoken": user.fcmtoken}
            for user in users
            if user.fcmtoken and user.is_push_on is not False
        ]
    finally:
        db.close()

    invalid_user_ids = []

    for target in push_targets:
        try:
            send_push_to_token(
                token=target["fcmtoken"],
                title="테이블 아웃 알림",
                body=f"{tablename} 테이블이 아웃 처리되었습니다.",
                data={
                    "type": "table_out",
                    "table_id": table_id,
                    "company_id": company_id,
                    "tablename": tablename,
                },
            )
        except Exception as e:
            print(f"푸시 발송 실패 user_id: {target['user_id']}: {e}")

            if is_invalid_fcm_token_error(e):
                invalid_user_ids.append(target["user_id"])

    clear_invalid_fcm_tokens(invalid_user_ids)


def send_table_in_pushes(
    company_id: str,
    table_id: str,
    tablename: str,
):
    db = SessionLocal()

    try:
        users = crud.get_users_by_company(db, company_id)
        push_targets = [
            {"user_id": user.id, "fcmtoken": user.fcmtoken}
            for user in users
            if user.fcmtoken and user.is_push_on is not False
        ]
    finally:
        db.close()

    invalid_user_ids = []

    for target in push_targets:
        try:
            send_push_to_token(
                token=target["fcmtoken"],
                title="테이블 입장 알림",
                body=f"{tablename} 테이블에 입장하였습니다.",
                data={
                    "type": "table_in",
                    "table_id": table_id,
                    "company_id": company_id,
                    "tablename": tablename,
                },
            )
        except Exception as e:
            print(f"푸시 발송 실패 user_id: {target['user_id']}: {e}")

            if is_invalid_fcm_token_error(e):
                invalid_user_ids.append(target["user_id"])

    clear_invalid_fcm_tokens(invalid_user_ids)


def send_reservation_cancelled_push(company_id: str, table_id: str, tablename: str):
    db = SessionLocal()
    try:
        users = crud.get_users_by_company(db, company_id)
        push_targets = {}
        for user in users:
            if (
                user.role in {"owner", "admin", "user"}
                and user.fcmtoken
                and user.is_push_on is not False
            ):
                push_targets.setdefault(user.fcmtoken, []).append(user.id)
    finally:
        db.close()

    invalid_user_ids = []
    for token, user_ids in push_targets.items():
        try:
            send_push_to_token(
                token=token,
                title="확정 예약 취소",
                body=f"{tablename} 테이블의 확정 예약이 취소되었습니다.",
                data={
                    "type": "reservation_cancelled",
                    "table_id": table_id,
                    "company_id": company_id,
                },
            )
        except Exception as e:
            print(f"예약 취소 푸시 발송 실패 user_ids: {user_ids}: {e}")
            if is_invalid_fcm_token_error(e):
                invalid_user_ids.extend(user_ids)

    clear_invalid_fcm_tokens(invalid_user_ids)


def send_reservation_registered_push(company_id: str, table_id: str, tablename: str):
    db = SessionLocal()
    try:
        users = crud.get_users_by_company(db, company_id)
        push_targets = {}
        for user in users:
            if (
                user.role in {"owner", "admin", "user"}
                and user.fcmtoken
                and user.is_push_on is not False
            ):
                push_targets.setdefault(user.fcmtoken, []).append(user.id)
    finally:
        db.close()

    invalid_user_ids = []
    for token, user_ids in push_targets.items():
        try:
            send_push_to_token(
                token=token,
                title="예약 등록",
                body=f"{tablename} 테이블에 예약이 등록되었습니다.",
                data={
                    "type": "reservation_registered",
                    "table_id": table_id,
                    "company_id": company_id,
                },
            )
        except Exception as e:
            print(f"예약 등록 푸시 발송 실패 user_ids: {user_ids}: {e}")
            if is_invalid_fcm_token_error(e):
                invalid_user_ids.extend(user_ids)

    clear_invalid_fcm_tokens(invalid_user_ids)


def send_fixed_alimtalks(jobs: list[dict]):
    # 예약 확정 알림톡 (전체 수락과 같은 템플릿)
    for job in jobs:
        if not job["phone"]:
            print("알림톡 번호 없음.")
            continue
        solapi_alimtalk.send_alimtalk(
            job["phone"],
            "KA01TP261207035555213O3ktS52zh0A",
            "KA01PF260917045443138PqRAzw6E07o",
            {
                "#{매장명}": job["company_name"],
                "#{테이블이름}": job["tablename"],
                "#{예약시간}": format_alimtalk_time(job["reservation_time"]),
            },
        )


def run_auto_allow_bids():
    db = SessionLocal()  # 스케줄러: http 요청 아님. 그래서 직접 db 연결을 만든다.
    try:
        alimtalk_jobs = crud.auto_allow_bids(db, datetime.now(crud.KST))
    except Exception as e:
        db.rollback()
        print(f"[Auto Allow Error] {e}")
        return
    finally:
        db.close()
    # 웹소켓은 보내지 않는다. 프런트는 새로고침 시 반영.
    if alimtalk_jobs:
        print(f"[Auto Allow] fixed={len(alimtalk_jobs)}")
    send_fixed_alimtalks(alimtalk_jobs)


def run_auto_shift():
    db = SessionLocal()
    try:
        noshow_jobs, fixed_jobs = crud.auto_shift_reservations(db)
    except Exception as e:
        db.rollback()
        print(f"[Auto Shift Error] {e}")
        return
    finally:
        db.close()
    if noshow_jobs or fixed_jobs:
        print(f"[Auto Shift] noshow_alimtalk={len(noshow_jobs)}, fixed={len(fixed_jobs)}")
    # 직원 노쇼 처리와 같은 노쇼 알림톡
    for job in noshow_jobs:
        solapi_alimtalk.send_alimtalk(
            job["phone"],
            "KA01TP26091800592800836Ki9hg280T",
            "KA01PF260917045443138PqRAzw6E07o",
            {"#{매장명}": job["company_name"], "#{테이블번호}": job["tablename"]},
        )
    send_fixed_alimtalks(fixed_jobs)


def start_scheduler():
    if scheduler.running:
        return

    scheduler.add_job(
        run_expired_timer_check,
        "interval",
        seconds=30,
        id="expired_timer_check",
        replace_existing=True,
    )
    scheduler.add_job(
        run_daily_reset,
        CronTrigger(hour=14, minute=0, timezone=ZoneInfo("Asia/Seoul")),
        id="daily_reset",
        replace_existing=True,
    )
    scheduler.add_job(
        run_auto_allow_bids,
        CronTrigger(minute="*", timezone=ZoneInfo("Asia/Seoul")),
        id="auto_allow_bids",
        replace_existing=True,
        misfire_grace_time=30,
    )
    scheduler.add_job(
        run_auto_shift,
        "interval",
        seconds=30,
        id="auto_shift",
        replace_existing=True,
    )
    scheduler.start()
    print("[Scheduler] expired timer checker started")
    print("[Scheduler] daily reset scheduled at 14:00 KST")
    print("[Scheduler] auto allow / auto shift started")


@asynccontextmanager
async def lifespan(app: FastAPI):
    start_scheduler()

    try:
        yield
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
            print("[Scheduler] shutdown")


app = FastAPI(lifespan=lifespan)
### 웹 개발 때문에 잠시
cors_allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ALLOWED_ORIGINS",
        "https://tablebid.kr,https://tablebid-chi.vercel.app",
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_allowed_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)


# =====================
# COMPANY API
# =====================
@app.post("/companies", response_model=schemas.CompanyResponse)
def create_company(
    company: schemas.CompanyCreate,  # schema로 검사 진행 (클라이언트에서 데이터가 들어오거나 나갈 때) 입구 문지기 역할임.
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if db_user.company_id is not None:
        raise HTTPException(status_code=404, detail="Already belongs to other Company")
    return crud.create_company(db, company, db_user)


@app.get("/companies/{company_id}", response_model=schemas.CompanyResponse)
def read_company(
    company_id: str,
    firebase_claims: Optional[dict] = Depends(get_optional_firebase_claims),
    db: Session = Depends(get_db),
):
    db_company = crud.get_company(db, company_id)

    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    # 손님도 조회하는 API라 공개 유지. invite_code는 해당 매장 owner/admin에게만 노출
    if firebase_claims is not None:
        db_user = crud.get_user(db, firebase_claims["uid"])
        if (
            db_user is not None
            and db_user.company_id == company_id
            and db_user.role in {"owner", "admin"}
        ):
            return db_company
    return _company_response_without_invite_code(db_company)


@app.get("/companies", response_model=list[schemas.CompanyResponse])
def read_companies(db: Session = Depends(get_db)):
    return [
        _company_response_without_invite_code(db_company)
        for db_company in crud.get_companies(db)
    ]


@app.patch(
    "/companies/{company_id}/modify-section", response_model=schemas.CompanyResponse
)
def modify_section(
    company_id: str,
    section_change: schemas.ChangeSection,  # FASTAPI에서는 이 줄이 검증, 변환까지 해줌.
    firebase_claim: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user = crud.get_user(db, firebase_claim["uid"])
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_staff = user.company_id == company_id
    if not is_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")
    db_company = crud.modify_section(db, company_id, section_change)

    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return db_company


FLOOR_PLAN_CONTENT_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}
FLOOR_PLAN_MAX_BYTES = 5 * 1024 * 1024


def is_valid_floor_plan_signature(content_type: str, header: bytes) -> bool:
    if content_type == "image/jpeg":
        return header.startswith(b"\xff\xd8\xff")
    if content_type == "image/png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/webp":
        return header.startswith(b"RIFF") and header[8:12] == b"WEBP"
    return False


@app.post(
    "/companies/{company_id}/floor-image",
    response_model=schemas.CompanyResponse,
)
def upload_company_floor_plan(
    company_id: str,
    file: UploadFile = File(...),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims.get("uid")
    db_user = crud.get_user(db, user_id) if user_id else None
    if db_user is None:
        raise HTTPException(status_code=403, detail="User not found")
    if db_user.company_id != company_id:
        raise HTTPException(status_code=403, detail="Company access denied")
    if db_user.role not in {"owner", "admin"}:
        raise HTTPException(status_code=403, detail="Admin access required")

    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    content_type = file.content_type or ""
    extension = FLOOR_PLAN_CONTENT_TYPES.get(content_type)
    if extension is None:
        raise HTTPException(
            status_code=400,
            detail="Only JPEG, PNG, and WebP images are allowed",
        )

    file.file.seek(0, 2)
    file_size = file.file.tell()
    file.file.seek(0)
    if file_size == 0:
        raise HTTPException(status_code=400, detail="Image file is empty")
    if file_size > FLOOR_PLAN_MAX_BYTES:
        raise HTTPException(status_code=413, detail="Image file exceeds 5 MB")

    header = file.file.read(12)
    file.file.seek(0)
    if not is_valid_floor_plan_signature(content_type, header):
        raise HTTPException(status_code=400, detail="Invalid image file")

    storage_path = f"companies/{company_id}/floor-plans/{uuid.uuid4()}.{extension}"
    try:
        bucket = get_storage_bucket()
        new_blob = bucket.blob(storage_path)
        new_blob.cache_control = "private, max-age=3600"
        new_blob.upload_from_file(file.file, content_type=content_type)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error))
    except Exception:
        raise HTTPException(status_code=502, detail="Failed to upload floor plan")

    old_storage_path = db_company.floor_image_path
    try:
        db_company.floor_image_path = storage_path
        db.commit()
        db.refresh(db_company)
    except Exception:
        db.rollback()
        try:
            new_blob.delete()
        except Exception as cleanup_error:
            print(f"Floor plan cleanup failed: {cleanup_error}")
        raise HTTPException(status_code=500, detail="Failed to save floor plan")

    expected_prefix = f"companies/{company_id}/floor-plans/"
    if old_storage_path and old_storage_path.startswith(expected_prefix):
        try:
            bucket.blob(old_storage_path).delete()
        except Exception as cleanup_error:
            print(f"Old floor plan cleanup failed: {cleanup_error}")

    return db_company


@app.get(
    "/companies/{company_id}/floor-image-url",
    response_model=schemas.FloorImageUrlResponse,
)
def get_company_floor_image_url(
    company_id: str,
    db: Session = Depends(get_db),
):
    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    if not db_company.floor_image_path:
        raise HTTPException(status_code=404, detail="Floor image not found")

    expected_prefix = f"companies/{company_id}/floor-plans/"
    if not db_company.floor_image_path.startswith(expected_prefix):
        raise HTTPException(status_code=500, detail="Invalid floor image path")

    try:
        blob = get_storage_bucket().blob(db_company.floor_image_path)
        if not blob.exists():
            raise HTTPException(status_code=404, detail="Floor image not found")
        expires_in = 15 * 60
        url = blob.generate_signed_url(
            version="v4",
            expiration=timedelta(seconds=expires_in),
            method="GET",
        )
    except HTTPException:
        raise
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error))
    except Exception:
        raise HTTPException(status_code=502, detail="Failed to create floor image URL")

    return {"url": url, "expires_in": expires_in}


@app.get("/companies/invite-code/{invite_code}", response_model=schemas.CompanyResponse)
def read_company_by_invite_code(
    invite_code: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_company = crud.get_company_by_invite_code(db, invite_code)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return db_company


@app.patch(
    "/companies/{company_id}/regenerate-invite-code",
    response_model=schemas.CompanyResponse,
)
def regenerate_invite_code(
    company_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff(db, firebase_claims, company_id, {"owner", "admin"})
    result = crud.regenerate_invite_code(db, company_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Company not found")

    return result


@app.patch(
    "/companies/{company_id}/upload-insta",
    response_model=schemas.CompanyResponse,
)
def upload_insta_url(
    company_id: str,
    insta_update: schemas.CompanyInstaUpdate,
    db: Session = Depends(get_db),
    firebase_claim: dict = Depends(get_verified_firebase_claims),
):
    user_id = firebase_claim["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_staff = db_user.company_id == company_id and db_user.role in {
        "owner",
        "admin",
        "user",
    }
    if not is_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")
    result = crud.update_company_insta(db, company_id, insta_update)
    if result is None:
        raise HTTPException(status_code=404, detail="Company not found")

    return result


@app.patch("/companies/{company_id}", response_model=schemas.CompanyResponse)
def update_company(
    company_id: str,
    company_update: schemas.CompanyUpdate,
    db: Session = Depends(get_db),
    firebase_claim: dict = Depends(get_verified_firebase_claims),
):
    db_user = crud.get_user(db, firebase_claim["uid"])
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_manager = db_user.company_id == company_id and db_user.role in {
        "owner",
        "admin",
    }
    if not is_manager:
        raise HTTPException(status_code=403, detail="Permission Denied")
    result = crud.update_company(db, company_id, company_update)
    if result is None:
        raise HTTPException(status_code=404, detail="Company not found")
    if result == "Sections Changed":
        raise HTTPException(status_code=409, detail="Sections Changed")

    return result


@app.post("/join-with-code", response_model=schemas.UserResponse)
def join_company_with_code(
    request: schemas.JoinCompanyWithCode,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if db_user.company_id is not None:
        raise HTTPException(status_code=409, detail="Already belongs to other company")
    result = crud.join_company_with_code(db, request, db_user)
    if result is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return result


@app.post(
    "/companies/{company_id}/add-section/{added_section}",
    response_model=schemas.CompanyResponse,
)
def add_section(
    company_id: str,
    added_section: str,
    db: Session = Depends(get_db),
    firebase_claim: dict = Depends(get_verified_firebase_claims),
):
    user = crud.get_user(db, firebase_claim["uid"])
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_owner = user.company_id == company_id and user.role in {"owner", "admin"}
    if not is_owner:
        raise HTTPException(status_code=403, detail="Permission Denied")
    result = crud.add_section(db, company_id, added_section)
    if result == "Company not Exists":
        raise HTTPException(status_code=404, detail="Company not found")
    if result == "Section Already Exists":
        raise HTTPException(status_code=409, detail="Section Already Exists")

    return result


@app.post(
    "/companies/{company_id}/remove-section/{removed_section}",
    response_model=schemas.CompanyResponse,
)
def delete_section(
    company_id: str,
    removed_section: str,
    db: Session = Depends(get_db),
    firebase_claim: dict = Depends(get_verified_firebase_claims),
):
    user = crud.get_user(db, firebase_claim["uid"])
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_owner = user.company_id == company_id and user.role in {"owner", "admin"}
    if not is_owner:
        raise HTTPException(status_code=403, detail="Permission Denied")

    result = crud.delete_section(db, company_id, removed_section)

    if result == "Company not Exists":
        raise HTTPException(status_code=404, detail="Company not found")
    if result == "Section not Exists":
        raise HTTPException(status_code=404, detail="Section not Exists")

    return result


# =====================
# USER API
# =====================
@app.put("/users/me", response_model=schemas.UserResponse)
def ensure_current_user(
    user: schemas.UserBase,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    email = firebase_claims.get("email") or user.email

    try:
        return crud.ensure_user_profile(
            db,
            user_id,
            user.username,
            email,
            user.tablecardfields,
            user.fcmtoken,
            user.signup_from,
        )
    except crud.UserEmailConflictError:
        raise HTTPException(
            status_code=409,
            detail="Email is already linked to another user",
        )


@app.post("/users", response_model=schemas.UserResponse)
def create_user(
    user: schemas.UserCreate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    if user.id != firebase_claims["uid"]:
        raise HTTPException(status_code=403, detail="Permission Denied")
    db_user = crud.get_user(db, user.id)
    if db_user is not None:
        raise HTTPException(status_code=400, detail="User alreay exists")
    return crud.create_user(db, user)


@app.get("/users/{user_id}", response_model=schemas.UserResponse)
def read_user(
    user_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    # 본인 또는 같은 매장 직원만 조회 가능
    if user_id != firebase_claims["uid"]:
        _get_company_staff(db, firebase_claims, db_user.company_id)
    return db_user


@app.get("/companies/{company_id}/users", response_model=list[schemas.UserResponse])
def get_users_by_company(
    company_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff(db, firebase_claims, company_id)
    return crud.get_users_by_company(db, company_id)


@app.patch("/users/{user_id}", response_model=schemas.UserResponse)
def update_user(
    user_id: str,
    user_update: schemas.UserUpdate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    request_user_id = firebase_claims["uid"]
    request_user = crud.get_user(db, request_user_id)
    if request_user is None:
        raise HTTPException(status_code=404, detail="Request User not found")
    target_user = crud.get_user(db, user_id)
    if target_user is None:
        raise HTTPException(status_code=404, detail="Target User not found")
    is_oneself = request_user_id == user_id
    is_admin = (
        request_user.role in {"admin", "owner"}
        and request_user.company_id is not None
        and request_user.company_id == target_user.company_id
    )

    requested_fields = user_update.model_fields_set
    sensitive_fields = {"role", "company_id"}

    if requested_fields & sensitive_fields:
        if not is_admin:
            raise HTTPException(
                status_code=403,
                detail="Admin access required",
            )
    elif not (is_oneself or is_admin):
        raise HTTPException(status_code=403, detail="Permission Denied")

    db_user = crud.update_user(db, user_id, user_update)
    db.commit()
    db.refresh(db_user)
    return db_user


@app.delete("/users/{user_id}")
def delete_user(
    user_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    # 회원 탈퇴: 본인만 가능
    if user_id != firebase_claims["uid"]:
        raise HTTPException(status_code=403, detail="Permission Denied")
    result = crud.delete_user(db, user_id)
    if result is False:
        raise HTTPException(status_code=404, detail="User not found")
    return {"message": "User deleted successfully"}


@app.post("/users/set-customer", response_model=schemas.UserResponse)
def set_customer_role(
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user = crud.get_user(db, firebase_claims["uid"])

    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    if user.role is not None or user.company_id is not None:
        raise HTTPException(status_code=409, detail="Role already selected")

    user.role = "customer"
    db.commit()
    db.refresh(user)
    return user


@app.post("/verify-phonenumber", response_model=schemas.UserResponse)
def verify_phonenumber(
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user = crud.get_user(db, firebase_claims["uid"])

    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    phone_number = firebase_claims.get("phone_number")
    if not phone_number:
        raise HTTPException(status_code=400, detail="Verfied phonenumber not found")

    user.phonenumber = phone_number
    user.phone_verified = True
    db.commit()
    db.refresh(user)
    return user


@app.post("/remove/{target_user_id}", response_model=schemas.UserResponse)
def kick_user(
    target_user_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    requester = crud.get_user(db, user_id)
    if requester is None:
        raise HTTPException(status_code=404, detail="User not found")
    if requester.role != "owner":
        raise HTTPException(status_code=403, detail="Permission denied")
    target = crud.get_user(db, target_user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")

    is_same_company = (
        requester.company_id is not None
        and target.company_id is not None
        and requester.company_id == target.company_id
    )
    if not is_same_company:
        raise HTTPException(status_code=409, detail="Not a same company")
    crud.remove_user_chat_memberships(db, target.id)
    target.company_id = None
    target.role = None
    db.commit()
    db.refresh(target)
    return target


@app.post("/change-owner/{target_user_id}", response_model=schemas.UserResponse)
def change_owner(
    target_user_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    requester = crud.get_user(db, user_id)
    if requester is None:
        raise HTTPException(status_code=404, detail="User not found")
    if requester.role != "owner":
        raise HTTPException(status_code=403, detail="Permission denied")
    target = crud.get_user(db, target_user_id)
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")

    is_same_company = (
        requester.company_id is not None
        and target.company_id is not None
        and requester.company_id == target.company_id
    )
    if not is_same_company:
        raise HTTPException(status_code=409, detail="Not a same company")
    target.role = "owner"
    requester.role = "admin"
    db.commit()
    db.refresh(requester)
    return requester


@app.patch("/change-role/{staff_id}", response_model=schemas.UserResponse)
def change_role(
    staff_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]  # 사장놈
    owner = crud.get_user(db, user_id)
    if owner is None:
        raise HTTPException(status_code=404, detail="User not found")
    if owner.role != "owner":
        raise HTTPException(status_code=403, detail="Permission denied")
    staff = crud.get_user(db, staff_id)
    if staff is None:
        raise HTTPException(status_code=404, detail="User not found")

    is_same_company = (
        owner.company_id is not None
        and staff.company_id is not None
        and owner.company_id == staff.company_id
    )
    if not is_same_company:
        raise HTTPException(status_code=409, detail="Not a same company")

    if staff.role == "admin":
        staff.role = "user"
    else:
        staff.role = "admin"

    db.commit()
    db.refresh(staff)
    return staff


# =====================
# TABLE API
# =====================
@app.post("/tables", response_model=schemas.TableResponse)
def create_table(
    table: schemas.TableCreate,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    db_company = crud.get_company(db, table.company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    uid = firebase_claims["uid"]
    db_user = crud.get_user(db, uid)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_company_staff = db_user.company_id == db_company.id and db_user.role in {
        "owner",
        "admin",
        "user",
    }
    if not is_company_staff:
        raise HTTPException(status_code=409, detail="Permission denied")
    return crud.create_table(db, table)


@app.get("/tables/{table_id}", response_model=schemas.TableResponse)
def read_table(
    table_id: str,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    uid = firebase_claims["uid"]
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    db_user = crud.get_user(db, uid)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_company_staff = db_user.company_id == db_table.company_id and db_user.role in {
        "owner",
        "admin",
        "user",
    }
    if not is_company_staff:
        raise HTTPException(status_code=409, detail="Permission denied")

    return db_table


@app.get("/companies/{company_id}/tables", response_model=list[schemas.TableResponse])
def read_tables_by_company(
    company_id: str,
    section: Optional[str] = None,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    uid = firebase_claims["uid"]
    db_user = crud.get_user(db, uid)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_company_staff = db_user.company_id == company_id and db_user.role in {
        "owner",
        "admin",
        "user",
    }
    if not is_company_staff:
        raise HTTPException(status_code=409, detail="Permission denied")
    if section is not None:
        return crud.get_tables_by_company_and_section(db, company_id, section)
    return crud.get_tables_by_company(db, company_id)


@app.patch("/tables/{table_id}", response_model=schemas.TableResponse)
async def update_table(
    table_id: str,
    table_update: schemas.TableUpdate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    previous_status = db_table.status
    is_company_staff = db_user.company_id == db_table.company_id and db_user.role in {
        "owner",
        "admin",
        "user",
    }
    if not is_company_staff:
        raise HTTPException(status_code=409, detail="Permission Denied")
    table = crud.update_table(db, table_update, table_id)

    payload = schemas.TableResponse.model_validate(table).model_dump(mode="json")
    customer_payload = schemas.CustomerTableResponse.model_validate(table).model_dump(
        mode="json"
    )
    company_id = table.company_id
    background_tasks.add_task(
        manager.broadcast,
        company_id,
        {
            "type": "table_updated",
            "payload": payload,
            # db_table이라는 SQLAlchemy 객체를
            # TableResponse 스키마 형식에 맞게 읽어서
            # Pydantic 객체로 만들어라
            # 그다음에 json
        },
    )
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{company_id}",
        {
            "type": "table_updated",
            "payload": customer_payload,
        },
    )
    if previous_status == "available" and table.status == "inuse":
        background_tasks.add_task(
            send_table_in_pushes, company_id, table_id, table.tablename
        )
    return table


@app.delete("/tables/{table_id}")
def delete_table(
    table_id: str,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    is_company_staff = db_user.company_id == db_table.company_id and db_user.role in {
        "owner",
        "admin",
        "user",
    }
    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")
    result = crud.delete_table(db, table_id)
    if result is False:
        raise HTTPException(status_code=404, detail="Table not found")
    return {"message": "Table deleted successfully"}


@app.patch("/toggle-tables-bid")
def toggle_tables_bid(
    bid_toggle: schemas.BidToggle,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_company = crud.get_company(db, bid_toggle.company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    is_staff_company = db_user.company_id == db_company.id and db_user.role in {
        "admin",
        "owner",
        "user",
    }
    if not is_staff_company:
        raise HTTPException(status_code=403, detail="Permission Denied")
    db_tables = crud.get_tables_by_company(db, db_company.id)
    for table in db_tables:
        table.bid_available = bid_toggle.bid_available
    db.commit()
    return {"message": "toggle bid success"}


@app.patch("/set-tables-bid-end-at")
def set_tables_bid_end_at_all(
    bid_option: schemas.SetBidEndAtAll,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_company = crud.get_company(db, bid_option.company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    is_staff_company = db_user.company_id == db_company.id and db_user.role in {
        "admin",
        "owner",
        "user",
    }
    if not is_staff_company:
        raise HTTPException(status_code=403, detail="Permission Denied")
    db_tables = crud.get_tables_by_company(db, db_company.id)
    for table in db_tables:
        table.bid_end_at = bid_option.bid_end_at
    # Company.bid_end_at은 KST 기준 Time 컬럼이므로 KST 시각으로 변환해 저장한다.
    db_company.bid_end_at = (
        crud._as_utc(bid_option.bid_end_at).astimezone(crud.KST).time()
    )
    db.commit()
    return {"message": "set bid end at success"}


def format_alimtalk_time(value: Optional[datetime]) -> str:
    # DB 예약시간(UTC)을 알림톡용 KST 문자열로 변환. 빈 값은 SOLAPI가 거절할 수 있어 "-"
    if value is None:
        return "-"
    kst_time = crud._as_utc(value).astimezone(crud.KST)
    return f"{kst_time.month}월 {kst_time.day}일 {kst_time:%H:%M}"


@app.patch("/allow-all-bids/{company_id}")
async def allow_all_bids(
    company_id: str,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_company = crud.get_company(db, db_user.company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    if not (company_id == db_company.id and db_user.role in {"owner", "admin", "user"}):
        raise HTTPException(status_code=403, detail="Permission Denied")

    db_tables = (
        db.query(models.TableMaster)
        .filter(
            models.TableMaster.company_id == db_company.id,
            models.TableMaster.is_reserved.is_(False),
        )
        .with_for_update()
        .all()
    )

    for table in db_tables:
        top_bid = crud.get_top_bid(db, table.id)
        if top_bid is None:
            continue
        # delete_fixed_users_reservations와 같은 기준(번호, 빈 번호 제외)으로 삭제될 예약을 미리 알린다.
        reservations_to_delete = (
            db.query(models.Reservation)
            .filter(
                models.Reservation.customer_phone == top_bid.customer_phone,
                models.Reservation.id != top_bid.id,
            )
            .all()
            if top_bid.customer_phone
            else []
        )
        for deleted_reservation in reservations_to_delete:
            add_reservation_websocket_tasks(
                background_tasks,
                deleted_reservation.table.company_id,
                deleted_reservation,
                event_type="reservation_deleted",
            )
        changed_tables = crud.fix_top_bid(db, table, top_bid, db_user.id)

        payload = schemas.TableResponse.model_validate(table).model_dump(mode="json")
        customer_payload = schemas.CustomerTableResponse.model_validate(
            table
        ).model_dump(mode="json")
        background_tasks.add_task(
            manager.broadcast,
            table.company_id,
            {
                "type": "table_updated",
                "payload": payload,
            },
        )
        background_tasks.add_task(
            manager.broadcast,
            f"customer:{company_id}",
            {
                "type": "table_updated",
                "payload": customer_payload,
            },
        )
        add_reservation_websocket_tasks(
            background_tasks,
            table.company_id,
            top_bid,
        )

        for changed_table in changed_tables:
            payload = schemas.TableResponse.model_validate(changed_table).model_dump(
                mode="json"
            )
            customer_payload = schemas.CustomerTableResponse.model_validate(
                changed_table
            ).model_dump(mode="json")
            background_tasks.add_task(
                manager.broadcast,
                changed_table.company_id,
                {
                    "type": "table_updated",
                    "payload": payload,
                },
            )
            background_tasks.add_task(
                manager.broadcast,
                f"customer:{company_id}",
                {
                    "type": "table_updated",
                    "payload": customer_payload,
                },
            )

        if not top_bid.customer_phone:
            print("알림톡 번호 없음.")
        else:
            background_tasks.add_task(
                solapi_alimtalk.send_alimtalk,
                top_bid.customer_phone,
                "KA01TP261207035555213O3ktS52zh0A",
                "KA01PF260917045443138PqRAzw6E07o",
                {
                    "#{매장명}": db_company.name,
                    "#{테이블이름}": table.tablename,
                    "#{예약시간}": format_alimtalk_time(top_bid.reservation_time),
                },
            )
    db.commit()
    return {"message": "all top bid allowed"}


# 공개 테이블
@app.get(
    "/public/companies/{company_id}/tables",
    response_model=list[schemas.CustomerTableResponse],
)
def read_public_tables(company_id: str, db: Session = Depends(get_db)):
    return crud.get_tables_by_company(db, company_id)


@app.get(
    "/customer/tables/{table_id}",
    response_model=schemas.CustomerTableResponse,
)
def read_public_table(table_id: str, db: Session = Depends(get_db)):
    return crud.get_table(db, table_id)


# =====================
# BIDLIST API
# =====================
@app.post("/bid-lists", response_model=schemas.BidListResponse)
def create_bid_list(
    bid: schemas.BidListCreate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _, db_table = _get_company_staff_for_table(db, firebase_claims, bid.table_id)
    if db_table.company_id != bid.company_id:
        raise HTTPException(status_code=403, detail="Permission Denied")
    return crud.create_bid_list(db, bid)


@app.get("/bid-lists/{bid_id}", response_model=schemas.BidListResponse)
def read_bid_list(
    bid_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_bid = crud.get_bid_list(db, bid_id)
    if db_bid is None:
        raise HTTPException(status_code=404, detail="BID NOT FOUND")
    _get_company_staff(db, firebase_claims, db_bid.company_id)
    return db_bid


@app.get("/tables/{table_id}/bid-lists", response_model=list[schemas.BidListResponse])
def read_bid_lists(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_table(db, firebase_claims, table_id)
    db_bid = crud.get_bid_list_by_table(db, table_id)
    if db_bid is None:
        raise HTTPException(status_code=404, detail="BID NOT FOUND ON TABLE")
    return db_bid


@app.get("/bid-lists/{bid_id}", response_model=schemas.BidListResponse)
def update_bid_list(
    bid_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_bid = crud.get_bid_list(db, bid_id)
    if db_bid is None:
        raise HTTPException(status_code=404, detail="BID NOT FOUND")
    _get_company_staff(db, firebase_claims, db_bid.company_id)
    db_bid = crud.update_bid_list(db, bid_id)
    if db_bid is None:
        raise HTTPException(status_code=404, detail="BID NOT FOUND")
    return db_bid


@app.delete("/bid-list/{bid_id}")
def delete_bid(
    bid_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_bid = crud.get_bid_list(db, bid_id)
    if db_bid is None:
        raise HTTPException(status_code=404, detail="Bid not found")
    _get_company_staff(db, firebase_claims, db_bid.company_id)
    result = crud.delete_bid_list(db, bid_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Bid not found")
    if result is True:
        return {"message": "Bid deleted successfully"}


@app.get("/mybids", response_model=list[schemas.MyBidResponse])
def get_my_bids(
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")

    mybids = (
        db.query(models.Reservation)
        .filter(models.Reservation.customer_phone == db_user.phonenumber)
        .all()
    )

    for mybid in mybids:
        reservations_by_table = crud.get_reservations_by_table(db, mybid.table_id)
        mybid.table_name = mybid.table.tablename
        mybid.company_name = mybid.table.company.name

        reservations_by_table.sort(
            key=lambda bid: (-(bid.bid_price or 0), bid.created_at, bid.id)
        )
        mybid.rank = next(
            index
            for index, r in enumerate(reservations_by_table, start=1)
            if r.id == mybid.id
        )
        mybid.company_id = mybid.table.company_id
    return mybids


# =====================
# CATEGORY API
# =====================
@app.post("/categories", response_model=schemas.ItemCategoryResponse)
def create_category(
    category: schemas.ItemCategoryCreate,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if db_user.role not in {"owner", "admin", "user"}:
        raise HTTPException(status_code=403, detail="Permission Denied")
    return crud.create_item_category(db, category, db_user)


@app.get("/categories-by-company", response_model=list[schemas.ItemCategoryResponse])
def read_categories_by_company(
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None or db_user.role not in {"owner", "admin", "user"}:
        raise HTTPException(status_code=403, detail="Permission Denied")
    categories = crud.get_item_categories_by_company(db, db_user.company_id)
    if not categories:
        raise HTTPException(status_code=404, detail="Category not found")
    return categories


# @app.get("/categories", response_model=list[schemas.ItemCategoryResponse])
# def read_categories(db: Session = Depends(get_db)):
#     return crud.get_item_categories(db)


@app.patch("/categories/{category_id}", response_model=schemas.ItemCategoryResponse)
def update_categories(
    category_id: int,
    category_update: schemas.ItemCategoryUpdate,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None or db_user.role not in {"admin", "owner", "user"}:
        raise HTTPException(status_code=403, detail="Permission Denied")

    db_category = crud.update_item_category(
        db, category_update, category_id, db_user.company_id
    )

    if db_category is None:
        raise HTTPException(status_code=404, detail="Category not found")
    return db_category


# =====================
# ITEM API
# =====================
@app.post("/items", response_model=schemas.ItemResponse)
def create_item(
    item: schemas.ItemCreate,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None or db_user.role not in {"admin", "owner", "user"}:
        raise HTTPException(status_code=403, detail="Permission Denied")
    db_company = crud.get_company(db, db_user.company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    result = crud.create_item(db, item, db_user.company_id)
    if result == "Category not found":
        raise HTTPException(status_code=404, detail="Category not found")
    return result


@app.get("/items/{item_id}", response_model=schemas.ItemResponse)
def read_item(item_id: int, db: Session = Depends(get_db)):
    db_item = crud.get_item(item_id, db)
    if db_item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return db_item


@app.get("/companies/{company_id}/items", response_model=list[schemas.ItemResponse])
def read_items_by_company(
    company_id: str, category_id: Optional[int] = None, db: Session = Depends(get_db)
):
    if category_id is None:
        return crud.get_items_by_company(company_id, db)
    return crud.get_items_by_company_and_category(company_id, category_id, db)


@app.get("/categories/{category_id}/items", response_model=list[schemas.ItemResponse])
def read_items_by_category(
    category_id: int,
    company_region: Optional[str] = None,
    db: Session = Depends(get_db),
):
    return crud.get_items_by_category(db, category_id, company_region)


@app.patch("/items/{item_id}", response_model=schemas.ItemResponse)
def update_item(
    item_id: int,
    item_update: schemas.ItemUpdate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_item = crud.get_item(item_id, db)
    if db_item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    _get_company_staff(db, firebase_claims, db_item.company_id)
    db_item = crud.update_item(item_id, item_update, db)
    if db_item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    return db_item


@app.delete("/items/{item_id}")
def delete_item(
    item_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_item = crud.get_item(item_id, db)
    if db_item is None:
        raise HTTPException(status_code=404, detail="Item not found")
    _get_company_staff(db, firebase_claims, db_item.company_id)
    result = crud.delete_item(db, item_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Item not found")
    if result is True:
        return {"message": "Item deleted successfully"}


# =====================
# PURCHASE API
# =====================
def _get_company_staff_for_table(
    db: Session,
    firebase_claims: dict,
    table_id: str,
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    is_company_staff = (
        db_user.company_id == db_table.company_id
        and db_user.role in {"owner", "admin", "user"}
    )
    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")
    return db_user, db_table


def _get_company_staff(
    db: Session,
    firebase_claims: dict,
    company_id: Optional[str],
    roles: set[str] = frozenset({"owner", "admin", "user"}),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    is_company_staff = (
        company_id is not None
        and db_user.company_id == company_id
        and db_user.role in roles
    )
    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")
    return db_user


def _company_response_without_invite_code(
    db_company: models.Company,
) -> schemas.CompanyResponse:
    # 구버전 앱이 invite_code를 non-null String으로 파싱하므로 None 대신 ""로 숨김
    return schemas.CompanyResponse.model_validate(db_company).model_copy(
        update={"invite_code": ""}
    )


def _add_table_websocket_tasks(
    background_tasks: BackgroundTasks,
    db_table: models.TableMaster,
):
    staff_payload = schemas.TableResponse.model_validate(db_table).model_dump(mode="json")
    customer_payload = schemas.CustomerTableResponse.model_validate(
        db_table
    ).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast,
        db_table.company_id,
        {"type": "table_updated", "payload": staff_payload},
    )
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{db_table.company_id}",
        {"type": "table_updated", "payload": customer_payload},
    )


# @app.post("/purchases", response_model=schemas.TablePurchaseResponse)
# async def create_purchase(
#     purchase: schemas.TablePurchaseCreate,
#     background_tasks: BackgroundTasks,
#     db: Session = Depends(get_db),
# ):
#     # FK check
#     db_table = crud.get_table(db, purchase.table_id)
#     db_item = crud.get_item(purchase.item_id, db)

#     if db_table is None:
#         raise HTTPException(status_code=404, detail="Table not found")
#     if db_item is None:
#         raise HTTPException(status_code=404, detail="Item not found")

#     db_purchase = crud.create_purchase(db, purchase)
#     db.refresh(db_table)

#     payload = schemas.TableResponse.model_validate(db_table).model_dump(mode="json")
#     company_id = db_table.company_id

#     background_tasks.add_task(
#         manager.broadcast, company_id, {"type": "table_updated", "payload": payload}
#     )

#     return db_purchase


@app.post("/register-purchase")
async def register_purchase(
    purchases: schemas.PurchaseBatchCreate,
    background_tasks: BackgroundTasks,
    firebase_claim: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claim["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_table = crud.get_table(db, purchases.table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    if db_user.company_id != db_table.company_id or db_user.role not in {
        "owner",
        "admin",
        "user",
    }:
        raise HTTPException(status_code=403, detail="Permission denied")
    result = crud.register_purchase(db, purchases, db_user)
    if result == "ITEM NOT FOUND":
        raise HTTPException(status_code=404, detail="Item not found")
    if result == "SET MENU NOT FOUND":
        raise HTTPException(status_code=404, detail="Set menu not found")
    if result == "SET MENU ITEM NOT FOUND":
        raise HTTPException(status_code=404, detail="Set menu item not found")

    payload = schemas.TableResponse.model_validate(db_table).model_dump(mode="json")

    background_tasks.add_task(
        manager.broadcast,
        db_table.company_id,
        {
            "type": "table_updated",
            "payload": payload,
        },
    )
    return result


@app.get(
    "/tables/{table_id}/text-purchases",
    response_model=list[schemas.TableTextPurchaseResponse],
)
def read_text_purchases_by_table(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_table(db, firebase_claims, table_id)
    return crud.get_text_purchases_by_table(db, table_id)


@app.post(
    "/tables/{table_id}/text-purchases",
    response_model=schemas.TableTextPurchaseResponse,
)
async def create_text_purchase(
    table_id: str,
    purchase: schemas.TableTextPurchaseCreate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user, _ = _get_company_staff_for_table(db, firebase_claims, table_id)
    result = crud.create_text_purchase(db, table_id, purchase, db_user)
    if result is None:
        raise HTTPException(status_code=404, detail="Table not found")
    db_purchase, db_table = result
    _add_table_websocket_tasks(background_tasks, db_table)
    return db_purchase


@app.patch(
    "/text-purchases/{purchase_id}",
    response_model=schemas.TableTextPurchaseResponse,
)
async def update_text_purchase(
    purchase_id: int,
    purchase_update: schemas.TableTextPurchaseUpdate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_purchase = crud.get_text_purchase(db, purchase_id)
    if db_purchase is None:
        raise HTTPException(status_code=404, detail="Text purchase not found")
    _get_company_staff_for_table(db, firebase_claims, db_purchase.table_id)
    result = crud.update_text_purchase(db, purchase_id, purchase_update)
    if result is None:
        raise HTTPException(status_code=404, detail="Text purchase not found")
    updated_purchase, db_table = result
    _add_table_websocket_tasks(background_tasks, db_table)
    return updated_purchase


@app.delete("/text-purchases/{purchase_id}")
async def delete_text_purchase(
    purchase_id: int,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_purchase = crud.get_text_purchase(db, purchase_id)
    if db_purchase is None:
        raise HTTPException(status_code=404, detail="Text purchase not found")
    _get_company_staff_for_table(db, firebase_claims, db_purchase.table_id)
    db_table = crud.delete_text_purchase(db, purchase_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Text purchase not found")
    _add_table_websocket_tasks(background_tasks, db_table)
    return {"message": "Text purchase deleted successfully"}


@app.get("/purchases/{purchase_id}", response_model=schemas.TablePurchaseResponse)
def read_purchase(
    purchase_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_purchase = crud.get_purchase(db, purchase_id)
    if db_purchase is None:
        raise HTTPException(status_code=404, detail="Purchase not found")
    _get_company_staff_for_table(db, firebase_claims, db_purchase.table_id)
    return db_purchase


@app.get(
    "/tables/{table_id}/purchases", response_model=list[schemas.TablePurchaseResponse]
)
def read_purchases_by_table(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_table(db, firebase_claims, table_id)

    return crud.get_purchases_by_table(db, table_id)


@app.patch("/purchases/{purchase_id}", response_model=schemas.TablePurchaseResponse)
def update_purchase(
    purchase_id: int,
    purchase_update: schemas.TablePurchaseUpdate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_purchase = crud.get_purchase(db, purchase_id)
    if db_purchase is None:
        raise HTTPException(status_code=404, detail="Purchase not found")
    _get_company_staff_for_table(db, firebase_claims, db_purchase.table_id)

    return crud.update_purchase(db, purchase_id, purchase_update)


@app.delete("/purchases/{purchase_id}")
def delete_purchase(
    purchase_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_purchase = crud.get_purchase(db, purchase_id)
    if db_purchase is None:
        raise HTTPException(status_code=404, detail="Purchase not found")
    _get_company_staff_for_table(db, firebase_claims, db_purchase.table_id)
    result = crud.delete_purchase(db, purchase_id)
    if result is True:
        return {"message": "Deleted purchase successfully"}
    else:
        raise HTTPException(status_code=404, detail="Purchase not found")


# =====================
# TABLEPURCHASELOG API
# =====================
@app.post("/purchase-log", response_model=schemas.TablePurchaseLogResponse)
def create_purchase_log(
    log: schemas.TablePurchaseLogCreate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    # FK check
    _, db_table = _get_company_staff_for_table(db, firebase_claims, log.table_id)
    db_item = crud.get_item(log.item_id, db)
    db_user = crud.get_user(db, log.user_id)

    if db_item is None or db_item.company_id != db_table.company_id:
        raise HTTPException(status_code=404, detail="Item not found")
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")

    return crud.create_purchase_log(db, log)


@app.get(
    "/tables/{table_id}/purchase-logs",
    response_model=list[schemas.TablePurchaseLogResponse],
)
def read_purchase_log(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_table(db, firebase_claims, table_id)
    db_log = crud.get_purchase_logs(db, table_id)
    return db_log  # 비었으면 []


@app.delete("/tables/{table_id}/purchase-logs")
def delete_logs(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_table(db, firebase_claims, table_id)

    db_logs = crud.delete_logs(db, table_id)
    if db_logs is True:
        return {"message": "Delete Logs Successfully"}


@app.delete("/purchase-logs/{log_id}")
def delete_log_and_purchase(
    log_id: int,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_log = crud.get_purchase_log(db, log_id)
    if db_log is None:
        raise HTTPException(status_code=404, detail="Log not found")
    _get_company_staff_for_table(db, firebase_claims, db_log.table_id)
    result = crud.delete_logs_and_purchases(db, log_id)
    # result = db_table
    if result == "Log not found":
        raise HTTPException(status_code=404, detail="Log not found")
    if result == "Item not found (single)":
        raise HTTPException(status_code=404, detail="Item not found(single)")
    if result == "Table not found":
        raise HTTPException(status_code=404, detail="Table not found")
    if result == "Purchase not found":
        raise HTTPException(status_code=404, detail="Purchase not found")
    if result == "Set Menu not found":
        raise HTTPException(status_code=404, detail="Set Menu not found")
    if result == "Set Menu Item not found":
        raise HTTPException(status_code=404, detail="Set Menu Item not found")
    payload = schemas.TableResponse.model_validate(result).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast,
        result.company_id,
        {
            "type": "table_updated",
            "payload": payload,
        },
    )
    return result


# =====================
# RESERVATION API
# =====================
def add_reservation_websocket_tasks(
    background_tasks: BackgroundTasks,
    company_id: str,
    reservation: models.Reservation,
    event_type: str = "reservation_updated",
):
    staff_payload = schemas.ReservationResponse.model_validate(reservation).model_dump(
        mode="json"
    )
    customer_payload = schemas.CustomerReservationResponse.model_validate(
        reservation
    ).model_dump(mode="json")
    add_reservation_payload_websocket_tasks(
        background_tasks,
        company_id,
        staff_payload,
        customer_payload,
        event_type,
    )


def add_reservation_payload_websocket_tasks(
    background_tasks: BackgroundTasks,
    company_id: str,
    staff_payload: dict,
    customer_payload: dict,
    event_type: str,
):
    background_tasks.add_task(
        manager.broadcast,
        company_id,
        {"type": event_type, "payload": staff_payload},
    )
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{company_id}",
        {"type": event_type, "payload": customer_payload},
    )


def add_reservation_registered_notification(
    background_tasks: BackgroundTasks,
    db: Session,
    db_table: models.TableMaster,
):
    # 직원 등록·손님 앱·SLIP 모든 예약 등록에서 호출. 알림 목록 저장 + 직원 푸시.
    db_notification = models.Notification(
        company_id=db_table.company_id,
        title="예약 등록",
        body=f"{db_table.tablename} 테이블에 예약이 등록되었습니다.",
        type="reservation_registered",
    )
    db.add(db_notification)
    db.commit()
    background_tasks.add_task(
        send_reservation_registered_push,
        db_table.company_id,
        db_table.id,
        db_table.tablename,
    )


def _register_reservation_and_broadcast( # 예약 등록 공통 처리 함수
    table_id: str,
    register: schemas.ReservationCreate,
    background_tasks: BackgroundTasks,
    db_user: models.User,
    db: Session,
):
    result = crud.register_reservation(db, register, table_id, db_user)
    if result == "PHONE VERIFICATION NEEDED":
        raise HTTPException(status_code=403, detail="Phone verification needed")
    if result == "Table not found":
        raise HTTPException(status_code=404, detail="Table not found")
    if result == "Table already reserved":
        raise HTTPException(status_code=409, detail="Table already reserved")
    if result == "Item not found":
        raise HTTPException(status_code=404, detail="Item not found")
    if result == "TOO MANY RESERVATIONS":
        raise HTTPException(status_code=409, detail="Too many reservations")
    if result == "PERMISSION DENIED":
        raise HTTPException(status_code=409, detail="Permission Denied")
    if result == "RESERVATION ALREADY EXISTS":
        raise HTTPException(status_code=409, detail="Reservation already exists")

    reservation, outbid_reservation = result
    # 나중에 api재조회가 아니라 예약 객체를 보내는 완전 웹소켓으로 가면 reservation이용할 것.

    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    table_payload = schemas.TableResponse.model_validate(db_table).model_dump(
        mode="json"
    )
    table_customer_payload = schemas.CustomerTableResponse.model_validate(db_table).model_dump(
            mode="json"
    )
    background_tasks.add_task(
        manager.broadcast,
        db_table.company_id,
        {
            "type": "table_updated",
            "payload": table_payload,
        },
    )
    background_tasks.add_task(
            manager.broadcast,
            f"customer:{db_table.company_id}",
            {
                "type": "table_updated",
                "payload": table_customer_payload,
            },
        )
    add_reservation_websocket_tasks(
        background_tasks,
        db_table.company_id,
        reservation,
    )
    add_reservation_registered_notification(background_tasks, db, db_table)

    if outbid_reservation is not None:
        db_company = crud.get_company(db, db_table.company_id)
        background_tasks.add_task(
            solapi_alimtalk.send_alimtalk,
            outbid_reservation.customer_phone,
            "KA01TP261207034742666H16DPw3izxz",
            "KA01PF260917045443138PqRAzw6E07o",
            {"#{매장명}": db_company.name, "#{테이블이름}": db_table.tablename},
        )
    return reservation


@app.post(
    "/tables/{table_id}/register-reservation",
    response_model=schemas.ReservationResponse,
)
async def register_customer_reservation(
    table_id: str,
    register: schemas.CustomerReservationCreate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if db_user.role != "customer":
        raise HTTPException(status_code=403, detail="Permission Denied")
    if not db_user.phone_verified or not db_user.phonenumber:
        raise HTTPException(status_code=403, detail="Phone verification needed")

    reservation_create = schemas.ReservationCreate(
        reservation_time=register.reservation_time,
        customer_name=db_user.username,
        customer_phone=db_user.phonenumber,
        bid_price=register.bid_price,
        is_fixed=False,
        purchases=register.purchases,
    )
    return _register_reservation_and_broadcast(
        table_id,
        reservation_create,
        background_tasks,
        db_user,
        db,
    )


@app.post(
    "/staff/tables/{table_id}/register-reservation",
    response_model=schemas.ReservationResponse,
)
async def register_staff_reservation(
    table_id: str,
    register: schemas.ReservationCreate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")

    return _register_reservation_and_broadcast(
        table_id,
        register,
        background_tasks,
        db_user,
        db,
    )


@app.get("/reservations/{reservation_id}", response_model=schemas.ReservationResponse)
def read_reservation(
    reservation_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_reservation = crud.get_reservation(db, reservation_id)
    if db_reservation is None:
        raise HTTPException(status_code=404, detail="Reservation not found")

    current_user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, current_user_id)
    if db_user is None:
        raise HTTPException(status_code=403, detail="User not found")

    is_oneself = db_reservation.customer_phone == db_user.phonenumber
    is_company_staff = (
        db_user.role in {"owner", "admin", "user"}
        and db_user.company_id == db_reservation.table.company_id
    )
    if not (is_oneself or is_company_staff):
        raise HTTPException(status_code=403, detail="Permission Denied")

    return db_reservation


@app.get(
    "/tables/{table_id}/reservations", response_model=list[schemas.ReservationResponse]
)  # 직원용
def read_reservations_by_table(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")

    current_user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, current_user_id)
    if db_user is None:
        raise HTTPException(status_code=403, detail="User not found")
    is_company_staff = (
        db_user.company_id == db_table.company_id
        and db_user.role in {"owner", "admin", "user"}
    )
    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")

    db_reservations = crud.get_reservations_by_table(db, table_id)
    return db_reservations


@app.get(
    "/tables/{table_id}/reservation-bids",
    response_model=list[schemas.ReservationBidResponse],
)
def read_reservation_bids_by_table(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    current_user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, current_user_id)
    if db_user is None:
        raise HTTPException(status_code=403, detail="User not found")
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    is_company_staff = (
        db_user.company_id == db_table.company_id
        and db_user.role in {"owner", "admin", "user"}
    )
    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")

    return crud.get_reservations_by_table(db, table_id)


@app.get("/reservations-under")
def reservations_under(
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return crud.reservation_under(db, db_user.phonenumber)


@app.patch("/reservations/{reservation_id}", response_model=schemas.ReservationResponse)
async def update_reservation(
    reservation_update: schemas.ReservationUpdate,
    background_tasks: BackgroundTasks,
    reservation_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_reservation = crud.get_reservation(db, reservation_id)
    if db_reservation is None:
        raise HTTPException(status_code=404, detail="Reservaion not foun")
    db_table = crud.get_table(db, db_reservation.table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    previous_table_id = db_reservation.table_id
    previous_staff_payload = schemas.ReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")
    previous_customer_payload = schemas.CustomerReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")

    requester_id = firebase_claims["uid"]
    requester = crud.get_user(db, requester_id)
    if requester is None:
        raise HTTPException(status_code=403, detail="User not found")

    # crud 안에서 같은 객체가 refresh되므로 호출 전에 값을 저장
    was_fixed = bool(db_reservation.is_fixed)

    reservations_to_delete = []
    if reservation_update.is_fixed is True:
        delete_targets = (
            db.query(models.Reservation)
            .filter(
                models.Reservation.customer_phone == db_reservation.customer_phone,
                models.Reservation.id != db_reservation.id,
            )
            .all()
        )
        reservations_to_delete = [
            (
                reservation.table.company_id,
                schemas.ReservationResponse.model_validate(reservation).model_dump(
                    mode="json"
                ),
                schemas.CustomerReservationResponse.model_validate(
                    reservation
                ).model_dump(mode="json"),
            )
            for reservation in delete_targets
        ]

    result = crud.update_reservation(
        db, reservation_update, reservation_id, requester_id
    )

    if result == "FIXED RESERVATION ALREADY EXISTS":
        raise HTTPException(status_code=409, detail="Fixed Reservation Already Exists")
    if result == "PERMISSION DENIED":
        raise HTTPException(status_code=403, detail="Permission Denied")
    if result == "CURRENT USER NOT FOUND":
        raise HTTPException(status_code=404, detail="User not found")
    if result == "TABLE NOT FOUND":
        raise HTTPException(status_code=404, detail="Table not found")
    if result == "FIXED RESERVATION CANNOT MOVE":
        raise HTTPException(status_code=409, detail="Fixed reservation can't be moved")
    if result == "TABLE ALREADY RESERVED":
        raise HTTPException(status_code=409, detail="Table already reserved")
    if result == "MOVE TABLE BID NOT AVAILABLE":
        raise HTTPException(status_code=409, detail="Table bid not available")

    # 확정된 테이블
    payload = schemas.TableResponse.model_validate(db_table).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast,
        db_table.company_id,
        {
            "type": "table_updated",
            "payload": payload,
        },
    )
    customer_payload = schemas.CustomerTableResponse.model_validate(db_table).model_dump(
        mode="json"
    )
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{db_table.company_id}",
        {
            "type": "table_updated",
            "payload": customer_payload,
        },
    )

    updated_reservation, changed_tables, just_fixed, outbid_reservation = result
    reservation_user = (
        db.query(models.User)
        .filter(
            models.User.phonenumber == updated_reservation.customer_phone,
            models.User.role == "customer",
        )
        .first()
    )

    # 예약이 0개가 된 테이블
    for table in changed_tables:
        payload = schemas.TableResponse.model_validate(table).model_dump(mode="json")
        background_tasks.add_task(
            manager.broadcast,
            table.company_id,
            {
                "type": "table_updated",
                "payload": payload,
            },
        )
        customer_payload = schemas.CustomerTableResponse.model_validate(table).model_dump(mode="json")
        background_tasks.add_task(
            manager.broadcast,
            f"customer:{table.company_id}",
            {
                "type": "table_updated",
                "payload": customer_payload,
            },
        )
    if updated_reservation.table_id != previous_table_id:
        add_reservation_payload_websocket_tasks(
            background_tasks,
            db_table.company_id,
            previous_staff_payload,
            previous_customer_payload,
            "reservation_deleted",
        )
    add_reservation_websocket_tasks(
        background_tasks,
        db_table.company_id,
        updated_reservation,
    )
    if just_fixed:
        for company_id, staff_payload, customer_payload in reservations_to_delete:
            add_reservation_payload_websocket_tasks(
                background_tasks,
                company_id,
                staff_payload,
                customer_payload,
                "reservation_deleted",
            )

    # SLIP 예약은 앱 회원이 없으므로 SLIP에서 인증된 예약 번호로 보낸다.
    if updated_reservation.slip_user_id:
        fixed_phone = updated_reservation.customer_phone
    elif reservation_user is not None:
        fixed_phone = reservation_user.phonenumber
    else:
        fixed_phone = None
    if just_fixed and (reservation_user is not None or updated_reservation.slip_user_id):
        db_company = crud.get_company(db, db_table.company_id)
        if fixed_phone is None:
            print("알림톡 번호 없음.")
        else:
            background_tasks.add_task(
                solapi_alimtalk.send_alimtalk,
                fixed_phone,
                "KA01TP261207035555213O3ktS52zh0A",
                "KA01PF260917045443138PqRAzw6E07o",
                {
                    "#{매장명}": db_company.name,
                    "#{테이블이름}": db_table.tablename,
                    "#{예약시간}": format_alimtalk_time(
                        updated_reservation.reservation_time
                    ),
                },
            )
    # 직원의 확정 취소 (예: 확정 후 10분 내 예약금 미입금). is_fixed는 직원만 바꿀 수 있음
    just_unfixed = was_fixed and not updated_reservation.is_fixed
    if just_unfixed and fixed_phone is not None:
        db_company = crud.get_company(db, db_table.company_id)
        background_tasks.add_task(
            solapi_alimtalk.send_alimtalk,
            fixed_phone,
            "KA01TP261207034436629uif87WA51Dl",
            "KA01PF260917045443138PqRAzw6E07o",
            {
                "#{매장명}": db_company.name,
                "#{테이블번호}": db_table.tablename,
                "#{취소사유}": reservation_update.reason or "-",
            },
        )
    if outbid_reservation is not None:
        db_company = crud.get_company(db, db_table.company_id)
        background_tasks.add_task(
            solapi_alimtalk.send_alimtalk,
            outbid_reservation.customer_phone,
            "KA01TP261207034742666H16DPw3izxz",
            "KA01PF260917045443138PqRAzw6E07o",
            {"#{매장명}": db_company.name, "#{테이블이름}": db_table.tablename},
        )
    if updated_reservation.table_id != previous_table_id:  # 직원의 테이블 이동
        db_company = crud.get_company(db, db_table.company_id)
        db_to_table = crud.get_table(db, updated_reservation.table_id)
        background_tasks.add_task(
            solapi_alimtalk.send_alimtalk,
            updated_reservation.customer_phone,
            "KA01TP261208042449284p12IClgDLRB",
            "KA01PF260917045443138PqRAzw6E07o",
            {
                "#{매장명}": db_company.name,
                "#{테이블번호}": db_to_table.tablename,
                "#{이동사유}": reservation_update.reason or "-",
            },
        )
    return updated_reservation


@app.patch("/reservations/{reservation_id}/no-show")
async def no_show(
    reservation_id: int,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_reservation = crud.get_reservation(db, reservation_id)
    if db_reservation is None:
        raise HTTPException(status_code=404, detail="Reservation not found")
    noshow_user = (
        db.query(models.User)
        .filter(
            models.User.phonenumber == db_reservation.customer_phone,
            models.User.role == "customer",
        )
        .first()
    )
    request_user_id = firebase_claims["uid"]
    db_requester = crud.get_user(db, request_user_id)
    if db_requester is None:
        raise HTTPException(status_code=404, detail="requester not found")
    company_id = db_reservation.table.company_id
    deleted_staff_payload = schemas.ReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")
    deleted_customer_payload = schemas.CustomerReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")
    result = crud.no_show(db, reservation_id, db_requester)

    if result == "NOT A FIXED RESERVATION":
        raise HTTPException(status_code=409, detail="Not a fixed Reservation")
    if result == "TABLE NOT FOUND":
        raise HTTPException(status_code=404, detail="Table not found")
    if result == "REQUEST USER NOT FOUND":
        raise HTTPException(status_code=404, detail="User not found")
    if result == "PERMISSION DENIED":
        raise HTTPException(status_code=403, detail="Permission Denied")

    table = result

    payload = schemas.TableResponse.model_validate(table).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast, company_id, {"type": "table_updated", "payload": payload}
    )
    add_reservation_payload_websocket_tasks(
        background_tasks,
        table.company_id,
        deleted_staff_payload,
        deleted_customer_payload,
        "reservation_deleted",
    )
    if noshow_user is not None:
        db_company = crud.get_company(db, company_id)
        background_tasks.add_task(
            solapi_alimtalk.send_alimtalk,
            noshow_user.phonenumber,
            "KA01TP26091800592800836Ki9hg280T",
            "KA01PF260917045443138PqRAzw6E07o",
            {"#{매장명}": db_company.name, "#{테이블번호}": table.tablename},
        )
    return {"message": "no show progress success"}


@app.delete("/reservations/{reservation_id}")
async def delete_reservation(
    reservation_id: int,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    current_user_id = firebase_claims["uid"]
    db_reservation = crud.get_reservation(db, reservation_id)
    if db_reservation is None:
        raise HTTPException(status_code=404, detail="Reservation not found")
    was_fixed = db_reservation.is_fixed
    company_id = db_reservation.table.company_id
    deleted_staff_payload = schemas.ReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")
    deleted_customer_payload = schemas.CustomerReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")

    result = crud.delete_reservation(db, reservation_id, current_user_id)

    if result == "CURRENT USER NOT FOUND":
        raise HTTPException(status_code=403, detail="User not found")

    if result == "RESERVATION NOT FOUND":
        raise HTTPException(status_code=404, detail="Reservation not found")

    if result == "TABLE NOT FOUND":
        raise HTTPException(status_code=404, detail="Table not found")

    if result == "PERMISSION DENIED":
        raise HTTPException(status_code=403, detail="Permission Denied")

    table = result
    payload = schemas.TableResponse.model_validate(table).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast,
        company_id,
        {
            "type": "table_updated",
            "payload": payload,
        },
    )
    add_reservation_payload_websocket_tasks(
        background_tasks,
        table.company_id,
        deleted_staff_payload,
        deleted_customer_payload,
        "reservation_deleted",
    )
    if was_fixed:
        db_notification = models.Notification(
            company_id=company_id,
            title="확정 예약 취소",
            body=f"{table.tablename} 테이블의 확정 예약이 취소되었습니다.",
            type="reservation_cancelled",
        )
        db.add(db_notification)
        db.commit()
        background_tasks.add_task(
            send_reservation_cancelled_push,
            company_id,
            table.id,
            table.tablename,
        )

    return {"message": "Reservation deleted successfully"}


# 손님용
@app.get(
    "/public/tables/{table_id}/reservations",
    response_model=list[schemas.CustomerReservationResponse],
)
def read_reservations_by_table_public(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    if db_user.role != "customer":
        raise HTTPException(status_code=403, detail="Permission Denied")

    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    db_reservations = crud.get_reservations_by_table(db, table_id)
    return db_reservations


@app.patch(
    "/customer/modify-reservations/", response_model=schemas.CustomerReservationResponse
)
async def customer_update_reservation(
    reservation_update: schemas.CustomerReservationUpdate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_reservation = crud.get_reservation(db, reservation_update.reservation_id)
    if db_reservation is None:
        raise HTTPException(status_code=404, detail="Reservaion not foun")
    db_from_table = crud.get_table(db, db_reservation.table_id)
    if db_from_table is None:
        raise HTTPException(status_code=404, detail="Table not found")

    requester_id = firebase_claims["uid"]
    requester = crud.get_user(db, requester_id)
    if requester is None:
        raise HTTPException(status_code=404, detail="User not found")

    if requester.phonenumber != db_reservation.customer_phone:
        raise HTTPException(status_code=403, detail="Permission Denied")

    db_to_table = db_from_table
    table_changed = (
        reservation_update.table_id is not None
        and reservation_update.table_id != db_from_table.id
    )
    if table_changed:
        db_to_table = crud.get_table(db, reservation_update.table_id)
        if db_to_table is None:
            raise HTTPException(status_code=404, detail="Table not found")
        if db_to_table.company_id != db_from_table.company_id:
            raise HTTPException(status_code=403, detail="Company access denied")

    previous_staff_payload = None
    previous_customer_payload = None
    if table_changed:
        previous_staff_payload = schemas.ReservationResponse.model_validate(
            db_reservation
        ).model_dump(mode="json")
        previous_customer_payload = schemas.CustomerReservationResponse.model_validate(
            db_reservation
        ).model_dump(mode="json")

    if reservation_update.reservation_time is not None:
        if (
            db_reservation.reservation_time is not None
            and db_reservation.reservation_time
            <= datetime.now(UTC) + timedelta(hours=2)
        ):
            raise HTTPException(status_code=409, detail="Reservation can't be modified")
        db_reservation.reservation_time = reservation_update.reservation_time

    outbid_reservation = None
    if reservation_update.bid_price is not None:
        top_reservation = (
            db.query(models.Reservation)
            .filter(
                models.Reservation.table_id == db_to_table.id,
                models.Reservation.id != db_reservation.id,
            )
            .order_by(
                models.Reservation.bid_price.desc().nulls_last(),
                models.Reservation.id.asc(),
            )
            .first()
        )
        if (
            top_reservation is not None
            and reservation_update.bid_price > (db_reservation.bid_price or 0)
            and reservation_update.bid_price > (top_reservation.bid_price or 0)
        ):
            outbid_reservation = top_reservation
        db_reservation.bid_price = reservation_update.bid_price

    if table_changed:
        db_reservation.table_id = db_to_table.id
        db.flush()
        reservations_left = crud.get_reservations_by_table(db, db_from_table.id)
        db_from_table.has_reservations = bool(reservations_left)
        db_to_table.has_reservations = True

    db.commit()
    db.refresh(db_reservation)

    if table_changed:
        db.refresh(db_from_table)
        db.refresh(db_to_table)

        for table in (db_from_table, db_to_table):
            payload = schemas.TableResponse.model_validate(table).model_dump(mode="json")
            customer_payload = schemas.CustomerTableResponse.model_validate(
                table
            ).model_dump(mode="json")
            background_tasks.add_task(
                manager.broadcast,
                table.company_id,
                {
                    "type": "table_updated",
                    "payload": payload,
                },
            )
            background_tasks.add_task(
                manager.broadcast,
                f"customer:{table.company_id}",
                {
                    "type": "table_updated",
                    "payload": customer_payload,
                },
            )

    if table_changed:
        add_reservation_payload_websocket_tasks(
            background_tasks,
            db_from_table.company_id,
            previous_staff_payload,
            previous_customer_payload,
            "reservation_deleted",
        )
    add_reservation_websocket_tasks(
        background_tasks,
        db_to_table.company_id,
        db_reservation,
    )

    if outbid_reservation is not None:
        db_company = crud.get_company(db, db_to_table.company_id)
        background_tasks.add_task(
            solapi_alimtalk.send_alimtalk,
            outbid_reservation.customer_phone,
            "KA01TP261207034742666H16DPw3izxz",
            "KA01PF260917045443138PqRAzw6E07o",
            {"#{매장명}": db_company.name, "#{테이블이름}": db_to_table.tablename},
        )
    return db_reservation


# =====================
# SLIP BRIDGE API
# SLIP Edge Function(tablebid-bridge)만 호출한다. 손님 로그인은 SLIP이 확인하고,
# 여기서는 서버 간 비밀키와 SLIP이 인증해 넘긴 번호만 믿는다. 비밀키가 없으면 전부 막힌다.
# =====================
SLIP_USER_ID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def verify_slip_bridge(
    x_slip_bridge_secret: Optional[str] = Header(default=None),
) -> None:
    secret = os.getenv("SLIP_BRIDGE_SECRET")
    if not secret:
        raise HTTPException(status_code=503, detail="SLIP bridge disabled")
    if not x_slip_bridge_secret or not hmac.compare_digest(
        x_slip_bridge_secret.encode(), secret.encode()
    ):
        raise HTTPException(status_code=401, detail="Invalid bridge secret")


def get_slip_user_id(
    _: None = Depends(verify_slip_bridge),
    x_slip_user_id: Optional[str] = Header(default=None),
) -> str:
    if not x_slip_user_id or not SLIP_USER_ID_PATTERN.match(x_slip_user_id):
        raise HTTPException(status_code=400, detail="Invalid SLIP user id")
    return x_slip_user_id.lower()


# SLIP에서 한국 휴대전화 대신 이메일로 인증한 외국인 손님. 번호 칸에 이 문자열이 그대로 저장되고
# (직원 앱에 그대로 보임), 사람마다 끝의 #태그가 달라 손님 구분(같은 번호의 다른 입찰 정리)에도 그대로 쓰입니다.
# 알림톡은 0으로 시작하는 번호만 보내므로 건너뛰고, 알림은 SLIP이 이메일로 보냅니다.
SLIP_EMAIL_GUEST_RE = re.compile(r"외국인 손님 · 이메일 인증 #[A-Z0-9]{4,8}")


def to_slip_server_phone(value: str) -> str:
    # Flutter toReservationServerPhone과 같은 저장 형식(+82…). 해외 번호는 + 숫자 그대로.
    if SLIP_EMAIL_GUEST_RE.fullmatch(value.strip()):
        return value.strip()
    digits = re.sub(r"\D", "", value)
    if re.fullmatch(r"8210\d{8}", digits):
        return f"+{digits}"
    if re.fullmatch(r"010\d{8}", digits):
        return f"+82{digits[1:]}"
    if value.strip().startswith("+") and 8 <= len(digits) <= 15:
        return f"+{digits}"
    raise HTTPException(status_code=400, detail="Invalid phone number")


def get_slip_customer_phone(
    _: None = Depends(verify_slip_bridge),
    x_slip_user_phone: Optional[str] = Header(default=None),
) -> str:
    # 헤더에는 한글을 넣을 수 없어(이메일 인증 손님) SLIP이 encodeURIComponent로 보낸다.
    if not x_slip_user_phone:
        raise HTTPException(status_code=400, detail="Invalid phone number")
    return to_slip_server_phone(unquote(x_slip_user_phone))


SLIP_ERROR_STATUS = {
    "TABLE NOT FOUND": (404, "Table not found"),
    "RESERVATION NOT FOUND": (404, "Reservation not found"),
    "BID NOT AVAILABLE": (409, "Bid not available"),
    "BID CLOSED": (409, "Bid closed"),
    "PRICE TOO LOW": (409, "Price too low"),
    "TOO MANY RESERVATIONS": (409, "Too many reservations"),
    "ALREADY IN COMPANY": (409, "Reservation already exists in company"),
    "RESERVATION ALREADY EXISTS": (409, "Reservation already exists"),
    "CHANGE LOCKED": (409, "Reservation can't be modified"),
    "ALREADY FIXED": (409, "Reservation already fixed"),
}


def raise_slip_error(result):
    if isinstance(result, str):
        status_code, detail = SLIP_ERROR_STATUS.get(result, (400, result))
        raise HTTPException(status_code=status_code, detail=detail)


def add_slip_table_websocket_tasks(
    background_tasks: BackgroundTasks,
    db_table: models.TableMaster,
):
    payload = schemas.TableResponse.model_validate(db_table).model_dump(mode="json")
    customer_payload = schemas.CustomerTableResponse.model_validate(db_table).model_dump(
        mode="json"
    )
    background_tasks.add_task(
        manager.broadcast,
        db_table.company_id,
        {"type": "table_updated", "payload": payload},
    )
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{db_table.company_id}",
        {"type": "table_updated", "payload": customer_payload},
    )


def add_outbid_alimtalk_task(
    background_tasks: BackgroundTasks,
    db: Session,
    outbid_reservation: Optional[models.Reservation],
    db_table: models.TableMaster,
):
    # SLIP 입찰 번호는 SLIP에서 휴대전화 인증을 마친 번호이므로 그대로 보낸다.
    if outbid_reservation is None:
        return
    db_company = crud.get_company(db, db_table.company_id)
    background_tasks.add_task(
        solapi_alimtalk.send_alimtalk,
        outbid_reservation.customer_phone,
        "KA01TP261207034742666H16DPw3izxz",
        "KA01PF260917045443138PqRAzw6E07o",
        {"#{매장명}": db_company.name, "#{테이블이름}": db_table.tablename},
    )


@app.get(
    "/slip/companies/{company_id}/board",
    response_model=schemas.SlipBoardResponse,
)
def slip_read_board(
    company_id: str,
    _: None = Depends(verify_slip_bridge),
    db: Session = Depends(get_db),
):
    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    db_tables = crud.get_tables_by_company(db, company_id)
    counts = crud.get_reservation_counts_by_company(db, company_id)
    tables = [
        schemas.SlipBoardTable(
            id=table.id,
            tablename=table.tablename,
            section=table.section,
            status=table.status,
            least_bid_price=table.least_bid_price,
            offer_products=table.offer_products,
            bid_available=bool(table.bid_available),
            is_fixed=bool(table.is_reserved),
            bid_count=counts.get(table.id, 0),
            bid_end_at=table.bid_end_at,
        )
        for table in db_tables
    ]
    end_times = [table.bid_end_at for table in db_tables if table.bid_end_at is not None]

    floor_image_url = None
    if db_company.floor_image_path:
        try:
            floor_image_url = get_company_floor_image_url(company_id, db)["url"]
        except HTTPException:
            floor_image_url = None

    return schemas.SlipBoardResponse(
        company_id=db_company.id,
        company_name=db_company.name,
        sections=list(db_company.sections or []),
        tables=tables,
        bid_end_at=max(end_times) if end_times else None,
        floor_image_url=floor_image_url,
    )


@app.get(
    "/slip/companies/{company_id}/bid-schedule",
    response_model=schemas.SlipBidScheduleResponse,
)
def slip_read_bid_schedule(
    company_id: str,
    _: None = Depends(verify_slip_bridge),
    db: Session = Depends(get_db),
):
    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    return schemas.SlipBidScheduleResponse(
        company_id=db_company.id,
        bid_days=list(db_company.bid_days or []),
        bid_end_at=db_company.bid_end_at,
    )


@app.get(
    "/slip/tables/{table_id}/bids",
    response_model=list[schemas.CustomerReservationResponse],
)
def slip_read_table_bids(
    table_id: str,
    _: None = Depends(verify_slip_bridge),
    db: Session = Depends(get_db),
):
    # /public/tables/{table_id}/reservations와 같은 응답(이름·전화번호 제외)
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    return crud.get_reservations_by_table(db, table_id)


@app.get("/slip/mybids", response_model=list[schemas.SlipMyBidResponse])
def slip_read_my_bids(
    customer_phone: str = Depends(get_slip_customer_phone),
    db: Session = Depends(get_db),
):
    my_reservations = crud.get_slip_reservations(db, customer_phone)
    result = []
    for reservation in my_reservations:
        reservations_by_table = crud.get_reservations_by_table(db, reservation.table_id)
        # /mybids와 같은 순위 기준
        reservations_by_table.sort(
            key=lambda bid: (-(bid.bid_price or 0), bid.created_at, bid.id)
        )
        rank = next(
            index
            for index, r in enumerate(reservations_by_table, start=1)
            if r.id == reservation.id
        )
        result.append(
            schemas.SlipMyBidResponse(
                id=reservation.id,
                table_id=reservation.table_id,
                table_name=reservation.table.tablename,
                company_id=reservation.table.company_id,
                company_name=reservation.table.company.name,
                bid_price=reservation.bid_price,
                reservation_time=reservation.reservation_time,
                customer_name=reservation.customer_name,
                customer_phone=reservation.customer_phone,
                created_at=reservation.created_at,
                is_fixed=reservation.is_fixed,
                rank=rank,
                bid_end_at=reservation.table.bid_end_at,
            )
        )
    return result


@app.post(
    "/slip/tables/{table_id}/bids",
    response_model=schemas.ReservationResponse,
)
async def slip_register_bid(
    table_id: str,
    bid: schemas.SlipBidCreate,
    background_tasks: BackgroundTasks,
    slip_user_id: str = Depends(get_slip_user_id),
    db: Session = Depends(get_db),
):
    result = crud.register_slip_reservation(
        db,
        table_id,
        bid.company_id,
        slip_user_id,
        bid.bid_price,
        bid.reservation_time,
        bid.customer_name.strip(),
        to_slip_server_phone(bid.customer_phone),
    ) # 검사와 더불어 등록
    raise_slip_error(result)
    reservation, outbid_reservation = result

    db_table = crud.get_table(db, table_id)
    add_slip_table_websocket_tasks(background_tasks, db_table)
    add_reservation_websocket_tasks(background_tasks, db_table.company_id, reservation)
    add_outbid_alimtalk_task(background_tasks, db, outbid_reservation, db_table)
    add_reservation_registered_notification(background_tasks, db, db_table)
    return reservation


@app.patch(
    "/slip/bids/{reservation_id}",
    response_model=schemas.ReservationResponse,
)
async def slip_update_bid(
    reservation_id: int,
    bid_update: schemas.SlipBidUpdate,
    background_tasks: BackgroundTasks,
    customer_phone: str = Depends(get_slip_customer_phone),
    db: Session = Depends(get_db),
):
    result = crud.update_slip_reservation(
        db,
        reservation_id,
        customer_phone,
        bid_update.bid_price,
        bid_update.reservation_time,
    )
    raise_slip_error(result)
    reservation, db_table, outbid_reservation = result

    db.refresh(db_table)
    add_slip_table_websocket_tasks(background_tasks, db_table)
    add_reservation_websocket_tasks(background_tasks, db_table.company_id, reservation)
    add_outbid_alimtalk_task(background_tasks, db, outbid_reservation, db_table)
    return reservation


@app.delete("/slip/bids/{reservation_id}")
async def slip_delete_bid(
    reservation_id: int,
    background_tasks: BackgroundTasks,
    customer_phone: str = Depends(get_slip_customer_phone),
    db: Session = Depends(get_db),
):
    db_reservation = crud.get_reservation(db, reservation_id)
    if db_reservation is None or db_reservation.customer_phone != customer_phone:
        raise HTTPException(status_code=404, detail="Reservation not found")
    company_id = db_reservation.table.company_id
    deleted_staff_payload = schemas.ReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")
    deleted_customer_payload = schemas.CustomerReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")

    result = crud.delete_slip_reservation(db, reservation_id, customer_phone)
    raise_slip_error(result)
    table, was_fixed = result

    add_slip_table_websocket_tasks(background_tasks, table)
    add_reservation_payload_websocket_tasks(
        background_tasks,
        company_id,
        deleted_staff_payload,
        deleted_customer_payload,
        "reservation_deleted",
    )
    # 확정 예약 취소는 기존 DELETE /reservations/{id}와 같이 업장에 알린다.
    if was_fixed:
        db_notification = models.Notification(
            company_id=company_id,
            title="확정 예약 취소",
            body=f"{table.tablename} 테이블의 확정 예약이 취소되었습니다.",
            type="reservation_cancelled",
        )
        db.add(db_notification)
        db.commit()
        background_tasks.add_task(
            send_reservation_cancelled_push,
            company_id,
            table.id,
            table.tablename,
        )
    return {"message": "Reservation deleted successfully"}


# =====================
# RESERVATIONPURCHASE API
# =====================
def _get_company_staff_for_reservation(
    db: Session,
    firebase_claims: dict,
    reservation_id: int,
):
    db_reservation = crud.get_reservation(db, reservation_id)
    if db_reservation is None:
        raise HTTPException(status_code=404, detail="Reservation not found")
    _get_company_staff_for_table(db, firebase_claims, db_reservation.table_id)
    return db_reservation


@app.post("/res-purchases", response_model=schemas.ReservationPurchaseResponse)
def create_res_purchase(
    res_purchase: schemas.ReservationPurchaseCreate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_reservation = _get_company_staff_for_reservation(
        db, firebase_claims, res_purchase.reservation_id
    )
    db_item = crud.get_item(res_purchase.item_id, db)
    if db_item is None or db_item.company_id != db_reservation.table.company_id:
        raise HTTPException(status_code=404, detail="Item not found")
    return crud.create_res_purchase(db, res_purchase)


@app.get(
    "/res-purchases/{res_purchase_id}",
    response_model=schemas.ReservationPurchaseResponse,
)
def read_res_purchase(
    res_purchase_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_res_purchase = crud.get_res_purchase(db, res_purchase_id)
    if db_res_purchase is None:
        raise HTTPException(status_code=404, detail="ReservationPurchase not found")
    _get_company_staff_for_reservation(
        db, firebase_claims, db_res_purchase.reservation_id
    )
    return db_res_purchase


@app.get(
    "/tables/{table_id}/res-purchases",
    response_model=list[schemas.ReservationPurchaseResponse],
)
def read_res_purchases_by_table(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_table(db, firebase_claims, table_id)
    return crud.get_res_purchases_by_table(db, table_id)


@app.get(
    "/reservations/{reservation_id}/res-purchases",
    response_model=list[schemas.ReservationPurchaseResponse],
)
def read_res_purchases_by_reservation(
    reservation_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_reservation(db, firebase_claims, reservation_id)
    return crud.get_res_purchases_by_reservation(db, reservation_id)


def update_res_purchase(
    res_purchase_id: int,
    res_purchase_update: schemas.ReservationPurchaseUpdate,
    db: Session = Depends(get_db),
):
    db_res_purchase = crud.get_res_purchase(db, res_purchase_id)
    if db_res_purchase is None:
        raise HTTPException(
            status_code=404, detail="ReservationPurchase or Item not found"
        )

    return crud.update_res_purchase(db, res_purchase_id, res_purchase_update)


@app.delete("/res-purchases/{res_purchase_id}")
def delete_res_purchase(
    res_purchase_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_res_purchase = crud.get_res_purchase(db, res_purchase_id)
    if db_res_purchase is None:
        raise HTTPException(status_code=404, detail="ReservationPurchase not found")
    _get_company_staff_for_reservation(
        db, firebase_claims, db_res_purchase.reservation_id
    )
    db_res_purchase = crud.delete_res_purchase(db, res_purchase_id)

    if db_res_purchase is False:
        raise HTTPException(status_code=404, detail="ReservationPurchase not found")

    return {"message": "Reservation Purchase deleted successfully"}


@app.post(
    "/reservations/{reservation_id}/check-in", response_model=schemas.TableResponse
)
async def reservation_check_in(
    reservation_id: int,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_reservation = _get_company_staff_for_reservation(
        db, firebase_claims, reservation_id
    )
    db_table = crud.get_table(db, db_reservation.table_id)
    deleted_staff_payload = schemas.ReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")
    deleted_customer_payload = schemas.CustomerReservationResponse.model_validate(
        db_reservation
    ).model_dump(mode="json")
    result = crud.reservation_check_in(db, reservation_id)
    if result == "TABLE_NOT_AVAILABLE":
        raise HTTPException(status_code=400, detail="Table is not available")
    if result is None:
        raise HTTPException(status_code=404, detail="Table not found")
    payload = schemas.TableResponse.model_validate(db_table).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast,
        db_table.company_id,
        {
            "type": "table_updated",
            "payload": payload,
        },
    )
    customer_payload = schemas.CustomerTableResponse.model_validate(
        db_table
    ).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{db_table.company_id}",
        {
            "type": "table_updated",
            "payload": customer_payload,
        },
    )
    add_reservation_payload_websocket_tasks(
        background_tasks,
        db_table.company_id,
        deleted_staff_payload,
        deleted_customer_payload,
        "reservation_deleted",
    )
    return result


# =====================
# HISTORY API
# =====================
@app.post(
    "/tables/{table_id}/out",
    response_model=schemas.TableHistoryResponse | dict[str, str],
)
async def table_out(
    table_id: str,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")

    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")

    is_company_staff = db_user.company_id == db_table.company_id and db_user.role in {
        "owner",
        "admin",
        "user",
    }
    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")

    company_id = db_table.company_id
    tablename = db_table.tablename

    result = crud.table_out(db, table_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Table not found")
    if result == "TABLE_NOT_USING":
        raise HTTPException(status_code=400, detail="Table is not using")
    history_skipped = result == "HISTORY_SKIPPED"
    payload = schemas.TableResponse.model_validate(db_table).model_dump(mode="json")
    customer_payload = schemas.CustomerTableResponse.model_validate(
        db_table
    ).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast,
        company_id,
        {
            "type": "table_updated",
            "payload": payload,
        },
    )
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{company_id}",
        {
            "type": "table_updated",
            "payload": customer_payload,
        },
    )

    background_tasks.add_task(send_table_out_pushes, company_id, table_id, tablename)

    if history_skipped:
        return {"message": "Table out succeeded without history"}
    return result


def _get_company_staff_for_history(
    db: Session,
    firebase_claims: dict,
    history_id: int,
):
    db_history = crud.get_history(db, history_id)
    if db_history is None:
        raise HTTPException(status_code=404, detail="History not found")
    _get_company_staff(db, firebase_claims, db_history.company_id)
    return db_history


@app.get("/histories/{history_id}", response_model=schemas.TableHistoryResponse)
def read_history(
    history_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    return _get_company_staff_for_history(db, firebase_claims, history_id)


@app.get(
    "/tables/{table_id}/histories", response_model=list[schemas.TableHistoryResponse]
)
def read_histories_by_table(
    table_id: str,
    start_time: datetime,
    end_time: datetime,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    user_id = firebase_claims["uid"]
    db_user = crud.get_user(db, user_id)
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")

    is_company_staff = db_user.company_id == db_table.company_id and db_user.role in {
        "owner",
        "admin",
        "user",
    }

    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission denied")

    return crud.get_histories_by_table_and_business_date(
        db, table_id, start_time, end_time
    )


@app.get(
    "/companies/{company_id}/histories",
    response_model=list[schemas.TableHistoryResponse],
)
def read_histories_by_company(
    company_id: str,
    business_date: Optional[date] = None,
    start_time: Optional[datetime] = None,
    end_time: Optional[datetime] = None,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff(db, firebase_claims, company_id)
    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    # 기간(start_time, end_time)을 주면 아웃 시각 기준으로 조회. 없으면 영업일 기준.
    if (start_time is None) != (end_time is None):
        raise HTTPException(
            status_code=422, detail="start_time and end_time must be given together"
        )
    if start_time is not None and end_time is not None:
        return crud.get_histories_by_company_and_time_range(
            db, company_id, start_time, end_time
        )

    target_business_date = business_date or crud.get_business_date()
    return crud.get_histories_by_company_and_business_date(
        db,
        company_id,
        target_business_date,
    )


# =====================
# HISTORYPURCHASE API
# =====================


@app.get(
    "/history-purchases/{history_purchase_id}",
    response_model=schemas.TableHistoryPurchaseResponse,
)
def read_history_purchase(
    history_purchase_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_history_purchase = crud.get_history_purchase(db, history_purchase_id)
    if db_history_purchase is None:
        raise HTTPException(status_code=404, detail="HistoryPurchase not found")
    _get_company_staff_for_history(db, firebase_claims, db_history_purchase.history_id)
    return db_history_purchase


@app.get(
    "/tables/{table_id}/history-purchases",
    response_model=list[schemas.TableHistoryPurchaseResponse],
)
def read_history_purchases_by_table(
    table_id: str,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_table(db, firebase_claims, table_id)
    return crud.get_history_purchases_by_table(db, table_id)


@app.get(
    "/histories/{history_id}/history-purchases",
    response_model=list[schemas.TableHistoryPurchaseResponse],
)
def read_history_purchases_by_history(
    history_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff_for_history(db, firebase_claims, history_id)
    return crud.get_history_purchases_by_history(db, history_id)


@app.get(
    "/histories/{history_id}/text-purchases",
    response_model=list[schemas.TableTextPurchaseHistoryResponse],
)
def read_text_purchase_histories(
    history_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_history = crud.get_history(db, history_id)
    if db_history is None:
        raise HTTPException(status_code=404, detail="History not found")
    is_company_staff = (
        db_user.company_id == db_history.company_id
        and db_user.role in {"owner", "admin", "user"}
    )
    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")
    return crud.get_text_purchase_histories_by_history(db, history_id)


@app.post("/tables/{table_id}/re-register/histories/{history_id}")
async def reregister_history(
    table_id: str,
    history_id: int,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = crud.get_user(db, firebase_claims["uid"])
    if db_user is None:
        raise HTTPException(status_code=404, detail="User not found")
    db_table = crud.get_table(db, table_id)
    if db_table is None:
        raise HTTPException(status_code=404, detail="Table not found")
    db_history = crud.get_history(db, history_id)
    if db_history is None:
        raise HTTPException(status_code=404, detail="History not found")
    is_company_staff = (
        db_user.company_id == db_table.company_id
        and db_user.company_id == db_history.company_id
        and db_user.role in {"owner", "admin", "user"}
    )
    if not is_company_staff:
        raise HTTPException(status_code=403, detail="Permission Denied")
    result = crud.reregister_table(db, history_id, table_id)
    if result == "History not found":
        raise HTTPException(status_code=404, detail="History not found")
    if result == "Table not found":
        raise HTTPException(status_code=404, detail="Table not found")
    if result == "Table already in use":
        raise HTTPException(status_code=409, detail="Table already in use")
    if result == "History already re-registered":
        raise HTTPException(status_code=409, detail="History already re-registered")
    if result is True:
        payload = schemas.TableResponse.model_validate(db_table).model_dump(mode="json")
        background_tasks.add_task(
            manager.broadcast,
            db_table.company_id,
            {
                "type": "table_updated",
                "payload": payload,
            },
        )
        customer_payload = schemas.CustomerTableResponse.model_validate(
            db_table
        ).model_dump(mode="json")
        background_tasks.add_task(
            manager.broadcast,
            f"customer:{db_table.company_id}",
            {
                "type": "table_updated",
                "payload": customer_payload,
            },
        )
        return {"message": "ReRegistered successfully"}
    raise HTTPException(status_code=500, detail=f"Error: {result}")


# =====================
# MOVEAPI
# =====================
@app.post("/table-move")
async def move_table(
    from_table_id: str,
    to_table_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
):
    uid = firebase_claims["uid"]
    db_user = crud.get_user(db, uid)
    if db_user is None:
        raise HTTPException(status_code=404, detail="USER NOT FOUND")

    db_from_table = crud.get_table(db, from_table_id)
    if db_from_table is None:
        raise HTTPException(status_code=404, detail="FROM TABLE NOT FOUND")

    db_to_table = crud.get_table(db, to_table_id)
    if db_to_table is None:
        raise HTTPException(status_code=404, detail="TO TABLE NOT FOUND")
    if db_to_table.company_id != db_from_table.company_id:
        raise HTTPException(status_code=403, detail="COMPANY ACCESS DENIED")

    db_company = crud.get_company(db, db_from_table.company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="COMPANY NOT FOUND")
    is_company_staff = (
        db_user.role in {"owner", "admin", "user"}
        and db_user.company_id == db_company.id
    )

    if not is_company_staff:
        raise HTTPException(status_code=409, detail="PERMISSION DENIED")

    result = crud.move_table(db, from_table_id, to_table_id)
    if result == "FROM TABLE NOT USING":
        raise HTTPException(status_code=422, detail="FROM TABLE NOT USING")
    if result == "TO TABLE ALREADY IN USE":
        raise HTTPException(status_code=409, detail="TO TABLE ALREADY IN USE")
    if result == "TO TABLE RESERVED":
        raise HTTPException(status_code=409, detail="TO TABLE RESERVED")
    payload = schemas.TableResponse.model_validate(result).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast, db_company.id, {"type": "table_updated", "payload": payload}
    )
    payload = schemas.TableResponse.model_validate(db_from_table).model_dump(
        mode="json"
    )
    background_tasks.add_task(
        manager.broadcast, db_company.id, {"type": "table_updated", "payload": payload}
    )
    customer_payload = schemas.CustomerTableResponse.model_validate(result).model_dump(
        mode="json"
    )
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{db_company.id}",
        {"type": "table_updated", "payload": customer_payload},
    )
    customer_payload = schemas.CustomerTableResponse.model_validate(
        db_from_table
    ).model_dump(mode="json")
    background_tasks.add_task(
        manager.broadcast,
        f"customer:{db_company.id}",
        {"type": "table_updated", "payload": customer_payload},
    )

    return {"message": "Table moved successfully"}


# =====================
# NOTIFICATION
# =====================


def require_non_production():
    # 디버그 API는 production에서 숨김 (staging 수동 테스트용으로만 사용)
    if APP_ENV == "production":
        raise HTTPException(status_code=404, detail="Not Found")


@app.post("/debug/push", dependencies=[Depends(require_non_production)])
def debug_push(token: str):
    try:
        message_id = send_push_to_token(
            token=token,
            title="GRID 테스트 알림",
            body="푸시 알림 테스트입니다.",
            data={
                "type": "debug",
            },
        )

        return {
            "message": "Push sent",
            "message_id": message_id,
        }

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post(
    "/debug/check-expired-timers", dependencies=[Depends(require_non_production)]
)
def check_expired_timers():
    return run_expired_timer_check()


@app.get("/debug/scheduler", dependencies=[Depends(require_non_production)])
def debug_scheduler():
    jobs = []

    for job in scheduler.get_jobs():
        next_run_time = job.next_run_time
        jobs.append(
            {
                "id": job.id,
                "next_run_time": next_run_time.isoformat() if next_run_time else None,
            }
        )

    return {
        "running": scheduler.running,  # true / false
        "jobs": jobs,
    }


def run_expired_timer_check():
    db = SessionLocal()  # 스케줄러: http 요청 아님. 그래서 직접 db 연결을 만든다.

    try:
        expired_tables = crud.get_expired_timer_tables(db)
        push_jobs = []

        for table in expired_tables:
            users = crud.get_users_by_company(db, table.company_id)
            crud.create_timer_notification(db, table)

            for user in users:
                if not user.fcmtoken or user.is_push_on is False:
                    continue

                push_jobs.append(
                    {
                        "user_id": user.id,
                        "fcmtoken": user.fcmtoken,
                        "table_id": table.id,
                        "company_id": table.company_id,
                        "tablename": table.tablename,
                    }
                )
            table.timer_alert_sent_at = datetime.now(UTC)
        db.commit()
    except Exception as e:
        db.rollback()
        print(f"[Timer Check Error] {e}")

        return {
            "expired_table_count": 0,
            "sent_count": 0,
            "failed_count": 0,
            "error": str(e),
        }
    finally:
        db.close()

    sent_count = 0
    failed_count = 0
    invalid_user_ids = []

    for job in push_jobs:
        try:
            send_push_to_token(
                token=job["fcmtoken"],
                title="타이머 만료",
                body=f"⏰ {job['tablename']} 테이블 시간이 만료되었습니다.",
                data={
                    "type": "timer_expired",
                    "table_id": job["table_id"],
                    "company_id": job["company_id"],
                    "tablename": job["tablename"],
                },
            )
            sent_count += 1
        except Exception as e:
            failed_count += 1
            print(f"타이머 푸시 실패 user_id={user.id}: {e}")

            if is_invalid_fcm_token_error(e):
                invalid_user_ids.append(job["user_id"])

    clear_invalid_fcm_tokens(invalid_user_ids)

    if expired_tables:
        print(
            f"[Timer Check] expired={len(expired_tables)}, "
            f"sent={sent_count}, failed={failed_count}"
        )

    return {
        "expired_table_count": len(expired_tables),
        "sent_count": sent_count,
        "failed_count": failed_count,
    }


@app.get(
    "/companies/{company_id}/notifications",
    response_model=list[schemas.NotificationResponse],
)
def read_notifications_by_company(
    company_id: str,
    start_time: datetime,
    end_time: datetime,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff(db, firebase_claims, company_id)
    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return crud.get_notification_by_company(db, company_id, start_time, end_time)


def run_daily_reset():
    db = SessionLocal()
    try:
        crud.reset_daily_state(db)
        print("[Daily Reset] 완료")
    except Exception as e:
        print(f"[Daily Reset Error] {e}")
    finally:
        db.close()


start_scheduler()


# =====================
# WEBSOCKET
# =====================
def is_company_staff_token(token: Optional[str], company_id: str) -> bool:
    firebase_claims = verify_firebase_token_or_none(token)
    if firebase_claims is None:
        return False
    db = SessionLocal()
    try:
        db_user = crud.get_user(db, firebase_claims["uid"])
        return (
            db_user is not None
            and db_user.company_id == company_id
            and db_user.role in {"owner", "admin", "user"}
        )
    finally:
        db.close()


@app.websocket("/ws/companies/{company_id}")
async def websocket_company(
    websocket: WebSocket, company_id: str, token: Optional[str] = None
):
    # 브라우저 WebSocket은 헤더를 못 보내므로 Firebase ID 토큰을 쿼리(?token=)로 받음
    if not await run_in_threadpool(is_company_staff_token, token, company_id):
        await websocket.close(code=1008)
        return

    await manager.connect(company_id, websocket)

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(company_id, websocket)


@app.websocket("/ws/customers/companies/{company_id}")
async def websocket_customer_company(websocket: WebSocket, company_id: str):
    channel = f"customer:{company_id}"
    await manager.connect(channel, websocket)

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(channel, websocket)


@app.get("/health")
def health():
    return {"status": "ok", "env": APP_ENV}


# ========================
# CACHE
# ========================
@app.get("/companies/{company_id}/menu-cache", response_model=schemas.MenuCacheResponse)
def cache_menus(company_id: str, db: Session = Depends(get_db)):
    db_categories = crud.get_item_categories_by_company(
        db, company_id
    )  # 객체 리스트 반환: itemCategory(id=1, category_name="주류", sort_order=1),
    db_items = crud.get_items_by_company(company_id, db)
    db_set_menus = crud.get_set_menus_by_company(db, company_id)
    db_set_menu_items = crud.get_set_menu_items_by_company(db, company_id)

    return {
        "company_id": company_id,
        "categories": db_categories,
        "items": db_items,
        "version": datetime.now(UTC),
        "set_menus": db_set_menus,
        "set_menu_items": db_set_menu_items,
    }


# ========================
# TOKEN
# ========================
def is_invalid_fcm_token_error(error: Exception) -> bool:
    message = str(error)

    return (
        "NotRegistered" in message
        or "Requested entity was not found" in message
        or "Request contains an invalid argument" in message
    )


def clear_invalid_fcm_tokens(user_ids: list[str]):
    if not user_ids:
        return

    db = SessionLocal()
    try:
        users = db.query(models.User).filter(models.User.id.in_(user_ids)).all()

        for user in users:
            user.fcmtoken = None

        db.commit()
    finally:
        db.close()


# =====================
# SET MENU API
# =====================
@app.post("/set-menus", response_model=schemas.SetMenuResponse)
def create_set_menu(
    set_menu: schemas.SetMenuCreate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff(db, firebase_claims, set_menu.company_id)
    db_company = crud.get_company(db, set_menu.company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    result = crud.create_set_menu(db, set_menu)
    if result is None:
        raise HTTPException(status_code=404, detail="Set Menu Items not found")
    if result == "ITEM NOT FOUND":
        raise HTTPException(status_code=404, detail="Requested Items not found")
    return result


@app.get(
    "/companies/{company_id}/set-menus", response_model=list[schemas.SetMenuResponse]
)
def read_set_menus_by_company(company_id: str, db: Session = Depends(get_db)):
    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    return crud.get_set_menus_by_company(db, company_id)


@app.patch(
    "/companies/{company_id}/set-menus/{set_menu_id}",
    response_model=schemas.SetMenuResponse,
)
def update_set_menu(
    company_id: str,
    set_menu_id: int,
    set_menu_update: schemas.SetMenuUpdate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff(db, firebase_claims, company_id)
    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")

    result = crud.update_set_menu(db, set_menu_id, company_id, set_menu_update)
    if result == "SET MENU NOT FOUND":
        raise HTTPException(status_code=404, detail="Set Menu not found")
    if result == "EMPTY UPDATE ITEM":
        raise HTTPException(status_code=400, detail="Update Item List is Empty")
    if result == "ITEM NOT FOUND":
        raise HTTPException(status_code=404, detail="Requested Items not found")

    return result


@app.get("/set-menus/{set_menu_id}/items")
def get_set_menu_item_by_set_menu(set_menu_id: int, db: Session = Depends(get_db)):
    return crud.get_set_menu_items_by_set_menu(db, set_menu_id)


@app.patch(
    "/companies/{company_id}/set-menu-items/{set_menu_item_id}",
    response_model=schemas.SetMenuItemResponse,
)
def update_set_menu_item(
    company_id: str,
    set_menu_item_id: int,
    set_menu_item_update: schemas.SetMenuItemUpdate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    _get_company_staff(db, firebase_claims, company_id)
    db_company = crud.get_company(db, company_id)
    if db_company is None:
        raise HTTPException(status_code=404, detail="Company not found")
    db_set_menu_item = crud.get_set_menu_item(db, set_menu_item_id)
    if db_set_menu_item is None or db_set_menu_item.set_menu.company_id != company_id:
        raise HTTPException(status_code=404, detail="Set Item not found")

    result = crud.update_set_menu_item(db, set_menu_item_id, set_menu_item_update)
    if result is None:
        raise HTTPException(status_code=404, detail="Set Item not found")

    return result


# =====================
# CHAT API
# =====================
# 실시간: 회사 WebSocket 채널로 신호(room_id, message_id)만 보낸다.
# 본문은 멤버만 GET /chat/rooms/{id}/messages?after_id= 로 가져간다.

CHAT_FILE_MAX_BYTES = 10 * 1024 * 1024
CHAT_FILE_SIGNED_URL_SECONDS = 60 * 60
CHAT_FILE_TYPES = {
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
    "application/pdf": "pdf",
}
CHAT_FILE_EXTENSION_TYPES = {
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "heic": "image/heic",
    "pdf": "application/pdf",
}


def is_valid_chat_file_signature(content_type: str, header: bytes) -> bool:
    if content_type == "image/heic":
        return header[4:8] == b"ftyp"
    if content_type == "application/pdf":
        return header.startswith(b"%PDF")
    return is_valid_floor_plan_signature(content_type, header)


def get_chat_user(firebase_claims: dict, db: Session) -> models.User:
    user_id = firebase_claims.get("uid")
    db_user = crud.get_user(db, user_id) if user_id else None
    if db_user is None:
        raise HTTPException(status_code=403, detail="User not found")
    if db_user.company_id is None or db_user.role in {None, "customer"}:
        raise HTTPException(status_code=403, detail="Company access denied")
    return db_user


def raise_chat_error(error: crud.ChatError):
    raise HTTPException(status_code=error.status_code, detail=error.detail)


def chat_message_to_response(message: models.ChatMessage) -> dict:
    deleted = message.deleted_at is not None
    file_url = None
    if not deleted and message.message_type == "file" and message.file_path:
        try:
            file_url = get_storage_bucket().blob(message.file_path).generate_signed_url(
                version="v4",
                expiration=timedelta(seconds=CHAT_FILE_SIGNED_URL_SECONDS),
                method="GET",
            )
        except Exception as e:
            print(f"Chat file URL failed message_id={message.id}: {e}")

    return {
        "id": message.id,
        "room_id": message.room_id,
        "sender_id": message.sender_id,
        "sender_name": message.sender_name,
        "message_type": message.message_type,
        "body": None if deleted else message.body,
        "file_name": None if deleted else message.file_name,
        "file_size": None if deleted else message.file_size,
        "content_type": None if deleted else message.content_type,
        "file_url": file_url,
        "client_msg_id": message.client_msg_id,
        "deleted": deleted,
        "created_at": message.created_at,
    }


def chat_room_to_response(row: dict) -> dict:
    room = row["room"]
    last_message = row["last_message"]
    return {
        "id": room.id,
        "company_id": room.company_id,
        "name": room.name,
        "is_default": room.is_default,
        "created_by": room.created_by,
        "created_at": room.created_at,
        "member_count": row["member_count"],
        "unread_count": row["unread_count"],
        "last_read_message_id": row["last_read_message_id"],
        "last_message": (
            chat_message_to_response(last_message) if last_message else None
        ),
    }


def send_chat_message_pushes(
    room_id: int,
    room_name: str,
    company_id: str,
    sender_id: str,
    message_id: int,
    preview: str,
):
    db = SessionLocal()
    try:
        push_targets = [
            {"user_id": user_id, "fcmtoken": token}
            for user_id, token in crud.get_chat_push_targets(db, room_id, sender_id)
        ]
    finally:
        db.close()

    invalid_user_ids = []

    for target in push_targets:
        try:
            send_push_to_token(
                token=target["fcmtoken"],
                title=room_name,
                body=preview,
                data={
                    "type": "chat_message",
                    "company_id": company_id,
                    "room_id": str(room_id),
                    "message_id": str(message_id),
                },
            )
        except Exception as e:
            print(f"채팅 푸시 발송 실패 user_id: {target['user_id']}: {e}")

            if is_invalid_fcm_token_error(e):
                invalid_user_ids.append(target["user_id"])

    clear_invalid_fcm_tokens(invalid_user_ids)


def add_chat_message_tasks(
    background_tasks: BackgroundTasks,
    db_room: models.ChatRoom,
    message: models.ChatMessage,
):
    background_tasks.add_task(
        manager.broadcast,
        db_room.company_id,
        {
            "type": "chat_message",
            "payload": {"room_id": db_room.id, "message_id": message.id},
        },
    )
    if message.message_type == "file" and (message.content_type or "").startswith(
        "image/"
    ):
        content = "사진을 보냈습니다"
    elif message.message_type == "file":
        content = f"파일: {message.file_name or '첨부파일'}"
    else:
        content = message.body or ""
    if len(content) > 100:
        content = content[:100] + "…"
    background_tasks.add_task(
        send_chat_message_pushes,
        db_room.id,
        db_room.name,
        db_room.company_id,
        message.sender_id,
        message.id,
        f"{message.sender_name}: {content}",
    )


def add_chat_room_changed_task(
    background_tasks: BackgroundTasks,
    company_id: str,
    room_id: int,
):
    background_tasks.add_task(
        manager.broadcast,
        company_id,
        {"type": "chat_room_changed", "payload": {"room_id": room_id}},
    )


@app.get("/chat/rooms", response_model=List[schemas.ChatRoomResponse])
def read_chat_rooms(
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    rows = crud.get_user_chat_rooms(db, db_user)
    return [chat_room_to_response(row) for row in rows]


@app.post("/chat/rooms", response_model=schemas.ChatRoomResponse)
def create_chat_room(
    room: schemas.ChatRoomCreate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    try:
        db_room, member_ids = crud.create_chat_room(
            db, db_user, room.name, room.member_ids
        )
    except crud.ChatError as error:
        raise_chat_error(error)

    add_chat_room_changed_task(background_tasks, db_room.company_id, db_room.id)
    return chat_room_to_response(
        {
            "room": db_room,
            "member_count": len(member_ids),
            "unread_count": 0,
            "last_read_message_id": 0,
            "last_message": None,
        }
    )


@app.patch("/chat/rooms/{room_id}")
def rename_chat_room(
    room_id: int,
    room_update: schemas.ChatRoomUpdate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    try:
        db_room = crud.rename_chat_room(db, room_id, db_user, room_update.name)
    except crud.ChatError as error:
        raise_chat_error(error)

    add_chat_room_changed_task(background_tasks, db_room.company_id, db_room.id)
    return {"id": db_room.id, "name": db_room.name}


@app.get(
    "/chat/rooms/{room_id}/members",
    response_model=List[schemas.ChatMemberResponse],
)
def read_chat_room_members(
    room_id: int,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    try:
        rows = crud.get_chat_room_members(db, room_id, db_user)
    except crud.ChatError as error:
        raise_chat_error(error)

    return [
        {
            "user_id": user.id,
            "username": user.username,
            "role": user.role,
            "joined_at": member.joined_at,
        }
        for member, user in rows
    ]


@app.post("/chat/rooms/{room_id}/members")
def add_chat_room_members(
    room_id: int,
    request: schemas.ChatMembersAdd,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    try:
        db_room, added_ids = crud.add_chat_room_members(
            db, room_id, db_user, request.user_ids
        )
    except crud.ChatError as error:
        raise_chat_error(error)

    add_chat_room_changed_task(background_tasks, db_room.company_id, db_room.id)
    return {"room_id": db_room.id, "added_user_ids": added_ids}


@app.delete("/chat/rooms/{room_id}/members/me")
def leave_chat_room(
    room_id: int,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    try:
        db_room = crud.leave_chat_room(db, room_id, db_user)
    except crud.ChatError as error:
        raise_chat_error(error)

    add_chat_room_changed_task(background_tasks, db_room.company_id, db_room.id)
    return {"room_id": db_room.id, "left": True}


@app.get(
    "/chat/rooms/{room_id}/messages",
    response_model=List[schemas.ChatMessageResponse],
)
def read_chat_messages(
    room_id: int,
    before_id: Optional[int] = None,
    after_id: Optional[int] = None,
    limit: int = 50,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    limit = max(1, min(limit, 100))
    try:
        messages = crud.get_chat_messages(
            db, room_id, db_user, before_id=before_id, after_id=after_id, limit=limit
        )
    except crud.ChatError as error:
        raise_chat_error(error)

    return [chat_message_to_response(message) for message in messages]


@app.post(
    "/chat/rooms/{room_id}/messages",
    response_model=schemas.ChatMessageResponse,
)
def create_chat_message(
    room_id: int,
    message: schemas.ChatMessageCreate,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    body = message.body.strip()
    if not body:
        raise HTTPException(status_code=400, detail="Message is empty")

    try:
        db_room, _ = crud.get_chat_room_for_member(db, room_id, db_user)
        db_message, created = crud.create_chat_message(
            db,
            room_id,
            db_user,
            "text",
            body=body,
            client_msg_id=message.client_msg_id,
        )
    except crud.ChatError as error:
        raise_chat_error(error)

    if created:
        add_chat_message_tasks(background_tasks, db_room, db_message)
    return chat_message_to_response(db_message)


@app.post(
    "/chat/rooms/{room_id}/files",
    response_model=schemas.ChatMessageResponse,
)
def upload_chat_file(
    room_id: int,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    client_msg_id: Optional[str] = Form(default=None, max_length=64),
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    try:
        db_room, _ = crud.get_chat_room_for_member(db, room_id, db_user)
    except crud.ChatError as error:
        raise_chat_error(error)

    file_name = os.path.basename(file.filename or "file")[:255]
    content_type = (file.content_type or "").lower()
    if content_type not in CHAT_FILE_TYPES:
        extension = file_name.rsplit(".", 1)[-1].lower() if "." in file_name else ""
        content_type = CHAT_FILE_EXTENSION_TYPES.get(extension, "")
    extension = CHAT_FILE_TYPES.get(content_type)
    if extension is None:
        raise HTTPException(
            status_code=400,
            detail="Only JPEG, PNG, WebP, HEIC images and PDF files are allowed",
        )

    file.file.seek(0, 2)
    file_size = file.file.tell()
    file.file.seek(0)
    if file_size == 0:
        raise HTTPException(status_code=400, detail="File is empty")
    if file_size > CHAT_FILE_MAX_BYTES:
        raise HTTPException(status_code=413, detail="File exceeds 10 MB")

    header = file.file.read(12)
    file.file.seek(0)
    if not is_valid_chat_file_signature(content_type, header):
        raise HTTPException(status_code=400, detail="Invalid file")

    storage_path = f"chat/{db_room.company_id}/{db_room.id}/{uuid.uuid4()}.{extension}"
    try:
        new_blob = get_storage_bucket().blob(storage_path)
        new_blob.cache_control = "private, max-age=3600"
        new_blob.upload_from_file(file.file, content_type=content_type)
    except RuntimeError as error:
        raise HTTPException(status_code=503, detail=str(error))
    except Exception:
        raise HTTPException(status_code=502, detail="Failed to upload file")

    try:
        db_message, created = crud.create_chat_message(
            db,
            room_id,
            db_user,
            "file",
            client_msg_id=client_msg_id,
            file_path=storage_path,
            file_name=file_name,
            file_size=file_size,
            content_type=content_type,
        )
    except Exception as error:
        db.rollback()
        try:
            new_blob.delete()
        except Exception as cleanup_error:
            print(f"Chat file cleanup failed: {cleanup_error}")
        if isinstance(error, crud.ChatError):
            raise_chat_error(error)
        raise HTTPException(status_code=500, detail="Failed to save file message")

    if not created:
        # 재전송: 이미 저장된 메시지가 있으므로 방금 올린 파일은 지운다.
        try:
            new_blob.delete()
        except Exception as cleanup_error:
            print(f"Chat file cleanup failed: {cleanup_error}")
    else:
        add_chat_message_tasks(background_tasks, db_room, db_message)
    return chat_message_to_response(db_message)


@app.delete(
    "/chat/messages/{message_id}",
    response_model=schemas.ChatMessageResponse,
)
def delete_chat_message(
    message_id: int,
    background_tasks: BackgroundTasks,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    try:
        db_message, file_path = crud.delete_chat_message(db, message_id, db_user)
    except crud.ChatError as error:
        raise_chat_error(error)

    if file_path and file_path.startswith(f"chat/{db_user.company_id}/"):
        try:
            get_storage_bucket().blob(file_path).delete()
        except Exception as cleanup_error:
            print(f"Chat file delete failed: {cleanup_error}")

    background_tasks.add_task(
        manager.broadcast,
        db_user.company_id,
        {
            "type": "chat_message_deleted",
            "payload": {"room_id": db_message.room_id, "message_id": db_message.id},
        },
    )
    return chat_message_to_response(db_message)


@app.put("/chat/rooms/{room_id}/read")
def update_chat_read_state(
    room_id: int,
    request: schemas.ChatReadUpdate,
    firebase_claims: dict = Depends(get_verified_firebase_claims),
    db: Session = Depends(get_db),
):
    db_user = get_chat_user(firebase_claims, db)
    try:
        db_member = crud.update_chat_read_state(
            db, room_id, db_user, request.last_read_message_id
        )
    except crud.ChatError as error:
        raise_chat_error(error)

    return {
        "room_id": room_id,
        "last_read_message_id": db_member.last_read_message_id,
    }
