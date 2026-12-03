import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import jwt
from dotenv import load_dotenv

from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from pwdlib import PasswordHash

from database import get_connection, connection_scope, init_db


# Настройки безопасности
password_hash = PasswordHash.recommended()
bearer_scheme = HTTPBearer()

# Загружаем переменные из файла .env
load_dotenv(Path(__file__).resolve().parent / ".env")


SECRET_KEY = os.getenv("SECRET_KEY")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 30

if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY не найден в файле .env")

def create_access_token(user_id: int):
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=ACCESS_TOKEN_EXPIRE_MINUTES
    )

    payload = {
        "sub": str(user_id),
        "exp": expire
    }

    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)

def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)
):
    token = credentials.credentials

    try:
        payload = jwt.decode(
            token,
            SECRET_KEY,
            algorithms=[ALGORITHM]
        )
        user_id = int(payload.get("sub"))
    except (jwt.InvalidTokenError, ValueError, TypeError):
        raise HTTPException(
            status_code=401,
            detail="Недействительный или истёкший токен",
            headers={"WWW-Authenticate": "Bearer"}
        )

    with connection_scope() as conn:
        user = conn.execute(
            "SELECT id, username, email FROM users WHERE id = ?",
            (user_id,)
        ).fetchone()

    if user is None:
        raise HTTPException(
            status_code=401,
            detail="Пользователь не найден"
        )

    return user

class RegistrationRequest(BaseModel):
    username: str = Field(min_length=3, max_length=30)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class WatchlistRequest(BaseModel):
    item_id: int = Field(gt=0)

class RatingRequest(BaseModel):
    item_id: int = Field(gt=0)
    score: int = Field(ge=1, le=5)

class CollectionRequest(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    description: str = Field(default="", max_length=300)

# Запуск базы данных вместе с сервером
@asynccontextmanager
async def lifespan(app: FastAPI):

    # Создаём таблицы при запуске приложения
    init_db()

    yield

# Корневая папка проекта CINEMATE
BASE_DIR = Path(__file__).resolve().parent.parent

# Создаём приложение CINEMATE API
app = FastAPI(
    title="CINEMATE API",
    description="Серверная часть веб-приложения CINEMATE",
    version="1.0.0",
    lifespan=lifespan
)

# Подключаем статические файлы
app.mount("/css", StaticFiles(directory=BASE_DIR / "css"), name="css")
app.mount("/js", StaticFiles(directory=BASE_DIR / "js"), name="js")
app.mount("/images", StaticFiles(directory=BASE_DIR / "images"), name="images")

# Разрешаем взаимодействие с frontend
origins = [
    "http://127.0.0.1:5500",
    "http://localhost:5500",
    "http://127.0.0.1:8000",
    "http://localhost:8000",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)



@app.get("/api/me")
def read_users_me(current_user = Depends(get_current_user)):
    return {
        "id": current_user["id"],
        "username": current_user["username"],
        "email": current_user["email"]
    }


@app.post("/api/watchlist", status_code=201)
def add_to_watchlist(
    request: WatchlistRequest,
    current_user = Depends(get_current_user)
):
    with connection_scope() as conn:
        item = conn.execute(
            "SELECT id FROM catalog_items WHERE id = ?",
            (request.item_id,)
        ).fetchone()

        if item is None:
            raise HTTPException(
                status_code=404,
                detail="Фильм или сериал не найден"
            )

        existing = conn.execute(
            "SELECT id FROM watchlist WHERE user_id = ? AND item_id = ?",
            (current_user["id"], request.item_id)
        ).fetchone()

        if existing:
            raise HTTPException(
                status_code=409,
                detail="Эта запись уже есть в списке"
            )

        conn.execute(
            "INSERT INTO watchlist (user_id, item_id) VALUES (?, ?)",
            (current_user["id"], request.item_id)
        )

    return {
        "message": "Добавлено в список «Посмотреть позже»",
        "item_id": request.item_id
    }

@app.get("/api/watchlist")
def get_watchlist(current_user = Depends(get_current_user)):
    with connection_scope() as conn:
        items = conn.execute(
            """
            SELECT
                catalog_items.id,
                catalog_items.title,
                catalog_items.item_type,
                catalog_items.release_year,
                catalog_items.genres,
                catalog_items.poster_url,
                watchlist.added_at
            FROM watchlist
            JOIN catalog_items
                ON watchlist.item_id = catalog_items.id
            WHERE watchlist.user_id = ?
            ORDER BY watchlist.added_at DESC
            """,
            (current_user["id"],)
        ).fetchall()

    return [dict(item) for item in items]

@app.delete("/api/watchlist/{item_id}")
def remove_from_watchlist(
    item_id: int,
    current_user = Depends(get_current_user)
):
    with connection_scope() as conn:
        result = conn.execute(
            "DELETE FROM watchlist WHERE user_id = ? AND item_id = ?",
            (current_user["id"], item_id)
        )

        if result.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Запись не найдена в вашем списке"
            )

    return {
        "message": "Удалено из списка «Посмотреть позже»",
        "item_id": item_id
    }

