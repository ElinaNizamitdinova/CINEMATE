FROM python:3.12-slim

# Настройки Python
ENV PYTHONDONTWRITEBYTECODE=1
ENV PYTHONUNBUFFERED=1

# Рабочая папка контейнера
WORKDIR /app

# Копируем зависимости и устанавливаем их
COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r ./backend/requirements.txt

# Копируем файлы серверной части
COPY backend/main.py ./backend/main.py
COPY backend/database.py ./backend/database.py
COPY backend/seed.py ./backend/seed.py

# Копируем страницы и ресурсы сайта
COPY *.html ./
COPY css ./css
COPY js ./js
COPY images ./images

# Путь к базе данных внутри контейнера
ENV DATABASE_PATH=/data/cinemate.db

# Рабочая папка backend
WORKDIR /app/backend

# Порт приложения
EXPOSE 8000

# Заполняем базу данными и запускаем сервер
CMD ["sh", "-c", "python -c 'from database import init_db; init_db()' && python seed.py && uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]