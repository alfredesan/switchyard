FROM python:3.12-slim

WORKDIR /app

COPY review_app/requirements.txt review_app/requirements.txt
RUN pip install --no-cache-dir -r review_app/requirements.txt \
 && useradd --create-home --uid 10001 reviewer

USER reviewer

EXPOSE 8501

CMD ["streamlit", "run", "review_app/app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true", "--browser.gatherUsageStats=false", "--client.toolbarMode=viewer"]