@app.post("/api/ratings")
def add_rating(
    request: RatingRequest,
    current_user = Depends(get_current_user)
):
    with connection_scope() as conn:
        item = conn.execute(
            "SELECT id FROM catalog_items WHERE id = ?",
            (request.item_id,)
        ).fetchone()

        if item is None:
            raise HTTPException(
                status_code=404,
                detail="Фильм или сериал не найден"
            )

        existing = conn.execute(
            "SELECT id FROM ratings WHERE user_id = ? AND item_id = ?",
            (current_user["id"], request.item_id)
        ).fetchone()

        if existing:
            conn.execute(
                "UPDATE ratings SET score = ?, created_at = CURRENT_TIMESTAMP "
                "WHERE user_id = ? AND item_id = ?",
                (request.score, current_user["id"], request.item_id)
            )
        else:
            conn.execute(
                "INSERT INTO ratings (user_id, item_id, score) VALUES (?, ?, ?)",
                (current_user["id"], request.item_id, request.score)
            )

    return {
        "message": "Оценка сохранена",
        "item_id": request.item_id,
        "score": request.score
    }

@app.get("/api/ratings")
def get_ratings(current_user = Depends(get_current_user)):
    with connection_scope() as conn:
        ratings = conn.execute(
            """
            SELECT
                catalog_items.id,
                catalog_items.title,
                catalog_items.item_type,
                catalog_items.release_year,
                ratings.score,
                ratings.created_at
            FROM ratings
            JOIN catalog_items
                ON ratings.item_id = catalog_items.id
            WHERE ratings.user_id = ?
            ORDER BY ratings.created_at DESC
            """,
            (current_user["id"],)
        ).fetchall()

    return [dict(rating) for rating in ratings]    


# Главная страница
@app.get("/", include_in_schema=False)
def serve_home():
    return FileResponse(BASE_DIR / "index.html")


# Остальные страницы сайта
@app.get("/{page_name}.html", include_in_schema=False)
def serve_page(page_name: str):
    allowed_pages = {
        "index",
        "catalog",
        "movie",
        "watchlist",
        "contacts",
        "auth",
    }

    if page_name not in allowed_pages:
        raise HTTPException(status_code=404, detail="Страница не найдена")

    return FileResponse(BASE_DIR / f"{page_name}.html")

# Проверка работоспособности сервера
@app.get("/api/health")
def health_check():

    return {
        "status": "ok",
        "message": "CINEMATE API работает"
    }

@app.get("/api/catalog")
def get_catalog(item_type: str | None = None):
    if item_type not in (None, "movie", "series"):
        raise HTTPException(
            status_code=400,
            detail="Параметр item_type должен быть movie или series"
        )

    connection = get_connection()

    try:
        if item_type is None:
            items = connection.execute(
                """
                SELECT id, title, item_type, release_year,
                       genres, description, poster_url
                FROM catalog_items
                ORDER BY title
                """
            ).fetchall()
        else:
            items = connection.execute(
                """
                SELECT id, title, item_type, release_year,
                       genres, description, poster_url
                FROM catalog_items
                WHERE item_type = ?
                ORDER BY title
                """,
                (item_type,)
            ).fetchall()

        return [dict(item) for item in items]

    finally:
        connection.close()

@app.get("/api/catalog/{item_id}")
def get_catalog_item(item_id: int):
    connection = get_connection()

    try:
        item = connection.execute(
            """
            SELECT id, title, item_type, release_year,
                   genres, description, poster_url
            FROM catalog_items
            WHERE id = ?
            """,
            (item_id,)
        ).fetchone()

        if item is None:
            raise HTTPException(
                status_code=404,
                detail="Фильм или сериал не найден"
            )

        return dict(item)

    finally:
        connection.close()

@app.post("/api/register", status_code=201)
def register_user(user: RegistrationRequest):
    connection = get_connection()

    try:
        # Проверяем, существует ли пользователь с таким именем или email
        existing_user = connection.execute(
            """
            SELECT id FROM users
            WHERE username = ? OR email = ?
            """,
            (user.username, user.email)
        ).fetchone()

        if existing_user:
            raise HTTPException(
                status_code=409,
                detail="Пользователь с таким именем или email уже существует"
            )

        # Хешируем пароль перед сохранением
        hashed_password = password_hash.hash(user.password)

        # Добавляем пользователя в базу данных
        cursor = connection.execute(
            """
            INSERT INTO users (username, email, password_hash)
            VALUES (?, ?, ?)
            """,
            (user.username, user.email, hashed_password)
        )

        connection.commit()

        return {
            "message": "Регистрация прошла успешно",
            "user_id": cursor.lastrowid,
            "username": user.username
        }

    finally:
        connection.close()


