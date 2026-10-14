FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt

COPY backend /app/backend
COPY algorithms /app/algorithms

EXPOSE 8001
EXPOSE 14550/udp

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8001"]
