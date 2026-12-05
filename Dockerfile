FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY main.py store.py catalog.json ./
COPY static/ ./static/
EXPOSE 3000
CMD ["python", "main.py"]
