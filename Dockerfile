FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/srv
COPY requirements.txt .
RUN --mount=type=secret,id=ca if [ -f /run/secrets/ca ]; then export PIP_CERT=/run/secrets/ca; fi; pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 demo && chown demo /srv
COPY --chown=demo:demo . .
USER demo
CMD ["sh","-ec","alembic upgrade head && exec streamlit run app/ui.py --server.address=0.0.0.0 --server.port=8501 --server.headless=true"]
