FROM python:3.12-slim
WORKDIR /app
COPY code/requirements*.txt ./
RUN pip install --no-cache-dir -r requirements-service.txt
COPY code ./
RUN useradd --uid 10001 --create-home ghosttrace
USER 10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "service.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
