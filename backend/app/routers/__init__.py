"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, business, festival_time

# festival_time 必须在 resource 之前注册：它含 /api/festival-time/... 与
# /api/festival/... 这类两段以上的字面路径，否则会被 /api/{module}/{entry_id}
# 动态路由抢先匹配（entry_id 强转 int 失败返回 422）。
ROUTERS = [business, festival_time, resource]
