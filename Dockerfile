FROM python:3.12-slim

# Hugging Face Spaces exécute le conteneur avec l'utilisateur 1000
RUN useradd -m -u 1000 user
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY ofer_mcp_server.py dictionnaire_ofer.md ./

USER user
ENV PORT=7860 \
    OFER_CACHE_DIR=/tmp \
    PYTHONUNBUFFERED=1
EXPOSE 7860

CMD ["python", "ofer_mcp_server.py", "--http"]
