FROM python:3.12-slim

WORKDIR /app

# requirements.txt is generated in CI (see .github/workflows/build-and-deploy.yml).
# It lists production dependencies only: dev tools like PyAudio and pytest stay out.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Only the deployed code. local.py, tests/ and notebooks stay out of the image.
COPY app/ app/

# Cloud Run sends traffic to port 8080.
EXPOSE 8080

# Telnyx opens a WebSocket to /ws for each call.
CMD ["uvicorn", "app.server:app", "--host", "0.0.0.0", "--port", "8080"]
