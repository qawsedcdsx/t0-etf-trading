import os
import base64
import secrets
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from app.routes import stock, train

app = FastAPI(
    title="自选股实时行情API",
    description="自选股实时行情与买卖盘数据服务",
    version="1.0.0"
)

# 配置CORS
# 用 allow_origin_regex 回显请求方的实际 Origin，而不是返回通配符 "*"：
# 浏览器规范禁止「带凭证(credentials)的跨域请求」配合 Access-Control-Allow-Origin: *，
# 回显具体 origin 才能让带凭证的跨域 fetch 通过，为后续 Basic Auth 部署做准备。
app.add_middleware(
    CORSMiddleware,
    allow_origins=[],
    allow_origin_regex=".*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ===== 公网访问认证（HTTP Basic Auth）=====
# 环境变量 AUTH_USERNAME / AUTH_PASSWORD 同时配置时启用；留空则不启用，本地/局域网调试不受影响
AUTH_USERNAME = os.environ.get("AUTH_USERNAME", "").strip()
AUTH_PASSWORD = os.environ.get("AUTH_PASSWORD", "").strip()
_AUTH_PUBLIC_PATHS = {"/health"}  # 免密路径，方便服务器探活


def _check_basic_auth(request: Request) -> bool:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("basic "):
        return False
    try:
        decoded = base64.b64decode(header.split(" ", 1)[1]).decode("utf-8")
        user, _, pwd = decoded.partition(":")
    except Exception:
        return False
    return (secrets.compare_digest(user, AUTH_USERNAME)
            and secrets.compare_digest(pwd, AUTH_PASSWORD))


@app.middleware("http")
async def basic_auth_middleware(request: Request, call_next):
    if not AUTH_USERNAME or request.url.path in _AUTH_PUBLIC_PATHS:
        return await call_next(request)
    if not _check_basic_auth(request):
        return JSONResponse(
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="stock-quote"'},
            content={"detail": "需要访问密码"},
        )
    return await call_next(request)


# 注册路由
app.include_router(stock.router, prefix="/api/stock", tags=["股票数据"])
app.include_router(train.router, prefix="/api/stock/train", tags=["AI训练"])

@app.get("/health")
async def health_check():
    return {"status": "healthy"}

# 挂载前端静态页面，必须放在所有API路由之后
FRONTEND_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend"
)
if os.path.isdir(FRONTEND_DIR):
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
