FROM python:3.12-slim
WORKDIR /app
COPY grab.py /app/grab.py
COPY healthcheck.py /app/healthcheck.py
ENV PYTHONUNBUFFERED=1
CMD ["python", "/app/grab.py"]
