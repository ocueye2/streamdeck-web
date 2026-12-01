FROM python:3.12-slim

WORKDIR /app

# Install deps first so the layer is cached when only app code changes
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app.py .
COPY config.json .
COPY templates/ templates/
COPY static/ static/
COPY addons/ addons/

# config.json and addons/ are meant to be mounted as volumes (see
# docker-compose.yml) so UI edits and new addons survive container restarts.
ENV PORT=8120
EXPOSE 8120

CMD ["python", "app.py"]
