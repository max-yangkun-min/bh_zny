from .deps import make_current_user_dep, make_require_auth_dep
from .router import (
    CALLBACK_PATH,
    LOGIN_PATH,
    LOGOUT_PATH,
    ME_PATH,
    PROVIDERS_PATH,
    create_auth_router,
)

__all__ = [
    "CALLBACK_PATH",
    "LOGIN_PATH",
    "LOGOUT_PATH",
    "ME_PATH",
    "PROVIDERS_PATH",
    "create_auth_router",
    "make_current_user_dep",
    "make_require_auth_dep",
]
