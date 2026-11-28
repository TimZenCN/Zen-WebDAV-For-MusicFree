FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATABASE=/data/musicfree.db
COPY merge.py storage.py server.py title_cleanup.py ./
COPY web/ ./web/
EXPOSE 8080
CMD ["python", "server.py"]
