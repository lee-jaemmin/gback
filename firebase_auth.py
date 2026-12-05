from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth

from firebase_push import initialize_firebase
# 요청한 사람이 실제 누구인지 확인

bearer_scheme = HTTPBearer(auto_error=False)


def get_verified_firebase_claims(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict:
    if credentials is None:
        raise HTTPException(status_code=401, detail="Authentication required")

    if not initialize_firebase():
        raise HTTPException(status_code=503, detail="Firebase is unavailable")

    try:
        return auth.verify_id_token(credentials.credentials)
    except Exception as e:
        print(f"Firebase token verification failed: {type(e).__name__}: {e}")
        raise HTTPException(status_code=401, detail="Invalid Firebase token")


def get_optional_firebase_claims(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> dict | None:
    # 손님/직원 공용 조회에서 사용: 토큰이 없거나 잘못되면 None (비로그인 취급)
    if credentials is None:
        return None
    return verify_firebase_token_or_none(credentials.credentials)


def verify_firebase_token_or_none(token: str | None) -> dict | None:
    if not token or not initialize_firebase():
        return None
    try:
        return auth.verify_id_token(token)
    except Exception as e:
        print(f"Firebase token verification failed: {type(e).__name__}: {e}")
        return None