@app.post("/api/login")
def login_user(user: LoginRequest):
    connection = get_connection()

    try:
        # Ищем пользователя по email
        existing_user = connection.execute(
            """
            SELECT id, username, email, password_hash
            FROM users
            WHERE email = ?
            """,
            (user.email,)
        ).fetchone()

        # Проверяем существование пользователя и пароль
        if existing_user is None or not password_hash.verify(
            user.password,
            existing_user["password_hash"]
        ):
            raise HTTPException(
                status_code=401,
                detail="Неверный email или пароль"
            )

        # Создаём JWT-токен
        access_token = create_access_token(existing_user["id"])

        return {
            "access_token": access_token,
            "token_type": "bearer",
            "user_id": existing_user["id"],
            "username": existing_user["username"]
        }

    finally:
        connection.close()


@app.post("/api/collections", status_code=201)
def create_collection(
    request: CollectionRequest,
    current_user=Depends(get_current_user)
):
    with connection_scope() as conn:
        cursor = conn.execute(
            """
            INSERT INTO collections (user_id, name, description)
            VALUES (?, ?, ?)
            """,
            (
                current_user["id"],
                request.name,
                request.description
            )
        )

    return {
        "message": "Подборка успешно создана",
        "collection_id": cursor.lastrowid,
        "name": request.name,
        "description": request.description
    }


@app.get("/api/collections")
def get_collections(current_user=Depends(get_current_user)):
    with connection_scope() as conn:
        collections = conn.execute(
            """
            SELECT
                collections.id,
                collections.name,
                collections.description,
                collections.created_at,
                COUNT(collection_items.item_id) AS items_count
            FROM collections
            LEFT JOIN collection_items
                ON collections.id = collection_items.collection_id
            WHERE collections.user_id = ?
            GROUP BY collections.id
            ORDER BY collections.created_at DESC
            """,
            (current_user["id"],)
        ).fetchall()

    return [dict(collection) for collection in collections]


@app.get("/api/collections/{collection_id}")
def get_collection(
    collection_id: int,
    current_user=Depends(get_current_user)
):
    with connection_scope() as conn:
        collection = conn.execute(
            """
            SELECT id, name, description, created_at
            FROM collections
            WHERE id = ? AND user_id = ?
            """,
            (collection_id, current_user["id"])
        ).fetchone()

        if collection is None:
            raise HTTPException(
                status_code=404,
                detail="Подборка не найдена"
            )

        items = conn.execute(
            """
            SELECT
                catalog_items.id,
                catalog_items.title,
                catalog_items.item_type,
                catalog_items.release_year,
                catalog_items.genres,
                catalog_items.description,
                catalog_items.poster_url
            FROM collection_items
            JOIN catalog_items
                ON collection_items.item_id = catalog_items.id
            WHERE collection_items.collection_id = ?
            ORDER BY catalog_items.title
            """,
            (collection_id,)
        ).fetchall()

    return {
        "id": collection["id"],
        "name": collection["name"],
        "description": collection["description"],
        "created_at": collection["created_at"],
        "items": [dict(item) for item in items]
    }

@app.post("/api/collections/{collection_id}/items", status_code=201)
def add_item_to_collection(
    collection_id: int,
    request: WatchlistRequest,
    current_user=Depends(get_current_user)
):
    with connection_scope() as conn:
        collection = conn.execute(
            """
            SELECT id FROM collections
            WHERE id = ? AND user_id = ?
            """,
            (collection_id, current_user["id"])
        ).fetchone()

        if collection is None:
            raise HTTPException(
                status_code=404,
                detail="Подборка не найдена"
            )

        item = conn.execute(
            "SELECT id FROM catalog_items WHERE id = ?",
            (request.item_id,)
        ).fetchone()

        if item is None:
            raise HTTPException(
                status_code=404,
                detail="Фильм или сериал не найден"
            )

        existing = conn.execute(
            """
            SELECT collection_id
            FROM collection_items
            WHERE collection_id = ? AND item_id = ?
            """,
            (collection_id, request.item_id)
        ).fetchone()

        if existing:
            raise HTTPException(
                status_code=409,
                detail="Эта запись уже есть в подборке"
            )

        conn.execute(
            """
            INSERT INTO collection_items (collection_id, item_id)
            VALUES (?, ?)
            """,
            (collection_id, request.item_id)
        )

    return {
        "message": "Фильм или сериал добавлен в подборку",
        "collection_id": collection_id,
        "item_id": request.item_id
    }


@app.delete("/api/collections/{collection_id}/items/{item_id}")
def remove_item_from_collection(
    collection_id: int,
    item_id: int,
    current_user=Depends(get_current_user)
):
    with connection_scope() as conn:
        collection = conn.execute(
            """
            SELECT id FROM collections
            WHERE id = ? AND user_id = ?
            """,
            (collection_id, current_user["id"])
        ).fetchone()

        if collection is None:
            raise HTTPException(
                status_code=404,
                detail="Подборка не найдена"
            )

        result = conn.execute(
            """
            DELETE FROM collection_items
            WHERE collection_id = ? AND item_id = ?
            """,
            (collection_id, item_id)
        )

        if result.rowcount == 0:
            raise HTTPException(
                status_code=404,
                detail="Запись не найдена в подборке"
            )

    return {
        "message": "Запись удалена из подборки",
        "collection_id": collection_id,
        "item_id": item_id
    }