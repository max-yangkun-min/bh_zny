"""bh 用户名 ↔ Gitea 用户名 翻译（授权 / 展示共用）。

用户只认 bh 身份，不碰 Gitea；Gitea 用户名是 email 派生 + 可能加后缀，不能让
用户直接填。Org 维护者授权与 skill 点对点分享共用这套翻译，避免逻辑漂移。
"""

from __future__ import annotations

from fastapi import HTTPException

from .auth.db import get_user_db


def bh_username_to_gitea(bh_username: str) -> str:
    """bh 用户名 → 其已配发的 Gitea 用户名。

    查不到 bh 用户抛 404；查到但对方从未登录过（无 Gitea 账号）抛 409 并提示
    需对方先登录一次。"""
    udb = get_user_db()
    uid = udb.find_user_id_by_username(bh_username)
    if uid is None:
        raise HTTPException(status_code=404, detail=f"用户不存在: {bh_username}")
    gitea_username = udb.get_gitea_username(uid)
    if gitea_username is None:
        raise HTTPException(
            status_code=409,
            detail=f"用户 {bh_username} 尚未登录过本系统，无法授权（需对方先登录一次）",
        )
    return gitea_username


def gitea_username_to_bh(gitea_username: str) -> str:
    """Gitea 用户名 → bh 用户名（展示用）。查不到 bh 归属则原样回退。"""
    udb = get_user_db()
    uid = udb.find_gitea_username_owner(gitea_username)
    if uid is None:
        return gitea_username
    user = udb.get_by_id(uid)
    return user.username if user else gitea_username
